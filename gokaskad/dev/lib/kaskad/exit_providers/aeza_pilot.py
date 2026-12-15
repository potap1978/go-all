"""Read-only Aeza browser pilot, loaded with b=browser and win=interactive.

https://my.aeza.net/api/v2/docs (01393f02) documents bearer/API-key access.
Try only the browser's own same-origin credentials. A successful dashboard login
does not imply API access. Never extract, replay or replace a browser token.

The dedicated API flow (aeza_exit.py) is separate. A dashboard session
never borrows its key and cannot create an exit or approve an order.
"""

from decimal import Decimal
import json
import os
import pwd
import re
import time
from types import SimpleNamespace

if "b" not in globals():
    import kaskad.exit_providers.browser as b
    import kaskad.exit_providers.interactive as win


_ORIGIN = "https://my.aeza.net"
_ME = "/api/v2/accounts/me"
_PRODUCTS = "/api/v2/services/products?type=vps"
_PRICE = re.compile(r"/api/v2/services/orders/price\?productId=[1-9][0-9]{0,14}&paymentTerm=(?:hour|month)&termCount=1")
_NAME = re.compile(r"k3-[0-9a-f]{12}")
_LABEL = re.compile(r"[\w .+()/:-]{1,160}")
_CURRENCIES = ("RUB", "USD", "EUR", "BYN")


def _expect(ok, code="layout_changed"):
    if not ok:
        raise b._Stop(code)


def _id(value):
    return type(value) is int and 0 < value < 10**15


def _money(value):
    if type(value) not in (int, Decimal):
        return None
    value = Decimal(value)
    if not value.is_finite() or not Decimal("0.00000001") <= value < 10**16:
        return None
    formatted = format(value, ".8f")
    if Decimal(formatted) != value:
        return None
    whole, fraction = formatted.split(".")
    return whole + "." + fraction.rstrip("0").ljust(2, "0")


def _catalog(doc, currency):
    items = doc.get("items")
    _expect(isinstance(items, list) and type(doc.get("total")) is int and len(items) == doc["total"])
    plans, seen = {}, set()
    for item in items:
        _expect(isinstance(item, dict) and _id(item.get("id")) and item["id"] not in seen)
        seen.add(item["id"])
        nested = item.get("type")
        slug = nested.get("slug") if isinstance(nested, dict) else None
        if (item.get("typeSlug", slug) != "vps" or slug not in (None, "vps")
                or item.get("isPublic") is not True or item.get("isAvailable") is not True):
            continue
        label, prices, tags = item.get("name"), item.get("prices"), item.get("tags")
        if not (isinstance(label, str) and _LABEL.fullmatch(label) and label.strip() == label
                and isinstance(prices, dict) and prices.get("install", 0) == 0
                and isinstance(tags, list) and all(isinstance(s, str) for s in tags)):
            continue
        base, first = prices.get("base"), prices.get("first", {})
        if not isinstance(base, dict) or not isinstance(first, dict):
            continue
        for term in ("hour", "month"):
            if term == "hour" and any(tag.strip().lower() == "promo" for tag in tags):
                continue
            amount = _money(first.get(term, base.get(term)))
            if amount is None:
                continue
            key = "%s:%s" % (item["id"], term)
            plans[key] = dict(id=key, label=label, price=amount, currency=currency, term=term)
            if len(plans) == 500:
                return plans
    _expect(plans, "not_available")
    return plans


# Run in an isolated world. Keep account metadata inside the tab except for the
# numeric identity, currency and enabled state. Do not include page text in errors.
_FETCH = r"""(async path => {
 if (location.origin !== "https://my.aeza.net") return {status:0};
 const res = await fetch(path, {method:"GET", credentials:"same-origin", mode:"same-origin",
      cache:"no-store", redirect:"error", signal:AbortSignal.timeout(15000)});
 if (res.status !== 200) return {status:res.status};
 if (!/^application\/json\b/i.test(res.headers.get("content-type") || "")) return {status:0};
 let raw = await res.text();
 if (raw.length > 1500000) return {status:0};
 if (path === "/api/v2/accounts/me") {
    const {id,status,currency} = JSON.parse(raw);
    raw = JSON.stringify({id,status,currency});
 }
 return {status:200,raw};
})"""


def _get(pipe, context, path):
    _expect(path in (_ME, _PRODUCTS) or _PRICE.fullmatch(path), "blocked")
    reply = pipe.call("Runtime.evaluate", contextId=context, expression=_FETCH + "(" + json.dumps(path) + ")",
                      awaitPromise=True, returnByValue=True)
    data = reply.get("result", {}).get("value")
    _expect(isinstance(data, dict), "unavailable")
    if data.get("status") in (401, 403):
        raise b._Stop("not_available")
    _expect(data.get("status") == 200 and isinstance(data.get("raw"), str), "unavailable")
    try:
        doc = json.loads(data["raw"], parse_float=Decimal)
    except ValueError:
        raise b._Stop("layout_changed") from None
    _expect(isinstance(doc, dict) and "error" not in doc and doc.get("ok", True) is True)
    return doc


def _preview(get, select, observe):
    owner = get(_ME)
    currency = owner.get("currency")
    _expect(_id(owner.get("id")) and owner.get("status") == "active", "login_required")
    _expect(currency in _CURRENCIES, "not_available")
    plans = _catalog(get(_PRODUCTS), currency)
    key = select([dict(plan) for plan in plans.values()])
    _expect(isinstance(key, str) and key in plans, "blocked")
    plan = plans[key]
    observe("configure")
    _expect(get(_ME) == owner, "quote_changed")
    _expect(_catalog(get(_PRODUCTS), currency).get(key) == plan, "quote_changed")
    quote = get("/api/v2/services/orders/price?productId=%s&paymentTerm=%s&termCount=1" %
                (key.split(":")[0], plan["term"]))
    availability = quote.get("availability")
    _expect(isinstance(availability, dict) and availability.get("status") == "ok"
            and availability.get("resourcesAvailable") is True and availability.get("ipv4Available") is True,
            "not_available")
    _expect(quote.get("currency", currency) == currency and _money(quote.get("totalPrice")) == plan["price"]
            and quote.get("paymentTerm", plan["term"]) == plan["term"], "quote_changed")
    _expect(isinstance(quote.get("items"), list) and quote["items"])
    # No guaranteed price lock, OS selection and access delivery in this API version.
    raise b._Stop("not_available")


def _window(send, recv, proc, deadline):
    class ReadOnly(win._Window):
        def event(self, msg):
            if msg.get("sessionId") == self.session and msg.get("method") == "Fetch.requestPaused":
                data = msg["params"]
                req = data["request"]
                url = req.get("url", "")
                path = url[len(_ORIGIN):]
                if (req.get("method") != "GET" or req.get("hasPostData") or req.get("postData")
                        or (path.startswith("/api/") and path not in (_ME, _PRODUCTS)
                            and not _PRICE.fullmatch(path))):
                    self.post("Fetch.failRequest", requestId=data["requestId"], errorReason="BlockedByClient")
                    return
            super().event(msg)

    gate = SimpleNamespace(provider="aeza", start_url=lambda: _ORIGIN + "/")
    pipe = ReadOnly(send, recv, proc, gate, deadline)
    pipe.begin()
    until = min(deadline, time.monotonic() + 30)
    while time.monotonic() < until:
        # A CDP round trip also services pending network requests during navigation.
        state = pipe.inspect(win._AEZA_STATE)
        if state == "page":
            raise b._Stop("login_required")
        if state == "signed":
            frame = pipe.call("Page.getFrameTree")["frameTree"]["frame"]
            _expect(frame["url"].startswith(_ORIGIN + "/"), "blocked")
            context = pipe.call("Page.createIsolatedWorld", frameId=frame["id"])["executionContextId"]
            return pipe, context
        time.sleep(.25)
    raise b._Stop("login_required")


def run(provider, account, name, select, approve, observe):
    _expect(provider == "aeza" and isinstance(name, str) and _NAME.fullmatch(name), "blocked")
    b._checked(provider, account, "login", True)
    uid = os.geteuid()
    _expect(uid and account != "review_guest", "blocked")
    home = pwd.getpwuid(uid).pw_dir
    deadline = time.monotonic() + 1800
    with b._locked(home, provider, account) as profile, b._slot(home):
        folder = profile / "web"
        _expect(folder.is_dir() and b._private(folder, uid), "login_required")
        with b._chrome(str(folder), False, signin=True, aeza_page=True) as channel:
            observe("catalog")
            pipe, context = _window(*channel, deadline)
            # The dashboard contains private account details. No screenshots.
            return _preview(lambda path: _get(pipe, context, path), select, observe)
