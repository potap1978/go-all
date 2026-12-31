#!/usr/bin/python3 -I
"""kaskad-node — the mediator on an exit node (SPEC-exit-node-install-key-2026-11-10, К6, К13.2, раздел 9 п. 3).

The ONLY thing the user ``kaskad`` may run (``/etc/sudoers.d/kaskad-node``: ``kaskad-node --ssh`` and nothing else;
its key: ``restrict,command="sudo -n /usr/local/sbin/kaskad-node --ssh"``). The words come from SSH_ORIGINAL_COMMAND,
never through a shell; every word is checked by the expressions of К13.2; the environment is cleared; the answer is ONE
line of JSON ``{"ok", "code", "message", …}``, rc 0 when ``ok`` else 1; the journal /var/log/kaskad-node.log (0600)
gets the time, the caller, the action with its words, the code and rc — never stdin.

Gateway Kaskad copies this file to the node as it is (Ш5) and runs it once as root without installing it (Ш1, the
probe: ``probe`` — the answer of ``info`` with ``"agent": null`` and ``caps`` of the products already there, Н-75;
nothing is written).

Honest boundary (раздел 9 п. 3): ``install-start`` runs as root the installer of the package the gateway sent; whoever
holds the gateway's key can install anything here. The mediator is a journal and a narrow door, not a defence against
a broken gateway. Standard library only; Python 3.8+."""

import base64
import errno
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

AGENT_VERSION = "1.7.0"             # swap diagnostics and a separate, confirmed setup operation
CONTRACT = [1]
ROOT = ""                           # tests only — a prefix of every path (never read from the environment)
OWNER_UID = 0                       # the owner the policy must have (tests only: their own uid)
ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root", "LANG": "C.UTF-8"}

POLICY = "/etc/kaskad-node/policy.json"
NODE = "/etc/kaskad-node/node.json"
DOCKER_LOCK_CONF = "/etc/kaskad-node/docker-user.json"
DOCKER_LOCK_SERVICE = "kaskad-node-docker-lock.service"
DOCKER_LOCK_UNIT = "/etc/systemd/system/" + DOCKER_LOCK_SERVICE
COMPAT_COMMENT = "kaskad-compat"
COMPAT_UDP_COMMENT = "kaskad-compat-udp"
COMPAT_COMMENTS = (COMPAT_COMMENT, COMPAT_UDP_COMMENT)
COMPAT_SYSCTL = "/etc/sysctl.d/99-zz-kaskad-compat.conf"
COMPAT_CONF = "/etc/kaskad-node/compat.json"
COMPAT_SCRIPT = "/usr/local/libexec/kaskad-node-compat.sh"
COMPAT_SERVICE = "kaskad-node-compat.service"
COMPAT_UNIT = "/etc/systemd/system/" + COMPAT_SERVICE
COMPAT_TIMER = "kaskad-node-compat.timer"
COMPAT_TIMER_UNIT = "/etc/systemd/system/" + COMPAT_TIMER
WHITEVPN_WHITELIST_CUSTOM = "/opt/block-traffic/whitelist/custom.txt"
WHITEVPN_IPSET_RULES = "/etc/ipset.rules"
LOG = "/var/log/kaskad-node.log"
PKG = "/var/lib/kaskad-node/pkg"
PREV = "/var/lib/kaskad-node-prev"  # NODE-RETAKE: the copy of the management before a setup (scripts.PREV)
NEEDRESTART_DIR = "/etc/needrestart"
NEEDRESTART_CONFD = "/etc/needrestart/conf.d"
NEEDRESTART_MAIN = "/etc/needrestart/needrestart.conf"
NEEDRESTART_CONF = "/etc/needrestart/conf.d/99-kaskad-node.conf"
NEEDRESTART_MARK = "# kaskad-node: exclude Kaskad exit node units from needrestart restarts"
NEEDRESTART_TEXT = NEEDRESTART_MARK + "\n$nrconf{override_rc}{qr(^kaskad-node-)} = 0;\n"
INSTALL_KEY_DIR = "/opt/go-installer/install-key"
AK = "/home/kaskad/.ssh/authorized_keys"
ROOT_AK = "/root/.ssh/authorized_keys"
PORTS_D = "/etc/go-ports.d"
GOINSTALL = "/usr/local/bin/goinstall"
PROGRESS = "/opt/go-installer/install-key/%s/progress.json"
SELF = "/usr/local/sbin/kaskad-node"

MAINTENANCE = ("tool-run", "package-plan", "package-install", "swap-enable")
ACTIONS = MAINTENANCE + ("version", "protection", "info", "diagnostics", "journal-rotate",
           "pkg-begin", "pkg-put", "pkg-verify", "install-start", "install-status",
           "install-result", "install-ack", "install-rollback", "unenroll", "caps", "user-add", "user-del",
           "docker-user-lock", "docker-user-restore", "heal-compat", "compat-restore")
ARITY = {"version": 0, "protection": 0, "info": 0, "diagnostics": 0, "journal-rotate": 0,
         "pkg-begin": 1, "pkg-put": 3, "pkg-verify": 1, "install-start": 1,
         "install-status": 1, "install-result": 1, "install-ack": 1, "install-rollback": 1, "unenroll": 0,
         "caps": 0, "user-add": 1, "user-del": 1, "docker-user-lock": 0, "docker-user-restore": 0,
         "heal-compat": 0, "compat-restore": 0}
ARITY.update(dict.fromkeys(MAINTENANCE, 0))
USER_ACTIONS = ("user-add", "user-del")       # 1.1.0 (SPEC-exit-node-web-manual U1): their word is a product
COMPONENTS = ("goinstaller", "goamnezia", "govless", "govless-xui", "shield-lists", "site-template")

R_ACTION = re.compile(r"\A[a-z][a-z0-9-]{1,31}\Z")
R_IID = re.compile(r"\A[0-9a-f]{16}\Z")
R_PRODUCT = re.compile(r"\A(goamnezia|govless)\Z")
R_CODE = re.compile(r"\A[A-Z][A-Z0-9_]{1,40}\Z")
R_FILE = re.compile(r"\A[a-z][a-z0-9-]{0,31}\.tar\.gz\Z")
R_OFFSET = re.compile(r"\A[0-9]{1,12}\Z")
R_COMMAND = re.compile(r"\A[A-Za-z0-9._ -]{1,256}\Z")
R_TOKEN = re.compile(r"\A[A-Za-z0-9._-]{1,32}\Z")
SHAPE = re.compile(r"\AKIK([1-9][0-9]{0,2})\.([A-Za-z0-9_-]+)\.([0-9a-f]{16})\Z")
PUBKEY = re.compile(r"\Assh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}\Z")
# Н-122: a repository of Docker as a product names it (``amnezia-awg2``, ``amneziavpn/amneziawg-go``) — no tag, no
# digest, no registry with a port, never a word that starts with «-»; a tag as Docker lists it («<none>» is none)
R_IMAGE = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,62}(?:/[a-z0-9][a-z0-9._-]{0,62}){0,2}\Z")
R_IMAGE_TAG = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9._-]{0,127}\Z")
R_IMAGE_USED = re.compile(r"is using its referenced image|is being used by|in use by a container")

CHUNK = 4 << 20                     # pkg-put: at most 4 MiB per call (negotiated via pkg-begin chunk field)
FILE_MAX = 200 << 20                # К5.2: one file ≤ 200 MiB, the package ≤ 400 MiB
PKG_MAX = 400 << 20
UNPACK_MAX = 1 << 30                # what the archives of one package may unpack to (bytes)
MEMBERS_MAX = 50000
KEY_MAX = 3072
RESULT_MAX = 1 << 20                # the mediator reads result.json up to this; the gateway takes ≤ 256 KiB
INSTALL_TIMEOUT = 3600
ROLLBACK_TIMEOUT = 900
USER_STDIN_MAX = 4096               # U1: the task of user-add / user-del (JSON) — at most 4 KiB
USER_ANSWER_MAX = 64 << 10          # … the answer of goInstaller — one line of at most 64 KiB
USER_TIMEOUT = 120
IMAGES_ASK = b'{"images":"remove"}'      # Н-122: stdin of install-rollback of «Удалить всё с ноды» (none — as 1.1.0)
IMAGES_MAX = 16                     # … the images of one installation at most
IMAGES_TIMEOUT = 60                 # … s for all of them (a docker that hangs does not hold the answer)
CAPS_PROBE_TIMEOUT = 15             # the probe asks goInstaller its caps (Н-75): no answer by then — not known
DOCKER_LOCK_COMMENT = "kaskad-q41"  # [q41]: exact marker skipped by _conflicts() (Round 1 Z2)
DOCKER_LOCK_CHAIN = "KASKAD-Q41"
DOCKER_LOCK_STDIN_MAX = 4096
DOCKER_LOCK_MAX = 32
DOCKER_LOCK_UNIT_TEXT = (
    "[Unit]\n"
    "Description=Restore goKaskad K-3 DOCKER-USER UDP port protection\n"
    "After=docker.service network-online.target\n"
    "Wants=network-online.target\n"
    "\n"
    "[Service]\n"
    "Type=oneshot\n"
    "ExecStart=/usr/local/sbin/kaskad-node docker-user-restore\n"
    "RemainAfterExit=yes\n"
    "\n"
    "[Install]\n"
    "WantedBy=multi-user.target\n"
)
_V4_DENY = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/3"))
_V6_GLOBAL = ipaddress.ip_network("2000::/3")


class Done(Exception):
    def __init__(self, ok, code, message="", **extra):
        self.ok, self.code, self.message, self.extra = ok, code, message, extra
        super().__init__(code)


def P(path):
    return ROOT + path


def _is_root():
    return os.geteuid() == 0


def _now():
    return int(time.time())


def _kill_pgrp(p):
    """Terminate an entire subprocess process group cleanly on timeout (reaping the child without pipe hang)."""
    if p is None:
        return
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            p.kill()
        except OSError:
            pass
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    for stream in (p.stdin, p.stdout, p.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def run(argv, stdin=None, timeout=60):
    """A command with the cleared environment; never a shell. -> (rc, stdout text, stderr text)."""
    p = None
    try:
        p = subprocess.Popen(
            list(argv),
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(ENV),
            close_fds=True,
            start_new_session=True,
        )
        out, err = p.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_pgrp(p)
        return 124, "", "timeout"
    except OSError:
        _kill_pgrp(p)
        return 127, "", "not found"
    except BaseException:
        _kill_pgrp(p)
        raise
    return p.returncode, (out or b"").decode("utf-8", "replace"), (err or b"").decode("utf-8", "replace")


def fail(code, message="", **extra):
    raise Done(False, code, message, **extra)


def ok(**extra):
    raise Done(True, "OK", "", **extra)


def token(x, default="unknown"):
    """A word of the system (a process name, an interface, a version) for the answer: by ``R_TOKEN`` or ``default``."""
    return x if isinstance(x, str) and R_TOKEN.match(x) else default


# ── files ─────────────────────────────────────────────────────────────────

def _read(path, limit, follow=False):
    """Bytes of a regular file (no link followed), at most ``limit`` (more — None); no file — None. ``follow`` — only
    for the facts of the system read and never written here (/etc/os-release is a link on Ubuntu and Debian, Н-35);
    every file the mediator or the installer writes, and the package, are read without following a link."""
    try:
        fd = os.open(path, os.O_RDONLY | (0 if follow else getattr(os, "O_NOFOLLOW", 0)))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = b""
        while len(data) <= limit:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            data += chunk
        return data if len(data) <= limit else None
    finally:
        os.close(fd)


def _json_file(path, limit=1 << 16):
    data = _read(path, limit)
    if data is None:
        return None
    try:
        return json.loads(data.decode("utf-8"))
    except ValueError:
        return None


def _write_all(fd, data):
    mv = memoryview(data)
    written = 0
    try:
        while written < len(mv):
            n = os.write(fd, mv[written:])
            if n <= 0:
                raise OSError("short write")
            written += n
    finally:
        mv.release()


def _write(path, data, mode=0o600):
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        _write_all(fd, data)
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.close(fd)
    os.chmod(tmp, mode)
    os.rename(tmp, path)


def _mkdirs(path, mode=0o700):
    if os.path.islink(path):
        fail("E_INTERNAL", "link in place of a directory")
    os.makedirs(path, mode=mode, exist_ok=True)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        fail("E_INTERNAL", "not a directory")
    os.chmod(path, mode)


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def _size(path):
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    return st.st_size if stat.S_ISREG(st.st_mode) else 0


# ── the key (К4 п. 1–6) ───────────────────────────────────────────────────

def decode_key(s):
    """К4 п. 1–6 over the bytes of stdin -> (payload, None) | (None, (code, detail)). The same rules as the gateway's
    codec (kaskad.gw.nodes.kik): spaces and line breaks at the edges dropped, ≤ 3072, the shape, the version 1, the
    sum, a JSON object of ASCII 0x20–0x7E without repeats and fractions, nesting ≤ 6, ``v`` = N."""
    s = s.strip(b" \t\r\n")
    if len(s) > KEY_MAX:
        return None, ("E_KEY_TOO_LONG", {"length": len(s), "max": KEY_MAX})
    try:
        s = s.decode("ascii")
    except UnicodeDecodeError:
        return None, ("E_KEY_FORMAT", {"reason": "shape"})
    m = SHAPE.match(s)
    if not m:
        return None, ("E_KEY_FORMAT", {"reason": "shape"})
    ver = int(m.group(1))
    if ver not in CONTRACT:
        return None, ("E_KEY_VERSION", {"got": ver, "supported": list(CONTRACT)})
    head = s.rsplit(".", 1)[0]
    if hashlib.sha256(head.encode("ascii")).hexdigest()[:16] != m.group(3):
        return None, ("E_KEY_CHECKSUM", {})
    try:
        b = m.group(2)
        if len(b) % 4 == 1:
            raise ValueError()
        raw = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4))
        if any(c < 0x20 or c > 0x7E for c in bytearray(raw)):
            raise ValueError()

        def nodup(pairs):
            d = {}
            for k, v in pairs:
                if k in d:
                    raise ValueError()
                d[k] = v
            return d

        def nofloat(_x):
            raise ValueError()

        obj = json.loads(raw.decode("ascii"), object_pairs_hook=nodup, parse_float=nofloat, parse_constant=nofloat)

        def depth(o):
            if isinstance(o, dict):
                return 1 + max([depth(v) for v in o.values()] or [0])
            if isinstance(o, list):
                return 1 + max([depth(v) for v in o] or [0])
            return 0
        if not isinstance(obj, dict) or depth(obj) > 6:
            raise ValueError()
    except Exception:
        return None, ("E_KEY_FORMAT", {"reason": "payload"})
    if obj.get("v") != ver or isinstance(obj.get("v"), bool):
        return None, ("E_KEY_FORMAT", {"reason": "version_mismatch"})
    return obj, s


# ── the manifest (К5.2) ───────────────────────────────────────────────────

def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def manifest_ok(m, iid):
    if not isinstance(m, dict) or set(m) != {"arch", "components", "contract", "created", "iid"}:
        return False
    if not _is_int(m["contract"]) or m["contract"] != 1 or m["iid"] != iid:
        return False
    if not _is_int(m["created"]) or m["created"] < 0 or not isinstance(m["arch"], str):
        return False
    if not isinstance(m["components"], list) or not m["components"]:
        return False
    names, total = set(), 0
    for c in m["components"]:
        if not isinstance(c, dict) or set(c) != {"commit", "file", "name", "ref", "sha256", "size", "version"}:
            return False
        if c["name"] not in COMPONENTS or c["name"] in names or c["file"] != c["name"] + ".tar.gz":
            return False
        names.add(c["name"])
        for f in ("version", "ref"):
            if not isinstance(c[f], str) or not re.match(r"\A[A-Za-z0-9._-]{1,32}\Z", c[f]):
                return False
        if not isinstance(c["commit"], str) or not re.match(r"\A[0-9a-f]{40}\Z", c["commit"]):
            return False
        if not isinstance(c["sha256"], str) or not re.match(r"\A[0-9a-f]{64}\Z", c["sha256"]):
            return False
        if not _is_int(c["size"]) or not 0 < c["size"] <= FILE_MAX:
            return False
        total += c["size"]
    return total <= PKG_MAX


def _pkg(iid):
    return P(PKG + "/" + iid)


def _manifest(iid):
    """The manifest of a started transfer, else E_NO_SUCH."""
    d = _pkg(iid)
    if os.path.islink(d) or not os.path.isdir(d):
        fail("E_NO_SUCH", "no such installation")
    m = _json_file(d + "/manifest.json", 1 << 20)
    if not manifest_ok(m, iid):
        fail("E_NO_SUCH", "no manifest")
    return m


def _files(m):
    return [{"file": c["file"], "size": c["size"]} for c in m["components"]]


# ── safe unpacking (раздел 9 п. 1) ────────────────────────────────────────

def _member_path(name):
    """A member name -> its parts, or None: relative, no «..», no empty or «.» parts but a leading «./»."""
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name or name.startswith("/"):
        return None
    parts = [x for x in name.split("/")]
    while parts and parts[0] == ".":
        parts = parts[1:]
    while parts and parts[-1] == "":
        parts = parts[:-1]
    if not parts or any(x in ("", ".", "..") for x in parts):
        return None
    if any(len(x) > 255 for x in parts) or len(name) > 4096:
        return None
    return parts


def unpack(archive, dest):
    """Unpack ``archive`` (tar.gz) into the new directory ``dest``: only regular files and directories, relative
    paths without «..», no links or devices, within the size and number limits. Anything else — ValueError (nothing
    left behind). Never ``extractall``: every member is written by hand under ``dest``."""
    if os.path.lexists(dest):
        shutil.rmtree(dest, ignore_errors=True)
    os.mkdir(dest, 0o755)
    total, count = 0, 0
    try:
        with tarfile.open(archive, "r:gz") as tf:
            for m in tf:
                count += 1
                if count > MEMBERS_MAX:
                    raise ValueError("too many members")
                parts = _member_path(m.name)
                if parts is None:
                    raise ValueError("bad path")
                if m.isdir():
                    path = dest
                    for x in parts:
                        path = os.path.join(path, x)
                        if os.path.islink(path):
                            raise ValueError("link")
                        if not os.path.isdir(path):
                            os.mkdir(path, 0o755)
                    continue
                if not m.isreg():
                    raise ValueError("not a regular file")
                total += m.size
                if total > UNPACK_MAX:
                    raise ValueError("too big")
                path = dest
                for x in parts[:-1]:
                    path = os.path.join(path, x)
                    if os.path.islink(path):
                        raise ValueError("link")
                    if not os.path.isdir(path):
                        os.mkdir(path, 0o755)
                path = os.path.join(path, parts[-1])
                mode = 0o755 if m.mode & 0o111 else 0o644
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
                src = tf.extractfile(m)
                left = m.size
                try:
                    while left > 0:
                        chunk = src.read(min(left, 1 << 20))
                        if not chunk:
                            raise ValueError("short member")
                        os.write(fd, chunk)
                        left -= len(chunk)
                finally:
                    os.close(fd)
                os.chmod(path, mode)
    except (tarfile.TarError, OSError, EOFError, ValueError) as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise ValueError(str(e)[:80])


# ── the installation unit ─────────────────────────────────────────────────

def unit(iid):
    return "kaskad-node-install-%s" % iid


def _active(iid):
    rc, out, _ = run(["systemctl", "is-active", unit(iid) + ".service"], timeout=20)
    return out.strip() in ("active", "activating", "reloading", "deactivating")


def _state(iid):
    d = _pkg(iid)
    if os.path.islink(d) or not os.path.isdir(d):
        return "none"
    if not os.path.exists(d + "/.started"):
        return "none"
    if _active(iid):
        return "running"
    if os.path.isfile(d + "/result.json") and not os.path.islink(d + "/result.json"):
        return "done"
    return "dead"


def _lock(iid):
    d = _pkg(iid)
    fd = os.open(d + "/.lock", os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        fail("E_BUSY", "another call of this installation is running")
    return fd


def _installer_argv(iid, verb):
    """The command of goInstaller, through ``env -i`` with the short list (К0 п. 10): the copy from the package, or
    the installed command once the package is gone (rollback only)."""
    d = _pkg(iid)
    env = ["/usr/bin/env", "-i"] + ["%s=%s" % (k, ENV[k]) for k in ("PATH", "HOME", "LANG")]
    gi = d + "/goinstaller/go-installer.sh"
    if verb == "apply":
        return env + ["/bin/bash", gi, "--install-key", "apply", "--key-file", d + "/key", "--pkg-dir", d,
                      "--result-file", d + "/result.json", "--json"]
    if not os.path.islink(d) and not os.path.islink(d + "/goinstaller") \
            and os.path.isfile(gi) and not os.path.islink(gi):
        return env + ["/bin/bash", gi, "--install-key", "rollback", "--iid", iid, "--json"]
    if os.path.isfile(P(GOINSTALL)) and not os.path.islink(P(GOINSTALL)):
        return env + [P(GOINSTALL), "--install-key", "rollback", "--iid", iid, "--json"]
    return None


def _last_json(text):
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                o = json.loads(line)
            except ValueError:
                return None
            return o if isinstance(o, dict) else None
    return None


# ── facts of the node (info, probe) ───────────────────────────────────────

def _os_release():
    """``<ID>-<VERSION_ID>`` by os-release(5): /etc/os-release (a link to ../usr/lib/os-release on Ubuntu 24.04 and
    Debian 12 — followed, it is only read), else /usr/lib/os-release; no ID or no version — ``unknown``."""
    data = _read(P("/etc/os-release"), 1 << 16, follow=True) or _read(P("/usr/lib/os-release"), 1 << 16,
                                                                       follow=True) or b""
    kv = {}
    for line in data.decode("utf-8", "replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip().strip('"').strip("'")
    if not kv.get("ID") or not kv.get("VERSION_ID"):
        return "unknown"
    s = "%s-%s" % (kv["ID"], kv["VERSION_ID"])
    return s if re.match(r"\A[a-z0-9._-]{1,40}\Z", s) else "unknown"


def _arch():
    rc, out, _ = run(["dpkg", "--print-architecture"], timeout=10)
    a = out.strip() if rc == 0 else ""
    if not a:
        a = {"x86_64": "amd64", "aarch64": "arm64"}.get(os.uname().machine, os.uname().machine)
    return token(a)


def _mem_mb():
    data = _read(P("/proc/meminfo"), 1 << 16) or b""
    for line in data.decode("ascii", "replace").splitlines():
        if line.startswith("MemTotal:"):
            try:
                return int(line.split()[1]) // 1024
            except (IndexError, ValueError):
                return 0
    return 0


def _disk_free_mb(path="/"):
    try:
        st = os.statvfs(P(path) or "/")
    except OSError:
        return 0
    return st.f_bavail * st.f_frsize // (1 << 20)


def _addrs():
    rc, out, _ = run(["ip", "-j", "addr", "show", "scope", "global"], timeout=10)
    try:
        doc = json.loads(out) if rc == 0 else []
    except ValueError:
        doc = []
    res = []
    for i in doc if isinstance(doc, list) else []:
        if not isinstance(i, dict):
            continue
        for a in i.get("addr_info") or []:
            if not isinstance(a, dict) or a.get("scope") != "global":
                continue
            fam = {"inet": 4, "inet6": 6}.get(a.get("family"))
            addr = a.get("local")
            if fam and isinstance(addr, str) and re.match(r"\A[0-9a-fA-F.:]{2,45}\Z", addr):
                res.append({"if": token(i.get("ifname")), "family": fam, "addr": addr})
    return res


def _listen():
    rc, out, _ = run(["ss", "-H", "-tulnp"], timeout=15)
    rows, seen = [], set()
    for line in out.splitlines() if rc == 0 else []:
        f = line.split()
        if len(f) < 5 or f[0] not in ("tcp", "udp"):
            continue
        addr, _, port = f[4].rpartition(":")
        if not port.isdigit():
            continue
        addr = addr.strip("[]").split("%")[0]
        bind = "loopback" if addr.startswith("127.") or addr in ("::1", "::ffff:127.0.0.1") else "public"
        m = re.search(r'users:\(\("([^"]{1,64})"', line)
        row = (f[0], int(port), bind, token(m.group(1)) if m else "unknown")
        if row not in seen:
            seen.add(row)
            rows.append({"proto": row[0], "port": row[1], "bind": row[2], "holder": row[3]})
    return rows


def _reserved():
    out = []
    d = P(PORTS_D)
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json"):
            continue
        doc = _json_file(os.path.join(d, n))
        if not isinstance(doc, dict) or not isinstance(doc.get("ports"), list):
            continue
        owner = token(doc.get("owner"), "other")
        for p in doc["ports"]:
            if isinstance(p, dict) and p.get("proto") in ("tcp", "udp") and _is_int(p.get("port")) \
                    and 0 < p["port"] < 65536:
                out.append({"proto": p["proto"], "port": p["port"], "owner": owner})
    return out


def _products():
    res = {"goinstaller": None, "goamnezia": None, "govless": None}
    gi = P(GOINSTALL)
    if os.path.isfile(gi):
        env = ["/usr/bin/env", "-i"] + ["%s=%s" % (k, ENV[k]) for k in ("PATH", "HOME", "LANG")]
        rc, out, _ = run(env + [gi, "--version"], timeout=20)
        m = re.search(r"([0-9]{1,4}(\.[0-9]{1,4}){1,3})", out or "")
        res["goinstaller"] = m.group(1) if rc == 0 and m else "unknown"
        rc, out, _ = run(env + [gi, "--list", "--json"], timeout=30)
        doc = _last_json(out) if rc == 0 else None
        for p in (doc or {}).get("products") or []:
            if isinstance(p, dict) and p.get("id") in ("goamnezia", "govless") and p.get("installed") is True:
                res[p["id"]] = token(p.get("version"))
    for pid in ("goamnezia", "govless"):              # a trace without goInstaller (a product installed by hand)
        if res[pid] is None and (os.path.exists(P("/usr/local/bin/" + pid)) or _nonempty(P("/opt/" + pid))):
            res[pid] = "unknown"
    return res


def _nonempty(d):
    try:
        return os.path.isdir(d) and bool(os.listdir(d))
    except OSError:
        return False


def _ufw():
    rc, out, _ = run(["ufw", "status"], timeout=15)
    if rc == 127:
        return {"active": False, "limit22": False}
    active = bool(re.search(r"^Status:\s*active", out or "", re.M))
    limit = bool(re.search(r"^22(/tcp)?(\s+\(v6\))?\s+LIMIT", out or "", re.M))
    return {"active": active, "limit22": active and limit}


def _conflicts():
    """Detect common WhiteVPN v0.9 / HostGuard / DOCKER-USER / IPv6-forwarding conflicts on an exit node.
    Read-only, bounded, never raises; standard library only."""
    whitevpn = False
    hostguard = False
    for p in ("/usr/local/bin/whitevpn", "/usr/bin/whitevpn", "/usr/local/sbin/whitevpn",
              "/etc/whitevpn", "/opt/whitevpn",
              "/opt/block-traffic", "/etc/block-ips", "/usr/local/bin/blockme"):
        if os.path.exists(P(p)):
            whitevpn = True
    for p in ("/usr/local/bin/hostguard", "/usr/bin/hostguard", "/usr/sbin/hostguard",
              "/usr/local/sbin/hostguard", "/etc/hostguard", "/opt/hostguard"):
        if os.path.exists(P(p)):
            hostguard = True
    for d in ("/etc/systemd/system", "/lib/systemd/system", "/usr/lib/systemd/system"):
        try:
            names = os.listdir(P(d))
        except OSError:
            continue
        for n in names[:512]:
            low = n.lower()
            if (low.startswith("whitevpn") or low.startswith("block-ips-bot")) and low.endswith((".service", ".timer")):
                whitevpn = True
            elif low.startswith("hostguard") and low.endswith((".service", ".timer")):
                hostguard = True
    rc, out, _ = run(["systemctl", "list-units", "--type=service", "--all", "--no-legend", "--no-pager"], timeout=10)
    if rc == 0:
        for line in out.splitlines()[:512]:
            unit_name = (line.split(None, 1)[0] if line.strip() else "").lower()
            if unit_name.startswith("whitevpn") or unit_name.startswith("block-ips-bot"):
                whitevpn = True
            elif unit_name.startswith("hostguard"):
                hostguard = True
    rc, out, _ = run(["nft", "list", "chains"], timeout=10)
    if rc == 0:
        low = out.lower()
        if "whitevpn" in low:
            whitevpn = True
        if "hostguard" in low:
            hostguard = True
    rc_ips, out_ips, _ = run(["ipset", "list", "-n"], timeout=10)
    if rc_ips == 0 and out_ips:
        names_ips = {ln.strip().lower() for ln in out_ips.splitlines()[:128] if ln.strip()}
        if names_ips & {"whitevpn_doh", "whitevpn_allow", "blocked_ips"}:
            if names_ips & {"whitevpn_doh", "whitevpn_allow"}:
                whitevpn = True
    docker_user_drop = False
    for cmd in ("iptables", "ip6tables"):
        rc, out, _ = run([cmd, "-S", "DOCKER-USER"], timeout=10)
        if rc == 127:
            continue
        if rc == 0:
            for line in out.splitlines()[:256]:
                s = line.strip()
                if not s.startswith("-A DOCKER-USER"):
                    continue
                low = s.lower()
                if "hostguard" in low:
                    hostguard = True
                    docker_user_drop = True
                if "whitevpn" in low:
                    whitevpn = True
                    docker_user_drop = True
                if re.search(r"(?:\s|^)-j\s+(?:DROP|REJECT)(?:\s|$)", s):
                    if ("hostguard" not in low and "whitevpn" not in low
                            and re.search(r'--comment\s+(?:"kaskad(?:[:_\s-][^"]*)?"|kaskad(?:[:_-]\S*)?(?=\s|$))', low)):
                        continue
                    docker_user_drop = True
        rc_hg, _, _ = run([cmd, "-S", "HOSTGUARD"], timeout=10)
        if rc_hg == 0:
            hostguard = True
        rc_wv, _, _ = run([cmd, "-S", "WHITEVPN"], timeout=10)
        if rc_wv == 0:
            whitevpn = True
        rc_wvhg, _, _ = run([cmd, "-S", "WHITEVPN_HOSTGUARD"], timeout=10)
        if rc_wvhg == 0:
            whitevpn = True
            hostguard = True
    ipv6_fwd = None
    data = _read(P("/proc/sys/net/ipv6/conf/all/forwarding"), 64)
    if data is not None:
        val = data.decode("ascii", "replace").strip()
        if val == "0":
            ipv6_fwd = False
        elif val == "1":
            ipv6_fwd = True
    return {"whitevpn": whitevpn, "hostguard": hostguard, "docker_user_drop": docker_user_drop,
            "ipv6_forwarding": ipv6_fwd}


def _pending_rollback():
    """Safely scan ``/opt/go-installer/install-key`` (no symlinks, bounded) for an unfinished installation:
    a directory matching R_IID with ``done.json`` saying failed+rolled_back=False, or without a valid ``done.json``
    while ``journal.json`` exists as a regular file (matches goInstaller's cmd_state)."""
    gi_dir = P("/opt/go-installer")
    base = P(INSTALL_KEY_DIR)
    if os.path.islink(gi_dir) or os.path.islink(base) or not os.path.isdir(base):
        return None
    names = []
    try:
        with os.scandir(base) as it:
            for idx, entry in enumerate(it):
                if idx >= 1024:
                    break
                if R_IID.fullmatch(entry.name):
                    names.append(entry.name)
                    if len(names) >= 256:
                        break
    except OSError:
        return None
    for n in sorted(names):
        d = os.path.join(base, n)
        try:
            st = os.lstat(d)
        except OSError:
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        done = _json_file(os.path.join(d, "done.json"), limit=16384)
        if isinstance(done, dict):
            if done.get("status") == "failed" and done.get("rolled_back") is False:
                return n
            if done.get("status") == "ok" or done.get("rolled_back") is True \
                    or (done.get("status") == "refused" and done.get("rolled_back") is not False):
                continue
        try:
            jst = os.lstat(os.path.join(d, "journal.json"))
        except OSError:
            continue
        if stat.S_ISREG(jst.st_mode):
            return n
    return None


def _pending_from_caps(doc):
    """Accept an additive ``pending_rollback`` field from newer goInstaller ``caps`` output (strict R_IID only)."""
    raw = doc.get("pending_rollback") if isinstance(doc, dict) else None
    if isinstance(raw, str) and R_IID.fullmatch(raw):
        return raw
    if isinstance(raw, dict) and isinstance(raw.get("iid"), str) and R_IID.fullmatch(raw["iid"]):
        return raw["iid"]
    if isinstance(raw, list) and raw and isinstance(raw[0], str) and R_IID.fullmatch(raw[0]):
        return raw[0]
    return None


def _partial_products():
    """Detect interrupted product installs (no symlinks) without modifying anything."""
    out = []
    ga = P("/opt/goamnezia")
    if os.path.isdir(ga) and not os.path.islink(ga):
        ki = _json_file(os.path.join(ga, ".key-install.json"), limit=1 << 16)
        cfg = _json_file(os.path.join(ga, "config.json"), limit=1 << 16)
        if (isinstance(ki, dict) and ki.get("state") in ("installing", "partial")) \
                or (isinstance(cfg, dict) and cfg.get("installed") is False):
            out.append("goamnezia")
    return out


def info(agent):
    return {"agent": agent, "time": _now(),
            "node": {"os": _os_release(), "arch": _arch(), "mem_mb": _mem_mb(), "disk_free_mb": _disk_free_mb()},
            "addrs": _addrs(), "listen": _listen(), "reserved": _reserved(), "products": _products(),
            "ufw": _ufw(), "conflicts": _conflicts(),
            "pending_rollback": _pending_rollback(), "partial_products": _partial_products()}


def _probe_caps(prods):
    """The probe only (Н-75): can the products already here give exits — asked of goInstaller (``--install-key caps``,
    it reads its files, nothing stays) before Kaskad changes anything, so the window says «Взять выходы» unavailable
    at the choice, not after it. -> ({"goinstaller": "ok", "products": {id: [caps]}} | {"goinstaller": "old"} |
    {"goinstaller": "none"} | None, pending_iid_or_None)."""
    if not (prods.get("goamnezia") or prods.get("govless")):
        return None, None
    gi = P(GOINSTALL)
    if not os.path.isfile(gi) or os.path.islink(gi):
        return {"goinstaller": "none"}, None
    env = ["/usr/bin/env", "-i"] + ["%s=%s" % (k, ENV[k]) for k in ("PATH", "HOME", "LANG")]
    rc, out, _ = run(env + [gi, "--install-key", "caps", "--json"], stdin=b"", timeout=CAPS_PROBE_TIMEOUT)
    if rc in (124, 127):
        return None, None
    doc = _last_json(out)
    if isinstance(doc, dict) and doc.get("ok") is True and isinstance(doc.get("products"), dict):
        got = {}
        for pid in ("goamnezia", "govless"):
            x = doc["products"].get(pid)
            if isinstance(x, dict) and isinstance(x.get("caps"), list):
                got[pid] = [c for c in x["caps"][:16] if isinstance(c, str) and R_TOKEN.match(c)]
        return {"goinstaller": "ok", "products": got}, _pending_from_caps(doc)
    if rc != 0 and (doc is None or (isinstance(doc, dict) and doc.get("code") == "E_USAGE")):
        return {"goinstaller": "old"}, None           # before 1.3.2: the action unknown (the usage, rc 64)
    return None, None


def _root_setup_left():
    data = _read(P(ROOT_AK), 1 << 20) or b""
    return any(" kaskad-setup:" in line for line in data.decode("utf-8", "replace").splitlines())


def _ours(pubkey):
    """Is ``pubkey`` (``ssh-ed25519 <blob>``) the key of the forced command of the user kaskad?"""
    data = _read(P(AK), 1 << 16) or b""
    for line in data.decode("utf-8", "replace").splitlines():
        parts = line.split()
        for i in range(len(parts) - 1):
            if parts[i] == "ssh-ed25519" and "ssh-ed25519 " + parts[i + 1] == pubkey:
                return True
    return False


# ── the actions ───────────────────────────────────────────────────────────

def act_version(_a, _stdin):
    ok(agent=AGENT_VERSION, contract=list(CONTRACT), root_setup=_root_setup_left())


def act_protection(_a, _stdin):
    """Read-only probes. Never invoke shield check (it can refresh the rules)."""
    gi = P(GOINSTALL)
    try:
        st = os.lstat(gi)
    except OSError:
        ok(goinstall_ok=False, shield_ok=False)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != OWNER_UID or st.st_mode & 0o022:
        ok(goinstall_ok=False, shield_ok=False)
    rc, version, _ = run([gi, "--version"], stdin=b"", timeout=10)
    if rc or not re.fullmatch(r"goInstaller [0-9]{1,4}(?:\.[0-9]{1,4}){2,3}", version.strip()):
        ok(goinstall_ok=False, shield_ok=False)
    settings = (_read(P("/opt/go-installer/shield/settings"), 8192) or b"").splitlines()
    enabled = all([v for v in settings if v.startswith(key)] == [key + b"1"] for key in (b"scan=", b"vk="))
    active = enabled and run([gi, "--shield", "status"], stdin=b"", timeout=30)[0] == 0
    ok(goinstall_ok=True, shield_ok=active)


def act_info(_a, _stdin):
    ok(**info(AGENT_VERSION))


# Shared with the gateway. No path, unit, filter or command comes from the model.
COMMON_UNITS = ("systemd-journald", "ssh")
NODE_UNITS = COMMON_UNITS + ("docker", "nginx")
GATEWAY_UNITS = COMMON_UNITS + ("kaskad-panel", "kaskad-gw-collect", "kaskad-gw-xray", "kaskad-egress")
UNIT_STATES = ("active", "inactive", "failed", "activating", "deactivating", "reloading", "unknown")


def _journal_stats(out, units):
    # Count at most 100 entries. Do not read MESSAGE, identifiers, host names or command lines.
    counts = {}
    for index, line in enumerate(out.splitlines()):
        if index == 100:
            return {"errors_1h": 100, "errors_capped": True, "by_service": counts}
        try:
            row = json.loads(line)
        except ValueError:
            return {}
        if not isinstance(row, dict) or row.get("PRIORITY") not in ("0", "1", "2", "3"):
            return {}
        unit = next((u for u in units if row.get("_SYSTEMD_UNIT") == u + ".service"), "other")
        counts[unit] = counts.get(unit, 0) + 1
    return {"errors_1h": sum(counts.values()), "errors_capped": False, "by_service": counts}


def _memory_disk():
    data = {}
    try:
        fs = os.statvfs(P("/"))
        data["root_total_mib"] = fs.f_blocks * fs.f_frsize // 1048576
        data["root_free_mib"] = fs.f_bavail * fs.f_frsize // 1048576
    except OSError:
        pass
    meminfo = _read(P("/proc/meminfo"), 65536) or b""
    for field, key in (("MemTotal", "ram_total_mib"), ("MemAvailable", "ram_available_mib"),
                       ("SwapTotal", "swap_total_kib"), ("SwapFree", "swap_free_kib")):
        match = re.search(rb"^" + field.encode() + rb":[ \t]+(\d{1,16}) kB[ \t]*$", meminfo, re.M)
        if match:
            data[key] = int(match.group(1)) // (1024 if key.endswith("_mib") else 1)
    return data


def diagnostics(gateway=False, progress=None):
    """Small, bounded snapshot. Missing sources stay unknown, never a false zero."""
    units = GATEWAY_UNITS if gateway else NODE_UNITS
    data = _memory_disk()
    if data.get("swap_total_kib") == 0:
        data["swap_ready"] = _swap_ready() and (gateway or "swap-enable" in _policy())
        data["other_swapfile"] = any(os.path.lexists(P(p)) for p in ("/swapfile", "/swap.img"))
    for file, key, scale in (("uptime", "uptime_s", 1), ("loadavg", "load_1m_milli", 1000)):
        value = re.match(rb"^(\d{1,12}(?:\.\d{1,6})?)\s", _read(P("/proc/" + file), 4096) or b"")
        if value:
            data[key] = round(float(value.group(1)) * scale)
    data["cpus"] = os.cpu_count()
    for name in (("kaskad", "kaskad-mcp") if gateway else ("kaskad-node",)):
        try:
            st = os.lstat(P("/var/log/" + name + ".log"))
            if stat.S_ISREG(st.st_mode):
                data[name + "_log_bytes"] = st.st_size
        except OSError:
            pass
    if progress:
        progress("system", data)
    rc, out, _ = run(["/usr/bin/systemctl", "show", "--property=Id,LoadState,ActiveState"] +
                     [s + ".service" for s in units], stdin=b"", timeout=3)
    if rc == 0:
        services = {}
        for block in out.strip().split("\n\n"):
            fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            unit = fields.get("Id", "")
            if (unit.endswith(".service") and unit[:-8] in units and fields.get("LoadState") == "loaded"
                    and fields.get("ActiveState") in UNIT_STATES):
                services[unit[:-8]] = fields["ActiveState"]
        data["services"] = services
    if progress:
        progress("services", data)
    journal = ["/usr/bin/journalctl", "--no-pager", "-q"]
    rc, out, _ = run(journal + ["--disk-usage"], stdin=b"", timeout=3)
    match = re.search(r"\b(\d{1,12}(?:\.\d{1,3})?)([KMGT]?)B?\s+in the file system", out)
    if rc == 0 and match:
        power = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4}[match.group(2)]
        data["journal_bytes_approx"] = round(float(match.group(1)) * 1024 ** power)
    rc, out, _ = run(journal + ["-p", "err", "--since", "1 hour ago", "-n", "101", "-o", "json",
                                "--output-fields=PRIORITY,_SYSTEMD_UNIT"], stdin=b"", timeout=4)
    if rc == 0:
        data.update(_journal_stats(out, units))
    return data


def rotate_journal():
    """Seal active journal files. No vacuum or explicit deletion of archives."""
    return not ROOT and run(["/usr/bin/journalctl", "--rotate"], stdin=b"", timeout=15)[0] == 0


def act_diagnostics(_a, _stdin):
    ok(snapshot=diagnostics(), agent=AGENT_VERSION)


def act_journal_rotate(_a, _stdin):
    if not rotate_journal():
        fail("E_JOURNAL", "rotation not confirmed")
    ok(rotated=True)


def act_pkg_begin(a, stdin):
    iid = a[0]
    data = stdin(1 << 20)
    try:
        m = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        fail("E_BAD_REQUEST", "manifest is not JSON")
    if not manifest_ok(m, iid):
        fail("E_BAD_REQUEST", "manifest is not by K5.2")
    _mkdirs(P("/var/lib/kaskad-node"), 0o700)
    _mkdirs(P(PKG), 0o700)
    d = _pkg(iid)
    _mkdirs(d, 0o700)
    fd = _lock(iid)
    try:
        cur = _read(d + "/manifest.json", 1 << 20)
        if cur is not None and cur != data:
            if os.path.exists(d + "/.started"):
                fail("E_BUSY", "the installation already started with another manifest")
            for n in os.listdir(d):                     # another package of the same iid: start over
                if n != ".lock":
                    p = os.path.join(d, n)
                    if os.path.isdir(p) and not os.path.islink(p):
                        shutil.rmtree(p)
                    else:
                        os.unlink(p)
            cur = None
        need = sum(c["size"] for c in m["components"]) * 3 // (1 << 20) + 64
        if cur is None:
            free = _disk_free_mb("/var/lib")
            if free < need:
                fail("E_PKG_SIZE", "not enough disk space", need_mb=need, free_mb=free)
            _write(d + "/manifest.json", data)
        ok(files=[{"file": f["file"], "size": f["size"], "have": _size(d + "/" + f["file"])} for f in _files(m)],
           chunk=CHUNK)
    finally:
        os.close(fd)


def act_pkg_put(a, stdin):
    iid, name, off = a
    if not R_FILE.match(name) or not R_OFFSET.match(off):
        fail("E_BAD_REQUEST", "bad word")
    m = _manifest(iid)
    comp = next((c for c in m["components"] if c["file"] == name), None)
    if comp is None:
        fail("E_BAD_REQUEST", "no such file in the manifest")
    data = stdin(CHUNK)
    d = _pkg(iid)
    fd = _lock(iid)
    try:
        if os.path.exists(d + "/.verified") or os.path.exists(d + "/.started"):
            fail("E_PKG_SIZE", "the file is complete", file=name, have=_size(d + "/" + name))
        path = d + "/" + name
        have = _size(path)
        if int(off) != have:
            fail("E_PKG_OFFSET", "the offset is not the size of the file", file=name, have=have)
        if have + len(data) > comp["size"]:
            fail("E_PKG_SIZE", "more than the manifest says", file=name, have=have)
        f = os.open(path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            if not stat.S_ISREG(os.fstat(f).st_mode):
                fail("E_INTERNAL", "not a regular file")
            os.lseek(f, have, os.SEEK_SET)
            _write_all(f, data)
            os.fsync(f)
        finally:
            os.close(f)
        ok(file=name, have=_size(path))
    finally:
        os.close(fd)


def act_pkg_verify(a, _stdin):
    iid = a[0]
    m = _manifest(iid)
    d = _pkg(iid)
    fd = _lock(iid)
    try:
        if os.path.exists(d + "/.verified"):
            ok()
        for c in m["components"]:
            path = d + "/" + c["file"]
            if _size(path) != c["size"]:
                fail("E_PKG_SIZE", "the file is not complete", file=c["file"], have=_size(path))
            if _sha(path) != c["sha256"]:
                os.unlink(path)
                fail("E_PKG_CHECKSUM", "the sum does not match", file=c["file"])
        for c in m["components"]:
            try:
                unpack(d + "/" + c["file"], d + "/" + c["name"])
            except ValueError:
                os.unlink(d + "/" + c["file"])
                fail("E_PKG_CHECKSUM", "the archive is unsafe or broken", file=c["file"])
        _write(d + "/.verified", b"")
        ok()
    finally:
        os.close(fd)


# Layer 2 non-re-entrancy guard: even if an external systemctl restart bypasses
# needrestart overrides and ConditionPathExists, go-installer.sh apply never runs twice.
_EXEC_ONCE_GUARD = (
    "import errno,os,sys\n"
    "g=sys.argv[1]; cmd=sys.argv[2:]\n"
    "try:\n"
    "    fd=os.open(g,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)\n"
    "except OSError as e:\n"
    "    sys.exit(0 if e.errno==errno.EEXIST else 1)\n"
    "os.close(fd)\n"
    "os.execv(cmd[0],cmd)\n"
)


def act_install_start(a, stdin):
    iid = a[0]
    raw = stdin(KEY_MAX + 64)
    obj, key = decode_key(raw)
    if obj is None:
        code, detail = key
        fail(code, "the key is refused", detail=detail)
    if obj.get("iid") != iid:
        fail("E_BAD_REQUEST", "the key is of another installation")
    kk = obj.get("kaskad")
    pub = kk.get("pubkey") if isinstance(kk, dict) else None
    if not isinstance(pub, str) or not PUBKEY.match(pub) or not _ours(pub):
        fail("E_KEY_NOT_OURS", "the key was built by another gateway")
    m = _manifest(iid)
    d = _pkg(iid)
    pk = obj.get("pkg")
    want = pk.get("manifest_sha256") if isinstance(pk, dict) else None
    if not isinstance(want, str) or _sha(d + "/manifest.json") != want:
        fail("E_PKG_CHECKSUM", "the manifest is not the key's", file="manifest.json")
    fd = _lock(iid)
    try:
        st = _state(iid)
        if st in ("running", "done"):
            ok(state=st)
        if st == "dead":
            fail("E_NOT_READY", "the last run ended without a result: roll back first")
        if not os.path.exists(d + "/.verified") or not m:
            fail("E_NOT_READY", "the package is not verified")
        exec_guard = d + "/.exec-started"
        if os.path.lexists(exec_guard):
            fail("E_NOT_READY", "the last run was already executed: roll back first")
        _write(d + "/key", (key + "\n").encode("ascii"))
        _write(d + "/.started", str(_now()).encode("ascii"))     # before the unit: a lost answer still reads «running»
        py = sys.executable or "/usr/bin/python3"
        rc, _out, _err = run(["systemd-run", "--unit=" + unit(iid), "--collect", "--quiet",
                              "-p", "RuntimeMaxSec=%d" % INSTALL_TIMEOUT,
                              "-p", "Restart=no",
                              "-p", "ConditionPathExists=!%s" % exec_guard,
                              py, "-I", "-c", _EXEC_ONCE_GUARD, exec_guard] + _installer_argv(iid, "apply"),
                             timeout=60)
        if rc != 0:
            if rc != 124 and not _active(iid) and not os.path.lexists(exec_guard):
                for n in ("/.started", "/key"):
                    try:
                        os.unlink(d + n)
                    except OSError:
                        pass
            fail("E_INTERNAL", "systemd-run failed")
        ok(state="running")
    finally:
        os.close(fd)


def act_install_status(a, _stdin):
    iid = a[0]
    st = _state(iid)
    prog = _json_file(P(PROGRESS % iid))
    ok(state=st, progress=prog if isinstance(prog, dict) else None)


# Older goAmnezia installers report only step=docker. Their stderr is in the
# systemd journal of this installation. Return only a fixed category, never
# journal lines (the same unit can handle keys and user credentials).
_LOCK_MARKERS = (
    "unable to acquire the dpkg frontend lock",
    "could not get lock /var/lib/",
    "unable to lock directory /var/lib/",
    "unable to lock the administration directory",
)
_SPACE_MARKERS = (
    "no space left on device",
)
_DOCKER_MARKERS = (
    ("podman", ("обнаружен podman", "podman detected instead of docker")),  # i18n: skip — upstream Russian installer stderr match
    ("package", ("не удалось установить docker", "failed to install docker (apt-get")),  # i18n: skip — upstream Russian installer stderr match
    ("service", ("служба docker не запущена", "the docker service is not running")),  # i18n: skip — upstream Russian installer stderr match
    ("network", ("не удалось создать сеть docker", "failed to create the docker network")),  # i18n: skip — upstream Russian installer stderr match
)
_REASON_CAUSES = {
    "lock": "lock",
    "apt_lock": "lock",
    "dpkg_lock": "lock",
    "space": "space",
    "disk_full": "space",
    "no_space": "space",
}


def _docker_failure(iid, res):
    detail = res.get("detail")
    if not (res.get("status") == "failed" and res.get("code") == "E_INSTALL_FAILED"
            and isinstance(detail, dict) and detail.get("product") == "goamnezia" and detail.get("step") == "docker"
            and res.get("iid") == iid and R_IID.fullmatch(iid)):
        return None
    rc, out, _ = run(["/usr/bin/journalctl", "--no-pager", "-q", "-b", "-n", "32", "-o", "cat",
                      "_SYSTEMD_UNIT=" + unit(iid) + ".service",
                      "--grep=(docker|podman|unable to acquire the dpkg frontend lock|could not get lock /var/lib/"
                      "|unable to lock directory /var/lib/|unable to lock the administration directory"
                      "|no space left on device|temporary failure resolving)"],
                     stdin=b"", timeout=4)
    if rc:
        return None
    lines = out[-16384:].lower().splitlines()
    for line in reversed(lines):
        for reason, markers in _DOCKER_MARKERS:
            if not any(marker in line for marker in markers):
                continue
            if reason == "package":
                if any(m in entry for entry in lines for m in _SPACE_MARKERS):
                    return "space"
                if any(m in entry for entry in lines for m in _LOCK_MARKERS):
                    return "lock"
                if any("temporary failure resolving" in entry for entry in lines):
                    return "dns"
            return reason
    return None


def _install_failure(iid, res):
    """Classify non-docker E_INSTALL_FAILED attempts (cert, nginx, site, etc.) into fixed
    categories ('lock' or 'space') using structured detail.reason or bounded journalctl markers.
    Never returns raw journal text."""
    if not (res.get("status") == "failed" and res.get("code") == "E_INSTALL_FAILED"
            and res.get("iid") == iid and R_IID.fullmatch(iid)):
        return None
    detail = res.get("detail") if isinstance(res.get("detail"), dict) else {}
    step = detail.get("step")
    prod = detail.get("product")
    prod_detail = {}
    products = res.get("products") if isinstance(res.get("products"), list) else []
    for p in products:
        if isinstance(p, dict) and p.get("status") == "failed" and (not prod or p.get("id") == prod):
            prod = prod or p.get("id")
            if isinstance(p.get("detail"), dict):
                prod_detail = p["detail"]
                step = step or prod_detail.get("step")
            break
    if prod not in ("goamnezia", "govless") or not isinstance(step, str) or ":" in step or not R_TOKEN.fullmatch(step):
        return None
    if prod == "goamnezia" and step == "docker":
        return None
    for d in (detail, prod_detail):
        raw_reason = d.get("reason")
        if isinstance(raw_reason, str) and raw_reason.strip():
            return _REASON_CAUSES.get(raw_reason.lower())
    rc, out, _ = run(["/usr/bin/journalctl", "--no-pager", "-q", "-b", "-n", "20", "-o", "cat",
                      "_SYSTEMD_UNIT=" + unit(iid) + ".service"],
                     stdin=b"", timeout=4)
    if rc:
        return None
    for line in reversed(out[-16384:].lower().splitlines()):
        if "waiting for cache lock" in line:
            continue
        if any(m in line for m in _LOCK_MARKERS):
            return "lock"
        if any(m in line for m in _SPACE_MARKERS):
            return "space"
    return None


def act_install_result(a, _stdin):
    iid = a[0]
    st = _state(iid)
    if st == "none" and not os.path.isdir(_pkg(iid)):
        fail("E_NO_SUCH", "no such installation")
    if st != "done":
        fail("E_NOT_READY", "no result yet", state=st)
    raw = _read(_pkg(iid) + "/result.json", RESULT_MAX)
    try:
        res = json.loads(raw.decode("utf-8")) if raw is not None else None
    except (ValueError, UnicodeDecodeError):
        res = None
    if not isinstance(res, dict):
        fail("E_INTERNAL", "the result is unreadable")
    reason = _docker_failure(iid, res)
    if reason:
        ok(result=res, docker_failure=reason)
    cause = _install_failure(iid, res)
    if cause:
        ok(result=res, install_failure=cause)
    ok(result=res)


def act_install_ack(a, _stdin):
    iid = a[0]
    d = _pkg(iid)
    if os.path.islink(d):
        fail("E_INTERNAL", "link in place of the package")
    if not os.path.isdir(d):
        ok()
    if _active(iid):
        fail("E_BUSY", "the installation is running")
    shutil.rmtree(d)
    ok()


def _own_images(res):
    """Н-122: the Docker images this installation left on the node, by the installer's own word — the lines
    ``image:<name>`` of ``W_LEFT`` in the result of its rollback (a product names there only what its installation
    brought: its lists before and after). Nothing is guessed: a name not by R_IMAGE is not touched. -> [name]."""
    ws = list(res["warnings"]) if isinstance(res.get("warnings"), list) else []
    for p in res["products"] if isinstance(res.get("products"), list) else []:
        if isinstance(p, dict) and isinstance(p.get("warnings"), list):
            ws += p["warnings"]
    out = []
    for w in ws:
        d = w.get("detail") if isinstance(w, dict) and w.get("code") == "W_LEFT" else None
        left = d.get("left") if isinstance(d, dict) else None
        for x in left if isinstance(left, list) else []:
            kind, _, name = x.partition(":") if isinstance(x, str) else ("", "", "")
            if kind in ("image", "img") and len(name) <= 128 and R_IMAGE.match(name) and name not in out \
                    and len(out) < IMAGES_MAX:
                out.append(name)
    return out


def _image_ref(name):
    """A name as ``docker image ls`` prints it (REV-RC-33721 N5): Docker Hub's prefix off — «docker.io/library/x» and
    «library/x» read «x», «docker.io/y/x» reads «y/x»; any other name as it is."""
    for hub in ("docker.io/", "index.docker.io/"):
        if name.startswith(hub):
            name = name[len(hub):]
            break
    return name[len("library/"):] if name.startswith("library/") and name.count("/") == 1 else name


def _images_off(names):
    """Н-122, «Удалить всё с ноды»: the images of ``names`` off the node — ``docker image rm <name>:<tag>``, NEVER
    with force: Docker itself refuses an image a container uses (running or stopped) and keeps the layers another
    image shares; nothing but these names is asked of it. -> {"gone": [name — not on the node now], "left": {name:
    "in_use" (a container uses it) | "failed" (no docker, no tag to name it by, its refusal, the time is out)}}."""
    gone, left = [], {}
    end = time.time() + IMAGES_TIMEOUT
    for name in names:
        rc, out = 124, ""
        if time.time() < end:
            rc, out, _err = run(["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}", name],
                                timeout=max(1, min(20, end - time.time())))
        if rc != 0:
            left[name] = "failed"
            continue
        shown = out.split()
        tags = set(x.rpartition(":")[2] for x in shown if _image_ref(x.rpartition(":")[0]) == _image_ref(name))
        why = "failed" if any(not R_IMAGE_TAG.match(t) for t in tags) else None     # «<none>»: no name to remove by
        if shown and not tags:
            why = "failed"                          # Docker named it otherwise: not proven gone (REV-RC-33721 N5)
        for tag in sorted(t for t in tags if R_IMAGE_TAG.match(t)):
            if time.time() >= end:
                why = why or "failed"
                break
            rc, _out, err = run(["docker", "image", "rm", "%s:%s" % (name, tag)],
                                timeout=max(1, min(30, end - time.time())))
            if rc != 0:                              # Docker's refusal: «… container <id> is using its referenced image»
                why = "in_use" if R_IMAGE_USED.search(err) else (why or "failed")
        if why:
            left[name] = why
        else:
            gone.append(name)
    return {"gone": gone, "left": left}


def act_install_rollback(a, stdin):
    iid = a[0]
    ask = stdin(64).strip()                         # Н-122: nothing (as before) or the word of «Удалить всё с ноды»
    if ask not in (b"", IMAGES_ASK):
        fail("E_BAD_REQUEST", "bad request")
    if _active(iid):
        fail("E_BUSY", "the installation is running")
    argv = _installer_argv(iid, "rollback")
    if argv is None:
        ok(result=None)                 # no goInstaller on the node: nothing was installed
    rc, out, _err = run(argv, timeout=ROLLBACK_TIMEOUT)
    res = _last_json(out)
    if res is None:
        fail("E_INTERNAL", "no answer of the installer", rc=rc)
    if ask and isinstance(res, dict) and res.get("status") == "ok":     # a full rollback only: the products are gone
        ok(result=res, images=_images_off(_own_images(res)))
    ok(result=res)


def _unenroll_later():
    """What goes a moment after ``unenroll``: the user (with his processes) and this program, the journal."""
    return "pkill -KILL -u kaskad; sleep 1; userdel -r kaskad; rm -f %s %s" % (P(SELF), P(LOG))


def _unlink_ak():
    """authorized_keys of kaskad goes — never through a link: the home and its .ssh are his (REV-NODE-RETAKE N2), so
    .ssh is opened without following a link and the file goes by its name in it. No .ssh or a link — nothing to do
    (userdel -r takes the home a moment later)."""
    try:
        fd = os.open(P(os.path.dirname(AK)), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        os.unlink(os.path.basename(AK), dir_fd=fd)
    except OSError as e:
        if e.errno != errno.ENOENT:
            fail("E_INTERNAL", "cannot remove a file")
    finally:
        os.close(fd)


def _remove_needrestart_conf():
    """Remove our needrestart drop-in ONLY if dirs/file are non-symlinks and first line matches NEEDRESTART_MARK."""
    o_dir = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    o_reg = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd_nr = os.open(P(NEEDRESTART_DIR), o_dir)
    except OSError:
        return
    try:
        try:
            fd_cd = os.open("conf.d", o_dir, dir_fd=fd_nr)
        except OSError:
            return
        try:
            name = os.path.basename(NEEDRESTART_CONF)
            try:
                fd_f = os.open(name, o_reg, dir_fd=fd_cd)
            except OSError:
                return
            try:
                if not stat.S_ISREG(os.fstat(fd_f).st_mode):
                    return
                head = os.read(fd_f, 4096)
            finally:
                os.close(fd_f)
            first = head.split(b"\n", 1)[0] if b"\n" in head else None
            if first != NEEDRESTART_MARK.encode("ascii"):
                return
            try:
                os.unlink(name, dir_fd=fd_cd)
            except OSError as e:
                if e.errno != errno.ENOENT:
                    fail("E_INTERNAL", "cannot remove a file")
        finally:
            os.close(fd_cd)
    finally:
        os.close(fd_nr)


def act_unenroll(_a, stdin):
    data = stdin(256)
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        doc = None
    if doc != {"confirm": "unenroll"}:
        fail("E_BAD_REQUEST", "no confirmation")
    base = P(PKG)
    for n in (os.listdir(base) if os.path.isdir(base) else []):
        if R_IID.match(n) and _active(n):
            fail("E_BUSY", "an installation is running")
    _docker_user_clear_all()
    _remove_docker_lock_persistence()
    clear_compat()
    _remove_needrestart_conf()
    _unlink_ak()
    for path in (P("/etc/sudoers.d/kaskad-node"), P(POLICY), P(NODE)):
        try:
            os.unlink(path)
        except OSError as e:
            if e.errno != errno.ENOENT:
                fail("E_INTERNAL", "cannot remove a file")
    shutil.rmtree(P("/var/lib/kaskad-node"), ignore_errors=True)
    shutil.rmtree(P(PREV), ignore_errors=True)       # NODE-RETAKE: a copy a take-over left (a commit not answered)
    try:
        os.rmdir(P("/etc/kaskad-node"))
    except OSError:
        pass
    _drop_root_setup()
    # the user and this very program go a moment later, outside the session of kaskad (userdel refuses a user with
    # processes; the call itself runs from his ssh session)
    run(["systemd-run", "--unit=kaskad-node-unenroll", "--collect", "--quiet", "--on-active=3",
         "/bin/sh", "-c", _unenroll_later()], timeout=30)
    ok()


def _drop_root_setup():
    """The lines ``… kaskad-setup:<iid>`` out of root's authorized_keys (the others untouched). A line goes with its
    own newline only: pasted last without one, it leaves the newline of the line before it — the file is as it was
    before the line was added, and a later ``echo key >>`` does not glue two keys into one (Н-118)."""
    path = P(ROOT_AK)
    data = _read(path, 1 << 20)
    if data is None:
        return
    parts = data.decode("utf-8", "surrogateescape").split("\n")
    lines = [x + "\n" for x in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    keep = [x for x in lines if not re.search(r" kaskad-setup:[0-9a-f]{16}\s*\Z", x)]
    if keep != lines:
        st = os.lstat(path)
        _write(path, "".join(keep).encode("utf-8", "surrogateescape"), stat.S_IMODE(st.st_mode))


# ── the exits of a product already on the node (1.1.0; SPEC-exit-node-web-manual U1) ──
# ``caps`` — what goInstaller and the products here can (``goinstall --install-key caps --json``); ``user-add`` /
# ``user-del <product>`` — one more exit of the product, or one less: the task (JSON, stdin ≤ 4 KiB) goes to
# ``goinstall --install-key user-add|user-del --product <id> --json`` on its stdin, its answer (≤ 64 KiB, one line) comes
# back as ``result`` with its ``rc``. The task and the answer (the key of an exit — a secret) are never written here:
# the journal gets the action, the product and the codes.

def _goinstall(words, stdin=b""):
    """``goinstall --install-key <words> --json`` with the cleared environment -> (rc, the answer: a dict). No
    goInstaller — E_PRODUCT_MISSING; its time out — E_TIMEOUT; no answer of the form — E_INTERNAL."""
    if not os.path.isfile(P(GOINSTALL)) or os.path.islink(P(GOINSTALL)):
        fail("E_PRODUCT_MISSING", "no goInstaller on the node", detail={"product": "goinstaller"})
    env = ["/usr/bin/env", "-i"] + ["%s=%s" % (k, ENV[k]) for k in ("PATH", "HOME", "LANG")]
    p = None
    try:
        p = subprocess.Popen(
            env + [P(GOINSTALL), "--install-key"] + list(words) + ["--json"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        out, _ = p.communicate(input=stdin, timeout=USER_TIMEOUT)
    except subprocess.TimeoutExpired:
        _kill_pgrp(p)
        fail("E_TIMEOUT", "goInstaller did not answer in time", detail={"product": "goinstaller"})
    except OSError:
        _kill_pgrp(p)
        fail("E_PRODUCT_MISSING", "goInstaller does not run", detail={"product": "goinstaller"})
    except BaseException:
        _kill_pgrp(p)
        raise
    out = out or b""
    if len(out) > USER_ANSWER_MAX + 2:
        fail("E_INTERNAL", "the answer is too big")
    res = _last_json(out.decode("utf-8", "replace"))
    if res is None:
        fail("E_INTERNAL", "no answer of goInstaller", rc=p.returncode)
    return p.returncode, res


def act_caps(_a, _stdin):
    rc, res = _goinstall(["caps"])
    ok(result=res, rc=rc)


def act_user(a, stdin):
    data = stdin(USER_STDIN_MAX)
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        doc = None
    if not isinstance(doc, dict):
        fail("E_BAD_REQUEST", "the task is not a JSON object")
    rc, res = _goinstall([a.verb, "--product", a[0]], data)
    ok(result=res, rc=rc)


# ── [q41] Opt-in DOCKER-USER UDP port protection via dedicated subchain KASKAD-Q41 ──

def _valid_src(x, fam):
    if not isinstance(x, str) or not x or len(x) > 49 or x.startswith("-") or any(c.isspace() for c in x):
        return None
    try:
        net = ipaddress.ip_network(x, strict=False)
    except ValueError:
        return None
    if net.version != fam:
        return None
    if fam == 4:
        if not (24 <= net.prefixlen <= 32) or any(net.overlaps(d) for d in _V4_DENY):
            return None
        return str(net.network_address) if net.prefixlen == 32 else str(net)
    if not (48 <= net.prefixlen <= 128) or not net.subnet_of(_V6_GLOBAL):
        return None
    return str(net.network_address) if net.prefixlen == 128 else str(net)


_Q41_DU_JUMP = ["-m", "comment", "--comment", DOCKER_LOCK_COMMENT, "-j", DOCKER_LOCK_CHAIN]
_Q41_IN6_JUMP = ["!", "-i", "lo", "-m", "comment", "--comment", DOCKER_LOCK_COMMENT, "-j", DOCKER_LOCK_CHAIN]


def _is_q41_jump(toks):
    """True when ``toks`` (rule tokens after ``-A <chain>``) is our ``-j KASKAD-Q41`` jump."""
    return any(toks[i] in ("-j", "--jump") and i + 1 < len(toks) and toks[i + 1] == DOCKER_LOCK_CHAIN
               for i in range(len(toks)))


def _chain_q41_rules(cmd, chain):
    """Inspect ``chain`` via ``<cmd> -S <chain>``. -> (chain_exists, [rule_tokens_of_kaskad_q41])."""
    rc, out, _ = run([cmd, "-S", chain], timeout=15)
    if rc != 0:
        return False, []
    found = []
    prefix = "-A %s " % chain
    for line in out.splitlines()[:512]:
        s = line.strip()
        if not s.startswith(prefix):
            continue
        try:
            toks = shlex.split(s)
        except ValueError:
            continue
        if toks[:2] != ["-A", chain]:
            continue
        has_comment = any(toks[i] == "--comment" and i + 1 < len(toks) and toks[i + 1] == DOCKER_LOCK_COMMENT
                          for i in range(2, len(toks)))
        if has_comment or _is_q41_jump(toks[2:]):
            found.append(toks[2:])
    return True, found


def _docker_user_rules(cmd):
    """Inspect ``DOCKER-USER`` via ``<cmd> -S DOCKER-USER``. -> (chain_exists, [rule_tokens_of_kaskad_q41])."""
    return _chain_q41_rules(cmd, "DOCKER-USER")


def _docker_user_subchain_lines(cmd):
    """Snapshot existing ``KASKAD-Q41`` rules -> (chain_exists, [raw '-A KASKAD-Q41 ...' lines])."""
    rc, out, _ = run([cmd, "-S", DOCKER_LOCK_CHAIN], timeout=15)
    if rc != 0:
        return False, []
    prefix = "-A %s " % DOCKER_LOCK_CHAIN
    lines = [ln.strip() for ln in out.splitlines()[:512] if ln.strip().startswith(prefix)]
    return True, lines


DOCKER_BRIDGE_PREFIXES = ("docker+", "br-+", "amn+", "podman+", "cni+")
_R_BRIDGE_NAME = re.compile(r"\A[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}\Z")


def _docker_bridge_ifaces():
    """Ordered bridge interfaces to exempt from ``KASKAD-Q41`` egress drops:
    standard wildcard prefixes (including goAmnezia's ``amn+``) plus any local Linux bridge in ``/sys/class/net``."""
    out = list(DOCKER_BRIDGE_PREFIXES)
    w_heads = tuple(p[:-1] for p in DOCKER_BRIDGE_PREFIXES if p.endswith("+"))
    net_dir = P("/sys/class/net")
    try:
        names = sorted(os.listdir(net_dir))[:128]
    except OSError:
        names = []
    for name in names:
        if not _R_BRIDGE_NAME.match(name) or any(name.startswith(h) for h in w_heads):
            continue
        if os.path.isdir(os.path.join(net_dir, name, "bridge")):
            out.append(name)
            if len(out) >= len(DOCKER_BRIDGE_PREFIXES) + 32:
                break
    return out


def _docker_user_want(ports, allow, fam=4):
    """Build ordered ``KASKAD-Q41`` subchain rules (B1/Z7):
    1. Container egress (-i docker+ / -i br-+ / -i amn+ / -i podman+ / -i cni+ / local bridges) always RETURN
       so outbound QUIC/DNS/NTP is never dropped.
    2. NO unconditional ESTABLISHED,RELATED RETURN ahead of allowlist (unauthorized active UDP sessions cut off).
    3. IPv4 matches DNATed external ingress by original dst port (handles -p host:container/udp remapping).
    4. IPv6 matches external ingress by original direction & original dst port (routed & DNATed + remapped, safe for replies).
    5. Ends with -j RETURN back to DOCKER-USER."""
    rules = [["-i", br, "-j", "RETURN"] for br in _docker_bridge_ifaces()]
    for port in sorted(ports):
        p = str(port)
        if fam == 4:
            match = ["-p", "udp", "-m", "conntrack", "--ctstate", "DNAT", "--ctdir", "ORIGINAL", "--ctorigdstport", p]
        else:
            match = ["-p", "udp", "-m", "conntrack", "--ctdir", "ORIGINAL", "--ctorigdstport", p]
        for src in allow:
            rules.append(match + ["-s", src, "-m", "comment", "--comment", DOCKER_LOCK_COMMENT, "-j", "RETURN"])
        rules.append(match + ["-m", "comment", "--comment", DOCKER_LOCK_COMMENT, "-j", "DROP"])
    rules.append(["-j", "RETURN"])
    return rules


def _docker_user_render_restore(want_rules=None, raw_lines=None):
    """Render an atomic ``iptables-restore --noflush`` batch for ``KASKAD-Q41``."""
    lines = ["*filter", ":%s - [0:0]" % DOCKER_LOCK_CHAIN, "-F %s" % DOCKER_LOCK_CHAIN]
    if raw_lines is not None:
        lines.extend(raw_lines)
    else:
        for r in want_rules or ():
            lines.append("-A %s %s" % (DOCKER_LOCK_CHAIN, " ".join(r)))
    lines.append("COMMIT")
    return ("\n".join(lines) + "\n").encode("ascii")


def _chain_q41_delete(cmd, chain, rules):
    """Delete rule token lists from ``chain``. -> (all_ok, removed_count)."""
    all_ok, removed = True, 0
    for r in rules:
        rc, _, _ = run([cmd, "-D", chain] + list(r), timeout=15)
        if rc == 0:
            removed += 1
        else:
            all_ok = False
    return all_ok, removed


def _docker_user_delete(cmd, rules):
    """Delete rule token lists from ``DOCKER-USER``. -> (all_ok, removed_count)."""
    return _chain_q41_delete(cmd, "DOCKER-USER", rules)


def _docker_user_drop_subchain(cmd):
    """Flush and delete ``KASKAD-Q41`` if present. -> bool (ok)."""
    rc_f, _, _ = run([cmd, "-F", DOCKER_LOCK_CHAIN], timeout=15)
    rc_x, _, _ = run([cmd, "-X", DOCKER_LOCK_CHAIN], timeout=15)
    return rc_f == 0 and rc_x == 0


def _docker_user_rollback_family(cmd, restore_cmd, snap):
    """Roll back one family (`iptables` or `ip6tables`) to its pre-call snapshot, checking all return codes."""
    rb_ok = True
    if snap["had_chain"]:
        rc, _, _ = run([restore_cmd, "--noflush"], stdin=_docker_user_render_restore(raw_lines=snap["old_lines"]),
                       timeout=15)
        if rc != 0:
            rb_ok = False
        if snap["inserted_jump"] and not snap["had_jump"]:
            ok_d, _ = _docker_user_delete(cmd, [_Q41_DU_JUMP])
            if not ok_d:
                rb_ok = False
        elif snap.get("removed_jump") and snap["had_jump"]:
            rc_j, _, _ = run([cmd, "-I", "DOCKER-USER", "1"] + _Q41_DU_JUMP, timeout=15)
            if rc_j != 0:
                rb_ok = False
        if snap.get("inserted_in_jump") and not snap.get("had_in_jump"):
            ok_di, _ = _chain_q41_delete(cmd, "INPUT", [_Q41_IN6_JUMP])
            if not ok_di:
                rb_ok = False
        elif snap.get("removed_in_jump") and snap.get("had_in_jump"):
            rc_ji, _, _ = run([cmd, "-I", "INPUT", "1"] + _Q41_IN6_JUMP, timeout=15)
            if rc_ji != 0:
                rb_ok = False
    else:
        if snap["inserted_jump"]:
            ok_d, _ = _docker_user_delete(cmd, [_Q41_DU_JUMP])
            if not ok_d:
                rb_ok = False
        if snap.get("inserted_in_jump"):
            ok_di, _ = _chain_q41_delete(cmd, "INPUT", [_Q41_IN6_JUMP])
            if not ok_di:
                rb_ok = False
        if snap.get("created_chain") and not _docker_user_drop_subchain(cmd):
            rb_ok = False
    return rb_ok


def _docker_user_apply_family(cmd, restore_cmd, want_rules, old_du_rules):
    """Atomically apply ``want_rules`` to ``KASKAD-Q41`` and keep/insert the single ``DOCKER-USER`` jump
    (plus ``ip6tables INPUT ! -i lo`` jump so host-proxied IPv6 UDP is also locked).
    -> (ok, applied_count, removed_count, snap)."""
    had_chain, old_lines = _docker_user_subchain_lines(cmd)
    jumps = [r for r in old_du_rules if _is_q41_jump(r)]
    legacy = [r for r in old_du_rules if not _is_q41_jump(r)]
    in_exists, old_in = _chain_q41_rules(cmd, "INPUT") if cmd == "ip6tables" else (False, [])
    in_jumps = [r for r in old_in if _is_q41_jump(r)]
    in_legacy = [r for r in old_in if not _is_q41_jump(r)]
    snap = {"had_chain": had_chain, "created_chain": False, "old_lines": old_lines, "had_jump": bool(jumps),
            "inserted_jump": False, "removed_jump": False,
            "had_in_jump": bool(in_jumps), "inserted_in_jump": False, "removed_in_jump": False}

    if not want_rules:
        ok_d, removed = _docker_user_delete(cmd, old_du_rules)
        snap["removed_jump"] = bool(jumps)
        ok_di = True
        if in_exists and old_in:
            ok_di, rem_in = _chain_q41_delete(cmd, "INPUT", old_in)
            removed += rem_in
            snap["removed_in_jump"] = bool(in_jumps)
        ok_x = _docker_user_drop_subchain(cmd) if had_chain else True
        return (ok_d and ok_di and ok_x), 0, removed, snap

    # 1. Atomically populate/replace KASKAD-Q41 in one kernel transaction (zero gap while jump stays live!)
    rc, _, _ = run([restore_cmd, "--noflush"], stdin=_docker_user_render_restore(want_rules=want_rules), timeout=15)
    if rc != 0:
        return False, 0, 0, snap
    snap["created_chain"] = not had_chain

    # 2. Insert the single DOCKER-USER jump at pos 1 only if absent (never drop it across IP updates)
    if not jumps:
        rc_j, _, _ = run([cmd, "-I", "DOCKER-USER", "1"] + _Q41_DU_JUMP, timeout=15)
        if rc_j != 0:
            _docker_user_rollback_family(cmd, restore_cmd, snap)
            return False, 0, 0, snap
        snap["inserted_jump"] = True

    # 2b. On ip6tables, also jump from INPUT (! -i lo) so host userland docker-proxy IPv6 UDP is locked
    if in_exists and not in_jumps:
        rc_ji, _, _ = run([cmd, "-I", "INPUT", "1"] + _Q41_IN6_JUMP, timeout=15)
        if rc_ji != 0:
            _docker_user_rollback_family(cmd, restore_cmd, snap)
            return False, 0, 0, snap
        snap["inserted_in_jump"] = True

    # 3. Clean up any legacy direct kaskad-q41 rules or duplicate jumps AFTER the subchain jumps are active
    extra = list(legacy) + list(jumps[1:])
    removed = 0
    if extra:
        _, removed = _docker_user_delete(cmd, extra)
    if in_exists:
        extra_in = list(in_legacy) + list(in_jumps[1:])
        if extra_in:
            _, rem_in = _chain_q41_delete(cmd, "INPUT", extra_in)
            removed += rem_in
    return True, len(want_rules), removed, snap


def _docker_user_clear_all():
    """Remove ``DOCKER-USER`` and ``INPUT`` jump/legacy rules and delete ``KASKAD-Q41`` on both IPv4 and IPv6."""
    removed = 0
    for cmd in ("iptables", "ip6tables"):
        for chain in ("DOCKER-USER", "INPUT"):
            exists, old = _chain_q41_rules(cmd, chain)
            if exists and old:
                _, r = _chain_q41_delete(cmd, chain, old)
                removed += r
        had_chain, _ = _docker_user_subchain_lines(cmd)
        if had_chain:
            _docker_user_drop_subchain(cmd)
    return removed


def _atomic_write_root(path, data, mode):
    parent = os.path.dirname(path)
    if parent:
        if os.path.islink(parent):
            raise OSError("refusing symlinked parent directory")
        os.makedirs(parent, 0o755, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        os.fchmod(fd, mode)
        _write_all(fd, data)
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.close(fd)
    os.replace(tmp, path)


def _install_docker_lock_persistence(cfg):
    """Persist ``docker-user.json`` (0600) and install/enable ``kaskad-node-docker-lock.service``."""
    payload = (json.dumps(cfg, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    _atomic_write_root(P(DOCKER_LOCK_CONF), payload, 0o600)
    _atomic_write_root(P(DOCKER_LOCK_UNIT), DOCKER_LOCK_UNIT_TEXT.encode("ascii"), 0o644)
    has_systemd = os.path.isdir(P("/run/systemd/system"))
    rc_r, _, _ = run(["systemctl", "daemon-reload"], timeout=15)
    rc_e, _, _ = run(["systemctl", "enable", DOCKER_LOCK_SERVICE], timeout=15)
    if has_systemd and (rc_r != 0 or rc_e != 0):
        raise OSError("systemctl enable failed")


def _remove_docker_lock_persistence():
    """Remove ``docker-user.json`` and disable/remove ``kaskad-node-docker-lock.service``."""
    unit_path = P(DOCKER_LOCK_UNIT)
    had_unit = os.path.lexists(unit_path)
    if had_unit:
        # RemainAfterExit=yes keeps the unit "active (exited)": without --now it would linger in systemd as
        # "not-found active" after the file is gone, until reboot.
        run(["systemctl", "disable", "--now", DOCKER_LOCK_SERVICE], timeout=15)
        try:
            os.unlink(unit_path)
        except OSError:
            pass
        run(["systemctl", "daemon-reload"], timeout=15)
        run(["systemctl", "reset-failed", DOCKER_LOCK_SERVICE], timeout=15)
    try:
        os.unlink(P(DOCKER_LOCK_CONF))
    except OSError:
        pass


def _parse_docker_lock_doc(doc):
    if not isinstance(doc, dict):
        fail("E_BAD_REQUEST", "request is not a JSON object")
    if set(doc) - {"contract", "enabled", "ports", "allow_v4", "allow_v6", "lock_v6_empty"}:
        fail("E_BAD_REQUEST", "unknown field")
    if not (_is_int(doc.get("contract")) and doc["contract"] == 1):
        fail("E_BAD_REQUEST", "bad contract")
    enabled = doc.get("enabled")
    if not isinstance(enabled, bool):
        fail("E_BAD_REQUEST", "enabled must be a boolean")
    lock_v6_empty = doc.get("lock_v6_empty", False)
    if not isinstance(lock_v6_empty, bool):
        fail("E_BAD_REQUEST", "lock_v6_empty must be a boolean")
    if not enabled:
        return {"contract": 1, "enabled": False, "ports": [], "allow_v4": [], "allow_v6": [], "lock_v6_empty": False}
    raw_ports = doc.get("ports")
    if not isinstance(raw_ports, list) or not (1 <= len(raw_ports) <= DOCKER_LOCK_MAX):
        fail("E_BAD_REQUEST", "ports must be a non-empty list")
    ports = []
    for p in raw_ports:
        if not (_is_int(p) and 1 <= p <= 65535):
            fail("E_BAD_REQUEST", "bad port")
        if p not in ports:
            ports.append(p)
    allow_v4, allow_v6 = [], []
    for fam, key, target in ((4, "allow_v4", allow_v4), (6, "allow_v6", allow_v6)):
        raw = doc.get(key)
        if raw is None:
            raw = []
        if not isinstance(raw, list) or len(raw) > DOCKER_LOCK_MAX:
            fail("E_BAD_REQUEST", "bad " + key)
        for item in raw:
            norm = _valid_src(item, fam)
            if norm is None:
                fail("E_BAD_REQUEST", "bad " + key + " item")
            if norm not in target:
                target.append(norm)
    if not allow_v4 and not allow_v6:
        fail("E_BAD_REQUEST", "at least one allowed gateway IP is required")
    return {"contract": 1, "enabled": True, "ports": sorted(ports), "allow_v4": allow_v4,
            "allow_v6": allow_v6, "lock_v6_empty": lock_v6_empty}


def _resync_compat_if_present(cfg=None):
    """Best-effort re-sync of ``kaskad-compat`` & UFW rules after ``docker-user-lock`` toggles/updates.
    When ``cfg`` is enabled, also sync updated gateway ``allow_v4``/``allow_v6`` into ``COMPAT_CONF``
    (``ru_v4``/``ru_v6``) and prune stale ``whitevpn_allow`` ipset entries before re-applying compat rules."""
    conf_path = P(COMPAT_CONF)
    try:
        st_dir = os.lstat(P("/etc/kaskad-node"))
        st = os.lstat(conf_path)
    except OSError:
        return
    if stat.S_ISLNK(st_dir.st_mode) or st_dir.st_uid != OWNER_UID or (st_dir.st_mode & 0o022):
        return
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_uid != OWNER_UID or (st.st_mode & 0o077):
        return
    try:
        raw_doc = _json_file(conf_path)
        if not isinstance(raw_doc, dict):
            return
        compat_kw = _parse_heal_compat_doc(raw_doc)
        if isinstance(cfg, dict) and cfg.get("enabled") is True:
            old_v4, old_v6 = _norm_compat_addrs(compat_kw.get("ru_addrs"))
            new_v4, new_v6 = _norm_compat_addrs({"v4": cfg.get("allow_v4") or [], "v6": cfg.get("allow_v6") or []})
            if new_v4 != old_v4 or new_v6 != old_v6:
                if old_v4 and not new_v4:
                    _clear_whitevpn_allow_ipset(old_v4)
                    rc_list, _, _ = run(["ipset", "list", "whitevpn_allow"], timeout=10)
                    if rc_list == 0:
                        rules_p = P(WHITEVPN_IPSET_RULES)
                        if not os.path.islink(rules_p):
                            rc_sv, sv_out, _ = run(["ipset", "save"], timeout=15)
                            if rc_sv == 0 and sv_out:
                                try:
                                    _atomic_write_root(rules_p, sv_out.encode("utf-8"), 0o600)
                                except OSError:
                                    pass
                else:
                    for ip4 in old_v4:
                        if ip4 not in new_v4:
                            run(["ipset", "del", "whitevpn_allow", ip4, "-exist"], timeout=10)
                compat_kw["ru_addrs"] = {"v4": new_v4, "v6": new_v6}
                upd_doc = dict(raw_doc)
                upd_doc.pop("ru_addrs", None)
                upd_doc["ru_v4"] = new_v4
                upd_doc["ru_v6"] = new_v6
                _atomic_write_root(
                    conf_path,
                    (json.dumps(upd_doc, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"),
                    0o600,
                )
        heal_compat(**compat_kw, persist=False)
    except (Done, Exception):
        pass


def _apply_docker_lock(cfg, persist=True):
    has_v4, old_v4 = _docker_user_rules("iptables")
    has_v6, old_v6 = _docker_user_rules("ip6tables")
    if not cfg["enabled"]:
        rem = _docker_user_clear_all()
        if persist:
            _remove_docker_lock_persistence()
            _resync_compat_if_present()
        return {"enabled": False, "applied_v4": 0, "applied_v6": 0, "removed": rem}
    if not has_v4 and not has_v6:
        fail("E_NO_DOCKER_USER", "DOCKER-USER chain not found")
    want_v4 = _docker_user_want(cfg["ports"], cfg["allow_v4"], fam=4) if (has_v4 and cfg["allow_v4"]) else []
    want_v6 = _docker_user_want(cfg["ports"], cfg["allow_v6"], fam=6) if (
        has_v6 and (cfg["allow_v6"] or cfg["lock_v6_empty"])) else []
    if not want_v4 and not want_v6:
        fail("E_NO_DOCKER_USER", "DOCKER-USER chain not available for requested address families")
    applied_v4, removed_v4, snap_v4 = 0, 0, None
    if has_v4:
        ok4, applied_v4, removed_v4, snap_v4 = _docker_user_apply_family("iptables", "iptables-restore", want_v4, old_v4)
        if not ok4:
            fail("E_IPTABLES_FAILED", "iptables DOCKER-USER update failed")
    applied_v6, removed_v6, snap_v6 = 0, 0, None
    if has_v6:
        ok6, applied_v6, removed_v6, snap_v6 = _docker_user_apply_family("ip6tables", "ip6tables-restore", want_v6, old_v6)
        if not ok6:
            rb_ok = _docker_user_rollback_family("iptables", "iptables-restore", snap_v4) if (has_v4 and snap_v4) else True
            fail("E_IPTABLES_FAILED", "ip6tables DOCKER-USER update failed", detail={"rollback_ok": rb_ok})
    if persist:
        try:
            _install_docker_lock_persistence(cfg)
        except OSError:
            rb4 = _docker_user_rollback_family("iptables", "iptables-restore", snap_v4) if (has_v4 and snap_v4) else True
            rb6 = _docker_user_rollback_family("ip6tables", "ip6tables-restore", snap_v6) if (has_v6 and snap_v6) else True
            _remove_docker_lock_persistence()
            fail("E_INTERNAL", "failed to persist docker-user lock config", detail={"rollback_ok": rb4 and rb6})
        _resync_compat_if_present(cfg)
    return {"enabled": True, "applied_v4": applied_v4, "applied_v6": applied_v6, "removed": removed_v4 + removed_v6}


def act_docker_user_lock(_a, stdin):
    """Install or remove ``KASKAD-Q41`` UDP port protection jumped from ``DOCKER-USER`` (with reboot persistence)."""
    data = stdin(DOCKER_LOCK_STDIN_MAX)
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        doc = None
    cfg = _parse_docker_lock_doc(doc)
    res = _apply_docker_lock(cfg, persist=True)
    ok(**res)


def act_docker_user_restore(_a, _stdin):
    """Boot-time restore action (``kaskad-node-docker-lock.service``): re-applies ``/etc/kaskad-node/docker-user.json``."""
    conf_path = P(DOCKER_LOCK_CONF)
    try:
        st_dir = os.lstat(P("/etc/kaskad-node"))
        st = os.lstat(conf_path)
    except OSError as e:
        if e.errno == errno.ENOENT:
            ok(restored=False, enabled=False)
        fail("E_INTERNAL", "cannot stat docker-user.json")
    if stat.S_ISLNK(st_dir.st_mode) or st_dir.st_uid != OWNER_UID or (st_dir.st_mode & 0o022):
        fail("E_POLICY", "config directory permissions invalid")
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_uid != OWNER_UID or (st.st_mode & 0o077):
        fail("E_POLICY", "docker-user.json permissions invalid")
    raw = _read(conf_path, DOCKER_LOCK_STDIN_MAX)
    try:
        doc = json.loads(raw.decode("utf-8")) if raw is not None else None
    except (ValueError, UnicodeDecodeError):
        doc = None
    cfg = _parse_docker_lock_doc(doc)
    if not cfg["enabled"]:
        ok(restored=False, enabled=False)
    res = _apply_docker_lock(cfg, persist=False)
    ok(restored=True, **res)


# ── [q47 / q41(B)] Automatic WhiteVPN v0.8/v0.9, HostGuard, IPv6-forwarding & UFW compatibility healer ──

COMPAT_SCRIPT_TEXT = (
    "#!/bin/sh\n"
    "set -eu\n"
    "if [ -x /usr/local/sbin/kaskad-node ]; then\n"
    "  exec /usr/local/sbin/kaskad-node compat-restore\n"
    "fi\n"
    "exit 0\n"
)

COMPAT_SERVICE_TEXT = (
    "[Unit]\n"
    "Description=Restore goKaskad K-3 exit-node compatibility rules (WhiteVPN/HostGuard/Docker/IPv6)\n"
    "After=network-online.target docker.service kaskad-node-docker-lock.service "
    "whitevpn-firewall.service whitevpn-update.service whitevpn.service hostguard.service ufw.service\n"
    "Wants=network-online.target\n"
    "\n"
    "[Service]\n"
    "Type=oneshot\n"
    "ExecStart=/usr/local/libexec/kaskad-node-compat.sh\n"
)
# No [Install] (3.5.10): the oneshot is static and runs only from kaskad-node-compat.timer (OnBootSec covers
# the boot). An enabled oneshot without RemainAfterExit is "enabled + inactive" between runs, which monitors
# read as "down". RemainAfterExit=yes is not an option: the unit would stay active (exited) and
# OnUnitActiveSec would never fire again.

COMPAT_TIMER_TEXT = (
    "[Unit]\n"
    "Description=Periodic goKaskad K-3 exit-node compatibility guard (WhiteVPN/HostGuard)\n"
    "\n"
    "[Timer]\n"
    "OnBootSec=30s\n"
    "OnUnitActiveSec=2min\n"
    "Unit=kaskad-node-compat.service\n"
    "\n"
    "[Install]\n"
    "WantedBy=timers.target\n"
)


def _norm_compat_addrs(ru_addrs):
    v4, v6 = [], []
    if isinstance(ru_addrs, dict):
        items = list(ru_addrs.get("v4") or []) + list(ru_addrs.get("v6") or [])
    elif isinstance(ru_addrs, (list, tuple)):
        items = list(ru_addrs)
    else:
        items = []
    for raw in items[:DOCKER_LOCK_MAX * 2]:
        if not isinstance(raw, str):
            continue
        s = raw.strip()
        n4 = _valid_src(s, 4)
        if n4 and n4 not in v4 and len(v4) < DOCKER_LOCK_MAX:
            v4.append(n4)
            continue
        n6 = _valid_src(s, 6)
        if n6 and n6 not in v6 and len(v6) < DOCKER_LOCK_MAX:
            v6.append(n6)
    return v4, v6


def _norm_compat_ports(ports, tcp_ports=None):
    udp_p, tcp_p = [], []
    if isinstance(ports, dict):
        raw_udp = ports.get("udp") or []
        raw_tcp = list(ports.get("tcp") or []) + list(tcp_ports or [])
    else:
        raw_udp = ports or []
        raw_tcp = tcp_ports or []
    for item in list(raw_udp)[:64]:
        if isinstance(item, dict):
            pr = str(item.get("proto") or "udp").lower()
            pt = item.get("port")
            if _is_int(pt) and 1 <= pt <= 65535:
                target = tcp_p if pr == "tcp" else udp_p
                if pt not in target:
                    target.append(pt)
        elif _is_int(item) and 1 <= item <= 65535 and item not in udp_p:
            udp_p.append(item)
    for item in list(raw_tcp)[:64]:
        if _is_int(item) and 1 <= item <= 65535 and item not in tcp_p:
            tcp_p.append(item)
    return sorted(udp_p), sorted(tcp_p)


def _compat_inspect_chain(cmd, chain):
    """Inspect ``chain`` via ``<cmd> -S <chain>`` -> (exists, compat_rules, non_compat_count)."""
    rc, out, _ = run([cmd, "-S", chain], timeout=10)
    if rc != 0:
        return False, [], 0
    found = []
    non_compat_count = 0
    prefix = "-A %s " % chain
    for line in out.splitlines()[:512]:
        s = line.strip()
        if not s.startswith(prefix):
            continue
        try:
            toks = shlex.split(s)
        except ValueError:
            non_compat_count += 1
            continue
        if toks[:2] != ["-A", chain]:
            continue
        has_marker = any(toks[i] == "--comment" and i + 1 < len(toks) and toks[i + 1] in COMPAT_COMMENTS
                         for i in range(2, len(toks)))
        if has_marker:
            found.append(toks[2:])
        else:
            non_compat_count += 1
    return True, found, non_compat_count


def _compat_chain_rules(cmd, chain):
    """Inspect ``chain`` via ``<cmd> -S <chain>`` -> (exists, [rule_tokens_with_kaskad_compat_comment])."""
    exists, found, _ = _compat_inspect_chain(cmd, chain)
    return exists, found


def _pos_after_target(cmd, chain, target):
    """Return 1-based insertion index right after the last non-compat rule jumping to ``target`` in ``chain``,
    or 1 if ``chain`` is missing or has no such jump."""
    rc, out, _ = run([cmd, "-S", chain], timeout=10)
    if rc != 0:
        return 1
    prefix = "-A %s " % chain
    idx = 0
    last_idx = 0
    for line in out.splitlines()[:512]:
        s = line.strip()
        if not s.startswith(prefix):
            continue
        try:
            toks = shlex.split(s)
        except ValueError:
            idx += 1
            continue
        if toks[:2] != ["-A", chain]:
            continue
        has_marker = any(toks[i] == "--comment" and i + 1 < len(toks) and toks[i + 1] in COMPAT_COMMENTS
                         for i in range(2, len(toks)))
        if has_marker:
            continue
        idx += 1
        if any(toks[i] in ("-j", "--jump") and i + 1 < len(toks) and toks[i + 1] == target
               for i in range(2, len(toks))):
            last_idx = idx
    return last_idx + 1 if last_idx > 0 else 1


def _compat_sync_chain(cmd, chain, want_rules, pos=1):
    """Idempotently replace ``kaskad-compat`` rules at top (``pos``) of ``chain`` if ``chain`` exists.
    Returns (exists, ok_all, applied_count)."""
    exists, old_rules, non_compat_count = _compat_inspect_chain(cmd, chain)
    if not exists:
        return False, False, 0
    for r in old_rules:
        run([cmd, "-D", chain] + list(r), timeout=10)
    if not want_rules:
        return True, True, 0
    ok_all = True
    applied = 0
    if non_compat_count > 0 and int(pos) > non_compat_count:
        rc0, _, _ = run([cmd, "-A", chain] + list(want_rules[0]), timeout=10)
        if rc0 == 0:
            applied = 1
            for r in want_rules[1:]:
                rc, _, _ = run([cmd, "-A", chain] + list(r), timeout=10)
                if rc == 0:
                    applied += 1
                else:
                    ok_all = False
        else:
            insert_pos = str(non_compat_count + 1)
            for r in reversed(want_rules):
                rc, _, _ = run([cmd, "-I", chain, insert_pos] + list(r), timeout=10)
                if rc == 0:
                    applied += 1
                else:
                    ok_all = False
    else:
        insert_pos = str(max(1, min(int(pos), non_compat_count + 1)))
        for r in reversed(want_rules):
            rc, _, _ = run([cmd, "-I", chain, insert_pos] + list(r), timeout=10)
            if rc == 0:
                applied += 1
            else:
                ok_all = False
    return True, (ok_all and applied == len(want_rules)), applied


def _docker_lock_active_now():
    doc = _json_file(P(DOCKER_LOCK_CONF))
    return bool(isinstance(doc, dict) and doc.get("enabled") is True)


def _sync_whitevpn_allow_ipset(v4_addrs):
    """Point B: Add Kaskad's RU IPv4 addresses into WhiteVPN's ``whitevpn_allow`` ipset and persist to
    ``/opt/block-traffic/whitelist/custom.txt`` + ``/etc/ipset.rules`` so ``whitevpn-update.timer`` keeps them."""
    if not v4_addrs:
        return False
    added = False
    rc_list, _, _ = run(["ipset", "list", "whitevpn_allow"], timeout=10)
    if rc_list == 0:
        for ip4 in v4_addrs:
            rc_a, _, _ = run(["ipset", "add", "whitevpn_allow", ip4, "-exist"], timeout=10)
            if rc_a == 0:
                added = True
    bt_dir = P("/opt/block-traffic")
    if os.path.isdir(bt_dir) and not os.path.islink(bt_dir):
        wl_path = P(WHITEVPN_WHITELIST_CUSTOM)
        wl_dir = os.path.dirname(wl_path)
        if not os.path.islink(wl_dir) and not os.path.islink(wl_path):
            existing = _read(wl_path, 65536)
            kept = []
            if existing is not None:
                for ln in existing.decode("utf-8", "replace").splitlines()[:1024]:
                    if "# " + COMPAT_COMMENT not in ln:
                        kept.append(ln)
            for ip4 in v4_addrs:
                kept.append("%s # %s" % (ip4, COMPAT_COMMENT))
            try:
                _atomic_write_root(wl_path, ("\n".join(kept).strip() + "\n").encode("utf-8"), 0o644)
                added = True
            except OSError:
                pass
        if rc_list == 0:
            rules_p = P(WHITEVPN_IPSET_RULES)
            if not os.path.islink(rules_p):
                rc_sv, sv_out, _ = run(["ipset", "save"], timeout=15)
                if rc_sv == 0 and sv_out:
                    try:
                        _atomic_write_root(rules_p, sv_out.encode("utf-8"), 0o600)
                    except OSError:
                        pass
    return added


def _clear_whitevpn_allow_ipset(v4_addrs):
    for ip4 in v4_addrs or ():
        run(["ipset", "del", "whitevpn_allow", ip4, "-exist"], timeout=10)
    wl_path = P(WHITEVPN_WHITELIST_CUSTOM)
    if os.path.isfile(wl_path) and not os.path.islink(wl_path):
        existing = _read(wl_path, 65536)
        if existing is not None:
            lines = existing.decode("utf-8", "replace").splitlines()
            kept = [ln for ln in lines if "# " + COMPAT_COMMENT not in ln]
            if len(kept) != len(lines):
                try:
                    payload = ("\n".join(kept).strip() + "\n").encode("utf-8") if kept else b""
                    _atomic_write_root(wl_path, payload, 0o644)
                except OSError:
                    pass


def _detect_ssh_port():
    for item in _listen():
        if item.get("proto") == "tcp" and item.get("holder") == "sshd" and _is_int(item.get("port")):
            if 1 <= item["port"] <= 65535:
                return item["port"]
    return 22


def heal_compat(ru_addrs=None, ports=None, need_v6=True, ssh_port=None, ufw_enable=False,
                tcp_ports=None, domain_tls=False, persist=True):
    """Automatically resolve WhiteVPN v0.8/v0.9, HostGuard, DOCKER-USER, IPv6 forwarding, and UFW conflicts on this node."""
    v4_addrs, v6_addrs = _norm_compat_addrs(ru_addrs)
    udp_p, tcp_p = _norm_compat_ports(ports, tcp_ports=tcp_ports)
    need_v6 = bool(need_v6)
    ufw_enable = bool(ufw_enable)
    domain_tls = bool(domain_tls)
    if domain_tls:
        for p in (80, 443):
            if p not in tcp_p:
                tcp_p.append(p)
        tcp_p.sort()
    eff_ssh = ssh_port if (_is_int(ssh_port) and 1 <= ssh_port <= 65535) else _detect_ssh_port()
    cf_before = _conflicts()
    docker_lock_on = _docker_lock_active_now()
    fixed = []

    # 1. Fix IPv4 & IPv6 forwarding (/etc/sysctl.d/99-zz-kaskad-compat.conf + immediate sysctl -w)
    sysctl_lines = [
        "# Managed by goKaskad K-3 exit-node compatibility healer (q47)",
        "net.ipv4.ip_forward = 1",
    ]
    if need_v6:
        sysctl_lines.extend([
            "net.ipv6.conf.all.forwarding = 1",
            "net.ipv6.conf.default.forwarding = 1",
        ])
    sysctl_ok = False
    try:
        _atomic_write_root(P(COMPAT_SYSCTL), ("\n".join(sysctl_lines) + "\n").encode("ascii"), 0o644)
        sysctl_ok = True
    except OSError:
        pass
    rc4, _, _ = run(["sysctl", "-w", "net.ipv4.ip_forward=1"], timeout=10)
    v6_sysctl_ok = True
    if need_v6:
        rc6a, _, _ = run(["sysctl", "-w", "net.ipv6.conf.all.forwarding=1"], timeout=10)
        rc6d, _, _ = run(["sysctl", "-w", "net.ipv6.conf.default.forwarding=1"], timeout=10)
        v6_sysctl_ok = (rc6a == 0 and rc6d == 0)
    if sysctl_ok or rc4 == 0:
        fixed.append("sysctl_forwarding")
    if need_v6 and v6_sysctl_ok:
        fixed.append("ipv6_forwarding")

    # 2. Point A: iptables INPUT, WHITEVPN_HOSTGUARD, DOCKER-USER, and FORWARD priority-1 compatibility rules
    c_main = ["-m", "comment", "--comment", COMPAT_COMMENT]
    c_udp = ["-m", "comment", "--comment", COMPAT_UDP_COMMENT]
    ct_est = ["-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED"]

    # 2a. IPv4 INPUT & WHITEVPN_HOSTGUARD (allow established + docker-proxy UDP replies while keeping TCP SSRF blocked)
    in4_pos = _pos_after_target("iptables", "INPUT", DOCKER_LOCK_CHAIN)
    in4_rules = [ct_est + c_main + ["-j", "ACCEPT"]]
    for ip4 in v4_addrs:
        in4_rules.append(["-s", ip4] + c_main + ["-j", "ACCEPT"])
    if not docker_lock_on:
        for pt in udp_p:
            in4_rules.append(["-p", "udp", "--dport", str(pt)] + c_udp + ["-j", "ACCEPT"])
    for pt in tcp_p:
        in4_rules.append(["-p", "tcp", "--dport", str(pt)] + c_main + ["-j", "ACCEPT"])
    _, ok_in4, _ = _compat_sync_chain("iptables", "INPUT", in4_rules, pos=in4_pos)
    if ok_in4:
        fixed.append("iptables_input")

    wvhg_rules = [
        ct_est + c_main + ["-j", "RETURN"],
        ["-i", "br+", "-p", "udp"] + c_udp + ["-j", "RETURN"],
        ["-i", "docker0", "-p", "udp"] + c_udp + ["-j", "RETURN"],
        ["-i", "amn+", "-p", "udp"] + c_udp + ["-j", "RETURN"],
    ]
    for pt in udp_p:
        wvhg_rules.append(["-p", "udp", "--sport", str(pt)] + c_udp + ["-j", "RETURN"])
    ex_wvhg, ok_wvhg, _ = _compat_sync_chain("iptables", "WHITEVPN_HOSTGUARD", wvhg_rules, pos=1)
    if ex_wvhg and ok_wvhg:
        fixed.append("whitevpn_hostguard")

    # 2b. IPv4 DOCKER-USER (insert after KASKAD-Q41 jump if present, else at position 1)
    du4_pos = _pos_after_target("iptables", "DOCKER-USER", DOCKER_LOCK_CHAIN)
    du4_rules = [ct_est + c_main + ["-j", "RETURN"]]
    for ip4 in v4_addrs:
        du4_rules.append(["-s", ip4] + c_main + ["-j", "RETURN"])
        du4_rules.append(["-d", ip4] + c_main + ["-j", "RETURN"])
    for br in ("br+", "docker0", "amn+", "amnezia-awg+"):
        du4_rules.append(["-i", br, "-p", "udp"] + c_udp + ["-j", "RETURN"])
        du4_rules.append(["-o", br, "-p", "udp"] + c_udp + ["-j", "RETURN"])
    if not docker_lock_on:
        for pt in udp_p:
            du4_rules.append(["-p", "udp", "--dport", str(pt)] + c_udp + ["-j", "RETURN"])
            du4_rules.append(["-p", "udp", "--sport", str(pt)] + c_udp + ["-j", "RETURN"])
    ex_du4, ok_du4, _ = _compat_sync_chain("iptables", "DOCKER-USER", du4_rules, pos=du4_pos)
    if ex_du4 and ok_du4:
        fixed.append("docker_user")

    # 2c. IPv4 FORWARD (ALWAYS after -j DOCKER-USER so DOCKER-USER -> KASKAD-Q41 runs first!)
    fw4_pos = _pos_after_target("iptables", "FORWARD", "DOCKER-USER")
    fw4_rules = [ct_est + c_main + ["-j", "ACCEPT"]]
    for ifc in ("amnezia-awg+", "amn+", "docker0"):
        fw4_rules.append(["-i", ifc] + c_main + ["-j", "ACCEPT"])
        fw4_rules.append(["-o", ifc] + c_main + ["-j", "ACCEPT"])
    fw4_rules.append(["-i", "br+", "-p", "udp"] + c_udp + ["-j", "ACCEPT"])
    fw4_rules.append(["-o", "br+", "-p", "udp"] + c_udp + ["-j", "ACCEPT"])
    for ip4 in v4_addrs:
        fw4_rules.append(["-s", ip4] + c_main + ["-j", "ACCEPT"])
    _, ok_fw4, _ = _compat_sync_chain("iptables", "FORWARD", fw4_rules, pos=fw4_pos)
    if ok_fw4:
        fixed.append("iptables_forward")

    # 3. Point B: WhiteVPN whitevpn_allow ipset & custom.txt persistence
    if _sync_whitevpn_allow_ipset(v4_addrs):
        fixed.append("whitevpn_allow")

    # 4. Point C: IPv6 ip6tables INPUT / OUTPUT / FORWARD / DOCKER-USER (preserving general WhiteVPN IPv6 leak blocks)
    ok_du6 = True
    ex_du6 = False
    if need_v6:
        in6_pos = _pos_after_target("ip6tables", "INPUT", DOCKER_LOCK_CHAIN)
        fw6_pos = _pos_after_target("ip6tables", "FORWARD", "DOCKER-USER")
        in6_rules = [ct_est + c_main + ["-j", "ACCEPT"]]
        out6_rules = [ct_est + c_main + ["-j", "ACCEPT"]]
        fw6_rules = [
            ct_est + c_main + ["-j", "ACCEPT"],
            ["-i", "amnezia-awg+"] + c_main + ["-j", "ACCEPT"],
            ["-o", "amnezia-awg+"] + c_main + ["-j", "ACCEPT"],
            ["-i", "amn+"] + c_main + ["-j", "ACCEPT"],
            ["-o", "amn+"] + c_main + ["-j", "ACCEPT"],
        ]
        for ip6 in v6_addrs:
            in6_rules.append(["-s", ip6] + c_main + ["-j", "ACCEPT"])
            out6_rules.append(["-d", ip6] + c_main + ["-j", "ACCEPT"])
            fw6_rules.append(["-s", ip6] + c_main + ["-j", "ACCEPT"])
            fw6_rules.append(["-d", ip6] + c_main + ["-j", "ACCEPT"])
        if not docker_lock_on:
            for pt in udp_p:
                in6_rules.append(["-p", "udp", "--dport", str(pt)] + c_udp + ["-j", "ACCEPT"])
        for pt in tcp_p:
            in6_rules.append(["-p", "tcp", "--dport", str(pt)] + c_main + ["-j", "ACCEPT"])
        _compat_sync_chain("ip6tables", "INPUT", in6_rules, pos=in6_pos)
        _compat_sync_chain("ip6tables", "OUTPUT", out6_rules, pos=1)
        _, ok_fw6, _ = _compat_sync_chain("ip6tables", "FORWARD", fw6_rules, pos=fw6_pos)
        if ok_fw6:
            fixed.append("ip6tables_forward")

        du6_pos = _pos_after_target("ip6tables", "DOCKER-USER", DOCKER_LOCK_CHAIN)
        du6_rules = [ct_est + c_main + ["-j", "RETURN"]]
        for ip6 in v6_addrs:
            du6_rules.append(["-s", ip6] + c_main + ["-j", "RETURN"])
            du6_rules.append(["-d", ip6] + c_main + ["-j", "RETURN"])
        if not docker_lock_on:
            for pt in udp_p:
                du6_rules.append(["-p", "udp", "--dport", str(pt)] + c_udp + ["-j", "RETURN"])
                du6_rules.append(["-p", "udp", "--sport", str(pt)] + c_udp + ["-j", "RETURN"])
        ex_du6, ok_du6, _ = _compat_sync_chain("ip6tables", "DOCKER-USER", du6_rules, pos=du6_pos)
        if ex_du6 and ok_du6 and "docker_user" not in fixed:
            fixed.append("docker_user")

    # 5. Fix 3 / q41(B): Automatic UFW port opening (ALWAYS open actual SSH port BEFORE ufw --force enable!)
    rc_ufw, out_ufw, _ = run(["ufw", "status"], timeout=15)
    if rc_ufw == 127 and ufw_enable:
        apt_env = ["/usr/bin/env", "DEBIAN_FRONTEND=noninteractive", "NEEDRESTART_MODE=l"]
        apt_install = apt_env + [
            "apt-get", "install", "-y", "--no-install-recommends",
            "-o", "Dpkg::Options::=--force-confdef",
            "-o", "Dpkg::Options::=--force-confold",
            "ufw",
        ]
        rc_inst, _, _ = run(apt_install, timeout=60)
        if rc_inst not in (0, 127):
            rc_upd, _, _ = run(apt_env + ["apt-get", "update", "-q"], timeout=60)
            if rc_upd == 0:
                run(apt_install, timeout=90)
        rc_ufw, out_ufw, _ = run(["ufw", "status"], timeout=15)
    ufw_active = (rc_ufw == 0) and bool(re.search(r"^Status:\s*active", out_ufw or "", re.M))
    ufw_applied = False
    if rc_ufw == 0 and (ufw_active or ufw_enable):
        rc_ssh, _, _ = run(["ufw", "allow", "%d/tcp" % eff_ssh], timeout=15)
        if rc_ssh == 0:
            for pt in tcp_p:
                run(["ufw", "allow", "%d/tcp" % pt], timeout=15)
            for pt in udp_p:
                if not docker_lock_on:
                    run(["ufw", "allow", "%d/udp" % pt], timeout=15)
                elif re.search(r"^%d/udp\b[^\n]*\bALLOW\b" % pt, out_ufw or "", re.M):
                    run(["ufw", "--force", "delete", "allow", "%d/udp" % pt], timeout=15)
            if ufw_enable and not ufw_active:
                rc_en, _, _ = run(["ufw", "--force", "enable"], timeout=20)
                if rc_en == 0:
                    ufw_active = True
                    ufw_applied = True
            else:
                ufw_applied = True
    if ufw_applied:
        fixed.append("ufw")

    # 6. Point D: Persist kaskad-node-compat.sh + .service + .timer (ordered after whitevpn-firewall.service)
    want_timer = bool(cf_before["whitevpn"] or cf_before["hostguard"] or cf_before["docker_user_drop"])
    timer_on = False
    if persist:
        cfg_doc = {
            "contract": 1,
            "ru_v4": v4_addrs,
            "ru_v6": v6_addrs,
            "udp_ports": udp_p,
            "tcp_ports": tcp_p,
            "need_v6": need_v6,
            "ssh_port": eff_ssh,
            "ufw_enable": False,
            "domain_tls": domain_tls,
        }
        try:
            _atomic_write_root(P(COMPAT_CONF),
                               (json.dumps(cfg_doc, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"),
                               0o600)
            _atomic_write_root(P(COMPAT_SCRIPT), COMPAT_SCRIPT_TEXT.encode("ascii"), 0o755)
            _atomic_write_root(P(COMPAT_UNIT), COMPAT_SERVICE_TEXT.encode("ascii"), 0o644)
            _atomic_write_root(P(COMPAT_TIMER_UNIT), COMPAT_TIMER_TEXT.encode("ascii"), 0o644)
            run(["systemctl", "daemon-reload"], timeout=15)
            # ≤3.5.9 enabled the oneshot itself (WantedBy=multi-user.target): drop that legacy symlink. The
            # timer is now the only trigger (boot included), so it is enabled whenever the guard is persisted;
            # want_timer only tells which conflicts asked for it.
            run(["systemctl", "disable", COMPAT_SERVICE], timeout=15)
            rc_t, _, _ = run(["systemctl", "enable", "--now", COMPAT_TIMER], timeout=15)
            timer_on = (rc_t == 0)
            # One run right now starts the OnUnitActiveSec chain without waiting for the boot-relative trigger.
            run(["systemctl", "start", "--no-block", COMPAT_SERVICE], timeout=15)
            fixed.append("compat_service")
        except OSError:
            pass

    cf_after = _conflicts()
    du_healed = (not cf_after["docker_user_drop"]) or ((not ex_du4 or ok_du4) and (not ex_du6 or ok_du6) and (ex_du4 or ex_du6))
    v6_healed = (not need_v6) or (cf_after["ipv6_forwarding"] is not False)
    wv_healed = (not (cf_after["whitevpn"] or cf_after["hostguard"])) or (
        ok_in4 and (not ex_wvhg or ok_wvhg) and (not ex_du4 or ok_du4))
    return {
        "fixed": fixed,
        "sysctl": COMPAT_SYSCTL if sysctl_ok else None,
        "ufw": {"active": ufw_active, "ssh_port": eff_ssh, "tcp_ports": tcp_p,
                "udp_ports": [] if docker_lock_on else udp_p},
        "timer": timer_on,
        "all_healed": bool(du_healed and v6_healed and wv_healed),
        "healed_flags": {
            "docker_user_drop": bool(du_healed),
            "ipv6_forwarding": bool(v6_healed),
            "whitevpn_hostguard": bool(wv_healed),
        },
    }


def clear_compat():
    """Remove all ``kaskad-compat`` rules, ipset entries, sysctl file, script, and systemd service/timer on purge."""
    old_doc = _json_file(P(COMPAT_CONF))
    old_v4 = old_doc.get("ru_v4") if isinstance(old_doc, dict) and isinstance(old_doc.get("ru_v4"), list) else []
    had_units = False
    # Timer first (it must not start the oneshot again), then the oneshot itself: disable --now also stops
    # an in-flight run. After daemon-reload, reset-failed: a removed unit that failed stays listed as
    # "not-found failed" until reboot otherwise.
    for unit_name, unit_path in ((COMPAT_TIMER, COMPAT_TIMER_UNIT), (COMPAT_SERVICE, COMPAT_UNIT)):
        p = P(unit_path)
        if os.path.lexists(p):
            had_units = True
            run(["systemctl", "disable", "--now", unit_name], timeout=15)
            try:
                os.unlink(p)
            except OSError:
                pass
    if had_units:
        run(["systemctl", "daemon-reload"], timeout=15)
        run(["systemctl", "reset-failed", COMPAT_SERVICE, COMPAT_TIMER], timeout=15)
    for rel in (COMPAT_SCRIPT, COMPAT_CONF, COMPAT_SYSCTL):
        try:
            os.unlink(P(rel))
        except OSError:
            pass
    _clear_whitevpn_allow_ipset([x for x in old_v4 if isinstance(x, str) and _valid_src(x, 4)])
    removed = 0
    for cmd, chains in (
        ("iptables", ("DOCKER-USER", "WHITEVPN_HOSTGUARD", "FORWARD", "INPUT")),
        ("ip6tables", ("DOCKER-USER", "FORWARD", "INPUT", "OUTPUT")),
    ):
        for chain in chains:
            exists, rules = _compat_chain_rules(cmd, chain)
            if exists and rules:
                for r in rules:
                    rc, _, _ = run([cmd, "-D", chain] + list(r), timeout=10)
                    if rc == 0:
                        removed += 1
    return removed


def _parse_heal_compat_doc(doc):
    if doc is None:
        return {"ru_addrs": [], "ports": [], "tcp_ports": [], "need_v6": True,
                "ssh_port": None, "ufw_enable": False, "domain_tls": False}
    if not isinstance(doc, dict):
        fail("E_BAD_REQUEST", "request is not a JSON object")
    allowed = {"contract", "ru_addrs", "ru_v4", "ru_v6", "ports", "udp_ports", "tcp_ports",
               "need_v6", "ssh_port", "ufw_enable", "domain_tls"}
    if set(doc) - allowed:
        fail("E_BAD_REQUEST", "unknown field")
    if "contract" in doc and not (_is_int(doc.get("contract")) and doc["contract"] == 1):
        fail("E_BAD_REQUEST", "bad contract")
    need_v6 = doc.get("need_v6", True)
    ufw_enable = doc.get("ufw_enable", False)
    domain_tls = doc.get("domain_tls", False)
    if not all(isinstance(b, bool) for b in (need_v6, ufw_enable, domain_tls)):
        fail("E_BAD_REQUEST", "boolean field expected")
    ssh_port = doc.get("ssh_port")
    if ssh_port is not None and not (_is_int(ssh_port) and 1 <= ssh_port <= 65535):
        fail("E_BAD_REQUEST", "bad ssh_port")
    ru_addrs = doc.get("ru_addrs")
    if ru_addrs is None:
        ru_addrs = {"v4": doc.get("ru_v4") or [], "v6": doc.get("ru_v6") or []}
    ports = doc.get("ports") if doc.get("ports") is not None else (doc.get("udp_ports") or [])
    return {
        "ru_addrs": ru_addrs,
        "ports": ports,
        "tcp_ports": doc.get("tcp_ports") or [],
        "need_v6": need_v6,
        "ssh_port": ssh_port,
        "ufw_enable": ufw_enable,
        "domain_tls": domain_tls,
    }


def act_heal_compat(_a, stdin):
    data = stdin(DOCKER_LOCK_STDIN_MAX).strip()
    doc = None
    if data:
        try:
            doc = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            fail("E_BAD_REQUEST", "invalid JSON")
    kw = _parse_heal_compat_doc(doc)
    res = heal_compat(**kw, persist=True)
    ok(**res)


def act_compat_restore(_a, _stdin):
    conf_path = P(COMPAT_CONF)
    try:
        st_dir = os.lstat(P("/etc/kaskad-node"))
        st = os.lstat(conf_path)
    except OSError as e:
        if e.errno == errno.ENOENT:
            ok(restored=False, fixed=[])
        fail("E_INTERNAL", "cannot stat compat.json")
    if stat.S_ISLNK(st_dir.st_mode) or st_dir.st_uid != OWNER_UID or (st_dir.st_mode & 0o022):
        fail("E_POLICY", "config directory permissions invalid")
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_uid != OWNER_UID or (st.st_mode & 0o077):
        fail("E_POLICY", "compat.json permissions invalid")
    raw = _read(conf_path, DOCKER_LOCK_STDIN_MAX)
    try:
        doc = json.loads(raw.decode("utf-8")) if raw is not None else None
    except (ValueError, UnicodeDecodeError):
        doc = None
    kw = _parse_heal_compat_doc(doc)
    res = heal_compat(**kw, persist=False)
    ok(restored=True, **res)


# The tool runs as a dynamic UID in an empty root, never in the gateway's
# environment. Arguments travel over stdin, not in systemd unit properties.
TOOL_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,126}")
PACKAGE_NAME = re.compile(r"[a-z0-9][a-z0-9.+-]{1,127}")


_SWAP_FILE = "/k3swap"
_SWAP_UNIT = "/etc/systemd/system/k3swap.swap"
_SWAP_LINK = "/etc/systemd/system/swap.target.wants/k3swap.swap"
_SWAP_CONFIG = b"[Unit]\nDescription=K3 swap\n[Swap]\nWhat=/k3swap\n[Install]\nWantedBy=swap.target\n"


def swap_sizes(s):
    """Whole GiB, preserving at least two thirds of free space and 10% of the volume."""
    if s.get("swap_total_kib") != 0 or s.get("swap_free_kib") != 0 or s.get("swap_ready") is not True:
        return None
    ram, free, total = (s.get(k) for k in ("ram_total_mib", "root_free_mib", "root_total_mib"))
    if not all(type(v) is int and v > 0 for v in (ram, free, total)) or free > total:
        return None
    ceiling = min(free // 3072, (free - (total+9)//10) // 1024, max(2, (ram+1023)//1024))
    if ceiling < 2:
        return None
    return {"size_gib": min(ceiling, max(2, (ram+2047)//2048)), "max_gib": ceiling}


def _swap_table():
    rows = (_read(P("/proc/swaps"), 65536) or b"").splitlines()
    if not rows or rows[0].split()[:3] != [b"Filename", b"Type", b"Size"]:
        return None
    return [row.split() for row in rows[1:] if row.strip()]


def _swap_ready():
    if ROOT or _swap_table() != [] or not os.path.isdir("/run/systemd/system"):
        return False
    if any(os.path.lexists(path) for path in (_SWAP_FILE, _SWAP_UNIT, _SWAP_LINK)):
        return False
    if not all(os.access(p, os.X_OK) for p in ("/usr/sbin/mkswap", "/usr/bin/systemctl")):
        return False
    fstab = _read("/etc/fstab", 262144)
    if fstab is None or any(len(row) >= 3 and row[2] == b"swap"
                            for row in (line.split(b"#")[0].split() for line in fstab.splitlines())):
        return False
    mounts = (_read("/proc/self/mounts", 1048576) or b"").splitlines()
    return any(len(m) >= 4 and m[1] == b"/" and m[2] in (b"ext4", b"xfs") and b"rw" in m[3].split(b",")
               for m in (line.split() for line in mounts))


def _enable_swap(size, progress=None):
    # No model-supplied path, command or file contents. Never replace a user's swap or fstab.
    info = _memory_disk()
    allowed = swap_sizes(dict(info, swap_ready=_swap_ready()))
    if not allowed or not 2 <= size <= allowed["max_gib"]:
        return {"error": "swap_changed"}
    created = []
    def exclusive(path, mode):
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode)
        created.append((path, os.fstat(fd).st_ino))
        return os.fdopen(fd, "wb")

    def command(*cmd):
        if progress:
            progress(" ".join(cmd))
        rc, _, _ = run(cmd, stdin=b"", timeout=40)
        if rc == 124 and cmd[1:] == ("start", "k3swap.swap"):
            # Killing the systemctl client doesn't cancel a pending job.
            raise TimeoutError("activation pending")
        if rc:
            raise OSError("swap setup failed")

    reload_cmd = ("/usr/bin/systemctl", "daemon-reload")
    try:
        with exclusive(_SWAP_FILE, 0o600) as f:
            # Write every block. Sparse or unwritten extents cannot reliably back swap.
            chunk = bytes(1024 * 1024)
            for i in range(size * 1024):
                if i % 256 == 0:
                    if progress:
                        progress("write /k3swap %d/%d MiB" % (i, size * 1024))
                    fs = os.statvfs("/")
                    if fs.f_bavail * fs.f_frsize < (
                            size * 1024 - i + max(2048, (info["root_total_mib"]+9)//10)) * 1048576:
                        raise OSError("space changed")
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        command("/usr/sbin/mkswap", _SWAP_FILE)
        with exclusive(_SWAP_UNIT, 0o644) as f:
            f.write(_SWAP_CONFIG)
            f.flush()
            os.fsync(f.fileno())
        os.makedirs(os.path.dirname(_SWAP_LINK), mode=0o755, exist_ok=True)
        os.symlink(_SWAP_UNIT, _SWAP_LINK)
        created.append((_SWAP_LINK, os.lstat(_SWAP_LINK).st_ino))
        command(*reload_cmd)
        if _swap_table() != []:
            raise OSError("swap changed")
        command("/usr/bin/systemctl", "start", "k3swap.swap")
        table = _swap_table() or []
        for row in table:
            if (len(row) >= 3 and row[:2] == [b"/k3swap", b"file"] and row[2].isdigit()
                    and 0 <= size * 1048576 - int(row[2]) <= 1024 and os.readlink(_SWAP_LINK) == _SWAP_UNIT):
                return {"active_kib": int(row[2]), "size_gib": size}
        raise OSError("no verified swap")
    except TimeoutError:
        return {"error": "swap_uncertain"}
    except Exception:
        # Never unlink a live swap or guess after a timeout. Only undo our own paths.
        if created:
            table = _swap_table()
            if table is None or any(r[0] == b"/k3swap" for r in table):
                return {"error": "swap_uncertain"}
            for path, ino in reversed(created):
                if os.lstat(path).st_ino == ino:
                    os.unlink(path)
            if len(created) > 1:
                run(reload_cmd, stdin=b"", timeout=40)
        raise


def valid_request(operation, data):
    if operation == "swap-enable":
        return (isinstance(data, dict) and set(data) == {"size_gib"} and type(data["size_gib"]) is int
                and data["size_gib"] >= 2)
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        return False
    if operation == "tool-run":
        args = data.get("argv")
        return bool(TOOL_NAME.fullmatch(data["name"]) and set(data) == {"name", "argv"}
                    and isinstance(args, list) and all(isinstance(v, str) and "\x00" not in v for v in args)
                    and len(json.dumps(data)) <= 8192)
    if operation not in MAINTENANCE or not PACKAGE_NAME.fullmatch(data["name"]):
        return False
    if operation == "package-plan":
        return set(data) == {"name"}
    return bool(set(data) == {"name", "digest"} and isinstance(data["digest"], str)
                and re.fullmatch("[a-f0-9]{64}", data["digest"]))


_TOOL_PROGRAM = r"""
import json,os,subprocess,sys
if os.getuid()==0 or any(os.path.exists(p) for p in ("/etc/passwd","/proc/1/status","/run/systemd/private","/var/log","/root/.ssh")):
    sys.exit(120)
req=json.load(sys.stdin)
env={"PATH":"/usr/bin","LANG":"C.UTF-8","HOME":"/tmp","TMPDIR":"/tmp"}
try:
    with subprocess.Popen(["/usr/bin/"+req["name"]]+req["argv"],env=env,cwd="/tmp",
                          stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as p:
        out=bytearray()
        sent=0
        while len(out)<4097:
            chunk=os.read(p.stdout.fileno(),4097-len(out))
            if not chunk:
                break
            out.extend(chunk)
            end=out.rfind(b"\n",sent)+1
            if req.get("progress") and end>sent:
                print(json.dumps({"lines":out[sent:end].decode("utf-8","replace")}),flush=True)
                sent=end
        if len(out)>4096:
            p.kill()
        rc=p.wait(timeout=7)
except OSError:
    print(json.dumps({"error":"executable_unavailable"}))
    sys.exit()
print(json.dumps({"status":rc,"text":out[:4096].decode("utf-8","replace"),"truncated":len(out)>4096}))
"""


def _stream_tool(argv, payload, progress):
    """Read complete JSON frames only from our helper. Keep the normal final reply protocol."""
    import selectors
    deadline = time.monotonic() + 25
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=dict(ENV), close_fds=True) as proc, selectors.DefaultSelector() as poll:
        try:
            poll.register(proc.stdout, selectors.EVENT_READ)
            poll.register(proc.stdin, selectors.EVENT_WRITE)
            buf, result, total = b"", None, 0
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                for key, _ in poll.select(left):
                    if key.fileobj is proc.stdin:
                        payload = payload[os.write(proc.stdin.fileno(), payload[:4096]):]
                        if not payload:
                            poll.unregister(proc.stdin)
                            proc.stdin.close()
                        continue
                    chunk = os.read(proc.stdout.fileno(), 8192)
                    if not chunk:
                        return result if not proc.wait(timeout=max(.1, deadline-time.monotonic())) else None
                    total += len(chunk)
                    if total > 131072:
                        return None
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        msg = json.loads(line)
                        if isinstance(msg.get("lines"), str):
                            progress(msg["lines"])
                        else:
                            result = msg
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        finally:
            if proc.poll() is None:
                proc.kill()


def _isolated(data, progress=None):
    """No host filesystem outside distribution binaries/libraries, no network or writable host mounts."""
    with tempfile.TemporaryDirectory(prefix="k3-tool-", dir="/run") as base:
        root = base + "/root"
        os.mkdir(root, 0o755)
        os.chmod(root, 0o755)
        binds = []
        for name in ("bin", "lib", "lib64"):
            path = "/usr/" + name
            if os.path.isdir(path):
                os.makedirs(root + path, exist_ok=True)
                os.chmod(root + "/usr", 0o755)
                os.symlink("usr/" + name, root + "/" + name)
                binds.append(path)
        for directory in ("tmp", "proc", "sys", "run", "etc", "var"):
            os.mkdir(root + "/" + directory)
        props = [
            "RootDirectory=" + root, "BindReadOnlyPaths=" + " ".join(binds),
            "TemporaryFileSystem=/tmp:rw,nosuid,nodev,size=16M,mode=1777", "ReadOnlyPaths=/",
            "DynamicUser=yes", "PrivateNetwork=yes", "ProtectProc=invisible", "ProcSubset=pid", "PrivateIPC=yes", "PrivateDevices=yes",
            "ProtectSystem=strict", "ProtectHome=yes", "ProtectKernelTunables=yes",
            "ProtectKernelModules=yes", "ProtectControlGroups=yes", "ProtectKernelLogs=yes",
            "InaccessiblePaths=/proc /sys /run /etc /var", "NoNewPrivileges=yes",
            "CapabilityBoundingSet=", "RestrictSUIDSGID=yes", "RestrictNamespaces=yes",
            "SystemCallFilter=@system-service", "SystemCallFilter=~@network-io @mount @privileged",
            "SystemCallArchitectures=native", "LockPersonality=yes", "RuntimeMaxSec=10",
            "TimeoutStartSec=10", "TimeoutStopSec=2", "TasksMax=24", "MemoryMax=128M", "CPUQuota=50%",
        ]
        argv = ["/usr/bin/systemd-run", "--quiet", "--collect", "--pipe", "--wait", "--service-type=exec"]
        argv.extend("--property=" + p for p in props)
        argv += ["--", "/usr/bin/python3", "-I", "-S", "-B", "-c", _TOOL_PROGRAM]
        if progress:
            return _stream_tool(argv, json.dumps(dict(data, progress=True)).encode("ascii"), progress)
        rc, out, _ = run(argv, stdin=json.dumps(data).encode("ascii"), timeout=25)
        if not rc:
            return _last_json(out)
        return None


# Package transactions use the distribution's own python-apt bindings. Input
# is a single package name. Bind the approval to the complete archive hashes.
_APT_PROGRAM = r"""
import json,sys,hashlib,contextlib
def respond(**kw):
    print(json.dumps(kw,sort_keys=True),flush=True)
    sys.exit()
try:
    import apt,apt_pkg
except ImportError:
    respond(error="apt_unavailable")
req=json.load(sys.stdin)
approved=req.get("digest")
name=req["name"]
with (apt_pkg.SystemLock() if approved else contextlib.nullcontext()):
    cache=apt.Cache(memonly=True)
    if name not in cache:
        respond(error="package_unavailable")
    pkg=cache[name]
    if pkg.is_installed:
        respond(installed=pkg.installed.version)
    if not pkg.candidate or cache.broken_count:
        respond(error="package_unavailable")
    pkg.mark_install(auto_fix=True,auto_inst=True,from_user=True)
    items=[]
    for p in cache.get_changes():
        # python-apt can mark a first installation as both install and
        # upgrade. The installed version distinguishes the two cases.
        if (p.is_installed or not p.marked_install or p.marked_delete
                or not p.candidate or not p.candidate.downloadable):
            respond(error="existing_package_change")
        v=p.candidate
        if not any(o.trusted for o in v.origins) or not v.record.get("SHA256"):
            respond(error="untrusted_repository")
        items.append([p.name,v.version,v.architecture,v.record["SHA256"]])
    if cache.broken_count or not any(x[0]==name for x in items):
        respond(error="package_unavailable")
    items.sort()
    if not approved:
        respond(packages=items)
    if hashlib.sha256(json.dumps(items,separators=(",",":")).encode("ascii")).hexdigest()!=approved:
        respond(error="plan_changed")
    if not cache.commit(allow_unauthenticated=False):
        respond(error="package_failed")
    cache.open()
    for n,v,a,_ in items:
        result=cache[n].installed
        if not result or result.version!=v or result.architecture!=a:
            respond(error="package_failed")
    respond(installed=cache[name].installed.version)
"""


def maintenance(operation, data, progress=None):
    if ROOT or not valid_request(operation, data):
        return {"error": "bad_request"}
    if operation == "swap-enable":
        try:
            return _enable_swap(data["size_gib"], progress)
        except OSError:
            return {"error": "swap_failed"}
    if operation == "tool-run":
        result = _isolated(data, progress) if progress else _isolated(data)
        return result or {"error": "sandbox_unavailable"}
    # Never repeat an uncertain installation on transport failure. The next
    # read of package-plan will report the actual installed version.
    cmd = ["/usr/bin/env", "DEBIAN_FRONTEND=noninteractive", "NEEDRESTART_MODE=l",
           "/usr/bin/python3", "-I", "-B", "-c", _APT_PROGRAM]
    rc, out, _ = run(cmd, stdin=json.dumps(data).encode("ascii"), timeout=240 if "digest" in data else 25)
    return (not rc and _last_json(out)) or {"error": "package_failed"}


def act_maintenance(words, stdin):
    try:
        req = json.loads(stdin(8192).decode("ascii"))
    except ValueError:
        fail("E_BAD_REQUEST", "invalid request")
    if not valid_request(words.verb, req):
        fail("E_BAD_REQUEST", "invalid request")
    ok(answer=maintenance(words.verb, req))


class _Words(list):
    """The words of an action and its name (``user-add`` and ``user-del`` share one handler)."""

    def __init__(self, verb, words):
        super().__init__(words)
        self.verb = verb


HANDLERS = {"version": act_version, "protection": act_protection, "info": act_info,
            "diagnostics": act_diagnostics, "journal-rotate": act_journal_rotate,
            "pkg-begin": act_pkg_begin, "pkg-put": act_pkg_put,
            "pkg-verify": act_pkg_verify, "install-start": act_install_start, "install-status": act_install_status,
            "install-result": act_install_result, "install-ack": act_install_ack,
            "install-rollback": act_install_rollback, "unenroll": act_unenroll, "caps": act_caps,
            "user-add": act_user, "user-del": act_user, "docker-user-lock": act_docker_user_lock,
            "docker-user-restore": act_docker_user_restore, "heal-compat": act_heal_compat,
            "compat-restore": act_compat_restore}


HANDLERS.update(dict.fromkeys(MAINTENANCE, act_maintenance))


# ── the door ──────────────────────────────────────────────────────────────

def _policy():
    """The white list: root's file, not writable by others, in root's directory — else E_POLICY."""
    for path in (P("/etc/kaskad-node"), P(POLICY)):
        try:
            st = os.lstat(path)
        except OSError:
            fail("E_POLICY", "no policy")
        if stat.S_ISLNK(st.st_mode) or st.st_uid != OWNER_UID or st.st_mode & 0o022:
            fail("E_POLICY", "the policy must be root's and not writable by others")
    doc = _json_file(P(POLICY))
    if not isinstance(doc, dict) or not isinstance(doc.get("actions"), list):
        fail("E_POLICY", "the policy is unreadable")
    return set(x for x in doc["actions"] if isinstance(x, str))


def words_of(argv, environ):
    """The words of the call: ``--ssh`` — SSH_ORIGINAL_COMMAND split on spaces (no shell, no quotes), else argv."""
    if argv[:1] == ["--ssh"]:
        if len(argv) != 1:
            fail("E_BAD_REQUEST", "bad call")
        cmd = environ.get("SSH_ORIGINAL_COMMAND", "")
        if not R_COMMAND.match(cmd):
            fail("E_BAD_REQUEST", "bad command")
        words = cmd.split()
        if words[:1] == ["kaskad-node"]:
            words = words[1:]
        return words, True
    return list(argv), False


def check_words(words):
    if not words or not R_ACTION.match(words[0]):
        fail("E_BAD_REQUEST", "bad action")
    act, rest = words[0], words[1:]
    if act not in HANDLERS:
        fail("E_NOT_ALLOWED", "no such action")
    if len(rest) != ARITY[act]:
        fail("E_BAD_REQUEST", "wrong number of words")
    if act in USER_ACTIONS:
        if not R_PRODUCT.match(rest[0]):
            fail("E_BAD_REQUEST", "bad product")
    elif ARITY[act] and not R_IID.match(rest[0]):
        fail("E_BAD_REQUEST", "bad iid")
    if act == "pkg-put" and (not R_FILE.match(rest[1]) or not R_OFFSET.match(rest[2])):
        fail("E_BAD_REQUEST", "bad word")
    return act, rest


def _stdin_reader(stream):
    def read(limit):
        data = stream.read(limit + 1)
        if len(data) > limit:
            fail("E_BAD_REQUEST", "stdin too big")
        return data
    return read


def log(caller, words, code, rc, result=None):
    path = P(LOG)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError:
        return
    try:
        os.fchmod(fd, 0o600)
        line = "%s caller=%s %s code=%s rc=%d%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), caller,
                                                       " ".join(words)[:200], code, rc,
                                                       " result=" + result if result else "")
        os.write(fd, line.encode("ascii", "replace"))
    finally:
        os.close(fd)


def main(argv=None, environ=None, stdin=None, stdout=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    environ = dict(os.environ) if environ is None else environ      # a copy: os.environ is cleared below
    stdin = sys.stdin.buffer if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    caller = token(environ.get("SUDO_USER"), "root")
    words, by_ssh = [], False
    try:
        try:
            if argv == ["probe"] and "SSH_ORIGINAL_COMMAND" not in environ and "SUDO_USER" not in environ:
                if not _is_root():
                    fail("E_NOT_ALLOWED", "root only")
                facts = info(None)
                caps, pend = _probe_caps(facts["products"])
                if facts.get("pending_rollback") is None and pend:
                    facts["pending_rollback"] = pend
                ok(caps=caps, **facts)
            if argv == ["docker-user-restore"] and "SSH_ORIGINAL_COMMAND" not in environ and "SUDO_USER" not in environ:
                os.environ.clear()
                os.environ.update(ENV)
                if not _is_root():
                    fail("E_NOT_ALLOWED", "root only")
                words = ["docker-user-restore"]
                act_docker_user_restore(_Words("docker-user-restore", []), _stdin_reader(stdin))
                fail("E_INTERNAL", "no answer")
            if argv in (["compat-restore"], ["heal-compat"]) and "SSH_ORIGINAL_COMMAND" not in environ and "SUDO_USER" not in environ:
                os.environ.clear()
                os.environ.update(ENV)
                if not _is_root():
                    fail("E_NOT_ALLOWED", "root only")
                words = list(argv)
                HANDLERS[argv[0]](_Words(argv[0], []), _stdin_reader(stdin))
                fail("E_INTERNAL", "no answer")
            words, by_ssh = words_of(argv, environ)
            os.environ.clear()
            os.environ.update(ENV)
            if not _is_root():
                fail("E_NOT_ALLOWED", "root only")
            if not by_ssh and "SUDO_USER" in environ:
                fail("E_NOT_ALLOWED", "only through the forced command")
            act, rest = check_words(words)
            if act not in _policy():
                fail("E_NOT_ALLOWED", "not in the policy")
            HANDLERS[act](_Words(act, rest), _stdin_reader(stdin))
            fail("E_INTERNAL", "no answer")
        except Done:
            raise
        except Exception:                                # the details stay here: the answer is the code
            fail("E_INTERNAL", "internal error")
    except Done as d:
        res = {"ok": d.ok, "code": d.code, "message": d.message}
        res.update(d.extra)
        stdout.write(json.dumps(res, ensure_ascii=True, sort_keys=True) + "\n")
        stdout.flush()
        rc = 0 if d.ok else 1
        if words:
            r = d.extra.get("result") if isinstance(d.extra.get("result"), dict) else {}
            # the code of goInstaller's (product's) answer of caps/user-*: a word by R_CODE, never its text or keys
            note = r.get("code") if words[0] in ("caps",) + USER_ACTIONS \
                and isinstance(r.get("code"), str) and R_CODE.match(r["code"]) else None
            im = d.extra.get("images")
            if isinstance(im, dict):                     # Н-122: the images taken off are in the journal (how many)
                note = "images-gone-%d-left-%d" % (len(im["gone"]), len(im["left"]))
            log(caller, words, d.code, rc, note)
        return rc


if __name__ == "__main__":
    sys.exit(main())
