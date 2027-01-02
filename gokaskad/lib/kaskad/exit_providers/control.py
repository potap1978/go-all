"""Panel-owned provider queue. No browser handle, cookie, credential or approval tool in AI."""
import contextlib
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time

from .. import paths
from . import activity, aeza, aeza_adapter, aeza_options, browser
from ..setup import product

READ = ("session_check", "services", "balance", "invoices")
OPTIONS = ("add_ipv4", "dns_a")
WRITE = ("order", "change_ip", "delete") + OPTIONS
# Only reviewed in-process adapters may be registered here. No model-supplied endpoints.
ADAPTERS = {"aeza": aeza_adapter}
PROVIDERS = tuple(x["id"] for x in product.HOSTING if x["id"] in ("adminvps", "cloudvps", "aeza"))
PROMOS = {"adminvps": (), "cloudvps": (), "aeza": ()}
_TTL = 600
_WAKE = threading.Event()


def watch():
    """Lease visual mode for explicit agent reads while a dashboard is watching."""
    # The panel and Telegram bot use separate Python processes on the same host.
    with _db() as db:
        db.execute("INSERT OR REPLACE INTO dashboard(id, since) VALUES (1, ?)", (time.monotonic(),))
    return {"ok": True}



_ID = re.compile(r"[0-9a-f]{16}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MONEY = re.compile(r"(?:0|[1-9][0-9]{0,15})\.[0-9]{2,8}")
_CURRENCY = re.compile(r"[A-Z]{3}")
_PRODUCT = re.compile(r"vps-[1-9][0-9]{0,14}")
MAX_EXACT_COUNT = 2**53 - 1  # Exact integers shared by the provider API and the browser.
_SLUG = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_NODE = re.compile(r"n-[0-9a-f]{8}")
_FINAL = ("done", "cancelled", "expired", "failed", "blocked")


def _path():
    return paths.P("/var/lib/kaskad/exit_providers.db")


@contextlib.contextmanager
def _db():
    path = _path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    db = sqlite3.connect(path, timeout=3, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, state TEXT, due INTEGER, doc TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS dashboard (id INTEGER PRIMARY KEY, since REAL NOT NULL)")
        yield db
        db.commit()
    finally:
        db.close()


def _save(db, j, due=0):
    j.pop("_frames", None)
    if j.get("source") == "keepalive" and j["state"] == "done":
        rows = db.execute("SELECT id,doc FROM jobs WHERE state='done'").fetchall()
        for key, raw in rows:
            prev = json.loads(raw)
            if (prev.get("source") == "keepalive" and prev["provider"] == j["provider"]
                    and prev["account_id"] == j["account_id"]):
                db.execute("DELETE FROM jobs WHERE id=?", (key,))
    db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?)",
               (j["job_id"], j["state"], due, json.dumps(j, separators=(",", ":"))))


def _get(db, key):
    row = db.execute("SELECT doc FROM jobs WHERE id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _profile_enabled(db, job):
    # A paused background profile can still be inspected manually. No new
    # irreversible work starts on it. Poll receipts for work already submitted.
    from . import sessions
    sessions._schema(db)
    row = sessions._row(db, (job["provider"], job["account_id"]))
    return row is None or row["enabled"] == 1


def _digest(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _money(doc):
    return _matches(_MONEY, doc.get("price")) and _matches(_CURRENCY, doc.get("currency"))


def _approval_id(job):
    # Bind the exact admin-visible request, its expiry and the adapter's opaque
    # resource fingerprint. Neither raw binding nor adapter data is persisted.
    fields = ("job_id", "provider", "account_id", "action", "target", "count",
              "price", "currency", "expires_at", "_fingerprint")
    if job.get("action") in OPTIONS:
        fields += ("domain", "ipv4")
    return _digest({key: job.get(key) for key in fields + ("term", "label")})


def _write_adapter(job):
    adapter = ADAPTERS.get(job["provider"])
    if job["action"] in OPTIONS:
        return aeza_options if job["provider"] == "aeza" and adapter is aeza_adapter else None
    if adapter is aeza_adapter and (job["action"] != "order" or not _matches(_PRODUCT, job.get("target"))
                                    or job.get("term") not in aeza._TERMS):
        return None
    return adapter


def _option_valid(job):
    try:
        aeza_options._validate(job)
        return (not job.get("term") and isinstance(job.get("ipv4", ""), str)
                and job["domain"] == job["domain"].lower()
                and job["target"] == job["target"].lower())
    except (aeza._Stop, TypeError, ValueError):
        return False


def _valid_write(job):
    if job.get("action") in OPTIONS:
        return _option_valid(job)
    order = job.get("action") == "order"
    maximum = MAX_EXACT_COUNT if job.get("provider") == "aeza" else 10
    return (job.get("action") in WRITE and job.get("provider") in PROVIDERS
            and _matches(_ID, job.get("job_id")) and _matches(_SLUG, job.get("account_id"))
            and job["account_id"] != "review_guest" and _matches(_SLUG if order else _NODE, job.get("target"))
            and type(job.get("count")) is int and 1 <= job["count"] <= (maximum if order else 1))


def _can_approve(db, job):
    return (_valid_write(job) and _write_adapter(job) is not None
            and _money(job) and type(job.get("expires_at")) is int and time.time() < job["expires_at"]
            and _matches(_DIGEST, job.get("_fingerprint")) and _matches(_DIGEST, job.get("_approval_id"))
            and secrets.compare_digest(job["_approval_id"], _approval_id(job))
            and _profile_enabled(db, job))


def _public(job, admin_db=None):
    out = {k: v for k, v in job.items() if not k.startswith("_") and k not in ("approval_id", "can_approve")}
    if admin_db is not None and job.get("state") == "awaiting":
        out["can_approve"] = _can_approve(admin_db, job)
        if out["can_approve"]:
            out["approval_id"] = job["_approval_id"]
    return out


def _expire(db, now):
    for (raw,) in db.execute("SELECT doc FROM jobs WHERE state IN ('awaiting','approved','running') AND due<=?",
                             (now,)).fetchall():
        j = json.loads(raw)
        if j["state"] == "running":
            # A lost receipt is never a reason to buy twice.
            j.update(state="review" if j["_phase"] in ("approved", "provisioning") else "failed", code="timeout")
        else:
            j.update(state="expired", code="expired")
        _save(db, j)


def live(job_id):
    if not isinstance(job_id, str) or not _ID.fullmatch(job_id) or not os.path.isfile(_path()):
        return {"ok": False, "code": "invalid"}
    with _db() as db:
        _expire(db, int(time.time()))
        j = _get(db, job_id)
        if not j:
            return {"ok": False, "code": "not_found"}
        public = _public(j, db)
    return {"ok": True, "job": public, **activity.snapshot(j)}


def panel_status():
    from . import sessions
    data = overview()
    data["partners"] = [dict(row, families=[4, 6] if row["id"] == "aeza" else [4],
                             promos=list(PROMOS[row["id"]])) for row in product.hosting() if row["id"] in PROVIDERS]
    # Fetch steps only on demand through /live, never as part of the periodic overview.
    for job in data["jobs"]:
        job.pop("events", None)
    from . import interactive
    data["sessions"] = sessions.list_status()
    data["web_sessions"] = interactive.web_sessions()
    from . import aeza_trial
    data["hourly_exits"] = aeza_trial.public()
    return data


def overview(*, admin=True):
    jobs = []
    if os.path.isfile(_path()):
        with _db() as db:
            _expire(db, int(time.time()))
            rows = db.execute("SELECT doc FROM jobs ORDER BY state NOT IN "
                              "('awaiting','review','approved','provisioning','running','queued'), rowid DESC LIMIT 40")
            jobs = [_public(json.loads(raw), db if admin else None) for (raw,) in rows]
    status = browser.status()
    status.setdefault("capabilities", {})["aeza"] = dict(actions=list(aeza.ACTIONS), mode="api", visual=False,
                                                           login=False, registration_external=True,
                                                           order_terms=list(aeza._TERMS) if ADAPTERS.get("aeza") else [])
    return {"ok": True, "providers": list(PROVIDERS), "browser": status, "jobs": jobs,
            "api": sorted(set(ADAPTERS) | {"aeza"})}


def ai_request(action, provider="adminvps", account_id="default", count=1, target="", job_id="", lang="ru",
               *, source="ai", visual=False, term=None, domain="", ipv4=""):
    """The only entry point for the agent. Even a draft cannot select an arbitrary URL or command."""
    if not all(isinstance(x, str) for x in (action, provider, account_id, target, job_id)):
        return {"ok": False, "code": "invalid"}
    if source not in ("ai", "panel", "keepalive") or type(visual) is not bool or (visual and source != "panel"):
        return {"ok": False, "code": "invalid"}
    if not isinstance(domain, str) or not isinstance(ipv4, str) or (action not in OPTIONS and (domain or ipv4)):
        return {"ok": False, "code": "invalid"}
    vps = provider == "aeza" and action == "order"
    if term is not None and (not vps or term not in aeza._TERMS):
        return {"ok": False, "code": "invalid"}
    if (provider not in PROVIDERS or not _SLUG.fullmatch(account_id) or type(count) is not int
            or not 1 <= count <= (MAX_EXACT_COUNT if vps else 10) or (action != "order" and count != 1)):
        return {"ok": False, "code": "invalid"}
    if source == "keepalive" and action != "session_check":
        return {"ok": False, "code": "invalid"}
    if action == "status":
        if not job_id:
            return overview(admin=source == "panel")
        if not _ID.fullmatch(job_id):
            return {"ok": False, "code": "invalid"}
        with _db() as db:
            _expire(db, int(time.time()))
            j = _get(db, job_id)
            return {"ok": True, "job": _public(j, db if source == "panel" else None)} if j else {
                "ok": False, "code": "not_found"}
    is_promo = (action == "promo" and source == "panel" and target in PROMOS[provider])
    if ((action not in READ + WRITE and not is_promo) or job_id or (action in READ and target)
            or (action in WRITE and account_id == "review_guest")
            or (action == "order" and not _SLUG.fullmatch(target))
            or (action in ("delete", "change_ip") and not _NODE.fullmatch(target))):
        return {"ok": False, "code": "invalid"}
    now = int(time.time())
    spec = dict(action=action, provider=provider, account_id=account_id, target=target, count=count)
    if vps:
        spec["term"] = term or "hour"
    if action in OPTIONS:
        if not target.isascii() or not domain.isascii():
            return {"ok": False, "code": "invalid"}
        spec.update(target=target.lower(), domain=domain.lower(), ipv4=ipv4)
        if visual or not _option_valid(dict(spec, job_id="0" * 16)):
            return {"ok": False, "code": "invalid"}
    with _db() as db:
        _expire(db, now)
        if action in WRITE and not _profile_enabled(db, spec):
            return {"ok": False, "code": "disabled"}
        if provider == "aeza":
            visual = False
        elif source == "ai" and action in READ:
            lease = db.execute("SELECT since FROM dashboard WHERE id=1").fetchone()
            if lease and 0 <= time.monotonic() - lease[0] < 18:
                visual = bool(browser.status().get("capabilities", {}).get(provider, {}).get("visual", False))
        rows = db.execute("SELECT doc FROM jobs WHERE state NOT IN (?,?,?,?,?)", _FINAL).fetchall()
        for (raw,) in rows:
            active = json.loads(raw)
            if all(active.get(k) == v for k, v in spec.items()):
                if action in READ and source != "keepalive" and (
                        active.get("source") == "keepalive" or (visual and not active.get("visual"))):
                    if active["state"] != "queued":
                        continue  # A started background job cannot switch its driver.
                    active.update(source=source, visual=bool(visual or active.get("visual")))
                    _save(db, active)
                return {"ok": True, "code": "pending", "job": _public(active, db if source == "panel" else None)}
        if len(rows) >= 32:
            return {"ok": False, "code": "busy"}
        db.execute("DELETE FROM jobs WHERE id IN (SELECT id FROM jobs WHERE state IN (?,?,?,?,?) "
                   "ORDER BY rowid DESC LIMIT -1 OFFSET 200)", _FINAL)
        j = dict(spec, source=source, visual=visual or is_promo, job_id=secrets.token_hex(8),
                 state="queued", code="pending", result={}, price="",
                 currency="", created_at=now, expires_at=0)
        activity.observe(j, {"step": "queued"})
        if action in READ and provider == "aeza":
            if action not in aeza.ACTIONS:
                j.update(state="blocked", code="unsupported")
                activity.observe(j, {"step": "finished"})
        if action in WRITE and _write_adapter(j) is None:
            j.update(state="blocked", code="adapter_required")
            activity.observe(j, {"step": "finished"})
        _save(db, j)
    _WAKE.set()
    return {"ok": j["state"] != "blocked", "code": j["code"], "job": _public(j)}


def decide(job_id, approve, actor="panel", *, approval_id=None):
    if (not isinstance(job_id, str) or not _ID.fullmatch(job_id) or type(approve) is not bool
            or actor not in ("panel", "telegram") or (approve and not _matches(_DIGEST, approval_id))):
        return {"ok": False, "code": "invalid"}
    with _db() as db:
        _expire(db, int(time.time()))
        j = _get(db, job_id)
        if not j or j["state"] != "awaiting" or j["action"] not in WRITE:
            return {"ok": False, "code": "stale"}
        if approve:
            if not _can_approve(db, j) or not secrets.compare_digest(approval_id, j["_approval_id"]):
                return {"ok": False, "code": "stale"}
            j["_approved_id"] = approval_id
        j.update(state="approved" if approve else "cancelled", actor=actor, decided_at=int(time.time()),
                 code="pending" if approve else "cancelled")
        activity.observe(j, {"step": "decision"})
        _save(db, j, j["expires_at"] if approve else 0)
    _WAKE.set()
    return {"ok": True, "code": j["code"], "job": _public(j)}


def _quote(adapter, j):
    # The adapter resolves a configured template or a bound node. A quote covers the full basket.
    q = adapter.quote(_public(j))
    fields = {"price", "currency", "binding"}
    if adapter is aeza_adapter or adapter is aeza_options:
        fields.add("label")
    if not isinstance(q, dict) or set(q) != fields or not _money(q):
        return None
    binding = q["binding"]
    if (not isinstance(binding, str) or not 1 <= len(binding) <= 4096
            or binding != binding.strip() or not binding.isprintable()):
        return None
    out = {"price": q["price"], "currency": q["currency"], "_fingerprint": _digest(q)}
    if "label" in q:
        if not isinstance(q["label"], str) or not q["label"].strip() or not q["label"].isprintable():
            return None
        out["label"] = q["label"]
    return out


def _run(j):
    if j["provider"] not in PROVIDERS:
        j.update(state="blocked", code="blocked")
        return
    def watch(event):
        if event.get("step") == "screen":
            from . import viewport
            viewport.publish("read", j["job_id"], event)
        else:
            activity.observe(j, event)
    if j["action"] == "promo":
        from . import promo
        if j.get("source") != "panel" or j["target"] not in PROMOS[j["provider"]]:
            j.update(state="blocked", code="blocked")
            return
        result = promo.run(j["provider"], j["account_id"], j["target"], watch)
        j.update(state="done" if result["ok"] else "failed", code=result["code"], result=result)
        return
    adapter = ADAPTERS.get(j["provider"])
    if j["action"] in READ:
        if j["provider"] == "aeza":
            result = browser._public(aeza.run(j["account_id"], j["action"], observe=watch), j["action"])
        elif adapter:
            result = browser._public(adapter.read(_public(j)), j["action"])
        else:
            result = browser.run(j["provider"], j["account_id"], j["action"],
                                 observe=watch, visual=bool(j.get("visual")))
        j.update(state="done" if result["ok"] else "failed", code=result["code"], result=result)
        return
    if not _valid_write(j) or j.get("_phase") not in ("queued", "approved", "provisioning"):
        j.update(state="blocked", code="invalid")
        return
    adapter = _write_adapter(j)
    if adapter is None:
        j.update(state="review" if j["_phase"] == "provisioning" else "blocked", code="adapter_required")
        return
    if j["_phase"] == "approved" and (adapter is aeza_adapter or adapter is aeza_options):
        # Aeza refreshes the offer and checks the recorded decision using the
        # same account that will submit the order. No provider-side retry.
        receipt = adapter.execute(_public(j), j["_fingerprint"])
    elif j["_phase"] != "provisioning":
        try:
            q = _quote(adapter, j)
        except aeza._Stop as err:
            reason = err.args[0] if err.args else ""
            known = ("login_required", "unavailable", "blocked", "not_available", "disabled", "payment_required")
            j.update(state="blocked", code=reason if reason in known else "quote_required")
            return
        if not q:
            j.update(state="blocked", code="quote_required")
            return
        now = int(time.time())
        if j["_phase"] == "queued":
            j.update(q, state="awaiting", code="confirmation", expires_at=now + _TTL)
            j["_approval_id"] = _approval_id(j)
            return
        # A price refresh can take time. Check the exact accepted request again
        # after the external read, including a concurrent pause or lost lease.
        with _db() as db:
            saved = _get(db, j["job_id"])
            if (not saved or saved.get("state") != "running" or saved.get("_phase") != "approved"
                    or ADAPTERS.get(j["provider"]) is not adapter or not _can_approve(db, saved)
                    or saved.get("_approved_id") != saved["_approval_id"]
                    or saved["_approval_id"] != j.get("_approved_id")
                    or not _can_approve(db, j) or any(q[k] != j[k] for k in q)):
                j.update(state="expired", code="quote_changed")
                return
        # execute must enforce the binding and the full amount atomically and use job_id for idempotency.
        receipt = adapter.execute(_public(j), q["_fingerprint"])
        j["_deadline"] = now + 1800
    else:
        if int(time.time()) > j["_deadline"]:
            j.update(state="review", code="timeout")
            return
        receipt = adapter.poll(_public(j))
    if receipt == "provisioning":
        j.update(state="provisioning", code="pending")
    elif receipt == "payment_required":
        j.update(state="blocked", code="payment_required")
    elif receipt == "ordered" and adapter is aeza_adapter:
        j.update(state="done", code="ordered")  # Billing verified. The exit is not yet provisioned.
    elif adapter is aeza_options and receipt == {"dns_a": "dns_updated", "add_ipv4": "ipv4_added"}.get(j["action"]):
        j.update(state="done", code=receipt)
    elif receipt == "quote_changed":
        j.update(state="expired", code="quote_changed")
    elif receipt == "verified":
        # For an order, verification includes installation, node binding and the exit health check.
        j.update(state="done", code="ok")
    else:
        j.update(state="review", code="unverified")


def wait_read(response, seconds=7):
    """Return fast checks inline in chat. A slow browser continues on the panel worker."""
    j = response.get("job") or {}
    if j.get("action") not in READ or j.get("state") not in ("queued", "running"):
        return response
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(0.2)
        with _db() as db:
            current = _get(db, j["job_id"])
        if not current:
            break
        response = {"ok": True, "code": current["code"], "job": _public(current)}
        if current["state"] not in ("queued", "running"):
            break
    return response


def _notify(j):
    if j["action"] not in WRITE or (j["state"] not in ("awaiting", "review", "done")
                                    and j["code"] != "payment_required"):
        return
    try:
        from ..bot.handlers_ai import send_provider_notice
        send_provider_notice(_public(j))
    except Exception:
        # Delivery is best-effort. The irreversible request must never be retried on a bot error.
        pass


def tick():
    if not os.path.isfile(_path()):
        return False
    now = int(time.time())
    with _db() as db:
        _expire(db, now)
        row = db.execute("SELECT doc FROM jobs WHERE state IN ('queued','approved') OR "
                         "(state='provisioning' AND due<=?) ORDER BY state!='approved',rowid LIMIT 1", (now,)).fetchone()
        if not row:
            return False
        j = json.loads(row[0])
        if j.get("source") == "keepalive":
            if not _profile_enabled(db, j):
                j.update(state="cancelled", code="cancelled")
                activity.observe(j, {"step": "finished"})
                _save(db, j)
                return True
        if j.get("action") in WRITE and j["state"] != "provisioning":
            if not _valid_write(j) or not _profile_enabled(db, j):
                j.update(state="blocked", code="disabled" if _valid_write(j) else "invalid")
            elif _write_adapter(j) is None:
                j.update(state="blocked", code="adapter_required")
            elif j["state"] == "approved" and (
                    not _can_approve(db, j) or j.get("_approved_id") != j["_approval_id"]):
                j.update(state="expired", code="quote_changed")
            if j["state"] in _FINAL:
                activity.observe(j, {"step": "finished"})
                _save(db, j)
                return True
        j.update(_phase=j["state"], state="running")
        activity.observe(j, {"step": "started"})
        _save(db, j, now + 120)
    try:
        _run(j)
    except Exception:
        # Never put driver exception text (can contain cookies or billing data) in the job ledger.
        j.update(state="review" if j["_phase"] in ("approved", "provisioning") else "failed", code="unverified")
    from . import viewport
    viewport.clear("read", j["job_id"])
    activity.observe(j, {"step": "quote" if j["state"] == "awaiting" else "finished"})
    with _db() as db:
        saved = _get(db, j["job_id"])
        if saved and saved["state"] == "running":
            if saved.get("_attempted"):
                j["_attempted"] = True
            due = int(time.time()) + 20 if j["state"] == "provisioning" else j["expires_at"]
            _save(db, j, due)
        else:
            return True
    if j["action"] in READ or (j["action"] == "promo" and j["code"] in ("login_required", "captcha_required")):
        from . import sessions
        sessions.record(_public(j))
    _notify(j)
    return True


def start_worker(stop):
    def trials():
        from . import aeza_trial
        while not stop.is_set():
            try:
                aeza_trial.maintain()
            except Exception:
                pass
            stop.wait(60)

    def inbox():
        # Support websites can take a while. Never leave an approved job
        # waiting behind an inbox fetch or a Telegram network timeout.
        from . import tickets
        while not stop.is_set():
            try:
                tickets.maintain()
            except Exception:
                pass
            stop.wait(60)

    def run_pilot(task, delay):
        while not stop.is_set():
            try:
                task()
            except Exception:
                # Transient network/DB failure must not stop other provider workers.
                pass
            stop.wait(delay)

    def loop():
        from . import sessions, exit_tasks
        try:
            from . import pilot
            pilot.recover_pending()
        except Exception:
            pass  # A failed restore must not block session checks.
        for action, delay in ((exit_tasks.tick, 3), (exit_tasks.notify, 6)):
            threading.Thread(target=run_pilot, args=(action, delay),
                             name="k3-pilot-"+action.__name__, daemon=True).start()
        due = 0
        while not stop.is_set():
            try:
                if time.monotonic() >= due:
                    due = time.monotonic() + 60
                    sessions.maintain()
                if tick():
                    continue
            except Exception:  # a transient worker error must not stop all future checks
                pass
            _WAKE.wait(5)
            _WAKE.clear()
    threading.Thread(target=loop, name="kaskad-providers", daemon=True).start()
    threading.Thread(target=trials, name="k3-hourly-exits", daemon=True).start()
    threading.Thread(target=inbox, name="kaskad-ticket-inbox", daemon=True).start()
