#!/usr/bin/env python3
"""goDNS Pro — Curated SNI Proxy Service Catalog, Validator & Domain Matcher.

100% Python 3 stdlib, zero side effects on import.
Provides turnkey service presets (AI assistants, developer IDEs, media/work),
strict domain-rule validation, O(labels) exact + suffix + exclusion matching,
and deterministic compilation to `/etc/godns/sni-domains.list` for both
`sni_proxy.py` and `dnsdist` spoof rules.

CLI usage:
    python3 sni_catalog.py --compile --config /etc/godns/sni-config.json --out /etc/godns/sni-domains.list
    python3 sni_catalog.py --list-presets
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
import tempfile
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
    "media_work",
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
        ),
    },
    "dev_ai": {
        "id": "dev_ai",
        "name": "Cursor, Copilot, Perplexity & AI IDEs",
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
        ),
    },
    "media_work": {
        "id": "media_work",
        "name": "Spotify, Notion, Figma, Canva & DeepL",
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
        ),
    },
}

_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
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
MAX_DOMAIN_LEN = 253
MAX_CUSTOM_DOMAINS = 5000
MAX_EXCLUDE_DOMAINS = 5000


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


class DomainMatcher:
    """Fast O(labels) exact + suffix matcher where `exclude_domains` always win."""

    __slots__ = (
        "_exact",
        "_suffix",
        "_exclude_exact",
        "_exclude_suffix",
        "_rule_count",
    )

    def __init__(
        self,
        presets: Sequence[str] = (),
        custom_domains: Sequence[str] = (),
        exclude_domains: Sequence[str] = (),
        extra_rules: Sequence[str] = (),
    ) -> None:
        self._exact: dict[str, str] = {}
        self._suffix: dict[str, str] = {}
        self._exclude_exact: set[str] = set()
        self._exclude_suffix: set[str] = set()

        for raw in exclude_domains or ():
            norm = normalize_domain_rule(raw)
            if not norm:
                continue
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

        self._add_rules(custom_domains or (), "custom")
        self._add_rules(extra_rules or (), "list")
        self._rule_count = len(self._exact) + len(self._suffix)

    def _add_rules(self, rules: Iterable[str], tag: str) -> None:
        for raw in rules:
            norm = normalize_domain_rule(raw)
            if not norm:
                continue
            is_exact, host = split_rule(norm)
            if is_exact:
                self._exact[host] = tag
            else:
                self._suffix[host] = tag

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None) -> DomainMatcher:
        cfg = config if isinstance(config, Mapping) else {}
        presets = cfg.get("presets")
        custom = cfg.get("custom_domains")
        exclude = cfg.get("exclude_domains")
        return cls(
            presets=list(presets) if isinstance(presets, (list, tuple)) else (),
            custom_domains=list(custom) if isinstance(custom, (list, tuple)) else (),
            exclude_domains=list(exclude) if isinstance(exclude, (list, tuple)) else (),
        )

    @classmethod
    def from_domain_list_file(
        cls,
        path: str | Path,
        exclude_domains: Sequence[str] = (),
        presets: Sequence[str] = (),
    ) -> DomainMatcher:
        """Build a matcher from a compiled domains file, optionally preserving preset tags."""
        extra: list[str] = []
        p = Path(path)
        if p.is_file():
            try:
                extra = parse_domain_lines(p.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                extra = []
        # Populate preset tags first, then add any remaining rules from the file under "custom"
        matcher = cls(presets=presets, exclude_domains=exclude_domains)
        for rule in extra:
            is_exact, host = split_rule(rule)
            if is_exact:
                matcher._exact.setdefault(host, "custom")
            else:
                matcher._suffix.setdefault(host, "custom")
        matcher._rule_count = len(matcher._exact) + len(matcher._suffix)
        return matcher

    @property
    def rule_count(self) -> int:
        return self._rule_count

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
        host = (hostname or "").strip().lower().rstrip(".")
        if not host or len(host) > MAX_DOMAIN_LEN:
            return False, ""
        # Exclusions always take highest precedence
        if self.is_excluded(host):
            return False, ""
        # Exact (`full:`) match
        tag = self._exact.get(host)
        if tag is not None:
            return True, tag
        # Most-specific suffix match
        if self._suffix:
            cur = host
            while cur:
                stag = self._suffix.get(cur)
                if stag is not None:
                    return True, stag
                dot = cur.find(".")
                if dot < 0:
                    break
                cur = cur[dot + 1:]
        return False, ""


def compile_domain_list(
    presets: Sequence[str] = (),
    custom_domains: Sequence[str] = (),
    exclude_domains: Sequence[str] = (),
) -> list[str]:
    """Return deduplicated, sorted list of `domain` / `full:domain` rules for dnsdist & proxy.

    Note: `sni-domains.list` contains only positive match rules; full/parent
    exclusions are pruned here, whereas child subdomain carve-outs under an
    active parent suffix preset are enforced by `DomainMatcher` in `sni_proxy.py`
    (and require either negative exclusion rules in dnsdist or disabling the
    parent suffix rule to suppress DNS spoofing for that child).
    """
    excl_exact: set[str] = set()
    excl_suffix: set[str] = set()
    for raw in exclude_domains or ():
        norm = normalize_domain_rule(raw)
        if not norm:
            continue
        is_exact, host = split_rule(norm)
        if is_exact:
            excl_exact.add(host)
        else:
            excl_suffix.add(host)

    def _rule_excluded(is_exact: bool, host: str) -> bool:
        if host in excl_exact and (is_exact or host in excl_exact):
            # If the exclude rule is exact (`full:a.com`), drop exact `full:a.com`
            # (keep suffix `a.com` only if it matches subdomains, unless `a.com` itself is suffix-excluded)
            if is_exact:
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


def format_domain_list_text(
    rules: Sequence[str],
    presets: Sequence[str] = (),
) -> str:
    """Format compiled rules as a clean comment-headed file for `/etc/godns/sni-domains.list`."""
    active_presets = [p for p in presets if isinstance(p, str) and p in PRESETS]
    lines = [
        "# goDNS Pro SNI Proxy — compiled domain list",
        f"# Active presets: {', '.join(active_presets) if active_presets else 'none'}",
        f"# Total rules: {len(rules)}",
        "# Format: <domain> (suffix match) or full:<domain> (exact match)",
    ]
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


def compile_from_config_file(config_path: str | Path, out_path: str | Path) -> list[str]:
    """Read SNI JSON config, compile domain list, and atomically write `out_path`."""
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
    custom = cfg.get("custom_domains") if isinstance(cfg.get("custom_domains"), list) else []
    exclude = cfg.get("exclude_domains") if isinstance(cfg.get("exclude_domains"), list) else []
    rules = compile_domain_list(presets=presets, custom_domains=custom, exclude_domains=exclude)
    text = format_domain_list_text(rules, presets=presets)
    _atomic_write_text(op, text, mode=0o644)
    return rules


def _cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="goDNS Pro SNI Proxy service catalog & list compiler")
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
