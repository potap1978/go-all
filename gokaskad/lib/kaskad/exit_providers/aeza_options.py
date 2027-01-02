"""Aeza v2 additional IPv4 and DNS A records. No domain registration or deletion.

Only a queue-approved write can claim one mutation attempt. Source for the DTOs:
https://my.aeza.net/api/v2/docs/swagger-ui-init.js (01393f02).
"""
import contextlib
from decimal import Decimal
import ipaddress
import json
import re
import secrets
import sys
import time

from . import aeza, aeza_adapter as core, control


_HOST_PART = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_ID = re.compile(r"[1-9][0-9]{0,14}")
_DENIALS = ("disabled", "blocked", "not_available", "login_required", "unavailable")


def _host(value):
    core._expect(isinstance(value, str) and value.isascii() and len(value) <= 253, "invalid")
    parts = value.lower().split(".")
    core._expect(len(parts) > 1 and all(_HOST_PART.fullmatch(s) for s in parts)
                 and not parts[-1].isdigit(), "invalid")
    return ".".join(parts)


def _address(value):
    try:
        if isinstance(value, str):
            address = ipaddress.IPv4Address(value)
            if not address.is_multicast and not address.is_unspecified and str(address) == value:
                return value
    except ValueError:
        pass
    raise aeza._Stop("invalid")


def _ip(value):
    # An existing record might be private. A new exit target must be public.
    address = ipaddress.IPv4Address(_address(value))
    core._expect(address.is_global and not address.is_reserved, "invalid")
    return value


def _rows(data):
    rows, total = data.get("items"), data.get("total")
    core._expect(type(total) is int and isinstance(rows, list) and len(rows) == total)
    return [core._object(row) for row in rows]


def _pages(get, path):
    # Detect truncation and movement between pages before deciding a name is free.
    items = []
    seen = set()
    total = None
    deadline = time.monotonic() + 30
    while total is None or len(items) < total:
        core._expect(time.monotonic() < deadline, "unavailable")
        suffix = "&offset=%d" % len(items) if items else ""
        data = get(path + "?limit=50" + suffix)
        if total is None:
            total = data.get("total")
        rows = data.get("items")
        core._expect(type(total) is int and 0 <= total <= 100000 and data.get("total") == total
                     and isinstance(rows, list) and len(rows) == min(total - len(items), 50))
        for item in rows:
            ident = core._object(item).get("id")
            core._expect(core._id(ident) and ident not in seen)
            seen.add(ident)
            items.append(item)
    return items


def hour_limits(account_id):
    """Show provider-supplied counters without assuming available is a remaining quota."""
    def read(get, _account):
        items = []
        for row in _rows(get(aeza._LIMITS)):
            terms = row.get("paymentTerms")
            core._expect(isinstance(terms, list))
            if "hour" not in terms:
                continue
            groups, available, used = row.get("groupIds"), row.get("available"), row.get("used")
            core._expect(isinstance(groups, list) and all(core._id(x) for x in groups)
                         and type(available) is int and type(used) is int and used >= 0)
            items.append({"group_ids": groups, "available": available, "used": used})
        return {"ok": True, "code": "ok", "items": items}
    return core._with_account(account_id, read)


def ipv4_choices(account_id):
    """Service selection only. Check service ownership again on both quotes."""
    def read(get, _account):
        items = []
        for service in _pages(get, "/api/v2/services"):
            if service.get("typeSlug") != "vps" or service.get("status") != "active":
                continue
            name = service.get("productName")
            core._expect(isinstance(name, str) and name.strip())
            items.append({"id": str(service["id"]), "name": name if core._LABEL.fullmatch(name) else "VPS"})
        return {"ok": True, "code": "ok", "items": items, "truncated": False}
    return core._with_account(account_id, read)


def _zones(get):
    zones = {}
    for item in _pages(get, "/api/v2/domains"):
        if item.get("status") != "active":
            continue
        name = _host(item.get("name"))
        core._expect(name not in zones)
        zones[name] = item["id"]
    return zones


def domain_choices(account_id):
    def read(get, _account):
        return {"ok": True, "code": "ok", "truncated": False,
                "items": [{"id": name, "name": name} for name in sorted(_zones(get))]}
    return core._with_account(account_id, read)


def _records(get, target):
    zone = _zones(get).get(target)
    core._expect(zone is not None, "not_available")
    return zone, _pages(get, "/api/v2/domains/%d/records" % zone)


def _owner(row, zone):
    name = row.get("name")
    core._expect(isinstance(name, str) and name.isascii())
    name = name.lower().rstrip(".")
    if name in ("", "@", zone):
        return zone
    return name if name.endswith("." + zone) else name + "." + zone


def records(account_id, target):
    """List A records only. TXT values, notes and verification tokens never leave this module."""
    try:
        name = _host(target)
    except aeza._Stop:
        return {"ok": False, "code": "invalid"}

    def read(get, _account):
        _, rows = _records(get, name)
        items = []
        for row in rows:
            if row.get("type") != "A" or row.get("isEnabled") is not True:
                continue
            owner = _owner(row, name)
            if owner.startswith("*."):
                continue
            ttl = row.get("ttl")
            core._expect(type(ttl) is int and ttl >= 0)
            label = "%s → %s (TTL %s)" % (_host(owner), _address(row.get("content")), ttl)
            items.append({"id": str(row["id"]), "name": label})
        return {"ok": True, "code": "ok", "items": items, "truncated": False}
    return core._with_account(account_id, read)


def _send(key, method, path, body, expected):
    # No generic proxy or redirection. Paths and request bodies are constructed below.
    allowed = ((method == "POST" and expected == 200 and (path == "/api/v2/domains/check"
                or re.fullmatch(r"/api/v2/services/[1-9][0-9]{0,14}/networks/ipv4", path)))
               or (method == "POST" and expected == 201
                   and re.fullmatch(r"/api/v2/domains/[1-9][0-9]{0,14}/records", path))
               or (method == "PATCH" and expected == 200
                   and re.fullmatch(r"/api/v2/domains/[1-9][0-9]{0,14}/records/[1-9][0-9]{0,14}", path)))
    core._expect(allowed, "blocked")
    headers = aeza._headers(key)
    headers["Content-Type"] = "application/json"
    with contextlib.closing(aeza._connect()) as conn:
        conn.request(method, path, body=json.dumps(body, separators=(",", ":")).encode(), headers=headers)
        return core._object(aeza._response(conn, aeza._MAX_REPLY, expected=expected))


def domain_check(account_id, target):
    """Probe availability, not registration. Unreported availability stays unknown."""
    try:
        name = _host(target)
    except aeza._Stop:
        return {"ok": False, "code": "invalid"}

    def read(_get, account, key):
        core._enabled(account_id)
        result = _send(key, "POST", "/api/v2/domains/check", {"name": name}, 200)
        rows = result.get("items")
        core._expect(isinstance(rows, list) and type(result.get("count")) is int)
        exact = [r for r in rows if core._object(r).get("isEquals") is True and _host(r.get("title")) == name]
        core._expect(len(exact) == 1, "not_available")
        row = exact[0]
        premium, available = row.get("premium"), row.get("available")
        core._expect((premium is None or type(premium) is bool) and (available is None or type(available) is bool))
        amount = currency = None
        if premium is True and row.get("premiumPrice") is not None:
            # Only premiumPrice has an explicitly documented RUB denomination.
            amount, currency = core._format(core._amount(row["premiumPrice"])), "RUB"
        elif premium is False and row.get("currency") == core._currency(account):
            amount, currency = core._format(core._amount(row.get("individualPrice"))), row["currency"]
        return {"ok": True, "code": "ok", "domain": name, "available": available,
                "premium": premium, "price": amount, "currency": currency, "term": "year"}
    return core._with_account(account_id, read, with_key=True)


def _validate(job):
    core._expect(isinstance(job, dict) and job.get("provider") == "aeza" and aeza._valid(job.get("account_id"))
                 and job.get("action") in ("add_ipv4", "dns_a") and type(job.get("count")) is int
                 and job["count"] == 1 and not job.get("term") and isinstance(job.get("job_id"), str)
                 and re.fullmatch(r"[0-9a-f]{16}", job["job_id"]), "blocked")
    target = job.get("target")
    name = _host(job.get("domain"))
    if job["action"] == "add_ipv4":
        core._expect(isinstance(target, str) and _ID.fullmatch(target) and not job.get("ipv4"), "blocked")
    else:
        zone = _host(target)
        core._expect(name == zone or name.endswith("." + zone), "blocked")
        _ip(job.get("ipv4"))


def _ips(get, service_id):
    rows = _rows(get("/api/v2/services/%d/networks/ipv4" % service_id))
    addresses = {}
    for row in rows:
        value = _address(row.get("value"))
        domain = row.get("domain")
        core._expect(isinstance(domain, str) and value not in addresses)
        addresses[value] = domain.lower().rstrip(".")
    return addresses


def _ip_offer(job, get, currency, owner):
    ident = int(job["target"])
    name = _host(job["domain"])
    service = get("/api/v2/services/%d" % ident)
    core._expect(core._id(service.get("id")) and service["id"] == ident
                 and core._id(service.get("ownerId")) and service["ownerId"] == owner, "blocked")
    term, auto = service.get("paymentTerm"), service.get("autoProlong")
    core._expect(service.get("typeSlug") == "vps" and service.get("status") == "active"
                 and term in aeza._TERMS and type(auto) is bool, "not_available")
    addresses = _ips(get, ident)
    core._expect(name not in addresses.values(), "not_available")
    path = "/api/v2/services/%d/networks/ipv4" % ident
    cost = get(path + "/price")
    core._expect(cost.get("currency", currency) == currency)
    now = core._format(core._amount(cost.get("installPrice")))
    recurring = cost.get("price")
    renewal = "0.00" if type(recurring) in (int, Decimal) and recurring == 0 else core._format(core._amount(recurring))
    label = "IPv4 #%d · %s · now %s %s · renewal +%s %s/%s · auto %s" % (
        ident, name, now, currency, renewal, currency, term, "on" if auto else "off")
    request = ("POST", path, {"method": "balance", "domain": name}, 200)
    snapshot = {"addresses": addresses, "product": service.get("productId"), "expires": service.get("expiresAt"),
                "auto": auto, "term": term, "renewal": renewal}
    return now, label, request, snapshot


def _same_owner(rows, zone, name):
    matches = []
    for row in rows:
        if _owner(row, zone) != name:
            continue
        core._expect(isinstance(row.get("type"), str))
        kind = row["type"].upper()
        core._expect(kind not in ("CNAME", "DNAME", "ALIAS"), "not_available")
        if kind == "A":
            matches.append(row)
    core._expect(len(matches) <= 1, "not_available")
    return matches[0] if matches else None


def _dns_offer(job, get):
    target, name, value = _host(job["target"]), _host(job["domain"]), _ip(job["ipv4"])
    zone, rows = _records(get, target)
    path = "/api/v2/domains/%d/records" % zone
    old = _same_owner(rows, target, name)
    if old is None:
        relative = "@" if name == target else name[:-(len(target) + 1)]
        ttl, before = 3600, "∅"
        request = ("POST", path, {"type": "A", "name": relative, "content": value,
                                  "ttl": ttl, "isEnabled": True}, 201)
    else:
        before, ttl = _address(old.get("content")), old.get("ttl")
        core._expect(type(ttl) is int and ttl >= 0)
        core._expect(old.get("isEnabled") is True and before != value, "not_available")
        request = ("PATCH", path + "/%d" % old["id"], {"content": value}, 200)
    label = "A %s · %s → %s · TTL %d" % (name, before, value, ttl)
    snapshot = {"zone": zone, "previous": before, "ttl": ttl, "updated": old.get("updatedAt") if old else None}
    return "0.00", label, request, snapshot


def _proposal(job, get, account):
    currency = core._currency(account)
    if job["action"] == "dns_a":
        amount, label, request, snapshot = _dns_offer(job, get)
    else:
        amount, label, request, snapshot = _ip_offer(job, get, currency, account["id"])
    binding = control._digest({"job": job["job_id"], "profile": job["account_id"], "owner": account["id"],
                               "operation": job["action"], "request": request, "snapshot": snapshot})
    return {"price": amount, "currency": currency, "label": label, "binding": binding}, request, snapshot


def quote(job):
    try:
        _validate(job)
        _, get, account = core._account(job["account_id"])
        offer, _, _ = _proposal(job, get, account)
        core._enabled(job["account_id"])
        return offer
    except aeza._Stop as exc:
        if exc.args and exc.args[0] in _DENIALS:
            raise aeza._Stop(exc.args[0]) from None
        return None
    except Exception:
        raise aeza._Stop("unavailable") from None


def _verify_dns(job, get, snapshot, reply, method, path):
    target, name, value = _host(job["target"]), _host(job["domain"]), job["ipv4"]
    ident = reply.get("id")
    core._expect(core._id(ident) and (method != "PATCH" or path.endswith("/%d" % ident)))
    zone, rows = _records(get, target)
    core._expect(zone == snapshot["zone"])
    current = _same_owner(rows, target, name)
    for row in (reply, current):
        core._expect(row and row.get("id") == ident and row.get("type") == "A"
                     and _owner(row, target) == name and row.get("content") == value
                     and row.get("isEnabled") is True and type(row.get("ttl")) is int
                     and row["ttl"] == snapshot["ttl"])


def execute(job, fingerprint):
    """Submit exactly once, then verify the changed resource separately."""
    try:
        _validate(job)
        adapter = sys.modules[__name__]
        if not core._authorized(job, fingerprint, adapter=adapter):
            return "unverified"
        key, get, account = core._account(job["account_id"])
        current, request, snapshot = _proposal(job, get, account)
        if control._digest(current) != fingerprint or any(
                job.get(k) != current[k] for k in ("price", "currency", "label")):
            return "quote_changed"
        if job["action"] == "add_ipv4":
            balance = account.get("balance")
            core._expect(type(balance) in (int, Decimal) and Decimal(balance).is_finite())
            if Decimal(balance) < Decimal(current["price"]):
                return "payment_required"
        if not secrets.compare_digest(key, aeza._read(job["account_id"])):
            return "quote_changed"
        if not core._authorized(job, fingerprint, claim=True, adapter=adapter):
            return "unverified"
    except aeza._Stop as exc:
        return "quote_changed" if exc.args and exc.args[0] == "not_available" else "unverified"
    except Exception:
        return "unverified"
    try:
        reply = _send(key, *request)
        if job["action"] == "dns_a":
            _verify_dns(job, get, snapshot, reply, request[0], request[1])
            return "dns_updated"
        ident = int(job["target"])
        ids = core._paid_services(reply, current["currency"], 1, Decimal(current["price"]))
        core._expect(ids == {ident})
        before, after = snapshot["addresses"], _ips(get, ident)
        new = after.keys() - before.keys()
        core._expect(len(new) == 1 and before.items() <= after.items()
                     and after[next(iter(new))] == _host(job["domain"]))
        return "ipv4_added"
    except Exception:
        # Registration may lag billing. Never issue a second charge or DNS mutation.
        return "unverified"
