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
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time

AGENT_VERSION = "1.2.0"             # 1.2.0 (Н-122): install-rollback takes the images of the installation off
CONTRACT = [1]
ROOT = ""                           # tests only — a prefix of every path (never read from the environment)
OWNER_UID = 0                       # the owner the policy must have (tests only: their own uid)
ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root", "LANG": "C.UTF-8"}

POLICY = "/etc/kaskad-node/policy.json"
NODE = "/etc/kaskad-node/node.json"
LOG = "/var/log/kaskad-node.log"
PKG = "/var/lib/kaskad-node/pkg"
PREV = "/var/lib/kaskad-node-prev"  # NODE-RETAKE: the copy of the management before a setup (scripts.PREV)
AK = "/home/kaskad/.ssh/authorized_keys"
ROOT_AK = "/root/.ssh/authorized_keys"
PORTS_D = "/etc/go-ports.d"
GOINSTALL = "/usr/local/bin/goinstall"
PROGRESS = "/opt/go-installer/install-key/%s/progress.json"
SELF = "/usr/local/sbin/kaskad-node"

ACTIONS = ("version", "info", "pkg-begin", "pkg-put", "pkg-verify", "install-start", "install-status",
           "install-result", "install-ack", "install-rollback", "unenroll", "caps", "user-add", "user-del")
ARITY = {"version": 0, "info": 0, "pkg-begin": 1, "pkg-put": 3, "pkg-verify": 1, "install-start": 1,
         "install-status": 1, "install-result": 1, "install-ack": 1, "install-rollback": 1, "unenroll": 0,
         "caps": 0, "user-add": 1, "user-del": 1}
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

CHUNK = 1 << 20                     # pkg-put: at most 1 MiB per call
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


def run(argv, stdin=None, timeout=60):
    """A command with the cleared environment; never a shell. -> (rc, stdout text, stderr text)."""
    try:
        p = subprocess.run(list(argv), input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(ENV),
                           timeout=timeout, close_fds=True)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError:
        return 127, "", "not found"
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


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


def _write(path, data, mode=0o600):
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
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
    if os.path.isfile(gi) and not os.path.islink(gi):
        return env + ["/bin/bash", gi, "--install-key", "rollback", "--iid", iid, "--json"]
    if os.path.isfile(P(GOINSTALL)):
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


def info(agent):
    return {"agent": agent, "time": _now(),
            "node": {"os": _os_release(), "arch": _arch(), "mem_mb": _mem_mb(), "disk_free_mb": _disk_free_mb()},
            "addrs": _addrs(), "listen": _listen(), "reserved": _reserved(), "products": _products(),
            "ufw": _ufw()}


def _probe_caps(prods):
    """The probe only (Н-75): can the products already here give exits — asked of goInstaller (``--install-key caps``,
    it reads its files, nothing stays) before Kaskad changes anything, so the window says «Взять выходы» unavailable
    at the choice, not after it. -> {"goinstaller": "ok", "products": {id: [caps]}} | {"goinstaller": "old"} (it
    knows no ``caps``) | {"goinstaller": "none"} | None (no product here, or no answer in time — not known)."""
    if not (prods.get("goamnezia") or prods.get("govless")):
        return None
    gi = P(GOINSTALL)
    if not os.path.isfile(gi) or os.path.islink(gi):
        return {"goinstaller": "none"}
    env = ["/usr/bin/env", "-i"] + ["%s=%s" % (k, ENV[k]) for k in ("PATH", "HOME", "LANG")]
    rc, out, _ = run(env + [gi, "--install-key", "caps", "--json"], stdin=b"", timeout=CAPS_PROBE_TIMEOUT)
    if rc in (124, 127):
        return None
    doc = _last_json(out)
    if isinstance(doc, dict) and doc.get("ok") is True and isinstance(doc.get("products"), dict):
        got = {}
        for pid in ("goamnezia", "govless"):
            x = doc["products"].get(pid)
            if isinstance(x, dict) and isinstance(x.get("caps"), list):
                got[pid] = [c for c in x["caps"][:16] if isinstance(c, str) and R_TOKEN.match(c)]
        return {"goinstaller": "ok", "products": got}
    if rc != 0 and (doc is None or (isinstance(doc, dict) and doc.get("code") == "E_USAGE")):
        return {"goinstaller": "old"}                 # before 1.3.2: the action unknown (the usage, rc 64)
    return None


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


def act_info(_a, _stdin):
    ok(**info(AGENT_VERSION))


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
        ok(files=[{"file": f["file"], "size": f["size"], "have": _size(d + "/" + f["file"])} for f in _files(m)])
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
            os.write(f, data)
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
        _write(d + "/key", (key + "\n").encode("ascii"))
        _write(d + "/.started", str(_now()).encode("ascii"))     # before the unit: a lost answer still reads «running»
        rc, _out, _err = run(["systemd-run", "--unit=" + unit(iid), "--collect", "--quiet",
                              "-p", "RuntimeMaxSec=%d" % INSTALL_TIMEOUT] + _installer_argv(iid, "apply"), timeout=60)
        if rc != 0:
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
    try:
        p = subprocess.run(env + [P(GOINSTALL), "--install-key"] + list(words) + ["--json"], input=stdin,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=USER_TIMEOUT, close_fds=True)
    except subprocess.TimeoutExpired:
        fail("E_TIMEOUT", "goInstaller did not answer in time", detail={"product": "goinstaller"})
    except OSError:
        fail("E_PRODUCT_MISSING", "goInstaller does not run", detail={"product": "goinstaller"})
    out = p.stdout or b""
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


class _Words(list):
    """The words of an action and its name (``user-add`` and ``user-del`` share one handler)."""

    def __init__(self, verb, words):
        super().__init__(words)
        self.verb = verb


HANDLERS = {"version": act_version, "info": act_info, "pkg-begin": act_pkg_begin, "pkg-put": act_pkg_put,
            "pkg-verify": act_pkg_verify, "install-start": act_install_start, "install-status": act_install_status,
            "install-result": act_install_result, "install-ack": act_install_ack,
            "install-rollback": act_install_rollback, "unenroll": act_unenroll, "caps": act_caps,
            "user-add": act_user, "user-del": act_user}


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
                ok(caps=_probe_caps(facts["products"]), **facts)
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
