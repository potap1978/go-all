"""Panel-owned continuation of a supervised exit, independent of open browser tabs."""
from decimal import Decimal
import os
import secrets
import time

from . import billing, browser, control, exit_plan, interactive, pilot

_OPERATIONS = {"trust": ("trust",), "retry_ip": ("ip_wait",), "retry_funding": ("funding",),
               "recover": ("recoverable",), "approve": ("awaiting",), "approve_hourly": ("awaiting",),
               "cancel": ("ready", "login", "running", "choose", "awaiting", "funding", "ip_wait", "trust")}
_NOTIFY = {"awaiting", "trust", "login", "funding", "ip_wait", "review", "recoverable", "failed", "done"}


def get(key=None):
    """A bot process must not reconcile the panel's live worker epoch."""
    if not os.path.isfile(control._path()):
        return None
    with control._db() as db:
        return pilot._latest(db, key)


def review_domain(job):
    """Only a validated single-VPS Pro job can request DNS consent."""
    try:
        opts = exit_plan.options(job)
    except browser._Stop as exc:
        raise ValueError from exc
    domain = opts.get("domain")
    if (domain != job.get("domain") or "domain" in job and not domain or
            job.get("mode", "pro" if domain else "lite") != ("pro" if domain else "lite") or
            domain and opts["count"] != 1):
        raise ValueError
    return domain


def stamp(job):
    return control._digest({k: job.get(k) for k in (
        "job_id", "provider", "account_id", "product", "mode", "domain", "position", "count", "state", "step", "code",
        "expires_at", "approval_id", "api_exit", "quote", "host", "host_key", "paid_risk", "order_id",
        "node_id", "reviewed", "_attempt")})


def submit(key, op, expected):
    """Store only a typed, state-bound request from a private administrator callback."""
    if op not in _OPERATIONS or not control._matches(control._DIGEST, expected):
        return False
    with control._db() as db:
        j = pilot._latest(db)
        now = int(time.time())
        if (not j or j["job_id"] != key or j["state"] not in _OPERATIONS[op] or j.get("_bot_command")
                or j.get("expires_at", now+1) <= now or not secrets.compare_digest(stamp(j), expected)
                or op == "cancel" and j.get("paid_risk") and j["state"] not in ("trust", "ip_wait")
                or op.startswith("approve") and (op == "approve_hourly") != bool(j.get("api_exit"))
                or op in ("approve", "approve_hourly", "trust") and not j.get("approval_id")):
            return False
        if op in ("approve", "approve_hourly"):
            try:
                review_domain(j)
            except (ValueError, TypeError):
                return False
        j["_bot_command"] = {"op": op, "stamp": expected, "until": now+90}
        pilot._save(db, j)
        return True


def _dispatch(j, request):
    op = request["op"]
    if (op not in _OPERATIONS or request["until"] <= time.time() or request["stamp"] != stamp(j)
            or j["state"] not in _OPERATIONS[op]):
        return
    args = dict(op=op, job_id=j["job_id"])
    if op in ("approve", "approve_hourly", "trust"):
        args["approval_id"] = j["approval_id"]
        if op != "trust":
            try:
                domain = review_domain(j)
            except (ValueError, TypeError):
                return
            args.update(ip_consent=True, accept_terms=True)
            if domain:
                args["dns_consent"] = True
            if op == "approve_hourly":
                args["auto_renew"] = True
    return pilot.handle(args, expected=request["stamp"])


def _advance(j, op):
    return pilot.handle(dict(op=op, job_id=j["job_id"]), expected=stamp(j), automatic=True)


def tick():
    if not os.path.isfile(control._path()):
        return
    now = int(time.time())
    with control._db() as db:
        j = pilot._load(db)
        if not j:
            return
        command = j.pop("_bot_command", None)
        state = j["state"]
        if command:
            pilot._save(db, j)
        elif state not in ("login", "ready", "ip_wait", "funding") or not pilot._enabled(db, j):
            return
        elif state == "funding":
            if now < j.get("_balance_due", 0) or j["provider"] not in ("aeza", "adminvps"):
                return
            j["_balance_due"] = now + 60
            pilot._save(db, j)
    # Network, browser and login operations must never hold the SQLite write lock.
    if command:
        return _dispatch(j, command)
    if state == "ip_wait":
        if j.get("next_check") and now >= j["next_check"] and not j.get("_auto_probed"):
            return _advance(j, "retry_ip")
        return
    channel = interactive._current
    if channel and channel.proc.poll() is None and not j.get("api_exit"):
        return
    if state == "funding":
        result = billing.status(dict(provider=j["provider"], account_id=j["account_id"]))
        quote = j["quote"]
        if (result.get("ok") is True and result.get("currency") == quote["currency"] and
                "balance" in result and Decimal(result["balance"]) >= Decimal(quote["price"])):
            # Rebuild an exact quote. Approval and payment are never replayed.
            return _advance(j, "retry_funding")
    elif pilot._signed(j):
        return _advance(j, "resume")
    elif state == "ready":
        with control._db() as db:
            latest = pilot._load(db)
            if latest and stamp(latest) == stamp(j):
                latest.update(state="login", code="login_required")
                pilot._save(db, latest)


def notify():
    # No backfill on upgrade. Do not send a second notice on every poll.
    j = get()
    now = int(time.time())
    if (not j or not j.get("_notify") or j["state"] not in _NOTIFY or j.get("reviewed")
            or j.get("expires_at", now+1) <= now or now-j["updated_at"] > 86400):
        return
    tag = stamp(j)
    if j.get("_notice") == tag or (j.get("_retry_notice") == tag and j.get("_notice_due", 0) > now):
        return
    from ..bot.exit_tasks import send_notice
    sent = send_notice(j)
    with control._db() as db:
        current = pilot._latest(db)
        if current and stamp(current) == tag:
            if sent:
                current["_notice"] = tag
            else:
                current.update(_retry_notice=tag, _notice_due=now+90)
            pilot._save(db, current, touch=False)
