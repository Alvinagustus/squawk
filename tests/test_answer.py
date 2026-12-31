import pytest

from squawk import ai, app
from squawk.plan import named

from test_limits import client  # noqa: F401

TASKS = [
    {"id": i, "title": t, "minutes": m, "guessed": False, "deadline": None, "status": "waiting"}
    for i, t, m in [("a", "Fix the printer", 50), ("b", "Send the report", 30), ("c", "Send mom flowers", 30)]
]


@pytest.mark.parametrize("said, expected", [
    ("The printer.", "a"), ("Um, turn away the report, please", "b"), ("mom's flowers", "c"),
    ("send", None), ("the cat", None), ("", None),
])
def test_named(said, expected):
    task = named([dict(t) for t in TASKS], said)
    assert (task and task["id"]) == expected


def test_spoken_answers(client, monkeypatch):  # noqa: F811
    async def split(text, now, tz):
        return [dict(t) for t in TASKS], now + 3630 if "eleven" in text else None

    async def letter(title, transcript):
        return "Can we do it tomorrow?"

    monkeypatch.setattr(ai, "split", split)
    monkeypatch.setattr(ai, "letter", letter)

    def say(path, text):
        return client.post(path, content=text, headers={"content-type": "text/plain"})

    plan = say("/api/plans", "lots").json()
    path = f"/api/plans/{plan['id']}"
    assert plan["state"] == "needs_stop"
    assert say(f"{path}/answer", "whenever").status_code == 422
    assert say(f"{path}/answer", "eleven").json()["state"] == "short"
    assert say(f"{path}/answer", "the cat").status_code == 422
    after = say(f"{path}/answer", "the printer").json()
    assert after["state"] == "short" or after["tasks"][0]["status"] == "away"
    assert after["tasks"][0]["message"] == "Can we do it tomorrow?"
    back = client.post(path, json={"task": "a", "back": True}).json()
    assert back["tasks"][0]["status"] == "waiting"
    assert client.post(path, json={"task": "a", "back": True}).status_code == 409
