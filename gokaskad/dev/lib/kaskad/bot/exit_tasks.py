"""Private Telegram review of a panel-owned exit. No operator tools or worker calls."""
from decimal import Decimal, ROUND_HALF_UP
import ipaddress
import re
import secrets
import sqlite3
import threading
import time

from ..exit_providers import control, exit_tasks as backend
from ..i18n import tr
from . import handlers_ai as ai
from .telegram import h, inline

_NOTICES = ("awaiting", "trust", "login", "funding", "ip_wait", "review", "recoverable", "failed", "done")
_ACTIVE = ("ready", "running", "choose", "awaiting", "trust", "login", "funding", "ip_wait")
_STEPS = ("catalog", "configure", "cart", "order", "provision", "access", "ip_check", "dns", "ssh", "install", "bind", "check")
_DNS_STOPS = ("dns_conflict", "dns_unavailable", "dns_pending")
_PRO_PRODUCTS = {"goamnezia": "goAmnezia Pro", "govless": "goVLESS Pro"}
_PRODUCTS = {"goamnezia": "goAmnezia Pro Lite", "govless": "goVLESS Lite"}
_NAMES = {"aeza": "Aeza", "adminvps": "AdminVPS", "cloudvps": "CloudVPS.by"}
_REVIEWS = {}
_LOCK = threading.Lock()
_TTL = 90
_ERRORS = (OSError, KeyError, TypeError, ValueError, RuntimeError, sqlite3.Error, OverflowError)


def _t(lang, key, **fields):
    return tr("ai.tg.exit." + key, lang, **fields)


def _valid(job, key=None):
    return (isinstance(job, dict) and control._matches(control._ID, job.get("job_id"))
            and (key is None or key == job["job_id"])
            and job.get("state") in _NOTICES + _ACTIVE + ("cancelled",)
            and job.get("provider") in _NAMES and ai._provider_profile(job)
            and job.get("account_id") != "review_guest")


def send_notice(job, api=None, cfg=None, lang=None):
    """Only a public provider name, a status and an opaque link may leave here."""
    try:
        if not _valid(job) or job["state"] not in _NOTICES:
            return False
        lang = lang or ai.server_lang()
        text = _t(lang, "notice", provider=_NAMES[job["provider"]], state=_t(lang, "state." + job["state"]))
        markup = inline([[(_t(lang, "open"), "prov:exit:" + job["job_id"])]])
        return ai._send_provider_message(text, markup, api, cfg)
    except _ERRORS:
        return False


def forget(ctx):
    with _LOCK:
        return _REVIEWS.pop((ctx.chat_id, ctx.message_id), None)


def _money(q, field):
    value = q.get(field)
    if not control._matches(control._MONEY, value) or Decimal(value) <= 0:
        raise ValueError
    return value + " " + q["currency"]


def _offer(job, lang):
    q = job["quote"]
    label = q["label"]
    hourly = job.get("api_exit") is True
    if (not isinstance(label, str) or not label.isprintable() or not 1 <= len(label) <= 160
            or any(c in label for c in "<>@") or q["currency"] not in ("RUB", "USD", "BYN", "EUR")
            or q["term"] != ("hour" if hourly else "month") or hourly != (job["provider"] == "aeza")):
        raise ValueError
    price = _money(q, "price")
    lines = [_t(lang, "plan", label=h(label))]
    if job["state"] == "funding":
        # This price may be the unmodified plan before a coupon or renewal was verified.
        lines.append(_t(lang, "fund_hour" if hourly else "fund_month", price=price))
        return lines, None
    name = q.get("name")
    if (not isinstance(name, str) or name != job.get("name") or q.get("os") != "Ubuntu 24.04"
            or (name != "k3-" + job["job_id"] if hourly else not re.fullmatch(r"k3-[0-9a-f]{12}\.example\.com", name))):
        raise ValueError
    lines.append("<code>%s</code> · Ubuntu 24.04" % h(name))
    if hourly:
        renewal, estimate = _money(q, "renewal"), _money(q, "estimate")
        if Decimal(q["estimate"]) != Decimal(q["price"]) + 71 * Decimal(q["renewal"]):
            raise ValueError
        lines.append(_t(lang, "hour", price=price, renewal=renewal, estimate=estimate))
    else:
        promo = q.get("promo", "unavailable")
        if promo not in ("applied", "rejected", "unavailable"):
            raise ValueError
        renewal = _money(q, "renewal") if "renewal" in q else price
        if promo == "applied":
            due = (Decimal(q["renewal"]) * Decimal("0.40")).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            if due != Decimal(q["price"]) or due >= Decimal(q["renewal"]):
                raise ValueError
        elif renewal != price:
            raise ValueError
        lines += [_t(lang, "month", price=price, renewal=renewal), _t(lang, "promo." + promo)]
    return lines, price


def _host(job):
    ip = ipaddress.IPv4Address(job["host"])
    if str(ip) != job["host"] or not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ValueError
    return str(ip)


def _details(job, lang):
    state = job["state"]
    number, count = job.get("position", 1), job.get("count", 1)
    if type(number) is not int or type(count) is not int or not 1 <= number <= count <= control.MAX_EXACT_COUNT:
        raise ValueError
    domain = backend.review_domain(job)
    products = _PRO_PRODUCTS if domain else _PRODUCTS
    lines = [_t(lang, "head", number=number, count=count, provider=_NAMES[job["provider"]],
                account=h(job.get("account_id", "default")), state=_t(lang, "state." + state)),
             _t(lang, "product", product=products[job.get("product", "goamnezia")])]
    if domain:
        lines.append(_t(lang, "domain", domain=h(domain)))
        if job.get("code") in _DNS_STOPS:
            if not job.get("paid_risk") or not job.get("order_id"):
                raise ValueError
            lines.append(_t(lang, job["code"]))
            lines.append(_t(lang, "record", domain=h(domain), host=_host(job)))
    if state == "running" and job.get("step") in _STEPS:
        lines.append(_t(lang, "step." + job["step"]))
    if state == "done":
        for flag in ("goinstall_ok", "shield_ok", "traffic_ok"):
            lines.append(_t(lang, flag, value=_t(lang, "verified" if job.get(flag) is True else "unchecked")))
    price = None
    if state == "awaiting" or job.get("quote"):
        details, price = _offer(job, lang)
        lines.extend([""] + details)
    actions = []
    if state in ("awaiting", "trust"):
        if not control._matches(control._DIGEST, job.get("approval_id")):
            raise ValueError
        if state == "awaiting":
            if job.get("paid_risk"):
                raise ValueError
            lines.extend(["", _t(lang, "terms"), _t(lang, "consent")])
            if domain:
                lines.extend(["", _t(lang, "dns_consent"), _t(lang, "dns_" + job["provider"])])
            actions.append(("approve_hourly" if job.get("api_exit") else "approve", _t(lang, "approve", price=price)))
        else:
            fp = job["host_key"]
            if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", fp):
                raise ValueError
            lines.append("\n" + _t(lang, "verify", host=_host(job), fingerprint=h(fp)))
            actions.append(("trust", _t(lang, "trust")))
    elif state == "funding":
        lines.append("\n" + _t(lang, "deposit"))
        actions.append(("retry_funding", _t(lang, "retry_funding")))
    elif state == "ip_wait":
        lines.append("\n" + _t(lang, "consent"))
        actions.append(("retry_ip", _t(lang, "retry_ip")))
    elif state == "recoverable" and not job.get("reviewed"):
        lines.append("\n" + _t(lang, "recheck" if job.get("node_id") else "recover_info"))
        actions.append(("recover", _t(lang, "recover")))
    elif state == "login":
        lines.append(_t(lang, "login"))
    elif state in ("failed", "review"):
        lines.append(_t(lang, "uncertain" if job.get("paid_risk") or state == "review" else "inspect"))
    if state in _ACTIVE and (not job.get("paid_risk") or state in ("trust", "ip_wait")):
        if state in ("trust", "ip_wait"):
            lines.append(_t(lang, "paid"))
        actions.append(("cancel", _t(lang, "cancel")))
    return lines, actions


def _render(ctx, job, lang):
    key = job["job_id"]
    lines, actions = _details(job, lang)
    rows = []
    if job.get("_bot_command"):
        lines.append(_t(lang, "sent"))
    elif job["state"] in _ACTIVE and job.get("expires_at", 0) <= time.time():
        lines.append(ai._provider_text(lang, "stale"))
    elif actions:
        # Keep action and revision on the server. Even the digest is never in Telegram.
        expires = min(job.get("expires_at", time.time() + _TTL), time.time() + _TTL)
        deadline = time.monotonic() + expires - time.time()
        stamp = backend.stamp(job)
        permits = {}
        for op, title in actions:
            nonce = secrets.token_hex(12)
            permits[nonce] = op
            rows.append([(title, "prov:exit:%s:%s" % (key, nonce))])
        lines.append("\n" + ai._provider_text(lang, "expires", expires=time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(expires))))
        with _LOCK:
            if len(_REVIEWS) >= 128:
                _REVIEWS.pop(next(iter(_REVIEWS)))
            _REVIEWS[ctx.chat_id, ctx.message_id] = (key, stamp, deadline, permits)
    if job["state"] == "done" and control._matches(control._ID, job.get("next_id")):
        rows.append([(_t(lang, "next"), "prov:exit:" + job["next_id"])])
    rows.append([(ai._provider_text(lang, "refresh"), "prov:exit:" + key),
                 (ai._provider_text(lang, "back"), "prov:list:0")])
    return ctx.reply("\n".join(lines), markup=inline(rows), preview=False)


def route(ctx, data):
    if (not ai._provider_admin(ctx) or type(getattr(ctx, "message_id", None)) is not int
            or ctx.message_id <= 0 or not isinstance(data, str)):
        return None
    match = re.fullmatch(r"prov:exit(?::([0-9a-f]{16})(?::([0-9a-f]{24}))?)?", data)
    if not match:
        return None
    lang = ai._ctx_lang(ctx)
    key, nonce = match.groups()
    review = forget(ctx)
    status = ai._provider_text(lang, "stale")
    try:
        job = backend.get(key)
        if _valid(job, key):
            if not nonce:
                return _render(ctx, job, lang)
            if review:
                saved, stamp, deadline, permits = review
                op = permits.get(nonce)
                if (op and saved == key and deadline > time.monotonic() and not job.get("_bot_command")
                        and secrets.compare_digest(stamp, backend.stamp(job)) and backend.submit(key, op, stamp) is True):
                    status = _t(lang, "sent")
        elif not key:
            status = _t(lang, "empty")
    except _ERRORS:
        status = ai._provider_text(lang, "failed")
    rows = [[(ai._provider_text(lang, "refresh"), "prov:exit" + (":" + key if key else "")),
             (ai._provider_text(lang, "back"), "prov:list:0")]]
    return ctx.reply(status, markup=inline(rows), preview=False)
