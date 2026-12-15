"""One anonymous, user-initiated check of Aeza's public cabinet landing page.

The check does not load the SPA, authenticate, open an existing browser
profile, or use an API key. Normal provider jobs keep their existing gates.
"""
from html.parser import HTMLParser
import json
import re
import os
from pathlib import Path
import pwd
import sys
import tempfile
import time

if __name__ != "__main__":
    from . import browser as b


_CODES = ("reachable", "login_required", "captcha_required", "layout_changed",
          "blocked", "busy", "timeout", "unavailable")


def _source():
    # Feed only the two installed modules into the isolated worker, as for promo.py.
    prefix = "import types\nb=types.ModuleType('partner_browser')\nexec(%r,b.__dict__)\n" % Path(b.__file__).read_bytes()
    return prefix.encode() + Path(__file__).read_bytes()


def check(*, visual=False):
    """Return only the recognized page status. Reachability does not imply a session."""
    try:
        raw = b._stream(b._command() + ["aeza-render" if visual is True else "aeza-check"], _source(), lambda _: None)
        value = json.loads(raw) if len(raw) <= 64 else None
        code = value if value in _CODES else "unavailable"
    except b._Stop as exc:
        code = exc.args[0] if exc.args and exc.args[0] in _CODES else "unavailable"
    except Exception:
        code = "unavailable"
    return {"ok": code == "reachable", "code": code}


class _Landing(b._Gate):
    """One root document only. No redirects, login, JS, cookies on disk or form submissions."""
    def __init__(self, temporary_profile):
        super().__init__(temporary_profile, "session_check", "aeza")
        self.persist = False
        self.fetched = False

    def fetch(self, request, kind, timeout):
        if (self.fetched or kind != "Document" or request.get("method") != "GET"
                or request.get("url") != "https://my.aeza.net/" or request.get("postData")
                or request.get("hasPostData") or list(self.cookies)):
            raise b._Stop("blocked")
        self.fetched = True
        status, headers, body = super().fetch(request, kind, timeout)
        if status != 200:
            raise b._Stop("blocked")
        headers["Content-Security-Policy"] = "default-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
        return status, headers, body


class _Shell(HTMLParser):
    """Same static markers as the renderer. Ignore scripts, links and inline handlers."""
    def __init__(self):
        super().__init__()
        self.title = ""
        self.in_title = self.root = self.login = self.captcha = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.in_title = tag == "title"
        self.root |= tag == "div" and a.get("id") == "root"
        self.login |= ((tag == "input" and a.get("type") == "password") or
                       (tag == "form" and (a.get("action") or "").endswith("/login")))
        self.captcha |= ((tag == "input" and a.get("name") == "captcha") or a.get("id") == "challenge-form"
                         or bool(set((a.get("class") or "").split()) & {"g-recaptcha", "h-captcha", "cf-turnstile"}))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data

    def inspect(self, body):
        self.feed(body.decode("utf-8", "replace"))
        self.close()
        if self.captcha:
            return "captcha_required"
        if self.login:
            return "login_required"
        pattern = r"(personal account|личный кабинет)\s*//\s*a[ée]za"  # i18n: skip — provider title
        return "reachable" if self.root and re.fullmatch(pattern, self.title.strip().lower()) else "layout_changed"


_INSPECT_ROOT = r"""// # i18n: skip — public page markers
(() => {
    if (location.href !== "https://my.aeza.net/" || document.contentType !== "text/html")
        return "blocked";
    if (document.querySelector('input[name="captcha"], .g-recaptcha, .h-captcha, .cf-turnstile, #challenge-form'))
        return "captcha_required";
    if (document.querySelector('input[type="password"], form[action$="/login"]'))
        return "login_required";
    const title = document.title.trim().toLowerCase();
    if (/^(personal account|личный кабинет)\s*\/\/\s*a[ée]za$/.test(title) && document.querySelector("div#root"))
        return "reachable";
    return "layout_changed";
})()
"""


def _work(*, visual=False):
    if os.geteuid() == 0 or (visual and (not b._room_for_chrome() or not b._binary())):
        return "unavailable"
    home = pwd.getpwuid(os.geteuid()).pw_dir
    with b._slot(home), tempfile.TemporaryDirectory(dir=str(Path(home) / ".k3-partners")) as tmp:
        gate = _Landing(Path(tmp))
        if not visual:
            # The panel is capped at 25% CPU. Do not occupy a renderer just to
            # verify the public landing page. No account cookies or subrequests.
            _, _, body = gate.fetch({"method": "GET", "url": gate.start_url()}, "Document", 8)
            return _Shell().inspect(body)
        with b._chrome(tmp, False) as (send, recv, proc):
            pipe = b._Pipe(send, recv, proc, gate, time.monotonic() + b._TIMEOUT)
            result = pipe.open(gate.action)
            if pipe.documents != 1 or not gate.fetched:
                return "blocked"
            if result.get("code") in ("captcha_required", "login_required"):
                return result["code"]
            # Discard even a positive result from the generic WHMCS inspector.
            inspected = pipe.call("Runtime.evaluate", expression=_INSPECT_ROOT, returnByValue=True)
            code = inspected["result"].get("value")
            return code if code in _CODES else "layout_changed"


if __name__ == "__main__":
    import resource
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        if sys.argv[1:] in (["aeza-check"], ["aeza-render"]):
            status = _work(visual=sys.argv[1] == "aeza-render")
        else:
            status = "blocked"
    except b._Stop as exc:
        status = exc.args[0] if exc.args and exc.args[0] in _CODES else "unavailable"
    except (TimeoutError, b.socket.timeout):
        status = "timeout"
    except Exception:
        status = "unavailable"
    print(json.dumps(status))
