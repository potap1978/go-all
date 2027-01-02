"""The exits of TrustTunnel (SPEC-TT §3.3–3.5, step Х2): one sidecar ``trusttunnel_client`` per key ``tt://`` of the pool.

    device ─► inbound ─► xray: the rule of the user/group ─► gx-<id>: socks to 127.0.0.1:TTC_PORT_BASE+N, sockopt.mark
    TT_MARK ─► kaskad-gw-ttc@<id> (user kaskad-ttc, SOCKS listener only) ─► HTTP/2 or HTTP/3 ─► the server of the key

* The binary — gw/ttbin.py (``client``: pinned trusttunnel_client, SHA-256 of the archive and gpgv).
* The config /etc/kaskad/gw/ttc/<id>.toml (root, 0600; the directory 0700) reaches the service as a systemd credential
  (``LoadCredential``, as the config of xray): the user of the service never reads the file. Every string goes through
  ``ttbin.toml_str`` — no value of a key of someone else leaves its line. ``killswitch_enabled = false`` (an exit is no
  device: without its server the observatory of xray gives ``block``), the fields of the key as the parser checked them
  (``tt_fields``: has_ipv6 as the key says, upstream_protocol as a string), the SOCKS listener on 127.0.0.1 with a login
  and a password of its own.
* The login and the password of that listener are derived, not stored (deviation from SPEC-TT §3.3 «секрет
  exit.<id>.ttc», reported): HMAC-SHA-256 of the line of the key (root's alone: /etc/kaskad is 0700) and the id of the
  exit. The pool, the render of xray and the collector never write secrets.json (no secret to make under no lock, none
  to forget when the key goes); a changed line is a changed config anyway.
* The unit template kaskad-gw-ttc@.service (the name falls under the glob of a full removal ``kaskad-gw-*.service``):
  ``ExecCondition=+kaskadctl gw tt-ok`` (a version of Kaskad that does not know TrustTunnel never starts it), the
  hardening of SPEC-TT §3.3, MemoryMax.
* Ports: TTC_PORT_BASE + the index of the exit (13101…13332; nothing of the node there — a test); at most MAX_TT_EXITS
  keys get a sidecar (``slots``: the first ones by their line, both files of the pool).
* ``ensure`` keeps the sidecars of the pool whole (``exits.ensure_legs`` calls it — the joint С-6): the wanted ones run
  with their config, the others are stopped and taken away. The collector (``force`` False) never downloads, never
  makes a user, never waits — it only starts, restarts and stops; ``gw apply`` (``force``) does all of it.
* ``nft_rules`` — gw/ttnet.py draws them: the exceptions of TT_MARK before the loopback guard of xray (TCP to the ports
  of the sidecars, UDP to the relay the sidecar binds itself), the ports of the sidecars for root and xray only, the
  fence of the sidecar (only global addresses, DNS aside; ``ct direction original`` — the answers to xray pass).
"""

import hashlib
import hmac
import os
import re
import time

from .. import paths, util
from ..errors import KaskadError
from ..i18n import tr
from . import exits, ttbin
from . import sys as gsys

PROTO = "trusttunnel"               # ``proto`` of an xray exit of TrustTunnel (the parser's link_proto)
WHICH = "client"                    # the program of gw/ttbin.py
USER = "kaskad-ttc"                 # the system user of the sidecars (no login, no home)
TEMPLATE = "kaskad-gw-ttc@.service"
UNIT_PREFIX = "kaskad-gw-ttc@"
CONF_DIR = "/etc/kaskad/gw/ttc"
CRED = "ttc.toml"                   # the name of the credential (LoadCredential) — %d/ttc.toml in ExecStart
TTC_PORT_BASE = 13100               # the SOCKS listener of the sidecar of exit N: 127.0.0.1:13100+N
MAX_TT_EXITS = 8                    # keys of TrustTunnel with a sidecar (a process each)
TT_MARK = 0x2f1                     # SO_MARK of the socks outbounds gx-<id> of TrustTunnel: no ip rule, no route mark
MEMORY_HIGH = "96M"                 # soft reclaim margin before MemoryMax under cgroup v2
MEMORY_MAX = "128M"                 # of one sidecar (the stand measures it, SPEC-TT §11)
LISTEN = "127.0.0.1"
UP_STAMP = "ttc-%s.up"              # /run/kaskad/gw: when the sidecar was (re)started — LEG_GRACE of the joint С-6
DNS_PORT = 53
BRIDGE_PORT = 13090                 # = gw/inbounds/tt.py TT_BRIDGE_PORT (the SOCKS bridge of the inbound, step В2; a test)
NOLOGIN = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false")
EPHEMERAL = "/proc/sys/net/ipv4/ip_local_port_range"
EPHEMERAL_DEFAULT = (32768, 60999)
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}\Z")    # an id of an exit (e-<10 hex>): a file name and a unit instance
_HMAC_TAG = b"kaskad-ttc/1"
# the codes of the parser (``link_problem``) a key of TrustTunnel alone has, or has in its own words (SPEC-TT §2)
CODES = ("tt_version", "tt_sub_only", "tt_auth_key", "tt_insecure", "toml_unsupported", "bad_addr", "self_ep")


def _getpwnam(name):
    import pwd
    return pwd.getpwnam(name)


# ── what an exit of TrustTunnel is ─────────────────────────────────────────

def problem_code(code):
    """(key, args) of the words of ``code`` of the parser for a key of TrustTunnel (gw_exit_tt.json); None — a code of
    every protocol, ``exits._problem_code`` says it. The joint С-6 asks it from ``exits._problem_code`` for ``proto ==
    PROTO`` (the preview, a problem of the pool, a key of a subscription left out)."""
    if code not in CODES:
        return None
    return "gw_exit_tt.code." + code, ({"version": ttbin.version(WHICH)} if code == "tt_auth_key" else {})


def is_tt_line(line):
    s = str(line or "").strip()
    return "://" in s and s.split("://", 1)[0].lower() == "tt"


def is_tt(e):
    """An exit of the pool through a sidecar: the kind xray with the protocol of TrustTunnel."""
    return exits.is_xray(e) and e.get("proto") == PROTO


def safe_id(eid):
    return isinstance(eid, str) and bool(_ID.match(eid))


def port_of(index):
    return TTC_PORT_BASE + int(index)


def unit_of(eid):
    if not safe_id(eid):
        raise KaskadError(tr("gw_exit_tt.err.id", id=str(eid)[:60]))
    return "%s%s.service" % (UNIT_PREFIX, eid)


def conf_dir():
    return paths.P(CONF_DIR)


def conf_path(eid):
    unit_of(eid)                                        # the same check of the id
    return os.path.join(conf_dir(), eid + ".toml")


def slot_lines(pool=None):
    """[(index, line)] of the lines of TrustTunnel that may have a sidecar: the first MAX_TT_EXITS of them by their
    number (upstream.txt, then upstream-ru.txt — exits 1…, 201…). ``pool`` — {role: [lines]} (default: the files).
    Read without the parser: nft (``nft_rules``) and ``ensure`` count the same."""
    out = []
    for role in exits.ROLES:
        lines = (pool or {}).get(role) if pool is not None else exits.pool_lines(role)
        for n, line in enumerate(lines or [], 1):
            if is_tt_line(line) and len(out) < MAX_TT_EXITS:
                out.append((exits.index_base(role) + n, line))
    return out


def slots(pool=None):
    return [i for i, _ in slot_lines(pool)]


def ports(pool=None):
    return [port_of(i) for i in slots(pool)]


def creds(e):
    """(login, password) of the SOCKS listener of the sidecar of ``e``: 24 hex characters each, HMAC-SHA-256 of its
    line and its id (see the module notes) — the same in the outbound of xray and in the config of the sidecar."""
    key = str(e.get("line") or "").strip().encode("utf-8", "surrogateescape")
    eid = str(e.get("id") or "").encode("ascii", "replace")
    if not key or not eid:
        raise KaskadError(tr("gw_exit_tt.err.no_line"))

    def mac(what):
        return hmac.new(key, _HMAC_TAG + b"|" + what + b"|" + eid, hashlib.sha256).hexdigest()[:24]
    return mac(b"user"), mac(b"pass")


def outbound(e, idx=None):
    """The outbound of xray of an exit of TrustTunnel: socks to its sidecar on 127.0.0.1:TTC_PORT_BASE+N with the login
    of the listener, SO_MARK TT_MARK (the exceptions of gw/ttnet.py let only this mark of xray reach the port; UDP —
    through the UDP ASSOCIATE of the sidecar)."""
    idx = e.get("index") if idx is None else idx
    if not isinstance(idx, int) or isinstance(idx, bool) or not 0 < idx <= exits.RU_INDEX_BASE + exits.RU_MAX:
        raise KaskadError(tr("gw_exit_tt.err.index", index=str(idx)[:20]))
    user, pw = creds(e)
    return {"protocol": "socks", "tag": e["tag"],
            "settings": {"servers": [{"address": LISTEN, "port": port_of(idx), "users": [{"user": user, "pass": pw}]}]},
            "streamSettings": {"sockopt": {"mark": TT_MARK}}}


# ── the config and the unit ────────────────────────────────────────────────

def _b(v):
    return "true" if v else "false"


def conf_text(fields, port, user, pw):
    """The config of a sidecar (TOML; every string through ttbin.toml_str). ``fields`` — ``tt_fields`` of the parser
    (checked: hostname, addresses, custom_sni, has_ipv6, username, password, certificate as PEM, upstream_protocol as
    "http2"/"http3", anti_dpi, client_random_prefix); skip_verification is always false (the parser refuses a key
    without the check of the certificate)."""
    q = ttbin.toml_str
    proto = fields.get("upstream_protocol")
    if proto not in ("http2", "http3"):
        raise KaskadError(tr("gw_exit_tt.err.fields", field="upstream_protocol"))
    addrs = [a for a in fields.get("addresses") or [] if isinstance(a, str) and a]
    for k in ("hostname", "username", "password"):
        if not isinstance(fields.get(k), str) or not fields.get(k):
            raise KaskadError(tr("gw_exit_tt.err.fields", field=k))
    if not addrs:
        raise KaskadError(tr("gw_exit_tt.err.fields", field="addresses"))
    lines = ['loglevel = "info"', 'vpn_mode = "general"', "killswitch_enabled = false", "exclusions = []", "",
             "[endpoint]",
             "hostname = %s" % q(fields["hostname"]),
             "addresses = [%s]" % ", ".join(q(a) for a in addrs)]
    if fields.get("custom_sni"):
        lines.append("custom_sni = %s" % q(fields["custom_sni"]))
    lines += ["has_ipv6 = %s" % _b(fields.get("has_ipv6", True)),
              "username = %s" % q(fields["username"]),
              "password = %s" % q(fields["password"]),
              "skip_verification = false",
              "certificate = %s" % q(fields.get("certificate") or ""),
              "upstream_protocol = %s" % q(proto),
              "anti_dpi = %s" % _b(fields.get("anti_dpi")),
              "client_random = %s" % q(fields.get("client_random_prefix") or ""),
              "",
              "[listener.socks]",
              "address = %s" % q("%s:%d" % (LISTEN, int(port))),
              "username = %s" % q(user),
              "password = %s" % q(pw),
              ""]
    return "\n".join(lines)


def unit_text():
    """The template kaskad-gw-ttc@.service (instance = the id of the exit)."""
    return "\n".join([
        "[Unit]",
        "Description=Kaskad 3 gateway: TrustTunnel exit %%i (trusttunnel_client %s)" % ttbin.version(WHICH),
        "After=network-online.target kaskad-net.service",
        "Wants=network-online.target",
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=simple",
        "User=%s" % USER,
        "Group=%s" % USER,
        "ExecCondition=+%s gw tt-ok" % paths.kaskadctl(),
        "LoadCredential=%s:%s/%%i.toml" % (CRED, conf_dir()),
        "ExecStart=%s --config %%d/%s" % (ttbin.binary_path(WHICH), CRED),
        "Restart=always",
        "RestartSec=2",
        "MemoryHigh=%s" % MEMORY_HIGH,
        "MemoryMax=%s" % MEMORY_MAX,
        "LimitNOFILE=65536",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "ProtectHome=true",
        "PrivateTmp=true",
        "CapabilityBoundingSet=",
        "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


# ── the user ───────────────────────────────────────────────────────────────

def uid():
    try:
        u = int(_getpwnam(USER).pw_uid)
    except (KeyError, TypeError, ValueError, AttributeError, ImportError):
        return None
    return u if u > 0 else None


def ensure_user(runner):
    """The system user kaskad-ttc (no home, no shell, its own group); created if missing. -> its uid."""
    have = uid()
    if have is not None:
        return have
    shell = next((s for s in NOLOGIN if os.path.exists(s)), NOLOGIN[0])
    res = runner.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
                      "--shell", shell, USER])
    have = uid()
    if have is None:
        why = " ".join((res.err or res.out or "").split())[:200] or tr("gw_exit_tt.bin.rc", rc=res.rc)
        raise KaskadError(tr("gw_exit_tt.err.user", user=USER, error=util.redact(why)))
    util.log_tr("gw_exit_tt.log.user", user=USER, uid=have)
    return have


# ── keeping the sidecars whole ─────────────────────────────────────────────

def banned(st=None):
    """``kaskadctl gw tt-down`` took TrustTunnel away (step В4, the joint С-6): no sidecar, no outbound of one in
    ``exits.pool`` and no rule of the exits in nft until TrustTunnel is switched on again — the one ban of the state,
    gw/inbounds/tt.py ``down_banned`` (``st`` None — read here; an unreadable state bans nothing)."""
    from .inbounds import tt
    if st is None:
        from .. import state
        try:
            st = state.load()
        except Exception:                               # noqa: BLE001 — the state is told by its own readers
            return False
    return tt.down_banned(st)


def wanted(st, pool_exits, pool=None):
    """The exits of TrustTunnel that must have a running sidecar: parsed (no problem), enabled for the gateway, in one
    of the ``slots``, a safe id. ``st`` None — every exit counts as enabled."""
    from . import model
    room = set(slots(pool))
    out = []
    for e in pool_exits or []:
        if not is_tt(e) or e.get("problem") or e.get("index") not in room or not safe_id(e.get("id")):
            continue
        if st is not None and not model.exit_pref(st, e["id"])["enabled"]:
            continue
        out.append(e)
    return sorted(out, key=lambda e: e["index"])


def present():
    """The ids of the sidecars on this machine: their configs and their links in *.wants (what a crash in the middle
    may leave)."""
    ids = set()
    try:
        for n in os.listdir(conf_dir()):
            if n.endswith(".toml") and safe_id(n[:-5]):
                ids.add(n[:-5])
    except OSError:
        pass
    sysd = paths.systemd_dir()
    try:
        wants = [d for d in os.listdir(sysd) if d.endswith(".wants")]
    except OSError:
        wants = []
    for d in wants:
        try:
            names = os.listdir(os.path.join(sysd, d))
        except OSError:
            continue
        for n in names:
            if n.startswith(UNIT_PREFIX) and n.endswith(".service") and safe_id(n[len(UNIT_PREFIX):-8]):
                ids.add(n[len(UNIT_PREFIX):-8])
    return ids


def _states(runner, units):
    """{unit: "active" | "activating" | "inactive" | "failed" | …} — one ``systemctl is-active`` for them all."""
    if not units:
        return {}
    res = runner.run(["systemctl", "is-active"] + list(units))
    got = [ln.strip() for ln in (res.out or "").splitlines()]
    return dict((u, got[i] if i < len(got) else "unknown") for i, u in enumerate(units))


def _write_conf(path, text):
    """The config, root 0600 in a directory 0700, written only when its SHA-256 differs. -> changed."""
    d = os.path.dirname(path)
    if not os.path.isdir(d):
        os.makedirs(d, 0o700)
    os.chmod(d, 0o700)
    data = text.encode("utf-8")
    try:
        with open(path, "rb") as f:
            same = hashlib.sha256(f.read()).digest() == hashlib.sha256(data).digest()
    except OSError:
        same = False
    if not same:
        util.atomic_write(path, data, 0o600)
    os.chmod(path, 0o600)
    return not same


def _up(eid):
    p = os.path.join(paths.gw_run_dir(), UP_STAMP % eid)
    try:
        util.atomic_write(p, "%d\n" % int(time.time()), 0o600)
    except OSError:
        pass


def started_at(eid):
    """When the sidecar of ``eid`` was started or restarted by ``ensure`` (epoch s), None — unknown (LEG_GRACE of the
    joint С-6: «no answer» in the first seconds is its first handshake)."""
    try:
        return os.stat(os.path.join(paths.gw_run_dir(), UP_STAMP % eid)).st_mtime
    except (OSError, TypeError):
        return None


def _drop(runner, eid):
    """The sidecar of ``eid`` stopped, disabled, its config and its stamp gone."""
    unit = unit_of(eid)
    runner.run(["systemctl", "disable", "--now", unit])
    sysd = paths.systemd_dir()
    try:
        wants = [d for d in os.listdir(sysd) if d.endswith(".wants")]
    except OSError:
        wants = []
    for p in [os.path.join(sysd, d, unit) for d in wants] + [conf_path(eid),
                                                              os.path.join(paths.gw_run_dir(), UP_STAMP % eid)]:
        try:
            if os.path.lexists(p):
                os.unlink(p)
        except OSError:
            pass


def ensure(runner, pool_exits, st=None, parser=None, force=False, pool=None):
    """The sidecars of the exits of TrustTunnel whole (SPEC-TT §3.3 «Самопочинка»): every ``wanted`` exit runs with its
    config (a config that changed — that one unit restarted; a changed template — the running ones restarted), every
    other sidecar is stopped and taken away; none wanted — the template goes too. ``force`` (gw apply) — the binary is
    downloaded and the user made when missing; without it (the collector) a missing binary or user waits for the next
    apply. Never raises for one exit: -> {"want": [ids], "started", "restarted", "removed": [ids], "errors": [words],
    "ok": bool}."""
    from . import model
    out = {"want": [], "started": [], "restarted": [], "removed": [], "errors": [], "ok": True}
    tpl = gsys.unit_path(TEMPLATE)
    room = slot_lines(pool)
    if not room and not os.path.isdir(conf_dir()) and not os.path.lexists(tpl):
        return out                                      # no TrustTunnel here, never was: no listing every round
    ban = banned(st)
    want = [] if ban else wanted(st, pool_exits, pool)
    out["want"] = [e["id"] for e in want]
    # a sidecar goes when its key left the pool (or its slot), is switched off, or TrustTunnel was taken away — never
    # because the pool could not be read this round (the parser away: its key is still in the file, its sidecar runs on)
    # nor because its line has a problem now (REV-Х2 П-2: a newer parser refuses it, its name did not resolve this
    # round): not started, not restarted, not removed — xray draws no outbound for it; the key leaving the pool or
    # being switched off takes the sidecar away
    keep = set() if ban else set(exits.pool_id(line) for _, line in room)
    if st is not None:
        keep = set(i for i in keep if model.exit_pref(st, i)["enabled"])
    for eid in sorted(present() - keep - set(out["want"])):
        _drop(runner, eid)
        out["removed"].append(eid)
    if not want:
        if os.path.lexists(tpl) and not (present() & keep):  # a key kept but not parsed now: its template stays
            os.unlink(tpl)
            runner.run(["systemctl", "daemon-reload"])
        if out["removed"]:
            util.log_tr("gw_exit_tt.log.removed", ids=", ".join(out["removed"]))
        return out
    try:
        if force:
            ttbin.ensure(runner, WHICH, force=True)
            ensure_user(runner)
        elif not ttbin.installed(WHICH) or uid() is None:
            out["ok"] = False
            out["errors"].append(tr("gw_exit_tt.err.not_ready"))
            return out
    except KaskadError as e:
        out["ok"] = False
        out["errors"].append(str(e))
        return out
    if parser is None:
        parser = exits.load_parser(runner)
    fields_of = getattr(parser, "tt_fields", None)
    old_tpl = util.read_text(tpl)
    tpl_text = unit_text()
    new_tpl = gsys.write_unit(TEMPLATE, tpl_text)
    if new_tpl:
        runner.run(["systemctl", "daemon-reload"])
    tpl_restart = new_tpl and gsys.unit_needs_restart(old_tpl, tpl_text)
    units = [unit_of(e["id"]) for e in want]
    states = _states(runner, units)
    for e, unit in zip(want, units):
        try:
            with exits._quiet():
                fields = fields_of(e["line"]) if callable(fields_of) else None
            if not fields:
                raise KaskadError(tr("gw_exit_tt.err.unparsed", id=e["id"]))
            user, pw = creds(e)
            changed = _write_conf(conf_path(e["id"]), conf_text(fields, port_of(e["index"]), user, pw))
            if states.get(unit) not in ("active", "activating", "reloading"):
                res = runner.run(["systemctl", "enable", "--now", unit])
                if not res.ok:
                    raise KaskadError(tr("gw_exit_tt.err.start", id=e["id"],
                                         error=util.redact(" ".join((res.err or "").split())[:200]) or res.rc))
                out["started"].append(e["id"])
                _up(e["id"])
            elif changed or tpl_restart:
                runner.run(["systemctl", "restart", unit])
                out["restarted"].append(e["id"])
                _up(e["id"])
        except KaskadError as err:
            out["ok"] = False
            out["errors"].append(str(err))
    for key, ids in (("gw_exit_tt.log.started", out["started"]), ("gw_exit_tt.log.restarted", out["restarted"]),
                     ("gw_exit_tt.log.removed", out["removed"])):
        if ids:
            util.log_tr(key, ids=", ".join(ids))
    return out


# ── nft (gw/ttnet.py draws them) ───────────────────────────────────────────

def ephemeral():
    """(lo, hi) of ip_local_port_range — where a sidecar binds the relay of UDP ASSOCIATE (bind to port 0)."""
    raw = util.read_text(paths.P(EPHEMERAL)) or ""
    try:
        lo, hi = (int(x) for x in raw.split()[:2])
    except ValueError:
        return EPHEMERAL_DEFAULT
    return (lo, hi) if 0 < lo <= hi < 65536 else EPHEMERAL_DEFAULT


def _ranges(nums):
    """Sorted numbers -> «a, b-c» of nft (merged runs)."""
    out = []
    for n in sorted(set(nums)):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else "%d-%d" % (a, b) for a, b in out)


def own_udp(st, p):
    """The UDP ports of the node's own services a packet of xray with TT_MARK must never reach on 127.0.0.1 inside the
    ephemeral range: the inbounds of xray (gw_xports), the UDP ports of the inbounds (``mip.inbound_ports``), the
    TPROXY ports, the DNS of xray and of dnsmasq, the bridge of the inbound TrustTunnel, the sidecars. A failure of one
    source — that source is left out."""
    from . import dns, net, xray
    nums = set([net.TPROXY_PORT, xray.DNS_PORT, dns.PORT, dns.PORT_DIRECT, DNS_PORT, BRIDGE_PORT])
    nums.update(range(exits.VLESS_PORT_BASE + 1, exits.RU_PORT_LAST + 1))
    nums.update(port_of(i) for i in range(1, exits.RU_INDEX_BASE + exits.RU_MAX + 1))
    try:
        nums.update(net.xports_of(p))
    except Exception:                                   # noqa: BLE001 — the table never depends on it
        pass
    try:
        from . import mip
        for proto, a, b in mip.inbound_ports(st):
            if proto == "udp":
                nums.update(range(int(a), int(b) + 1))
    except Exception:                                   # noqa: BLE001
        pass
    return nums


def nft_rules(st, p=None, pool=None):
    """{"before": [gw_out, before the loopback guard], "out": [gw_out, after it], "out6": [gw_out6]} (SPEC-TT §3.4):

    before: xray (its uid) with TT_MARK to 127.0.0.1 — TCP to the ports of the sidecars, UDP to the ephemeral range
            but the node's own ports (the relay port is the sidecar's own choice: bind to 0); only our outbound sets the
            mark — no client of xray can;
    out:    the ports of the sidecars — root and xray alone (reject); the sidecar (uid kaskad-ttc) opens only TCP and UDP,
            and to the private networks, the loopback and the node's own addresses only DNS (``ct direction original``:
            its answers to xray on 127.0.0.1 pass);
    out6:   the same fence by IPv6.

    No line of TrustTunnel in the pool and no user kaskad-ttc — nothing (the table of a node without TT byte for byte).
    The ports are an anonymous set (the named gw_ttc of SPEC-TT §3.4 would need declarations of net.py): they change
    with the pool only, and a change of the pool draws the table anew (as the TPROXY rules of the VLESS exits);
    ``ttnet.verify`` compares them in the live table by content (REV-Х2 З-2)."""
    from . import net
    out = {"before": [], "out": [], "out6": []}
    mark = "0x%x" % TT_MARK
    # tt-down (the joint С-6): no exception of TT_MARK and no port of a sidecar — none runs; the fence of the uid stays
    tcp = ports(pool) if slots(pool) and not banned(st) else []
    xu = net._uid(p)
    if tcp:
        listed = ", ".join(str(x) for x in tcp)
        if xu is not None:
            out["before"].append("meta skuid %d meta mark %s ip daddr %s tcp dport { %s } accept"
                                 % (xu, mark, LISTEN, listed))
            lo, hi = ephemeral()
            own = [n for n in own_udp(st, p) if lo <= n <= hi]
            out["before"].append("meta skuid %d meta mark %s ip daddr %s udp dport %d-%d %saccept"
                                 % (xu, mark, LISTEN, lo, hi, ("udp dport != { %s } " % _ranges(own)) if own else ""))
        who = "{ 0, %d }" % xu if xu is not None else "0"
        out["out"].append("ip daddr %s tcp dport { %s } meta skuid != %s reject" % (LISTEN, listed, who))
    tu = uid()
    if tu is not None:
        out["out"] += ["meta skuid %d ct direction original meta l4proto != { tcp, udp } drop" % tu,
                       "meta skuid %d ct direction original ip daddr { %s } th dport != %d drop"
                       % (tu, ", ".join(net.PRIVATE), DNS_PORT),
                       "meta skuid %d ct direction original fib daddr type local th dport != %d drop" % (tu, DNS_PORT)]
        out["out6"] += ["meta skuid %d ct direction original meta l4proto != { tcp, udp } drop" % tu,
                        "meta skuid %d ct direction original ip6 daddr { %s } th dport != %d drop"
                        % (tu, ", ".join(net.PRIVATE6), DNS_PORT),
                        "meta skuid %d ct direction original fib daddr type local th dport != %d drop" % (tu, DNS_PORT)]
    return out
