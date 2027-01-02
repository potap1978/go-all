"""Partner support. The model can read, only a reviewed human reply has a one-shot proof.

The separate local store contains digests, message IDs and scheduling metadata,
never credentials, conversation bodies, attachments or approval tokens.
"""
import contextlib
import functools
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time

from .. import paths, util
from . import aeza, sessions, tickets_aeza

_STATES = ("open", "solved", "closed")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,31}")
_HASH = re.compile(r"[a-f0-9]{64}")
_DRAFT = re.compile(r"[a-f0-9]{16}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
_ERRORS = ("blocked", "invalid", "unsupported", "disabled", "login_required", "captcha_required", "unavailable",
           "timeout", "layout_changed", "stale", "expired", "unverified", "not_found", "busy")
_PAGE = 20
_TTL = 300


def _path():
    return paths.P("/var/lib/kaskad/partner_tickets.db")


@contextlib.contextmanager
def _db():
    path = _path()
    os.makedirs(os.path.dirname(path), 0o700, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with contextlib.closing(sqlite3.connect(path, timeout=3, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS drafts(
            id TEXT PRIMARY KEY, proof TEXT, revision TEXT, expires INTEGER, state TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS polls(
            profile TEXT PRIMARY KEY, due INTEGER, failures INTEGER, claim TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS threads(
            owner TEXT, ticket TEXT, status TEXT, unread INTEGER, checked INTEGER, baseline INTEGER,
            PRIMARY KEY(owner,ticket))""")
        db.execute("""CREATE TABLE IF NOT EXISTS replies(
            owner TEXT, ticket TEXT, message TEXT, due INTEGER, attempts INTEGER,
            PRIMARY KEY(owner,ticket,message))""")
        yield db
        db.commit()


def _require(condition, code="layout_changed"):
    if not condition:
        raise aeza._Stop(code)


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _backend(provider):
    if provider == "aeza":
        return tickets_aeza
    if provider in ("adminvps", "cloudvps"):
        try:
            from . import web_tickets
            return web_tickets
        except ImportError:
            return None
    return None


def capabilities(provider):
    available = _backend(provider) is not None
    return {"list": available, "read": available, "reply": available}


def _enabled(provider, account_id):
    _require(sessions.valid_profile(provider, account_id) and account_id != "review_guest", "invalid")
    for row in sessions.list_status():
        if row["provider"] == provider and row["account_id"] == account_id:
            _require(row["enabled"], "disabled")
            _require(row["status"] != "expired", "login_required")
            _require(row["status"] != "captcha", "captcha_required")
            break


@contextlib.contextmanager
def _profile(provider, account_id):
    backend = _backend(provider)
    _require(backend, "unsupported")
    _enabled(provider, account_id)
    try:
        with backend.open_profile(provider, account_id) as profile:
            _require(isinstance(profile.owner_id, str) and profile.owner_id.strip())
            yield profile, _digest(provider, account_id, profile.owner_id)
    except (aeza._Stop, ValueError) as exc:
        if exc.args and exc.args[0] in ("login_required", "captcha_required"):
            sessions.record(dict(provider=provider, account_id=account_id, action="session_check",
                                 state="failed", code=exc.args[0]))
        raise


def _public(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (aeza._Stop, ValueError) as exc:
            code = exc.args[0] if exc.args and exc.args[0] in _ERRORS else "layout_changed"
        except TimeoutError:
            code = "timeout"
        except Exception:  # Browser/transport exceptions may include private provider content.
            code = "unavailable"
        return {"ok": False, "code": code}
    return run


def _summary(item):
    _require(isinstance(item, dict) and _matches(_ID, item.get("id")) and item.get("status") in _STATES)
    _require(isinstance(item.get("subject"), str) and item["subject"].strip())
    unread = item.get("unread", 0)
    updated = item.get("updated_at")
    _require(type(unread) is int and unread >= 0 and (updated is None or type(updated) is int))
    return dict(id=item["id"], status=item["status"], subject=item["subject"], unread=unread, updated_at=updated)


def _index(profile, *, web_sync=False):
    items = profile.list_tickets()
    _require(isinstance(items, list))
    rows = [_summary(item) for item in items]
    _require(len({row["id"] for row in rows}) == len(rows))
    if web_sync:
        for row, item in zip(rows, items):
            _require(type(item.get("support_reply")) is bool and row["unread"] in (0, 1))
            row["support_reply"] = item["support_reply"]
    return rows


def _display(text):
    return util.redact(_CONTROL.sub("", text))


@_public
def list_tickets(provider, account_id="default", *, page=1):
    _require(type(page) is int and page >= 1, "invalid")
    with _profile(provider, account_id) as (profile, _):
        items = _index(profile)
        _enabled(provider, account_id)
    if provider == "aeza":
        items.sort(key=lambda item: (_STATES.index(item["status"]), -int(item["id"])))
    start = (page - 1) * _PAGE
    visible = items[start:start + _PAGE]
    from ..ai.store import scrub_secrets
    for item in visible:
        item["subject"] = _display(item["subject"])
    return dict(ok=True, code="ok", items=scrub_secrets(visible), page=page, total=len(items),
                next_page=page + 1 if start + len(visible) < len(items) else None)


def _thread(profile, owner, ticket_id, provider):
    doc = profile.read_ticket(ticket_id)
    _require(isinstance(doc, dict) and isinstance(doc.get("messages"), list))
    ticket = _summary(doc.get("ticket"))
    _require(ticket["id"] == ticket_id)
    messages = []
    guards = {}
    for msg in doc["messages"]:
        _require(isinstance(msg, dict) and _matches(_ID, msg.get("id")) and msg["id"] not in guards)
        _require(msg.get("author") in ("support", "customer") and isinstance(msg.get("text"), str)
                 and type(msg.get("created_at")) is int and type(msg.get("files_count", 0)) is int
                 and msg.get("files_count", 0) >= 0)
        guards[msg["id"]] = msg.get("guard")
        messages.append(dict(id=msg["id"], author=msg["author"], text=msg["text"],
                             created_at=msg["created_at"], files_count=msg.get("files_count", 0)))
    if provider == "aeza":
        messages.sort(key=lambda m: (m["created_at"], int(m["id"])))
    if messages:
        ticket["updated_at"] = messages[-1]["created_at"]
    truncated = doc.get("truncated", False)
    _require(type(truncated) is bool)
    can_reply = not truncated and ticket["status"] == "open" and doc.get("can_reply") is True
    revision = _digest(owner, ticket_id, ticket["subject"], ticket["status"], messages, guards)
    return dict(ok=True, code="ok", ticket=ticket, messages=messages, can_reply=can_reply,
                revision=revision, truncated=truncated)


def _ticket_id(provider, ticket_id):
    _require(_matches(_ID, ticket_id) and (provider != "aeza" or tickets_aeza.valid_id(ticket_id)), "invalid")


@_public
def read_ticket(provider, account_id, ticket_id):
    _ticket_id(provider, ticket_id)
    with _profile(provider, account_id) as (profile, owner):
        doc = _thread(profile, owner, ticket_id, provider)
        _enabled(provider, account_id)
    from ..ai.store import scrub_secrets
    doc["ticket"]["subject"] = _display(doc["ticket"]["subject"])
    for msg in doc["messages"]:
        msg["text"] = _display(msg["text"])
    return scrub_secrets(doc)


def _validate(provider, ticket_id, text, revision, actor, principal):
    _require(actor in ("panel", "telegram") and (principal is None or (
        isinstance(principal, str) and principal.strip() and principal.isprintable())), "blocked")
    _ticket_id(provider, ticket_id)
    _require(_matches(_HASH, revision), "invalid")
    _require(isinstance(text, str) and 3 <= len(text) <= 4096 and len(text.strip()) >= 3
             and not _CONTROL.search(text), "invalid")
    from ..ai.store import scrub_secrets
    _require(scrub_secrets(_display(text)) == text, "blocked")


def _current(profile, owner, provider, account_id, ticket_id, revision):
    doc = _thread(profile, owner, ticket_id, provider)
    _require(doc["revision"] == revision, "stale")
    _require(doc["can_reply"], "blocked")
    _enabled(provider, account_id)
    return doc


@_public
def prepare_reply(provider, account_id, ticket_id, text, *, revision, actor, principal=None):
    _validate(provider, ticket_id, text, revision, actor, principal)
    with _profile(provider, account_id) as (profile, owner):
        doc = _current(profile, owner, provider, account_id, ticket_id, revision)
    draft_id, approval_id = secrets.token_hex(8), secrets.token_hex(32)
    now = int(time.time())
    expires = now + _TTL
    proof = _digest(provider, account_id, ticket_id, text, revision, actor, principal, draft_id, approval_id)
    with _db() as db:
        db.execute("DELETE FROM drafts WHERE expires<=?", (now,))
        db.execute("INSERT INTO drafts VALUES (?,?,?,?,'ready')", (draft_id, proof, revision, expires))
    from ..ai.store import scrub_secrets
    return dict(ok=True, code="review", draft_id=draft_id, approval_id=approval_id, expires_at=expires,
                provider=provider, account_id=account_id, ticket_id=ticket_id, revision=revision, text=text,
                subject=scrub_secrets(_display(doc["ticket"]["subject"])))


def _proof(db, draft_id, proof):
    row = db.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
    _require(row and secrets.compare_digest(row["proof"], proof), "stale")
    _require(row["state"] == "ready", "unverified" if row["state"] == "sending" else "stale")
    _require(row["expires"] > time.time(), "expired")


@_public
def confirm_reply(provider, account_id, ticket_id, text, *, revision, draft_id, approval_id, actor, principal=None):
    """Re-read the thread on the sending session, then persist a single-use claim before any send."""
    _validate(provider, ticket_id, text, revision, actor, principal)
    _require(_matches(_DRAFT, draft_id) and _matches(_HASH, approval_id), "invalid")
    proof = _digest(provider, account_id, ticket_id, text, revision, actor, principal, draft_id, approval_id)
    with _db() as db:
        _proof(db, draft_id, proof)
    with _profile(provider, account_id) as (profile, owner):
        doc = _current(profile, owner, provider, account_id, ticket_id, revision)
        with _db() as db:
            _proof(db, draft_id, proof)
            # A second administrator may have prepared a different reply to this exact revision.
            prior = db.execute("SELECT 1 FROM drafts WHERE revision=? AND state!='ready'", (revision,)).fetchone()
            _require(not prior, "stale")
            db.execute("UPDATE drafts SET state='sending' WHERE id=?", (draft_id,))
        _enabled(provider, account_id)
        try:
            sent = profile.send_reply(ticket_id, text)
            echoed = text if provider == "aeza" else text.strip().replace("\r\n", "\n")
            _require(isinstance(sent, dict) and sent.get("author") == "customer" and sent.get("text") == echoed
                     and _matches(_ID, sent.get("id")) and sent["id"] not in {m["id"] for m in doc["messages"]})
            with _db() as db:
                db.execute("UPDATE drafts SET state='sent' WHERE id=?", (draft_id,))
        except Exception as exc:
            if (isinstance(exc, (aeza._Stop, ValueError)) and exc.args
                    and exc.args[0] in ("login_required", "captcha_required", "stale", "busy")):
                raise
            # Never repeat a provider write after an ambiguous response or a lost local receipt.
            return {"ok": False, "code": "unverified"}
    return {"ok": True, "code": "sent", "message_id": sent["id"]}


def _claim(profiles, now):
    """Select one enabled profile. A lease allows recovery without overlapping workers."""
    with _db() as db:
        for key in profiles:
            db.execute("INSERT OR IGNORE INTO polls VALUES (?,0,0,'')", (key,))
        for row in db.execute("SELECT profile,failures FROM polls WHERE due<=? ORDER BY due,profile", (now,)):
            key = row["profile"]
            if key in profiles:
                token = secrets.token_hex(12)
                db.execute("UPDATE polls SET due=?,claim=? WHERE profile=?", (now + 300, token, key))
                return key, token, row["failures"]
    return None


def _select_threads(owner, items):
    # Persist only the previous support identifiers. Do not infer new messages
    # from local wall-clock dates or mark a provider's conversation as read.
    with _db() as db:
        old = {row["ticket"]: row for row in db.execute("SELECT * FROM threads WHERE owner=?", (owner,))}
        # The empty ID is an inventory marker even for a profile with zero tickets.
        db.execute("INSERT OR IGNORE INTO threads VALUES (?, '', '', 0, 0, 0)", (owner,))
        for item in items:
            db.execute("INSERT OR IGNORE INTO threads VALUES (?,?,?,?,0,?)",
                       (owner, item["id"], item["status"], item["unread"], int(not old)))

    def priority(item):
        row = old.get(item["id"])
        changed = not row or item["status"] != row["status"] or item["unread"] != row["unread"]
        return (not changed, row["checked"] if row else 0, item["status"] != "open", not item["unread"])
    # Bounded work also when a panel has not been opened for a long time.
    return sorted(items, key=priority)[:3]


def _ingest(owner, item, messages, now):
    ticket = item["id"]
    with _db() as db:
        row = db.execute("SELECT baseline FROM threads WHERE owner=? AND ticket=?", (owner, ticket)).fetchone()
        for msg in messages:
            due = now if not row["baseline"] and msg["author"] == "support" else None
            db.execute("INSERT OR IGNORE INTO replies VALUES (?,?,?,?,0)", (owner, ticket, msg["id"], due))
        db.execute("UPDATE threads SET status=?,unread=?,checked=?,baseline=0 WHERE owner=? AND ticket=?",
                   (item["status"], item["unread"], now, owner, ticket))


def _ingest_web(owner, items, now):
    # Opening a WHMCS conversation may mark it read. Watch only list metadata.
    # Match changed last-reply markers, never compare a site's wall clock with ours.
    with _db() as db:
        old = {row["ticket"]: row for row in db.execute("SELECT * FROM threads WHERE owner=?", (owner,))}
        db.execute("INSERT OR IGNORE INTO threads VALUES (?, '', '', 0, 0, 0)", (owner,))
        for item in items:
            ticket, stamp = item["id"], item["updated_at"] or 0
            prior = old.get(ticket)
            answered = int(item["support_reply"] and item["unread"])
            changed = not prior or not prior["unread"] or (stamp and prior["checked"] and stamp != prior["checked"])
            if old and answered and changed:
                # If a theme omits the date, only a new unread transition is observable.
                message = _digest("whmcs", stamp or secrets.token_hex(12))
                db.execute("INSERT OR IGNORE INTO replies VALUES (?,?,?,?,0)", (owner, ticket, message, now))
            db.execute("INSERT OR REPLACE INTO threads VALUES (?,?,?,?,?,0)",
                       (owner, ticket, item["status"], answered, stamp or (prior["checked"] if prior else 0)))


def _sync_aeza(profile, owner, account_id, items, now):
    completed = False
    for item in _select_threads(owner, items):
        _enabled("aeza", account_id)
        try:
            doc = _thread(profile, owner, item["id"], "aeza")
            _require(not doc["truncated"])
        except (aeza._Stop, OSError) as exc:
            if isinstance(exc, aeza._Stop) and exc.args not in (("layout_changed",), ("unavailable",)):
                raise
            # A malformed, missing or unreachable thread must not starve other tickets.
            # Deprioritize it, but retain its baseline and previous message IDs.
            with _db() as db:
                db.execute("UPDATE threads SET status=?,unread=?,checked=? WHERE owner=? AND ticket=?",
                           (item["status"], item["unread"], now, owner, item["id"]))
            if exc.args != ("layout_changed",):
                # Don't add another network request after an outage. Earlier successful
                # reads and their notifications can still be processed in this turn.
                return completed
            continue
        _ingest(owner, item, doc["messages"], now)
        completed = True
    return True


def _deliver(owner, provider, account_id, notify, now):
    # One notice per thread covers a burst of replies. No message content, author name or URL leaves K3.
    with _db() as db:
        row = db.execute("SELECT ticket,attempts FROM replies WHERE owner=? AND due<=? ORDER BY due LIMIT 1",
                         (owner, now)).fetchone()
        if not row:
            return
        ticket, attempts = row["ticket"], row["attempts"]
        due = now + min(3600, 60 * 2 ** min(attempts, 6))
        db.execute("UPDATE replies SET due=?,attempts=? WHERE owner=? AND ticket=? AND due IS NOT NULL",
                   (due, attempts + 1, owner, ticket))
    _enabled(provider, account_id)
    if notify is None:
        from ..bot.handlers_ai import send_provider_ticket_notice
        notify = send_provider_ticket_notice
    if notify(provider, account_id, ticket) is True:
        with _db() as db:
            db.execute("UPDATE replies SET due=NULL WHERE owner=? AND ticket=? AND due=?", (owner, ticket, due))


def maintain(notify=None):
    """One bounded worker turn. Initial history is silent, failures retain the cursor and pending notices."""
    now = int(time.time())
    candidates = {}
    try:
        for row in sessions.list_status():
            provider, account_id = row["provider"], row["account_id"]
            if (row["enabled"] and row["status"] == "active" and account_id != "review_guest"
                    and sessions.valid_profile(provider, account_id) and capabilities(provider)["list"]):
                candidates[_digest(provider, account_id)] = (provider, account_id)
        claim = _claim(candidates, now) if candidates else None
        if not claim:
            return False
    except (OSError, ValueError, sqlite3.Error):
        return False
    key, token, failures = claim
    provider, account_id = candidates[key]
    try:
        complete = True
        with _profile(provider, account_id) as (profile, owner):
            if provider == "aeza":
                complete = _sync_aeza(profile, owner, account_id, _index(profile), now)
            else:
                _ingest_web(owner, _index(profile, web_sync=True), now)
        _deliver(owner, provider, account_id, notify, now)
        failures = 0 if complete else min(6, failures + 1)
    except Exception:  # A transient error must never clear the baseline or end the worker.
        failures = min(6, failures + 1)
    try:
        with _db() as db:
            due = now + min(3600, 60 * 2 ** max(0, failures - 1))
            db.execute("UPDATE polls SET due=?,failures=?,claim='' WHERE profile=? AND claim=?",
                       (due, failures, key, token))
    except (OSError, sqlite3.Error):
        pass  # The lease still expires.
    return True
