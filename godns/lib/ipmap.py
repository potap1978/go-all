#!/usr/bin/env python3
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# Read-only host IP, active listener, and VPS neighbour scanner for goDNS pro.
# Stdlib only (Python 3.8+, Ubuntu 22.04/24.04/26.04 and macOS test hosts).
#
# Environment overrides for offline / sandbox tests:
#   GODNS_IPMAP_ADDR_OUT   — output of `ip -o addr show scope global`
#   GODNS_IPMAP_ROUTE_OUT  — output of `ip -4 route get 1.1.1.1`
#   GODNS_IPMAP_ROUTE6_OUT — output of `ip -6 route get 2606:4700:4700::1111`
#   GODNS_IPMAP_SS_OUT     — output of `ss -Hlnptu` (or `ss -Hlntp`)
#   GODNS_IPMAP_UNITS_OUT  — active systemd service names (newline/space separated)
#   GODNS_IPMAP_ROOT       — root prefix for default config/directory discovery

import argparse
import glob
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

VIRTUAL_IFACE_PREFIXES = (
    "lo",
    "docker",
    "br-",
    "veth",
    "virbr",
    "cni",
    "cni-",
    "cbr",
    "flannel",
    "cali",
    "cilium",
    "weave",
    "vxlan",
    "kube",
    "lxc",
    "lxd",
    "incus",
    "podman",
    "tun",
    "tap",
    "tunl",
    "ip6tnl",
    "sit",
    "gre",
    "erspan",
    "ipsec",
    "vti",
    "xfrm",
    "wg",
    "awg",
    "kawg",
    "kgw",
    "warp",
    "gtwarp",
    "cloudflarewarp",
    "tailscale",
    "zt",
    "nebula",
    "ppp",
    "vpns",
    "ifb",
    "dummy",
    "macvtap",
)

VIRTUAL_LINK_KINDS = {
    "tun",
    "tap",
    "wireguard",
    "amneziawg",
    "veth",
    "bridge",
    "vxlan",
    "geneve",
    "bareudp",
    "gre",
    "gretap",
    "ip6gre",
    "ip6gretap",
    "erspan",
    "ip6erspan",
    "ipip",
    "sit",
    "ip6tnl",
    "vti",
    "vti6",
    "xfrm",
    "dummy",
    "ifb",
    "macvtap",
    "ipvlan",
    "nlmon",
    "can",
}

IPV6_ULA_NET = ipaddress.IPv6Network("fc00::/7")
IPV6_SITELOCAL_NET = ipaddress.IPv6Network("fec0::/10")
IPV6_DOC_NET = ipaddress.IPv6Network("2001:db8::/32")
IPV4_DOC_NETS = (
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
)
IPV6_SKIP_FLAGS = {"tentative", "dadfailed", "temporary", "deprecated"}

GENERIC_SERVICES: Dict[str, Tuple[str, str]] = {
    "nginx": ("nginx", "nginx"),
    "caddy": ("caddy", "Caddy"),
    "apache2": ("apache2", "Apache"),
    "httpd": ("apache2", "Apache"),
    "unbound": ("unbound", "Unbound"),
    "dnsmasq": ("dnsmasq", "dnsmasq"),
    "adguardhome": ("adguardhome", "AdGuardHome"),
    "systemd-resolve": ("systemd-resolved", "systemd-resolved"),
    "systemd-resolved": ("systemd-resolved", "systemd-resolved"),
    "coredns": ("coredns", "CoreDNS"),
    "named": ("named", "BIND9"),
    "haproxy": ("haproxy", "HAProxy"),
    "traefik": ("traefik", "Traefik"),
}

WATCHED_PORTS = (443, 853, 80, 53)
ALT_DOH_PORTS = (4443, 8453, 9444, 5443, 7444)

USERS_PROC_RE = re.compile(r'\("([^"]+)",pid=(\d+)')
ADDR_LINE_RE = re.compile(
    r"^\d+:\s+([^\s:@]+)(?:@\S+)?\s+(inet6?)\s+([^\s/]+)(?:/\d+)?"
)


def _run_cmd(argv: List[str], timeout: float = 3.0) -> str:
    try:
        proc = subprocess.run(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return proc.stdout.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _root_path(default_abs: str) -> str:
    root = os.environ.get("GODNS_IPMAP_ROOT", "").rstrip("/")
    if not root:
        return default_abs
    return root + default_abs


def _env_path(env_key: str, default_abs: str) -> str:
    val = os.environ.get(env_key, "").strip()
    if val:
        return val
    return _root_path(default_abs)


def _read_json(path: str) -> Dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _is_fixture_mode() -> bool:
    if "GODNS_IPMAP_FIXTURE" in os.environ:
        return os.environ["GODNS_IPMAP_FIXTURE"] == "1"
    return bool(
        "GODNS_IPMAP_SS_OUT" in os.environ
        or "GODNS_IPMAP_ADDR_OUT" in os.environ
        or "GODNS_IPMAP_ROOT" in os.environ
    )


def _read_env_kv(path: str) -> Dict[str, str]:
    """Read simple KEY=VAL / KEY="VAL" shell config files strictly read-only."""
    out: Dict[str, str] = {}
    if not path or not os.path.isfile(path):
        return out
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and v[0] in ('"', "'"):
                    q = v[0]
                    end_q = v.find(q, 1)
                    if end_q > 0:
                        v = v[1:end_q]
                    else:
                        v = v.split("#", 1)[0].strip().strip(q)
                else:
                    v = v.split("#", 1)[0].strip().strip('"').strip("'")
                if k:
                    out[k] = v
    except Exception:
        pass
    return out


def _parse_telemt_toml(path: str) -> Dict[str, Any]:
    """Read-only parser for telemt TOML keys used by goTelegram (including 2.5)."""
    out: Dict[str, Any] = {"extra_ports": []}
    if not path or not os.path.isfile(path):
        return out
    section = ""
    extra_ports: List[int] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("[[") and "]]" in line:
                    section = line[2 : line.index("]]")].strip()
                    continue
                if line.startswith("[") and "]" in line:
                    section = line[1 : line.index("]")].strip()
                    continue
                if "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.split("#", 1)[0].strip().strip('"').strip("'")
                if section == "censorship" and key in ("tls_domain", "tls_emulation"):
                    out[key] = val
                elif section == "network" and key == "dns_overrides":
                    out["dns_overrides"] = "yes"
                elif section == "server" and key == "port":
                    out["port"] = val
                elif section in ("server.listeners", "server.api") and key in (
                    "port",
                    "listen_port",
                    "bind",
                    "listen",
                ):
                    port_cand = val.rpartition(":")[2] if ":" in val else val
                    if port_cand.isdigit():
                        p_int = int(port_cand)
                        if 1 <= p_int <= 65535 and p_int not in extra_ports:
                            extra_ports.append(p_int)
    except Exception:
        pass
    out["extra_ports"] = extra_ports
    return out


def _read_xui_ports(db_path: str) -> List[int]:
    """Read webPort and subPort from 3X-UI SQLite DB strictly in read-only mode."""
    ports: List[int] = []
    if not db_path or not os.path.isfile(db_path):
        return ports
    try:
        uri = "file:" + db_path + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=1.5)
        try:
            rows = con.execute(
                "SELECT value FROM settings WHERE key IN ('webPort', 'subPort')"
            ).fetchall()
            for (val,) in rows:
                s = str(val).strip()
                if s.isdigit():
                    p = int(s)
                    if 1 <= p <= 65535 and p not in ports:
                        ports.append(p)
        finally:
            con.close()
    except Exception:
        pass
    return ports


def _discover_virtual_link_ifaces() -> Set[str]:
    """Inspect `ip -j -d link show` linkinfo.info_kind when live (skipped in fixtures)."""
    if "GODNS_IPMAP_LINK_JSON" in os.environ:
        raw = os.environ["GODNS_IPMAP_LINK_JSON"]
    elif _is_fixture_mode():
        return set()
    else:
        raw = _run_cmd(["ip", "-j", "-d", "link", "show"], timeout=2.0)
    if not raw:
        return set()
    virt: Set[str] = set()
    try:
        items = json.loads(raw)
        if isinstance(items, list):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                ifname = str(entry.get("ifname") or "").strip()
                linfo = entry.get("linkinfo")
                if ifname and isinstance(linfo, dict):
                    kind = str(linfo.get("info_kind") or "").strip().lower()
                    if kind in VIRTUAL_LINK_KINDS:
                        virt.add(ifname)
    except Exception:
        pass
    return virt


def _is_virtual_iface(iface: str, virt_link_ifaces: Optional[Set[str]] = None) -> bool:
    if virt_link_ifaces and iface in virt_link_ifaces:
        return True
    low = iface.lower()
    if low == "lo" or "warp" in low:
        return True
    for pfx in VIRTUAL_IFACE_PREFIXES:
        if pfx != "lo" and low.startswith(pfx):
            return True
    return False


def _is_public_ip(ip_obj: Any) -> bool:
    if isinstance(ip_obj, ipaddress.IPv4Address):
        if any(ip_obj in net for net in IPV4_DOC_NETS):
            return True
        return bool(ip_obj.is_global and not ip_obj.is_private)
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj in IPV6_DOC_NET:
            return True
        if ip_obj in IPV6_ULA_NET or ip_obj in IPV6_SITELOCAL_NET:
            return False
        return bool(ip_obj.is_global and not ip_obj.is_private)
    return False


def discover_addresses() -> Tuple[List[Dict[str, Any]], Set[str]]:
    """Return (host_ips, all_seen_ifaces) from `ip -o addr show scope global`."""
    if "GODNS_IPMAP_ADDR_OUT" in os.environ:
        raw = os.environ["GODNS_IPMAP_ADDR_OUT"]
    else:
        raw = _run_cmd(["ip", "-o", "addr", "show", "scope", "global"])

    include_virtual = os.environ.get("GODNS_IPMAP_INCLUDE_VIRTUAL", "") == "1"
    all_ifaces: Set[str] = set()
    parsed: List[Tuple[str, str, int, bool]] = []
    seen_ips: Set[str] = set()
    has_v4 = False
    has_v6 = False
    need_link_check = False

    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        m = ADDR_LINE_RE.match(line)
        if not m:
            continue
        iface, fam_word, addr_raw = m.group(1), m.group(2), m.group(3)
        all_ifaces.add(iface)
        line_tokens = {tok.lower() for tok in line.split()[4:]}
        addr_clean = addr_raw.split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(addr_clean)
        except ValueError:
            continue
        if (
            ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_unspecified
        ):
            continue
        if isinstance(ip_obj, ipaddress.IPv6Address):
            if line_tokens & IPV6_SKIP_FLAGS:
                continue
            if ip_obj in IPV6_ULA_NET or ip_obj in IPV6_SITELOCAL_NET:
                continue
        norm = str(ip_obj)
        if norm in seen_ips:
            continue
        seen_ips.add(norm)
        fam = 6 if fam_word == "inet6" or ip_obj.version == 6 else 4
        if fam == 4:
            has_v4 = True
        else:
            has_v6 = True
        if not include_virtual and not _is_virtual_iface(iface, None):
            need_link_check = True
        parsed.append((iface, norm, fam, _is_public_ip(ip_obj)))

    virt_link_ifaces = (
        _discover_virtual_link_ifaces()
        if (need_link_check or "GODNS_IPMAP_LINK_JSON" in os.environ)
        else set()
    )

    primary_v4 = ""
    if has_v4:
        if "GODNS_IPMAP_ROUTE_OUT" in os.environ:
            route_out = os.environ["GODNS_IPMAP_ROUTE_OUT"]
        elif _is_fixture_mode():
            route_out = ""
        else:
            route_out = _run_cmd(["ip", "-4", "route", "get", "1.1.1.1"])
        m_v4 = re.search(r"\bsrc\s+([0-9.]+)", route_out)
        if m_v4:
            try:
                primary_v4 = str(ipaddress.IPv4Address(m_v4.group(1)))
            except ValueError:
                primary_v4 = ""

    primary_v6 = ""
    if has_v6:
        if "GODNS_IPMAP_ROUTE6_OUT" in os.environ:
            route6_out = os.environ["GODNS_IPMAP_ROUTE6_OUT"]
        elif _is_fixture_mode():
            route6_out = ""
        else:
            route6_out = _run_cmd(["ip", "-6", "route", "get", "2606:4700:4700::1111"])
        m_v6 = re.search(r"\bsrc\s+([0-9a-fA-F:]+)", route6_out)
        if m_v6:
            try:
                primary_v6 = str(ipaddress.IPv6Address(m_v6.group(1)))
            except ValueError:
                primary_v6 = ""

    kept: List[Dict[str, Any]] = []
    virtual_fallback: List[Dict[str, Any]] = []
    for iface, norm, fam, is_pub in parsed:
        entry = {
            "ip": norm,
            "family": fam,
            "iface": iface,
            "is_primary": False,
            "is_public": is_pub,
        }
        if include_virtual or not _is_virtual_iface(iface, virt_link_ifaces):
            kept.append(entry)
        else:
            virtual_fallback.append(entry)

    items = kept if kept else virtual_fallback

    # Rank public IPv4s ahead of private RFC1918/CGNAT IPv4s while preserving NIC order.
    v4_list = [x for x in items if x["family"] == 4]
    v4_list.sort(key=lambda x: 0 if x["is_public"] else 1)
    v6_list = [x for x in items if x["family"] == 6]
    items = v4_list + v6_list

    # Mark primary IP: prefer public default IPv4 route src, else first public IPv4,
    # else route/first IPv4, else IPv6 route/first.
    marked = False
    if primary_v4:
        for item in v4_list:
            if item["ip"] == primary_v4 and item["is_public"]:
                item["is_primary"] = True
                marked = True
                break
    if not marked:
        for item in v4_list:
            if item["is_public"]:
                item["is_primary"] = True
                marked = True
                break
    if not marked and primary_v4:
        for item in v4_list:
            if item["ip"] == primary_v4:
                item["is_primary"] = True
                marked = True
                break
    if not marked and v4_list:
        v4_list[0]["is_primary"] = True
        marked = True
    if not marked and primary_v6:
        for item in v6_list:
            if item["ip"] == primary_v6:
                item["is_primary"] = True
                marked = True
                break
    if not marked and items:
        items[0]["is_primary"] = True

    return items, all_ifaces


def _parse_local_endpoint(spec: str) -> Optional[Tuple[str, str, int, int, bool]]:
    """Parse ss local address:port into (kind, norm_addr, family, port, is_loopback).

    kind is one of: 'wildcard_all', 'wildcard_v4', 'wildcard_v6', 'ip'.
    """
    addr_part, sep, port_str = spec.rpartition(":")
    if not sep or not port_str.isdigit():
        return None
    port = int(port_str)
    if not (1 <= port <= 65535):
        return None

    if addr_part.startswith("["):
        end = addr_part.find("]")
        if end < 0:
            return None
        raw_addr = addr_part[1:end].split("%", 1)[0]
    else:
        raw_addr = addr_part.split("%", 1)[0]

    if raw_addr == "*":
        return ("wildcard_all", "*", 0, port, False)
    if raw_addr == "0.0.0.0":
        return ("wildcard_v4", "0.0.0.0", 4, port, False)
    if raw_addr in ("::", ""):
        return ("wildcard_v6", "::", 6, port, False)

    try:
        ip_obj = ipaddress.ip_address(raw_addr)
    except ValueError:
        return None

    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped

    return ("ip", str(ip_obj), ip_obj.version, port, ip_obj.is_loopback)


def _make_listener_entry(
    proto: str,
    kind: str,
    norm_addr: str,
    family: int,
    port: int,
    is_loopback: bool,
    proc_name: str,
    pid: Optional[int] = None,
    all_pids: Optional[List[int]] = None,
    is_dnat: bool = False,
) -> Dict[str, Any]:
    display_bind = (
        "[::]"
        if kind == "wildcard_v6"
        else (f"[{norm_addr}]" if family == 6 else norm_addr)
    )
    return {
        "proto": proto,
        "kind": kind,
        "addr": norm_addr,
        "display_addr": display_bind,
        "family": family,
        "port": port,
        "is_loopback": is_loopback,
        "process": proc_name,
        "pid": pid,
        "pids": list(all_pids or []),
        "is_dnat": is_dnat,
    }


def _add_or_enrich_dnat(
    listeners: List[Dict[str, Any]],
    proto: str,
    addr_spec: str,
    port: int,
    proc_label: str,
    enrich_docker_proxy: bool = False,
) -> None:
    if not (1 <= port <= 65535):
        return
    addr_clean = (addr_spec or "").strip()
    if addr_clean in ("", "0.0.0.0", "0.0.0.0/0"):
        spec = f"0.0.0.0:{port}"
    elif addr_clean in ("::", ":::", "[::]", "::/0"):
        spec = f"[::]:{port}"
    elif addr_clean == "*":
        spec = f"*:{port}"
    else:
        addr_clean = addr_clean.split("/", 1)[0].strip("[]")
        try:
            ip_o = ipaddress.ip_address(addr_clean)
        except ValueError:
            return
        spec = f"[{ip_o}]:{port}" if ip_o.version == 6 else f"{ip_o}:{port}"

    parsed = _parse_local_endpoint(spec)
    if not parsed:
        return
    kind, norm_addr, family, p_num, is_loopback = parsed
    for existing in listeners:
        if (
            existing["proto"] == proto
            and existing["port"] == p_num
            and existing["kind"] == kind
            and existing["addr"] == norm_addr
        ):
            if enrich_docker_proxy and existing["process"] in ("", "docker-proxy"):
                existing["process"] = proc_label
            return
    listeners.append(
        _make_listener_entry(
            proto=proto,
            kind=kind,
            norm_addr=norm_addr,
            family=family,
            port=p_num,
            is_loopback=is_loopback,
            proc_name=proc_label,
            is_dnat=True,
        )
    )


def _augment_docker_listeners(listeners: List[Dict[str, Any]]) -> None:
    if "GODNS_IPMAP_DOCKER_OUT" in os.environ:
        raw = os.environ["GODNS_IPMAP_DOCKER_OUT"]
    elif not _is_fixture_mode() and (
        os.path.exists("/run/docker.sock") or os.path.exists("/var/run/docker.sock")
    ):
        raw = _run_cmd(
            ["docker", "ps", "--format", "{{.Names}}\t{{.Ports}}"], timeout=3.0
        )
    else:
        return
    if not raw:
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or "\t" not in line:
            continue
        cname, ports_col = line.split("\t", 1)
        cname = cname.strip()
        if not cname or not ports_col:
            continue
        proc_label = f"docker:{cname}"
        for chunk in ports_col.split(","):
            chunk = chunk.strip()
            if "->" not in chunk:
                continue
            host_side, cont_side = chunk.split("->", 1)
            proto = "udp" if "/udp" in cont_side.lower() else "tcp"
            if host_side.startswith(":::"):
                addr_part = "::"
                port_part = host_side[3:]
            else:
                addr_part, sep, port_part = host_side.rpartition(":")
                if not sep:
                    addr_part, port_part = "0.0.0.0", host_side
            if "-" in port_part:
                p_start_s, _, p_end_s = port_part.partition("-")
                if p_start_s.isdigit() and p_end_s.isdigit():
                    p_start, p_end = int(p_start_s), int(p_end_s)
                    if 0 < p_start <= p_end and (p_end - p_start) <= 32:
                        for p_i in range(p_start, p_end + 1):
                            _add_or_enrich_dnat(
                                listeners,
                                proto,
                                addr_part,
                                p_i,
                                proc_label,
                                enrich_docker_proxy=True,
                            )
            elif port_part.isdigit():
                _add_or_enrich_dnat(
                    listeners,
                    proto,
                    addr_part,
                    int(port_part),
                    proc_label,
                    enrich_docker_proxy=True,
                )


def _extract_ip_literal(val: Any) -> str:
    """Return normalized concrete IPv4/IPv6 literal (not wildcard) or empty string."""
    s = str(val or "").strip()
    if not s or s.lower() in ("null", "none", "all", "*"):
        return ""
    if s.startswith("[") and "]" in s:
        s = s[1 : s.index("]")]
    elif s.count(":") == 1 and "." in s:
        s = s.rsplit(":", 1)[0]
    s = s.split("/", 1)[0].split("%", 1)[0].strip()
    try:
        ip_o = ipaddress.ip_address(s)
    except ValueError:
        return ""
    if isinstance(ip_o, ipaddress.IPv6Address) and ip_o.ipv4_mapped is not None:
        ip_o = ip_o.ipv4_mapped
    if ip_o.is_unspecified:
        return ""
    return str(ip_o)


def _kaskad_paths() -> Tuple[str, str, str, str]:
    """Return (etc_dir, state_path, panel_conf_path, v2_cfg_path) honoring test env overrides."""
    etc_dir = os.environ.get("GODNS_KASKAD_DIR", "").strip() or _root_path("/etc/kaskad")
    state_path = (
        os.environ.get("GOKASKAD_STATE_PATH", "").strip()
        or os.path.join(etc_dir, "state.json")
    )
    panel_conf_path = (
        os.environ.get("GODNS_KASKAD_PANEL_CONF", "").strip()
        or os.path.join(etc_dir, "panel", "config.json")
    )
    v2_cfg_path = os.path.join(etc_dir, "config")
    return etc_dir, state_path, panel_conf_path, v2_cfg_path


def _augment_kaskad_and_nat_listeners(listeners: List[Dict[str, Any]]) -> None:
    # 1. goKaskad 3.x /etc/kaskad/state.json forwards
    _etc_dir, state_path, _panel_path, _v2_path = _kaskad_paths()
    state_data = _read_json(state_path)
    gw_obj = state_data.get("gateway") if isinstance(state_data.get("gateway"), dict) else {}
    gw_default_bind = _extract_ip_literal(gw_obj.get("bind")) or _extract_ip_literal(
        gw_obj.get("host")
    )
    fwds = state_data.get("forwards")
    fwd_items: List[Any] = []
    if isinstance(fwds, list):
        fwd_items = fwds
    elif isinstance(fwds, dict):
        for fk, fv in fwds.items():
            if isinstance(fv, dict):
                merged = dict(fv)
                merged.setdefault("_key", str(fk))
                fwd_items.append(merged)
    for item in fwd_items:
        if not isinstance(item, dict):
            continue
        if item.get("enabled") is False:
            continue
        p_val: Any = None
        for pk in ("port", "listen_port", "lport", "src_port", "local_port", "external_port"):
            if item.get(pk) is not None:
                p_val = item.get(pk)
                break
        if p_val is None and "_key" in item:
            m_k = re.search(r"(\d+)", str(item["_key"]))
            if m_k:
                p_val = m_k.group(1)
        p_str = str(p_val or "").strip()
        if not p_str.isdigit():
            continue
        p_num = int(p_str)
        addr_val = ""
        for ak in ("listen_ip", "bind_ip", "ip", "listen_addr", "src_ip"):
            if item.get(ak):
                addr_val = str(item.get(ak)).strip()
                break
        if not addr_val and gw_default_bind:
            addr_val = gw_default_bind
        proto_raw = str(item.get("proto") or item.get("protocol") or "tcp").strip().lower()
        protos = ("tcp", "udp") if proto_raw in ("both", "all", "tcp+udp", "tcp/udp") else (
            ("udp",) if proto_raw == "udp" else ("tcp",)
        )
        for pr in protos:
            _add_or_enrich_dnat(listeners, pr, addr_val or "0.0.0.0", p_num, "kaskad-dnat")

    # 2. nftables table ip/ip6/inet kaskad
    if "GODNS_IPMAP_NFT_OUT" in os.environ:
        nft_raw = os.environ["GODNS_IPMAP_NFT_OUT"]
    elif (
        not _is_fixture_mode()
        and hasattr(os, "geteuid")
        and os.geteuid() == 0
        and shutil.which("nft")
    ):
        tables_out = _run_cmd(["nft", "list", "tables"], timeout=2.0)
        nft_parts = []
        for fam in ("ip", "ip6", "inet"):
            if re.search(rf"(?m)^table\s+{fam}\s+kaskad\s*$", tables_out):
                chunk = _run_cmd(["nft", "list", "table", fam, "kaskad"], timeout=2.0)
                if chunk:
                    nft_parts.append(chunk)
        nft_raw = "\n".join(nft_parts).strip()
    else:
        nft_raw = ""
    if nft_raw:
        cur_fam = "ip"
        for raw_line in nft_raw.splitlines():
            s = raw_line.strip()
            m_tbl = re.match(r"^table\s+(ip6|ip|inet)\s+", s)
            if m_tbl:
                cur_fam = m_tbl.group(1)
                continue
            if "dnat" not in s and "redirect" not in s:
                continue
            m_dp = re.search(r"\b(tcp|udp|th)\s+dport\s+(?:\{([^}]+)\}|(\d+))", s)
            if not m_dp:
                continue
            pr_tok = m_dp.group(1)
            ports_blob = m_dp.group(2) if m_dp.group(2) else m_dp.group(3)
            m_da = re.search(r"\bip6?\s+daddr\s+([^\s{]+)", s)
            if m_da:
                daddr = m_da.group(1)
            elif cur_fam == "ip6":
                daddr = "::"
            elif cur_fam == "inet":
                daddr = "*"
            else:
                daddr = "0.0.0.0"
            protos = ("tcp", "udp") if pr_tok == "th" else (pr_tok,)
            for tok in re.findall(r"\d+", ports_blob or ""):
                p_int = int(tok)
                for pr in protos:
                    _add_or_enrich_dnat(listeners, pr, daddr, p_int, "kaskad-dnat")

    # 3. iptables & ip6tables PREROUTING / DOCKER DNAT
    def _parse_ipt_rules(rules_text: str, default_daddr: str) -> None:
        if not rules_text:
            return
        for raw_line in rules_text.splitlines():
            s = raw_line.strip()
            if not s.startswith("-A "):
                continue
            if "-j DNAT" not in s and "-j REDIRECT" not in s:
                continue
            # Ignore internal bridge-only rules (non-negated `-i docker0` / `-i lo` / `-i br-*`).
            m_in = re.search(r"(?:^|\s)(!\s+)?-i\s+(\S+)", s)
            if m_in and not m_in.group(1):
                in_if = m_in.group(2).lower()
                if in_if == "lo" or in_if.startswith(("docker", "br-", "cni", "virbr")):
                    continue
            m_proto = re.search(r"\s-p\s+(tcp|udp)\b", s)
            proto = m_proto.group(1) if m_proto else "tcp"
            m_dport = re.search(r"--dport\s+(\d+)(?::(\d+))?", s)
            if not m_dport:
                continue
            m_dst = re.search(r"(?:^|\s)(!\s+)?-d\s+(\S+)", s)
            daddr = default_daddr
            if m_dst and not m_dst.group(1):
                daddr = m_dst.group(2)
            chain = s.split()[1].upper()
            if "kaskad" in s.lower():
                lbl = "kaskad-dnat"
            elif chain == "DOCKER":
                lbl = "docker-dnat"
            else:
                lbl = "iptables-dnat"
            p_start = int(m_dport.group(1))
            p_end = int(m_dport.group(2)) if m_dport.group(2) else p_start
            if 0 < p_start <= p_end and (p_end - p_start) <= 32:
                for p_i in range(p_start, p_end + 1):
                    _add_or_enrich_dnat(listeners, proto, daddr, p_i, lbl)

    if "GODNS_IPMAP_IPT_OUT" in os.environ:
        ipt_raw = os.environ["GODNS_IPMAP_IPT_OUT"]
    elif (
        not _is_fixture_mode()
        and hasattr(os, "geteuid")
        and os.geteuid() == 0
        and shutil.which("iptables")
    ):
        ipt_all = _run_cmd(
            ["iptables", "-w", "2", "-t", "nat", "-S"], timeout=2.5
        )
        ipt_raw = "\n".join(
            ln for ln in ipt_all.splitlines()
            if ln.startswith(("-A PREROUTING ", "-A DOCKER "))
        )
    else:
        ipt_raw = ""
    _parse_ipt_rules(ipt_raw, "0.0.0.0")

    if "GODNS_IPMAP_IP6T_OUT" in os.environ:
        ip6t_raw = os.environ["GODNS_IPMAP_IP6T_OUT"]
    elif (
        not _is_fixture_mode()
        and hasattr(os, "geteuid")
        and os.geteuid() == 0
        and shutil.which("ip6tables")
    ):
        ip6t_raw = _run_cmd(
            ["ip6tables", "-w", "2", "-t", "nat", "-S", "PREROUTING"], timeout=2.5
        )
    else:
        ip6t_raw = ""
    _parse_ipt_rules(ip6t_raw, "::")


def parse_listeners() -> List[Dict[str, Any]]:
    """Parse active TCP/UDP sockets from `ss -Hlnptu` + Docker & kernel DNAT."""
    if "GODNS_IPMAP_SS_OUT" in os.environ:
        raw = os.environ["GODNS_IPMAP_SS_OUT"]
    else:
        raw = _run_cmd(["ss", "-Hlnptu"])
        if not raw:
            raw = _run_cmd(["ss", "-Hlntu"])

    listeners: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        parts = s.split()
        if len(parts) < 4:
            continue
        head = parts[0].lower()
        if head in ("tcp", "udp", "tcp6", "udp6"):
            if len(parts) < 5:
                continue
            proto = "udp" if head.startswith("udp") else "tcp"
            local_spec = parts[4]
        elif head in ("listen", "unconn", "estab"):
            proto = "udp" if head == "unconn" else "tcp"
            local_spec = parts[3]
        else:
            continue

        parsed = _parse_local_endpoint(local_spec)
        if not parsed:
            continue
        kind, norm_addr, family, port, is_loopback = parsed

        procs = USERS_PROC_RE.findall(s)
        proc_name = procs[0][0] if procs else ""
        pid: Optional[int] = int(procs[0][1]) if procs else None
        all_pids = [int(p[1]) for p in procs]

        listeners.append(
            _make_listener_entry(
                proto=proto,
                kind=kind,
                norm_addr=norm_addr,
                family=family,
                port=port,
                is_loopback=is_loopback,
                proc_name=proc_name,
                pid=pid,
                all_pids=all_pids,
                is_dnat=False,
            )
        )

    _augment_docker_listeners(listeners)
    _augment_kaskad_and_nat_listeners(listeners)
    return listeners


def _build_v6only_ports(listeners: List[Dict[str, Any]]) -> Set[Tuple[str, int]]:
    """Precompute all (proto, port) pairs that have a non-loopback AF_INET socket."""
    out: Set[Tuple[str, int]] = set()
    for l in listeners:
        if l.get("is_dnat"):
            continue
        if l["kind"] == "wildcard_v4" or (
            l["kind"] == "ip" and l["family"] == 4 and not l["is_loopback"]
        ):
            out.add((l["proto"], l["port"]))
    return out


def _v6_wildcard_is_v6only(
    listeners: List[Dict[str, Any]], proto: str, port: int
) -> bool:
    """Return True if a non-loopback AF_INET socket coexists with [::]:port.

    On Linux, a dual-stack AF_INET6 [::]:port socket (IPV6_V6ONLY=0) cannot
    coexist with ANY AF_INET socket (0.0.0.0 or IP1) on the same (proto, port).
    Coexistence proves [::]:port has IPV6_V6ONLY=1 and does not block IPv4 IPs.
    Synthetic kernel DNAT rules are excluded because DNAT is not a socket.
    """
    for l in listeners:
        if l.get("is_dnat"):
            continue
        if l["port"] != port or l["proto"] != proto:
            continue
        if l["kind"] == "wildcard_v4" or (
            l["kind"] == "ip" and l["family"] == 4 and not l["is_loopback"]
        ):
            return True
    return False


def _conflict_scope(
    listener: Dict[str, Any],
    bind_ip: str,
    v6_wildcard_v6only: bool = False,
) -> Optional[str]:
    """Return 'ip' or 'wildcard' if listener conflicts with bind_ip, else None."""
    target = (bind_ip or "").strip()
    if target.startswith("[") and target.endswith("]"):
        target = target[1:-1]
    target = target.split("%", 1)[0]

    if target.lower() in ("none", "off"):
        return None

    kind = listener["kind"]
    if target in ("", "all", "ALL", "*"):
        if kind.startswith("wildcard"):
            return "wildcard"
        return "ip"

    if target == "0.0.0.0":
        if kind in ("wildcard_v4", "wildcard_all"):
            return "wildcard"
        if kind == "wildcard_v6" and not v6_wildcard_v6only and not listener.get("is_dnat"):
            return "wildcard"
        if kind == "ip" and listener["family"] == 4:
            return "ip"
        return None

    if target == "::":
        # dnsdist binds [::] with IPV6_V6ONLY=1, so only IPv6 and '*' listeners conflict.
        if kind in ("wildcard_v6", "wildcard_all"):
            return "wildcard"
        if kind == "ip" and listener["family"] == 6:
            return "ip"
        return None

    try:
        t_obj = ipaddress.ip_address(target)
    except ValueError:
        if kind.startswith("wildcard"):
            return "wildcard"
        return "ip"

    if isinstance(t_obj, ipaddress.IPv6Address) and t_obj.ipv4_mapped is not None:
        t_obj = t_obj.ipv4_mapped
    t_norm = str(t_obj)

    if t_obj.version == 4:
        if kind == "ip" and listener["addr"] == t_norm:
            return "ip"
        if kind in ("wildcard_v4", "wildcard_all"):
            return "wildcard"
        if kind == "wildcard_v6" and not v6_wildcard_v6only and not listener.get("is_dnat"):
            return "wildcard"
        return None

    # Concrete IPv6 target
    if kind == "ip" and listener["addr"] == t_norm:
        return "ip"
    if kind in ("wildcard_v6", "wildcard_all"):
        return "wildcard"
    return None


def _active_units() -> Set[str]:
    if "GODNS_IPMAP_UNITS_OUT" in os.environ:
        raw = os.environ["GODNS_IPMAP_UNITS_OUT"]
    elif _is_fixture_mode():
        raw = ""
    else:
        raw = _run_cmd(
            [
                "systemctl",
                "list-units",
                "--type=service",
                "--state=active",
                "--no-legend",
                "--no-pager",
            ]
        )
    units: Set[str] = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 3 and parts[1] in ("loaded", "not-found", "masked"):
            candidates = [parts[0]]
        else:
            candidates = [tok for tok in re.split(r"[\s,]+", line) if tok]
        for cand in candidates:
            if cand.endswith(".service"):
                cand = cand[: -len(".service")]
            if cand:
                units.add(cand)
    return units


def _any_glob_exists(pattern: str) -> List[str]:
    return sorted(p for p in glob.glob(pattern) if os.path.exists(p))


_SUMMARY_PORT_PRIORITY = {443: 0, 80: 1, 853: 2, 53: 3}


def _is_loopback_addr(ent: Dict[str, Any]) -> bool:
    if ent.get("is_loopback") is True:
        return True
    d = str(ent.get("display_addr") or ent.get("ip") or "").strip("[]").split("%", 1)[0]
    if not d or d in ("*", "0.0.0.0", "::"):
        return False
    try:
        return ipaddress.ip_address(d).is_loopback
    except ValueError:
        return False


def _format_ports_summary(port_entries: List[Dict[str, Any]]) -> str:
    if not port_entries:
        return ""
    ext = [e for e in port_entries if not _is_loopback_addr(e)]
    src = ext if ext else port_entries

    by_ip: Dict[str, Set[Tuple[int, str]]] = {}
    ip_order: List[str] = []
    wild_ports: Set[Tuple[int, str]] = set()

    for ent in src:
        d_addr = str(ent.get("display_addr") or ent.get("ip") or "").strip()
        port = int(ent["port"])
        proto = str(ent.get("proto") or "tcp").lower()
        pair = (port, proto)
        if d_addr in ("", "*", "0.0.0.0", "::", "[::]"):
            wild_ports.add(pair)
        else:
            if d_addr not in by_ip:
                by_ip[d_addr] = set()
                ip_order.append(d_addr)
            by_ip[d_addr].add(pair)

    def _fmt_pairs(pairs: Set[Tuple[int, str]]) -> str:
        ordered = sorted(
            pairs,
            key=lambda pp: (
                _SUMMARY_PORT_PRIORITY.get(pp[0], 100),
                pp[0],
                0 if pp[1] == "tcp" else 1,
            ),
        )
        return ", ".join(
            f":{p}/udp" if pr == "udp" else f":{p}" for p, pr in ordered
        )

    chunks: List[str] = []
    for addr in ip_order:
        chunks.append(f"{addr} {_fmt_pairs(by_ip[addr])}")
    if wild_ports:
        chunks.append(_fmt_pairs(wild_ports))
    return " · ".join(chunks)


def _sni_proxy_pids(
    listeners: List[Dict[str, Any]],
    units: Optional[Set[str]] = None,
) -> Set[int]:
    """Identify PIDs belonging to goDNS pro's SNI Proxy (`godns-sni.service` / `sni_proxy.py`)."""
    pids: Set[int] = set()
    env_pids = os.environ.get("GODNS_IPMAP_SNI_PIDS", "").strip()
    if env_pids:
        for tok in re.split(r"[\s,]+", env_pids):
            if tok.isdigit() and int(tok) > 0:
                pids.add(int(tok))

    fixture_cmds: Dict[str, str] = {}
    env_cmds = os.environ.get("GODNS_IPMAP_PROC_CMDLINE", "").strip()
    if env_cmds:
        try:
            loaded = json.loads(env_cmds)
            if isinstance(loaded, dict):
                fixture_cmds = {str(k): str(v) for k, v in loaded.items()}
        except Exception:
            fixture_cmds = {}

    if not _is_fixture_mode() and not env_pids and (units is None or "godns-sni" in units):
        main_pid = _run_cmd(["systemctl", "show", "-p", "MainPID", "--value", "godns-sni.service"], timeout=1.5).strip()
        if main_pid.isdigit() and int(main_pid) > 0:
            pids.add(int(main_pid))

    for lst in listeners:
        p_low = lst["process"].lower()
        if p_low == "godns-sni":
            for pid in lst["pids"]:
                pids.add(pid)
            continue
        if not (p_low.startswith("python") or p_low == "sni_proxy.py"):
            continue
        for pid in lst["pids"]:
            if pid in pids:
                continue
            cmd = fixture_cmds.get(str(pid), "")
            if not cmd and not _is_fixture_mode():
                try:
                    raw = open(f"/proc/{pid}/cmdline", "rb").read(4096)
                    cmd = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
                except OSError:
                    cmd = ""
            if re.search(r"(?:^|[\s/])sni_proxy\.py(?:\s|$)", cmd):
                pids.add(pid)
    return pids


def detect_components(
    listeners: List[Dict[str, Any]],
    all_ifaces: Set[str],
    ignore_pids: Set[int],
) -> Tuple[List[Dict[str, Any]], Dict[int, Tuple[str, str]], Dict[str, Any]]:
    """Detect installed VPS neighbours & generic services (strictly read-only).

    Returns (components_list, listener_index_to_(component_id, component_name), warp_summary).
    """
    units = _active_units()
    sni_pids = _sni_proxy_pids(listeners, units=units)
    procs_active = {l["process"].lower() for l in listeners if l["process"]}
    attrib: Dict[int, Tuple[str, str]] = {}
    components: List[Dict[str, Any]] = []

    godns_cfg_path = _env_path("GODNS_CONFIG", "/opt/godns/config.json")
    godns_cfg = _read_json(godns_cfg_path)
    godns_webui_ports: Set[int] = set()
    for k in ("webui_port", "webui_local_port"):
        v = str(godns_cfg.get(k, "")).strip()
        if v.isdigit():
            godns_webui_ports.add(int(v))

    def _is_sni_listener(lst: Dict[str, Any]) -> bool:
        if lst["process"].lower() == "godns-sni":
            return True
        if lst["pids"] and (set(lst["pids"]) & sni_pids):
            return True
        return False

    def _is_self_listener(lst: Dict[str, Any]) -> bool:
        p_low = lst["process"].lower()
        if _is_sni_listener(lst):
            return True
        if lst["pids"] and (set(lst["pids"]) & ignore_pids):
            return True
        if p_low in ("dnsdist", "godns-web"):
            return True
        if p_low.startswith("python") and lst["port"] in godns_webui_ports:
            return True
        return False

    def _is_xray_or_xui(p_low: str) -> bool:
        return p_low == "xray" or p_low.startswith("xray-") or p_low == "x-ui"

    # 1. goVLESS
    gv_cfg_path = _env_path("GOVLESS_CONFIG_PATH", "/opt/govless/config.json")
    gv_dir = _env_path("GOVLESS_DIR", "/opt/govless")
    gv_inst_dir = _root_path("/opt/govless-installer")
    xui_db = _env_path("XUI_DB_PATH", "/etc/x-ui/x-ui.db")
    gv_cfg = _read_json(gv_cfg_path)
    xui_ports = _read_xui_ports(xui_db)
    gv_installed = (
        os.path.isfile(gv_cfg_path)
        or os.path.isdir(gv_dir)
        or os.path.isdir(gv_inst_dir)
        or os.path.isfile(xui_db)
        or ("x-ui" in units)
        or any(_is_xray_or_xui(p) for p in procs_active)
    )
    if gv_installed:
        gv_domain = str(gv_cfg.get("domain") or "").strip()
        if gv_domain == "null":
            gv_domain = ""
        gv_mode = str(gv_cfg.get("mode") or ("pro" if gv_domain else "")).strip().lower()
        gv_name = "goVLESS Lite" if gv_mode == "lite" and not gv_domain else "goVLESS pro"
        gv_ports: List[Dict[str, Any]] = []
        for idx, l in enumerate(listeners):
            if _is_self_listener(l):
                continue
            p_low = l["process"].lower()
            if _is_xray_or_xui(p_low) or (l["port"] in xui_ports and l["proto"] == "tcp"):
                attrib[idx] = ("govless", gv_name)
                gv_ports.append(l)
        gv_active = ("x-ui" in units) or any(
            _is_xray_or_xui(l["process"].lower()) for l in gv_ports
        )
        components.append(
            {
                "id": "govless",
                "name": gv_name,
                "kind": "neighbour",
                "installed": True,
                "active": gv_active,
                "mode": gv_mode or "pro",
                "domain": gv_domain,
                "reserved_ports": sorted({443, 80, *xui_ports}),
                "ports": [
                    {
                        "ip": l["display_addr"],
                        "port": l["port"],
                        "proto": l["proto"],
                        "process": l["process"],
                    }
                    for l in gv_ports
                ],
                "summary": _format_ports_summary(gv_ports),
            }
        )

    # 2. goTelegram (including 2.5 [[server.listeners]], [server.api], web-front, shared443, Docker mtproto)
    gt_cfg_path = _env_path("GOTELEGRAM_CONFIG_PATH", "/opt/gotelegram/config.json")
    gt_dir = _env_path("GOTELEGRAM_DIR", "/opt/gotelegram")
    telemt_path = _env_path("TELEMT_CONFIG_PATH", "/etc/telemt/config.toml")
    gt_web_front = _root_path("/etc/nginx/stream-conf.d/gotelegram-web-front.conf")
    gt_shared443 = _root_path("/etc/nginx/stream-conf.d/gotelegram-shared443.conf")
    gt_has_stream_conf = os.path.isfile(gt_web_front) or os.path.isfile(gt_shared443)
    gt_dirs = _any_glob_exists(_root_path("/opt/gotelegram*"))
    gt_cfg = _read_json(gt_cfg_path)
    telemt_cfg = _parse_telemt_toml(telemt_path)
    gt_unit_active = ("telemt" in units) or any(u.startswith("gotelegram") for u in units)
    gt_docker_active = any(
        p.startswith("docker:mtproto") or p.startswith("docker:telemt") or p.startswith("docker:gotelegram")
        for p in procs_active
    )
    gt_installed = (
        os.path.isfile(gt_cfg_path)
        or os.path.isdir(gt_dir)
        or bool(gt_dirs)
        or os.path.isfile(telemt_path)
        or gt_has_stream_conf
        or gt_unit_active
        or gt_docker_active
        or any(p.startswith("telemt") for p in procs_active)
    )
    if gt_installed:
        # Never treat mask_host (foreign Reality/fake-TLS target) as our domain.
        gt_domain = str(gt_cfg.get("domain") or "").strip()
        if gt_domain == "null":
            gt_domain = ""
        gt_mode = str(gt_cfg.get("mode") or "").strip().lower()
        if not gt_mode:
            if (
                telemt_cfg.get("tls_emulation") == "false"
                or telemt_cfg.get("dns_overrides")
                or gt_has_stream_conf
            ):
                gt_mode = "pro"
        if not gt_domain and gt_mode == "pro":
            gt_domain = str(telemt_cfg.get("tls_domain") or "").strip()
        gt_name = "goTelegram Lite" if gt_mode == "lite" and not gt_domain else "goTelegram pro"
        telemt_port = (
            int(telemt_cfg["port"])
            if str(telemt_cfg.get("port", "")).isdigit()
            else 0
        )
        gt_extra_ports = set(telemt_cfg.get("extra_ports") or [])
        gt_known_ports = {1984, 7443, 8443, 8444, 8445, 9091, 18080, *gt_extra_ports}
        if telemt_port > 0:
            gt_known_ports.add(telemt_port)
        gt_ports: List[Dict[str, Any]] = []
        for idx, l in enumerate(listeners):
            if _is_self_listener(l):
                continue
            p_low = l["process"].lower()
            is_gt_proc = (
                p_low.startswith("telemt")
                or p_low.startswith("gotelegram")
                or p_low.startswith("docker:mtproto")
                or p_low.startswith("docker:telemt")
                or p_low.startswith("docker:gotelegram")
            )
            is_gt_port = l["port"] in gt_known_ports and idx not in attrib
            is_gt_sni_nginx = (
                p_low == "nginx"
                and l["port"] in (443, 8444, 8445)
                and (gt_mode == "pro" or gt_has_stream_conf)
                and idx not in attrib
            )
            if is_gt_proc or is_gt_port or is_gt_sni_nginx:
                attrib[idx] = ("gotelegram", gt_name)
                gt_ports.append(l)
        gt_active = gt_unit_active or gt_docker_active or bool(gt_ports)
        components.append(
            {
                "id": "gotelegram",
                "name": gt_name,
                "kind": "neighbour",
                "installed": True,
                "active": gt_active,
                "mode": gt_mode or ("pro" if gt_domain else "lite"),
                "domain": gt_domain,
                "reserved_ports": sorted(
                    p for p in {443, 80, *gt_known_ports} if p > 0
                ),
                "ports": [
                    {
                        "ip": l["display_addr"],
                        "port": l["port"],
                        "proto": l["proto"],
                        "process": l["process"],
                    }
                    for l in gt_ports
                ],
                "summary": _format_ports_summary(gt_ports),
            }
        )

    # 3. goAmnezia pro (nested profiles.*.port, panel/mcp/pages, site.domain, Docker amnezia-awg*)
    ga_cfg_path = _env_path("GOAMNEZIA_CONFIG_PATH", "/opt/goamnezia/config.json")
    ga_dir = _env_path("GOAMNEZIA_DIR", "/opt/goamnezia")
    ga_admin_dir = _root_path("/opt/goamnezia-admin")
    ga_site_crt = _root_path("/opt/goamnezia/tls/site.crt")
    ga_cfg = _read_json(ga_cfg_path)
    awg_ifaces = {i for i in all_ifaces if i.lower().startswith("awg")}
    ga_unit_active = any(
        u.startswith("goamnezia") or u.startswith("awg-quick@") or u.startswith("amnezia")
        for u in units
    )
    ga_docker_active = any(
        p.startswith("docker:amnezia") or p.startswith("docker:goamnezia")
        for p in procs_active
    )
    ga_installed = (
        os.path.isfile(ga_cfg_path)
        or os.path.isdir(ga_dir)
        or os.path.isdir(ga_admin_dir)
        or os.path.isfile(ga_site_crt)
        or bool(awg_ifaces)
        or ga_unit_active
        or ga_docker_active
        or any(p.startswith("amneziawg") or p.startswith("goamnezia") for p in procs_active)
    )
    if ga_installed:
        ga_site = ga_cfg.get("site") if isinstance(ga_cfg.get("site"), dict) else {}
        ga_domain = str(
            ga_cfg.get("domain") or ga_site.get("domain") or ""
        ).strip()
        if ga_domain == "null":
            ga_domain = ""
        ga_ports: List[Dict[str, Any]] = []
        ga_cfg_ports: Set[int] = {1985}
        for key in ("port", "awg_port", "admin_port", "web_port", "listen_port"):
            v = str(ga_cfg.get(key, "")).strip()
            if v.isdigit():
                ga_cfg_ports.add(int(v))
        profiles = ga_cfg.get("profiles")
        if isinstance(profiles, dict):
            for prof in profiles.values():
                if isinstance(prof, dict):
                    pv = str(prof.get("port", "")).strip()
                    if pv.isdigit():
                        ga_cfg_ports.add(int(pv))
        for sec_name, p_keys in (
            ("panel", ("port",)),
            ("mcp", ("http_port", "public_port", "port")),
            ("pages", ("port",)),
        ):
            sec_obj = ga_cfg.get(sec_name)
            if isinstance(sec_obj, dict):
                if sec_name == "mcp" and sec_obj.get("http_enabled") is False:
                    p_keys = ("public_port",)
                for pk in p_keys:
                    pv = str(sec_obj.get(pk, "")).strip()
                    if pv.isdigit() and int(pv) > 0:
                        ga_cfg_ports.add(int(pv))
        for idx, l in enumerate(listeners):
            if _is_self_listener(l):
                continue
            p_low = l["process"].lower()
            if (
                p_low.startswith("amneziawg")
                or p_low.startswith("awg")
                or p_low.startswith("goamnezia")
                or p_low.startswith("docker:amnezia")
                or p_low.startswith("docker:goamnezia")
                or (l["port"] in ga_cfg_ports and idx not in attrib)
            ):
                attrib[idx] = ("goamnezia", "goAmnezia pro")
                ga_ports.append(l)
        ga_active = ga_unit_active or ga_docker_active or bool(awg_ifaces) or bool(ga_ports)
        ga_summary = _format_ports_summary(ga_ports)
        if not ga_summary and awg_ifaces:
            ga_summary = ", ".join(sorted(awg_ifaces))
        components.append(
            {
                "id": "goamnezia",
                "name": "goAmnezia pro",
                "kind": "neighbour",
                "installed": True,
                "active": ga_active,
                "mode": "pro" if ga_domain else "",
                "domain": ga_domain,
                "reserved_ports": sorted(ga_cfg_ports | ({443, 80} if ga_domain else set())),
                "ports": [
                    {
                        "ip": l["display_addr"],
                        "port": l["port"],
                        "proto": l["proto"],
                        "process": l["process"],
                    }
                    for l in ga_ports
                ],
                "summary": ga_summary,
            }
        )

    # 4. goWARP (/usr/local/bin/gowarp, /etc/warp-manager/config, warp-bot.service, gtwarp/CloudflareWARP)
    gw_dirs = _any_glob_exists(_root_path("/opt/gowarp*"))
    gw_bin = _root_path("/usr/local/bin/gowarp")
    gw_cli_exists = os.path.isfile(gw_bin)
    gw_mgr_cfg_path = _env_path("GOWARP_CONFIG_PATH", "/etc/warp-manager/config")
    gw_mgr_cfg = _read_env_kv(gw_mgr_cfg_path)
    gw_socks_port = 40000
    sp_raw = str(gw_mgr_cfg.get("SOCKS_PORT") or "").strip()
    if sp_raw.isdigit() and 1 <= int(sp_raw) <= 65535:
        gw_socks_port = int(sp_raw)
    gw_mode = str(gw_mgr_cfg.get("MODE") or "").strip().lower()
    gw_key_mode = str(gw_mgr_cfg.get("WARP_KEY_MODE_3XUI") or "").strip()
    gw_active_key_name = str(gw_mgr_cfg.get("ACTIVE_KEY_NAME_3XUI") or "").strip()
    gw_unit_active = any(
        u in ("warp-svc", "warp-bot", "wireproxy") or u.startswith("gowarp")
        for u in units
    )
    warp_ifaces = {i for i in all_ifaces if "warp" in i.lower()}
    gw_socks_listening = any(
        l["proto"] == "tcp"
        and l["port"] == gw_socks_port
        and (
            l["is_loopback"]
            or l["addr"] in ("127.0.0.1", "::1", "0.0.0.0", "::", "*")
        )
        for l in listeners
    )
    gw_installed = (
        bool(gw_dirs)
        or gw_cli_exists
        or os.path.isfile(gw_mgr_cfg_path)
        or gw_unit_active
        or bool(warp_ifaces)
        or any(
            p in ("warp-svc", "warp-bot")
            or p.startswith("wireproxy")
            or p.startswith("gowarp")
            for p in procs_active
        )
    )
    if gw_installed and not gw_socks_listening and not _is_fixture_mode():
        try:
            with socket.create_connection(("127.0.0.1", gw_socks_port), timeout=0.15):
                gw_socks_listening = True
        except OSError:
            pass
    gw_active = False
    if gw_installed:
        gw_domain = str(gw_mgr_cfg.get("DOMAIN") or "").strip()
        for d in gw_dirs:
            cfg = _read_json(os.path.join(d, "config.json"))
            if cfg.get("domain"):
                gw_domain = str(cfg["domain"]).strip()
                break
        gw_ports: List[Dict[str, Any]] = []
        for idx, l in enumerate(listeners):
            if _is_self_listener(l):
                continue
            p_low = l["process"].lower()
            if (
                p_low in ("warp-svc", "warp-bot")
                or p_low.startswith("wireproxy")
                or p_low.startswith("gowarp")
                or (l["proto"] == "tcp" and l["port"] == gw_socks_port and idx not in attrib)
            ):
                attrib[idx] = ("gowarp", "goWARP")
                gw_ports.append(l)
        gw_active = gw_unit_active or bool(warp_ifaces) or gw_socks_listening or bool(gw_ports)
        components.append(
            {
                "id": "gowarp",
                "name": "goWARP",
                "kind": "neighbour",
                "installed": True,
                "active": gw_active,
                "mode": gw_mode,
                "key_mode": gw_key_mode,
                "active_key_name": gw_active_key_name,
                "gowarp_cli": gw_cli_exists,
                "socks_port": gw_socks_port,
                "socks_listening": gw_socks_listening,
                "domain": gw_domain,
                "reserved_ports": sorted({gw_socks_port, *(l["port"] for l in gw_ports)}),
                "ports": [
                    {
                        "ip": l["display_addr"],
                        "port": l["port"],
                        "proto": l["proto"],
                        "process": l["process"],
                    }
                    for l in gw_ports
                ],
                "summary": _format_ports_summary(gw_ports),
            }
        )
    warp_summary: Dict[str, Any] = {
        "installed": bool(gw_installed),
        "gowarp_cli": bool(gw_cli_exists),
        "active": bool(gw_active),
        "socks_listening": bool(gw_socks_listening),
        "socks_port": gw_socks_port,
        "mode": gw_mode,
        "key_mode": gw_key_mode,
        "active_key_name": gw_active_key_name,
    }

    # 5. goKaskad 2.x & 3.x (K-3 /etc/kaskad/{state.json,panel/config.json}, /etc/kaskad/config)
    gk_dirs = _any_glob_exists(_root_path("/opt/gokaskad*")) + _any_glob_exists(
        _root_path("/opt/kaskad*")
    )
    gk_bin = _root_path("/usr/local/bin/gokaskad")
    gk_etc_dir, gk_state_path, gk_panel_conf_path, gk_v2_cfg_path = _kaskad_paths()
    gk_env_cfg_path = _env_path("GOKASKAD_CONFIG_PATH", "/opt/kaskad/config.env")
    gk_nginx_files = _any_glob_exists(_root_path("/etc/nginx/sites-enabled/kaskad*"))
    gk_state = _read_json(gk_state_path)
    gk_panel_cfg = _read_json(gk_panel_conf_path)
    gk_v2_cfg = _read_env_kv(gk_v2_cfg_path) or _read_env_kv(gk_env_cfg_path)
    gk_unit_active = any(
        u.startswith("gokaskad") or u.startswith("kaskad") or u.startswith("ocserv")
        for u in units
    )
    gk_ifaces = {
        i for i in all_ifaces if i.lower().startswith(("kawg", "kgw"))
    }
    gk_installed = (
        bool(gk_dirs)
        or os.path.isfile(gk_bin)
        or os.path.isdir(gk_etc_dir)
        or os.path.isfile(gk_state_path)
        or os.path.isfile(gk_panel_conf_path)
        or os.path.isfile(gk_v2_cfg_path)
        or os.path.isfile(gk_env_cfg_path)
        or bool(gk_nginx_files)
        or bool(gk_ifaces)
        or gk_unit_active
        or any(
            p.startswith("gokaskad") or p.startswith("kaskad") or p == "kaskad-dnat"
            for p in procs_active
        )
    )
    if gk_installed:
        gk_site = gk_state.get("site") if isinstance(gk_state.get("site"), dict) else {}
        gk_domain = str(
            gk_site.get("domain")
            or gk_state.get("domain")
            or gk_v2_cfg.get("DOMAIN")
            or ""
        ).strip()
        if not gk_domain:
            for d in gk_dirs:
                cfg = _read_json(os.path.join(d, "config.json"))
                if cfg.get("domain"):
                    gk_domain = str(cfg["domain"]).strip()
                    break
        if gk_domain == "null":
            gk_domain = ""
        gk_secondary_domain = str(gk_site.get("secondary_domain") or "").strip()
        if gk_secondary_domain == "null":
            gk_secondary_domain = ""
        gk_cfg_ports: Set[int] = set()
        gk_bound_ips: Set[str] = set()
        gw_obj = gk_state.get("gateway") if isinstance(gk_state.get("gateway"), dict) else {}
        for gk_ip_key in ("bind", "host"):
            ip_lit = _extract_ip_literal(gw_obj.get(gk_ip_key))
            if ip_lit:
                gk_bound_ips.add(ip_lit)
        inbounds = gw_obj.get("inbounds")
        ib_iter = (
            list(inbounds.values())
            if isinstance(inbounds, dict)
            else (inbounds if isinstance(inbounds, list) else [])
        )
        for ib in ib_iter:
            if isinstance(ib, dict) and ib.get("enabled") is not False:
                pv = str(ib.get("port", "")).strip()
                if pv.isdigit() and 1 <= int(pv) <= 65535:
                    gk_cfg_ports.add(int(pv))
                for ak in ("bind", "bind_ip", "listen_ip", "ip"):
                    ip_lit = _extract_ip_literal(ib.get(ak))
                    if ip_lit:
                        gk_bound_ips.add(ip_lit)

        gk_panel_port: Optional[int] = None
        gk_panel_bind_raw = ""
        gk_pub = (
            gk_panel_cfg.get("public")
            if isinstance(gk_panel_cfg.get("public"), dict)
            else {}
        )
        if gk_pub.get("on") is not False:
            pp_raw = gk_pub.get("port")
            if pp_raw is None:
                pp_raw = gk_panel_cfg.get("port")
            pp_str = str(pp_raw or "").strip()
            if pp_str.isdigit() and 1 <= int(pp_str) <= 65535:
                gk_panel_port = int(pp_str)
                gk_cfg_ports.add(gk_panel_port)
            for pk in ("bind", "host"):
                cand_b = str(gk_pub.get(pk) or "").strip()
                if not cand_b:
                    continue
                ip_lit = _extract_ip_literal(cand_b)
                if ip_lit:
                    gk_bound_ips.add(ip_lit)
                    if not gk_panel_bind_raw:
                        gk_panel_bind_raw = ip_lit
                elif cand_b in ("0.0.0.0", "::", "[::]") and not gk_panel_bind_raw:
                    gk_panel_bind_raw = "[::]" if ":" in cand_b else "0.0.0.0"

        gk_web_ports: Set[int] = (
            {443, 80} if (gk_domain or gk_secondary_domain or gk_nginx_files) else set()
        )
        gk_scoped_ips: Set[str] = set(gk_bound_ips)
        gk_ports: List[Dict[str, Any]] = []
        for idx, l in enumerate(listeners):
            if _is_self_listener(l):
                continue
            p_low = l["process"].lower()
            is_gk_proc = (
                p_low.startswith("gokaskad")
                or p_low.startswith("kaskad")
                or p_low == "ocserv-main"
                or p_low.startswith("ocserv")
            )
            ip_matches_gk = (
                not gk_scoped_ips
                or l["kind"].startswith("wildcard")
                or l["addr"] in gk_scoped_ips
            )
            is_gk_port = (
                idx not in attrib
                and (l["port"] in gk_cfg_ports or l["port"] in gk_web_ports)
                and ip_matches_gk
            )
            if is_gk_proc or is_gk_port:
                attrib[idx] = ("gokaskad", "goKaskad")
                gk_ports.append(l)
                if l["kind"] == "ip" and not l["is_loopback"]:
                    gk_bound_ips.add(l["addr"])
        gk_active = gk_unit_active or bool(gk_ifaces) or bool(gk_ports)
        gk_port_entries: List[Dict[str, Any]] = [
            {
                "ip": l["display_addr"],
                "port": l["port"],
                "proto": l["proto"],
                "process": l["process"],
            }
            for l in gk_ports
        ]
        gk_summary_src: List[Dict[str, Any]] = list(gk_ports)
        if gk_panel_port is not None and not any(
            pe["port"] == gk_panel_port for pe in gk_port_entries
        ):
            panel_disp = gk_panel_bind_raw or "0.0.0.0"
            if ":" in panel_disp and not panel_disp.startswith("["):
                panel_disp = f"[{panel_disp}]"
            gk_port_entries.append(
                {
                    "ip": panel_disp,
                    "port": gk_panel_port,
                    "proto": "tcp",
                    "process": "kaskad-panel",
                }
            )
            gk_summary_src.append(
                {
                    "display_addr": panel_disp,
                    "port": gk_panel_port,
                    "proto": "tcp",
                    "process": "kaskad-panel",
                }
            )
        components.append(
            {
                "id": "gokaskad",
                "name": "goKaskad",
                "kind": "neighbour",
                "installed": True,
                "active": gk_active,
                "mode": str(gk_site.get("mode") or ("pro" if gk_domain else "")).strip().lower(),
                "domain": gk_domain,
                "secondary_domain": gk_secondary_domain,
                "panel_port": gk_panel_port,
                "bound_ips": sorted(gk_bound_ips),
                "reserved_ports": sorted(
                    gk_cfg_ports
                    | {l["port"] for l in gk_ports}
                    | gk_web_ports
                ),
                "ports": gk_port_entries,
                "summary": _format_ports_summary(gk_summary_src),
            }
        )

    # 6. goCDN (/opt/gocdn, /root/goCDN, /etc/nginx/conf.d/gocdn-ws.conf, gocdn-dumplog.conf)
    gc_dir = _root_path("/opt/gocdn")
    gc_home_dir = _root_path("/root/goCDN")
    gc_nginx = _root_path("/etc/nginx/conf.d/gocdn-dumplog.conf")
    gc_ws_nginx = _root_path("/etc/nginx/conf.d/gocdn-ws.conf")
    gc_unit_active = any(u.startswith("gocdn") for u in units)
    gc_installed = (
        os.path.isdir(gc_dir)
        or os.path.isdir(gc_home_dir)
        or os.path.isfile(gc_nginx)
        or os.path.isfile(gc_ws_nginx)
        or gc_unit_active
        or any(p.startswith("gocdn") for p in procs_active)
    )
    if gc_installed:
        gc_cfg = _read_json(os.path.join(gc_dir, "config.json")) or _read_json(
            os.path.join(gc_home_dir, "config.json")
        )
        gc_domain = str(gc_cfg.get("domain") or "").strip()
        gc_ports: List[Dict[str, Any]] = []
        for idx, l in enumerate(listeners):
            if _is_self_listener(l):
                continue
            p_low = l["process"].lower()
            if p_low.startswith("gocdn") or l["port"] in (9090, 9091):
                if idx not in attrib:
                    attrib[idx] = ("gocdn", "goCDN")
                    gc_ports.append(l)
        components.append(
            {
                "id": "gocdn",
                "name": "goCDN",
                "kind": "neighbour",
                "installed": True,
                "active": gc_unit_active or bool(gc_ports),
                "mode": "",
                "domain": gc_domain,
                "reserved_ports": [9090, 9091],
                "ports": [
                    {
                        "ip": l["display_addr"],
                        "port": l["port"],
                        "proto": l["proto"],
                        "process": l["process"],
                    }
                    for l in gc_ports
                ],
                "summary": _format_ports_summary(gc_ports),
            }
        )

    # 6b. Merge product-attributed nginx (:80 / :443) into parent go* product card(s)
    #     instead of emitting a duplicate generic "nginx" service card.
    comp_by_id: Dict[str, Dict[str, Any]] = {c["id"]: c for c in components}
    nginx_owners: List[Tuple[str, str]] = []
    nginx_probes = (
        ("gotelegram", [
            "/etc/nginx/sites-enabled/gotelegram*",
            "/etc/nginx/conf.d/gotelegram*",
            "/etc/nginx/stream-conf.d/gotelegram-web-front.conf",
            "/etc/nginx/stream-conf.d/gotelegram-shared443.conf",
        ]),
        ("govless", ["/etc/nginx/sites-enabled/govless*", "/etc/nginx/conf.d/govless*"]),
        ("goamnezia", ["/etc/nginx/sites-enabled/goamnezia*", "/etc/nginx/conf.d/goamnezia*"]),
        ("gokaskad", ["/etc/nginx/sites-enabled/kaskad*", "/etc/nginx/conf.d/kaskad*"]),
        ("gocdn", ["/etc/nginx/conf.d/gocdn-ws.conf", "/etc/nginx/conf.d/gocdn-dumplog.conf", "/etc/nginx/sites-enabled/gocdn*"]),
    )
    for cid, globs in nginx_probes:
        if cid in comp_by_id and any(_any_glob_exists(_root_path(g)) for g in globs):
            nginx_owners.append((cid, comp_by_id[cid]["name"]))
    if not nginx_owners:
        for cid in ("govless", "gotelegram", "goamnezia", "gokaskad", "gocdn"):
            comp = comp_by_id.get(cid)
            if not comp:
                continue
            if cid == "govless" or comp.get("domain") or comp.get("mode") == "pro":
                nginx_owners.append((cid, comp["name"]))
    if nginx_owners:
        for idx, l in enumerate(listeners):
            if idx in attrib:
                continue
            if l["process"].lower() == "nginx" and l["port"] in (80, 443):
                matched_owners = [
                    (cid, nm)
                    for cid, nm in nginx_owners
                    if not comp_by_id[cid].get("bound_ips")
                    or l["kind"].startswith("wildcard")
                    or l["addr"] in comp_by_id[cid]["bound_ips"]
                ]
                if not matched_owners:
                    continue
                primary_cid, _ = matched_owners[0]
                combined_name = " + ".join(nm for _, nm in matched_owners)
                attrib[idx] = (primary_cid, combined_name)
                for cid, _ in matched_owners:
                    target_comp = comp_by_id[cid]
                    target_comp["ports"].append(
                        {
                            "ip": l["display_addr"],
                            "port": l["port"],
                            "proto": l["proto"],
                            "process": l["process"],
                        }
                    )
                    target_comp["active"] = True
        for cid, _ in nginx_owners:
            target_comp = comp_by_id[cid]
            merged_ls = [
                {
                    "display_addr": p["ip"],
                    "port": p["port"],
                    "proto": p["proto"],
                    "process": p["process"],
                }
                for p in target_comp["ports"]
            ]
            if merged_ls:
                target_comp["summary"] = _format_ports_summary(merged_ls)

    # 7. Our own goDNS pro (dnsdist / godns-web / godns-sni)
    gd_ports: List[Dict[str, Any]] = []
    for idx, l in enumerate(listeners):
        if _is_self_listener(l):
            if _is_sni_listener(l):
                attrib[idx] = ("godns", "goDNS pro (SNI Proxy)")
            else:
                attrib[idx] = ("godns", "goDNS pro")
            gd_ports.append(l)
    gd_unit_active = ("dnsdist" in units) or ("godns-web" in units) or ("godns-sni" in units)
    gd_configured = bool(
        godns_cfg.get("applied_fingerprint") or godns_cfg.get("domain")
    )
    if gd_ports or gd_unit_active or gd_configured:
        gd_ext_ports = [l for l in gd_ports if not l["is_loopback"]]
        gd_summary_src = gd_ext_ports if gd_ext_ports else gd_ports
        components.append(
            {
                "id": "godns",
                "name": "goDNS pro",
                "kind": "self",
                "installed": True,
                "active": bool(gd_ports) or gd_unit_active,
                "mode": "pro",
                "domain": str(godns_cfg.get("domain") or "").strip(),
                "reserved_ports": sorted({l["port"] for l in gd_ports}),
                "ports": [
                    {
                        "ip": l["display_addr"],
                        "port": l["port"],
                        "proto": l["proto"],
                        "process": l["process"],
                    }
                    for l in gd_ports
                ],
                "summary": _format_ports_summary(gd_summary_src),
            }
        )

    # 8. Generic web/DNS services holding :443, :80, :853, :53
    svc_buckets: Dict[str, Tuple[str, List[Dict[str, Any]]]] = {}
    for idx, l in enumerate(listeners):
        if idx in attrib:
            continue
        p_low = l["process"].lower()
        if p_low not in GENERIC_SERVICES:
            continue
        svc_id, svc_name = GENERIC_SERVICES[p_low]
        attrib[idx] = (svc_id, svc_name)
        if l["port"] in WATCHED_PORTS:
            if svc_id not in svc_buckets:
                svc_buckets[svc_id] = (svc_name, [])
            svc_buckets[svc_id][1].append(l)

    for svc_id, (svc_name, svc_ports) in svc_buckets.items():
        loopback_only = all(l["is_loopback"] for l in svc_ports)
        if svc_id == "systemd-resolved" and loopback_only:
            continue
        components.append(
            {
                "id": svc_id,
                "name": svc_name,
                "kind": "service",
                "installed": True,
                "active": True,
                "loopback_only": loopback_only,
                "mode": "",
                "domain": "",
                "reserved_ports": sorted({l["port"] for l in svc_ports}),
                "ports": [
                    {
                        "ip": l["display_addr"],
                        "port": l["port"],
                        "proto": l["proto"],
                        "process": l["process"],
                    }
                    for l in svc_ports
                ],
                "summary": _format_ports_summary(svc_ports),
            }
        )

    return components, attrib, warp_summary


def _listener_owner_label(
    idx: int,
    listener: Dict[str, Any],
    attrib: Dict[int, Tuple[str, str]],
) -> Tuple[str, str]:
    """Return (component_id, human_owner_label) for a listener."""
    proc = listener["process"]
    if proc == "systemd-resolve":
        proc = "systemd-resolved"
    comp_id, comp_name = attrib.get(idx, ("", ""))
    if comp_id and comp_name:
        return comp_id, comp_name
    if proc:
        if listener["pid"] is not None:
            return "", f"{proc} (pid={listener['pid']})"
        return "", proc
    return "", "unknown"


def _evaluate_port_for_target(
    port: int,
    target_ip: str,
    listeners: List[Dict[str, Any]],
    attrib: Dict[int, Tuple[str, str]],
    ignore_pids: Set[int],
    listeners_by_port: Optional[Dict[int, List[Tuple[int, Dict[str, Any]]]]] = None,
    v6only_ports: Optional[Set[Tuple[str, int]]] = None,
) -> Dict[str, Any]:
    check_protos = ("tcp", "udp") if port == 53 else ("tcp",)
    tcp_hits: List[Tuple[str, int, Dict[str, Any], bool]] = []
    udp_owners: List[str] = []

    if listeners_by_port is not None:
        port_items = listeners_by_port.get(port, ())
    else:
        port_items = [(i, l) for i, l in enumerate(listeners) if l["port"] == port]

    for idx, l in port_items:
        if (
            port == 53
            and l["is_loopback"]
            and (
                l["process"].lower() in ("systemd-resolve", "systemd-resolved")
                or attrib.get(idx, ("", ""))[0] == "systemd-resolved"
            )
        ):
            continue
        if l["kind"] == "wildcard_v6":
            v6only = (
                (l["proto"], port) in v6only_ports
                if v6only_ports is not None
                else _v6_wildcard_is_v6only(listeners, l["proto"], port)
            )
        else:
            v6only = False
        scope = _conflict_scope(l, target_ip, v6_wildcard_v6only=v6only)
        if scope is None:
            continue
        comp_id, owner_lbl = _listener_owner_label(idx, l, attrib)
        is_ours = (comp_id == "godns") or bool(
            l["pids"] and (set(l["pids"]) & ignore_pids)
        )
        if l["proto"] in check_protos:
            tcp_hits.append((scope, idx, l, is_ours))
        elif l["proto"] == "udp" and not is_ours:
            if owner_lbl not in udp_owners:
                udp_owners.append(owner_lbl)

    if not tcp_hits:
        return {
            "port": port,
            "state": "free",
            "scope": "none",
            "owner": "",
            "process": "",
            "pid": None,
            "component_id": "",
            "proto": "tcp",
            "bind_addr": "",
            "udp_owner": ", ".join(udp_owners),
        }

    foreign = [h for h in tcp_hits if not h[3]]
    if not foreign:
        scope, idx, l, _ = tcp_hits[0]
        comp_id, owner_lbl = _listener_owner_label(idx, l, attrib)
        return {
            "port": port,
            "state": "ours",
            "scope": scope,
            "owner": owner_lbl,
            "process": l["process"],
            "pid": l["pid"],
            "component_id": comp_id or "godns",
            "proto": l["proto"],
            "bind_addr": l["display_addr"],
            "udp_owner": ", ".join(udp_owners),
        }

    # Prefer exact IP match over wildcard when reporting the primary blocker.
    foreign.sort(key=lambda item: 0 if item[0] == "ip" else 1)
    scope, idx, l, _ = foreign[0]
    comp_id, owner_lbl = _listener_owner_label(idx, l, attrib)
    state = "ip_busy" if scope == "ip" else "wildcard_busy"
    return {
        "port": port,
        "state": state,
        "scope": scope,
        "owner": owner_lbl,
        "process": l["process"],
        "pid": l["pid"],
        "component_id": comp_id,
        "proto": l["proto"],
        "bind_addr": l["display_addr"],
        "udp_owner": ", ".join(udp_owners),
    }


def _recommended_doh_port(
    verdict_443: str,
    target_ip: str,
    listeners: List[Dict[str, Any]],
    attrib: Dict[int, Tuple[str, str]],
    ignore_pids: Set[int],
    reserved_ports: Optional[Set[int]] = None,
    listeners_by_port: Optional[Dict[int, List[Tuple[int, Dict[str, Any]]]]] = None,
    v6only_ports: Optional[Set[Tuple[str, int]]] = None,
) -> int:
    if verdict_443 in ("free", "ours"):
        return 443
    res_set = reserved_ports or set()
    for cand in ALT_DOH_PORTS:
        if cand in res_set:
            continue
        info = _evaluate_port_for_target(
            cand,
            target_ip,
            listeners,
            attrib,
            ignore_pids,
            listeners_by_port=listeners_by_port,
            v6only_ports=v6only_ports,
        )
        if info["state"] in ("free", "ours"):
            return cand
    return 4443


def build_ip_map(ignore_pids: Optional[Set[int]] = None) -> Dict[str, Any]:
    pids = set(ignore_pids or set())
    for env_key in ("GODNS_MAIN_PID", "GODNS_WEB_PID"):
        v = os.environ.get(env_key, "").strip()
        if v.isdigit() and int(v) > 0:
            pids.add(int(v))

    host_ips, all_ifaces = discover_addresses()
    listeners = parse_listeners()
    components, attrib, warp_summary = detect_components(listeners, all_ifaces, pids)

    listeners_by_port: Dict[int, List[Tuple[int, Dict[str, Any]]]] = {}
    for idx, l in enumerate(listeners):
        listeners_by_port.setdefault(l["port"], []).append((idx, l))
    v6only_ports = _build_v6only_ports(listeners)

    neighbour_reserved: Set[int] = set()
    for comp in components:
        if comp.get("kind") != "self":
            for rp in comp.get("reserved_ports") or []:
                if isinstance(rp, int) and 1 <= rp <= 65535:
                    neighbour_reserved.add(rp)

    ips_out: List[Dict[str, Any]] = []
    for item in host_ips:
        ip_str = item["ip"]
        ports_map: Dict[str, Dict[str, Any]] = {}
        for p in WATCHED_PORTS:
            ports_map[str(p)] = _evaluate_port_for_target(
                p,
                ip_str,
                listeners,
                attrib,
                pids,
                listeners_by_port=listeners_by_port,
                v6only_ports=v6only_ports,
            )
        v443 = ports_map["443"]["state"]
        p80 = ports_map["80"]
        p80_is_nginx = bool(
            p80["state"] in ("wildcard_busy", "ip_busy")
            and str(p80.get("process") or "").lower() == "nginx"
        )
        if p80["state"] in ("free", "ours"):
            p80_acme_method = "standalone"
        elif p80_is_nginx:
            p80_acme_method = "nginx_webroot"
        else:
            p80_acme_method = "blocked"
        p80["acme_method"] = p80_acme_method
        p80["acme_webroot_available"] = p80_is_nginx
        p80["nginx_holder"] = p80_is_nginx
        acme_webroot_avail = bool(v443 in ("free", "ours") and p80_is_nginx)
        rec_port = _recommended_doh_port(
            v443,
            ip_str,
            listeners,
            attrib,
            pids,
            neighbour_reserved,
            listeners_by_port=listeners_by_port,
            v6only_ports=v6only_ports,
        )
        ips_out.append(
            {
                "ip": ip_str,
                "family": item["family"],
                "iface": item["iface"],
                "is_primary": item["is_primary"],
                "is_public": bool(item.get("is_public", True)),
                "verdict_443": v443,
                "acme_webroot_available": acme_webroot_avail,
                "acme_http01_method": p80_acme_method,
                "ports": ports_map,
                "recommended_doh_port": rec_port,
            }
        )

    all_ports: Dict[str, Dict[str, Any]] = {}
    all_ports_v4: Dict[str, Dict[str, Any]] = {}
    all_ports_v6: Dict[str, Dict[str, Any]] = {}
    for p in WATCHED_PORTS:
        all_ports[str(p)] = _evaluate_port_for_target(
            p, "", listeners, attrib, pids,
            listeners_by_port=listeners_by_port, v6only_ports=v6only_ports,
        )
        all_ports_v4[str(p)] = _evaluate_port_for_target(
            p, "0.0.0.0", listeners, attrib, pids,
            listeners_by_port=listeners_by_port, v6only_ports=v6only_ports,
        )
        all_ports_v6[str(p)] = _evaluate_port_for_target(
            p, "::", listeners, attrib, pids,
            listeners_by_port=listeners_by_port, v6only_ports=v6only_ports,
        )
    all_v443 = all_ports["443"]["state"]
    all_rec = _recommended_doh_port(
        all_v443, "", listeners, attrib, pids, neighbour_reserved,
        listeners_by_port=listeners_by_port, v6only_ports=v6only_ports,
    )
    all_v443_v4 = all_ports_v4["443"]["state"]
    all_rec_v4 = _recommended_doh_port(
        all_v443_v4, "0.0.0.0", listeners, attrib, pids, neighbour_reserved,
        listeners_by_port=listeners_by_port, v6only_ports=v6only_ports,
    )

    public_v4s = [
        ent for ent in ips_out if ent["family"] == 4 and ent.get("is_public", True)
    ]
    primary_v4 = next(
        (ent for ent in public_v4s if ent.get("is_primary")),
        public_v4s[0] if public_v4s else None,
    )
    if primary_v4 is not None:
        primary_443_busy = primary_v4["verdict_443"] not in ("free", "ours")
        primary_443_owner = (
            primary_v4["ports"]["443"]["owner"] if primary_443_busy else ""
        )
    else:
        primary_443_busy = all_v443_v4 not in ("free", "ours")
        primary_443_owner = (
            all_ports_v4["443"]["owner"] if primary_443_busy else ""
        )
    free_dedicated_ips = [
        ent["ip"]
        for ent in public_v4s
        if ent["verdict_443"] in ("free", "ours")
    ]
    secondary_free = [
        ent
        for ent in public_v4s
        if not ent.get("is_primary") and ent["verdict_443"] in ("free", "ours")
    ]
    secondary_free.sort(
        key=lambda ent: (
            0
            if ent["ports"]["80"]["state"] in ("free", "ours")
            else (1 if ent.get("acme_webroot_available") else 2),
            0 if ent["ports"]["853"]["state"] in ("free", "ours") else 1,
        )
    )
    recommended_dedicated_ip = secondary_free[0]["ip"] if secondary_free else ""

    return {
        "components": components,
        "warp": warp_summary,
        "ips": ips_out,
        "all_interfaces": {
            "verdict_443": all_v443,
            "ports": all_ports,
            "recommended_doh_port": all_rec,
            "verdict_443_v4": all_v443_v4,
            "ports_v4": all_ports_v4,
            "ports_v6": all_ports_v6,
            "recommended_doh_port_v4": all_rec_v4,
        },
        "multi_ip_hint": {
            "has_multiple_public_v4": len(public_v4s) >= 2,
            "free_dedicated_ips": free_dedicated_ips,
            "primary_443_busy": primary_443_busy,
            "primary_443_owner": primary_443_owner,
            "recommended_dedicated_ip": recommended_dedicated_ip,
        },
    }


def _tsv_cell(val: Any) -> str:
    s = str(val if val is not None else "").replace("\t", " ").replace("\n", " ").strip()
    return s if s else "-"


def cmd_json(args: argparse.Namespace) -> int:
    data = build_ip_map(_parse_ignore_pids(args.ignore_pid))
    if args.pretty:
        json.dump(data, sys.stdout, ensure_ascii=False, indent=2)
    else:
        json.dump(data, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def cmd_tsv(args: argparse.Namespace) -> int:
    data = build_ip_map(_parse_ignore_pids(args.ignore_pid))
    for comp in data["components"]:
        row = [
            "C",
            _tsv_cell(comp["id"]),
            _tsv_cell(comp["name"]),
            "yes" if comp.get("active") else "no",
            _tsv_cell(comp.get("domain", "")),
            _tsv_cell(comp.get("summary", "")),
        ]
        sys.stdout.write("\t".join(row) + "\n")

    for ip_ent in data["ips"]:
        ports = ip_ent["ports"]
        row = [
            "I",
            _tsv_cell(ip_ent["ip"]),
            str(ip_ent["family"]),
            "yes" if ip_ent.get("is_primary") else "no",
            _tsv_cell(ip_ent["verdict_443"]),
            _tsv_cell(ports["443"]["owner"]),
            _tsv_cell(ports["853"]["owner"]),
            _tsv_cell(ports["80"]["owner"]),
            str(ip_ent["recommended_doh_port"]),
        ]
        sys.stdout.write("\t".join(row) + "\n")

    all_if = data["all_interfaces"]
    ap = all_if["ports"]
    sys.stdout.write(
        "\t".join(
            [
                "A",
                "all",
                "0",
                "no",
                _tsv_cell(all_if["verdict_443"]),
                _tsv_cell(ap["443"]["owner"]),
                _tsv_cell(ap["853"]["owner"]),
                _tsv_cell(ap["80"]["owner"]),
                str(all_if["recommended_doh_port"]),
            ]
        )
        + "\n"
    )
    return 0


def cmd_check_port(args: argparse.Namespace) -> int:
    port_str = str(args.port).strip()
    if not port_str.isdigit():
        return 1
    port = int(port_str)
    if not (1 <= port <= 65535):
        return 1

    ignore_pids = _parse_ignore_pids(args.ignore_pid)
    bind_ip = (args.bind_ip or "").strip()
    proto_want = args.proto

    listeners = parse_listeners()
    port_listeners = [l for l in listeners if l["port"] == port]
    v6only_ports = _build_v6only_ports(port_listeners)
    matches: List[Tuple[str, Dict[str, Any]]] = []
    for l in port_listeners:
        if proto_want != "any" and l["proto"] != proto_want:
            continue
        if ignore_pids and l["pids"] and set(l["pids"]).issubset(ignore_pids):
            continue
        v6only = (l["kind"] == "wildcard_v6") and ((l["proto"], port) in v6only_ports)
        scope = _conflict_scope(l, bind_ip, v6_wildcard_v6only=v6only)
        if scope is not None:
            matches.append((scope, l))

    if not matches:
        return 1

    # Prefer foreign (non-dnsdist / non-godns-web) owners ahead of our own dnsdist
    # so head -n1 NEVER hides a coexisting neighbour listener behind dnsdist,
    # then prefer exact IP match over wildcard.
    def _match_rank(item: Tuple[str, Dict[str, Any]]) -> Tuple[int, int]:
        scope_s, lst = item
        p_low = lst["process"].lower()
        is_self = 1 if p_low in ("dnsdist", "godns-web") else 0
        is_wild = 0 if scope_s == "ip" else 1
        return (is_self, is_wild)

    matches.sort(key=_match_rank)
    chosen = matches[0][1]
    if chosen["process"]:
        if chosen["pid"] is not None:
            sys.stdout.write(f"{chosen['process']} (pid={chosen['pid']})\n")
        else:
            sys.stdout.write(f"{chosen['process']}\n")
    return 0


def _parse_ignore_pids(raw_list: Optional[List[str]]) -> Set[int]:
    pids: Set[int] = set()
    if not raw_list:
        return pids
    for item in raw_list:
        for part in str(item).split(","):
            part = part.strip()
            if part.isdigit() and int(part) > 0:
                pids.add(int(part))
    return pids


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ipmap.py",
        description="Read-only host IP, port conflict, and VPS neighbour scanner.",
    )
    sub = parser.add_subparsers(dest="cmd")

    p_json = sub.add_parser("json", help="Emit JSON map of components and host IPs")
    p_json.add_argument("--pretty", action="store_true", help="Pretty-print JSON")
    p_json.add_argument("--ignore-pid", action="append", default=[])
    p_json.set_defaults(func=cmd_json)

    p_tsv = sub.add_parser("tsv", help="Emit TSV rows for bash CLI menus")
    p_tsv.add_argument("--ignore-pid", action="append", default=[])
    p_tsv.set_defaults(func=cmd_tsv)

    p_chk = sub.add_parser(
        "check-port",
        help="Exit 0 if port is in use on bind_ip (including wildcards), 1 if free",
    )
    p_chk.add_argument("port", help="TCP/UDP port number (1..65535)")
    p_chk.add_argument("bind_ip", nargs="?", default="", help="Bind IP or empty/all")
    p_chk.add_argument("--ignore-pid", action="append", default=[])
    p_chk.add_argument(
        "--proto", choices=("tcp", "udp", "any"), default="tcp", help="Protocol filter"
    )
    p_chk.set_defaults(func=cmd_check_port)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        args = parser.parse_args(["json"])
    return args.func(args)


if __name__ == "__main__":
    try:
        _rc = main()
        sys.stdout.flush()
    except BrokenPipeError:
        try:
            os.close(sys.stdout.fileno())
        except OSError:
            pass
        _rc = 0
    raise SystemExit(_rc)
