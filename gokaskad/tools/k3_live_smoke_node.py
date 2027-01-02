#!/usr/bin/env python3
"""k3_live_smoke_node.py — the server-side part of tools/k3_live_smoke.py (owner 16.11: «помимо тестов в коде, смотри
потом на реальном сервере главные экраны, выходы и проверка ключей»). Not shipped in the payload.

Runs ON the node as root, sent over SSH on stdin (nothing is left on the node):

    python3 -I -B - [--lib /opt/kaskad/lib/current] [--e2e] [--deadline S] < tools/k3_live_smoke_node.py

Prints ONE JSON document ``{"checks": [...], "facts": {...}}`` on stdout. Every string is masked HERE (``mask_text``:
IPs, domains, links, /p/ tokens, keys, uuids) before it leaves the node; the Mac part masks again.

Checks 1–3 only read: the CLI checks without --repair, ``systemctl``/``journalctl``; the keys and the subscriptions are
rendered in this process by the very code the panel and /p/<token>/sub run (``ops.issue``, ``userpage.build_sub_doc``,
``userpage.sub_plan``, ``userpage.admin_sub_doc``) under a read-only guard: the marks of a fetch (``ops._fetched``,
``ops.mark_given``) are off, the journal (``util.log_action``) is captured, and any other write to a file or a mutating
command is refused and reported (``ReadOnly``).

Check 4 (``--e2e``) writes and always undoes it: a temp user ``zz-smoke-<hex>`` with one WireGuard device (AWG when
WireGuard is off and an ``awg`` tool exists), the device up in a temp netns ``kss<hex>`` (the interface is made in the
root netns so its UDP socket stays there, then moved), a foreign IP echo through it (egress ≠ the node) and a Russian
one (direct when the device's profile is «Россия напрямую»). TERM/HUP/INT and the deadline alarm only set a stop flag:
the running command finishes (the product's CLI runs in its own session and is never SIGKILLed — ``sh``), the steps
stop between commands, then the cleanup in ``finally`` undoes everything — the temp user found by id and by this run's
exact name — and checks users, devices, netns, interfaces and files again. One e2e part at a time per node (an
abstract-socket lock); leftovers of an earlier run (by the exact name patterns) are swept first, under that lock; the
key units must not have restarted meanwhile (``ActiveEnterTimestampMonotonic`` before and after). ``--budget`` (the
outer timeout) bounds the e2e deadline so that the cleanup has ``CLEANUP_RESERVE`` seconds left.

Imported by the Mac part and by tests/test_live_smoke.py for the pure helpers: nothing of kaskad at module level.
"""
import argparse
import base64
import builtins
import contextlib
import errno
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"
RANK = {PASS: 0, SKIP: 0, WARN: 1, FAIL: 2}
BRAND = "goKaskad K-3"
SMOKE_USER_RE = re.compile(r"^zz-smoke-[0-9a-f]{6}$")
SMOKE_NS_RE = re.compile(r"^kss[0-9a-f]{6}$")
SMOKE_TMP_RE = re.compile(r"^k3smoke-[A-Za-z0-9_]+$")
UNIT_GLOBS = ("kaskad*", "xray*")
UNIT_PROPS = "Id,ActiveState,SubState,UnitFileState,ActiveEnterTimestampMonotonic"
SUB_PLATFORMS = ("ios", "android", "windows")         # the app list of the subscription checked against the catalog
FOREIGN_ECHO = ("https://api.ipify.org", "https://ifconfig.me/ip", "https://icanhazip.com")
RU_ECHO = ("https://ipv4-internet.yandex.net/api/v0/ip",)


# ── masking (shared with the Mac part) ──────────────────────────────────────────────────────────────────────────────

MASK = "<masked>"
_FILE_EXT = frozenset(("json", "py", "sh", "log", "conf", "service", "timer", "socket", "target", "path", "txt", "js",
                       "mjs", "css", "html", "md", "png", "nft", "db", "ovpn", "mobileconfig", "ps1", "crt", "pem",
                       "key", "env", "yaml", "yml", "toml", "ini", "gz", "zip", "tar", "deb", "lock", "pid", "sock",
                       "tmp", "bak", "old", "new", "list", "d", "so", "ko", "img", "csv", "tsv", "svg", "jpg", "gif",
                       "webm", "mp4", "mount", "slice", "scope", "wants", "requires"))
_VER_CTX = re.compile(r"(?:\bv|верси\w*|version|выпуск\w*|release|update\w*|обновлени\w*|kaskad|K-3)\s*:?\s*$", re.I)
_P_LINK = re.compile(r"\b(vless|vmess|trojan|ssr?|hy2|hysteria2?|tuic|vpn|wireguard|awg|wg|socks5?|amneziawg|anytls|"
                     r"tt|trusttunnel|naive\+https)://[^\s\"'<>]+", re.I)
_P_URL = re.compile(r"\b(https?)://[^\s\"'<>]+", re.I)
_P_PAGE = re.compile(r"/p/[A-Za-z0-9_-]{8,}[^\s\"'<>]*")
_P_WGKEY = re.compile(r"\b(PrivateKey|PresharedKey|PublicKey|Password|password|passwd|secret|token)(\s*[=:]\s*)[^\s,;\"']+")
_P_B64KEY = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{42,43}=(?![A-Za-z0-9+/=])")
_P_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_P_TOKEN = re.compile(r"(?<![\w-])(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[A-Za-z0-9_-]{24,}(?![\w-])")
_P_IP6 = re.compile(r"(?<![0-9A-Fa-f:.])\[?((?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?:%[\w.-]+)?)\]?(?![0-9A-Fa-f:])")
_P_IP4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?!\.?\d)")
_P_DOMAIN = re.compile(r"(?<![\w@./-])((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+([A-Za-z]{2,24}|xn--[a-z0-9-]+))"
                       r"(?![\w-])")


def _is_ip4(s):
    try:
        ipaddress.IPv4Address(s)
        return True
    except ValueError:
        return False


def _is_ip6(s):
    s = s.split("%", 1)[0]
    if "::" not in s and s.count(":") != 7:
        return False                                   # «21:22:24» of a time is not an address
    try:
        ipaddress.IPv6Address(s)
        return True
    except ValueError:
        return False


def mask_text(text, known=(), keep=()):
    """``text`` with every IP, domain, link of a key, /p/ token, WireGuard key, uuid and long token replaced by
    ``<masked>``-style marks; ``known`` — literals that must go whatever they look like (the node's own addresses and
    names, a password), ``keep`` — literals that stay (the version «3.3.7.25» reads as an IPv4). Never raises."""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return s
    keep = set(k for k in keep if k)
    for k in sorted(set(x for x in known if x and len(str(x)) >= 4 and str(x) not in keep), key=len, reverse=True):
        s = re.sub(re.escape(str(k)), MASK, s, flags=re.I)
    s = _P_LINK.sub(lambda m: m.group(1) + "://" + MASK, s)
    s = _P_URL.sub(lambda m: m.group(1) + "://" + MASK, s)
    s = _P_PAGE.sub("/p/" + MASK, s)
    s = _P_WGKEY.sub(lambda m: m.group(1) + m.group(2) + MASK, s)
    s = _P_B64KEY.sub("<key>", s)
    s = _P_UUID.sub("<uuid>", s)
    s = _P_TOKEN.sub("<token>", s)

    def ip6(m):
        return m.group(0).replace(m.group(1), "<ip6>") if _is_ip6(m.group(1)) else m.group(0)
    s = _P_IP6.sub(ip6, s)

    def ip4(m):
        ip = m.group(1)
        if ip in keep or not _is_ip4(ip):
            return ip
        if _VER_CTX.search(m.string[max(0, m.start() - 24):m.start()]):
            return ip                                  # «Версия 3.3.7.25», «goKaskad K-3 3.3.7.25»
        return "<ip>"
    s = _P_IP4.sub(ip4, s)

    def dom(m):
        tld = m.group(2).lower()
        if tld in _FILE_EXT or m.group(1) in keep:
            return m.group(0)
        return "<domain>"
    s = _P_DOMAIN.sub(dom, s)
    return s


def mask_all(obj, known=(), keep=()):
    """Every string inside ``obj`` (dict values, list items; not the keys) through ``mask_text``."""
    if isinstance(obj, str):
        return mask_text(obj, known, keep)
    if isinstance(obj, list):
        return [mask_all(x, known, keep) for x in obj]
    if isinstance(obj, tuple):
        return [mask_all(x, known, keep) for x in obj]
    if isinstance(obj, dict):
        return dict((k, mask_all(v, known, keep)) for k, v in obj.items())
    return obj


def collect_sensitive(obj, out=None):
    """Strings inside ``obj`` that look like an address or a host name (IPv4, IPv6, a domain) — the ``known`` of
    ``mask_text`` for this node: its addresses, the exits' hosts, the panel's domain."""
    out = set() if out is None else out
    if isinstance(obj, str):
        for m in _P_IP4.finditer(obj):
            if _is_ip4(m.group(1)):
                out.add(m.group(1))
        for m in _P_IP6.finditer(obj):
            if _is_ip6(m.group(1)):
                out.add(m.group(1).split("%", 1)[0])
        for m in _P_DOMAIN.finditer(obj):
            if m.group(2).lower() not in _FILE_EXT and len(m.group(1)) >= 6:
                out.add(m.group(1))
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_sensitive(v, out)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            collect_sensitive(v, out)
    return out


# ── pure parsing and verdicts (unit-tested offline) ─────────────────────────────────────────────────────────────────

def check(cid, area, name, status, detail="", **extra):
    out = {"id": cid, "area": area, "name": name, "status": status, "detail": detail}
    out.update(extra)
    return out


def worst(statuses):
    best = PASS
    for s in statuses:
        if RANK.get(s, 0) > RANK.get(best, 0):
            best = s
    return best


def parse_version(text):
    """«goKaskad K-3 3.3.7.25» → «3.3.7.25»; None when there is no version."""
    m = re.search(r"\b(\d+\.\d+\.\d+(?:\.\d+)?)\b", text or "")
    return m.group(1) if m else None


def parse_systemctl_show(text):
    """``systemctl show -p A,B …`` of several units: blocks of KEY=VALUE separated by blank lines → [dict]."""
    out, cur = [], {}
    for line in (text or "").splitlines():
        if not line.strip():
            if cur:
                out.append(cur)
                cur = {}
            continue
        k, sep, v = line.partition("=")
        if sep:
            cur[k.strip()] = v.strip()
    if cur:
        out.append(cur)
    return out


def parse_unit_files(text):
    """``systemctl list-unit-files --no-legend`` → [(unit, state)] (the columns: UNIT STATE [PRESET])."""
    out = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and "." in parts[0]:
            out.append((parts[0], parts[1]))
    return out


def key_units(unit_files, instances):
    """The units that must be up, derived from what is installed (never a fixed list): every ``enabled`` service or
    timer that is not a template, plus the loaded instances (``name@x.service``) of a template that is enabled or
    ``indirect`` (enabled through its instances). Static units are started by their timers — not «key»."""
    want, templates = [], set()
    for unit, state in unit_files:
        if "@." in unit:
            if state in ("enabled", "indirect", "enabled-runtime"):
                templates.add(unit)
            continue
        if state in ("enabled", "enabled-runtime") and unit.endswith((".service", ".timer")):
            want.append(unit)
    for inst in instances:
        if re.sub(r"@[^.]*\.", "@.", inst, count=1) in templates and inst not in want:
            want.append(inst)
    return sorted(want)


def units_verdict(rows):
    """``parse_systemctl_show`` rows of the key units → (status, detail, bad): active — fine; activating/reloading —
    WARN (a oneshot in its run); anything else — FAIL. An instance of a template counts only when it is enabled itself
    (a stale ``kaskad-leg@<gone>`` loaded but not wanted is no fault)."""
    bad, slow = [], []
    rows = [r for r in rows if "@" not in r.get("Id", "") or r.get("UnitFileState") in ("enabled", "enabled-runtime")]
    for r in rows:
        unit, act = r.get("Id", "?"), r.get("ActiveState", "?")
        if act == "active":
            continue
        if act in ("activating", "reloading"):
            slow.append("%s %s" % (unit, act))
        else:
            bad.append("%s %s/%s" % (unit, act, r.get("SubState", "?")))
    n = len(rows)
    if bad:
        return FAIL, "%d of %d not active: %s" % (len(bad), n, "; ".join(bad)), bad
    if slow:
        return WARN, "%d active, %s" % (n - len(slow), "; ".join(slow)), slow
    return PASS, "%d units active" % n, []


def restarted(before, after):
    """Units whose ActiveEnterTimestampMonotonic moved between two ``parse_systemctl_show`` reads (or that went down):
    a restart in that window. → [unit]."""
    b = dict((r.get("Id"), r.get("ActiveEnterTimestampMonotonic")) for r in before if r.get("Id"))
    out = []
    for r in after:
        u = r.get("Id")
        if u in b and (r.get("ActiveEnterTimestampMonotonic") != b[u] or r.get("ActiveState") != "active"):
            out.append(u)
    return sorted(out)


def parse_failed(text):
    """``systemctl --failed --no-legend --plain`` → [unit]."""
    out = []
    for line in (text or "").splitlines():
        parts = line.replace("\u25cf", " ").split()
        if parts and "." in parts[0]:
            out.append(parts[0])
    return out


_PRODUCT_FAILED_RE = re.compile(
    r"^(kaskad|xray|nginx|wg-quick|strongswan|charon|ipsec|ocserv|openvpn|dnsmasq|accel-ppp|nftables|ufw|certbot)"
    r"($|[.@_-])",
    re.I,
)


def failed_verdict(units):
    """``parse_failed`` units → (status, detail): any Kaskad/gateway/network dependency unit failed → FAIL;
    unrelated OS/cloud-image units (e.g. Ubuntu 26.04 ``grub2-common.service``, ``systemd-networkd-wait-online.service``)
    → WARN."""
    if not units:
        return PASS, "0 failed"
    ours = [u for u in units if _PRODUCT_FAILED_RE.search(u)]
    other = [u for u in units if not _PRODUCT_FAILED_RE.search(u)]
    if ours:
        return FAIL, "%d failed: %s" % (len(units), ", ".join(units))
    return WARN, "%d OS unit(s) failed (non-Kaskad): %s" % (len(other), ", ".join(other))


def journal_verdict(boot_warn, hour_warn, hour_err, top):
    """Counts of warning+ lines of the Kaskad units since boot and in the last hour: errors in the last hour — WARN."""
    detail = "since boot %d warn+, last hour %d warn+ (%d err+)" % (boot_warn, hour_warn, hour_err)
    if top:
        detail += "; top: " + " | ".join(top)
    return (WARN if hour_err else PASS), detail


REPAIR_RE = re.compile(r"\brepair\b|исправ|почин", re.I)          # «GW repair: … — исправил», «SITE repair: …»
_LOG_TS = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]\s*(.*)$")


def repair_lines(log_text, now_ts, hour=3600):
    """Lines of /var/log/kaskad.log that say a repair: (last three [(ts, text)], how many in the last hour)."""
    import datetime
    found, recent = [], 0
    for line in (log_text or "").splitlines():
        m = _LOG_TS.match(line)
        if not m or not REPAIR_RE.search(m.group(2)):
            continue
        found.append((m.group(1), m.group(2)))
        try:
            ts = time.mktime(datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timetuple())
        except ValueError:
            continue
        if now_ts - ts <= hour:
            recent += 1
    return found[-3:], recent


def exits_verdict(exits_doc, groups_doc):
    """The checks of the exits: one row per exit (state, RTT, group), one per group (all its active exits dead —
    FAIL), one for the mapping groups → exits (a deleted exit listed, an exit of no group)."""
    out = []
    rows = list((exits_doc or {}).get("exits") or []) + list((exits_doc or {}).get("ru_exits") or [])
    ids = set(e.get("id") for e in rows if e.get("id"))
    groups = list((groups_doc or {}).get("groups") or [])
    gids = set(g.get("id") for g in groups)
    if not rows:
        out.append(check("exits.none", "Exits", "Exits in the pool", WARN, "no exits on this node"))
    for e in sorted(rows, key=lambda x: (x.get("index") or 0)):
        label = "#%s %s" % (e.get("index", "?"), e.get("country") or e.get("name_short") or "")
        rtt = e.get("rtt_ms")
        source = {"http": "HTTP", "tcp": "TCP", "route": "path"}.get(e.get("rtt_kind"), "RTT")
        rtt_s = ("%s %d ms" % (source, round(rtt))) if isinstance(rtt, (int, float)) and not isinstance(rtt, bool) else "no RTT"
        if source == "TCP" and isinstance(e.get("http_ms"), (int, float)):
            rtt_s += ", HTTP %d ms" % round(e["http_ms"])
        st = e.get("state") or "?"
        desc = "%s, %s, group %s/%s, %s" % (st, rtt_s, e.get("group") or "-", e.get("tier") or "-", e.get("kind") or "")
        if e.get("enabled") is False:
            out.append(check("exits.exit.%s" % e.get("id"), "Exits", "Exit " + label.strip(), PASS,
                             "off for the gateway; " + desc))
        elif st == "alive" and e.get("usable", True) is not False:
            # A missing TCP sample is not a failed route check (e.g. UDP or an idle exit).
            out.append(check("exits.exit.%s" % e.get("id"), "Exits", "Exit " + label.strip(), PASS, desc))
        else:
            out.append(check("exits.exit.%s" % e.get("id"), "Exits", "Exit " + label.strip(), WARN,
                             desc + ("; " + str(e.get("text"))[:120] if e.get("text") else "")))
    by_id = dict((e.get("id"), e) for e in rows)
    for g in groups:
        members = [x for x in (g.get("exits") or []) if x in by_id]
        active = [x for x in members if by_id[x].get("enabled") is not False]
        alive = [x for x in active if by_id[x].get("state") == "alive"]
        name = "Group %s" % (g.get("name") or g.get("label") or g.get("id"))
        if not active:
            out.append(check("exits.group.%s" % g.get("id"), "Exits", name, WARN, "no active exits"))
        elif not alive:
            out.append(check("exits.group.%s" % g.get("id"), "Exits", name, FAIL,
                             "all %d active exits dead" % len(active)))
        else:
            out.append(check("exits.group.%s" % g.get("id"), "Exits", name, PASS,
                             "%d of %d active exits alive, now %s" % (len(alive), len(active),
                                                                       ",".join(g.get("now_tiers") or []) or "-")))
    probs = []
    listed = set()
    for g in groups:
        tier_ids = set()
        for t in g.get("tiers") or []:
            for x in t.get("exits") or []:
                tier_ids.add(x)
                if x not in ids:
                    probs.append("group %s tier %s lists a deleted exit" % (g.get("id"), t.get("id")))
        for x in g.get("exits") or []:
            listed.add(x)
            if x not in ids:
                probs.append("group %s lists a deleted exit" % g.get("id"))
        if g.get("tiers") and set(g.get("exits") or []) - tier_ids:
            probs.append("group %s: %d exits in no tier" % (g.get("id"), len(set(g.get("exits") or []) - tier_ids)))
    for e in rows:
        if e.get("group") and gids and e.get("group") not in gids:
            probs.append("exit #%s in an unknown group" % e.get("index"))
        elif gids and e.get("id") not in listed and e.get("role", "abroad") == "abroad" and e.get("group"):
            probs.append("exit #%s not listed by its group" % e.get("index"))
    out.append(check("exits.mapping", "Exits", "Groups → exits mapping", FAIL if probs else PASS,
                     "; ".join(probs) if probs else "%d groups, %d exits, no stale ids" % (len(groups), len(rows))))
    return out


LINK_SCHEMES = ("vless://", "hysteria2://", "hy2://", "amneziawg://", "vpn://", "tt://", "trusttunnel://", "ss://",
                "trojan://", "socks5://", "socks://", "wireguard://")


def conf_ok(text):
    """A WireGuard/AmneziaWG .conf: [Interface] with a PrivateKey and an Address, [Peer] with a PublicKey and an
    Endpoint."""
    t = text or ""
    return all(re.search(p, t, re.M) for p in (r"^\[Interface\]", r"^\s*PrivateKey\s*=\s*\S", r"^\s*Address\s*=\s*\S",
                                                   r"^\[Peer\]", r"^\s*PublicKey\s*=\s*\S", r"^\s*Endpoint\s*=\s*\S"))


def validate_link(line, brand=BRAND):
    """One line of a subscription → (ok, scheme, why). vless:// and hysteria2:// — user@host:port; amneziawg:// —
    base64url of a .conf. Only an explicitly customized name may omit the brand."""
    s = (line or "").strip()
    m = re.match(r"^([a-z][a-z0-9+.-]*)://", s, re.I)
    if not m:
        return False, "", "no scheme"
    scheme = m.group(1).lower() + "://"
    if scheme not in LINK_SCHEMES:
        return False, scheme, "unknown scheme"
    head, _, frag = s.partition("#")
    name = urllib.parse.unquote(frag)
    if not name.strip():
        return False, scheme, "empty subscription name"
    if brand is not None and not name.startswith(brand + " \u00b7"):
        return False, scheme, "name does not start with the configured prefix"
    if scheme == "amneziawg://":
        b = head[len(scheme):]
        try:
            conf = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return False, scheme, "body is not base64url"
        return (True, scheme, "") if conf_ok(conf) else (False, scheme, "decoded .conf incomplete")
    if scheme in ("vless://", "hysteria2://", "hy2://", "trojan://"):
        try:
            u = urllib.parse.urlsplit(head)
            port = u.port
        except ValueError:
            return False, scheme, "bad host:port"
        if not u.username or not u.hostname or not port:
            return False, scheme, "no user@host:port"
    return True, scheme, ""


def validate_item(item):
    """One record of ``ops.issue`` → (ok, why). Formats of ``tunnel.record``: qr (list), conf, vpn, ovpn, fields
    (list of pairs), guide, link."""
    fmt, body = item.get("format") or "", item.get("body")
    if isinstance(body, list):
        if not body or not all(x for x in body):
            return False, "%s: empty part" % (fmt or "item")
        return True, ""
    body = body if isinstance(body, str) else ""
    if not body.strip():
        return False, "%s: empty body" % (fmt or "item")
    fname = str(item.get("filename") or "")
    if fmt == "conf" and (fname.endswith(".conf") or "[Interface]" in body) and not conf_ok(body):
        return False, "conf: incomplete [Interface]/[Peer]"
    if fmt == "vpn" and not body.startswith("vpn://"):
        return False, "vpn: not a vpn:// key"
    if fmt == "link" and not re.match(r"^[a-z][a-z0-9+.-]*://\S", body, re.I):
        return False, "link: no scheme"
    if fmt == "ovpn" and "remote " not in body:
        return False, "ovpn: no remote"
    return True, ""


def sub_name_rules(st, user, devices):
    """Match the effective device/user/group settings, including inherited templates."""
    from kaskad.gw import subrecipe
    rules = {}
    for d in devices:
        opts = subrecipe.options(st, d, user)
        recipe = subrecipe.effective(st, d).get("read") or {}
        custom = {row["kind"] for row in recipe.get("pairs", []) if row.get("name")}
        rules[d["id"]] = (opts.get("prefix") or (None if opts.get("clean_names") else BRAND), custom)
    return rules


def check_sub_body(links, plan_lines, sub_devices, default_kinds=None, recipe=False, brand=BRAND, name_rules=None):
    """The body of a subscription: every line valid (``validate_link``), no repeats, the lines of the plan in the same
    order as the body, each subscription-capable device with at least one line and no line of another device; without a
    recipe every protocol of a device in its lines (``default_kinds`` {device id: [kind]}). → (status, detail)."""
    probs, warns = [], []
    schemes = {}
    for i, ln in enumerate(links):
        pl = plan_lines[i] if i < len(plan_lines) else {}
        prefix, custom = (name_rules or {}).get(pl.get("device"), (brand, ()))
        # Never relax the default check without an exact name from the preview.
        if not pl.get("name"):
            prefix = brand
        elif pl.get("kind") in custom:
            prefix = None
        ok, scheme, why = validate_link(ln, prefix)
        schemes[scheme or "?"] = schemes.get(scheme or "?", 0) + 1
        if not ok:
            probs.append("%s %s" % (scheme or "line", why))
    if len(set(links)) != len(links):
        probs.append("%d repeated lines" % (len(links) - len(set(links))))
    if len(plan_lines) != len(links):
        probs.append("plan has %d lines, body %d" % (len(plan_lines), len(links)))
    else:
        for i, (pl, ln) in enumerate(zip(plan_lines, links)):
            name = urllib.parse.unquote(ln.partition("#")[2])
            if pl.get("name") is not None and pl.get("name") != name:
                probs.append("line %d: plan name differs from the body" % (i + 1))
                break
    devs = dict((d["id"], d.get("name") or d["id"]) for d in sub_devices)
    per = {}
    for pl in plan_lines:
        per.setdefault(pl.get("device"), []).append(pl.get("kind"))
    for did, nm in devs.items():
        if not per.get(did):
            probs.append("device «%s» has no line" % nm)
        elif default_kinds and not recipe:
            miss = [k for k in default_kinds.get(did) or [] if k not in per[did]]
            if miss:
                warns.append("device «%s»: no line for %s" % (nm, ",".join(miss)))
    for did in per:
        if did not in devs:
            probs.append("a line of a device the subscription does not carry")
    detail = "%d devices → %d lines (%s)" % (len(devs), len(links),
                                            ", ".join("%s×%d" % (k.rstrip(":/"), v) for k, v in sorted(schemes.items())))
    if probs:
        return FAIL, detail + "; " + "; ".join(probs[:4])
    if warns:
        return WARN, detail + "; " + "; ".join(warns[:4])
    return PASS, detail


def expected_sub_order(platform_ids, first, readers, carries):
    """The catalog rule of the apps of a subscription (owner 15.11, ``install_apps.sub_block``): ``subscription_first``
    (incy, then Karing) ahead of the platform's list; the apps that read every line (``subscription_conf``) ahead of all;
    a subscription of AmneziaWG/WireGuard lines alone — those apps only."""
    ids = list(platform_ids or [])
    head = [x for x in (first or []) if x in ids]
    ids = head + [x for x in ids if x not in head]
    readers = set(readers or ())
    confs = bool((carries or {}).get("confs"))
    rest = [x for x in ids if x not in readers] if (not confs or (carries or {}).get("links")) else []
    return [x for x in ids if x in readers] + rest


def check_sub_order(actual, platform_ids, first, readers, carries):
    """→ (ok, why): ``actual`` (the ids the server gives) in the order of ``expected_sub_order`` (an app the catalog
    row cannot show may be missing), incy first where the platform lists it."""
    exp = expected_sub_order(platform_ids, first, readers, carries)
    extra = [x for x in actual if x not in exp]
    if extra:
        return False, "apps outside the rule: %s" % ",".join(extra)
    if [x for x in exp if x in actual] != list(actual):
        return False, "order %s, rule %s" % (",".join(actual), ",".join(x for x in exp if x in actual))
    lead = [x for x in (first or []) if x in (platform_ids or [])]
    if lead and actual and lead[0] in exp and actual[0] != lead[0]:
        return False, "%s is not first" % lead[0]
    return True, ""


def parse_conf(text):
    """A .conf → {"iface": {k: v}, "peer": {k: v}} (the first [Peer]); keys as written."""
    out, cur = {"iface": {}, "peer": {}}, None
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.lower() == "[interface]":
            cur = out["iface"]
            continue
        if s.lower() == "[peer]":
            cur = out["peer"] if not out["peer"] else {}
            continue
        k, sep, v = s.partition("=")
        if sep and cur is not None:
            cur[k.strip()] = v.strip()
    return out


WG_QUICK_ONLY = ("Address", "DNS", "MTU", "Table", "PreUp", "PostUp", "PreDown", "PostDown", "SaveConfig")


def setconf_text(text):
    """The .conf without the keys only wg-quick knows — what ``wg setconf`` / ``awg setconf`` take."""
    out = []
    for line in (text or "").splitlines():
        k = line.split("=", 1)[0].strip()
        if "=" in line and k in WG_QUICK_ONLY:
            continue
        out.append(line)
    return "\n".join(out) + "\n"


def first_ip4(value):
    for part in (value or "").split(","):
        p = part.strip().split("/", 1)[0]
        if _is_ip4(p):
            return p, part.strip()
    return None, None


def echo_ip(text):
    """The answer of an IP echo («1.2.3.4», «"1.2.3.4"») → the IPv4 or None."""
    s = (text or "").strip().strip('"').strip()
    return s if _is_ip4(s) else None


# ── the node side ───────────────────────────────────────────────────────────────────────────────────────────────────

CLI_GRACE = 30                  # s a product CLI call gets after TERM past its own timeout (never SIGKILL)
_INFLIGHT = []                  # [(Popen, what)] product CLI calls still running after timeout + grace: left alone


def is_product(argv):
    """The product's own CLI: it changes the node and holds its changes against signals (gw/sys.py hold())."""
    return bool(argv) and os.path.basename(str(argv[0])) == "kaskadctl"


def sh(argv, timeout=30, input=None):
    """Run a command, never raises: (rc, out, err). The product's CLI is never killed in the middle of a change:
    it runs in its own session (Ctrl-C, an SSH hang-up or ``timeout`` sent to this tool's process group never reach
    it); past ``timeout`` it gets TERM — the product finishes a change it holds and exits — and ``CLI_GRACE`` more
    seconds; still running then → left alone (``_INFLIGHT``), rc 124. Other commands (ours or read-only) are killed
    on their timeout. A signal to this tool only sets the stop flag (``_on_signal``): the call runs to its end."""
    product = is_product(argv)
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                             start_new_session=product)
    except OSError as e:
        return 127, "", str(e)
    try:
        out, err = p.communicate(input, timeout=timeout)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        pass
    if not product:
        p.kill()
        p.communicate()
        return 124, "", "timeout"
    p.terminate()
    try:
        out, err = p.communicate(timeout=CLI_GRACE)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        what = " ".join(str(x) for x in list(argv)[1:4])
        _INFLIGHT.append((p, what))
        return 124, "", "timeout: «kaskadctl %s» still running after TERM, left to finish" % what


def settle_inflight(wait):
    """Wait up to ``wait`` s for product calls left running → [what is still running]."""
    end = time.time() + max(0.0, wait)
    for p, _ in _INFLIGHT:
        try:
            p.wait(timeout=max(0.1, end - time.time()))
        except subprocess.TimeoutExpired:
            pass
    return [what for p, what in _INFLIGHT if p.poll() is None]


def sh_json(argv, timeout=60):
    rc, out, err = sh(argv, timeout=timeout)
    try:
        return rc, json.loads(out), err
    except (TypeError, ValueError):
        return rc, None, (err or out or "")[-300:]


def node_checks(ctx):
    out = []
    t0 = time.time()
    rc, txt, err = sh(["kaskadctl", "version"], timeout=20)
    ver = parse_version(txt)
    ctx["version"] = ver
    out.append(check("node.version", "Node", "Version", PASS if ver else FAIL,
                     ("%s %s" % (BRAND, ver)) if ver else "kaskadctl version: rc %d %s" % (rc, err[-120:])))
    # units: derived from what is installed
    _, uf, _ = sh(["systemctl", "list-unit-files", "--no-legend", "--no-pager"] + list(UNIT_GLOBS))
    _, inst, _ = sh(["systemctl", "list-units", "--all", "--no-legend", "--no-pager", "--plain"] +
                    [g.rstrip("*") + "*@*" for g in UNIT_GLOBS])
    instances = [ln.split()[0] for ln in inst.splitlines() if ln.split() and "@" in ln.split()[0]]
    units = key_units(parse_unit_files(uf), instances)
    if units:
        _, show, _ = sh(["systemctl", "show", "-p", UNIT_PROPS] + units)
        rows = parse_systemctl_show(show)
        ctx["units"], ctx["unit_rows"] = units, [r for r in rows if r.get("ActiveState") == "active"]
        status, detail, _ = units_verdict(rows)
    else:
        status, detail = FAIL, "no Kaskad units installed"
    out.append(check("node.units", "Node", "Key units active", status, detail, units=units))
    _, failed, _ = sh(["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"])
    fl = parse_failed(failed)
    f_status, f_detail = failed_verdict(fl)
    out.append(check("node.failed", "Node", "systemctl --failed", f_status, f_detail))
    for cid, name, argv in (("node.netcheck", "kaskadctl net check", ["kaskadctl", "net", "check", "--json"]),
                            ("node.gwcheck", "kaskadctl gw check", ["kaskadctl", "gw", "check", "--json"])):
        rc, doc, err = sh_json(argv, timeout=90)
        if not isinstance(doc, dict):
            out.append(check(cid, "Node", name, FAIL, "rc %d, no JSON: %s" % (rc, err)))
            continue
        probs = [str(p.get("detail") or p) for p in doc.get("problems") or []]
        extra = " (skipped)" if doc.get("skipped") else ""
        out.append(check(cid, "Node", name, PASS if doc.get("ok") else FAIL,
                         ("OK" + extra) if doc.get("ok") else "; ".join(probs[:4]) or "not ok"))
    # journal: warning+ of the Kaskad units
    us = []
    for g in UNIT_GLOBS:
        us += ["-u", g]
    _, b, _ = sh(["journalctl", "-b", "-p", "warning", "-q", "--no-pager", "-o", "cat"] + us, timeout=40)
    _, h, _ = sh(["journalctl", "--since", "-1h", "-p", "warning", "-q", "--no-pager", "-o", "cat"] + us, timeout=40)
    _, e, _ = sh(["journalctl", "--since", "-1h", "-p", "err", "-q", "--no-pager", "-o", "cat"] + us, timeout=40)
    hl = [x for x in h.splitlines() if x.strip()]
    counts = {}
    for x in hl:
        k = re.sub(r"\d+", "N", x)[:90]
        counts[k] = counts.get(k, 0) + 1
    top = ["%d× %s" % (n, k) for k, n in sorted(counts.items(), key=lambda kv: -kv[1])[:3]]
    status, detail = journal_verdict(len([x for x in b.splitlines() if x.strip()]), len(hl),
                                     len([x for x in e.splitlines() if x.strip()]), top)
    out.append(check("node.journal", "Node", "Journal warnings", status, detail))
    try:
        with open("/var/log/kaskad.log", "r", encoding="utf-8", errors="replace") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 2 * 1024 * 1024))
            log = f.read()
    except OSError:
        log = ""
    last, recent = repair_lines(log, time.time())
    out.append(check("node.repair", "Node", "Last repair lines", WARN if recent >= 3 else PASS,
                     ("%d in the last hour; last: %s" % (recent, " | ".join("%s %s" % (ts, tx[:100]) for ts, tx in last)))
                     if last else "none in the log tail"))
    ctx["timing"]["node"] = round(time.time() - t0, 1)
    return out


def exit_checks(ctx):
    t0 = time.time()
    rc, ex, err = sh_json(["kaskadctl", "gw", "exits", "--json"], timeout=60)
    rc2, gr, err2 = sh_json(["kaskadctl", "gw", "groups", "--json"], timeout=60)
    if not isinstance(ex, dict) or not isinstance(gr, dict):
        return [check("exits.read", "Exits", "Read exits/groups", FAIL, "rc %d/%d: %s %s" % (rc, rc2, err, err2))]
    ctx["sensitive"] |= collect_sensitive(ex)
    ctx["exit_ips"] = dict((e.get("ip"), e.get("index")) for e in ex.get("exits") or [] if e.get("ip"))
    ctx["timing"]["exits"] = round(time.time() - t0, 1)
    return exits_verdict(ex, gr)


# ── the read-only guard of the in-process checks ────────────────────────────────────────────────────────────────────

class WriteBlocked(PermissionError):
    pass


_MUTATING = {
    "systemctl": {"start", "stop", "restart", "reload", "enable", "disable", "mask", "unmask", "daemon-reload",
                  "try-restart", "reload-or-restart", "kill", "reset-failed", "set-property", "edit", "isolate",
                  "link", "revert", "preset"},
    "nft": {"add", "delete", "flush", "replace", "insert", "create", "destroy", "-f", "--file", "reset"},
    "ip": {"add", "del", "delete", "flush", "set", "change", "replace", "append", "attach", "detach"},
    "wg": {"set", "setconf", "addconf", "syncconf"},
    "awg": {"set", "setconf", "addconf", "syncconf"},
    "sysctl": {"-w", "--write", "-p", "--load", "--system"},
    "modprobe": None, "rmmod": None, "insmod": None, "rm": None, "mv": None, "cp": None, "tee": None, "ln": None,
    "install": None, "chmod": None, "chown": None, "mkdir": None, "touch": None, "truncate": None, "dd": None,
    "useradd": None, "usermod": None, "userdel": None, "chpasswd": None, "passwd": None, "ipsec": None,
    "swanctl": None, "dkms": None, "apt": None, "apt-get": None, "dpkg": None, "kaskadctl": None, "certbot": None,
    "iptables": None, "ip6tables": None, "ufw": None, "conntrack": None, "tc": None, "sed": {"-i", "--in-place"},
    "openssl": {"-out", "-keyout"},
}


def mutating(argv):
    """True when ``argv`` would change the node (a known mutating command or verb). Unknown commands pass."""
    if not argv:
        return False
    head = os.path.basename(str(argv[0]))
    if head not in _MUTATING:
        return False
    verbs = _MUTATING[head]
    if verbs is None:
        return True
    args = [str(a) for a in argv[1:]]
    return any(a in verbs or (head == "sed" and a.startswith("-i")) for a in args)


class ReadOnly(object):
    """While on: a write to a file outside the allowed (lock files, /dev/null, our own temp dir) raises WriteBlocked
    and is recorded; ``util.log_action`` appends to ``journal`` instead of /var/log/kaskad.log."""

    def __init__(self, allow=()):
        self.allow = tuple(os.path.realpath(a) for a in allow)
        self.blocked, self.journal, self.saved = [], [], []

    def _ok(self, path):
        try:
            p = os.path.realpath(os.fsdecode(path))
        except (TypeError, ValueError):
            return True                                # a file descriptor: not a path we open
        return p.endswith(".lock") or p in ("/dev/null",) or any(p == a or p.startswith(a + os.sep) for a in self.allow)

    def _refuse(self, what, path):
        self.blocked.append("%s %s" % (what, path))
        raise WriteBlocked("smoke: read-only, refused %s %s" % (what, path))

    def _patch(self, mod, name, new):
        self.saved.append((mod, name, getattr(mod, name)))
        setattr(mod, name, new)

    def __enter__(self):
        real_open, real_osopen = builtins.open, os.open
        guard = self

        def g_open(file, mode="r", *a, **k):
            if isinstance(file, (str, bytes, os.PathLike)) and any(c in str(mode) for c in "wax+") \
                    and not guard._ok(file):
                guard._refuse("open(%s)" % mode, file)
            return real_open(file, mode, *a, **k)

        def g_osopen(path, flags, *a, **k):
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND) and not guard._ok(path):
                guard._refuse("os.open", path)
            return real_osopen(path, flags, *a, **k)

        def g_path1(name, real):
            def f(path, *a, **k):
                if not guard._ok(path):
                    guard._refuse(name, path)
                return real(path, *a, **k)
            return f

        def g_mkdir(real):
            def f(path, *a, **k):
                if not os.path.isdir(path) and not guard._ok(path):
                    guard._refuse("mkdir", path)
                return real(path, *a, **k)
            return f

        def g_path2(name, real):
            def f(src, dst, *a, **k):
                if not guard._ok(dst) or not guard._ok(src):
                    guard._refuse(name, dst)
                return real(src, dst, *a, **k)
            return f
        self._patch(builtins, "open", g_open)
        self._patch(io, "open", g_open)
        self._patch(os, "open", g_osopen)
        for n in ("remove", "unlink", "rmdir", "chmod", "chown", "truncate"):
            if hasattr(os, n):
                self._patch(os, n, g_path1(n, getattr(os, n)))
        self._patch(os, "mkdir", g_mkdir(os.mkdir))
        for n in ("rename", "replace", "symlink", "link"):
            self._patch(os, n, g_path2(n, getattr(os, n)))
        return self

    def __exit__(self, *exc):
        for mod, name, old in reversed(self.saved):
            setattr(mod, name, old)
        self.saved = []
        return False


class GuardRunner(object):
    """A sysrun runner that refuses mutating commands (``mutating``) and records every command head."""

    def __init__(self, inner, ro):
        self.inner, self.ro, self.ran = inner, ro, []

    def which(self, name):
        return self.inner.which(name)

    def run(self, argv, *a, **k):
        self.ran.append(" ".join(str(x) for x in list(argv)[:2]))
        if mutating(list(argv)):
            self.ro.blocked.append("run " + " ".join(str(x) for x in list(argv)[:3]))
            raise WriteBlocked("smoke: read-only, refused command %s" % os.path.basename(str(argv[0])))
        return self.inner.run(argv, *a, **k)


def _retry_locked(fn, tries=4):
    from kaskad.errors import LockedError
    for i in range(tries):
        try:
            return fn()
        except LockedError:
            if i == tries - 1:
                raise
            time.sleep(2)


def key_checks(ctx):
    """Check 3: every device's settings per protocol, every subscription body, the apps of the subscription."""
    t0 = time.time()
    out = []
    from kaskad import state, sysrun, util, secrets as ksecrets
    from kaskad.gw import model, ops, registry, install_apps
    from kaskad.panel import userpage
    st0 = state.load()
    ctx["sensitive"] |= collect_sensitive(st0)
    ro = ReadOnly(allow=(ctx["tmp"],) if ctx.get("tmp") else ())
    runner = GuardRunner(sysrun.default_runner(), ro)
    patches = []

    def patch(mod, name, new):
        patches.append((mod, name, getattr(mod, name)))
        setattr(mod, name, new)
    patch(ops, "mark_given", lambda *a, **k: None)     # a fetch is not «выдали» — and no write
    patch(ops, "_fetched", lambda *a, **k: None)
    patch(util, "log_action", lambda text: ro.journal.append(str(text)))
    sub_rows, order_bad, order_n = [], [], 0
    try:
        with ro:
            st = state.load()
            sec = ksecrets.load()
            usable_all = set(k for k in model.enabled_kinds(st) if registry.get(k) is not None)
            cat = install_apps.catalog()
            first, readers = cat.get("subscription_first") or [], cat.get("subscription_conf") or []
            subs = cat.get("subscription") or {}
            users = [u for u in model.users(st) if model.devices(st, user=u["id"])]
            ctx["users"] = len(model.users(st))
            if not users:
                out.append(check("keys.none", "Keys", "Users with devices", WARN, "no user has a device"))
            for u in users:
                uname = u.get("name") or u["id"]
                devs = model.devices(st, user=u["id"])
                n_ok, bad, paused = 0, [], 0
                for d in devs:
                    if not model.device_active(st, d):
                        paused += 1
                        continue
                    kinds = [k for k in d.get("access") or [] if k in usable_all]
                    for k in kinds:
                        try:
                            res = ops.issue(runner, d["id"], inbound=k, where="panel", mark=False, st=st, sec=sec)
                            items = [it for it in res.get("items") or [] if isinstance(it, dict)]
                            whys = [w for ok, w in (validate_item(it) for it in items) if not ok]
                            if not items:
                                bad.append("%s/%s: no records" % (d.get("name"), k))
                            elif whys:
                                bad.append("%s/%s: %s" % (d.get("name"), k, whys[0]))
                            else:
                                n_ok += 1
                        except Exception as e:                  # noqa: BLE001 — every failure is a finding
                            bad.append("%s/%s: %s %s" % (d.get("name"), k, type(e).__name__, str(e)[:100]))
                status = FAIL if bad else PASS
                detail = "%d devices, %d configs render%s" % (len(devs), n_ok,
                                                              (", %d paused" % paused) if paused else "")
                if bad:
                    detail += "; " + "; ".join(bad[:4])
                out.append(check("keys.issue.%s" % u["id"], "Keys", "Configs of «%s»" % uname, status, detail))
                # the subscription — the body as /p/<token>/sub builds it, the plan of «Как увидит приложение»
                if u.get("enabled", True) is False:
                    sub_rows.append(check("keys.sub.%s" % u["id"], "Keys", "Subscription of «%s»" % uname, PASS,
                                          "user paused: empty body by design"))
                    continue
                try:
                    doc = _retry_locked(lambda: userpage.build_sub_doc(u, runner=runner))
                    plan = _retry_locked(lambda: userpage.sub_plan(u["id"], runner=runner))
                    sdevs = userpage._sub_devices(st, u["id"])
                    dk = dict((d["id"], userpage._default_kinds(st, d)) for d in sdevs)
                    links = list((doc or {}).get("links") or [])
                    body = base64.b64encode("\n".join(links).encode("utf-8")).decode("ascii")
                    back = base64.b64decode(body).decode("utf-8").split("\n") if links else []
                    status, detail = check_sub_body(back, plan.get("lines") or [], sdevs, dk,
                                                    bool(plan.get("recipe")), name_rules=sub_name_rules(st, u, sdevs))
                    title = (doc or {}).get("title") or "%s · %s" % (BRAND, u.get("name") or "")
                    if not str(title).strip():
                        status, detail = FAIL, detail + "; no profile title"
                    sstat = userpage.sub_status(u["id"])
                    detail += "; link %s" % ("on" if sstat.get("enabled") else "off")
                    if not sdevs and not links:
                        status, detail = PASS, "no device the subscription carries"
                    sub_rows.append(check("keys.sub.%s" % u["id"], "Keys", "Subscription of «%s»" % uname, status,
                                          detail))
                    apps = userpage.admin_sub_doc(u["id"]).get("apps") or {}
                    carries = sstat.get("carries") or {}
                    ctx.setdefault("sub_users", []).append({"name": uname, "links": bool(carries.get("links")),
                                                            "confs": bool(carries.get("confs"))})
                    for p in SUB_PLATFORMS:
                        if p not in subs:
                            continue
                        ids = [a.get("id") for a in (apps.get(p) or {}).get("apps") or []]
                        ok, why = check_sub_order(ids, subs.get(p) or [], first, readers, carries)
                        order_n += 1
                        if not ok:
                            order_bad.append("%s/%s: %s" % (uname, p, why))
                except Exception as e:                          # noqa: BLE001
                    sub_rows.append(check("keys.sub.%s" % u["id"], "Keys", "Subscription of «%s»" % uname, FAIL,
                                          "%s %s" % (type(e).__name__, str(e)[:160])))
    finally:
        for mod, name, old in reversed(patches):
            setattr(mod, name, old)
    out += sub_rows
    if order_n:
        out.append(check("keys.sub.apps", "Keys", "Sub apps order (incy/Karing)", FAIL if order_bad else PASS,
                         "; ".join(order_bad[:4]) if order_bad else
                         "%d user×platform lists (%s) follow the catalog: %s first" % (
                             order_n, "/".join(SUB_PLATFORMS), " → ".join(first) or "-")))
    out.append(check("keys.readonly", "Keys", "Read-only render", WARN if ro.blocked else PASS,
                     ("refused %d writes: %s" % (len(ro.blocked), "; ".join(sorted(set(ro.blocked))[:4])))
                     if ro.blocked else "no write attempted (%d journal lines kept in memory)" % len(ro.journal)))
    ctx["timing"]["keys"] = round(time.time() - t0, 1)
    return out


# ── check 4: end to end through a temp device ───────────────────────────────────────────────────────────────────────

class Abort(Exception):
    pass


STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGALRM)
_STOP = {"why": None}               # set by a signal; the steps stop between commands (``checkpoint``)
RUN_DIR = "/run"                    # the temp dir of check 4 (k3smoke-*)
NETNS_ETC = "/etc/netns"            # the resolv.conf of the temp netns (kss<hex>)
LOCK_NAME = "\0goKaskad-k3-live-smoke"     # a Linux abstract socket: one e2e part at a time, nothing on the disk
CLEANUP_RESERVE = 45                # s of the budget kept for the cleanup and its check after the e2e deadline
E2E_MIN = 25                        # s: less room than this left in the budget → the e2e part is skipped


def _signame(signum):
    try:
        return signal.Signals(signum).name
    except ValueError:
        return "signal %d" % signum


def _on_signal(signum, _frame):
    """TERM, HUP (an SSH hang-up), INT (Ctrl-C), ALRM (the e2e deadline): only a flag — never an exception in the
    middle of a command, never a kill of the product's CLI. The steps check it between commands (``checkpoint``)."""
    if not _STOP["why"]:
        _STOP["why"] = "deadline" if signum == signal.SIGALRM else _signame(signum)


def stop_reason():
    return _STOP["why"]


def checkpoint():
    if _STOP["why"]:
        raise Abort(_STOP["why"])


def take_lock(name=None):
    """One e2e part at a time on a node — two runs would sweep each other's temp user and netns. A Linux abstract
    socket: released when the process ends, however it ends; nothing on the disk. → a handle (close it), or None when
    another run holds it. A ``name`` that is a path (the tests on a Mac) is locked with flock."""
    name = LOCK_NAME if name is None else name
    if name.startswith("\0"):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.bind(name)
        except OSError as e:
            s.close()
            if e.errno == errno.EADDRINUSE:
                return None
            raise
        return s
    import fcntl
    f = open(name, "a+")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _users_json():
    rc, doc, _ = sh_json(["kaskadctl", "gw", "user", "list", "--json"], timeout=40)
    users = doc.get("users") if isinstance(doc, dict) else None
    return users if isinstance(users, list) else None


def _devices_json():
    rc, doc, _ = sh_json(["kaskadctl", "gw", "device", "list", "--json"], timeout=40)
    devs = doc.get("devices") if isinstance(doc, dict) else None
    return devs if isinstance(devs, list) else None


def _is_temp_user(u, made):
    return bool((made.get("uid") and u.get("id") == made["uid"]) or u.get("name") == made.get("name"))


def _is_temp_device(d, made):
    return bool((made.get("did") and d.get("id") == made["did"]) or (made.get("uid") and d.get("user") == made["uid"])
                or d.get("user_name") == made.get("name"))


def sweep_leftovers():
    """Remove what an earlier interrupted run left, by the exact name patterns only; runs under the lock, so never a
    live run's own. → ([what was removed], [what could not be removed])."""
    gone, stuck = [], []
    users = _users_json()
    old = [u for u in users or [] if SMOKE_USER_RE.match(str(u.get("name") or "")) and u.get("id")]
    for u in old:
        sh(["kaskadctl", "gw", "user", "del", str(u["id"]), "--force", "--json"], timeout=90)
    if old:
        now = _users_json()
        still = len(old) if now is None else sum(1 for u in now if SMOKE_USER_RE.match(str(u.get("name") or "")))
        gone += ["user"] * (len(old) - still)
        stuck += ["user"] * still
    _, nsl, _ = sh(["ip", "netns", "list"])
    for line in nsl.splitlines():
        n = line.split()[0] if line.split() else ""
        if SMOKE_NS_RE.match(n):
            (gone if sh(["ip", "netns", "del", n])[0] == 0 else stuck).append("netns")
    _, links, _ = sh(["ip", "-o", "link", "show"])
    for line in links.splitlines():
        m = re.match(r"^\d+:\s+([^:@\s]+)", line)
        if m and SMOKE_NS_RE.match(m.group(1)):
            (gone if sh(["ip", "link", "del", m.group(1)])[0] == 0 else stuck).append("link")
    for base, pat, what in ((NETNS_ETC, SMOKE_NS_RE, "resolv"), (RUN_DIR, SMOKE_TMP_RE, "tmp")):
        try:
            names = os.listdir(base)
        except OSError:
            continue
        for n in names:
            if pat.match(n):
                shutil.rmtree(os.path.join(base, n), ignore_errors=True)
                (stuck if os.path.exists(os.path.join(base, n)) else gone).append(what)
    return gone, stuck


def node_ips():
    """The node's own addresses: global ones of its interfaces (root netns)."""
    out = set()
    rc, doc, _ = sh_json(["ip", "-j", "addr", "show"], timeout=10)
    for link in doc or []:
        for a in link.get("addr_info") or []:
            if a.get("scope") == "global" and a.get("local"):
                out.add(a["local"])
    return out


def fetch_ip(urls, ns=None, timeout=8):
    pre = ["ip", "netns", "exec", ns] if ns else []
    for u in urls:
        for _ in range(2):
            checkpoint()
            rc, txt, _ = sh(pre + ["curl", "-4", "-sS", "-m", str(timeout), "-A", "curl/8", u], timeout=timeout + 4)
            ip = echo_ip(txt) if rc == 0 else None
            if ip:
                return ip
    return None


def e2e_checks(ctx, deadline):
    """Check 4 under the per-node lock: another run in its e2e part → SKIP, nothing touched (B6)."""
    try:
        lock = take_lock()
    except (OSError, ValueError) as e:
        return [check("e2e.key", "E2E", "Temp key through an exit", SKIP,
                      "the run lock is unavailable (%s): nothing touched" % type(e).__name__)]
    if lock is None:
        return [check("e2e.key", "E2E", "Temp key through an exit", SKIP,
                      "another smoke run is in its end-to-end part on this node: nothing touched")]
    try:
        return _e2e_locked(ctx, deadline)
    finally:
        lock.close()


def _e2e_locked(ctx, deadline):
    out = []
    t0 = time.time()
    rid = secrets.token_hex(3)
    name, ns = "zz-smoke-" + rid, "kss" + rid
    made = {"name": name, "uid": None, "did": None, "tmp": None, "step": "start"}
    old = {}
    try:
        for s in STOP_SIGNALS:
            old[s] = signal.signal(s, _on_signal)
        signal.setitimer(signal.ITIMER_REAL, max(1.0, float(deadline)))
        checkpoint()
        made["step"] = "sweep"
        swept, stuck = sweep_leftovers()                       # before our own temp dir: it matches the pattern too
        if swept or stuck:
            out.append(check("e2e.sweep", "E2E", "Leftovers of an earlier run", FAIL if stuck else WARN,
                             "; ".join(x for x in ("removed: " + ", ".join(swept) if swept else "",
                                                   "could not remove: " + ", ".join(stuck) if stuck else "") if x)))
        checkpoint()
        made["tmp"] = tempfile.mkdtemp(prefix="k3smoke-", dir=RUN_DIR)
        tmp = made["tmp"]
        from kaskad import state
        from kaskad.gw import model, registry
        st = state.load()
        ctx["sensitive"] |= collect_sensitive(st)
        kinds = set(model.enabled_kinds(st))
        tool = None
        if "wg" in kinds and registry.get("wg") is not None and shutil.which("wg"):
            kind, tool, iftype = "wg", "wg", "wireguard"
        else:
            kind = next((k for k in ("awg2", "awg3", "awg1") if k in kinds), None)
            tool, iftype = shutil.which("awg"), "amneziawg"
            if kind is None or not tool:
                out.append(check("e2e.key", "E2E", "Temp key through an exit", SKIP,
                                 "WireGuard off and no AmneziaWG tool on the node"))
                return out
        checkpoint()
        made["step"] = "user add"
        rc, doc, err = sh_json(["kaskadctl", "gw", "user", "add", name, "--json"], timeout=90)
        made["uid"] = ((doc or {}).get("user") or {}).get("id") if isinstance(doc, dict) else None
        if not made["uid"]:
            raise RuntimeError("user add gave no user id: rc %d %s" % (rc, err))
        checkpoint()
        made["step"] = "device add"
        rc, doc, err = sh_json(["kaskadctl", "gw", "device", "add", made["uid"], "smoke", "--kind", "pc", "--platform",
                                "linux", "--access", kind, "--json"], timeout=120)
        did = ((doc or {}).get("device") or {}).get("id") if isinstance(doc, dict) else None
        made["did"] = did
        if not did:
            raise RuntimeError("device add failed: rc %d %s" % (rc, err))
        checkpoint()
        made["step"] = "issue"
        rc, doc, err = sh_json(["kaskadctl", "gw", "issue", did, "--inbound", kind, "--os", "linux", "--where",
                                "panel", "--json"], timeout=60)
        conf = next((it.get("body") for it in (doc or {}).get("items") or []
                     if isinstance(it.get("body"), str) and "[Interface]" in it.get("body")), None) \
            if isinstance(doc, dict) else None
        if not conf:
            raise RuntimeError("issue gave no .conf: rc %d %s" % (rc, err))
        pc = parse_conf(conf)
        ctx["sensitive"] |= collect_sensitive(pc["peer"].get("Endpoint", ""))
        addr, addr_cidr = first_ip4(pc["iface"].get("Address"))
        dns, _ = first_ip4(pc["iface"].get("DNS"))
        mtu = pc["iface"].get("MTU") or "1280"
        if not addr:
            raise RuntimeError("the .conf has no IPv4 Address")
        cpath = os.path.join(tmp, "c")
        fd = os.open(cpath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(setconf_text(conf))
        checkpoint()
        made["step"] = "temp interface"
        rc, _, err = sh(["ip", "link", "add", ns, "type", iftype])
        if rc:
            raise RuntimeError("ip link add: %s" % err.strip()[:120])
        rc, _, err = sh([tool, "setconf", ns, cpath])
        if rc:
            raise RuntimeError("%s setconf: %s" % (tool, err.strip()[:120]))
        rc, _, err = sh(["ip", "netns", "add", ns])
        if rc:
            raise RuntimeError("netns add: %s" % err.strip()[:120])
        for argv in (["ip", "link", "set", ns, "netns", ns], ["ip", "-n", ns, "link", "set", "lo", "up"],
                     ["ip", "-n", ns, "addr", "add", addr_cidr if "/" in (addr_cidr or "") else addr + "/32",
                      "dev", ns],
                     ["ip", "-n", ns, "link", "set", ns, "mtu", str(mtu), "up"],
                     ["ip", "-n", ns, "route", "add", "default", "dev", ns]):
            rc, _, err = sh(argv)
            if rc:
                raise RuntimeError("%s: %s" % (" ".join(argv[:5]), err.strip()[:120]))
        if dns:
            os.makedirs(os.path.join(NETNS_ETC, ns), 0o755, exist_ok=True)
            with open(os.path.join(NETNS_ETC, ns, "resolv.conf"), "w") as f:
                f.write("nameserver %s\n" % dns)
        made["step"] = "foreign site"
        mine = node_ips()
        direct = fetch_ip(FOREIGN_ECHO)                            # the node's own egress (NAT clouds)
        direct_ru = fetch_ip(RU_ECHO)
        mine |= set(x for x in (direct, direct_ru) if x)
        ctx["sensitive"] |= mine
        got = fetch_ip(FOREIGN_ECHO, ns=ns)
        _, hs, _ = sh(["ip", "netns", "exec", ns, tool, "show", ns, "latest-handshakes"])
        shake = any(p.split()[-1] not in ("0", "") for p in hs.splitlines() if p.split())
        if got:
            ctx["sensitive"].add(got)
        via = ctx.get("exit_ips", {}).get(got)
        if not got:
            out.append(check("e2e.foreign", "E2E", "Foreign site via an exit", FAIL,
                             "%s up, handshake %s, no answer from the IP echo" % (kind, "yes" if shake else "none")))
        elif got in mine:
            out.append(check("e2e.foreign", "E2E", "Foreign site via an exit", FAIL,
                             "%s: egress is the node itself (went direct)" % kind))
        else:
            out.append(check("e2e.foreign", "E2E", "Foreign site via an exit", PASS,
                             "%s: egress ≠ node%s" % (kind, (", = exit #%s" % via) if via else "")))
        checkpoint()
        made["step"] = "Russian site"
        rc, rs, _ = sh_json(["kaskadctl", "rules", "status", "--json"], timeout=40)
        rs = rs if isinstance(rs, dict) else {}
        drow = next((x for x in rs.get("devices") or [] if x.get("id") == did), {})
        prof = drow.get("applied") or rs.get("default_applied") or rs.get("default")
        ru_via = (drow.get("ru") or {}).get("via")
        if prof != "ru_direct":
            out.append(check("e2e.ru", "E2E", "Russian site direct", SKIP,
                             "default profile is %s, not «Россия напрямую»" % (prof or "unknown")))
        else:
            got_ru = fetch_ip(RU_ECHO, ns=ns)
            if got_ru:
                ctx["sensitive"].add(got_ru)
            if not got_ru:
                out.append(check("e2e.ru", "E2E", "Russian site direct", FAIL, "no answer from the Russian IP echo"))
            elif ru_via == "direct" and got_ru not in mine:
                out.append(check("e2e.ru", "E2E", "Russian site direct", FAIL,
                                 "«Россия напрямую», but the Russian site went via an exit"))
            elif ru_via == "direct":
                out.append(check("e2e.ru", "E2E", "Russian site direct", PASS, "«Россия напрямую»: egress = node"))
            else:
                out.append(check("e2e.ru", "E2E", "Russian site direct", PASS if got_ru not in mine else WARN,
                                 "«Россия напрямую» via %s: egress %s node" % (ru_via, "≠" if got_ru not in mine else "=")))
    except Abort as e:
        out.append(check("e2e.key", "E2E", "Temp key through an exit", FAIL,
                         "stopped (%s) at «%s» (the running command was let finish)" % (e, made["step"])))
    except Exception as e:                                         # noqa: BLE001
        out.append(check("e2e.key", "E2E", "Temp key through an exit", FAIL,
                         "at «%s»: %s: %s" % (made["step"], type(e).__name__, str(e)[:200])))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        left, done = cleanup_e2e(ns, made)                         # a signal now only sets the flag: never cut
        for s, h in old.items():
            signal.signal(s, h)
        detail = ("left: " + ", ".join(left)) if left else \
            "nothing left (checked: users, devices, netns, interfaces, files)"
        if done:
            detail = "removed: %s; %s" % (", ".join(done), detail)
        out.append(check("e2e.cleanup", "E2E", "Cleanup (netns, iface, user, files)", FAIL if left else PASS, detail))
        if ctx.get("unit_rows"):
            _, show, _ = sh(["systemctl", "show", "-p", UNIT_PROPS] + [r["Id"] for r in ctx["unit_rows"]])
            moved = restarted(ctx["unit_rows"], parse_systemctl_show(show))
            out.append(check("e2e.restarts", "E2E", "No service restarted meanwhile", WARN if moved else PASS,
                             ("restarted or down since the node check: %s" % ", ".join(moved)) if moved else
                             "%d active units kept running through the temp user" % len(ctx["unit_rows"])))
        ctx["timing"]["e2e"] = round(time.time() - t0, 1)
    return out


def cleanup_e2e(ns, made):
    """Undo check 4 and check it for real → ([what is left], [what was removed]). The temp user is found by its id AND
    by this run's exact name (``user add`` may have written it without answering: a timeout, a mixed output), and
    every list is read again afterwards: users, devices, netns, interfaces, files. A product call left running is
    waited for first (``CLI_GRACE``) — never killed."""
    done, left = [], []
    settle_inflight(CLI_GRACE)
    if sh(["ip", "netns", "del", ns])[0] == 0:
        done.append("netns")
    if sh(["ip", "link", "del", ns])[0] == 0:
        done.append("interface")
    etc = os.path.join(NETNS_ETC, ns)
    shutil.rmtree(etc, ignore_errors=True)
    if made.get("tmp"):
        shutil.rmtree(made["tmp"], ignore_errors=True)
    for u in [u for u in _users_json() or [] if _is_temp_user(u, made) and u.get("id")]:
        sh(["kaskadctl", "gw", "user", "del", str(u["id"]), "--force", "--json"], timeout=120)
        done.append("temp user" if made.get("uid") else "temp user (found by its name: «user add» gave no id)")
    _, nsl, _ = sh(["ip", "netns", "list"])
    if any(line.split() and line.split()[0] == ns for line in nsl.splitlines()):
        left.append("netns")
    if sh(["ip", "link", "show", ns])[0] == 0:
        left.append("interface")
    if os.path.exists(etc):
        left.append("/etc/netns entry")
    if made.get("tmp") and os.path.exists(made["tmp"]):
        left.append("temp dir")
    users = _users_json()
    if users is None:
        left.append("user (list unreadable)")
    elif any(_is_temp_user(u, made) for u in users):
        left.append("temp user")
    devs = _devices_json()
    if devs is None:
        left.append("device (list unreadable)")
    elif any(_is_temp_device(d, made) for d in devs):
        left.append("temp device")
    running = settle_inflight(0)
    if running:
        left.append("product command still running (%s)" % ", ".join(running))
    return left, done


def main(argv=None):
    ap = argparse.ArgumentParser(description="goKaskad K-3 live smoke — node side")
    ap.add_argument("--lib", default="/opt/kaskad/lib/current")
    ap.add_argument("--e2e", action="store_true")
    ap.add_argument("--deadline", type=float, default=75.0, help="seconds the e2e part may take before it is undone")
    ap.add_argument("--budget", type=float, default=0.0,
                    help="seconds this whole part may take (the outer timeout): the e2e part ends %d s before it, "
                         "for its cleanup" % CLEANUP_RESERVE)
    a = ap.parse_args(argv)
    t0 = time.time()
    for s in STOP_SIGNALS:                      # from the start: a signal only sets the stop flag (B1, B7)
        signal.signal(s, _on_signal)
    sys.dont_write_bytecode = True
    sys.path.insert(0, a.lib)
    ctx = {"sensitive": set(), "timing": {}, "tmp": None}
    checks = []
    for fn in (node_checks, exit_checks, key_checks):
        if stop_reason():
            checks.append(check("tool.%s" % fn.__name__, "Tool", fn.__name__, SKIP,
                                "stopped (%s) before this part" % stop_reason()))
            continue
        try:
            checks += fn(ctx)
        except Exception as e:                                     # noqa: BLE001 — one part never hides the others
            checks.append(check("tool.%s" % fn.__name__, "Tool", fn.__name__, FAIL,
                                "%s: %s" % (type(e).__name__, str(e)[:200])))
    room = a.deadline
    if a.budget:
        room = min(room, a.budget - (time.time() - t0) - CLEANUP_RESERVE)
    if not a.e2e:
        checks.append(check("e2e.key", "E2E", "Temp key through an exit", SKIP, "--no-e2e"))
    elif stop_reason():
        checks.append(check("e2e.key", "E2E", "Temp key through an exit", SKIP,
                            "stopped (%s) before the end-to-end part: nothing written" % stop_reason()))
    elif room < E2E_MIN:
        checks.append(check("e2e.key", "E2E", "Temp key through an exit", SKIP,
                            "%.0f s of the %.0f s budget used: too little left for the end-to-end part and its "
                            "cleanup" % (time.time() - t0, a.budget)))
    else:
        checks += e2e_checks(ctx, room)
    try:
        ctx["sensitive"] |= node_ips()
    except Exception:                                              # noqa: BLE001
        pass
    for path in ("/etc/kaskad/config", "/etc/kaskad/setup.json"):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                ctx["sensitive"] |= collect_sensitive(f.read())
        except OSError:
            pass
    keep = [ctx.get("version")] if ctx.get("version") else []
    doc = {"checks": checks, "facts": {"version": ctx.get("version"), "users": ctx.get("users"),
                                       "sub_users": ctx.get("sub_users") or [],
                                       "timing": ctx["timing"], "node_seconds": round(time.time() - t0, 1)}}
    try:
        sys.stdout.write(json.dumps(mask_all(doc, ctx["sensitive"], keep), ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except OSError:                                                # the SSH link is gone: the cleanup is done anyway
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
