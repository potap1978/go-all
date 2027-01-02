#!/usr/bin/env python3
"""goDNS pro — Curated SNI Proxy Service Catalog, Validator & Domain Matcher.

100% Python 3 stdlib, zero side effects on import.
Provides turnkey service presets (AI assistants, developer IDEs & vendors,
media/work, games, streaming), default exclusions, HTTP/2 connection-coalescing
isolation rules, SSRF-safe external HTTPS domain lists, strict domain-rule
validation, O(labels) exact + suffix + exclusion matching, and deterministic
compilation to `/etc/godns/sni-domains.list` for both `sni_proxy.py` and
`dnsdist` spoof rules.

CLI usage:
    python3 sni_catalog.py --compile --config /etc/godns/sni-config.json --out /etc/godns/sni-domains.list
    python3 sni_catalog.py --list-presets
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

# ── Curated Turnkey Service Presets ─────────────────────────────────────
# Carefully scoped to dedicated service domains; broad consumer portals such as
# www.google.com or youtube.com are intentionally excluded.

PRESET_ORDER: tuple[str, ...] = (
    "gemini",
    "openai",
    "claude",
    "dev_ai",
    "dev_vendors",
    "media_work",
    "games",
    "streaming",
)

DEFAULT_PRESETS: tuple[str, ...] = (
    "gemini",
    "openai",
    "claude",
    "dev_ai",
)

PRESETS: dict[str, dict[str, Any]] = {
    "gemini": {
        "id": "gemini",
        "name": "Google Gemini & AI Studio",
        "category": "ai",
        "default_enabled": True,
        "domains": (
            "gemini.google.com",
            "gemini.google",
            "geminiweb-pa.clients6.google.com",
            "aistudio.google.com",
            "ai.google.dev",
            "makersuite.google.com",
            "generativelanguage.googleapis.com",
            "alkalimakersuite-pa.clients6.google.com",
            "webchannel-alkalimakersuite-pa.clients6.google.com",
            "notebooklm.google.com",
            "notebooklm.google",
            "labs.google",
            "jules.google.com",
            "jules.google",
            "antigravity.google",
            "antigravity-unleash.goog",
            "cloudcode-pa.googleapis.com",
            "daily-cloudcode-pa.googleapis.com",
            "aisandbox-pa.googleapis.com",
            "idx.google.com",
            "studio.firebase.google.com",
            "o.pki.goog",
            "robinfrontend-pa.googleapis.com",
            "proactivebackend-pa.googleapis.com",
            "assistant-s3-pa.googleapis.com",
            "geller-pa.googleapis.com",
            "aitestkitchen.withgoogle.com",
            "stitch.withgoogle.com",
            "bard.google.com",
            "deepmind.google",
            "deepmind.com",
            # Android built-in Assistant / Voice / Chrome AI / Workspace / Mobile Gemini endpoints
            "gemini.gstatic.com",
            "speechs3proto2-pa.googleapis.com",
            "taskassist-pa.googleapis.com",
            "optimizationguide-pa.googleapis.com",
            "searchlabspartnerservice-pa.googleapis.com",
            "scone-pa.googleapis.com",
            "firebaseinstallations.googleapis.com",
            "geminiweb-pa.clients.google.com",
            "alkalimakersuite-pa.clients.google.com",
            "webchannel-alkalimakersuite-pa.clients.google.com",
            "alkalicore-pa.clients6.google.com",
            "alkalicore-pa.clients.google.com",
            "alkalimakersuiteapplets.pa.clients6.google.com",
            "alkalimakersuiteapplets.pa.clients.google.com",
            "appsgenaiserver-pa.googleapis.com",
            "appsgenaiserver-pa.clients6.google.com",
            "appsgenaiserver-pa.clients.google.com",
            "notebook.google.com",
            "notebook.google",
            "notebooklm-pa.googleapis.com",
            "notebooklm.googleapis.com",
            "labstailwind.pa.googleapis.com",
            "flow.google.com",
            "flow.google",
            "labs.google.com",
            "opal.google.com",
            "opal.google",
            "stitch.google.com",
            "stitch.googleapis.com",
            "antigravity.google.com",
            "antigravity-pa.googleapis.com",
            "antigravity.googleapis.com",
            "antigravity.static.usercontent.goog",
            "cloudaicompanion.googleapis.com",
            "aicode.googleapis.com",
            "aicode.clients6.google.com",
            "aicode.clients.google.com",
            "aida.googleapis.com",
            "ai.dev",
            "ai.studio",
            "generativeai.google",
            "gemma.ai",
            "g.ai",
            "google.ai",
        ),
    },
    "openai": {
        "id": "openai",
        "name": "ChatGPT & OpenAI",
        "category": "ai",
        "default_enabled": True,
        "domains": (
            "openai.com",
            "chatgpt.com",
            "sora.com",
            "oaistatic.com",
            "oaiusercontent.com",
            "chatgpt.livekit.cloud",
            "ai.com",
            "chat.com",
            "statsig.com",
            "statsigapi.net",
            "featuregates.org",
            "prodregistryv2.org",
            "cloudflare-ech.com",
            "chatgpt.site",
            "941archive.com",
            "openaiapi-site.azureedge.net",
            "production-openaicom-storage.azureedge.net",
            "openaicomproductionae4b.blob.core.windows.net",
            "openaicom-api-bdcpf8c6d2e9atf6.z01.azurefd.net",
            "chat.openai.com.cdn.cloudflare.net",
            "featureassets.org",
        ),
    },
    "claude": {
        "id": "claude",
        "name": "Claude & Anthropic",
        "category": "ai",
        "default_enabled": True,
        "domains": (
            "anthropic.com",
            "claude.ai",
            "claude.com",
            "clau.de",
            "claudeusercontent.com",
            "intercom.io",
            "intercomcdn.com",
            "anthropic.qualtrics.com",
        ),
    },
    "dev_ai": {
        "id": "dev_ai",
        "name": "Cursor, Copilot, Grok & GenAI",
        "category": "ai",
        "default_enabled": True,
        "domains": (
            "cursor.com",
            "cursor.sh",
            "cursorapi.com",
            "windsurf.com",
            "codeium.com",
            "perplexity.ai",
            "pplx.ai",
            "openrouter.ai",
            "githubcopilot.com",
            "full:api.github.com",
            "copilot-proxy.githubusercontent.com",
            "x.ai",
            "grok.com",
            "elevenlabs.io",
            "v0.dev",
            "lovable.dev",
            "replit.com",
            # Microsoft Copilot
            "copilot.com",
            "copilot.microsoft.com",
            "copilot.cloud.microsoft",
            "sydney.bing.com",
            "edgeservices.bing.com",
            "designer.microsoft.com",
            "rewards.bing.com",
            # GitHub Copilot telemetry
            "origin-tracker.githubusercontent.com",
            "copilot-telemetry.githubusercontent.com",
            # xAI
            "grokusercontent.com",
            "grok.x.com",
            # IDEs & GenAI
            "cursor-cdn.com",
            "augmentcode.com",
            "trae.ai",
            "qoder.com",
            "kiro.dev",
            "warp.dev",
            "zed.dev",
            "ampcode.com",
            "cline.bot",
            "api.jetbrains.ai",
            "grazie.ai",
            "grazie.aws.intellij.net",
            "bolt.new",
            "v0.app",
            "ai-gateway.vercel.sh",
            "arena.ai",
            "lmarena.ai",
            "poe.com",
            "character.ai",
            "midjourney.com",
            "suno.com",
            "suno.ai",
            "udio.com",
            "runwayml.com",
            "lumalabs.ai",
            "pika.art",
            "krea.ai",
            "ideogram.ai",
            "leonardo.ai",
            "heygen.com",
            "synthesia.io",
            "elevenreader.io",
            "replicate.com",
            "fal.ai",
            "cohere.com",
            "together.ai",
            "groq.com",
            "cerebras.ai",
            "manus.im",
            "genspark.ai",
        ),
    },
    "dev_vendors": {
        "id": "dev_vendors",
        "name": "JetBrains, Cloud, Dev & Vendors",
        "category": "dev",
        "default_enabled": False,
        "domains": (
            "jetbrains.com",
            "jetbrains.space",
            "jetbrains.team",
            "youtrack.cloud",
            "toolbox.app",
            "hashicorp.com",
            "terraform.io",
            "vagrantcloud.com",
            "atlassian.com",
            "atlassian.net",
            "bitbucket.org",
            "trello.com",
            "sentry.io",
            "sentry.dev",
            "grafana.com",
            "grafana.net",
            "elastic.co",
            "mongodb.com",
            "redis.io",
            "redislabs.com",
            "snyk.io",
            "posthog.com",
            "amplitude.com",
            "heroku.com",
            "herokucdn.com",
            "netlify.com",
            "ngrok.com",
            "ngrok-agent.com",
            "trycloudflare.com",
            "swagger.io",
            "smartbear.com",
            "qt.io",
            "pkgs.tailscale.com",
            "unity.com",
            "unity3d.com",
            "oracle.com",
            "oraclecloud.com",
            "java.com",
            "intel.com",
            "amd.com",
            "nvidia.com",
            "autodesk.com",
            "vmware.com",
            "broadcom.com",
            "omnissa.com",
            "dell.com",
            "cisco.com",
            "ibm.com",
            "adobe.com",
            "adobe.io",
            "adobe.net",
        ),
    },
    "media_work": {
        "id": "media_work",
        "name": "Spotify, Notion, Figma & Services",
        "category": "media_work",
        "default_enabled": False,
        "domains": (
            "spotify.com",
            "scdn.co",
            "spotifycdn.com",
            "notion.so",
            "notion.site",
            "figma.com",
            "canva.com",
            "deepl.com",
            "miro.com",
            "linear.app",
            "tidal.com",
            "squareup.com",
            "deezer.com",
            "dzcdn.net",
            "soundcloud.com",
            "qobuz.com",
            "last.fm",
            "audioscrobbler.com",
            "mixcloud.com",
            "usher.ttvnw.net",
            "gql.twitch.tv",
            "patreon.com",
            "patreonusercontent.com",
            "imgur.com",
            "notion.com",
            "notion.new",
            "notion-static.com",
            "canva.dev",
            "clickup.com",
            "clickup-attachments.com",
            "clickup-eu.com",
            "clickup-prod.com",
            "clickup-sg.com",
            "strava.com",
            "weather.com",
            "wunderground.com",
            "fitbit.com",
            "fitbit.google.com",
            "fitbit-pa.googleapis.com",
            "fitbitvestibuleshim-pa.googleapis.com",
            "dyson.com",
            "dyson.fr",
            "web.archive.org",
            "xdaforums.com",
            "xda-developers.com",
            "hybrid-analysis.com",
            "parsec.app",
            "geolocation.onetrust.com",
            "coursera.org",
            "upwork.com",
            "wise.com",
            "transferwise.com",
            "paddle.com",
            "fragment.com",
            "truthsocial.com",
        ),
    },
    "games": {
        "id": "games",
        "name": "Supercell, Xbox, GeForce NOW & PlayStation",
        "category": "media_work",
        "default_enabled": False,
        "domains": (
            "supercell.com",
            "supercell.net",
            "supercellsupport.com",
            "brawlstarsgame.com",
            "clashofclans.com",
            "clashroyaleapp.com",
            "squadbustersgame.com",
            "haydaygame.com",
            "boombeachgame.com",
            "mocogame.com",
            "xsts.auth.xboxlive.com",
            "gssv-play-prod.xboxlive.com",
            "gssv-play-prodxhome.xboxlive.com",
            "xbox.com",
            "gamepass.com",
            "geforcenow.com",
            "gfn.am",
            "cloudmatchbeta.nvidiagrid.net",
            "prod.dl.playstation.net",
            "update.playstation.net",
            "marvelsnap.com",
            "snapgametech.com",
            "seconddinnertech.com",
            "ghostrc.game.idtech.services",
            "shop.gameloft.com",
            "wbgames.com",
            "wbagora.com",
        ),
    },
    "streaming": {
        "id": "streaming",
        "name": "Netflix, Disney+, Max, Prime & Crunchyroll",
        "category": "media_work",
        "default_enabled": False,
        "domains": (
            "netflix.com",
            "netflix.net",
            "nflxext.com",
            "nflximg.com",
            "nflximg.net",
            "nflxso.net",
            "nflxvideo.net",
            "fast.com",
            "disneyplus.com",
            "disney-plus.net",
            "bamgrid.com",
            "max.com",
            "hbomax.com",
            "primevideo.com",
            "crunchyroll.com",
            "hulu.com",
        ),
    },
}

DEFAULT_EXCLUDE_DOMAINS: tuple[str, ...] = (
    "full:api.unity.com",
    "ads-api.x.com",
    "tiktok.com",
    "tiktokv.com",
    "tiktokv.us",
    "tiktokw.us",
    "tiktokcdn.com",
    "byteoversea.com",
    "ibytedtos.com",
)

DEFAULT_ISOLATE_DOMAINS: tuple[str, ...] = (
    "full:developers.openai.com",
    "full:cdn.openai.com",
    "full:status.openai.com",
    "full:cookbook.openai.com",
    "full:api.unity.com",
)

DEFAULT_EXTERNAL_LISTS_CACHE_DIR = "/var/lib/godns/sni-lists"
EXTERNAL_LIST_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "itdog_geoblock",
        "name": "itdoginfo — Geoblock",
        "url": "https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Categories/geoblock.lst",
    },
)
EXTERNAL_LIST_MAX_BYTES = 2 * 1024 * 1024
EXTERNAL_LIST_MAX_RULES = 25000
EXTERNAL_LIST_MAX_REDIRECTS = 3

_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_EXT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_FORBIDDEN_TLDS: frozenset[str] = frozenset({
    "localhost",
    "local",
    "internal",
    "invalid",
    "arpa",
    "lan",
    "home",
    "corp",
    "intranet",
    "onion",
})
_NON_GLOBAL_V4_NETS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.0.0.0/24"),
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
)
_NON_GLOBAL_V6_NETS: tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
    ipaddress.IPv6Network("ff00::/8"),
    ipaddress.IPv6Network("2001:db8::/32"),
)

MAX_DOMAIN_LEN = 253
MAX_CUSTOM_DOMAINS = 5000
MAX_EXCLUDE_DOMAINS = 5000

CUSTOM_BLOCK_ICONS: tuple[str, ...] = (
    "globe",
    "code",
    "play",
    "dice",
    "server",
    "shield-check",
    "display",
    "paper-plane",
)
CUSTOM_BLOCK_ID_RE = re.compile(r"^cb_[a-z0-9][a-z0-9_-]{0,39}$")
MAX_CUSTOM_BLOCKS = 32
MAX_CUSTOM_BLOCK_DOMAINS = 500


def normalize_custom_blocks(raw_blocks: Any) -> list[dict[str, Any]]:
    """Leniently normalize user-defined SNI service blocks (`custom_blocks`) from config.

    Drops malformed entries, unknown/duplicate IDs, empty names, or blocks with zero valid
    domain rules. Strict API-level validation with 400 errors lives in `server.py`.
    """
    if not isinstance(raw_blocks, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw_blocks:
        if not isinstance(item, Mapping):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str):
            continue
        bid = raw_id.strip().lower()
        if not CUSTOM_BLOCK_ID_RE.fullmatch(bid) or bid in PRESETS or bid in seen_ids:
            continue
        raw_name = item.get("name")
        if not isinstance(raw_name, str):
            continue
        name = "".join(ch for ch in raw_name if ord(ch) >= 32 and ord(ch) != 127).strip()[:48]
        if not name:
            continue
        raw_icon = item.get("icon")
        icon = raw_icon.strip().lower() if isinstance(raw_icon, str) else "globe"
        if icon not in CUSTOM_BLOCK_ICONS:
            icon = "globe"
        raw_en = item.get("enabled", True)
        enabled = raw_en if isinstance(raw_en, bool) else bool(raw_en)
        raw_doms = item.get("domains")
        if not isinstance(raw_doms, (list, tuple)):
            continue
        doms: list[str] = []
        seen_d: set[str] = set()
        for raw_d in raw_doms:
            norm = normalize_domain_rule(raw_d)
            if norm and norm not in seen_d:
                seen_d.add(norm)
                doms.append(norm)
                if len(doms) >= MAX_CUSTOM_BLOCK_DOMAINS:
                    break
        if not doms:
            continue
        seen_ids.add(bid)
        out.append({
            "id": bid,
            "name": name,
            "icon": icon,
            "enabled": enabled,
            "domains": doms,
        })
        if len(out) >= MAX_CUSTOM_BLOCKS:
            break
    return out


def _enabled_custom_block_domains(norm_blocks: Sequence[Mapping[str, Any]]) -> list[str]:
    doms: list[str] = []
    for cb in norm_blocks:
        if cb.get("enabled"):
            doms.extend(cb.get("domains") or ())
    return doms


def _is_valid_hostname(host: str) -> bool:
    """Validate a strict lowercase ASCII DNS hostname (at least two labels, <= 253 chars)."""
    if not host or len(host) > MAX_DOMAIN_LEN:
        return False
    if "." not in host:
        return False
    if host.startswith(".") or host.endswith(".") or ".." in host:
        return False
    # Reject IP literals (IPv4 or IPv6)
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2:
        return False
    # Reject numeric TLDs (RFC 1123) and reserved/internal pseudo-TLDs (SOCKS5 SSRF defense)
    if labels[-1].isdigit() or labels[-1] in _FORBIDDEN_TLDS:
        return False
    for label in labels:
        if not _LABEL_RE.fullmatch(label):
            return False
    return True


def is_valid_domain_rule(raw: Any) -> bool:
    """Strict domain rule validator: lowercase hostname or `full:<hostname>`, <= 253 chars.

    Rejects wildcards, URL schemes, paths, ports, control characters, spaces,
    uppercase characters, single-label names, and IP literals.
    """
    if not isinstance(raw, str) or not raw:
        return False
    for ch in raw:
        code = ord(ch)
        if code <= 32 or code >= 127:
            return False
    if raw.startswith("full:"):
        host = raw[5:]
        if not host or ":" in host:
            return False
        return _is_valid_hostname(host)
    if ":" in raw:
        return False
    return _is_valid_hostname(raw)


def normalize_domain_rule(raw: Any) -> str | None:
    """Trim surrounding whitespace, lowercase, and validate a domain rule; return None if invalid."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    # Strip trailing FQDN dot only if single and not malformed
    if s.lower().startswith("full:"):
        host = s[5:].lower()
        if host.endswith(".") and not host.endswith(".."):
            host = host[:-1]
        cand = "full:" + host
    else:
        host = s.lower()
        if host.endswith(".") and not host.endswith(".."):
            host = host[:-1]
        cand = host
    return cand if is_valid_domain_rule(cand) else None


def split_rule(rule: str) -> tuple[bool, str]:
    """Return `(is_exact, hostname)` for a validated rule."""
    if rule.startswith("full:"):
        return True, rule[5:]
    return False, rule


def effective_exclude_domains(
    exclude_domains: Sequence[str] = (),
    custom_domains: Sequence[str] = (),
    *,
    default_excludes_enabled: bool = True,
) -> list[str]:
    """Merge explicit exclusions with `DEFAULT_EXCLUDE_DOMAINS` (unless overridden by `custom_domains`)."""
    out: list[str] = []
    seen: set[str] = set()

    custom_rules: set[str] = set()
    custom_hosts: set[str] = set()
    for raw in custom_domains or ():
        norm = normalize_domain_rule(raw)
        if norm:
            custom_rules.add(norm)
            _, host = split_rule(norm)
            custom_hosts.add(host)

    if default_excludes_enabled:
        for raw in DEFAULT_EXCLUDE_DOMAINS:
            norm = normalize_domain_rule(raw)
            if not norm:
                continue
            _, host = split_rule(norm)
            if norm in custom_rules or host in custom_hosts:
                continue
            if norm not in seen:
                seen.add(norm)
                out.append(norm)

    for raw in exclude_domains or ():
        norm = normalize_domain_rule(raw)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)

    return out


def parse_domain_lines(lines: Iterable[str], limit: int = MAX_CUSTOM_DOMAINS) -> list[str]:
    """Parse newline-delimited domain rules, stripping `#` comments and blank lines."""
    out: list[str] = []
    seen: set[str] = set()
    for raw_line in lines:
        if not isinstance(raw_line, str):
            continue
        body = raw_line.split("#", 1)[0].strip()
        if not body:
            continue
        norm = normalize_domain_rule(body)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
            if len(out) >= limit:
                break
    return out


def _sanitize_external_list_id(raw_id: Any) -> str:
    if not isinstance(raw_id, str):
        return ""
    s = raw_id.strip().lower()
    return s if _EXT_ID_RE.fullmatch(s) else ""


def validate_external_list_url(url: Any) -> tuple[bool, str]:
    """Validate an external list URL: strict https://, public hostname, no userinfo, port 443/empty only."""
    if not isinstance(url, str):
        return False, "url must be a string"
    s = url.strip()
    if not s or len(s) > 2048:
        return False, "url empty or too long"
    for ch in s:
        code = ord(ch)
        if code <= 32 or code >= 127:
            return False, "url contains invalid control or whitespace characters"
    try:
        parsed = urllib.parse.urlsplit(s)
    except ValueError:
        return False, "malformed url"
    if parsed.scheme.lower() != "https":
        return False, "only https:// URLs are allowed"
    if not parsed.netloc:
        return False, "missing host"
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return False, "userinfo is not allowed in URL"
    try:
        port = parsed.port
    except ValueError:
        return False, "invalid port"
    if port is not None and port != 443:
        return False, "only default HTTPS port 443 is allowed"
    host = (parsed.hostname or "").strip().lower()
    if host.endswith(".") and not host.endswith(".."):
        host = host[:-1]
    if not _is_valid_hostname(host):
        return False, "invalid or non-public hostname"
    return True, ""


def _is_public_global_ip(raw_ip: str) -> bool:
    """Return True strictly for globally routable unicast IPs (blocks private/loopback/CGNAT/reserved)."""
    try:
        ip = ipaddress.ip_address((raw_ip or "").split("%", 1)[0].strip())
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return not any(ip in net for net in _NON_GLOBAL_V4_NETS)
    return not any(ip in net for net in _NON_GLOBAL_V6_NETS)


def parse_external_list_lines(lines: Iterable[str], limit: int = EXTERNAL_LIST_MAX_RULES) -> list[str]:
    """Parse external domain list formats safely: plain, `*.`, `.`, `full:`, `domain:`, `||dom^`, hosts."""
    out: list[str] = []
    seen: set[str] = set()
    max_rules = max(0, int(limit))
    if max_rules == 0:
        return out

    def _emit(cand: str) -> bool:
        norm = normalize_domain_rule(cand)
        if not norm or norm in seen:
            return False
        seen.add(norm)
        out.append(norm)
        return len(out) >= max_rules

    for raw_line in lines:
        if not isinstance(raw_line, str):
            continue
        s = raw_line.strip()
        if not s:
            continue
        # Ignore comment lines and Adblock exception rules
        if s.startswith(("#", "!", ";", "//", "@@")):
            continue
        # Strip inline `#` or `!` comments
        if "#" in s:
            s = s.split("#", 1)[0].strip()
            if not s:
                continue
        low = s.lower()
        # Ignore unsupported geosite/v2ray rule types
        if low.startswith(("keyword:", "regexp:", "include:", "geosite:")):
            continue

        # Hosts format: `<ip> <host1> [host2 ...]` -> `full:<host>`
        parts = s.split()
        if len(parts) >= 2:
            try:
                ipaddress.ip_address(parts[0])
                is_hosts = True
            except ValueError:
                is_hosts = False
            if is_hosts:
                for tok in parts[1:]:
                    if _emit("full:" + tok):
                        return out
                continue
            # Multiple whitespace-separated tokens without leading IP -> skip ambiguous lines
            continue

        tok = parts[0]
        tok_low = tok.lower()
        cand = ""
        if tok.startswith("||"):
            # Adblock domain anchor: accept `||domain^` (reject paths/modifiers/wildcards)
            inner = tok[2:]
            if inner.endswith("^"):
                inner = inner[:-1]
            if not inner or any(ch in inner for ch in ("/", "*", "$", "|", "^")):
                continue
            cand = inner
        elif tok_low.startswith("full:"):
            cand = "full:" + tok[5:]
        elif tok_low.startswith("domain:"):
            cand = tok[7:]
        elif tok.startswith("*."):
            cand = tok[2:]
        elif tok.startswith("."):
            cand = tok[1:]
        else:
            cand = tok

        if _emit(cand):
            return out

    return out


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that dials an already-validated global IP while verifying TLS against `host`."""

    def __init__(
        self,
        host: str,
        port: int,
        pinned_ip: str,
        *,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        raw_sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            try:
                raw_sock.close()
            except OSError:
                pass
            raise


def fetch_external_list(
    list_id: str,
    url: str,
    cache_dir: str | Path = DEFAULT_EXTERNAL_LISTS_CACHE_DIR,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """SSRF-safe HTTPS fetcher for an external domain list; writes `<id>.list` & `<id>.meta.json` atomically."""
    safe_id = _sanitize_external_list_id(list_id)
    if not safe_id:
        raise ValueError(f"invalid external list id: {list_id!r}")
    cdir = Path(cache_dir)
    if cdir.is_symlink():
        raise OSError(f"refusing symlink cache_dir: {cdir}")
    list_path = cdir / f"{safe_id}.list"
    meta_path = cdir / f"{safe_id}.meta.json"
    _assert_no_symlink(list_path)
    _assert_no_symlink(meta_path)

    cur_url = (url or "").strip()
    ssl_ctx = ssl.create_default_context()
    raw_bytes = b""
    total_timeout = max(0.1, float(timeout))
    deadline = time.monotonic() + total_timeout

    for hop in range(EXTERNAL_LIST_MAX_REDIRECTS + 1):
        rem_hop = deadline - time.monotonic()
        if rem_hop <= 0:
            raise TimeoutError(f"timed out fetching external list {safe_id}")
        ok_u, reason = validate_external_list_url(cur_url)
        if not ok_u:
            raise ValueError(f"invalid external list URL: {reason}")
        parsed = urllib.parse.urlsplit(cur_url)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        port = parsed.port or 443
        req_target = parsed.path or "/"
        if parsed.query:
            req_target = f"{req_target}?{parsed.query}"

        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not infos:
            raise OSError(f"DNS lookup returned no addresses for {host}")
        resolved_ips: list[str] = []
        for _fam, _st, _proto, _canon, sockaddr in infos:
            ip_s = str(sockaddr[0])
            if not _is_public_global_ip(ip_s):
                raise ValueError(f"SSRF blocked: non-global address {ip_s} for {host}")
            if ip_s not in resolved_ips:
                resolved_ips.append(ip_s)

        conn: _PinnedHTTPSConnection | None = None
        last_err: Exception | None = None
        status = 0
        location = ""
        body_chunks: list[bytes] = []
        total_len = 0
        connected = False

        for pinned_ip in resolved_ips:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"timed out fetching external list {safe_id}")
            conn = _PinnedHTTPSConnection(host, port, pinned_ip, timeout=min(total_timeout, rem), context=ssl_ctx)
            try:
                conn.request(
                    "GET",
                    req_target,
                    headers={
                        "Host": host,
                        "User-Agent": "goDNS-Pro-SNI/1.3.7",
                        "Accept": "text/plain, */*;q=0.1",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                    },
                )
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise TimeoutError(f"timed out awaiting response for external list {safe_id}")
                if conn.sock is not None:
                    conn.sock.settimeout(min(total_timeout, rem))
                resp = conn.getresponse()
                status = int(resp.status)
                location = str(resp.getheader("Location") or "").strip()
                if status in (301, 302, 303, 307, 308):
                    resp.read(1024)
                    connected = True
                    break
                if status != 200:
                    raise OSError(f"HTTP {status} fetching {host}")
                while True:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        raise TimeoutError(f"timed out reading external list {safe_id}")
                    if conn.sock is not None:
                        conn.sock.settimeout(min(total_timeout, rem))
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total_len += len(chunk)
                    if total_len > EXTERNAL_LIST_MAX_BYTES:
                        raise ValueError(f"external list exceeds {EXTERNAL_LIST_MAX_BYTES} byte limit")
                    body_chunks.append(chunk)
                connected = True
                break
            except ValueError:
                raise
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise
                last_err = TimeoutError(f"timed out connecting to {pinned_ip}")
            except Exception as exc:
                last_err = exc
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass

        if not connected:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out fetching external list {safe_id}: {last_err}")
            raise OSError(f"failed fetching {host}: {last_err}")

        if status in (301, 302, 303, 307, 308):
            if not location:
                raise OSError(f"redirect HTTP {status} missing Location header")
            if hop >= EXTERNAL_LIST_MAX_REDIRECTS:
                raise ValueError(f"too many redirects (>{EXTERNAL_LIST_MAX_REDIRECTS})")
            cur_url = urllib.parse.urljoin(cur_url, location)
            continue

        raw_bytes = b"".join(body_chunks)
        break

    rules = parse_external_list_lines(raw_bytes.decode("utf-8", errors="replace").splitlines(), limit=EXTERNAL_LIST_MAX_RULES)
    list_text = "\n".join(rules) + ("\n" if rules else "")
    digest = hashlib.sha256(list_text.encode("utf-8")).hexdigest()
    meta: dict[str, Any] = {
        "id": safe_id,
        "url": (url or "").strip(),
        "final_url": cur_url,
        "rule_count": len(rules),
        "bytes": len(raw_bytes),
        "sha256": digest,
        "updated_at": int(time.time()),
        "ok": True,
        "error": "",
    }
    _atomic_write_text(list_path, list_text, mode=0o644)
    _atomic_write_text(meta_path, json.dumps(meta, ensure_ascii=False, indent=2) + "\n", mode=0o644)
    return meta


def _enabled_external_list_ids(external_lists: Sequence[Any] = ()) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()
    for item in external_lists or ():
        raw_id: Any = ""
        if isinstance(item, str):
            raw_id = item
        elif isinstance(item, Mapping):
            if item.get("enabled", True) is False:
                continue
            raw_id = item.get("id") or ""
        safe_id = _sanitize_external_list_id(raw_id)
        if safe_id and safe_id not in seen:
            seen.add(safe_id)
            ids.append(safe_id)
    return ids


def _load_cached_external_lists(
    external_lists: Sequence[Any] = (),
    cache_dir: str | Path = DEFAULT_EXTERNAL_LISTS_CACHE_DIR,
) -> list[tuple[str, list[str]]]:
    """Load cached rules for enabled external lists; fail open cleanly if cache dir/file is missing."""
    ids = _enabled_external_list_ids(external_lists)
    if not ids:
        return []
    cdir = Path(cache_dir) if cache_dir else Path(DEFAULT_EXTERNAL_LISTS_CACHE_DIR)
    if cdir.is_symlink() or not cdir.is_dir():
        return []
    loaded: list[tuple[str, list[str]]] = []
    for safe_id in ids:
        lp = cdir / f"{safe_id}.list"
        if lp.is_symlink() or not lp.is_file():
            continue
        try:
            rules = parse_domain_lines(
                lp.read_text(encoding="utf-8", errors="replace").splitlines(),
                limit=EXTERNAL_LIST_MAX_RULES,
            )
        except OSError:
            continue
        if rules:
            loaded.append((safe_id, rules))
    return loaded


def list_presets() -> list[dict[str, Any]]:
    """Return serializable catalog metadata in canonical UI order."""
    result: list[dict[str, Any]] = []
    for pid in PRESET_ORDER:
        p = PRESETS[pid]
        doms = list(p["domains"])
        result.append({
            "id": p["id"],
            "name": p["name"],
            "category": p["category"],
            "default_enabled": bool(p.get("default_enabled", False)),
            "domain_count": len(doms),
            "domains": doms,
        })
    return result


DOMAIN_MATCH_CACHE_MAX = 4096


class DomainMatcher:
    """Fast O(labels) exact + suffix matcher where `exclude_domains` always win."""

    __slots__ = (
        "_exact",
        "_suffix",
        "_exclude_exact",
        "_exclude_suffix",
        "_rule_count",
        "_match_cache",
    )

    def __init__(
        self,
        presets: Sequence[str] = (),
        custom_domains: Sequence[str] = (),
        exclude_domains: Sequence[str] = (),
        extra_rules: Sequence[str] = (),
        *,
        default_excludes_enabled: bool = True,
        external_lists: Sequence[Any] = (),
        external_lists_cache_dir: str | Path = DEFAULT_EXTERNAL_LISTS_CACHE_DIR,
        custom_blocks: Sequence[Any] = (),
    ) -> None:
        self._exact: dict[str, str] = {}
        self._suffix: dict[str, str] = {}
        self._exclude_exact: set[str] = set()
        self._exclude_suffix: set[str] = set()
        self._match_cache: dict[str, tuple[bool, str]] = {}

        norm_blocks = normalize_custom_blocks(custom_blocks)
        enabled_cb_domains = _enabled_custom_block_domains(norm_blocks)
        override_domains = list(custom_domains or ()) + enabled_cb_domains

        merged_excludes = effective_exclude_domains(
            exclude_domains,
            custom_domains=override_domains,
            default_excludes_enabled=bool(default_excludes_enabled),
        )
        for norm in merged_excludes:
            is_exact, host = split_rule(norm)
            if is_exact:
                self._exclude_exact.add(host)
            else:
                self._exclude_suffix.add(host)

        for pid in presets or ():
            if not isinstance(pid, str):
                continue
            preset = PRESETS.get(pid.strip())
            if not preset:
                continue
            self._add_rules(preset["domains"], preset["id"])

        for cb in norm_blocks:
            if cb["enabled"]:
                self._add_rules(cb["domains"], cb["id"], overwrite=False)

        for safe_id, ext_rules in _load_cached_external_lists(external_lists, external_lists_cache_dir):
            self._add_rules(ext_rules, f"ext:{safe_id}", overwrite=False)

        self._add_rules(custom_domains or (), "custom", overwrite=False)
        self._add_rules(extra_rules or (), "list", overwrite=False)
        self._rule_count = len(self._exact) + len(self._suffix)

    def _add_rules(self, rules: Iterable[str], tag: str, *, overwrite: bool = True) -> None:
        for raw in rules:
            norm = normalize_domain_rule(raw)
            if not norm:
                continue
            is_exact, host = split_rule(norm)
            if is_exact:
                if overwrite or host not in self._exact:
                    self._exact[host] = tag
            else:
                if overwrite or host not in self._suffix:
                    self._suffix[host] = tag

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None) -> DomainMatcher:
        cfg = config if isinstance(config, Mapping) else {}
        presets = cfg.get("presets")
        custom = cfg.get("custom_domains")
        exclude = cfg.get("exclude_domains")
        ext_lists = cfg.get("external_lists")
        custom_blocks = cfg.get("custom_blocks")
        cache_dir = str(cfg.get("external_lists_cache_dir") or DEFAULT_EXTERNAL_LISTS_CACHE_DIR)
        def_excl = bool(cfg.get("default_excludes_enabled", True))
        return cls(
            presets=list(presets) if isinstance(presets, (list, tuple)) else (),
            custom_domains=list(custom) if isinstance(custom, (list, tuple)) else (),
            exclude_domains=list(exclude) if isinstance(exclude, (list, tuple)) else (),
            default_excludes_enabled=def_excl,
            external_lists=list(ext_lists) if isinstance(ext_lists, (list, tuple)) else (),
            external_lists_cache_dir=cache_dir,
            custom_blocks=list(custom_blocks) if isinstance(custom_blocks, (list, tuple)) else (),
        )

    @classmethod
    def from_domain_list_file(
        cls,
        path: str | Path,
        exclude_domains: Sequence[str] = (),
        presets: Sequence[str] = (),
        *,
        default_excludes_enabled: bool = True,
        custom_blocks: Sequence[Any] = (),
    ) -> DomainMatcher:
        """Build a matcher from a compiled domains file, optionally preserving preset & custom block tags."""
        extra: list[str] = []
        p = Path(path)
        if p.is_file():
            try:
                extra = parse_domain_lines(p.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                extra = []
        # Populate built-in presets & enabled custom blocks first, then add remaining rules under "custom"
        matcher = cls(
            presets=presets,
            exclude_domains=exclude_domains,
            default_excludes_enabled=bool(default_excludes_enabled),
            custom_blocks=custom_blocks,
        )
        for rule in extra:
            is_exact, host = split_rule(rule)
            if is_exact:
                matcher._exact.setdefault(host, "custom")
            else:
                matcher._suffix.setdefault(host, "custom")
        matcher._rule_count = len(matcher._exact) + len(matcher._suffix)
        matcher._match_cache.clear()
        return matcher

    @property
    def rule_count(self) -> int:
        return self._rule_count

    def clear_cache(self) -> None:
        self._match_cache.clear()

    def is_excluded(self, hostname: str) -> bool:
        """Return True if `hostname` is excluded by `exclude_domains`."""
        host = (hostname or "").strip().lower().rstrip(".")
        if not host:
            return False
        if host in self._exclude_exact:
            return True
        if not self._exclude_suffix:
            return False
        cur = host
        while cur:
            if cur in self._exclude_suffix:
                return True
            dot = cur.find(".")
            if dot < 0:
                break
            cur = cur[dot + 1:]
        return False

    def match(self, hostname: str) -> tuple[bool, str]:
        """Match `hostname` against enabled rules; returns `(matched, preset_id)`."""
        if not hostname:
            return False, ""
        cache = self._match_cache
        hit = cache.get(hostname)
        if hit is not None:
            return hit
        host = hostname.strip().lower().rstrip(".")
        if not host or len(host) > MAX_DOMAIN_LEN:
            res = (False, "")
        elif self.is_excluded(host):
            # Exclusions always take highest precedence
            res = (False, "")
        else:
            tag = self._exact.get(host)
            if tag is not None:
                res = (True, tag)
            else:
                res = (False, "")
                if self._suffix:
                    cur = host
                    suffix = self._suffix
                    while cur:
                        stag = suffix.get(cur)
                        if stag is not None:
                            res = (True, stag)
                            break
                        dot = cur.find(".")
                        if dot < 0:
                            break
                        cur = cur[dot + 1:]
        if len(cache) >= DOMAIN_MATCH_CACHE_MAX:
            cache.clear()
        cache[hostname] = res
        return res


def compile_domain_list(
    presets: Sequence[str] = (),
    custom_domains: Sequence[str] = (),
    exclude_domains: Sequence[str] = (),
    *,
    default_excludes_enabled: bool = True,
    external_lists: Sequence[Any] = (),
    external_lists_cache_dir: str | Path = DEFAULT_EXTERNAL_LISTS_CACHE_DIR,
    custom_blocks: Sequence[Any] = (),
) -> list[str]:
    """Return deduplicated, sorted list of `domain` / `full:domain` rules for dnsdist & proxy.

    Note: `sni-domains.list` contains only positive match rules; full/parent
    exclusions are pruned here, whereas child subdomain carve-outs under an
    active parent suffix preset are enforced by `DomainMatcher` in `sni_proxy.py`
    (and require either negative exclusion rules in dnsdist or disabling the
    parent suffix rule to suppress DNS spoofing for that child).
    """
    norm_blocks = normalize_custom_blocks(custom_blocks)
    enabled_cb_domains = _enabled_custom_block_domains(norm_blocks)
    override_domains = list(custom_domains or ()) + enabled_cb_domains

    excl_exact: set[str] = set()
    excl_suffix: set[str] = set()
    merged_excludes = effective_exclude_domains(
        exclude_domains,
        custom_domains=override_domains,
        default_excludes_enabled=bool(default_excludes_enabled),
    )
    for norm in merged_excludes:
        is_exact, host = split_rule(norm)
        if is_exact:
            excl_exact.add(host)
        else:
            excl_suffix.add(host)

    def _rule_excluded(is_exact: bool, host: str) -> bool:
        if host in excl_exact and is_exact:
            return True
        cur = host
        while cur:
            if cur in excl_suffix:
                return True
            dot = cur.find(".")
            if dot < 0:
                break
            cur = cur[dot + 1:]
        return False

    suffix_set: set[str] = set()
    exact_set: set[str] = set()

    def _ingest(rules: Iterable[str]) -> None:
        for raw in rules:
            norm = normalize_domain_rule(raw)
            if not norm:
                continue
            is_exact, host = split_rule(norm)
            if _rule_excluded(is_exact, host):
                continue
            if is_exact:
                exact_set.add(host)
            else:
                suffix_set.add(host)

    for pid in presets or ():
        if isinstance(pid, str) and pid.strip() in PRESETS:
            _ingest(PRESETS[pid.strip()]["domains"])
    for cb in norm_blocks:
        if cb["enabled"]:
            _ingest(cb["domains"])
    for _safe_id, ext_rules in _load_cached_external_lists(external_lists, external_lists_cache_dir):
        _ingest(ext_rules)
    _ingest(custom_domains or ())

    # Suffix match subsumes an identical exact rule (and any subdomain covered by an existing suffix)
    def _covered_by_suffix(host: str) -> bool:
        cur = host
        while cur:
            if cur in suffix_set:
                return True
            dot = cur.find(".")
            if dot < 0:
                break
            cur = cur[dot + 1:]
        return False

    def _strict_parent_in_suffix(host: str) -> bool:
        dot = host.find(".")
        while dot >= 0:
            parent = host[dot + 1:]
            if parent in suffix_set:
                return True
            dot = host.find(".", dot + 1)
        return False

    pruned_suffix = sorted(h for h in suffix_set if not _strict_parent_in_suffix(h))
    pruned_exact = sorted(h for h in exact_set if not _covered_by_suffix(h))

    compiled = pruned_suffix + [f"full:{h}" for h in pruned_exact]
    return compiled


def active_isolate_domains(
    isolate_domains: Sequence[str] = DEFAULT_ISOLATE_DOMAINS,
    *,
    matcher: DomainMatcher | None = None,
) -> list[str]:
    """Return normalized isolate rules that are active under `matcher` (or all normalized if matcher is None)."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in isolate_domains or ():
        norm = normalize_domain_rule(raw)
        if not norm or norm in seen:
            continue
        if matcher is not None:
            _, host = split_rule(norm)
            if not matcher.match(host)[0]:
                continue
        seen.add(norm)
        out.append(norm)
    return out


def format_domain_list_text(
    rules: Sequence[str],
    presets: Sequence[str] = (),
    isolate_domains: Sequence[str] = (),
) -> str:
    """Format compiled rules as a clean comment-headed file for `/etc/godns/sni-domains.list`."""
    active_presets = [p for p in presets if isinstance(p, str) and p in PRESETS]
    lines = [
        "# goDNS pro SNI Proxy — compiled domain list",
        f"# Active presets: {', '.join(active_presets) if active_presets else 'none'}",
        f"# Total rules: {len(rules)}",
        "# Format: <domain> (suffix match) or full:<domain> (exact match)",
    ]
    for raw_iso in isolate_domains or ():
        norm_iso = normalize_domain_rule(raw_iso)
        if norm_iso:
            lines.append(f"# isolate: {norm_iso}")
    lines.extend(rules)
    return "\n".join(lines) + "\n"


def _assert_no_symlink(path: Path) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError(f"refusing symlink path: {path}")


def _atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    _assert_no_symlink(path)
    if not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        os.chmod(tmp_str, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_str, mode)
        os.replace(tmp_str, path)
    except Exception:
        try:
            os.unlink(tmp_str)
        except OSError:
            pass
        raise


def compile_from_config_dict(cfg: Mapping[str, Any] | None) -> list[str]:
    """Compile sorted positive domain rules directly from an SNI config mapping."""
    c = cfg if isinstance(cfg, Mapping) else {}
    presets = c.get("presets") if isinstance(c.get("presets"), (list, tuple)) else []
    custom = c.get("custom_domains") if isinstance(c.get("custom_domains"), (list, tuple)) else []
    exclude = c.get("exclude_domains") if isinstance(c.get("exclude_domains"), (list, tuple)) else []
    ext_lists = c.get("external_lists") if isinstance(c.get("external_lists"), (list, tuple)) else []
    custom_blocks = c.get("custom_blocks") if isinstance(c.get("custom_blocks"), (list, tuple)) else []
    cache_dir = str(c.get("external_lists_cache_dir") or DEFAULT_EXTERNAL_LISTS_CACHE_DIR)
    def_excl = bool(c.get("default_excludes_enabled", True))
    return compile_domain_list(
        presets=presets,
        custom_domains=custom,
        exclude_domains=exclude,
        default_excludes_enabled=def_excl,
        external_lists=ext_lists,
        external_lists_cache_dir=cache_dir,
        custom_blocks=custom_blocks,
    )


def compile_from_config_file(config_path: str | Path, out_path: str | Path) -> list[str]:
    """Read SNI JSON config, compile domain list + `# isolate:` annotations, and atomically write `out_path`."""
    cfg: dict[str, Any] = {}
    cp = Path(config_path)
    op = Path(out_path)
    _assert_no_symlink(cp)
    _assert_no_symlink(op)
    if cp.is_file():
        loaded = json.loads(cp.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cfg = loaded
    presets = cfg.get("presets") if isinstance(cfg.get("presets"), list) else []
    raw_iso = cfg.get("isolate_domains") if isinstance(cfg.get("isolate_domains"), (list, tuple)) else DEFAULT_ISOLATE_DOMAINS
    rules = compile_from_config_dict(cfg)
    matcher = DomainMatcher.from_config(cfg)
    iso_rules = active_isolate_domains(raw_iso, matcher=matcher)
    text = format_domain_list_text(rules, presets=presets, isolate_domains=iso_rules)
    _atomic_write_text(op, text, mode=0o644)
    return rules


def _cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="goDNS pro SNI Proxy service catalog & list compiler")
    parser.add_argument("--compile", action="store_true", help="Compile sni-config.json into sni-domains.list")
    parser.add_argument("--config", default="/etc/godns/sni-config.json", help="Path to SNI JSON config")
    parser.add_argument("--out", default="/etc/godns/sni-domains.list", help="Output domain list path")
    parser.add_argument("--list-presets", action="store_true", help="Print preset catalog as JSON")
    parser.add_argument("--validate", default="", help="Validate a single domain rule and exit 0/1")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.list_presets:
        sys.stdout.write(json.dumps({"presets": list_presets()}, ensure_ascii=False, indent=2) + "\n")
        return 0
    if args.validate:
        norm = normalize_domain_rule(args.validate)
        if norm:
            sys.stdout.write(norm + "\n")
            return 0
        return 1
    if args.compile:
        rules = compile_from_config_file(args.config, args.out)
        sys.stdout.write(json.dumps({"ok": True, "count": len(rules), "out": args.out}) + "\n")
        return 0
    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
