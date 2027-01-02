"""Aeza v2 price previews and approved one-period VPS orders.

The documented price GET has no quote ID or guaranteed total for multiple
servers. Never pass an estimate to the approval queue as an executable quote.
Source: https://my.aeza.net/api/v2/docs, schema 01393f02.
"""
from decimal import Decimal
import hashlib
import json
import os
import re
import secrets
import socket
import sys
import time

from . import aeza, control, sessions


_STATES = ("activation_wait", "active", "suspended", "prolong_wait", "deleted", "blocked", "rescue")
_ACTIONS = ("order", "change_ip")
_PRECISION = Decimal("0.00000001")
_MAX_PRICE = 10**16
_LABEL = re.compile(r"[\w .+()/\-]{1,96}")


def _id(value):
    return type(value) is int and 0 < value < 10**15


def _expect(condition, code="layout_changed"):
    if not condition:
        raise aeza._Stop(code)


def _object(data):
    _expect(isinstance(data, dict) and "error" not in data and data.get("ok", True) is True)
    return data


def _enabled(account_id):
    for row in sessions.list_status():
        if row["provider"] == "aeza" and row["account_id"] == account_id:
            _expect(row["enabled"], "disabled")
            break


def _account(account_id):
    _expect(aeza._valid(account_id), "invalid")
    _enabled(account_id)
    key = aeza._read(account_id)

    def get(path):
        # A profile can be switched off while a previous GET is in flight.
        _enabled(account_id)
        return _object(aeza._get(path, key))

    account = get(aeza._ROUTES["session_check"])
    aeza._aggregate("session_check", account)
    return key, get, account


def _with_account(account_id, read, *, with_key=False):
    """Resolve the key once per request. Never return exceptions, raw replies or the account ID."""
    try:
        key, get, account = _account(account_id)
        result = read(get, account, key) if with_key else read(get, account)
        _enabled(account_id)
        return result
    except aeza._Stop as exc:
        code = exc.args[0] if exc.args else "unavailable"
        if code not in ("invalid", "blocked", "disabled", "not_available", "layout_changed",
                        "login_required", "unsupported", "unavailable"):
            code = "unavailable"
    except (TimeoutError, socket.timeout):
        code = "timeout"
    except Exception:
        code = "unavailable"
    return {"ok": False, "code": code}


def _kind(product):
    # The live v2 catalogue has type.slug, service details have product.typeSlug.
    nested = product.get("type")
    tag = nested.get("slug") if isinstance(nested, dict) else None
    kind = product.get("typeSlug", tag)
    _expect(isinstance(kind, str) and (tag is None or tag == kind))
    return kind


def _matches_product(data, product_id=None):
    product = _object(data.get("product", {}))
    if "typeSlug" in data and "typeSlug" in product and data["typeSlug"] != product["typeSlug"]:
        return False
    if "productId" in data and "id" in product and data["productId"] != product["id"]:
        return False
    ident = data.get("productId", product.get("id"))
    return (data.get("typeSlug", product.get("typeSlug")) == "vps"
            and (product_id is None or _id(ident) and ident == product_id))


def _list(get, action, product_id=None):
    products = action == "order"
    data = get(aeza._PRODUCTS if products else aeza._SERVICES)
    rows, total = data.get("items"), data.get("total")
    _expect(type(total) is int and 0 <= total <= 100000 and isinstance(rows, list))
    _expect(len(rows) == (total if products else min(total, 50)))
    items = []
    selected = None
    seen = set()
    for row in rows:
        ident = _object(row).get("id")
        _expect(_id(ident) and ident not in seen)
        seen.add(ident)
        if _kind(row) != "vps":
            continue
        if products:
            _expect(type(row.get("isPublic")) is bool and type(row.get("isAvailable")) is bool)
            if not (row["isPublic"] and row["isAvailable"]):
                continue
            name = row.get("name")
        else:
            _expect(row.get("status") in _STATES)
            if row["status"] != "active":
                continue
            # Provider's public plan label, never the owner's hostname or IP.
            name = row.get("productName")
        _expect(isinstance(name, str) and name.strip())
        if products and ident == product_id:
            selected = row
        items.append({"id": ident, "name": name if _LABEL.fullmatch(name) else "VPS"})
    if product_id is not None:
        _expect(selected is not None, "not_available")
        return selected
    return {"ok": True, "code": "ok", "items": items, "truncated": len(rows) < total}


def choices(account_id, action):
    """Return public VPS product labels or the active services of this profile."""
    if action not in _ACTIONS:
        return {"ok": False, "code": "unsupported"}
    return _with_account(account_id, lambda get, account: _list(get, action))


def _service(get, account, service_id):
    data = get("/api/v2/services/%d" % service_id)
    _expect(_id(data.get("id")) and _id(data.get("ownerId")))
    _expect(data["id"] == service_id and data["ownerId"] == account["id"], "blocked")
    _expect(_matches_product(data), "unsupported")
    _expect(data.get("status") in _STATES)
    return data["status"]


def service_status(account_id, service_id):
    """Provider-side state only. It does not certify a K3 binding or working traffic."""
    if not _id(service_id):
        return {"ok": False, "code": "invalid"}
    return _with_account(account_id, lambda get, account: {
        "ok": True, "code": "ok", "status": _service(get, account, service_id)})


def _amount(value):
    _expect(type(value) in (int, Decimal))
    amount = Decimal(value)
    _expect(amount.is_finite() and _PRECISION <= amount < _MAX_PRICE)
    precise = amount.quantize(_PRECISION)
    _expect(precise == amount)
    return precise


def _format(value):
    # Hourly prices may include fractions of a cent. Never round them before multiplication.
    integer, fraction = format(value, ".8f").split(".")
    return integer + "." + fraction.rstrip("0").ljust(2, "0")


def _order_price(get, product_id, term, term_count):
    # Only base configurations. The provider already accounts for termCount.
    product = _list(get, "order", product_id)
    if term == "hour":
        # Aeza's hourly documentation explicitly excludes promo plans. Don't
        # guess eligibility from the displayed name or the account's age.
        tags = product.get("tags", [])
        _expect(isinstance(tags, list) and all(isinstance(tag, str) for tag in tags))
        _expect(not any(tag.strip().lower() == "promo" for tag in tags), "not_available")
    data = get("/api/v2/services/orders/price?productId=%d&paymentTerm=%s&termCount=%d" %
               (product_id, term, term_count))
    _expect(data.get("paymentTerm", term) == term and data.get("term", term) == term
            and type(data.get("termCount", term_count)) is int and data.get("termCount", term_count) == term_count,
            "not_available")
    if "availability" in data:
        avail = _object(data["availability"])
        _expect(avail.get("status") == "ok" and avail.get("resourcesAvailable") is True
                and (avail.get("ipv4Available") is True or avail.get("ipv6Available") is True),
                "not_available")
    _expect(isinstance(data.get("items"), list) and data["items"])
    for line in data["items"]:
        _expect(isinstance(_object(line).get("slug"), str) and line["slug"]
                and type(line.get("price")) in (int, Decimal) and Decimal(line["price"]).is_finite())
    return data, product


def _currency(account):
    currency = account.get("currency")
    _expect(isinstance(currency, str) and aeza._CURRENCY.fullmatch(currency))
    return currency


def preview(account_id, action, *, product_id=None, service_id=None, count=1, term="month", term_count=1):
    """Estimate a base order or a single IPv4 replacement. No writes or retries."""
    if action not in _ACTIONS:
        return {"ok": False, "code": "unsupported"}
    if (type(count) is not int or not 1 <= count <= aeza._MAX_INTEGER
            or type(term_count) is not int or not 1 <= term_count <= aeza._MAX_INTEGER or term not in aeza._TERMS
            or (action == "order" and (not _id(product_id) or service_id is not None))
            or (action == "change_ip" and (not _id(service_id) or product_id is not None
                                           or count != 1 or term != "month" or term_count != 1))):
        return {"ok": False, "code": "invalid"}

    def read(get, account):
        currency = _currency(account)
        if action == "order":
            data, _ = _order_price(get, product_id, term, term_count)
            price = _amount(data.get("totalPrice"))
        else:
            _expect(_service(get, account, service_id) == "active", "not_available")
            data = get("/api/v2/services/%d/networks/ipv4/price" % service_id)
            price = _amount(data.get("changePrice"))
        _expect("currency" not in data or data["currency"] == currency)
        # The preview GET prices one service. Never use either the balance or
        # a renewal, installation or backup charge as a fallback.
        total = price * count
        _expect(total < _MAX_PRICE)
        return {"ok": True, "code": "estimate", "action": action, "count": count,
                "term": term if action == "order" else "once", "term_count": term_count,
                "unit_price": _format(price), "price": _format(total), "currency": currency}

    return _with_account(account_id, read)


def _spec(job):
    """Only a queue-generated name, default parameters and a single paid period."""
    _expect(isinstance(job, dict) and job.get("provider") == "aeza" and job.get("action") == "order"
            and aeza._valid(job.get("account_id")) and isinstance(job.get("job_id"), str)
            and isinstance(job.get("target"), str), "blocked")
    match = control._PRODUCT.fullmatch(job["target"])
    _expect(match and type(job.get("term_count", 1)) is int and job.get("term_count", 1) == 1, "blocked")
    spec = (int(job["target"][4:]), job.get("count"), "k3-" + job["job_id"], job.get("term", "month"))
    aeza._order_body(*spec)  # Validate before reading a key.
    return spec


def _proposal(job, spec, get, account):
    product_id, count, _, term = spec
    currency = _currency(account)
    price, product = _order_price(get, product_id, term, 1)
    label = product["name"]
    _expect(_LABEL.fullmatch(label) and label == label.strip())
    _expect(price.get("currency", currency) == currency, "not_available")
    unit = _amount(price.get("totalPrice"))
    total = unit * count
    _expect(total < _MAX_PRICE)
    # Bind the owner, region/base resources, IP availability and the exact wire
    # request (including the per-job name). Never expose an account ID or API key.
    details = {"profile": job["account_id"], "owner": account["id"], "body": aeza._order_body(*spec),
               "product": {k: product.get(k) for k in ("groupId", "resources", "parameters")},
               "availability": price.get("availability")}
    binding = hashlib.sha256(json.dumps(details, sort_keys=True, default=str, allow_nan=False).encode()).hexdigest()
    return {"price": _format(total), "currency": currency, "binding": binding, "label": label}, unit


def quote(job):
    """Fetch a fresh candidate for human approval. Never use the panel's preview or price."""
    try:
        spec = _spec(job)
        _, get, account = _account(job["account_id"])
        proposal, _ = _proposal(job, spec, get, account)
        _enabled(job["account_id"])
        return proposal
    except aeza._Stop as exc:
        if exc.args and exc.args[0] in ("login_required", "blocked", "not_available", "disabled", "unavailable"):
            raise aeza._Stop(exc.args[0]) from None
        return None
    except Exception:
        raise aeza._Stop("unavailable") from None


def _authorized(job, fingerprint, *, claim=False, adapter=None):
    """Recheck the committed approval, then persist the one-shot claim before issuing a POST."""
    if not os.path.isfile(control._path()):
        return False
    expected = sys.modules[__name__] if adapter is None else adapter
    with control._db() as db:
        saved = control._get(db, job["job_id"])
        if (not saved or saved.get("state") != "running" or saved.get("_phase") != "approved"
                or control._write_adapter(saved) is not expected
                or saved.get("_attempted") or saved.get("actor") not in ("panel", "telegram")
                or saved.get("_fingerprint") != fingerprint or saved.get("_approval_id") != saved.get("_approved_id")
                or not control._can_approve(db, saved) or control._public(saved) != job):
            return False
        due = db.execute("SELECT due FROM jobs WHERE id=?", (job["job_id"],)).fetchone()[0]
        if time.time() >= due:
            return False
        if claim:
            saved["_attempted"] = True
            control._save(db, saved, due)
    return True


def _paid_services(reply, currency, count, unit):
    """A 200 or invoice alone proves neither payment nor matching services."""
    transactions = _object(reply).get("transactions")
    _expect(reply.get("currency", currency) == currency and isinstance(transactions, list)
            and len(transactions) == count)
    invoice = reply.get("invoice")
    if invoice is not None:
        _expect(_object(invoice).get("status") == "performed" and invoice.get("currency", currency) == currency
                and _id(invoice.get("id")) and invoice.get("flowType") == "default"
                and _amount(invoice.get("amount")) == unit * count)
    seen = set()
    debit = None
    service_ids = set()
    for tx in transactions:
        tx_id, service_id = _object(tx).get("id"), tx.get("serviceId")
        _expect(_id(tx_id) and tx_id not in seen and _id(service_id) and service_id not in service_ids)
        _expect(tx.get("status") == "performed" and tx.get("type") in ("buy", "order")
                and tx.get("currency", currency) == currency)
        # The schema does not specify the sign convention. Require consistent
        # signed amounts across all services, with no unaccounted bonus charge.
        amount, bonus = tx.get("amount"), tx.get("bonusAmount")
        _expect(type(amount) in (int, Decimal) and type(bonus) in (int, Decimal)
                and bonus == 0 and Decimal(amount).copy_abs() == unit)
        _expect(debit is None or debit == amount)
        debit = amount
        if tx.get("invoiceId") is not None or tx.get("invoice") is not None:
            nested = _object(tx.get("invoice"))
            _expect(_id(tx.get("invoiceId")) and _id(nested.get("id")) and nested["id"] == tx["invoiceId"]
                    and nested.get("status") == "performed"
                    and (invoice is None or invoice["id"] == nested["id"]))
        seen.add(tx_id)
        service_ids.add(service_id)
    return service_ids


def _verify_purchase(reply, get, account, spec, unit):
    product_id, count, name, term = spec
    for service_id in sorted(_paid_services(reply, account["currency"], count, unit)):
        data = get("/api/v2/services/%d" % service_id)
        _expect(_id(data.get("id")) and data["id"] == service_id and _id(data.get("ownerId"))
                and data["ownerId"] == account["id"] and _matches_product(data, product_id)
                and data.get("paymentTerm") == term and data.get("autoProlong") is False
                and data.get("status") in ("active", "activation_wait"))
        # For count > 1 Aeza generates individual names from the common base.
        actual = data.get("name")
        _expect(isinstance(actual, str) and (actual == name if count == 1 else actual.startswith(name)))


def execute(job, fingerprint):
    """One balance order per approved queue record. Never retry ambiguous outcomes."""
    try:
        spec = _spec(job)
        if not _authorized(job, fingerprint):
            return "unverified"
        key, get, account = _account(job["account_id"])
        current, unit = _proposal(job, spec, get, account)
        if (control._digest(current) != fingerprint
                or any(job.get(k) != current[k] for k in ("price", "currency", "label"))):
            return "quote_changed"
        balance = account.get("balance")
        _expect(type(balance) in (int, Decimal) and Decimal(balance).is_finite())
        if Decimal(balance) < Decimal(current["price"]):
            return "payment_required"
        # A disconnect or key rotation may have occurred during the final price lookup.
        if not secrets.compare_digest(key, aeza._read(job["account_id"])):
            return "quote_changed"
        if not _authorized(job, fingerprint, claim=True):
            return "unverified"
    except aeza._Stop as exc:
        return "quote_changed" if exc.args and exc.args[0] == "not_available" else "unverified"
    except Exception:
        return "unverified"
    try:
        # The same profile key was used to read the final quote. A timeout,
        # ambiguous receipt or mismatch after this point always needs review.
        reply = aeza._post_order(key, *spec)
        _verify_purchase(reply, get, account, spec, unit)
        return "ordered"
    except Exception:
        return "unverified"
