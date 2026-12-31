from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from squawk.ai import read_split
from squawk.plan import enough_alone, judge, landing_order, next_occurrence, shortfall, skip, spoken_minutes

TZ = "America/New_York"


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(TZ)).timestamp()


NOW = at("2027-01-01T21:00")


def task(name, minutes, deadline=None, status="waiting", **extra):
    return {"id": name, "title": name, "minutes": minutes, "deadline": deadline, "status": status, **extra}


def test_everything_fits_and_the_first_is_cleared():
    plan = {"stop": at("2027-01-01T23:00"), "tasks": [task("a", 30), task("b", 60)]}
    verdict = judge(plan, NOW)
    assert (verdict["state"], verdict["spare"]) == ("clear", 30)
    assert [t["status"] for t in plan["tasks"]] == ["cleared", "waiting"]


def test_exact_fit_is_not_short():
    assert shortfall([task("a", 60), task("b", 60)], NOW, at("2027-01-01T23:00")) == 0


def test_too_much_for_the_night():
    plan = {"stop": at("2027-01-01T22:00"), "tasks": [task("a", 50), task("b", 30), task("c", 5)]}
    verdict = judge(plan, NOW)
    assert (verdict["state"], verdict["short"]) == ("short", 25)
    assert verdict["enough_alone"] == ["a", "b"]
    assert all(t["status"] == "waiting" for t in plan["tasks"])


def test_two_deadlines_can_clash_even_when_the_night_is_long():
    tasks = [task("a", 40, at("2027-01-01T22:00")), task("b", 40, at("2027-01-01T22:00"))]
    assert shortfall(tasks, NOW, at("2027-01-02T02:00")) == 20


def test_earliest_deadline_lands_first():
    tasks = [task("a", 10), task("b", 10, at("2027-01-01T22:30")), task("c", 10, at("2027-01-01T21:30"))]
    assert [t["id"] for t in landing_order(tasks, NOW, at("2027-01-02T00:00"))] == ["c", "b", "a"]


def test_an_overdue_task_goes_first_and_is_not_dropped():
    tasks = [task("a", 10), task("late", 10, at("2027-01-01T20:00"))]
    stop = at("2027-01-01T22:00")
    assert landing_order(tasks, NOW, stop)[0]["id"] == "late"
    assert shortfall(tasks, NOW, stop) == 0


def test_stop_time_after_midnight():
    assert next_occurrence("01:30", NOW, TZ) == at("2027-01-02T01:30")
    assert next_occurrence("23:00", NOW, TZ) == at("2027-01-01T23:00")


def test_time_already_spent_counts():
    tasks = [task("a", 60, status="cleared", cleared_at=NOW - 45 * 60), task("b", 30)]
    assert shortfall(tasks, NOW, at("2027-01-01T21:45")) == 0


def test_changing_minutes_changes_the_decision():
    plan = {"stop": at("2027-01-01T22:00"), "tasks": [task("a", 50), task("b", 30)]}
    assert judge(plan, NOW)["state"] == "short"
    plan["tasks"][0]["minutes"] = 20
    assert judge(plan, NOW)["state"] == "clear"


def test_other_states():
    assert judge({"stop": None, "tasks": []}, NOW)["state"] == "empty"
    assert judge({"stop": None, "tasks": [task("a", 5)]}, NOW)["state"] == "needs_stop"
    assert judge({"stop": NOW + 60, "tasks": [task("a", 5, status="away")]}, NOW)["state"] == "done"


@pytest.mark.parametrize("minutes,text", [(1, "1 minute"), (40, "40 minutes"), (60, "1 hour"), (125, "2 hours and 5 minutes")])
def test_spoken_minutes(minutes, text):
    assert spoken_minutes(minutes) == text


def test_model_output_is_checked():
    raw = """```json
    {"stop": "25:99", "tasks": [
      {"title": "  Pay   taxes ", "minutes": 99999, "said_minutes": false, "deadline": "whenever"},
      {"title": "", "minutes": 5},
      {"title": "Call Sam", "minutes": "soon", "said_minutes": true, "deadline": "2027-01-01T22:00"}]}
    ```"""
    tasks, stop = read_split(raw, NOW, TZ)
    assert stop is None
    assert [(t["title"], t["minutes"], t["guessed"]) for t in tasks] == [("Pay taxes", 600, True), ("Call Sam", 20, False)]
    assert (tasks[0]["deadline"], tasks[1]["deadline"]) == (None, at("2027-01-01T22:00"))


def test_running_over_breaks_the_plan():
    plan = {"stop": NOW + 95 * 60, "tasks": [task("taxes", 60), task("dentist", 10), task("report", 15)]}
    assert judge(plan, NOW)["state"] == "clear"
    skip(plan, 75)
    verdict = judge(plan, NOW)
    assert (verdict["state"], verdict["short"], plan["skipped"]) == ("short", 6, 75)
    assert verdict["say"].startswith("taxes is running over, and now you're 6 minutes short.")
    plan["tasks"][2]["status"] = "away"
    assert judge(plan, NOW)["state"] == "clear"


@pytest.mark.parametrize("said, expected", [("09:35", "2027-01-01T21:35"), ("23:00", "2027-01-01T23:00"), ("01:30", "2027-01-02T01:30")])
def test_a_stop_time_means_tonight(said, expected):
    _, stop = read_split('{"stop": "%s", "tasks": []}' % said, at("2027-01-01T19:10"), TZ)
    assert stop == at(expected)
