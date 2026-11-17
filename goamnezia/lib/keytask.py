#!/usr/bin/env python3
# goAmnezia pro — установка по ключу Kaskad (EXIT-NODE-KEY-1, ТЗ gokaskad SPEC-exit-node-install-key-2026-11-10).
#
# Что делает этот файл (bash-часть — lib/keyinstall.sh, он зовёт его подкомандами):
#   check  — строгий разбор stdin и проверки продукта над заданием К8: contract, product.id, обход п. 7–9 К4 по
#            всему заданию, правила К3.5, условия (п. 11), режимы и линии, которые эта версия ставит по ключу;
#   lock   — замок установки по ключу (flock без ожидания на дескрипторе вызывающей оболочки);
#   probe  — проверки ноды п. 17–18 К4 и отметка iid (К14.1): повтор, конфликт iid, незавершённый откат, брошенная
#            установка (heal), следы продукта, занятые порты (ss и реестр К11.2);
#   marker — отметка установки по ключу в каталоге продукта (iid, сумма задания, ход, профили), без секретов; рядом —
#            снимок пакетов до установки (.key-install.pkgs);
#   registry — файл реестра портов К11.2; left — что осталось после отката (W_LEFT); terms — время отметки условий;
#   emit   — одна строка результата К9.1 в файл result.json рабочего каталога;
#   ucheck, uplan — выдача и удаление выходов на стоящем продукте (key-user-add, key-user-del; ТЗ U1–U1.2): разбор
#            stdin до 4 КиБ, имена К15, адрес выхода; ответ — {"ok","code","message","detail","exits"|"removed","missing"}.
#
# Только stdlib, запуск `python3 -I`. Секретов в argv нет: ключи выходов лежат файлами 0600 в рабочем каталоге
# (его создаёт и убирает keyinstall.sh) и попадают только в result.json, который мост печатает в stdout.
# Тексты для пользователя — из словарей lib/lang/{ru,en}.d/keyinstall.sh (копии в рабочем каталоге).
import datetime
import hashlib
import ipaddress
import json
import os
import re
import stat
import sys
import tempfile

PRODUCT = "goamnezia"
SUPPORTED = [1]
MAX_BYTES = 64 * 1024
# Выдача и удаление выходов (key-user-add, key-user-del, ТЗ U1): задание до 4 КиБ.
MAX_UBYTES = 4 * 1024
UACTIONS = ("user-add", "user-del")
# Имя выхода К15 (U1.1): k-<8 hex>-<слово>-v4|v6 и необязательный хвост — первые 4 hex SHA-256 адреса.
K15_RE = re.compile(r"k-([0-9a-f]{8})-([a-z0-9]+)-v([46])(?:-([0-9a-f]{4}))?")
# Второй IPv6 (не основной) — только при Docker 28 и новее (U1.2): docker-proxy до 28 отвечает по UDP с адреса,
# который выберет ядро, а не с того, на который пришёл пакет.
DOCKER_ADDR6_MAJOR = 28
MAX_DEPTH = 6
# Режимы, которые эта версия ставит по ключу (gopack.json "modes"); lite_site и pro — с EXIT-NODE-KEY-2.
MODES_BY_KEY = ("lite", "lite_site", "pro")
DOMAIN_MODES = ("lite_site", "pro")
# К3.4: id шаблона сайта; им же — строка .template-id компонента site-template (К0 п. 5).
TEMPLATE_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# Что было на ноде до установки с доменом (_gk_site_before) — в отметку; откат возвращает это и не трогает чужое.
# certbot_called (Р5-3) — не «было до», а «certbot звала эта установка»: в отметку — false, перед вызовом certbot —
# true (marker certbot); самолечение наследует его, как флаги «было до».
SITE_FLAGS = ("cert_before", "le_before", "le_accounts_before", "nginx_dir_before", "nginx_sa_before",
              "nginx_se_before", "site_root_before", "acme_before", "nginx_active_before", "nginx_enabled_before",
              "le_log_before", "le_work_before", "certbot_called")
LINK_RE = re.compile(r"[A-Za-z0-9._/+-]{1,255}")
# Копия обычного файла sites-enabled/default рядом с отметкой (Q13).
NGINX_DEFAULT_COPY = ".key-install.nginx-default"
# Вход в панель (access К9.1) — пароль install_admin.sh: 20 букв и цифр.
PANEL_PW_RE = re.compile(r"[A-Za-z0-9]{20}")
PANEL_URL_RE = re.compile(r"https://([a-z0-9.-]{1,253})/([A-Za-z0-9_-]{1,160})/")
STEP_RE = re.compile(r"[a-z0-9:_-]{1,32}")
HOLDER_RE = re.compile(r"[A-Za-z0-9._-]{1,32}")
MARKER_NAME = ".key-install.json"
PKGS_NAME = ".key-install.pkgs"
PKG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+.:_-]{0,127}")
IMG_RE = re.compile(r"[A-Za-z0-9._+:/@-]{1,200}")
STATE_RE = re.compile(r"[0-9a-f]{16}\.json")
REGISTRY_NAME = PRODUCT + ".json"
PROFILE_ORDER = ("awg1", "awg2", "awg3")

RC = {
    "OK": 0, "E_USAGE": 64, "E_BUSY": 75, "E_INTERNAL": 1, "E_ROLLBACK_FAILED": 5,
    "E_KEY_FORMAT": 2, "E_CONTRACT_VERSION": 2, "E_KEY_FIELD_UNKNOWN": 2, "E_KEY_FIELD_MISSING": 2,
    "E_KEY_FIELD_VALUE": 2, "E_KEY_COMBINATION": 2, "E_TERMS_REQUIRED": 2, "E_IID_CONFLICT": 2,
    "E_NOT_ROOT": 3, "E_OS_UNSUPPORTED": 3, "E_PKG_MISSING": 3, "E_UNSUPPORTED": 3, "E_PRODUCT_PRESENT": 3,
    "E_PORT_BUSY": 3, "E_ROLLBACK_PENDING": 3, "E_NOT_ALLOWED": 2,
}
FAILED = ("E_INSTALL_FAILED", "E_ROLLBACK_FAILED", "E_INTERNAL")


class Bad(Exception):
    pass


# ── Строгий разбор (К0 п. 6: пусто, не объект, повтор ключа, дробное, вложенность > 6, > 64 КиБ) ─────────────────

def _nodup(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise Bad("dup")
        d[k] = v
    return d


def _reject(_x):
    raise Bad("number")


def _depth_ok(text):
    depth, in_str, esc = 0, False, False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                return False
        elif ch in "]}":
            depth -= 1
    return True


def strict_load(raw, limit=MAX_BYTES):
    """bytes → dict или Bad. Объект верхнего уровня — глубина 1."""
    try:
        if len(raw) > limit:
            raise Bad("size")
        text = raw.decode("utf-8")
        if not text.strip():
            raise Bad("empty")
        if not _depth_ok(text):
            raise Bad("depth")
        obj = json.loads(text, object_pairs_hook=_nodup, parse_float=_reject, parse_constant=_reject)
    except (ValueError, RecursionError, UnicodeDecodeError) as e:
        raise Bad(type(e).__name__)
    if type(obj) is not dict:
        raise Bad("type")
    return obj


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def task_digest(task):
    """К14.1 на стороне продукта (вопрос 5): SHA-256 канонического задания без pkg_dir."""
    t = {k: v for k, v in task.items() if k != "pkg_dir"}
    return hashlib.sha256(canon(t)).hexdigest()


# ── Значения К3.2, К3.4, К3.4a, К8 ─────────────────────────────────────────────────────────────────────────────

def is_int(x):
    return type(x) is int


# terms.at — время принятия условий, Unix-секунды: 2000–2099 годы (P5). Вне границ — отказ по значению, а не поздний
# сбой шага terms (%Y на glibc без ведущих нулей для лет 1–999).
TERMS_AT_MIN, TERMS_AT_MAX = 946684800, 4102444800


def is_terms_at(x):
    return is_int(x) and TERMS_AT_MIN <= x < TERMS_AT_MAX


def is_str(x):
    return type(x) is str


def rx(pattern):
    c = re.compile(pattern)
    return lambda x: is_str(x) and c.fullmatch(x) is not None


def one_of(*vals):
    return lambda x: is_str(x) and x in vals


BAD4 = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
    "192.168.0.0/16", "224.0.0.0/3")]
NET6 = ipaddress.ip_network("2000::/3")
_V4 = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}")
_V6 = re.compile(r"[0-9a-f:]{2,39}")


def ipv4_plain(x):
    """IPv4 в обычной записи без ведущих нулей."""
    if not is_str(x) or _V4.fullmatch(x) is None:
        return None
    try:
        a = ipaddress.IPv4Address(x)
    except ValueError:
        return None
    return a if str(a) == x else None


def v_addr4(x):
    a = ipv4_plain(x)
    return a is not None and not any(a in n for n in BAD4)


def v_addr6(x):
    if x is None:
        return True
    if not is_str(x) or _V6.fullmatch(x) is None:
        return False
    try:
        a = ipaddress.IPv6Address(x)
    except ValueError:
        return False
    return str(a) == x and a in NET6


def v_dns(x):
    return ipv4_plain(x) is not None


_DOMAIN = re.compile(r"([a-z0-9](-*[a-z0-9])*)(\.([a-z0-9](-*[a-z0-9])*))+")


def v_domain(x):
    return x is None or (is_str(x) and len(x) <= 253 and _DOMAIN.fullmatch(x) is not None)


def v_pkg_dir(x):
    # К8: абсолютный путь. Код продукта приходит не отсюда (GOAMNEZIA_LOCAL_TREE); в режимах с доменом отсюда берётся
    # сайт маскировки <pkg_dir>/site-template/ (site_src). Управляющие символы и длина сверх PATH_MAX — не путь.
    return (is_str(x) and x.startswith("/") and len(x) <= 4096
            and not any(ord(c) < 0x20 or ord(c) == 0x7f for c in x))


def O(fields, nullable=False, opt=()):
    # opt — необязательные поля: их может не быть (обход не требует), а если есть — проверяются как остальные.
    return {"t": "obj", "f": fields, "n": nullable, "o": tuple(opt)}


def L(item, lo, hi):
    return {"t": "list", "i": item, "lo": lo, "hi": hi}


def V(fn):
    return {"t": "leaf", "v": fn}


V_IID = rx(r"[0-9a-f]{16}")
V_CONTRACT = lambda x: is_int(x) and x in SUPPORTED  # noqa: E731
AWG = one_of("awg1", "awg2", "awg3")
S_PROFILE = O({"line": V(one_of("1.0", "1.5", "2.0", "3.1")),
               "port": V(lambda x: is_int(x) and 1 <= x <= 65535),
               "preset": V(one_of("default", "quic", "router")),
               "profile": V(AWG)})
S_USER = O({"family": V(lambda x: is_int(x) and x in (4, 6)),
            "name": V(rx(r"[A-Za-z0-9_-]{1,32}")),
            "profile": V(AWG)})
S_PRODUCT = O({"dns": L(V(v_dns), 1, 2),
               "domain": V(v_domain),
               "id": V(one_of("goamnezia", "govless")),
               "mode": V(one_of("lite", "lite_site", "pro")),
               "profiles": L(S_PROFILE, 1, 3),
               "ref": V(one_of("main", "dev", "test")),
               "site": O({"template": V(rx(r"[a-z0-9][a-z0-9_-]{0,63}"))}, nullable=True),
               "terms": O({"accepted": V(lambda x: type(x) is bool), "at": V(is_terms_at)}),
               "users": L(S_USER, 0, 10),
               "version": V(rx(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}"))})
S_TASK = O({"contract": V(V_CONTRACT),
            "iid": V(V_IID),
            "lang": V(one_of("ru", "en")),
            "node": O({"addr4": V(v_addr4), "addr6": V(v_addr6)}),
            "pkg_dir": V(v_pkg_dir),
            "product": S_PRODUCT})
S_ROLLBACK = O({"contract": V(V_CONTRACT), "id": V(one_of(PRODUCT)), "iid": V(V_IID)})
# key-user-add и key-user-del (U1): имя и адрес здесь — только строки; К15, адрес этого сервера и хвост имени
# проверяет uplan (detail {"field": …}), не разбор.
S_UUSER = O({"addr": V(lambda x: is_str(x) and len(x) <= 45),
             "family": V(lambda x: is_int(x) and x in (4, 6)),
             "name": V(lambda x: is_str(x) and len(x) <= 64),
             "profile": V(AWG)}, opt=("addr", "profile"))
S_UADD = O({"addr4": V(v_addr4), "addr6": V(v_addr6), "contract": V(V_CONTRACT), "users": L(S_UUSER, 1, 10)})
S_UDEL = O({"contract": V(V_CONTRACT), "names": L(V(lambda x: is_str(x) and len(x) <= 64), 1, 32)})


def _join(path, key):
    return key if not path else path + "." + key


def walk_unknown(node, s, path=""):
    if s["t"] == "obj" and type(node) is dict:
        for k in sorted(node):
            p = _join(path, k)
            if k not in s["f"]:
                return p
            r = walk_unknown(node[k], s["f"][k], p)
            if r is not None:
                return r
    elif s["t"] == "list" and type(node) is list:
        for i, it in enumerate(node):
            r = walk_unknown(it, s["i"], "%s[%d]" % (path, i))
            if r is not None:
                return r
    return None


def walk_missing(node, s, path=""):
    if s["t"] == "obj" and type(node) is dict:
        for k in sorted(s["f"]):
            p = _join(path, k)
            if k not in node:
                if k in s["o"]:
                    continue
                return p
            r = walk_missing(node[k], s["f"][k], p)
            if r is not None:
                return r
    elif s["t"] == "list" and type(node) is list:
        for i, it in enumerate(node):
            r = walk_missing(it, s["i"], "%s[%d]" % (path, i))
            if r is not None:
                return r
    return None


def walk_value(node, s, path=""):
    """Прямой обход: сначала тип и длина узла, потом дети по возрастанию имени."""
    if s["t"] == "obj":
        if node is None and s["n"]:
            return None
        if type(node) is not dict:
            return path
        for k in sorted(s["f"]):
            if k not in node:
                continue
            r = walk_value(node[k], s["f"][k], _join(path, k))
            if r is not None:
                return r
        return None
    if s["t"] == "list":
        if type(node) is not list or not s["lo"] <= len(node) <= s["hi"]:
            return path
        for i, it in enumerate(node):
            r = walk_value(it, s["i"], "%s[%d]" % (path, i))
            if r is not None:
                return r
        return None
    return None if s["v"](node) else path


AWG1_LINES = ("1.0", "1.5")
AWG23_LINES = ("2.0", "3.1")
# Петля режимов с доменом — только панель (Q1, К11.1): MCP (1986) и страницы-подписки (1987) установка по ключу не
# ставит, и чужой процесс на них ей не мешает.
LOOP_TCP = (1985,)


def product_ports(product):
    """К11.1 для режима задания: [(proto, port)] — для правила port_clash и проверки занятости: UDP профилей; в
    режимах с доменом — TCP 443, 80 и панель на петле (1985)."""
    out = [("udp", p["port"]) for p in product["profiles"]]
    if product["mode"] in ("lite_site", "pro"):
        out += [("tcp", 443), ("tcp", 80)] + [("tcp", p) for p in LOOP_TCP]
    return out


def combination_rule(task):
    """К3.5 в объёме задания продукта, в порядке таблицы; первое нарушенное — имя правила."""
    pr = task["product"]
    with_domain = pr["mode"] in ("lite_site", "pro")
    if (pr["domain"] is not None) != with_domain:
        return "mode_domain"
    if (pr["site"] is not None) != with_domain:
        return "mode_site"
    names = [p["profile"] for p in pr["profiles"]]
    ports = [p["port"] for p in pr["profiles"]]
    if len(set(names)) != len(names) or len(set(ports)) != len(ports):
        return "profile_dup"
    lines = {}
    for p in pr["profiles"]:
        allowed = AWG1_LINES if p["profile"] == "awg1" else AWG23_LINES
        if p["line"] not in allowed:
            return "line_pair"
        lines[p["profile"]] = p["line"]
    if "awg2" in lines and "awg3" in lines and lines["awg2"] == lines["awg3"]:
        return "line_pair"
    if pr["mode"] == "pro" and sum(1 for p in ports if p == 443) != 1:
        return "pro_udp443"
    unames = [u["name"] for u in pr["users"]]
    if len(set(unames)) != len(unames):
        return "user_dup"
    if any(u["profile"] not in names for u in pr["users"]):
        return "user_profile"
    if any(u["family"] == 6 for u in pr["users"]) and task["node"]["addr6"] is None:
        return "family_addr"
    pp = product_ports(pr)
    if len(set(pp)) != len(pp):
        return "port_clash"
    return None


def awg1_line(preset):
    """Линия awg1 у продукта задаётся пресетом (amnezia_profile_install): router → 1.0, иначе 1.5."""
    return "1.0" if preset == "router" else "1.5"


def unsupported_what(product):
    """Чего эта версия по ключу не ставит → detail.what E_UNSUPPORTED (К0 п. 7: mode:<режим> | feature:<имя>)."""
    if product["mode"] not in MODES_BY_KEY:
        return "mode:" + product["mode"]
    for p in product["profiles"]:
        # Вопрос 14: К3.4a разрешает awg1 с любой парой линия + пресет, а продукт выводит линию awg1 из пресета.
        if p["profile"] == "awg1" and p["line"] != awg1_line(p["preset"]):
            return "feature:awg1-%s-%s" % (p["line"], p["preset"])
    return None


# ── Контекст: рабочий каталог и пути продукта ─────────────────────────────────────────────────────────────────

class Ctx:
    def __init__(self, opts):
        self.work = opts["work"]
        self.gdir = opts.get("gdir", "/opt/goamnezia")
        self.config = opts.get("config") or os.path.join(self.gdir, "config.json")
        self.bindir = opts.get("bin", "/usr/local/bin")
        self.ports_dir = opts.get("ports-dir", "/etc/go-ports.d")
        self.state_dir = opts.get("state-dir", "")
        self.version = opts.get("version", "")
        self.others = [p for p in opts.get("others", "").split(":") if p]
        self.dry = opts.get("dry", "0") == "1"
        self.action = opts.get("action", "install")
        self.env_lang = opts.get("lang", "")
        # Сайт продукта (vhost и веб-корень) — следы «стоит» (К0 п. 6); пусто — сухой прогон без стенда сайта.
        self.site_conf = opts.get("site-conf", "")
        self.site_root = opts.get("site-root", "")
        # Каталог панели (ADMIN_DIR): server.py в нём — служба панели стоит и слушает петлю (installed_ports).
        self.admin_dir = opts.get("admin-dir", "")

    def path(self, name):
        return os.path.join(self.work, name)

    @property
    def marker(self):
        return os.path.join(self.gdir, MARKER_NAME)

    @property
    def pkgs(self):
        return os.path.join(self.gdir, PKGS_NAME)

    def read_json(self, path, default=None):
        try:
            with open(path, "rb") as fh:
                v = json.loads(fh.read().decode("utf-8"))
        except (OSError, ValueError):
            return default
        return v

    def lines(self, name):
        try:
            with open(self.path(name), encoding="utf-8", errors="replace") as fh:
                return [ln.rstrip("\n") for ln in fh if ln.strip()]
        except OSError:
            return []


def atomic_write(path, data, mode):
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".gk-", dir=d)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── Тексты ──────────────────────────────────────────────────────────────────────────────────────────────────────

_I18N_LINE = re.compile(r'^I18N\[(gk_[a-z0-9_]+)\]="(.*)"\s*$')


def load_texts(ctx, lang):
    out = {}
    try:
        with open(ctx.path("lang/%s.sh" % lang), encoding="utf-8") as fh:
            for ln in fh:
                m = _I18N_LINE.match(ln)
                if m:
                    out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def fmt(tpl, args):
    parts = tpl.split("%s")
    out = parts[0]
    for i, part in enumerate(parts[1:]):
        out += (args[i] if i < len(args) else "") + part
    return out


def shown(v, limit=64):
    """Значение из чужого ввода в тексте для пользователя: только печатное, не длиннее limit."""
    s = "".join(c if 0x20 <= ord(c) < 0x7f else "?" for c in str(v))
    return s if len(s) <= limit else s[:limit] + "…"


MSG_KEYS = {
    "E_USAGE": "gk_e_usage", "E_KEY_FORMAT": "gk_e_key_format", "E_CONTRACT_VERSION": "gk_e_contract",
    "E_KEY_FIELD_UNKNOWN": "gk_e_field_unknown", "E_KEY_FIELD_MISSING": "gk_e_field_missing",
    "E_KEY_FIELD_VALUE": "gk_e_field_value", "E_KEY_COMBINATION": "gk_e_combination",
    "E_TERMS_REQUIRED": "gk_e_terms", "E_IID_CONFLICT": "gk_e_iid_conflict", "E_NOT_ROOT": "gk_e_not_root",
    "E_OS_UNSUPPORTED": "gk_e_os", "E_UNSUPPORTED": "gk_e_unsupported",
    "E_PRODUCT_PRESENT": "gk_e_present", "E_PORT_BUSY": "gk_e_port_busy",
    "E_ROLLBACK_PENDING": "gk_e_rollback_pending", "E_BUSY": "gk_e_busy",
    "E_ROLLBACK_FAILED": "gk_e_rollback_failed", "E_INTERNAL": "gk_e_internal",
    "E_PKG_MISSING": "gk_e_pkg_missing",
}


def message(ctx, texts, code, detail, rc, extra):
    if ctx.action in UACTIONS:
        m = umessage(texts, ctx.action, code, detail, rc, extra)
        if m is not None:
            return m
    if code == "OK":
        if ctx.action == "rollback":
            key = "gk_rb_done" if extra.get("changed") else "gk_rb_nothing"
            return texts.get(key, key)
        if extra.get("replayed"):
            return texts.get("gk_replayed", "gk_replayed")
        tpl = texts.get("gk_ok", "gk_ok %s %s")
        return fmt(tpl, [str(extra.get("n_profiles", 0)), str(extra.get("n_exits", 0))])
    if code == "E_INSTALL_FAILED":
        key = "gk_e_install_failed" if rc == 4 else "gk_e_install_failed_left"
        return fmt(texts.get(key, key + " %s"), [shown(detail.get("step", ""))])
    key = MSG_KEYS.get(code, "gk_e_internal")
    tpl = texts.get(key, key)
    if code in ("E_KEY_FIELD_UNKNOWN", "E_KEY_FIELD_MISSING", "E_KEY_FIELD_VALUE"):
        return fmt(tpl, [shown(detail.get("path") or detail.get("field", ""))])
    if code == "E_KEY_COMBINATION":
        return fmt(tpl, [shown(detail.get("rule", ""))])
    if code == "E_CONTRACT_VERSION":
        return fmt(tpl, [shown(json.dumps(detail.get("got")))])
    if code in ("E_IID_CONFLICT", "E_ROLLBACK_PENDING"):
        return fmt(tpl, [shown(detail.get("iid", ""))])
    if code == "E_UNSUPPORTED":
        return fmt(tpl, [shown(detail.get("what", ""))])
    if code == "E_PKG_MISSING":
        return fmt(tpl, [shown(detail.get("name", ""))])
    if code == "E_PORT_BUSY":
        return fmt(tpl, [str(detail.get("port")), shown(detail.get("proto", "")), shown(detail.get("holder", ""))])
    if code == "E_ROLLBACK_FAILED":
        return fmt(tpl, [shown(", ".join(detail.get("left", [])), 400)])
    return fmt(tpl, [])


# ── Порты продукта (К11.1, К11.3) — результат и реестр К11.2 ──────────────────────────────────────────────────────

def installed_ports(ctx, task_order=()):
    """К11.1 — только то, что продукт слушает: TCP 443 и 80 сайта (режимы с доменом), UDP профилей, панель на петле.
    Панель — по факту службы (server.py в каталоге панели, как _panel_present в install.sh): она слушает петлю и когда
    путь на домене снят; в режиме с доменом — и по выданному пути (служба ставится вместе с ним; сухой прогон её не
    ставит). 1986 и 1987 (бот, MCP) установка по ключу не ставит."""
    cfg = ctx.read_json(ctx.config, {})
    profs = cfg.get("profiles") if isinstance(cfg, dict) else None
    if not isinstance(profs, dict):
        return []
    site = cfg.get("mode") in DOMAIN_MODES
    panel = cfg.get("panel") if isinstance(cfg.get("panel"), dict) else {}
    pport = panel.get("port")
    if is_str(pport) and pport.isdigit():
        pport = int(pport)
    if not is_int(pport) or not 1 <= pport <= 65535:
        pport = 1985
    order = [p for p in task_order if p in PROFILE_ORDER]
    order += [p for p in PROFILE_ORDER if p not in order]
    out = []
    for p in order:
        v = profs.get(p)
        if not isinstance(v, dict) or v.get("installed_at") in (None, "", "null"):
            continue
        port = v.get("port")
        if is_str(port) and port.isdigit():
            port = int(port)
        if not is_int(port) or not 1 <= port <= 65535:
            continue
        out.append({"proto": "udp", "port": port, "bind": "public", "role": "awg", "note": p})
    if site:
        out = [{"proto": "tcp", "port": 443, "bind": "public", "role": "site", "note": "nginx"},
               {"proto": "tcp", "port": 80, "bind": "public", "role": "acme", "note": "nginx"}] + out
    on = bool(ctx.admin_dir) and os.path.isfile(os.path.join(ctx.admin_dir, "server.py"))
    if on or (site and is_str(panel.get("miniapp_path")) and panel["miniapp_path"]):
        out.append({"proto": "tcp", "port": pport, "bind": "loopback", "role": "panel", "note": "goamnezia-admin"})
    return out


# ── Подкоманды ─────────────────────────────────────────────────────────────────────────────────────────────────

def save_echo(ctx, echo):
    atomic_write(ctx.path("echo.json"), json.dumps(echo).encode(), 0o600)


def echo_values(ctx, obj):
    """Поля результата, которые отражают задание: только значения по выражению, иначе null (вопрос 2)."""
    e = {"iid": None, "lang": None, "ref": None, "mode": None, "domain": None}
    if type(obj) is dict:
        if V_IID(obj.get("iid")):
            e["iid"] = obj["iid"]
        if one_of("ru", "en")(obj.get("lang")):
            e["lang"] = obj["lang"]
        pr = obj.get("product")
        if ctx.action == "install" and type(pr) is dict:
            if one_of("main", "dev", "test")(pr.get("ref")):
                e["ref"] = pr["ref"]
            if one_of("lite", "lite_site", "pro")(pr.get("mode")):
                e["mode"] = pr["mode"]
            if pr.get("domain") is not None and v_domain(pr.get("domain")):
                e["domain"] = pr["domain"]
    return e


def refuse(ctx, code, detail, rc=None):
    write_result(ctx, code, detail, rc=rc)
    return RC.get(code, 1) if rc is None else rc


def cmd_check(ctx):
    try:
        with open(ctx.path("stdin"), "rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
    except OSError:
        raw = b""
    try:
        obj = strict_load(raw)
    except Bad:
        save_echo(ctx, echo_values(ctx, None))
        return refuse(ctx, "E_KEY_FORMAT", {"reason": "payload"})
    save_echo(ctx, echo_values(ctx, obj))
    if "contract" not in obj or not V_CONTRACT(obj["contract"]):
        got = obj.get("contract")
        # got — значение из задания; длинную строку и объект не возвращаем (null): это поле для программ.
        if not (is_int(got) or type(got) is bool or (is_str(got) and len(got) <= 64)):
            got = None
        return refuse(ctx, "E_CONTRACT_VERSION", {"got": got, "supported": list(SUPPORTED)})
    schema = S_TASK if ctx.action == "install" else S_ROLLBACK
    if ctx.action == "install":
        pr = obj.get("product")
        if type(pr) is dict and "id" in pr and pr["id"] != PRODUCT:
            return refuse(ctx, "E_KEY_FIELD_VALUE", {"path": "product.id"})
    elif "id" in obj and obj["id"] != PRODUCT:
        return refuse(ctx, "E_KEY_FIELD_VALUE", {"path": "id"})
    for walker, code in ((walk_unknown, "E_KEY_FIELD_UNKNOWN"), (walk_missing, "E_KEY_FIELD_MISSING"),
                         (walk_value, "E_KEY_FIELD_VALUE")):
        p = walker(obj, schema)
        if p is not None:
            return refuse(ctx, code, {"path": p})
    if ctx.action == "rollback":
        atomic_write(ctx.path("task.json"), canon(obj), 0o600)
        with open(ctx.path("task.env"), "w", encoding="ascii") as fh:
            fh.write("iid=%s\n" % obj["iid"])
        return 0
    rule = combination_rule(obj)
    if rule is not None:
        return refuse(ctx, "E_KEY_COMBINATION", {"rule": rule})
    pr = obj["product"]
    if pr["terms"]["accepted"] is not True:
        return refuse(ctx, "E_TERMS_REQUIRED", {"product": PRODUCT})
    what = unsupported_what(pr)
    if what is not None:
        return refuse(ctx, "E_UNSUPPORTED", {"product": PRODUCT, "what": what})
    atomic_write(ctx.path("task.json"), canon(obj), 0o600)
    # Строки для bash: каждое значение уже прошло выражение выше, пробелов и кавычек в них нет.
    out = ["iid=%s" % obj["iid"], "lang=%s" % obj["lang"], "ref=%s" % pr["ref"],
           "addr4=%s" % obj["node"]["addr4"], "addr6=%s" % (obj["node"]["addr6"] or ""),
           "dns=%s" % " ".join(pr["dns"]), "terms_at=%d" % pr["terms"]["at"],
           "digest=%s" % task_digest(obj), "mode=%s" % pr["mode"], "domain=%s" % (pr["domain"] or "")]
    for p in pr["profiles"]:
        # Линию awg1 продукт выводит из пресета — передаём пусто (amnezia_profile_install), awg2/awg3 — как в задании.
        line = "-" if p["profile"] == "awg1" else p["line"]
        out.append("profile=%s %d %s %s" % (p["profile"], p["port"], p["preset"], line))
    for u in pr["users"]:
        out.append("user=%s %s %d" % (u["name"], u["profile"], u["family"]))
    with open(ctx.path("task.env"), "w", encoding="ascii") as fh:
        fh.write("\n".join(out) + "\n")
    return 0


def read_marker(ctx):
    m = ctx.read_json(ctx.marker)
    return m if isinstance(m, dict) and V_IID(m.get("iid")) else None


def _dir_nonempty(p):
    try:
        return os.path.isdir(p) and any(True for _ in os.scandir(p))
    except OSError:
        return True


def product_traces(ctx):
    """К0 п. 6: «стоит» — любой след продукта."""
    found = []
    for d in [ctx.gdir] + ctx.others:
        if _dir_nonempty(d):
            found.append("dir:" + d)
    for name in ("goamnezia", "goamnezia-mcp"):
        if os.path.lexists(os.path.join(ctx.bindir, name)):
            found.append("bin:" + name)
    for c in ctx.lines("containers"):
        if re.fullmatch(r"amnezia-awg[0-9]*", c.strip()):
            found.append("container:" + c.strip())
    if os.path.lexists(os.path.join(ctx.ports_dir, REGISTRY_NAME)):
        found.append("registry")
    # Сайт продукта (режимы с доменом): vhost или непустой веб-корень — его ставил не этот ключ.
    if ctx.site_conf and os.path.lexists(ctx.site_conf):
        found.append("site:conf")
    if ctx.site_root and _dir_nonempty(ctx.site_root):
        found.append("site:root")
    return found


def site_template(task):
    """К0 п. 1 и 5: сайт маскировки — <pkg_dir>/site-template/ из пакета как есть (продукт его не скачивает и не
    выбирает). Каталог (не ссылка) с index.html (обычный файл) и .template-id: одна строка, id по К3.4; при site.template
    не random — тот же id. (путь, id) или None."""
    src = os.path.join(task["pkg_dir"], "site-template")
    try:
        if not stat.S_ISDIR(os.lstat(src).st_mode):
            return None
        if not stat.S_ISREG(os.lstat(os.path.join(src, "index.html")).st_mode):
            return None
        tf = os.path.join(src, ".template-id")
        if not stat.S_ISREG(os.lstat(tf).st_mode):
            return None
        with open(tf, "rb") as fh:
            raw = fh.read(257)
    except OSError:
        return None
    if len(raw) > 256:
        return None
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if text.endswith("\n"):
        text = text[:-1]
    if text.endswith("\r"):
        text = text[:-1]
    if not TEMPLATE_ID_RE.fullmatch(text):
        return None
    want = task["product"]["site"]["template"]
    if want != "random" and want != text:
        return None
    return src, text


def site_ready(ctx, task):
    """Режим с доменом: сайт из пакета на месте — путь и id для шагов установки (site_src, site_id); нет — False."""
    if task["product"]["mode"] not in DOMAIN_MODES:
        return True
    got = site_template(task)
    if got is None:
        return False
    atomic_write(ctx.path("site_src"), (got[0] + "\n").encode("utf-8"), 0o600)
    atomic_write(ctx.path("site_id"), (got[1] + "\n").encode("ascii"), 0o600)
    return True


def _proc_udp_ports(proto="udp"):
    """Порты из /proc/net/<proto>{,6}; у TCP — только слушающие (состояние 0A)."""
    ports = set()
    for f in ("/proc/net/" + proto, "/proc/net/%s6" % proto):
        try:
            with open(f, encoding="ascii", errors="replace") as fh:
                next(fh, None)
                for ln in fh:
                    parts = ln.split()
                    if proto == "tcp" and (len(parts) < 4 or parts[3] != "0A"):
                        continue
                    if len(parts) > 1 and ":" in parts[1]:
                        try:
                            ports.add(int(parts[1].rsplit(":", 1)[1], 16))
                        except ValueError:
                            pass
        except OSError:
            continue
    return ports


def listeners(ctx):
    """{(proto, port): holder}. Источник — ss (через ga_pf_listeners); без него — /proc/net, holder unknown."""
    out = {}
    for proto, ok in (("udp", "listen.ok"), ("tcp", "listen_tcp.ok")):
        if ctx.lines(ok) == ["1"]:
            for ln in ctx.lines("listen"):
                parts = ln.split("|")
                if len(parts) < 4 or parts[0] != proto or not parts[2].isdigit():
                    continue
                key = (proto, int(parts[2]))
                holder = parts[3] if HOLDER_RE.fullmatch(parts[3] or "") else "unknown"
                if key not in out or out[key] == "unknown":
                    out[key] = holder
        elif not ctx.dry:
            for p in _proc_udp_ports(proto):
                out[(proto, p)] = "unknown"
    return out


def registry_holders(ctx):
    """{(proto, port): owner} из чужих файлов реестра К11.2 (свой goamnezia.json пропускаем)."""
    out = {}
    try:
        names = sorted(os.listdir(ctx.ports_dir))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json") or n == REGISTRY_NAME:
            continue
        d = ctx.read_json(os.path.join(ctx.ports_dir, n))
        if not isinstance(d, dict) or not isinstance(d.get("ports"), list):
            continue
        owner = d.get("owner")
        owner = owner if is_str(owner) and HOLDER_RE.fullmatch(owner) else "unknown"
        for p in d["ports"]:
            if isinstance(p, dict) and p.get("proto") in ("tcp", "udp") and is_int(p.get("port")):
                out.setdefault((p["proto"], p["port"]), owner)
    return out


def port_holder(ctx, proto, port, live, reg):
    """Кто держит порт: слушатель (имя процесса или unknown), иначе хозяин из реестра (ответ заказчика по вопросу 9)."""
    if (proto, port) in live:
        return live[(proto, port)]
    if (proto, port) in reg:
        return reg[(proto, port)]
    return None


def write_probe(ctx, verdict):
    with open(ctx.path("probe"), "w", encoding="ascii") as fh:
        fh.write(verdict + "\n")
    return 0


def command_present(ctx):
    """К7.2: вход отката — команда goamnezia в каталоге команд. Ссылка в никуда — то же, что «команды нет»."""
    return os.path.isfile(os.path.join(ctx.bindir, PRODUCT))


def cmd_lock(ctx, fd, path):
    """Замок установки по ключу: flock без ожидания на дескрипторе, который открыла вызывающая оболочка, — замок
    принадлежит открытому файлу и держится, пока жива она (со смертью процесса снимается сам). 0 — взят; 75 — занят
    или файл замка за это время удалён и создан заново (замок на старом файле никого не исключает)."""
    import fcntl
    try:
        fd = int(fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (ValueError, OSError):
        return 75
    try:
        a, b = os.fstat(fd), os.stat(path)
        same = (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
    except OSError:
        same = False
    if not same:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return 75
    return 0


def cmd_probe(ctx):
    task = ctx.read_json(ctx.path("task.json"))
    if not isinstance(task, dict):
        return refuse(ctx, "E_INTERNAL", {})
    iid = task["iid"]
    m = read_marker(ctx)
    if ctx.action == "rollback":
        if m is not None:
            if m["iid"] != iid:
                return refuse(ctx, "E_IID_CONFLICT", {"iid": iid})
            return write_probe(ctx, "remove")
        if product_traces(ctx):
            # Продукт стоит, но не этой установкой (поставлен пользователем или без отметки) — чужое не трогаем.
            return refuse(ctx, "E_IID_CONFLICT", {"iid": iid})
        return write_probe(ctx, "nothing")
    if m is not None:
        # Брошенная установка: не завершена, а команды отката нет (убита до ссылки, К13 timeout, обрыв SSH) —
        # goInstaller по К7.2 считает откат выполненным и шлёт ключ снова. Живой установки нет: этот вызов держит
        # замок установки по ключу. Снимаем своё и ставим заново (_gk_heal); команда есть — сначала откат.
        abandoned = m.get("state") in ("installing", "partial") and not command_present(ctx)
        if m["iid"] == iid:
            if m.get("digest") != task_digest(task):
                return refuse(ctx, "E_IID_CONFLICT", {"iid": iid})
            if m.get("state") == "done":
                return write_probe(ctx, "replay")
            if abandoned:
                return write_probe(ctx, "heal") if site_ready(ctx, task) else pkg_missing(ctx)
            return refuse(ctx, "E_ROLLBACK_PENDING", {"iid": iid})
        if abandoned:
            return write_probe(ctx, "heal") if site_ready(ctx, task) else pkg_missing(ctx)
        if m.get("state") in ("installing", "partial"):
            return refuse(ctx, "E_ROLLBACK_PENDING", {"iid": m["iid"]})
    # К4 п. 16 (пакет) — раньше п. 17 (продукт стоит): сайта в пакете нет — отказ до любых изменений.
    if not site_ready(ctx, task):
        return pkg_missing(ctx)
    if product_traces(ctx):
        cfg = ctx.read_json(ctx.config, {})
        cfg = cfg if isinstance(cfg, dict) else {}
        ver = cfg.get("version") if rx(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}")(cfg.get("version")) else None
        mode = cfg.get("mode") if one_of("lite", "lite_site", "pro")(cfg.get("mode")) else None
        return refuse(ctx, "E_PRODUCT_PRESENT", {"product": PRODUCT, "version": ver, "mode": mode})
    live = listeners(ctx)
    reg = registry_holders(ctx)
    for proto, port in product_ports(task["product"]):
        holder = port_holder(ctx, proto, port, live, reg)
        if holder is not None:
            return refuse(ctx, "E_PORT_BUSY", {"product": PRODUCT, "proto": proto, "port": port, "holder": holder})
    return write_probe(ctx, "proceed")


def pkg_missing(ctx):
    return refuse(ctx, "E_PKG_MISSING", {"name": "site-template"})


def cmd_marker(ctx, state):
    if state not in ("installing", "done", "partial"):
        return 64
    task = ctx.read_json(ctx.path("task.json"))
    if not isinstance(task, dict):
        return 1
    old = read_marker(ctx) or {}
    if old.get("iid") != task["iid"]:
        old = {}
    now = int(__import__("time").time())
    m = {"iid": task["iid"], "state": state, "updated": now, "created": old.get("created", now)}
    fold = False
    if ctx.action == "install":
        pr = task["product"]
        # Профили этой установки: откат снимает только их (К14.2 — контейнер amnezia-awgN с тем же именем мог
        # поставить не продукт, а приложение Amnezia на свободный слот).
        m.update({"digest": task_digest(task), "ref": pr["ref"], "mode": pr["mode"], "domain": pr["domain"],
                  "version": ctx.version, "profiles": [p["profile"] for p in pr["profiles"]]})
    else:
        for k in ("digest", "ref", "mode", "domain", "version", "profiles"):
            if k in old:
                m[k] = old[k]
    for k in ("images_before", "builds_before"):
        if k in old:
            m[k] = old[k]
        elif os.path.exists(ctx.path(k)):
            m[k] = sorted(set(x.strip() for x in ctx.lines(k) if re.fullmatch(r"[A-Za-z0-9._+:/@-]{1,200}", x.strip())))
    for k in ("pkgs_own", "images_own"):
        if isinstance(old.get(k), list):
            m[k] = old[k]
    if state == "done" and ctx.action == "install":
        # Н-23: своя разница — снимки до и сразу после этой установки (_gk_install_locked: snapshot now перед done).
        # Откат называет из неё то, что ещё стоит; поставленное позже другим продуктом того же ключа (goVLESS и
        # т. п.) — не наше: его снимает и называет он сам, сводит goInstaller. Снимка нет (dpkg-query не ответил) —
        # поля нет, откат считает по-старому: «сейчас» без «до».
        before_p = pkgs_before(ctx, old or None)
        if before_p is not None and os.path.exists(ctx.path("pkgs_now")):
            m["pkgs_own"] = sorted(set(p for p in ctx.lines("pkgs_now") if p not in before_p and PKG_RE.fullmatch(p)))
        if os.path.exists(ctx.path("images_now")):
            before_i = set(m.get("images_before") or [])
            m["images_own"] = sorted(set(i for i in ctx.lines("images_now")
                                         if i not in before_i and re.fullmatch(r"[A-Za-z0-9._+:/@-]{1,200}", i)))
        # Н-22: что оставили прежние неудачные попытки этого iid, — в ту же разницу; снимок попыток после записи
        # отметки больше не нужен (state_fold ниже).
        sp, si = state_read(ctx)
        if "pkgs_own" in m and "images_own" in m:
            m["pkgs_own"] = sorted(set(m["pkgs_own"]) | sp)
            m["images_own"] = sorted(set(m["images_own"]) | si)
            fold = True
    m["ports_dir_created"] = bool(old.get("ports_dir_created")) or os.path.exists(ctx.path("ports_dir_created"))
    # Сеть Docker продукта была до установки (её делит приложение Amnezia) — откат её не снимает.
    m["net_before"] = bool(old.get("net_before")) if "net_before" in old else ctx.lines("net_before") == ["1"]
    # Н-19: был ли каталог journald.conf.d до установки; неизвестно — поля нет, откат каталог не трогает.
    if "journald_dir_before" in old:
        m["journald_dir_before"] = bool(old["journald_dir_before"])
    elif ctx.lines("journald_before") in (["0"], ["1"]):
        m["journald_dir_before"] = ctx.lines("journald_before") == ["1"]
    # Сайт с доменом: что было до установки (_gk_site_before); неизвестно — поля нет, откат этого не трогает.
    for k in SITE_FLAGS:
        if k in old:
            m[k] = bool(old[k])
        elif ctx.lines(k) in (["0"], ["1"]):
            m[k] = ctx.lines(k) == ["1"]
    if "nginx_default_link" in old:
        m["nginx_default_link"] = old["nginx_default_link"]
    elif os.path.exists(ctx.path("nginx_default_link")):
        v = (ctx.lines("nginx_default_link") or [""])[0]
        m["nginx_default_link"] = v if LINK_RE.fullmatch(v) and ".." not in v.split("/") else ""
    os.makedirs(ctx.gdir, mode=0o755, exist_ok=True)
    # Снимок пакетов до установки (полный список dpkg, К0 п. 8) — файлом рядом с отметкой, 0600; пишется раньше
    # отметки и живёт, пока жива она. Новая отметка этого iid без снимка — старый файл не её, убрать.
    if not old or not os.path.exists(ctx.pkgs):
        if os.path.exists(ctx.path("pkgs_before")):
            names = sorted(set(x.strip() for x in ctx.lines("pkgs_before") if PKG_RE.fullmatch(x.strip())))
            atomic_write(ctx.pkgs, "".join("%s\n" % x for x in names).encode(), 0o600)
        elif not old:
            try:
                os.unlink(ctx.pkgs)
            except FileNotFoundError:
                pass
    # Q13: обычный файл sites-enabled/default (website_ensure_nginx его снимает) — копией рядом с отметкой (0600),
    # права и владелец — в отметку; откат и «Удалить всё» возвращают его (ga_key_nginx_default_restore). Копия живёт,
    # пока жива отметка: до отката или удаления продукта. Новая отметка без копии — старый файл не её, убрать.
    ndc = os.path.join(ctx.gdir, NGINX_DEFAULT_COPY)
    src = ctx.path("nginx_default_file")
    if isinstance(old.get("nginx_default_file"), dict):
        m["nginx_default_file"] = old["nginx_default_file"]
    elif os.path.isfile(src) and not os.path.islink(src):
        st = os.lstat(src)
        with open(src, "rb") as fh:
            atomic_write(ndc, fh.read(), 0o600)
        m["nginx_default_file"] = {"mode": "%04o" % (st.st_mode & 0o777), "uid": st.st_uid, "gid": st.st_gid}
    elif not old:
        try:
            os.unlink(ndc)
        except FileNotFoundError:
            pass
    atomic_write(ctx.marker, (json.dumps(m, sort_keys=True) + "\n").encode(), 0o600)
    if fold:
        state_drop(ctx, others=False)
    return 0


def pkgs_before(ctx, m):
    """Пакеты до установки: файл рядом с отметкой; отметки нет (сбой до её записи) — снимок рабочего каталога этого
    вызова; None — неизвестно (dpkg-query не ответил): тогда пакеты в W_LEFT не перечисляем, а не все подряд."""
    if m is not None and os.path.exists(ctx.pkgs):
        try:
            with open(ctx.pkgs, encoding="utf-8", errors="replace") as fh:
                return set(x.strip() for x in fh if x.strip())
        except OSError:
            return None
    if os.path.exists(ctx.path("pkgs_before")):
        return set(ctx.lines("pkgs_before"))
    return None


def cmd_marker_inherit(ctx):
    """Брошенная установка (probe → heal): что было на ноде до неё — пакеты, образы, контексты сборки, сеть Docker,
    каталог реестра — в рабочий каталог этого вызова. Новая установка считает от того же «до», иначе поставленное
    брошенной (пакеты, образы) выпало бы из W_LEFT и отката."""
    m = read_marker(ctx)
    if m is None:
        return 1
    pk = pkgs_before(ctx, m)
    if pk is not None:
        atomic_write(ctx.path("pkgs_before"), "".join("%s\n" % x for x in sorted(pk) if PKG_RE.fullmatch(x)).encode(),
                     0o600)
    for k in ("images_before", "builds_before"):
        if isinstance(m.get(k), list):
            atomic_write(ctx.path(k), "".join("%s\n" % x for x in m[k] if is_str(x)).encode(), 0o600)
    if "net_before" in m:
        atomic_write(ctx.path("net_before"), b"1\n" if m.get("net_before") else b"0\n", 0o600)
    if "journald_dir_before" in m:
        atomic_write(ctx.path("journald_before"), b"1\n" if m.get("journald_dir_before") else b"0\n", 0o600)
    if m.get("ports_dir_created"):
        open(ctx.path("ports_dir_created"), "w").close()
    # cert_before — о домене брошенной установки: её сертификат самолечение уже сняло, а у новой домен может быть
    # другой (и его сертификат — чужой, К14.2); новая установка проверяет свой домен сама (_gk_site_before).
    for k in SITE_FLAGS:
        if k in m and k != "cert_before":
            atomic_write(ctx.path(k), b"1\n" if m.get(k) else b"0\n", 0o600)
    # Р5-3: отметка режима с доменом прежней версии без certbot_called — как звала (откат по ней называл учётную
    # запись).
    if "certbot_called" not in m and m.get("mode") in DOMAIN_MODES:
        atomic_write(ctx.path("certbot_called"), b"1\n", 0o600)
    if is_str(m.get("nginx_default_link")):
        atomic_write(ctx.path("nginx_default_link"), (m["nginx_default_link"] + "\n").encode("ascii", "replace"),
                     0o600)
    return 0


def cmd_access(ctx, login):
    """Вход в панель (access К9.1) — из stdin (адрес и пароль строками: в argv их видел бы любой пользователь машины)
    в рабочий каталог, 0600; write_result отдаёт его один раз и удаляет."""
    data = sys.stdin.read(1024).split("\n")
    url = data[0] if data else ""
    pw = data[1] if len(data) > 1 else ""
    if not PANEL_URL_RE.fullmatch(url) or not PANEL_PW_RE.fullmatch(pw) or not rx(r"[a-z_][a-z0-9_-]{0,31}")(login):
        return 1
    atomic_write(ctx.path("access.json"), json.dumps([{"kind": "panel", "url": url, "login": login,
                                                       "password": pw}]).encode(), 0o600)
    return 0


def cmd_marker_certbot(ctx):
    """Р5-3: перед вызовом certbot (шаг cert) — в отметку этой установки certbot_called: true. Откат называет учётную
    запись и журналы certbot при чужом сертификате, только если certbot звала эта установка (или брошенная, которую
    она лечила). 1 — отметки этой установки нет или не записалась: certbot не зовём."""
    task = ctx.read_json(ctx.path("task.json"))
    m = read_marker(ctx)
    if not isinstance(task, dict) or m is None or m.get("iid") != task.get("iid"):
        return 1
    if m.get("certbot_called") is not True:
        m["certbot_called"] = True
        atomic_write(ctx.marker, (json.dumps(m, sort_keys=True) + "\n").encode(), 0o600)
    return 0


def cmd_marker_get(ctx, field):
    """Поле отметки в stdout; 1 — отметки или поля нет (вызывающий тогда не опирается на пустой ответ)."""
    m = read_marker(ctx) or {}
    if field not in m:
        return 1
    v = m.get(field)
    if isinstance(v, list):
        sys.stdout.write("".join("%s\n" % x for x in v))
    elif isinstance(v, bool):
        sys.stdout.write("1\n" if v else "0\n")
    elif v is not None:
        sys.stdout.write("%s\n" % v)
    return 0


def cmd_registry(ctx, op):
    path = os.path.join(ctx.ports_dir, REGISTRY_NAME)
    if op == "write":
        task = ctx.read_json(ctx.path("task.json"), {})
        order = [p["profile"] for p in task.get("product", {}).get("profiles", [])] if isinstance(task, dict) else []
        if not os.path.isdir(ctx.ports_dir):
            # В отметку — до создания каталога (P2), а не с «done»: установку могут убить между созданием каталога
            # и записью реестра (kill -9), откат идёт по отметке. Каталога так и не появилось — rmdir отката молча
            # не найдёт его.
            open(ctx.path("ports_dir_created"), "w").close()
            m = read_marker(ctx)
            if m is not None and not m.get("ports_dir_created"):
                m["ports_dir_created"] = True
                atomic_write(ctx.marker, (json.dumps(m, sort_keys=True) + "\n").encode(), 0o600)
            os.makedirs(ctx.ports_dir, mode=0o755, exist_ok=True)
            os.chmod(ctx.ports_dir, 0o755)
        data = {"owner": PRODUCT, "ports": installed_ports(ctx, order)}
        atomic_write(path, (json.dumps(data, separators=(",", ":")) + "\n").encode(), 0o644)
        return 0
    if op == "remove":
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        m = read_marker(ctx) or {}
        if m.get("ports_dir_created") or os.path.exists(ctx.path("ports_dir_created")):
            try:
                os.rmdir(ctx.ports_dir)
            except OSError:
                pass
        return 0 if not os.path.lexists(path) else 1
    return 64


def cmd_left(ctx):
    """W_LEFT (К0 п. 7–8): все системные пакеты, которых до установки не было (`pkg:<имя>`), и образы продукта
    (`image:<имя>`, К14.2)."""
    mk = read_marker(ctx)
    m = mk or {}
    # До установки — из отметки и снимка рядом с ней; отметки нет (сбой до её записи) — из снимка рабочего каталога.
    before_p = pkgs_before(ctx, mk)
    before_i = set(m["images_before"] if "images_before" in m else ctx.lines("images_before"))
    now_p = set(ctx.lines("pkgs_now")) if os.path.exists(ctx.path("pkgs_now")) else None
    now_i = set(ctx.lines("images_now"))
    lp, li = set(), set()
    if isinstance(m.get("pkgs_own"), list):
        # Н-23: установка дошла до конца — только своя разница, что из неё ещё стоит.
        if now_p is not None:
            lp |= set(x for x in m["pkgs_own"] if is_str(x)) & now_p
    elif before_p is not None and now_p is not None:
        lp |= now_p - before_p
    if isinstance(m.get("images_own"), list):
        li |= set(x for x in m["images_own"] if is_str(x)) & now_i
    elif mk is not None or os.path.exists(ctx.path("images_before")):
        # «До» неизвестно (откат без отметки) — все образы продукта на ноде не наши: разницы не считаем.
        li |= now_i - before_i
    # Н-22: прежние неудачные попытки этого iid — их разница, что ещё стоит.
    sp, si = state_read(ctx)
    if now_p is not None:
        lp |= sp & now_p
    li |= si & now_i
    left = ["pkg:" + p for p in sorted(lp) if PKG_RE.fullmatch(p)] + ["image:" + i for i in sorted(li)]
    atomic_write(ctx.path("left.json"), json.dumps(left).encode(), 0o600)
    return 0


# ── Н-22: снимок неудачных попыток iid ─────────────────────────────────────────────────────────────────────────

def state_file(ctx):
    """<state-dir>/<iid>.json — что оставили на ноде неудачные попытки этого iid (их W_LEFT). Лежит вне каталога
    продукта: тот после сбоя снят, и другой iid не получает E_PRODUCT_PRESENT. Каталога нет (сухой прогон без
    него) — снимок не ведём."""
    if not ctx.state_dir:
        return None
    task = ctx.read_json(ctx.path("task.json"), {})
    iid = task.get("iid") if isinstance(task, dict) else None
    return os.path.join(ctx.state_dir, iid + ".json") if V_IID(iid) else None


def state_read(ctx):
    """(пакеты, образы) снимка этого iid; нет снимка или он не наш (ссылка, не файл) — пустые."""
    path = state_file(ctx)
    if not path or os.path.islink(path) or not os.path.isfile(path):
        return set(), set()
    st = ctx.read_json(path, {})
    st = st if isinstance(st, dict) else {}
    pk = st.get("pkgs_own") if isinstance(st.get("pkgs_own"), list) else []
    im = st.get("images_own") if isinstance(st.get("images_own"), list) else []
    return (set(x for x in pk if is_str(x) and PKG_RE.fullmatch(x)),
            set(x for x in im if is_str(x) and IMG_RE.fullmatch(x)))


def state_drop(ctx, others):
    """others=False — снимок этого iid; True — снимки всех прочих iid (новая установка: прежний iid брошен,
    его остаток уже назвал его ответ сбоя). Пустой каталог — тоже."""
    if not ctx.state_dir:
        return 0
    mine = state_file(ctx)
    try:
        names = os.listdir(ctx.state_dir)
    except OSError:
        return 0
    for n in names:
        p = os.path.join(ctx.state_dir, n)
        if not STATE_RE.fullmatch(n) or (p == mine) == others:
            continue
        try:
            os.unlink(p)
        except OSError:
            pass
    try:
        os.rmdir(ctx.state_dir)
    except OSError:
        pass
    return 0


def cmd_keystate(ctx, op):
    """fail — добавить к снимку этого iid W_LEFT сбоя (left.json); has — 0, если снимок есть; drop — убрать его;
    others — убрать снимки прочих iid."""
    path = state_file(ctx)
    if op == "has":
        return 0 if path and os.path.isfile(path) and not os.path.islink(path) else 1
    if op == "drop":
        return state_drop(ctx, others=False)
    if op == "others":
        return state_drop(ctx, others=True)
    if op != "fail":
        return 64
    if not path:
        return 0
    sp, si = state_read(ctx)
    for x in ctx.read_json(ctx.path("left.json"), []) or []:
        if is_str(x) and x.startswith("pkg:") and PKG_RE.fullmatch(x[4:]):
            sp.add(x[4:])
        elif is_str(x) and x.startswith("image:") and IMG_RE.fullmatch(x[6:]):
            si.add(x[6:])
    if not sp and not si:
        return 0
    os.makedirs(ctx.state_dir, mode=0o700, exist_ok=True)
    os.chmod(ctx.state_dir, 0o700)
    if os.path.islink(path):
        os.unlink(path)
    data = {"iid": os.path.basename(path)[:-5], "pkgs_own": sorted(sp), "images_own": sorted(si)}
    atomic_write(path, (json.dumps(data, sort_keys=True) + "\n").encode(), 0o600)
    return 0


def cmd_terms(ctx):
    task = ctx.read_json(ctx.path("task.json"), {})
    t = task.get("product", {}).get("terms", {}) if isinstance(task, dict) else {}
    if t.get("accepted") is not True:
        return 1
    try:
        s = datetime.datetime.fromtimestamp(t["at"], datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError, KeyError, TypeError):
        s = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sys.stdout.write(s + "\n")
    return 0


def build_exits(ctx, task):
    """exits К9.1: по одному на users[], в том же порядке; ключ — текст conf из файла рабочего каталога."""
    out = []
    node = task["node"]
    for i, u in enumerate(task["product"]["users"]):
        try:
            with open(ctx.path("exits/%d.conf" % i), encoding="utf-8") as fh:
                conf = fh.read()
            with open(ctx.path("exits/%d.meta" % i), encoding="ascii") as fh:
                line, port = fh.read().split()
            port = int(port)
        except (OSError, ValueError):
            return None
        if not conf.strip():
            return None
        out.append({"name": u["name"], "kind": "awg", "profile": u["profile"], "line": line,
                    "family": u["family"], "host": node["addr4"] if u["family"] == 4 else node["addr6"],
                    "port": port, "transport": "udp", "format": "conf", "key": conf})
    return out


def write_result(ctx, code, detail, rc=None, changed=False, replayed=False, full=False, left=False,
                 changed_if_left=False):
    if ctx.action in UACTIONS:
        return write_uresult(ctx, code, detail, rc)
    echo = ctx.read_json(ctx.path("echo.json"), {}) or {}
    cfg = ctx.read_json(ctx.config, {})
    cfg = cfg if isinstance(cfg, dict) else {}
    lang = echo.get("lang") or (cfg.get("lang") if one_of("ru", "en")(cfg.get("lang")) else None) \
        or (ctx.env_lang if one_of("ru", "en")(ctx.env_lang) else None) or "en"
    texts = load_texts(ctx, lang)
    if rc is None:
        rc = RC.get(code, 1)
    # Что не удалось снять (_gk_remove_all) — первым, затем пакеты и образы, оставленные намеренно.
    removed_left = [x for x in ctx.lines("remove_left") if re.fullmatch(r"[a-z]+:[^\s]{1,200}", x)]
    kept = [x for x in (ctx.read_json(ctx.path("left.json"), []) or []) if is_str(x)]
    # Оставлено намеренно по ходу снятия (сеть Docker, к которой подключён чужой контейнер).
    kept += [x for x in ctx.lines("kept") if re.fullmatch(r"[a-z]+:[^\s]{1,200}", x) and x not in kept]
    items = removed_left + [x for x in kept if x not in removed_left]
    # К9.1 changed — менялось ли что-то на ноде этим вызовом: сбой, после которого на ноде что-то осталось
    # (changed_if_left), и любой ответ после снятия брошенной установки (_gk_heal оставляет файл healed).
    if (changed_if_left and items) or os.path.exists(ctx.path("healed")):
        changed = True
    ports, exits, access, extra = [], [], [], {"changed": changed, "replayed": replayed}
    # Вход в панель — секрет (К9.1): только в этот ответ и только раз; файл снимаем при любом ответе.
    acc_path = ctx.path("access.json")
    if full and code == "OK" and not replayed and ctx.action == "install":
        acc = ctx.read_json(acc_path, [])
        access = acc if isinstance(acc, list) else []
    try:
        os.unlink(acc_path)
    except FileNotFoundError:
        pass
    ref, mode, domain = echo.get("ref"), echo.get("mode"), echo.get("domain")
    if full and code == "OK":
        task = ctx.read_json(ctx.path("task.json"))
        ports = installed_ports(ctx, [p["profile"] for p in task["product"]["profiles"]])
        exits = build_exits(ctx, task)
        if exits is None:
            return write_result(ctx, "E_INSTALL_FAILED", {"product": PRODUCT, "step": "keys"}, rc=5, changed=changed)
        extra.update(n_profiles=sum(1 for p in ports if p["role"] == "awg"), n_exits=len(exits))
        # Что стоит по факту: режим и домен — из конфигурации продукта.
        mode = cfg.get("mode") if one_of("lite", "lite_site", "pro")(cfg.get("mode")) else mode
        domain = cfg.get("domain") if v_domain(cfg.get("domain")) and cfg.get("domain") else None
    if ctx.action == "rollback":
        ref = mode = domain = None
    warnings = []
    if code == "E_ROLLBACK_FAILED" and "left" not in detail:
        detail = dict(detail, left=items)
    if left:
        if items and code != "E_ROLLBACK_FAILED":
            warnings.append({"code": "W_LEFT", "message": fmt(texts.get("gk_w_left", "gk_w_left %s"),
                                                              [shown(", ".join(items), 400)]),
                             "detail": {"left": items}})
    if code == "E_INSTALL_FAILED" and not STEP_RE.fullmatch(str(detail.get("step", ""))):
        detail = dict(detail, step="unknown")
    status = "ok" if code == "OK" else ("failed" if code in FAILED else "refused")
    res = {
        "contract": SUPPORTED[0], "iid": echo.get("iid"), "id": PRODUCT, "status": status, "code": code,
        "message": message(ctx, texts, code, detail, rc, extra), "detail": detail,
        "changed": bool(changed), "replayed": bool(replayed),
        "version": ctx.version or None, "ref": ref, "mode": mode, "domain": domain,
        "ports": ports if code == "OK" else [], "exits": exits if code == "OK" else [],
        "access": access if code == "OK" else [],
        "warnings": warnings,
    }
    atomic_write(ctx.path("result.json"), (json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
                 .encode("utf-8"), 0o600)
    with open(ctx.path("result.rc"), "w", encoding="ascii") as fh:
        fh.write("%d\n" % rc)
    return rc


# ── Выходы на стоящем продукте: key-user-add, key-user-del (ТЗ U1, U1.1, U1.2) ─────────────────────────────────
# Пользователей заводит и снимает тот же users_add / users_del, что у панели и бота (lib/keyinstall.sh); здесь —
# разбор задания, решение по каждому выходу (uplan) и ответ. Ответ — {"ok","code","message","detail"} и "exits"
# (add) или "removed","missing" (del), одной строкой в result.json; ключи выходов — только в нём.

def addr_tail(addr):
    """Хвост имени К15 (U1.2): первые 4 hex SHA-256 канонической записи адреса, без перевода строки."""
    return hashlib.sha256(addr.encode("ascii")).hexdigest()[:4]


def addr_of(x, fam):
    """Адрес выхода в канонической записи и публичный (К3.2) — та же строка; иначе None."""
    if fam == 4:
        return x if v_addr4(x) else None
    return x if is_str(x) and v_addr6(x) else None


def cmd_ucheck(ctx):
    try:
        with open(ctx.path("stdin"), "rb") as fh:
            raw = fh.read(MAX_UBYTES + 1)
    except OSError:
        raw = b""
    save_echo(ctx, echo_values(ctx, None))
    try:
        obj = strict_load(raw, MAX_UBYTES)
    except Bad:
        return refuse(ctx, "E_KEY_FORMAT", {"reason": "payload"})
    if "contract" not in obj or not V_CONTRACT(obj["contract"]):
        got = obj.get("contract")
        if not (is_int(got) or type(got) is bool or (is_str(got) and len(got) <= 64)):
            got = None
        return refuse(ctx, "E_CONTRACT_VERSION", {"got": got, "supported": list(SUPPORTED)})
    schema = S_UADD if ctx.action == "user-add" else S_UDEL
    for walker, code in ((walk_unknown, "E_KEY_FIELD_UNKNOWN"), (walk_missing, "E_KEY_FIELD_MISSING"),
                         (walk_value, "E_KEY_FIELD_VALUE")):
        p = walker(obj, schema)
        if p is not None:
            return refuse(ctx, code, {"path": p})
    if ctx.action == "user-add":
        atomic_write(ctx.path("utask.json"), canon(obj), 0o600)
        return 0
    names = obj["names"]
    for n in names:
        # Только выходы, заведённые по ключу (имя К15); ручных и чужих не трогаем, и весь вызов — отказ.
        if K15_RE.fullmatch(n) is None:
            return refuse(ctx, "E_NOT_ALLOWED", {"name": n if HOLDER_RE.fullmatch(n) else None})
    if len(set(names)) != len(names):
        return refuse(ctx, "E_KEY_FIELD_VALUE", {"field": "names"})
    with open(ctx.path("udel"), "w", encoding="ascii") as fh:
        fh.write("".join(n + "\n" for n in names))
    return 0


def _docker_major(ctx):
    v = "".join(ctx.lines("docker"))[:32]
    m = re.match(r"([0-9]{1,4})\.", v)
    return int(m.group(1)) if m else 0


def cmd_uplan(ctx):
    """Решение по каждому выходу до любых изменений: имя К15 и его хвост, адрес, профиль, семейство, Docker.
    Факты ноды собрал keyinstall.sh: uprof — «профиль линия порт enabled» установленных профилей; own4, own6 —
    публичные адреса интерфейсов (ga_edge_list, ga_site_own_ips6); docker — версия Docker; unames.json — имена
    пользователей, их профили, enabled и off — профили с выключенным пиром (без ключей). Итог — uplan: «имя профиль
    семейство адрес existed main» по строке."""
    task = ctx.read_json(ctx.path("utask.json"))
    unames = ctx.read_json(ctx.path("unames.json"), None)
    if type(task) is not dict or type(unames) is not list:
        return refuse(ctx, "E_INTERNAL", {})
    have, off = {}, {}
    for u in unames:
        if type(u) is dict and is_str(u.get("name")) and type(u.get("profiles")) is list \
                and type(u.get("enabled")) is bool and type(u.get("off")) is list:
            have[u["name"]] = [p for p in u["profiles"] if is_str(p)]
            # Выключен (export_conf): весь пользователь — None, иначе профили с выключенным пиром.
            off[u["name"]] = None if not u["enabled"] else [p for p in u["off"] if is_str(p)]
    avail = {}
    for ln in ctx.lines("uprof"):
        f = ln.split()
        if len(f) >= 3 and f[0] in PROFILE_ORDER and f[2].isdigit() and (len(f) < 4 or f[3] != "false"):
            avail[f[0]] = (f[1], int(f[2]))
    own4 = set(x for x in ctx.lines("own4") if v_addr4(x))
    own6 = set()
    for x in ctx.lines("own6"):
        try:
            a = ipaddress.IPv6Address(x.strip())
        except ValueError:
            continue
        if a in NET6:
            own6.add(str(a))
    main = {4: task["addr4"], 6: task["addr6"]}
    plan, seen = [], set()
    for u in task["users"]:
        name, fam = u["name"], u["family"]
        m = K15_RE.fullmatch(name)
        # Имя — по К15, не длиннее правила имён продукта (32), одно на вызов, v4/v6 — то же семейство.
        if m is None or len(name) > 32 or name in seen or m.group(3) != str(fam):
            return refuse(ctx, "E_KEY_FIELD_VALUE", {"field": "name"})
        seen.add(name)
        addr = u.get("addr", main[fam])
        if addr is None:
            return refuse(ctx, "E_UNSUPPORTED", {"product": PRODUCT, "what": "feature:family6"})
        if addr_of(addr, fam) is None:
            return refuse(ctx, "E_KEY_FIELD_VALUE", {"field": "addr"})
        is_main = addr == main[fam]
        tail = m.group(4)
        if (tail is not None and tail != addr_tail(addr)) or (tail is None and not is_main):
            return refuse(ctx, "E_KEY_FIELD_VALUE", {"field": "name"})
        want = u.get("profile")
        prof = want if want is not None else next((p for p in PROFILE_ORDER if p in avail), None)
        existed = name in have
        if existed and prof not in have[name]:
            # Имя уже есть, а профиля такого у него нет — его же ключ на том профиле, что у него есть (второго
            # пользователя с тем же именем не заводим).
            prof = next((p for p in PROFILE_ORDER if p in have[name] and p in avail), prof)
        if prof not in avail:
            what = "feature:profile" if prof is None else "feature:profile-" + prof
            return refuse(ctx, "E_UNSUPPORTED", {"product": PRODUCT, "what": what})
        if existed and (off[name] is None or prof in off[name]):
            # Имя есть, а пользователь или его пир на этом профиле выключен — ключ не подключится. Включать за
            # владельца не будем: отказ всему вызову, до изменений.
            return write_uresult(ctx, "E_NOT_ALLOWED", {"field": "name", "reason": "disabled"}, extra={"name": name})
        if not is_main:
            # Не основной адрес — только адрес интерфейса этого сервера (U1.1); основной за NAT на интерфейсе может
            # не быть — его сверил goInstaller.
            if addr not in (own4 if fam == 4 else own6):
                return refuse(ctx, "E_KEY_FIELD_VALUE", {"field": "addr"})
            if fam == 6 and _docker_major(ctx) < DOCKER_ADDR6_MAJOR:
                return refuse(ctx, "E_UNSUPPORTED", {"product": PRODUCT, "what": "feature:addr6"})
        plan.append("%s %s %d %s %d %d" % (name, prof, fam, addr, 1 if existed else 0, 1 if is_main else 0))
    with open(ctx.path("uplan"), "w", encoding="ascii") as fh:
        fh.write("".join(x + "\n" for x in plan))
    return 0


def build_uexits(ctx):
    """exits ответа add: поля выхода установки по ключу (build_exits) и addr, existed; host = addr."""
    out = []
    for i, ln in enumerate(ctx.lines("uplan")):
        try:
            name, prof, fam, addr, existed, _main = ln.split()
            with open(ctx.path("exits/%d.conf" % i), encoding="utf-8") as fh:
                conf = fh.read()
            with open(ctx.path("exits/%d.meta" % i), encoding="ascii") as fh:
                line, port = fh.read().split()
            port, fam = int(port), int(fam)
        except (OSError, ValueError):
            return None
        if not conf.strip():
            return None
        out.append({"name": name, "kind": "awg", "profile": prof, "line": line, "family": fam, "host": addr,
                    "port": port, "transport": "udp", "format": "conf", "key": conf, "addr": addr,
                    "existed": existed == "1"})
    return out


def umessage(texts, action, code, detail, rc, extra):
    """Тексты, свои у выдачи и удаления выходов; None — общий текст message()."""
    if code == "OK" and action == "user-add":
        return fmt(texts.get("gk_u_add_ok", "gk_u_add_ok %s %s"),
                   [str(extra.get("n_exits", 0)), str(extra.get("n_existed", 0))])
    if code == "OK":
        return fmt(texts.get("gk_u_del_ok", "gk_u_del_ok %s %s"),
                   [str(extra.get("n_removed", 0)), str(extra.get("n_missing", 0))])
    if code == "E_INSTALL_FAILED":
        key = "gk_u_del_failed" if action == "user-del" else ("gk_u_add_failed" if rc == 4 else "gk_u_add_failed_left")
        return fmt(texts.get(key, key + " %s"), [shown(detail.get("step", ""))])
    if code == "E_NOT_ALLOWED" and detail.get("reason") == "disabled":
        return fmt(texts.get("gk_u_e_disabled", "gk_u_e_disabled %s"), [shown(extra.get("name") or "?")])
    if code == "E_NOT_ALLOWED":
        return fmt(texts.get("gk_u_e_not_allowed", "gk_u_e_not_allowed %s"), [shown(detail.get("name") or "?")])
    if code == "E_KEY_FORMAT":
        return texts.get("gk_u_e_format", "gk_u_e_format")
    return None


def write_uresult(ctx, code, detail, rc=None, extra=None):
    cfg = ctx.read_json(ctx.config, {})
    cfg = cfg if isinstance(cfg, dict) else {}
    lang = (cfg.get("lang") if one_of("ru", "en")(cfg.get("lang")) else None) \
        or (ctx.env_lang if one_of("ru", "en")(ctx.env_lang) else None) or "en"
    texts = load_texts(ctx, lang)
    if rc is None:
        rc = RC.get(code, 1)
    if code == "E_INSTALL_FAILED" and not STEP_RE.fullmatch(str(detail.get("step", ""))):
        detail = dict(detail, step="unknown")
    extra = dict(extra or {})
    if ctx.action == "user-add":
        exits = []
        if code == "OK":
            exits = build_uexits(ctx)
            if exits is None:
                return write_uresult(ctx, "E_INSTALL_FAILED", {"product": PRODUCT, "step": "keys"}, rc=5)
            extra.update(n_exits=len(exits), n_existed=sum(1 for e in exits if e["existed"]))
        tail = {"exits": exits}
    else:
        # Что снято и чего не было — и при сбое на середине: до сбоя снятые уже сняты.
        names = set(ctx.lines("udel"))
        removed = [n for n in ctx.lines("uremoved") if n in names]
        missing = [n for n in ctx.lines("umissing") if n in names]
        extra.update(n_removed=len(removed), n_missing=len(missing))
        tail = {"removed": removed, "missing": missing}
    res = {"ok": code == "OK", "code": code, "message": message(ctx, texts, code, detail, rc, extra),
           "detail": detail}
    res.update(tail)
    atomic_write(ctx.path("result.json"), (json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
                 .encode("utf-8"), 0o600)
    with open(ctx.path("result.rc"), "w", encoding="ascii") as fh:
        fh.write("%d\n" % rc)
    return rc


def cmd_emit(ctx, args):
    code = args[0] if args else "E_INTERNAL"
    if code not in RC and code != "E_INSTALL_FAILED":
        code = "E_INTERNAL"
    detail, rc, changed, replayed, full, left, changed_if_left = {}, None, False, False, False, False, False
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--detail" and i + 1 < len(args):
            try:
                detail = json.loads(args[i + 1])
            except ValueError:
                detail = {}
            i += 1
        elif a == "--rc" and i + 1 < len(args):
            rc = int(args[i + 1]) if args[i + 1].isdigit() else None
            i += 1
        elif a == "--changed":
            changed = True
        elif a == "--changed-if-left":
            changed_if_left = True
        elif a == "--replayed":
            replayed = True
        elif a == "--full":
            full = True
        elif a == "--left":
            left = True
        i += 1
    if not isinstance(detail, dict):
        detail = {}
    if code == "E_INSTALL_FAILED" and rc not in (4, 5):
        rc = 5
    write_result(ctx, code, detail, rc=rc, changed=changed, replayed=replayed, full=full, left=left,
                 changed_if_left=changed_if_left)
    return 0


def main(argv):
    opts, i = {}, 0
    while i + 1 < len(argv) and argv[i].startswith("--"):
        opts[argv[i][2:]] = argv[i + 1]
        i += 2
    rest = argv[i:]
    if "work" not in opts or not rest:
        sys.stderr.write("keytask: usage\n")
        return 64
    ctx = Ctx(opts)
    cmd, args = rest[0], rest[1:]
    if cmd == "check":
        return cmd_ucheck(ctx) if ctx.action in UACTIONS else cmd_check(ctx)
    if cmd == "uplan" and ctx.action == "user-add":
        return cmd_uplan(ctx)
    if cmd == "probe":
        return cmd_probe(ctx)
    if cmd == "marker" and len(args) == 2 and args[0] == "set":
        return cmd_marker(ctx, args[1])
    if cmd == "marker" and len(args) == 2 and args[0] == "get":
        return cmd_marker_get(ctx, args[1])
    if cmd == "marker" and args == ["inherit"]:
        return cmd_marker_inherit(ctx)
    if cmd == "marker" and args == ["certbot"]:
        return cmd_marker_certbot(ctx)
    if cmd == "lock" and len(args) == 2:
        return cmd_lock(ctx, args[0], args[1])
    if cmd == "registry" and len(args) == 1:
        return cmd_registry(ctx, args[0])
    if cmd == "left":
        return cmd_left(ctx)
    if cmd == "keystate" and len(args) == 1:
        return cmd_keystate(ctx, args[0])
    if cmd == "terms":
        return cmd_terms(ctx)
    if cmd == "access" and len(args) == 1:
        return cmd_access(ctx, args[0])
    if cmd == "emit":
        return cmd_emit(ctx, args)
    if cmd == "step-ok" and len(args) == 1:
        return 0 if STEP_RE.fullmatch(args[0]) else 1
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
