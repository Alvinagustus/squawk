"""The tower's own alarm clock.

It works out the minute at which a plan will stop working, sets one Sprite automation
for that minute and lets the Sprite sleep. When it wakes it looks at the plan again and
prepares a new time and a message for whatever no longer fits. It tells the person
themselves, if they asked for that. It never removes a job and never writes to anybody else.
"""

import asyncio
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import ai, notify, store
from .plan import judge, late, open_tasks, slack

NAME = "squawk-watch"
WAKES_PER_DAY = 150
MESSAGES_PER_CHECK = 3
lock = threading.Lock()


def next_check(plan: dict, now: float) -> float | None:
    """The next moment worth waking for: when the plan breaks, or when the night ends."""
    stop, waiting = plan.get("stop"), open_tasks(plan["tasks"])
    if not stop or not waiting or plan.get("skipped"):
        return None
    moments = [stop]
    running = next((t for t in waiting if t["status"] == "cleared"), None)
    room = slack(plan["tasks"], now, stop)
    if running:
        ends = running["cleared_at"] + running["minutes"] * 60
        if room >= 0:
            moments.append(max(now, ends) + room + 60)
        elif ends <= now and plan.get("checked_at", 0) < ends:
            moments.append(now)  # it has just broken
    return min((m for m in moments if m > plan.get("checked_at", 0)), default=None)


def new_time(plan: dict, now: float) -> float:
    """Tomorrow, at the half hour nearest to when tonight's plan was made."""
    here = datetime.fromtimestamp(plan.get("made_at", now) + 900, ZoneInfo(plan["tz"]))
    start = here.replace(minute=here.minute // 30 * 30, second=0, microsecond=0)
    while start.timestamp() <= now + 6 * 3600:
        start += timedelta(days=1)
    return start.timestamp()


def spoken_time(at: float, tz: str) -> str:
    return "tomorrow at " + datetime.fromtimestamp(at, ZoneInfo(tz)).strftime("%I:%M %p").lstrip("0").replace(":00", "")


async def check(plan_id: str, now: float) -> int:
    """Look at one plan and note what no longer fits. Returns how many messages were written."""
    plan = store.load(plan_id)
    judge(plan, now)
    lost = late(plan["tasks"], now, plan["stop"])
    running = next((t for t in open_tasks(plan["tasks"]) if t["status"] == "cleared"), None)
    # One after another, following anything already moved, so the new times never clash.
    at = max([new_time(plan, now), *(t["proposal"]["at"] + t["minutes"] * 60 for t in plan["tasks"] if t.get("proposal"))])
    proposals = {}
    for task in [t for t in lost if not t.get("proposal")][:MESSAGES_PER_CHECK]:
        try:
            message = await ai.letter(task["title"], plan["transcript"], spoken_time(at, plan["tz"]))
        except ai.ServiceError as error:
            print(f"no message for a job: {error}", flush=True)
            message = ""
        proposals[task["id"]] = {"at": at, "message": message}
        at += task["minutes"] * 60

    # The person may have changed the plan while the messages were being written.
    plan = store.load(plan_id)
    for task in open_tasks(plan["tasks"]):
        if task["id"] in proposals:
            task["proposal"] = proposals[task["id"]]
    plan["checked_at"] = now
    plan.setdefault("log", []).append(
        {"at": now, "over": running["title"] if running else None, "ended": now >= plan["stop"], "late": [t["title"] for t in lost]}
    )
    verdict = judge(plan, now)
    store.save(plan)
    if verdict["state"] == "short":
        await notify.tell(plan, verdict["say"])
    return sum(bool(p["message"]) for p in proposals.values())


def alarm_time(soonest: float | None, current: float, now: float) -> float:
    """When to ring, on a whole minute, or 0 for never.

    An alarm about to ring stays where it is. Otherwise every visit to a busy page would
    push it another minute away and it would never ring for anybody.
    """
    if not soonest:
        return 0
    at = (max(soonest, now + 60) + 59) // 60 * 60  # cron works in minutes; leave one to spare
    return current if now - 30 < current <= min(at, now + 120) else at


def set_alarm() -> None:
    """Point the one automation at the earliest moment any plan needs, or pause it."""
    if not shutil.which("sprite-env"):
        return
    with lock:
        now = time.time()
        everyone = store.wakes_today() < WAKES_PER_DAY
        moments = [next_check(p, now) for p in store.live_plans() if everyone or p.get("keep")]
        soonest = min((m for m in moments if m), default=None)
        saved = store.get("alarm")
        ring = alarm_time(soonest, float(saved or 0), now)
        if saved is not None and ring == float(saved):
            return
        at = datetime.fromtimestamp(ring, timezone.utc)
        cron = f"{at.minute} {at.hour} {at.day} {at.month} *"
        command = (
            ["create", NAME, "--cron", cron, "--exec", "--timeout", "120", "--after", "sleep_if_woken",
             "--", "/bin/sh", str(Path(__file__).parent.parent / "watch.sh")]
            if ring else ["pause", NAME]
        )
        done = subprocess.run(["sprite-env", "automation", *command], capture_output=True, text=True, timeout=20)
        if done.returncode:
            print(f"alarm not set: {(done.stderr or done.stdout)[:300]}", flush=True)
        else:
            store.put("alarm", str(ring))


def set_alarm_soon() -> None:
    threading.Thread(target=set_alarm).start()


async def wake() -> None:
    now = time.time()
    seen = store.seen_path()
    asleep = not seen.exists() or now - seen.stat().st_mtime > 90
    due = [p["id"] for p in store.live_plans() if (next_check(p, now) or now + 999) <= now + 30]
    # The alarm for this minute has gone off, so the next one must always be written.
    store.put("alarm", None)
    try:
        written = sum([await check(plan_id, now) for plan_id in due])
        if asleep:
            store.add_wake(now, len(due), written)
        print(f"{'woke by alarm' if asleep else 'alarm while awake'}: checked {len(due)} plans, wrote {written} messages", flush=True)
    finally:
        set_alarm()


if __name__ == "__main__":
    if sys.argv[1:2] in (["keep"], ["forget"]):
        chosen = store.load(sys.argv[2])
        if not chosen:
            sys.exit("No such plan. Guest plans are deleted after a day.")
        if sys.argv[1] == "keep":
            store.save(chosen | {"keep": True})
            print("Kept. Every night started from this one is kept too.")
        else:
            store.delete(chosen["id"])
            print("Deleted.")
        set_alarm()
    else:
        asyncio.run(wake())
