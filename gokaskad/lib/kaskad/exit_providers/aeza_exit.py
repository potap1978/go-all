"""One explicitly approved, hourly Aeza exit. No writes in the browser session.

The ordinary, non-renewing VPS order in aeza_adapter is a separate operation.
Only this flow requests Ubuntu, recurring billing and a pre-install IP check.
"""
from decimal import Decimal
import ipaddress
import secrets
import time

from . import aeza, aeza_adapter as api, aeza_pilot, browser, control
from ..gw.nodes import store


def _require(ok, code="layout_changed"):
    if not ok:
        raise browser._Stop(code)


def _plans(doc, currency):
    catalog = aeza_pilot._catalog(doc, currency)
    items = {item["id"]: item for item in doc["items"]}
    result = []
    for plan in catalog.values():
        if plan["term"] != "hour":
            continue
        item = items[int(plan["id"].split(":")[0])]
        ram = (item.get("parameters") or {}).get("ram")
        if type(ram) is int and 2 <= ram <= 9999:
            result.append(dict(plan, ram_mb=str(ram * 1000)))
    _require(result, "no_compatible_plan")
    return sorted(result, key=lambda p: Decimal(p["price"]))


def _quote(get, owner, name, plan):
    pid = int(plan["id"].split(":")[0])
    currency = api._currency(owner)
    price, product = api._order_price(get, pid, "hour", 1)
    _require(plan in _plans({"total": 1, "items": [product]}, currency), "price_changed")
    _require(price.get("availability", {}).get("ipv4Available") is True, "not_available")
    first = api._amount(price["totalPrice"])
    renewal = api._amount(price["prolongPrice"])
    _require(price.get("currency", currency) == currency and api._format(first) == plan["price"], "price_changed")
    quote = {k: v for k, v in plan.items() if k != "id"}
    quote.update(name=name, os="Ubuntu 24.04", renewal=api._format(renewal),
                 estimate=api._format(first + 71 * renewal))
    return quote, {k: product.get(k) for k in ("groupId", "parameters", "resources")}


def _service(get, owner, sid, pid, name):
    row = get("/api/v2/services/%d" % sid)
    _require(api._id(row.get("id")) and row["id"] == sid and api._id(row.get("ownerId"))
             and row["ownerId"] == owner and row.get("name") == name and api._matches_product(row, pid),
             "order_uncertain")
    return row


def _access(get, owner, sid, pid, name):
    for attempt in range(61):
        row = _service(get, owner, sid, pid, name)
        _require(row.get("paymentTerm") == "hour" and row.get("autoProlong") is True
                 and row.get("status") in ("activation_wait", "active"), "order_uncertain")
        if row["status"] == "active" and row.get("ip"):
            params = row.get("parameters") or {}
            _require(params.get("os") == "ubuntu_2404" and params.get("username", "root") == "root",
                     "access_required")
            password = (row.get("secureParameters") or {}).get("password")
            if password:
                host = row["ip"]
                ip = ipaddress.IPv4Address(host)
                _require(str(ip) == host and ip.is_global and not ip.is_multicast and not ip.is_reserved,
                         "invalid_target")
                _require(isinstance(password, str) and 8 <= len(password) <= 256 and password.isprintable(),
                         "access_required")
                _require(not any(host in (n["host"], n.get("addr4")) for n in store.load()["nodes"]), "conflict")
                return dict(host=host, port=22, password=password, order_id=str(sid))
        if attempt < 60:
            time.sleep(10)
    raise browser._Stop("access_required")


def run(job, choose, approve, progress, guard):
    """Keep the API key and the SSH password inside the panel process."""
    profile, name = job["account_id"], job["name"]
    _require(job.get("provider") == "aeza" and job.get("api_exit") is True
             and name == "k3-" + job["job_id"] and control._matches(control._ID, job["job_id"]))
    try:
        key, get, owner = api._account(profile)
        _require(api._id(owner.get("id")))
        images = aeza._get(aeza._OS, key)
        if isinstance(images, dict):
            images = images.get("items")
        _require(isinstance(images, list) and any(isinstance(i, dict) and i.get("slug") == "ubuntu_2404"
                                                 for i in images), "no_compatible_plan")
        plans = _plans(get(aeza._PRODUCTS), api._currency(owner))
        selected = choose(plans)
        plan = next((p for p in plans if p["id"] == selected), None)
        _require(plan is not None, "blocked")
        pid = int(selected.split(":")[0])
        progress("configure")
        quote, resources = _quote(get, owner, name, plan)
        # Do not ask for a charge when the first hour cannot be covered.
        _require(type(owner.get("balance")) in (int, Decimal) and owner["balance"] >= Decimal(quote["price"]),
                 "payment_required")
        _require(approve(quote) is True, "blocked")
        # Every field including renewal cost and the selected account is bound.
        current_key, current_get, current = api._account(profile)
        _require(secrets.compare_digest(key, current_key) and current["id"] == owner["id"]
                 and _quote(current_get, current, name, plan) == (quote, resources), "price_changed")
        balance = current.get("balance")
        _require(type(balance) in (int, Decimal) and balance >= Decimal(quote["price"]), "payment_required")
        progress("order")
        _require(secrets.compare_digest(key, aeza._read(profile)), "price_changed")
        guard(quote)
    except aeza._Stop as exc:
        code = exc.args[0] if exc.args else "unavailable"
        raise browser._Stop("price_changed" if code == "not_available" else code) from None
    # Never retry this operation. A timeout can mean the balance was debited.
    try:
        reply = aeza._post_order(key, pid, 1, name, "hour", exit_node=True)
        sid, = api._paid_services(reply, quote["currency"], 1, Decimal(quote["price"]))
        progress("provision", str(sid))
        receipt = _access(get, owner["id"], sid, pid, name)
        progress("access")
        return receipt
    except Exception:
        raise browser._Stop("order_uncertain") from None


def renewal_costs(trial):
    """Read prices of this same service, never buy, renew or switch a plan."""
    _, get, owner = api._account(trial["account"])
    sid = trial["service"]
    row = _service(get, owner["id"], sid, trial["product"], trial["name"])
    _require(row.get("ip") == trial["host"] and row.get("status") == "active")
    if row.get("paymentTerm") != "hour":
        return {"state": "ended"}
    _require(row.get("autoProlong") is True)
    prices = get("/api/v2/services/%d/prices" % sid)["prices"]
    monthly = api._amount(prices["month"])
    hour = api._amount(prices.get("hour", row.get("price")))
    return dict(state="offer" if monthly < 720 * hour else "no_saving", currency=api._currency(owner),
                monthly=api._format(monthly), hourly=api._format(hour), thirty_days=api._format(720 * hour))


def recover(job):
    """Read back only the verified, already-paid service. No ordering path."""
    _require(job.get("api_exit") and job.get("_resumed") and job.get("_submitted") and
             job.get("paid_risk") and job["name"] == "k3-" + job["job_id"] and job.get("_expected_host"))
    try:
        _, get, owner = api._account(job["account_id"])
        _require(api._id(owner.get("id")))
        pid = int(job["_choice"].split(":")[0])
        sid = int(job["order_id"])
        _require(api._id(pid) and api._id(sid))
        receipt = _access(get, owner["id"], sid, pid, job["name"])
        _require(receipt["host"] == job["_expected_host"], "invalid_target")
        return receipt
    except aeza._Stop as exc:
        raise browser._Stop(exc.args[0] if exc.args else "access_required") from None
