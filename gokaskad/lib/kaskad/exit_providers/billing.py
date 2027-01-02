"""Private read-only billing summary. Bank authorizations stay on the provider site."""
import contextlib
from decimal import Decimal
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
from urllib.request import Request

if "b" not in globals():
    from . import browser as b


_METHODS = ("card", "sbp")
_ADD = "/clientarea.php?action=addfunds"
_SAVED = "/account/paymentmethods"


class _Billing(HTMLParser):
    """Read presence of payment methods only. Never return labels, identifiers or card details."""
    def __init__(self):
        super().__init__()
        self.table = self.select = self.row = None
        self.rows = {}
        self.options = set()
        self.logout = self.topup = self.invalid = False
        self.balance = set()
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "template"):
            self.hidden += 1
        if self.hidden:
            return
        if tag == "a":
            self.logout |= a.get("href") in ("logout.php", "/logout.php", "/logout", "logout")
            self.topup |= a.get("href") in (_ADD, _ADD[1:])
        if tag == "select":
            self.select = a.get("name")
        if tag == "option" and self.select == "paymentmethod" and "disabled" not in a:
            self.options.add(a.get("value"))
        if tag == "table":
            ident = {"payMethodList": "card", "sbpPayMethodList": "sbp"}.get(a.get("id"))
            if self.table or ident in self.rows:
                self.invalid = True
            self.table = ident
            if ident:
                self.rows[ident] = []
        if not self.table:
            return
        if tag == "tr":
            self.row = [0, False, False]
        if self.row is not None:
            if tag == "td":
                self.row[0] += 1
            if tag in ("button", "a", "input"):
                self.row[1] |= bool(re.search(r"delete|remove|unbind|detach|setdefault",
                                              " ".join(v or "" for k, v in attrs if k in
                                                       ("class", "id", "data-target", "onclick", "name")), re.I))

    def handle_data(self, text):
        if self.hidden:
            return
        text = " ".join(text.split())
        if self.row is not None and self.row[0] == 1:
            self.row[2] |= bool(re.match(r"^(?:Способы оплаты ещ[её] не созданы|Не привязан\.|No payment methods|Not linked\b)", text, re.I))  # i18n: skip
        m = re.fullmatch(r"Ваш баланс составляет (\d{1,9}(?:[.,]\d\d)?) *(?:руб\.?|RUB|₽)", text, re.I)  # i18n: skip
        if m:
            self.balance.add(format(Decimal(m[1].replace(",", ".")), ".2f"))

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template"):
            self.hidden = max(0, self.hidden - 1)
        if self.hidden:
            return
        if tag == "select":
            self.select = None
        if tag == "tr" and self.table and self.row and self.row[0]:
            self.rows[self.table].append(self.row)
            self.row = None
        if tag == "table":
            self.table = self.row = None

    def status(self):
        if not self.logout or self.invalid or self.table:
            return {}
        out = {}
        for method, rows in self.rows.items():
            if rows == [[1, False, True]]:
                out[method] = "none"
            elif rows and all(n >= 3 and action and not empty for n, action, empty in rows):
                out[method] = "linked"
        return out


def _page(gate, path):
    if path != "/clientarea.php" and path != _ADD and not (path == _SAVED and gate.provider == "adminvps"):
        raise b._Stop("blocked")
    request = Request(gate.origin + path)
    gate.cookies.add_cookie_header(request)
    with contextlib.closing(b._connect(5, gate.provider)) as conn:
        conn.request("GET", path, None, {"Cookie": request.get_header("Cookie"), "Accept-Encoding": "identity"})
        reply = conn.getresponse()
        if reply.status != 200 or reply.headers.get_content_type() != "text/html":
            raise b._Stop("unavailable")
        raw = reply.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise b._Stop("blocked")
        parser = _Billing()
        parser.feed(raw.decode("utf-8"))
        parser.close()
        if not parser.logout:
            raise b._Stop("login_required")
        return parser


def _web(provider, account):
    if os.geteuid() == 0 or provider not in ("adminvps", "cloudvps") or account == "review_guest":
        raise b._Stop("blocked")
    b._checked(provider, account, "balance")
    with b._locked(b._HOME, provider, account) as profile:
        gate = b._Gate(profile, "balance", provider)
        if not gate.verified(account):
            raise b._Stop("login_required")
        admin = provider == "adminvps"
        page = _page(gate, _SAVED if admin else "/clientarea.php")
        data = page.status() if admin else {}
        if admin and len(page.balance) == 1:
            data.update(balance=next(iter(page.balance)), currency="RUB")
        if page.topup:
            data["topup"] = True
            with contextlib.suppress(Exception):
                options = _page(gate, _ADD).options
                if options:
                    data["offers"] = [k for k, match in (("card", {"paymaster_ng_direct", "paymaster"}),
                                                          ("sbp", {"paymaster_sbp"})) if match & options]
                    data["subscription"] = "paymaster_ng_direct" in options
        return data


def _summary(provider, account):
    script = b"import types\nb=types.ModuleType('browser')\nexec(%r,b.__dict__)\n" % Path(b.__file__).read_bytes()
    proc = subprocess.run(b._command() + [provider, account], input=script + Path(__file__).read_bytes(),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=14,
                          cwd="/", env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
    if proc.returncode or len(proc.stdout) > 512:
        return {}
    raw = json.loads(proc.stdout)
    if not isinstance(raw, dict):
        return {}
    # A worker cannot supply a URL, instructions or any arbitrary string.
    out = {k: raw[k] for k in _METHODS if raw.get(k) in ("linked", "none")}
    for key in ("topup", "subscription"):
        if raw.get(key) is True:
            out[key] = True
    if isinstance(raw.get("offers"), list):
        out["offers"] = [k for k in _METHODS if k in raw["offers"]]
    if (provider == "adminvps" and raw.get("currency") == "RUB"
            and re.fullmatch(r"[0-9]{1,9}\.[0-9]{2}", str(raw.get("balance")))):
        out.update(balance=str(raw["balance"]), currency="RUB")
    return out


def _aeza(account):
    from . import aeza, aeza_adapter as api
    _, get, owner = api._account(account)
    data = aeza._aggregate("balance", owner)
    out = {"balance": data["balance"], "currency": data["currency"]}
    # Separate method availability, a saved instrument, and a mandate with a threshold.
    # A saved card alone is not evidence of automatic balance replenishment.
    def kind(slug):
        if isinstance(slug, str):
            return {"bank_card": "card", "sbp": "sbp"}.get(slug.split(":")[-1])
        return None

    with contextlib.suppress(Exception):
        catalog = get("/api/v2/billing/payment-methods")["items"]
        available = {kind(m.get("slug")) if m.get("group") != "card" else "card" for m in catalog}
        out["offers"] = [k for k in _METHODS if k in available]
    with contextlib.suppress(Exception):
        doc = get("/api/v2/account/payment-methods")
        rows = doc["items"]
        if (type(doc.get("total")) is int and isinstance(rows, list) and len(rows) == doc["total"]
                and all(str(r["accountId"]) == str(owner["id"]) for r in rows)):
            active = [r for r in rows if r.get("status") == "active"]
            if not active:
                out.update(card="none", sbp="none")
            for method in active:
                key = kind(method.get("paymentMethodSlug"))
                if key:
                    out[key] = "linked"
            if active:
                config = get("/api/v2/billing/recurrent-payments/config")
                matches = [r for r in active if r.get("id") and str(r["id"]) == str(config["paymentMethodId"])]
                if len(matches) == 1 and str(config["accountId"]) == str(owner["id"]):
                    key = kind(matches[0].get("paymentMethodSlug"))
                    if key:
                        out.update(recurring=key, threshold=api._format(api._amount(config["balanceAmountThreshold"])),
                                   amount=api._format(api._amount(config["paymentAmount"])))
    return out


def status(data):
    from . import sessions
    if not isinstance(data, dict) or set(data) != {"provider", "account_id"}:
        return {"ok": False, "code": "invalid"}
    provider, account = data["provider"], data["account_id"]
    if not sessions.valid_profile(provider, account) or account == "review_guest":
        return {"ok": False, "code": "invalid"}
    if not any(s["provider"] == provider and s["account_id"] == account and s["status"] == "active"
               and s["enabled"] for s in sessions.list_status()):
        return {"ok": False, "code": "login_required"}
    try:
        result = _aeza(account) if provider == "aeza" else _summary(provider, account)
        if result:
            return dict(result, ok=True)
    except Exception:
        pass
    return {"ok": False, "code": "unavailable"}


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        print(json.dumps(_web(*sys.argv[1:])))
    except Exception:
        sys.exit(1)
