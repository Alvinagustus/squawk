import pytest
from fastapi.testclient import TestClient

from squawk import ai, app, store


@pytest.fixture
def client(tmp_path, monkeypatch):
    async def split(text, now, tz):
        return [{"id": "t1", "title": "Call Sam", "minutes": 5, "guessed": True, "deadline": None, "status": "waiting"}], now + 3600

    async def speak(text):
        return text.encode()

    monkeypatch.setattr(store, "DB", tmp_path / "test.db")
    monkeypatch.setattr(ai, "split", split)
    monkeypatch.setattr(ai, "speak", speak)
    return TestClient(app.app)


def start(client):
    return client.post("/api/plans", content="Call Sam", headers={"content-type": "text/plain"})


def test_starts_are_limited(client, monkeypatch):
    monkeypatch.setattr(store, "STARTS_PER_HOUR", 2)
    assert [start(client).status_code for _ in range(3)] == [200, 200, 429]


def test_speech_is_limited_and_only_reads_the_tower(client, monkeypatch):
    monkeypatch.setattr(store, "LINES_PER_PLAN", 2)
    path = f"/api/plans/{start(client).json()['id']}/speech"
    assert client.get(path, params={"text": "say this"}).text.startswith("That fits, with 5")
    assert client.get(path, params={"piece": "1"}).content == b"Call Sam, you're next."
    assert client.get(path).status_code == 429


def test_bad_requests(client):
    plan = start(client).json()["id"]
    assert client.post("/api/plans", content=b"x", headers={"content-type": "video/mp4"}).status_code == 400
    assert client.post("/api/plans", content=b"x" * (app.MAX_AUDIO + 1), headers={"content-type": "audio/webm"}).status_code == 413
    assert client.post(f"/api/plans/{plan}", json={"task": "t1", "minutes": 0}).status_code == 422
    assert client.get("/api/plans/unknown").status_code == 404
    assert client.get("/docs").status_code == client.get("/openapi.json").status_code == 404


def test_the_first_visit_ever_works(client, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "not-there-yet" / "test.db")
    assert client.get("/").status_code == 200
