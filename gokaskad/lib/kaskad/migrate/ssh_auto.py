"""1-button SSH Auto-Migration engine to a clean Ubuntu VPS (Wave 2 Stream 2D, [q03]).

Pipeline (matching Screen 06):
  1. ``install``  — Pin host key, authenticate once via 0700 SSH_ASKPASS UNIX socket (never argv/env/disk/logs),
                    install a one-time ephemeral Ed25519 migration key and wipe the root password from memory at once;
                    verify clean Ubuntu 24.04/26.04 LTS + root + amd64 + RAM/disk, stream current K-3 installer,
                    verify SHA-256 and bring up core systemd services.
  2. ``transfer`` — Export complete encrypted .kbk (all 8 parts, secrets.json 0600, exit nodes + SSH keys,
                    goInstaller token fallback, decoy site + commit_sha + Let's Encrypt certs, hot SQLite snapshots of
                    metrics.db & ai_memory.db), verify HMAC-SHA256 before & after transfer, restore atomically on target.
  3. ``ipcert``   — Run remote ``ipcert.ops.sync_public_ip()`` & update external IP references without clobbering
                    domain hostnames (0 client key re-issuances), issue/refresh IP TLS cert if needed, verify health.
  4. ``nodes``    — Zero-downtime exit-node switch via ``gw.nodes.manage.sync_all_docker_user``: allow ``[old_ip, new_ip]``
                    during transition, verify target health, then finalize to ``[new_ip]``. On cancel or failure,
                    immediately restore ``[old_ip]`` across all exit nodes and stop unfinished target services.
"""

import base64
import hashlib
import http.client
import ipaddress
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time

from .. import __version__, backup, ghkey, paths, state, sysrun, util
from ..errors import CONFLICT, ERROR, USAGE, ConflictError, KaskadError
from ..gw.nodes import kik, manage, sshc, store as nstore
from ..i18n import bind_lang, get_lang, tr

SUPPORTED_UBUNTU = ("24.04", "26.04")
MIN_MEM_MB = 900
MIN_DISK_MB = 2048
MAX_LOGS = 500
PW_MAX_LEN = 512
SSH_KEY_MAX_LEN = 16384
_PORT_RE = re.compile(r"\A[0-9]{1,5}\Z")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Strict IPv4/IPv6 special-use deny lists (in addition to kik.v4_pub / kik.v6_pub).
_V4_EXTRA_DENY = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",     # RFC 6598 CGNAT + cloud metadata 100.100.100.200
    "127.0.0.0/8",
    "169.254.0.0/16",    # RFC 3927 link-local + cloud metadata 169.254.169.254
    "172.16.0.0/12",
    "192.0.0.0/24",      # IETF protocol assignments
    "192.168.0.0/16",
    "198.18.0.0/15",     # RFC 2544 benchmarking
    "224.0.0.0/4",       # multicast
    "240.0.0.0/4",       # reserved + broadcast 255.255.255.255
))
_V6_EXTRA_DENY = tuple(ipaddress.ip_network(n) for n in (
    "2001::/32",         # Teredo tunneling
    "2001:2::/48",       # RFC 5180 benchmarking
    "2001:10::/28",      # ORCHID
    "2002::/16",         # 6to4 tunneling (can embed private/loopback IPv4)
))


class CancelledError(KaskadError):
    """Raised internally when the administrator clicks 'Stop and roll back'."""

    def __init__(self):
        super().__init__(tr("backup.mig.err.cancelled"), code=CONFLICT, data={"reason": "cancelled"})


class SecretBuffer(object):
    """Mutable zeroable byte buffer holding a one-time root password or private SSH key in memory only."""

    __slots__ = ("_buf",)

    def __init__(self, secret_text):
        if isinstance(secret_text, (bytes, bytearray)):
            self._buf = bytearray(secret_text)
        elif isinstance(secret_text, str):
            self._buf = bytearray(secret_text.encode("utf-8"))
        else:
            self._buf = bytearray()

    def __bool__(self):
        return bool(self._buf)

    def __len__(self):
        return len(self._buf)

    def __repr__(self):
        return "<SecretBuffer:[REDACTED]>"

    def __str__(self):
        return "<SecretBuffer:[REDACTED]>"

    def as_text(self):
        return bytes(self._buf).decode("utf-8", "replace")

    def as_bytes(self):
        return bytes(self._buf)

    def wipe(self):
        for i in range(len(self._buf)):
            self._buf[i] = 0
        del self._buf[:]


def scrub_text(text, secrets_to_redact=()):
    """Sanitize remote/local output: strip ANSI/control sequences and scrub any secret values."""
    if text is None:
        return ""
    s = str(text)
    s = _ANSI_RE.sub("", s).replace("\r\n", "\n").replace("\r", "\n")
    s = _CTRL_RE.sub("", s)
    for item in secrets_to_redact or ():
        val = ""
        if isinstance(item, SecretBuffer):
            if len(item) >= 3:
                val = item.as_text()
        elif isinstance(item, str) and len(item) >= 3:
            val = item
        if val:
            s = s.replace(val, "[REDACTED]")
        val = ""
    s = util.redact(s)
    return s


def validate_port(port):
    """Validate an SSH port -> int in 1..65535 (defaults to 22 when None or '')."""
    if port is None or port == "":
        return 22
    if isinstance(port, bool) or not isinstance(port, (int, str)):
        raise KaskadError(tr("backup.mig.err.bad_port"), code=USAGE, data={"reason": "bad_port"})
    if isinstance(port, str):
        if not _PORT_RE.match(port):
            raise KaskadError(tr("backup.mig.err.bad_port"), code=USAGE, data={"reason": "bad_port"})
        n = int(port)
    else:
        n = port
    if not 1 <= n <= 65535:
        raise KaskadError(tr("backup.mig.err.bad_port"), code=USAGE, data={"reason": "bad_port"})
    return n


def _canon_ip_or_none(raw):
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    if not s or "%" in s or "/" in s:
        return None
    try:
        return str(ipaddress.ip_address(s))
    except ValueError:
        return None


def collect_self_ips(runner=None):
    """Collect all known local & public IPv4/IPv6 addresses of the current gateway to prevent self-migration."""
    found = set()
    runner = runner or sysrun.default_runner()
    try:
        if state.exists():
            st = state.load()
            gh = (st.get("gateway") or {}).get("host")
            c = _canon_ip_or_none(gh)
            if c:
                found.add(c)
            try:
                from ..gw import addresses
                for a in addresses.known_list(addresses.collect(runner, st, net=False)):
                    ca = _canon_ip_or_none(a)
                    if ca:
                        found.add(ca)
            except Exception:
                pass
    except Exception:
        pass
    try:
        v4, v6 = manage.gw_ips_default()
        for item in list(v4) + list(v6):
            ca = _canon_ip_or_none(item)
            if ca:
                found.add(ca)
    except Exception:
        pass
    try:
        from ..panel import conf
        for lip in (conf.local_ips(runner) or ()):
            ca = _canon_ip_or_none(lip)
            if ca:
                found.add(ca)
    except Exception:
        pass
    try:
        from ..ipcert import ops as ipops
        ca = _canon_ip_or_none(ipops.public_ip(runner))
        if ca:
            found.add(ca)
    except Exception:
        pass
    try:
        ca = _canon_ip_or_none(backup._here_ip(runner))
        if ca:
            found.add(ca)
    except Exception:
        pass
    return found


def validate_target_ip(host, runner=None, self_ips=None):
    """Strictly validate target VPS IP: global public unicast IPv4/IPv6 literal only; never self-IP."""
    if not isinstance(host, str):
        raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
    s = host.strip()
    bracketed = False
    if s.startswith("[") and s.endswith("]"):
        bracketed = True
        s = s[1:-1]
    if not s or len(s) > 45 or "%" in s or "/" in s or any(c.isspace() for c in s):
        raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
    if bracketed and ip.version != 6:
        raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
    canon = str(ip)
    if ip.version == 4:
        if not kik.v4_any(s) or not kik.v4_pub(canon):
            raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
        if any(ip in net for net in _V4_EXTRA_DENY):
            raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
    else:
        if ip.ipv4_mapped is not None or ip.sixtofour is not None or ip.teredo is not None:
            raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
        if not kik.v6_pub(canon) or any(ip in net for net in _V6_EXTRA_DENY):
            raise KaskadError(tr("backup.mig.err.bad_ip"), code=USAGE, data={"reason": "bad_ip"})
    own = collect_self_ips(runner) if self_ips is None else set(self_ips)
    if canon in own:
        raise KaskadError(tr("backup.mig.err.self_ip", ip=canon), code=USAGE, data={"reason": "self_ip"})
    return canon


# ── Remote shell / Python snippets (fixed code, zero user string interpolation) ─

_REMOTE_PROBE_PY = r"""
import json, os, platform, shutil

uid = os.geteuid()
arch_raw = platform.machine().lower()
arch = "amd64" if arch_raw in ("x86_64", "amd64") else arch_raw
os_id, os_ver, os_pretty = "", "", ""
try:
    with open("/etc/os-release", encoding="utf-8", errors="replace") as f:
        kv = {}
        for ln in f:
            ln = ln.strip()
            if "=" in ln and not ln.startswith("#"):
                k, v = ln.split("=", 1)
                kv[k] = v.strip().strip('"').strip("'")
        os_id = kv.get("ID", "").lower()
        os_ver = kv.get("VERSION_ID", "")
        os_pretty = kv.get("PRETTY_NAME", "") or ("%s %s" % (os_id, os_ver)).strip()
except OSError:
    pass

mem_mb = 0
try:
    with open("/proc/meminfo", encoding="ascii", errors="replace") as f:
        for ln in f:
            if ln.startswith("MemTotal:"):
                mem_mb = int(ln.split()[1]) // 1024
                break
except (OSError, ValueError, IndexError):
    pass

disk_free_mb = 0
try:
    disk_free_mb = shutil.disk_usage("/").free // (1024 * 1024)
except OSError:
    pass

# Rollback may stop services and undo a local snapshot. Never adopt an existing installation.
dirty = any(os.path.lexists(p) for p in (
    "/etc/kaskad", "/opt/kaskad", "/var/lib/kaskad", "/var/backups/kaskad",
    "/etc/systemd/system/kaskad-bot.service", "/etc/systemd/system/kaskad-panel.service",
))

addr6 = ""
try:
    import ipaddress, subprocess
    p = subprocess.run(["ip", "-6", "-o", "addr", "show", "scope", "global"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
    for ln in p.stdout.decode("ascii", "replace").splitlines():
        parts = ln.split()
        if "inet6" in parts:
            idx = parts.index("inet6")
            if idx + 1 < len(parts):
                cand = parts[idx + 1].split("/", 1)[0]
                a = ipaddress.IPv6Address(cand)
                if a in ipaddress.ip_network("2000::/3"):
                    addr6 = str(a)
                    break
except Exception:
    pass

print(json.dumps({
    "uid": uid,
    "arch": arch,
    "os_id": os_id,
    "os_ver": os_ver,
    "os_pretty": os_pretty,
    "mem_mb": mem_mb,
    "disk_free_mb": disk_free_mb,
    "dirty": dirty,
    "addr6": addr6,
}))
""".strip()

_REMOTE_RESTORE_PY = r"""
import hashlib, json, os, subprocess, sys
sys.path.insert(0, "/opt/kaskad/lib/current")
from kaskad import backup, sysrun
from kaskad.gw import sys as gsys
from kaskad.panel import conf as pconf

pw = sys.stdin.readline().rstrip("\r\n")
kbk_path = sys.argv[1]
want_sha = sys.argv[2]
want_mac = sys.argv[3]

with open(kbk_path, "r", encoding="utf-8") as f:
    text = f.read()
got_sha = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
if got_sha != want_sha:
    raise SystemExit("sha256_mismatch")
v = backup.verify_mac(text, pw)
if v["mac"] != want_mac:
    raise SystemExit("hmac_mismatch")
runner = sysrun.default_runner()
doc = backup.unseal(runner, text, pw)
pw = None
pc_raw = (doc.get("files") or {}).get(backup.F_PANEL)
pc = json.loads(pc_raw) if isinstance(pc_raw, str) and pc_raw else {}
res = backup.apply(runner, doc, parts=backup.PARTS, agents=True, restore_certs=True)
exit_files = backup.collect(runner, ("exits",))
exit_totals = backup.summary(exit_files, ("exits",))["exits"]
for rel, text in doc["files"].items():
    if rel == backup.F_NODES:
        expected_ids = {n["id"] for n in json.loads(text)["nodes"]}
        if {n["id"] for n in json.loads(exit_files.get(rel, "{}")).get("nodes", [])} != expected_ids:
            raise SystemExit("exit_node_mismatch")
    elif rel.startswith(backup.F_NODES_DIR) and exit_files.get(rel) != text:
        raise SystemExit("exit_node_mismatch")
if not os.path.exists(gsys.unit_path(pconf.UNIT)) or pconf.service_state(runner) != "active":
    pconf.install(runner)
if isinstance(pc, dict) and (pc.get("public") or {}).get("on") is True and not pconf.load()["public"]["on"]:
    try:
        pconf.set_public(runner, True, port=(pc.get("public") or {}).get("port") or None, force=True)
        pconf.reload_service(runner)
    except Exception:
        pass
# Keep Telegram bot paused until Stage 4 finalizes so source & target never double-poll BOT_TOKEN.
subprocess.run(["systemctl", "stop", "kaskad-bot.service"],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
try:
    os.unlink(kbk_path)
except OSError:
    pass
print(json.dumps({"ok": True, "parts": res.get("parts") or [], "warnings": res.get("warnings") or [],
                  "exits": exit_totals}))
""".strip()

_REMOTE_IPCERT_PY = r"""
import ipaddress, json, os, subprocess, sys
sys.path.insert(0, "/opt/kaskad/lib/current")
from kaskad import state, sysrun
from kaskad.gw import sys as gsys
from kaskad.ipcert import ops as ipops
from kaskad.panel import conf as pconf

new_ip = sys.argv[1]
old_ip = sys.argv[2]
runner = sysrun.default_runner()

with state.locked():
    st = state.load()
    gw = st.get("gateway")
    host_updated = False
    if isinstance(gw, dict):
        cur_host = str(gw.get("host") or "").strip()
        is_cur_ip = False
        if cur_host:
            try:
                ipaddress.ip_address(cur_host)
                is_cur_ip = True
            except ValueError:
                is_cur_ip = False
        if not cur_host or (is_cur_ip and (not old_ip or cur_host == old_ip)):
            gw["host"] = new_ip
            host_updated = True
            state.save(st)

if not os.path.exists(gsys.unit_path(pconf.UNIT)):
    pconf.install(runner)

sync_res = ipops.sync_public_ip(runner)
if not sync_res.get("ip"):
    pconf.sync_public_ip(runner, new_ip)
    sync_res["ip"] = new_ip

cert_state = "not_needed"
cert_warn = ""
if ipops.needed():
    try:
        iss = ipops.issue(runner, ip=new_ip, force=False)
        cert_state = "issued" if iss.get("issued") else "valid"
    except Exception as e:
        cert_state = "deferred"
        cert_warn = str(e)[:200]

if pconf.service_state(runner) == "active":
    try:
        pconf.reload_service(runner)
    except Exception:
        pass
else:
    try:
        pconf.install(runner)
    except Exception:
        subprocess.run(["systemctl", "restart", "kaskad-panel.service"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

panel_active = subprocess.run(["systemctl", "is-active", "kaskad-panel.service"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
panel_ok = (panel_active.returncode == 0)
panel_err = ""
if not panel_ok:
    panel_err = (panel_active.stdout + panel_active.stderr).decode("utf-8", "replace").strip() or "kaskad-panel inactive"
print(json.dumps({
    "ok": bool(panel_ok),
    "error": panel_err,
    "ip": sync_res.get("ip") or new_ip,
    "host_updated": host_updated,
    "cert_state": cert_state,
    "cert_warn": cert_warn,
}))
""".strip()

_REMOTE_FINALIZE_PY = r"""
import json, os, subprocess, sys
sys.path.insert(0, "/opt/kaskad/lib/current")
from kaskad import backup, paths, util
from kaskad.gw.nodes import store as nstore

payload = json.loads(sys.stdin.read() or "{}")
allow = payload.get("docker_user_ips")
expected = set(payload.get("nodes") or [])
if expected and not nstore.exists():
    raise SystemExit("nodes_missing")
if isinstance(allow, dict) and nstore.exists():
    with nstore.locked():
        doc = nstore.load()
        if {n["id"] for n in doc["nodes"] if n.get("docker_user_lock") is True} != expected:
            raise SystemExit("nodes_changed")
        changed = False
        for n in doc["nodes"]:
            if n.get("docker_user_lock") is True:
                n["docker_user_ips"] = {"v4": list(allow.get("v4") or []), "v6": list(allow.get("v6") or [])}
                changed = True
        if changed:
            nstore.save(doc)
            saved = nstore.load()
            if {n["id"] for n in saved["nodes"] if n.get("docker_user_ips") == allow and
                    n.get("docker_user_lock") is True} != expected:
                raise SystemExit("nodes_mismatch")

cfg_vals = backup.config_values(util.read_text(paths.config()), backup.BOT_KEYS)
if cfg_vals.get("BOT_TOKEN") and payload.get("start_bot", True):
    for cmd in ("enable", "start", "is-active"):
        subprocess.run(["systemctl", cmd, "kaskad-bot.service"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
print(json.dumps({"ok": True}))
""".strip()


def validate_probe_facts(facts, allow_dirty=False):
    """Validate remote OS / uid / arch / RAM / disk facts returned by ``_REMOTE_PROBE_PY``."""
    if not isinstance(facts, dict):
        raise KaskadError(tr("backup.mig.err.ssh_unreachable", host="?", port=22), code=ERROR)
    uid = facts.get("uid")
    if uid != 0:
        raise KaskadError(tr("backup.mig.err.not_root", uid=uid), code=USAGE, data={"reason": "not_root"})
    arch = str(facts.get("arch") or "")
    os_id = str(facts.get("os_id") or "").lower()
    os_ver = str(facts.get("os_ver") or "")
    os_pretty = str(facts.get("os_pretty") or ("%s %s" % (os_id, os_ver)).strip() or "Unknown OS")
    if arch != "amd64" or os_id != "ubuntu" or os_ver not in SUPPORTED_UBUNTU:
        raise KaskadError(tr("backup.mig.err.bad_os", os=os_pretty, arch=arch or "?"), code=USAGE,
                          data={"reason": "bad_os", "os": os_pretty, "arch": arch})
    mem_mb = int(facts.get("mem_mb") or 0)
    if mem_mb < MIN_MEM_MB:
        raise KaskadError(tr("backup.mig.err.low_mem", mem=mem_mb, min_mb=MIN_MEM_MB), code=USAGE,
                          data={"reason": "low_mem", "mem_mb": mem_mb})
    free_mb = int(facts.get("disk_free_mb") or 0)
    if free_mb < MIN_DISK_MB:
        raise KaskadError(tr("backup.mig.err.low_disk", free=free_mb, min_mb=MIN_DISK_MB), code=USAGE,
                          data={"reason": "low_disk", "disk_free_mb": free_mb})
    if facts.get("dirty") and not allow_dirty:
        raise KaskadError(tr("backup.mig.err.target_dirty"), code=CONFLICT, data={"reason": "target_dirty"})
    return {
        "uid": 0,
        "arch": "amd64",
        "os_id": "ubuntu-" + os_ver,
        "os_ver": os_ver,
        "os_pretty": os_pretty,
        "mem_mb": mem_mb,
        "disk_free_mb": free_mb,
        "clean": not bool(facts.get("dirty")),
        "addr6": _canon_ip_or_none(facts.get("addr6")) or "",
    }


def _locate_installer_bundle():
    """Find the local K-3 ``install.sh`` / ``gokaskad`` self-extracting installer bundle."""
    repo_install = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "install.sh"))
    for cand in (paths.script_copy(), paths.command(), repo_install):
        if cand and not os.path.islink(cand) and os.path.isfile(cand):
            try:
                with open(cand, "rb") as f:
                    data = f.read()
                if data:
                    return data
            except OSError:
                continue
    return None


class OpenSshTransport(object):
    """Production SSH transport using OpenSSH + 0700 _Asker UNIX socket + one-time ephemeral Ed25519 key."""

    def __init__(self, host, port, mid, log_fn=None):
        self.host = host
        self.port = int(port)
        self.mid = mid
        self._log = log_fn or (lambda _msg: None)
        util.ensure_run_dir()
        base_run = paths.P("/run/kaskad/ssh-migrate")
        util.ensure_dir(base_run, 0o700)
        self.workdir = tempfile.mkdtemp(prefix="job-%s-" % mid, dir=base_run)
        os.chmod(self.workdir, 0o700)
        if len(os.path.join(self.workdir, "ci", "ask.sock")) > 92:
            short_parent = "/tmp" if os.path.isdir("/tmp") else None
            self.sockdir = tempfile.mkdtemp(prefix="km-", dir=short_parent)
            os.chmod(self.sockdir, 0o700)
        else:
            self.sockdir = self.workdir
        self.known_hosts = os.path.join(self.workdir, "known_hosts")
        self.mig_key = os.path.join(self.workdir, "mig_ed25519")
        self.remote_dir = "/run/kaskad-migrate-%s" % mid
        self.key_tag = "kaskad-auto-migrate:%s" % mid
        self.host_key = None
        self.expected_nodes = []
        self.start_bot = True
        self.health = {}
        self._sess = None
        self._key_installed = False
        self._cleanup_failed = False

    def scan_host(self, timeout=8):
        try:
            info = sshc.scan(self.host, self.port, timeout=timeout)
        except sshc.SshError:
            raise KaskadError(tr("backup.mig.err.ssh_unreachable", host=self.host, port=self.port),
                              code=ERROR, data={"reason": "ssh_unreachable"})
        sshc.pin(self.known_hosts, self.host, self.port, info)
        self.host_key = info
        return info

    def _gen_ephemeral_key(self):
        p = subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", self.key_tag, "-f", self.mig_key],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        )
        if p.returncode != 0:
            raise KaskadError("ssh-keygen failed", code=ERROR)
        os.chmod(self.mig_key, 0o600)
        os.chmod(self.mig_key + ".pub", 0o600)
        with open(self.mig_key + ".pub", encoding="ascii") as f:
            parts = f.read().strip().split()
        return "%s %s %s" % (parts[0], parts[1], self.key_tag)

    def _translate_ssh_err(self, err):
        if err.code == "E_SSH_AUTH":
            return KaskadError(tr("backup.mig.err.ssh_auth", host=self.host, port=self.port),
                               code=USAGE, data={"reason": "ssh_auth"})
        if err.code == "E_SSH_HOSTKEY":
            return KaskadError(tr("backup.mig.err.ssh_hostkey", host=self.host, port=self.port),
                               code=ERROR, data={"reason": "ssh_hostkey"})
        return KaskadError(tr("backup.mig.err.ssh_unreachable", host=self.host, port=self.port),
                           code=ERROR, data={"reason": "ssh_unreachable"})

    def bootstrap_auth(self, password_buf=None, ssh_key_buf=None):
        """Authenticate once, install one-time Ed25519 key, switch to key-only Session, and wipe initial secret."""
        if self.host_key is None:
            self.scan_host()
        pub_line = self._gen_ephemeral_key()
        init_ctl = os.path.join(self.sockdir, "ci")
        key_ctl = os.path.join(self.sockdir, "ck")
        init_key_path = os.path.join(self.workdir, "user_key")
        init_sess = None
        try:
            if password_buf is not None and len(password_buf) > 0:
                pw_str = password_buf.as_text()
                try:
                    init_sess = sshc.Session(self.host, self.port, "root", self.known_hosts,
                                             self.host_key["type"], init_ctl, password=pw_str)
                finally:
                    pw_str = ""
                    password_buf.wipe()
            elif ssh_key_buf is not None and len(ssh_key_buf) > 0:
                fd = os.open(init_key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    os.chmod(init_key_path, 0o600)
                    raw_k = ssh_key_buf.as_bytes()
                    if not raw_k.endswith(b"\n"):
                        raw_k += b"\n"
                    os.write(fd, raw_k)
                finally:
                    os.close(fd)
                    ssh_key_buf.wipe()
                init_sess = sshc.Session(self.host, self.port, "root", self.known_hosts,
                                         self.host_key["type"], init_ctl, key_file=init_key_path)
            else:
                raise KaskadError(tr("backup.mig.err.need_secret"), code=USAGE)

            install_key_py = (
                "import os, sys\n"
                "line = sys.stdin.readline().strip()\n"
                "os.makedirs('/root/.ssh', 0o700, exist_ok=True)\n"
                "os.chmod('/root/.ssh', 0o700)\n"
                "p = '/root/.ssh/authorized_keys'\n"
                "cur = open(p, encoding='utf-8', errors='replace').read().splitlines() if os.path.isfile(p) else []\n"
                "if line not in cur:\n"
                "    cur.append(line)\n"
                "tmp = p + '.kaskad-mig.tmp'\n"
                "fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\n"
                "with os.fdopen(fd, 'w', encoding='utf-8') as f:\n"
                "    f.write('\\n'.join(cur) + '\\n')\n"
                "os.replace(tmp, p)\n"
            )
            # Even a lost reply may mean authorized_keys has already changed.
            self._sess = init_sess
            self._key_installed = True
            key_sess = None
            try:
                rc, _out = init_sess.call(["python3", "-c", install_key_py],
                                          stdin=(pub_line + "\n").encode("ascii"), timeout=30, tries=())
                if rc != 0:
                    raise KaskadError(tr("backup.mig.err.ssh_auth", host=self.host, port=self.port), code=ERROR)
                init_sess.forget()
                key_sess = sshc.Session(self.host, self.port, "root", self.known_hosts,
                                        self.host_key["type"], key_ctl, key_file=self.mig_key)
                rc, out = key_sess.call(["id", "-u"], timeout=20, tries=(2,))
                if rc != 0 or out.decode("ascii", "replace").strip() != "0":
                    raise KaskadError(tr("backup.mig.err.not_root", uid="?"), code=USAGE)
                self._sess = key_sess
                key_sess = None
            except sshc.SshError as e:
                raise self._translate_ssh_err(e)
            finally:
                if self._sess is init_sess:
                    self._sess = None
                    self._key_installed = False
                    if key_sess is not None:
                        key_sess.close()
                    if not self._remove_remote_key(init_sess):
                        self._cleanup_failed = True
                        raise KaskadError(tr("backup.mig.err.cleanup", tag=self.key_tag))
        finally:
            if password_buf is not None:
                password_buf.wipe()
            if ssh_key_buf is not None:
                ssh_key_buf.wipe()
            if init_sess is not None:
                init_sess.close()
            if os.path.exists(init_key_path):
                try:
                    os.unlink(init_key_path)
                except OSError:
                    pass
            shutil.rmtree(init_ctl, ignore_errors=True)

    def _exec(self, argv, stdin_bytes=b"", timeout=120, tries=(2, 5)):
        pauses = list(sshc.TRIES_PAUSES if tries is None else tries)
        while True:
            rc, out, err = self._sess.once(argv, stdin=stdin_bytes, timeout=timeout)
            if rc != 255:
                if rc != 0 and err:
                    err_b = err.encode("utf-8", "replace")
                    out = (out.rstrip(b"\n") + b"\n" + err_b) if out else err_b
                return rc, out
            if sshc._HOSTKEY_ERR.search(err or ""):
                raise self._translate_ssh_err(sshc.SshError("E_SSH_HOSTKEY"))
            if sshc._AUTH_ERR.search(err or ""):
                raise self._translate_ssh_err(sshc.SshError("E_SSH_AUTH"))
            if not pauses:
                raise self._translate_ssh_err(sshc.SshError("E_SSH_CONNECT"))
            sshc._sleep(pauses.pop(0))

    def probe_target(self):
        rc, out = self._exec(["python3", "-c", _REMOTE_PROBE_PY], timeout=30)
        if rc != 0:
            raise KaskadError(tr("backup.mig.err.ssh_unreachable", host=self.host, port=self.port), code=ERROR)
        try:
            return json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise KaskadError(tr("backup.mig.err.ssh_unreachable", host=self.host, port=self.port), code=ERROR)

    def install_k3(self, installer_bytes, installer_sha256, gh_token="", lang="ru"):
        prep_py = (
            "import hashlib, os, sys\n"
            "d, want = sys.argv[1], sys.argv[2]\n"
            "os.makedirs(d, 0o700, exist_ok=True)\n"
            "os.chmod(d, 0o700)\n"
            "data = sys.stdin.buffer.read()\n"
            "if hashlib.sha256(data).hexdigest() != want:\n"
            "    raise SystemExit('sha256_mismatch')\n"
            "p = os.path.join(d, 'install.sh')\n"
            "fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)\n"
            "with os.fdopen(fd, 'wb') as f:\n"
            "    f.write(data)\n"
        )
        rc, out = self._exec(["python3", "-c", prep_py, self.remote_dir, installer_sha256],
                             stdin_bytes=installer_bytes, timeout=180)
        if rc != 0:
            raise KaskadError(tr("backup.mig.err.install_failed", why=scrub_text(out.decode("utf-8", "replace"))[:180]))
        if gh_token:
            tok_py = (
                "import os, sys\n"
                "p = os.path.join(sys.argv[1], 'gh_token')\n"
                "tok = sys.stdin.readline().strip()\n"
                "fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\n"
                "with os.fdopen(fd, 'w', encoding='utf-8') as f:\n"
                "    f.write(tok)\n"
            )
            self._exec(["python3", "-c", tok_py, self.remote_dir],
                       stdin_bytes=(gh_token + "\n").encode("utf-8"), timeout=20)
        lang_code = "en" if str(lang or "").lower().startswith("en") else "ru"
        qdir = shlex.quote(self.remote_dir)
        run_sh = (
            "set -e\n"
            "export DEBIAN_FRONTEND=noninteractive\n"
            "if [ -f %s/gh_token ]; then export GH_TOKEN=\"$(cat %s/gh_token)\"; rm -f %s/gh_token; fi\n"
            "TERM=xterm KASKAD_LANG=%s KASKAD_NONINTERACTIVE=1 bash %s/install.sh --migrate-target </dev/null\n"
            "unset GH_TOKEN\n"
            "test -x /opt/kaskad/bin/kaskadctl\n"
            "/opt/kaskad/bin/kaskadctl status --json >/dev/null 2>&1 || true\n"
        ) % (qdir, qdir, qdir, lang_code, qdir)
        rc, out = self._exec(["bash", "-c", run_sh], timeout=900, tries=())
        for ln in out.decode("utf-8", "replace").splitlines()[-15:]:
            clean = scrub_text(ln, (gh_token,))
            if clean.strip():
                self._log(clean)
        if rc != 0:
            raise KaskadError(tr("backup.mig.err.install_failed",
                                 why=scrub_text(out.decode("utf-8", "replace"), (gh_token,))[-200:] or ("rc=%d" % rc)))
        return {"ok": True}

    def transfer_and_restore(self, kbk_text, kbk_sha256, kbk_mac, kbk_pw_buf):
        kbk_remote = self.remote_dir + "/bundle.kbk"
        put_py = (
            "import hashlib, os, sys\n"
            "d, dst, want = sys.argv[1], sys.argv[2], sys.argv[3]\n"
            "os.makedirs(d, 0o700, exist_ok=True)\n"
            "os.chmod(d, 0o700)\n"
            "raw = sys.stdin.buffer.read()\n"
            "text = raw.decode('utf-8')\n"
            "if hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest() != want:\n"
            "    raise SystemExit('sha256_mismatch')\n"
            "fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\n"
            "with os.fdopen(fd, 'w', encoding='utf-8') as f:\n"
            "    f.write(text)\n"
        )
        rc, out = self._exec(["python3", "-c", put_py, self.remote_dir, kbk_remote, kbk_sha256],
                             stdin_bytes=kbk_text.encode("utf-8"), timeout=300)
        if rc != 0:
            raise KaskadError(tr("backup.mig.err.transfer_failed",
                                 why=scrub_text(out.decode("utf-8", "replace"))[:180] or "upload"))
        pw_bytes = kbk_pw_buf.as_bytes() + b"\n"
        try:
            rc, out = self._exec(["python3", "-c", _REMOTE_RESTORE_PY, kbk_remote, kbk_sha256, kbk_mac],
                                 stdin_bytes=pw_bytes, timeout=600, tries=())
        finally:
            pw_bytes = b""
        if rc != 0:
            msg = scrub_text(out.decode("utf-8", "replace"), (kbk_pw_buf,))[-200:] or ("rc=%d" % rc)
            if "hmac_mismatch" in msg or "sha256_mismatch" in msg:
                raise KaskadError(tr("backup.mig.err.transfer_failed", why=msg))
            raise KaskadError(tr("backup.mig.err.restore_failed", why=msg))
        return _verified_response(rc, out, "backup.mig.err.restore_failed")

    def sync_ip_and_tls(self, new_ip, old_ip=""):
        rc, out = self._exec(["python3", "-c", _REMOTE_IPCERT_PY, new_ip, old_ip or ""], timeout=180, tries=())
        if rc != 0:
            raise KaskadError(tr("backup.mig.err.ipcert_failed",
                                 why=scrub_text(out.decode("utf-8", "replace"))[-200:] or ("rc=%d" % rc)))
        try:
            doc = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise KaskadError(tr("backup.mig.err.ipcert_failed", why="invalid response"))
        if not doc.get("ok"):
            raise KaskadError(tr("backup.mig.err.ipcert_failed", why=scrub_text(doc.get("error") or "panel inactive")))
        return doc

    def verify_target_health(self):
        check = (
            "import json, sys\n"
            "sys.path.insert(0, '/opt/kaskad/lib/current')\n"
            "from kaskad.migrate.ssh_auto import _target_ready\n"
            "print(json.dumps({'ok': _target_ready(json.load(sys.stdin))}))\n"
        )
        rc, out = self._exec(["python3", "-c", check], stdin_bytes=json.dumps(self.health).encode(), timeout=60)
        try:
            return _verified_response(rc, out, "backup.mig.err.ipcert_failed")["ok"]
        except KaskadError:
            return False

    def finalize_target(self, docker_user_ips=None):
        body = json.dumps({"docker_user_ips": docker_user_ips, "nodes": self.expected_nodes,
                           "start_bot": self.start_bot}).encode("utf-8")
        rc, out = self._exec(["python3", "-c", _REMOTE_FINALIZE_PY], stdin_bytes=body, timeout=60, tries=())
        return _verified_response(rc, out, "backup.mig.err.finalize_failed")

    def rollback_target(self):
        """Best-effort stop of unfinished target services on cancel/failure so old gateway keeps full control."""
        if self._sess is None:
            return False
        rb_sh = (
            "rc=0\n"
            "for unit in kaskad-bot.service kaskad-panel.service; do "
            "if systemctl cat $unit >/dev/null 2>&1; then "
            "systemctl disable --now $unit >/dev/null 2>&1 || rc=1; fi; done\n"
            "if [ -x /opt/kaskad/bin/kaskadctl ]; then "
            "/opt/kaskad/bin/kaskadctl gw disable >/dev/null 2>&1 || rc=1; "
            "if /opt/kaskad/bin/kaskadctl backup undo --json >/dev/null 2>&1; then "
            "/opt/kaskad/bin/kaskadctl backup undo --yes >/dev/null 2>&1 || rc=1; fi; fi\n"
            "rm -rf -- %s >/dev/null 2>&1 || rc=1\n"
            "exit $rc\n"
        ) % shlex.quote(self.remote_dir)
        try:
            rc, _, _ = self._sess.once(["bash", "-c", rb_sh], timeout=240)
            self.services_stopped = rc == 0
        except Exception:
            self.services_stopped = False
        # A package installation and local recovery snapshots cannot be undone by stopping units.
        return False

    def _remove_remote_key(self, session):
        cleanup_py = (
            "import os, shutil, sys\n"
            "tag, rdir = sys.argv[1], sys.argv[2]\n"
            "p = '/root/.ssh/authorized_keys'\n"
            "if os.path.isfile(p):\n"
            "    lines = [l for l in open(p, encoding='utf-8', errors='replace').read().splitlines()"
            " if not l.strip().endswith(' ' + tag)]\n"
            "    tmp = p + '.kaskad-clean.tmp'\n"
            "    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\n"
            "    with os.fdopen(fd, 'w', encoding='utf-8') as f:\n"
            "        f.write(('\\n'.join(lines) + '\\n') if lines else '')\n"
            "    os.replace(tmp, p)\n"
            "if os.path.isdir(rdir): shutil.rmtree(rdir)\n"
        )
        try:
            rc, _, _ = session.once(["python3", "-c", cleanup_py, self.key_tag, self.remote_dir], timeout=15)
            return rc == 0
        except Exception:
            return False

    def close(self):
        ok = not self._cleanup_failed
        if self._sess is not None and self._key_installed:
            ok = self._remove_remote_key(self._sess)
            self._key_installed = False
        if self._sess is not None:
            self._sess.close()
            self._sess = None
        shutil.rmtree(self.workdir, ignore_errors=True)
        if getattr(self, "sockdir", None) and self.sockdir != self.workdir:
            shutil.rmtree(self.sockdir, ignore_errors=True)
        return ok


# ── Live 4-Stage Pipeline Manager ───────────────────────────────────────────

def _verified_response(rc, out, error_key):
    try:
        doc = json.loads(out.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        doc = None
    if rc != 0 or not isinstance(doc, dict) or doc.get("ok") is not True:
        raise KaskadError(tr(error_key, why="rc=%d" % rc if rc else "invalid response"))
    return doc


def _sync_confirmed(allow, nodes, error_key="backup.mig.err.nodes_failed"):
    """A successful batch can still have skipped a busy or unavailable locked node."""
    result = manage.sync_all_docker_user(allow)
    expected = {n["id"] for n in nodes}
    done = {x.get("node") for x in result.get("synced", []) if isinstance(x, dict) and x.get("enabled") is not False}
    if not result.get("ok") or result.get("failed") or expected - done:
        errs = ["%s (%s)" % (f.get("id"), f.get("code") or f.get("reason"))
                for f in (result.get("failed") or []) + (result.get("skipped") or []) if f.get("id") in expected]
        raise KaskadError(tr(error_key, why=", ".join(errs or sorted(expected - done)) or "sync_all_docker_user"))
    return expected


def _locked_nodes_list():
    """Return managed exit nodes with ``docker_user_lock=True`` for Stage 4 display & sync."""
    if not nstore.exists():
        return []
    out = []
    for n in nstore.load().get("nodes") or []:
        if isinstance(n, dict) and n.get("docker_user_lock") is True:
            name, _tags = nstore.label_of(n)
            out.append({"id": n["id"], "host": n.get("host") or n["id"], "label": name or n.get("host") or n["id"]})
    return out


def _subscription_ready(token, device=False):
    """Exercise the actual local listener. No redirect, proxy, credential in argv or error body in logs."""
    from ..panel import conf, userpage
    if not userpage.valid_token(token):
        return False
    conn = http.client.HTTPConnection(conf.LOCAL_HOST, conf.LOCAL_PORT, timeout=5)
    try:
        path = ("/p/d/" if device else "/p/") + token + "/sub"
        conn.request("GET", path, headers={"User-Agent": "Kaskad-Migration"})
        response = conn.getresponse()
        if response.status != 200 or response.getheader("Content-Type", "").split(";")[0] != "text/plain":
            return False
        data = response.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            return False
        return bool(base64.b64decode(data.strip(), validate=True).strip())
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def _required_health():
    """Remember one working user and device subscription, by id only, plus the source panel and gateway modes."""
    from ..gw import model
    from ..panel import conf, userpage
    cfg = conf.load()
    health = {"gateway": model.enabled(state.load()), "public": cfg["public"]["on"], "proxy": cfg["proxy"]["on"]}
    for key, tokens in (("user", userpage._stored_sub_tokens()), ("device", userpage._stored_dev_sub_tokens())):
        deadline = time.monotonic() + 15
        for owner, token in sorted(tokens.items()):
            if time.monotonic() >= deadline:
                raise KaskadError(tr("backup.mig.err.health_source"))
            if _subscription_ready(token, device=key == "device"):
                health[key] = owner
                break
    return health


def _target_ready(required):
    from ..gw import model, sys as gsys
    from ..panel import conf, userpage
    runner = sysrun.default_runner()
    if not state.exists() or not gsys.unit_active(runner, conf.UNIT):
        return False
    if required.get("gateway"):
        if not os.path.isfile(paths.secrets_file()):
            return False
        from ..gw import collect
        if not model.enabled(state.load()) or not gsys.unit_active(runner, collect.UNIT):
            return False
    cfg = conf.load()
    if any(required.get(k) and not cfg[k]["on"] for k in ("public", "proxy")):
        return False
    for key, tokens in (("user", userpage._stored_sub_tokens()), ("device", userpage._stored_dev_sub_tokens())):
        if required.get(key) and not _subscription_ready(tokens.get(required[key]), device=key == "device"):
            return False
    return True


def _pause_source_bot(runner, previous):
    from ..gw import sys as gsys
    unit = "kaskad-bot.service"
    if not backup.config_values(util.read_text(paths.config()), backup.BOT_KEYS).get("BOT_TOKEN"):
        return
    previous.update(active=gsys.unit_active(runner, unit), enabled=gsys.unit_enabled(runner, unit))
    if previous["enabled"]:
        gsys.systemd(runner, "disable", unit)
    if previous["active"]:
        gsys.systemd(runner, "stop", unit)
    if not gsys.unit_stopped(runner, unit):
        raise KaskadError(tr("backup.mig.err.source_bot"))


def _resume_source_bot(runner, previous):
    from ..gw import sys as gsys
    unit = "kaskad-bot.service"
    if previous.get("enabled"):
        gsys.systemd(runner, "enable", unit)
    if previous.get("active"):
        gsys.systemd(runner, "start", unit)
        if not gsys.unit_active(runner, unit):
            raise KaskadError(tr("backup.mig.err.resume_bot"))


class SshMigrationManager(object):
    """Singleton-style manager of the active/most-recent SSH Auto-Migration job."""

    def __init__(self, transport_factory=None):
        self._lock = threading.RLock()
        self._cutover_lock = threading.Lock()
        self._transport_factory = transport_factory or OpenSshTransport
        self._job = None
        self._final_allow = None
        self._locked_nodes = []
        self._cancel_ev = threading.Event()
        self._done_ev = threading.Event()
        self._done_ev.set()
        self._logs = []
        self._log_seq = 0
        self._health = {}
        self._dual_allow = None
        self._host_fp = ""
        self._source_bot = {}
        self._bot_runner = None

    @staticmethod
    def _progress_path():
        return paths.P("/var/lib/kaskad/ssh-migration.json")

    def _load_progress(self):
        if self._job is not None:
            return
        path = self._progress_path()
        if not os.path.isfile(path):
            return
        backup._guard_no_symlink(path)
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            job = doc["job"]
            if job["state"] != "completed" or not doc["fp"]:
                raise ValueError()
            self._host_fp = doc["fp"]
            self._locked_nodes = doc["nodes"]
            self._health = doc["health"]
            self._dual_allow = doc["dual"]
            self._final_allow = doc["final"]
            self._job = job
        except (OSError, TypeError, KeyError, ValueError) as exc:
            raise KaskadError(tr("backup.mig.err.progress")) from exc

    def _save_progress(self):
        # No private key, password, subscription token, transfer log or backup data.
        doc = {"job": self._job, "fp": self._host_fp, "nodes": self._locked_nodes,
               "health": self._health, "dual": self._dual_allow, "final": self._final_allow}
        path = self._progress_path()
        backup._guard_no_symlink(path)
        util.atomic_write(path, util.json_text(doc), 0o600)

    def reset(self):
        with self._lock:
            self._job = None
            self._logs = []
            self._log_seq = 0
            self._cancel_ev.clear()
            self._done_ev.set()

    def _append_log(self, stage, text, level="info", secrets_to_redact=()):
        clean = scrub_text(text, secrets_to_redact)
        if not clean.strip():
            return
        for line in clean.splitlines():
            line = line.strip()
            if not line:
                continue
            with self._lock:
                self._log_seq += 1
                self._logs.append({
                    "seq": self._log_seq,
                    "ts": util.now_iso(),
                    "stage": stage,
                    "level": level,
                    "text": line[:400],
                })
                if len(self._logs) > MAX_LOGS:
                    self._logs = self._logs[-MAX_LOGS:]

    def preflight(self, host, port=22, password=None, ssh_key=None, runner=None, self_ips=None):
        """Live SSH preflight check (host/port reachability + optional Ubuntu/root/RAM/disk probe)."""
        pw_buf = SecretBuffer(password) if password else None
        key_buf = SecretBuffer(ssh_key) if ssh_key else None
        transport = None
        try:
            runner = runner or sysrun.default_runner()
            target_ip = validate_target_ip(host, runner=runner, self_ips=self_ips)
            ssh_port = validate_port(port)
            mid = os.urandom(6).hex()
            transport = self._transport_factory(target_ip, ssh_port, mid)
            hk = transport.scan_host(timeout=8)
            if (pw_buf is None or not len(pw_buf)) and (key_buf is None or not len(key_buf)):
                return {
                    "ok": True,
                    "host": target_ip,
                    "port": ssh_port,
                    "ssh_ok": True,
                    "authenticated": False,
                    "fp": hk.get("fp") or "",
                    "key_type": hk.get("type") or "",
                    "hint": tr("backup.mig.preflight.ssh_only", port=ssh_port),
                }
            transport.bootstrap_auth(password_buf=pw_buf, ssh_key_buf=key_buf)
            facts = validate_probe_facts(transport.probe_target())
            return {
                "ok": True,
                "host": target_ip,
                "port": ssh_port,
                "ssh_ok": True,
                "authenticated": True,
                "fp": hk.get("fp") or "",
                "key_type": hk.get("type") or "",
                "os_id": facts["os_id"],
                "os_pretty": facts["os_pretty"],
                "arch": facts["arch"],
                "mem_mb": facts["mem_mb"],
                "disk_free_mb": facts["disk_free_mb"],
                "clean": facts["clean"],
                "hint": tr("backup.mig.preflight.ready", port=ssh_port, os=facts["os_pretty"]),
            }
        finally:
            if pw_buf is not None:
                pw_buf.wipe()
            if key_buf is not None:
                key_buf.wipe()
            if transport is not None and transport.close() is False:
                raise KaskadError(tr("backup.mig.err.cleanup", tag=transport.key_tag))

    def start(self, host, port=22, password=None, ssh_key=None, include_metrics=True, include_ai_memory=True,
              finalize_immediately=False, runner=None, self_ips=None, _sync=False):
        """Start the 4-stage SSH Auto-Migration pipeline."""
        pw_buf = SecretBuffer(password) if password else None
        key_buf = SecretBuffer(ssh_key) if ssh_key else None
        try:
            if isinstance(password, str) and len(password) > PW_MAX_LEN:
                raise KaskadError(tr("backup.mig.err.bad_field", field="password"), code=USAGE)
            if isinstance(ssh_key, str) and len(ssh_key) > SSH_KEY_MAX_LEN:
                raise KaskadError(tr("backup.mig.err.bad_field", field="ssh_key"), code=USAGE)
            if not isinstance(include_metrics, bool):
                raise KaskadError(tr("backup.mig.err.bad_field", field="include_metrics"), code=USAGE)
            if not isinstance(include_ai_memory, bool):
                raise KaskadError(tr("backup.mig.err.bad_field", field="include_ai_memory"), code=USAGE)
            if not isinstance(finalize_immediately, bool):
                raise KaskadError(tr("backup.mig.err.bad_field", field="finalize_immediately"), code=USAGE)
            runner = runner or sysrun.default_runner()
            target_ip = validate_target_ip(host, runner=runner, self_ips=self_ips)
            ssh_port = validate_port(port)
            if (pw_buf is None or not len(pw_buf)) and (key_buf is None or not len(key_buf)):
                raise KaskadError(tr("backup.mig.err.need_secret"), code=USAGE, data={"reason": "need_secret"})

            locked_nodes = _locked_nodes_list()
            st_doc = state.load() if state.exists() else {}
            domain = str(((st_doc.get("site") or {}).get("domain")) or "")
            old_v4, old_v6 = manage.gw_ips_default()
            old_display = (old_v4[0] if old_v4 else (old_v6[0] if old_v6 else backup._here_ip(runner) or ""))
            lang_now = get_lang()

            with self._lock:
                self._load_progress()
                if self._job is not None and (self._job["state"] in ("running", "cancelling") or self._job.get("cutover_pending")):
                    raise ConflictError(tr("backup.mig.err.busy", host=self._job["host"]),
                                        data={"reason": "busy", "host": self._job["host"]})
                mid = os.urandom(8).hex()
                if os.path.exists(self._progress_path()):
                    os.unlink(self._progress_path())
                self._source_bot = {}
                self._bot_runner = runner
                self._dual_allow = None
                self._cancel_ev.clear()
                self._done_ev.clear()
                self._logs = []
                self._log_seq = 0
                self._final_allow = None
                self._locked_nodes = list(locked_nodes)
                self._job = {
                    "id": mid,
                    "state": "running",
                    "stage": "install",
                    "host": target_ip,
                    "port": ssh_port,
                    "old_ip": old_display,
                    "domain": domain,
                    "include_metrics": bool(include_metrics),
                    "include_ai_memory": bool(include_ai_memory),
                    "finalize_immediately": bool(finalize_immediately),
                    "cutover_pending": False,
                    "cutover_finalized_at": "",
                    "nodes_total": len(locked_nodes),
                    "nodes_done": 0,
                    "started_at": util.now_iso(),
                    "finished_at": "",
                    "rolled_back": False,
                    "error": "",
                    "alert": "",
                    "steps": self._initial_steps(target_ip, len(locked_nodes)),
                }

            # Hand ownership of SecretBuffers to the worker thread (caller's finally will not double-hold them).
            worker_pw, pw_buf = pw_buf, None
            worker_key, key_buf = key_buf, None
            if _sync:
                self._run_pipeline(mid, target_ip, ssh_port, worker_pw, worker_key, include_metrics,
                                   include_ai_memory, finalize_immediately, lang_now, runner, locked_nodes,
                                   old_v4, old_v6, old_display, domain)
            else:
                t = threading.Thread(
                    target=bind_lang(self._run_pipeline),
                    args=(mid, target_ip, ssh_port, worker_pw, worker_key, include_metrics,
                          include_ai_memory, finalize_immediately, lang_now, runner, locked_nodes,
                          old_v4, old_v6, old_display, domain),
                    name="kaskad-ssh-migrate-" + mid[:8],
                    daemon=True,
                )
                t.start()
            return self.status()
        finally:
            if pw_buf is not None:
                pw_buf.wipe()
            if key_buf is not None:
                key_buf.wipe()

    def _initial_steps(self, target_ip, nodes_count):
        return [
            {
                "id": "install",
                "num": 1,
                "state": "running",
                "title": tr("backup.mig.step1.title", ver=__version__),
                "detail": tr("backup.mig.step1.run", host=target_ip),
                "badge": tr("backup.mig.badge.run"),
            },
            {
                "id": "transfer",
                "num": 2,
                "state": "pending",
                "title": tr("backup.mig.step2.title"),
                "detail": tr("backup.mig.step2.wait"),
                "badge": tr("backup.mig.badge.wait"),
            },
            {
                "id": "ipcert",
                "num": 3,
                "state": "pending",
                "title": tr("backup.mig.step3.title"),
                "detail": tr("backup.mig.step3.wait"),
                "badge": tr("backup.mig.badge.wait"),
            },
            {
                "id": "nodes",
                "num": 4,
                "state": "pending",
                "title": tr("backup.mig.step4.title", n=nodes_count),
                "detail": tr("backup.mig.step4.wait") if nodes_count else tr("backup.mig.step4.none"),
                "badge": tr("backup.mig.badge.wait"),
            },
        ]

    def _update_step(self, step_id, st_val, detail=None, badge=None):
        with self._lock:
            if not self._job:
                return
            self._job["stage"] = step_id
            for s in self._job["steps"]:
                if s["id"] == step_id:
                    s["state"] = st_val
                    if detail is not None:
                        s["detail"] = scrub_text(detail)
                    if badge is not None:
                        s["badge"] = scrub_text(badge)
                    break

    def _check_cancel(self):
        if self._cancel_ev.is_set():
            raise CancelledError()

    def _run_pipeline(self, mid, target_ip, ssh_port, pw_buf, key_buf, include_metrics, include_ai_memory,
                      finalize_immediately, lang_now, runner, locked_nodes, old_v4, old_v6, old_display, domain):
        transport = None
        kbk_pw_buf = None
        gh_tok = ""
        install_started = False
        nodes_touched = False
        old_allow = {"v4": list(old_v4), "v6": list(old_v6)}
        if not old_allow["v4"] and not old_allow["v6"] and old_display:
            try:
                v4_d, v6_d = manage.parse_gw_ips([old_display])
                old_allow = {"v4": v4_d, "v6": v6_d}
            except KaskadError:
                pass
        current_stage = "install"
        try:
            # ── Stage 1: Install K-3 on target VPS over SSH ─────────────────
            t0 = time.monotonic()
            self._append_log("install", "Connecting to %s:%d and pinning host key" % (target_ip, ssh_port))
            transport = self._transport_factory(
                target_ip, ssh_port, mid,
                log_fn=lambda line: self._append_log(current_stage, line),
            )
            hk = transport.scan_host(timeout=10)
            self._host_fp = hk.get("fp") or ""
            if not self._host_fp:
                raise KaskadError(tr("backup.mig.err.ssh_hostkey", host=target_ip, port=ssh_port))
            transport.expected_nodes = [n["id"] for n in locked_nodes]
            self._append_log("install", "Pinned SSH host key %s (%s)" % (hk.get("fp"), hk.get("type")))
            self._check_cancel()

            transport.bootstrap_auth(password_buf=pw_buf, ssh_key_buf=key_buf)
            self._append_log("install", "One-time Ed25519 migration key installed; initial credential wiped from memory")
            self._check_cancel()

            facts = validate_probe_facts(transport.probe_target())
            self._append_log(
                "install",
                "Verified clean %s (%s) · RAM %d MB · Free disk %d MB"
                % (facts["os_pretty"], facts["arch"], facts["mem_mb"], facts["disk_free_mb"]),
            )
            self._check_cancel()

            self._health = _required_health()
            transport.health = self._health
            bundle = _locate_installer_bundle()
            if not bundle:
                raise KaskadError(tr("backup.mig.err.no_installer"), code=ERROR)
            bundle_sha = hashlib.sha256(bundle).hexdigest()
            gh_tok, _src = ghkey.current()
            self._append_log("install", "Streaming K-3 installer (%s, sha256=%s…)"
                             % (util.human_bytes(len(bundle)), bundle_sha[:12]))
            self._check_cancel()
            install_started = True
            transport.install_k3(bundle, bundle_sha, gh_token=gh_tok, lang=lang_now)
            gh_tok = ""
            self._check_cancel()
            sec_s1 = max(1, int(round(time.monotonic() - t0)))
            self._update_step(
                "install", "done",
                detail=tr("backup.mig.step1.done", host=target_ip, sec=sec_s1),
                badge=tr("backup.mig.badge.done"),
            )
            self._append_log("install", "goKaskad K-3 installed and systemd services verified in %d s" % sec_s1)

            # ── Stage 2: Transfer & Restore Complete .kbk ───────────────────
            current_stage = "transfer"
            self._check_cancel()
            kbk_pw_str = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
            kbk_pw_buf = SecretBuffer(kbk_pw_str)
            try:
                exp = backup.export(
                    runner, kbk_pw_str, parts=backup.PARTS,
                    include_metrics=include_metrics,
                    include_ai_memory=include_ai_memory,
                    include_certs=True,
                )
                ver_local = backup.verify_mac(exp["text"], kbk_pw_str)
            finally:
                kbk_pw_str = ""
            size_h = util.human_bytes(exp["size"])
            self._update_step(
                "transfer", "running",
                detail=tr("backup.mig.step2.run", size=size_h),
                badge=tr("backup.mig.badge.run"),
            )
            self._append_log(
                "transfer",
                "Sealed complete .kbk (%s, HMAC-SHA256=%s…); streaming to target"
                % (size_h, ver_local["mac"][:16]),
            )
            self._check_cancel()
            restored = transport.transfer_and_restore(
                exp["text"], ver_local["sha256"], ver_local["mac"], kbk_pw_buf,
            )
            kbk_pw_buf.wipe()
            if not isinstance(restored, dict) or restored.get("ok") is not True:
                raise KaskadError(tr("backup.mig.err.restore_failed", why="invalid response"))
            expected = (exp.get("summary") or {}).get("exits") or {}
            actual = restored.get("exits") or {}
            if any(expected.get(k) and (k not in actual or actual[k] != expected[k] or
                                        "exits" not in (restored.get("parts") or ()))
                   for k in ("nodes", "ru_keys", "keys", "subs")):
                raise KaskadError(tr("backup.err.exit_mismatch"))
            self._check_cancel()
            for w in (restored.get("warnings") or []):
                self._append_log("transfer", "Warning: %s" % w, level="warn")
            self._update_step(
                "transfer", "done",
                detail=tr("backup.mig.step2.done", size=size_h),
                badge=tr("backup.mig.badge.done"),
            )
            self._append_log("transfer", "Remote HMAC-SHA256 verified and atomic .kbk restore completed")

            # ── Stage 3: Sync Public IP & TLS (ipcert + edgenet) ────────────
            current_stage = "ipcert"
            self._check_cancel()
            self._update_step(
                "ipcert", "running",
                detail=tr("backup.mig.step3.run", host=target_ip),
                badge=tr("backup.mig.badge.run"),
            )
            self._append_log("ipcert", "Running remote ipcert.ops.sync_public_ip(%s)" % target_ip)
            ip_res = transport.sync_ip_and_tls(target_ip, old_ip=old_display)
            self._check_cancel()
            if ip_res.get("cert_warn"):
                self._append_log("ipcert", "IP cert note: %s" % ip_res["cert_warn"], level="warn")
            if not transport.verify_target_health():
                raise KaskadError(tr("backup.mig.err.ipcert_failed", why="target health check failed"))
            self._check_cancel()
            self._update_step(
                "ipcert", "done",
                detail=tr("backup.mig.step3.done", host=target_ip),
                badge=tr("backup.mig.badge.done"),
            )
            self._append_log("ipcert", "Target health checks passed on %s (subscription samples: %d)" %
                             (target_ip, sum(bool(self._health.get(k)) for k in ("user", "device"))))

            # ── Stage 4: Switch Managed Exit Nodes (DOCKER-USER KASKAD-Q41) ─
            current_stage = "nodes"
            self._check_cancel()
            new_candidates = [target_ip]
            if facts.get("addr6") and facts["addr6"] not in new_candidates:
                new_candidates.append(facts["addr6"])
            new_v4, new_v6 = manage.parse_gw_ips(new_candidates)
            final_allow = {"v4": new_v4, "v6": new_v6}
            dual_allow = {
                "v4": list(dict.fromkeys(list(old_allow["v4"]) + list(new_v4))),
                "v6": list(dict.fromkeys(list(old_allow["v6"]) + list(new_v6))),
            }

            total_n = len(locked_nodes)
            if total_n == 0:
                _pause_source_bot(runner, self._source_bot)
                transport.finalize_target(docker_user_ips=final_allow)
                self._update_step(
                    "nodes", "done",
                    detail=tr("backup.mig.step4.none"),
                    badge=tr("backup.mig.badge.done"),
                )
            else:
                self._update_step(
                    "nodes", "running",
                    detail=tr("backup.mig.step4.progress", old=old_display or "—", new=target_ip,
                              nodes=" · ".join(n["label"] for n in locked_nodes)),
                    badge=tr("backup.mig.badge.count", done=0, total=total_n),
                )
                self._append_log("nodes", "Phase 4a: applying zero-downtime dual allowlist [old_ip, new_ip]")
                nodes_touched = True
                done_ids = _sync_confirmed(dual_allow, locked_nodes)
                with self._lock:
                    if self._job:
                        self._job["nodes_done"] = len(done_ids)
                labels_mid = " · ".join(
                    ("%s ✓" % n["label"]) if n["id"] in done_ids else n["label"]
                    for n in locked_nodes
                )
                self._update_step(
                    "nodes", "running",
                    detail=tr("backup.mig.step4.progress", old=old_display or "—", new=target_ip, nodes=labels_mid),
                    badge=tr("backup.mig.badge.count", done=len(done_ids), total=total_n),
                )

                self._check_cancel()
                if not transport.verify_target_health():
                    raise KaskadError(tr("backup.mig.err.nodes_failed", why="target health check failed"))
                self._check_cancel()

                labels_done = " · ".join("%s ✓" % n["label"] for n in locked_nodes)
                has_old_ip = bool(dual_allow != final_allow)
                if finalize_immediately or not has_old_ip:
                    self._append_log("nodes", "Phase 4b: finalizing DOCKER-USER allowlist to [%s]" % target_ip)
                    _sync_confirmed(final_allow, locked_nodes)
                    self._check_cancel()
                    _pause_source_bot(runner, self._source_bot)
                    transport.finalize_target(docker_user_ips=final_allow)
                    with self._lock:
                        if self._job:
                            self._job["nodes_done"] = total_n
                            self._job["cutover_pending"] = False
                            self._job["cutover_finalized_at"] = util.now_iso()
                    self._update_step(
                        "nodes", "done",
                        detail=tr("backup.mig.step4.progress", old=old_display or "—", new=target_ip, nodes=labels_done),
                        badge=tr("backup.mig.badge.done"),
                    )
                    self._append_log("nodes", "Updated DOCKER-USER across %d exit nodes (0 client key re-issuances)" % total_n)
                else:
                    _pause_source_bot(runner, self._source_bot)
                    transport.finalize_target(docker_user_ips=dual_allow)
                    with self._lock:
                        self._dual_allow = dict(dual_allow)
                        self._final_allow = dict(final_allow)
                        self._locked_nodes = list(locked_nodes)
                        if self._job:
                            self._job["nodes_done"] = total_n
                            self._job["cutover_pending"] = True
                    self._update_step(
                        "nodes", "done",
                        detail=tr("backup.mig.step4.dual", old=old_display or "—", new=target_ip, nodes=labels_done),
                        badge=tr("backup.mig.badge.done"),
                    )
                    self._append_log(
                        "nodes",
                        "Dual allowlist [%s, %s] active across %d exit nodes — awaiting DNS cutover finalization"
                        % (old_display or "old", target_ip, total_n),
                    )

            alert_msg = (tr("backup.mig.alert.dns", domain=domain, ip=target_ip)
                         if domain else tr("backup.mig.alert.ip_done", ip=target_ip))
            with self._lock:
                if self._job:
                    self._job["state"] = "completed"
                    self._job["finished_at"] = util.now_iso()
                    self._job["alert"] = alert_msg
                    if self._job["cutover_pending"]:
                        self._save_progress()
            util.log_action("MIGRATE ssh-auto: completed move to %s (exit_nodes=%d)" % (target_ip, total_n))
            from ..notify import webhooks
            try:
                webhooks.emit_lifecycle("migration.done", {"exit_nodes": total_n, "dns_check_required": bool(domain)})
            except Exception:
                self._append_log("nodes", "Unable to send completion notification", level="warn")

        except CancelledError as ce:
            self._rollback_on_abort(current_stage, transport if install_started else None, nodes_touched, old_allow, old_display,
                                    reason_text=str(ce), cancelled=True)
        except Exception as exc:
            err_msg = scrub_text(str(exc) or type(exc).__name__, (pw_buf, key_buf, kbk_pw_buf, gh_tok))
            self._rollback_on_abort(current_stage, transport if install_started else None, nodes_touched, old_allow, old_display,
                                    reason_text=err_msg, cancelled=False)
        finally:
            gh_tok = ""
            for b in (pw_buf, key_buf, kbk_pw_buf):
                if b is not None:
                    b.wipe()
            if transport is not None and transport.close() is False:
                warning = tr("backup.mig.err.cleanup", tag=transport.key_tag)
                self._append_log(current_stage, warning, level="error")
                with self._lock:
                    self._job["rolled_back"] = False
                    self._job["cleanup_warning"] = warning
                    self._job["alert"] = (self._job["alert"] + " " + warning).strip()
                    if self._job["state"] == "rolled_back":
                        self._job["state"] = "failed"
            self._done_ev.set()

    def _rollback_on_abort(self, stage, transport, nodes_touched, old_allow, old_display, reason_text, cancelled):
        rb_ok = True
        if nodes_touched and not (old_allow.get("v4") or old_allow.get("v6")):
            rb_ok = False
        if nodes_touched and (old_allow.get("v4") or old_allow.get("v6")):
            self._append_log("nodes", "Rolling back DOCKER-USER on exit nodes to previous gateway IP", level="warn")
            try:
                _sync_confirmed(old_allow, self._locked_nodes)
            except Exception as rb_err:
                rb_ok = False
                self._append_log("nodes", "Rollback warning: %s" % scrub_text(str(rb_err)), level="error")
        if transport is not None:
            try:
                if transport.rollback_target() is not True:
                    rb_ok = False
            except Exception:
                rb_ok = False
            if not rb_ok:
                reason_text += " " + tr("backup.mig.alert.leftovers")
        if self._source_bot:
            try:
                _resume_source_bot(self._bot_runner, self._source_bot)
            except Exception:
                rb_ok = False
                reason_text += " " + tr("backup.mig.err.resume_bot")
        if not rb_ok:
            reason_text = tr("backup.mig.alert.rollback_incomplete") + " " + reason_text
            cancelled = False

        badge_key = "backup.mig.badge.rolled_back" if cancelled else "backup.mig.badge.fail"
        step_state = "rolled_back" if cancelled else "failed"
        self._update_step(stage, step_state, detail=reason_text, badge=tr(badge_key))
        self._append_log(stage, reason_text, level="warn" if cancelled else "error")

        with self._lock:
            if self._job:
                self._job["state"] = "rolled_back" if cancelled else "failed"
                self._job["rolled_back"] = rb_ok
                self._job["cutover_pending"] = False
                self._job["error"] = scrub_text(reason_text)
                self._job["finished_at"] = util.now_iso()
                self._job["alert"] = (
                    tr("backup.mig.alert.rolled_back", old=old_display or "—")
                    if cancelled else scrub_text(reason_text)
                )
        util.log_action("MIGRATE ssh-auto: %s at stage=%s (%s)"
                        % ("rolled_back" if cancelled else "failed", stage, scrub_text(reason_text)[:160]))

    def finalize_cutover(self, password=None, ssh_key=None):
        with self._cutover_lock:
            return self._finalize_cutover(password, ssh_key)

    def _finalize_cutover(self, password, ssh_key):
        """Re-authenticate against the originally pinned server. Neither login material nor the temporary key persists."""
        with self._lock:
            self._load_progress()
            if self._job is None or self._job.get("state") != "completed":
                raise ConflictError(tr("backup.mig.err.not_completed"), data={"reason": "not_completed"})
            if not self._job.get("cutover_pending"):
                return self.status()
            target_ip = self._job["host"]
            port = self._job["port"]
            old_display = self._job.get("old_ip") or "—"
            final_allow = dict(self._final_allow or {})
            locked_nodes = list(self._locked_nodes)
        if not password and not ssh_key:
            raise KaskadError(tr("backup.mig.err.need_secret"), code=USAGE)
        if not (final_allow.get("v4") or final_allow.get("v6")) or not self._dual_allow:
            raise KaskadError(tr("backup.mig.err.progress"))
        if {n["id"] for n in locked_nodes} != {n["id"] for n in _locked_nodes_list()}:
            raise KaskadError(tr("backup.mig.err.finalize_failed", why="exit nodes changed"))
        pw_buf, key_buf = SecretBuffer(password), SecretBuffer(ssh_key)
        transport = None
        try:
            transport = self._transport_factory(target_ip, port, os.urandom(8).hex())
            hk = transport.scan_host(timeout=10)
            if not self._host_fp or hk.get("fp") != self._host_fp:
                raise KaskadError(tr("backup.mig.err.ssh_hostkey", host=target_ip, port=port))
            transport.bootstrap_auth(password_buf=pw_buf, ssh_key_buf=key_buf)
            transport.health = self._health
            transport.expected_nodes = [n["id"] for n in locked_nodes]
            transport.start_bot = False
            if not transport.verify_target_health():
                raise KaskadError(tr("backup.mig.err.health"))
            self._append_log("nodes", "Finalizing DOCKER-USER allowlist on exit nodes to [%s]" % target_ip)
            try:
                _sync_confirmed(final_allow, locked_nodes, "backup.mig.err.finalize_failed")
                transport.finalize_target(docker_user_ips=final_allow)
            except Exception:
                incomplete = False
                try:
                    _sync_confirmed(self._dual_allow, locked_nodes)
                except Exception:
                    incomplete = True
                try:
                    transport.finalize_target(docker_user_ips=self._dual_allow)
                except Exception:
                    incomplete = True
                if incomplete:
                    raise KaskadError(tr("backup.mig.alert.rollback_incomplete"))
                raise
        finally:
            pw_buf.wipe()
            key_buf.wipe()
            if transport is not None and transport.close() is False:
                raise KaskadError(tr("backup.mig.err.cleanup", tag=transport.key_tag))

        labels_done = " · ".join("%s ✓" % n["label"] for n in locked_nodes)
        if labels_done:
            self._update_step(
                "nodes", "done",
                detail=tr("backup.mig.step4.progress", old=old_display, new=target_ip, nodes=labels_done),
                badge=tr("backup.mig.badge.done"),
            )
        with self._lock:
            if self._job:
                self._job["cutover_pending"] = False
                self._job["cutover_finalized_at"] = util.now_iso()
                self._job["alert"] = tr("backup.mig.alert.finalized", ip=target_ip)
                try:
                    self._save_progress()
                except Exception:
                    self._job["cutover_pending"] = True
                    self._job["cutover_finalized_at"] = ""
                    raise KaskadError(tr("backup.mig.err.progress"))
        self._append_log("nodes", "Removed old gateway IP from DOCKER-USER across %d exit nodes" % len(locked_nodes))
        util.log_action("MIGRATE ssh-auto: finalized DOCKER-USER cutover to %s" % target_ip)
        return self.status()

    def cancel(self, wait_timeout=15.0):
        """Signal cancellation & rollback of the active SSH Auto-Migration job."""
        with self._lock:
            if self._job is None or self._job["state"] not in ("running", "cancelling"):
                raise ConflictError(tr("backup.mig.err.not_running"), data={"reason": "not_running"})
            self._job["state"] = "cancelling"
            self._cancel_ev.set()
        if wait_timeout and wait_timeout > 0:
            self._done_ev.wait(timeout=float(wait_timeout))
        return self.status()

    def wait(self, timeout=30.0):
        """Wait for the active background worker to settle (used by tests and CLI)."""
        self._done_ev.wait(timeout=timeout)
        return self.status()

    def status(self):
        """Return scrubbed, JSON-safe snapshot of the current/last migration job."""
        with self._lock:
            self._load_progress()
            if self._job is None:
                st_doc = state.load() if state.exists() else {}
                domain = str(((st_doc.get("site") or {}).get("domain")) or "")
                return {
                    "ok": True,
                    "active": False,
                    "state": "idle",
                    "domain": domain,
                    "nodes_total": len(_locked_nodes_list()),
                    "job": None,
                }
            job_copy = json.loads(json.dumps(self._job))
            return {
                "ok": True,
                "active": job_copy["state"] in ("running", "cancelling"),
                "state": job_copy["state"],
                "domain": job_copy["domain"],
                "nodes_total": job_copy["nodes_total"],
                "job": job_copy,
            }

    def logs(self, since=0, limit=200):
        """Return scrubbed SSH migration log entries after ``since``."""
        try:
            since_n = max(0, int(since or 0))
        except (ValueError, TypeError):
            since_n = 0
        try:
            lim_n = max(1, min(MAX_LOGS, int(limit or 200)))
        except (ValueError, TypeError):
            lim_n = 200
        with self._lock:
            items = [dict(x) for x in self._logs if x["seq"] > since_n][-lim_n:]
            last_seq = self._log_seq
            st_name = self._job["state"] if self._job else "idle"
        return {
            "ok": True,
            "state": st_name,
            "next_seq": last_seq,
            "lines": items,
        }


MANAGER = SshMigrationManager()
