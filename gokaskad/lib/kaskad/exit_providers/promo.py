"""Apply one public coupon to an authenticated WHMCS cart. No checkout, account or payment method."""
import contextlib
import json
import os
from pathlib import Path
import pwd
import re
import sys
import tempfile
import time
from urllib.parse import parse_qsl, urlencode
from urllib.request import Request

if __name__ != "__main__":
    from . import browser as b
    from .control import PROMOS

_CART = "/cart.php?a=view"
_CODES = ("applied", "already_applied", "other_code", "rejected", "no_cart", "unconfirmed",
          "blocked", "login_required", "captcha_required", "unavailable", "busy", "timeout", "layout_changed")


def _allowed(provider, coupon):
    return (isinstance(provider, str) and provider in ("adminvps", "cloudvps")
            and isinstance(coupon, str) and bool(re.fullmatch("[a-zA-Z0-9]{1,12}", coupon))
            and coupon in PROMOS.get(provider, ()))


def _source():
    # Executed only by the unprivileged isolated interpreter. The only code
    # comes from the two installed source files. Arguments are never evaluated.
    prefix = ("import types\nb=types.ModuleType('partner_browser')\n"
              "exec(%r,b.__dict__)\nPROMOS=%r\n" % (Path(b.__file__).read_bytes(), PROMOS))
    return prefix.encode() + Path(__file__).read_bytes()


def run(provider, account, coupon, observe=None):
    if not _allowed(provider, coupon):
        return {"ok": False, "code": "blocked"}
    try:
        b._checked(provider, account, "session_check")
        cmd = b._command() + [provider, account, coupon]
        raw = b._stream(cmd, _source(), observe or (lambda event: None))
        code = json.loads(raw) if len(raw) <= 64 else "blocked"
        if code not in _CODES:
            code = "unconfirmed"
    except b._Stop as e:
        code = e.args[0] if e.args and e.args[0] in _CODES else "unavailable"
    except Exception:
        code = "unavailable"
    return {"ok": code in ("applied", "already_applied"), "code": code}


class _Cart(b._Gate):
    def __init__(self, profile, provider, account, coupon):
        super().__init__(profile, "session_check", provider)
        if not _allowed(provider, coupon):
            raise b._Stop("blocked")
        self.account = account
        self.coupon = coupon
        self.event = b._emit
        self.view, self.engine = "cart", "chromium"
        self.sent = self.armed = self.initial = self.complete = False
        self.expect_get = True

    def fetch(self, request, kind, timeout):
        url, method = request["url"], request["method"]
        if kind != "Document" or url != self.origin + _CART or method not in ("GET", "POST"):
            raise b._Stop("blocked")
        headers = {"Accept-Encoding": "identity"}
        body = None
        if not self._digest():
            raise b._Stop("login_required")
        if method == "GET":
            if not self.expect_get:
                raise b._Stop("blocked")
            self.expect_get = False
        else:
            # One authenticated cart GET, one explicit coupon POST and at
            # most one same-document GET after a server-side redirect.
            if self.sent or not self.armed or not self.initial:
                raise b._Stop("blocked")
            body = request.get("postData", "")
            if not isinstance(body, str) or not 1 <= len(body) <= 2048:
                raise b._Stop("blocked")
            try:
                parts = parse_qsl(body, keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=3)
            except ValueError:
                raise b._Stop("blocked")
            fields = dict(parts)
            if (len(fields) != len(parts) or set(fields) != {"token", "promocode", "validatepromo"}
                    or fields["promocode"] != self.coupon
                    or not re.fullmatch("[a-zA-Z0-9._~+/-]{1,256}={0,2}", fields["token"])
                    or len(fields["validatepromo"]) > 128
                    or not fields["validatepromo"].isprintable()):
                raise b._Stop("blocked")
            self.sent = True
            self.armed = False
            headers.update({"Origin": self.origin, "Referer": url,
                            "Content-Type": "application/x-www-form-urlencoded"})
            body = urlencode(parts).encode("ascii")
        req = Request(url)
        self.cookies.add_cookie_header(req)
        if not req.has_header("Cookie"):
            raise b._Stop("login_required")
        headers["Cookie"] = req.get_header("Cookie")
        with contextlib.closing(b._connect(min(timeout, 8), self.provider)) as conn:
            conn.request(method, _CART, body, headers)
            resp = conn.getresponse()
            self.cookies.extract_cookies(resp, req)
            self._save()
            if resp.status in (301, 302, 303):
                dest = resp.getheader("Location", "")
                if method == "POST" and dest in (_CART, _CART[1:], url):
                    self.expect_get = True
                    self.notify("redirect")
                    return 303, {"Location": url}, b""
                if dest in ("/login", "login", self.origin + "/login"):
                    raise b._Stop("login_required")
                raise b._Stop("blocked")
            if resp.status == 401:
                raise b._Stop("login_required")
            if resp.status != 200 or resp.headers.get_content_type() != "text/html":
                raise b._Stop("unconfirmed")
            data = resp.read(2097153)
            if len(data) > 2097152:
                raise b._Stop("blocked")
            self.initial, self.complete = True, self.sent
            return 200, {"Content-Type": "text/html; charset=utf-8",
                         "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                                    "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                         "X-Content-Type-Options": "nosniff",
                         "Cache-Control": "no-store"}, data


# All inspections run inside the isolated page. Only enums and field positions can leave it.
_INSPECT = r"""// # i18n: skip — DOM matching, not panel text
(code => {
 const all = (s, root=document) => Array.from(root.querySelectorAll(s));
 const visible = el => !!(el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
     !el.closest('[hidden],[aria-hidden="true"],.hidden,.d-none,.w-hidden') &&
     !Array.from(el.parentElement ? [el, ...ancestors(el)] : [el]).some(p => +getComputedStyle(p).opacity === 0));
 function* ancestors(el) { for(let p=el.parentElement; p; p=p.parentElement) yield p; }
 const has = s => all(s).some(visible);
 if (has('input[name="code"],input[name="captcha"],.g-recaptcha,.cf-turnstile,img[src*="verifyimage.php"]'))
   return 'captcha_required';
 if (has('input[type="password"]') || !has('a[href="logout.php"],a[href="/logout.php"],a[href="/logout"],form[action="/logout"]'))
   return 'login_required';
 if (!has('.view-cart-items .item, .view-cart-items .item-title, .cart-item, [data-cart-item]')) return 'no_cart';
 const warnings = all('.alert-warning, .alert-danger, .alert-error').filter(visible);
 if (warnings.some(e => /promo|coupon|discount|купон|промо|скидк/i.test(e.innerText))) return 'rejected';
 if (warnings.length) return 'unconfirmed';

 const labels = all('.view-cart-promotion-code, .promotion-code, #appliedPromotion, [data-applied-promo]');
 const removes = all('a[href*="removepromo"],button[name="removepromo"]');
 if (labels.length || removes.length) {
   if (labels.length !== 1 || removes.length !== 1 || !visible(labels[0]) || !visible(removes[0])) return 'unconfirmed';
   const box = labels[0].closest('#applyPromo,.promo,.promotion');
   if (!box || !box.contains(removes[0]) || removes[0].href !== location.origin + '/cart.php?a=removepromo'
       || all('input[name=promocode]').some(visible)) return 'unconfirmed';
   const actual = /^([a-z0-9_-]+)(?:\s+[-–—]\s+.+)?$/i.exec(labels[0].innerText.trim().replace(/\s+/g,' '));
   if (!actual) return 'unconfirmed';
   if (actual[1].toLowerCase() !== code.toLowerCase()) return 'other_code';
   const discounts = all('#orderSummary #discount, .order-summary #discount').filter(visible);
   if (discounts.length !== 1) return 'unconfirmed';
   const amount = /^(?:USD|EUR|RUB|BYN|[$€₽])?\s*[-−]?\s*([0-9]+(?:[.,][0-9]{1,2})?)\s*(?:USD|EUR|RUB|BYN|[$€₽]|руб\.?|р\.)?$/i.exec(
     discounts[0].innerText.trim().replace(/(\d)\s+(?=\d)/g,'$1'));
   return amount && Number(amount[1].replace(',','.')) > 0 ? 'applied' : 'unconfirmed';
 }
 const inputs = all('input[name=promocode]'), input = inputs[0], form = input && input.form;
 if (inputs.length !== 1 || !form || !visible(input)) return 'layout_changed';
 const submit = form.querySelector('button[name=validatepromo],input[type=submit][name=validatepromo]');
 const token = form.querySelector('input[type=hidden][name=token]');
 if (form.method !== 'post' || form.action !== location.href || form.enctype !== 'application/x-www-form-urlencoded' ||
     (form.target && form.target !== '_self') || !submit || !visible(submit) || submit.type !== 'submit' || submit.disabled ||
     ['formaction','formenctype','formtarget','formmethod'].some(k=>submit.hasAttribute(k)) ||
     !token || !token.value || token.disabled || input.type !== 'text' || input.disabled || input.readOnly)
    return 'layout_changed';
 const controls = Array.from(form.elements).filter(e=>e.name && !e.disabled);
 if (controls.length !== 3 || ![input,token,submit].every(e=>controls.includes(e))) return 'blocked';
 if (input.value) return 'unconfirmed';
 input.scrollIntoView({block:'center'}); input.focus();
 return document.activeElement===input ? 'ready' : 'layout_changed';
})"""


def _inspect(pipe, coupon):
    return pipe.call("Runtime.evaluate", expression=_INSPECT + "(" + json.dumps(coupon) + ")",
                     returnByValue=True)["result"].get("value")


def _loaded(pipe):
    while not pipe.loaded:
        pipe.event(pipe.message())
    pipe.loaded = False


def _apply(pipe, gate):
    info = pipe.call("Target.getTargets")["targetInfos"]
    target = next(t for t in info if t["type"] == "page")
    pipe.call("Browser.setDownloadBehavior", behavior="deny")
    pipe.session = pipe.call("Target.attachToTarget", targetId=target["targetId"], flatten=True)["sessionId"]
    pipe.call("Page.enable")
    pipe.call("Network.setBypassServiceWorker", bypass=True)
    pipe.call("Fetch.enable", patterns=[{"urlPattern": "*", "requestStage": "Request"}])
    gate.notify("cart")
    if "errorText" in pipe.call("Page.navigate", url=gate.origin + _CART):
        return "blocked"
    _loaded(pipe)
    code = _inspect(pipe, gate.coupon)
    pipe.frame()
    if code == "applied":
        return "already_applied"
    if code != "ready":
        return code if code in _CODES else "unconfirmed"
    for i, ch in enumerate(gate.coupon):
        pipe.call("Input.insertText", text=ch)
        expression = ("document.activeElement === document.querySelector('input[name=promocode]') && "
                      "document.activeElement.value === " + json.dumps(gate.coupon[:i+1]))
        if pipe.call("Runtime.evaluate", expression=expression)["result"].get("value") is not True:
            return "layout_changed"
        gate.notify("typing", length=i+1)
    gate.notify("validate")
    gate.armed = True
    submit = """(() => {
      const form = document.activeElement.form;
      if (!form || !form.checkValidity()) return false;
      form.requestSubmit(form.querySelector('[name=validatepromo]'));
      return true;
    })()"""
    if pipe.call("Runtime.evaluate", expression=submit)["result"].get("value") is not True:
        return "layout_changed"
    _loaded(pipe)
    result = _inspect(pipe, gate.coupon)
    pipe.frame()
    if gate.sent and gate.complete and result in ("applied", "rejected", "login_required", "captcha_required"):
        return result
    return "unconfirmed"


def _work(provider, account, coupon):
    b._checked(provider, account, "session_check")
    if os.geteuid() == 0 or not _allowed(provider, coupon):
        return "blocked"
    home = pwd.getpwuid(os.geteuid()).pw_dir
    with b._locked(home, provider, account) as profile:
        gate = _Cart(profile, provider, account, coupon)
        gate.notify("session", "profile")
        if not gate.verified(account):
            return "login_required"
        gate.view = "cart"
        with b._slot(home), tempfile.TemporaryDirectory(dir=str(profile)) as tmp:
            with b._chrome(tmp, False) as (send, recv, proc):
                pipe = b._Pipe(send, recv, proc, gate, time.monotonic() + 30)
                try:
                    result = _apply(pipe, gate)
                except b._Stop as exc:
                    reason = exc.args[0]
                    if reason in ("login_required", "captcha_required"):
                        gate.clear_verified()
                    if gate.sent and reason in ("timeout", "unavailable"):
                        return "unconfirmed"
                    raise
            if result in ("login_required", "captcha_required"):
                gate.clear_verified()
            elif result in ("applied", "already_applied", "rejected", "other_code", "no_cart"):
                gate.mark_verified(account)
            return result


if __name__ == "__main__":
    os.umask(0o077)
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        outcome = _work(*sys.argv[1:])
    except b._Stop as e:
        outcome = e.args[0] if e.args and e.args[0] in _CODES else "unconfirmed"
    except Exception:
        outcome = "unconfirmed"
    print(json.dumps(outcome))
