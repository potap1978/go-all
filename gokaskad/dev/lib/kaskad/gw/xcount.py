"""Counters of the node for the VLESS exits with Vision (3.3.7.23; stand T-release-33723-2026-11-14, 2e).

Why. A VLESS key with ``flow: xtls-rprx-vision``: once the TLS inside the tunnel is up, xray copies the bytes of the
connection in the kernel (splice) and adds them to its counters (``stats.outbound.<tag>``, ``exits.xray_counters``)
only when that copy ENDS (xray-core proxy/proxy.go, CopyRawConnIfExist: ``readCounter.Add(w)`` after ``ReadFrom``).
The counter of such an exit stood still for half a minute and more, then jumped by a whole connection: «Схема» showed
the exit at 0 most of the time, then 11.6 Mbit/s, and «Напрямую» took what its devices sent (live.json metrics.cur of
the exit flat ~30 s, then +3 MB). The interface counters of an AmneziaWG leg (kawgN) never had this.

The mark. The outbound of such an exit (``gx-<id>`` / ``gr-<id>``) carries SO_MARK 0x401…0x4ff (``sockopt.mark``,
``outbound``) — a slot of its own, bound to its ID for good, never to its line (``assign``; re-stand of
T-release-33723 B4: with 0x400 + the line, a line deleted above moved the marks of the exits below while xray kept the
sockets it had open with the old mark — the running traffic of the moved exit went uncounted for the life of its
connections, hours for a stream or a call, and the exit that took the old mark got those bytes into its card and
quota). No ip rule names 0x400–0x4ff (net.py: 0x10000/0x10000, 0x200, 0x300/0xff00, 256+N; the kill switch only
for the clients' base), so the route of these sockets is the one of before (main): the mark only tells their packets.
xray sets it with CAP_NET_ADMIN, as the marks of its AmneziaWG and TrustTunnel outbounds.

The slots (``assign``, called by ``exits.pool`` for its rows: ``e["xmark"]``) — ``xmarks.json`` in the gw var
directory (0600, under the flock of ``.xmarks.lock``)::

    {"v": 1, "slots": {"e-245ce61ebb": 1025, …}, "held": {"0x401": {"id": "e-…", "xray": "<boot id>:<start>", "at": t}}}

* a new exit takes the mark the xray configs on the disk already give its outbound (a lost file; the stand builds of
  3.3.7.23 with marks by the line keep theirs: nothing re-rendered, no socket loses its counter), else the lowest one
  free: of no other exit, not held, named by no xray config on the disk for another outbound;
* an exit gone (the pool of both roles read) frees its mark only once no xray config on the disk names it (the render
  after the removal took its outbound away) and the state of xray is known: xray not running — free at once; running —
  HELD with that xray (boot id, start of the unit): not given to another exit until that xray is gone (a restart, a
  stop, a reboot) — the sockets it opened with the mark live as long as it does. Its connections still open count
  nowhere meanwhile (no rule names the mark). Freed by the first reader with a runner that sees a new exit, and by
  the collector every round (``free_gone``, the state of xray asked at most every FREE_EVERY s; final stand of
  3.3.7.23, F4-a: the panel and the CLI see a new exit first without a runner — the held marks piled up across
  restarts of xray). The same ID back (its key put back) takes its mark again;
* no mark free (more than 23 exits with Vision removed without a restart of xray, the pool near its 232 lines) — the
  one held the longest goes to the new exit, a line of the journal: what the exit removed still has open (if anything,
  after all that) counts into the new one until it closes;
* without a runner, or with the state of xray not known (systemctl failed, the unit starting or stopping), nothing is
  released and nothing held is freed — later; no lock possible or the file not written (a read-only disk) — nothing
  released or freed either: every reader of the pool, with a runner or without, works out the same marks from the
  file and the configs on the disk.

The counters belong to the EXIT, not to the mark (review of 2e, Б-1): ``gw_xtx_<key>`` / ``gw_xrx_<key>``, the key
from its id (``e-245ce61ebb`` -> ``245ce61ebb``, a second line of one key ``e-…-3`` -> ``…_3``); the mark only picks
the counter. A line deleted above another changes neither its mark nor its counters: its connections, open or new, go
on counting. A mark that changed after all (a lost file without the configs of xray) — the next ``tick`` points the
new one at ITS counter, no jump into its quota; what it had open then counts nowhere until it reconnects. Connections
opened before the update (3.3.7.22: no mark at all) are counted from their reconnection.

One family per exit (Б-2): the family of its server (``family_of``: 6 — an IPv6 address; a name — 4, the parser's
outbound is ForceIPv4) — the only one its packets go in; its pair is made and read there only (no sum of two families:
one of them made anew would read as the counter going back and count the other whole). Two chains of our own per
family count them::

    table ip kaskad {                 (ip6 kaskad6: the same — gw_xc_out6, gw_xc_in6 and the counters of the IPv6
                                       exits; no family 6 with ipv6.disable=1, net.ipv6_off)
        counter gw_xtx_245ce61ebb { … }   what the node sent through the exit (its mark now 0x401, line 1) — whole
        counter gw_xrx_245ce61ebb { … }   packets, headers included; … and what came back
        chain gw_xc_out { type filter hook output priority -3; policy accept;
            meta mark and 0xffffff00 != 0x400 return
            ct mark set meta mark                                   (the replies of the connection are told by it)
            meta mark 0x401 counter name "gw_xtx_245ce61ebb" return }
        chain gw_xc_in { type filter hook input priority -3; policy accept;
            ct mark and 0xffffff00 != 0x400 return
            ct direction original return
            ct mark 0x401 counter name "gw_xrx_245ce61ebb" return }
    }

The ct mark 0x4NN: gw_pre marks only the clients' connections (the K byte 0x4b000000 with their route); 0x4NN has no
K byte — no conntrack flush (net.flush_marks: K byte), no masquerade, no compat rule takes it. The first rule of gw_pre
gives the replies REPLY_MARK (0x10000, rule 4000 ``lookup main``): the local table (pref 0) delivers them first anyway,
and main is where an unmarked reply is checked too. -3 — after gw_out (-4): what it drops is not counted.

Every rule ends with ``comment "kaskad-xc <sha1 of its text>"``: a chain whose comments differ (another version, an
exit gone, added or moved) is flushed and written again; the counters of an exit gone go after the chains let go of them
(one transaction). Nothing else of the tables is read or written: ``nft -j list counters table …`` of the families of
the counted exits (every round with such an exit — the values) and ``nft -j list chain`` of these chains (when ``tick``
is due). Never part of ``nft.apply``: a transaction of its own per family (gw/edgenet.py does the same) — a refusal
changes nothing of the gateway. A table that is not there (the gateway off a moment) is never made here: its exits are
not read, and it is looked at again after ABSENT_EVERY s (or when the exits change).

The value (``values``): (rx, tx) = (gw_xrx, gw_xtx) bytes of its family — whole IP packets, as kawgN counts the packets
of its tunnel (some 5–8 % over the bytes xray counts inside: a quota of such an exit ends a little sooner). An exit is
READ when its pair is in the kernel. Not read — not there: unknown is not zero («—» on «Схема», not 0, and «Напрямую»
takes nothing of its devices). Never xray's counter of such an exit instead: two counters of one exit mixed make the
rule of deltas jump (quotas, history). «Blind»: the pair stands at 0 bytes while xray's own counter of the exit grew
BLIND_BYTES since — xray runs a config without the mark (refused, not applied yet): not read, one line of the journal.

A counter made anew starts at 0 (a full apply re-creates the table, a reboot) and holds only bytes of its exit since: the
readers' rule of deltas (``metrics.delta`` — a counter that went back counts from 0; the panel — no speed for that one
reading) counts them. traffic.json keeps the reference of these counters apart (``pins.traffic_add(node=True)``,
``last.node``) and drops xray's.

Rollback to 3.3.7.22: its xray has no mark — the chains match nothing (their first rule returns) and stay, inert, until
a reboot (the boot file re-creates the tables) or a full apply; 3.3.7.22 starts from xray's counter as from a new one.
``xmarks.json`` stays and is not read by it (an update again takes it up: the marks of the exits still there).
By hand: ``nft flush chain ip kaskad gw_xc_out; nft delete chain ip kaskad gw_xc_out`` (gw_xc_in, and gw_xc_out6 /
gw_xc_in6 of ``ip6 kaskad6`` the same), then ``nft delete counter ip kaskad <name>`` of each ``gw_xtx_*`` / ``gw_xrx_*``
(``nft list counters table ip kaskad``).
"""

import contextlib
import copy
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import time

from .. import nft, paths, util
from ..errors import KaskadError
from . import exits, net

MARK_BASE = 0x400                   # SO_MARK of the outbound of a counted exit: 0x401…0x4ff by its id — no ip rule
MARK_MASK = 0xffffff00
MARK_LAST = MARK_BASE + 0xff        # 255 slots: the pool has 232 lines at most (exits.RU_INDEX_BASE + RU_MAX)
SLOTS_NAME = "xmarks.json"          # in paths.gw_var_dir() (``assign``)
SLOTS_LOCK = ".xmarks.lock"
SLOTS_V = 1
XRAY_SHOW_TIMEOUT = 3               # s: ``systemctl show`` of the xray unit (only when a mark is released or freed)
FREE_EVERY = 60                     # s: ``free_gone`` (the collector) asks the state of xray so rarely at most
_HELD_KEY = re.compile(r"^0x[0-9a-f]{3}$")
VISION = "xtls-rprx-vision"         # the flows of Vision (…-udp443 too): xray splices them
TX, RX = "gw_xtx_", "gw_xrx_"
_ID = re.compile(r"^e-([0-9a-f]{10})(?:-([1-9][0-9]{0,2}))?$")     # exits.exit_id, «-N» — a second line of one key
_KEY = re.compile(r"^[0-9a-f]{10}(?:_[1-9][0-9]{0,2})?$")
_NAME = re.compile(r"^gw_x(?:tx|rx)_[0-9a-f]{10}(?:_[1-9][0-9]{0,2})?$")
FORM = "kaskad-xc"
FAMS = {4: {"table": nft.TABLE, "out": "gw_xc_out", "in": "gw_xc_in"},
        6: {"table": net.TABLE6, "out": "gw_xc_out6", "in": "gw_xc_in6"}}
_TABLES = {(nft.TABLE_FAMILY, nft.TABLE_NAME): 4, (net.TABLE6_FAMILY, net.TABLE6_NAME): 6}
HOOKS = {"out": "type filter hook output priority -3; policy accept;",
         "in": "type filter hook input priority -3; policy accept;"}
HOOK_KEYS = {"out": ("filter", "output", -3), "in": ("filter", "input", -3)}    # as ``nft -j`` prints them
CHECK_EVERY = 120                   # s: the chains read and compared at least so often while an exit is counted
RETRY_S = 60                        # s: after a refused transaction — not sooner
ABSENT_EVERY = 600                  # s: a table of the family of a counted exit not there — looked at again so late
BLIND_BYTES = 1000000               # xray counted this much through the exit while its pair stood at 0: «blind»
NFT_TIMEOUT = 15


# ── which exits, which mark ────────────────────────────────────────────────

def vision(ob):
    """The outbound is a VLESS with Vision and no mark of its own (an AmneziaWG freedom and the socks of TrustTunnel
    carry theirs)."""
    if not isinstance(ob, dict) or ob.get("protocol") != "vless":
        return False
    ss = ob.get("streamSettings")
    so = ss.get("sockopt") if isinstance(ss, dict) else None
    if isinstance(so, dict) and so.get("mark"):
        return False
    s = ob.get("settings")
    if isinstance(s, dict) and str(s.get("flow") or "").startswith(VISION):
        return True
    vnext = s.get("vnext") if isinstance(s, dict) else None
    for vn in vnext if isinstance(vnext, list) else []:
        users = vn.get("users") if isinstance(vn, dict) else None
        for u in users if isinstance(users, list) else []:
            if isinstance(u, dict) and str(u.get("flow") or "").startswith(VISION):
                return True
    return False


def eligible(e):
    """The exit is one the node counts: an xray exit (not TrustTunnel) whose outbound is a VLESS with Vision, an id of
    ``exits.exit_id`` — whether it has its mark yet or not (``assign``)."""
    return isinstance(e, dict) and exits.is_xray(e) and e.get("proto") != exits.TT_PROTO and key_of(e) is not None \
        and vision(e.get("outbound"))


def _mark_ok(m):
    return isinstance(m, int) and not isinstance(m, bool) and MARK_BASE < m <= MARK_LAST


def mark_of(e):
    """SO_MARK of the outbound of an exit counted by the node — its slot (``e["xmark"]``, ``assign``); None: not counted
    here (another protocol or flow, TrustTunnel, AmneziaWG, an id not of ``exits.exit_id``, no slot)."""
    if not eligible(e):
        return None
    m = e.get("xmark")
    return m if _mark_ok(m) else None


def counted(e):
    return mark_of(e) is not None


def outbound(ob, e):
    """The outbound ``ob`` of exit ``e`` for the config of xray: with ``sockopt.mark`` when the exit is counted here
    (a copy), else as it is."""
    m = mark_of(e)
    if m is None or not vision(ob):
        return ob
    ob = copy.deepcopy(ob)
    ss = ob.get("streamSettings")
    if not isinstance(ss, dict):
        ss = ob["streamSettings"] = {}
    so = ss.get("sockopt")
    if not isinstance(so, dict):
        so = ss["sockopt"] = {}
    so["mark"] = m
    return ob


def _v4_addr(v):
    try:
        return bool(v) and ipaddress.ip_address(str(v).strip("[]")).version == 4
    except ValueError:
        return False


_SEND_CACHE = {}


def config_dials():
    """Active outbound DNS family and source, by exit ID. Do not cache the credentials in xray.json."""
    return _config_paths()[0]


def config_targets():
    """TCP fingerprints for readers that only have a public exit ID."""
    return _config_paths()[1]


def _config_paths():
    from . import latency, xray
    p = xray.config_path()
    try:
        s = os.stat(p)
        key = (s.st_ino, s.st_mtime_ns, s.st_size)
    except OSError:
        _SEND_CACHE.pop(p, None)
        return {}, {}
    got = _SEND_CACHE.get(p)
    if got is None or got[0] != key:
        cfg = xray._read_config(p)
        obs = cfg.get("outbounds") if isinstance(cfg, dict) else None
        dials, targets = {}, {}
        for ob in obs if isinstance(obs, list) else []:
            eid = _id_of_tag(ob.get("tag")) if isinstance(ob, dict) else None
            if not eid:
                continue
            src = ob.get("sendThrough")
            ss = ob.get("streamSettings")
            opt = ss.get("sockopt") if isinstance(ss, dict) else None
            strategy = opt.get("domainStrategy") if isinstance(opt, dict) else None
            family = 4 if strategy in ("ForceIPv4", "UseIPv4") else 6 if strategy in ("ForceIPv6", "UseIPv6") else None
            dials[eid] = (family, str(src).strip("[]") if _v4_addr(src) else None)
            # TrustTunnel's local SOCKS outbound is not its remote TCP endpoint.
            if not latency.local_socks(ob):
                targets[eid] = latency.identity({"id": eid, "kind": "xray", "outbound": ob}, dials)
        got = _SEND_CACHE[p] = (key, dials, targets)
    return got[1], got[2]


def _has_v4_send_through(e):
    ob = (e or {}).get("outbound")
    if isinstance(ob, dict) and _v4_addr(ob.get("sendThrough")):
        return True
    eid = (e or {}).get("id")
    if not isinstance(eid, str) or not eid:
        return False
    if config_dials().get(eid, (None, None))[1]:
        return True
    from .. import state
    from . import mip
    if not state.exists():
        return False
    try:
        return _v4_addr((mip.plan(state.load(), [e]).get("xsrc") or {}).get(eid))
    except Exception:                                       # noqa: BLE001 — never fail counter planning on state read
        return False


def family_of(e):
    """4 | 6 — the family of the connections of the exit: 6 for an IPv6 literal or an AAAA-only foreign exit server
    without TrustTunnel or IPv4 ``sendThrough`` (matching ``xray._outbound_for``)."""
    host, _ = exits.outbound_server((e or {}).get("outbound") if isinstance(e, dict) else None)
    try:
        return 6 if ipaddress.ip_address(str(host or "").strip("[]")).version == 6 else 4
    except ValueError:
        if isinstance(e, dict) and exits.role_of(e) == "abroad" and exits.is_xray(e) \
                and e.get("proto") != exits.TT_PROTO and not _has_v4_send_through(e):
            if exits.server_family(host) == 6:
                return 6
        return 4                                        # dual-stack, A-only, or offline/unresolvable: stays ForceIPv4


def key_of(e):
    """The key of the counters of an exit — from its id (``e-245ce61ebb`` -> ``245ce61ebb``, ``e-…-3`` -> ``…_3``);
    None — an id of another form (never counted: only these characters reach the text of nft)."""
    m = _ID.match(str((e or {}).get("id") or "")) if isinstance(e, dict) else None
    if not m:
        return None
    return m.group(1) + ("_" + m.group(2) if m.group(2) else "")


def names(key):
    """(tx, rx) — the names of the pair of counters of the exit of ``key``."""
    return TX + key, RX + key


def families():
    return (4,) if net.ipv6_off() else (4, 6)


def wanted(pool_exits):
    """{family: ((mark, key), …)} of the counted exits of the pool, by mark (every role; drawn or not — one off by its
    quota counts 0); each exit in the family of its server only; a family of the kernel without one — ()."""
    out = dict((f, []) for f in families())
    marks, keys = set(), set()
    for e in pool_exits or []:
        m, k = mark_of(e), key_of(e)
        if m is None or m in marks or k in keys:
            continue
        f = family_of(e)
        if f in out:
            out[f].append((m, k))
            marks.add(m)
            keys.add(k)
    return dict((f, tuple(sorted(v))) for f, v in out.items())


def needed(pool_exits):
    """The families with a counted exit (what a round reads)."""
    return tuple(sorted(set(family_of(e) for e in pool_exits or [] if counted(e)) & set(families())))


# ── the slots: a mark per exit for good (stand B4) ─────────────────────────

def slots_path():
    return os.path.join(paths.gw_var_dir(), SLOTS_NAME)


@contextlib.contextmanager
def _slots_lock():
    """flock of ``.xmarks.lock`` next to the file (every reader of the pool assigns: the collector, the panel, the CLI);
    a missing directory is made 0700 (as pins.py does: the first reader may come before the first writer of the
    gateway); no lock possible (a read-only disk) — without it, and nothing is written then."""
    fd = None
    d = paths.gw_var_dir()
    try:
        if not os.path.isdir(d):
            util.ensure_dir(d, 0o700)
        fd = os.open(os.path.join(d, SLOTS_LOCK), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
    except OSError:
        if fd is not None:
            os.close(fd)
        fd = None
    try:
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)


def _id_ok(i):
    return isinstance(i, str) and bool(_ID.match(i))


def _xray_ok(x):
    return isinstance(x, str) and 0 < len(x) <= 128 and x.isprintable()


def _load_slots():
    """-> (slots {id: mark}, held {mark: {"id", "xray", "at"}}, lost) — only what is valid (an id of ``exits.exit_id``,
    a mark of the range, each mark once); ``lost`` — no file, or not one of ours."""
    raw = util.read_text(slots_path())
    try:
        doc = json.loads(raw) if raw else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("slots"), dict):
        return {}, {}, True
    slots, used = {}, set()
    for i, m in sorted(doc["slots"].items(), key=lambda kv: str(kv[0])):
        if _id_ok(i) and _mark_ok(m) and m not in used:
            slots[i] = m
            used.add(m)
    held = {}
    hd = doc.get("held")
    for k, h in sorted(hd.items(), key=lambda kv: str(kv[0])) if isinstance(hd, dict) else ():
        m = int(k, 16) if isinstance(k, str) and _HELD_KEY.match(k) else None
        if not _mark_ok(m) or m in used or not isinstance(h, dict) or not _id_ok(h.get("id")) \
                or not _xray_ok(h.get("xray")):
            continue
        at = h.get("at")
        at = at if isinstance(at, int) and not isinstance(at, bool) else 0
        held[m] = {"id": h["id"], "xray": h["xray"], "at": at}
        used.add(m)
    return slots, held, False


def _slots_doc(slots, held):
    return {"v": SLOTS_V, "slots": dict(sorted(slots.items())),
            "held": dict(("0x%03x" % m, dict(held[m])) for m in sorted(held))}


_CFG_CACHE = {}


def _config_marks():
    """{mark: {tags}} — the outbounds with a mark of ours in the xray configs on the disk: the one the unit runs and the
    one a closing set aside (``xray.closed_path``: what may still run). Parsed again only when a file changed."""
    from . import xray                                  # xray imports this module
    out = {}
    for p in (xray.config_path(), xray.closed_path()):
        try:
            s = os.stat(p)
            key = (s.st_ino, s.st_mtime_ns, s.st_size)
        except OSError:
            _CFG_CACHE.pop(p, None)
            continue
        got = _CFG_CACHE.get(p)
        if got is None or got[0] != key:
            cfg = xray._read_config(p)
            obs = cfg.get("outbounds") if isinstance(cfg, dict) else None
            marks = []
            for ob in obs if isinstance(obs, list) else []:
                ss = ob.get("streamSettings") if isinstance(ob, dict) else None
                so = ss.get("sockopt") if isinstance(ss, dict) else None
                m = so.get("mark") if isinstance(so, dict) else None
                if _mark_ok(m) and isinstance(ob.get("tag"), str):
                    marks.append((m, ob["tag"]))
            got = _CFG_CACHE[p] = (key, tuple(marks))
        for m, t in got[1]:
            out.setdefault(m, set()).add(t)
    return out


def _id_of_tag(t):
    """The exit id of an outbound tag of ours (``gx-<id>`` / ``gr-<id>``), None — another."""
    for pre in (exits.ABROAD_PREFIX, exits.RU_PREFIX):
        if isinstance(t, str) and t.startswith(pre) and _id_ok(t[len(pre):]):
            return t[len(pre):]
    return None


def _boot_id():
    return (util.read_text("/proc/sys/kernel/random/boot_id") or "").strip()[:64] or "-"


def xray_now(runner):
    """The xray of the gateway now: "" — not running (no socket of it is left); "<boot id>:<start>" — the one running
    (ActiveEnterTimestampMonotonic of its unit); None — not known (no runner, systemctl failed, the unit starting or
    stopping)."""
    if runner is None:
        return None
    try:
        res = runner.run(["systemctl", "show", "-p", "ActiveState", "-p", "ActiveEnterTimestampMonotonic",
                          exits.XRAY_UNIT], timeout=XRAY_SHOW_TIMEOUT)
    except Exception:                                   # noqa: BLE001 — not known
        return None
    if not res.ok:
        return None
    kv = dict(ln.split("=", 1) for ln in (res.out or "").splitlines() if "=" in ln)
    state, ts = kv.get("ActiveState", "").strip(), kv.get("ActiveEnterTimestampMonotonic", "").strip()
    if state in ("inactive", "failed"):
        return ""
    if state == "active" and ts.isdigit() and int(ts) > 0:
        return "%s:%d" % (_boot_id(), int(ts))
    return None


def _line_key(e):
    i = e.get("index")
    return (i if isinstance(i, int) and not isinstance(i, bool) else 1 << 30, e["id"])


def _pick(own, used, disk):
    """The mark for the outbound ``own`` (its tag): the one the configs on the disk give it alone, else the lowest one
    neither ``used`` nor named there for another outbound; None — none."""
    seed = sorted(m for m, tags in disk.items() if tags == {own} and m not in used)
    if seed:
        return seed[0]
    for m in range(MARK_BASE + 1, MARK_LAST + 1):
        if m not in used and not (disk.get(m, set()) - {own}):
            return m
    return None


def _free(held, x, disk, seen=None):
    """The held marks of an xray gone — ``x`` (``xray_now``) "" (none runs) or another start or boot than theirs — and
    named by no xray config on the disk: out of ``held`` (in place). ``x`` None — not known: none. ``seen`` — the held
    marks read before ``x`` was asked: only those, unchanged, go (one held since by a newer xray than the one ``x``
    saw stays). -> [the marks freed]."""
    if x is None:
        return []
    out = [m for m in sorted(held) if (x == "" or held[m]["xray"] != x) and m not in disk()
           and (seen is None or seen.get(m) == held[m])]
    for m in out:                                   # their xray is gone, and its sockets with them
        del held[m]
    return out


def _settle(slots, held, lost, want, full, xray_of, disk):
    """The rules of the docstring of the module over ``slots`` / ``held`` (changed in place): the marks of the configs
    on the disk taken up (``lost``), the exits gone released, the same ids back, the held marks of an xray gone freed,
    the new exits given theirs. ``xray_of()`` — the state of xray (``xray_now``; None — not known: nothing released or
    freed), ``disk()`` — ``_config_marks``. -> [(id, id of the exit whose held mark it took)]."""
    reused = []
    if lost:                # the first run of this code, a lost file: the marks the configs of xray give stay theirs
        for m, tags in sorted(disk().items()):
            ids = set(_id_of_tag(t) for t in tags)
            i = ids.pop() if len(ids) == 1 else None
            if i is not None and i not in slots:
                slots[i] = m
    ids = set(e["id"] for e in want)
    for i in sorted(i for i in slots if i not in ids) if full else ():
        m = slots[i]
        if m in disk():
            continue                                # a config of xray still gives it: the render has not caught up
        x = xray_of()
        if x is None:
            break                                   # not known now: later
        del slots[i]
        if x:
            held[m] = {"id": i, "xray": x, "at": int(time.time())}
    for e in want:                                  # the same id back: its mark again
        if e["id"] not in slots:
            m = next((k for k in sorted(held) if held[k]["id"] == e["id"]), None)
            if m is not None:
                slots[e["id"]] = m
                del held[m]
    new = [e for e in want if e["id"] not in slots]
    if new and held:
        _free(held, xray_of(), disk)
    for e in new:
        m = _pick(e.get("tag"), set(slots.values()) | set(held), disk())
        if m is None:                               # none free: the one held the longest (the docstring)
            old = sorted((held[k]["at"], k) for k in held if not (disk().get(k, set()) - {e.get("tag")}))
            if old:
                m = old[0][1]
                reused.append((e["id"], held.pop(m)["id"]))
        if m is not None:
            slots[e["id"]] = m
    return reused


def _copy(slots, held):
    return dict(slots), dict((m, dict(h)) for m, h in held.items())


def assign(rows, runner=None, full=False):
    """The mark of every counted exit of ``rows`` (``exits.pool``) -> ``e["xmark"]`` (none: not counted), from
    ``xmarks.json`` under its flock — the rules in the docstring of the module. ``full`` — ``rows`` are ALL the lines
    of the pool (both roles): the ids not there are released. ``runner`` — for the state of xray (``xray_now``), asked
    only when a mark is to be released or a held one is to be freed: a pass over the file without the lock tells
    whether it is, and systemctl runs before the lock is taken (review of 7a97f122, 1). Without the lock, or with the
    file not written, nothing is released or freed (2): every reader of the pool — with a runner or without (the
    collector, the panel) — then works out the same marks from the file and the configs on the disk. -> ``rows``."""
    want = sorted((e for e in rows or [] if eligible(e)), key=_line_key)
    if not want and not (full and os.path.exists(slots_path())):
        return rows
    cache = {}

    def disk():
        if "disk" not in cache:
            cache["disk"] = _config_marks()
        return cache["disk"]

    asked = []

    def probe():
        asked.append(True)
        return None

    s0, h0, l0 = _load_slots()
    _settle(*(_copy(s0, h0) + (l0, want, full, probe, disk)))
    x = xray_now(runner) if asked else None         # outside the lock: systemctl may take seconds
    with _slots_lock() as locked:
        slots, held, lost = _load_slots()
        before = None if lost else _slots_doc(slots, held)
        base = _copy(slots, held)
        reused = _settle(slots, held, lost, want, full, (lambda: x) if locked else (lambda: None), disk)
        after = _slots_doc(slots, held)
        if locked and after != before:
            try:
                util.atomic_write(slots_path(), util.json_text(after), 0o600)
            except OSError as err:
                util.log_tr("gw_exits.log.xmarks", err=err)
                slots, held = _copy(*base)          # not written: what every reader works out without the file
                reused = _settle(slots, held, lost, want, full, lambda: None, disk)
    for eid, old in reused:
        util.log_tr("gw_exits.log.xmark_reused", eid=eid, old=old)
    for e in rows or []:
        if eligible(e) and e["id"] in slots:
            e["xmark"] = slots[e["id"]]
        elif isinstance(e, dict):
            e.pop("xmark", None)
    return rows


def free_gone(runner, mem, mono):
    """The collector, every round: the held marks of an xray gone freed whether or not a new exit came (final stand of
    3.3.7.23, F4-a: ``assign`` frees them only for the first reader that sees a new exit, and only with a runner; the
    panel and the CLI read the pool without one and usually see it first — after a restart of xray the held marks
    stayed, and some 23 deletions later the pool would hand out the one held the longest with a false line of the
    journal). The state of xray is asked only while a held mark named by no config on the disk is in the file, at most
    every FREE_EVERY s (``mem.free_at``), before the lock is taken; freed only under the lock with the file written
    (as ``assign``). -> [the marks freed]."""
    if runner is None or (mem.free_at is not None and 0 <= mono - mem.free_at < FREE_EVERY):
        return []
    cache = {}

    def disk():
        if "disk" not in cache:
            cache["disk"] = _config_marks()
        return cache["disk"]

    _s, seen, lost = _load_slots()
    if lost or not any(m not in disk() for m in seen):
        return []
    mem.free_at = mono
    x = xray_now(runner)                            # outside the lock: systemctl may take seconds
    if x is None:
        return []
    with _slots_lock() as locked:
        if not locked:
            return []
        slots, held, lost = _load_slots()
        out = [] if lost else _free(held, x, disk, seen)
        if out:
            try:
                util.atomic_write(slots_path(), util.json_text(_slots_doc(slots, held)), 0o600)
            except OSError as err:
                util.log_tr("gw_exits.log.xmarks", err=err)
                return []
    return out


_FAILED = set()


def assign_safe(rows, runner=None, full=False):
    """``assign`` for ``exits.pool``: the counting never breaks the pool — a failure leaves its rows without a mark
    (counted by xray's own counter, as in 3.3.7.22), one line of the journal per kind of failure in the process."""
    try:
        return assign(rows, runner, full)
    except Exception as err:                            # noqa: BLE001
        for e in rows or []:
            if isinstance(e, dict):
                e.pop("xmark", None)
        why = "%s: %s" % (type(err).__name__, err)
        if why not in _FAILED:
            _FAILED.add(why)
            util.log_tr("gw_exits.log.xmarks_failed", err=why[:300])
        return rows


# ── the rules ──────────────────────────────────────────────────────────────

def _with_form(body):
    return '%s comment "%s %s"' % (body, FORM, hashlib.sha1(body.encode("utf-8")).hexdigest()[:12])


def form_of(text):
    """The comment of ``_with_form`` in the text of a rule (None — none)."""
    m = re.search(r' comment "([^"]*)"$', text or "")
    return m.group(1) if m else None


def _pairs(pairs):
    """Only integers of our range and keys of ``_KEY`` ever reach the text of a rule; a mark or a key once."""
    out, marks, keys = [], set(), set()
    for p in pairs or ():
        m, k = p if isinstance(p, (tuple, list)) and len(p) == 2 else (None, None)
        if not (isinstance(m, int) and not isinstance(m, bool) and MARK_BASE < m <= MARK_LAST) \
                or not (isinstance(k, str) and _KEY.match(k)) or m in marks or k in keys:
            continue
        out.append((m, k))
        marks.add(m)
        keys.add(k)
    return sorted(out)


def rules(pairs):
    """{"out": [texts], "in": [texts]} of the chains of a family: ``pairs`` — ((mark, key), …), the mark picks the
    counters of the exit of the key."""
    ps = _pairs(pairs)
    out = [_with_form("meta mark and 0x%x != 0x%x return" % (MARK_MASK, MARK_BASE)),
           _with_form("ct mark set meta mark")]
    out += [_with_form('meta mark 0x%x counter name "%s" return' % (m, names(k)[0])) for m, k in ps]
    inn = [_with_form("ct mark and 0x%x != 0x%x return" % (MARK_MASK, MARK_BASE)),
           _with_form("ct direction original return")]
    inn += [_with_form('ct mark 0x%x counter name "%s" return' % (m, names(k)[1])) for m, k in ps]
    return {"out": out, "in": inn}


# ── reading (only our own objects) ─────────────────────────────────────────

def _absent(res):
    return res.rc not in (0, 127) and "No such file or directory" in ((res.err or "") + (res.out or ""))


def _json(runner, argv):
    """-> (doc | None, error | None): no such object (or table) — (None, None)."""
    res = runner.run(argv, timeout=NFT_TIMEOUT)
    if res.ok:
        try:
            return json.loads(res.out or "{}"), None
        except ValueError:
            return None, "nft -j: not JSON"
    if _absent(res):
        return None, None
    return None, ((res.err or res.out or "").strip().splitlines() or ["rc %d" % res.rc])[0][:300]


def _items(doc):
    items = doc.get("nftables") if isinstance(doc, dict) else None
    return [it for it in items if isinstance(it, dict)] if isinstance(items, list) else []


def _bytes(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def read_full(runner, fams=None):
    """-> ({(4 | 6, name): bytes | None} of our counters, {families whose table is not there}) —
    ``nft -j list counters table ip kaskad`` (and ``ip6 kaskad6``); (None, set()) — nft failed: nothing is known."""
    out, absent = {}, set()
    for f in families() if fams is None else fams:
        fam, tname = FAMS[f]["table"].split()
        doc, err = _json(runner, [nft.NFT, "-j", "list", "counters", "table", fam, tname])
        if err:
            return None, set()
        if doc is None:
            absent.add(f)
            continue
        for it in _items(doc):
            c = it.get("counter")
            if not isinstance(c, dict) or _TABLES.get((c.get("family"), c.get("table"))) != f:
                continue
            name = c.get("name")
            if isinstance(name, str) and _NAME.match(name):
                out[(f, name)] = _bytes(c.get("bytes"))
    return out, absent


def read(runner, fams=None):
    """{(4 | 6, name): bytes | None} of our counters (``read_full``); None — nft failed."""
    return read_full(runner, fams)[0]


def _chain_of(doc, name):
    hook, forms = None, []
    for it in _items(doc):
        ch, r = it.get("chain"), it.get("rule")
        if isinstance(ch, dict) and ch.get("name") == name:
            hook = (ch.get("type"), ch.get("hook"), ch.get("prio"))
        elif isinstance(r, dict) and r.get("chain") == name:
            forms.append(r.get("comment") if isinstance(r.get("comment"), str) else None)
    return None if hook is None else {"hook": hook, "forms": forms}


def read_chains(runner, f):
    """-> ({"out": {"hook", "forms"} | None, "in": …}, error | None) of family ``f``."""
    fam, tname = FAMS[f]["table"].split()
    out = {}
    for k in ("out", "in"):
        doc, err = _json(runner, [nft.NFT, "-j", "list", "chain", fam, tname, FAMS[f][k]])
        if err:
            return None, err
        out[k] = _chain_of(doc, FAMS[f][k]) if doc is not None else None
    return out, None


# ── the values ─────────────────────────────────────────────────────────────

class Mem(object):
    """What the collector process keeps of the counting."""

    def __init__(self):
        self.got = None             # the counters read last ({(f, name): bytes}; None — not read)
        self.want = None            # ``wanted`` of the last ``tick`` that went through (None: none in this process)
        self.absent = set()         # the families of counted exits whose table was not there at that ``tick``
        self.at = None              # mono of it
        self.fail_at = None         # mono of the last refused one
        self.zero = {}              # eid -> xray's counter of the exit when its pair was first seen at 0 bytes
        self.blind = set()          # ids whose pair stands at 0 while xray counts (told once each)
        self.free_at = None         # mono of the last ``free_gone`` that asked the state of xray


def _blind(mem, e, node, x):
    """The pair of the exit stands at 0 while xray's own counter of it grew BLIND_BYTES since (``x`` — xray's (rx, tx),
    None: not known now — the verdict stays)."""
    eid = e["id"]
    if node > 0:
        mem.zero.pop(eid, None)
        mem.blind.discard(eid)
        return False
    if not x:
        return eid in mem.blind
    xs = sum(v or 0 for v in x)
    base = mem.zero.get(eid)
    if base is None or xs < base:                     # first seen, or xray restarted: counted from here
        mem.zero[eid] = xs
        mem.blind.discard(eid)
        return False
    if xs - base >= BLIND_BYTES and eid not in mem.blind:
        mem.blind.add(eid)
        util.log_action("GW: the node's counter of exit %s stays at 0 while xray counts its traffic — xray runs a "
                        "config without its mark; its traffic is not known until it does" % eid)
    return eid in mem.blind


def values(pool_exits, got, xr=None, mem=None):
    """{eid: (rx, tx)} of the counted exits read now (``got`` — ``read``); ``xr`` — xray's own {tag: (rx, tx)} (the
    test «blind», with ``mem``)."""
    out = {}
    if got is None:
        return out
    for e in pool_exits or []:
        if mark_of(e) is None:
            continue
        tx, rx = names(key_of(e))
        f = family_of(e)
        vrx, vtx = got.get((f, rx)), got.get((f, tx))
        if vrx is None or vtx is None:
            continue                                    # its pair is not in the kernel (yet): not read
        if mem is not None and _blind(mem, e, vrx + vtx, (xr or {}).get(e.get("tag"))):
            continue
        out[e["id"]] = (vrx, vtx)
    return out


# ── the transaction (own objects only) ─────────────────────────────────────

def plan_family(f, pairs, chains, have):
    """-> (lines, again) bringing family ``f`` to ``pairs`` ((mark, key), …): ``chains`` — ``read_chains``, ``have`` —
    the names of our counters in its table now; ``again`` — a chain of another hook was taken away, the next tick makes
    it anew. An exit moved to another line keeps its counters: only the rules point its new mark at them."""
    d = FAMS[f]
    T = d["table"]
    ps = _pairs(pairs)
    want = set(n for _, k in ps for n in names(k))
    have = set(have or ())
    out = []
    if not ps:                                          # nothing counted: the chains, then the counters
        for k in ("out", "in"):
            if (chains or {}).get(k) is not None:
                out += ["flush chain %s %s" % (T, d[k]), "delete chain %s %s" % (T, d[k])]
        out += ["delete counter %s %s" % (T, n) for n in sorted(have)]
        return out, False
    bad = [k for k in ("out", "in") if chains.get(k) is not None and tuple(chains[k]["hook"]) != HOOK_KEYS[k]]
    if bad:
        return [x for k in bad for x in ("flush chain %s %s" % (T, d[k]), "delete chain %s %s" % (T, d[k]))], True
    out += ["add counter %s %s" % (T, n) for n in sorted(want - have)]
    rs = rules(ps)
    for k in ("out", "in"):
        ch = chains.get(k)
        if ch is not None and list(ch["forms"]) == [form_of(t) for t in rs[k]]:
            continue
        out.append("flush chain %s %s" % (T, d[k]) if ch is not None else
                   "add chain %s %s { %s }" % (T, d[k], HOOKS[k]))
        out += ["add rule %s %s %s" % (T, d[k], t) for t in rs[k]]
    out += ["delete counter %s %s" % (T, n) for n in sorted(have - want)]
    return out, False


def _have(got, f):
    return set(n for (g, n) in (got or {}) if g == f)


def _due(mem, want, mono):
    if mem.fail_at is not None and mono - mem.fail_at < RETRY_S:
        return False
    if mem.want != want:
        return True
    if not any(want.values()):
        return False
    live = [f for f, ps in want.items() if ps and f not in mem.absent]
    if mem.got is None or any((f, n) not in mem.got for f in live for _, k in want[f] for n in names(k)):
        return True
    return mem.at is None or mono - mem.at >= (ABSENT_EVERY if mem.absent else CHECK_EVERY)


def tick(runner, pool_exits, mem, mono, force=False):
    """The objects of the counting as the pool wants them — when due (the exits counted or their lines changed, a
    counter missing in the last reading, CHECK_EVERY s passed — ABSENT_EVERY while a table of theirs is not there; the
    first call of the process always). -> None (not due) | {"lines": {f: [lines]}, "ok", "absent"}; KaskadError — nft
    refused or failed (the next try after RETRY_S)."""
    want = wanted(pool_exits)
    fams = families()
    if not force and not _due(mem, want, mono):
        return None
    got, absent = read_full(runner, fams)
    if got is None:
        mem.fail_at = mono
        raise KaskadError("nft -j list counters failed")
    mem.got = got
    out = {"lines": {}, "ok": True, "absent": sorted(f for f in absent if want.get(f))}
    again, err = False, None
    for f in fams:
        if f in absent:
            continue                                    # never made here: the gateway's table (ABSENT_EVERY)
        chains, e = read_chains(runner, f)
        if e:
            err = err or e
            continue
        lines, redo = plan_family(f, want.get(f), chains, _have(got, f))
        again = again or redo
        out["lines"][f] = lines
        if not lines:
            continue
        res = runner.run([nft.NFT, "-f", nft.STDIN], input="\n".join(lines) + "\n", timeout=NFT_TIMEOUT)
        if not res.ok:
            err = err or ((res.err or res.out or "").strip().splitlines() or ["rc %d" % res.rc])[0][:300]
    if err:
        out["ok"] = False
        mem.fail_at = mono
        raise KaskadError("nft: %s" % util.redact(err))
    mem.fail_at = None
    if not again:
        mem.want, mem.at, mem.absent = want, mono, set(out["absent"])
    return out


def teardown_lines(live):
    """``gw disable`` (net.teardown_script): our chains and counters of ``ip kaskad`` that ``live`` (nft.read_live)
    holds — the chains first; the ip6 table goes whole there."""
    T = FAMS[4]["table"]
    have = set((live or {}).get("chains") or [])
    out = []
    for k in ("out", "in"):
        c = FAMS[4][k]
        if c in have:
            out += ["flush chain %s %s" % (T, c), "delete chain %s %s" % (T, c)]
    out += ["delete counter %s %s" % (T, n) for n in sorted((live or {}).get("counters") or {}) if _NAME.match(str(n))]
    return out
