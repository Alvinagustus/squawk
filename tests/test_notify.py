import asyncio
import json

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from squawk import notify, store, watch
from tests.test_limits import client, start  # noqa: F401
from tests.test_watch import NOW, saved  # noqa: F401

DEVICE = {"endpoint": "https://updates.push.services.mozilla.com/wpush/v2/abc", "keys": {"p256dh": "B" * 87, "auth": "a" * 22}}


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "send", lambda device, words: out.append(json.loads(words)) or True)
    return out


@pytest.mark.parametrize("address, good", [
    (DEVICE["endpoint"], True),
    ("https://fcm.googleapis.com/fcm/send/x", True),
    ("https://web.push.apple.com/x", True),
    ("http://fcm.googleapis.com/x", False),
    ("https://fcm.googleapis.com.evil.test/x", False),
    ("https://evilfcm.googleapis.com/x", False),
    ("https://fcm.googleapis.com@evil.test/x", False),
    ("https://fcm.googleapis.com:8443/x", False),
    ("http://sprite.internal/v1/gateway", False),
])
def test_only_real_push_services(address, good):
    assert notify.allowed(address) is good


def test_asking_and_stopping(client):  # noqa: F811
    path = f"/api/plans/{start(client).json()['id']}/notify"
    assert client.post(path, json=DEVICE).json()["devices"] == ["B" * 87]
    answer = client.post(path, json=DEVICE)
    assert answer.json()["devices"] == ["B" * 87] and "mozilla" not in answer.text
    for n in range(5):
        client.post(path, json=DEVICE | {"endpoint": DEVICE["endpoint"] + str(n)})
    plan = store.load(path.split("/")[3])
    assert len(plan["devices"]) == notify.DEVICES
    assert client.post(path, json=plan["devices"][0] | {"on": False}).json()["devices"] == ["B" * 87] * 2
    assert client.post(path, json=DEVICE | {"endpoint": "https://evil.test/x"}).status_code == 422


def test_a_wake_tells_the_person(saved, sent, monkeypatch):  # noqa: F811
    monkeypatch.setattr(store, "GUEST_LIFETIME", 10**10)
    store.save(store.load(saved) | {"devices": [DEVICE]})
    asyncio.run(watch.check(saved, NOW + 5 * 60))
    assert not sent  # nothing is wrong yet
    asyncio.run(watch.check(saved, NOW + 71 * 60))
    assert sent == [{"id": saved, "say": "taxes is running over, and now you're 2 minutes short. Which one do I turn away?"}]


def test_skipping_ahead_sends_what_a_wake_would(client, sent):  # noqa: F811
    plan = start(client).json()["id"]
    client.post(f"/api/plans/{plan}/notify", json=DEVICE)
    client.post(f"/api/plans/{plan}", json={"skip": 1})
    assert not sent
    client.post(f"/api/plans/{plan}", json={"skip": 61})
    assert [s["id"] for s in sent] == [plan] and sent[0]["say"].startswith("Time's up")


def test_a_browser_that_left_is_forgotten(saved, monkeypatch):  # noqa: F811
    monkeypatch.setattr(store, "GUEST_LIFETIME", 10**10)
    monkeypatch.setattr(notify, "send", lambda device, words: device["endpoint"].endswith("stays"))
    plan = store.load(saved) | {"devices": [DEVICE, DEVICE | {"endpoint": "https://fcm.googleapis.com/stays"}]}
    store.save(plan)
    asyncio.run(notify.tell(plan, "Hello."))
    assert [d["endpoint"] for d in store.load(saved)["devices"]] == ["https://fcm.googleapis.com/stays"]


def test_the_key_is_made_once_and_the_message_is_unreadable(client, monkeypatch):  # noqa: F811
    from base64 import urlsafe_b64encode

    import requests
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    key = client.get("/api/push-key").json()["key"]
    assert len(key) == 87 and client.get("/api/push-key").json()["key"] == key
    assert notify.key_path().stat().st_mode & 0o077 == 0

    calls = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: calls.append(kw) or type("Answer", (), {"status_code": 201, "text": "", "reason": "", "headers": {}})())
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    device = {"endpoint": DEVICE["endpoint"], "keys": {"p256dh": urlsafe_b64encode(point).decode(), "auth": urlsafe_b64encode(b"1" * 16).decode()}}
    assert notify.send(device, "secret words")
    assert b"secret" not in calls[0]["data"] and key in calls[0]["headers"]["authorization"]
