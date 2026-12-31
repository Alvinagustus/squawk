import pytest

from squawk import ai, app, memory, store

from test_limits import client  # noqa: F401

NOW = 1_800_000_000.0


def job(title, minutes, real=None, guessed=False, at=NOW):
    task = {"id": title, "title": title, "minutes": minutes, "guessed": guessed, "deadline": None, "status": "waiting"}
    return task | ({"status": "landed", "cleared_at": at, "landed_at": at + real * 60} if real is not None else {})


def night(*tasks, **extra):
    return {"tasks": list(tasks), "stop": NOW + 5 * 3600} | extra


def test_says_what_it_took_last_time():
    plan = night(job("Pay taxes", 60), job("Call mom", 10))
    memory.remember(plan, [night(job("Pay my taxes", 60, 95), job("Call the dentist", 5, 40))])
    assert plan["memory"] == "Pay taxes, you said 1 hour, but last time it took 1 hour and 35 minutes."
    assert plan["tasks"][0]["last"] == 95 and plan["tasks"][0]["minutes"] == 60  # their number still stands
    assert "last" not in plan["tasks"][1]


def test_uses_last_time_instead_of_a_guess():
    plan = night(job("Pay taxes", 30, guessed=True))
    memory.remember(plan, [night(job("Pay taxes", 60, 95)), night(job("Pay taxes", 60, 80, at=NOW + 86400), stop=NOW + 100000)])
    assert (plan["tasks"][0]["minutes"], plan["tasks"][0]["guessed"]) == (80, False)
    assert plan["memory"] == "I put Pay taxes down for 1 hour and 20 minutes, like last time."


@pytest.mark.parametrize("earlier", [
    [],
    [night(job("Pay taxes", 60))],
    [night(job("Pay taxes", 60, 95), skipped=75)],
    [night(job("Pay taxes", 60, 900))],
    [night(job("Pay taxes", 60, 0.2))],
    [night(job("Pay taxes", 60, 62))],
])
def test_silent_without_a_real_difference(earlier):
    plan = night(job("Pay taxes", 60))
    memory.remember(plan, earlier)
    assert "memory" not in plan


def test_only_the_owner_is_remembered(client, monkeypatch):  # noqa: F811
    async def split(text, now, tz):
        return [job("Pay taxes", 60), job("Call mom", 10)], now + 3 * 3600

    monkeypatch.setattr(ai, "split", split)
    text = {"Content-Type": "text/plain"}
    start = lambda after="": client.post(f"/api/plans?after={after}", content="x", headers=text).json()

    first = start()
    kept = store.load(first["id"])
    done = kept["tasks"][0]
    done["cleared_at"] -= 95 * 60
    store.save(kept | {"keep": True})
    client.post(f"/api/plans/{first['id']}", json={"task": done["id"], "landed": True})

    guest = start()
    assert not guest["kept"] and "last time" not in guest["say"]
    assert not start(guest["id"])["kept"]

    mine = start(first["id"])
    assert mine["kept"] and mine["say"].startswith("Pay taxes, you said 1 hour, but last time it took 1 hour and 35 minutes. That fits")
    assert client.get(f"/api/plans/{mine['id']}").json()["say"] == mine["say"]
    after = client.post(f"/api/plans/{mine['id']}", json={"task": "Pay taxes", "minutes": 95}).json()
    assert "last time" not in after["say"] and after["spare"] < mine["spare"]
    assert client.get("/api/wakes").json()["owner"] == {"name": "my owner", "jobs": 1, "said": 60, "took": 95}
    assert "taxes" not in client.get("/api/wakes").text
