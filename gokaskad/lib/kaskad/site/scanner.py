"""Three-layer anti-tampering static site scanner and SHA-256 tree manifest (Wave 2, [q37]).

Scans an extracted static site directory in staging BEFORE it can be promoted to the live web root:
  - Layer 1 (code_xss): executable server scripts, eval/Function/string-timer execution, inline event handlers
    (on*=), javascript:/vbscript:/data:text/html URIs, external <script src="http...|//...">, external
    <meta http-equiv="refresh">, <script> inside SVG, and obfuscated JS payloads.
  - Layer 2 (ads_trackers): external analytics/ad networks, crypto-miners, external <iframe>/<embed>/<object>,
    external <form action>, and external asset Referer leaks.
  - Layer 3 (stopwords): visible text, <title>, <meta>, and alt/title attributes for VPN/proxy/circumvention,
    casino/betting, political/extremist, and crypto-scam/fundraising terms (RU & EN).

Also builds and verifies the SHA-256 file manifest of the promoted live web root for ``site.ops.check``.
"""

import base64
import hashlib
import html
import os
import re
import stat
import urllib.parse

TEXT_READ_MAX = 2 * 1024 * 1024     # 2 MiB per text file scanned
MAX_FINDINGS = 60                   # cap total detailed findings returned in report

_TEXT_EXTS = (".html", ".htm", ".js", ".mjs", ".cjs", ".css", ".svg", ".xml", ".json", ".txt")
_HTML_EXTS = (".html", ".htm", ".svg", ".xhtml")
_JS_EXTS = (".js", ".mjs", ".cjs")
_CSS_EXTS = (".css",)
_SERVER_EXEC_EXTS = (
    ".php", ".php3", ".php4", ".php5", ".phtml", ".phar",
    ".cgi", ".pl", ".py", ".rb", ".sh", ".bash", ".jsp", ".asp", ".aspx",
)

_FORMAT_LABELS = {
    ".html": "HTML", ".htm": "HTML", ".css": "CSS", ".js": "JS", ".mjs": "JS", ".cjs": "JS",
    ".webp": "WebP", ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".svg": "SVG",
    ".gif": "GIF", ".avif": "AVIF", ".ico": "ICO",
    ".woff2": "WOFF2", ".woff": "WOFF", ".ttf": "TTF",
}

# ── Layer 1: Code & XSS patterns ───────────────────────────────────────────

_RE_EVAL = re.compile(r"(?<![A-Za-z0-9_$.])(?:eval|Function)\s*\(")
_RE_STR_TIMER = re.compile(r"\b(?:setTimeout|setInterval)\s*\(\s*['\"`]")
_RE_INLINE_EVENT = re.compile(
    r"""<[A-Za-z](?:[^>"']|'[^']*'|"[^"]*")*?\s(on[a-z]{2,24})\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""",
    re.I | re.S,
)
_RE_PASSWORD_INPUT = re.compile(
    r"""<input\b(?:[^>"']|'[^']*'|"[^"]*")*?\btype\s*=\s*(?:['"]\s*password\s*['"]|password(?=[/\s>]))""",
    re.I | re.S,
)
_RE_SVG_DATA_URI = re.compile(
    r"""(?:"\s*data\s*:\s*image/svg\+xml\s*((?:;[A-Za-z0-9charset=._+-]+)*)\s*,([^"]*)"|'\s*data\s*:\s*image/svg\+xml\s*((?:;[A-Za-z0-9charset=._+-]+)*)\s*,([^']*)'|data\s*:\s*image/svg\+xml\s*((?:;[A-Za-z0-9charset=._+-]+)*)\s*,([^'")\s>]+))""",
    re.I,
)
_RE_SVG_DANGER = re.compile(
    r"""(?:<\s*script\b|<\s*foreignObject\b|\bon[a-z]{2,24}\s*=|(?:javascript|vbscript)\s*:)""",
    re.I,
)
_BENIGN_ONCLICK_FORBIDDEN = re.compile(
    r"""(?:\beval\b|\bFunction\b|\bfetch\b|\bXMLHttpRequest\b|\bsendBeacon\b|\bimport\b"""
    r"""|\bcookie\b|\blocalStorage\b|\bsessionStorage\b|\bindexedDB\b|\blocation\b"""
    r"""|\bwindow\.open\b|\bdocument\.write|\binnerHTML\b|\bouterHTML\b|\binsertAdjacent"""
    r"""|\bcreateElement\b|\batob\b|\bbtoa\b|\bfromCharCode\b|\bunescape\b"""
    r"""|https?:|//|javascript:|vbscript:|data:|\[)""",
    re.I,
)
_BENIGN_ONCLICK_STMTS = (
    re.compile(
        r"""^(?:this|event\.currentTarget|(?:window\.)?document\.(?:body|documentElement"""
        r"""|getElementById\(\s*['"][A-Za-z0-9_-]{1,64}['"]\s*\)"""
        r"""|querySelector\(\s*['"][A-Za-z0-9_.# -]{1,64}['"]\s*\)))"""
        r"""(?:\.parentElement|\.nextElementSibling)?"""
        r"""\.classList\.(?:toggle|add|remove)\(\s*['"][A-Za-z0-9_-]{1,64}['"](?:\s*,\s*(?:true|false))?\s*\)$"""
    ),
    re.compile(
        r"""^(?:this|(?:window\.)?document\.getElementById\(\s*['"][A-Za-z0-9_-]{1,64}['"]\s*\))"""
        r"""\.hidden\s*=\s*(?:true|false|!(?:this\.hidden"""
        r"""|(?:window\.)?document\.getElementById\(\s*['"][A-Za-z0-9_-]{1,64}['"]\s*\)\.hidden))$"""
    ),
    re.compile(
        r"""^(?:window\.)?scrollTo\(\s*(?:0\s*,\s*0|\{\s*top\s*:\s*0"""
        r"""(?:\s*,\s*behavior\s*:\s*['"](?:smooth|auto|instant)['"])?\s*\})\s*\)$"""
    ),
    re.compile(r"""^(?:toggle|open|close|show|hide|switch)[A-Z_][A-Za-z0-9_]{0,40}\(\s*(?:['"][A-Za-z0-9_-]{1,32}['"])?\s*\)$"""),
    re.compile(r"""^event\.(?:preventDefault|stopPropagation)\(\s*\)$"""),
    re.compile(r"""^return\s+false$"""),
)
_RE_JS_URI = re.compile(
    r"""\b(?:href|src|action|formaction|data|xlink:href)\s*=\s*['"]?\s*(?:javascript|vbscript|data\s*:\s*text/html)\s*:""",
    re.I,
)
_RE_CSS_JS = re.compile(r"(?:expression\s*\(|url\s*\(\s*['\"]?\s*(?:javascript|vbscript|data\s*:\s*text/html)\s*:)", re.I)
_RE_EXT_SCRIPT = re.compile(
    r"""<script\b[^>]*?\bsrc\s*=\s*['"]\s*(?:https?:)?//([^/'">\s]+)[^'"]*['"]""",
    re.I | re.S,
)
_RE_META_REFRESH_EXT = re.compile(
    r"""<meta\b[^>]*?http-equiv\s*=\s*['"]?refresh['"]?[^>]*?content\s*=\s*['"][^'"]*?\burl\s*=\s*(?:https?:)?//""",
    re.I | re.S,
)
_RE_META_REFRESH_EXT_REV = re.compile(
    r"""<meta\b[^>]*?content\s*=\s*['"][^'"]*?\burl\s*=\s*(?:https?:)?//[^'"]*['"][^>]*?http-equiv\s*=\s*['"]?refresh['"]?""",
    re.I | re.S,
)
_RE_SVG_SCRIPT = re.compile(r"<script\b", re.I)
_RE_OBFUSCATED = re.compile(
    r"(?:\bString\.fromCharCode\s*\([^)]{20,}\)"
    r"|\batob\s*\(\s*['\"][A-Za-z0-9+/=]{40,}['\"]\s*\)"
    r"|\bunescape\s*\(\s*['\"](?:%[0-9A-Fa-f]{2}){10,}"
    r"|\b_0x[0-9a-fA-F]{4,}\b"
    r"|(?:\\x[0-9a-fA-F]{2}){12,}"
    r"|(?:\\u[0-9a-fA-F]{4}){12,})"
)
_RE_DOC_WRITE_SCRIPT = re.compile(r"\bdocument\.write(?:ln)?\s*\([^)]*<script", re.I)

# ── Layer 2: Ads, Trackers & Miners patterns ───────────────────────────────

_AD_TRACKER_HOSTS = (
    "googletagmanager.com", "google-analytics.com", "googlesyndication.com", "doubleclick.net",
    "googleadservices.com", "mc.yandex.ru", "yandex.ru/metrika", "adfox.yandex.ru",
    "connect.facebook.net", "facebook.com/tr", "static.hotjar.com", "hotjar.com",
    "clarity.ms", "vk.com/rtrg", "top-fwz1.mail.ru", "mgid.com", "propellerads.com",
    "popads.net", "popcash.net", "exoclick.com", "taboola.com", "outbrain.com",
    "adsterra.com", "hilltopads.net", "clickadu.com", "trafficstars.com",
)
_RE_AD_HOSTS = re.compile(
    r"(?:https?:)?//(?:[A-Za-z0-9.-]+\.)?(?:" + "|".join(re.escape(h) for h in _AD_TRACKER_HOSTS) + r")(?=[/'\"\s)>]|$)",
    re.I,
)
_RE_TRACKER_CALLS = re.compile(
    r"(?<![A-Za-z0-9_$])(?:gtag\s*\(\s*['\"](?:js|config|event)['\"]"
    r"|fbq\s*\(\s*['\"](?:init|track)['\"]"
    r"|ym\s*\(\s*\d{5,}\s*,\s*['\"]init['\"]"
    r"|ga\s*\(\s*['\"]create['\"]"
    r"|dataLayer\.push\s*\()",
)
_MINER_PATTERNS = (
    "coinhive", "cryptoloot", "coinimp", "minero.cc", "webminepool",
    "deepminer", "jsecoin", "cryptonight", "stratum+tcp://", "stratum+ssl://",
    "coinhive.anonymous", "miner.start(",
)
_RE_MINERS = re.compile("|".join(re.escape(p) for p in _MINER_PATTERNS), re.I)
_RE_EXT_IFRAME = re.compile(
    r"""<(?:iframe|embed|object)\b[^>]*?\b(?:src|data)\s*=\s*['"]\s*(?:https?:)?//([^/'">\s]+)""",
    re.I | re.S,
)
_RE_EXT_FORM = re.compile(
    r"""<form\b[^>]*?\baction\s*=\s*['"]\s*(?:https?:)?//([^/'">\s]+)""",
    re.I | re.S,
)
_RE_UNSAFE_REFERRER_META = re.compile(
    r"""<meta\b[^>]*?name\s*=\s*['"]?referrer['"]?[^>]*?content\s*=\s*['"]?(?:unsafe-url|origin-when-cross-origin|always)['"]?""",
    re.I | re.S,
)
_RE_EXT_ASSET_TAG = re.compile(
    r"""<(img|link|audio|video|source)\b((?:[^>"']|'[^']*'|"[^"]*")*?\b(?:src|href)\s*=\s*['"]\s*(?:https?:)?//([^/'">\s]+)[^'"]*['"](?:[^>"']|'[^']*'|"[^"]*")*)>""",
    re.I | re.S,
)
_RE_LINK_REL = re.compile(r"""\brel\s*=\s*(?:['"]([^'"]+)['"]|([^\s>]+))""", re.I)
_RE_NO_REFERRER_ATTR = re.compile(r"""referrerpolicy\s*=\s*['"]?no-referrer['"]?""", re.I)
_RE_CSS_EXT_URL = re.compile(r"""url\s*\(\s*['"]?\s*(?:https?:)?//([^/'")\s]+)""", re.I)
_SAFE_FONT_HOSTS = ("fonts.googleapis.com", "fonts.gstatic.com")
_SAFE_FONT_LINK_RELS = frozenset(("stylesheet", "preconnect", "dns-prefetch", "preload"))

# ── Layer 3: Stop-Words (VPN, Casino, Politics, Crypto-Scam / Fundraising) ─

_STOPWORD_GROUPS = (
    ("vpn_proxy", re.compile(
        r"(?<![A-Za-z0-9_])(?:"
        r"vpn|vless|vmess|xray|sing-box|singbox|shadowsocks|trojan-gfw|wireguard|amnezia(?:wg)?|"
        r"hysteria2?|3x-ui|x-ui|marzban|outline\s+vpn|tor\s+browser|proxy\s+server|socks5\s+proxy"
        r")(?![A-Za-z0-9_])",
        re.I,
    )),
    ("vpn_proxy_ru", re.compile(
        r"(?<![А-Яа-яЁёA-Za-z0-9_])(?:"  # i18n: skip — Russian stop-word boundary for decoy scanner
        r"впн|прокси-сервер|обход\w*\s+блокиров\w*|антизапрет\w*|роскомнадзор\w*|"  # i18n: skip — Russian VPN stop-words
        r"купить\s+прокси|скачать\s+впн"  # i18n: skip — Russian VPN stop-words
        r")(?![А-Яа-яЁёA-Za-z0-9_])",  # i18n: skip — Russian stop-word boundary
        re.I,
    )),
    ("casino_betting", re.compile(
        r"(?<![A-Za-z0-9_])(?:"
        r"online\s+casino|casino\s+bonus|sports?\s+betting|free\s+spins|slot\s+machine|"
        r"1xbet|1win|melbet|fonbet|parimatch|betboom|stake\.com|pokerstars"
        r")(?![A-Za-z0-9_])",
        re.I,
    )),
    ("casino_betting_ru", re.compile(
        r"(?<![А-Яа-яЁёA-Za-z0-9_])(?:"  # i18n: skip — Russian stop-word boundary
        r"онлайн[- ]казино|казино\s+вулкан|букмекер\w*|ставк\w+\s+на\s+спорт|"  # i18n: skip — Russian casino stop-words
        r"фриспин\w*|игровые\s+автоматы|азартн\w+\s+игр\w*|рулетк\w+\s+на\s+деньги"  # i18n: skip — Russian casino stop-words
        r")(?![А-Яа-яЁёA-Za-z0-9_])",  # i18n: skip — Russian stop-word boundary
        re.I,
    )),
    ("politics", re.compile(
        r"(?<![А-Яа-яЁёA-Za-z0-9_])(?:"  # i18n: skip — Russian stop-word boundary
        r"оппозици\w+|митинг\w*|иноагент\w*|экстремиз\w+|петици\w+|"  # i18n: skip — Russian political stop-words
        r"политзаключен\w+|мобилизаци\w+|санкци\w+\s+против"  # i18n: skip — Russian political stop-words
        r")(?![А-Яа-яЁёA-Za-z0-9_])",  # i18n: skip — Russian stop-word boundary
        re.I,
    )),
    ("politics_en", re.compile(
        r"(?<![A-Za-z0-9_])(?:"
        r"political\s+campaign|election\s+rally|regime\s+change|sanctions\s+evasion|armed\s+forces\s+donate"
        r")(?![A-Za-z0-9_])",
        re.I,
    )),
    ("scam_fundraising", re.compile(
        r"(?<![A-Za-z0-9_])(?:"
        r"crypto\s+airdrop|claim\s+airdrop|seed\s+phrase|recovery\s+phrase|connect\s+wallet\s+to\s+claim|"
        r"token\s+presale|double\s+your\s+(?:btc|bitcoin|eth|crypto)|donate\s+crypto|urgent\s+fundraising"
        r")(?![A-Za-z0-9_])",
        re.I,
    )),
    ("scam_fundraising_ru", re.compile(
        r"(?<![А-Яа-яЁёA-Za-z0-9_])(?:"  # i18n: skip — Russian stop-word boundary
        r"сид[- ]фраз\w*|раздач\w+\s+крипт\w*|удвоени\w+\s+(?:биткоин|крипт)\w*|"  # i18n: skip — Russian scam stop-words
        r"сбор\s+средств|срочн\w+\s+сбор\s+денег|пожертвован\w+\s+на\s+карту"  # i18n: skip — Russian fundraising stop-words
        r")(?![А-Яа-яЁёA-Za-z0-9_])",  # i18n: skip — Russian stop-word boundary
        re.I,
    )),
)

_RE_STRIP_SCRIPT_STYLE = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.I | re.S)
_RE_STRIP_COMMENTS = re.compile(r"<!--.*?-->", re.S)
_RE_META_CONTENT = re.compile(
    r"""<meta\b[^>]*?(?:name|property)\s*=\s*['"](?:description|keywords|og:title|og:description|twitter:title|twitter:description)['"][^>]*?\bcontent\s*=\s*['"]([^'"]+)['"]""",
    re.I | re.S,
)
_RE_ALT_TITLE = re.compile(r"""\b(?:alt|title)\s*=\s*['"]([^'"]+)['"]""", re.I)
_RE_TAGS = re.compile(r"""<(?:[^>"']|'[^']*'|"[^"]*")*>""")
_RE_DATA_URI_BLOB = re.compile(
    r"""(?:"\s*data\s*:\s*image/[A-Za-z0-9.+-]+[^"]*"|'\s*data\s*:\s*image/[A-Za-z0-9.+-]+[^']*'|data\s*:\s*image/[A-Za-z0-9.+-]+[^'"\s)>]*)""",
    re.I,
)


def _is_benign_inline_event(attr_name, raw_val):
    if (attr_name or "").lower() != "onclick":
        return False
    val = (raw_val or "").strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        val = val[1:-1]
    code = html.unescape(val).strip()
    if not code or len(code) > 220 or "\n" in code or "\r" in code:
        return False
    if _BENIGN_ONCLICK_FORBIDDEN.search(code):
        return False
    stmts = [s.strip() for s in code.split(";") if s.strip()]
    if not stmts or len(stmts) > 3:
        return False
    return all(any(rx.match(st) for rx in _BENIGN_ONCLICK_STMTS) for st in stmts)


def _svg_data_uri_is_dangerous(meta, payload):
    raw_meta = (meta or "").lower()
    body = html.unescape(payload or "").strip()
    decoded = ""
    if ";base64" in raw_meta:
        try:
            padded = body + ("=" * ((4 - len(body) % 4) % 4))
            decoded = base64.b64decode(padded, validate=False).decode("utf-8", "replace")
        except Exception:
            return True
    else:
        decoded = urllib.parse.unquote(body)
    return bool(_RE_SVG_DANGER.search(decoded) or _RE_SVG_DANGER.search(body))


def _is_safe_font_link(tag_name, attrs, host):
    if (tag_name or "").lower() != "link":
        return False
    if (host or "").strip().lower() not in _SAFE_FONT_HOSTS:
        return False
    m = _RE_LINK_REL.search(attrs or "")
    if not m:
        return False
    rels = [tok.strip().lower() for tok in (m.group(1) or m.group(2) or "").split() if tok.strip()]
    return bool(rels) and all(tok in _SAFE_FONT_LINK_RELS for tok in rels)


def _line_of(text, pos):
    return text.count("\n", 0, max(0, pos)) + 1


def _snippet(text, start, end):
    raw = text[max(0, start - 16):min(len(text), end + 24)]
    clean = " ".join(raw.split())
    return clean[:96]


def _extract_visible_text(raw_html):
    no_comments = _RE_STRIP_COMMENTS.sub(" ", raw_html)
    scrubbed = _RE_DATA_URI_BLOB.sub(" ", no_comments)
    metas = " ".join(m.group(1) for m in _RE_META_CONTENT.finditer(scrubbed))
    attrs = " ".join(m.group(1) for m in _RE_ALT_TITLE.finditer(scrubbed))
    body = _RE_STRIP_SCRIPT_STYLE.sub(" ", scrubbed)
    visible = _RE_TAGS.sub(" ", body)
    return html.unescape(" ".join((visible, metas, attrs)))


def scan_tree(root_dir):
    """Scan an extracted static site tree across all 3 layers.

    Returns a deterministic dict with per-layer verdicts, file/byte counts, formats,
    ``ops_check`` readiness, and capped findings list.
    """
    findings = []
    counts = {"code_xss": 0, "ads_trackers": 0, "stopwords": 0}
    layer_findings = {"code_xss": [], "ads_trackers": [], "stopwords": []}
    file_count = 0
    total_bytes = 0
    formats_seen = []
    has_symlink = False
    has_well_known = False

    def add(layer, rule, rel, line, snip, severity="block"):
        counts[layer] += 1
        item = {
            "layer": layer,
            "rule": rule,
            "severity": severity,
            "file": rel,
            "line": int(line),
            "snippet": snip,
        }
        if len(layer_findings[layer]) < 20:
            layer_findings[layer].append(item)
        if len(findings) < MAX_FINDINGS:
            findings.append(item)

    if not os.path.isdir(root_dir):
        return _empty_report()

    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames.sort()
        rel_dir = os.path.relpath(dirpath, root_dir)
        if rel_dir == ".":
            rel_dir = ""
        for d in list(dirnames):
            dp = os.path.join(dirpath, d)
            if os.path.islink(dp):
                has_symlink = True
                add("code_xss", "symlink", (rel_dir + "/" + d).lstrip("/"), 1, "symlink directory")
                dirnames.remove(d)
            elif d == ".well-known" and not rel_dir:
                has_well_known = True
        for fname in sorted(filenames):
            if fname.startswith(".kaskad_"):
                continue
            fpath = os.path.join(dirpath, fname)
            rel = (rel_dir + "/" + fname).lstrip("/") if rel_dir else fname
            try:
                st = os.lstat(fpath)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                has_symlink = True
                add("code_xss", "symlink", rel, 1, "symlink file")
                continue
            if not stat.S_ISREG(st.st_mode):
                add("code_xss", "special_file", rel, 1, "non-regular file")
                continue

            file_count += 1
            total_bytes += int(st.st_size)
            _, ext = os.path.splitext(fname.lower())
            fmt = _FORMAT_LABELS.get(ext)
            if fmt and fmt not in formats_seen:
                formats_seen.append(fmt)

            if ext in _SERVER_EXEC_EXTS:
                add("code_xss", "server_script", rel, 1, fname)
                continue

            if ext not in _TEXT_EXTS:
                continue

            try:
                with open(fpath, "rb") as fh:
                    raw = fh.read(TEXT_READ_MAX + 1)
            except OSError:
                continue
            text = raw[:TEXT_READ_MAX].decode("utf-8", "replace")

            # Layer 1: Code & XSS
            if ext in _HTML_EXTS:
                for m in _RE_EXT_SCRIPT.finditer(text):
                    add("code_xss", "external_script", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
                for m in _RE_INLINE_EVENT.finditer(text):
                    if not _is_benign_inline_event(m.group(1), m.group(2)):
                        add("code_xss", "inline_event_handler", rel, _line_of(text, m.start()),
                            _snippet(text, m.start(), m.end()))
                for m in _RE_PASSWORD_INPUT.finditer(text):
                    add("code_xss", "credential_phishing_form", rel, _line_of(text, m.start()),
                        _snippet(text, m.start(), m.end()))
                for m in _RE_JS_URI.finditer(text):
                    add("code_xss", "javascript_uri", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
                for rx in (_RE_META_REFRESH_EXT, _RE_META_REFRESH_EXT_REV):
                    for m in rx.finditer(text):
                        add("code_xss", "external_meta_refresh", rel, _line_of(text, m.start()),
                            _snippet(text, m.start(), m.end()))
                if ext == ".svg":
                    for m in _RE_SVG_SCRIPT.finditer(text):
                        add("code_xss", "svg_script", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))

            if ext in _HTML_EXTS or ext in _CSS_EXTS:
                for m in _RE_SVG_DATA_URI.finditer(text):
                    s_meta = m.group(1) or m.group(3) or m.group(5) or ""
                    s_body = m.group(2) or m.group(4) or m.group(6) or ""
                    if _svg_data_uri_is_dangerous(s_meta, s_body):
                        add("code_xss", "svg_data_uri_script", rel, _line_of(text, m.start()),
                            _snippet(text, m.start(), m.end()))

            if ext in _HTML_EXTS or ext in _JS_EXTS:
                for m in _RE_EVAL.finditer(text):
                    add("code_xss", "eval_or_function", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
                for m in _RE_STR_TIMER.finditer(text):
                    add("code_xss", "string_timer_eval", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
                for m in _RE_OBFUSCATED.finditer(text):
                    add("code_xss", "obfuscated_payload", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
                for m in _RE_DOC_WRITE_SCRIPT.finditer(text):
                    add("code_xss", "document_write_script", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))

            if ext in _HTML_EXTS or ext in _CSS_EXTS:
                for m in _RE_CSS_JS.finditer(text):
                    add("code_xss", "css_script_uri", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))

            # Layer 2: Ads, Trackers & Miners
            for m in _RE_MINERS.finditer(text):
                add("ads_trackers", "crypto_miner", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
            for m in _RE_AD_HOSTS.finditer(text):
                add("ads_trackers", "ad_or_tracker_network", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
            if ext in _HTML_EXTS or ext in _JS_EXTS:
                for m in _RE_TRACKER_CALLS.finditer(text):
                    add("ads_trackers", "tracker_call", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
            if ext in _HTML_EXTS:
                for m in _RE_EXT_IFRAME.finditer(text):
                    add("ads_trackers", "external_iframe", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
                for m in _RE_EXT_FORM.finditer(text):
                    add("ads_trackers", "external_form_action", rel, _line_of(text, m.start()),
                        _snippet(text, m.start(), m.end()))
                for m in _RE_UNSAFE_REFERRER_META.finditer(text):
                    add("ads_trackers", "referer_leak_meta", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))
                for m in _RE_EXT_ASSET_TAG.finditer(text):
                    tag_name, attrs, host = m.group(1), m.group(2), m.group(3)
                    if _is_safe_font_link(tag_name, attrs, host):
                        continue
                    if not _RE_NO_REFERRER_ATTR.search(attrs):
                        add("ads_trackers", "referer_leak_asset", rel, _line_of(text, m.start()),
                            _snippet(text, m.start(), m.end()))
            if ext in _CSS_EXTS:
                for m in _RE_CSS_EXT_URL.finditer(text):
                    if (m.group(1) or "").strip().lower() in _SAFE_FONT_HOSTS:
                        continue
                    add("ads_trackers", "referer_leak_css", rel, _line_of(text, m.start()), _snippet(text, m.start(), m.end()))

            # Layer 3: Stop-Words in visible text / metadata
            if ext in _HTML_EXTS or ext == ".txt":
                vis = _extract_visible_text(text) if ext in _HTML_EXTS else text
                for grp, rx in _STOPWORD_GROUPS:
                    for m in rx.finditer(vis):
                        add("stopwords", grp, rel, 1, _snippet(vis, m.start(), m.end()))

    idx_path = os.path.join(root_dir, "index.html")
    has_index = os.path.isfile(idx_path) and not os.path.islink(idx_path)
    well_known_safe = not has_well_known and not has_symlink

    l1_ok = counts["code_xss"] == 0
    l2_ok = counts["ads_trackers"] == 0
    l3_ok = counts["stopwords"] == 0
    ops_ready = has_index and well_known_safe and file_count > 0
    all_ok = l1_ok and l2_ok and l3_ok and ops_ready

    return {
        "ok": all_ok,
        "blocked": not all_ok,
        "files": file_count,
        "bytes": total_bytes,
        "formats": formats_seen or ["HTML"],
        "has_index": has_index,
        "layers": {
            "code_xss": {
                "ok": l1_ok,
                "status": "clean" if l1_ok else "blocked",
                "count": counts["code_xss"],
                "findings": layer_findings["code_xss"],
            },
            "ads_trackers": {
                "ok": l2_ok,
                "status": "clean" if l2_ok else "blocked",
                "count": counts["ads_trackers"],
                "findings": layer_findings["ads_trackers"],
            },
            "stopwords": {
                "ok": l3_ok,
                "status": "clean" if l3_ok else "blocked",
                "count": counts["stopwords"],
                "findings": layer_findings["stopwords"],
            },
            "site_ops_check": {
                "ok": ops_ready,
                "status": "ready" if ops_ready else "blocked",
                "has_index": has_index,
                "well_known_safe": well_known_safe,
            },
        },
        "ops_check": {
            "ok": ops_ready,
            "status": "ready" if ops_ready else "blocked",
            "has_index": has_index,
            "well_known_safe": well_known_safe,
        },
        "findings": findings,
    }


def _empty_report():
    return {
        "ok": False,
        "blocked": True,
        "files": 0,
        "bytes": 0,
        "formats": [],
        "has_index": False,
        "layers": {
            "code_xss": {"ok": False, "status": "blocked", "count": 0, "findings": []},
            "ads_trackers": {"ok": True, "status": "clean", "count": 0, "findings": []},
            "stopwords": {"ok": True, "status": "clean", "count": 0, "findings": []},
            "site_ops_check": {"ok": False, "status": "blocked", "has_index": False, "well_known_safe": True},
        },
        "ops_check": {"ok": False, "status": "blocked", "has_index": False, "well_known_safe": True},
        "findings": [],
    }


# ── Live web-root SHA-256 tree manifest ────────────────────────────────────

def _hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def build_manifest(root_dir, commit_sha="", source=""):
    """Compute a deterministic SHA-256 manifest of every file in ``root_dir``."""
    files = {}
    if os.path.isdir(root_dir) and not os.path.islink(root_dir):
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d)))
            for fname in sorted(filenames):
                if fname.startswith(".kaskad_"):
                    continue
                fpath = os.path.join(dirpath, fname)
                try:
                    st = os.lstat(fpath)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                rel = os.path.relpath(fpath, root_dir).replace(os.sep, "/")
                files[rel] = _hash_file(fpath)
    overall = hashlib.sha256()
    for rel in sorted(files):
        overall.update((rel + "\0" + files[rel] + "\n").encode("utf-8"))
    return {
        "v": 1,
        "tree_sha256": overall.hexdigest(),
        "commit_sha": str(commit_sha or ""),
        "source": str(source or ""),
        "file_count": len(files),
        "files": files,
    }


def verify_manifest(root_dir, manifest):
    """Compare ``root_dir`` on disk against a recorded ``manifest`` dict.

    Returns ``{"ok": bool, "status": "verified"|"tampered"|"no_manifest", ...}``.
    """
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        return {"ok": True, "status": "no_manifest", "tree_sha256": None, "expected_sha256": None,
                "modified": [], "missing": [], "added": [], "symlinks": []}
    if not os.path.isdir(root_dir) or os.path.islink(root_dir):
        return {"ok": False, "status": "tampered", "tree_sha256": None,
                "expected_sha256": manifest.get("tree_sha256"),
                "modified": [], "missing": sorted(manifest["files"].keys()), "added": [],
                "symlinks": [root_dir] if os.path.islink(root_dir) else []}

    expected = manifest["files"]
    actual = {}
    symlinks = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        keep = []
        for d in sorted(dirnames):
            dp = os.path.join(dirpath, d)
            if os.path.islink(dp):
                symlinks.append(os.path.relpath(dp, root_dir).replace(os.sep, "/"))
            else:
                keep.append(d)
        dirnames[:] = keep
        for fname in sorted(filenames):
            if fname.startswith(".kaskad_"):
                continue
            fpath = os.path.join(dirpath, fname)
            rel = os.path.relpath(fpath, root_dir).replace(os.sep, "/")
            try:
                st = os.lstat(fpath)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                symlinks.append(rel)
                continue
            actual[rel] = _hash_file(fpath)

    overall = hashlib.sha256()
    for rel in sorted(actual):
        overall.update((rel + "\0" + actual[rel] + "\n").encode("utf-8"))
    actual_tree = overall.hexdigest()

    missing = sorted(k for k in expected if k not in actual)
    added = sorted(k for k in actual if k not in expected)
    modified = sorted(k for k in expected if k in actual and actual[k] != expected[k])
    ok = not (missing or added or modified or symlinks) and actual_tree == manifest.get("tree_sha256")
    return {
        "ok": ok,
        "status": "verified" if ok else "tampered",
        "tree_sha256": actual_tree,
        "expected_sha256": manifest.get("tree_sha256"),
        "commit_sha": manifest.get("commit_sha") or "",
        "modified": modified,
        "missing": missing,
        "added": added,
        "symlinks": symlinks,
    }
