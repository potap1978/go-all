"""The gateway's SSH to an exit node through the system ``ssh`` (К13.3, раздел 3.1): standard library only.

    scan(host, port)                 -> {"type", "blob", "fp", "line"} — the host key read WITHOUT signing in
                                        (``ssh-keyscan``); the person compares ``fp`` with what the hoster shows
                                        before any password leaves the gateway
    pin(known_hosts, host, port, k)  the key goes to the node's own known_hosts (0600); never replaced silently
    Session(host, port, user, …)     one connection per session (ControlMaster=auto, ControlPersist=600), the host
                                     key pinned (StrictHostKeyChecking=yes, own known_hosts, the pinned type only);
                                     ``call`` — up to 4 tries with pauses 2 → 5 → 15 s; ``close`` — ``ssh -O exit``

The root password lives only in the memory of the Session: ssh gets it through SSH_ASKPASS — the helper ``askpass.py``
of the delivery (0755, in the code of Kaskad, no secret in it) that asks a socket of this process (a 0700 directory of
root under /run, the peer must be root) — never through argv, the environment, a file or a journal; after ``forget()``
or 30 minutes the socket answers nothing. Every word of a command is ours and checked
by the caller; it still goes through ``shlex.quote`` (П, п. 5.3)."""

import base64
import hashlib
import os
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time

from ... import paths

SSH = "ssh"
KEYSCAN = "ssh-keyscan"
TRIES_PAUSES = (2, 5, 15)            # 4 tries
PASSWORD_TTL = 30 * 60
ASK_MAX = 8                          # answers of the askpass socket per session (one per connection attempt)
KEY_TYPES = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ssh-rsa")
_SCAN_ARG = {"ssh-ed25519": "ed25519", "ecdsa-sha2-nistp256": "ecdsa", "ssh-rsa": "rsa"}
_KEYSCAN_BAD_TYPE = re.compile(r"unknown key type|invalid.*key type|unsupported.*type|usage:", re.I)
_HOSTKEY_ALGS = {"ssh-rsa": "rsa-sha2-512,rsa-sha2-256"}     # the signatures of an RSA host key (SHA-1 is off)
_SCAN_LINE = re.compile(r"\A(\S+) (ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) ([A-Za-z0-9+/]{20,1200}={0,3})\Z")
_HOSTKEY_ERR = re.compile(r"Host key verification failed|REMOTE HOST IDENTIFICATION HAS CHANGED|"
                          r"No (ED25519|ECDSA|RSA) host key is known|host key for .* has changed", re.I)
_AUTH_ERR = re.compile(r"Permission denied|Too many authentication failures|Authentication failed", re.I)
# The SSH_ASKPASS helper: a file of the delivery (0755, tools/build_payload.py EXEC) next to this module — never written
# at run time: /run and /tmp are noexec on Ubuntu (stand Н-34: ssh got rc 126, the password never left).
ASKPASS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "askpass.py")    # this very code, not «current»

_sleep = time.sleep                  # tests replace it
_mono = time.monotonic


class SshError(Exception):
    """``code``: E_SSH_CONNECT | E_SSH_AUTH | E_SSH_HOSTKEY (К10, the codes of the gateway)."""

    def __init__(self, code, text=""):
        self.code = code
        super().__init__(code if not text else "%s: %s" % (code, text))


def run_dir():
    return paths.P("/run/kaskad/nodes")


def askpass_ok():
    """The helper can be run (a file of the delivery with its mode kept): else the password cannot reach ssh."""
    return os.path.isfile(ASKPASS) and os.access(ASKPASS, os.X_OK)


def fingerprint(blob):
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")


def _blob_type(blob):
    if len(blob) < 4:
        return None
    n = struct.unpack(">I", blob[:4])[0]
    if n > 64 or len(blob) < 4 + n:
        return None
    return blob[4:4 + n].decode("ascii", "replace")


def _env(extra=None):
    env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C",
           "HOME": os.environ.get("HOME") or "/root"}
    if extra:
        env.update(extra)
    return env


def _known_host(host, port):
    return host if int(port) == 22 else "[%s]:%d" % (host, int(port))


def _parse_scan(stdout, host, port, allowed=KEY_TYPES):
    """Parse ssh-keyscan stdout and return the highest-priority valid host key in ``KEY_TYPES`` order."""
    found = {}
    for line in stdout.decode("ascii", "replace").splitlines():
        m = _SCAN_LINE.match(line.strip())
        if not m:
            continue
        kt = m.group(2)
        if kt not in allowed or kt in found:
            continue
        try:
            blob = base64.b64decode(m.group(3), validate=True)
        except ValueError:
            continue
        if _blob_type(blob) != kt:
            continue
        found[kt] = {"type": kt, "blob": m.group(3), "fp": fingerprint(blob),
                     "line": "%s %s %s" % (_known_host(host, port), kt, m.group(3))}
    for kt in KEY_TYPES:
        if kt in found:
            return found[kt]
    return None


def scan(host, port, timeout=10):
    """The host key without signing in. -> {"type", "blob" (base64), "fp", "line"}; nothing answered —
    SshError(E_SSH_CONNECT)."""
    t0 = _mono()
    try:
        p = subprocess.run([KEYSCAN, "-T", str(timeout), "-p", str(int(port)), "-t",
                            ",".join(_SCAN_ARG[kt] for kt in KEY_TYPES), "--", host],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=_env(), timeout=timeout + 10, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired):
        raise SshError("E_SSH_CONNECT", "no host key")
    elapsed = _mono() - t0
    got = _parse_scan(p.stdout, host, port)
    if got is not None:
        return got
    # Fallback to sequential per-type scans only for stubs or legacy ssh-keyscan that do not accept
    # comma-separated -t lists (never after a timeout or network/connection error).
    err_s = (p.stderr or b"").decode("ascii", "replace").strip()
    timed_out = timeout > 0 and elapsed >= timeout * 0.75
    need_fallback = not timed_out and (
        (p.returncode == 0 and not err_s)
        or (p.returncode != 0 and bool(_KEYSCAN_BAD_TYPE.search(err_s)))
    )
    if need_fallback:
        for kt in KEY_TYPES:
            try:
                p = subprocess.run([KEYSCAN, "-T", str(timeout), "-p", str(int(port)), "-t", _SCAN_ARG[kt],
                                    "--", host],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   env=_env(), timeout=timeout + 10, start_new_session=True)
            except (OSError, subprocess.TimeoutExpired):
                continue
            got = _parse_scan(p.stdout, host, port, allowed=(kt,))
            if got is not None:
                return got
    raise SshError("E_SSH_CONNECT", "no host key")


def pin(known_hosts, host, port, key):
    """The pinned host key of the node: written once; another key already there — SshError(E_SSH_HOSTKEY)."""
    line = "%s %s %s" % (_known_host(host, port), key["type"], key["blob"])
    try:
        with open(known_hosts, encoding="ascii") as f:
            cur = f.read().strip()
    except OSError:
        cur = ""
    if cur and cur != line:
        raise SshError("E_SSH_HOSTKEY", "another key is pinned")
    if not cur:
        tmp = known_hosts + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(line + "\n")
        os.rename(tmp, known_hosts)
    return line


class _Asker(object):
    """The socket the askpass helper reads the password from: root only, at most ASK_MAX answers, PASSWORD_TTL s."""

    def __init__(self, sock_path, password):
        self.path = sock_path
        self._pw = bytearray(password.encode("utf-8"))
        self._left = ASK_MAX
        self._until = _mono() + PASSWORD_TTL
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            self._srv.bind(sock_path)
        finally:
            os.umask(old)
        self._srv.listen(2)
        self._srv.settimeout(0.5)
        self._stop = False
        self._t = threading.Thread(target=self._serve, name="kaskad-askpass")
        self._t.daemon = True
        self._t.start()

    def _peer_ok(self, conn):
        so = getattr(socket, "SO_PEERCRED", None)
        if so is None:                                  # not Linux (the tests): the 0700 directory guards it
            return True
        try:
            _pid, uid, _gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, so, struct.calcsize("3i")))
        except OSError:
            return False
        return uid == os.geteuid()

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                if self._left > 0 and _mono() < self._until and self._pw and self._peer_ok(conn):
                    self._left -= 1
                    conn.sendall(bytes(self._pw))
            except OSError:
                pass
            finally:
                conn.close()

    def close(self):
        self._stop = True
        for i in range(len(self._pw)):
            self._pw[i] = 0
        del self._pw[:]
        try:
            self._srv.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass


class Session(object):
    """One SSH session to a node as ``user`` (``root`` for Ш1–Ш5, ``kaskad`` after). ``key_file`` — the gateway's key
    of this node; ``password`` — root's password (kept only here, see the module). ``ctl`` — the directory of the
    control socket and of the askpass socket (0700)."""

    def __init__(self, host, port, user, known_hosts, key_type, ctl, key_file=None, password=None):
        self.host, self.port, self.user = host, int(port), user
        self.known_hosts, self.key_type, self.key_file = known_hosts, key_type, key_file
        self.ctl = ctl
        os.makedirs(ctl, 0o700, exist_ok=True)
        os.chmod(ctl, 0o700)
        self.control = os.path.join(ctl, "%s.sock" % ("r" if user == "root" else "k"))
        self._asker = None
        self._askpass = None
        if password is not None:
            if not askpass_ok():
                raise SshError("E_ASKPASS", "the helper is not executable")
            self._askpass = ASKPASS
            self._asker = _Asker(os.path.join(ctl, "ask.sock"), password)

    def _opts(self):
        o = ["-F", "/dev/null", "-p", str(self.port), "-l", self.user,
             "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + self.known_hosts,
             "-o", "GlobalKnownHostsFile=/dev/null", "-o", "HostKeyAlgorithms=" + _HOSTKEY_ALGS.get(self.key_type,
                                                                                                    self.key_type),
             "-o", "UpdateHostKeys=no", "-o", "CheckHostIP=no",
             "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
             "-o", "ControlMaster=auto", "-o", "ControlPath=" + self.control, "-o", "ControlPersist=600",
             "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ClearAllForwardings=yes",
             "-o", "RequestTTY=no", "-o", "LogLevel=ERROR"]
        if self._asker is not None:
            o += ["-o", "BatchMode=no", "-o", "PubkeyAuthentication=no",
                  "-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "NumberOfPasswordPrompts=1"]
        else:
            o += ["-o", "BatchMode=yes", "-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
                  "-o", "PreferredAuthentications=publickey", "-o", "IdentitiesOnly=yes", "-i", self.key_file]
        return o

    def _env(self):
        if self._asker is None:
            return _env()
        return _env({"SSH_ASKPASS": self._askpass, "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": ":0",
                     "KASKAD_ASKPASS_SOCK": self._asker.path})

    def once(self, words, stdin=b"", timeout=60):
        """One try. ``words`` — the remote command, word by word (ours). -> (rc, stdout bytes, stderr text);
        rc 255 — ssh itself failed (connection, authentication, host key)."""
        argv = [SSH] + self._opts() + ["--", self.host] + [shlex.quote(w) for w in words]
        try:
            p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env=self._env(), start_new_session=True)
        except OSError as e:
            return 255, b"", str(e)
        try:
            out, err = p.communicate(input=stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.communicate()
            return 255, b"", "timeout"
        return p.returncode, out, err.decode("utf-8", "replace")[-2000:]

    def call(self, words, stdin=b"", timeout=60, tries=None):
        """``once`` with the tries of К13.3. A changed host key or a refused sign-in — SshError at once; the
        connection failing every try — SshError(E_SSH_CONNECT). -> (rc, stdout bytes) of the remote command."""
        pauses = list(TRIES_PAUSES if tries is None else tries)
        while True:
            rc, out, err = self.once(words, stdin, timeout)
            if rc != 255:
                return rc, out
            if _HOSTKEY_ERR.search(err or ""):
                raise SshError("E_SSH_HOSTKEY")
            if _AUTH_ERR.search(err or ""):
                raise SshError("E_SSH_AUTH")
            if not pauses:
                raise SshError("E_SSH_CONNECT")
            _sleep(pauses.pop(0))

    def forget(self):
        """The password goes (Ш5 done): the socket closes (the helper — a file of the delivery — stays). The open
        connection stays."""
        if self._asker is not None:
            self._asker.close()
            self._asker = None
        self._askpass = None

    def close(self):
        """``ssh -O exit`` of the control connection (Ш5: root is closed by the gateway itself, раздел 9 п. 4)."""
        try:
            subprocess.run([SSH, "-F", "/dev/null", "-o", "ControlPath=" + self.control, "-O", "exit", "--",
                            self.host], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, env=_env(), timeout=15, start_new_session=True)
        except (OSError, subprocess.TimeoutExpired):
            pass
        self.forget()
        try:
            os.unlink(self.control)
        except OSError:
            pass


def clean_ctl(ctl):
    shutil.rmtree(ctl, ignore_errors=True)
