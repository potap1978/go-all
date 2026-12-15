"""Server labels. Manual choice > confirmed VPS location > RIPE. Independent of routing policy."""
import contextlib
import http.client
import ipaddress
import json
import os
import re
import socket
import sqlite3
import threading
import time

from .. import paths, state, util
from ..bench.share import ISO

TTL = 24 * 3600
RETRY = 15 * 60
INTERVAL = 120
LOOKUP = "ripe-rdap"


def cache_path():
    return os.path.join(paths.run_dir(), "ripe-countries.json")


def labels_path():
    return os.path.join(paths.panel_dir(), "server-countries.json")


def _read(path):
    try:
        data = json.loads(util.read_text(path) or "{}")
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def _valid(code):
    return isinstance(code, str) and code in ISO


def labels():
    """No IP addresses leave this cache via a UI response. Never block rendering on the network."""
    doc = _read(cache_path())
    now = time.time()
    codes = {}
    for key, row in doc.items():
        if (re.fullmatch(r"k3|n-[0-9a-f]{8}|e-[0-9a-f]{10}(?:-[0-9]{1,4})?", key)
                and isinstance(row, dict) and _valid(row.get("cc"))
                and (row.get("provider") or row.get("lookup") == LOOKUP)
                and type(row.get("until")) in (float, int) and now < row["until"] <= now + TTL):
            codes[key] = {"code": row["cc"], "source": "provider" if row.get("provider") else "ripe"}
    for key, code in _read(labels_path()).items():
        if _valid(code) and re.fullmatch(r"k3|n-[0-9a-f]{8}|e-[0-9a-f]{10}(?:-[0-9]{1,4})?", key):
            codes[key] = {"code": code, "source": "manual"}
    for key, row in doc.items():
        if (isinstance(row, dict) and isinstance(row.get("node"), str) and row["node"] in codes
                and codes.get(key, {}).get("source") != "manual"):
            codes[key] = dict(codes[row["node"]], node=row["node"])
    return codes


def countries():
    return {key: v["code"] for key, v in labels().items()}


def set_label(target, code):
    from . import exits
    from .nodes import store
    if not isinstance(target, str) or (code != "" and not _valid(code)):
        raise ValueError("country")
    with state.locked():
        nodes = store.load()["nodes"] if store.exists() else []
        ids = {n["id"] for n in nodes}
        owners = {e["id"]: n["id"] for n in nodes for e in n.get("exits") or []
                  if isinstance(e, dict) and e.get("id")}
        target = owners.get(target, target)
        if target != "k3" and target not in ids and not (
                target.startswith("e-") and any(eid == target for eid, _, _ in exits.all_line_ids())):
            raise ValueError("target")
        data = _read(labels_path())
        # A legacy key may have no managed owner. Reuse only the collector's
        # unambiguous display association, never change the key or its ownership.
        if target.startswith("e-") and not _valid(data.get(target)):
            entry = _read(cache_path()).get(target)
            if isinstance(entry, dict) and isinstance(entry.get("node"), str) and entry["node"] in ids:
                target = entry["node"]
        if code:
            data[target] = code
        else:
            data.pop(target, None)
        util.atomic_write(labels_path(), util.json_text(data), 0o600)
        return target


def _quote_country(quote):
    from ..exit_providers import exit_plan
    if not isinstance(quote, dict):
        return ""
    code = quote.get("country_code")
    if _valid(code):
        return code
    label = quote.get("label")
    if not isinstance(label, str):
        return ""
    # GB following a number is capacity. A plan's RAM must never imply the UK.
    label = re.sub(r"(?i)\d\s*gb\b", " ", label)
    codes = {r[:2].upper() for r in exit_plan._LOCATIONS if exit_plan._location(r[:2], label)}
    return codes.pop() if len(codes) == 1 else ""


def _provider_labels():
    """Only a completed order linked to this node. Never infer from requested search criteria."""
    from ..exit_providers import control
    if not os.path.isfile(control._path()):
        return {}
    result = {}
    try:
        with contextlib.closing(sqlite3.connect("file:" + control._path() + "?mode=ro", uri=True, timeout=1)) as db:
            for raw, in db.execute("SELECT doc FROM pilot ORDER BY rowid DESC"):
                job = json.loads(raw)
                nid = job.get("node_id")
                if not nid or nid in result or job.get("code") != "linked" or not job.get("_approved"):
                    continue
                code = _quote_country(job.get("quote"))
                if _valid(code):
                    result[nid] = code
    except (sqlite3.Error, ValueError, AttributeError, TypeError):
        pass
    return result


def badge(code):
    if not _valid(code):
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code) + " " + code


def _public(value):
    try:
        ip = ipaddress.ip_address(value)
        return str(ip) if ip.is_global and not ip.is_multicast and not ip.is_reserved and "%" not in str(ip) else ""
    except ValueError:
        return ""


def _address(host):
    from . import exits
    host = exits.host_only(host)
    if not host:
        return ""
    try:
        return _public(ipaddress.ip_address(host))
    except ValueError:
        pass
    if "." not in host or not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}", host):
        return ""
    try:
        options = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        addresses = {_public(item[4][0]) for item in options} - {""}
        preferred = {a for a in addresses if ":" not in a} or addresses
        return next(iter(preferred)) if len(preferred) == 1 else ""
    except (OSError, UnicodeError):
        return ""


def _rdap_country(doc, ip):
    """Only the covering IP network. Never use the address of a contact or organisation."""
    if not isinstance(doc, dict) or doc.get("objectClassName") != "ip network":
        return ""
    code = doc.get("country")
    if not _valid(code):
        return ""
    try:
        first = ipaddress.ip_address(doc.get("startAddress"))
        last = ipaddress.ip_address(doc.get("endAddress"))
        return code if first <= ipaddress.ip_address(ip) <= last else ""
    except (ValueError, TypeError):
        return ""


def _lookup(ip):
    ip = _public(ip)
    if not ip:
        return ""
    # Query the address itself. A parent allocation's country is not a fallback for a missing assignment.
    # Fixed RIPE endpoint only. No redirects, RDAP links or external geofeeds.
    conn = http.client.HTTPSConnection("rdap.db.ripe.net", timeout=8)
    try:
        conn.request("GET", "/ip/" + ip,
                     headers={"Accept": "application/rdap+json, application/json", "User-Agent": "Kaskad/3 RIPE"})
        response = conn.getresponse()
        if response.status == 200:
            return _rdap_country(json.loads(response.read(65536)), ip)
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return ""


def _server_ip():
    """Use the machine's local address inventory, never the panel's domain or its CDN."""
    from . import addresses, exits, mip
    machine = addresses.load_cache() or {}
    v4 = mip.view(machine) or {}
    public = {ip: local for ip, local in v4.get("pub", {}).items() if _public(ip)}
    v6 = {_public(row.get("ip")) for row in machine.get("addresses6") or []
          if isinstance(row, dict) and not row.get("deprecated")} - {""}
    literal = _public(exits.host_only((state.load().get("gateway") or {}).get("host")))
    if literal and ((not public and not v6) or literal in public or literal in v6):
        return literal
    preferred = {ip for ip, local in public.items() if local == v4.get("src")} or set(public)
    if len(preferred) == 1:
        return preferred.pop()
    src6 = _public((machine.get("route6") or {}).get("src"))
    if src6 in v6:
        return src6
    return v6.pop() if len(v6) == 1 else ""


def _inventory():
    from . import exits
    from .nodes import store
    addresses = {}
    resolved = {}

    def resolve(host):
        if host and host not in resolved:
            resolved[host] = _address(host)
        return resolved.get(host, "")

    addresses["k3"] = _server_ip()
    linked, by_ip, owners = {}, {}, {}
    for node in store.load()["nodes"] if store.exists() else []:
        ip = _public(node.get("addr4")) or _public(node.get("addr6")) or resolve(node.get("host"))
        addresses[node["id"]] = ip
        if ip:
            by_ip.setdefault(ip, set()).add(node["id"])
        for item in node.get("exits") or []:
            if isinstance(item, dict) and item.get("id"):
                linked.setdefault(item["id"], node["id"])
    for row in exits.pool(roles=exits.ROLES):
        eid = row["id"]
        if eid in linked:
            owners[eid] = linked[eid]
            continue
        ip = resolve(exits.host_only(row.get("host")))
        matches = by_ip.get(ip, set())
        if len(matches) == 1 and ip != addresses["k3"]:
            owners[eid] = next(iter(matches))
        else:
            addresses[eid] = ip
    return addresses, owners


def refresh():
    old, now = _read(cache_path()), time.time()
    failed = set()
    cache = {}
    for row in old.values():
        if not isinstance(row, dict) or row.get("lookup") != LOOKUP or not _public(row.get("ip")):
            continue
        if not row.get("cc"):
            failed.add(row["ip"])
        if type(row.get("until")) in (int, float) and now < row["until"] <= now + TTL:
            cache[row["ip"]] = row
    hosts, owners = _inventory()
    providers = _provider_labels()
    result = {k: {"node": nid} for k, nid in owners.items()}
    for key, ip in hosts.items():
        if key in providers:
            row = old.get(key) or {}
            result[key] = (row if isinstance(row, dict) and row.get("cc") == providers[key] and
                           row.get("provider") and isinstance(row.get("until"), (int, float))
                           and now + 3600 < row["until"] <= now + TTL else
                           dict(cc=providers[key], provider=True, until=now + TTL))
        elif ip in cache:
            result[key] = cache[ip]
    manual = _read(labels_path())
    missing = list(dict.fromkeys(ip for k, ip in hosts.items() if ip and k not in result and not _valid(manual.get(k))))
    for ip in missing[:12]:
        code = _lookup(ip)
        delay = RETRY if ip in failed else INTERVAL
        cache[ip] = dict(ip=ip, cc=code, lookup=LOOKUP, until=now + (TTL if code else delay))
    if missing:
        result.update({k: cache[ip] for k, ip in hosts.items() if k not in result and ip in cache})
    if result != old:
        util.atomic_write(cache_path(), util.json_text(result), 0o600)


def start():
    """One low priority worker per collector, no external requests from fixtures."""
    if paths.root():
        return

    def worker():
        while True:
            try:
                refresh()
            except Exception:  # A bad pool or a missing runtime directory must not stop future updates.
                pass
            time.sleep(INTERVAL)

    threading.Thread(target=worker, name="ripe-countries", daemon=True).start()
