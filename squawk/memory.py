"""What the owner's kept nights say about how long jobs really take.

Everything here is read from jobs the owner marked as done. With no such record it says nothing.
"""

import os

from .plan import spoken_minutes, words

WORTH_SAYING = 5  # minutes
OWNER = os.environ.get("SQUAWK_OWNER", "my owner")


def took(plan: dict, task: dict) -> int | None:
    """Real minutes from cleared to landed, or None when the time can't be trusted."""
    if plan.get("skipped") or task["status"] != "landed" or not task.get("cleared_at"):
        return None
    if plan.get("stop") and task["landed_at"] > plan["stop"] + 3600:
        return None  # marked done long after the night ended, so probably late with the button
    return round((task["landed_at"] - task["cleared_at"]) / 60) or None


def timed(plans: list[dict]) -> list[tuple[dict, int]]:
    """Every job with a real time, newest first."""
    jobs = [(task, real) for plan in plans for task in plan["tasks"] if (real := took(plan, task))]
    return sorted(jobs, key=lambda job: job[0]["landed_at"], reverse=True)


def remember(plan: dict, earlier: list[dict]) -> None:
    """Note the last real time on each job in a new plan, and what the tower should say about it."""
    known = timed(earlier)
    notes = []
    for task in plan["tasks"]:
        # Only the same job counts, not one that merely shares a word.
        last = next((real for old, real in known if words(old["title"]) == words(task["title"])), None)
        if last is None:
            continue
        task["last"] = last
        if task["guessed"]:
            task["minutes"], task["guessed"] = last, False
            notes.append((0, f"I put {task['title']} down for {spoken_minutes(last)}, like last time."))
        elif abs(last - task["minutes"]) >= WORTH_SAYING:
            notes.append((
                abs(last - task["minutes"]),
                f"{task['title']}, you said {spoken_minutes(task['minutes'])}, but last time it took {spoken_minutes(last)}.",
            ))
    if notes:
        plan["memory"] = max(notes)[1]


def summary(plans: list[dict]) -> dict:
    """Totals for the public page. Never a title."""
    jobs = timed(plans)
    return {"name": OWNER, "jobs": len(jobs), "said": sum(t["minutes"] for t, _ in jobs), "took": sum(real for _, real in jobs)}
