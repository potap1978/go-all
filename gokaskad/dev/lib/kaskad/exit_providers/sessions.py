"""Low-frequency profile checks via the existing provider queue, with no credential access."""

import os
import random
import re
import sqlite3
import time

from . import browser, control

PROVIDERS = ("adminvps", "cloudvps", "aeza")
_MAX_PROFILES = 64
_FIELDS = ("provider", "account_id", "status", "last_ok", "checked_at", "next_check", "enabled")


def valid_profile(provider, account_id):
    return (provider in PROVIDERS and isinstance(account_id, str)
            and re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", account_id) is not None)


def _schema(db):
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS provider_sessions (
        provider TEXT, account_id TEXT, status TEXT NOT NULL DEFAULT 'unknown',
        last_ok INTEGER NOT NULL DEFAULT 0, checked_at INTEGER NOT NULL DEFAULT 0,
        next_check INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
        failures INTEGER NOT NULL DEFAULT 0, notified INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(provider, account_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS provider_notice_retry (
        provider TEXT, account_id TEXT, status TEXT, attempts INTEGER, due INTEGER,
        PRIMARY KEY(provider, account_id))""")


def _row(db, key):
    return db.execute("SELECT * FROM provider_sessions WHERE provider=? AND account_id=?", key).fetchone()


def _discover(db, profiles, now):
    free = _MAX_PROFILES - db.execute("SELECT COUNT(*) FROM provider_sessions").fetchone()[0]
    for key in profiles:
        if free <= 0:
            break
        added = db.execute("INSERT OR IGNORE INTO provider_sessions(provider,account_id,next_check) VALUES (?,?,?)",
                           (*key, now))
        free -= added.rowcount


def list_status():
    """Return only public metadata. Visiting the panel never opens a browser or creates a database."""
    if not os.path.isfile(control._path()):
        return []
    with control._db() as db:
        _schema(db)
        rows = db.execute("SELECT * FROM provider_sessions ORDER BY provider, account_id")
        return [dict({k: r[k] for k in _FIELDS}, enabled=bool(r["enabled"]))
                for r in rows if valid_profile(r["provider"], r["account_id"])]


def set_enabled(provider, account_id, enabled):
    """A preference belongs to an existing profile and survives successful manual checks."""
    if not valid_profile(provider, account_id) or type(enabled) is not bool or not os.path.isfile(control._path()):
        return {"ok": False}
    key = (provider, account_id)
    with control._db() as db:
        _schema(db)
        row = _row(db, key)
        if row is None:
            return {"ok": False}
        if bool(row["enabled"]) != enabled:
            db.execute("DELETE FROM provider_notice_retry WHERE provider=? AND account_id=?", key)
            db.execute("UPDATE provider_sessions SET enabled=?, next_check=?, "
                       "status=CASE WHEN status='checking' THEN 'unknown' ELSE status END "
                       "WHERE provider=? AND account_id=?", (enabled, int(time.time()) if enabled else 0, *key))
    return {"ok": True}


def _delay(failures):
    if not failures:
        return random.randint(15 * 60, 25 * 60)
    return min(6 * 3600, 1800 * (2 ** min(4, failures - 1)) + random.randint(0, 300))


def record(job):
    """Observe a finished read, even when initiated manually. Never retain the raw result."""
    if not isinstance(job, dict) or job.get("state") not in ("done", "failed"):
        return
    if job.get("action") not in control.READ and not (
            job.get("action") == "promo" and job.get("code") in ("login_required", "captcha_required")):
        return
    key = (job.get("provider"), job.get("account_id"))
    if not valid_profile(*key) or key[1] == "review_guest":
        return
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    code = job.get("code") or result.get("code")
    success = (job["state"] == "done" and code == "ok" and result.get("authenticated") is True
               and result.get("ok") is True)
    if not success and not os.path.isfile(control._path()):
        return
    now = int(time.time())
    notify = False
    with control._db() as db:
        _schema(db)
        if success:
            _discover(db, [key], now)
        row = _row(db, key)
        if row is None:
            return
        last_ok = row["last_ok"]
        notified = row["notified"]
        failures = 0
        if success:
            db.execute("DELETE FROM provider_notice_retry WHERE provider=? AND account_id=?", key)
            status, last_ok, notified = "active", now, 0
            due = now + _delay(0)
        elif code in ("login_required", "captcha_required"):
            status = "expired" if code == "login_required" else "captcha"
            # Stop polling login challenges. A manual authenticated read restarts the schedule.
            due = 0
            notify = bool(row["enabled"] and not notified)
            notified = int(notified or notify)
        else:
            failures = min(8, row["failures"] + 1)
            status = "error"
            due = 0 if notified else now + _delay(failures)
        db.execute("UPDATE provider_sessions SET status=?, last_ok=?, checked_at=?, next_check=?, "
                   "failures=?, notified=? WHERE provider=? AND account_id=?",
                   (status, last_ok, now, due if row["enabled"] else 0, failures, notified, *key))
        if notify:
            db.execute("INSERT OR IGNORE INTO provider_notice_retry VALUES (?,?,?,0,?)", (*key, status, now))
    if notify:
        _deliver(now, key)


def _deliver(now, key=None):
    """Claim one notice before contacting Telegram. Retry only if no admin received it."""
    with control._db() as db:
        _schema(db)
        if key:
            row = db.execute("SELECT * FROM provider_notice_retry WHERE due<=? AND provider=? AND account_id=?",
                             (now, *key)).fetchone()
        else:
            row = db.execute("SELECT * FROM provider_notice_retry WHERE due<=? ORDER BY due LIMIT 1", (now,)).fetchone()
        if not row:
            return
        key = row["provider"], row["account_id"]
        attempts = row["attempts"]
        status = row["status"]
        db.execute("DELETE FROM provider_notice_retry WHERE provider=? AND account_id=?", key)
    from ..bot.handlers_ai import send_provider_session_notice
    try:
        if send_provider_session_notice(*key, status):
            return
    except (OSError, ValueError, RuntimeError):
        pass
    if attempts < 2:
        with control._db() as db:
            _schema(db)
            current = _row(db, key)
            if current and current["enabled"] and current["notified"] and current["status"] == status:
                db.execute("INSERT OR IGNORE INTO provider_notice_retry VALUES (?,?,?,?,?)",
                           (*key, status, attempts + 1, now + (300, 1800)[attempts]))


def maintain():
    """One worker tick claims at most one due profile. All actual reads run via control.tick()."""
    try:
        known = browser.profiles()
    except (OSError, ValueError, RuntimeError):
        known = []
    from . import aeza
    profiles = [(p["provider"], p["account_id"]) for p in list(known) + aeza.profiles()
                if isinstance(p, dict) and p.get("account_id") != "review_guest"
                and valid_profile(p.get("provider"), p.get("account_id"))]
    if not profiles and not os.path.isfile(control._path()):
        return False
    now = int(time.time())
    _deliver(now)
    with control._db() as db:
        _schema(db)
        _discover(db, profiles, now)
        row = db.execute("SELECT * FROM provider_sessions WHERE enabled=1 AND next_check BETWEEN 1 AND ? "
                         "ORDER BY next_check, provider, account_id LIMIT 1", (now,)).fetchone()
        if row is None:
            return False
        key = row["provider"], row["account_id"]
        if not valid_profile(*key):
            return False
        # Recover after a lost worker without submitting another job every minute.
        db.execute("UPDATE provider_sessions SET status='checking', next_check=? WHERE provider=? AND account_id=?",
                   (now + _delay(0), *key))
    try:
        response = control.ai_request("session_check", *key, source="keepalive")
        if response.get("ok") and response.get("job", {}).get("state") in ("queued", "running"):
            return True
    except (OSError, ValueError, sqlite3.Error):
        pass
    with control._db() as db:
        failures = min(8, row["failures"] + 1)
        db.execute("UPDATE provider_sessions SET status='error', checked_at=?, failures=?, next_check=? "
                   "WHERE provider=? AND account_id=? AND status='checking' AND enabled=1",
                   (now, failures, now + _delay(failures), *key))
    return False
