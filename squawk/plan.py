"""The arithmetic. No model is involved in anything in this file."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

MAX_TASKS = 15
MIN_MINUTES, MAX_MINUTES = 1, 600


def next_occurrence(clock: str, now: float, tz: str) -> float:
    """The next time the clock reads HH:MM, which may be after midnight."""
    hour, minute = (int(part) for part in clock.split(":"))
    here = datetime.fromtimestamp(now, ZoneInfo(tz))
    at = here.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at.timestamp() <= now:
        at += timedelta(days=1)
    return at.timestamp()


def local_to_epoch(text: str, tz: str) -> float:
    """A local wall-clock time such as 2027-01-01T21:30."""
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(tz)).timestamp()


def open_tasks(tasks: list[dict]) -> list[dict]:
    return [t for t in tasks if t["status"] in ("waiting", "cleared")]


def minutes_left(task: dict, now: float) -> int:
    """A task already under way only needs what remains of its estimate."""
    if task["status"] == "cleared" and task.get("cleared_at"):
        return max(1, task["minutes"] - int((now - task["cleared_at"]) // 60))
    return task["minutes"]


def limit(task: dict, now: float, stop: float) -> float:
    """When the task must be finished. A deadline that has passed is still owed tonight."""
    deadline = task.get("deadline")
    return min(deadline, stop) if deadline and deadline > now else stop


def landing_order(tasks: list[dict], now: float, stop: float) -> list[dict]:
    """Whatever is under way first, then overdue, then earliest deadline."""

    def key(task):
        deadline = task.get("deadline")
        overdue = bool(deadline and deadline <= now)
        return (task["status"] != "cleared", not overdue, limit(task, now, stop))

    return sorted(open_tasks(tasks), key=key)


def shortfall(tasks: list[dict], now: float, stop: float) -> int:
    """Minutes missing at the worst point of the night. Zero means everything fits."""
    clock, worst = now, 0.0
    for task in landing_order(tasks, now, stop):
        clock += minutes_left(task, now) * 60
        worst = max(worst, clock - limit(task, now, stop))
    return int(-(-worst // 60))


def finish_times(tasks: list[dict], now: float, stop: float):
    clock = now
    for task in landing_order(tasks, now, stop):
        clock += minutes_left(task, now) * 60
        yield task, clock


def slack(tasks: list[dict], now: float, stop: float) -> float:
    """Seconds the whole night can slip before something no longer fits."""
    return min(limit(task, now, stop) - done for task, done in finish_times(tasks, now, stop))


def late(tasks: list[dict], now: float, stop: float) -> list[dict]:
    """The jobs that would finish after their limit. Once the night is over, that is all of them."""
    return [task for task, done in finish_times(tasks, now, stop) if now >= stop or done > limit(task, now, stop)]


def spare(tasks: list[dict], now: float, stop: float) -> int:
    needed = sum(minutes_left(t, now) for t in open_tasks(tasks))
    return max(0, int((stop - now) // 60) - needed)


def enough_alone(tasks: list[dict], now: float, stop: float) -> list[str]:
    """Tasks that would make the rest fit if that one task were turned away."""
    return [
        t["id"]
        for t in open_tasks(tasks)
        if shortfall([o for o in tasks if o is not t], now, stop) == 0
    ]


def spoken_minutes(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" + ("s" if hours > 1 else ""))
    if rest or not hours:
        parts.append(f"{rest} minute" + ("" if rest == 1 else "s"))
    return " and ".join(parts)


def skip(plan: dict, minutes: int) -> None:
    """Let time pass at once, by moving every other time in the plan back."""
    plan["skipped"] = plan.get("skipped", 0) + minutes
    if plan.get("stop"):
        plan["stop"] -= minutes * 60
    for task in plan["tasks"]:
        for key in ("deadline", "cleared_at", "landed_at"):
            if task.get(key):
                task[key] -= minutes * 60


def judge(plan: dict, now: float) -> dict:
    """Decide what the tower says. Clears the first task when everything fits."""
    tasks = plan["tasks"]
    waiting = open_tasks(tasks)
    turned_away = any(t["status"] == "away" for t in tasks)
    count = len(waiting)
    planes = f"{count} plane" + ("" if count == 1 else "s")
    result = {"short": 0, "spare": 0, "enough_alone": [], "order": [t["id"] for t in waiting]}

    if not tasks:
        return result | {"state": "empty", "say": "Tower here. I didn't hear anything to land. Say it again?"}
    if not waiting:
        landed = any(t["status"] == "landed" for t in tasks)
        say = "That's everyone down. Good night." if landed else "Nothing left to land. Good night."
        return result | {"state": "done", "say": say}
    if not plan.get("stop"):
        return result | {"state": "needs_stop", "say": f"{planes}. When do you stop tonight?"}

    stop = plan["stop"]
    over = next((t for t in waiting if t["status"] == "cleared" and now - t["cleared_at"] >= t["minutes"] * 60), None)
    short = shortfall(tasks, now, stop)
    result["order"] = [t["id"] for t in landing_order(tasks, now, stop)]
    if now >= stop:
        up = f"{waiting[0]['title']} is still in the air. Do I turn it away?" if count == 1 else f"{planes} are still in the air. Which one do I turn away?"
        return result | {"state": "short", "short": short, "say": f"Time's up, and {up}"}
    if short:
        if over:
            opening = f"{over['title']} is running over, and now you're {spoken_minutes(short)} short."
        else:
            opening = f"Still {spoken_minutes(short)} short." if turned_away else f"{planes}, and you're {spoken_minutes(short)} short."
        alone = enough_alone(tasks, now, stop)
        if count == 1:
            question = "It won't fit tonight. Turn it away?"
        else:
            question = "Which one do I turn away?" if alone else "More than one has to go. Which goes first?"
        return result | {
            "state": "short",
            "short": short,
            "enough_alone": alone,
            "say": f"{opening} {question}",
        }

    first = landing_order(tasks, now, stop)[0]
    if first["status"] != "cleared":
        first["status"], first["cleared_at"] = "cleared", now
    left = spare(tasks, now, stop)
    others = " Everyone else, wait." if count > 1 else ""
    fits = f"That fits, with {spoken_minutes(left)} to spare. " if not any(t["status"] == "landed" for t in tasks) else ""
    return result | {"state": "clear", "spare": left, "say": f"{fits}{first['title']}, {'finish up' if over else "you're next"}.{others}"}


FILLER = set("a an and away can do i it let me my no not of off on one or please that the then this to turn um uh yes".split())


def words(text: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"[a-z0-9]+", text.lower().replace("'s", ""))} - FILLER


def named(tasks: list[dict], said: str) -> dict | None:
    """The one open task that shares the most words with what was said. A tie is no answer."""
    heard = words(said)
    scored = sorted(((len(words(t["title"]) & heard), t["id"], t) for t in open_tasks(tasks)), reverse=True)
    if not scored or not scored[0][0] or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return scored[0][2]
