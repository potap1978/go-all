"""TrustTunnel inbound (``tt``, SPEC-TT §4): ``trusttunnel_endpoint`` of AdGuard (the pinned server 1.1.0 of
gw/ttbin.py) on a port of its own — TCP (HTTP/2) and, by default, UDP (HTTP/3) of the same number. Every connection goes
on to the SOCKS bridge of the gateway xray ``gw-tt`` (127.0.0.1:TT_BRIDGE_PORT, with the login and the password of the
device — step В2), so groups, rules and exits are those of SOCKS5; the server itself has no way out (nft of step В2).

Files. /etc/kaskad is 0700 root — the user of the service cannot read anything under it, so what the server reads
itself lives in /opt/kaskad/gw/tt (as the copies of Hysteria2 and VLESS in /opt/kaskad/gw/tls*):

    /etc/kaskad/gw/tt/                 0700 root
        credentials.toml               0600 root — ``[[client]] username, password``; systemd hands it to the service
                                       (``LoadCredential``), the user of the service never reads the file itself
        ufw.json                       the UFW rules this inbound opened (tunnel.sync_ufw)
    /opt/kaskad/gw/tt/                 0750 root:kaskad-tt
        vpn.toml, hosts.toml           0640 root:kaskad-tt
        tls/cert.pem, tls/key.pem      0640 root:kaskad-tt in tls/ 0750 — the copy of the pair of the node's domain, or
                                       the self-signed one (secrets ``inbound.tt.self.key``/``.crt``)
    /etc/letsencrypt/renewal-hooks/deploy/50-kaskad-tt   0755, only with the domain's certificate:
                                       ``kaskadctl gw tt cert-sync --quiet`` (the CLI reads RENEWED_LINEAGE)

Units: kaskad-gw-tt.service (User=kaskad-tt, ``ExecCondition=+kaskadctl gw tt-ok`` — a version of Kaskad that does not
know TrustTunnel never starts it; a second ExecCondition — no account, no start: ``has_accounts``; StartLimit* — a crash
loop stops, ``START_LIMIT``), kaskad-gw-tt-watch.{service,timer} (every minute ``kaskadctl gw tt watch --quiet``:
the certificate here, the shared 443 of gw/sni443.py — Р-14), the transient kaskad-gw-tt-restart (Р-8: the server reads
its accounts only at the start; a change of the accounts restarts it at most once in RESTART_DELAY seconds).

State ``gateway.inbounds.tt``: ``port`` (tcp and udp — one number, PORT_FIELDS), ``h3`` (True by default: UDP is
listened to and opened only then), ``on443`` (step С3), ``sni_label`` ([a-z0-9]{8}; not
``label`` — that is the owner's label shown, gw/rename.py), ``cert`` ("auto" — the domain's when
the node has one, "self"), ``cert_mode`` (what the config speaks of, written by ``prepare``: the config and the links of
step В3 always name the same certificate), ``self_host`` (``t<10 hex>.invalid``, the name of the self-signed one),
``self_fp`` (its SHA-256, hex), ``ver`` (the pinned version of the server). Secrets: ``dev.<id>.tt.password``
(24 letters and digits of its own — not the device's shared password), ``inbound.tt.self.key``/``.crt``. Nothing secret
goes to argv or to the journal; every string of a TOML file goes through ``ttbin.toml_str``.

The bridge (step В2, §4.6): ``xray_inbounds`` — ``gw-tt``, socks on 127.0.0.1:TT_BRIDGE_PORT with the logins and the
TT passwords of the devices, no sniffing; ``xray_routing`` — the chains ``tt-<login>-…`` of SOCKS5 (``socks5.user_rules``)
and the UDP rule of the bridge (``udp_target``: one path for all the TT devices, else closed); hot as SOCKS5, and its
accounts too: the bridge is replaced whole through the API (gw/xray.py WHOLE, T-3318 С-2), never a restart of xray.
``nft_rules(st)`` — the module function gw/ttnet.py (step Х2) reads: {"out": [gw_out], "out6": [gw_out6]} — the bridge
port only for root and kaskad-tt, the server only to the bridge.

The contract of gw/ttbin.py (step Х2, SPEC-TT §3.3) this module relies on — the module is imported late, so this file
loads without it:
    ttbin.version(which) -> str         the pinned version ("1.1.0" for which="endpoint")
    ttbin.binary_path(which) -> str     /usr/lib/kaskad/tt/<ver>/trusttunnel_endpoint (paths.P; no I/O)
    ttbin.ensure(runner, which) -> str  the binary present and checked (sha256 of the archive, gpgv); downloads only
                                        when it is missing; KaskadError with the reason otherwise
    ttbin.toml_str(value) -> str        a TOML basic string: "…" with \\, " and control characters escaped
"""

import importlib
import importlib.util
import json
import os
import re
import secrets as _random
import ssl

from kaskad import paths, util
from kaskad.errors import KaskadError
from kaskad.gw import model, registry
from kaskad.gw.inbounds import pki, socks5, tunnel
from kaskad.gw.inbounds.base import Inbound, InboundError
from kaskad.i18n import retr, tr, trs

KIND = "tt"
TITLE = "TrustTunnel"
UNIT = "kaskad-gw-tt.service"
USER = "kaskad-tt"                              # the system user of the server (no login, no home)
WHICH = "endpoint"                              # the binary set of gw/ttbin.py
TT_BRIDGE_PORT = 13090                          # the SOCKS bridge of the gateway xray (gw-tt, step В2): 127.0.0.1 only
IDENTITY = "identity.json"                      # link_identity of the last apply (the reason «link», the joint С-5)
BRIDGE_TAG = "gw-tt"                            # its inbound in xray
RULE_PREFIX = "tt-"                             # ruleTag of the per-user chains of the bridge (gw/xray.py hot_plan)
RUN_DIR = "/opt/kaskad/gw/tt"                   # what the server reads itself (/etc/kaskad is 0700 root)
CRED_NAME = "credentials.toml"
CRED_PATH = "/run/credentials/%s/%s" % (UNIT, CRED_NAME)     # where systemd puts the copy (LoadCredential)
CLIENT_LINE = "[[client]]"                      # one account of credentials.toml; none — the server never runs (has_accounts)
GREP = "/bin/grep"                              # the ExecCondition of the accounts (/bin: merged /usr or not)
START_LIMIT = (60, 10)                          # StartLimitIntervalSec, StartLimitBurst: a crash loop stops (R-tt-empty)
MEMORY_HIGH = "320M"                            # soft reclaim margin before MemoryMax under cgroup v2
MEMORY_MAX = "384M"
WATCH_SERVICE = "kaskad-gw-tt-watch.service"
WATCH_TIMER = "kaskad-gw-tt-watch.timer"
RESTART_UNIT = "kaskad-gw-tt-restart"           # transient (systemd-run): the batched restart of Р-8
RESTART_DELAY = 30                              # s: a change of the accounts restarts the server at most this often
HOOK = "/etc/letsencrypt/renewal-hooks/deploy/50-kaskad-tt"
SNI443_FILE = "/etc/kaskad/gw/sni443.json"      # the shared 443 (gw/sni443.py, step С1): the timer serves it too
KEPT_NAME = "tls-kept"                          # /etc/kaskad/gw/tt: the last error of a pair the copy stands in for
WATCH_NOTE = "/etc/kaskad/gw/tt-watch.note"     # the last other trouble the watchdog said once (also without the inbound)
DOWN_KEY = "tt_down"                            # gateway.tt_down = {"at": ts}: «TrustTunnel снят» (kaskadctl gw tt-down)
SELF_KEY = "inbound.tt.self.key"
SELF_CRT = "inbound.tt.self.crt"
PW_LEN = 24
CERT_PREFS = ("auto", "self")
CERT_MODES = ("domain", "self")
HTTP2_CONNS = 16                                # default_max_http2_conns_per_client: the client opens 8 h2 connections
TCP_TIMEOUT = 3600                              # tcp_connections_timeout_secs (the stand checks it, Г-7)
# what tt-down / purge take away besides the inbound (SPEC-TT §3.6): the sidecars of the exits (step Х2), the shared 443
TTC_TEMPLATE = "kaskad-gw-ttc@.service"
TTC_USER = "kaskad-ttc"
SNI_USER = "kaskad-sni"
SNI_RUN = "/run/kaskad-sni"                    # the runtime directory of the sorter of 443 (its tmpfiles.d line)
SNI_TMPFILES = "/etc/tmpfiles.d/kaskad-sni.conf"
PURGE_DIRS = ("/usr/lib/kaskad/tt", "/etc/kaskad/gw/tt", "/etc/kaskad/gw/ttc", "/etc/kaskad/gw/sni", RUN_DIR, SNI_RUN)
NOLOGIN = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false")

ADDR_MAX = 8                                    # addresses in one link (the parser of the exits takes ≤ 8 too)
# Р-6: DoH by TCP through the bridge, by the user's path. 13.11 (coordinator; a deviation of Р-6, SPEC-TT Р-6а): plain
# DNS over TCP to 1.1.1.1:53 is an upstream too — an exit that is another Kaskad with «Торрент-трекеры и раздачи» on
# drops DoH of the public resolvers (rules/apply.py nft_dns_guard) and answers any :53 by its dnsmasq; TCP, as the UDP
# of the bridge may be closed (``udp_target``). The client (DnsLibs) has no ordered failover: it asks the upstreams in
# parallel and takes them by an RTT-weighted random choice, so the order here is not a priority; a dropped DoH never
# answers, the :53 one does. Every other device already asks 1.1.1.1:53 in plain through the exit (gw/xray.py dns-in).
DNS_UPSTREAMS = ("https://1.1.1.1/dns-query", "tcp://1.1.1.1:53", "https://8.8.8.8/dns-query")
TUN_ROUTES = ("0.0.0.0/0", "2000::/3")          # [listener.tun] included_routes of the CLI by default
CONSOLE_PLATFORMS = ("windows", "macos", "linux", "other")     # the file of the console program goes to computers

_LABEL = re.compile(r"^[a-z0-9]{8}$")
_SELF_HOST = re.compile(r"^t[0-9a-f]{10}\.invalid$")
_LABEL_ABC = "abcdefghijklmnopqrstuvwxyz0123456789"

_chown = os.chown                               # tests patch these (no group kaskad-tt on a test machine)


def _getgrnam(name):
    import grp
    return grp.getgrnam(name)


def _getpwnam(name):
    import pwd
    return pwd.getpwnam(name)


def ttbin():
    """gw/ttbin.py (step Х2). InboundError when this build has no loader of the TrustTunnel binaries."""
    try:
        return importlib.import_module("kaskad.gw.ttbin")
    except ModuleNotFoundError as e:
        if e.name != "kaskad.gw.ttbin":
            raise
        raise InboundError(tr("gw_in_tt.err.no_loader"))


def has_loader():
    try:
        return importlib.util.find_spec("kaskad.gw.ttbin") is not None
    except (ImportError, ValueError):
        return False


def toml_str(value):
    return ttbin().toml_str(str(value))


# ── names ──────────────────────────────────────────────────────────────────

def etc_dir(*parts):
    return os.path.join(tunnel.kind_dir(KIND), *parts)


def run_dir(*parts):
    return os.path.join(paths.P(RUN_DIR), *parts)


def has_accounts(path=None):
    """credentials.toml names at least one account (a line ``[[client]]`` — ``credentials_text`` writes them so). The
    server of 1.1.0 never runs without one (R-tt-empty-2026-11-04): ``deserialize_clients`` (lib/src/settings.rs)
    takes only an array of tables — an empty file and ``client = []`` alike are «Not an array of clients» (exit 101,
    a crash loop under Restart=always); were the list empty, ``Settings::validate`` refuses it on a public address and
    lets anyone in on 127.0.0.1 (the address «на 443» without HTTP/3). So the inbound without accounts waits for its
    first device: ``apply`` keeps the unit stopped, the ExecCondition of the unit (the same line, ``grep -qxF``) skips
    any other start — the boot, ``systemctl restart``, the queued restart."""
    text = util.read_text(path or etc_dir(CRED_NAME)) or ""
    return CLIENT_LINE in text.splitlines()


def reset_limit(runner):
    """``systemctl reset-failed`` of the server: it flushes the counter of the starts (and the failed state), so the
    limit of the crash loops (``START_LIMIT``) never refuses a start or a restart of an apply — the first device, a
    repair, a new port. A unit systemd does not know yet — no error."""
    runner.run(["systemctl", "reset-failed", UNIT])


def start_unit(runner, title):
    """``tunnel.run_unit`` of the server, ``reset_limit`` first when it does not run. -> True if started."""
    if not tunnel.is_active(runner, UNIT):
        reset_limit(runner)
    return tunnel.run_unit(runner, UNIT, title)


def tls_files():
    return run_dir("tls", "cert.pem"), run_dir("tls", "key.pem")


def hook_path():
    return paths.P(HOOK)


def gid():
    """The group of the server, None while there is no such group (a test machine, before ``install``)."""
    try:
        return int(_getgrnam(USER).gr_gid)
    except (KeyError, TypeError, ValueError, AttributeError, ImportError):
        return None


def uid():
    try:
        return int(_getpwnam(USER).pw_uid)
    except (KeyError, TypeError, ValueError, AttributeError, ImportError):
        return None


def ensure_user(runner):
    """The system user ``kaskad-tt`` (no home, no shell, its own group); created if missing. -> its uid."""
    have = uid()
    if have is not None:
        return have
    shell = next((s for s in NOLOGIN if os.path.exists(s)), NOLOGIN[0])
    group = ["-g", USER] if gid() is not None else ["--user-group"]     # a group left behind: useradd -U would fail
    res = runner.run(["useradd", "--system"] + group + ["--no-create-home", "--home-dir", "/nonexistent",
                                                        "--shell", shell, USER])
    have = uid()
    if have is None:
        raise InboundError(tr("gw_in_tt.err.user", user=USER,
                              error=util.redact((res.err or res.out or tr("gw_in.rc", rc=res.rc)).strip()[:200])))
    tunnel.log_tr(KIND, "gw_in_tt.log.user", user=USER, uid=have)
    return have


def _put(path, data, mode, group):
    """``data`` into ``path`` atomically when it differs; the owner (root:``group``) and the mode — every time (a copy
    made by hand too). -> changed."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    try:
        with open(path, "rb") as f:
            same = f.read() == data
    except OSError:
        same = False
    if not same:
        util.atomic_write(path, data, mode)
    os.chmod(path, mode)
    if group is not None:
        _chown(path, 0, group)
    return not same


def _shared_dir(path, group):
    """A directory the server reads: 0750 root:kaskad-tt."""
    util.ensure_dir(path, 0o750)
    os.chmod(path, 0o750)
    if group is not None:
        _chown(path, 0, group)


def ipv6_on():
    """IPv6 is on in the kernel of the machine (``disable_ipv6`` of «all» is 0): the server listens on ``[::]``."""
    try:
        with open(paths.P("/proc/sys/net/ipv6/conf/all/disable_ipv6"), encoding="ascii") as f:
            return f.read().strip() == "0"
    except (OSError, ValueError):
        return False


def bridge_busy(runner):
    """REV-3317-TT-V2 З-1 (the joint С-4): who holds 127.0.0.1:TT_BRIDGE_PORT (tcp or udp) besides the gateway xray —
    an inbound of the gateway or another program there and xray would not start at all (every inbound down, not only
    TrustTunnel). -> the words of ``kaskad.conflicts`` or "" (free, held by xray, or the probe failed — xray says it)."""
    from kaskad import conflicts
    for proto in ("tcp", "udp"):
        try:
            got = conflicts.check_many(proto, [TT_BRIDGE_PORT], runner, local=True).get(TT_BRIDGE_PORT) or []
        except Exception:                               # noqa: BLE001 — no ``ss``, no state: not known, not refused
            continue
        for c in got:
            procs = c.get("procs") or []
            if c.get("kind") == "listener" and procs and all("xray" in p for p in procs):
                continue                                # the gateway xray of before: the bridge itself
            return c.get("detail") or str(TT_BRIDGE_PORT)
    return ""


def sni443_on():
    """The shared 443 (gw/sni443.py) is on — the watchdog timer stays for it."""
    try:
        with open(paths.P(SNI443_FILE), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("on") is True


def new_label():
    return "".join(_random.choice(_LABEL_ABC) for _ in range(8))


def new_self_host():
    return "t%s.invalid" % _random.token_hex(5)


def _anchors_itself(cert_pem):
    """``pki.anchors_itself`` of the stored self-signed certificate; an unreadable one — True (nothing to conclude
    from it: it is never replaced on a guess)."""
    try:
        return pki.anchors_itself(cert_pem)
    except Exception:                                   # noqa: BLE001 — the DER walk of a text edited by hand
        return True


def _self_anew(was, now):
    """Two identities of the links (``link_identity``): the same name, another self-signed certificate — the pair made
    anew in the form the TrustTunnel apps take (``_self_pair``: the only way the certificate changes under the same
    name). A domain's certificate, a new name or an unknown one is not that."""
    a, b = str(was.get("cert") or ""), str(now.get("cert") or "")
    return (was.get("hostname") == now.get("hostname") and a.startswith("self:") and b.startswith("self:")
            and len(a) > 5 and len(b) > 5 and a != b)


def fingerprint(cert_pem):
    """SHA-256 of the DER certificate, lower hex without colons (``self_fp``; the pin of step В3)."""
    return pki.sha256_fingerprint(cert_pem).replace(":", "").lower()


def password_key(device_id):
    return "dev.%s.tt.password" % device_id


def _hostport(el, port):
    """«ip:port», «[v6]:port» (ф-6) or «name:port» of an element of gw/give.py; "" — the element has no address."""
    ip = el.get("ip")
    if ip:
        return ("[%s]:%d" % (ip, port)) if ":" in ip else ("%s:%d" % (ip, port))
    name = el.get("name")
    return ("%s:%d" % (name, port)) if name else ""


# ── the certificate of the domain ──────────────────────────────────────────

def domain_ready(st):
    """The domain of the node when its certificate of Let's Encrypt can be handed over (as Hysteria2); else ""."""
    from kaskad.gw.inbounds.hy2 import domain_ready as ready
    return ready(st)


def site_pair():
    from kaskad.site import model as site_model
    return site_model.fullchain_path(), site_model.privkey_path()


def lineage_pair(lineage):
    return os.path.join(lineage, "fullchain.pem"), os.path.join(lineage, "privkey.pem")


def check_pair(chain_path, key_path, domain):
    """The pair is one (the key of this certificate) and the certificate names ``domain`` — the checks of the site's own
    copy (site/consumers.install_copy). -> (chain bytes, key bytes); KaskadError otherwise."""
    from kaskad.site import certinfo
    try:
        with open(chain_path, "rb") as f:
            chain = f.read()
        with open(key_path, "rb") as f:
            key = f.read()
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(chain_path, key_path)
        info = certinfo.parse(chain.decode("ascii", "replace"))
    except (OSError, ssl.SSLError, ValueError) as e:
        raise KaskadError(tr("gw_in_tt.err.pair", path=os.path.dirname(chain_path), error=e))
    if not certinfo.covers(info, domain):
        raise KaskadError(tr("gw_in_tt.err.pair_names", path=os.path.dirname(chain_path), domain=domain))
    return chain, key


def pair_fits(chain_path, key_path, domain):
    try:
        check_pair(chain_path, key_path, domain)
        return True
    except KaskadError:
        return False


def kept_note(text):
    """The error of the pair a copy stands in for (``tls-kept`` next to the configs, 0600): True when ``text`` is new —
    the journal gets it once, not every minute of the watchdog (REV-3317-TT-V1 П-3). "" — the copy is current again."""
    return _once(etc_dir(KEPT_NAME), text)


def watch_note(text):
    """The same «once» for the other troubles of the minute watchdog (``kaskadctl gw tt watch --quiet``): an error of
    the copy that keeps nothing, a failure of the shared 443's check. Next to the directories of the inbounds, not in
    its own: the timer serves the shared 443 without the inbound too (a directory of ``tt`` would count as one)."""
    return _once(paths.P(WATCH_NOTE), text)


def _once(p, text):
    """``text`` against the last one remembered in the file ``p`` (0600): True — new, say it. A note that cannot be
    written is not new (REV-3317-TT-V2 №5): a read-only disk would make every minute «new» otherwise — the line comes
    once the disk is writable again. "" forgets the note."""
    if (util.read_text(p) or "") == text:
        return False
    try:
        if text:
            util.atomic_write(p, text.encode("utf-8"), 0o600)
        elif os.path.lexists(p):
            os.unlink(p)
    except OSError:
        return False
    return bool(text)


# ── «TrustTunnel снят» (kaskadctl gw tt-down, SPEC-TT §3.6, REV-3317-TT-V1 З-6) ─────────────────────────

def down_banned(st):
    """``kaskadctl gw tt-down`` ran and nothing switched TrustTunnel on since: ``gateway.tt_down`` = {"at": ts}. The
    contract of the joint С-6 (gw/exits.py) and of gw/exit_tt.py / gw/ttnet.py (step Х2): while it holds, ``ensure``
    raises no ``kaskad-gw-ttc@`` (the exits of TT are «not ready», their devices ``exit:<id>`` → ``block``), ``pool()``
    gives no outbound of a sidecar, ``ttnet`` draws no exception of TT — every ``gw apply`` and every round of the
    collector would bring them back otherwise."""
    g = st.get("gateway") if isinstance(st, dict) else None
    return isinstance(g, dict) and isinstance(g.get(DOWN_KEY), dict)


def set_down_ban(st, now=None):
    """The ban of ``tt-down`` into the state (the caller holds the lock and saves). False — no gateway part to hold it."""
    g = st.get("gateway") if isinstance(st, dict) else None
    if not isinstance(g, dict):
        return False
    import time
    g[DOWN_KEY] = {"at": int(time.time() if now is None else now)}
    return True


def lift_down_ban(st):
    """Any switching on of TrustTunnel lifts the ban: the inbound wanted again (``apply`` below), a TT exit added or
    switched on (the joint С-6 calls this). -> True when there was one."""
    g = st.get("gateway") if isinstance(st, dict) else None
    return isinstance(g, dict) and g.pop(DOWN_KEY, None) is not None


def hook_text():
    ctl = paths.kaskadctl()
    return "\n".join([
        "#!/bin/sh",
        "# Kaskad 3 gateway: TrustTunnel takes the renewed certificate of the node's domain. Written by kaskadctl.",
        "# certbot runs the hooks of this directory before the deploy hook of the site: the CLI reads the pair of",
        "# RENEWED_LINEAGE itself and only for the lineage of the node's domain.",
        "[ -x %s ] || exit 0" % ctl,
        "exec %s gw tt cert-sync --quiet" % ctl,
        "",
    ])


def sync_hook(want):
    """The deploy hook of certbot is there exactly while the inbound runs on the domain's certificate. -> changed."""
    p = hook_path()
    if not want:
        if os.path.lexists(p):
            try:
                os.unlink(p)
                return True
            except OSError:
                return False
        return False
    d = os.path.dirname(p)
    if not os.path.isdir(d):
        os.makedirs(d, 0o755)
    return _put(p, hook_text(), 0o755, None)


# ── the watchdog timer (Р-14) ──────────────────────────────────────────────

def watch_texts():
    ctl = paths.kaskadctl()
    service = "\n".join([
        "[Unit]",
        "Description=Kaskad 3 gateway: TrustTunnel watchdog (certificate, shared 443)",
        "",
        "[Service]",
        "Type=oneshot",
        "ExecCondition=+%s gw tt-ok" % ctl,
        "ExecStart=%s gw tt watch --quiet" % ctl,
        "",
    ])
    timer = "\n".join([
        "[Unit]",
        "Description=Kaskad 3 gateway: TrustTunnel watchdog, every minute",
        "",
        "[Timer]",
        "OnBootSec=2min",
        "OnUnitActiveSec=1min",
        "AccuracySec=10s",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
    ])
    return {WATCH_SERVICE: service, WATCH_TIMER: timer}


def sync_watch(runner, want):
    """The timer runs while the inbound or the shared 443 does (``want``), and goes with the last of them. -> action."""
    if not want:
        if tunnel.unit_installed(WATCH_TIMER) or tunnel.unit_installed(WATCH_SERVICE):
            tunnel.remove_units(runner, [WATCH_TIMER, WATCH_SERVICE])
            return "removed"
        return "off"
    texts = watch_texts()
    if not all(tunnel.unit_installed(n) for n in texts):
        tunnel.install_units(runner, texts)
    else:
        tunnel.refresh_units(runner, texts)
    return "started" if tunnel.run_unit(runner, WATCH_TIMER, TITLE) else "on"


# ── the batched restart (Р-8) ──────────────────────────────────────────────

def schedule_restart(runner):
    """A restart of the server in RESTART_DELAY s (the accounts are read only at the start, #151): one more change in
    that time joins the queued restart — «already exists» is no error. -> "queued"."""
    runner.run(["systemctl", "reset-failed", RESTART_UNIT + ".timer", RESTART_UNIT + ".service"])
    res = runner.run(["systemd-run", "--collect", "--on-active=%d" % RESTART_DELAY, "--unit", RESTART_UNIT,
                      "systemctl", "restart", UNIT])
    if res.ok or "already exists" in ((res.err or "") + (res.out or "")).lower():
        return "queued"
    raise InboundError(tr("gw_in_tt.err.restart", error=tunnel.cmd_error(res)))


def cancel_restart(runner):
    """A queued restart would start a stopped server again: it goes with the stop."""
    runner.run(["systemctl", "stop", RESTART_UNIT + ".timer"])


def hup(runner):
    """The server re-reads its TLS hosts and their files on SIGHUP — sessions stay (1.1.0, ф-10)."""
    if tunnel.is_active(runner, UNIT):
        runner.run(["systemctl", "kill", "-s", "HUP", UNIT])
        return True
    return False


class TtInbound(Inbound):
    kind = KIND
    engine = "trusttunnel_endpoint"
    title = TITLE
    # the bridge gw-tt is a SOCKS inbound of the gateway xray, «hot» as SOCKS5 (SPEC-stage1-exits §2.4): a route or a pin
    # of a device moves through xray's API; a new or a removed account (a new password) replaces the bridge whole
    # through the API (gw/xray.py WHOLE: ``rmi`` + ``adi`` — ``adu`` on socks is refused, «proxy is not a UserManager»),
    # what a removed one has open goes by ``ss -K`` (``cut_whole_conns``); xray is NOT restarted (T-3318 С-2: the panel
    # behind it on 443 lost its answer). The server re-reads its accounts only at its start anyway (Р-8)
    xray_hot = True
    xray_hot_prefix = RULE_PREFIX
    xray_add_user = "inbound"                   # gw/xray.py WHOLE
    xray_inbound_tags = (BRIDGE_TAG,)

    # ── names ──
    def dir(self):
        return etc_dir()

    def path(self, name):
        return etc_dir(name)

    def default_port(self):
        return 0                    # the core draws one free high port for tcp AND udp (ops._choose_ports, PORT_FIELDS)

    def addr_kinds(self, st=None):
        return []                   # no addresses of its own: the bridge of xray carries the device by its login

    def defaults(self, st):
        return {"h3": True, "on443": False, "cert": "auto"}

    # ── settings ──
    def cfg(self, st):
        return tunnel.require_cfg(st, self.kind, self.title)

    def port(self, st):
        return tunnel.port_value(self.cfg(st), "port", 0)

    def h3(self, st):
        """HTTP/3 (UDP of the same port) — on unless switched off (Р-7)."""
        return (tunnel.inbound_cfg(st, self.kind) or {}).get("h3", True) is not False

    def on443_wanted(self, st):
        """The tick «на 443» of the settings (``inbounds.tt.on443``)."""
        return (tunnel.inbound_cfg(st, self.kind) or {}).get("on443") is True

    def on443(self, st):
        """«На 443» in effect (the joint, R-3317-TT-C3 §4 п. 1, 4а): the tick AND the shared 443 on (gw/sni443.py, its
        state file) — with the router off the links, the main host, the listener and UFW are those of the own port
        again by themselves, never a link to a 443 that does not lead here."""
        return self.on443_wanted(st) and sni443_on()

    def cert_pref(self, st):
        v = (tunnel.inbound_cfg(st, self.kind) or {}).get("cert")
        return v if v in CERT_PREFS else "auto"

    def want_mode(self, st):
        """The certificate the inbound should take now (§4.5 «домен и действующий сертификат», REV-3317-TT-V1 З-2): the
        domain's when it may, the node has one and the site's pair fits it (the key of this certificate, the name of the
        domain). A pair of the site that stopped fitting keeps a running «domain» on its copy while the copy itself fits
        — the links do not change for a moment of the site; else (and always for a first switch) the self-signed one."""
        domain = domain_ready(st) if self.cert_pref(st) == "auto" else ""
        if not domain:
            return "self"
        if pair_fits(*site_pair(), domain=domain):
            return "domain"
        return "domain" if self.cert_mode(st) == "domain" and pair_fits(*tls_files(), domain=domain) else "self"

    def cert_mode(self, st):
        """The certificate the config and the links speak of: what ``prepare`` recorded."""
        m = (tunnel.inbound_cfg(st, self.kind) or {}).get("cert_mode")
        return m if m in CERT_MODES else "self"

    def label(self, st):
        """The label of ``<label>.<domain>`` «на 443» — the field ``sni_label`` (``label`` of a record is the owner's
        label shown, gw/rename.py: a rename never moves the main host)."""
        v = (tunnel.inbound_cfg(st, self.kind) or {}).get("sni_label")
        return v if isinstance(v, str) and _LABEL.match(v) else ""

    def hostname(self, st):
        """The main host of hosts.toml — the name the server answers TLS for (SPEC-TT §4.3, §5.4): the domain; «на
        443» with the domain — ``<label>.<domain>`` (the host ``<domain>`` itself is then not there: the SNI-account
        branch of 1.1.0 would take ``<label>`` for a login); without the domain — ``t<10 hex>.invalid``. The tail after
        the first dot of each never equals another main host — the SNI-account branch never fires. Not the
        ``hostname`` of the links (REV-3317-TT-V1 З-3): a client checks the certificate by that one — ``link_host``
        (the domain also «на 443»), the SNI goes in ``custom_sni``."""
        cfg = tunnel.inbound_cfg(st, self.kind) or {}
        if self.cert_mode(st) == "domain":
            domain = domain_ready(st)
            if domain:
                lb = self.label(st)
                return ("%s.%s" % (lb, domain)) if self.on443(st) and lb else domain
        h = cfg.get("self_host")
        return h if isinstance(h, str) and _SELF_HOST.match(h) else ""

    def link_identity(self, st):
        """What the links of the devices carry of the server besides the port and the addresses: a change of it is the
        reason ``link`` of «Ждут новых настроек» (the joint С-5 compares it). No secret."""
        cfg = tunnel.inbound_cfg(st, self.kind) or {}
        return {"hostname": self.hostname(st), "on443": self.on443(st),
                "cert": "domain" if self.cert_mode(st) == "domain" else "self:%s" % (cfg.get("self_fp") or "")}

    def users(self, st):
        """Devices of the inbound with a usable login: [(device, login)] — the first device of a login wins."""
        out, seen = [], set()
        for d in tunnel.devices(st, self.kind):
            lg = tunnel.login(d)
            if lg and lg not in seen:
                seen.add(lg)
                out.append((d, lg))
        return out

    def _number(self, st):
        p = (self.record(st) or {}).get("port")
        return p if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535 else 0

    def ports(self, st):
        """[(proto, port)] the inbound HOLDS: tcp and udp of its one number, HTTP/3 on or off (SPEC-TT §4.2, поправка
        03.11; REV-3317-TT-V1 З-1). The core's checks (``ops._ports_of``: the free port, the conflicts), the ports of
        the gateway (``conflicts.gateway_ports``) and the filter of the chosen addresses (``mip.inbound_ports`` — it
        only closes) see the udp number always: no other inbound takes it, so switching HTTP/3 on never moves the port
        or the link of HTTP/2. What is listened on and open in UFW — ``listen_ports``."""
        p = self._number(st)
        return [("tcp", p), ("udp", p)] if p else []

    def listen_ports(self, st):
        """[(proto, port)] UFW opens: tcp, and udp of the same number only with HTTP/3. «На 443» (``on443``) — the TCP
        port comes from the router on 127.0.0.1 only: not opened (SPEC-TT §5.2: outside only ``P/udp``)."""
        p = self._number(st)
        if not p:
            return []
        return ([] if self.on443(st) else [("tcp", p)]) + ([("udp", p)] if self.h3(st) else [])

    def ports_view(self, st):
        """For people (the «Порты» line, the card): what is listened on — no «/udp» while HTTP/3 is off."""
        p = self._number(st)
        tcp = [("tcp", str(p))] if p and self.on443(st) else []      # «на 443»: still listened on (for the router)
        return tcp + [(proto, str(x)) for proto, x in self.listen_ports(st)]

    def accounts(self, st, sec):
        """[(device, login, password)] the server and the bridge both know: ``users`` with their password made."""
        out = []
        for d, lg in self.users(st):
            pw = tunnel.sget(sec, password_key(d["id"]))
            if pw:
                out.append((d, lg, pw))
        return out

    # ── the bridge of the gateway xray (step В2, SPEC-TT §4.6) ──
    def xray_inbounds(self, st, sec):
        """``gw-tt``: socks on 127.0.0.1:TT_BRIDGE_PORT, the login and the password of each TT device (the server passes
        the device's own, RFC 1929), UDP on (the UDP of the devices: one path for all or closed — ``udp_target``).
        gw/xray.py attaches ``CLIENT_SNIFF`` with ``routeOnly: False`` (Р-5 safe: spoofed SNI overwrites the dialed
        target to ``domain:port`` and ``IPOnDemand`` checks its addresses against ``blocked_ips``). nft keeps the port to the
        server and root (``nft_rules``): xray takes the UDP of SOCKS by the address of the ASSOCIATE, 127.0.0.1 for all."""
        if not tunnel.wanted(st, self.kind):
            return []
        acc = sorted(self.accounts(st, sec), key=lambda a: a[1])
        if not acc:
            return []
        return [{
            "tag": BRIDGE_TAG,
            "listen": "127.0.0.1",
            "port": TT_BRIDGE_PORT,
            "protocol": "socks",
            "settings": {"auth": "password", "udp": True, "accounts": [{"user": lg, "pass": pw} for _, lg, pw in acc]},
        }]

    def xray_routing(self, st, sec, target=None):
        """The chains ``tt-<login>-<hash>-<n>`` of SOCKS5 (``socks5.user_rules``: the wave-3 rules of the user, then its
        route), then the UDP rule of the bridge ``tt-_udp-…``. The block of private addresses, of the node's addresses
        and of localhost stands before them for ``gw-tt`` by itself (gw/xray.py: the tags of the adapters' inbounds are
        its clients)."""
        if not tunnel.wanted(st, self.kind):
            return []
        target = target or socks5.route_target
        users = [(d, lg) for d, lg, _ in sorted(self.accounts(st, sec), key=lambda a: a[1])]
        return socks5.user_rules(st, BRIDGE_TAG, RULE_PREFIX, users, target, lambda: self.udp_target(st, sec, target))

    def udp_target(self, st, sec, target=None):
        """Where the UDP of the TT devices goes (Р-6, §4.6; the rule of SOCKS5 over the TT accounts only): the path all
        of them share, else None — no rule, UDP closed (never «directly» instead of an exit, never the path of somebody
        else); the card and the issuance say so (В3/В4)."""
        if not tunnel.wanted(st, self.kind):
            return None
        acc = sorted(self.accounts(st, sec), key=lambda a: a[1])
        return socks5.shared_target(st, [d for d, _, _ in acc], target or socks5.route_target)

    # ── the links (step В3, SPEC-TT §4.7, §5.4) ──
    def link_host(self, st):
        """``hostname`` of the links — the name the client checks the certificate by (ф-14): the domain while the
        config speaks of its certificate, «на 443» too (REV-3317-TT-V1 З-3: ``<label>.<domain>`` has no certificate of
        its own); else the name of the self-signed one. "" — no name yet (before the first ``prepare``)."""
        if self.cert_mode(st) == "domain":
            domain = domain_ready(st)
            if domain:
                return domain
        h = (tunnel.inbound_cfg(st, self.kind) or {}).get("self_host")
        return h if isinstance(h, str) and _SELF_HOST.match(h) else ""

    def custom_sni(self, st):
        """``custom_sni`` of the links: the main host when it is not ``link_host`` — «на 443» with the domain the SNI
        ``<label>.<domain>`` (the map of the shared 443 sends it to TrustTunnel, the server holds that main host); ""
        otherwise. HTTP/3 takes it too: the server knows no other name."""
        main = self.hostname(st)
        return main if main and main != self.link_host(st) else ""

    def link_port(self, st, proto):
        """The port of a link: HTTP/2 «на 443» — 443 (the shared 443 of gw/sni443.py), else the port of the inbound;
        HTTP/3 — always the inbound's own UDP (UDP 443 stays Hysteria2's)."""
        return 443 if proto == "http2" and self.on443(st) else self.port(st)

    def link_addresses(self, st, device, proto="http2", m=None):
        """``addresses`` of a link (Р-10; the functions of CONTRACT-3317-give, read only): HTTP/2 — the rows «как
        выдача» (``give.lines(…, "main", "tt")``: the address of the giving first; every IPv4 in the mode «all»; a
        pinned IPv6 with the IPv4 of the general rule) and the IPv6 twin (``give.twin``) — the client picks the best by
        a ping; HTTP/3 — only the address for devices, an IPv6 only when it is the source of the IPv6 route (the
        answer of UDP leaves from it — Г-9, as ``route_only`` of Hysteria2 with the mask). IPv6 only while the server
        listens on ``[::]``. Without repeats, at most ADDR_MAX (the twin keeps its place: an IPv6-only network has
        nothing else). -> ["192.0.2.10:P", "[2001:db8::10]:P"]."""
        from kaskad.gw import addresses, give
        p = give.pool(st, m)
        port = self.link_port(st, proto)
        v6 = ipv6_on()

        def addr(el):
            return "" if el is None or (el.get("fam") == 6 and not v6) else _hostport(el, port)
        tw, _ = give.twin(st, m, device, self.kind, p)
        if proto == "http3":
            src6 = addresses.route6_src(m)
            els = [p["host"]]
            tw = tw if tw is not None and src6 and tw.get("ip") == src6 else None
        else:
            els = [el for el, _ in give.lines(st, m, device, "main", self.kind, p)]
        out = []
        for a in (addr(el) for el in els):
            if a and a not in out:
                out.append(a)
        twin = addr(tw)
        if twin and twin not in out:
            out = out[:ADDR_MAX - 1] + [twin]
        if not out:
            raise InboundError(tr("gw_in.err.no_host"))
        return out[:ADDR_MAX]

    def link_fields(self, st, sec, device, proto="http2", m=None):
        """The fields of a link (gw/ttlink.py) of ``device`` — the version 1, «tt://» the server 1.1.0, the CLI 1.1.11
        and the apps 1.2 take. The certificate only for the self-signed one (the domain's — by the system CAs); the
        DNS of the device — DoH by TCP through the bridge, by its user (Р-6). The password is in it in clear text."""
        dev = tunnel.find_device(st, device)
        found = [a for a in self.accounts(st, sec) if a[0].get("id") == dev.get("id")]
        if not found:
            raise InboundError(tr("gw_in.err.not_user_pw", device=tunnel.device_name(dev), title=self.title))
        _, lg, pw = found[0]
        host = self.link_host(st)
        if not host:
            raise InboundError(tr("gw_in_tt.err.no_host"))
        cert = ""
        if self.cert_mode(st) != "domain":
            cert = tunnel.sget(sec, SELF_CRT) or ""
            if not cert:
                raise InboundError(tr("gw_in_tt.err.no_cert"))
        from kaskad.gw import issue_os
        title = "TrustTunnel" if proto == "http2" else "TrustTunnel HTTP/3"
        return {"hostname": host, "addresses": self.link_addresses(st, dev, proto, m),
                "custom_sni": self.custom_sni(st), "has_ipv6": ipv6_on(), "username": lg, "password": pw,
                "skip_verification": False, "certificate": cert, "upstream_protocol": proto, "anti_dpi": False,
                "client_random_prefix": "", "name": issue_os.app_label(title, dev.get("name")),
                "dns_upstreams": list(DNS_UPSTREAMS)}

    def link(self, st, sec, device, proto="http2", m=None):
        from kaskad.gw import ttlink
        return ttlink.encode(self.link_fields(st, sec, device, proto, m))

    def console_toml(self, fields):
        """trusttunnel_client.toml of the console program (CLI 1.1.11) for the same ``fields`` as the link of HTTP/2:
        ``killswitch_enabled = true`` (until the tunnel is up the client would take the system DNS — §4.6),
        ``upstream_protocol`` as a string, the routes of TUN by default (IPv6 into the tunnel too: with ``has_ipv6 =
        false`` the client drops it there instead of letting it by). Every string — ``toml_str``."""
        arr = lambda xs: "[%s]" % ", ".join(toml_str(x) for x in xs)      # noqa: E731
        ep = ["hostname = %s" % toml_str(fields["hostname"]), "addresses = %s" % arr(fields["addresses"])]
        if fields.get("custom_sni"):
            ep.append("custom_sni = %s" % toml_str(fields["custom_sni"]))
        ep += ["has_ipv6 = %s" % ("true" if fields.get("has_ipv6", True) else "false"),
               "username = %s" % toml_str(fields["username"]), "password = %s" % toml_str(fields["password"]),
               "skip_verification = false"]
        if fields.get("certificate"):
            ep.append("certificate = %s" % toml_str(fields["certificate"]))
        ep += ["upstream_protocol = %s" % toml_str(fields.get("upstream_protocol") or "http2"),
               "dns_upstreams = %s" % arr(fields.get("dns_upstreams") or [])]
        return "\n".join(["loglevel = \"info\"", "vpn_mode = \"general\"", "killswitch_enabled = true", "exclusions = []",
                          "", "[endpoint]"] + ep + ["", "[listener.tun]", "included_routes = %s" % arr(TUN_ROUTES), ""])

    def _udp_note(self, st, sec):
        """UDP inside the tunnel (calls, QUIC of the sites — the UDP of the bridge, not HTTP/3 of the transport): one
        path of all the TT devices, else closed (Р-6, ``udp_target``)."""
        return tr("gw_in_tt.udp_on") if self.udp_target(st, sec) is not None else tr("gw_in_tt.udp_mixed")

    def qr_text(self, fields, title):
        """The text of the QR of the link ``fields`` — one part a phone takes from the frame of a computer
        (``qr.scannable``, version ≤ qr.MAX_VERSION): the link itself; too long (a self-signed certificate with the
        IPv6 twin, many addresses, a long name of the device — REV-3317-TT-V3 С-1) — the same link with the first
        address of each family (the twin keeps an IPv6-only network), then with the name of the protocol alone.
        -> (text, cut) — ``cut`` True: the QR holds less than the link; (None, True) — even that is too long (no QR,
        the note of the link says to copy it). The text link stays whole."""
        from kaskad import qr
        from kaskad.gw import issue_os, ttlink
        url = ttlink.encode(fields)
        if qr.scannable(url):
            return url, False
        fams, short = set(), []
        for a in fields["addresses"]:
            fam = 6 if a.startswith("[") else 4
            if fam not in fams:
                fams.add(fam)
                short.append(a)
        for f in (dict(fields, addresses=short), dict(fields, addresses=short, name=issue_os.app_label(title))):
            url = ttlink.encode(f)
            if qr.scannable(url):
                return url, True
        return None, True

    def issue(self, st, sec, device, os=None):
        """The settings of ``device`` (SPEC-TT §4.7): the link «tt://» of HTTP/2 and its QR (one part: ≈ 200 characters
        with the domain, ≈ 900 with the self-signed certificate), for a computer — the file ``trusttunnel-<name>.toml``
        of the console program; with HTTP/3 — the second link and QR «UDP (HTTP/3)». Not in the subscription of /p/
        (no app of subscriptions takes «tt://»). The only place the TT password goes out."""
        from kaskad.gw import addresses, issue_os, ttlink
        dev = tunnel.find_device(st, device)
        m = addresses.load_cache()
        fields = self.link_fields(st, sec, dev, "http2", m)
        url = ttlink.encode(fields)
        p = issue_os.platform_of(dev, os)
        self_cert = bool(fields["certificate"])
        apps = issue_os.tt_apps_note(p)
        notes = ([apps] if apps else []) + [tr("gw_in_tt.link_private"), tr("gw_in_tt.not_in_sub"),
                                            self._udp_note(st, sec), tr("gw_in_tt.ping")]
        if self_cert:
            notes.append(tr("gw_in_tt.self_note"))
        phone = p in ("ios", "android")         # QR first where a camera is (a TV has none — REV-3317-TT-V3 З-2)

        def pair(url, fields, title, link_title, qr_title, notes, qr_notes):
            text, cut = self.qr_text(fields, title)
            if text is None:
                return [tunnel.record("link", link_title, url, None, notes + [tr("gw_in_tt.qr_long")])]
            link = tunnel.record("link", link_title, url, None, notes)
            if cut:                                     # the QR holds less than the link: say so after the first note
                qr_notes = qr_notes[:1] + [tr("gw_in_tt.qr_cut")] + qr_notes[1:]
            qr = tunnel.record("qr", qr_title, [text], None, qr_notes)
            return [qr, link] if phone else [link, qr]

        recs = pair(url, fields, "TrustTunnel", tr("gw_in.rec.link", title=self.title), tr("gw_in_tt.rec.qr"), notes,
                    [tr("gw_in_tt.qr_note")] + ([tr("gw_in_tt.self_note")] if self_cert else []))
        if p in CONSOLE_PLATFORMS:
            recs.append(tunnel.record("conf", tr("gw_in_tt.rec.toml"), self.console_toml(fields),
                                      issue_os.tt_filename(dev), [tr("gw_in_tt.toml_note")]))
        if self.h3(st):
            fields3 = self.link_fields(st, sec, dev, "http3", m)
            recs += pair(ttlink.encode(fields3), fields3, "TrustTunnel HTTP/3", tr("gw_in_tt.rec.link_h3"),
                         tr("gw_in_tt.rec.qr_h3"), [tr("gw_in_tt.h3_note")], [tr("gw_in_tt.h3_note")])
        return tunnel.result(self.kind, recs)

    # ── prepare ──
    def prepare(self, st, sec, runner=None):
        cfg = self.cfg(st)
        done = []
        for k, v in self.defaults(st).items():
            cfg.setdefault(k, v)
        if not self.label(st):
            cfg["sni_label"] = new_label()
        if has_loader():
            ver = ttbin().version(WHICH)
            if cfg.get("ver") != ver:
                cfg["ver"] = ver
        users = self.users(st)
        kept = set(d["id"] for d, _ in users)
        skipped = [d["id"] for d in tunnel.devices(st, self.kind) if d["id"] not in kept]
        if skipped:
            tunnel.log_tr(self.kind, "gw_in_tt.log.skipped", devices=", ".join(skipped))
        for d, _ in users:
            _, new = tunnel.ensure_secret(sec, password_key(d["id"]), PW_LEN)
            if new:
                done.append(trs("gw_in.made.password", device=d["id"]))
        done.extend(self._self_pair(st, sec, runner))
        mode = self.want_mode(st)
        if cfg.get("cert_mode") != mode:
            cfg["cert_mode"] = mode
        return done

    def _self_pair(self, st, sec, runner):
        """The self-signed pair (EC P-256, 10 years) and its name ``t<10 hex>.invalid`` — made once, never again by
        itself: a new one breaks every link given out, only a person asks for it (§4.5, «Ждут новых настроек»).

        One exception (3.3.7.21, stand T-doh-guard §5): the pair of an earlier version carries ``keyUsage =
        digitalSignature`` (``pki.self_signed``), and the TrustTunnel apps and the console client — one verifier,
        BoringSSL with the certificate of the link as its only trust anchor — refuse such a certificate as its own
        anchor: «unable to get local issuer certificate», no link without a domain ever connected them. It is made
        anew once, in the form they take (``pki.self_pinned``), under the SAME name (hosts.toml and the SNI stay). The
        client compares the whole certificate, not the key, so every link given out needs the new one whatever the
        key: ``self_fp`` changes, ``mark_link`` marks the devices («Ждут новых настроек», reason ``link``; also on a
        machine that never applied the inbound — ``_seed_identity``), ``apply`` hands the server the new files
        (SIGHUP). Without a runner the old pair stays until the next apply."""
        cfg = self.cfg(st)
        crt, key = tunnel.sget(sec, SELF_CRT), tunnel.sget(sec, SELF_KEY)
        host = cfg.get("self_host")
        if crt and key and not (isinstance(host, str) and _SELF_HOST.match(host)):
            try:
                cn = pki.subject_cn(crt)
            except Exception:                           # noqa: BLE001 — a broken pair: made anew below
                cn = ""
            if _SELF_HOST.match(cn or ""):
                cfg["self_host"] = host = cn            # a record edited by hand: the name is the certificate's own
            else:
                crt = key = None                        # not ours (no name of ours in it): a new pair
        made = []
        refused = bool(crt and key) and runner is not None and not _anchors_itself(crt)
        if not crt or not key or refused:
            if runner is None:
                return []                               # the next apply (with a runner) makes it
            if refused:
                self._seed_identity(st)                 # before anything changes: what the links given out name
            else:
                host = new_self_host()
            tunnel.ensure_dir(self.dir())
            key, crt = pki.self_pinned(runner, self.dir(), host, host)
            if not _anchors_itself(crt):                # never stored: the next apply would make one more, and one more
                raise InboundError(tr("gw_in_tt.err.cert_form"))
            tunnel.sput(sec, SELF_KEY, key)
            tunnel.sput(sec, SELF_CRT, crt)
            cfg["self_host"] = host
            made.append(trs("gw_in.made.server_cert"))   # the journal says why only when links are marked (mark_link)
        try:
            fp = fingerprint(crt)
        except Exception:                               # noqa: BLE001 — unreadable: no pin rather than no inbound
            fp = ""
        if cfg.get("self_fp") != fp:
            cfg["self_fp"] = fp
        return made

    def _seed_identity(self, st):
        """identity.json of the links as they are now, when there is none — the inbound was never applied on this
        machine (a copy of the settings of an earlier version loaded onto a new server): ``mark_link`` takes a missing
        file for «nothing was given out yet», while the links of the loaded devices do name the certificate that is
        about to be replaced. With the file there it is left alone. Never raises (a line of the journal)."""
        path = self.path(IDENTITY)
        try:
            if util.read_text(path):
                return
            tunnel.ensure_dir(self.dir())
            util.atomic_write(path, json.dumps(self.link_identity(st), sort_keys=True) + "\n", 0o600)
        except (OSError, ValueError) as e:
            util.log_tr("gw_ops.log.reissue_mark", err=e)

    # ── render ──
    def listen_address(self, st):
        """``[::]:P`` while IPv6 is on in the kernel (a dual-stack socket; the stand checks IPv4 on it, Г-10), else
        ``0.0.0.0:P``. The server takes ONE address (ф-8). «На 443» without HTTP/3 — ``127.0.0.1:P``: only the router
        reaches it (R-3317-TT-C3 §4 п. 1); with HTTP/3 UDP P must be public — the TCP of the public addresses is closed
        by UFW and, for the users of the node, by the fence of gw/sni443.py (``fib daddr type local``)."""
        if self.on443(st) and not self.h3(st):
            return "127.0.0.1:%d" % self.port(st)
        return ("[::]:%d" if ipv6_on() else "0.0.0.0:%d") % self.port(st)

    def vpn_text(self, st):
        lines = [
            "# Kaskad 3 gateway: TrustTunnel inbound (trusttunnel_endpoint). Written by kaskadctl, edits are lost.",
            "listen_address = %s" % toml_str(self.listen_address(st)),
            "credentials_file = %s" % toml_str(CRED_PATH),
            "ipv6_available = true",
            "allow_private_network_connections = false",
            "tcp_connections_timeout_secs = %d" % TCP_TIMEOUT,
            "auth_failure_status_code = 407",
            "non_connect_auth_failure_status_code = 404",
            "default_max_http2_conns_per_client = %d" % HTTP2_CONNS,
            "",
            "[listen_protocols.http2]",
            "",
        ]
        if self.h3(st):
            lines += ["[listen_protocols.quic]", ""]
        lines += [
            "[forward_protocol.socks5]",
            "address = %s" % toml_str("127.0.0.1:%d" % TT_BRIDGE_PORT),
            "extended_auth = false",
            "",
        ]
        return "\n".join(lines)

    def hosts_text(self, st):
        host = self.hostname(st)
        if not host:
            raise InboundError(tr("gw_in_tt.err.no_host"))
        crt, key = tls_files()
        return "\n".join([
            "# Kaskad 3 gateway: TrustTunnel TLS host. Written by kaskadctl, edits are lost.",
            "[[main_hosts]]",
            "hostname = %s" % toml_str(host),
            "cert_chain_path = %s" % toml_str(crt),
            "private_key_path = %s" % toml_str(key),
            "",
        ])

    def credentials_text(self, st, sec):
        lines = ["# Kaskad 3 gateway: TrustTunnel accounts. Written by kaskadctl, edits are lost.", ""]
        for d, lg in sorted(self.users(st), key=lambda x: x[1]):
            pw = tunnel.sget(sec, password_key(d["id"]))
            if not pw:
                continue
            lines += [CLIENT_LINE, "username = %s" % toml_str(lg), "password = %s" % toml_str(pw), ""]
        return "\n".join(lines)

    def render(self, st, sec):
        """{path: (text, mode)} — the configs; the owners: /opt/kaskad/gw/tt — root:kaskad-tt, the rest root (apply).
        The certificate files are not here: ``sync_tls`` (the domain's copy is read from the site's files)."""
        return {
            run_dir("vpn.toml"): (self.vpn_text(st), 0o640),
            run_dir("hosts.toml"): (self.hosts_text(st), 0o640),
            self.path(CRED_NAME): (self.credentials_text(st, sec), 0o600),
        }

    def tls_source(self, st, sec, lineage=None):
        """(chain bytes, key bytes) the server should hold now: the checked pair of the domain (the site's copy, or the
        lineage of certbot's deploy hook — the hooks of the directory run before the site's own), else the self-signed
        one. KaskadError for a pair that does not fit."""
        if self.cert_mode(st) == "domain":
            domain = domain_ready(st)
            if not domain:
                raise KaskadError(tr("gw_in_tt.err.no_domain"))
            chain_path, key_path = lineage_pair(lineage) if lineage else site_pair()
            return check_pair(chain_path, key_path, domain)
        crt, key = tunnel.sget(sec, SELF_CRT), tunnel.sget(sec, SELF_KEY)
        if not crt or not key:
            raise InboundError(tr("gw_in_tt.err.no_cert"))
        return crt.encode("utf-8"), key.encode("utf-8")

    def sync_tls(self, st, sec, lineage=None):
        """The pair into /opt/kaskad/gw/tt/tls (0640 root:kaskad-tt). -> True when a file changed."""
        return self._sync_tls(st, sec, lineage)[0] == "changed"

    def _sync_tls(self, st, sec, lineage=None):
        """-> ("changed" | "same" | "kept", the error of a kept pair or ""). «kept»: the pair of the domain does not fit,
        and the copy is one of the SAME certificate — it names the domain, its key is its own (REV-3317-TT-V1 З-2: never
        the self-signed copy under the name of the domain); a line of the journal once per text of the error. Nothing to
        keep — InboundError (the server cannot serve what its config names)."""
        crt_path, key_path = tls_files()
        try:
            chain, key = self.tls_source(st, sec, lineage)
        except KaskadError as e:
            domain = domain_ready(st) if self.cert_mode(st) == "domain" else ""
            if domain and pair_fits(crt_path, key_path, domain):
                text = util.redact(str(e))[:300]
                if kept_note(text):
                    tunnel.log_tr(self.kind, "gw_in_tt.log.tls_kept", error=text)
                return "kept", text
            raise InboundError(str(e))
        kept_note("")
        group = gid()
        _shared_dir(run_dir(), group)
        _shared_dir(run_dir("tls"), group)
        changed = _put(key_path, key, 0o640, group)
        changed = _put(crt_path, chain, 0o640, group) or changed
        if changed:
            tunnel.log_tr(self.kind, "gw_in_tt.log.tls_synced", mode=self.cert_mode(st))
        return ("changed" if changed else "same"), ""

    def write(self, files):
        """``render`` onto the disk: /opt/kaskad/gw/tt owned root:kaskad-tt, /etc/kaskad/gw/tt — root. -> changed."""
        group = gid()
        changed = []
        for p in sorted(files):
            text, mode = files[p]
            if p.startswith(run_dir() + os.sep):
                _shared_dir(os.path.dirname(p), group)
                if _put(p, text, mode, group):
                    changed.append(p)
            elif tunnel.write_files({p: (text, mode)}):
                changed.append(p)
        return changed

    def unit_texts(self, runner, st=None):
        tb = ttbin()
        exe = tb.binary_path(WHICH)
        low = st is not None and 0 < self.port(st) < 1024
        text = "\n".join([
            "[Unit]",
            "Description=Kaskad 3 gateway: TrustTunnel inbound (trusttunnel_endpoint %s)" % tb.version(WHICH),
            "After=network-online.target kaskad-net.service",
            "Wants=network-online.target",
            "StartLimitIntervalSec=%d" % START_LIMIT[0],     # a crash loop stops (stand T-3316: 31 starts in 50 s)
            "StartLimitBurst=%d" % START_LIMIT[1],
            "",
            "[Service]",
            "Type=simple",
            "User=%s" % USER,
            "Group=%s" % USER,
            "ExecCondition=+%s gw tt-ok" % paths.kaskadctl(),
            # no account — no start (has_accounts): code 1 (or 2, no file) skips the unit, no failure, no restart
            "ExecCondition=+%s -qxF %s %s" % (GREP, CLIENT_LINE, self.path(CRED_NAME)),
            "ExecStart=%s %s %s" % (exe, run_dir("vpn.toml"), run_dir("hosts.toml")),
            "ExecReload=/bin/kill -HUP $MAINPID",
            "LoadCredential=%s:%s" % (CRED_NAME, self.path(CRED_NAME)),
            "Restart=always",
            "RestartSec=2",
            "MemoryHigh=%s" % MEMORY_HIGH,
            "MemoryMax=%s" % MEMORY_MAX,
            "TasksMax=512",
            "LimitNOFILE=65536",
            "NoNewPrivileges=true",
            "ProtectSystem=strict",
            "ProtectHome=true",
            "PrivateTmp=true",
            "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK",
        ] + (["AmbientCapabilities=CAP_NET_BIND_SERVICE", "CapabilityBoundingSet=CAP_NET_BIND_SERVICE"] if low
             else ["CapabilityBoundingSet="]) + [
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ])
        return {UNIT: text}

    # ── interface of §3 ──
    def requirements(self, runner):
        arch = tunnel.arch(runner)
        loader = has_loader()
        ok = bool(arch) and loader
        why = "" if ok else (tr("gw_in_tt.why.no_loader") if not loader else tr("gw_in_tt.why.arch"))
        busy = bridge_busy(runner) if ok else ""
        if busy:                                        # REV-3317-TT-V2 З-1 (the joint С-4): xray would not start at all
            ok, why = False, tr("gw_in_tt.why.bridge_busy", port=TT_BRIDGE_PORT, what=busy)
        return {"kind": self.kind, "engine": self.engine, "packages": [], "modules": [],
                "ports": [], "supported": ok, "why": why,
                "needs": ["kaskad-gw-xray.service"]}

    def install(self, runner):
        """The user, the pinned binary (downloaded and checked by gw/ttbin.py), the directories and the unit. An action
        of a person: a failure of a moment ago is tried again at once (П-1 REV-3317-TT-X2; ``apply`` waits it out)."""
        ensure_user(runner)
        ttbin().ensure(runner, WHICH, force=True)
        tunnel.ensure_dir(self.dir())
        _shared_dir(run_dir(), gid())
        tunnel.install_units(runner, self.unit_texts(runner))
        tunnel.log_tr(self.kind, "gw_in.log.installed")

    def uninstall(self, runner):
        """The unit, the queued restart, UFW, the configs and the hook go; the timer — unless the shared 443 still runs;
        the binary and the user stay until the full removal (``down(purge=True)``)."""
        cancel_restart(runner)
        tunnel.remove_units(runner, [UNIT])
        sync_watch(runner, sni443_on())
        tunnel.close_ufw(runner, self.dir(), self.kind)
        sync_hook(False)
        tunnel.remove_tree(self.dir())
        tunnel.remove_tree(run_dir())
        tunnel.log_tr(self.kind, "gw_in_tt.log.removed")

    def apply(self, st, sec, runner):
        self.cfg(st)
        prepared = self.prepare(st, sec, runner)
        tunnel.ensure_dir(self.dir())
        if not tunnel.wanted(st, self.kind):
            stopped = tunnel.stop_unit(runner, UNIT)
            if stopped:
                reset_limit(runner)                     # a stopped server leaves no «failed» (systemctl --failed empty)
            cancel_restart(runner)                      # П-2: also when the unit was not running — never a late start
            tunnel.close_ufw(runner, self.dir(), self.kind)
            sync_hook(False)
            sync_watch(runner, sni443_on())
            action = "stopped" if stopped else "off"
            if stopped or prepared:
                self._log(action, [], prepared, 0)
            return {"action": action, "changed": [], "prepared": prepared}
        if not self.port(st):
            raise InboundError(tr("gw_in_tt.err.no_port"))   # a record edited by hand: never «:0» (a random port)
        if lift_down_ban(st):                           # the inbound wanted again: «tt-down» is over (saved by the caller)
            tunnel.log_tr(self.kind, "gw_in_tt.log.ban_lifted")
        ensure_user(runner)
        ttbin().ensure(runner, WHICH)                   # the pinned version of this release (an update moves it)
        old_cred = util.read_text(self.path(CRED_NAME))
        tls_changed = self.sync_tls(st, sec)
        files = self.render(st, sec)
        changed = self.write(files)
        texts = self.unit_texts(runner, st)
        if not tunnel.unit_installed(UNIT):
            tunnel.install_units(runner, texts)
            unit_changed = True
        else:
            old_unit = util.read_text(tunnel.unit_file(UNIT))
            unit_changed = (bool(tunnel.refresh_units(runner, texts))
                            and tunnel.unit_needs_restart(old_unit, texts.get(UNIT)))
        cred_changed = old_cred != files[self.path(CRED_NAME)][0]
        stopped = False
        if not self.accounts(st, sec):                  # has_accounts: the server never runs without one — it waits
            stopped = tunnel.stop_unit(runner, UNIT)    # disabled too: the boot does not start it either
            reset_limit(runner)                         # no «failed» left (the limit hit, the last device revoked):
            cancel_restart(runner)                      # ``status`` needs exactly «inactive»; a queued restart goes too
            action = "idle"
        elif start_unit(runner, self.title):
            action = "started"
        elif unit_changed or run_dir("vpn.toml") in changed or run_dir("hosts.toml") in changed:
            reset_limit(runner)
            tunnel.systemctl(runner, "restart", UNIT)    # port, HTTP/3, the main host: only a restart
            action = "restarted"
        elif cred_changed:
            action = schedule_restart(runner)            # the accounts: one restart for the changes of 30 s
        elif tls_changed:
            action = "reloaded" if hup(runner) else "unchanged"
        else:
            action = "unchanged"
        tunnel.sync_ufw(runner, self.dir(), self.kind, [(p, proto) for proto, p in self.listen_ports(st)])
        sync_hook(self.cert_mode(st) == "domain")
        sync_watch(runner, True)
        self.mark_link(st)
        names = [os.path.basename(p) for p in changed] + (["tls"] if tls_changed else [])
        if names or prepared or stopped or action not in ("unchanged", "off", "idle"):
            self._log(action, names, prepared, len(self.users(st)))
        return {"action": action, "changed": names, "prepared": prepared}

    def mark_link(self, st):
        """«Ждут новых настроек», reason ``link`` (the joint С-5, SPEC-TT §4.8): what the links carry of the server
        besides the port — the main host, «на 443», the certificate (``link_identity``) — is kept in ``identity.json``
        of the inbound; a change since the last apply marks every device of TrustTunnel hard (their links name another
        host, port or certificate). The first apply only writes it. Never raises (a line of the journal)."""
        from kaskad.gw import reissue
        now = self.link_identity(st)
        path = self.path(IDENTITY)
        try:
            was = json.loads(util.read_text(path) or "null")
        except ValueError:
            was = None
        if was == now:
            return False
        ids = [d["id"] for d in tunnel.devices(st, self.kind)]
        try:
            if isinstance(was, dict) and ids:
                reissue.mark(self.kind, ids, ["link"], True, st=st)
            util.atomic_write(path, json.dumps(now, sort_keys=True) + "\n", 0o600)
        except (OSError, ValueError) as e:
            util.log_tr("gw_ops.log.reissue_mark", err=e)
            return False
        marked = isinstance(was, dict) and bool(ids)
        if marked and _self_anew(was, now):
            tunnel.log_tr(self.kind, "gw_in_tt.log.self_reissued")
        return marked

    def _log(self, action, names, prepared, users):
        with util.journal_lang():
            tunnel.log(self.kind, tr("gw_in_tt.log.applied", action=action, users=users,
                                     files=", ".join(names) or tr("gw_in.log.no_changes"),
                                     created=tr("gw_in.log.created", items=", ".join(retr(prepared))) if prepared else ""))

    def status(self, runner, st=None):
        """The one word of «запущен» of ``gw inbound list``, the collector (live.json), the panel and ``tt show``:
        ``running`` — the unit is active; ``idle`` — it waits for its first device as designed, no breakage, no
        «НЕ работает» (REV-tt-empty-2026-11-04 №1): the unit exactly «inactive» (not «activating» — a crash loop,
        not «failed»), no account in credentials.toml (``has_accounts``) AND no TT device in the state (``users``;
        ``st`` — the caller's, else state.json). A device of the state the file lacks (an apply failed before it
        wrote: the binary not downloaded, no pair of the domain) — «НЕ работает», the watchdog repairs it."""
        installed = tunnel.unit_installed(UNIT)
        word = runner.run(["systemctl", "is-active", UNIT]).out.strip() if installed else ""
        running = word == "active"
        port = None
        m = re.search(r'^listen_address = ".*:(\d+)"$', util.read_text(run_dir("vpn.toml")) or "", re.M)
        if m:
            port = int(m.group(1))
        return {"kind": self.kind, "installed": installed, "running": running,
                "idle": bool(word == "inactive" and not has_accounts() and self.no_devices(st)), "port": port,
                "sessions": [], "units": [UNIT]}

    def no_devices(self, st=None):
        """No TT device with a login in the state (``users`` — what ``tt show`` counts as «устройств»). The state
        unreadable — False: «НЕ работает» rather than a breakage hidden as idle."""
        if st is None:
            from kaskad import state
            try:
                st = state.load()
            except (KaskadError, OSError):
                return False
        return not self.users(st)

    # ── the certificate after a renewal (Р-14, §4.5) ──
    def cert_sync(self, runner, st, sec=None, lineage=None):
        """The pair of the domain into the copy of the server and SIGHUP when it changed (sessions stay). Paths (§4.5):
        the minute watchdog (``watch``), certbot's deploy hook of ``renew`` (``lineage`` — RENEWED_LINEAGE: only the
        lineage of the node's domain), every apply. -> {"ok", "action", "skipped"?, "error"?}; a pair refused while the
        copy serves on — ``ok`` False, ``action`` "kept" (the deploy hook fails loudly, П-3)."""
        if not tunnel.wanted(st, self.kind) or not tunnel.unit_installed(UNIT):
            return {"ok": True, "action": "none", "skipped": "off"}
        if self.cert_mode(st) != "domain":
            return {"ok": True, "action": "none", "skipped": "self"}
        domain = domain_ready(st)
        if lineage:
            from kaskad.site import consumers
            if not domain or not consumers.lineage_ours(domain, lineage):
                return {"ok": True, "action": "none", "skipped": "lineage"}
        try:
            got, error = self._sync_tls(st, sec, lineage)
        except InboundError as e:
            return {"ok": False, "action": "none", "error": str(e)}
        if got == "kept":
            return {"ok": False, "action": "kept", "error": error}
        if got == "same":
            return {"ok": True, "action": "same"}
        return {"ok": True, "action": "reloaded" if hup(runner) else "copied"}


def watch(runner, st):
    """One round of the minute watchdog for the inbound (``kaskadctl gw tt watch``): the copy of the domain's pair
    against the live one — a new or extended certificate (``certonly --deploy-hook`` passes the hook directory by)
    reaches the server within a minute. The shared 443 is checked by its own module (gw/sni443.py, the CLI calls it)."""
    ad = registry.get(KIND)
    if ad is None:
        return {"ok": True, "action": "none", "skipped": "no_adapter"}
    return ad.cert_sync(runner, st)


def watch_round(runner, st):
    """The whole round of the timer (``kaskadctl gw tt watch``): the certificate here (``watch``), the shared 443 by
    gw/sni443.py when the module is in the tree (step С2; its ``check(runner)`` -> {"ok", "action", "error"?}). Never
    raises and never fails: the timer runs every minute — a failing unit every minute is the noise П-3 removed
    (REV-3317-TT-V2 №2). What is wrong is said ONCE (``watch_note``): «kept» (the copy serves on), an error of the
    copy, a failure of the check of the 443; the copy taken — every time (a rare event). -> {"ok": True, "cert",
    "sni443", "say": [lines new to say]}."""
    out = {"ok": True, "cert": None, "sni443": None, "say": []}
    trouble = []
    try:
        cert = watch(runner, st)
    except Exception as e:                              # noqa: BLE001 — the timer never fails (an OSError of a copy…)
        cert = {"ok": False, "action": "none", "error": util.redact(str(e))[:300]}
    out["cert"] = cert
    if cert.get("action") in ("reloaded", "copied"):
        out["say"].append(tr("gw_tt_cli.watch.copied"))
    if not cert.get("ok") and cert.get("error"):
        trouble.append(tr("gw_tt_cli.watch.cert_kept" if cert.get("action") == "kept" else "gw_tt_cli.watch.cert_error",
                          error=cert["error"]))
    if importlib.util.find_spec("kaskad.gw.sni443") is not None:
        try:
            sni = importlib.import_module("kaskad.gw.sni443").check(runner)
        except Exception as e:                          # noqa: BLE001 — another step's module: a line, not a crash
            sni = {"ok": False, "action": "none", "error": util.redact(str(e))[:300]}
        out["sni443"] = sni
        if isinstance(sni, dict) and sni.get("ok") is False:
            trouble.append(tr("gw_tt_cli.watch.sni443_error", error=util.redact(str(sni.get("error") or "?"))[:300]))
    note = "; ".join(trouble)
    if watch_note(note):
        out["say"].append(note)
    return out


# ── kaskadctl gw tt show / GET /api/gw/tt, tt-ok, tt-down (step В4, SPEC-TT §6.2, §6.3) ─────────────────

def known():
    """This version of Kaskad runs TrustTunnel: the kind is one of the model's (the joint С-3) and its adapter is
    registered — ``kaskadctl gw tt-ok``, the ``ExecCondition=+`` of the units. A version that does not know it never
    starts them: after a rollback the old kaskadctl has no such command at all (argparse exits 2 — «skip» as well)."""
    return KIND in model.INBOUND_KINDS and registry.get(KIND) is not None


def _cert_doc(ad, st):
    """What the server presents now, no secret: the mode, the domain or the pin of the self-signed one, until when
    (the copy in /opt/kaskad/gw/tt/tls — the file the server reads), the error of a pair the copy stands in for."""
    from kaskad.site import certinfo
    mode = ad.cert_mode(st)
    cfg = tunnel.inbound_cfg(st, KIND) or {}
    doc = {"mode": mode, "pref": ad.cert_pref(st), "domain": domain_ready(st) if mode == "domain" else "",
           "fp": (cfg.get("self_fp") or "") if mode == "self" else "", "until": "", "days_left": None,
           "kept": (util.read_text(etc_dir(KEPT_NAME)) or "").strip() if mode == "domain" else ""}
    try:
        info = certinfo.read(tls_files()[0])
    except Exception:                                   # noqa: BLE001 — not written yet (before the first apply)
        info = None
    if isinstance(info, dict) and info.get("not_after"):
        doc["until"] = info["not_after"]
        doc["days_left"] = certinfo.days_left(info)
    return doc


def show(runner, st=None):
    """``kaskadctl gw tt show [--json]`` and ``GET /api/gw/tt`` — one shape (SPEC-TT §6.2), no secret: no password, no
    link, no key, no file of the server's. The card of the panel (step В4б, pages/tt.js) draws exactly this.

    {"ok", "kind": "tt", "title", "known" (this version runs TT — ``known``), "installed" (a record in state),
     "enabled", "wanted" (installed, enabled and the gateway on), "running" (the unit is active), "idle" (wanted, the
     unit inactive, no device and no account: waits for its first device — ``status``), "unit", "ver",
     "port", "h3", "on443", "ports_view": [{"proto", "port"}], "cert": {"mode": "domain"|"self", "pref": "auto"|"self",
     "domain", "fp", "until" (ISO, "" — no copy yet), "days_left", "kept" (the error of a refused pair, "")},
     "devices" (TT devices with a usable login), "udp": "shared"|"closed"|"none" (one path of all of them / different
     paths: UDP closed / no device), "host443" (``<label>.<domain>`` — the name «на 443» answers by, the window of the
     panel shows it before the switch; "" without the domain or the label), "down": {"at"}|None («tt-down»,
     ``down_banned``), "shared443" (gw/sni443.py on),
     "watch" (the timer is there), "hook" (the deploy hook of certbot), "warnings": [texts], "notes": [texts]}"""
    if st is None:
        from kaskad import state
        st = state.load()
    rec = tunnel.inbound_cfg(st, KIND)
    ad = registry.get(KIND)
    g = st.get("gateway") if isinstance(st.get("gateway"), dict) else {}
    ban = g.get(DOWN_KEY) if isinstance(g.get(DOWN_KEY), dict) else None
    out = {"ok": True, "kind": KIND, "title": TITLE, "known": known(), "installed": rec is not None, "unit": UNIT,
           "down": {"at": ban.get("at")} if ban else None, "shared443": sni443_on(),
           "watch": tunnel.unit_installed(WATCH_TIMER), "hook": os.path.lexists(hook_path()),
           "warnings": [], "notes": []}
    if ban:
        out["warnings"].append(tr("gw_tt_cli.warn.down"))
    # «общий 443» включён — штатное состояние (без него нет «На 443»), не предупреждение: фраза про откат версии — строкой
    # из булева shared443 (cli_tt.show_lines, SSH-меню), в панели — в «Домен и сайт» (REV-3317-TT-V4b №1, D-3317-tt-r1)
    if not out["known"]:
        out["notes"].append(tr("gw_tt_cli.note.unknown"))
    if rec is None or ad is None:
        return out
    s = (ad.status(runner, st) or {}) if runner is not None else {}   # one «запущен» with gw inbound list (R-tt-empty)
    users = sorted(ad.users(st), key=lambda u: u[1])
    wanted = tunnel.wanted(st, KIND)
    ver = rec.get("ver") if isinstance(rec.get("ver"), str) else ""
    if not ver and has_loader():
        try:
            ver = ttbin().version(WHICH)
        except Exception:                               # noqa: BLE001 — a word of the card, never a broken view
            ver = ""
    if not users:
        udp = "none"
    else:
        udp = "shared" if socks5.shared_target(st, [d for d, _ in users], socks5.route_target) is not None else "closed"
    lb, dom = ad.label(st), domain_ready(st)
    out.update(enabled=rec.get("enabled", True) is not False, wanted=wanted,
               host443=("%s.%s" % (lb, dom)) if lb and dom else "",
               running=bool(s.get("running")), idle=bool(wanted and s.get("idle")),
               ver=ver, port=ad._number(st) or None, h3=ad.h3(st), on443=ad.on443(st),
               ports_view=[{"proto": pr, "port": p} for pr, p in ad.ports_view(st)],
               cert=_cert_doc(ad, st), devices=len(users), udp=udp)
    if out["cert"]["mode"] == "self":
        out["notes"].append(tr("gw_in_tt.self_note"))
    if out["cert"]["kept"]:
        out["warnings"].append(tr("gw_tt_cli.warn.kept", error=out["cert"]["kept"]))
    if udp != "none":
        out["notes"].append(tr("gw_in_tt.udp_on") if udp == "shared" else tr("gw_in_tt.udp_mixed"))
    out["notes"].append(tr("gw_in_tt.ping"))
    return out


def tt_down(runner):
    """``kaskadctl gw tt-down`` (SPEC-TT §3.6, §7.2 «Как откатить») — TrustTunnel off the machine before a rollback
    of the version, the records kept: switching it on again (the inbound in the panel, a TT exit) brings it back.

    1. Under the lock of the state — the ban (``set_down_ban``: gw/exits.py, gw/exit_tt.py, gw/ttnet.py of the joint
       С-6 raise no sidecar while it holds, REV-3317-TT-V1 З-6) and the inbound switched off. The lock is not held
       for what follows: nothing of it needs the state, and every ``gw apply`` meanwhile already sees the ban.
    2. ``down`` — the shared 443 back to its former scheme, the server, the queued restart, the sidecars, the timer,
       UFW, the deploy hook (never raises: a failed step is a warning, the rest goes on).
    3. ``gw apply`` (the gateway on) — xray without the bridge, nft and the legs of the exits drawn under the ban.
    -> {"ok", "done", "warnings", "banned", "applied"}; LockedError (nothing done) when the state is busy."""
    from kaskad import state
    from kaskad.gw import ops
    with state.transaction() as st:
        banned = set_down_ban(st)
        rec = tunnel.inbound_cfg(st, KIND)
        if rec is not None:
            rec["enabled"] = False
        gw_on = model.enabled(st) if banned else False
    res = down(runner)
    res["banned"] = banned
    res["applied"] = False
    if gw_on:
        try:
            ops.apply_all(runner)
            res["applied"] = True
        except KaskadError as e:
            res["ok"] = False
            res["warnings"].append(tr("gw_tt_cli.down.apply_failed", error=util.redact(str(e))[:300]))
    return res


def nft_rules(st, p=None):
    """The rules of the inbound in the nft of the gateway (SPEC-TT §4.6). gw/ttnet.py (step Х2) takes them into its
    ``out_rules`` / ``out6_rules``; ``p`` — ``net.plan()``, not needed here. -> {"out": [texts of gw_out], "out6": [texts
    of gw_out6]}, both [] unless the inbound is installed — a known kind with its record (before the joint С-3 nothing:
    the table of a working node stays byte for byte).

    out:  the bridge port only for root and the server: xray takes the UDP of SOCKS by the address of the ASSOCIATE —
          127.0.0.1 for every local user (no user ``kaskad-tt`` yet: root alone);
          the server opens nothing but the bridge — no other address, and on 127.0.0.1 no other port (stricter than
          SPEC-TT §4.6, поправка 03.11: the panel, the DNS of xray and the rest of the loopback are not its business);
          its answers to the devices are ``ct direction reply`` and pass: a mistake in its config or in its code never
          goes out directly, the bridge is its only way;
    out6: nothing of the server's own over IPv6 (the bridge listens on IPv4; answers pass as above)."""
    out = {"out": [], "out6": []}
    if KIND not in model.installed_kinds(st):
        return out
    u = uid()
    u = u if isinstance(u, int) and not isinstance(u, bool) and u > 0 else None
    who = "{ 0, %d }" % u if u is not None else "0"
    out["out"].append("ip daddr 127.0.0.1 meta l4proto { tcp, udp } th dport %d meta skuid != %s reject"
                      % (TT_BRIDGE_PORT, who))
    if u is not None:
        out["out"].append("meta skuid %d ct direction original ip daddr != 127.0.0.1 drop" % u)
        out["out"].append("meta skuid %d ct direction original ip daddr 127.0.0.1 meta l4proto { tcp, udp } th dport != %d "
                          "drop" % (u, TT_BRIDGE_PORT))
        out["out6"].append("meta skuid %d ct direction original drop" % u)
    return out


def down(runner, purge=False):
    """Everything TrustTunnel put on the machine away (SPEC-TT §3.6): the shared 443 back to its former scheme
    (gw/sni443.py ``off``, when the module is there), the server, its queued restart, the sidecars of the exits
    (``kaskad-gw-ttc@*`` and the template), the watchdog timer, the UFW rules of the inbound, the deploy hook.
    ``purge`` — also the users kaskad-tt, kaskad-ttc, kaskad-sni, the binaries and every directory and file of TT.

    The state is the caller's: ``kaskadctl gw tt-down`` (step В4) switches the inbound off in the state and applies —
    nft and xray are drawn again without TT; ``gw purge`` (the joint С-4) drops the inbounds itself. Never raises: a
    step that fails is a warning, the rest still goes. -> {"ok", "done": [steps], "warnings": [texts]}."""
    res = {"ok": True, "done": [], "warnings": []}

    def step(name, fn):
        try:
            fn()
        except Exception as e:                          # noqa: BLE001 — П-1: sni443 is another step's module
            res["ok"] = False
            res["warnings"].append(tr("gw_in_tt.down.failed", step=name, error=util.redact(str(e))[:300]))
            return
        res["done"].append(name)

    if importlib.util.find_spec("kaskad.gw.sni443") is not None:
        step("sni443", lambda: importlib.import_module("kaskad.gw.sni443").off(runner))
    step("restart", lambda: cancel_restart(runner))
    step("server", lambda: tunnel.remove_units(runner, [UNIT]))
    step("sidecars", lambda: _down_sidecars(runner))
    step("watch", lambda: (tunnel.remove_units(runner, [WATCH_TIMER, WATCH_SERVICE]), _unlink(paths.P(WATCH_NOTE))))
    if os.path.isdir(etc_dir()):
        step("ufw", lambda: tunnel.close_ufw(runner, etc_dir(), KIND))
    step("hook", lambda: sync_hook(False))
    if purge:
        # the files first, the users after (REV-3317-TT-V4a С-2, SPEC-TT §3.6): a line of tmpfiles.d naming a group that
        # is gone makes systemd-tmpfiles fail at every boot, a directory of a user that is gone is an orphan
        for d in PURGE_DIRS:
            step(d, lambda p=paths.P(d): tunnel.remove_tree(p))
        for f in (SNI443_FILE, SNI_TMPFILES):
            step(f, lambda p=paths.P(f): _unlink(p))
        for user in (USER, TTC_USER, SNI_USER):
            step("user " + user, lambda u=user: _userdel(runner, u))
    with util.journal_lang():
        tunnel.log(KIND, tr("gw_in_tt.log.down", steps=", ".join(res["done"]) or "-",
                            purge=tr("gw_in_tt.log.down_purge") if purge else ""))
    return res


def _down_sidecars(runner):
    runner.run(["systemctl", "stop", "kaskad-gw-ttc@*.service"])
    sysd = paths.systemd_dir()
    gone = False
    for p in sorted(_glob(os.path.join(sysd, "*.wants", "kaskad-gw-ttc@*.service"))) + [os.path.join(sysd, TTC_TEMPLATE)]:
        if os.path.lexists(p):
            os.unlink(p)
            gone = True
    if gone:
        runner.run(["systemctl", "daemon-reload"])


def _glob(pattern):
    import glob
    return glob.glob(pattern)


def _userdel(runner, user):
    try:
        _getpwnam(user)
    except (KeyError, ImportError):
        return
    res = runner.run(["userdel", user])
    if not res.ok:
        raise KaskadError("userdel %s: %s" % (user, util.redact((res.err or res.out or "").strip()[:200])))


def _unlink(path):
    if os.path.lexists(path):
        os.unlink(path)


def refresh_unit_text():
    """Unit text of kaskad-gw-tt.service for ``unit_refresh`` (soft-line refresh on upgrade without restart).
    Reads state.json for port < 1024 capability flag; if state/loader is unreadable, preserves existing disk text."""
    from kaskad import state
    try:
        st = state.load()
        ad = TtInbound()
        return ad.unit_texts(None, st if tunnel.inbound_cfg(st, KIND) is not None else None)[UNIT]
    except Exception:                               # noqa: BLE001 — unreadable state/loader: leave on disk
        return util.read_text(tunnel.unit_file(UNIT))


registry.register(TtInbound)
