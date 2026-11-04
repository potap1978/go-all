"""The shared TCP 443 (SPEC-TT §5, step С1): an nginx of its own on 443 reads the name of a TLS ClientHello (ssl_preread:
no TLS of its own, no certificate) and hands the connection over untouched:

    :443/tcp ─► kaskad-gw-sni ─┬─ SNI = the domain ──────► xray VLESS TLS (unix tls.sock, PROXY) ─ fallback ─► the site
     (nginx, stream; PROXY     ├─ SNI = the name of TT ──► relay (unix, reads PROXY) ─► TrustTunnel 127.0.0.1:P
      to every backend)        └─ anything else ─────────► the former owner of 443: xray TLS (rejectUnknownSni closes it),
                                                           xray Reality (unix reality.sock, PROXY) — or closed

Layouts (``plan``; site/front.py places the site and VLESS): (a) xray VLESS TLS on 443, the site behind it; (b) xray
Reality on 443; (c) nginx of the site on 443 itself — not in v1 (``site_on_443``); (d) 443 free — TrustTunnel alone.

Step С1 draws: ``plan``, ``render`` (nginx.conf), ``unit_text``, ``patch_xray`` (gw/xray.py calls it once, right after
the inbounds of the adapters), ``nft_rules`` (gw/ttnet.py takes them), the stream module of nginx (``stream_info``,
``ensure_stream``), the directory of the sockets of xray and the user kaskad-sni. Switching on with the snapshot of the
former layout, the watchdog and the surfaces are steps С2–С3 (``on``, ``status``, ``check``); ``off`` takes away what
this module puts on the machine (the contract of ``gw/inbounds/tt.py down``).

Off is nothing at all: without /etc/kaskad/gw/sni443.json saying ``"on": true`` (written by step С2 only) ``patch_xray``
gives the inbounds back as they are (the same list) and ``nft_rules`` nothing — xray, nft, nginx of the site and
site/front.py (with the order nginx → xray of 3.3.7.16) are those of before, byte for byte.

The sockets of xray live in /run/kaskad-sni — kaskad-xray:kaskad-sni 2750 by its line of /etc/tmpfiles.d/kaskad-sni.conf;
the sockets 0660, group kaskad-sni by the setgid of the directory: xray makes them, the workers of the router (user
kaskad-sni) reach them, nobody else. Deviation from SPEC-TT §5.2 (``/run/kaskad-vless/sni``, reported): /run/kaskad-vless
is 0750 root:kaskad-xray — the workers could not pass it, and opening it would open site.sock (0666) of the site behind
xray to every local user. The router's own sockets (the relay to TrustTunnel, «closed») and its pid are in its
RuntimeDirectory /run/kaskad-gw-sni (root:kaskad-sni 0750): made anew at every start — no stale socket stops a restart.
"""

import contextlib
import copy
import errno
import json
import os
import re
import shutil
import threading
import time

from .. import paths, util
from ..errors import KaskadError
from ..i18n import tr
from . import sys as gsys

UNIT = "kaskad-gw-sni.service"
XRAY_UNIT = "kaskad-gw-xray.service"
USER = "kaskad-sni"                         # the workers of the router (no login, no home; its own group)
NGINX = "/usr/sbin/nginx"
PACKAGE = "libnginx-mod-stream"             # the stream module of Debian / Ubuntu (ssl_preread is built into it)
MODULE_PATHS = ("/usr/lib/nginx/modules/ngx_stream_module.so", "/usr/lib64/nginx/modules/ngx_stream_module.so")
CONF_DIR = "/etc/kaskad/gw/sni"
CONF = "/etc/kaskad/gw/sni/nginx.conf"
STATE = "/etc/kaskad/gw/sni443.json"        # {"on": true, …the snapshot of step С2}; no file — off
SOCK_DIR = "/run/kaskad-sni"                # the sockets of xray behind the router (tmpfiles)
SOCK_MODE = "0660"
TMPFILES = "/etc/tmpfiles.d/kaskad-sni.conf"
RUN_NAME = "kaskad-gw-sni"                  # RuntimeDirectory= of the unit: the relays, «closed», the pid
RUN_DIR = "/run/kaskad-gw-sni"
PORT = 443
LOOPBACK = "127.0.0.1"
PREREAD_TIMEOUT = "10s"                     # a client that sends no ClientHello in 10 s is dropped
PROXY_CONNECT_TIMEOUT = "5s"
PROXY_TIMEOUT = "6h"                        # an idle connection of VLESS / TrustTunnel is kept up to 6 h
WORKER_CONNECTIONS = 16384
NOFILE = 65536
BACKENDS = ("tls", "reality", "tt", "close")
XRAY_SOCKS = {"tls": "tls.sock", "reality": "reality.sock"}
RELAYS = {"tt": "tt.sock", "close": "close.sock"}
SECURITY = {"a": "tls", "b": "reality"}     # the layout -> the security of the VLESS inbound of 443 behind the router
VLESS_TAG = "gw-vless"                      # = gw/inbounds/vless.py TAG (a test)
NOLOGIN = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false")
INSTALLABLE = {"no_nginx": ("nginx", PACKAGE), "no_module": (PACKAGE,)}   # stream_info "why" -> what puts it right
# what is this module's on the disk for the full removal of TrustTunnel (tt.py PURGE_DIRS and the bash fallback of
# install.sh name the same, REV-C1 З-5): the config, the state, the sockets and their tmpfiles line. ``off`` takes away
# all of it but the state: that stays, saying off, with the snapshot and the reason of a failure (REV-C2 П-4)
PURGE_PATHS = (CONF_DIR, STATE, SOCK_DIR, TMPFILES)
# one flock for the transitions of the router — ``on``, ``off`` (``leave``, ``give_way``, ``tt.down``) and the watchdog
# ``check`` (REV-C2 С-4): a round of the watchdog never runs in the middle of a switching on or off
LOCK = "/run/kaskad/sni443.lock"
LOCK_WAIT_S = 30.0                          # s: ``on`` / ``off`` wait for a round of the watchdog (a restart ≤ ~10 s)
# SPEC-TT §5.5, the gate Г-3 of the stand: behind the router the site (layout (a): VLESS TLS, the site in the fallback
# of xray, ``xver: 1``) sees the real address of the visitor and the address of the server it was asked on — the bans
# of /p/ and «Защита доступа» stand on them. The stand says no — False (one line): layout (a) is refused then with the
# reason ``no_client_ip`` (every visitor would be 127.0.0.1 for nginx: a ban of one would close the site to all)
CLIENT_IP_SEEN = True
TO = {"tls": "VLESS · TLS", "reality": "VLESS · Reality", "tt": "TrustTunnel"}   # a backend for people (``close`` — words)
# a name of the map: only names of ours — the domain of site.model, ``<label>.<domain>`` and ``t<10 hex>.invalid`` of the
# inbound TrustTunnel; lowercase labels of a DNS name with at least one dot — nothing that ends a directive of nginx
_NAME = re.compile(r"^(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def _getpwnam(name):
    import pwd
    return pwd.getpwnam(name)


def _getgrnam(name):
    import grp
    return grp.getgrnam(name)


_chown = os.chown                                   # tests: no users kaskad-xray / kaskad-sni on a test machine


# ── on or off ──────────────────────────────────────────────────────────────

def state_path():
    return paths.P(STATE)


def enabled():
    """The shared 443 is on: /etc/kaskad/gw/sni443.json says ``"on": true`` (step С2 writes it). Anything else — off."""
    try:
        with open(state_path(), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("on") is True


# ── the plan ───────────────────────────────────────────────────────────────

def _name(v):
    v = v.strip().lower() if isinstance(v, str) else ""
    return v if _NAME.match(v) else ""


def _vless(st):
    """The VLESS inbound as xray draws it now: {"port", "security"} ("tls" exactly when site/front.py allows it — the
    adapter's own rule), None — not installed or off. The port is the adapter's (a record without ``port`` listens on
    443, its default — REV-C1 З-3)."""
    from ..site import front
    from . import registry
    from .inbounds import tunnel
    rec = tunnel.inbound_cfg(st, "vless")
    if rec is None or not tunnel.wanted(st, "vless"):
        return None
    try:
        port = registry.get("vless").port(st)
    except Exception:                                   # noqa: BLE001 — no adapter: the default of VLESS
        port = tunnel.port_value(rec, "port", PORT)
    return {"port": port, "security": "tls" if front.tls_wanted(st) else "reality"}


def _others_443(st):
    """The titles of the other inbounds (not VLESS, not TrustTunnel) that hold TCP 443 by their records — installed,
    on or off (switched on again, one takes its port back): the router on 443 would fight them (REV-C1 З-3)."""
    from . import model, registry
    out = []
    for kind in model.installed_kinds(st):
        if kind in ("vless", "tt"):
            continue
        ad = registry.get(kind)
        try:
            held = ("tcp", PORT) in list(ad.ports(st)) if ad is not None else False
        except Exception:                               # noqa: BLE001 — an adapter of another step: not known, not held
            held = False
        if held:
            out.append(getattr(ad, "title", "") or kind)
    return out


def _tt(st):
    """{"host", "port"} of the inbound TrustTunnel «на 443» (gw/inbounds/tt.py, when this build has it): its main host
    (``<label>.<domain>`` or ``t<10 hex>.invalid``) and its port; None — no such inbound, off, not «на 443», or a name or
    a port that is not ours."""
    from . import registry
    from .inbounds import tunnel
    try:
        ad = registry.get("tt")
        if ad is None or not tunnel.wanted(st, "tt") or not ad.on443(st):
            return None
        host, port = _name(ad.hostname(st)), ad.port(st)
    except Exception:                                   # noqa: BLE001 — another step's module never breaks xray or 443
        return None
    if not host or not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536 or port == PORT:
        return None
    return {"host": host, "port": port}


def _tt_wanted(st):
    """The inbound TrustTunnel is installed and on here (``on443`` or not): its «на 443» is a tick in its settings that
    needs the router on first — so a layout (d) with it is no «nothing to share» (П-5 REV-C2). Never raises."""
    from . import registry
    from .inbounds import tunnel
    try:
        return registry.get("tt") is not None and bool(tunnel.wanted(st, "tt"))
    except Exception:                                   # noqa: BLE001 — another step's module: not known, not wanted
        return False


def _tt_name(st, domain):
    """The name «на 443» of the inbound TrustTunnel before it is ticked — ``<label>.<domain>`` (its ``label``,
    gw/inbounds/tt.py), so the card shows it as the board does («k7m2x9qa.example.com · не включён»); "" — no label, no
    domain or not ours. Never raises."""
    from . import registry
    try:
        ad = registry.get("tt")
        lb = ad.label(st) if ad is not None and hasattr(ad, "label") else ""
    except Exception:                                   # noqa: BLE001 — another step's module: the name is not known
        return ""
    return _name("%s.%s" % (lb, domain)) if isinstance(lb, str) and lb and domain else ""


def _udp_443(st):
    """The titles of the inbounds that hold UDP 443 by their records (Hysteria2 as a rule) — the map shows them: the
    router never takes UDP. Never raises."""
    from . import model, registry
    out = []
    try:
        kinds = model.installed_kinds(st)
    except Exception:                                   # noqa: BLE001 — an unreadable gateway: nothing to show
        return out
    for kind in kinds:
        ad = registry.get(kind)
        try:
            held = ad is not None and ("udp", PORT) in list(ad.ports(st))
        except Exception:                               # noqa: BLE001 — an adapter of another step: not held
            held = False
        if held:
            out.append(getattr(ad, "title", "") or kind)
    return out


def _six(st, scheme):
    """The router listens on [::]:443 too exactly when 443 was open by IPv6 before it: xray TLS — the machine has IPv6
    (gw/inbounds/vless.py); Reality — an IPv6 given to the devices as well (F13 of 3.3.7.15)."""
    from ..site import nginx
    if not nginx.has_ipv6():
        return False
    if scheme == "b":
        from . import addresses
        return addresses.give6_of(st) is not None
    return True


def plan(st, stream=None):
    """What the shared 443 is on this node now — from the state and the files, no command:
    {"ok", "why" ("" | site_on_443 | busy_443 | bad_name | no_stream | no_client_ip | nothing), "scheme" (a | b | c |
     d), "routes" [(name,
     backend)], "default" (backend), "backends" {backend: address}, "tt" ({"host", "port"} | None), "six", "module"
     (path | None), "install" [packages the switching on puts first], "busy" [titles]}.
    ``stream`` — ``stream_info(runner)``; None — not asked (the module of Debian assumed). nginx or its stream module
    missing (``no_nginx`` | ``no_module``) is no refusal: ``install`` names the packages (``ensure_stream``, REV-C1 З-4);
    only a build of nginx without ssl_preread is (``no_stream``). (a) while the stand has not seen the address of the
    visitor behind the router — ``no_client_ip`` (``CLIENT_IP_SEEN``); (d) without TrustTunnel installed and on —
    ``nothing``: the router would hold 443 only to close every connection (П-5 REV-C2). TrustTunnel on but not «на
    443» is no refusal: its tick needs the router on first (С3)."""
    from ..site import model as site_model
    vl = _vless(st)
    site = site_model.peek(st)
    tt = _tt(st)
    if vl is not None and vl["port"] == PORT and vl["security"] == "tls":
        scheme = "a"
    elif site["mode"] == "site":
        scheme = "c"                                    # nginx of the site holds 443 itself
    elif vl is not None and vl["port"] == PORT:
        scheme = "b"
    else:
        scheme = "d"
    out = {"ok": False, "why": "", "scheme": scheme, "routes": [], "default": "", "tt": tt, "six": False,
           "module": MODULE_PATHS[0], "backends": backends(), "install": [], "busy": []}
    if stream is not None:
        if stream.get("why") in INSTALLABLE:
            out["install"] = list(INSTALLABLE[stream["why"]])
        elif not stream.get("ok"):
            out["why"] = "no_stream"
            return out
        else:
            out["module"] = stream.get("module")
    if scheme == "c":
        out["why"] = "site_on_443"
        return out
    out["busy"] = _others_443(st)
    if out["busy"]:
        out["why"] = "busy_443"
        return out
    if scheme == "a":
        domain = _name(site["domain"])
        if not domain:
            out["why"] = "bad_name"
            return out
        if not CLIENT_IP_SEEN:
            out["why"] = "no_client_ip"
            return out
        out["routes"].append((domain, "tls"))
    elif scheme == "d" and tt is None and not _tt_wanted(st):
        out["why"] = "nothing"
        return out
    if tt is not None:
        if tt["host"] in [n for n, _ in out["routes"]]:
            out["why"] = "bad_name"                     # TrustTunnel answering for the domain itself: never one map line
            return out                                  # dropped in silence (REV-C1 З-6)
        out["routes"].append((tt["host"], "tt"))
    out["default"] = {"a": "tls", "b": "reality"}.get(scheme, "close")
    out["six"] = _six(st, scheme)
    out["ok"] = True
    return out


def why_text(p):
    """The reason of a plan that cannot share 443, for people ("" — it can)."""
    if not p.get("why"):
        return ""
    if p["why"] == "busy_443":
        return tr("gw_sni443.why.busy_443", who=", ".join(p.get("busy") or []) or "?")
    return tr("gw_sni443.why." + p["why"])


# ── the sockets ────────────────────────────────────────────────────────────

def sock_dir():
    return paths.P(SOCK_DIR)


def sock_path(backend):
    """The socket xray listens on behind the router: ``tls`` (VLESS TLS) or ``reality``."""
    return os.path.join(sock_dir(), XRAY_SOCKS[backend])


def run_dir():
    return paths.P(RUN_DIR)


def backends():
    """{backend: the address nginx proxies to}: the sockets of xray, the relays of the router itself."""
    out = dict((b, "unix:" + sock_path(b)) for b in XRAY_SOCKS)
    out.update((b, "unix:" + os.path.join(run_dir(), name)) for b, name in RELAYS.items())
    return out


def tmpfiles_path():
    return paths.P(TMPFILES)


def tmpfiles_text():
    from . import net
    return ("# Kaskad 3: the sockets of xray behind the shared 443 (gw/sni443.py)\n"
            "d %s 2750 %s %s -\n" % (SOCK_DIR, net.XRAY_USER, USER))


def ensure_sock_dir():
    """/run/kaskad-sni 2750 kaskad-xray:kaskad-sni and its tmpfiles line (the directory after a reboot, before xray).
    The owner cannot be set (no user kaskad-xray or kaskad-sni yet, chown refused) — KaskadError: a directory of root's
    alone would leave xray unable to listen there, and xray with one inbound failing does not start at all (REV-C1
    З-2) — the switching on stops before anything changes."""
    from . import net
    d = sock_dir()
    util.ensure_dir(d, 0o750)
    try:
        _chown(d, _getpwnam(net.XRAY_USER).pw_uid, _getgrnam(USER).gr_gid)
    except (KeyError, OSError) as e:
        raise KaskadError(tr("gw_sni443.err.sock_dir", path=d, users="%s:%s" % (net.XRAY_USER, USER),
                             error=util.redact(str(e))[:200]))
    os.chmod(d, 0o2750)
    text = tmpfiles_text()
    if util.read_text(tmpfiles_path()) != text:
        util.ensure_dir(os.path.dirname(tmpfiles_path()), 0o755)
        util.atomic_write(tmpfiles_path(), text, 0o644)


def drop_sock_dir():
    """The directory of the sockets and its tmpfiles line away (xray no longer listens there)."""
    try:
        os.unlink(tmpfiles_path())
    except OSError:
        pass
    shutil.rmtree(sock_dir(), ignore_errors=True)


def ensure_run_dir():
    """/run/kaskad-gw-sni before ``nginx -t`` (REV-C2 С-1): the test opens the pid file of the config and binds its unix
    relays there, and only systemd makes the directory (``RuntimeDirectory=``) when the unit starts — on the first
    switching on it is not there yet and the test fails. Made as systemd makes it: root:kaskad-sni 0750 (systemd takes
    it over at the start and removes it at the stop). The group not set — the test as root passes all the same."""
    d = run_dir()
    util.ensure_dir(d, 0o750)
    try:
        _chown(d, 0, _getgrnam(USER).gr_gid)
    except (KeyError, OSError):
        pass
    os.chmod(d, 0o750)


def drop_run_dir(runner):
    """/run/kaskad-gw-sni of a router that does not run (a refused switching on: the test left its pid file there)
    away; a running router keeps it — it is systemd's then, its relays are in it."""
    if os.path.lexists(run_dir()) and not gsys.unit_active(runner, UNIT):
        shutil.rmtree(run_dir(), ignore_errors=True)


# ── xray behind the router ─────────────────────────────────────────────────

def _behind(ib, security):
    return isinstance(ib, dict) and ib.get("tag") == VLESS_TAG and ib.get("protocol") == "vless" \
        and ib.get("port") == PORT and (ib.get("streamSettings") or {}).get("security") == security


def patch_xray(st, inbounds):
    """The inbounds of xray with the router in front (SPEC-TT §5.2): the VLESS inbound of 443 (TLS in layout (a),
    Reality in (b)) listens on its socket (``<SOCK_DIR>/tls.sock,0660`` / ``reality.sock,0660``) and takes the PROXY
    header of the router (``sockopt.acceptProxyProtocol``) — the address of the client reaches xray, and through the
    fallback (``xver``) the site. ``port`` stays 443: xray does not use it for a Unix socket, and every reader that asks
    «does VLESS hold 443» (site/front.py, the checks of the ports) keeps its answer — 443 is VLESS's, the router carries
    it. Nothing else changes; a copy of the patched inbound only. Off, or a layout that cannot share 443 — ``inbounds``
    itself, the very same list."""
    if not enabled():
        return inbounds
    p = plan(st)
    security = SECURITY.get(p["scheme"])
    if not p["ok"] or security is None:
        return inbounds
    out = []
    for ib in inbounds:
        if _behind(ib, security):
            ib = copy.deepcopy(ib)
            ib["listen"] = "%s,%s" % (sock_path(security), SOCK_MODE)
            ss = ib.setdefault("streamSettings", {})
            ss["sockopt"] = dict(ss.get("sockopt") or {}, acceptProxyProtocol=True)
        out.append(ib)
    return out


# ── nginx of the router ────────────────────────────────────────────────────

def conf_path():
    return paths.P(CONF)


def render(st, p=None):
    """nginx.conf of the router (deterministic for the same plan): the stream module, the user kaskad-sni, the journal
    on stderr (journald of the unit, not the log of the site), the map of the names to the backends, the front server
    on 443 (and [::]:443) with PROXY to every backend, a relay that reads PROXY for TrustTunnel (it takes none) and
    «closed». A plan that cannot share 443 — KaskadError with its reason."""
    p = plan(st) if p is None else p
    if not p["ok"]:
        raise KaskadError(why_text(p))
    used = [b for b in BACKENDS if b == p["default"] or b in [x for _, x in p["routes"]]]
    lines = ["# Kaskad 3: the shared TCP 443 (gw/sni443.py) — written by Kaskad, every change is drawn over"]
    if p.get("module"):
        lines.append("load_module %s;" % p["module"])
    lines += ["user %s;" % USER,
              "worker_processes auto;",
              "worker_rlimit_nofile %d;" % NOFILE,
              "pid %s;" % os.path.join(run_dir(), "nginx.pid"),
              "error_log stderr warn;",
              "",
              "events {",
              "    worker_connections %d;" % WORKER_CONNECTIONS,
              "}",
              "",
              "stream {",
              "    map $ssl_preread_server_name $kaskad_back {"]
    lines += ["        %s kaskad_%s;" % (name, b) for name, b in p["routes"]]
    lines += ["        default kaskad_%s;" % p["default"],
              "    }",
              ""]
    for b in used:
        lines.append("    upstream kaskad_%s {" % b)
        lines.append("        server %s;" % p["backends"][b])
        lines.append("    }")
    lines += ["",
              "    server {",
              "        listen %d;" % PORT]
    if p["six"]:
        lines.append("        listen [::]:%d;" % PORT)
    lines += ["        ssl_preread on;",
              "        preread_timeout %s;" % PREREAD_TIMEOUT,
              "        proxy_connect_timeout %s;" % PROXY_CONNECT_TIMEOUT,
              "        proxy_timeout %s;" % PROXY_TIMEOUT,
              "        proxy_protocol on;",
              "        proxy_pass $kaskad_back;",
              "    }"]
    if "tt" in used:
        lines += ["",
                  "    server {",
                  "        listen %s proxy_protocol;" % p["backends"]["tt"],
                  "        proxy_connect_timeout %s;" % PROXY_CONNECT_TIMEOUT,
                  "        proxy_timeout %s;" % PROXY_TIMEOUT,
                  "        proxy_pass %s:%d;" % (LOOPBACK, p["tt"]["port"]),
                  "    }"]
    if "close" in used:
        lines += ["",
                  "    server {",
                  "        listen %s proxy_protocol;" % p["backends"]["close"],
                  "        return \"\";",
                  "    }"]
    lines += ["}", ""]
    return "\n".join(lines)


def unit_text():
    """kaskad-gw-sni.service: nginx of its own (the master as root — it binds 443 and drops to kaskad-sni), its own
    journal (``-e stderr`` and ``error_log stderr``), ``PartOf`` xray of the gateway (a stop or a restart of xray — an
    installer of an older version too — stops or restarts the router, and there ``ExecCondition`` keeps it down),
    ``WantedBy`` xray alone (PartOf passes no start: ``gw disable`` then ``gw enable`` brings the router back with
    xray, REV-C1 З-1; no ``multi-user.target`` — xray is enabled exactly while the gateway is, so the gateway off
    never brings the router up at a boot, REV-C2 С-2), ``ExecCondition=+`` (a version of Kaskad that does not know
    TrustTunnel never starts it)."""
    return "\n".join([
        "[Unit]",
        "Description=Kaskad 3 gateway: the shared TCP 443 (nginx, SNI router)",
        "After=network-online.target %s" % XRAY_UNIT,
        "Wants=network-online.target",
        "PartOf=%s" % XRAY_UNIT,
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=simple",
        "Group=%s" % USER,
        "ExecCondition=+%s gw tt-ok" % paths.kaskadctl(),
        "ExecStart=%s -c %s -e stderr -g 'daemon off;'" % (NGINX, conf_path()),
        "ExecReload=/bin/kill -HUP $MAINPID",
        "Restart=always",
        "RestartSec=2",
        "LimitNOFILE=%d" % NOFILE,
        "RuntimeDirectory=%s" % RUN_NAME,
        "RuntimeDirectoryMode=0750",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "ProtectHome=true",
        "PrivateTmp=true",
        "PrivateDevices=true",
        "ProtectKernelTunables=true",
        "ProtectKernelModules=true",
        "ProtectControlGroups=true",
        "CapabilityBoundingSet=CAP_NET_BIND_SERVICE CAP_SETUID CAP_SETGID CAP_KILL",
        "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX",
        "",
        "[Install]",
        "WantedBy=%s" % XRAY_UNIT,
        "",
    ])


# ── the stream module of nginx ─────────────────────────────────────────────

def stream_info(runner):
    """Can nginx of this machine be the router: {"ok", "module" (the path of the dynamic module | None — built in),
    "why" ("" | no_nginx | no_stream | no_module — the package is missing: ``ensure_stream`` puts it)} by ``nginx -V``
    (``ngx_stream_ssl_preread`` is a part of the stream module of the build)."""
    res = runner.run([NGINX, "-V"], timeout=30)
    if not res.ok:
        return {"ok": False, "module": None, "why": "no_nginx"}
    args = ((res.err or "") + " " + (res.out or "")).split()
    if "--with-stream_ssl_preread_module" not in args:
        return {"ok": False, "module": None, "why": "no_stream"}
    if "--with-stream" in args:
        return {"ok": True, "module": None, "why": ""}
    if "--with-stream=dynamic" not in args:
        return {"ok": False, "module": None, "why": "no_stream"}
    for m in MODULE_PATHS:
        if os.path.isfile(paths.P(m)):
            return {"ok": True, "module": m, "why": ""}
    return {"ok": False, "module": None, "why": "no_module"}


def ensure_stream(runner):
    """nginx and its stream module in place — what ``plan`` names in ``install`` (the switching on, after its price):
    no nginx at all (a node of Reality without a site, REV-C1 З-4) — nginx the way the site puts it (site/nginx.py
    ``ensure``: its package noted for the removal; apt starts no service) and its own service not enabled — the router
    runs its own nginx, a default site on :80 after a reboot is nobody's; then ``libnginx-mod-stream`` when only the
    module is missing. -> ``stream_info`` after it. KaskadError — apt failed."""
    info = stream_info(runner)
    if info["why"] == "no_nginx":
        from ..site import nginx as site_nginx
        try:
            got = site_nginx.ensure(runner)
        except KaskadError as e:
            raise KaskadError(tr("gw_sni443.err.stream", package="nginx", error=util.redact(str(e))[:300]))
        if "nginx" in got:
            runner.run(["systemctl", "disable", "nginx"])
        info = stream_info(runner)
    if info["why"] != "no_module":
        return info
    try:
        gsys.apt_install(runner, [PACKAGE])
    except KaskadError as e:
        raise KaskadError(tr("gw_sni443.err.stream", package=PACKAGE, error=util.redact(str(e))[:300]))
    util.log_tr("gw_sni443.log.stream", package=PACKAGE)
    return stream_info(runner)


# ── the user ───────────────────────────────────────────────────────────────

def uid():
    try:
        u = int(_getpwnam(USER).pw_uid)
    except (KeyError, TypeError, ValueError, AttributeError, ImportError):
        return None
    return u if u > 0 else None


def ensure_user(runner):
    """The system user kaskad-sni (no home, no shell, its own group); created if missing. -> its uid."""
    have = uid()
    if have is not None:
        return have
    shell = next((s for s in NOLOGIN if os.path.exists(s)), NOLOGIN[0])
    res = runner.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
                      "--shell", shell, USER])
    have = uid()
    if have is None:
        why = " ".join((res.err or res.out or "").split())[:200] or str(res.rc)
        raise KaskadError(tr("gw_sni443.err.user", user=USER, error=util.redact(why)))
    util.log_tr("gw_sni443.log.user", user=USER, uid=have)
    return have


# ── nft (gw/ttnet.py draws them) ───────────────────────────────────────────

def nft_rules(st, p=None):
    """{"before": [], "out": [gw_out], "out6": [gw_out6]} (SPEC-TT §5.2): with the router on and TrustTunnel «на 443»
    its TCP port on 127.0.0.1 opens for root and the router alone (the relay connects from there) — and on ::1 the
    same (П-2 REV-C1: with HTTP/3 the server listens on [::]:P, a dual-stack socket that ::1 reaches too). Off —
    nothing (``p`` — the plan of net.py, not needed)."""
    out = {"before": [], "out": [], "out6": []}
    if not enabled():
        return out
    pl = plan(st)
    if not pl["ok"] or "tt" not in [b for _, b in pl["routes"]]:
        return out
    u = uid()
    who = "{ 0, %d }" % u if u is not None else "0"
    # the joint (R-3317-TT-C3 §4 п. 1, П-2 REV-C1): every address of the node, not only the loopback — with HTTP/3 the
    # server listens on [::]:P and a user of the node reaches its TCP by a public address too (UFW lets «lo» pass)
    out["out"].append("fib daddr type local tcp dport %d meta skuid != %s reject"
                      % (pl["tt"]["port"], who))
    out["out6"].append("fib daddr type local tcp dport %d meta skuid != %s reject" % (pl["tt"]["port"], who))
    return out


# ── the lock of the transitions (REV-C2 С-4) ───────────────────────────────
#
# ``check`` runs in the process of the timer; ``off`` in that of ``leave``, of ``tt.down`` or of an apply of xray
# (``give_way`` from site/front.py, under the lock of xray). Without one lock a round could read «on», then ``off``
# stop the unit, then the round restart it — a router without its file holding 443 for an xray drawn back on 443.
# The lock is the innermost one: nothing under it takes the lock of state, of xray or of VLESS (an apply of xray holds
# them and then asks this one — ``give_way``), so ``on`` holds it for its steps of the router, never across an apply.

LOCK_STEP_S = 0.05
_HELD = threading.local()               # per thread: {"pid", "depth"} — a nested take of the same thread passes


def lock_path():
    return paths.P(LOCK)


def _lock_fd(wait):
    """flock of ``lock_path()`` within ``wait`` s -> the descriptor, None — held by another. O_CLOEXEC: a child (a
    package being installed, systemctl) never keeps it; 0600: nobody but root can hold it."""
    import fcntl
    p = lock_path()
    util.ensure_run_dir(os.path.dirname(p))
    fd = os.open(p, os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        pass
    end = time.monotonic() + max(0.0, float(wait))
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EACCES):
                os.close(fd)
                raise
            if time.monotonic() >= end:
                os.close(fd)
                return None
        time.sleep(LOCK_STEP_S)


@contextlib.contextmanager
def _locked(wait=None):
    """The lock of the transitions -> True (held) | False (another holds it after ``wait`` s, default LOCK_WAIT_S;
    the caller decides: ``check`` skips its round, ``on`` and ``off`` refuse — ``_must_lock``)."""
    if getattr(_HELD, "pid", None) == os.getpid() and getattr(_HELD, "depth", 0) > 0:
        _HELD.depth += 1
        try:
            yield True
        finally:
            _HELD.depth -= 1
        return
    try:
        fd = _lock_fd(LOCK_WAIT_S if wait is None else wait)
    except OSError as e:
        raise KaskadError(tr("gw_sni443.err.lock", error=util.redact(str(e))[:200]))
    if fd is None:
        yield False
        return
    _HELD.pid, _HELD.depth = os.getpid(), 1
    try:
        yield True
    finally:
        import fcntl
        _HELD.pid, _HELD.depth = None, 0
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def busy():
    """A transition (``on`` / ``off``) or a round of the watchdog holds the lock right now -> True; never waits. The card
    of the panel on the domain loses the answer of its own request when xray restarts inside it (С-1 REV-C3) and polls
    ``status`` until this is False — the end state, not a step of the transition. The lock file not readable — False
    (not known: the card stops waiting). flock of a new descriptor: the lock held by this very thread is busy too."""
    try:
        fd = _lock_fd(0)
    except OSError:
        return False
    if fd is None:
        return True
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return False


@contextlib.contextmanager
def _must_lock():
    """``_locked`` for ``on`` / ``off``: another transition or a round of the watchdog still holding it after
    LOCK_WAIT_S — KaskadError (nothing done)."""
    with _locked() as got:
        if not got:
            from ..errors import LOCKED
            raise KaskadError(tr("gw_sni443.err.busy"), code=LOCKED, data={"need": "busy", "kind": "sni443"})
        yield


# ── off ────────────────────────────────────────────────────────────────────

def _present():
    sysd = paths.systemd_dir()
    wants = []
    try:
        wants = [os.path.join(sysd, d, UNIT) for d in os.listdir(sysd) if d.endswith(".wants")]
    except OSError:
        pass
    return [p for p in [gsys.unit_path(UNIT), paths.P(CONF_DIR), tmpfiles_path(), sock_dir()] + wants
            if os.path.lexists(p)]


def _read_state():
    try:
        with open(state_path(), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _mark_off(extra=None):
    """The state says off (its snapshot stays, ``extra`` added). The file cannot be written (a full disk) — it goes:
    no file is off as well (``enabled``). Neither — KaskadError: the state still says on."""
    if not enabled() and not extra:
        return
    doc = dict(_read_state(), on=False, **(extra or {}))
    try:
        util.atomic_write(state_path(), json.dumps(doc, sort_keys=True) + "\n", 0o600)
        return
    except OSError as e:
        why = e
    try:
        os.unlink(state_path())
    except FileNotFoundError:
        pass
    except OSError:
        raise KaskadError(tr("gw_sni443.err.state", path=state_path(), error=util.redact(str(why))[:200]))
    if enabled():
        raise KaskadError(tr("gw_sni443.err.state", path=state_path(), error=util.redact(str(why))[:200]))


def _drop_unit(runner):
    """kaskad-gw-sni.service stopped and gone: ``disable --now``, and the unit KNOWN stopped (``unit_stopped``) — a
    router left running would hold 443 for an xray that comes back to it (REV-C1 С-2): KaskadError, the file stays.
    Stopped — the file and every ``*.wants`` link of it go and daemon-reload, even when ``disable`` failed: a file left
    with its link would bring the router up with xray at the next boot, on 443 xray takes back (REV-C2 З-1); that
    failure is a KaskadError all the same, said after."""
    res = runner.run(["systemctl", "disable", "--now", UNIT])
    why = " ".join((res.err or res.out or "").split())[:200] or "rc %s" % res.rc
    if not gsys.unit_stopped(runner, UNIT):
        raise KaskadError(tr("gw_sni443.err.unit", unit=UNIT, error=util.redact(why)))
    gone = [x for x in _present() if os.path.basename(x) == UNIT]       # the file and its links in *.wants
    for x in gone:
        os.unlink(x)
    if gone:
        runner.run(["systemctl", "daemon-reload"])
    if not res.ok:
        raise KaskadError(tr("gw_sni443.err.disable", unit=UNIT, error=util.redact(why)))


def off(runner):
    """The router away (the contract of ``gw/inbounds/tt.py down``): the state says off — the next render of xray puts
    VLESS back on 443 itself (the caller applies: ``kaskadctl gw tt-down``); the unit stopped and gone (443 free), its
    config, the directory of the sockets and its tmpfiles line. Nothing of it on the machine — no command.

    Every step is tried; the state that cannot say off keeps the router (the unit and its files stay: 443 keeps its
    owner while xray still listens behind it); a unit that would not stop puts the state back on (xray stays behind
    it) — one that stopped but whose ``disable`` failed leaves the state off (443 is free for xray) and its file gone
    (REV-C2 З-1). Any step failed — KaskadError naming the steps and why (``tt.down`` catches exceptions only, REV-C1
    С-2); else -> {"ok": True, "done": [steps], "errors": []}. Under the lock of the transitions (REV-C2 С-4): the
    watchdog never restarts the unit between the state saying off and the unit gone."""
    out = {"ok": True, "done": [], "errors": []}
    if not os.path.lexists(state_path()) and not _present():
        return out
    with _must_lock():
        return _off(runner, out)


def _off(runner, out):
    def step(name, fn):
        try:
            fn()
            out["done"].append(name)
        except Exception as e:                          # noqa: BLE001 — the rest still goes
            out["ok"] = False
            out["errors"].append("%s: %s" % (tr("gw_sni443.step." + name), util.redact(str(e))[:200]))

    def unit():
        if [x for x in _present() if os.path.basename(x) == UNIT]:
            _drop_unit(runner)                          # disable --now (443 free), the file, daemon-reload

    def files():
        shutil.rmtree(paths.P(CONF_DIR), ignore_errors=True)
        drop_sock_dir()
        drop_run_dir(runner)                            # what ``nginx -t`` of a router never started left (С-1)

    was = _read_state() if enabled() else None
    step("state", _mark_off)
    if not enabled():
        step("unit", unit)
        if "unit" in out["done"]:
            step("files", files)
        elif was is not None and not gsys.unit_stopped(runner, UNIT):   # still running: xray stays behind it
            try:
                util.atomic_write(state_path(), json.dumps(was, sort_keys=True) + "\n", 0o600)
            except OSError:
                pass
    util.log_tr("gw_sni443.log.off", steps=", ".join(tr("gw_sni443.step." + s) for s in out["done"]) or "-")
    if out["errors"]:
        util.log_tr("gw_sni443.log.off_failed", errors="; ".join(out["errors"]))
        raise KaskadError(tr("gw_sni443.err.off", errors="; ".join(out["errors"])))
    return out


# ── who holds 443 (site/front.py ``_holders`` tells the router from nginx of the site) ─────────────────

def in_router(pid):
    """The process ``pid`` is of kaskad-gw-sni.service (its cgroup, /proc/<pid>/cgroup) — the router's own nginx, not
    nginx of the site (the same name in ``ss``). Only the system unit itself: a path of a line
    (``<id>:<controllers>:<path>``) that IS ``/system.slice/kaskad-gw-sni.service`` — not a user's service of that
    name (``user@1000.service/…/kaskad-gw-sni.service``) nor a longer name (REV-C2 П-1)."""
    try:
        with open(paths.P("/proc/%d/cgroup" % int(pid)), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, ValueError, TypeError):
        return False
    want = "/system.slice/" + UNIT
    return any(ln.split(":", 2)[2:] == [want] for ln in (x.strip() for x in lines))


def listeners(runner):
    """Who listens on TCP 443 now: [(procs, pids, router)] — ``router`` True when every pid is the router's; None — not
    known (no ``ss``, or it failed)."""
    if not runner.which("ss"):
        return None
    res = runner.run(["ss", "-Hltnp"])
    if not res.ok:
        return None
    from .. import conflicts
    out = []
    for row in conflicts.parse_ss(res.out, proto="tcp"):
        if row["proto"] != "tcp" or row["port"] != PORT:
            continue
        got = (tuple(row["procs"]), tuple(row["pids"]),
               bool(row["pids"]) and all(in_router(x) for x in row["pids"]))
        if got not in out:
            out.append(got)
    return out


def shares(st, kind, proto, port, conflict):
    """For ``gw/ops.port_conflicts`` (the joint С-4, SPEC-TT §5.3): the router on, TCP 443 asked by VLESS or
    TrustTunnel — the router listening there is no conflict (it carries them). Off — never (the checks as before)."""
    if not enabled() or (proto, port) != ("tcp", PORT) or kind not in ("vless", "tt"):
        return False
    return router_listener(conflict)


def router_listener(conflict):
    """A conflict of ``gw/ops.port_conflicts`` is the router itself listening (on and every pid in its cgroup): the
    checks of the site never take it for nginx of the site — the same name in ``ss`` (С-9 REV-C2)."""
    pids = (conflict or {}).get("pids") or []
    return enabled() and (conflict or {}).get("kind") == "listener" and bool(pids) and all(in_router(x) for x in pids)


def site_refusal(behind):
    """С-9 REV-C2, for ``site mode site`` (site/ops.py, before anything changes): the router on and the site about to
    hold TCP 443 itself (VLESS not in front of it — a layout the router cannot share) — the words of the refusal, ""
    when the site may go on (the router off, or VLESS goes in front of the site: layout (a), the router stays)."""
    if behind or not enabled():
        return ""
    return tr("gw_sni443.why.site_takes_443")


def takes_443(cfg):
    """The config of xray about to run listens on TCP 443 itself (not on a socket behind the router): the router must
    have let 443 go first — two cannot bind it (xray would not start at all)."""
    from ..site import front
    for ib in (cfg or {}).get("inbounds") or []:
        if isinstance(ib, dict) and ib.get("port") == PORT and front._on_tcp(ib) \
                and not str(ib.get("listen") or "").startswith("/"):
            return True
    return False


# ── switching on and off (SPEC-TT §5.3) ─────────────────────────────────────

WAIT_ROUTER_S = 5.0                             # s at most: the router binds 443 after ``enable --now``
OPENSSL_TIMEOUT = 15


def _now():
    from ..site import front
    return front._clock()


def _pause(s):
    from ..site import front
    front._sleep(s)


def _wait_router(runner, limit=WAIT_ROUTER_S):
    """The router listens on 443 and nobody else does — by the fact (``ss``), polled. -> "" | the problem in words."""
    from ..site import front
    start = _now()
    while True:
        rows = listeners(runner)
        if rows is None:
            return ""                                   # no ss: not known — the unit runs, as before
        other = [r for r in rows if not r[2]]
        if rows and not other:
            return ""
        if _now() - start >= limit:
            if other:
                return tr("gw_sni443.err.other_443", who=front._whos([(p, q) for p, q, _ in other],
                                                                      most=front.HELD_PIDS_SHOWN))
            return tr("gw_sni443.err.not_listening")
        _pause(front.WAIT_443_STEP_S)


def _pem_blocks(text):
    return re.findall(r"-----BEGIN CERTIFICATE-----\s+([A-Za-z0-9+/=\s]+?)-----END CERTIFICATE-----", text or "")


def _cert_seen(runner, p):
    """Layout (a): the router hands the domain to xray TLS — ``openssl s_client -servername <domain>`` through 443 gets
    the certificate of the site (the first of its fullchain). -> "" | the problem. No openssl — not checked."""
    if p["scheme"] != "a" or not runner.which("openssl"):
        return ""
    from ..site import model as site_model
    domain = [n for n, b in p["routes"] if b == "tls"]
    want = _pem_blocks(util.read_text(site_model.fullchain_path()))
    if not domain or not want:
        return ""
    res = runner.run(["openssl", "s_client", "-connect", "%s:%d" % (LOOPBACK, PORT), "-servername", domain[0]],
                     input="", timeout=OPENSSL_TIMEOUT)
    got = _pem_blocks((res.out or "") + "\n" + (res.err or ""))
    if got and "".join(got[0].split()) == "".join(want[0].split()):
        return ""
    return tr("gw_sni443.err.cert", domain=domain[0])


def _snapshot(runner, st, p, via):
    """What 443 was before the router (SPEC-TT §5.3 «снимок»): the layout, its owner by ``ss``, the port and the mode of
    VLESS, TrustTunnel «на 443», the routes of the map. No secret."""
    rows = listeners(runner)
    return {"on": True, "at": util.now_iso(), "via": via, "scheme": p["scheme"],
            "owner": sorted(set(x for procs, _, _ in rows or [] for x in procs)) if rows is not None else None,
            "vless": _vless(st), "tt": p.get("tt"), "six": p["six"],
            "routes": [[n, b] for n, b in p["routes"]], "default": p["default"]}


def _apply_xray(runner):
    """xray (and nft) drawn again from the state — behind the router or back on 443 by ``enabled()``. KaskadError —
    xray did not take it."""
    from . import ops as gops
    from . import xray
    res = gops.apply_all(runner)
    if res.get("xray_error") or not xray.applied_ok(res.get("xray")):
        why = res.get("xray_error") or "; ".join(w for w in res.get("warnings") or [] if isinstance(w, str)) or "?"
        raise KaskadError(tr("gw_sni443.err.xray", error=util.redact(str(why))[:300]))
    return res


def _gw_on():
    from .. import state
    from . import model
    try:
        return model.enabled(state.load())
    except Exception:                                   # noqa: BLE001 — an unreadable state: not known, not on
        return False


def _sync_watch(runner):
    """The watchdog timer of gw/inbounds/tt.py (``sync_watch``) runs while TrustTunnel or the router does (SPEC-TT
    §5.3, §8 С2); the module not in this build — nothing. Never raises."""
    import importlib
    import importlib.util
    try:
        if importlib.util.find_spec("kaskad.gw.inbounds.tt") is None:
            return None
        fn = getattr(importlib.import_module("kaskad.gw.inbounds.tt"), "sync_watch", None)
        if not callable(fn):
            return None
        from .. import state
        from .inbounds import tunnel
        return fn(runner, enabled() or tunnel.wanted(state.load(), "tt"))
    except Exception as e:                              # noqa: BLE001 — another step's module: a line, not a failure
        util.log_tr("gw_sni443.log.watch_failed", error=util.redact(str(e))[:200])
        return None


def public(p):
    """A plan for the panel, the CLI and the price: no paths of the machine."""
    return {"ok": p["ok"], "why": p["why"], "text": why_text(p), "scheme": p["scheme"],
            "routes": [[n, b] for n, b in p["routes"]], "default": p["default"], "six": p["six"],
            "install": list(p.get("install") or []), "tt": bool(p.get("tt"))}


def price_text(p):
    """What the switching on does, said before it (SPEC-TT §5.3 «с ценой до действия»)."""
    parts = [tr("gw_sni443.price.%s" % p["scheme"])]
    if p.get("install"):
        parts.append(tr("gw_sni443.price.install", packages=", ".join(p["install"])))
    parts.append(tr("gw_sni443.price.rollback"))
    return " ".join(parts)


def on(runner, yes=False, via="cli"):
    """Switch the shared 443 on (an action of the person only; SPEC-TT §5.3): under the lock of the transitions of
    VLESS (``site.front.vless_guard``). The plan with nginx asked (``stream_info``) — a reason it cannot (``site_on_443``,
    ``busy_443``, ``bad_name``, ``no_stream``) is a CONFLICT with it; without ``yes`` — a CONFLICT «confirm» with the
    price. Then: nginx and its module when missing, the user, the directory of the sockets, the config tested
    (``nginx -t``), the unit written (not started) — a failure here changes nothing. The snapshot (sni443.json 0600,
    ``"on": true``) → xray drawn again behind the router → ``wait_443_free`` (xray counted: nobody may hold 443) → the
    router up → the check: 443 is the router's alone, (a) — the domain answers with the certificate of the site. Any
    failure after the snapshot — back by it (``_back``: the router away, xray back on 443) and KaskadError with the
    reason and how the way back went. -> {"ok", "changed", "scheme", "routes", …}."""
    from .. import state
    from ..errors import ConflictError
    from ..site import front
    from . import model
    with front.vless_guard(runner):
        st = state.load()
        if not model.enabled(st):
            raise KaskadError(tr("gw_ops.err.gw_off"))
        if enabled():
            return dict(public(plan(st)), ok=True, changed=False, refresh=refresh(runner))
        p = plan(st, stream=stream_info(runner))
        if not p["ok"]:
            raise ConflictError(why_text(p), data={"need": p["why"], "kind": "sni443", "plan": public(p)})
        if not yes:
            raise ConflictError(price_text(p), data={"need": "confirm", "kind": "sni443", "plan": public(p)})
        if p["install"]:
            p = plan(st, stream=ensure_stream(runner))
            if not p["ok"] or p["install"]:
                raise KaskadError(why_text(p) or tr("gw_sni443.why.no_stream"))
        ensure_user(runner)
        with _must_lock():                              # the steps of the router: no round of the watchdog in them
            try:
                _prepare(runner, st, p)
                snap = _snapshot(runner, st, p, via)
                util.atomic_write(state_path(), json.dumps(snap, sort_keys=True) + "\n", 0o600)
            except Exception:
                _unprepare(runner)                      # nothing of the router left behind a refusal (REV-C2 П-6)
                raise
        try:
            _apply_xray(runner)                         # the locks of state and xray: outside the lock of the router
            with _must_lock():
                front.wait_443_free(runner, xray_too=True)
                got = runner.run(["systemctl", "enable", "--now", UNIT])
                if not got.ok:
                    raise KaskadError(tr("gw_sni443.err.start", unit=UNIT,
                                         error=util.redact(" ".join((got.err or got.out or "").split())[:300])))
                problem = _wait_router(runner) or _cert_seen(runner, p)
                if problem:
                    raise KaskadError(problem)
        except Exception as e:                          # noqa: BLE001 — every failure goes back by the snapshot
            why = util.redact(str(e))[:300] or e.__class__.__name__
            back = _back(runner, why)
            util.log_tr("gw_sni443.log.on_failed", why=why, back=back["text"])
            raise KaskadError(tr("gw_sni443.err.on_failed", why=why, back=back["text"]),
                              data={"need": "failed", "kind": "sni443", "restored": back["ok"]})
        _sync_watch(runner)
        util.log_tr("gw_sni443.log.on", scheme=p["scheme"], routes=", ".join(n for n, _ in p["routes"]) or "-",
                    default=p["default"])
        return dict(public(p), ok=True, changed=True)


def _prepare(runner, st, p):
    """Before the snapshot (nothing runs differently yet): the directory of the sockets, the config tested by nginx
    (its pid and its relays in /run/kaskad-gw-sni, made first — ``ensure_run_dir``), the unit written and not
    started. KaskadError — the switching on stops here."""
    ensure_sock_dir()
    util.ensure_dir(paths.P(CONF_DIR), 0o755)
    util.atomic_write(conf_path(), render(st, p), 0o644)
    ensure_run_dir()
    res = runner.run([NGINX, "-t", "-c", conf_path(), "-e", "stderr"], timeout=60)
    if not res.ok:
        why = " ".join((res.err or res.out or "").split())[:300] or "rc %s" % res.rc
        raise KaskadError(tr("gw_sni443.err.conf", error=util.redact(why)))
    if gsys.write_unit(UNIT, unit_text()):
        runner.run(["systemctl", "daemon-reload"])


def _unprepare(runner):
    """What ``_prepare`` left (best effort, never raises): the config, the sockets' directory, the directory of the
    test (``drop_run_dir``), the unit file."""
    shutil.rmtree(paths.P(CONF_DIR), ignore_errors=True)
    drop_sock_dir()
    try:
        drop_run_dir(runner)
        if os.path.lexists(gsys.unit_path(UNIT)):
            os.unlink(gsys.unit_path(UNIT))
            runner.run(["systemctl", "daemon-reload"])
    except OSError:
        pass


def _back(runner, why):
    """The way back by the snapshot (a failed switching on, or ``leave``): the router away and the state off (``off``;
    a unit that would not stop keeps both — xray is then NOT drawn back on 443, it stays behind the router), the
    reason noted, xray drawn again on 443, and the former owner of 443 seen there again (``ss``). Never raises.
    -> {"ok", "errors", "text"}."""
    errors = []
    try:
        off(runner)                     # a router that would not stop keeps the state on: xray stays behind it
    except KaskadError as e:
        errors.append(str(e))
    if not enabled():
        if why:
            try:
                _mark_off({"failed": {"at": util.now_iso(), "why": why}})
            except KaskadError:
                pass                    # the reason is in the journal and in the answer anyway
        from .. import state
        from . import model
        if model.enabled(state.load()):             # the gateway off: ``gw enable`` draws xray on 443 from the state
            try:
                _apply_xray(runner)
            except KaskadError as e:
                errors.append(str(e))
    owner = _read_state().get("owner") if not errors and _gw_on() else None
    if owner:
        rows = listeners(runner)
        if rows is not None and not [x for procs, _, _ in rows for x in procs if x in owner]:
            errors.append(tr("gw_sni443.err.owner_gone", who=", ".join(owner)))
    _sync_watch(runner)
    text = tr("gw_sni443.back.ok") if not errors else tr("gw_sni443.back.failed", errors="; ".join(errors))
    return {"ok": not errors, "errors": errors, "text": text}


def leave(runner, via="cli"):
    """Switch the shared 443 off (``kaskadctl site shared443 off``, the panel — step С3; works with the panel broken):
    under the lock of the transitions, the reverse of ``on`` — the router away first (443 free), then xray back on 443
    itself, the former owner checked. -> {"ok", "changed", "errors", "text"}; nothing on and nothing of the router on
    the disk — changed False (a state that says off with the reason of a failed switching on is no change, REV-C2
    П-3)."""
    from ..site import front
    with front.vless_guard(runner):
        if not enabled() and not _present():
            return {"ok": True, "changed": False, "errors": [], "text": ""}
        back = _back(runner, "")
        util.log_tr("gw_sni443.log.left", via=via, back=back["text"])
        res = dict(back, changed=True)
    res["tt"] = _tt_leave(runner, res)
    return res


def _tt_leave(runner, res):
    """The shared 443 is off (R-3317-TT-C3 §4 п. 4а, the joint): TrustTunnel «на 443» goes back to its own port — the
    tick cleared (no silent way back to 443 when the router comes again), then ``gw apply`` (the gateway on): its
    listener, UFW and links are those of the port, and ``mark_link`` marks its devices «ждут новых настроек». Outside
    the lock of VLESS (an apply takes it). -> True when TrustTunnel was «на 443»; a failure — a line of ``errors``, and
    ``text`` says it (REV-3317-TT-join З-1: never «Всё возвращено как было»; any exception — words, not a trace: the
    router is already away)."""
    from .. import state
    from . import model, registry
    ad = registry.get("tt")
    if ad is None or not hasattr(ad, "on443_wanted"):
        return False
    try:
        with state.transaction() as st:
            rec = (model.gw(st).get("inbounds") or {}).get("tt")
            if not isinstance(rec, dict) or rec.get("on443") is not True:
                return False
            rec["on443"] = False
            gw_on = model.enabled(st)
        if gw_on:
            from . import ops
            ops.apply_all(runner)
    except Exception as e:                              # noqa: BLE001 — said in the answer (the CLI and the panel fail)
        why = util.redact(str(e) or type(e).__name__)[:300]
        line = tr("gw_sni443.tt_back_failed", error=why)
        res["text"] = tr("gw_sni443.back.tt_failed", error=why) if res.get("ok", True) else \
            "%s %s" % (res.get("text") or "", line)
        res["ok"] = False
        res.setdefault("errors", []).append(line)
    return True


def off_price(st):
    """What switching the shared 443 off costs besides 443 back to its owner (З-2 REV-C3): TrustTunnel «на 443» answers
    through the router — its links on 443 stop working and its devices need new settings (the hard mark ``link`` is the
    inbound's, the joint). -> the words, "" — nothing to say (the panel switches off without a dialog then)."""
    return tr("gw_sni443.off_price") if enabled() and _tt(st) is not None else ""


def give_way(runner, why):
    """The safety net of site/front.py: a layout the router cannot share any more (the site took 443 with Reality next
    to it, VLESS off with the site on, another inbound on 443, a domain that is not a name) — the router lets 443 go
    by itself (``off``: no apply here, the caller is inside one), the journal says why. -> a warning for people ("" —
    the router stayed: its unit could not stop, KaskadError raised then). ``off`` takes the lock of the transitions
    (a round of the watchdog finishes first); the timer after it, outside the lock."""
    off(runner)
    _sync_watch(runner)
    util.log_tr("gw_sni443.log.gave_way", why=why or "-")
    return tr("gw_sni443.gave_way", why=why or "-")


def refresh(runner):
    """The map follows the node (SPEC-TT §5.2: a switch TLS ↔ Reality, the site on or off, TrustTunnel «на 443»
    change only the map): the config drawn again and, when it differs, written and re-read (``reload`` — HUP, the open
    connections stay). Off, or a layout that cannot share 443 — nothing (``give_way``'s). -> "none" | "written" |
    "reloaded"."""
    from .. import state
    if not enabled():
        return "none"
    p = plan(state.load())
    if not p["ok"]:
        return "none"
    text = render(state.load(), p)
    if util.read_text(conf_path()) == text:
        return "none"
    util.ensure_dir(paths.P(CONF_DIR), 0o755)
    util.atomic_write(conf_path(), text, 0o644)
    if gsys.unit_active(runner, UNIT):
        runner.run(["systemctl", "reload", UNIT])
        util.log_tr("gw_sni443.log.reloaded")
        return "reloaded"
    return "written"


def ver():
    """``ver`` of the shared 443 for the writes of the panel (``PUT /api/site/shared443``): the state file as it is —
    every switching on or off writes a new one (``at``, ``failed``); 12 hex (``policy_ops.ver_of``)."""
    from .policy_ops import ver_of
    return ver_of({"sni443": _read_state()})


def status(runner, stream=False):
    """For the card «Домен и сайт», ``kaskadctl site shared443 status`` and the SSH menu (step С3): {"on", "plan"
    (public), "unit" (active), "holds" (443 is the router's alone | None — not known), "map_ok", "snapshot" {scheme,
    owner, at, via, failed}, "before_rollback" (the line «Перед откатом версии» while on), "ver", "price" (what the
    switching on does — while off and possible), "domain", "site" (the site on), "udp" [titles on UDP 443], "tt"
    {"host", "on443"} | None (TrustTunnel installed and on: the name of «на 443» — ticked or not, "" — not known),
    "busy" (a transition or a round of the watchdog holds the lock: the state is not the end one yet)}. ``stream`` —
    nginx asked (``nginx -V``) while off: the reason ``no_stream`` and the packages to install are known before the
    click. Read-only."""
    from .. import state
    from ..site import model as site_model
    st = state.load()
    doc = _read_state()
    on_ = enabled()
    p = plan(st, stream=stream_info(runner) if stream and not on_ else None)
    site = site_model.peek(st)
    tt = None
    if _tt_wanted(st):
        tt = {"host": (p.get("tt") or {}).get("host") or _tt_name(st, _name(site["domain"])), "on443": p.get("tt") is not None}
    out = {"on": on_, "plan": public(p), "unit": None, "holds": None, "map_ok": None,
           "snapshot": dict((k, doc.get(k)) for k in ("scheme", "owner", "at", "via", "failed") if k in doc),
           "before_rollback": tr("gw_sni443.before_rollback") if on_ else "", "ver": ver(),
           "price": price_text(p) if p["ok"] and not on_ else "", "domain": _name(site["domain"]),
           "site": site["mode"] == "site", "udp": _udp_443(st), "tt": tt, "busy": busy()}
    if on_:
        out["unit"] = gsys.unit_active(runner, UNIT)
        rows = listeners(runner)
        out["holds"] = None if rows is None else bool(rows) and all(r[2] for r in rows)
        try:
            out["map_ok"] = p["ok"] and util.read_text(conf_path()) == render(st, p)
        except KaskadError:
            out["map_ok"] = False
    return out


def status_lines(doc):
    """``kaskadctl site shared443 status`` for people: on or off, the map, what is wrong, the line before a rollback;
    off — whether it can go on and where (only in the panel, Р-13)."""
    p = doc.get("plan") or {}
    to = lambda b: TO.get(b) or tr("gw_sni443.cli.close")      # noqa: E731
    routes = ", ".join("%s → %s" % (n, to(b)) for n, b in p.get("routes") or []) or "—"
    if not doc.get("on"):
        lines = [tr("gw_sni443.cli.off")]
        lines.append(tr("gw_sni443.cli.can") if p.get("ok") else tr("gw_sni443.cli.cannot", why=p.get("text") or "?"))
        failed = (doc.get("snapshot") or {}).get("failed")
        if isinstance(failed, dict) and failed.get("why"):
            lines.append(tr("gw_sni443.cli.failed", at=failed.get("at") or "?", why=failed["why"]))
        return lines
    lines = [tr("gw_sni443.cli.on", scheme=p.get("scheme") or "?"),
             tr("gw_sni443.cli.routes", routes=routes, default=to(p.get("default")))]
    if doc.get("unit") is False:
        lines.append(tr("gw_sni443.cli.unit_down", unit=UNIT))
    elif doc.get("holds") is False:
        lines.append(tr("gw_sni443.cli.not_alone"))
    if doc.get("map_ok") is False:
        lines.append(tr("gw_sni443.cli.map_old") if p.get("ok") else tr("gw_sni443.cli.cannot_now", why=p.get("text") or "?"))
    lines.append(doc.get("before_rollback") or tr("gw_sni443.before_rollback"))
    return lines


# ── the watchdog (``kaskadctl gw tt watch``, SPEC-TT §5.3, Р-14) ───────────────

def check(runner, repair=True):
    """One round of the watchdog of the shared 443 — the contract of ``gw/inbounds/tt.py watch_round`` (it calls
    ``check(runner)``, so ``repair`` is on by default): -> {"ok", "action" ("none" | "reloaded" | "restarted"),
    "error"?, "problems": [...]?}. Off — no command at all: {"ok": True, "action": "none"}. On: the map is the one of
    the node (else written and re-read), the unit runs and 443 is its alone (else ``reset-failed`` + ``restart`` and a
    line of the journal «Общий 443: перезапущен разборщик»). ``repair`` False — only says what is wrong. A layout that
    cannot share 443 is not repaired here (the next apply of xray lets 443 go, ``give_way``) — said as an error.

    REV-C2: the gateway off or xray not running — nothing to do (the router lives with xray, С-2); another program on
    443 — an error and never a restart, a unit not running is stopped (its own retries would take 443 the moment that
    program lets it go, С-3: ``"stopped": True``); the lock of the transitions held (``on``, ``off``) — the round is
    skipped ({"ok": True, "action": "none", "busy": True}), else taken without waiting and «on» read again under it
    (С-4); only the unit file differing — written and daemon-reload, no restart (П-7). Never raises."""
    if not enabled():
        return {"ok": True, "action": "none"}
    try:
        with _locked(wait=0) as got:
            if not got:
                return {"ok": True, "action": "none", "busy": True}
            if not enabled():                           # switched off while the round waited for nothing
                return {"ok": True, "action": "none"}
            return _check(runner, repair)
    except Exception as e:                              # noqa: BLE001 — the timer runs every minute: a line, not a crash
        return {"ok": False, "action": "none", "error": util.redact(str(e))[:300]}


def _check(runner, repair):
    from .. import state
    from . import model
    st = state.load()
    if not model.enabled(st) or not gsys.unit_active(runner, XRAY_UNIT):
        return {"ok": True, "action": "none"}
    p = plan(st)
    if not p["ok"]:
        return {"ok": False, "action": "none", "error": why_text(p)}
    problems = []
    text = render(st, p)
    map_ok = util.read_text(conf_path()) == text
    if not map_ok:
        problems.append("map")
    unit_ok = os.path.exists(gsys.unit_path(UNIT)) and util.read_text(gsys.unit_path(UNIT)) == unit_text()
    if not unit_ok:
        problems.append("unit_file")
    active = gsys.unit_active(runner, UNIT)
    if not active:
        problems.append("unit")
    rows = listeners(runner)                            # always: a unit not running beside another program too (С-3)
    holds = not active or rows is None or any(r[2] for r in rows)
    if not holds:
        problems.append("443")
    other = [(procs, pids) for procs, pids, mine in rows or [] if not mine]
    if other:                                           # a restart of the router never moves another program off 443
        from ..site import front
        out = {"ok": False, "action": "none", "problems": problems + ["other"],
               "error": tr("gw_sni443.err.other_443", who=front._whos(other, most=front.HELD_PIDS_SHOWN))}
        if repair and not active:
            runner.run(["systemctl", "stop", UNIT])
            out["stopped"] = True
        return out
    if not problems:
        return {"ok": True, "action": "none"}
    if not repair:
        return {"ok": False, "action": "none", "problems": problems, "error": ", ".join(problems)}
    action = "none"
    if not map_ok:
        util.ensure_dir(paths.P(CONF_DIR), 0o755)
        util.atomic_write(conf_path(), text, 0o644)
    if not unit_ok and gsys.write_unit(UNIT, unit_text()):
        runner.run(["systemctl", "daemon-reload"])      # the new file runs from the next start (П-7)
    if not active or not holds:
        runner.run(["systemctl", "reset-failed", UNIT])
        runner.run(["systemctl", "enable", UNIT])
        res = runner.run(["systemctl", "restart", UNIT])
        action = "restarted"
        util.log_tr("gw_sni443.log.restarted", problems=", ".join(problems))
        if not res.ok:
            why = " ".join((res.err or res.out or "").split())[:300] or "rc %s" % res.rc
            return {"ok": False, "action": action, "problems": problems,
                    "error": tr("gw_sni443.err.start", unit=UNIT, error=util.redact(why))}
        problem = _wait_router(runner)
        if problem:
            return {"ok": False, "action": action, "problems": problems, "error": problem}
    elif not map_ok:
        runner.run(["systemctl", "reload", UNIT])
        action = "reloaded"
        util.log_tr("gw_sni443.log.reloaded")
    return {"ok": True, "action": action, "problems": problems}
