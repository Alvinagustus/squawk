"""Tells the person, and nobody else, that their own plan broke.

This is standard Web Push. The browser hands over an address at its maker's push service,
the text is encrypted for that one browser, and the Sprite signs it with a key it made itself.
"""

import asyncio
import json
import os
from base64 import urlsafe_b64encode
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from . import store

# Only real push services, so nobody can make the Sprite call an address of their choosing.
SERVICES = ("fcm.googleapis.com", ".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
CONTACT = "https://squawk-b6wzq.sprites.app"
DEVICES = 3
LIFETIME = 4 * 3600  # a laptop that was shut still hears about it when it opens again


def allowed(address: str) -> bool:
    parts = urlsplit(address)
    host = parts.hostname or ""
    return parts.scheme == "https" and parts.netloc == host and any(host == s or (s[0] == "." and host.endswith(s)) for s in SERVICES)


def key_path() -> Path:
    path = store.DB.with_name("push.pem")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        key = Vapid()
        key.generate_keys()
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(key.private_pem())
    return path


def public_key() -> str:
    point = Vapid.from_file(str(key_path())).public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return urlsafe_b64encode(point).rstrip(b"=").decode()


def send(device: dict, words: str) -> bool:
    """Returns False once this browser has stopped listening for good."""
    try:
        webpush(device, words, vapid_private_key=str(key_path()), vapid_claims={"sub": CONTACT}, ttl=LIFETIME, headers={"Urgency": "high"}, timeout=10)
        print("notification sent", flush=True)
    except WebPushException as error:
        status = error.response.status_code if error.response is not None else None
        print(f"notification refused: {status}", flush=True)
        return status not in (404, 410)
    except Exception as error:  # a push service that is down must not stop the alarm
        print(f"notification failed: {type(error).__name__}", flush=True)
    return True


async def tell(plan: dict, say: str) -> None:
    devices = plan.get("devices", [])
    if not devices:
        return
    words = json.dumps({"id": plan["id"], "say": say})
    listening = await asyncio.gather(*(asyncio.to_thread(send, device, words) for device in devices))
    gone = [device["endpoint"] for device, still in zip(devices, listening) if not still]
    fresh = store.load(plan["id"]) if gone else None
    if fresh:
        fresh["devices"] = [d for d in fresh.get("devices", []) if d["endpoint"] not in gone]
        store.save(fresh)
