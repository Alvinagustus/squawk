import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

DB = Path(os.environ.get("SQUAWK_DB", "data/squawk.db"))
GUEST_LIFETIME = 24 * 3600
STARTS_PER_HOUR = int(os.environ.get("SQUAWK_STARTS_PER_HOUR", "30"))
STARTS_PER_DAY = int(os.environ.get("SQUAWK_STARTS_PER_DAY", "400"))
LINES_PER_PLAN = int(os.environ.get("SQUAWK_LINES_PER_PLAN", "40"))
LINES_PER_DAY = int(os.environ.get("SQUAWK_LINES_PER_DAY", "3000"))


def connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, created_at REAL, body TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS starts (address TEXT, at REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS lines (plan TEXT, at REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS wakes (at REAL, plans INTEGER, messages INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS notes (name TEXT PRIMARY KEY, value TEXT)")
    return db


def allow_start(address: str) -> bool:
    """Count one paid start, unless this address or the whole day is over its limit."""
    now = time.time()
    with connect() as db:
        db.execute("DELETE FROM starts WHERE at < ?", (now - 86400,))
        db.execute("DELETE FROM plans WHERE created_at < ? AND json_extract(body, '$.keep') IS NULL", (now - GUEST_LIFETIME,))
        today = db.execute("SELECT count(*) FROM starts").fetchone()[0]
        recent = db.execute(
            "SELECT count(*) FROM starts WHERE address = ? AND at > ?", (address, now - 3600)
        ).fetchone()[0]
        if today >= STARTS_PER_DAY or recent >= STARTS_PER_HOUR:
            return False
        db.execute("INSERT INTO starts VALUES (?, ?)", (address, now))
        return True


def allow_line(plan_id: str) -> bool:
    """Count one paid line of speech, unless this plan or the whole day is over its limit."""
    now = time.time()
    with connect() as db:
        db.execute("DELETE FROM lines WHERE at < ?", (now - 86400,))
        today = db.execute("SELECT count(*) FROM lines").fetchone()[0]
        used = db.execute("SELECT count(*) FROM lines WHERE plan = ?", (plan_id,)).fetchone()[0]
        if today >= LINES_PER_DAY or used >= LINES_PER_PLAN:
            return False
        db.execute("INSERT INTO lines VALUES (?, ?)", (plan_id, now))
        return True


def create(plan: dict) -> dict:
    plan["id"] = secrets.token_urlsafe(16)
    with connect() as db:
        db.execute("INSERT INTO plans VALUES (?, ?, ?)", (plan["id"], time.time(), json.dumps(plan)))
    return plan


def load(plan_id: str) -> dict | None:
    with connect() as db:
        row = db.execute(
            "SELECT body FROM plans WHERE id = ? AND (created_at > ? OR json_extract(body, '$.keep'))", (plan_id, time.time() - GUEST_LIFETIME)
        ).fetchone()
    return json.loads(row[0]) if row else None


def save(plan: dict) -> None:
    with connect() as db:
        db.execute("UPDATE plans SET body = ? WHERE id = ?", (json.dumps(plan), plan["id"]))


def live_plans() -> list[dict]:
    with connect() as db:
        rows = db.execute(
            "SELECT body FROM plans WHERE created_at > ? OR json_extract(body, '$.keep')", (time.time() - GUEST_LIFETIME,)
        ).fetchall()
    return [json.loads(row[0]) for row in rows]


def kept_plans() -> list[dict]:
    with connect() as db:
        rows = db.execute("SELECT body FROM plans WHERE json_extract(body, '$.keep')").fetchall()
    return [json.loads(row[0]) for row in rows]


def delete(plan_id: str) -> None:
    with connect() as db:
        db.execute("DELETE FROM plans WHERE id = ?", (plan_id,))


def get(name: str) -> str | None:
    with connect() as db:
        row = db.execute("SELECT value FROM notes WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def put(name: str, value: str | None) -> None:
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO notes VALUES (?, ?)", (name, value))


def seen_path() -> Path:
    """Touched on every visit, so an alarm that rings while somebody is here isn't called a wake."""
    DB.parent.mkdir(parents=True, exist_ok=True)
    return DB.with_name("seen")


def add_wake(at: float, plans: int, messages: int) -> None:
    with connect() as db:
        db.execute("INSERT INTO wakes VALUES (?, ?, ?)", (at, plans, messages))


def wakes_today() -> int:
    with connect() as db:
        return db.execute("SELECT count(*) FROM wakes WHERE at > ?", (time.time() - 86400,)).fetchone()[0]


def wake_record() -> dict:
    with connect() as db:
        count, last = db.execute("SELECT count(*), max(at) FROM wakes WHERE plans > 0").fetchone()
    return {"count": count, "last": last}
