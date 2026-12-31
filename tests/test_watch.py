import asyncio
import os

import pytest

from squawk import ai, store, watch
from squawk.plan import judge

NOW = 1_800_000_000.0


def night(**extra):
    tasks = [{"id": i, "title": i, "minutes": m, "guessed": False, "deadline": None, "status": "waiting"} for i, m in [("taxes", 60), ("report", 15)]]
    return {"tz": "America/New_York", "transcript": "lots", "made_at": NOW, "tasks": tasks, "stop": NOW + 85 * 60} | extra


@pytest.fixture
def saved(tmp_path, monkeypatch):
    async def letter(title, transcript, new_time=""):
        return f"{title} {new_time}"

    monkeypatch.setattr(store, "DB", tmp_path / "test.db")
    monkeypatch.setattr(ai, "letter", letter)
    monkeypatch.setattr(watch, "set_alarm", lambda: None)
    plan = store.create(night())
    judge(plan, NOW)
    store.save(plan)
    return plan["id"]


def test_wakes_the_minute_the_plan_breaks():
    plan = night()
    judge(plan, NOW)
    # 85 minutes for 75 minutes of work: taxes may run 10 minutes over.
    assert watch.next_check(plan, NOW) == NOW + 71 * 60
    assert watch.next_check(plan, NOW + 65 * 60) == NOW + 70 * 60 + 60 - 60  # one minute always counts as left
    assert watch.next_check(plan | {"checked_at": NOW + 72 * 60}, NOW + 72 * 60) == plan["stop"]


def test_nothing_to_wake_for():
    assert watch.next_check(night(stop=None), NOW) is None
    assert watch.next_check(night(tasks=[]), NOW) is None
    assert watch.next_check(night(skipped=75), NOW) is None
    assert watch.next_check(night(checked_at=NOW + 90 * 60), NOW + 90 * 60) is None


def test_a_wake_proposes_but_never_removes(saved, monkeypatch):
    monkeypatch.setattr(watch.time, "time", lambda: NOW + 71 * 60)
    monkeypatch.setattr(store, "GUEST_LIFETIME", 10**10)
    asyncio.run(watch.wake())
    plan = store.load(saved)
    taxes, report = plan["tasks"]
    assert (taxes["status"], report["status"]) == ("cleared", "waiting")
    assert "proposal" not in taxes
    assert report["proposal"]["message"].startswith("report tomorrow at ")
    assert plan["log"][-1]["late"] == ["report"]
    assert store.wake_record() == {"count": 1, "last": NOW + 71 * 60}


def test_the_end_of_the_night(saved):
    after = NOW + 86 * 60
    plan = store.load(saved)
    verdict = judge(plan, after)
    assert verdict["say"].startswith("Time's up, and 2 planes are still in the air.")
    asyncio.run(watch.check(saved, after))
    plan = store.load(saved)
    assert [bool(t.get("proposal")) for t in plan["tasks"]] == [True, True]
    assert watch.next_check(plan, after) is None
    first, second = [t["proposal"]["at"] for t in plan["tasks"]]
    assert second - first == 60 * 60  # the report waits for the taxes to finish


def test_kept_plans_outlive_a_day(saved, monkeypatch):
    monkeypatch.setattr(store, "GUEST_LIFETIME", -10)
    assert store.load(saved) is None
    monkeypatch.setattr(store, "GUEST_LIFETIME", 10**10)
    plan = store.load(saved)
    plan["keep"] = True
    store.save(plan)
    monkeypatch.setattr(store, "GUEST_LIFETIME", -10)
    assert store.load(saved) and len(store.live_plans()) == 1


def test_an_alarm_while_somebody_is_here_is_not_a_wake(saved, monkeypatch):
    monkeypatch.setattr(watch.time, "time", lambda: NOW + 71 * 60)
    monkeypatch.setattr(store, "GUEST_LIFETIME", 10**10)
    store.seen_path().touch()
    os.utime(store.seen_path(), (NOW + 71 * 60 - 5,) * 2)
    asyncio.run(watch.wake())
    assert store.wake_record()["count"] == 0
    assert store.load(saved)["log"]


def test_visits_never_push_the_alarm_away():
    now = NOW + 5
    ring = watch.alarm_time(now, 0, now)
    assert ring % 60 == 0 and now + 60 <= ring < now + 120
    for later in range(5, 90, 5):
        assert watch.alarm_time(now, ring, now + later) == ring
    assert watch.alarm_time(now, ring, ring + 40) > ring  # it was missed, so set another
    assert watch.alarm_time(now + 3600, now + 7200, now) < now + 3700  # a sooner need wins
    assert watch.alarm_time(None, ring, now) == 0
