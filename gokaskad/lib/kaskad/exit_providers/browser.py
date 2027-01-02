"""On-demand partner browser. Queue API: run(), status(), profiles().

The worker is deliberately a standalone stdlib file. The root service feeds this
trusted file to an isolated interpreter *after* setpriv drops its privileges.
No listening socket, caller-supplied browser arguments, URLs or expressions.
"""

import base64
import contextlib
import fcntl
import hashlib
from html.parser import HTMLParser
import http.client
import http.cookiejar
import io
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import resource
import selectors
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import warnings
from urllib.parse import parse_qsl
from urllib.request import Request


_USER = "kaskad-browser"
_HOME = "/var/lib/kaskad-browser"
_ORIGIN = "https://my.adminvps.ru"
_HOST = "my.adminvps.ru"
_HOSTS = {"adminvps": _HOST, "cloudvps": "client.cloudvps.by", "aeza": "my.aeza.net"}
_WORKSPACE_HOSTS = (*_HOSTS.values(), "adminvps.ru", "www.adminvps.ru", "cloudvps.by", "www.cloudvps.by",
                    "my-aeza.net", "aeza.net", "aeza.ru", "iwtsy.com", "www.iwtsy.com")
_READ = {
    "session_check": "/clientarea.php",
    "balance": "/clientarea.php",
    "services": "/clientarea.php?action=products",
    "invoices": "/clientarea.php?action=invoices",
}
_ERRORS = ("unavailable", "busy", "blocked", "timeout", "layout_changed", "low_memory",
           "unsupported", "login_required", "captcha_required")
_TIMEOUT = 30
_LOGIN_TIMEOUT = 600
_ACCOUNT = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_BINARY = ("/opt/google/chrome/k3-headless", "/usr/bin/google-chrome-stable", "/usr/bin/google-chrome", "/usr/bin/chromium",
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


class _Stop(Exception):
    pass


def _error(code):
    if code not in _ERRORS:
        code = "unavailable"
    result = {"ok": False, "available": code != "unavailable", "code": code}
    if code in ("login_required", "captcha_required"):
        result["authenticated"] = False
    return result


def _binary():
    return next((p for p in _BINARY if os.path.isfile(p) and os.access(p, os.X_OK)), None)


def _private(path, uid):
    st = os.lstat(path)
    return stat.S_ISDIR(st.st_mode) and st.st_uid == uid and stat.S_IMODE(st.st_mode) == 0o700


def _command():
    if os.geteuid() != 0:
        return [sys.executable, "-I", "-"]
    user = pwd.getpwnam(_USER)
    if (user.pw_uid <= 0 or user.pw_gid <= 0 or user.pw_dir != _HOME
            or not _private(_HOME, user.pw_uid)
            or not os.access("/usr/bin/setpriv", os.X_OK)
            or not os.access("/usr/bin/python3", os.X_OK)):
        raise _Stop("unavailable")
    return ["/usr/bin/setpriv", "--reuid=%d" % user.pw_uid, "--regid=%d" % user.pw_gid,
            "--clear-groups", "--no-new-privs", "--inh-caps=-all", "/usr/bin/python3", "-I", "-"]


def _room_for_chrome(*, separate=False):
    """Leave headroom for the gateway and for services with a tight systemd MemoryMax."""
    if sys.platform != "linux":
        return True
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:") and int(line.split()[1]) < 512 * 1024:
                return False
    except (OSError, ValueError, IndexError):
        pass
    if separate:  # The dedicated login service checks its own cgroup again before launching Chrome.
        return True
    try:
        line = next(x for x in Path("/proc/self/cgroup").read_text().splitlines() if x.startswith("0::/"))
        root = Path("/sys/fs/cgroup")
        group = root / line[4:]
        if ".." not in group.parts and (group == root or root in group.parents):
            while True:
                maximum = (group / "memory.max").read_text().strip()
                if maximum != "max" and int(maximum) - int((group / "memory.current").read_text()) < 224 * 2**20:
                    return False
                if group == root:
                    break
                group = group.parent
    except (OSError, ValueError, StopIteration):
        pass
    return True


def status():
    """Probe prerequisites only. Never opens the provider or creates a profile."""
    try:
        _command()
    except (_Stop, OSError, KeyError):
        doc = _error("unavailable")
    else:
        doc = {"ok": True, "available": True, "code": "ok"}
    chromium = bool(_binary())
    from .interactive import _separate
    room = _room_for_chrome(separate=_separate())
    capabilities = {provider: {"actions": list(_READ) if provider != "aeza" else [],
                               "login": provider != "aeza" and chromium, "registration_external": True,
                               "interactive_login": chromium and doc["available"],
                               "visual": provider != "aeza" and chromium and room}
                    for provider in _HOSTS}
    return dict(doc, actions=list(_READ), write_actions=[], providers=list(_HOSTS), chromium=chromium,
                capabilities=capabilities, low_memory=not room)


def _checked(provider, account_id, action, manual=False):
    if not isinstance(provider, str) or provider not in _HOSTS:
        raise _Stop("unsupported")
    if not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id):
        raise _Stop("blocked")
    if not isinstance(action, str) or action not in _READ and not (manual and action == "login"):
        raise _Stop("blocked")


def _public(doc, action):
    """Never return a raw worker response, even if the worker is compromised."""
    if not isinstance(doc, dict) or doc.get("ok") is not True or doc.get("code") != "ok":
        return _error(doc.get("code") if isinstance(doc, dict) else "unavailable")
    if doc.get("authenticated") is not True:
        return _error("layout_changed")
    out = {"ok": True, "available": True, "code": "ok", "authenticated": True}
    if action == "balance":
        value = doc.get("balance")
        if (not isinstance(value, str) or not re.fullmatch(r"-?\d{1,9}\.\d{2}", value, re.ASCII)
                or doc.get("currency") not in ("RUB", "BYN", "USD", "EUR")):
            return _error("layout_changed")
        out.update(balance=value, currency=doc["currency"])
    elif action in ("services", "invoices"):
        key = action + "_count"
        n = doc.get(key)
        if type(n) is not int or not 0 <= n <= 100000:
            return _error("layout_changed")
        out[key] = n
        if action == "invoices":
            unpaid = doc.get("unpaid_count")
            if type(unpaid) is not int or not 0 <= unpaid <= n:
                return _error("layout_changed")
            out["unpaid_count"] = unpaid
    return out


def run(provider, account_id, action, *, observe=None, visual=False):
    """Synchronous bounded call for the background queue. No manual command here."""
    try:
        _checked(provider, account_id, action)
    except _Stop as exc:
        return _error(exc.args[0])
    if type(visual) is not bool or observe is not None and not callable(observe):
        return _error("blocked")
    if provider == "aeza":
        return _error("unsupported")
    mode = "visual" if visual else ("observe" if observe is not None else "worker")
    return _worker([mode, provider, account_id, action], observe)


def profiles():
    """Only verified profile aliases, without paths, domain names or cookie metadata."""
    result = _worker(["profiles-worker"])
    if not isinstance(result, list):
        return []
    safe = []
    for item in result[:64]:
        if not isinstance(item, dict):
            continue
        try:
            provider, account = item["provider"], item["account_id"]
            _checked(provider, account, "session_check")
        except (KeyError, _Stop):
            continue
        if account != "review_guest" and provider != "aeza":
            safe.append({"provider": provider, "account_id": account})
    return safe


def probe():
    """Launch a blank browser as the worker, with no profile or partner request."""
    return _worker(["probe-worker"])


_STEPS = ("session", "request", "redirect", "inspect", "render", "frame", "screen", "result", "cart", "typing", "validate")
_VIEWS = ("profile", "login", "dashboard", "services", "invoices", "captcha", "cart", "unknown")
_ENGINES = ("local", "html", "chromium")


def _point(value, count):
    return isinstance(value, list) and len(value) == count and all(type(n) is int and 0 <= n <= 100 for n in value)


def _picture(value):
    if not isinstance(value, str) or not 16 <= len(value) <= 900000:
        return False
    try:
        img = base64.b64decode(value, validate=True)
        return img.startswith(bytes.fromhex("ffd8ff")) and img.endswith(bytes.fromhex("ffd9"))
    except ValueError:
        return False


def _event(raw):
    if not isinstance(raw, dict):
        return None
    for key, allowed in (("step", _STEPS), ("view", _VIEWS), ("engine", _ENGINES),
                         ("code", _ERRORS + ("pending", "ok"))):
        if raw.get(key) not in allowed:
            return None
    out = {k: raw[k] for k in ("step", "view", "engine", "code")}
    if raw["step"] == "screen":
        if (raw.get("view") not in ("dashboard", "services", "invoices", "cart")
                or not _point(raw.get("focus"), 2) or not _picture(raw.get("image"))):
            return None
        out.update(image=raw["image"], focus=raw["focus"])
    if raw["step"] == "typing":
        length = raw.get("length")
        if type(length) is not int or not 0 <= length <= 12:
            return None
        out["length"] = length
    if raw["step"] == "frame":
        boxes = raw.get("boxes")
        if (not isinstance(boxes, list) or not 1 <= len(boxes) <= 36 or not _point(raw.get("focus"), 2)
                or any(not _point(box, 4) or box[2] < 4 or box[3] < 2 or box[0] + box[2] > 100
                       or box[1] + box[3] > 100 for box in boxes)):
            return None
        out.update(boxes=boxes, focus=raw["focus"])
        roles = raw.get("roles")
        if (isinstance(roles, list) and len(roles) == len(boxes)
                and all(r in ("group", "field", "action", "table", "nav", "form") for r in roles)):
            out["roles"] = roles
    return out


def _emit(step, view, engine, code="pending", **kwargs):
    item = _event(dict(step=step, view=view, engine=engine, code=code, **kwargs))
    if item:
        print(json.dumps(item, separators=(",", ":")), file=sys.stderr, flush=True)


def _kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        with contextlib.suppress(OSError):
            proc.kill()
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        proc.wait(timeout=5)


class _DeadlineRawIO(io.RawIOBase):
    def __init__(self, wrapper):
        self._w = wrapper

    def readable(self):
        return True

    def readinto(self, b):
        self._checkClosed()
        while True:
            try:
                return self._w.recv_into(b)
            except InterruptedError:
                continue

    def close(self):
        if self.closed:
            return
        super().close()
        self._w._dec_ref()


class _DeadlineSocket:
    def __init__(self, sock, deadline, io_timeout=None):
        self._sock = sock
        self._deadline = float(deadline)
        self._io_timeout = float(io_timeout) if isinstance(io_timeout, (int, float)) and io_timeout > 0 else None
        self._io_refs = 0
        self._closed = False

    def _left(self):
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        return left

    def _arm(self):
        left = self._left()
        t = min(self._io_timeout, left) if self._io_timeout is not None else left
        self._sock.settimeout(max(0.01, t))

    def recv(self, bufsize, flags=0):
        self._arm()
        return self._sock.recv(bufsize, flags) if flags else self._sock.recv(bufsize)

    def recv_into(self, buf, nbytes=0, flags=0):
        self._arm()
        if flags:
            return self._sock.recv_into(buf, nbytes, flags)
        return self._sock.recv_into(buf, nbytes) if nbytes else self._sock.recv_into(buf)

    def send(self, data, flags=0):
        self._arm()
        return self._sock.send(data, flags) if flags else self._sock.send(data)

    def sendall(self, data, flags=0):
        view = memoryview(data)
        total, length = 0, len(view)
        while total < length:
            self._arm()
            n = self._sock.send(view[total:], flags) if flags else self._sock.send(view[total:])
            if n <= 0:
                raise OSError("socket connection broken")
            total += n

    def makefile(self, mode="r", buffering=None, *args, **kwargs):
        if mode in ("rb", "r") and not args and not kwargs:
            self._io_refs += 1
            raw = _DeadlineRawIO(self)
            if buffering == 0:
                return raw
            bufsize = io.DEFAULT_BUFFER_SIZE if buffering is None or buffering < 0 else buffering
            return io.BufferedReader(raw, buffer_size=bufsize)
        self._arm()
        return self._sock.makefile(mode, buffering, *args, **kwargs)

    def _dec_ref(self):
        self._io_refs = max(0, self._io_refs - 1)
        if self._closed and self._io_refs == 0:
            self._sock.close()

    def close(self):
        self._closed = True
        if self._io_refs <= 0:
            self._sock.close()

    def settimeout(self, timeout):
        if timeout is None or not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
            self._arm()
        else:
            self._sock.settimeout(max(0.01, min(float(timeout), self._left())))

    def __getattr__(self, name):
        return getattr(self._sock, name)


def _stream(cmd, source, observe):
    # stderr of the Python worker is a separate, bounded JSON-lines channel.
    # Chromium stderr is always closed. No untrusted bytes reach the callback.
    deadline = time.monotonic() + _TIMEOUT + 8
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          cwd="/", env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                          start_new_session=True) as proc, selectors.DefaultSelector() as sel:
        try:
            proc.stdin.write(source)
            proc.stdin.close()
            sel.register(proc.stdout, selectors.EVENT_READ)
            sel.register(proc.stderr, selectors.EVENT_READ)
            out, buf, budget = b"", b"", 5 * 1024 * 1024
            while sel.get_map():
                left = deadline - time.monotonic()
                if left <= 0:
                    raise _Stop("timeout")
                for key, _ in sel.select(left):
                    data = os.read(key.fd, 65536)
                    if not data:
                        sel.unregister(key.fileobj)
                        continue
                    budget -= len(data)
                    if budget < 0:
                        raise _Stop("blocked")
                    if key.fileobj is proc.stdout:
                        if len(out) + len(data) > 65536:
                            raise _Stop("blocked")
                        out += data
                        continue
                    buf += data
                    while b"\n" in buf:
                        line, _, buf = buf.partition(b"\n")
                        try:
                            event = _event(json.loads(line))
                            if event:
                                observe(event)
                        except Exception:
                            # Monitoring must not affect completion.
                            continue
            if proc.wait(timeout=max(0, deadline - time.monotonic())):
                raise _Stop("unavailable")
            return out
        finally:
            if proc.poll() is None:
                _kill_group(proc)


def _worker(argv, observe=None):
    try:
        cmd = _command() + argv
        source = Path(__file__).read_bytes()
        if argv[0] == "visual":
            from .interactive import _unit
            cmd = _unit(cmd)
        if observe is not None:
            out = _stream(cmd, source, observe)
        else:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    cwd="/", env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                                    start_new_session=True)
            try:
                stdout, _ = proc.communicate(input=source, timeout=_TIMEOUT + 8)
            except subprocess.TimeoutExpired:
                _kill_group(proc)
                raise
            finally:
                for strm in (proc.stdin, proc.stdout):
                    if strm is not None:
                        with contextlib.suppress(OSError):
                            strm.close()
            out = stdout if proc.returncode == 0 else b""
        if argv == ["profiles-worker"]:
            return json.loads(out) if len(out) <= 8192 else []
        if len(out) < 1024:
            doc = json.loads(out)
            if argv == ["probe-worker"]:
                if doc == {"ok": True, "available": True, "code": "ok"}:
                    return {"ok": True, "available": True, "code": "ok"}
            else:
                return _public(doc, argv[-1])
    except _Stop as exc:
        return _error(exc.args[0])
    except subprocess.TimeoutExpired:
        return _error("timeout")
    except (OSError, KeyError, ValueError, RecursionError):
        pass
    return _error("unavailable")


def _identity(provider, account):
    return hashlib.sha256((provider + "\0" + account).encode()).hexdigest()


@contextlib.contextmanager
def _locked(home, provider, account_id):
    # Lock the directory, not a replaceable file. Only the cookie jar survives.
    key = _identity(provider, account_id)
    root = Path(home) / ".k3-partners"
    profile = root / key
    for directory in (root, profile):
        directory.mkdir(mode=0o700, exist_ok=True)
        if not _private(directory, os.geteuid()):
            raise _Stop("blocked")
    fd = os.open(str(profile), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _Stop("busy")
        yield profile
    finally:
        os.close(fd)


@contextlib.contextmanager
def _slot(home):
    """One active Chrome per worker UID, across profiles and service processes."""
    root = Path(home) / ".k3-partners"
    root.mkdir(mode=0o700, exist_ok=True)
    if not _private(root, os.geteuid()):
        raise _Stop("blocked")
    fd = os.open(str(root), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _Stop("busy")
        yield
    finally:
        os.close(fd)


def _marker(path):
    try:
        file = path / "verified"
        st = file.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077 or st.st_size > 512:
            return None
        item = json.loads(file.read_text(encoding="utf-8"))
        if isinstance(item, list) and len(item) == 3 and all(isinstance(v, str) for v in item):
            return item
    except (OSError, ValueError, RecursionError):
        pass
    return None


def _profiles_worker():
    if os.geteuid() == 0:
        return []
    root = Path(pwd.getpwuid(os.geteuid()).pw_dir) / ".k3-partners"
    if not root.exists() or not _private(root, os.geteuid()):
        return []
    result = []
    for path in root.iterdir():
        try:
            if not re.fullmatch("[0-9a-f]{64}", path.name) or not _private(path, os.geteuid()):
                continue
            marker = _marker(path)
            if not marker:
                continue
            provider, account_id, _ = marker
            _checked(provider, account_id, "session_check")
            gate = _Gate(path, "session_check", provider)
            if gate.verified(account_id):
                result.append({"provider": provider, "account_id": account_id})
                if len(result) >= 64:
                    break
        except (OSError, ValueError, _Stop):
            continue
    return result


def _connect(timeout, provider="adminvps"):
    if provider not in _HOSTS:
        raise _Stop("unsupported")
    host = _HOSTS[provider]
    # Pin the TCP peer to the validated DNS result. No proxy environment, second
    # lookup or redirect handling by the HTTP client. Deliberately IPv4 only.
    io_t = float(timeout) if isinstance(timeout, (int, float)) and timeout > 0 else 8.0
    end = time.monotonic() + max(0.5, io_t)
    peers = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(p[4][0]) for p in peers]
    if not addresses or any(not a.is_global or a.is_multicast or a.is_reserved for a in addresses):
        raise _Stop("blocked")
    context = ssl.create_default_context()
    conn = http.client.HTTPSConnection(host, timeout=io_t, context=context)
    left = end - time.monotonic()
    if left <= 0:
        raise socket.timeout("timed out")
    raw = socket.create_connection((str(addresses[0]), 443), timeout=max(0.01, min(io_t, left)))
    try:
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        raw.settimeout(max(0.01, min(io_t, left)))
        ssl_sock = context.wrap_socket(raw, server_hostname=host)
        conn.sock = _DeadlineSocket(ssl_sock, end, io_timeout=io_t)
        conn._kaskad_deadline = end
    except BaseException:
        raw.close()
        raise
    return conn


def _allowed(action, method, url, kind, provider="adminvps"):
    if provider not in _HOSTS or action not in _READ and action != "login":
        return False
    origin = "https://" + _HOSTS[provider]
    if provider == "aeza":
        return kind == "Document" and method == "GET" and url == origin + "/"
    if method == "GET" and kind == "Document":
        return url in {origin + path for path in ("/login", "/login.php", _READ.get(action, "/clientarea.php"))}
    if action != "login":
        return False
    if method == "POST" and kind == "Document":
        return url in (origin + "/login", origin + "/dologin.php")
    if provider != "adminvps" or method != "GET" or kind != "Image":
        return False
    return bool(re.fullmatch(re.escape(origin) + r"/includes/verifyimage\.php(?:\?[0-9]{1,16})?", url))


class _Gate:
    """The only network path. Chromium itself has no working outbound proxy."""

    def __init__(self, profile, action, provider="adminvps"):
        if provider not in _HOSTS:
            raise _Stop("unsupported")
        self.provider = provider
        self.host = _HOSTS[provider]
        self.origin = "https://" + self.host
        self.engine = "html"
        self.observing = False
        self.event = lambda *args, **kwargs: None
        self.view = "profile"
        self.cache = None
        self.persist = True
        self.action = action
        self.profile = profile
        self.file = profile / "session"
        self.cookies = http.cookiejar.LWPCookieJar(str(self.file))
        if self.file.is_symlink():
            raise _Stop("blocked")
        if self.file.exists():
            st = self.file.stat()
            if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.geteuid() or st.st_size > 262144:
                raise _Stop("blocked")
            self.cookies.load(ignore_discard=True)

    def _save(self):
        fd, name = tempfile.mkstemp(dir=str(self.profile))
        os.close(fd)
        try:
            self.cookies.save(name, ignore_discard=True)
            os.replace(name, self.file)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name)

    def _digest(self):
        items = sorted((c.name, c.value, c.expires) for c in self.cookies if self.portable(c))
        return hashlib.sha256(json.dumps(items).encode()).hexdigest() if items else None

    def portable(self, c):
        return (c.domain == self.host and not c.domain_specified and c.path == "/" and c.secure
                and not c.is_expired() and any(c.has_nonstandard_attr(key)
                                               for key in ("HttpOnly", "HTTPOnly", "httponly")))

    def clear_verified(self):
        with contextlib.suppress(FileNotFoundError):
            (self.profile / "verified").unlink()

    def mark_verified(self, account_id):
        _checked(self.provider, account_id, "session_check")
        digest = self._digest()
        if not digest or account_id == "review_guest" or self.profile.name != _identity(self.provider, account_id):
            self.clear_verified()
            return
        fd, name = tempfile.mkstemp(dir=str(self.profile))
        try:
            with os.fdopen(fd, "w") as out:
                json.dump([self.provider, account_id, digest], out)
            os.replace(name, self.profile / "verified")
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name)

    def verified(self, account_id):
        marker = _marker(self.profile)
        return bool(marker and account_id != "review_guest" and self.profile.name == _identity(self.provider, account_id)
                    and marker == [self.provider, account_id, self._digest()] and marker[2])

    def start_url(self):
        if self.provider == "aeza":
            return self.origin + "/"
        if self.action == "login" or not self._digest():
            return self.origin + "/login"
        return self.origin + _READ[self.action]

    def notify(self, step, view=None, **kwargs):
        if view:
            self.view = view
        self.event(step, self.view, self.engine, **kwargs)

    def fetch(self, request, kind, timeout):
        url, method = request["url"], request["method"]
        if not _allowed(self.action, method, url, kind, self.provider):
            raise _Stop("blocked")
        if self.cache and self.cache[0] == url and method == "GET" and kind == "Document":
            result, self.cache = self.cache[1], None
            return result
        if kind == "Document":
            view = "login" if url.endswith(("/login", "/login.php", "/dologin.php")) else (
                "unknown" if self.provider == "aeza" else (
                    self.action if self.action in ("services", "invoices") else "dashboard"))
            self.notify("request", view)
        headers = {"Accept-Encoding": "identity"}
        body = None
        if method == "POST":
            # Only a human can submit a native login form in the interactive window.
            body = request.get("postData", "").encode("utf-8")
            if not body or len(body) > 16384:
                raise _Stop("blocked")
            fields = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=16)
            if not fields or any(k not in {"username", "email", "password", "token", "code", "captcha",
                                           "rememberme", "submit", "login", "recaptcha_response_field"}
                                 for k, _ in fields):
                raise _Stop("blocked")
            headers.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": self.origin,
                            "Referer": self.origin + "/login"})
        cookie_req = Request(url)
        self.cookies.add_cookie_header(cookie_req)
        if cookie_req.has_header("Cookie"):
            headers["Cookie"] = cookie_req.get_header("Cookie")
        with contextlib.closing(_connect(min(timeout, 8), self.provider)) as conn:
            conn.request(method, url[len(self.origin):], body, headers)
            response = conn.getresponse()
            self.cookies.extract_cookies(response, cookie_req)
            if self.persist:
                self._save()
            code = response.status
            if code in (301, 302, 303, 307, 308):
                location = response.getheader("Location", "")
                if location in ("login", "login.php", "clientarea.php"):
                    location = "/" + location
                if location.startswith("/"):
                    location = self.origin + location
                if not _allowed(self.action, "GET", location, "Document", self.provider):
                    raise _Stop("blocked")
                self.notify("redirect")
                return 303, {"Location": location}, b""
            if code in (401, 403):
                raise _Stop("login_required")
            if code != 200:
                raise _Stop("unavailable")
            mime = response.headers.get_content_type()
            if mime not in (("image/png", "image/jpeg", "image/gif") if kind == "Image" else ("text/html",)):
                raise _Stop("blocked")
            limit = 2 * 1024 * 1024
            data = response.read(limit + 1)
            if len(data) > limit:
                raise _Stop("blocked")
            return 200, {
                "Content-Type": mime + ("; charset=utf-8" if kind == "Document" else ""),
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                           "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                "X-Content-Type-Options": "nosniff",
            }, data


_MONEY = re.compile(r"(?:Баланс\s*:?\s*)?(-?(?:[0-9]{1,3}(?: [0-9]{3})+|[0-9]{1,9}))"  # i18n: skip — provider response pattern
                    r"(?:[.,]([0-9]{1,2}))?\s*(руб\.?|₽|RUB|р\.|BYN|USD|EUR)", re.IGNORECASE)
_UNPAID = {"не оплачен", "не оплачено", "неоплачен", "unpaid"}  # i18n: skip — provider response pattern
_INVOICE_STATES = _UNPAID | {"оплачен", "оплачено", "отменён", "отменен", "paid", "cancelled", "canceled", "refunded"}  # i18n: skip — provider response pattern


class _Summary(HTMLParser):
    """Conservative WHMCS server-rendered subset. Never interpret scripts or fetch subresources."""
    def __init__(self, action, provider="adminvps"):
        super().__init__()
        self.provider = provider
        self.action = action
        self.captcha = self.login = self.logout = self.complex = False
        self.wallet = self.status = None
        self.money = set()
        self.table = self.body = self.row = self.empty = False
        self.count = self.unpaid = self.cells = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        dom_id = a.get("id")
        if tag == "input":
            self.login |= a.get("type") == "password"
            self.captcha |= a.get("name") in ("code", "captcha")
        if tag == "form":
            self.login |= a.get("action") in ("/login", "/dologin.php")
            self.logout |= a.get("action") == "/logout"
        if tag == "a":
            self.logout |= a.get("href") in ("logout.php", "/logout.php", "logout", "/logout")
        self.captcha |= bool(classes & {"g-recaptcha", "h-captcha", "cf-turnstile"})
        if self.action == "balance" and (dom_id == "creditBalance" or classes & {"credit-balance", "client-credit"}
                                         or "data-balance" in a or "data-credit-balance" in a):
            if self.wallet:
                self.complex = True
            self.wallet = [tag, ""]
        if self.action not in ("services", "invoices"):
            return
        if "paginate_button" in classes and "next" in classes and "disabled" not in classes:
            self.complex = True
        if tag == "table":
            if self.table:
                self.complex = True
            if dom_id == "table" + self.action.title() + "List":
                if self.count or self.empty:
                    self.complex = True
                self.table = True
        if not self.table:
            return
        if tag == "tbody":
            self.body = True
        if self.body and tag == "tr":
            self.row, self.cells, self.status = True, 0, None
        if self.row:
            if tag == "td":
                self.cells += 1
            self.empty |= "dataTables_empty" in classes
            if classes & {"status", "invoice-status", "label"}:
                if self.status is not None:
                    self.complex = True
                self.status = [tag, ""]

    def handle_data(self, data):
        for field in (self.wallet, self.status):
            if field and field[0] and len(field[1]) < 96:
                field[1] += data[:96]

    def handle_endtag(self, tag):
        if self.wallet and self.wallet[0] == tag:
            m = _MONEY.fullmatch(" ".join(self.wallet[1].split()))
            if m:
                n = m[1].replace(" ", "") + "." + (m[2] or "").ljust(2, "0")
                currency = m[3].upper()
                if self.provider == "cloudvps" and currency in ("РУБ", "РУБ.", "Р."):  # i18n: skip — provider response pattern
                    self.complex = True  # Ambiguous ruble denomination.
                self.money.add((n, currency if currency in ("USD", "BYN", "EUR") else "RUB"))
            self.wallet = None
        if not self.table:
            return
        if self.status and self.status[0] == tag:
            self.status[0] = None
        if tag == "tr" and self.row:
            self.row = False
            self.count += 1
            if not self.empty and self.cells < 2:
                self.complex = True
            if self.action == "invoices" and not self.empty:
                state = self.status[1].strip().lower() if self.status else ""
                self.complex |= state not in _INVOICE_STATES
                self.unpaid += int(state in _UNPAID)
        if tag == "tbody":
            self.body = False
        if tag == "table":
            self.table = False

    def result(self):
        if self.captcha:
            return _error("captcha_required")
        if self.login:
            return _error("login_required")
        if not self.logout or self.complex:
            return _error("layout_changed")
        doc = dict(ok=True, authenticated=True, code="ok")
        if self.action == "balance" and len(self.money) == 1:
            doc["balance"], doc["currency"] = next(iter(self.money))
        if self.count and not self.table and (not self.empty or self.count == 1):
            doc[self.action + "_count"] = 0 if self.empty else self.count
            doc["unpaid_count"] = self.unpaid
        return _public(doc, self.action)


def _read_html(gate, deadline):
    url = gate.start_url()
    for _ in range(4):
        left = deadline - time.monotonic()
        if left <= 0:
            raise _Stop("timeout")
        reply = gate.fetch({"url": url, "method": "GET"}, "Document", left)
        code, headers, body = reply
        if code == 303:
            url = headers["Location"]
            continue
        parser = _Summary(gate.action, gate.provider)
        parser.feed(body.decode("utf-8", errors="replace"))
        parser.close()
        result = parser.result()
        view = {"captcha_required": "captcha", "login_required": "login"}.get(result["code"])
        gate.notify("inspect", view)
        if result["code"] == "layout_changed" and parser.logout and _binary():
            # Re-use the same HTTP response. A fallback must never repeat a request.
            gate.cache = (url, reply)
            return None
        return result
    raise _Stop("blocked")


# No interpolation of provider data or caller input into this expression. Page
# scripts cannot execute (CSP). Return no DOM, names, dates, URLs or identifiers.
_INSPECT = r"""// # i18n: skip — DOM matching, not panel text

(() => {
    const has = q => !!document.querySelector(q);
    if (has('input[name="code"], input[name="captcha"], img[src*="verifyimage.php"], .g-recaptcha, .h-captcha, .cf-turnstile'))
        return {error:'captcha_required'};
    if (has('input[type="password"], form[action$="/login"], form[action$="dologin.php"]'))
        return {error:'login_required'};
    if (!has('a[href="logout.php"],a[href="/logout.php"],a[href="/logout"],a[href="logout"],form[action="/logout"]'))
        return {error:'layout_changed'};
    const result = {authenticated:true};
    for (const field of document.querySelectorAll('#creditBalance, .credit-balance, .client-credit, [data-credit-balance], [data-balance]')) {
        const text = field.textContent.trim().replace(/\s+/g, ' ');
        const value = /^(?:Баланс\s*:?\s*)?(-?(?:\d{1,3}(?: \d{3})+|\d{1,9}))(?:[.,](\d{1,2}))?\s*(руб\.?|₽|RUB|р\.|BYN|USD|EUR)$/i.exec(text);
        if (value) {
            const amount = value[1].replace(/ /g, '') + '.' + (value[2] || '').padEnd(2,'0');
            const unit = value[3].toUpperCase();
            if (location.hostname === 'client.cloudvps.by' && ['РУБ', 'РУБ.', 'Р.'].includes(unit))
                return {error:'layout_changed'};
            const currency = ['BYN','USD','EUR'].includes(unit) ? unit : 'RUB';
            if (result.balance && (result.balance !== amount || result.currency !== currency))
                return {error:'layout_changed'};
            result.balance = amount;
            result.currency = currency;
        }
    }
    for (const name of ['Services', 'Invoices']) {
        const table = document.querySelector('#table' + name + 'List');
        if (!table || !table.tBodies.length || table.closest('.dataTables_wrapper')?.querySelector('.paginate_button.next:not(.disabled)')) continue;
        const rows = Array.from(table.tBodies[0].rows);
        const empty = rows.length === 1 && rows[0].querySelector('.dataTables_empty');
        if (!rows.length || (!empty && rows.some(row => row.cells.length < 2))) continue;
        const count = empty ? 0 : rows.length;
        if (name === 'Services') result.services_count = count;
        else {
            result.invoices_count = count;
            const states = empty ? [] : rows.map(row => row.querySelector('.status, .invoice-status, .label')?.textContent.trim().toLowerCase());
            if (states.every(state => ['оплачен','оплачено','не оплачен','не оплачено','неоплачен','отменён','отменен','paid','unpaid','cancelled','canceled','refunded'].includes(state))) {
                result.unpaid_count = states.filter(state => ['не оплачен','не оплачено','неоплачен','unpaid'].includes(state)).length;
            }
        }
    }
    return result;
})()
"""


# Read and order pages arrive through a fixed HTTPS gate with script and
# external resources disabled. Apply layout to the actual provider DOM, then
# mask input widgets and account data in Chromium before taking any pixels.
_MASK = r"""// # i18n: skip — DOM matching for privacy, not panel text
(() => {
 if (!["https://my.adminvps.ru","https://client.cloudvps.by"].includes(location.origin)) return false;
 if (!["/clientarea.php","/cart.php"].includes(location.pathname) && !location.pathname.startsWith("/store/")) return false;
 if (location.pathname === "/clientarea.php" && !["","?action=products","?action=invoices"].includes(location.search)) return false;
 if (document.querySelector("input[type=password]:not([name=rootpw]),input[name=captcha],input[autocomplete=one-time-code],input[name=code],form[action*='login'],.g-recaptcha,iframe[src*=captcha]")) return false;
 for (const old of document.querySelectorAll('#k3-private-screen')) old.remove();
 {
   const style = document.createElement('style');
   style.id='k3-private-screen';
   const themed = Array.from(document.styleSheets).some(s => s.href && /(?:theme|all\.min)\.css/.test(s.href) && !s.href.includes('/assets/css/fontawesome-'));
   style.textContent=themed ? '' : `
    html,body{background:#f5f7fb!important;color:#182638!important;font:17px/1.55 system-ui!important}
    body{max-width:1290px!important;margin:0 auto!important;padding:26px 40px!important}
    header,footer,nav,.navbar,.modal,.hidden,.dropdown-menu,.d-none,.sidebar,.tooltip,script,iframe,canvas,video,object,.popover,pre,code{display:none!important}
    #products .product > header,#products .product > footer{display:block!important}
    h1,h2,h3{letter-spacing:-.03em;line-height:1.22}a{color:#345cc3;text-decoration:none}
    table{width:100%;border-collapse:collapse;background:white;border-radius:16px;overflow:hidden}
    td,th{text-align:left;padding:14px 18px;border-bottom:1px solid #dce3eb}
    th{background:#e3ebff;font-weight:600}ul{padding-inline-start:22px}
    .product,.package,.panel,.card,fieldset{padding:16px 22px;background:white;border:1px solid #dce3eb;border-radius:16px;margin:10px 0}
    .products .row,.packages,.tiles,.client-home-panels{display:grid;gap:16px;grid-template-columns:repeat(3,minmax(0,1fr))}
    .btn,button{display:inline-block;border-radius:9px;padding:8px 14px;background:#315acc;color:white}
   `;
   style.textContent+=`
    input,textarea,select,[contenteditable],.client-details,.client-info,.account-details,.client-name,[class*=password i],[id*=password i],[class*=secret i],[id*=token i],[class*=personal i],[class*=billing-details i],.k3-hide-text{visibility:hidden!important}
    .k3-hide-text *,.client-details *,.client-info *,.account-details *,.client-name *,.dropdown-menu,.account-user,.user-name,.client-name,.clientarea-details,.client-contacts,.user-info,.client-address,.client-address *{visibility:hidden!important}
    *,*::before,*::after{transition:none!important;animation:none!important}
   `;
   if (location.pathname === "/cart.php" && location.search.includes("checkout"))
      style.textContent += 'body * {visibility:hidden!important} #totalCartPrice, #spanFullCredit, #btnCompleteOrder {visibility:visible!important}';
   document.head.appendChild(style);
   if (location.search.includes('checkout') && !document.querySelector('#totalCartPrice')) return false;
   const walk = document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
   for(let n; (n=walk.nextNode());) {
     if (n.parentElement && /@|[a-z0-9+_\\/-]{30,}|(?:password|пароль|secret|token|код доступа|private key)/i.test(n.data)) n.parentElement.classList.add('k3-hide-text');
   }
 }
 return !!document.getElementById("k3-private-screen").sheet;
})()
"""


# Only coarse rectangles of structural elements, never text, glyph bounds,
# screenshots, styles or attribute values. CSS pixels stay inside the worker.
_LAYOUT = r"""
(() => {
  const W = window.innerWidth, H = window.innerHeight;
  const pct = (v, max) => Math.round(Math.min(1, Math.max(0, v / max)) * 100);
  const boxes = [], roles = [], points = [], seen = new Set();
  const items = document.querySelectorAll("main,header,footer,nav,section,aside,form,fieldset,.product,.panel,.card,.row,table,thead,tbody,input:not([type=hidden]),select,button,textarea");
  for (const el of items) {
    if (boxes.length >= 36) break;
    const r = el.getBoundingClientRect(), style = getComputedStyle(el);
    if (style.visibility !== 'visible' || style.display === 'none' || +style.opacity === 0) continue;
    const x = pct(r.left,W), y = pct(r.top,H), w = pct(r.right,W)-x, h = pct(r.bottom,H)-y;
    if (w < 4 || h < 2 || r.width < 48 || r.height < 16) continue;
    const box = [x,y,w,h], key = box.join(',');
    if (seen.has(key)) continue;
    const cx = Math.round(Math.min(W-1,(x+w/2)*W/100)), cy = Math.round(Math.min(H-1,(y+h/2)*H/100));
    if (!el.contains(document.elementFromPoint(cx,cy))) continue;
    seen.add(key); boxes.push(box);
    const role = el.matches('button,input[type=submit]') ? 'action' : el.matches('input,textarea,select') ? 'field' :
      el.matches('nav,header,aside') ? 'nav' : el.matches('table,thead,tbody') ? 'table' : el.matches('form') ? 'form' : 'group';
    roles.push(role);
    const rank = el === document.activeElement ? 0 : ['table', 'field', 'action'].includes(role) ? 1 : 2;
    points.push({rank, point:[cx,cy,pct(cx,W),pct(cy,H)]});
  }
  return {boxes,roles,points:points.sort((a,b) => a.rank-b.rank).map(p => p.point)};
})()
"""


# Chromium wants fd 3/4. Remap them in a fresh single-threaded interpreter, never
# via preexec_fn or a dup2 in the multi-threaded root service.
_PIPE = ("import os,sys; os.dup2(int(sys.argv[1]),3); os.dup2(int(sys.argv[2]),4); "
         "os.execv(sys.argv[3],sys.argv[3:])")


def _display_scale(size):
    return 2 if size[0] == 420 else 1.5


def _chrome_profile(directory):
    return Path(directory) / "chrome" / "Default"


@contextlib.contextmanager
def _chrome(directory, visible, *, signin=False, aeza_page=False, workspace=False, web_port=None, display_size=None):
    binary = _binary()
    if not binary or os.geteuid() == 0 or not _room_for_chrome():
        raise _Stop("unavailable")
    defaults = _chrome_profile(directory)
    args = [binary, "--remote-debugging-pipe", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-sync", "--disable-background-networking",
            "--disable-component-update", "--disable-breakpad", "--disable-crash-reporter",
            "--disable-default-apps", "--renderer-process-limit=1", "--js-flags=--max-old-space-size=48",
            "--media-cache-size=1048576", "--window-size=1024,720",
            "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--proxy-server=http://blocked.invalid:9", "--proxy-bypass-list=<-loopback>",
            "--host-resolver-rules=MAP * ~NOTFOUND", "--user-data-dir=" + str(defaults.parent),
            "--disk-cache-size=1048576", "--disable-dev-shm-usage", "--disable-gpu",
            "--use-mock-keychain"]
    if display_size is not None:
        # CDP device metrics only reach the top-level target. Cross-site frames
        # rendered by a separate process must inherit the same pixel ratio.
        args.append("--force-device-scale-factor=%s" % _display_scale(display_size))
    if web_port is not None:
        # Only a human-driven workspace gets the public-web transport. Chrome
        # still cannot resolve or dial destinations directly, including loopback.
        if not workspace or not signin or visible or type(web_port) is not int or not 1024 <= web_port <= 65535:
            raise _Stop("blocked")
        args.remove("--proxy-server=http://blocked.invalid:9")
        # Chromium resolves even a numeric SOCKS endpoint through these rules.
        # The proxy bypass list stays empty, including for localhost URLs.
        args.remove("--host-resolver-rules=MAP * ~NOTFOUND")
        args.remove("--js-flags=--max-old-space-size=48")
        args.extend(["--proxy-server=socks5://127.0.0.1:%d" % web_port,
                     "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                     "--disable-features=Translate,MediaRouter,AutofillServerCommunication"])
    elif workspace:
        # Automated DNS operations retain their pinned partner-only network.
        if not signin or visible:
            raise _Stop("blocked")
        rules, origins = [], []
        for host in _WORKSPACE_HOSTS:
            try:
                ips = [ipaddress.ip_address(p[4][0]) for p in
                       socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)]
            except socket.gaierror:
                continue
            if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
                continue
            rules.append("MAP %s %s" % (host, ips[0]))
            origins.append("https://%s:443" % host)
        if not origins:
            raise _Stop("unavailable")
        args.remove("--host-resolver-rules=MAP * ~NOTFOUND")
        args.remove("--proxy-bypass-list=<-loopback>")
        args.extend(["--host-resolver-rules=" + ", ".join(rules + ["MAP * ~NOTFOUND"]),
                     "--proxy-bypass-list=<-loopback>;" + ";".join(origins),
                     "--disable-features=Translate,MediaRouter,AutofillServerCommunication"])
    elif signin and aeza_page:
        # The Aeza sign-in SPA needs its own scripts and TLS connection. The
        # only direct origin is pinned to a public address. The blocked proxy
        # remains in effect for everything else, including loopback.
        host = _HOSTS["aeza"]
        addresses = [ipaddress.ip_address(peer[4][0]) for peer in
                     socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)]
        if not addresses or any(not a.is_global or a.is_multicast or a.is_reserved for a in addresses):
            raise _Stop("blocked")
        args.remove("--host-resolver-rules=MAP * ~NOTFOUND")
        args.remove("--proxy-bypass-list=<-loopback>")
        args.extend(["--host-resolver-rules=MAP %s %s, MAP * ~NOTFOUND" % (host, addresses[0]),
                     "--proxy-bypass-list=<-loopback>;https://%s:443" % host])
    defaults.mkdir(mode=0o700, parents=True, exist_ok=aeza_page)
    if not (defaults / "Preferences").exists():
        (defaults / "Preferences").write_text(json.dumps({
            "credentials_enable_service": False,
            "profile": {"password_manager_enabled": False},
            "autofill": {"profile_enabled": False, "credit_card_enabled": False},
        }), encoding="utf-8")
    env = {"HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory,
           "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"}
    if visible:
        for k in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR"):
            if k in os.environ:
                env[k] = os.environ[k]
        args += ["--app=about:blank"]
    else:
        args += ["--headless=new", "about:blank"]
    with contextlib.ExitStack() as stack:
        src, send = os.pipe()
        for f in (src, send):
            stack.callback(os.close, f)
        recv, dst = os.pipe()
        for f in (recv, dst):
            stack.callback(os.close, f)
        proc = subprocess.Popen([sys.executable, "-I", "-c", _PIPE, str(src), str(dst)] + args,
                                cwd=directory, env=env, pass_fds=(src, dst),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        try:
            yield send, recv, proc
        finally:
            with contextlib.suppress(OSError):
                os.write(send, b'{"id":0,"method":"Browser.close"}\0')
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                _kill_group(proc)


def _over_budget(pid):
    """Linux best-effort PSS watchdog for this Chrome tree. No system-wide process scan."""
    remaining = 320 * 1024  # KiB
    pending = [pid]
    seen = set()
    while pending and len(seen) < 48:
        child = pending.pop()
        if child in seen:
            continue
        seen.add(child)
        root = Path("/proc") / str(child)
        try:
            children = root / "task" / str(child) / "children"
            pending.extend(int(item) for item in children.read_text().split())
            for line in (root / "smaps_rollup").read_text().splitlines():
                if line.startswith("Pss:"):
                    remaining -= int(line.split()[1])
                    if remaining < 0:
                        return True
                    break
        except (OSError, ValueError, IndexError):
            continue  # Inaccessible sandbox child or exited process.
    return False


# Public static theme resources only. Never attach session cookies or page
# headers, follow redirects, or accept arbitrary filenames from the renderer.
_ADMIN_CSS = re.compile(
    r"/(?:A\.templates,,_six_by_adminvps,,_css,,_all\.min\.css,,qv==[a-zA-Z0-9]+"
    r"\+assets,,_css,,_fontawesome-all\.min\.css"
    r"\+templates,,_six_by_adminvps,,_css,,_custom\.css,,qv==[0-9]+"
    r"\+templates,,_six_by_adminvps,,_css,,_custom_dark\.css,,qv==[0-9]+"
    r"|templates/orderforms/A\.standard_cart,,_css,,_all\.min\.css,,qv==[a-zA-Z0-9]+"
    r"\+standard_cart_adminvps,,_css,,_custom\.css,,qv==[0-9]+)"
    r",Mcc\.[A-Za-z0-9_-]{6,16}\.css\.pagespeed\.cf\.[A-Za-z0-9_-]{6,16}\.css")
_STATIC = {
    "adminvps": ("/images/logo.svg", "/templates/six_by_adminvps/css/all.min.css",
                 "/templates/six_by_adminvps/css/custom.css", "/templates/six_by_adminvps/css/custom_dark.css",
                 "/assets/css/fontawesome-all.min.css", "/templates/orderforms/standard_cart/css/all.min.css",
                 "/templates/orderforms/standard_cart_adminvps/css/custom.css"),
    "cloudvps": ("/templates/lagom/assets/img/logo/logo_big.svg",
                 "/templates/lagom/core/styles/depth/assets/css/theme.css",
                 "/templates/lagom/core/styles/depth/assets/css/theme-custom.css", "/assets/css/fontawesome-all.min.css"),
}


def _theme_path(provider, request, kind):
    if provider not in _STATIC or kind not in ("Stylesheet", "Image", "Font") or request["method"] != "GET":
        return
    origin = "https://" + _HOSTS[provider]
    if not request["url"].startswith(origin + "/"):
        return
    path, sep, version = request["url"][len(origin):].partition("?")
    if kind == "Font":
        if path in ("/templates/lagom/core/styles/depth/assets/fonts/lagom-medium-icons.woff",
                    "/templates/lagom/core/styles/depth/assets/fonts/lagom-small-icons.woff") and provider == "cloudvps":
            return path
        if re.fullmatch(r"/assets/webfonts/fa-(?:regular-400|brands-400|solid-900)\.woff2?", path):
            return path
        if provider == "adminvps" and re.fullmatch(r"/templates/six_by_adminvps/fonts/glyphicons-halflings-regular\.woff2?", path):
            return path
        return
    if sep and not re.fullmatch(r"(?:v=)?[a-zA-Z0-9.]{1,24}", version):
        return
    if kind == "Image":
        if path in _STATIC[provider] and path.endswith(".svg"):
            return path
        # Only public theme assets. The request path is canonical and never
        # includes query parameters, a referrer, user data or session cookies.
        if len(path) <= 170 and re.fullmatch(
                r"/(?:images|assets/img|templates/(?:six_by_adminvps|lagom|orderforms/standard_cart(?:_adminvps)?)/(?:assets/)?(?:images|img))"
                r"/(?:[a-zA-Z0-9_-]+/){0,3}[a-zA-Z0-9_-]+\.(?:png|jpe?g|svg|gif|webp|avif)", path):
            return path
        return
    if not path.endswith(".css"):
        return
    if path in _STATIC[provider] or (provider == "adminvps" and len(path) <= 480 and _ADMIN_CSS.fullmatch(path)):
        return path


class _Pipe:
    def __init__(self, send, recv, proc, gate, deadline):
        self.send, self.recv, self.proc = send, recv, proc
        self.gate = gate
        self.deadline = deadline
        self.number = 0
        self.buf = bytearray()
        self.session = None
        self.loaded = False
        self.documents = 0
        self.sample_at = 0.0
        self.theme = {}
        self.theme_bytes = 0

    def resource(self, path):
        if path not in self.theme:
            if len(self.theme) >= 24 or self.theme_bytes > 4 * 2**20:
                raise _Stop("blocked")
            self.theme[path] = None
            ext = path.rsplit(".", 1)[-1]
            mime = {"woff": "font/woff", "woff2": "font/woff2", "svg": "image/svg+xml", "css": "text/css",
                    "jpg": "image/jpeg"}.get(ext, "image/" + ext)
            allowed = {mime}
            if ext in ("woff", "woff2"):
                allowed.update(("application/font-woff", "application/octet-stream", "application/x-font-woff"))
            try:
                with contextlib.closing(_connect(min(self.remaining(), 3), self.gate.provider)) as conn:
                    conn.request("GET", path, None, {"Accept-Encoding": "identity", "Accept": mime})
                    r = conn.getresponse()
                    if r.status == 200 and r.headers.get_content_type() in allowed:
                        data = r.read(1572865)
                        if len(data) <= 1572864:
                            self.theme_bytes += len(data)
                            self.theme[path] = (200, {"Content-Type": mime, "X-Content-Type-Options": "nosniff",
                                                      "Cache-Control": "no-store"}, data)
            except (OSError, http.client.HTTPException):
                pass
        if self.theme[path] is None:
            raise _Stop("unavailable")
        return self.theme[path]

    def over_budget(self):
        # Within a dedicated hard-bounded unit the kernel measures the whole
        # worker tree. PSS would also charge the already resident Chrome binary.
        try:
            group = Path("/proc/self/cgroup").read_text().strip()
            if re.fullmatch(r"0::/system.slice/k3-partner-login-[a-f0-9]{16}\.service", group):
                root = Path("/sys/fs/cgroup") / group[4:]
                budget = int((root / "memory.max").read_text().strip())
                if budget <= 768 * 2**20:
                    if int((root / "memory.current").read_text().strip()) > budget - 32 * 2**20:
                        raise _Stop("low_memory")
                    return False
        except (OSError, ValueError):
            pass
        return _over_budget(self.proc.pid)

    def remaining(self):
        now = time.monotonic()
        seconds = self.deadline - now
        if sys.platform == "linux" and now >= self.sample_at:
            self.sample_at = now + 0.5
            if self.over_budget():
                raise _Stop("unavailable")
        if seconds <= 0:
            raise _Stop("timeout")
        if self.proc.poll() is not None:
            raise _Stop("unavailable")
        return seconds

    def post(self, method, **params):
        self.number += 1
        message = {"id": self.number, "method": method, "params": params}
        if self.session:
            message["sessionId"] = self.session
        data = memoryview(json.dumps(message, separators=(",", ":")).encode() + b"\0")
        while data:
            self.remaining()
            data = data[os.write(self.send, data):]
        return self.number

    def message(self):
        while b"\0" not in self.buf:
            with selectors.DefaultSelector() as sel:
                sel.register(self.recv, selectors.EVENT_READ)
                if not sel.select(min(self.remaining(), 0.5)):
                    continue
            part = os.read(self.recv, 65536)
            if not part or len(self.buf) + len(part) > 4 * 1024 * 1024:
                raise _Stop("unavailable")
            self.buf.extend(part)
        data, _, self.buf = self.buf.partition(b"\0")
        return json.loads(data)

    def event(self, msg):
        if msg.get("sessionId") != self.session:
            return
        if msg.get("method") == "Page.loadEventFired" and self.documents:
            self.loaded = True
        elif msg.get("method") == "Fetch.requestPaused":
            params = msg["params"]
            kind = params["resourceType"]
            rid = params["requestId"]
            asset = _theme_path(self.gate.provider, params["request"], kind)
            if kind == "Document":
                self.documents += 1
                self.loaded = False
                if self.documents > 12:
                    raise _Stop("blocked")
            elif not asset and (kind != "Image" or self.gate.action != "login"):
                self.post("Fetch.failRequest", requestId=rid, errorReason="BlockedByClient")
                return
            try:
                if asset:
                    code, headers, body = self.resource(asset)
                else:
                    code, headers, body = self.gate.fetch(params["request"], kind, self.remaining())
            except _Stop:
                if kind == "Document":
                    raise
                self.post("Fetch.failRequest", requestId=rid, errorReason="BlockedByClient")
                return
            self.post("Fetch.fulfillRequest", requestId=rid, responseCode=code,
                      responseHeaders=[{"name": k, "value": v} for k, v in headers.items()],
                      body=base64.b64encode(body).decode("ascii"))

    def call(self, method, **params):
        number = self.post(method, **params)
        while True:
            msg = self.message()
            if msg.get("id") == number:
                if "error" in msg:
                    raise _Stop("unavailable")
                return msg["result"]
            self.event(msg)

    def screen(self):
        """Owner-only pixels. Never photograph login, service details, secrets or receipt pages."""
        if self.gate.provider not in ("cloudvps", "adminvps") or self.gate.action == "login":
            return None
        try:
            check = self.call("Runtime.evaluate", expression=_MASK, returnByValue=True)
            if check.get("result", {}).get("value") is not True:
                return None
            data = self.call("Page.captureScreenshot", format="jpeg", quality=90, fromSurface=True)["data"]
            if _picture(data):
                return data
        except (KeyError, ValueError, _Stop):
            return None
        finally:
            with contextlib.suppress(_Stop):
                self.call("Runtime.evaluate", expression="document.querySelector('style#k3-private-screen')?.remove()")

    def frame(self):
        # A live cursor must target the same layout the admin sees, including
        # the privacy stylesheet. Restore the document before extracting data.
        layout = _LAYOUT
        if self.gate.action in _READ and (self.gate.observing or hasattr(self.gate, "stage")):
            layout = ("(() => {try {(" + _MASK + ");return (" + _LAYOUT + ");}"
                      "finally {document.querySelector('style#k3-private-screen')?.remove()}})()")
        fields = self.call("Runtime.evaluate", expression=layout, returnByValue=True)["result"].get("value") or {}
        boxes = fields.get("boxes")
        if not isinstance(boxes, list) or not boxes:
            return
        points = fields.get("points", [])[:3]
        if self.gate.view == "cart":
            points = points[:1]
        for point in points:
            x, y, px, py = point
            if not _point([px, py], 2) or any(type(c) is not int or not 0 <= c <= 8192 for c in (x, y)):
                continue
            self.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, button="none")
            self.focus = [px, py]
            self.gate.notify("frame", boxes=boxes, focus=self.focus, roles=fields.get("roles"))
            if getattr(self.gate, "observing", False) and self.gate.action in _READ and not hasattr(self.gate, "stage"):
                self.publish()

    def publish(self):
        if self.gate.view in ("dashboard", "services", "invoices", "cart"):
            image = self.screen()
            if image:
                self.gate.notify("screen", focus=getattr(self, "focus", [50, 50]), image=image)
                # Pace only observed reads so the viewer can follow each live
                # focus change. There is no recording to replay on completion.
                time.sleep(.65)

    def attach(self):
        targets = self.call("Target.getTargets")["targetInfos"]
        target = next((t["targetId"] for t in targets if t["type"] == "page"), None)
        if not target:
            target = self.call("Target.createTarget", url="about:blank")["targetId"]
        self.call("Browser.setDownloadBehavior", behavior="deny")
        self.session = self.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        self.call("Page.enable")
        if getattr(self.gate, "action", "") != "login":
            self.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1.25, mobile=False)
        self.call("Network.setBypassServiceWorker", bypass=True)
        self.call("Fetch.enable", patterns=[{"urlPattern": "*", "requestStage": "Request"}])

    def open(self, action):
        self.attach()
        self.loaded = False
        nav = self.call("Page.navigate", url=self.gate.cache[0] if self.gate.cache else self.gate.start_url())
        if "errorText" in nav:
            raise _Stop("blocked")
        while True:
            while not self.loaded:
                self.event(self.message())
            self.loaded = False
            self.gate.notify("render")
            if action != "login" and self.gate.observing:
                self.frame()
                if not hasattr(self, "focus"):
                    self.publish()
            result = self.call("Runtime.evaluate", expression=_INSPECT, returnByValue=True)
            data = result["result"].get("value") or {}
            self.gate.notify("inspect", {"login_required": "login", "captcha_required": "captcha"}.get(data.get("error")))
            if data.get("authenticated") is True:
                return _public(dict(data, ok=True, code="ok"), action)
            if action != "login":
                return _error(data.get("error", "layout_changed"))
            # Only an actual human can submit the form in this native window.


def _execute(gate, home, manual, visual):
    deadline = time.monotonic() + (_LOGIN_TIMEOUT if manual else _TIMEOUT)
    gate.persist = not manual and bool(gate._digest())
    if not manual and not visual:
        if not gate._digest():
            return _error("login_required")
        gate.engine = "html"
        result = _read_html(gate, deadline)
        if result is not None:
            return result
    gate.engine = "chromium"
    with _slot(home), tempfile.TemporaryDirectory(dir=str(gate.profile)) as directory:
        with _chrome(directory, manual) as (send, recv, proc):
            return _Pipe(send, recv, proc, gate, deadline).open(gate.action)


def _work(provider, account_id, action, manual=False, *, observe=None, visual=False):
    gate = None
    try:
        _checked(provider, account_id, action, manual)
        if os.geteuid() == 0:
            raise _Stop("unavailable")
        if observe:
            observe("session", "profile", "local")
        if provider == "aeza":
            raise _Stop("unsupported")
        home = pwd.getpwuid(os.geteuid()).pw_dir
        if visual and not _room_for_chrome():
            visual = False
        if not manual and not visual:
            file = Path(home) / ".k3-partners" / _identity(provider, account_id) / "session"
            if not file.exists():
                raise _Stop("login_required")
        with _locked(home, provider, account_id) as profile:
            gate = _Gate(profile, action, provider)
            gate.engine = "local"
            if observe:
                gate.event = observe
                gate.observing = True
            try:
                result = _execute(gate, home, manual, visual)
            except _Stop as exc:
                result = _error(exc.args[0])
            if result.get("authenticated") is True:
                if manual:
                    gate._save()
                gate.mark_verified(account_id)
            elif result["code"] in ("login_required", "captcha_required"):
                gate.clear_verified()
    except _Stop as exc:
        result = _error(exc.args[0])
    except (TimeoutError, socket.timeout):
        result = _error("timeout")
    except Exception:
        # Errors can include headers, form fields or provider content.
        result = _error("unavailable")
    if observe:
        observe("result", gate.view if gate else "unknown", gate.engine if gate else "local", result["code"])
    return result


# Manual transfer between two instances of this component. No cookie export to
# the console, no general Chrome profile reader and no destination argument.
_REMOTE = ("exec /usr/bin/setpriv --reuid=kaskad-browser --regid=kaskad-browser "
           "--clear-groups --no-new-privs --inh-caps=-all /usr/bin/python3 -I "
           "/usr/local/lib/kaskad-browser.py import-session ")
_MAX_TRANSFER = 65536


def _transfer_cookie(row, provider="adminvps"):
    if provider not in _HOSTS:
        raise _Stop("unsupported")
    if not isinstance(row, list) or len(row) != 3:
        raise _Stop("blocked")
    name, value, expires = row
    if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", name)
            or not isinstance(value, str) or not re.fullmatch(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,4096}", value)
            or expires is not None and (type(expires) is not int or not time.time() < expires < 2**40)):
        raise _Stop("blocked")
    # Never import arbitrary domains, paths or flags. The schema contains none.
    return http.cookiejar.Cookie(0, name, value, None, False, _HOSTS[provider], False, False, "/", True, True,
                                 expires, expires is None, None, None, {"HttpOnly": None})


def _send(gate, account_id):
    _checked(gate.provider, account_id, "session_check")
    if not gate.verified(account_id):
        raise _Stop("login_required")
    rows = []
    for c in gate.cookies:
        if not gate.portable(c):
            continue
        row = [c.name, c.value, c.expires]
        _transfer_cookie(row, gate.provider)
        rows.append(row)
    if not rows:
        raise _Stop("login_required")
    data = json.dumps([1, gate.profile.name, int(time.time()), rows]).encode()
    if len(data) > _MAX_TRANSFER or len(rows) > 32:
        raise _Stop("blocked")
    result = subprocess.run(["/usr/bin/ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                             "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oForwardX11=no",
                             "k3-session-import", _REMOTE + gate.provider + " " + account_id], input=data,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    if result.returncode != 0:
        raise _Stop("unavailable")


def _receive(gate, data):
    if not data or len(data) > _MAX_TRANSFER:
        raise _Stop("blocked")
    try:
        version, identity, issued, rows = json.loads(data)
    except (ValueError, TypeError, RecursionError):
        raise _Stop("blocked")
    if (type(version) is not int or version != 1 or identity != gate.profile.name or type(issued) is not int
            or abs(time.time() - issued) > 120 or not isinstance(rows, list) or not 1 <= len(rows) <= 32):
        raise _Stop("blocked")
    cookies = [_transfer_cookie(row, gate.provider) for row in rows]
    if len({c.name for c in cookies}) != len(cookies):
        raise _Stop("blocked")
    gate.clear_verified()
    gate.cookies.clear()
    for cookie in cookies:
        gate.cookies.set_cookie(cookie)
    gate._save()


def _transfer(operation, provider, account_id):
    try:
        _checked(provider, account_id, "session_check")
        if provider == "aeza":
            raise _Stop("unsupported")
        if not os.geteuid():
            raise _Stop("blocked")
        user = pwd.getpwuid(os.geteuid())
        receiving = operation == "import-session"
        if receiving:
            if (sys.stdin.isatty() or user.pw_name != _USER or user.pw_dir != _HOME
                    or not _private(_HOME, user.pw_uid)):
                raise _Stop("blocked")
        elif operation != "send-session" or not sys.stdin.isatty() or not sys.stdout.isatty():
            raise _Stop("blocked")
        with _locked(user.pw_dir, provider, account_id) as profile:
            gate = _Gate(profile, "session_check", provider)
            if receiving:
                _receive(gate, sys.stdin.buffer.read(_MAX_TRANSFER + 1))
            else:
                _send(gate, account_id)
        return {"ok": True, "code": "transferred"}
    except _Stop as exc:
        return _error(exc.args[0])
    except Exception:
        return _error("unavailable")


def _probe_worker():
    try:
        with tempfile.TemporaryDirectory() as path, _chrome(path, False) as (send, recv, proc):
            pipe = _Pipe(send, recv, proc, None, time.monotonic() + 10)
            pages = pipe.call("Target.getTargets")["targetInfos"]
            page = next(t for t in pages if t["type"] == "page" and t["url"] == "about:blank")
            pipe.session = pipe.call("Target.attachToTarget", targetId=page["targetId"], flatten=True)["sessionId"]
            if pipe.call("Runtime.evaluate", expression="location.href")["result"]["value"] == "about:blank":
                return {"ok": True, "available": True, "code": "ok"}
    except Exception:
        pass
    return _error("unavailable")


def _main(argv):
    if argv == ["profiles-worker"]:
        print(json.dumps(_profiles_worker()))
        return 0
    if argv == ["probe-worker"]:
        doc = _probe_worker()
    elif argv == ["probe"]:
        doc = probe()
    elif len(argv) == 4 and argv[0] in ("worker", "observe", "visual"):
        doc = _work(*argv[1:], observe=_emit if argv[0] != "worker" else None, visual=argv[0] == "visual")
    elif len(argv) == 3 and argv[0] in ("send-session", "import-session"):
        doc = _transfer(*argv)
    elif len(argv) == 3 and argv[0] == "login" and sys.stdin.isatty():
        doc = _work(argv[1], argv[2], "login", manual=True)
    else:
        doc = _error("blocked")
    print(json.dumps(doc))
    return 0 if argv and argv[0] in ("worker", "observe", "visual") or doc["ok"] else 1


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    warnings.filterwarnings("ignore", module=r"http\.cookiejar")
    sys.exit(_main(sys.argv[1:]))
