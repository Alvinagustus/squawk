import time
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ai, memory, notify, store, watch
from .plan import MAX_MINUTES, MIN_MINUTES, judge, minutes_left, named, next_occurrence, skip

STATIC = Path(__file__).parent / "static"
MAX_AUDIO = 3 * 1024 * 1024
MAX_TEXT = 1500

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def headers(request: Request, call_next):
    store.seen_path().touch()
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
    return response


def known_zone(name: str) -> str:
    try:
        ZoneInfo(name)
        return name
    except Exception:
        return "UTC"


def view(plan: dict) -> dict:
    """Judge the plan as of now, keep the result and return what the page needs."""
    now = time.time()
    verdict = judge(plan, now)
    if plan.get("memory") and verdict["state"] != "done":
        verdict["say"] = f"{plan['memory']} {verdict['say']}"
    plan["say"] = verdict["say"]
    store.save(plan)
    watch.set_alarm_soon()
    tasks = [task | {"left": minutes_left(task, now)} for task in plan["tasks"]]
    return {"id": plan["id"], "tasks": tasks, "stop": plan["stop"], "tz": plan["tz"], "now": now, "skipped": plan.get("skipped", 0), "log": plan.get("log", []), "kept": bool(plan.get("keep")), "devices": [d["keys"]["p256dh"] for d in plan.get("devices", [])]} | verdict


def find(plan_id: str) -> dict:
    plan = store.load(plan_id)
    if not plan:
        raise HTTPException(404, "This plan is gone. Plans are kept for a day.")
    return plan


def find_task(plan: dict, task_id: str) -> dict:
    task = next((t for t in plan["tasks"] if t["id"] == task_id and t["status"] in ("waiting", "cleared")), None)
    if not task:
        raise HTTPException(409, "That plane has already gone.")
    return task


@app.exception_handler(ai.ServiceError)
async def service_failed(request: Request, error: ai.ServiceError):
    print(f"service error: {error}", flush=True)
    return Response('{"detail":"The tower lost the line. Try again."}', 502, media_type="application/json")


@app.get("/")
async def home():
    return FileResponse(STATIC / "index.html")


@app.get("/worker.js")
async def worker():
    """Served from the top, because a worker only covers the folder it comes from."""
    return FileResponse(STATIC / "worker.js")


@app.get("/healthz")
async def health():
    return {"ok": True}


async def read_words(request: Request) -> tuple[bytes, str]:
    kind = request.headers.get("content-type", "")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_AUDIO:
            raise HTTPException(413, "That recording is too long.")
    if not kind.startswith(("audio/", "text/plain")) or not body:
        raise HTTPException(400, "Send a recording or some text.")
    return bytes(body), kind


async def to_text(body: bytes, kind: str) -> str:
    text = await ai.transcribe(body, kind) if kind.startswith("audio/") else body.decode("utf-8", "replace").strip()
    return text[:MAX_TEXT]


@app.get("/api/wakes")
async def wakes():
    """How often the tower has woken itself for somebody's plan. Never whose or what."""
    return store.wake_record() | {"owner": memory.summary(store.kept_plans())}


@app.post("/api/plans")
async def start(request: Request, tz: str = "UTC", after: str = ""):
    body, kind = await read_words(request)
    address = request.headers.get("fly-client-ip") or (request.client.host if request.client else "unknown")
    if not store.allow_start(address):
        raise HTTPException(429, "The tower is busy. Come back in an hour.")

    text = await to_text(body, kind)
    now, zone = time.time(), known_zone(tz)
    tasks, stop = await ai.split(text, now, zone) if text else ([], None)
    plan = {"tz": zone, "transcript": text, "made_at": now, "tasks": tasks, "stop": stop}
    # A night started from one the owner kept is the owner's too.
    before = store.load(after) if after else None
    if before and before.get("keep"):
        plan["keep"] = True
        plan["devices"] = before.get("devices", [])
        memory.remember(plan, store.kept_plans())
    return view(store.create(plan))


class Change(BaseModel):
    stop: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    task: str | None = None
    minutes: int | None = Field(None, ge=MIN_MINUTES, le=MAX_MINUTES)
    landed: Literal[True] | None = None
    back: Literal[True] | None = None
    skip: int | None = Field(None, ge=1, le=180)


@app.get("/api/plans/{plan_id}")
async def read(plan_id: str):
    return view(find(plan_id))


@app.post("/api/plans/{plan_id}")
async def change(plan_id: str, change: Change, later: BackgroundTasks):
    plan = find(plan_id)
    plan.pop("memory", None)  # said once is enough
    if change.stop:
        ahead = plan.get("skipped", 0) * 60
        plan["stop"] = next_occurrence(change.stop, time.time() + ahead, plan["tz"]) - ahead
    if change.skip:
        skip(plan, change.skip)
    if change.back:
        task = next((t for t in plan["tasks"] if t["id"] == change.task and t["status"] == "away"), None)
        if not task:
            raise HTTPException(409, "That plane was never turned away.")
        task["status"] = "waiting"
    elif change.task:
        task = find_task(plan, change.task)
        if change.minutes:
            task["minutes"], task["guessed"] = change.minutes, False
        if change.landed:
            if task["status"] != "cleared":
                raise HTTPException(409, "Only one plane can land at a time.")
            task["status"], task["landed_at"] = "landed", time.time()
    seen = view(plan)
    if change.skip and seen["state"] == "short":
        later.add_task(notify.tell, plan, seen["say"])  # what a real wake would have sent
    return seen


class Keys(BaseModel):
    p256dh: str = Field(pattern=r"^[\w-]{87}=?$")
    auth: str = Field(pattern=r"^[\w-]{22}(==)?$")


class Device(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Keys
    on: bool = True


@app.get("/api/push-key")
async def push_key():
    return {"key": notify.public_key()}


@app.post("/api/plans/{plan_id}/notify")
async def notify_me(plan_id: str, device: Device):
    """Tell this browser when the plan breaks, or stop telling it."""
    plan = find(plan_id)
    if not notify.allowed(device.endpoint):
        raise HTTPException(422, "I can't send notifications to this browser.")
    others = [d for d in plan.get("devices", []) if d["endpoint"] != device.endpoint]
    plan["devices"] = (others + [device.model_dump(exclude={"on"})] if device.on else others)[-notify.DEVICES:]
    return view(plan)


class TurnAway(BaseModel):
    task: str


@app.post("/api/plans/{plan_id}/turn-away")
async def turn_away(plan_id: str, body: TurnAway):
    plan = find(plan_id)
    return await send_away(plan, body.task)


async def send_away(plan: dict, task_id: str) -> dict:
    task = find_task(plan, task_id)
    ready = task.get("proposal")
    message = ready["message"] if ready else await ai.letter(task["title"], plan["transcript"])
    plan = find(plan["id"])
    plan.pop("memory", None)
    task = find_task(plan, task_id)
    task["status"], task["message"] = "away", message
    return view(plan)


@app.post("/api/plans/{plan_id}/answer")
async def answer(plan_id: str, request: Request):
    """A spoken reply to the tower's last question."""
    plan = find(plan_id)
    body, kind = await read_words(request)
    if not store.allow_line(plan_id):
        raise HTTPException(429, "The tower has said enough about this plan.")
    said = await to_text(body, kind)
    if not said:
        raise HTTPException(422, "I didn't hear anything. Say it again?")
    state = judge(plan, time.time())["state"]
    if state == "needs_stop":
        _, stop = await ai.split(f"I stop tonight at this time: {said}", time.time(), plan["tz"])
        if not stop:
            raise HTTPException(422, f"I heard \u201c{said[:80]}\u201d. What time is that?")
        plan["stop"] = stop
        return view(plan)
    if state != "short":
        raise HTTPException(409, "I'm not waiting for an answer.")
    task = named(plan["tasks"], said)
    if not task:
        raise HTTPException(422, f"I heard \u201c{said[:80]}\u201d. Which job is that?")
    return await send_away(plan, task["id"])


@app.get("/api/plans/{plan_id}/speech")
async def speech(plan_id: str, piece: Literal["0", "1"] = "0"):
    """Only ever reads out the tower's own last line, never text from a request.

    The first sentence and the rest are separate, so the voice can start sooner.
    """
    first, _, rest = find(plan_id)["say"].partition(". ")
    text = rest if piece == "1" else (f"{first}." if rest else first)
    if not text:
        raise HTTPException(404, "Nothing more to say.")
    if not store.allow_line(plan_id):
        raise HTTPException(429, "The tower has said enough about this plan.")
    return Response(await ai.speak(text), media_type="audio/mpeg")
