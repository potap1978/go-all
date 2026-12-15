"""IPv6 WAN unicast-NDP probe and conditional keepalive workaround.

Some hypervisors (e.g. KVM TAP anti-spoof filters when a secondary IPv4 is attached) drop outgoing unicast
Neighbor Solicitation packets from link-local ``fe80::`` toward the upstream router, letting the router's
neighbor entry for our global IPv6 time out to STALE -> FAILED until outgoing IPv6 dies while incoming/first
multicast NDP works.

Owner rule: ONLY activate the workaround when this exact failure is observed (Probe A unicast
``fe80:: -> gw`` gets 0 Neighbor Advertisements AND Probe B multicast ``global -> ff02::1:ffXX:XXXX``
receives a Neighbor Advertisement). On healthy nodes (Probe A succeeds) and when outer IPv6 is absent or
upstream IPv6 is completely down, the workaround MUST stay OFF (service not running, original
``ucast_solicit`` untouched or restored).
"""

import ipaddress
import json
import os
import random
import re
import select
import signal
import socket
import struct
import threading
import time

from .. import paths, util
from ..errors import KaskadError
from ..i18n import tr
from . import addresses, sys as gsys, v6cap

UNIT = "kaskad-gw-ndp.service"
SYSCTL_CONF = "/etc/sysctl.d/90-kaskad-gw-ndp.conf"
RECORD_FILE = "ndp.json"
RUNTIME_FILE = "ndp.json"
PYTHON = "/usr/bin/python3"

ICMPV6_NS = 135
ICMPV6_NA = 136
OPT_SLLAO = 1
OPT_TLLAO = 2
NDP_HOP_LIMIT = 255

NA_FLAG_ROUTER = 0x80000000
NA_FLAG_SOLICITED = 0x40000000
NA_FLAG_OVERRIDE = 0x20000000

IFA_F_TEMPORARY = 0x01
IFA_F_OPTIMISTIC = 0x04
IFA_F_DADFAILED = 0x08
IFA_F_DEPRECATED = 0x20
IFA_F_TENTATIVE = 0x40
BAD_IFA_FLAGS = IFA_F_TENTATIVE | IFA_F_DADFAILED | IFA_F_OPTIMISTIC
SOFT_IFA_FLAGS = IFA_F_DEPRECATED | IFA_F_TEMPORARY

RTF_UP = 0x1
RTF_GATEWAY = 0x2

PROBE_A_ATTEMPTS = 3
PROBE_A_TIMEOUT = 0.6
PROBE_B_ATTEMPTS = 2
PROBE_B_TIMEOUT = 0.8

RECHECK_EVERY = 720             # s: periodic re-check in collector (12 min)
DAEMON_MISS_GRACE_S = 18.0      # s: wait across DAD / networkd reloads before daemon exits 0
DAEMON_MISS_STEP_S = 1.0
KEEPALIVE_MIN_S = 2.5
KEEPALIVE_MAX_S = 3.8
NS_NA_GAP_S = 0.005
MCAST_SOLICIT_MIN = 3

IPPROTO_ICMPV6 = getattr(socket, "IPPROTO_ICMPV6", 58)
ICMP6_FILTER = getattr(socket, "ICMP6_FILTER", 1)
SO_BINDTODEVICE = getattr(socket, "SO_BINDTODEVICE", 25)
IPV6_UNICAST_HOPS = getattr(socket, "IPV6_UNICAST_HOPS", 16)
IPV6_MULTICAST_IF = getattr(socket, "IPV6_MULTICAST_IF", 17)
IPV6_MULTICAST_HOPS = getattr(socket, "IPV6_MULTICAST_HOPS", 18)
IPV6_RECVHOPLIMIT = getattr(socket, "IPV6_RECVHOPLIMIT", 51)
IPV6_HOPLIMIT = getattr(socket, "IPV6_HOPLIMIT", 52)

_now = time.time
_mono = time.monotonic

_IFNAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$")
_HEX32 = re.compile(r"^[0-9a-fA-F]{32}$")
_DIGIT = re.compile(r"^[0-9]+$")
_SYSCTL_KEY = re.compile(r"^net\.ipv6\.neigh\.[A-Za-z0-9_/-]{1,15}\.(ucast_solicit|mcast_solicit)$")


def record_path():
    return os.path.join(paths.gw_dir(), RECORD_FILE)


def runtime_path():
    return os.path.join(paths.gw_run_dir(), RUNTIME_FILE)


def sysctl_conf_path():
    return paths.P(SYSCTL_CONF)


def _sys_key(iface, leaf):
    return "net.ipv6.neigh.%s.%s" % (str(iface).replace(".", "/"), leaf)


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except (OSError, ValueError):
        return None


def _hex32_to_ip6(token):
    if not isinstance(token, str) or not _HEX32.match(token):
        return None
    try:
        return ipaddress.IPv6Address(bytes.fromhex(token))
    except (ValueError, TypeError):
        return None


def _read_mac(iface):
    if not iface or not _IFNAME.match(iface):
        return None
    raw = _read_text(paths.P("/sys/class/net/%s/address" % iface))
    if not raw:
        return None
    parts = raw.strip().split(":")
    if len(parts) != 6:
        return None
    try:
        mac = bytes(int(p, 16) for p in parts)
    except ValueError:
        return None
    if len(mac) != 6 or mac == b"\x00" * 6 or (mac[0] & 1):
        return None
    return mac


def _read_ifindex(iface):
    if not iface or not _IFNAME.match(iface):
        return None
    raw = _read_text(paths.P("/sys/class/net/%s/ifindex" % iface))
    if raw is not None:
        try:
            idx = int(raw.strip(), 10)
            return idx if idx > 0 else None
        except ValueError:
            return None
    if not paths.root():
        try:
            idx = socket.if_nametoindex(iface)
            return idx if idx > 0 else None
        except (OSError, AttributeError):
            return None
    return None


def parse_ipv6_routes(text):
    """Parse ``/proc/net/ipv6_route`` and return usable default IPv6 routes sorted by metric."""
    routes = []
    if not text:
        return routes
    for line in str(text).splitlines():
        cols = line.split()
        if len(cols) < 10:
            continue
        dst = _hex32_to_ip6(cols[0])
        gw = _hex32_to_ip6(cols[4])
        if dst is None or gw is None:
            continue
        try:
            plen = int(cols[1], 16)
            metric = int(cols[5], 16)
            flags = int(cols[8], 16)
        except ValueError:
            continue
        iface = cols[9]
        if not _IFNAME.match(iface) or addresses.skip_iface(iface):
            continue
        if int(dst) != 0 or plen != 0 or not (flags & RTF_UP):
            continue
        if gw.is_unspecified or gw.is_loopback or gw.is_multicast:
            continue
        routes.append({"iface": iface, "gw": str(gw), "metric": metric, "flags": flags})
    routes.sort(key=lambda r: (r["metric"], r["iface"], r["gw"]))
    return routes


def parse_if_inet6(text):
    """Parse ``/proc/net/if_inet6`` -> {iface: {"global": [...], "ll": [...]}}.

    Skips tentative/dadfailed/optimistic addresses and ranks permanent non-deprecated global
    addresses ahead of temporary/deprecated ones.
    """
    raw = {}
    if not text:
        return {}
    for line in str(text).splitlines():
        cols = line.split()
        if len(cols) < 6:
            continue
        ip = _hex32_to_ip6(cols[0])
        if ip is None:
            continue
        try:
            flags = int(cols[4], 16)
        except ValueError:
            continue
        iface = cols[5]
        if not _IFNAME.match(iface) or addresses.skip_iface(iface):
            continue
        if flags & BAD_IFA_FLAGS:
            continue
        ent = raw.setdefault(iface, {"perm": [], "soft": [], "ll": []})
        s = str(ip)
        if ip.is_link_local:
            if s not in ent["ll"]:
                ent["ll"].append(s)
        elif addresses.is_public6(s):
            bucket = "soft" if (flags & SOFT_IFA_FLAGS) else "perm"
            if s not in ent["perm"] and s not in ent["soft"]:
                ent[bucket].append(s)
    return dict((iface, {"global": ent["perm"] + ent["soft"], "ll": ent["ll"]}) for iface, ent in raw.items())


def discover_wan6():
    """Return ``(wan_dict, None)`` when outer IPv6 + default GW + link-local + MAC exist on WAN iface, else ``(None, reason)``."""
    if v6cap.why_off() == "kernel_off":
        return None, "v6_disabled"
    rtext = _read_text(paths.P("/proc/net/ipv6_route"))
    routes = parse_ipv6_routes(rtext)
    if not routes:
        return None, "no_default_gw"
    itext = _read_text(paths.P("/proc/net/if_inet6"))
    ifaces = parse_if_inet6(itext)
    last_reason = "no_global_v6"
    for r in routes:
        iface = r["iface"]
        info = ifaces.get(iface) or {}
        globals6 = info.get("global") or []
        lls = info.get("ll") or []
        if not globals6:
            last_reason = "no_global_v6"
            continue
        if not lls:
            last_reason = "no_link_local"
            continue
        mac = _read_mac(iface)
        if not mac:
            last_reason = "no_mac"
            continue
        ifindex = _read_ifindex(iface)
        if not ifindex:
            last_reason = "bad_ifindex"
            continue
        return {
            "iface": iface,
            "ifindex": ifindex,
            "mac": mac,
            "mac_str": ":".join("%02x" % b for b in mac),
            "gw": r["gw"],
            "global": globals6[0],
            "ll": lls[0],
        }, None
    return None, last_reason


def solicited_node_multicast(target_ip6):
    """RFC 4291 solicited-node multicast address ``ff02::1:ffXX:XXXX`` for ``target_ip6``."""
    b = ipaddress.IPv6Address(str(target_ip6)).packed
    return str(ipaddress.IPv6Address(b"\xff\x02" + (b"\x00" * 9) + b"\x01\xff" + b[13:16]))


def icmpv6_checksum(src_ip6, dst_ip6, msg):
    """RFC 4443 / RFC 2460 ICMPv6 checksum over IPv6 pseudo-header and ``msg``."""
    src_b = ipaddress.IPv6Address(str(src_ip6)).packed
    dst_b = ipaddress.IPv6Address(str(dst_ip6)).packed
    pseudo = src_b + dst_b + struct.pack("!I3xB", len(msg), IPPROTO_ICMPV6)
    data = pseudo + msg
    if len(data) & 1:
        data += b"\x00"
    total = 0
    for i in range(0, len(data), 2):
        total += (data[i] << 8) | data[i + 1]
    while total >> 16:
        total = (total & 0xffff) + (total >> 16)
    return (~total) & 0xffff


def build_ns(src_ip6, dst_ip6, target_ip6, mac):
    """RFC 4861 Neighbor Solicitation (Type 135) with Source Link-Layer Address Option (32 bytes)."""
    if not isinstance(mac, (bytes, bytearray)) or len(mac) != 6:
        raise ValueError("MAC must be 6 bytes")
    tgt_b = ipaddress.IPv6Address(str(target_ip6)).packed
    opt = struct.pack("!BB", OPT_SLLAO, 1) + bytes(mac)
    body0 = struct.pack("!BBHI", ICMPV6_NS, 0, 0, 0) + tgt_b + opt
    cs = icmpv6_checksum(src_ip6, dst_ip6, body0)
    return struct.pack("!BBH", ICMPV6_NS, 0, cs) + body0[4:]


def build_na(src_ip6, dst_ip6, target_ip6, mac, solicited=True, override=True, router=False):
    """RFC 4861 Neighbor Advertisement (Type 136, default R=0,S=1,O=1) with Target Link-Layer Address Option (32 bytes)."""
    if not isinstance(mac, (bytes, bytearray)) or len(mac) != 6:
        raise ValueError("MAC must be 6 bytes")
    flags = 0
    if router:
        flags |= NA_FLAG_ROUTER
    if solicited:
        flags |= NA_FLAG_SOLICITED
    if override:
        flags |= NA_FLAG_OVERRIDE
    tgt_b = ipaddress.IPv6Address(str(target_ip6)).packed
    opt = struct.pack("!BB", OPT_TLLAO, 1) + bytes(mac)
    body0 = struct.pack("!BBHI", ICMPV6_NA, 0, 0, flags) + tgt_b + opt
    cs = icmpv6_checksum(src_ip6, dst_ip6, body0)
    return struct.pack("!BBH", ICMPV6_NA, 0, cs) + body0[4:]


def parse_na(data):
    """Parse ICMPv6 Neighbor Advertisement (Type 136, Code 0) payload, or return None if invalid."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 24:
        return None
    ptype, code, _ = struct.unpack("!BBH", data[:4])
    if ptype != ICMPV6_NA or code != 0:
        return None
    flags = struct.unpack("!I", data[4:8])[0]
    target = str(ipaddress.IPv6Address(bytes(data[8:24])))
    tllao = None
    off = 24
    while off + 2 <= len(data):
        opt_type = data[off]
        opt_len = data[off + 1] * 8
        if opt_len <= 0 or off + opt_len > len(data):
            return None
        if opt_type == OPT_TLLAO and opt_len >= 8:
            tllao = bytes(data[off + 2:off + 8])
        off += opt_len
    return {
        "flags": flags,
        "router": bool(flags & NA_FLAG_ROUTER),
        "solicited": bool(flags & NA_FLAG_SOLICITED),
        "override": bool(flags & NA_FLAG_OVERRIDE),
        "target": target,
        "tllao": tllao,
    }


def icmp6_filter_bytes(allow_na=False):
    """Return 32-byte ``struct icmp6_filter`` matching Linux ``__u32 data[8]`` (block all, optionally pass Type 136)."""
    words = [0xffffffff] * 8
    if allow_na:
        words[ICMPV6_NA >> 5] &= ~(1 << (ICMPV6_NA & 31))
    return struct.pack("8I", *words)


def _open_socket(iface, ifindex, src_ip6, allow_na=False, sock_factory=None):
    factory = sock_factory or socket.socket
    sock = factory(socket.AF_INET6, socket.SOCK_RAW, IPPROTO_ICMPV6)
    try:
        if hasattr(sock, "setblocking"):
            sock.setblocking(False)
        sock.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, iface.encode("ascii") + b"\x00")
        sock.setsockopt(socket.IPPROTO_IPV6, IPV6_UNICAST_HOPS, NDP_HOP_LIMIT)
        sock.setsockopt(socket.IPPROTO_IPV6, IPV6_MULTICAST_HOPS, NDP_HOP_LIMIT)
        sock.setsockopt(socket.IPPROTO_IPV6, IPV6_MULTICAST_IF, struct.pack("I", int(ifindex)))
        sock.setsockopt(IPPROTO_ICMPV6, ICMP6_FILTER, icmp6_filter_bytes(allow_na=allow_na))
        if allow_na:
            try:
                sock.setsockopt(socket.IPPROTO_IPV6, IPV6_RECVHOPLIMIT, 1)
            except OSError:
                pass
        scope = int(ifindex) if ipaddress.IPv6Address(str(src_ip6)).is_link_local else 0
        sock.bind((str(src_ip6), 0, 0, scope))
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


def _dst_tuple(dst_ip6, ifindex):
    ip = ipaddress.IPv6Address(str(dst_ip6))
    scope = int(ifindex) if (ip.is_link_local or ip.is_multicast) else 0
    return (str(ip), 0, 0, scope)


def _canon_peer(addr):
    if isinstance(addr, tuple) and addr:
        raw = str(addr[0]).split("%", 1)[0]
    else:
        raw = str(addr or "").split("%", 1)[0]
    try:
        return str(ipaddress.IPv6Address(raw))
    except ValueError:
        return None


def _recv_na(sock):
    if hasattr(sock, "recvmsg"):
        data, ancdata, _flags, peer = sock.recvmsg(512, 128)
        for cmsg_level, cmsg_type, cmsg_data in ancdata or ():
            if cmsg_level == socket.IPPROTO_IPV6 and ctype_hlim(cmsg_type) and len(cmsg_data) >= 4:
                hlim = struct.unpack("i", cmsg_data[:4])[0]
                if hlim != NDP_HOP_LIMIT:
                    return None, peer
        return data, peer
    return sock.recvfrom(512)


def ctype_hlim(cmsg_type):
    return cmsg_type in (IPV6_HOPLIMIT, IPV6_RECVHOPLIMIT)


def _send_and_wait_na(sock, pkt, dst_tuple, target_gw, own_ips, attempts, timeout_s, select_fn=None):
    sel = select_fn or select.select
    target_canon = str(ipaddress.IPv6Address(str(target_gw)))
    for _ in range(attempts):
        try:
            sock.sendto(pkt, dst_tuple)
        except OSError:
            continue
        deadline = _mono() + timeout_s
        while True:
            rem = deadline - _mono()
            if rem <= 0:
                break
            readable, _, _ = sel([sock], [], [], rem)
            if not readable:
                break
            try:
                data, peer = _recv_na(sock)
            except (BlockingIOError, socket.timeout):
                continue
            if data is None:
                continue
            na = parse_na(data)
            if na is None or na["target"] != target_canon:
                continue
            src_peer = _canon_peer(peer)
            if src_peer and src_peer in own_ips:
                continue
            return True
    return False


def probe(wan=None, sock_factory=None, now=None, select_fn=None):
    """Run deterministic 2-stage IPv6 NDP probe on WAN interface.

    Returns dict with ``outcome`` in {"ok", "broken", "upstream_down", "absent", "error"}.
    """
    ts = util.now_iso() if now is None else now
    if wan is None:
        wan, reason = discover_wan6()
    else:
        reason = None
    if not wan:
        return {
            "outcome": "absent",
            "reason": reason or "no_wan6",
            "wan": None,
            "probe_a_ok": False,
            "probe_b_ok": False,
            "checked_at": ts,
        }
    own_ips = set([str(ipaddress.IPv6Address(wan["ll"])), str(ipaddress.IPv6Address(wan["global"]))])
    try:
        sock_a = _open_socket(wan["iface"], wan["ifindex"], wan["ll"], allow_na=True, sock_factory=sock_factory)
        try:
            pkt_a = build_ns(wan["ll"], wan["gw"], wan["gw"], wan["mac"])
            a_ok = _send_and_wait_na(
                sock_a, pkt_a, _dst_tuple(wan["gw"], wan["ifindex"]),
                wan["gw"], own_ips, PROBE_A_ATTEMPTS, PROBE_A_TIMEOUT, select_fn=select_fn,
            )
        finally:
            try:
                sock_a.close()
            except OSError:
                pass
        if a_ok:
            return {
                "outcome": "ok",
                "reason": None,
                "wan": wan,
                "probe_a_ok": True,
                "probe_b_ok": False,
                "checked_at": ts,
            }
        mcast_dst = solicited_node_multicast(wan["gw"])
        sock_b = _open_socket(wan["iface"], wan["ifindex"], wan["global"], allow_na=True, sock_factory=sock_factory)
        try:
            pkt_b = build_ns(wan["global"], mcast_dst, wan["gw"], wan["mac"])
            b_ok = _send_and_wait_na(
                sock_b, pkt_b, _dst_tuple(mcast_dst, wan["ifindex"]),
                wan["gw"], own_ips, PROBE_B_ATTEMPTS, PROBE_B_TIMEOUT, select_fn=select_fn,
            )
        finally:
            try:
                sock_b.close()
            except OSError:
                pass
        return {
            "outcome": "broken" if b_ok else "upstream_down",
            "reason": "unicast_filtered" if b_ok else "upstream_no_reply",
            "wan": wan,
            "probe_a_ok": False,
            "probe_b_ok": b_ok,
            "checked_at": ts,
        }
    except PermissionError:
        return {
            "outcome": "error",
            "reason": "eperm",
            "wan": wan,
            "probe_a_ok": False,
            "probe_b_ok": False,
            "checked_at": ts,
        }
    except (OSError, ValueError) as e:
        return {
            "outcome": "error",
            "reason": util.redact(str(e))[:120],
            "wan": wan,
            "probe_a_ok": False,
            "probe_b_ok": False,
            "checked_at": ts,
        }


def unit_text():
    code = ("import runpy, sys; sys.path.insert(0, '%s'); "
            "runpy.run_module('kaskad.gw.ndp', run_name='__main__', alter_sys=True)" % paths.lib_current())
    return "\n".join([
        "[Unit]",
        "Description=Kaskad 3: IPv6 gateway NDP keepalive (unicast NDP filter workaround)",
        "After=kaskad-net.service network-online.target",
        "Wants=network-online.target",
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=simple",
        "AmbientCapabilities=CAP_NET_RAW",
        "CapabilityBoundingSet=CAP_NET_RAW",
        "NoNewPrivileges=yes",
        'ExecStart=%s -I -c "%s" run' % (PYTHON, code),
        "Restart=on-failure",
        "RestartSec=5",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def recorded():
    doc = _read_json(record_path())
    if not doc or not isinstance(doc.get("ifaces"), dict) or not doc["ifaces"]:
        return None
    return doc


def _read_runtime():
    return _read_json(runtime_path())


def _write_runtime(doc):
    try:
        out = {
            "state": doc.get("state"),
            "active": bool(doc.get("active")),
            "broken": bool(doc.get("broken")),
            "iface": doc.get("iface"),
            "gw": doc.get("gw"),
            "global": doc.get("global"),
            "reason": doc.get("reason"),
            "checked_at": doc.get("checked_at"),
            "checked_epoch": float(_now()),
        }
        util.atomic_write(runtime_path(), util.json_text(out), 0o644)
    except OSError:
        pass


def _valid_sysctl_val(v):
    return isinstance(v, str) and bool(_DIGIT.match(v))


def _sysctl_set(runner, key, value):
    if not _SYSCTL_KEY.match(str(key)) or not _valid_sysctl_val(str(value)):
        raise ValueError("bad sysctl %r=%r" % (key, value))
    val = str(value)
    if gsys.sysctl_get(runner, key) == val:
        return False
    res = runner.run(["sysctl", "-w", "%s=%s" % (key, val)])
    if not res.ok:
        err = (res.err or res.out or "").strip()[:200] or "rc %s" % res.rc
        raise KaskadError(tr("gw_v6sys.refused", name=key, value=val, error=err))
    return True


def _restore_entry(runner, iface, entry):
    if not _IFNAME.match(str(iface)) or not isinstance(entry, dict):
        return []
    restored = []
    for leaf in ("ucast_solicit", "mcast_solicit"):
        orig = entry.get("orig_" + leaf)
        ours = entry.get("ours_" + leaf)
        if not _valid_sysctl_val(orig) or not _valid_sysctl_val(ours) or orig == ours:
            continue
        key = _sys_key(iface, leaf)
        if gsys.sysctl_get(runner, key) == ours:
            _sysctl_set(runner, key, orig)
            restored.append((key, orig))
    return restored


def _sysctl_conf_text(iface, entry):
    lines = [
        "# Managed by goKaskad K-3 (unicast IPv6 NDP filter workaround); removed automatically when not needed.",
        "%s = %s" % (_sys_key(iface, "ucast_solicit"), entry["ours_ucast_solicit"]),
    ]
    if entry.get("ours_mcast_solicit") is not None:
        lines.append("%s = %s" % (_sys_key(iface, "mcast_solicit"), entry["ours_mcast_solicit"]))
    return "\n".join(lines) + "\n"


def _unlink(path):
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False


def _sysctl_applied(runner, iface):
    rec = recorded()
    if not rec:
        return False
    entry = rec["ifaces"].get(iface)
    if not isinstance(entry, dict) or entry.get("ours_ucast_solicit") != "0":
        return False
    if gsys.sysctl_get(runner, _sys_key(iface, "ucast_solicit")) != "0":
        return False
    if entry.get("ours_mcast_solicit") is not None:
        if gsys.sysctl_get(runner, _sys_key(iface, "mcast_solicit")) != entry["ours_mcast_solicit"]:
            return False
    return True


def ensure_active(runner, wan):
    """Save pre-workaround sysctl values without clobbering, apply sysctl override, and start ``kaskad-gw-ndp.service``."""
    iface = wan["iface"]
    if not _IFNAME.match(iface):
        raise ValueError("bad interface name: %r" % iface)
    prev_rec = recorded()
    prev_ifaces = (prev_rec or {}).get("ifaces")
    prev_entry = prev_ifaces.get(iface) if isinstance(prev_ifaces, dict) else None
    had_iface = isinstance(prev_entry, dict) and "ours_ucast_solicit" in prev_entry
    rec = prev_rec or {"v": 1, "ifaces": {}}
    ifaces = dict(rec.get("ifaces") or {})
    # Restore any previously modified different interface first if WAN interface changed.
    for old_if in list(ifaces):
        if old_if != iface:
            _restore_entry(runner, old_if, ifaces.pop(old_if))

    entry = ifaces.get(iface)
    if not isinstance(entry, dict) or "ours_ucast_solicit" not in entry:
        orig_u = gsys.sysctl_get(runner, _sys_key(iface, "ucast_solicit"))
        orig_m = gsys.sysctl_get(runner, _sys_key(iface, "mcast_solicit"))
        ours_m = None
        if _valid_sysctl_val(orig_m) and int(orig_m, 10) < MCAST_SOLICIT_MIN:
            ours_m = str(MCAST_SOLICIT_MIN)
        entry = {
            "orig_ucast_solicit": orig_u if _valid_sysctl_val(orig_u) else None,
            "ours_ucast_solicit": "0",
            "orig_mcast_solicit": orig_m if (_valid_sysctl_val(orig_m) and ours_m is not None) else None,
            "ours_mcast_solicit": ours_m,
            "saved_at": util.now_iso(),
        }
        ifaces[iface] = entry
    new_rec = {"v": 1, "ifaces": ifaces}
    # Persist pre-workaround record first so an interrupted sysctl change never loses originals;
    # write 90-kaskad-gw-ndp.conf and start service ONLY after live sysctl -w succeeds.
    util.atomic_write(record_path(), util.json_text(new_rec), 0o600)
    try:
        _sysctl_set(runner, _sys_key(iface, "ucast_solicit"), "0")
        if entry.get("ours_ucast_solicit") is not None and entry.get("ours_mcast_solicit") is not None:
            _sysctl_set(runner, _sys_key(iface, "mcast_solicit"), entry["ours_mcast_solicit"])
    except Exception:
        try:
            _restore_entry(runner, iface, entry)
        except (KaskadError, OSError, ValueError):
            pass
        if not had_iface:
            ifaces.pop(iface, None)
        if not ifaces:
            _unlink(record_path())
        else:
            util.atomic_write(record_path(), util.json_text({"v": 1, "ifaces": ifaces}), 0o600)
        raise

    util.atomic_write(sysctl_conf_path(), _sysctl_conf_text(iface, entry), 0o644)
    gsys.ensure_unit(runner, UNIT, unit_text())
    return {"iface": iface, "unit": UNIT, "sysctl_conf": sysctl_conf_path()}


def ensure_off(runner, restore_sysctl=True, drop_runtime=False):
    """Stop/remove ``kaskad-gw-ndp.service``, restore original sysctl values if unchanged externally, and remove files."""
    unit_gone = False
    if os.path.lexists(gsys.unit_path(UNIT)) or gsys.unit_active(runner, UNIT) or gsys.unit_enabled(runner, UNIT):
        unit_gone = gsys.remove_unit(runner, UNIT)
    restored = []
    rec = recorded()
    if restore_sysctl and rec:
        for iface, entry in sorted(rec.get("ifaces", {}).items()):
            restored.extend(_restore_entry(runner, iface, entry))
    conf_gone = _unlink(sysctl_conf_path())
    rec_gone = _unlink(record_path())
    if drop_runtime:
        _unlink(runtime_path())
    return {
        "unit_removed": bool(unit_gone),
        "restored": restored,
        "conf_removed": conf_gone,
        "record_removed": rec_gone,
    }


def _leftover(runner):
    return bool(
        recorded()
        or gsys.unit_active(runner, UNIT)
        or gsys.unit_enabled(runner, UNIT)
        or os.path.lexists(sysctl_conf_path())
        or os.path.lexists(gsys.unit_path(UNIT))
    )


def _doc_from_probe(res, active, broken=None):
    wan = res.get("wan") if isinstance(res, dict) else None
    outc = res.get("outcome") if isinstance(res, dict) else "unknown"
    if outc == "broken":
        st_name = "workaround"
        is_broken = True
    elif outc in ("ok", "absent", "upstream_down", "error"):
        st_name = outc
        is_broken = bool(broken) if broken is not None else False
    else:
        st_name = "unknown"
        is_broken = bool(broken) if broken is not None else False
    return {
        "state": st_name,
        "active": bool(active),
        "broken": is_broken,
        "iface": wan.get("iface") if isinstance(wan, dict) else None,
        "gw": wan.get("gw") if isinstance(wan, dict) else None,
        "global": wan.get("global") if isinstance(wan, dict) else None,
        "reason": res.get("reason") if isinstance(res, dict) else None,
        "checked_at": res.get("checked_at") if isinstance(res, dict) else None,
    }


def message_for(doc):
    """Return ``(i18n_key, args)`` describing NDP diagnostic ``doc``."""
    if not isinstance(doc, dict):
        return "gw_ndp.status.unknown", {}
    st_name = doc.get("state") or "unknown"
    iface = doc.get("iface") or "?"
    gw = doc.get("gw") or "?"
    if st_name == "ok":
        return "gw_ndp.status.ok", {"iface": iface, "gw": gw}
    if st_name == "workaround":
        if doc.get("active"):
            return "gw_ndp.status.workaround_on", {"iface": iface, "gw": gw}
        return "gw_ndp.status.workaround_down", {"iface": iface, "gw": gw}
    if st_name == "upstream_down":
        return "gw_ndp.status.upstream_down", {"iface": iface, "gw": gw}
    if st_name == "absent":
        return "gw_ndp.status.absent", {}
    if st_name == "error":
        return "gw_ndp.status.error", {"reason": doc.get("reason") or "?"}
    return "gw_ndp.status.unknown", {}


def render_status(doc, lang=None):
    key, args = message_for(doc)
    return tr(key, lang, **args)


def with_detail(doc, lang=None):
    base = dict(doc) if isinstance(doc, dict) else {"state": "unknown", "active": False, "broken": False}
    base["detail"] = render_status(base, lang=lang)
    return base


def status_doc(runner=None, live_doc=None, probe_doc=None):
    """Return current NDP diagnostic dict (files + unit state; never invokes raw probes)."""
    if isinstance(probe_doc, dict) and probe_doc.get("state"):
        return with_detail(probe_doc)
    live_ndp = (live_doc or {}).get("gateway", {}).get("ndp") if isinstance(live_doc, dict) else None
    rt = _read_runtime()
    active = bool(gsys.unit_active(runner, UNIT)) if runner is not None else bool(
        (live_ndp or rt or {}).get("active")
    )
    src = rt or live_ndp
    if isinstance(src, dict) and src.get("state"):
        out = dict(src, active=active)
        if recorded() and out["state"] == "ok" and out["active"]:
            out["state"] = "workaround"
            out["broken"] = True
        return with_detail(out)
    wan, reason = discover_wan6()
    if recorded() or active:
        out = {
            "state": "workaround",
            "active": active,
            "broken": True,
            "iface": wan["iface"] if wan else next(iter((recorded() or {}).get("ifaces", {})), None),
            "gw": wan["gw"] if wan else None,
            "global": wan["global"] if wan else None,
            "reason": "unicast_filtered",
            "checked_at": None,
        }
        return with_detail(out)
    if wan is None:
        return with_detail({
            "state": "absent",
            "active": False,
            "broken": False,
            "iface": None,
            "gw": None,
            "global": None,
            "reason": reason,
            "checked_at": None,
        })
    return with_detail({
        "state": "unknown",
        "active": False,
        "broken": False,
        "iface": wan["iface"],
        "gw": wan["gw"],
        "global": wan["global"],
        "reason": None,
        "checked_at": None,
    })


def _journal(log, key, **kw):
    with util.journal_lang():
        msg = tr(key, **kw)
    (log or util.log_action)(msg)


def _fresh_runtime_matches(runner):
    """Return cached status dict when runtime file is younger than RECHECK_EVERY and system invariants still match."""
    rt = _read_runtime()
    if not isinstance(rt, dict):
        return None
    st_name = rt.get("state")
    if st_name not in ("ok", "workaround", "upstream_down", "absent"):
        return None
    ts = rt.get("checked_epoch")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    age = _now() - float(ts)
    if age < 0 or age >= RECHECK_EVERY:
        return None
    wan, _ = discover_wan6()
    if st_name == "absent":
        if wan is not None or _leftover(runner):
            return None
        return dict(rt, active=False)
    if wan is None or wan.get("iface") != rt.get("iface") or wan.get("gw") != rt.get("gw"):
        return None
    if st_name == "workaround":
        if not (gsys.unit_active(runner, UNIT) and gsys.unit_enabled(runner, UNIT) and _sysctl_applied(runner, wan["iface"])):
            return None
        return dict(rt, active=True)
    if _leftover(runner):
        return None
    return dict(rt, active=False)


def _disabled_log_key(outc):
    if outc == "ok":
        return "gw_ndp.log.disabled_ok", {}
    if outc == "upstream_down":
        return "gw_ndp.log.disabled_upstream", {}
    return "gw_ndp.log.disabled_away", {"reason": outc}


def _probe_json_doc(res):
    out = dict(res) if isinstance(res, dict) else {"outcome": "error"}
    wan = out.get("wan")
    if isinstance(wan, dict):
        w = dict(wan)
        if isinstance(w.get("mac"), (bytes, bytearray)):
            w["mac"] = w.get("mac_str") or ":".join("%02x" % b for b in w["mac"])
        out["wan"] = w
    return out


def reconcile(runner, probe_fn=None, log=None):
    """Probe WAN IPv6 NDP and apply conditional workaround decision matrix.

    Returns ``{"probe": probe_result, "status": status_dict, "changed": "enabled"|"disabled"|None}``.
    """
    was_active = bool(recorded() or gsys.unit_active(runner, UNIT) or os.path.lexists(sysctl_conf_path()))
    res = (probe_fn or probe)()
    outc = res.get("outcome")
    changed = None
    if outc == "broken":
        if not was_active or not gsys.unit_active(runner, UNIT) or not gsys.unit_enabled(runner, UNIT) \
                or not _sysctl_applied(runner, res["wan"]["iface"]):
            ensure_active(runner, res["wan"])
            if not was_active:
                changed = "enabled"
                _journal(log, "gw_ndp.log.enabled", iface=res["wan"]["iface"], gw=res["wan"]["gw"])
        doc = _doc_from_probe(res, active=True, broken=True)
        _write_runtime(doc)
        return {"probe": _probe_json_doc(res), "status": with_detail(doc), "changed": changed}

    if outc in ("ok", "absent", "upstream_down"):
        if _leftover(runner):
            ensure_off(runner, restore_sysctl=True)
            if was_active:
                changed = "disabled"
                k, kw = _disabled_log_key(outc)
                _journal(log, k, **kw)
        doc = _doc_from_probe(res, active=False, broken=False)
        _write_runtime(doc)
        return {"probe": _probe_json_doc(res), "status": with_detail(doc), "changed": changed}

    # outcome == "error": preserve previous active workaround on transient socket/permission error (do not flap off).
    rt = _read_runtime()
    active_now = gsys.unit_active(runner, UNIT)
    if res.get("reason") == "eperm" and isinstance(rt, dict) and rt.get("state") in ("ok", "absent", "upstream_down", "workaround"):
        doc = dict(rt, active=active_now)
    else:
        doc = _doc_from_probe(res, active=active_now, broken=bool(recorded()))
    if res.get("reason") != "eperm":
        _write_runtime(doc)
    return {"probe": _probe_json_doc(res), "status": with_detail(doc), "changed": None}


def check_with_status(st, runner, repair=False, log=None, probe_fn=None, cached=False, probe_res=None):
    """Watchdog / ``gw check`` hook returning ``(problems, status_doc)``."""
    if probe_res is None and cached:
        fresh_doc = _fresh_runtime_matches(runner)
        if fresh_doc is not None:
            return [], with_detail(fresh_doc)
    res = probe_res if probe_res is not None else (probe_fn or probe)()
    outc = res.get("outcome")
    probs = []
    if outc == "error":
        # Non-root / missing CAP_NET_RAW or transient kernel failure: only check existing service if workaround is recorded.
        if recorded() and not gsys.unit_active(runner, UNIT):
            p = {"kind": "gw_ndp", "detail": tr("gw_ndp.check.down_generic", unit=UNIT), "repaired": False}
            if repair:
                try:
                    wan = res.get("wan")
                    if wan:
                        ensure_active(runner, wan)
                    else:
                        gsys.systemd(runner, "restart", UNIT, no_block=True)
                    p["repaired"] = True
                    if log:
                        with util.journal_lang():
                            log("gw_ndp", tr("gw_ndp.log.restarted", unit=UNIT))
                except (KaskadError, OSError, ValueError) as e:
                    p["error"] = util.redact(str(e))
            probs.append(p)
        return probs, status_doc(runner)

    if outc == "broken":
        wan = res["wan"]
        unit_ok = gsys.unit_active(runner, UNIT) and gsys.unit_enabled(runner, UNIT)
        sys_ok = _sysctl_applied(runner, wan["iface"])
        if unit_ok and sys_ok:
            doc = _doc_from_probe(res, active=True, broken=True)
            _write_runtime(doc)
            return probs, with_detail(doc)
        p = {"kind": "gw_ndp", "detail": tr("gw_ndp.check.broken_off", iface=wan["iface"], gw=wan["gw"]), "repaired": False}
        if repair:
            try:
                ensure_active(runner, wan)
                p["repaired"] = True
                if log:
                    with util.journal_lang():
                        log("gw_ndp", tr("gw_ndp.log.enabled", iface=wan["iface"], gw=wan["gw"]))
                doc = _doc_from_probe(res, active=True, broken=True)
                _write_runtime(doc)
                probs.append(p)
                return probs, with_detail(doc)
            except (KaskadError, OSError, ValueError) as e:
                p["error"] = util.redact(str(e))
        doc = _doc_from_probe(res, active=bool(gsys.unit_active(runner, UNIT)), broken=True)
        _write_runtime(doc)
        probs.append(p)
        return probs, with_detail(doc)

    # ok, absent, or upstream_down -> workaround MUST be OFF
    if _leftover(runner):
        p = {"kind": "gw_ndp_stale", "detail": tr("gw_ndp.check.stale_on"), "repaired": False}
        if repair:
            try:
                ensure_off(runner, restore_sysctl=True)
                p["repaired"] = True
                if log:
                    k, kw = _disabled_log_key(outc)
                    with util.journal_lang():
                        log("gw_ndp", tr(k, **kw))
                doc = _doc_from_probe(res, active=False, broken=False)
                _write_runtime(doc)
                probs.append(p)
                return probs, with_detail(doc)
            except (KaskadError, OSError, ValueError) as e:
                p["error"] = util.redact(str(e))
        doc = _doc_from_probe(res, active=bool(gsys.unit_active(runner, UNIT)), broken=False)
        _write_runtime(doc)
        probs.append(p)
        return probs, with_detail(doc)

    doc = _doc_from_probe(res, active=False, broken=False)
    _write_runtime(doc)
    return probs, with_detail(doc)


def check(st, runner, repair=False, log=None, probe_fn=None, cached=False, probe_res=None):
    """Watchdog / ``gw check`` hook returning list of problem dicts (empty when healthy, absent, or active-protected)."""
    return check_with_status(
        st, runner, repair=repair, log=log, probe_fn=probe_fn, cached=cached, probe_res=probe_res,
    )[0]


def probe_status(runner, probe_fn=None):
    """Read-only NDP probe -> status dict with detail (falls back to saved/runtime status on EPERM)."""
    res = (probe_fn or probe)()
    if res.get("outcome") == "error":
        return status_doc(runner)
    active = bool(gsys.unit_active(runner, UNIT))
    doc = _doc_from_probe(res, active=active, broken=res.get("outcome") == "broken")
    return with_detail(doc)


def overview_warning(ndp_doc, lang=None):
    """Return informational warning line for panel ``overview.warnings`` only while workaround is active, else None."""
    if isinstance(ndp_doc, dict) and ndp_doc.get("state") == "workaround" and ndp_doc.get("active"):
        kw = {"iface": ndp_doc.get("iface") or "?", "gw": ndp_doc.get("gw") or "?"}
        return tr("gw_ndp.panel.warning", lang, **kw)
    return None


def _keepalive_cycle(sock, wan, sleep_fn, rng, stop_event, sock_factory=None):
    """Send 1 multicast NS + 5 ms later 1 unicast Solicited+Override NA on ``wan``. Returns ``(sock, sent_ok)``."""
    mcast_dst = solicited_node_multicast(wan["gw"])
    ns_pkt = build_ns(wan["global"], mcast_dst, wan["gw"], wan["mac"])
    na_pkt = build_na(wan["global"], wan["gw"], wan["global"], wan["mac"], solicited=True, override=True, router=False)
    created = sock is None
    if created:
        sock = _open_socket(wan["iface"], wan["ifindex"], wan["global"], allow_na=False, sock_factory=sock_factory)
    try:
        sock.sendto(ns_pkt, _dst_tuple(mcast_dst, wan["ifindex"]))
        if stop_event is not None:
            if stop_event.wait(NS_NA_GAP_S):
                return sock, False
        else:
            sleep_fn(NS_NA_GAP_S)
        sock.sendto(na_pkt, _dst_tuple(wan["gw"], wan["ifindex"]))
        return sock, True
    except BaseException:
        if created:
            try:
                sock.close()
            except OSError:
                pass
        raise


def run_daemon(stop_event=None, max_cycles=None, sleep_fn=time.sleep, sock_factory=None, rng=None, wan_fn=None,
               miss_grace_s=None, miss_step_s=None):
    """Keepalive daemon loop for ``kaskad-gw-ndp.service``. Exits cleanly (0) if outer IPv6 stays absent past grace."""
    stop = stop_event or threading.Event()
    if threading.current_thread() is threading.main_thread() and stop_event is None:
        def _stop(_sig, _frm):
            stop.set()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _stop)
            except (OSError, ValueError):
                pass

    rnd = rng or random.SystemRandom()
    get_wan = wan_fn or discover_wan6
    grace_s = DAEMON_MISS_GRACE_S if miss_grace_s is None else float(miss_grace_s)
    step_s = DAEMON_MISS_STEP_S if miss_step_s is None else float(miss_step_s)
    sock = None
    bound = None        # (iface, ifindex, global_ip6, mac)
    cycles = 0

    def _close_sock():
        nonlocal sock, bound
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
            sock = None
        bound = None

    def _wait_wan():
        wan, _ = get_wan()
        if wan:
            return wan
        _close_sock()
        if grace_s <= 0:
            return None
        since = _mono()
        while not stop.is_set():
            elapsed = _mono() - since
            if elapsed >= grace_s:
                return None
            step = min(step_s, max(0.0, grace_s - elapsed))
            if stop.wait(step):
                return None
            wan_now, _ = get_wan()
            if wan_now:
                return wan_now
        return None

    try:
        while not stop.is_set():
            if max_cycles is not None and cycles >= max_cycles:
                break
            wan = _wait_wan()
            if not wan:
                break
            cur_key = (wan["iface"], wan["ifindex"], wan["global"], wan["mac"])
            if sock is not None and cur_key != bound:
                _close_sock()
            try:
                sock, sent = _keepalive_cycle(sock, wan, sleep_fn, rnd, stop, sock_factory=sock_factory)
                bound = cur_key
                cycles += 1
                if not sent or stop.is_set() or (max_cycles is not None and cycles >= max_cycles):
                    break
            except (OSError, ValueError):
                _close_sock()
                wan_now = _wait_wan()
                if not wan_now:
                    break
                cycles += 1
                if max_cycles is not None and cycles >= max_cycles:
                    break
                if stop.wait(step_s):
                    break
                continue
            delay = float(rnd.uniform(KEEPALIVE_MIN_S, KEEPALIVE_MAX_S))
            if stop.wait(delay):
                break
    finally:
        _close_sock()
    return 0


def main(argv=None):
    cmd = (argv[0] if argv else "run")
    if cmd == "run":
        return run_daemon()
    if cmd == "probe":
        print(util.json_text(_probe_json_doc(probe())))
        return 0
    return 2


if __name__ == "__main__":
    import sys as _sys
    raise SystemExit(main(_sys.argv[1:]))
