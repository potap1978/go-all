"""Private Chromium sign-in and tabbed partner workspace.

The worker runs as kaskad-browser, never as the HTTP service user. Only an
authenticated owner with the matching tab handle can drive it. Only the owner can navigate partner sites.
No RPC for script evaluation, extracting DOM, passwords or cookie export.
Only this owner sees transient frames. They are never part of the job queue,
recordings, AI context, MCP, status documents, audit log or Telegram.
"""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import pwd
import re
import resource
import secrets
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

if __name__ != "__main__" and "b" not in globals():
    from . import browser as b, workspace as ws


_VIEW = (1280, 800)
_MOBILE = (420, 670)
_MAX_FRAME = 1200000
_KEYS = {"Tab": 9, "Backspace": 8, "Enter": 13, "Delete": 46, "ArrowLeft": 37,
         "ArrowRight": 39, "Home": 36, "End": 35, "ArrowDown": 40, "ArrowUp": 38}
_ERRORS = ("blocked", "layout_changed", "unavailable", "busy", "timeout", "low_memory", "login_required", "oom_killed")
_LIMIT = 600


def _valid(events, size=_VIEW):
    if not isinstance(events, list) or len(events) > 24:
        return False
    for ev in events:
        if not isinstance(ev, list) or not ev:
            return False
        if ev[0] in ("tap", "move") and len(ev) == 3:
            if not all(type(v) is int and 0 <= v < size for v, size in zip(ev[1:], size)):
                return False
        elif ev[0] == "wheel" and len(ev) in (2, 4):
            if type(ev[1]) is not int or abs(ev[1]) > 720:
                return False
            if not all(type(v) is int and 0 <= v < dim for v, dim in zip(ev[2:], size)):
                return False
        elif ev[0] == "key" and len(ev) == 2:
            if not isinstance(ev[1], str) or ev[1] not in _KEYS:
                return False
        elif ev[0] == "text" and len(ev) == 2:
            if not isinstance(ev[1], str) or not 1 <= len(ev[1]) <= 512 or not ev[1].isprintable():
                return False
        else:
            return False
    return True


def _aeza_allowed(method, url, kind):
    # Only native sign-in and static reads on the one HTTPS origin. Neither
    # checkout nor service mutations belong in an interactive login.
    if not isinstance(url, str) or not url.startswith("https://my.aeza.net/"):
        return False
    path = urlsplit(url).path
    if any(x in path for x in ("..", "\\", "%", "//")):
        return False
    if method == "GET":
        if kind == "Document":
            return path in ("/", "/auth", "/auth/login") or path.startswith("/auth/login/")
        return kind in ("Script", "Stylesheet", "Image", "Font", "Fetch", "XHR", "Manifest", "Other")
    return (method == "POST" and kind in ("Fetch", "XHR")
            and bool(re.fullmatch(r"/api/(?:v[0-9]+/)?(?:auth|authentication|login)(?:/[a-zA-Z0-9_-]+){0,4}", path)))


# Only static predicates for the native provider page. No field values are read.
_AEZA_STATE = r"""(() => {
 if (location.origin !== 'https://my.aeza.net') return 'waiting';
 if (/^\/auth(\/|$)/.test(location.pathname)) return document.querySelector(
     'input[type=password],input[type=email],input[name=email],input[autocomplete=username],input[autocomplete=one-time-code]'
 ) ? 'page' : 'waiting';
 if (document.querySelector('a[href="/services"],a[href="/billing"],a[href="/logout"],a[href="/tickets"]')
     && !document.querySelector('input[type=password],input[type=email]')) return 'signed';
 return 'waiting';
})()"""

# WHMCS pages come through the existing fixed-origin gate with JS and external
# styles disabled. Keep the original form, fields, errors, submit and captcha.
# Use the original document when the partner theme loads. Keep a fallback for unstyled forms.
_WH_VIEW = r"""(() => {
 const form=document.querySelector('input[type=password],input[name=code],input[name=captcha],input[autocomplete=one-time-code]')?.form;
 if (!form) return false;
 if (Array.from(document.styleSheets).some(s => s.href && /(?:theme|all\.min)\.css/.test(s.href) && !s.href.includes('/assets/css/fontawesome-')) &&
     form.getBoundingClientRect().height && form.querySelector('input:not([type=hidden])')?.getBoundingClientRect().width) return true;
 if (!document.getElementById('k3-viewport')) {
   const style=document.createElement('style');
   style.id='k3-viewport';
   style.textContent='html,body{background:#fff!important;color:#1e2734!important;font:16px/1.45 system-ui!important;margin:0!important;padding:0!important}'+
    'header,footer,nav,svg,iframe,script,.modal,.navbar,.social-signin,.social-sign-in,.providerLinkingFeedback,.hidden,.d-none,.tooltip{display:none!important}'+
    'body{padding:4vh 24px!important;background:#f4f6f9!important;text-align:center;min-height:90vh}form{margin:0 auto!important;max-width:420px!important;background:white;text-align:left;padding:24px;border:1px solid #e0e5ef;border-radius:16px}label{display:block;margin:8px 0 4px}'+
    'input:not([type=hidden],[type=checkbox],[type=radio]),button[type=submit],select{display:block;box-sizing:border-box;width:100%;padding:10px;margin:4px 0 10px;font:inherit;border:1px solid #aeb6c5;border-radius:9px}'+
    'input[type=submit],button[type=submit]{background:#3454bc;color:white;cursor:pointer}img{max-width:100%}img[src*="verifyimage.php"]{width:155px;height:auto}a{color:#364cb1}.alert{color:#9d2929}';
   document.head.appendChild(style);
   const alert=document.querySelector('[role=alert],.alert-danger');
   const active=document.activeElement, container = document.createElement('main');
   if (alert && alert.offsetHeight && !form.contains(alert) && !alert.contains(form)) container.appendChild(alert);
   const heading = document.querySelector('h1');
   if (heading && !form.contains(heading)) container.appendChild(heading);
   container.appendChild(form);
   document.body.prepend(container);
   for(const node of document.body.children) if(node!==container) node.style.display='none';
   if (form.contains(active)) active.focus({preventScroll:true});
   window.scrollTo(0,0);
 }
 return true;
})()"""


class _Window(b._Pipe):
    size = _VIEW

    def event(self, msg):
        if self.gate.provider != "aeza":
            return super().event(msg)
        if msg.get("sessionId") != self.session:
            return
        if msg.get("method") == "Fetch.requestPaused":
            d = msg["params"]
            req = d["request"]
            if _aeza_allowed(req["method"], req["url"], d["resourceType"]):
                self.post("Fetch.continueRequest", requestId=d["requestId"])
            else:
                self.post("Fetch.failRequest", requestId=d["requestId"], errorReason="BlockedByClient")
        elif msg.get("method") == "Page.loadEventFired":
            self.loaded = True

    def begin(self):
        self.attach()
        self.call("Emulation.setDeviceMetricsOverride", width=self.size[0], height=self.size[1],
                  deviceScaleFactor=b._display_scale(self.size), mobile=False)
        self.call("Page.bringToFront")
        self.call("Page.navigate", url=self.gate.start_url())

    def drive(self, events):
        for command, *args in events:
            if command == "tap":
                x, y = args
                for kind in ("mousePressed", "mouseReleased"):
                    self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
            elif command == "move":
                self.call("Input.dispatchMouseEvent", type="mouseMoved", x=args[0], y=args[1])
            elif command == "wheel":
                x, y = args[1:] or (240, 225)
                self.call("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=args[0])
            elif command == "key":
                key = args[0]
                for kind in ("keyDown", "keyUp"):
                    self.call("Input.dispatchKeyEvent", type=kind, key=key, code=key,
                              windowsVirtualKeyCode=_KEYS[key], nativeVirtualKeyCode=_KEYS[key],
                              text="\r" if kind == "keyDown" and key == "Enter" else "")
            elif command == "text":
                self.call("Input.insertText", text=args[0])

    def inspect(self, expression):
        return self.call("Runtime.evaluate", expression=expression, returnByValue=True)["result"].get("value")

    def state(self):
        if not self.loaded:
            return "waiting"
        if self.gate.provider == "aeza":
            return self.inspect(_AEZA_STATE)
        result = self.inspect(b._INSPECT) or {}
        if result.get("authenticated") is True and self.gate._digest():
            return "signed"
        if self.inspect(_WH_VIEW):
            return "page"
        return "layout_changed"

    def frame(self):
        return self.call("Page.captureScreenshot", format="jpeg", quality=91, fromSurface=True)["data"]


def _reply(**d):
    print(json.dumps(d, separators=(",", ":")), flush=True)


def _human(provider, account, device="desktop"):
    b._checked(provider, account, "login", True)
    if not os.geteuid() or account == "review_guest":
        raise b._Stop("blocked")
    home = pwd.getpwuid(os.geteuid()).pw_dir
    aeza = provider == "aeza"
    with b._locked(home, provider, account) as profile, b._slot(home), contextlib.ExitStack() as stack:
        if not b._room_for_chrome():
            raise b._Stop("low_memory")
        gate = b._Gate(profile, "login", provider)
        gate.persist = False  # never replace a working session on a failed/cancelled login
        if aeza:
            # Chrome retains its own first-party storage, never copied to K3 or the API adapter.
            folder = profile / "web"
            folder.mkdir(mode=0o700, exist_ok=True)
            if not b._private(folder, os.geteuid()):
                raise b._Stop("blocked")
            directory = str(folder)
        else:
            gate.cookies.clear()
            directory = stack.enter_context(tempfile.TemporaryDirectory(dir=str(profile)))
        size = _MOBILE if device == "mobile" else _VIEW
        send, recv, proc = stack.enter_context(b._chrome(directory, False, signin=True, aeza_page=aeza, display_size=size))
        now = time.monotonic()
        window = _Window(send, recv, proc, gate, now + _LIMIT)
        window.size = size
        window.begin()
        last = active = waiting = time.monotonic()
        digest = None
        selector = stack.enter_context(selectors.DefaultSelector())
        selector.register(recv, selectors.EVENT_READ)
        selector.register(sys.stdin, selectors.EVENT_READ)
        # Even while idle, pump navigation and subresource events. A closed tab
        # loses its worker automatically; passive polls cannot extend the idle timer.
        while window.remaining():
            now = time.monotonic()
            if now - last > 36 or now - active > 180:
                raise b._Stop("timeout")
            ready = selector.select(0 if b"\0" in window.buf else .5)
            if b"\0" in window.buf or any(key.fd == recv for key, _ in ready):
                window.event(window.message())
            if not any(key.fd == sys.stdin.fileno() for key, _ in ready):
                continue
            line = sys.stdin.buffer.readline(16385)
            if not line:
                return
            events = json.loads(line)
            del line
            if not _valid(events, window.size):
                raise b._Stop("blocked")
            last = time.monotonic()
            if events:
                active = last
                window.drive(events)
                # A submit can swap the document while Chromium is capturing a
                # frame. Let CDP process navigation and render on the next poll.
                if any(event[0] == "tap" or event[:2] == ["key", "Enter"] for event in events):
                    _reply(code="waiting")
                    continue
            del events
            state = window.state()
            if state == "signed":
                if not aeza:
                    gate._save()
                    gate.mark_verified(account)
                    if not gate.verified(account):
                        raise b._Stop("layout_changed")
                _reply(code="signed")
                return
            if state == "waiting":
                if last - waiting > 35:
                    raise b._Stop("layout_changed")
                _reply(code="waiting")
                continue
            if state != "page":
                raise b._Stop("layout_changed")
            waiting = last
            image = window.frame()
            stamp = hashlib.sha256(image.encode("ascii")).digest()
            _reply(code="page", frame=image if stamp != digest else "")
            digest = stamp
            del image


def _cgroup_oom_killed(cgroup_file="/proc/self/cgroup", cgroup_root="/sys/fs/cgroup"):
    try:
        for group in Path(cgroup_file).read_text().splitlines():
            group = group.strip()
            if re.fullmatch(r"0::/system\.slice/k3-partner-login-[a-f0-9]{16}\.service", group):
                events = (Path(cgroup_root) / group[4:] / "memory.events").read_text()
                for line in events.splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[0] in ("oom", "oom_kill") and int(parts[1]) > 0:
                        return True
    except (OSError, ValueError):
        pass
    return False


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        if len(sys.argv) > 4:
            ws.run(_Window, _valid, _reply, _AEZA_STATE, _VIEW, _MOBILE, *sys.argv[1:])
        else:
            _human(*sys.argv[1:])
    except b._Stop as exc:
        code = exc.args[0] if exc.args[0] in _ERRORS else "unavailable"
        if code in ("unavailable", "timeout", "layout_changed") and _cgroup_oom_killed():
            code = "oom_killed"
        _reply(code=code)
    except Exception:
        _reply(code="oom_killed" if _cgroup_oom_killed() else "unavailable")


# Panel process. The isolated interpreter receives the two installed sources
# through stdin; user input only travels over the separate, bounded pipe protocol.
def _source():
    prelude = "import types\nb=types.ModuleType('partner_browser')\nexec(%r,b.__dict__)\n" % Path(b.__file__).read_bytes()
    from .operations import _WEB
    prelude += ("ws=types.ModuleType('workspace')\nws.b=b\nws.ROUTES=%r\nexec(%r,ws.__dict__)\n"
                % (_WEB, Path(ws.__file__).read_bytes()))
    return prelude.encode() + Path(__file__).read_bytes()


def _fail(code):
    return {"ok": False, "code": code}


def _separate():
    return (os.geteuid() == 0 and sys.platform == "linux" and os.path.isdir("/run/systemd/system")
            and os.access("/usr/bin/systemd-run", os.X_OK))


def _worker_command(size, provider, account, *, pilot=False, workspace=False):
    # Always go through the existing UID, directory and setpriv checks. Only
    # the trusted interpreter invocation goes into the systemd unit. The
    # browser source and panel events stay on stdin, never in the journal.
    # Read exactly the installed module. Buffered input here could also
    # consume the first event and make the worker wait on an empty kernel pipe.
    loader = ("import os,sys\ns=bytearray()\nn=%d\nwhile len(s)<n:\n"
              " c=os.read(0,n-len(s))\n if not c:sys.exit(1)\n s.extend(c)\nexec(s)" % size)
    cmd = b._command()[:-1] + ["-c", loader, provider, account]
    return _unit(cmd, pilot=pilot, workspace=workspace)


def _mem_available_mb():
    try:
        line = next(s for s in Path("/proc/meminfo").read_text().splitlines() if s.startswith("MemAvailable:"))
        return int(line.split()[1]) // 1024
    except (OSError, StopIteration, ValueError, IndexError):
        return None


def _login_memory_for(available):
    if available is None:
        return 384
    return 640 if available >= 1600 else 512 if available >= 1152 else 448 if available >= 832 else 384


def _login_memory():
    # Leave the gateway headroom. MemoryMax is a ceiling, not a reservation.
    return _login_memory_for(_mem_available_mb())


def _workspace_memory():
    # Leave the gateway headroom. MemoryMax is a ceiling, not a reservation.
    available = _mem_available_mb()
    login_mem = _login_memory_for(available)
    if available is None:
        return login_mem
    ws_mem = 768 if available >= 1600 else 640 if available >= 1280 else 480 if available >= 896 else 384
    return max(ws_mem, login_mem)


def _memory_high(mem_max):
    # Reclaim Chromium caches smoothly at ~85% before MemoryMax invokes OOM kill.
    return max(1, int(mem_max * 0.85))


def _unit(cmd, *, pilot=False, workspace=False):
    if not _separate():
        return cmd
    mem_max = _workspace_memory() if workspace else _login_memory()
    mem_high = _memory_high(mem_max)
    return ["/usr/bin/systemd-run", "--quiet", "--wait", "--collect", "--pipe", "--service-type=exec",
            "--unit=k3-partner-login-" + secrets.token_hex(8) + ".service",
            "-p", "NoNewPrivileges=yes", "-p", "CPUQuota=80%", "-p", "Nice=10",
            "-p", "MemoryHigh=%dM" % mem_high, "-p", "MemoryMax=%dM" % mem_max, "-p", "MemorySwapMax=0",
            "-p", "TasksMax=512" if workspace else "TasksMax=256",
            "-p", "TimeoutStopSec=4s", "-p", "RuntimeMaxSec=1820s" if pilot else "RuntimeMaxSec=620s", "--"] + cmd


class _Channel:
    def __init__(self, owner, provider, account, device, mode=None, section="cabinet"):
        self.owner, self.provider, self.account = owner, provider, account
        self.mode, self.tab, self.signed = mode, None, set()
        self.handle, self.seq = secrets.token_hex(24), 0
        self.started = time.monotonic()
        self.mutex = threading.Lock()
        source = _source()
        cmd = _worker_command(len(source), provider, account, workspace=bool(mode)) + [device]
        unit_name = None
        for tok in cmd:
            if tok == "--":
                break
            if isinstance(tok, str) and tok.startswith("--unit="):
                unit_name = tok[len("--unit="):]
                break
        self.unit_name = unit_name
        if mode:
            cmd.extend([mode, section])
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd="/",
                                     env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                                     stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            self.proc.stdin.write(source)
            self.proc.stdin.flush()
        except Exception:
            self.close()
            raise
        threading.Thread(target=self.proc.wait, daemon=True).start()

    def close(self):
        with contextlib.suppress(OSError):
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        self.proc.stdout.close()

    def _unit_oomed(self):
        if not self.unit_name:
            return False
        try:
            from ..gw import hostprobe
            return bool(hostprobe.unit_oom_recent(self.unit_name, window_s=30.0))
        except Exception:
            return False

    def dead_code(self):
        rc = self.proc.poll()
        if rc is None:
            try:
                rc = self.proc.wait(timeout=0.15)
            except subprocess.TimeoutExpired:
                rc = self.proc.poll()
        if rc in (-signal.SIGKILL, 137):
            return "oom_killed"
        if rc is not None and self._unit_oomed():
            return "oom_killed"
        if time.monotonic() - self.started > _LIMIT:
            return "timeout"
        return "unavailable"

    def screen(self, events):
        if self.mode:
            events = {"tab": self.tab, "events": events}
        raw = json.dumps(events, separators=(",", ":")).encode("ascii") + b"\n"
        if len(raw) > 16384:
            return _fail("invalid")
        try:
            self.proc.stdin.write(raw)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            return _fail(self.dead_code())
        end = time.monotonic() + 25
        line = bytearray()
        with selectors.DefaultSelector() as sel:
            sel.register(self.proc.stdout, selectors.EVENT_READ)
            while not line.endswith(b"\n"):
                if not sel.select(max(0, end - time.monotonic())):
                    return _fail("timeout")
                try:
                    part = os.read(self.proc.stdout.fileno(), 65536)
                except (BrokenPipeError, OSError):
                    return _fail(self.dead_code())
                if not part:
                    return _fail(self.dead_code())
                if len(line) + len(part) > _MAX_FRAME:
                    return _fail("unavailable")
                line.extend(part)
        value = json.loads(line)
        if not isinstance(value, dict):
            return _fail("unavailable")
        code = value.get("code")
        if code == "signed":
            return {"ok": True, "code": "signed"}
        if code not in ("waiting", "page"):
            err = code if code in _ERRORS else "unavailable"
            if err in ("unavailable", "timeout", "layout_changed") and self._unit_oomed():
                return _fail("oom_killed")
            return _fail(err)
        self.seq += 1
        out = {"ok": True, "code": code, "window": self.handle, "seq": self.seq}
        if self.mode:
            public = ws.public(value)
            if not public:
                return _fail("unavailable")
            self.tab = public["active"]
            expired = self._sync_logins(set(public["signed"]), public.pop("expired", ()))
            out.update(public)
            if expired:
                out["expired"] = sorted(expired)
        if code == "page" and value.get("frame"):
            image = value["frame"]
            if not isinstance(image, str) or not base64.b64decode(image, validate=True).startswith(b"\xff\xd8\xff"):
                return _fail("unavailable")
            out["frame"] = image
        return out

    def _sync_logins(self, current, expired=()):
        # The worker keeps the verified set across tabs, navigation and network
        # failures. It drops a provider only on its own confirmed login form.
        changed = set()
        for provider in (self.signed ^ current) | set(expired):
            account = self.account if provider == self.provider else "default"
            if provider in current:
                _signed(provider, account)
            elif _signed_out(provider, account):
                changed.add(provider)
        self.signed = current
        return changed


_guard = threading.Lock()
_current = None


def _signed(provider, account):
    from . import control, sessions
    if provider == "aeza":
        with control._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS web_login (account TEXT PRIMARY KEY, checked INTEGER)")
            db.execute("INSERT OR REPLACE INTO web_login VALUES (?,?)", (account, int(time.time())))
    else:
        sessions.record(dict(action="session_check", provider=provider, account_id=account, state="done", code="ok",
                             result={"ok": True, "authenticated": True}))


def _signed_out(provider, account):
    """Clear only the web verification after logout, leaving the profile and API key intact."""
    from . import control, sessions
    if not os.path.isfile(control._path()):
        return False
    with control._db() as db:
        if provider == "aeza":
            # Aeza API status lives in provider_sessions, independent of the browser.
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_login'").fetchone():
                return False
            return bool(db.execute("UPDATE web_login SET checked=0 WHERE account=? AND checked>0", (account,)).rowcount)
        sessions._schema(db)
        changed = db.execute("UPDATE provider_sessions SET status='expired', checked_at=?, next_check=0 "
                             "WHERE provider=? AND account_id=? AND last_ok>0 AND status!='expired'",
                             (int(time.time()), provider, account)).rowcount
        if changed:
            db.execute("DELETE FROM provider_notice_retry WHERE provider=? AND account_id=?", (provider, account))
        return bool(changed)


def web_sessions():
    from . import control
    if not os.path.isfile(control._path()):
        return []
    with control._db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_login'").fetchone():
            return []
        now = time.time()
        return [dict(provider="aeza", account_id=name, checked_at=ts,
                     status="expired" if ts == 0 else "active" if 0 <= now - ts < 900 else "unknown")
                for name, ts in db.execute("SELECT account,checked FROM web_login ORDER BY checked DESC LIMIT 64")
                if isinstance(name, str) and b._ACCOUNT.fullmatch(name) and type(ts) is int]


def connect_key(data):
    """A separate optional Aeza API credential, checked before replacing an existing one."""
    from . import aeza
    if (set(data) != {"account_id", "key"} or not aeza._valid(data["account_id"])
            or not isinstance(data["key"], str)):
        return _fail("invalid")
    try:
        key = data.pop("key").encode("ascii")
        if not aeza._KEY.fullmatch(key):
            return _fail("invalid")
        result = aeza._aggregate("session_check", aeza._fetch("session_check", key))
        if not result.get("authenticated"):
            return _fail("login_required")
        aeza._change("connect", data["account_id"], io.BytesIO(key))
        from . import sessions
        sessions.record(dict(action="session_check", provider="aeza", account_id=data["account_id"],
                             state="done", code="ok", result=result))
        return {"ok": True, "code": "connected"}
    except aeza._Stop as exc:
        return _fail(exc.args[0] if exc.args[0] in _ERRORS else "unavailable")
    except Exception:
        return _fail("unavailable")


def handle(owner, data):
    global _current
    from . import sessions
    op = data.get("op")
    if not owner or op not in ("open", "frame", "close"):
        return _fail("invalid")
    events = data.get("events", [])
    if op == "open":
        provider, account = data.get("provider"), data.get("account_id")
        device = data.get("device", "desktop")
        mode, section = data.get("mode"), data.get("section", "cabinet")
        if (set(data) - {"op", "provider", "account_id", "device", "mode", "section"}
                or device not in ("mobile", "desktop") or mode not in (None, "browse", "wizard", "login")
                or section not in ws.SECTIONS or (not mode and "section" in data)
                or not sessions.valid_profile(provider, account)
                or account == "review_guest"):
            return _fail("invalid")
    elif (set(data) != ({"op", "window", "seq", "events"} if op == "frame" else {"op", "window"})
          or not isinstance(data.get("window"), str) or not re.fullmatch("[0-9a-f]{48}", data["window"])
          or not (_valid(events) or ws.command(events))):
        return _fail("invalid")
    with _guard:
        ch = _current
        if op == "open":
            if ch and ch.proc.poll() is None:
                return _fail("busy")
            if ch:
                if ch.mutex.locked():
                    return _fail("busy")
                ch.close()
                _current = None
            if not b._room_for_chrome(separate=_separate()):
                return _fail("low_memory")
            try:
                ch = _current = _Channel(owner, provider, account, device, mode, section)
            except Exception:
                return _fail("unavailable")
        elif not ch or ch.owner != owner or not secrets.compare_digest(ch.handle, data["window"]):
            return _fail("expired")
        if not ch.mutex.acquire(blocking=False):
            return _fail("busy")
    try:
        if op == "close":
            result = {"ok": True, "code": "closed"}
        elif op == "frame" and (type(data["seq"]) is not int or data["seq"] != ch.seq):
            return _fail("stale")
        elif ws.command(events) and not ch.mode:
            return _fail("invalid")
        elif time.monotonic() - ch.started > _LIMIT:
            result = _fail("timeout")
        elif ch.proc.poll() is not None:
            result = _fail(ch.dead_code())
        else:
            try:
                result = ch.screen(events)
            except (BrokenPipeError, OSError):
                result = _fail(ch.dead_code())
            except Exception:
                result = _fail("unavailable")
        if result.get("window") is None:
            ch.close()
            with _guard:
                _current = None
            if result["code"] == "signed":
                _signed(ch.provider, ch.account)
        return result
    finally:
        ch.mutex.release()
