"""Kaskad's own list of torrent trackers and torrent sites (TORRENT-2) — merged into the category ``torrent`` of the
switch «Торрент-трекеры и раздачи» (``gateway.rules.block_torrent``), the same names dnsmasq answers NXDOMAIN for (the
kernel paths: their DNS goes only to the gateway while the switch is on, gw/net.py ``dns_match``) and xray blocks by name
(``domain:``, which takes the subdomains too, as ``address=/name/`` of dnsmasq does). TORRENT-1 left the trackers that
RoscomVPN's category does not know: an encrypted exchange (MSE) with peers found through them went on.

    BUNDLED        curated here (trusted, shipped — unlike the lists of RoscomVPN): torrent sites and their announce
                   hosts (rutracker with t-ru.org and its bt*.t-ru.org, rutor, nnm-club, kinozal, The Pirate Bay, 1337x,
                   RARBG mirrors, YTS, TorrentGalaxy, nyaa, EZTV, LimeTorrents, TorLock…), the official trackers of the
                   distributions, well-known open trackers and the routers of DHT. Works offline, from the first apply.
    downloaded     ngosang/trackerslist ``trackers_all.txt`` (names) and ``trackers_all_ip.txt`` (the same trackers by
                   address — ``trackers_all.txt`` itself holds no address) with every ``rules update`` (the timer: daily):
                   HTTPS from raw.githubusercontent.com, jsDelivr the mirror of the same repository. UNTRUSTED: parsed
                   strictly (``parse``), capped, a list with fewer than MIN_VALID trackers refused; the last good copy
                   of each file stays (``<rules dir>/trackers/``, gone with ``gw purge``).

What a downloaded list may NOT do (it only adds blocks, and as little as it can):
  * a name: a plain DNS name of 2+ labels with a TLD of letters — never an address of another form, a userinfo, a
    single label; never a name of PROTECT_TREE (our sources, big platforms — nor their parents, nor their subdomains),
    never a bare suffix of PROTECT_SUFFIX (dynamic DNS, ``co.uk``-like: its subdomains may be trackers); never one that
    equals or is a parent of a name of the groups «always through the exit» and «directly» (``block_names``);
  * an address: only a global unicast one (no private, loopback, CGNAT, multicast, reserved) and only WITH ITS PORT —
    the gateway drops ``address . port`` (tcp and udp), never the whole address (``rules.apply.nft_tracker_ip_rules``).
"""

import hashlib
import ipaddress
import os
import re

from .. import util
from . import lists, source, store

DIR = "trackers"
FILES = (
    ("trackers_all.txt", ("https://raw.githubusercontent.com/ngosang/trackerslist/master/trackers_all.txt",
                          "https://cdn.jsdelivr.net/gh/ngosang/trackerslist@master/trackers_all.txt")),
    ("trackers_all_ip.txt", ("https://raw.githubusercontent.com/ngosang/trackerslist/master/trackers_all_ip.txt",
                             "https://cdn.jsdelivr.net/gh/ngosang/trackerslist@master/trackers_all_ip.txt")),
)
MAX_BYTES = 256 << 10               # one file (today ~3 KB); more — refused while reading (source.Http)
MAX_LINES = 20000
MAX_HOSTS = 2000                    # names of all downloaded files together; the rest counted, not taken
MAX_IPS = 1000                      # address . port pairs per family
MIN_VALID = 5                       # trackers in a fresh file below this — a broken list, the stored one stays
DEFAULT_PORT = {"http": 80, "ws": 80, "https": 443, "wss": 443}
_URL = re.compile(r"^(udp|http|https|ws|wss)://([^/?#\s@]+)(?:[/?#][\x21-\x7e]*)?$")
_HOST_PORT = re.compile(r"^([^:\[\]]+)(?::(\d{1,5}))?$")
_HOST6_PORT = re.compile(r"^\[([0-9A-Fa-f:.]+)\](?::(\d{1,5}))?$")
_TLD = re.compile(r"^[a-z]{2,63}$")

# the torrent sites and their announce hosts, official and open trackers, the routers of DHT; ``address=/name/`` and
# ``domain:name`` take every subdomain (t-ru.org: bt.t-ru.org, bt2…bt5.t-ru.org, retracker of rutracker)
BUNDLED = (
    # rutracker and its announce hosts, rutor, nnm-club, kinozal and other Russian trackers
    "rutracker.org", "rutracker.net", "rutracker.nl", "rutracker.cc", "t-ru.org",
    "rutor.info", "rutor.is", "rutor.org",
    "nnmclub.to", "nnm-club.me", "nnm-club.to", "nnm-club.name", "nnm-club.ws", "nnm-club.cc", "nnm-club.info",
    "kinozal.tv", "kinozal.me", "kinozal.guru",
    "rustorka.com", "tapochek.net", "megapeer.vip", "megapeer.org", "booktracker.org", "pornolab.net",
    "riperam.org", "fast-torrent.ru", "x-torrents.org", "bigfangroup.org",
    # The Pirate Bay, 1337x, RARBG and its mirrors, YTS, TorrentGalaxy, nyaa, EZTV, LimeTorrents, TorLock and others
    "thepiratebay.org", "thepiratebay10.org", "thepiratebay7.com", "tpb.party", "apibay.org",
    "1337x.to", "1337x.st", "1337x.ws", "1337x.eu", "1337x.se", "1337x.is", "1337x.gd", "x1337x.ws", "x1337x.eu",
    "x1337x.se", "1337xx.to", "1377x.to",
    "rarbg.to", "rarbgprx.org", "rarbgproxied.org", "therarbg.com", "therarbg.to", "rargb.to",
    "yts.mx", "yts.am", "yts.lt", "yts.ag",
    "torrentgalaxy.to", "torrentgalaxy.mx", "tgx.rs", "tgx.sb",
    "nyaa.si", "nyaa.land", "nyaa.tracker.wf",
    "eztv.re", "eztv.io", "eztv.wf", "eztv.tf", "eztv.ag", "eztvx.to",
    "limetorrents.lol", "limetorrents.info", "limetorrents.pro",
    "torlock.com", "torlock2.com",
    "torrentz2.eu", "magnetdl.com", "bitsearch.to", "solidtorrents.to", "torrentdownloads.pro", "torrentdownload.info",
    "idope.se", "glodls.to", "btdig.com", "torrentfunk.com", "zooqle.com", "kickasstorrents.to", "katcr.to",
    "anidex.info", "tokyotosho.info", "acgnx.se", "dmhy.org", "torrentproject2.com", "arenabg.com",
    "academictorrents.com", "linuxtracker.org", "fosstorrents.com",
    # the official trackers of the distributions and of the Internet Archive (a tracker is a tracker)
    "torrent.ubuntu.com", "torrent.fedoraproject.org", "bttracker.debian.org", "bt1.archive.org", "bt2.archive.org",
    # open trackers
    "opentrackr.org", "tracker.opentrackr.com", "openbittorrent.com", "stealth.si", "tracker.torrent.eu.org",
    "exodus.desync.com", "open.demonii.com", "tracker.tiny-vps.com", "explodie.org", "tracker.leechers-paradise.org",
    "tracker.coppersurfer.tk", "tracker.internetwarriors.net", "tracker.cyberia.is", "tracker.pirateparty.gr",
    "tracker.dler.org", "tracker2.dler.org", "tracker.dler.com", "open.tracker.cl", "tracker.moeking.me",
    "ipv4.tracker.harry.lu", "tracker.zerobytes.xyz", "tracker.publicbt.com", "tracker.istole.it", "tracker.ccc.de",
    "tracker.qu.ax", "tracker.bittor.pw", "tracker.tryhackx.org", "tracker.gbitt.info", "tracker-udp.gbitt.info",
    "tracker.files.fm", "tracker.filemail.com", "open.acgnxtracker.com", "tracker.birkenwald.de", "tracker.dump.cl",
    "newtrackon.com", "retracker.local",
    # the routers of DHT (the first nodes of a client with an empty table)
    "router.bittorrent.com", "router.utorrent.com", "router.bitcomet.com", "dht.transmissionbt.com",
    "dht.libtorrent.org", "dht.aelitis.com",
)

# a downloaded name may be none of these, nor their parent, nor their subdomain: the sources of the lists and of
# Kaskad, big platforms — a broken or hostile list must not cut them
PROTECT_TREE = (
    "github.com", "githubusercontent.com", "github.io", "jsdelivr.net", "google.com", "googleapis.com",
    "gstatic.com", "youtube.com", "googlevideo.com", "cloudflare.com", "cloudflare-dns.com", "apple.com",
    "icloud.com", "microsoft.com", "windows.com", "windowsupdate.com", "live.com", "amazonaws.com", "amazon.com",
    "telegram.org", "t.me", "whatsapp.com", "whatsapp.net", "yandex.ru", "yandex.net", "ya.ru", "vk.com",
    "mail.ru", "ubuntu.com", "debian.org", "archive.org", "letsencrypt.org", "anten-ka.com",
)
# a downloaded name may not be one of these itself (its subdomains are someone's hosts: tr.example.duckdns.org)
PROTECT_SUFFIX = (
    "duckdns.org", "ddns.net", "no-ip.org", "no-ip.com", "no-ip.biz", "hopto.org", "zapto.org", "sytes.net",
    "dynu.net", "dynu.com", "afraid.org", "mooo.com", "eu.org", "ip-dynamic.org", "myftp.org", "serveftp.com",
    "freemyip.com", "dedyn.io", "ngrok.io", "ngrok-free.app", "herokuapp.com", "appspot.com", "pages.dev",
    "workers.dev", "netlify.app", "vercel.app", "azurewebsites.net", "cloudfront.net",
)
_SLD = ("ac", "co", "com", "edu", "gov", "go", "ne", "net", "or", "org", "mil", "nom", "ltd", "plc", "sch", "spb", "msk")


def _suffixes(name):
    parts = name.split(".")
    return [".".join(parts[i:]) for i in range(len(parts))]


def _under(name, tree):
    """``name`` equals a name of ``tree`` or lies under one."""
    return any(s in tree for s in _suffixes(name))


_TREE = frozenset(PROTECT_TREE)
_TREE_COVER = frozenset(s for n in PROTECT_TREE for s in _suffixes(n))          # the names and all their parents
_SUFFIX = frozenset(PROTECT_SUFFIX)


def protected(name):
    """A downloaded name that must not be blocked (module notes)."""
    if name in _TREE_COVER or _under(name, _TREE) or name in _SUFFIX:
        return True
    parts = name.split(".")
    return len(parts) == 2 and parts[0] in _SLD                                    # co.uk, com.ru, spb.ru


def _host_name(host):
    """A downloaded host -> a plain DNS name (lower-case) or None: 2+ labels, the TLD of letters, not protected."""
    name = lists.norm_domain(host)
    if name is None or "." not in name:
        return None
    if not _TLD.match(name.rsplit(".", 1)[1]):
        return None
    return name


_NAT64 = (ipaddress.IPv6Network("64:ff9b::/96"), ipaddress.IPv6Network("64:ff9b:1::/48"))


def _addr(text, v6):
    try:
        a = ipaddress.IPv6Address(text) if v6 else ipaddress.IPv4Address(text)
    except ValueError:
        return None
    if not a.is_global or a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local or a.is_private:
        return None
    if v6 and (a.ipv4_mapped is not None or any(a in n for n in _NAT64)):
        return None
    return a


def parse(data):
    """A downloaded list (bytes; one announce URL per line, ``#`` comments and empty lines skipped) -> {"hosts":
    sorted names, "ip4": sorted [(address, port)], "ip6": sorted [(address, port)], "valid": n, "bad": n,
    "protected": n, "over": n}. Raises ValueError when it is no list at all: more than MAX_BYTES, not UTF-8, more
    than MAX_LINES lines. Anything else wrong is one line, counted in ``bad``."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("trackers: more than %d bytes" % MAX_BYTES)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("trackers: not UTF-8")
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise ValueError("trackers: more than %d lines" % MAX_LINES)
    hosts, ip4, ip6 = set(), set(), set()
    rec = {"valid": 0, "bad": 0, "protected": 0, "over": 0}
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        m = _URL.match(s)
        if not m:
            rec["bad"] += 1
            continue
        scheme, auth = m.group(1), m.group(2)
        hp = _HOST6_PORT.match(auth) or _HOST_PORT.match(auth)
        if not hp:
            rec["bad"] += 1
            continue
        host, port = hp.group(1), hp.group(2)
        if port is None:
            port = DEFAULT_PORT.get(scheme)
        if port is None or not 1 <= int(port) <= 65535:
            rec["bad"] += 1
            continue
        port = int(port)
        v6 = auth.startswith("[")
        if v6 or re.match(r"^[0-9.]+$", host):
            a = _addr(host, v6)
            if a is None:
                rec["bad"] += 1
                continue
            bucket = ip6 if v6 else ip4
            if (str(a), port) not in bucket and len(bucket) >= MAX_IPS:
                rec["over"] += 1
                continue
            bucket.add((str(a), port))
            rec["valid"] += 1
            continue
        name = _host_name(host)
        if name is None:
            rec["bad"] += 1
            continue
        if protected(name):
            rec["protected"] += 1
            continue
        if name not in hosts and len(hosts) >= MAX_HOSTS:
            rec["over"] += 1
            continue
        hosts.add(name)
        rec["valid"] += 1
    key = lambda p: (ipaddress.ip_address(p[0]), p[1])
    rec.update(hosts=sorted(hosts), ip4=sorted(ip4, key=key), ip6=sorted(ip6, key=key))
    return rec


# ── the stored copies ──────────────────────────────────────────────────────

def path(name):
    return os.path.join(store.root(), DIR, name)


def version():
    """What is stored now (for the memos of the callers): ((file, mtime_ns, size), …)."""
    out = []
    for name, _ in FILES:
        try:
            s = os.stat(path(name))
            out.append((name, s.st_mtime_ns, s.st_size))
        except OSError:
            out.append((name, None, None))
    return tuple(out)


_memo = {}


def load():
    """The stored files merged: {"hosts", "ip4", "ip6"} (each parsed again — a hand edit is untrusted too); a file
    missing or broken counts as empty. Cached by ``version()``."""
    ver = version()
    hit = _memo.get(ver)
    if hit is not None:
        return hit
    hosts, ip4, ip6 = set(), set(), set()
    for name, _ in FILES:
        try:
            with open(path(name), "rb") as f:
                doc = parse(f.read(MAX_BYTES + 1))
        except (OSError, ValueError):
            continue
        hosts.update(doc["hosts"])
        ip4.update(doc["ip4"])
        ip6.update(doc["ip6"])
    key = lambda p: (ipaddress.ip_address(p[0]), p[1])
    hit = {"hosts": sorted(hosts)[:MAX_HOSTS], "ip4": sorted(ip4, key=key)[:MAX_IPS],
           "ip6": sorted(ip6, key=key)[:MAX_IPS]}
    _memo.clear()
    _memo[ver] = hit
    return hit


def ip_ports(family="ip"):
    """[(address, port)] of the stored lists — ``ip`` (IPv4) or ``ip6``."""
    return list(load()["ip4" if family == "ip" else "ip6"])


def _cover(cats):
    """Every name of the groups «always through the exit» and «directly» and every parent of them."""
    names = list(lists.FORCE_EXTRA)
    for code in lists.FORCE + lists.DIRECT:
        names.extend(((cats or {}).get(code) or {}).get("domains") or [])
    return frozenset(s for n in names for s in _suffixes(n))


_names_memo = {}


def block_names(cats=None):
    """The names to block: BUNDLED and the downloaded ones — but not a downloaded name that equals or is a parent of
    a name «always through the exit» / «directly» of ``cats`` (the categories of the stored geosite; None — none).
    Kept while the stored files and ``cats`` are the same: the memo holds ``cats`` itself (its id is never reused
    while it is held) — xray renders ask on every round of the collector."""
    ver = version()
    if _names_memo.get("ver") == ver and _names_memo.get("cats") is cats:
        return _names_memo["names"]
    hosts = load()["hosts"]
    names = set(BUNDLED)
    if hosts:
        cover = _cover(cats)
        names.update(n for n in hosts if n not in cover)
    _names_memo.clear()
    _names_memo.update(ver=ver, cats=cats, names=sorted(names))
    return _names_memo["names"]


# ── the download (``rules update``) ─────────────────────────────────────────

def fetch(urls, http=None):
    """The first good copy of one file from ``urls`` -> (bytes, parsed). Raises source.SourceError naming what every
    source answered. Only HTTPS, also after the redirects; the size is capped while reading."""
    http = http or source.Http()
    errors = []
    for url in urls:
        name = url.split("/")[2]
        try:
            got = http.get(url, MAX_BYTES)
            final = str(got.get("url") or url)
            if not final.startswith("https://"):
                raise util.err(source.FetchError, "rules.trackers.not_https")
            data = got["data"]
            doc = parse(data)
            if doc["valid"] < MIN_VALID:
                raise util.err(source.FetchError, "rules.trackers.too_few", n=doc["valid"], min=MIN_VALID)
            return data, doc
        except source.FetchError as e:
            errors.append(util.msg("rules.fetch.src", source=name, error=e))
        except ValueError as e:
            errors.append(util.msg("rules.fetch.bad_list", source=name, error=str(e)[:120]))
    raise source._kept(source.SourceError, errors)


def update(http=None):
    """Every file of FILES: download, check, store when it differs (atomic, 0644). Never raises: {"changed": bool,
    "warnings": [kept messages], "hosts": n, "ip4": n, "ip6": n} — the counts of what is stored after it."""
    out = {"changed": False, "warnings": []}
    for name, urls in FILES:
        try:
            data, _ = fetch(urls, http)
        except source.SourceError as e:
            out["warnings"].append(util.msg("rules.update.trackers_failed", file=name, error=e))
            continue
        dst = path(name)
        try:
            with open(dst, "rb") as f:
                same = hashlib.sha256(f.read(MAX_BYTES + 1)).digest() == hashlib.sha256(data).digest()
        except OSError:
            same = False
        if same:
            continue
        try:
            util.ensure_dir(os.path.dirname(dst), 0o755)
            util.atomic_write(dst, data, 0o644)
            out["changed"] = True
        except OSError as e:
            out["warnings"].append(util.msg("rules.update.trackers_failed", file=name, error=str(e)[:120]))
    doc = load()
    out.update(hosts=len(doc["hosts"]), ip4=len(doc["ip4"]), ip6=len(doc["ip6"]))
    return out
