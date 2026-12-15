"""Public exit requirements, independent of payment and provider credentials."""
import re
from decimal import Decimal, ROUND_HALF_UP

from . import browser, control, sessions
from ..gw.nodes.flow import pilot_domain_ok

OPTIONS = {"product", "count", "country", "max_price", "currency", "auto_pick", "second_product", "second_provider",
           "mode", "domain"}
PRODUCTS = ("goamnezia", "govless")
_LOCATIONS = (
    "fi fin finland helsinki финляндия финляндии хельсинки",  # i18n: skip — location aliases for input matching
    "de deu germany frankfurt германия германии франкфурт",  # i18n: skip — location aliases for input matching
    "nl nld netherlands amsterdam нидерланды нидерландах голландия амстердам",  # i18n: skip — location aliases for input matching
    "ru rus russia россия россии москва moscow спб spb",  # i18n: skip — location aliases for input matching
    "fr france paris франция франции париж",  # i18n: skip — location aliases for input matching
    "se sweden stockholm швеция швеции стокгольм",  # i18n: skip — location aliases for input matching
    "pl poland warsaw польша польше варшава",  # i18n: skip — location aliases for input matching
    "kz kazakhstan almaty казахстан казахстане алматы",  # i18n: skip — location aliases for input matching
    "by belarus minsk беларусь беларуси минск",  # i18n: skip — location aliases for input matching
    "gb uk britain london великобритания англия лондон",  # i18n: skip — location aliases for input matching
    "us usa america сша америка", "tr turkey istanbul турция стамбул",  # i18n: skip — location aliases for input matching
    "at austria vienna австрия вена", "lv latvia riga латвия рига",  # i18n: skip — location aliases for input matching
    "ee estonia tallinn эстония таллин", "am armenia yerevan армения ереван",  # i18n: skip — location aliases for input matching
    "ch switzerland zurich швейцария цюрих", "lt lithuania vilnius литва вильнюс",  # i18n: skip — location aliases for input matching
)


def require(test, code="invalid"):
    if not test:
        raise browser._Stop(code)


def options(data):
    opts = {k: data[k] for k in OPTIONS if k in data}
    opts.setdefault("count", 1)
    opts.setdefault("product", "goamnezia")
    require(type(opts["count"]) is int and 1 <= opts["count"] <= control.MAX_EXACT_COUNT)
    require(opts["product"] in PRODUCTS and type(opts.get("auto_pick", False)) is bool)
    if "domain" in opts or "mode" in opts:
        opts.setdefault("mode", "pro")
        if opts["mode"] == "pro":
            # A name can be approved for exactly one new server. Never copy it into a batch.
            domain = opts.get("domain")
            require(opts["count"] == 1 and pilot_domain_ok(domain) and domain.count(".") >= 2)
        else:
            require(opts["mode"] == "lite" and "domain" not in opts)
    if "second_product" in opts or "second_provider" in opts:
        require(opts["count"] == 2 and opts.get("second_product", "goamnezia") in PRODUCTS and
                opts.get("second_provider", "aeza") in control.PROVIDERS)
    if "country" in opts:
        value = opts["country"]
        require(isinstance(value, str) and re.fullmatch(r"[^\W_][\w .-]{0,47}", value) and value.strip() == value)
    if "max_price" in opts or "currency" in opts:
        price = opts.get("max_price")
        require(isinstance(price, str) and re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", price) and Decimal(price) > 0
                and opts.get("currency") in ("RUB", "BYN", "EUR", "USD") and not opts.get("second_provider"))
    return opts


def _location(country, label):
    if not country:
        return True
    key = country.casefold()
    # A city constraint must not silently broaden to the entire country.
    cities = {"helsinki", "хельсинки", "moscow", "москва", "спб", "spb", "frankfurt", "франкфурт",  # i18n: skip — location aliases for input matching
              "amsterdam", "амстердам", "stockholm", "стокгольм", "london", "лондон", "minsk", "минск",  # i18n: skip — location aliases for input matching
              "istanbul", "стамбул", "paris", "париж", "алматы", "almaty", "warsaw", "варшава",  # i18n: skip — location aliases for input matching
              "riga", "рига", "tallinn", "таллин", "vilnius", "вильнюс", "zurich", "цюрих",  # i18n: skip — location aliases for input matching
              "vienna", "вена", "yerevan", "ереван"}  # i18n: skip — location aliases for input matching
    words = next((r.split() for r in _LOCATIONS if key in r.split()), [key]) if key not in cities else [key]
    return any(re.search(r"(?<![^\W_])" + re.escape(w) + r"(?![^\W_])", label.casefold()) for w in words)


def permitted(j, plan):
    return (_location(j.get("country"), plan["label"]) and
            ("max_price" not in j or (j["currency"] == plan["currency"] and
             max(Decimal(plan["price"]), Decimal(plan.get("renewal", plan["price"]))) <= Decimal(j["max_price"]))))


def eligible(j, plans):
    matches = [p for p in plans if permitted(j, p)]
    require(matches, "no_match")
    return sorted(matches, key=lambda p: (p["term"] != "hour", p["currency"], Decimal(p["price"]), -int(p.get("ram_mb", 0))))


def quote(offer, name, value):
    """Validate every payable amount again on the panel side."""
    expected = dict(offer, name=name, os="Ubuntu 24.04")
    expected.pop("id", None)
    require(isinstance(value, dict), "price_changed")
    promo = value.get("promo")
    if promo is not None:
        require(promo in ("applied", "rejected", "unavailable"), "price_changed")
        expected["promo"] = promo
        if promo == "applied":
            regular = Decimal(expected["price"])
            due = (regular * Decimal("0.40")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            require(0 < due < regular, "price_changed")
            expected.update(renewal=expected["price"], price=format(due, ".2f"))
    require(value == expected, "price_changed")


def prepared(data, now, key, slot=1, batch=None):
    p, account = data["provider"], data.get("account_id", "default")
    require(sessions.valid_profile(p, account) and account != "review_guest")
    return dict(options(data), job_id=key, provider=p, account_id=account, batch_id=batch or key,
                position=slot, state="ready", step="catalog", api_exit=p == "aeza", created_at=now,
                expires_at=now+86400, paid_risk=False, code="pending", events=[], _epoch="pending", _notify=True)


def public(job):
    """AI and group-safe subset. No confirmation IDs, addresses, account content or URLs."""
    return {k: job[k] for k in ("job_id", "batch_id", "provider", "product", "position", "count", "state",
                                "step", "code", "country", "max_price", "currency", "paid_risk", "traffic_ok",
                                "mode", "goinstall_ok", "shield_ok", "next_id")
            if k in job}
