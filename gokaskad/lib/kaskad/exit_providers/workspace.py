"""Tabbed Chromium for one authenticated panel owner. Only input events and private frames cross the pipe."""
import contextlib
import hashlib
import json
import os
import pwd
from pathlib import Path
import re
import select
import selectors
import socket
import socketserver
import sys
import threading
import time
from urllib.parse import urlsplit

if "b" not in globals():
    from . import browser as b
    from .operations import _WEB as ROUTES

# Resolved destinations of product.HOSTING short links. Never let a URL
# shortener choose a network origin (or receive a cabinet session).
REFERRALS = {"adminvps": "https://my.adminvps.ru/aff.php?aff=27997",
             "cloudvps": "https://client.cloudvps.by/aff.php?aff=216",
             "aeza": "https://my-aeza.net/?ref=523099"}
SECTIONS = ("cabinet", "tickets", "dns_a", "buy_domain", "add_ipv4", "change_ip", "services")
LIMIT = 6
_SITES = (*REFERRALS, "iwtsy")
_WIDGET_STATUS = """(() => {
 if (!document.querySelector('.btn-recaptcha-invisible,.g-recaptcha,#divDynamicRecaptcha')) return '';
 if (typeof window.grecaptcha?.render === 'function' && document.querySelector('iframe[src*="/recaptcha/"]'))
   return 'ready';
 return performance.now() > 10000 ? 'missing' : 'loading';
})()"""


_SIGNED = """(() => !!document.querySelector('a[href="logout.php"],a[href="/logout.php"],a[href="/logout"],a[href="logout"],form[action="/logout"]')
 && !document.querySelector('form[action*="dologin"] input[type="password"]'))()"""


def _public_ip(ip):
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
        return False
    # Only native global unicast. Exclude mapped, transition and NAT64 addresses.
    return ip.version == 4 or (int(ip) >> 125 == 1 and not ip.sixtofour and not ip.teredo)


def _web_host(host):
    if not isinstance(host, str) or not host or len(host) > 253 or "%" in host:
        return False
    try:
        return _public_ip(b.ipaddress.ip_address(host))
    except ValueError:
        labels = host.lower().rstrip(".").split(".")
        return (len(labels) > 1 and labels[-1] not in ("localhost", "local", "internal", "lan", "home")
                and not labels[-1].isdigit()
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in labels))


def _connect_web(host, port):
    if port not in (80, 443) or not _web_host(host):
        raise OSError("blocked")
    peers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not peers or any(not _public_ip(b.ipaddress.ip_address(p[4][0])) for p in peers):
        raise OSError("blocked")
    # Connect to the checked sockaddr itself. Never resolve the name a second time.
    for family, kind, proto, _, addr in peers[:4]:
        conn = socket.socket(family, kind, proto)
        conn.settimeout(5)
        try:
            conn.connect(addr)
            if conn.getsockname()[0] == conn.getpeername()[0]:
                raise OSError("local")
            return conn
        except OSError:
            conn.close()
    raise OSError("offline")


class _BrowserConnection(socketserver.BaseRequestHandler):
    """Chromium SOCKS5 CONNECT on loopback. Never parse, log or rewrite page traffic."""

    def handle(self):
        client = self.request
        client.settimeout(8)
        try:
            with client.makefile("rb", buffering=0) as stream:
                def take(n):
                    buf = bytearray(n)
                    pos = 0
                    while pos < n:
                        size = stream.readinto(memoryview(buf)[pos:])
                        if not size:
                            raise EOFError
                        pos += size
                    return bytes(buf)

                version, count = take(2)
                if version != 5 or 0 not in take(count):
                    return
                client.sendall(b"\x05\x00")
                if take(3) != b"\x05\x01\x00":
                    return
                kind = take(1)[0]
                if kind == 3:
                    host = take(take(1)[0]).decode("ascii")
                elif kind in (1, 4):
                    host = str(b.ipaddress.ip_address(take(4 if kind == 1 else 16)))
                else:
                    return
                port = int.from_bytes(take(2), "big")
            try:
                server = _connect_web(host, port)
            except OSError:
                client.sendall(b"\x05\x02\x00\x01" + bytes(6))
                return
            with server:
                client.sendall(b"\x05\x00\x00\x01" + bytes(6))
                while not self.server.done.is_set():
                    ready, _, _ = select.select([client, server], [], [], 2)
                    for src in ready:
                        chunk = src.recv(65536)
                        if not chunk:
                            return
                        (server if src is client else client).sendall(chunk)
        except (EOFError, OSError, ValueError):
            pass


class _BrowserNetwork(socketserver.ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self):
        self.slots = threading.BoundedSemaphore(64)
        self.done = threading.Event()
        super().__init__(("127.0.0.1", 0), _BrowserConnection)

    def verify_request(self, request, client_address):
        return self.slots.acquire(blocking=False)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


@contextlib.contextmanager
def _web_transport():
    with _BrowserNetwork() as server:
        thread = threading.Thread(target=server.serve_forever, args=(.1,), daemon=True)
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.done.set()
            server.shutdown()
            thread.join()


def _site(url):
    if not isinstance(url, str) or not url.startswith(("https://", "http://")) or len(url) > 12288 or any(
            c in url for c in ("\\", "\r", "\n", "\t", " ", "\0")):
        return None
    try:
        u = urlsplit(url)
        if (u.username is not None or not _web_host(u.hostname)
                or u.port not in (None, 443 if u.scheme == "https" else 80)):
            return None
    except ValueError:
        return None
    if u.scheme != "https" or u.hostname not in b._WORKSPACE_HOSTS:
        return "web"
    for site in ("adminvps", "cloudvps", "iwtsy"):
        if site in u.hostname:
            return site
    return "aeza"


def command(events):
    if not isinstance(events, list) or len(events) != 1 or not isinstance(events[0], list) or not events[0]:
        return False
    op, *args = events[0]
    if op in ("back", "forward", "reload", "home", "select_all"):
        return not args
    if op == "open_link":
        return len(args) == 2 and all(type(v) is int and 0 <= v < n for v, n in zip(args, (1280, 800)))
    if op in ("switch", "drop"):
        return len(args) == 1 and type(args[0]) is int and 0 < args[0] < 2**31
    if op in ("link", "go"):
        return len(args) == 1 and bool(_site(args[0])) and len(args[0]) <= 4096
    if op == "new":
        return len(args) == 2 and args[0] in _SITES and args[1] in (("cabinet",) if args[0] == "iwtsy" else SECTIONS)
    return False


def public(data):
    """Reconstruct metadata, excluding paths, titles, IDs of browser targets and input."""
    rows, active, signed = (data.get(k) for k in ("tabs", "active", "signed"))
    expired = data.get("expired", [])
    if not (isinstance(rows, list) and 1 <= len(rows) <= LIMIT and type(active) is int and
            isinstance(signed, list) and len(signed) <= 3 and all(s in _SITES[:3] for s in signed) and
            isinstance(expired, list) and len(expired) <= 3 and all(s in _SITES[:3] and s not in signed for s in expired)):
        return None
    tabs = []
    for t in rows:
        if (not isinstance(t, dict) or type(t.get("id")) is not int or not 0 < t["id"] < 2**31 or
                t.get("site") not in (*_SITES, "web") or
                t.get("section") not in (*SECTIONS, "page", "login")):
            return None
        scheme = t.get("scheme", "https")
        name = t.get("host")
        if scheme == "about" and name == "blank" and t["site"] == "web":
            tabs.append(dict(id=t["id"], host="blank", site="web", section="page", scheme="about"))
            continue
        if not _web_host(name) or scheme not in ("http", "https") or _site(scheme + "://" + (
                "[" + name + "]" if ":" in name else name)) != t["site"]:
            return None
        tabs.append(dict(id=t["id"], host=name, site=t["site"], section=t["section"], scheme=scheme))
    if len({t["id"] for t in tabs}) != len(rows) or not any(t["id"] == active for t in tabs):
        return None
    out = dict(tabs=tabs, active=active, signed=signed, back=data.get("back") is True, forward=data.get("forward") is True)
    if expired:
        out["expired"] = expired
    if data.get("notice") in ("limit", "blocked", "memory", "offline", "captcha", "captcha_wait", "captcha_failed"):
        out["notice"] = data["notice"]
    return out


def _headroom():
    if sys.platform == "linux":
        try:
            path = Path("/proc/self/cgroup").read_text().strip()
            if path.startswith("0::/system.slice/k3-partner-login-") and ".." not in path:
                root = Path("/sys/fs/cgroup") / path[4:]
                return (int((root / "memory.max").read_text()) - int((root / "memory.current").read_text())) // 1048576
        except (OSError, ValueError):
            pass
    return None


class _Tabs:
    def __init__(self, pipe, primary, account, stack, home, aeza_state):
        self.p, self.primary, self.account = pipe, primary, account
        self.stack, self.home, self.aeza_state = stack, home, aeza_state
        self.tabs, self.contexts, self.gates, self.signed = {}, {}, {}, set()
        self.awaiting_login, self.expired = set(), set()
        self.active = self.counter = 0
        self.notice = None
        self.digest = None
        self.root("Browser.setDownloadBehavior", behavior="deny")
        self.blank = {t["targetId"] for t in self.targets()}

    def root(self, method, **kw):
        current = self.p.session
        try:
            self.p.session = None
            return self.p.call(method, **kw)
        finally:
            self.p.session = current

    def targets(self):
        return [t for t in self.root("Target.getTargets")["targetInfos"] if t["type"] == "page"]

    def profile(self, site):
        return self.account if site == self.primary else "default"

    def focus(self, number):
        self.active = number
        self.p.session = self.tabs[number]["session"]
        self.p.call("Page.bringToFront")
        self.digest = None

    def attach(self, target, site, url):
        self.counter += 1
        session = self.root("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        self.tabs[self.counter] = dict(target=target, session=session, site=site, url=url)
        self.focus(self.counter)
        self.p.call("Page.enable")
        self.p.call("Emulation.setDeviceMetricsOverride", width=self.p.size[0], height=self.p.size[1],
                    deviceScaleFactor=b._display_scale(self.p.size), mobile=False)

    def navigate(self, url):
        if not _site(url):
            self.notice = "blocked"
            return False
        reply = self.p.call("Page.navigate", url=url)
        if reply.get("errorText"):
            self.notice = "offline"
            return False
        self.digest = None
        return True

    def add(self, site, section="cabinet", url=None, fresh=False):
        if len(self.tabs) >= LIMIT:
            self.notice = "limit"
            return
        free = _headroom()
        if self.tabs and free is not None and free < (96 if site in self.contexts else 150):
            self.notice = "memory"
            return
        if url is None:
            url = ("https://iwtsy.com/" if site == "iwtsy" else ROUTES[site][
                "add_ipv4" if section == "services" else section])
        first = site not in self.contexts
        if first:
            if fresh:
                # An explicit new login did not test the saved session.
                self.awaiting_login.add(site)
            # The default Chrome profile belongs exclusively to the Aeza SPA.
            # Every other host uses an ephemeral, separate browser context.
            self.contexts[site] = {} if site == "aeza" else dict(browserContextId=self.root(
                "Target.createBrowserContext", disposeOnDetach=True)["browserContextId"])
            if site != "aeza":
                self.root("Browser.setDownloadBehavior", behavior="deny", **self.contexts[site])
        target = self.root("Target.createTarget", url="about:blank", **self.contexts[site])["targetId"]
        self.attach(target, site, url)
        if first and site in ("adminvps", "cloudvps"):
            profile = self.stack.enter_context(b._locked(self.home, site, self.profile(site)))
            gate = self.gates[site] = b._Gate(profile, "login", site)
            if not fresh and gate.verified(self.profile(site)):
                cookies = [dict(name=c.name, value=c.value, url=gate.origin + "/", path="/", secure=True,
                                httpOnly=True, **({"expires": c.expires} if c.expires else {}))
                           for c in gate.cookies if gate.portable(c)]
                if cookies:
                    self.p.call("Network.setCookies", cookies=cookies)
            else:
                # Visit the partner's attribution endpoint in the SAME tab and
                # cookie jar as the form. Only the host decides bonus eligibility.
                self.navigate(REFERRALS[site])
                if section == "cabinet" and url == ROUTES[site]["cabinet"]:
                    url = gate.origin + "/login"
        if first and site == "aeza" and fresh and section == "cabinet" and url == ROUTES[site]["cabinet"]:
            url = REFERRALS[site]
        if self.navigate(url):
            self.tabs[self.active]["url"] = url
            self.notice = None

    def sync(self):
        targets = {t["targetId"]: t for t in self.targets()}
        self.blank.intersection_update(targets)
        prior = {tab["target"]: tab for tab in self.tabs.values()}
        for number, tab in list(self.tabs.items()):
            target = targets.get(tab["target"])
            if target is None:
                del self.tabs[number]
            elif _site(target["url"]):
                tab["url"] = target["url"]
        # Keep JS and target=_blank popups in their opener's actual context.
        # Replaying them in a fresh tab breaks POST, OAuth and window.opener.
        for key, target in targets.items():
            if key in prior or key in self.blank:
                continue
            site = _site(target["url"])
            if not site or len(self.tabs) >= LIMIT:
                if target["url"] in ("", "about:blank") and len(targets) <= LIMIT + len(self.blank):
                    continue
                self.root("Target.closeTarget", targetId=key)
                self.notice = "limit" if site else "blocked"
                continue
            owner = next((name for name, ctx in self.contexts.items() if ctx and
                          ctx.get("browserContextId") == target.get("browserContextId")), None)
            if owner is None:
                owner = "aeza" if "aeza" in self.contexts else "web"
            self.attach(key, owner, target["url"])
        if not self.tabs:
            raise b._Stop("timeout")
        if self.active not in self.tabs:
            self.focus(next(reversed(self.tabs)))

    def history(self):
        h = self.p.call("Page.getNavigationHistory")
        i, entries = h["currentIndex"], h["entries"]
        return {d: entries[i+d]["id"] for d in [-1, 1]
                if 0 <= i+d < len(entries) and _site(entries[i+d]["url"])}

    def action(self, op, *args):
        self.notice = None
        self.digest = None
        current = self.tabs[self.active]
        if op == "new":
            self.add(*args)
        elif op == "switch":
            if args[0] in self.tabs:
                self.focus(args[0])
        elif op == "drop":
            if args[0] in self.tabs and len(self.tabs) > 1:
                target = self.tabs.pop(args[0])["target"]
                self.blank.add(target)
                self.root("Target.closeTarget", targetId=target)
                if self.active not in self.tabs:
                    self.focus(next(reversed(self.tabs)))
        elif op in ("back", "forward"):
            entry = self.history().get(-1 if op == "back" else 1)
            if entry is not None:
                self.p.call("Page.navigateToHistoryEntry", entryId=entry)
        elif op == "reload":
            self.p.call("Page.reload")
        elif op == "home":
            site = current["site"]
            if site == "web":
                origin = urlsplit(current["url"])
                self.navigate(origin.scheme + "://" + origin.netloc + "/")
            else:
                self.navigate("https://iwtsy.com/" if site == "iwtsy" else ROUTES[site]["cabinet"])
        elif op in ("go", "link"):
            site = _site(args[0])
            if not site:
                self.notice = "blocked"
            elif op == "go" and site == current["site"]:
                self.navigate(args[0])
            else:
                # A Chromium target cannot switch contexts. Keep the old tab
                # and open the address with the destination's own profile.
                self.add(site, url=args[0])
        elif op == "select_all":
            self.p.call("Input.dispatchKeyEvent", type="rawKeyDown", key="a", code="KeyA", modifiers=2,
                        windowsVirtualKeyCode=65, commands=["selectAll"])
            self.p.call("Input.dispatchKeyEvent", type="keyUp", key="a", code="KeyA", windowsVirtualKeyCode=65)
        elif op == "open_link" and all(a < dim for a, dim in zip(args, self.p.size)):
            # Ctrl/Cmd+click opens only a real HTTPS anchor, never submits a form.
            x, y = args
            link = self.p.inspect("document.elementFromPoint(%d,%d)?.closest('a[href]')?.href" % (x, y))
            if _site(link):
                self.add(_site(link), url=link)
            else:
                self.notice = "blocked"

    def _login_state(self, site, signed):
        if signed:
            self.signed.add(site)
            self.awaiting_login.discard(site)
            self.expired.discard(site)
        elif site not in self.awaiting_login:
            # A restored session can land on the login form before this
            # worker has ever seen a signed dashboard. Report it just once.
            if site != "aeza":
                self.gates[site].clear_verified()
            self.signed.discard(site)
            self.awaiting_login.add(site)
            self.expired.add(site)

    def check(self):
        tab = self.tabs[self.active]
        site = tab["site"]
        tab.pop("widget", None)
        # Verify the real frame origin; a marketing page or a cross-site
        # redirect cannot attest to an authenticated dashboard.
        frame = self.p.call("Page.getFrameTree")["frameTree"]["frame"]
        url = frame.get("url", "")
        if frame.get("unreachableUrl"):
            self.notice = "offline"
            return
        if not _site(url):
            # Never put the previous site's identity above an opaque document.
            tab["url"] = "about:blank"
            return
        tab["url"] = url
        if site not in REFERRALS or not url.startswith("https://" + b._HOSTS[site] + "/"):
            return
        if site == "cloudvps" and urlsplit(url).path in ("/login", "/login.php", "/register.php"):
            # Read only widget readiness. The owner completes any challenge in Chromium.
            tab["widget"] = {"ready":"captcha", "loading":"captcha_wait", "missing":"captcha_failed"}.get(
                self.p.inspect(_WIDGET_STATUS))
        if site == "aeza":
            state = self.p.inspect(self.aeza_state)
            if state == "signed":
                self._login_state(site, True)
            elif state == "page" and urlsplit(url).path.rstrip("/") in ("/auth", "/auth/login"):
                self._login_state(site, False)
            return
        gate = self.gates[site]
        if not self.p.inspect(_SIGNED):
            if urlsplit(url).path in ("/login", "/login.php") and self.p.inspect(
                    '!!document.querySelector("input[type=password]")'):
                self._login_state(site, False)
            return
        # Only portable host-only HTTPS session cookies, never browser storage,
        # DOM values or cookies from other sites. This stays inside the worker.
        rows = self.p.call("Network.getCookies", urls=[gate.origin + "/"])["cookies"]
        saved = []
        for c in rows:
            if (c.get("domain") == gate.host and c.get("path") == "/" and c.get("httpOnly") and c.get("secure")
                    and not c.get("partitionKey")):
                with contextlib.suppress(b._Stop):
                    expiry = None if c["session"] else int(c["expires"])
                    saved.append(b._transfer_cookie([c["name"], c["value"], expiry], site))
        if saved:
            previous = gate._digest()
            gate.cookies.clear()
            for cookie in saved:
                gate.cookies.set_cookie(cookie)
            if previous != gate._digest() or not gate.verified(self.profile(site)):
                gate._save()
                gate.mark_verified(self.profile(site))
            if gate.verified(self.profile(site)):
                self._login_state(site, True)

    def reply(self, send):
        history = self.history()
        tabs = []
        for number, tab in self.tabs.items():
            url = tab["url"]
            if url == "about:blank":
                tabs.append(dict(id=number, site="web", host="blank", scheme="about", section="page"))
                continue
            host = urlsplit(url).hostname
            site = _site(url)
            section = next((k for k, v in ROUTES.get(site, {}).items() if v == url), "page")
            if urlsplit(url).path in ("/login", "/login.php", "/auth/login"):
                section = "login"
            if section == "add_ipv4":
                section = "services"
            tabs.append(dict(id=number, site=site, host=host, scheme=urlsplit(url).scheme, section=section))
        frame = self.p.frame()
        if len(frame) > 1120000:
            frame = self.p.call("Page.captureScreenshot", format="jpeg", quality=64, fromSurface=True)["data"]
        stamp = hashlib.sha256(frame.encode("ascii")).digest()
        send(code="page", tabs=tabs, active=self.active, back=-1 in history, forward=1 in history,
             notice=self.notice or self.tabs[self.active].get("widget"), signed=sorted(self.signed),
             expired=sorted(self.expired), frame=frame if stamp != self.digest else "")
        self.expired.clear()
        self.digest = stamp


def run(window, valid, reply, aeza_state, desktop, mobile, provider, account, device, mode, section):
    b._checked(provider, account, "login", True)
    if not os.geteuid() or account == "review_guest" or section not in SECTIONS or mode not in ("browse", "wizard", "login"):
        raise b._Stop("blocked")
    home = pwd.getpwuid(os.geteuid()).pw_dir
    with contextlib.ExitStack() as stack:
        stack.enter_context(b._slot(home))
        aeza = stack.enter_context(b._locked(home, "aeza", account if provider == "aeza" else "default"))
        folder = aeza / "web"
        folder.mkdir(mode=0o700, exist_ok=True)
        if not b._private(folder, os.geteuid()):
            raise b._Stop("blocked")
        # This only selects the initial URL. An existing directory never
        # authorises the next step. check() must see a signed-in dashboard.
        first_aeza_visit = provider == "aeza" and not b._chrome_profile(folder).is_dir()
        port = stack.enter_context(_web_transport())
        size = mobile if device == "mobile" else desktop
        channel = stack.enter_context(b._chrome(str(folder), False, signin=True, aeza_page=True,
                                               workspace=True, web_port=port, display_size=size))
        p = window(*channel, b._Gate(aeza, "login", "aeza"), time.monotonic() + 600)
        p.size = size
        # Chromium handles all resources, including third-party frames and fonts.
        # Never expose a DevTools handle or script RPC to the controlling page.
        tabs = _Tabs(p, provider, account, stack, home, aeza_state)
        last = active = time.monotonic()
        deadline = p.deadline
        p.deadline = min(deadline, last + 21)
        # An expired status in the panel need not mean an expired session
        # at the provider. The wizard should try the saved profile first.
        tabs.add(provider, section, fresh=mode == "login" or first_aeza_visit)
        sel = stack.enter_context(selectors.DefaultSelector())
        sel.register(p.recv, selectors.EVENT_READ)
        sel.register(sys.stdin, selectors.EVENT_READ)
        while p.remaining():
            now = time.monotonic()
            if now-last > 40 or now-active > 240:
                raise b._Stop("timeout")
            ready = sel.select(0 if b"\0" in p.buf else .5)
            if b"\0" in p.buf or any(k.fd == p.recv for k, _ in ready):
                p.event(p.message())
            if not any(k.fd == sys.stdin.fileno() for k, _ in ready):
                continue
            data = json.loads(sys.stdin.buffer.readline(16385) or b"null")
            if data is None:
                return
            last = time.monotonic()
            p.deadline = min(deadline, last + 21)
            events = data["events"]
            tabs.sync()
            if events and data["tab"] == tabs.active:
                active = last
                if command(events):
                    tabs.action(*events[0])
                elif valid(events, p.size):
                    p.drive(events)
                else:
                    raise b._Stop("blocked")
            # A navigation may swap the main frame. Only retry the display
            # reads; input and form submissions have already been consumed.
            for attempt in range(8):
                try:
                    tabs.sync()
                    tabs.check()
                    if mode == "wizard" and provider in tabs.signed:
                        reply(code="signed")
                        return
                    tabs.reply(reply)
                    p.deadline = deadline
                    break
                except b._Stop as exc:
                    if exc.args != ("unavailable",) or attempt == 7:
                        raise
                    time.sleep(.12)
