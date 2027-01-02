"""The groups of the rules (docs/k3/SPEC-wave3.md §2, as the DEFAULT profile of RoscomVPN) — checked in this
order: block -> always through the exit -> Russia directly -> the route of the device.

    block      category-ads, win-spy (switch «Блокировать рекламу», on by default); torrent — its own switch,
               off by default (then torrents follow the route of the device)
    force      youtube, telegram, github, google-play, twitch-ads, category-geoblock-ru, google-deepmind —
               sites that cut Russian addresses themselves: through the exit even when they resolve to a Russian
               address (a cache of YouTube inside a Russian ISP)
    direct     geoip ``direct`` (most of it: Russian networks, ~35.6 k CIDR -> ~15 k ranges) and the domains of
               private, category-ru, whitelist, apple, microsoft, epicgames, riot, steam, escapefromtarkov,
               twitch, pinterest, faceit

Domains for dnsmasq: ``domain:`` and ``full:`` entries (dnsmasq cannot say «this name only»: ``full:`` also
takes its subdomains — harmless here); ``keyword:`` and ``regexp:`` cannot be said at all — dropped for the
kernel path and counted (xray uses them from the file). A name that is not a plain DNS name (letters, digits,
``-``, ``_``, dots) is dropped too: nothing unvalidated reaches dnsmasq.conf.

Order without surprises: a domain of a later group that equals a domain of an earlier group, or lies under one,
is dropped (``ads.example`` blocked -> ``x.ads.example`` is not «direct»); inside a group a name under another
name of the same group is redundant and dropped. Then dnsmasq's «the longest suffix wins» gives exactly the
order above, and xray (rules in this order, first match wins) agrees with it.

IPv4 ranges for the kernel: CIDRs merged into maximal ranges (``a.b.c.d/n`` when a range is exactly a prefix,
else ``a.b.c.d-e.f.g.h``), IPv6 dropped (the gateway carries IPv4 only) and counted, prefixes shorter than
/8 dropped (no country is a /7: such an entry is a broken list, not «everything directly»).

IPv6 networks for the kernel (V6T, k3/handoff/SPEC-V6T-2026-11-02.md Р-5: gw_ru6 of ``ip6 kaskad6``) — only through
``check6``: a prefix shorter than /19, anything outside 2000::/3, a network that meets the prefix of V6T or gw_priv6
— dropped and counted (a downloaded ``::/0`` or ``2000::/3`` would send all IPv6 directly past the exit).
"""

import ipaddress
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request

from ..i18n import tr

GEOIP_DIRECT = "direct"
BLOCK_ADS = ("category-ads", "win-spy")
# Never false-block rutracker.org (or its subdomains) under ad-blocking when torrent blocking is OFF.
BLOCK_ADS_EXCLUDE = ("rutracker.org",)
BLOCK_TORRENT = ("torrent",)
FORCE = ("youtube", "telegram", "github", "google-play", "twitch-ads", "category-geoblock-ru", "google-deepmind")
DIRECT = ("private", "category-ru", "whitelist", "apple", "microsoft", "epicgames", "riot", "steam",
          "escapefromtarkov", "twitch", "pinterest", "faceit")
# Зарубежные сайты проверки адреса — всегда через выход: при «Россия напрямую» они иначе показывают адрес узла,
# и человек решает, что VPN не работает (стенд T-G1, C2-1). Российские (2ip.ru, yandex.ru/internet) идут
# напрямую по замыслу профиля — так и пишет экран «Правила».
FORCE_EXTRA = ("ifconfig.me", "ifconfig.co", "ipify.org", "icanhazip.com", "checkip.amazonaws.com", "ip.sb",
               "ipapi.is", "ipinfo.io", "ip-api.com", "myip.com", "whatismyipaddress.com", "browserleaks.com",
               "whoer.net", "dnsleaktest.com")
CATEGORIES = BLOCK_ADS + BLOCK_TORRENT + FORCE + DIRECT
MIN_PREFIX4 = 8
_LABEL = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
_DOMAIN = re.compile(r"^(?=.{1,253}$)%s(?:\.%s)*$" % (_LABEL, _LABEL))


# ── IPv4 ranges ────────────────────────────────────────────────────────────

def merge(nets, min_prefix=MIN_PREFIX4):
    """[(network int, prefix)] of IPv4 -> (sorted maximal ranges [(start, end)], dropped too-wide count)."""
    spans = []
    wide = 0
    for net, prefix in nets:
        if prefix < min_prefix:
            wide += 1
            continue
        size = 1 << (32 - prefix)
        start = net & ~(size - 1) & 0xFFFFFFFF
        spans.append((start, start + size - 1))
    spans.sort()
    out = []
    for start, end in spans:
        if out and start <= out[-1][1] + 1:
            if end > out[-1][1]:
                out[-1][1] = end
        else:
            out.append([start, end])
    return [(a, b) for a, b in out], wide


def _ip(n):
    return str(ipaddress.IPv4Address(n))


def range_text(start, end):
    """``a.b.c.d/n`` when the range is exactly one prefix (as nft prints it), else ``a.b.c.d-e.f.g.h``."""
    size = end - start + 1
    if size > 0 and size & (size - 1) == 0 and start % size == 0:
        return "%s/%d" % (_ip(start), 32 - (size.bit_length() - 1))
    return "%s-%s" % (_ip(start), _ip(end))


def ranges_text(ranges):
    return [range_text(a, b) for a, b in ranges]


def parse_range(text):
    """``a.b.c.d/n`` or ``a.b.c.d-e.f.g.h`` (or a bare address) -> (start, end); ValueError if not IPv4."""
    s = text.strip()
    if "-" in s:
        a, b = s.split("-", 1)
        start, end = int(ipaddress.IPv4Address(a.strip())), int(ipaddress.IPv4Address(b.strip()))
        if end < start:
            raise ValueError(tr("rules.lists.empty_range", text=repr(text)))
        return start, end
    n = ipaddress.IPv4Network(s, strict=False)
    return int(n.network_address), int(n.broadcast_address)


MIN_PREFIX6 = 19                     # RIPE gives an LIR a /29 at the most, a country never fits a /18 (Р-5)
GLOBAL6 = ipaddress.IPv6Network("2000::/3")


def check6(nets, own=(), private=()):
    """Р-5: [(network int, prefix)] of IPv6 of the lists -> {"nets": [collapsed networks as text], "kept": n,
    "dropped": n}. Dropped: a prefix shorter than MIN_PREFIX6, a network not inside 2000::/3, one that meets a network
    of ``own`` (the prefix of V6T) or of ``private`` (gw_priv6), anything that is not a network of IPv6 at all."""
    bad = []
    for x in list(own or ()) + list(private or ()):
        try:
            bad.append(ipaddress.IPv6Network(str(x), strict=False))
        except ValueError:
            continue
    keep, dropped = [], 0
    for item in nets or ():
        try:
            n, p = item
            net = ipaddress.IPv6Network((int(n), int(p)), strict=False)
        except (TypeError, ValueError):
            dropped += 1
            continue
        if net.prefixlen < MIN_PREFIX6 or not net.subnet_of(GLOBAL6) or any(net.overlaps(b) for b in bad):
            dropped += 1
            continue
        keep.append(net)
    return {"nets": [str(x) for x in ipaddress.collapse_addresses(keep)], "kept": len(keep), "dropped": dropped}


def text_cidrs(text):
    """A text list (one CIDR or address per line, ``#`` comments) -> ([(network int, prefix)] of IPv4,
    {"v6": n, "bad": n})."""
    out = []
    counts = {"v6": 0, "bad": 0}
    for line in (text or "").splitlines():
        s = line.split("#", 1)[0].strip()
        if not s:
            continue
        try:
            n = ipaddress.ip_network(s, strict=False)
        except ValueError:
            counts["bad"] += 1
            continue
        if n.version == 6:
            counts["v6"] += 1
            continue
        out.append((int(n.network_address), n.prefixlen))
    return out, counts


# ── domains ────────────────────────────────────────────────────────────────

def norm_domain(value):
    """A plain DNS name, lower-case, without the trailing dot; None when it is anything else."""
    s = str(value or "").strip().lower().rstrip(".")
    return s if _DOMAIN.match(s) else None


def category(entries):
    """[(type, value)] of a GeoSite -> {"domains": [names], "keyword": n, "regexp": n, "invalid": n, "full": n,
    "other": n}: names of ``domain:`` and ``full:`` for dnsmasq, the rest counted."""
    from .dat import DOMAIN, FULL, PLAIN, REGEX
    names = set()
    rec = {"keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0}
    for typ, value in entries:
        if typ == PLAIN:
            rec["keyword"] += 1
            continue
        if typ == REGEX:
            rec["regexp"] += 1
            continue
        if typ not in (DOMAIN, FULL):
            rec["other"] += 1
            continue
        name = norm_domain(value)
        if name is None:
            rec["invalid"] += 1
            continue
        if typ == FULL:
            rec["full"] += 1
        names.add(name)
    rec["domains"] = sorted(names)
    return rec


def _suffixes(name):
    parts = name.split(".")
    return [".".join(parts[i:]) for i in range(len(parts))]


def _covered(name, taken):
    return any(s in taken for s in _suffixes(name))


def _minimal(names, earlier):
    """Names not covered by ``earlier`` (equal or a parent there) nor by a shorter name of their own list."""
    own = set()
    out = []
    for name in sorted(set(names), key=lambda n: (n.count("."), n)):       # parents before children
        if _covered(name, earlier) or _covered(name, own):
            continue
        own.add(name)
        out.append(name)
    return sorted(out)


def minimal(names):
    """The names without the redundant ones (one under another of the list) — what ``address=/name/`` needs."""
    return _minimal(names, set())


def _excluded(name, excluded):
    norm = str(name or "").strip().lower().rstrip(".")
    return bool(norm) and _covered(norm, excluded)


def groups(cats, block_ads=True, block_torrent=False, torrent_extra=()):
    """{code: {"domains": [...], ...}} (``category`` of every code, lower-case keys) -> {"block": [...],
    "force": [...], "direct": [...], "missing": [codes the list does not have]}. ``torrent_extra`` — the names of
    Kaskad's tracker list (rules/trackers.py ``block_names``), blocked with the category torrent (TORRENT-2)."""
    def names(codes):
        out = []
        for c in codes:
            out.extend((cats.get(c) or {}).get("domains") or [])
        return out
    ads_exclude = set(BLOCK_ADS_EXCLUDE)
    ads_names = [n for n in names(BLOCK_ADS) if not _excluded(n, ads_exclude)] if block_ads else []
    torrent_names = (names(BLOCK_TORRENT) + list(torrent_extra)) if block_torrent else []
    block = _minimal(ads_names + torrent_names, set())
    taken = set(block)
    force = _minimal(names(FORCE) + list(FORCE_EXTRA), taken)
    taken.update(force)
    direct = _minimal(names(DIRECT), taken)
    missing = [c for c in CATEGORIES if c not in cats]
    return {"block": block, "force": force, "direct": direct, "missing": missing}


# ── OpenCCK live service catalog & RF registry tagging ─────────────────────

OPENCCK_SITES_URL = "https://iplist.opencck.org/?format=json&data=sites"
OPENCCK_CACHE_TTL_S = 900.0
OPENCCK_FALLBACK_TTL_S = 180.0
OPENCCK_MAX_BYTES = 524288
_SITE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._@-]{0,127}$")
_FILTER_IG_RE = re.compile(r"^(?:[\w-]+\.)*(?:instagr\.am|(?:cdn)?insta[g]ram(?:\.|$))", re.IGNORECASE)

OPENCCK_FALLBACK_SITES = (
    "10minutemail.com", "1password.com", "4pda.to", "9proxy.com", "aave.com",
    "adobe.com", "adguard.com", "agents.media", "aida64.com", "airtable.com",
    "aistudio.google.com", "akamai.com", "algolia.com", "amazon.com", "amazonaws.com",
    "amd.com", "amedia.site", "anthropic.com", "anydesk.com", "apple.com",
    "archive.org", "archiveofourown.org", "archlinux.org", "arduino.cc", "arxiv.org",
    "asana.com", "atlassian.com", "audible.com", "auth0.com", "autodesk.com",
    "automattic.com", "aws.amazon.com", "azure.com", "babook.org", "backblaze.com",
    "bandcamp.com", "basecamp.com", "battle.net", "bbc.com", "beeble.com",
    "behance.net", "binance.com", "bitbucket.org", "bitly.com", "bitninja.com",
    "bitwarden.com", "blender.org", "bluesky.social", "booking.com", "box.com",
    "brave.com", "bsky.app", "bun.sh", "calendly.com", "canva.com",
    "capcut.com", "character.ai", "chatgpt.com", "chess.com", "chrome.google.com",
    "circleci.com", "cisco.com", "claude.ai", "clickup.com", "cloudflare.com",
    "cloudlinux.com", "coda.io", "codepen.io", "codesandbox.io", "cohere.com",
    "coinbase.com", "combotech", "connect.garmin.com", "copilot", "coursera.org",
    "crates.io", "creativefabrica.com", "crowdstrike.com", "crunchyroll.com", "cursor.com",
    "dailymotion.com", "datadoghq.com", "debian.org", "deepl.com", "deepseek.com",
    "deezer.com", "deno.com", "deviantart.com", "digitalocean.com", "discord.com",
    "discord.gg", "discord.media", "discourse.org", "docker.com", "docker.io",
    "docs.rs", "dropbox.com", "duckduckgo.com", "duolingo.com", "dw.com",
    "ea.com", "ebay.com", "elastic.co", "elevenlabs.io", "envato.com",
    "epicgames.com", "euronews.com", "evernote.com", "facebook.com", "fastly.com",
    "fastmail.com", "fastpic.org", "fatsecret.com", "fb.com", "fedora.org",
    "ficbook.net", "figma.com", "filmix.fm", "firebase.google.com", "flickr.com",
    "flutter.dev", "fly.io", "fmhy.net", "framer.com", "freecodecamp.org",
    "garmin.com", "Gcore.com".lower(), "gemini.google.com", "ghost.org", "gimp.org",
    "github.com", "github.io", "githubusercontent.com", "gitlab.com", "gitbook.com",
    "glitch.com", "godaddy.com", "godotengine.org", "gog.com", "golang.org",
    "goodreads.com", "google.com", "googleapis.com", "googlevideo.com", "grafana.com",
    "grammarly.com", "gravatar.com", "grok.com", "gumroad.com", "hashicorp.com",
    "hetzner.com", "homebrew.sh", "huggingface.co", "ibm.com", "icloud.com",
    "ieee.org", "imgur.com", "intel.com", "itch.io", "jetbrains.com",
    "jetbrains@cdn", "jetbrains@grazie.ai", "jsdelivr.net", "kaggle.com", "kilo.ai",
    "kubernetes.io", "last.fm", "leetcode.com", "letsencrypt.org", "linear.app",
    "linkedin.com", "linktr.ee", "linode.com", "linux.org", "live.com",
    "loom.com", "make.com", "mapbox.com", "mastodon.social", "matrix.org",
    "medium.com", "mega.nz", "messenger.com", "meta.ai", "microsoft.com",
    "midjourney.com", "miro.com", "mistral.ai", "modrinth.com", "mongodb.com",
    "mozilla.org", "mullvad.net", "musicbrainz.org", "myanimelist.net", "namecheap.com",
    "navalny.com", "netflix.com", "netlify.com", "newrelic.com", "nextjs.org",
    "nexusmods.com", "ngrok.com", "Nintendo.com".lower(), "nodejs.org", "notebooklm.google",
    "notepad-plus-plus.org", "notion.so", "npmjs.com", "nvidia.com", "obsidian.md",
    "oculus.com", "okta.com", "ollama.com", "onedrive.live.com", "openai.com",
    "openrouter.ai", "openvpn.net", "opera.com", "oracle.com", "overleaf.com",
    "ovhcloud.com", "patreon.com", "paypal.com", "perplexity.ai", "pinterest.com",
    "pixabay.com", "pixiv.net", "playstation.com", "plex.tv", "pollo.ai",
    "postman.com", "proton.me", "pypi.org", "pytorch.org", "quora.com",
    "railway.app", "raycast.com", "reddit.com", "refactoring.guru", "render.com",
    "replit.com", "revanced.app", "riotgames.com", "roblox.com", "rockstargames.com",
    "rust-lang.org", "rutracker.org", " scaleway.com".strip(), "sentry.io", "shikimori.one",
    "shopify.com", "signal.org", "sketch.com", "skype.com", "slack.com",
    "snapchat.com", "snyk.io", "sonatype.com", "soundcloud.com", "sourceforge.net",
    "speedtest.net", "spotify.com", "squareup.com", "stackoverflow.com", "steamcommunity.com",
    "steampowered.com", "stitch.withgoogle.com", "strava.com", "stremio.com", "stripe.com",
    "sublimehq.com", "supabase.com", " synology.com".strip(), "tailscale.com", "teamviewer.com",
    "telegram.org", "terraform.io", "themoviedb.org", "threads.net", "tidal.com",
    "tiktok.com", "todoist.com", "torproject.org", "trainingpeaks.com", "trello.com",
    "tumblr.com", "tuta.com", "twilio.com", "twitch.tv", "Ubisoft.com".lower(),
    "ubuntu.com", "ui.com", "unity.com", "unrealengine.com", "unsplash.com",
    "upwork.com", "valve.software", "vercel.com", "viber.com", "vimeo.com",
    "visualstudio.com", "vivaldi.com", "vultr.com", "w3.org", "webflow.com",
    "whatsapp.com", "whoop.com", "wikimedia.org", "wikipedia.org", "wireguard.com",
    "wise.com", "wordpress.org", "x.com", "xbox.com", "yahoo.com",
    "youtube.com", "zapier.com", "zed.dev", "zello.com", "zendesk.com", "zoom.us",
)

_RF_MARK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rf_mark.json")
_RF_RULES_LOCK = threading.Lock()
_RF_RULES_CACHE = [None]
_OPENCCK_LOCK = threading.Lock()
_OPENCCK_CACHE = {"expires_at": 0.0, "doc": None}


def _load_rf_rules():
    """Load and index ``rf_mark.json`` org domains and exclusions once per process."""
    with _RF_RULES_LOCK:
        if _RF_RULES_CACHE[0] is not None:
            return _RF_RULES_CACHE[0]
        orgs = []
        try:
            with open(_RF_MARK_PATH, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            for org in (doc.get("orgs") or []):
                if not isinstance(org, dict) or not org.get("id"):
                    continue
                oid = str(org["id"]).strip().lower()
                doms = tuple(
                    str(d).strip().lower().rstrip(".")
                    for d in (org.get("domains") or ())
                    if str(d or "").strip()
                )
                excl = tuple(
                    str(e).strip().lower().rstrip(".")
                    for e in (org.get("exclude") or ())
                    if str(e or "").strip()
                )
                bare = set([oid])
                excl_bare = set()
                for e in excl:
                    head = e.split(".", 1)[0]
                    if len(head) >= 4:
                        excl_bare.add(head)
                for d in doms:
                    head = d.split(".", 1)[0]
                    if (len(head) >= 4 or head == "fb") and head not in excl_bare:
                        bare.add(head)
                orgs.append({
                    "id": oid,
                    "domains": doms,
                    "exclude": excl,
                    "bare": frozenset(bare),
                    "exclude_bare": frozenset(excl_bare),
                })
        except (OSError, ValueError):
            orgs = []
        _RF_RULES_CACHE[0] = tuple(orgs)
        return _RF_RULES_CACHE[0]


def rf_org_of_site(site_id, rf_rules=None):
    """Return matching ``rf_mark.json`` org id (e.g. ``'meta'``, ``'fbk'``) or ``None``.
    Honors ``exclude`` strictly before ``domains`` (so ``whatsapp.com`` / ``wa.me`` are never marked)."""
    raw = str(site_id or "").strip().lower()
    if not raw:
        return None
    base = raw.split("@", 1)[0].lstrip("*.").rstrip(".")
    if not base:
        return None
    rules = _load_rf_rules() if rf_rules is None else rf_rules
    for org in rules:
        for ex in org["exclude"]:
            if base == ex or base.endswith("." + ex):
                return None
        if "." not in base and base in org["exclude_bare"]:
            return None
    for org in rules:
        for dom in org["domains"]:
            if base == dom or base.endswith("." + dom):
                return org["id"]
        if "." not in base and base in org["bare"]:
            return org["id"]
    return None


def is_rf_restricted_site(site_id, rf_rules=None):
    """True when ``site_id`` belongs to an organisation in ``rf_mark.json`` (honoring ``exclude``)."""
    return rf_org_of_site(site_id, rf_rules=rf_rules) is not None


def _tag_opencck_sites(raw_ids):
    rules = _load_rf_rules()
    seen = set()
    clean = []
    for item in raw_ids or ():
        sid = item.get("id") if isinstance(item, dict) else item
        s = str(sid or "").strip().lower()
        if not s or s in seen or not _SITE_ID_RE.match(s) or _FILTER_IG_RE.match(s):
            continue
        seen.add(s)
        org = rf_org_of_site(s, rf_rules=rules)
        clean.append({
            "id": s,
            "rf_restricted": org is not None,
            "rf_org": org,
        })
    clean.sort(key=lambda x: x["id"])
    return clean


def clear_opencck_sites_cache():
    """Reset the in-memory 15-minute OpenCCK catalog cache (for tests and forced refreshes)."""
    with _OPENCCK_LOCK:
        _OPENCCK_CACHE["expires_at"] = 0.0
        _OPENCCK_CACHE["doc"] = None


class _OpencckCatalogList(list):
    """List of ``{"id": str, "rf_restricted": bool, "rf_org": str|None}`` entries that satisfies both
    ``isinstance(x, (list, tuple))`` iteration in ``panel/api.py`` and dict-style metadata access (``x["sites"]``)."""

    def __init__(self, items, meta):
        super(_OpencckCatalogList, self).__init__(items)
        self._meta = dict(meta)

    def __getitem__(self, key):
        if isinstance(key, str):
            if key == "sites":
                return list(self)
            if key in self._meta:
                return self._meta[key]
            raise KeyError(key)
        return super(_OpencckCatalogList, self).__getitem__(key)

    def get(self, key, default=None):
        if key == "sites":
            return list(self)
        return self._meta.get(key, default)


def _make_catalog_result(sites_list, source, cached_at):
    items = [dict(x) for x in sites_list]
    meta = {
        "ok": True,
        "source": source,
        "cached_at": cached_at,
        "total": len(items),
        "count": len(items),
    }
    return _OpencckCatalogList(items, meta)


def fetch_opencck_sites_catalog(force=False, timeout=5.0):
    """Fetch OpenCCK site catalog from ``https://iplist.opencck.org/?format=json&data=sites`` with a 15-minute
    in-memory cache, graceful offline fallback catalog (220+ sites), and ``rf_mark.json`` ``rf_restricted`` tagging."""
    now_mono = time.monotonic()
    if not force:
        with _OPENCCK_LOCK:
            cached = _OPENCCK_CACHE["doc"]
            if cached is not None and now_mono < _OPENCCK_CACHE["expires_at"]:
                return _make_catalog_result(cached["sites"], cached["source"], cached["cached_at"])

    raw_ids = None
    source = "builtin"
    try:
        ctx = ssl.create_default_context()
        req = urllib.request.Request(
            OPENCCK_SITES_URL,
            headers={
                "Accept": "application/json",
                "User-Agent": "goKaskad/3.4",
            },
        )
        with urllib.request.urlopen(req, timeout=float(timeout), context=ctx) as resp:
            payload = resp.read(OPENCCK_MAX_BYTES + 1)
        if len(payload) <= OPENCCK_MAX_BYTES:
            parsed = json.loads(payload.decode("utf-8", errors="replace"))
            if isinstance(parsed, dict) and parsed:
                raw_ids = list(parsed.keys())
                source = "live"
            elif isinstance(parsed, list) and parsed:
                raw_ids = list(parsed)
                source = "live"
    except (OSError, ValueError, urllib.error.URLError):
        raw_ids = None
        source = "builtin"

    tagged = _tag_opencck_sites(raw_ids if raw_ids else OPENCCK_FALLBACK_SITES)
    if len(tagged) < 50:
        tagged = _tag_opencck_sites(OPENCCK_FALLBACK_SITES)
        source = "builtin"

    now_wall = int(time.time())
    ttl = OPENCCK_CACHE_TTL_S if source == "live" else OPENCCK_FALLBACK_TTL_S
    rec = {
        "source": source,
        "cached_at": now_wall,
        "sites": tagged,
    }
    with _OPENCCK_LOCK:
        _OPENCCK_CACHE["doc"] = rec
        _OPENCCK_CACHE["expires_at"] = time.monotonic() + ttl

    return _make_catalog_result(tagged, source, now_wall)
