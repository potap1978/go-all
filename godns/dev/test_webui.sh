#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# test_webui.sh — веб-панель: чистая логика, без root и без сети.
#
# Проверяется контракт входа (godns-web/server.py) и bash-обвязка
# (lib/webui.sh) на фикстурах во временном дереве. Сеть не нужна:
# отправка кода в Telegram подменяется, HTTP гоняется только по
# петле 127.0.0.1 на эфемерном порту.
#
# Обязательные отрицательные тесты (их отсутствие делает набор липой):
#   • код НЕ принимается после истечения TTL (300 с);
#   • код НЕ принимается на шестой попытке — даже правильный;
#   • чужой initData (битая подпись / не-админ / протухший) отвергается;
#   • запрос с посторонним Host отвергается (DNS-rebinding).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fail=0
ok()  { printf '  [ OK ] %s\n' "$1"; LAST_OK="$1"; }
bad() { printf '  [FAIL] %s\n' "$1"; fail=$((fail+1)); }

# Под `set -euo pipefail` любая необработанная единица убивает файл, и
# итоговый подвал не печатается вовсе: набор «падал», не назвав ни
# виновника, ни даже факт провала — на глаз это выглядело как обрыв.
# Ловушка называет строку и последнюю пройденную проверку.
LAST_OK="(ни одной)"
_died() {
    local rc=$? ln="$1"
    [ "$rc" -eq 0 ] && return 0
    printf '\n  \033[0;31m✗ test_webui.sh оборвался на строке %s (код %s)\033[0m\n' "$ln" "$rc"
    printf '    последняя пройденная проверка: %s\n\n' "$LAST_OK"
}
trap '_died "$LINENO"' ERR

# ═══════════════════════════════════════════════════════════════════════
# ЧАСТЬ 1 — server.py: вход тремя путями, отказы, страж Host
# ═══════════════════════════════════════════════════════════════════════
echo "== 1. server.py: аутентификация и стражи =="

mkdir -p "$WORK/etc/webui" "$WORK/static/sections" "$WORK/opt" "$WORK/var/lib/godns/filters" "$WORK/etc/dnsdist" "$WORK/systemd-dropin"
cat > "$WORK/opt/config.json" <<'EOF'
{"domain": "dns.example.org", "webui_path": "PaNeLsEcReT16ch", "doh_port": "4443", "doh_path": "abc"}
EOF
cat > "$WORK/etc/bot.env" <<'EOF'
BOT_TOKEN=123456:TEST-FIXTURE-TOKEN-abc
ALLOWED_IDS=424242, 777000
EOF
chmod 600 "$WORK/etc/bot.env"
printf 'GODNS-PANEL-INDEX-MARKER\n' > "$WORK/static/index.html"
printf '/* css-marker */\n' > "$WORK/static/theme.css"

export GODNS_ETC="$WORK/etc"
export GODNS_DIR="$WORK/opt"
export GODNS_CONFIG="$WORK/opt/config.json"
export GODNS_STATS_DIR="$WORK/var/lib/godns"
export GODNS_FILTERS_VAR="$WORK/var/lib/godns/filters"
export DNSDIST_CONF="$WORK/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="$WORK/systemd-dropin"
export GODNS_WEB_DIR="$WORK/web"
export GODNS_WEB_STATIC="$WORK/static"
# Словарь панели кладём в песочницу: перевод теперь часть поведения, и без
# него wt() уходит в запасной вид, а проверки сообщений сравнивают текст.
mkdir -p "$WORK/static/lang"
cp "$REPO/godns-web/static/lang/"*.json "$WORK/static/lang/" 2>/dev/null || true
export GODNS_WEB_TOKEN_FILE="$WORK/etc/webui/token"
export GODNS_WEB_SESSIONS_FILE="$WORK/web-sessions.json"
export GODNS_WEB_BOT_ENV="$WORK/etc/bot.env"
export GODNS_PROGRAM_DIR="$REPO"

if python3 - "$REPO" <<'PY'; then ok "python-контракт входа — все проверки внутри прошли"; else bad "python-контракт входа (подробности выше)"; fi
import hashlib
import hmac
import http.cookies
import importlib.util
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

repo = sys.argv[1]
spec = importlib.util.spec_from_file_location("godns_web", repo + "/godns-web/server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

failures = []


def _deep_json_recurses():
    """Достижим ли RecursionError телом, которое мы вообще принимаем.

    Ветка `except RecursionError` в read_json_body нужна ровно тогда,
    когда переполнить разборщик можно телом НЕ БОЛЬШЕ нашего лимита в
    1 МБ. Проверять это фиксированной глубиной нельзя: порог зависит от
    версии Python. Первый вариант теста зашил 6000 — на macOS (3.9) это
    падало, на Ubuntu (3.12) разбиралось штатно, и набор был зелёным на
    одной машине и красным на другой.

    Ищем порог удвоением. Каждый уровень стоит два байта, поэтому предел
    поиска — половина лимита тела.
    """
    limit = 1024 * 1024 // 2
    depth = 1000
    while depth <= limit:
        try:
            json.loads("[" * depth + "]" * depth)
        except RecursionError:
            return True
        except Exception:
            return False
        depth *= 2
    return False


def check(name, cond, detail=""):
    if cond:
        print("     ok: " + name)
    else:
        failures.append(name)
        print("     FAIL: " + name + ("  [" + str(detail) + "]" if detail else ""))


BOT_TOKEN = "123456:TEST-FIXTURE-TOKEN-abc"


def make_init_data(uid, auth_date, token=BOT_TOKEN, tamper=False):
    user = json.dumps({"id": uid, "first_name": "T"})
    data = {"auth_date": str(int(auth_date)), "query_id": "AA", "user": user}
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if tamper:
        calc = ("0" if calc[0] != "0" else "1") + calc[1:]
    data["hash"] = calc
    return urllib.parse.urlencode(data)


now = time.time()

# ── подпись мини-аппа ───────────────────────────────────────────────────
check("initData админа с верной подписью принимается",
      srv.verify_telegram_init_data(make_init_data(424242, now), now=now) == "424242")
check("initData второго админа принимается",
      srv.verify_telegram_init_data(make_init_data(777000, now), now=now) == "777000")
check("ЧУЖОЙ initData: битая подпись отвергается",
      srv.verify_telegram_init_data(make_init_data(424242, now, tamper=True), now=now) is None)
check("ЧУЖОЙ initData: подпись чужого бота отвергается",
      srv.verify_telegram_init_data(make_init_data(424242, now, token="999:OTHER"), now=now) is None)
check("ЧУЖОЙ initData: валидная подпись, но НЕ админ — отвергается",
      srv.verify_telegram_init_data(make_init_data(31337, now), now=now) is None)
check("протухший initData (25 часов) отвергается",
      srv.verify_telegram_init_data(make_init_data(424242, now - 25 * 3600), now=now) is None)
check("пустой initData отвергается",
      srv.verify_telegram_init_data("", now=now) is None)

# ── 2FA: код, TTL, попытки, квоты ───────────────────────────────────────
sent = []
srv._telegram_send = lambda chat_id, text: (sent.append((chat_id, text)) or True)


def last_code():
    m = re.search(r"\b(\d{6})\b", sent[-1][1])
    return m.group(1) if m else ""


t0 = now
okk, msg = srv.tfa_request("203.0.113.7", now=t0)
check("код отправляется", okk, msg)
check("код уходит ВСЕМ админам, не первому попавшемуся",
      {c for c, _ in sent} == {"424242", "777000"}, sent)
code = last_code()
check("в сообщении есть шестизначный код", len(code) == 6)

okk, msg = srv.tfa_verify(code, now=t0 + srv.TFA_CODE_TTL + 1)
check("ОТРИЦАТЕЛЬНЫЙ: правильный код ПОСЛЕ TTL (301 с) не принимается",
      not okk and "истёк" in msg, msg)

okk, msg = srv.tfa_request("203.0.113.7", now=t0 + 40)
check("новый код после паузы выдаётся", okk, msg)
code = last_code()
okk, msg = srv.tfa_verify(code, now=t0 + 41)
check("правильный код в срок принимается", okk, msg)
okk, msg = srv.tfa_verify(code, now=t0 + 42)
check("код одноразовый: повторный ввод того же кода отвергается", not okk, msg)

okk, _ = srv.tfa_request("203.0.113.7", now=t0 + 80)
check("третий код выдан (для теста попыток)", okk)
code = last_code()
for i in range(5):
    okk, msg = srv.tfa_verify("000111", now=t0 + 81 + i)
    check("неверная попытка %d/5 отклонена" % (i + 1), not okk)
okk, msg = srv.tfa_verify(code, now=t0 + 90)
check("ОТРИЦАТЕЛЬНЫЙ: ШЕСТАЯ попытка не принимается, даже с ПРАВИЛЬНЫМ кодом",
      not okk and "попыток" in msg, msg)

okk, msg = srv.tfa_request("203.0.113.7", now=t0 + 95)
check("кулдаун: повторный запрос кода раньше 30 с отклоняется",
      not okk and "повторите" in msg, msg)

srv._TFA_REQUESTS.clear()
tq = t0 + 10000
for i in range(5):
    okk, _ = srv.tfa_request("198.51.100.2", now=tq + i * 31)
    check("квота: запрос %d/5 в час проходит" % (i + 1), okk)
okk, msg = srv.tfa_request("198.51.100.2", now=tq + 5 * 31)
check("квота: ШЕСТОЙ запрос кода за час с адреса отклоняется",
      not okk and "час" in msg, msg)
okk, _ = srv.tfa_request("192.0.2.99", now=tq + 5 * 31 + 1)
check("квота считается ПО адресу: другой адрес не заперт", okk)

# ── упавший бот не съедает квоту ────────────────────────────────────────
srv._TFA_REQUESTS.clear()
srv._telegram_send = lambda chat_id, text: False
okk, msg = srv.tfa_request("203.0.113.50", now=tq + 400)
check("бот лежит: запрос кода честно проваливается", not okk, msg)
srv._telegram_send = lambda chat_id, text: (sent.append((chat_id, text)) or True)
okk, msg = srv.tfa_request("203.0.113.50", now=tq + 401)
check("квота возвращена: следующий запрос не упирается в кулдаун", okk, msg)

# ── сессии и билеты ─────────────────────────────────────────────────────
s = srv.session_create(now=tq)
check("свежая сессия валидна", srv.session_valid(s, now=tq + 10))
check("сессия умирает после 12 часов", not srv.session_valid(s, now=tq + srv.SESSION_TTL + 1))
tk = srv.ticket_create(now=tq)
check("билет гасится один раз", srv.ticket_redeem(tk, now=tq + 5))
check("погашенный билет мёртв", not srv.ticket_redeem(tk, now=tq + 6))
tk2 = srv.ticket_create(now=tq)
check("просроченный билет (61 с) мёртв", not srv.ticket_redeem(tk2, now=tq + srv.TICKET_TTL + 1))

# ── 2FA: смена адреса не обходит лимит ──────────────────────────────────
# ГРАБЛИ: квоты считались ТОЛЬКО по client_ip. У атакующего с IPv6-подсетью
# адресов сколько угодно — каждый «новый» проходил и кулдаун, и часовую
# квоту, и админа заваливало кодами в Telegram. Плюс запись в словаре
# вычищалась лишь при ПОВТОРНОМ заходе того же адреса: одноразовые
# оставались навсегда.
_sent_real = srv._telegram_send
srv._telegram_send = lambda a, t: True
srv._TFA_REQUESTS.clear()
_passed = sum(1 for i in range(200)
              if srv.tfa_request("10.0.%d.%d" % (i // 250, i % 250),
                                 now=1000.0 + i)[0])
check("смена адреса не обходит потолок (прошло ровно столько, сколько разрешено)",
      _passed == srv.TFA_GLOBAL_PER_HOUR, "прошло %d" % _passed)
check("словарь адресов не растёт без предела",
      len(srv._TFA_REQUESTS) <= srv.TFA_IPS_MAX,
      "записей %d" % len(srv._TFA_REQUESTS))
# Спустя час всё открывается снова — потолок не должен запирать навсегда.
_later, _ = srv.tfa_request("10.9.9.9", now=1000.0 + 4000)
check("через час доступ снова открыт", _later)
check("истёкшие адреса убраны", len(srv._TFA_REQUESTS) <= 2,
      "осталось %d" % len(srv._TFA_REQUESTS))
srv._TFA_REQUESTS.clear()
srv._TFA_STATE.update({"hash": "", "expires": 0.0, "attempts": 0})
srv._telegram_send = _sent_real

# ── проверка подписи не спотыкается о неASCII ───────────────────────────
# ГРАБЛИ: hmac.compare_digest на строке с неASCII бросает TypeError, а hash
# в init_data целиком задаёт клиент. Вместо честного None вылетало
# исключение → 500 и полная трассировка в журнал на КАЖДЫЙ запрос.
check("подпись с неASCII-hash отвергается, а не падает",
      srv.verify_telegram_init_data("user=%7B%22id%22%3A1%7D&hash=%D0%9F%D0%B0") is None)
check("подпись с эмодзи-hash отвергается, а не падает",
      srv.verify_telegram_init_data("user=%7B%22id%22%3A1%7D&hash=%F0%9F%99%82") is None)

# ── отзыв доступа гасит живую сессию ────────────────────────────────────
# ГРАБЛИ: сессия хранила только СРОК, и guard_request на живой сессии
# больше ни с чем не сверялся. Админа вычёркивали из bot.env, чтобы
# отобрать доступ, а его открытая вкладка панели — а панель работает от
# root — жила ещё двенадцать часов. Отозвать можно было только
# перезапуском службы.
ENV_PATH = os.environ["GODNS_WEB_BOT_ENV"]
TOK_PATH = os.environ["GODNS_WEB_TOKEN_FILE"]
_env_before = open(ENV_PATH).read()
# Файл токена трогаем — значит обязаны вернуть и СОДЕРЖИМОЕ, и РЕЖИМ:
# ниже по набору проверяются его длина и права 0600, и первый вариант
# этих тестов уронил обе проверки, оставив после себя 0644 и 23 байта.
# Файла может ещё не быть — его создаёт часть 2 набора. Тогда наша
# задача не «вернуть содержимое», а не оставить его после себя вовсе.
try:
    _tok_before = open(TOK_PATH, "rb").read()
    _tok_mode_before = os.stat(TOK_PATH).st_mode & 0o777
except FileNotFoundError:
    _tok_before = None
    _tok_mode_before = None


def _set_admins(value):
    open(ENV_PATH, "w").write(
        "BOT_TOKEN=1234567890:FAKE-TOKEN-FOR-TESTS-XXXXXXXXXXXXXXXXXXX\n"
        "ADMIN_IDS=%s\n" % value)
    srv._GEN_CACHE["at"] = 0.0


_set_admins("424242,777")
s_id = srv.session_create(now=tq, tg_id="424242")
check("сессия мини-аппа годна", srv.session_valid(s_id, now=tq + 10))
_set_admins("777")
check("удалили админа — его вкладка погасла",
      not srv.session_valid(s_id, now=tq + 10))

_set_admins("777")
s_gen = srv.session_create(now=tq)
check("сессия из 2FA годна", srv.session_valid(s_gen, now=tq + 10))
_set_admins("777,888")
check("состав админов изменился — сессия без tg_id тоже погасла",
      not srv.session_valid(s_gen, now=tq + 10))

_set_admins("777")
s_tok = srv.session_create(now=tq)
open(TOK_PATH, "w").write("rotated-emergency-token\n")
srv._GEN_CACHE["at"] = 0.0
check("ротация аварийного токена гасит сессию",
      not srv.session_valid(s_tok, now=tq + 10))
if _tok_before is None:
    os.unlink(TOK_PATH)
    check("файла токена после теста нет, как и было",
          not os.path.exists(TOK_PATH))
else:
    open(TOK_PATH, "wb").write(_tok_before)
    os.chmod(TOK_PATH, _tok_mode_before)
    check("файл токена возвращён как был",
          open(TOK_PATH, "rb").read() == _tok_before
          and (os.stat(TOK_PATH).st_mode & 0o777) == _tok_mode_before)
srv._GEN_CACHE["at"] = 0.0

# И обратное: без изменений сессия жить обязана, иначе «отзыв» превратился
# бы в выброс хозяина на каждом чихе.
srv._GEN_CACHE["at"] = 0.0
s_live = srv.session_create(now=tq)
check("без изменений сессия живёт", srv.session_valid(s_live, now=tq + 10))
open(ENV_PATH, "w").write(_env_before)
srv._GEN_CACHE["at"] = 0.0

# ── состав админов читается как у демона ────────────────────────────────
# ГРАБЛИ: панель складывала id из ВСЕХ ключей, а botd брал только первый
# непустой. На bot.env, доставшемся от соседней сборки, человек оказывался
# админом панели (root), но не бота.
open(ENV_PATH, "w").write(
    "BOT_TOKEN=1234567890:FAKE-TOKEN-FOR-TESTS-XXXXXXXXXXXXXXXXXXX\n"
    "ADMIN_IDS=424242\n"
    "ALLOWED_IDS=999999\n")
srv._GEN_CACHE["at"] = 0.0
_ids = srv._bot_admin_ids()
check("первый непустой ключ побеждает, как у демона", _ids == {"424242"})
check("id из второго ключа админом не делает", "999999" not in _ids)
open(ENV_PATH, "w").write(_env_before)
srv._GEN_CACHE["at"] = 0.0

# ── кривое тело запроса — 400, а не 500 ─────────────────────────────────
check("глубоко вложенный JSON ломает разборщик (ветка не мёртвая)",
      _deep_json_recurses())

# ── разбор Host ─────────────────────────────────────────────────────────
check("host_name_only срезает порт", srv.host_name_only("dns.example.org:9445") == "dns.example.org")
check("host_name_only оставляет [::1]", srv.host_name_only("[::1]:8642") == "[::1]")
check("наш домен в допуске", "dns.example.org" in srv.allowed_hosts())
check("чужого домена в допуске нет", "evil.example" not in srv.allowed_hosts())

# ── ANSI-очистка ────────────────────────────────────────────────────────
check("strip_ansi снимает цвета",
      srv.strip_ansi("\x1b[0;32mOK\x1b[0m done") == "OK done\n")
check("strip_ansi оставляет последний кадр спиннера",
      srv.strip_ansi("wait |\rwait /\rготово") == "готово\n")

# ── живой страж: петлевой HTTP-сервер на эфемерном порту ────────────────
httpd = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
port = httpd.server_address[1]
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % port


def req(path, method="GET", host=None, body=None, headers=None):
    r = urllib.request.Request(base + path, method=method,
                               data=(json.dumps(body).encode() if body is not None else None))
    if host:
        r.add_header("Host", host)
    if body is not None:
        r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)


st, body, _ = req("/", host="evil.example")
check("ОТРИЦАТЕЛЬНЫЙ: посторонний Host отвергается (DNS-rebinding), а не обслуживается",
      st == 403 and "host" in body, (st, body[:80]))
st, body, _ = req("/api/auth/request", method="POST", host="evil.example",
                  headers={"X-GoDNS-Admin": "1"}, body={})
check("посторонний Host отвергается и на маршрутах входа", st == 403, st)

st, body, _ = req("/")
check("без сессии корень отдаёт страницу входа, не панель",
      st == 200 and "прислать код" in body.lower() and "GODNS-PANEL-INDEX-MARKER" not in body, st)
st, body, _ = req("/theme.css")
check("ассет без секретов отдаётся до входа (его тянет страница входа)",
      st == 200 and "css-marker" in body, st)
st, body, _ = req("/api/ports")
check("API без входа — 401, не данные", st == 401, (st, body[:60]))

tok = srv.admin_token()
st, body, hdrs = req("/?token=" + tok)
check("токен из файла пускает на петле (SSH-туннель)",
      st == 200 and "GODNS-PANEL-INDEX-MARKER" in body, st)
# ГРАБЛИ, снятые живым прогоном: панель чистит ?token=… из адресной строки,
# и без cookie первая же перезагрузка выкидывала на форму входа. Вход по
# токену обязан выдать сессионную cookie вместе со страницей.
check("вход по токену выдаёт сессионную cookie (реглесс перезагрузки)",
      "gd_session" in (hdrs.get("Set-Cookie") or ""), hdrs.get("Set-Cookie", "")[:60])
cookie_tok = http.cookies.SimpleCookie()
cookie_tok.load(hdrs["Set-Cookie"])
st, body, _ = req("/", headers={"Cookie": "gd_session=" + cookie_tok["gd_session"].value})
check("после перезагрузки cookie от токен-входа держит сессию",
      st == 200 and "GODNS-PANEL-INDEX-MARKER" in body, st)
check("на петлевом слушателе cookie БЕЗ Secure (иначе Safari её выбросит)",
      "Secure" not in hdrs["Set-Cookie"], hdrs["Set-Cookie"])
st, body, _ = req("/?token=WRONG-TOKEN-1234567890")
check("неверный токен НЕ пускает", "GODNS-PANEL-INDEX-MARKER" not in body, st)
st, body, _ = req("/PaNeLsEcReT16ch/")
check("секретный путь на петле тоже работает (единый адрес)",
      st == 200 and "прислать код" in body.lower(), st)

# полный вход по коду через HTTP: запрос → верификация → cookie → панель
sent.clear()
srv._TFA_REQUESTS.clear()
st, body, _ = req("/api/auth/request", method="POST", body={})
check("HTTP: код запрошен", st == 200 and json.loads(body)["ok"], (st, body[:80]))
code = last_code()
st, body, hdrs = req("/api/auth/verify", method="POST", body={"code": "999999"})
check("HTTP: неверный код — 401", st == 401, st)
st, body, hdrs = req("/api/auth/verify", method="POST", body={"code": code})
check("HTTP: верный код — 200 и Set-Cookie", st == 200 and "Set-Cookie" in hdrs, (st, hdrs.get("Set-Cookie", "")[:40]))
cookie = http.cookies.SimpleCookie()
cookie.load(hdrs["Set-Cookie"])
sess = cookie["gd_session"].value
st, body, _ = req("/", headers={"Cookie": "gd_session=" + sess})
check("HTTP: сессионная cookie открывает панель",
      st == 200 and "GODNS-PANEL-INDEX-MARKER" in body, st)
st, body, _ = req("/", headers={"Cookie": "gd_session=forged-session-value"})
check("HTTP: поддельная cookie панели не открывает",
      "GODNS-PANEL-INDEX-MARKER" not in body, st)

# мини-апп через HTTP: заголовок с подписью пускает в API
init_ok = make_init_data(424242, time.time())
st, body, _ = req("/api/ports", headers={srv.MINIAPP_INITDATA_HEADER: init_ok})
check("HTTP: подпись мини-аппа в заголовке пускает в API", st == 200, (st, body[:60]))
init_bad = make_init_data(31337, time.time())
st, body, _ = req("/api/ports", headers={srv.MINIAPP_INITDATA_HEADER: init_bad})
check("HTTP: не-админ с валидной подписью в API не допущен", st == 401, st)

st, body, hdrs = req("/api/auth/miniapp", method="POST", body={"init_data": init_ok})
check("HTTP: /api/auth/miniapp даёт cookie и билет",
      st == 200 and "Set-Cookie" in hdrs and json.loads(body).get("ticket"), st)
tkt = json.loads(body)["ticket"]
st, body, hdrs = req("/?s=" + urllib.parse.quote(tkt))
check("HTTP: билет ?s= открывает панель один раз",
      st == 200 and "GODNS-PANEL-INDEX-MARKER" in body, st)
check("HTTP: погашенный билет тоже выдаёт cookie — перезагрузка не выбрасывает",
      "gd_session" in (hdrs.get("Set-Cookie") or ""), hdrs.get("Set-Cookie", "")[:60])
st, body, _ = req("/?s=" + urllib.parse.quote(tkt))
check("HTTP: погашенный билет второй раз НЕ открывает",
      "GODNS-PANEL-INDEX-MARKER" not in body, st)

st, body, _ = req("/api/ports/dot", method="POST",
                  headers={"Cookie": "gd_session=" + sess},
                  body={"enabled": False})
check("HTTP: запись без X-GoDNS-Admin отвергается (страж CSRF)", st == 403, (st, body[:60]))
st, body, _ = req("/api/ports/dot", method="POST",
                  headers={"Cookie": "gd_session=" + sess, "X-GoDNS-Admin": "1"},
                  body={"enabled": False})
check("HTTP: выключение DoT без слова-подтверждения отвергается",
      st == 400 and "ВЫКЛЮЧИТЬ" in body, (st, body[:80]))
st, body, _ = req("/api/backups/restore", method="POST",
                  headers={"Cookie": "gd_session=" + sess, "X-GoDNS-Admin": "1"},
                  body={"name": "../../etc/passwd", "confirm": "ВОССТАНОВИТЬ"})
check("HTTP: имя копии с путём отвергается", st == 400, (st, body[:80]))

# путь наружу из статики
st, body, _ = req("/..%2f..%2fetc%2fpasswd", headers={"Cookie": "gd_session=" + sess})
check("HTTP: обход каталога статики не проходит", "root:" not in body, st)

# ── свой апстрим: контракт /api/upstreams/custom/* ──────────────────────
# Мост подменяется лямбдой, как выше подменён _telegram_send: проверяется
# ГРАНИЦА — что отвергнуто до моста, что и как ушло в argv и окружение, как
# разобран ответ. Саму lib проверяет часть 2 на bash.
H = {"Cookie": "gd_session=" + sess, "X-GoDNS-Admin": "1"}
calls = []
_bridge_real = srv.bridge
_bridge_rc = [0, "  ℹ  Разрешаю имя…\nip\t1.1.1.1\nsni\tone.one.one.one\nport\t853\nok\tyes\nlatency\t 12 мс (хол. 41)\n"]


def fake_bridge(action, *args, **kw):
    calls.append((action, args, kw))
    return tuple(_bridge_rc)


srv.bridge = fake_bridge
PROBE = "/api/upstreams/custom/probe"
good = {"proto": "dot", "host": "one.one.one.one", "port": "853", "path": "", "ack_plain": False}

st, body, _ = req(PROBE, method="POST", headers={"Cookie": "gd_session=" + sess}, body=good)
check("custom/probe без X-GoDNS-Admin — 403", st == 403, st)
st, body, _ = req(PROBE, method="POST", headers={"X-GoDNS-Admin": "1"}, body=good)
check("custom/probe без сессии — 401", st == 401, st)

# 400 на КАЖДЫЙ негодный аргумент — и ни один не доходит до моста.
for label, patch in [
    ("proto=quic", {"proto": "quic"}),
    ("host с пробелом", {"host": "a b"}),
    ("host с ;", {"host": "x;rm"}),
    ("host пустой", {"host": ""}),
    ("port=\"0\"", {"port": "0"}),
    ("port=0 числом (не «по умолчанию»)", {"port": 0}),
    ("port=70000", {"port": "70000"}),
    ("port=abc", {"port": "abc"}),
    ("path без /", {"proto": "doh", "path": "dns-query"}),
    ("path с {id}", {"proto": "doh", "path": "/{id}"}),
    ("ack_plain=maybe", {"ack_plain": "maybe"}),
]:
    calls.clear()
    st, body, _ = req(PROBE, method="POST", headers=H, body=dict(good, **patch))
    check("custom/probe: %s → 400, мост не звался" % label,
          st == 400 and not calls, (st, body[:80]))

calls.clear()
st, body, _ = req(PROBE, method="POST", headers=H, body=good)
act, args, kw = calls[-1]
check("проба: argv = proto host port ack, и только они",
      act == "custom_probe" and args == ("dot", "one.one.one.one", "853", "no"), (act, args))
d = json.loads(body)["data"]
check("проба rc 0 → 200, ok:true, ip и latency разобраны из TSV",
      st == 200 and d["ok"] is True and d["ip"] == "1.1.1.1"
      and d["latency"] == "12 мс (хол. 41)", (st, d))
check("проба: TSV-строк в output нет, текст для оператора есть",
      "\t" not in d["output"] and "Разрешаю" in d["output"], d["output"])
calls.clear()
st, body, _ = req(PROBE, method="POST", headers=H,
                  body=dict(good, proto="doh", port="", path="/secret-path"))
act, args, kw = calls[-1]
check("проба: путь DoH НЕ в argv (cmdline читает любой), а в окружении GODNS_CUSTOM_PATH",
      "/secret-path" not in " ".join(args)
      and (kw.get("env") or {}).get("GODNS_CUSTOM_PATH") == "/secret-path", (args, kw))

_bridge_rc[:] = [3, "ip\t1.1.1.1\nsni\tone.one.one.one\nport\t853\nok\tno\nlatency\t  — таймаут\n"]
st, body, _ = req(PROBE, method="POST", headers=H, body=good)
d = json.loads(body)["data"]
check("проба rc 3 (не ответил) → 200 и ok:false — результат, а не HTTP-ошибка",
      st == 200 and d["ok"] is False and d["needs_ack"] is False and "таймаут" in d["latency"], (st, d))
_bridge_rc[:] = [4, "ip\t8.8.8.8\nsni\t\nport\t53\nprivate\tno\nneeds_ack\tyes\nok\t-\n"]
st, body, _ = req(PROBE, method="POST", headers=H,
                  body=dict(good, proto="plain", host="8.8.8.8", port="53"))
d = json.loads(body)["data"]
check("проба rc 4 → 200, needs_ack:true, private:false, ok:false",
      st == 200 and d["needs_ack"] is True and d["private"] is False and d["ok"] is False, (st, d))
_bridge_rc[:] = [1, "  ✗  Имя nope.invalid не разрешилось.\n"]
st, body, _ = req(PROBE, method="POST", headers=H, body=dict(good, host="nope.invalid"))
check("проба rc 1 → 502, причина в data.output",
      st == 502 and "не разрешилось" in json.loads(body)["data"]["output"], (st, body[:120]))

# Одна проба за раз: замок занят → 409, до моста не доходит.
_bridge_rc[:] = [0, "ok\tyes\nlatency\t1 мс\n"]
srv._PROBE_LOCK.acquire()
try:
    calls.clear()
    st, body, _ = req(PROBE, method="POST", headers=H, body=good)
    check("проба занята → 409 web_cu_probe_busy, мост не звался",
          st == 409 and "проба уже идёт" in body and not calls, (st, body[:80]))
finally:
    srv._PROBE_LOCK.release()
st, body, _ = req(PROBE, method="POST", headers=H, body=good)
check("замок пробы отпущен после ответа", st == 200, st)

ADD = "/api/upstreams/custom"
addb = {"proto": "dot", "host": "one.one.one.one", "port": "853", "path": "",
        "name": "Мой DoT", "enable": False, "ack_plain": False}
for label, patch in [("name из 41 знака", {"name": "x" * 41}), ("name с |", {"name": "a|b"}),
                     ("name с ;", {"name": "a;b"}), ("enable=maybe", {"enable": "maybe"}),
                     ("host с пробелом", {"host": "a b"})]:
    calls.clear()
    st, body, _ = req(ADD, method="POST", headers=H, body=dict(addb, **patch))
    check("custom add: %s → 400, мост не звался" % label, st == 400 and not calls, (st, body[:80]))
st, body, _ = req(ADD, method="POST", headers=H, body=dict(addb, name="я" * 40))
check("custom add: кириллическое имя в 40 знаков проходит", st == 200, (st, body[:80]))
srv._CATALOG_AT = 12345.0
_bridge_rc[:] = [0, "  ✓  Добавлен: Мой DoT\nid\tcustom-one-one-one-one\n"]
calls.clear()
st, body, _ = req(ADD, method="POST", headers=H, body=dict(addb, enable="no"))
act, args, kw = calls[-1]
check("custom add: argv = proto host port name enable ack; enable:\"no\" — это НЕТ",
      act == "custom_add" and args == ("dot", "one.one.one.one", "853", "Мой DoT", "no", "no"), (act, args))
d = json.loads(body)["data"]
check("custom add → 200, data.id из TSV-строки, TSV в output нет",
      st == 200 and d["id"] == "custom-one-one-one-one" and "\t" not in d["output"]
      and "Добавлен" in d["output"], (st, d))
check("после добавления кэш каталога сброшен (_CATALOG_AT == 0)", srv._CATALOG_AT == 0.0, srv._CATALOG_AT)
calls.clear()
st, body, _ = req(ADD, method="POST", headers=H,
                  body=dict(addb, proto="doh", port="", path="/secret-path", enable=True, ack_plain=True))
act, args, kw = calls[-1]
check("custom add: путь DoH только в окружении; enable/ack → yes",
      "/secret-path" not in " ".join(args)
      and (kw.get("env") or {}).get("GODNS_CUSTOM_PATH") == "/secret-path"
      and args[4:] == ("yes", "yes"), (args, kw))
srv._CATALOG_AT = 12345.0
_bridge_rc[:] = [1, "  ✗  Такой апстрим уже есть: Мой DoT\n"]
st, body, _ = req(ADD, method="POST", headers=H, body=addb)
check("custom add: отказ lib (дубль) → 502 с причиной", st == 502 and "уже есть" in body, (st, body[:120]))
check("после отказа кэш каталога тоже сброшен", srv._CATALOG_AT == 0.0, srv._CATALOG_AT)

RM = "/api/upstreams/custom/remove"
st, body, _ = req(RM, method="POST", headers=H, body={"id": "custom-x"})
check("custom remove: без слова → 400 и слово УБРАТЬ в ответе", st == 400 and "УБРАТЬ" in body, (st, body[:80]))
st, body, _ = req(RM, method="POST", headers=H, body={"id": "../x"})
check("custom remove: слово проверяется ПЕРВЫМ — негодный id без слова получает отказ про слово",
      st == 400 and "УБРАТЬ" in body, (st, body[:80]))
for bad_id in ("../x", "cloudflare", "custom-", "custom-X", "custom-a/../b", ""):
    calls.clear()
    st, body, _ = req(RM, method="POST", headers=H, body={"id": bad_id, "confirm": "REMOVE"})
    check("custom remove: id %r → 400 web_cu_bad_id, мост не звался" % bad_id,
          st == 400 and "непохоже" in body and not calls, (st, body[:80]))
with srv._MEASURE_LOCK:
    srv._MEASURE["custom-x"] = {"warm": 5}
    srv._MEASURE["cloudflare"] = {"warm": 7}
srv._CATALOG_AT = 12345.0
_bridge_rc[:] = [0, "  ✓  Удалён: Мой DoT\n"]
calls.clear()
st, body, _ = req(RM, method="POST", headers=H, body={"id": "custom-x", "confirm": "REMOVE"})
check("custom remove: слово REMOVE принимается, мост получил custom_remove custom-x",
      st == 200 and calls[-1][0] == "custom_remove" and calls[-1][1] == ("custom-x",), (st, calls))
check("после удаления замер записи забыт, чужой — нет, кэш каталога сброшен",
      "custom-x" not in srv._MEASURE and "cloudflare" in srv._MEASURE and srv._CATALOG_AT == 0.0)
with srv._MEASURE_LOCK:
    srv._MEASURE["custom-x"] = {"warm": 5}
_bridge_rc[:] = [1, "  ✗  Это единственный апстрим в рабочем наборе\n"]
st, body, _ = req(RM, method="POST", headers=H, body={"id": "custom-x", "confirm": "УБРАТЬ"})
check("custom remove: отказ lib (единственный) → 502, замер записи остаётся",
      st == 502 and "единственный" in body and "custom-x" in srv._MEASURE, (st, body[:120]))
with srv._MEASURE_LOCK:
    srv._MEASURE.clear()

# Каталог: девять полей нового моста и пять старого читаются одинаково.
_data_real = srv.bridge_data
CAT9 = ("custom-dns-example-org\tМой DoH\tnone\tсвой · DoH\tсвой\tyes\tdoh\t203.0.113.5:8443\tdns.example.org\n"
        "cloudflare\tCloudflare\tnone\tнет\tглобальный anycast\n")
srv.bridge_data = lambda action, *a, **kw: ((0, CAT9) if action == "catalog" else _data_real(action, *a, **kw))
srv._CATALOG = []
srv._CATALOG_AT = 0.0
st, body, _ = req("/api/upstreams", headers=H)
d = json.loads(body)["data"]
byid = {c["id"]: c for c in d["catalog"]}
cu = byid.get("custom-dns-example-org") or {}
check("каталог из 9 полей: custom:true, proto, addr, sni",
      st == 200 and cu.get("custom") is True and cu.get("proto") == "doh"
      and cu.get("addr") == "203.0.113.5:8443" and cu.get("sni") == "dns.example.org", (st, cu))
cf = byid.get("cloudflare") or {}
check("каталог из 5 полей (старый мост): custom:false, proto dot",
      cf.get("custom") is False and cf.get("proto") == "dot" and cf.get("addr") == "", cf)
check("custom_max читается из lib/providers.sh (PROV_CUSTOM_MAX=8)",
      d.get("custom_max") == 8, d.get("custom_max"))
srv.bridge_data = _data_real
srv.bridge = _bridge_real
srv._CATALOG = []
srv._CATALOG_AT = 0.0

httpd.shutdown()

if failures:
    print("ИТОГ: %d провал(ов): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PY

# ═══════════════════════════════════════════════════════════════════════
# ЧАСТЬ 2 — lib/webui.sh: чистая bash-логика на фикстурах
# ═══════════════════════════════════════════════════════════════════════
echo ""
echo "== 2. lib/webui.sh: порты, токен, юнит, адрес =="

export GODNS_ETC="$WORK/etc"
export GODNS_DIR="$WORK/opt"
export GODNS_CONFIG="$WORK/opt/config.json"
export GODNS_WEBUI_DIR="$WORK/web"
export GODNS_WEBUI_TOKEN_DIR="$WORK/etc/webui"
export GODNS_WEBUI_TOKEN_FILE="$WORK/etc/webui/token"
export GODNS_WEBUI_UNIT_DIR="$WORK/systemd"
export XUI_DB_PATH="$WORK/xui.db"

# t/tf до source: webui.sh сам их не определяет (это делает i18n.sh,
# которому нужен bash 4 — а тесты обязаны ходить и на macOS/bash 3.2).
t()  { printf '%s' "$1"; }
tf() { local k="$1"; shift; printf '%s %s' "$k" "$*"; }

# ── Заглушки СИСТЕМНЫХ операций ────────────────────────────────────────
# ГРАБЛИ, стоившие живого бота: песочница выше закрывает ПУТИ, но не
# действия над системой. godns_bot_remove/webui_remove зовут настоящие
# `systemctl disable --now` и `userdel`. Прогон набора на РАБОЧЕМ сервере
# остановил работающего бота и удалил его пользователя — в auth.log
# осталось `userdel 'godns-bot'`, а юнит после этого падал с 217/USER.
#
# Заглушки обязаны стоять ДО source библиотек. Не глушим молча, а ПИШЕМ
# вызовы: тест продолжает проверять, что снятие пыталось отключить юниты,
# — иначе заглушка спрятала бы и настоящую поломку снятия.
SYS_CALLS="${WORK}/syscalls.log"
: > "$SYS_CALLS"
systemctl() { printf 'systemctl %s\n' "$*" >> "$SYS_CALLS"; return 0; }
userdel()   { printf 'userdel %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
groupdel()  { printf 'groupdel %s\n'  "$*" >> "$SYS_CALLS"; return 0; }
deluser()   { printf 'deluser %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
useradd()   { printf 'useradd %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
adduser()   { printf 'adduser %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
runuser()   { printf 'runuser %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
ufw()       { printf 'ufw %s\n'       "$*" >> "$SYS_CALLS"; return 0; }

. "$REPO/lib/common.sh"
apt_q()     { printf 'apt_q %s\n'     "$*" >> "$SYS_CALLS"; return 0; }
. "$REPO/lib/qr.sh"
. "$REPO/lib/webui.sh"

# фикстура базы 3X-UI: случайный порт панели соседа
python3 - "$XUI_DB_PATH" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("create table settings (key text, value text)")
con.execute("insert into settings values ('webPort', '34567')")
con.execute("insert into settings values ('subPort', '2096')")
con.commit()
PY

if _webui_port_reserved 443; then ok "443 зарезервирован соседями всегда"; else bad "443 должен быть зарезервирован"; fi
if _webui_port_reserved 853; then ok "853 (наш DoT) зарезервирован"; else bad "853 должен быть зарезервирован"; fi
if _webui_port_reserved 4443; then ok "порт DoH из config.json зарезервирован"; else bad "4443 из конфига должен быть зарезервирован"; fi
if _webui_port_reserved 34567; then ok "случайный порт 3X-UI из x-ui.db зарезервирован (только чтение)"; else bad "34567 из x-ui.db должен быть зарезервирован"; fi
if _webui_port_reserved 2096; then ok "subPort 3X-UI из x-ui.db зарезервирован"; else bad "2096 из x-ui.db должен быть зарезервирован"; fi
if _webui_port_reserved 9445; then bad "9445 не должен быть зарезервирован"; else ok "свободный кандидат 9445 не считается занятым"; fi

p=$(webui_pick_port) || p=""
if [ -n "$p" ] && ! _webui_port_reserved "$p"; then ok "webui_pick_port выдал незарезервированный порт ($p)"; else bad "webui_pick_port: [$p]"; fi

# webui_url: собирается только при полном комплекте
config_set webui_port "9445"
config_set webui_path ""
u=$(webui_url) || u=""
if [ -z "$u" ]; then ok "webui_url пуст без webui_path"; else bad "webui_url без пути должен быть пуст: [$u]"; fi
config_set webui_path "PaNeLsEcReT16ch"
u=$(webui_url) || u=""
if [ "$u" = "https://dns.example.org:9445/PaNeLsEcReT16ch/" ]; then ok "webui_url собирает адрес с секретным путём"; else bad "webui_url: [$u]"; fi

# токен: 0600, стабилен между вызовами, не пустой
if webui_ensure_token; then ok "webui_ensure_token создал токен"; else bad "webui_ensure_token"; fi
tok1=$(cat "$GODNS_WEBUI_TOKEN_FILE")
perm=$(python3 -c "import os,sys;print(oct(os.stat(sys.argv[1]).st_mode & 0o777))" "$GODNS_WEBUI_TOKEN_FILE")
if [ "$perm" = "0o600" ]; then ok "токен лежит 0600"; else bad "права токена: $perm"; fi
webui_ensure_token || true
tok2=$(cat "$GODNS_WEBUI_TOKEN_FILE")
if [ -n "$tok1" ] && [ "$tok1" = "$tok2" ]; then ok "повторный вызов не перегенерирует токен"; else bad "токен изменился между вызовами"; fi
# Токен мог создать и server.py (token_urlsafe: есть «-» и «_»), и bash
# (random_path: A-Za-z0-9). Инвариант один: символы из TOKEN_RE сервера —
# иначе ?token=… искалечится в адресной строке.
case "$tok1" in *[!A-Za-z0-9_.~=-]*) bad "в токене посторонние символы"; ;; *) ok "токен URL-безопасен";; esac
if [ "${#tok1}" -ge 32 ]; then ok "токен достаточно длинный (${#tok1})"; else bad "токен короткий: ${#tok1}"; fi

# юнит: имя строго godns-, ExecStart указывает в наш каталог
if _webui_write_unit "/opt/prog"; then ok "_webui_write_unit записал юнит"; else bad "_webui_write_unit"; fi
unit="$WORK/systemd/godns-web.service"
if [ -s "$unit" ]; then ok "юнит на месте: godns-web.service (префикс godns-)"; else bad "нет юнита $unit"; fi
if grep -q "ExecStart=/usr/bin/python3 $WORK/web/server.py" "$unit"; then ok "ExecStart смотрит в наш каталог"; else bad "ExecStart в юните"; fi
if grep -q "GODNS_PROGRAM_DIR=/opt/prog" "$unit"; then ok "юнит несёт GODNS_PROGRAM_DIR для моста"; else bad "нет GODNS_PROGRAM_DIR в юните"; fi
if grep -qE "govless|gotelegram|x-ui|telemt|gocdn" "$unit"; then bad "в юните чужие имена"; else ok "в юните нет чужих имён"; fi

# webui_set_* — проверка аргументов (без установленного движка это
# чистая валидация: engine_is_installed=false ⇒ webui_apply — no-op)
engine_is_installed() { return 1; }
if webui_set_ports "0" "853" >/dev/null 2>&1; then bad "порт 0 не должен приниматься"; else ok "порт 0 отвергается"; fi
if webui_set_ports "70000" "853" >/dev/null 2>&1; then bad "порт 70000 не должен приниматься"; else ok "порт 70000 отвергается"; fi
if webui_set_ports "4443" "4443" >/dev/null 2>&1; then bad "совпадающие порты не должны приниматься"; else ok "совпадающие DoH/DoT отвергаются"; fi
if webui_set_dot "maybe" >/dev/null 2>&1; then bad "set_dot maybe не должен приниматься"; else ok "set_dot принимает только yes|no"; fi

# ГРАБЛИ: здесь стояла заглушка `prov_exists` с выдуманным «quad9», и
# пока функция только проверяла аргументы, этого хватало. Но панель обязана
# ПЕРЕСОБИРАТЬ канонические записи `id|proto|host|port|sni|path` — движок
# рендерит только из них. Пока она этого не делала, смена набора из панели
# не доезжала до dnsdist вовсе, а панель рапортовала «применено». Заглушка
# такую подмену пропускала: настоящих записей ей строить было не из чего.
# Поэтому теперь берём НАСТОЯЩИЕ идентификаторы каталога.
# Настоящий каталог сюда не тянем: lib/providers.sh требует bash 4.0+, а
# эти тесты обязаны идти на macOS без контейнера. Сборку записей проверяет
# test_engine.sh; здесь проверяется КОНТРАКТ панели — что она пересобирает
# записи, а не пишет один список.
# lib/engine.sh грузится и на bash 3.2 (свой guard он держит внутри), а
# engine_upstreams_store — та самая общая сборка, которую панель обязана
# звать вместо голого config_set upstream_ids.
. "$REPO/lib/engine.sh"
prov_exists() { case "$1" in cloudflare|quad9-unfiltered) return 0;; *) return 1;; esac; }
engine_upstream_record() {
    case "$1" in
        cloudflare)        printf 'cloudflare|dot|1.1.1.1|853|one.one.one.one|' ;;
        quad9-unfiltered)  printf 'quad9-unfiltered|dot|9.9.9.10|853|dns10.quad9.net|' ;;
        *) return 1 ;;
    esac
}
if webui_set_upstreams "cloudflare,quad9-unfiltered" "roundrobin" >/dev/null 2>&1; then ok "валидные апстримы принимаются"; else bad "валидные апстримы"; fi
if [ "$(config_get upstream_ids "")" = "cloudflare,quad9-unfiltered" ]; then ok "upstream_ids записаны"; else bad "upstream_ids: $(config_get upstream_ids "")"; fi
_recs=$(config_get upstreams "" | tr ';' '\n' | grep -c . || true)
if [ "${_recs:-0}" -eq 2 ]; then ok "канонические записи пересобраны панелью"; else bad "записей: ${_recs:-0} (ждали 2) — панель не пересобрала набор"; fi
if config_get upstreams "" | grep -q '|dot|'; then ok "записи в каноническом формате id|proto|host|port|sni|path"; else bad "формат записей не канонический"; fi
if webui_set_upstreams "cloudflare,evil" "roundrobin" >/dev/null 2>&1; then bad "неизвестный апстрим не должен приниматься"; else ok "неизвестный апстрим отвергается"; fi
if webui_set_upstreams "cloudflare" "wrr" >/dev/null 2>&1; then bad "политика wrr не должна приниматься"; else ok "чужая политика отвергается"; fi

# ═══════════════════════════════════════════════════════════════════════
# ЧАСТЬ 3 — синтаксис и компиляция всего нового
# ═══════════════════════════════════════════════════════════════════════
echo ""
echo "== 3. синтаксис =="
if bash -n "$REPO/lib/webui.sh" && bash -n "$REPO/godns-web/bridge.sh"; then ok "bash -n webui.sh, bridge.sh"; else bad "bash -n"; fi
if python3 -m py_compile "$REPO/godns-web/server.py"; then ok "py_compile server.py"; else bad "py_compile server.py"; fi
# node на цели не обязателен: без него синтаксис JS держит только браузер.
if command -v node >/dev/null 2>&1; then
    JS_BAD=""
    for jsf in "$REPO"/godns-web/static/*.js "$REPO"/godns-web/static/pages/*.js "$REPO"/godns-web/static/sections/*.js "$REPO"/godns-web/static/setup/*.js; do
        [ -f "$jsf" ] || continue
        if ! node --check "$jsf" 2>/dev/null; then
            JS_BAD="${JS_BAD}$(basename "$jsf") "
        fi
    done
    if [ -z "$JS_BAD" ]; then ok "node --check all static JS modules"; else bad "node --check failed: $JS_BAD"; fi
fi

# мост: лёгкий путь (drifted) работает без bash4 и без движка
export GODNS_PROGRAM_DIR="$REPO"
config_set applied_fingerprint "" || true
if bash "$REPO/godns-web/bridge.sh" drifted >/dev/null 2>&1; then
    bad "drifted: без штампа должен быть rc 1 (нечему дрейфовать)"
else
    ok "мост: drifted без штампа — rc 1"
fi

# ═══════════════════════════════════════════════════════════════════════
echo
echo "── смена портов закрывает ушедший порт в ufw"
# ГРАБЛИ: панель открывала новый порт и НЕ закрывала прежний — он
# оставался разрешённым в межсетевом экране навсегда. В SSH-пути такое
# закрытие есть (doh_port_prev/dot_port_prev), в панели не было. Порт без
# слушателя сам по себе безобиден, но завтра его займёт что-то другое и
# окажется открытым наружу без чьего-либо решения.
: > "$SYS_CALLS"
mkdir -p "$WORK/ufwetc"
printf 'ENABLED=yes\n' > "$WORK/ufwetc/ufw.conf"
config_set doh_port 4443 >/dev/null; config_set dot_port 853 >/dev/null
engine_is_installed() { return 0; }
engine_apply() { return 0; }
certs_grant_read_access() { return 0; }
certs_setup_renewal_reaction() { return 0; }
godns_mark_applied() { return 0; }
# Помощники читают /etc/ufw/ufw.conf; подменяем сам факт «ufw включён»
# через заглушку grep-условия — проще подменить сами функции проверки.
godns_fw_open()  { printf 'fw_open %s\n'  "$1" >> "$SYS_CALLS"; return 0; }
godns_fw_close() { printf 'fw_close %s\n' "$1" >> "$SYS_CALLS"; return 0; }
# ГРАБЛИ: занятость порта проверялась НАСТОЯЩИМ ss по живой машине. На
# сервере с goTelegram 8443 держит его nginx, webui_set_ports возвращала
# 1, и под set -euo pipefail файл умирал ПРЯМО ЗДЕСЬ — без единой строки
# FAIL и без итогового подвала. Пять проверок ниже просто не исполнялись,
# а на машине, где 8443 случайно свободен, набор был зелёным. Тест обязан
# проверять СВОЮ логику, а не то, что сейчас слушает эта машина.
port_in_use() { return 1; }
port_owner()  { printf ''; return 0; }
webui_set_ports "8443" "8853" >/dev/null 2>&1 || true
if grep -q '^fw_close 4443$' "$SYS_CALLS" && grep -q '^fw_close 853$' "$SYS_CALLS"; then
    ok "прежние порты 4443 и 853 закрыты после применения"
else
    bad "прежние порты не закрыты: $(tr '\n' ' ' < "$SYS_CALLS")"
fi
if grep -q '^fw_open 8443$' "$SYS_CALLS"; then
    ok "новый порт открыт"
else
    bad "новый порт не открыт"
fi
# Порядок важен: закрыть раньше открытия — оставить оператора без доступа.
if [ "$(grep -n '^fw_open 8443$' "$SYS_CALLS" | cut -d: -f1)" -lt \
     "$(grep -n '^fw_close 4443$' "$SYS_CALLS" | cut -d: -f1)" ]; then
    ok "новый порт открыт РАНЬШЕ закрытия прежнего"
else
    bad "прежний порт закрыт до открытия нового"
fi

echo
echo "── свой апстрим: webui_custom_probe / _add / _remove / _list_tsv"
# lib/providers.sh требует bash 4 — сюда его не тянем (см. выше): каталог и
# запись заглушены, проверяется КОНТРАКТ функций lib/webui.sh — порядок
# шагов, коды возврата, что и когда зовётся. Заглушки ПИШУТ вызовы в
# $SYS_CALLS: «не звался» доказывается отсутствием строки, а не молчанием.
PROBE_RC=0
bench_probe_line() { printf 'bench_probe_line %s\n' "$1" >> "$SYS_CALLS"; printf '  12 мс (хол. 41)'; return "$PROBE_RC"; }
godns_resolve_host() {
    printf 'resolve %s\n' "$1" >> "$SYS_CALLS"
    case "$1" in one.one.one.one) printf '1.1.1.1\n2606:4700:4700::1111\n' ;; *) return 1 ;; esac
}
_prov_valid_path() { [[ "${1:-}" =~ ^/[A-Za-z0-9._~%/-]{0,127}$ ]]; }
PROV_CUSTOM_LAST_ID=""
prov_custom_add() {
    printf 'prov_custom_add %s|%s|%s|%s|%s|%s\n' "$1" "$2" "$3" "$4" "$5" "$6" >> "$SYS_CALLS"
    PROV_CUSTOM_LAST_ID="custom-stub"; printf 'custom-stub'; return 0
}
prov_custom_remove() { printf 'prov_custom_remove %s\n' "$1" >> "$SYS_CALLS"; [ "$1" = "custom-stub" ]; }
prov_custom_list() { printf 'custom-stub\n'; }
prov_exists() { case "$1" in cloudflare|quad9-unfiltered|custom-stub) return 0;; *) return 1;; esac; }
prov_name() { case "$1" in custom-stub) printf 'Мой DoT' ;; *) printf '%s' "$1" ;; esac; }
prov_field() {
    case "$1:$2" in
        custom-stub:custom)                       printf 'yes' ;;
        custom-stub:proto)                        printf 'dot' ;;
        custom-stub:dot_host|cloudflare:dot_host) printf 'one.one.one.one' ;;
        custom-stub:dot_port|cloudflare:dot_port) printf '853' ;;
        custom-stub:ipv4|cloudflare:ipv4)         printf '1.1.1.1' ;;
        cloudflare:filter)                        printf 'none' ;;
        *) printf '' ;;
    esac
    return 0
}
prov_bootstrap_first() { case "${2:-v4}" in v6) prov_field "$1" ipv6 ;; *) prov_field "$1" ipv4 ;; esac; }
prov_filter_text() { printf 'нет'; }
prov_region_text() { case "$1" in custom-stub) printf 'свой' ;; *) printf 'глобальный anycast' ;; esac; }
prov_menu_ids() { printf 'cloudflare\ncustom-stub\n'; }
engine_upstreams_store() { printf 'ups_store %s\n' "$1" >> "$SYS_CALLS"; printf ''; return 0; }
webui_apply() { printf 'webui_apply\n' >> "$SYS_CALLS"; return 0; }
TAB=$(printf '\t')
has_kv() { printf '%s\n' "$1" | grep -q "^${2}${TAB}${3}\$"; }
called() { grep -q "^$1" "$SYS_CALLS"; }

# отказы на границе — до единого пакета
: > "$SYS_CALLS"
if webui_custom_probe quic one.one.one.one "" "" no >/dev/null 2>&1; then bad "проба: протокол quic принят"; else ok "проба: неизвестный протокол — rc 1"; fi
if webui_custom_probe dot one.one.one.one 70000 "" no >/dev/null 2>&1; then bad "проба: порт 70000 принят"; else ok "проба: порт 70000 — rc 1"; fi
if webui_custom_probe dot 1.1.1.1 853 "" no >/dev/null 2>&1; then bad "проба: IP в SNI принят"; else ok "проба: IP вместо имени в SNI (dot) — rc 1"; fi
if webui_custom_probe dot nope.invalid 853 "" no >/dev/null 2>&1; then bad "проба: неразрешённое имя принято"; else ok "проба: имя не разрешилось — rc 1"; fi
if webui_custom_probe doh one.one.one.one "" "/{id}" no >/dev/null 2>&1; then bad "проба: путь с {id} принят"; else ok "проба: путь DoH с фигурными скобками — rc 1"; fi
if webui_custom_probe dot "a b" 853 "" no >/dev/null 2>&1; then bad "проба: хост с пробелом принят"; else ok "проба: хост с пробелом — rc 1"; fi
if called bench_probe_line; then bad "проба: отказ на границе, а bench_probe_line звался"; else ok "проба: ни один отказ не дошёл до bench_probe_line"; fi

# открытый DNS к публичному адресу: цена названа ДО пробы
: > "$SYS_CALLS"
out=$(webui_custom_probe plain 8.8.8.8 53 "" no 2>/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 4 ] && has_kv "$out" needs_ack yes && has_kv "$out" private no; then ok "проба: plain к публичному без ack — rc 4, needs_ack=yes"; else bad "проба plain/public без ack: rc=$rc out=$(printf '%s' "$out" | tr '\n\t' ';=')"; fi
if called bench_probe_line; then bad "проба: plain к публичному без ack — пакет УШЁЛ"; else ok "проба: без ack ни один пакет не ушёл"; fi
: > "$SYS_CALLS"
out=$(webui_custom_probe plain 8.8.8.8 53 "" yes 2>/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 0 ] && has_kv "$out" ok yes && has_kv "$out" private no && called 'bench_probe_line probe|plain|8.8.8.8|53||8.8.8.8$'; then ok "проба: plain к публичному с ack — идёт строкой SSH-экрана"; else bad "проба plain/public с ack: rc=$rc calls=$(tr '\n' ' ' < "$SYS_CALLS")"; fi
: > "$SYS_CALLS"
out=$(webui_custom_probe plain 10.0.0.53 "" "" no 2>/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 0 ] && has_kv "$out" private yes && has_kv "$out" port 53 && called bench_probe_line; then ok "проба: plain к приватному — без ack, порт 53 по умолчанию"; else bad "проба plain/private: rc=$rc out=$(printf '%s' "$out" | tr '\n\t' ';=')"; fi

# не ответил — rc 3: результат, а не отказ
PROBE_RC=1
out=$(webui_custom_probe dot one.one.one.one "" "" no 2>/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 3 ] && has_kv "$out" ok no; then ok "проба: не ответил — rc 3 и ok=no"; else bad "проба rc3: rc=$rc"; fi
PROBE_RC=0
: > "$SYS_CALLS"
out=$(webui_custom_probe doh one.one.one.one "" "" no 2>/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 0 ] && has_kv "$out" ok yes && has_kv "$out" ip 1.1.1.1 && has_kv "$out" sni one.one.one.one && has_kv "$out" port 443 && has_kv "$out" latency "12 мс (хол. 41)"; then ok "проба: doh — rc 0, ip/sni/port/latency в TSV, порт 443 по умолчанию"; else bad "проба doh: rc=$rc out=$(printf '%s' "$out" | tr '\n\t' ';=')"; fi
if called 'bench_probe_line probe|doh|one.one.one.one||https://one.one.one.one/dns-query|1.1.1.1$'; then ok "проба: doh без пути — /dns-query, URL без :443"; else bad "строка пробы doh: $(grep bench_probe_line "$SYS_CALLS")"; fi
: > "$SYS_CALLS"
out=$(webui_custom_probe doh one.one.one.one 8443 "secret" no 2>/dev/null) && rc=0 || rc=$?
if called 'bench_probe_line probe|doh|one.one.one.one||https://one.one.one.one:8443/secret|1.1.1.1$'; then ok "проба: doh с портом и путём без «/» — порт в URL, «/» добавлен"; else bad "строка пробы doh:8443: $(grep bench_probe_line "$SYS_CALLS")"; fi
if printf '%s' "$out" | grep -q secret; then bad "проба: путь DoH напечатан в TSV"; else ok "проба: путь DoH в машинный вывод не попадает"; fi

# запись: порядок и коды
: > "$SYS_CALLS"
out=$(webui_custom_add dot one.one.one.one 853 "" "Имя" no no 2>/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 0 ] && has_kv "$out" id custom-stub; then ok "add: rc 0, stdout id<TAB>custom-stub"; else bad "add: rc=$rc out=$out"; fi
if called 'prov_custom_add dot|1.1.1.1|853|one.one.one.one||Имя$'; then ok "add: prov_custom_add получил proto ip port sni path name"; else bad "add: $(grep prov_custom_add "$SYS_CALLS")"; fi
if called ups_store || called webui_apply; then bad "add без включения: набор тронут"; else ok "add без включения: engine_upstreams_store и webui_apply не звались"; fi
config_set upstream_ids "cloudflare" >/dev/null
: > "$SYS_CALLS"
out=$(webui_custom_add dot one.one.one.one 853 "" "Имя" yes no 2>/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 0 ] && called 'ups_store cloudflare,custom-stub$' && called webui_apply; then ok "add с включением: набор = прежний + новый, webui_apply вызван"; else bad "add enable=yes: rc=$rc calls=$(tr '\n' ' ' < "$SYS_CALLS")"; fi
: > "$SYS_CALLS"
if webui_custom_add plain 8.8.8.8 53 "" "" yes no >/dev/null 2>&1; then bad "add: plain к публичному без ack принят"; else ok "add: plain к публичному без ack — rc 1"; fi
if called prov_custom_add; then bad "add: без ack запись всё же сделана"; else ok "add: без ack записи нет"; fi
: > "$SYS_CALLS"
if webui_custom_add plain 8.8.8.8 53 "" "" no yes >/dev/null 2>&1 && called 'prov_custom_add plain|8.8.8.8|53|||$'; then ok "add: plain к публичному с ack — записан без sni и пути"; else bad "add plain с ack: $(grep prov_custom_add "$SYS_CALLS")"; fi
: > "$SYS_CALLS"
if webui_custom_add plain 10.0.0.53 "" "" "" no no >/dev/null 2>&1 && called 'prov_custom_add plain|10.0.0.53|53|||$'; then ok "add: plain к приватному — без ack, порт 53"; else bad "add plain private: $(grep prov_custom_add "$SYS_CALLS")"; fi
: > "$SYS_CALLS"
webui_custom_add doh one.one.one.one "" "/secret" "" no no >/dev/null 2>&1 || true
if called 'prov_custom_add doh|1.1.1.1|443|one.one.one.one|/secret|$'; then ok "add: doh — путь доехал до prov_custom_add параметром"; else bad "add doh: $(grep prov_custom_add "$SYS_CALLS")"; fi

# удаление: единственный не снимать, не из набора — не применять
: > "$SYS_CALLS"
if webui_custom_remove custom-nope >/dev/null 2>&1; then bad "remove: неизвестный id принят"; else ok "remove: неизвестный id — rc 1"; fi
if webui_custom_remove cloudflare >/dev/null 2>&1; then bad "remove: запись каталога принята"; else ok "remove: запись каталога (не своя) — rc 1"; fi
if called prov_custom_remove; then bad "remove: отказ, а prov_custom_remove звался"; else ok "remove: на отказе записи нет"; fi
config_set upstream_ids "custom-stub" >/dev/null
: > "$SYS_CALLS"
err=$(webui_custom_remove custom-stub 2>&1 >/dev/null) && rc=0 || rc=$?
if [ "$rc" -eq 1 ] && printf '%s' "$err" | grep -q ups_custom_last_one; then ok "remove: единственный в наборе — rc 1 с ups_custom_last_one"; else bad "remove last: rc=$rc err=$err"; fi
if called prov_custom_remove; then bad "remove: единственный в наборе, а запись снята"; else ok "remove: правило «единственный» — ДО любой записи"; fi
config_set upstream_ids "cloudflare,custom-stub" >/dev/null
: > "$SYS_CALLS"
if webui_custom_remove custom-stub >/dev/null 2>&1 && called 'prov_custom_remove custom-stub' && called 'ups_store cloudflare$' && called webui_apply; then ok "remove: в наборе — снят, набор пересобран без него, webui_apply вызван"; else bad "remove in-set: $(tr '\n' ' ' < "$SYS_CALLS")"; fi
config_set upstream_ids "cloudflare" >/dev/null
: > "$SYS_CALLS"
if webui_custom_remove custom-stub >/dev/null 2>&1 && called 'prov_custom_remove custom-stub' && ! called ups_store && ! called webui_apply; then ok "remove: не в наборе — снят, службу не трогаем"; else bad "remove not-in-set: $(tr '\n' ' ' < "$SYS_CALLS")"; fi

# список своих и каталог для панели
config_set upstream_ids "cloudflare,custom-stub" >/dev/null
out=$(webui_custom_list_tsv)
first=$(printf '%s\n' "$out" | sed -n 1p)
if [ "$first" = "set_count${TAB}2" ]; then ok "list_tsv: первой строкой set_count<TAB>2"; else bad "list_tsv первая строка: $first"; fi
if printf '%s\n' "$out" | grep -q "^custom-stub${TAB}Мой DoT${TAB}dot${TAB}1.1.1.1:853${TAB}one.one.one.one${TAB}yes\$"; then ok "list_tsv: id, name, proto, addr, sni, in_set=yes"; else bad "list_tsv: $(printf '%s' "$out" | tr '\n\t' ';=')"; fi
config_set upstream_ids "cloudflare" >/dev/null
if webui_custom_list_tsv | grep -q "${TAB}no\$"; then ok "list_tsv: не в наборе — in_set=no"; else bad "list_tsv in_set=no"; fi
out=$(webui_catalog_tsv)
badnf=$(printf '%s\n' "$out" | awk -F'\t' 'NF != 9 { n++ } END { print n + 0 }')
nrows=$(printf '%s\n' "$out" | grep -c . || true)
if [ "$badnf" -eq 0 ] && [ "$nrows" -eq 2 ]; then ok "catalog_tsv: 9 полей в каждой из $nrows строк"; else bad "catalog_tsv: строк $nrows, не по 9 полей: $badnf"; fi
if printf '%s\n' "$out" | grep -q "^custom-stub${TAB}.*${TAB}свой${TAB}yes${TAB}dot${TAB}1.1.1.1:853${TAB}one.one.one.one\$"; then ok "catalog_tsv: своя запись — custom=yes, proto, addr, sni, регион переводом"; else bad "catalog_tsv custom row: $(printf '%s\n' "$out" | grep custom-stub | tr '\t' '=')"; fi
if printf '%s\n' "$out" | grep -q "^cloudflare${TAB}.*${TAB}no${TAB}dot${TAB}1.1.1.1:853${TAB}one.one.one.one\$"; then ok "catalog_tsv: запись каталога — custom=no, proto=dot"; else bad "catalog_tsv catalog row: $(printf '%s\n' "$out" | grep cloudflare | tr '\t' '=')"; fi

echo
echo "── путь DoH не ездит в argv: мост панели и фасад бота"
# /proc/<pid>/cmdline читает любой локальный пользователь, а путь DoH чужого
# резолвера может быть чужим секретом. Четвёртый параметр lib-функции обязан
# приходить ТОЛЬКО из окружения GODNS_CUSTOM_PATH. Счётчик осмотренных файлов
# обязателен: обе границы должны найтись, иначе проверка молчала бы о
# ненаписанной. Пока фасад бота этих вызовов не содержит — это честный FAIL.
CU_SEEN=0; CU_BAD=""
for f in "$REPO/godns-web/bridge.sh" "$REPO/godns-bot/actions.sh"; do
    [ -f "$f" ] || continue
    hits=$(grep -nE 'webui_custom_(probe|add)[[:space:]]' "$f" | grep -vE '^[0-9]+:[[:space:]]*#' || true)
    [ -n "$hits" ] || continue
    CU_SEEN=$((CU_SEEN + 1))
    while IFS= read -r hit; do
        [ -n "$hit" ] || continue
        fourth=$(printf '%s\n' "$hit" | sed -E 's/.*webui_custom_(probe|add)[[:space:]]+//' | awk '{print $4}')
        if [ "$fourth" != '"${GODNS_CUSTOM_PATH:-}"' ]; then
            CU_BAD="${CU_BAD}${f##*/}:${hit%%:*} → ${fourth}; "
        fi
    done <<EOF
$hits
EOF
done
if [ "$CU_SEEN" -lt 2 ]; then
    bad "путь DoH: осмотрено файлов ${CU_SEEN} из 2 — bridge.sh и actions.sh обязаны звать webui_custom_probe/add"
elif [ -n "$CU_BAD" ]; then
    bad "путь DoH: четвёртый параметр lib-функции не GODNS_CUSTOM_PATH: ${CU_BAD}"
else
    ok "путь DoH приходит в lib только из GODNS_CUSTOM_PATH (bridge.sh, actions.sh)"
fi

echo
echo "── строки панели: ключи, слова подтверждений, ширина колонок"
# Пропущенный ключ показывается ПОЛЬЗОВАТЕЛЮ: t() возвращает сам ключ, и
# человек видит `ui_bk_col_size` вместо «размер» — ровно та беда, из-за
# которой в SSH-меню однажды печаталось `certs_unusable_pick`.
if python3 "$REPO/tools/check-webui-strings.py" >/dev/null 2>&1; then
    ok "строки панели сходятся (ключи, ru/en, слова подтверждений)"
else
    bad "строки панели: $(python3 "$REPO/tools/check-webui-strings.py" 2>&1 | tail -3 | tr '\n' ' ')"
fi

echo
echo "── server.py — строгий разбор булева в теле запроса"
# ═══════════════════════════════════════════════════════════════════════
# ГРАБЛИ: было `bool(body.get("enabled"))`, а в Python НЕПУСТАЯ СТРОКА
# истинна — то есть {"enabled": "no"} означало ДА. Клиент, пишущий скрипт
# против API, выключал бы DoT и молча его ВКЛЮЧАЛ, получая бодрое 200.
# Своя страница шлёт настоящий булев и не страдала; API обязан быть
# однозначным для всех. Непонятное значение — отказ, а не догадка.
FLAG_OUT=$(python3 - "$REPO/godns-web/server.py" <<'PYEOF'
import ast, sys
from typing import Any

src = open(sys.argv[1]).read()
ns = {"Any": Any}
found = False
# `from __future__ import annotations` — чтобы аннотация `bool | None` не
# вычислялась при определении: server.py рассчитан на python 3.10+, а
# тесты обязаны идти и на машине разработчика с более старым.
future = ast.ImportFrom(module="__future__",
                        names=[ast.alias(name="annotations", asname=None)], level=0)
for n in ast.parse(src).body:
    if isinstance(n, ast.FunctionDef) and n.name == "parse_flag":
        mod = ast.Module([future, n], [])
        ast.fix_missing_locations(mod)
        exec(compile(mod, "<s>", "exec"), ns)
        found = True
if not found:
    print("MISSING"); raise SystemExit
f = ns["parse_flag"]
cases = [(True, True), (False, False), ("yes", True), ("no", False),
         ("true", True), ("false", False), ("on", True), ("off", False),
         ("1", True), ("0", False), (1, True), (0, False),
         ("YES", True), (" No ", False),
         ("может быть", None), ("", None), (None, None), ([], None), ({}, None)]
bad = ["%r→%r(ждали %r)" % (v, f(v), w) for v, w in cases if f(v) != w]
print("OK" if not bad else "BAD " + " ".join(bad))
PYEOF
) || FLAG_OUT="BAD запуск не удался"
case "$FLAG_OUT" in
    OK)      ok "булев разбирается строго (19 случаев, «no» — это НЕТ)" ;;
    MISSING) bad "parse_flag не найдена в server.py" ;;
    *)       bad "разбор булева: ${FLAG_OUT#BAD }" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
# PART 4 — v1.1.0 Password Auth (scrypt), Trust Tunnel, PublicTLSServer,
#          Appearance, Panel Access, Users, Filters, Network & Logs APIs
# ═══════════════════════════════════════════════════════════════════════
echo ""
echo "== 4. v1.1.0: scrypt auth, trust_tunnel, appearance, panel/users/filters/network/logs =="

V11_WORK="$WORK/v11"
mkdir -p "$V11_WORK/bin" "$V11_WORK/etc/webui" "$V11_WORK/etc/dnsdist" "$V11_WORK/static/lang" "$V11_WORK/opt" "$V11_WORK/var" "$V11_WORK/le/live/dns.example.org"
cp "$REPO/godns-web/static/lang/"*.json "$V11_WORK/static/lang/" 2>/dev/null || true

# Hermetic system command stubs in PATH so bridge.sh subprocesses never touch
# real systemd, ufw, or an installed host dnsdist binary on production machines.
for _cmd in systemctl ufw userdel useradd groupdel; do
    cat > "$V11_WORK/bin/${_cmd}" <<EOF
#!/bin/sh
printf '${_cmd} %s\n' "\$*" >> "$V11_WORK/bridge_syscalls.log"
exit 0
EOF
    chmod +x "$V11_WORK/bin/${_cmd}"
done

# Generate a CA-signed domain certificate fixture (non-self-signed, issuer != subject)
# so PublicTLSServer HSTS gating & SNI dual-cert can be tested authentically.
mkdir -p "$V11_WORK/ca"
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$V11_WORK/ca/ca.key" \
    -out "$V11_WORK/ca/ca.crt" \
    -days 365 -subj "/CN=goDNS Test Root CA" >/dev/null 2>&1
openssl req -new -newkey rsa:2048 -nodes \
    -keyout "$V11_WORK/le/live/dns.example.org/privkey.pem" \
    -out "$V11_WORK/ca/dom.csr" \
    -subj "/CN=dns.example.org" >/dev/null 2>&1
printf 'subjectAltName=DNS:dns.example.org,DNS:*.dns.example.org\n' > "$V11_WORK/ca/dom.ext"
openssl x509 -req -in "$V11_WORK/ca/dom.csr" \
    -CA "$V11_WORK/ca/ca.crt" -CAkey "$V11_WORK/ca/ca.key" -CAcreateserial \
    -out "$V11_WORK/le/live/dns.example.org/fullchain.pem" \
    -days 30 -extfile "$V11_WORK/ca/dom.ext" >/dev/null 2>&1

cat > "$V11_WORK/ssh_config_fixture" <<'EOF'
# Custom SSH port fixture
Port 2222
EOF

cat > "$V11_WORK/opt/config.json" <<EOF
{
  "domain": "dns.example.org",
  "cert_path": "$V11_WORK/le/live/dns.example.org/fullchain.pem",
  "key_path": "$V11_WORK/le/live/dns.example.org/privkey.pem",
  "webui_path": "SecPathV110AbCdE",
  "webui_port": "9445",
  "webui_local_port": "8642",
  "webui_public_enabled": "yes",
  "webui_trust_tunnel": "no",
  "doh_port": "443",
  "doh_path": "RootDoHSecret12",
  "dot_enabled": "yes",
  "dot_port": "853",
  "engine": "dnsdist",
  "policy": "roundrobin",
  "upstream_ids": "cloudflare",
  "console_key": "SUPER-SECRET-CONSOLE-KEY-XYZ"
}
EOF

cat > "$V11_WORK/etc/bot.env" <<'EOF'
BOT_TOKEN=123456:TEST-FIXTURE-TOKEN-V110
ALLOWED_IDS=424242
EOF
chmod 600 "$V11_WORK/etc/bot.env"
printf '<!doctype html><html lang="ru"><head><script type="module" src="/app.js"></script></head><body>V110-INDEX</body></html>\n' > "$V11_WORK/static/index.html"

if PATH="$V11_WORK/bin:$PATH" \
   DNSDIST_BIN="$V11_WORK/no-dnsdist" \
   DNSDIST_ETC="$V11_WORK/etc/dnsdist" \
   GODNS_ETC="$V11_WORK/etc" \
   GODNS_DIR="$V11_WORK/opt" \
   GODNS_CONFIG="$V11_WORK/opt/config.json" \
   GODNS_WEB_DIR="$REPO/godns-web" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_STATIC="$V11_WORK/static" \
   GODNS_WEB_TOKEN_FILE="$V11_WORK/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$V11_WORK/etc/webui/password.json" \
   GODNS_WEB_SESSIONS_FILE="$V11_WORK/etc/webui/sessions.json" \
   GODNS_WEB_APPEARANCE_FILE="$V11_WORK/etc/webui/appearance.json" \
   GODNS_WEB_BOT_ENV="$V11_WORK/etc/bot.env" \
   GODNS_STATS_DIR="$V11_WORK/var" \
   GODNS_STATS_FILE="$V11_WORK/var/stats.tsv" \
   GODNS_USER_STATS_FILE="$V11_WORK/var/user_stats.tsv" \
   GODNS_USERS_FILE="$V11_WORK/etc/users.json" \
   GODNS_FILTERS_ETC="$V11_WORK/etc/filters" \
   GODNS_FILTERS_VAR="$V11_WORK/var/filters" \
   GODNS_SSHD_CONFIG="$V11_WORK/ssh_config_fixture" \
   LE_ROOT="$V11_WORK/le" \
   GODNS_PROGRAM_DIR="$REPO" \
   GODNS_IPMAP_ADDR_OUT=$'2: eth0    inet 203.0.113.20/24 brd 203.0.113.255 scope global eth0\n2: eth0    inet6 2001:db8::20/64 scope global' \
   GODNS_IPMAP_ROUTE_OUT="1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.20 uid 0" \
   GODNS_IPMAP_SS_OUT="" \
   GODNS_IPMAP_UNITS_OUT="" \
   python3 - "$REPO" "$V11_WORK" <<'PYV11'
import http.cookies
import importlib.util
import json
import os
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

repo = sys.argv[1]
work = Path(sys.argv[2])
server_py = repo + "/godns-web/server.py"

spec = importlib.util.spec_from_file_location("godns_web_v11", server_py)
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

failures = []


def check(name, cond, detail=""):
    if cond:
        print("     ok: " + name)
    else:
        failures.append(name)
        print("     FAIL: " + name + ("  [" + str(detail) + "]" if detail else ""))


# ── 1. CLI --set-password / --password-status guards ────────────────────
pwd_file = Path(os.environ["GODNS_WEB_PASSWORD_FILE"])

p_bad1 = subprocess.run(
    [sys.executable, server_py, "--set-password=PlaintextInArgv123"],
    input="ValidStdinPassword123\n",
    text=True,
    capture_output=True,
)
check("NEGATIVE: --set-password=<secret> in argv rejected with exit 2",
      p_bad1.returncode == 2 and not pwd_file.exists(), (p_bad1.returncode, p_bad1.stderr))

p_bad2 = subprocess.run(
    [sys.executable, server_py, "--set-password", "PlaintextInArgv123"],
    input="ValidStdinPassword123\n",
    text=True,
    capture_output=True,
)
check("NEGATIVE: positional password in argv rejected with exit 2",
      p_bad2.returncode == 2 and not pwd_file.exists(), (p_bad2.returncode, p_bad2.stderr))

p_short = subprocess.run(
    [sys.executable, server_py, "--set-password", "--login=admin"],
    input="short123\n",
    text=True,
    capture_output=True,
)
check("NEGATIVE: password < 12 chars rejected with exit 2",
      p_short.returncode == 2 and not pwd_file.exists(), p_short.returncode)

p_badlogin = subprocess.run(
    [sys.executable, server_py, "--set-password", "--login=bad login!"],
    input="StrongPassword123456\n",
    text=True,
    capture_output=True,
)
check("NEGATIVE: invalid login rejected with exit 2",
      p_badlogin.returncode == 2 and not pwd_file.exists(), p_badlogin.returncode)

INIT_PWD = "InitAdminPass2026XyZ"
p_ok = subprocess.run(
    [sys.executable, server_py, "--set-password", "--login=admin"],
    input=INIT_PWD + "\n",
    text=True,
    capture_output=True,
)
check("--set-password reads stdin and succeeds", p_ok.returncode == 0 and pwd_file.is_file(), p_ok.stderr)
pwd_mode = os.stat(pwd_file).st_mode & 0o777
check("password.json mode is 0600", pwd_mode == 0o600, oct(pwd_mode))
pwd_raw_txt = pwd_file.read_text(encoding="utf-8")
pwd_doc = json.loads(pwd_raw_txt)
check("password.json stores scrypt hash and never plaintext",
      INIT_PWD not in pwd_raw_txt
      and pwd_doc.get("login") == "admin"
      and pwd_doc.get("algo") in ("scrypt", "pbkdf2")
      and len(pwd_doc.get("salt", "")) >= 32
      and len(pwd_doc.get("hash", "")) == 64,
      pwd_doc.get("algo"))

p_st = subprocess.run([sys.executable, server_py, "--password-status"], text=True, capture_output=True)
st_doc = json.loads(p_st.stdout)
check("--password-status prints set/login/updated and leaks zero hash or salt",
      p_st.returncode == 0
      and st_doc.get("set") is True
      and st_doc.get("login") == "admin"
      and "hash" not in p_st.stdout
      and "salt" not in p_st.stdout
      and pwd_doc["hash"] not in p_st.stdout,
      p_st.stdout)

# ── 2. Spin up BOTH LocalHTTPServer and PublicTLSServer ─────────────────
local_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
local_port = local_srv.server_address[1]
threading.Thread(target=local_srv.serve_forever, daemon=True).start()
local_base = f"http://127.0.0.1:{local_port}"

pub_srv = srv.PublicTLSServer(("127.0.0.1", 0), srv.WebHandler)
pub_port = pub_srv.server_address[1]
threading.Thread(target=pub_srv.serve_forever, daemon=True).start()
pub_base = f"https://127.0.0.1:{pub_port}"
tls_ctx = ssl._create_unverified_context()


def http_req(base_url, path, method="GET", body=None, headers=None, tls=False):
    r = urllib.request.Request(
        base_url + path,
        method=method,
        data=(json.dumps(body).encode("utf-8") if body is not None else None),
    )
    if body is not None:
        r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=15, context=(tls_ctx if tls else None)) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers)


def extract_cookie(hdrs):
    raw = hdrs.get("Set-Cookie") or hdrs.get("set-cookie") or ""
    c = http.cookies.SimpleCookie()
    c.load(raw)
    return c["gd_session"].value if "gd_session" in c else ""


# ── 3. Adaptive LOGIN_PAGE_HTML & GET /api/auth/methods ─────────────────
st, body, _ = http_req(local_base, "/api/auth/methods")
m_data = json.loads(body)["data"]
check("GET /api/auth/methods is open before login and reports both methods",
      st == 200 and m_data["password_enabled"] is True and m_data["bot_enabled"] is True
      and m_data["local_listener"] is True and m_data["trust_tunnel"] is False,
      m_data)

st, login_both, _ = http_req(local_base, "/")
check("LOGIN_PAGE_HTML (both configured): renders tabs Пароль / Код в Telegram + #tgWebAppData support",
      st == 200 and 'id="tab-pwd"' in login_both and 'id="tab-tfa"' in login_both
      and 'id="pane-pwd"' in login_both and 'id="pane-tfa"' in login_both
      and "tgWebAppData" in login_both,
      st)
check("LOGIN_PAGE_HTML & CSP: zero external telegram.org script dependency + preserves tgWebAppThemeParams",
      "telegram.org/js/telegram-web-app.js" not in login_both
      and "https://telegram.org" not in srv.CONTENT_SECURITY_POLICY
      and "godns-tg-theme-params" in login_both,
      srv.CONTENT_SECURITY_POLICY)

# Temporarily hide bot.env -> password-only login page (zero Telegram UI)
bot_env_path = Path(os.environ["GODNS_WEB_BOT_ENV"])
bot_env_saved = bot_env_path.read_text(encoding="utf-8")
bot_env_path.write_text("", encoding="utf-8")
st, login_pwd_only, _ = http_req(local_base, "/")
check("LOGIN_PAGE_HTML (bot unconfigured): shows ONLY Login + Password, zero Telegram code UI",
      st == 200 and 'id="pane-pwd"' in login_pwd_only
      and 'id="pane-tfa"' not in login_pwd_only
      and 'id="tab-tfa"' not in login_pwd_only
      and "прислать код" not in login_pwd_only.lower(),
      st)

# Temporarily move password.json and restore bot.env -> Telegram-only login page
bot_env_path.write_text(bot_env_saved, encoding="utf-8")
pwd_saved_bytes = pwd_file.read_bytes()
pwd_file.unlink()
st, login_tfa_only, _ = http_req(local_base, "/")
check("LOGIN_PAGE_HTML (only bot configured): shows ONLY Telegram code, no password form",
      st == 200 and 'id="pane-tfa"' in login_tfa_only
      and 'id="pane-pwd"' not in login_tfa_only
      and 'id="tab-pwd"' not in login_tfa_only
      and "прислать код" in login_tfa_only.lower(),
      st)
pwd_file.write_bytes(pwd_saved_bytes)
os.chmod(pwd_file, 0o600)

# ── 4. Password auth, rate-limiting (5/15m), logout & session invalidation ─
srv._PWD_ATTEMPTS.clear()
st, body, _ = http_req(local_base, "/api/auth/password", method="POST",
                       body={"login": "wronguser", "password": INIT_PWD})
check("NEGATIVE: wrong login rejected with 401", st == 401, (st, body))

st, body, _ = http_req(local_base, "/api/auth/password", method="POST",
                       body={"login": "admin", "password": "WrongPassword12345"})
check("NEGATIVE: wrong password rejected with 401", st == 401, (st, body))

# Clear rate-limit bucket for loopback and test unit-level 5/15m lockout including IPv6 /64
srv._PWD_ATTEMPTS.clear()
t_rl = time.time()
for idx in range(5):
    allowed, wait_s = srv.password_attempt_begin("198.51.100.77", now=t_rl + idx)
    check(f"rate-limit slot {idx + 1}/5 allowed", allowed and wait_s == 0)
allowed6, wait6 = srv.password_attempt_begin("198.51.100.77", now=t_rl + 6)
check("NEGATIVE: 6th attempt in 15m locked out", not allowed6 and wait6 > 800, (allowed6, wait6))
allowed_other, _ = srv.password_attempt_begin("198.51.100.78", now=t_rl + 6)
check("other IPv4 address is not locked out", allowed_other)

# IPv6 /64 bucket sharing
srv._PWD_ATTEMPTS.clear()
for idx in range(5):
    ok6, _ = srv.password_attempt_begin(f"2001:db8:abcd:1234::{idx + 1}", now=t_rl + idx)
    assert ok6
ok6_sixth, _ = srv.password_attempt_begin("2001:db8:abcd:1234::ffff", now=t_rl + 10)
check("NEGATIVE: IPv6 /64 shares rate-limit bucket across host suffixes", not ok6_sixth)

# Live HTTP 429 on 6th failed attempt — EVEN when 6th sends the CORRECT password!
srv._PWD_ATTEMPTS.clear()
for idx in range(5):
    st_f, _, _ = http_req(local_base, "/api/auth/password", method="POST",
                          body={"login": "admin", "password": f"WrongAttemptNum{idx}1234"})
    assert st_f == 401
st_429, body_429, _ = http_req(local_base, "/api/auth/password", method="POST",
                               body={"login": "admin", "password": INIT_PWD})
check("NEGATIVE: HTTP 6th attempt returns 429 even with CORRECT password",
      st_429 == 429 and not json.loads(body_429).get("ok"), (st_429, body_429))

# Clear lockout and perform valid password login + logout
srv._PWD_ATTEMPTS.clear()
st, body, hdrs = http_req(local_base, "/api/auth/password", method="POST",
                          body={"login": "admin", "password": INIT_PWD})
sess1 = extract_cookie(hdrs)
check("valid POST /api/auth/password returns 200 + gd_session cookie",
      st == 200 and json.loads(body).get("ok") is True and bool(sess1), (st, hdrs))

st, _, _ = http_req(local_base, "/api/ports", headers={"Cookie": f"gd_session={sess1}"})
check("password session cookie authenticates protected API", st == 200, st)

st, _, l_hdrs = http_req(local_base, "/api/auth/logout", method="POST",
                         headers={"Cookie": f"gd_session={sess1}"})
check("POST /api/auth/logout clears cookie with Max-Age=0",
      st == 200 and "Max-Age=0" in (l_hdrs.get("Set-Cookie") or ""), l_hdrs)
st, _, _ = http_req(local_base, "/api/ports", headers={"Cookie": f"gd_session={sess1}"})
check("NEGATIVE: logged-out session cookie immediately rejected (401)", st == 401, st)

# External CLI password reset MUST immediately invalidate active session WITHOUT waiting 5s!
st, _, hdrs_a = http_req(local_base, "/api/auth/password", method="POST",
                         body={"login": "admin", "password": INIT_PWD})
sess_before_cli = extract_cookie(hdrs_a)
st, _, _ = http_req(local_base, "/api/ports", headers={"Cookie": f"gd_session={sess_before_cli}"})
assert st == 200

CLI_PWD_2 = "ResetFromCliPass2026AbC"
subprocess.run(
    [sys.executable, server_py, "--set-password", "--login=admin"],
    input=CLI_PWD_2 + "\n",
    text=True,
    check=True,
    capture_output=True,
)
st_after_cli, _, _ = http_req(local_base, "/api/ports", headers={"Cookie": f"gd_session={sess_before_cli}"})
check("NEGATIVE: external CLI --set-password immediately invalidates active session cookie (0ms lag)",
      st_after_cli == 401, st_after_cli)

# POST /api/panel/password keeps caller's new cookie alive while killing sibling tab sessions!
st, _, hdrs_tab1 = http_req(pub_base, "/SecPathV110AbCdE/api/auth/password", method="POST",
                            body={"login": "admin", "password": CLI_PWD_2}, tls=True)
sess_tab1 = extract_cookie(hdrs_tab1)
st, _, hdrs_tab2 = http_req(pub_base, "/SecPathV110AbCdE/api/auth/password", method="POST",
                            body={"login": "admin", "password": CLI_PWD_2}, tls=True)
sess_tab2 = extract_cookie(hdrs_tab2)
check("PublicTLSServer password login sets Secure cookie",
      bool(sess_tab1) and "Secure" in (hdrs_tab1.get("Set-Cookie") or ""), hdrs_tab1)

API_PWD_3 = "ChangedInPanelPass2026!"
# On PublicTLSServer (non-local listener), current_password is REQUIRED!
st_nocp, body_nocp, _ = http_req(
    pub_base,
    "/SecPathV110AbCdE/api/panel/password",
    method="POST",
    headers={"Cookie": f"gd_session={sess_tab1}", "X-GoDNS-Admin": "1"},
    body={"current_password": "WrongCurrentPassword", "new_password": API_PWD_3, "login": "admin"},
    tls=True,
)
check("NEGATIVE: PublicTLSServer POST /api/panel/password rejects wrong current_password (403)",
      st_nocp == 403, (st_nocp, body_nocp))

st_chg, body_chg, hdrs_chg = http_req(
    pub_base,
    "/SecPathV110AbCdE/api/panel/password",
    method="POST",
    headers={"Cookie": f"gd_session={sess_tab1}", "X-GoDNS-Admin": "1"},
    body={"current_password": CLI_PWD_2, "new_password": API_PWD_3, "login": "sysadmin"},
    tls=True,
)
sess_tab1_new = extract_cookie(hdrs_chg)
check("POST /api/panel/password updates login+password and issues fresh Set-Cookie",
      st_chg == 200 and bool(sess_tab1_new) and json.loads(body_chg)["data"]["login"] == "sysadmin",
      (st_chg, body_chg))

st_old1, _, _ = http_req(pub_base, "/SecPathV110AbCdE/api/ports",
                         headers={"Cookie": f"gd_session={sess_tab1}"}, tls=True)
st_old2, _, _ = http_req(pub_base, "/SecPathV110AbCdE/api/ports",
                         headers={"Cookie": f"gd_session={sess_tab2}"}, tls=True)
st_new1, _, _ = http_req(pub_base, "/SecPathV110AbCdE/api/ports",
                         headers={"Cookie": f"gd_session={sess_tab1_new}"}, tls=True)
check("POST /api/panel/password invalidates old cookies (401) while keeping caller's new cookie alive (200)",
      st_old1 == 401 and st_old2 == 401 and st_new1 == 200,
      (st_old1, st_old2, st_new1))

H_PUB = {"Cookie": f"gd_session={sess_tab1_new}", "X-GoDNS-Admin": "1"}

# ── 5. webui_trust_tunnel & webui_public_enabled guards ─────────────────
st, _, _ = http_req(local_base, "/api/ports")
check("trust_tunnel=no: unauthenticated loopback request to LocalHTTPServer returns 401", st == 401, st)

st, body, _ = http_req(
    pub_base,
    "/SecPathV110AbCdE/api/panel/access",
    method="POST",
    headers=H_PUB,
    body={"public_enabled": True, "trust_tunnel": True},
    tls=True,
)
check("POST /api/panel/access enables trust_tunnel=yes",
      st == 200 and json.loads(body)["data"]["trust_tunnel"] is True, (st, body))

st_loc_ok, _, _ = http_req(local_base, "/api/ports")
check("trust_tunnel=yes: LocalHTTPServer allows loopback without token or cookie (200)",
      st_loc_ok == 200, st_loc_ok)

st_loc_xfwd, _, _ = http_req(local_base, "/api/ports", headers={"X-Forwarded-For": "198.51.100.9"})
check("NEGATIVE: trust_tunnel=yes rejects LocalHTTPServer request carrying X-Forwarded-For (401)",
      st_loc_xfwd == 401, st_loc_xfwd)

st_pub_unauth, _, _ = http_req(pub_base, "/SecPathV110AbCdE/api/ports", tls=True)
check("NEGATIVE: trust_tunnel=yes NEVER trusts PublicTLSServer even from 127.0.0.1 (401)",
      st_pub_unauth == 401, st_pub_unauth)

st_pub_noprefix, _, _ = http_req(pub_base, "/api/ports", headers=H_PUB, tls=True)
check("NEGATIVE: PublicTLSServer without secret prefix returns 404", st_pub_noprefix == 404, st_pub_noprefix)

# Disable public panel via LocalHTTPServer and verify PublicTLSServer immediately returns 404
H_LOC = {"X-GoDNS-Admin": "1"}
st, _, _ = http_req(local_base, "/api/panel/access", method="POST", headers=H_LOC,
                    body={"public_enabled": False, "trust_tunnel": True})
assert st == 200
st_pub_off, _, _ = http_req(pub_base, "/SecPathV110AbCdE/api/ports", headers=H_PUB, tls=True)
check("NEGATIVE: public_enabled=no makes PublicTLSServer return silent 404 even with valid session",
      st_pub_off == 404, st_pub_off)

# Re-enable public_enabled=yes for remaining tests
st, _, _ = http_req(local_base, "/api/panel/access", method="POST", headers=H_LOC,
                    body={"public_enabled": True, "trust_tunnel": True})
assert st == 200

# ── 6. /api/appearance & inject_lang (<script type="module" & <script defer) ─
st, body, _ = http_req(local_base, "/api/appearance")
ap0 = json.loads(body)["data"]
check("GET /api/appearance returns contract defaults",
      st == 200 and ap0["accent"] == "dns" and ap0["hue"] == 205 and ap0["radius"] == 10, ap0)

for bad_ap in [
    {"theme": "cyberpunk"},
    {"accent": "rainbow"},
    {"hue": 360},
    {"hue": -1},
    {"hue": True},
    {"radius": 99},
    {"vibrant": "yes"},
    {"unknown_key": "1"},
]:
    st_b, _, _ = http_req(local_base, "/api/appearance", method="POST", headers=H_LOC, body=bad_ap)
    check(f"NEGATIVE: POST /api/appearance rejects {bad_ap} with 400", st_b == 400, st_b)

st, body, _ = http_req(
    local_base,
    "/api/appearance",
    method="POST",
    headers=H_LOC,
    body={"theme": "dark", "accent": "mint", "hue": 160, "radius": 12, "vibrant": True},
)
ap1 = json.loads(body)["data"]
ap_file = Path(os.environ["GODNS_WEB_APPEARANCE_FILE"])
check("POST /api/appearance persists 0600 appearance.json",
      st == 200 and ap1["theme"] == "dark" and ap1["accent"] == "mint"
      and (os.stat(ap_file).st_mode & 0o777) == 0o600,
      ap1)

inj_mod = srv.inject_lang(b'<html><head><script type="module" src="./app.js"></script></head></html>').decode()
inj_def = srv.inject_lang(b'<html><head><script defer src="./app.js"></script></head></html>').decode()
check("inject_lang injects LANG, I18N, APPEARANCE before <script type=\"module\"",
      "window.__GODNS_LANG__=" in inj_mod
      and "window.__GODNS_I18N__=" in inj_mod
      and '"accent": "mint"' in inj_mod
      and inj_mod.index("window.__GODNS_APPEARANCE__") < inj_mod.index('<script type="module"'),
      inj_mod[:180])
check("inject_lang injects LANG, I18N, APPEARANCE before <script defer",
      "window.__GODNS_APPEARANCE__=" in inj_def
      and inj_def.index("window.__GODNS_APPEARANCE__") < inj_def.index("<script defer"),
      inj_def[:180])

real_index_bytes = (Path(repo) / "godns-web" / "static" / "index.html").read_bytes()
inj_real = srv.inject_lang(real_index_bytes).decode()
check("UI-BUG-5: inject_lang on real index.html injects __GODNS_APPEARANCE__ inside <head> BEFORE zero-flash bootstrap <script>",
      "window.__GODNS_APPEARANCE__=" in inj_real
      and inj_real.index("window.__GODNS_APPEARANCE__=") < inj_real.index("Zero-flash first-frame bootstrap")
      and inj_real.index("window.__GODNS_APPEARANCE__=") < inj_real.index("</head>"),
      inj_real[:320])
check("UI-BUG-4: LOGIN_PAGE_HTML includes ./favicon.svg icon link",
      '<link rel="icon" type="image/svg+xml" href="./favicon.svg">' in srv.LOGIN_PAGE_HTML)

# ── 7. /api/panel/access & /api/panel/rotate-path (zero secret leak!) ───
emerg_tok = srv.admin_token()
pwd_rec_now = json.loads(pwd_file.read_text(encoding="utf-8"))
st, access_raw, _ = http_req(local_base, "/api/panel/access")
acc = json.loads(access_raw)["data"]
check("GET /api/panel/access returns full contract with non-22 SSH port -p 2222",
      st == 200
      and acc["public_enabled"] is True
      and acc["has_cert"] is True
      and acc["domain"] == "dns.example.org"
      and acc["public_url"] == "https://dns.example.org:9445/SecPathV110AbCdE/"
      and "ssh -p 2222 -L 8642:127.0.0.1:8642 root@203.0.113.20" == acc["ssh_tunnel_cmd"]
      and acc["password"]["set"] is True
      and acc["password"]["login"] == "sysadmin"
      and acc["bot"]["configured"] is True
      and acc["bot"]["admins_count"] == 1
      and acc["miniapp"]["available"] is True,
      acc)

for secret_label, secret_val in [
    ("emergency token value", emerg_tok),
    ("password hash", pwd_rec_now["hash"]),
    ("password salt", pwd_rec_now["salt"]),
    ("password plaintext", API_PWD_3),
    ("BOT_TOKEN", "123456:TEST-FIXTURE-TOKEN-V110"),
    ("console_key", "SUPER-SECRET-CONSOLE-KEY-XYZ"),
]:
    check(f"SECURITY: /api/panel/access leaks zero {secret_label}",
          bool(secret_val) and secret_val not in access_raw)

st_rp_bad, _, _ = http_req(local_base, "/api/panel/rotate-path", method="POST", headers=H_LOC, body={"confirm": "NOPE"})
check("NEGATIVE: POST /api/panel/rotate-path without confirm word rejected (400)", st_rp_bad == 400, st_rp_bad)

st_rp, body_rp, _ = http_req(local_base, "/api/panel/rotate-path", method="POST", headers=H_LOC, body={"confirm": "ROTATE"})
rp_data = json.loads(body_rp)["data"]
new_panel_path = rp_data.get("webui_path", "")
check("POST /api/panel/rotate-path rotates path live without killing server",
      st_rp == 200 and len(new_panel_path) == 16 and new_panel_path != "SecPathV110AbCdE",
      rp_data)
st_old_p, _, _ = http_req(pub_base, "/SecPathV110AbCdE/api/ports", headers=H_PUB, tls=True)
st_new_p, _, _ = http_req(pub_base, f"/{new_panel_path}/api/ports", headers=H_PUB, tls=True)
check("PublicTLSServer immediately switches to new rotated path (old -> 404, new -> 200)",
      st_old_p == 404 and st_new_p == 200, (st_old_p, st_new_p))

# ── 8. /api/users* CRUD, custom token env guard, connect & remove ───────
st_ubad1, _, _ = http_req(local_base, "/api/users", method="POST", headers=H_LOC, body={"name": ""})
st_ubad2, _, _ = http_req(local_base, "/api/users", method="POST", headers=H_LOC, body={"name": "Test", "filter_mode": "invalid"})
st_ubad3, _, _ = http_req(local_base, "/api/users", method="POST", headers=H_LOC, body={"name": "Test", "token": "short"})
check("NEGATIVE: POST /api/users rejects empty name, invalid filter_mode, short token (400)",
      st_ubad1 == 400 and st_ubad2 == 400 and st_ubad3 == 400, (st_ubad1, st_ubad2, st_ubad3))

# Spy once on srv.bridge to prove custom user token travels ONLY in env, never argv
_real_bridge = srv.bridge
spy_calls = []


def spy_bridge(action, *args, **kw):
    spy_calls.append((action, args, kw))
    return _real_bridge(action, *args, **kw)


srv.bridge = spy_bridge
CUSTOM_UTOK = "CustomSecretTok2026"
st_uadd, body_uadd, _ = http_req(
    local_base,
    "/api/users",
    method="POST",
    headers=H_LOC,
    body={"name": "iPhone Виталий", "filter_mode": "on", "note": "Personal phone", "token": CUSTOM_UTOK},
)
srv.bridge = _real_bridge
uadd_data = json.loads(body_uadd)["data"]
u1 = uadd_data.get("user") or {}
u1_id = u1.get("id", "")
check("POST /api/users creates user with Cyrillic transliterated slug & omits :443 in doh_url",
      st_uadd == 200
      and u1_id.startswith("u_")
      and u1.get("slug") == "iphone-vitaliy"
      and u1.get("doh_url") == f"https://dns.example.org/dns/{CUSTOM_UTOK}"
      and u1.get("dot_host") == "iphone-vitaliy.dns.example.org"
      and u1.get("filter_mode") == "on",
      u1)
check("SECURITY: custom user token passed ONLY in GODNS_USER_TOKEN env, NEVER in bridge argv",
      bool(spy_calls)
      and CUSTOM_UTOK not in " ".join(spy_calls[-1][1])
      and (spy_calls[-1][2].get("env") or {}).get("GODNS_USER_TOKEN") == CUSTOM_UTOK,
      spy_calls[-1] if spy_calls else None)

st_ul, body_ul, _ = http_req(local_base, "/api/users")
ul_data = json.loads(body_ul)["data"]
check("GET /api/users lists admin, wildcard_dot=True, and created user",
      st_ul == 200
      and ul_data["wildcard_dot"] is True
      and ul_data["admin"]["doh_url"] == "https://dns.example.org/RootDoHSecret12"
      and len(ul_data["users"]) == 1
      and ul_data["users"][0]["id"] == u1_id,
      ul_data)

st_uupd, body_uupd, _ = http_req(
    local_base,
    "/api/users/update",
    method="POST",
    headers=H_LOC,
    body={"id": u1_id, "name": "iPad Виталий", "filter_mode": "off", "note": "Tablet"},
)
check("POST /api/users/update updates name, slug, filter_mode, note",
      st_uupd == 200 and json.loads(body_uupd)["data"]["user"]["filter_mode"] == "off",
      body_uupd)

st_utog, body_utog, _ = http_req(
    local_base,
    "/api/users/toggle",
    method="POST",
    headers=H_LOC,
    body={"id": u1_id, "enabled": False},
)
check("POST /api/users/toggle disables user",
      st_utog == 200 and json.loads(body_utog)["data"]["user"]["enabled"] is False,
      body_utog)

st_urot_bad, _, _ = http_req(local_base, "/api/users/rotate", method="POST", headers=H_LOC, body={"id": u1_id})
check("NEGATIVE: POST /api/users/rotate without confirm word rejected (400)", st_urot_bad == 400, st_urot_bad)

st_urot, body_urot, _ = http_req(
    local_base,
    "/api/users/rotate",
    method="POST",
    headers=H_LOC,
    body={"id": u1_id, "confirm": "СМЕНИТЬ"},
)
new_udoh = json.loads(body_urot)["data"]["user"]["doh_url"]
check("POST /api/users/rotate rotates personal DoH token",
      st_urot == 200 and new_udoh != f"https://dns.example.org/dns/{CUSTOM_UTOK}" and "/dns/" in new_udoh,
      new_udoh)

st_ucon, body_ucon, _ = http_req(local_base, f"/api/users/connect?id={u1_id}")
ucon = json.loads(body_ucon)["data"]
check("GET /api/users/connect returns personal DoH URL, Android DoT host, one-time iOS profile & snippets",
      st_ucon == 200
      and ucon["doh_url"] == new_udoh
      and ucon["android"]["state"] == "ok"
      and ucon["android"]["host"].endswith(".dns.example.org")
      and ucon["ios"]["available"] is True
      and ucon["ios"]["mode"] == "doh"
      and "/api/phone/profile?t=" in ucon["ios"]["url"]
      and new_udoh in ucon["snippets"]["browsers"],
      ucon)

# Verify one-time Apple .mobileconfig download works and carries the user's personal DoH URL
ios_query = urllib.parse.urlsplit(ucon["ios"]["url"]).query
st_mc1, mc_body, _ = http_req(local_base, f"/api/phone/profile?{ios_query}")
st_mc2, _, _ = http_req(local_base, f"/api/phone/profile?{ios_query}")
check("one-time iOS profile serves personal user ServerURL once and expires on second fetch (404)",
      st_mc1 == 200 and new_udoh in mc_body and st_mc2 == 404, (st_mc1, st_mc2))

st_acon, body_acon, _ = http_req(local_base, "/api/users/connect?id=_admin")
check("GET /api/users/connect?id=_admin supports root admin resolver",
      st_acon == 200 and json.loads(body_acon)["data"]["doh_url"] == "https://dns.example.org/RootDoHSecret12",
      body_acon[:120])

# UI-BUG-1: single-domain (non-wildcard) cert with dot_enabled=yes & dot_port=853 returns android.state == "shared"
_orig_fetch_single = srv._fetch_single_user
try:
    srv._fetch_single_user = lambda uid: {
        "id": uid,
        "name": "SingleCertUser",
        "doh_url": "https://dns.example.org/dns/SingleCertTok123",
        "dot_host": "",
    }
    ucon_sh = srv.user_connect_payload(u1_id, {"Host": "dns.example.org:9445"})
    check("UI-BUG-1: personal user on single-domain cert with dot_enabled=yes returns android.state='shared' & host=domain",
          ucon_sh["android"]["state"] == "shared"
          and ucon_sh["android"]["host"] == "dns.example.org"
          and ucon_sh["android"]["doh_app_url"] == "https://dns.example.org/dns/SingleCertTok123",
          ucon_sh["android"])
finally:
    srv._fetch_single_user = _orig_fetch_single

st_urm_bad, _, _ = http_req(local_base, "/api/users/remove", method="POST", headers=H_LOC,
                            body={"id": u1_id, "confirm": "WrongName"})
check("NEGATIVE: POST /api/users/remove with wrong confirm rejected (400)", st_urm_bad == 400, st_urm_bad)

st_urm_ok, _, _ = http_req(local_base, "/api/users/remove", method="POST", headers=H_LOC,
                           body={"id": u1_id, "confirm": "iPad Виталий"})
check("POST /api/users/remove accepts exact user name and deletes user", st_urm_ok == 200, st_urm_ok)

# ── 9. /api/filters* settings, custom rules env guard, test, add/remove & sync ─
st_f0, body_f0, _ = http_req(local_base, "/api/filters")
f0 = json.loads(body_f0)["data"]
check("GET /api/filters returns 5 built-in presets, meta, custom_rules, stats",
      st_f0 == 200 and len(f0["sources"]) >= 5 and "meta" in f0 and "stats" in f0, f0.get("meta"))

st_fs_bad, _, _ = http_req(local_base, "/api/filters/settings", method="POST", headers=H_LOC,
                           body={"action": "drop_all"})
check("NEGATIVE: POST /api/filters/settings rejects invalid action (400)", st_fs_bad == 400, st_fs_bad)

st_fs_ok, _, _ = http_req(local_base, "/api/filters/settings", method="POST", headers=H_LOC,
                          body={"enabled": True, "action": "nxdomain", "schedule": "off"})
check("POST /api/filters/settings enables filtering with nxdomain", st_fs_ok == 200, st_fs_ok)

st_fa_http, _, _ = http_req(local_base, "/api/filters/source/add", method="POST", headers=H_LOC,
                            body={"name": "Bad HTTP", "url": "http://example.com/list.txt", "enable": False})
check("NEGATIVE: POST /api/filters/source/add rejects non-HTTPS http:// URL (400)", st_fa_http == 400, st_fa_http)

spy_calls.clear()
srv.bridge = spy_bridge
FILTER_SECRET_URL = "https://filters.example.org/secret-token-list.txt"
st_fa_ok, body_fa, _ = http_req(
    local_base,
    "/api/filters/source/add",
    method="POST",
    headers=H_LOC,
    body={"name": "My Blocklist", "url": FILTER_SECRET_URL, "enable": False},
)
srv.bridge = _real_bridge
added_fid = json.loads(body_fa)["data"]["id"]
check("POST /api/filters/source/add adds custom HTTPS list and passes URL ONLY via GODNS_FILTER_URL env",
      st_fa_ok == 200
      and bool(added_fid)
      and FILTER_SECRET_URL not in " ".join(spy_calls[-1][1])
      and (spy_calls[-1][2].get("env") or {}).get("GODNS_FILTER_URL") == FILTER_SECRET_URL,
      (added_fid, spy_calls[-1] if spy_calls else None))

st_frm_preset, _, _ = http_req(local_base, "/api/filters/source/remove", method="POST", headers=H_LOC,
                               body={"id": "adguard-dns", "confirm": "REMOVE"})
check("NEGATIVE: POST /api/filters/source/remove refuses to delete built-in preset (400)",
      st_frm_preset == 400, st_frm_preset)

st_frm_ok, _, _ = http_req(local_base, "/api/filters/source/remove", method="POST", headers=H_LOC,
                           body={"id": added_fid, "confirm": "REMOVE"})
check("POST /api/filters/source/remove removes custom list with REMOVE confirmation",
      st_frm_ok == 200, st_frm_ok)

spy_calls.clear()
srv.bridge = spy_bridge
RULES_TEXT = "||ads.example.test^\n@@||allow.ads.example.test^\n"
st_fc, _, _ = http_req(local_base, "/api/filters/custom", method="POST", headers=H_LOC,
                       body={"rules": RULES_TEXT})
srv.bridge = _real_bridge
rules_tmp_used = (spy_calls[-1][2].get("env") or {}).get("GODNS_FILTER_RULES_FILE", "")
check("POST /api/filters/custom passes rules via temp 0600 file env (never argv) and unlinks temp file",
      st_fc == 200
      and len(spy_calls[-1][1]) == 0
      and bool(rules_tmp_used)
      and not os.path.exists(rules_tmp_used),
      (st_fc, spy_calls[-1][1], rules_tmp_used))

st_ft1, b_ft1, _ = http_req(local_base, "/api/filters/test", method="POST", headers=H_LOC,
                            body={"domain": "banner.ads.example.test"})
st_ft2, b_ft2, _ = http_req(local_base, "/api/filters/test", method="POST", headers=H_LOC,
                            body={"domain": "allow.ads.example.test"})
st_ft3, b_ft3, _ = http_req(local_base, "/api/filters/test", method="POST", headers=H_LOC,
                            body={"domain": "clean.example.org"})
st_ft_bad, _, _ = http_req(local_base, "/api/filters/test", method="POST", headers=H_LOC,
                           body={"domain": "not a domain!"})
st_ft_v6h, b_ft_v6h, _ = http_req(local_base, "/api/filters/test", method="POST", headers=H_LOC,
                                  body={"domain": "::1 banner.ads.example.test"})
st_ft_ui, b_ft_ui, _ = http_req(local_base, "/api/filters/test", method="POST", headers=H_LOC,
                                body={"domain": "https://user:pass@banner.ads.example.test:443/px"})
st_ft_wc, b_ft_wc, _ = http_req(local_base, "/api/filters/test", method="POST", headers=H_LOC,
                                body={"domain": "*.ads.example.test."})
check("POST /api/filters/test returns blocked / allowed / pass verdicts and rejects malformed domain (400)",
      st_ft1 == 200 and json.loads(b_ft1)["data"]["verdict"] == "blocked"
      and st_ft2 == 200 and json.loads(b_ft2)["data"]["verdict"] == "allowed"
      and st_ft3 == 200 and json.loads(b_ft3)["data"]["verdict"] == "pass"
      and st_ft_bad == 400,
      (b_ft1, b_ft2, b_ft3, st_ft_bad))
check("Wave5: POST /api/filters/test normalizes ::1 hosts, user:pass@ URLs, and *. wildcards",
      st_ft_v6h == 200 and json.loads(b_ft_v6h)["data"]["verdict"] == "blocked"
      and st_ft_ui == 200 and json.loads(b_ft_ui)["data"]["verdict"] == "blocked"
      and st_ft_wc == 200 and json.loads(b_ft_wc)["data"]["verdict"] == "blocked",
      (st_ft_v6h, st_ft_ui, st_ft_wc))

st_fsync, b_fsync, _ = http_req(local_base, "/api/filters/sync", method="POST", headers=H_LOC, body={})
sync_jid = json.loads(b_fsync)["data"]["job"]
for _ in range(30):
    st_j, b_j, _ = http_req(local_base, f"/api/jobs/{sync_jid}")
    j_state = json.loads(b_j)["data"]["state"]
    if j_state != "running":
        break
    time.sleep(0.1)
check("POST /api/filters/sync starts async job and finishes cleanly",
      st_fsync == 200 and j_state == "done", (st_fsync, j_state))

# ── 10. /api/network*, /api/logs/* & extended /api/overview ─────────────
st_net, b_net, _ = http_req(local_base, "/api/network")
net_d = json.loads(b_net)["data"]
check("GET /api/network returns host ip_map, ratelimit_qps, and wildcard cert info",
      st_net == 200
      and any(x["ip"] == "203.0.113.20" for x in net_d["ip_map"]["ips"])
      and net_d["cert"]["is_wildcard"] is True,
      net_d["cert"])

st_nb_foreign, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "198.51.100.99", "doh_port": "443"},
)
st_nb_eqport, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "203.0.113.20", "doh_port": "853"},
)
check("NEGATIVE: POST /api/network/bind rejects foreign IP not on host (400) and doh_port==dot_port (400)",
      st_nb_foreign == 400 and st_nb_eqport == 400, (st_nb_foreign, st_nb_eqport))

st_nb_all_wb, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "203.0.113.20", "bind_ip6": "2001:db8::20", "webui_bind_ip": "all", "doh_port": "443"},
)
st_net_all, b_net_all, _ = http_req(local_base, "/api/network")
net_all_d = json.loads(b_net_all)["data"]
syscalls_after_all = (work / "bridge_syscalls.log").read_text(encoding="utf-8") if (work / "bridge_syscalls.log").exists() else ""
check("SERIOUS-2: webui_bind_ip='all' keeps effective_webui_bind_ip='' (0.0.0.0) while bind_ip='203.0.113.20'",
      st_nb_all_wb == 200
      and srv.cfg("bind_ip") == "203.0.113.20"
      and srv.cfg("webui_bind_ip") == "all"
      and net_all_d["bind_ip"] == "203.0.113.20"
      and net_all_d["webui_bind_ip"] == "all"
      and net_all_d["effective_webui_bind_ip"] == ""
      and "203.0.113.20 port 9445" not in syscalls_after_all,
      (net_all_d.get("webui_bind_ip"), net_all_d.get("effective_webui_bind_ip"), syscalls_after_all))

st_nb_ok, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "203.0.113.20", "bind_ip6": "2001:db8::20", "webui_bind_ip": "203.0.113.20", "doh_port": "443"},
)
_, b_net_ip, _ = http_req(local_base, "/api/network")
net_ip_d = json.loads(b_net_ip)["data"]
check("POST /api/network/bind accepts concrete webui_bind_ip and updates effective_webui_bind_ip",
      st_nb_ok == 200
      and srv.cfg("bind_ip") == "203.0.113.20"
      and srv.cfg("bind_ip6") == "2001:db8::20"
      and net_ip_d["effective_webui_bind_ip"] == "203.0.113.20",
      (st_nb_ok, net_ip_d.get("effective_webui_bind_ip")))

st_nb_inh, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "203.0.113.20", "bind_ip6": "2001:db8::20", "webui_bind_ip": "", "doh_port": "443"},
)
_, b_net_inh, _ = http_req(local_base, "/api/network")
net_inh_d = json.loads(b_net_inh)["data"]
check("webui_bind_ip='' continues to inherit bind_ip for fresh wizard installs",
      st_nb_inh == 200
      and net_inh_d["webui_bind_ip"] == ""
      and net_inh_d["effective_webui_bind_ip"] == "203.0.113.20",
      (net_inh_d.get("webui_bind_ip"), net_inh_d.get("effective_webui_bind_ip")))

for bad_qps in (-1, 100001, True, "abc"):
    st_rl_b, _, _ = http_req(local_base, "/api/network/ratelimit", method="POST", headers=H_LOC, body={"qps": bad_qps})
    check(f"NEGATIVE: POST /api/network/ratelimit rejects {bad_qps!r} (400)", st_rl_b == 400, st_rl_b)

st_rl_100k, _, _ = http_req(local_base, "/api/network/ratelimit", method="POST", headers=H_LOC, body={"qps": 100000})
check("POST /api/network/ratelimit accepts ceiling ratelimit_qps=100000",
      st_rl_100k == 200 and srv.cfg("ratelimit_qps") == "100000", (st_rl_100k, srv.cfg("ratelimit_qps")))

st_rl_ok, _, _ = http_req(local_base, "/api/network/ratelimit", method="POST", headers=H_LOC, body={"qps": 200})
check("POST /api/network/ratelimit saves ratelimit_qps=200",
      st_rl_ok == 200 and srv.cfg("ratelimit_qps") == "200", srv.cfg("ratelimit_qps"))

# Regression: S-02 / LIVE-06 — SSH tunnel .mobileconfig download URL vs external public HTTPS QR URL
st_tun_c, b_tun_c, _ = http_req(local_base, "/api/users/connect?id=_admin", headers={"Host": "127.0.0.1:8642"})
tun_ios = json.loads(b_tun_c)["data"]["ios"]
check("S-02/LIVE-06: SSH tunnel /api/users/connect emits relative download_url and public HTTPS qr_url (never https://127.0.0.1)",
      st_tun_c == 200
      and tun_ios.get("download_url", "").startswith("./api/phone/profile?t=")
      and not tun_ios.get("url", "").startswith("https://127.0.0.1")
      and tun_ios.get("qr_url", "").startswith("https://dns.example.org:")
      and "127.0.0.1" not in tun_ios.get("qr_url", "")
      and "<svg" in tun_ios.get("svg", "")
      and srv._format_hostport("2001:db8::20", "9445") == "[2001:db8::20]:9445",
      tun_ios)

# Regression: B-02 / COEX-04 — bind_ip='none' & bind_ip6='none' rejected together (400), IPv4-only bind_ip6='none' accepted (200)
st_both_none, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "none", "bind_ip6": "none", "doh_port": "443"},
)
st_v4_only, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "203.0.113.20", "bind_ip6": "none", "webui_bind_ip": "", "doh_port": "443"},
)
check("B-02/COEX-04: POST /api/network/bind rejects bind_ip=none+bind_ip6=none (400) and persists bind_ip6='none' (200)",
      st_both_none == 400 and st_v4_only == 200 and srv.cfg("bind_ip6") == "none",
      (st_both_none, st_v4_only, srv.cfg("bind_ip6")))
# Restore paired IPv6 for subsequent overview assertion
http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "203.0.113.20", "bind_ip6": "2001:db8::20", "webui_bind_ip": "", "doh_port": "443"},
)

# Regression: LIVE-08 / LIVE-14 — GET /api/cert/list & POST /api/cert/select switch discovered cert safely
import subprocess as _subp
le_root_dir = Path(os.environ.get("LE_ROOT", str(work / "le")))
alt_live = le_root_dir / "live" / "alt.example.org"
alt_live.mkdir(parents=True, exist_ok=True)
ca_key_p = work / "mini_ca.key"
ca_crt_p = work / "mini_ca.crt"
alt_key_p = alt_live / "privkey.pem"
alt_csr_p = work / "alt.csr"
alt_crt_p = alt_live / "fullchain.pem"
alt_ext_p = work / "alt.ext"
_subp.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key_p), "-out", str(ca_crt_p), "-days", "365", "-subj", "/CN=TestMiniCA"], check=True, stdout=_subp.DEVNULL, stderr=_subp.DEVNULL)
_subp.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(alt_key_p), "-out", str(alt_csr_p), "-subj", "/CN=alt.example.org"], check=True, stdout=_subp.DEVNULL, stderr=_subp.DEVNULL)
alt_ext_p.write_text("subjectAltName=DNS:alt.example.org,DNS:*.alt.example.org\n", encoding="utf-8")
_subp.run(["openssl", "x509", "-req", "-in", str(alt_csr_p), "-CA", str(ca_crt_p), "-CAkey", str(ca_key_p), "-CAcreateserial", "-out", str(alt_crt_p), "-days", "90", "-extfile", str(alt_ext_p)], check=True, stdout=_subp.DEVNULL, stderr=_subp.DEVNULL)

orig_dom_saved = srv.cfg("domain")
orig_cert_saved = srv.cfg("cert_path")
orig_key_saved = srv.cfg("key_path")
st_clist, b_clist, _ = http_req(local_base, "/api/cert/list")
clist_items = json.loads(b_clist)["data"]["items"]
check("LIVE-08: GET /api/cert/list discovers usable CA-signed lineages",
      st_clist == 200 and any(c["domain"] == "alt.example.org" and c["usable"] is True for c in clist_items),
      clist_items)
st_csel, _, _ = http_req(local_base, "/api/cert/select", method="POST", headers=H_LOC, body={"domain": "alt.example.org"})
check("LIVE-08: POST /api/cert/select switches active certificate without overwriting lineage",
      st_csel == 200 and srv.cfg("domain") == "alt.example.org" and srv.cfg("cert_owned_by_godns") == "no",
      (st_csel, srv.cfg("domain"), srv.cfg("cert_owned_by_godns")))
# Restore original test certificate so remaining checks see dns.example.org
srv._config_set_many({"domain": orig_dom_saved, "cert_path": orig_cert_saved, "key_path": orig_key_saved})
srv.invalidate_expiry_cache()

st_lg, b_lg, _ = http_req(local_base, "/api/logs/status")
lg_d = json.loads(b_lg)["data"]
check("GET /api/logs/status returns query_log, budget_report, recent_queries without console_key leak",
      st_lg == 200
      and lg_d["query_log"] in ("on", "off", "unknown")
      and "SUPER-SECRET-CONSOLE-KEY-XYZ" not in b_lg,
      lg_d["query_log"])
st_ql_bad, _, _ = http_req(local_base, "/api/logs/querylog", method="POST", headers=H_LOC, body={"enabled": "maybe"})
check("NEGATIVE: POST /api/logs/querylog rejects invalid boolean (400)", st_ql_bad == 400, st_ql_bad)

st_ov, b_ov, _ = http_req(local_base, "/api/overview")
ov_d = json.loads(b_ov)["data"]
check("GET /api/overview includes v1.1.0 bind_ip, users_summary, filters_summary, neighbours, panel_access",
      st_ov == 200
      and ov_d["bind_ip"] == "203.0.113.20"
      and ov_d["bind_ip6"] == "2001:db8::20"
      and ov_d["filters_summary"]["enabled"] is True
      and ov_d["filters_summary"]["total_rules"] >= 1
      and isinstance(ov_d["users_summary"], dict)
      and isinstance(ov_d["neighbours"], list)
      and ov_d["panel_access"]["password_set"] is True
      and "SUPER-SECRET-CONSOLE-KEY-XYZ" not in b_ov
      and emerg_tok not in b_ov,
      ov_d.get("filters_summary"))

# ── 11. SERIOUS-1: Dynamic PublicTLSServer start / rebind / stop ────────
import socket as _sock


def _tcp_open(port_num: int) -> bool:
    try:
        with _sock.create_connection(("127.0.0.1", port_num), timeout=0.4):
            return True
    except OSError:
        return False


with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as _ep:
    _ep.bind(("127.0.0.1", 0))
    dyn_pub_port = _ep.getsockname()[1]

# Prepare bind_host='all' (0.0.0.0) and public_enabled=no before activating manager
st_prep1, _, _ = http_req(
    local_base,
    "/api/network/bind",
    method="POST",
    headers=H_LOC,
    body={"bind_ip": "203.0.113.20", "bind_ip6": "", "webui_bind_ip": "all", "doh_port": "443"},
)
st_prep2, _, _ = http_req(
    local_base,
    "/api/panel/access",
    method="POST",
    headers=H_LOC,
    body={"public_enabled": False, "trust_tunnel": True},
)
assert st_prep1 == 200 and st_prep2 == 200

os.environ["GODNS_WEB_PORT"] = str(dyn_pub_port)
try:
    srv.sync_public_listener(enable_manager=True, initial=True)
    check("SERIOUS-1: startup with public_enabled=no leaves public_port closed",
          srv._PUBLIC_SRV is None and not _tcp_open(dyn_pub_port),
          (srv._PUBLIC_SRV, dyn_pub_port))

    # Re-enable public HTTPS over SSH tunnel (LocalHTTPServer) -> starts PublicTLSServer live!
    st_on, _, _ = http_req(
        local_base,
        "/api/panel/access",
        method="POST",
        headers=H_LOC,
        body={"public_enabled": True, "trust_tunnel": True},
    )
    for _ in range(25):
        if _tcp_open(dyn_pub_port):
            break
        time.sleep(0.05)
    dyn_pub_base = f"https://127.0.0.1:{dyn_pub_port}"
    st_dyn_m, _, _ = http_req(dyn_pub_base, f"/{new_panel_path}/api/auth/methods", tls=True)
    check("SERIOUS-1: POST /api/panel/access public_enabled=True starts PublicTLSServer live (200)",
          st_on == 200 and srv._PUBLIC_SRV_SPEC == ("0.0.0.0", dyn_pub_port) and st_dyn_m == 200,
          (st_on, srv._PUBLIC_SRV_SPEC, st_dyn_m))

    # Live rebind via POST /api/network/bind from 0.0.0.0 -> concrete host IPv4 (or new port in lo-only container)
    bindable_v4 = ""
    for _probe in ("192.0.2.1", "8.8.8.8"):
        try:
            with _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM) as _us:
                _us.connect((_probe, 80))
                _cand = _us.getsockname()[0]
                if _cand and not _cand.startswith("127.") and _cand != "0.0.0.0":
                    with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as _ts:
                        _ts.bind((_cand, 0))
                    bindable_v4 = _cand
                    break
        except OSError:
            pass

    if bindable_v4:
        orig_addr_out = os.environ.get("GODNS_IPMAP_ADDR_OUT", "")
        os.environ["GODNS_IPMAP_ADDR_OUT"] = orig_addr_out + f"\n3: eth1    inet {bindable_v4}/24 scope global eth1"
        srv.invalidate_ipmap_cache()
        try:
            st_reb, _, _ = http_req(
                local_base,
                "/api/network/bind",
                method="POST",
                headers=H_LOC,
                body={"bind_ip": "203.0.113.20", "bind_ip6": "", "webui_bind_ip": bindable_v4, "doh_port": "443"},
            )
            for _ in range(30):
                if srv._PUBLIC_SRV_SPEC == (bindable_v4, dyn_pub_port):
                    break
                time.sleep(0.05)
            st_reb_m, _, _ = http_req(
                f"https://{bindable_v4}:{dyn_pub_port}",
                f"/{new_panel_path}/api/auth/methods",
                headers={"Host": f"dns.example.org:{dyn_pub_port}"},
                tls=True,
            )
            check("SERIOUS-1: POST /api/network/bind rebinds PublicTLSServer live to new webui_bind_ip",
                  st_reb == 200 and srv._PUBLIC_SRV_SPEC == (bindable_v4, dyn_pub_port) and not _tcp_open(dyn_pub_port) and st_reb_m == 200,
                  (st_reb, srv._PUBLIC_SRV_SPEC, st_reb_m))
        finally:
            os.environ["GODNS_IPMAP_ADDR_OUT"] = orig_addr_out
            srv.invalidate_ipmap_cache()
    else:
        with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as _ep2:
            _ep2.bind(("127.0.0.1", 0))
            dyn_pub_port2 = _ep2.getsockname()[1]
        os.environ["GODNS_WEB_PORT"] = str(dyn_pub_port2)
        st_reb, _, _ = http_req(
            local_base,
            "/api/network/bind",
            method="POST",
            headers=H_LOC,
            body={"bind_ip": "203.0.113.20", "bind_ip6": "", "webui_bind_ip": "all", "doh_port": "443"},
        )
        for _ in range(30):
            if srv._PUBLIC_SRV_SPEC == ("0.0.0.0", dyn_pub_port2):
                break
            time.sleep(0.05)
        dyn_pub_port = dyn_pub_port2
        st_reb_m, _, _ = http_req(f"https://127.0.0.1:{dyn_pub_port}", f"/{new_panel_path}/api/auth/methods", tls=True)
        check("SERIOUS-1: POST /api/network/bind rebinds PublicTLSServer live",
              st_reb == 200 and srv._PUBLIC_SRV_SPEC == ("0.0.0.0", dyn_pub_port) and st_reb_m == 200,
              (st_reb, srv._PUBLIC_SRV_SPEC, st_reb_m))

    # Disable public HTTPS -> closes external TLS socket while keeping LocalHTTPServer alive!
    st_off, _, _ = http_req(
        local_base,
        "/api/panel/access",
        method="POST",
        headers=H_LOC,
        body={"public_enabled": False, "trust_tunnel": True},
    )
    for _ in range(25):
        if srv._PUBLIC_SRV is None and not _tcp_open(dyn_pub_port):
            break
        time.sleep(0.05)
    st_loc_alive, _, _ = http_req(local_base, "/api/ports")
    check("SERIOUS-1: POST /api/panel/access public_enabled=False closes PublicTLSServer socket while LocalHTTPServer stays up",
          st_off == 200 and srv._PUBLIC_SRV is None and not _tcp_open(dyn_pub_port) and st_loc_alive == 200,
          (st_off, srv._PUBLIC_SRV, _tcp_open(dyn_pub_port), st_loc_alive))
finally:
    srv.stop_public_listener()
    os.environ.pop("GODNS_WEB_PORT", None)

# ── 12. R2-03, R2-04 & R2-09 server/API regressions ─────────────────────
check("R2-09: PROFILE_TOKENS_MAX bumped to 64 for dual ptok+qtok minting",
      srv.PROFILE_TOKENS_MAX == 64, srv.PROFILE_TOKENS_MAX)

# R2-03: POST /api/network/bind with bind_ip="all", bind_ip6="none" succeeds when ONLY IPv6 [2001:db8::20]:443 is busy!
prev_ss_env = os.environ.get("GODNS_IPMAP_SS_OUT")
try:
    os.environ["GODNS_IPMAP_SS_OUT"] = 'tcp LISTEN 0 511 [2001:db8::20]:443 [::]:* users:(("nginx",pid=9191,fd=6))\n'
    st_v4o, body_v4o, _ = http_req(
        local_base,
        "/api/network/bind",
        method="POST",
        headers=H_LOC,
        body={"bind_ip": "all", "bind_ip6": "none", "webui_bind_ip": "", "doh_port": "443"},
    )
    check("R2-03: POST /api/network/bind (bind_ip=all, bind_ip6=none, doh_port=443) succeeds despite IPv6-only :443 listener",
          st_v4o == 200 and srv.cfg("bind_ip6") == "none" and srv.cfg("bind_ip") == "",
          (st_v4o, body_v4o[:200]))
finally:
    if prev_ss_env is None:
        os.environ.pop("GODNS_IPMAP_SS_OUT", None)
    else:
        os.environ["GODNS_IPMAP_SS_OUT"] = prev_ss_env

# R2-04: _server_ssh_target prefers domain over RFC1918 1:1 NAT private IP (10.10.10.5)
nat_ssh = srv._server_ssh_target({"ips": [{"ip": "10.10.10.5", "family": 4, "is_primary": True, "is_public": False}]})
check("R2-04: _server_ssh_target avoids RFC1918 10.10.10.5 when domain is configured",
      nat_ssh == "dns.example.org" and "10.10.10.5" not in nat_ssh, nat_ssh)

# ── 13. Wave 2 transport, caching, gzip, CSRF Origin & TLS DoS hardening ─
import gzip as _gzip
import http.client as _httpclient

check("Wave2: LocalHTTPServer & PublicTLSServer socket backlog >= 128",
      srv.LocalHTTPServer.request_queue_size >= 128
      and srv.PublicTLSServer.request_queue_size >= 128,
      (srv.LocalHTTPServer.request_queue_size, srv.PublicTLSServer.request_queue_size))

# Re-enable public panel for PublicTLSServer checks
st_repub, _, _ = http_req(
    local_base,
    "/api/panel/access",
    method="POST",
    headers=H_LOC,
    body={"public_enabled": True, "trust_tunnel": True},
)
assert st_repub == 200

# Drop a >=2 KB CSS fixture into GODNS_WEB_STATIC for ETag/304/gzip/HEAD verification
w2_css_body = ("/* wave2 static asset cache test */\n.gx-w2 { color: oklch(0.5 0.1 210); }\n" * 40).encode("utf-8")
(work / "static" / "wave2_test.css").write_bytes(w2_css_body)

# HTTP/1.1 persistent Keep-Alive across two sequential requests on a single TCP connection
ka_conn = _httpclient.HTTPConnection("127.0.0.1", local_port, timeout=10)
try:
    ka_conn.request("GET", "/api/auth/methods")
    r_ka1 = ka_conn.getresponse()
    b_ka1 = r_ka1.read()
    ka_sock_id1 = id(ka_conn.sock)
    ka_conn.request("GET", "/wave2_test.css", headers={"Accept-Encoding": "gzip"})
    r_ka2 = ka_conn.getresponse()
    b_ka2 = r_ka2.read()
    ka_sock_id2 = id(ka_conn.sock)
    etag_css = r_ka2.getheader("ETag") or ""
    cc_css = r_ka2.getheader("Cache-Control") or ""
    enc_css = r_ka2.getheader("Content-Encoding") or ""
    check("Wave2: HTTP/1.1 Keep-Alive reuses socket across consecutive requests",
          r_ka1.version == 11 and r_ka1.status == 200 and r_ka2.status == 200
          and ka_sock_id1 == ka_sock_id2 and ka_conn.sock is not None,
          (r_ka1.version, r_ka1.status, r_ka2.status))
    check("Wave2: static asset returns ETag, Cache-Control: private, no-cache and valid gzip body",
          bool(etag_css) and "no-cache" in cc_css and enc_css == "gzip"
          and _gzip.decompress(b_ka2) == w2_css_body,
          (etag_css, cc_css, enc_css))

    # Conditional GET with If-None-Match -> 304 Not Modified with empty body & Content-Length: 0
    ka_conn.request("GET", "/wave2_test.css", headers={"If-None-Match": etag_css})
    r_304 = ka_conn.getresponse()
    b_304 = r_304.read()
    check("Wave2: static asset If-None-Match returns 304 Not Modified with empty body and Content-Length: 0",
          r_304.status == 304 and b_304 == b"" and r_304.getheader("Content-Length") == "0",
          (r_304.status, len(b_304), r_304.getheader("Content-Length")))

    # HEAD on static asset and root returns 200 with Content-Length > 0 and empty body
    ka_conn.request("HEAD", "/wave2_test.css")
    r_h1 = ka_conn.getresponse()
    b_h1 = r_h1.read()
    ka_conn.request("HEAD", "/")
    r_h2 = ka_conn.getresponse()
    b_h2 = r_h2.read()
    check("Wave2: HEAD /wave2_test.css and HEAD / return 200 with empty body and Content-Length > 0",
          r_h1.status == 200 and b_h1 == b"" and int(r_h1.getheader("Content-Length") or "0") > 0
          and r_h2.status == 200 and b_h2 == b"" and int(r_h2.getheader("Content-Length") or "0") > 0,
          (r_h1.status, r_h1.getheader("Content-Length"), r_h2.status, r_h2.getheader("Content-Length")))

    # index.html and /api/* retain Cache-Control: no-store
    check("Wave2: index.html and /api/* keep Cache-Control: no-store and zero HSTS on LocalHTTPServer",
          "no-store" in (r_h2.getheader("Cache-Control") or "")
          and "no-store" in (r_ka1.getheader("Cache-Control") or "")
          and r_ka1.getheader("Strict-Transport-Security") is None,
          (r_h2.getheader("Cache-Control"), r_ka1.getheader("Cache-Control"), r_ka1.getheader("Strict-Transport-Security")))

    # v1.3.3 Wave 1: 404/4xx error responses emit Connection: close on HTTP/1.1
    ka_conn.request("GET", "/api/nonexistent-endpoint-w1")
    r_err404 = ka_conn.getresponse()
    _ = r_err404.read()
    check("v1.3.3 W1: HTTP/1.1 error responses emit Connection: close and max_workers >= 128",
          r_err404.status == 404
          and (r_err404.getheader("Connection") or "").lower() == "close"
          and srv._BoundedThreadedServer.max_workers >= 128
          and srv.KEEPALIVE_IDLE_TIMEOUT == 4.0,
          (r_err404.status, r_err404.getheader("Connection"), srv._BoundedThreadedServer.max_workers))
finally:
    ka_conn.close()

# v1.3.3 Wave 1: rendered index.html pre-gzipped cache hit avoids re-running inject_lang
srv.invalidate_html_cache()
_orig_inject_lang = srv.inject_lang
_inject_calls = [0]
def _count_inject_lang(body):
    _inject_calls[0] += 1
    return _orig_inject_lang(body)
srv.inject_lang = _count_inject_lang
try:
    c_idx = _httpclient.HTTPConnection("127.0.0.1", local_port, timeout=10)
    try:
        c_idx.request("GET", "/", headers={"Accept-Encoding": "gzip"})
        ri1 = c_idx.getresponse(); bi1 = ri1.read()
        c_idx.request("GET", "/", headers={"Accept-Encoding": "gzip"})
        ri2 = c_idx.getresponse(); bi2 = ri2.read()
    finally:
        c_idx.close()
    check("v1.3.3 W1: rendered index.html pre-gzipped cache serves 2nd GET without re-running inject_lang",
          ri1.status == 200 and ri2.status == 200 and _inject_calls[0] == 1
          and ri2.getheader("Content-Encoding") == "gzip"
          and _gzip.decompress(bi1) == _gzip.decompress(bi2),
          (ri1.status, ri2.status, _inject_calls[0], ri2.getheader("Content-Encoding")))
finally:
    srv.inject_lang = _orig_inject_lang

# v1.3.3 Wave 1: zero-subprocess hot GET path on /api/network & /api/overview (both RU & EN) + cache invalidation
srv.invalidate_all_runtime_caches(include_expiry=True)
st_n_warm, _, _ = http_req(local_base, "/api/network")
st_o_warm_ru, _, _ = http_req(local_base, "/api/overview", headers={"X-GoDNS-Lang": "ru"})
st_o_warm_en, _, _ = http_req(local_base, "/api/overview", headers={"X-GoDNS-Lang": "en"})
_orig_run = srv.run
_orig_bd = srv.bridge_data
_subproc_hits = []
def _spy_run(cmd, *a, **kw):
    _subproc_hits.append(("run", cmd[:2]))
    return _orig_run(cmd, *a, **kw)
def _spy_bd(action, *a, **kw):
    _subproc_hits.append(("bridge_data", action))
    return _orig_bd(action, *a, **kw)
srv.run = _spy_run
srv.bridge_data = _spy_bd
try:
    st_n_hot, b_n_hot, _ = http_req(local_base, "/api/network")
    st_o_hot_ru, b_o_hot_ru, _ = http_req(local_base, "/api/overview", headers={"X-GoDNS-Lang": "ru"})
    st_o_hot_en, b_o_hot_en, _ = http_req(local_base, "/api/overview", headers={"X-GoDNS-Lang": "en"})
    st_o_hot_ru2, _, _ = http_req(local_base, "/api/overview", headers={"X-GoDNS-Lang": "ru"})
    hot_subprocs = list(_subproc_hits)
    # Trigger mutation -> must invalidate caches so next /api/overview observes fresh state
    srv.invalidate_all_runtime_caches()
    st_o_post, _, _ = http_req(local_base, "/api/overview")
    post_subprocs = list(_subproc_hits)
finally:
    srv.run = _orig_run
    srv.bridge_data = _orig_bd
check("v1.3.3 W1/[S2]: warm GET /api/network & interleaved RU/EN GET /api/overview spawn ZERO subprocesses and re-fetch after invalidation",
      st_n_warm == 200 and st_o_warm_ru == 200 and st_o_warm_en == 200
      and st_n_hot == 200 and st_o_hot_ru == 200 and st_o_hot_en == 200 and st_o_hot_ru2 == 200
      and st_o_post == 200 and len(hot_subprocs) == 0 and len(post_subprocs) > 0,
      (st_n_hot, st_o_hot_ru, st_o_hot_en, hot_subprocs, len(post_subprocs)))

# v1.3.3 Critic [N1]: panel_dict() keys _LANG_CACHE by file stat signature (immediate pickup on locale file update)
_lang_ru_p = srv.LANG_DIR / "ru.json"
if _lang_ru_p.is_file():
    _orig_ru_bytes = _lang_ru_p.read_bytes()
    try:
        srv._set_request_lang("ru")
        _c1, _d1 = srv.panel_dict()
        _patched = json.loads(_orig_ru_bytes.decode("utf-8"))
        _patched["__w1_n1_probe"] = "fresh_n1"
        _lang_ru_p.write_text(json.dumps(_patched, ensure_ascii=False), encoding="utf-8")
        _c2, _d2 = srv.panel_dict()
        check("v1.3.3 [N1]: panel_dict() reloads locale immediately when ru.json stat_sig changes",
              _c1 == "ru" and _c2 == "ru" and _d2.get("__w1_n1_probe") == "fresh_n1",
              (_c1, _c2, _d2.get("__w1_n1_probe")))
    finally:
        _lang_ru_p.write_bytes(_orig_ru_bytes)
        srv._clear_request_lang()
        srv.invalidate_html_cache()

# v1.3.3 Wave 1: idle HTTP/1.1 keep-alive connection closes cleanly after KEEPALIVE_IDLE_TIMEOUT
_orig_ka_idle = srv.KEEPALIVE_IDLE_TIMEOUT
srv.KEEPALIVE_IDLE_TIMEOUT = 0.25
try:
    c_idle = _httpclient.HTTPConnection("127.0.0.1", local_port, timeout=5)
    c_idle.request("GET", "/api/auth/methods")
    r_id1 = c_idle.getresponse(); _ = r_id1.read()
    time.sleep(0.45)
    idle_closed = False
    try:
        # Server should have closed the idle socket cleanly
        c_idle.sock.settimeout(1.0)
        peek = c_idle.sock.recv(1)
        idle_closed = (peek == b"")
    except OSError:
        idle_closed = True
    finally:
        c_idle.close()
    check("v1.3.3 W1: idle HTTP/1.1 keep-alive socket closes cleanly after KEEPALIVE_IDLE_TIMEOUT",
          r_id1.status == 200 and idle_closed, (r_id1.status, idle_closed))
finally:
    srv.KEEPALIVE_IDLE_TIMEOUT = _orig_ka_idle

# Origin CSRF check: evil Origin rejected with 403 on POST endpoints
st_csrf1, _, _ = http_req(
    local_base,
    "/api/auth/logout",
    method="POST",
    headers={"Origin": "https://evil.example"},
)
st_csrf2, _, _ = http_req(
    local_base,
    "/api/appearance",
    method="POST",
    headers={"X-GoDNS-Admin": "1", "Origin": "https://evil.example"},
    body={"theme": "dark"},
)
check("Wave2: cross-origin POST rejected with 403 by Origin CSRF guard",
      st_csrf1 == 403 and st_csrf2 == 403, (st_csrf1, st_csrf2))

# PublicTLSServer emits Strict-Transport-Security ONLY on verified non-self-signed domain Host,
# and NEVER on an IP literal Host (v1.3.0 S2 HSTS Iron Rule).
st_hsts, _, hdrs_hsts = http_req(
    pub_base,
    f"/{new_panel_path}/api/auth/methods",
    headers={"Host": f"dns.example.org:{pub_port}"},
    tls=True,
)
hsts_val = hdrs_hsts.get("Strict-Transport-Security") or hdrs_hsts.get("strict-transport-security") or ""
check("Wave2/v1.3.0: PublicTLSServer emits Strict-Transport-Security on verified CA-signed domain Host",
      st_hsts == 200 and "max-age=" in hsts_val, (st_hsts, hsts_val))

st_hsts_ip, _, hdrs_hsts_ip = http_req(pub_base, f"/{new_panel_path}/api/auth/methods", tls=True)
hsts_ip_val = hdrs_hsts_ip.get("Strict-Transport-Security") or hdrs_hsts_ip.get("strict-transport-security") or ""
check("v1.3.0 S2: PublicTLSServer omits Strict-Transport-Security on IP literal Host (127.0.0.1)",
      st_hsts_ip == 200 and hsts_ip_val == "", (st_hsts_ip, hsts_ip_val))

stalled_sock = _sock.create_connection(("127.0.0.1", pub_port), timeout=5)
try:
    t0 = time.monotonic()
    st_conc, _, _ = http_req(pub_base, f"/{new_panel_path}/api/auth/methods", tls=True)
    dt_conc = time.monotonic() - t0
    check("Wave2: stalled raw TCP socket on PublicTLSServer does NOT block concurrent TLS requests",
          st_conc == 200 and dt_conc < 2.0, (st_conc, round(dt_conc, 3)))
finally:
    stalled_sock.close()

# HeroUI Login page exposes theme/lang toggles and Wave 2 i18n strings
st_lp, body_lp, _ = http_req(pub_base, f"/{new_panel_path}/", tls=True)
check("Wave2: HeroUI Login page renders goDNS pro branding, theme & language toggles, and valid HTML",
      st_lp == 200 and "goDNS pro" in body_lp and 'id="thBtn"' in body_lp
      and 'id="lgRu"' in body_lp and 'id="lgEn"' in body_lp and "{{" not in body_lp,
      st_lp)

# ── 14. Wave 3: X-GoDNS-Lang isolation, importmap + immutable ?v=, warmup & WCAG ─
check("Wave3: Dark blue accent in _LOGIN_ACCENTS uses dark foreground (WCAG >= 4.6:1)",
      "0.14" in srv._LOGIN_ACCENTS["dark"]["blue"][1], srv._LOGIN_ACCENTS["dark"]["blue"])
check("Wave3: Login HTML applies localStorage custom accent/radius and localizes theme aria-label",
      'data-i18n-aria="theme"' in body_lp and "--accent-dark" in body_lp and "ls.radius" in body_lp,
      body_lp[:200])

# X-GoDNS-Lang per-request isolation on /api/overview & /api/upstreams (no RU/EN cross-talk!)
srv._catalog_invalidate()
st_ov_en, b_ov_en, _ = http_req(local_base, "/api/overview", headers={"X-GoDNS-Lang": "en"})
st_ov_ru, b_ov_ru, _ = http_req(local_base, "/api/overview", headers={"X-GoDNS-Lang": "ru"})
ov_en = json.loads(b_ov_en)["data"]
ov_ru = json.loads(b_ov_ru)["data"]
check("Wave3: X-GoDNS-Lang switches /api/overview policy_label cleanly between EN and RU",
      st_ov_en == 200 and st_ov_ru == 200
      and ov_en["policy_label"] in ("Round-robin", "Fastest")
      and ov_ru["policy_label"] in ("По кругу", "Самый быстрый")
      and srv.panel_lang() == srv.server_default_lang(),
      (ov_en.get("policy_label"), ov_ru.get("policy_label")))

# Per-language catalog caching + GODNS_LANG forwarding to bridge.sh
st_up_en, b_up_en, _ = http_req(local_base, "/api/upstreams", headers={"X-GoDNS-Lang": "en"})
st_up_ru, b_up_ru, _ = http_req(local_base, "/api/upstreams", headers={"X-GoDNS-Lang": "ru"})
cat_en = json.loads(b_up_en)["data"]["catalog"]
cat_ru = json.loads(b_up_ru)["data"]["catalog"]
check("Wave3: X-GoDNS-Lang passes GODNS_LANG to bridge.sh and caches EN/RU catalogs separately",
      st_up_en == 200 and st_up_ru == 200
      and bool(cat_en) and bool(cat_ru)
      and "en" in srv._CATALOG_BY_LANG and "ru" in srv._CATALOG_BY_LANG
      and all("глобальный" not in (item.get("region") or "").lower() for item in cat_en),
      (cat_en[0] if cat_en else None, cat_ru[0] if cat_ru else None))

# Versioned <script type="importmap"> + <link rel="modulepreload"> + immutable ?v= Cache-Control
(work / "static" / "styles.css").write_bytes(w2_css_body)
(work / "static" / "app.js").write_bytes(b"export const appWave3 = 1;\n" * 60)
(work / "static" / "ui.js").write_bytes(b"export const uiWave4 = 1;\n" * 40)
inj_w3 = srv.inject_lang(real_index_bytes).decode("utf-8")
w2_css_ver = srv._static_entry(work / "static" / "wave2_test.css")["ver"]
check("Wave3/4: inject_lang emits <script type=\"importmap\"> + modulepreload links + versioned styles.css?v= & app.js?v=",
      '<script type="importmap">' in inj_w3
      and '"./app.js": "./app.js?v=' in inj_w3
      and '<link rel="modulepreload" href="./app.js?v=' in inj_w3
      and '<link rel="modulepreload" href="./ui.js?v=' in inj_w3
      and 'href="./styles.css?v=' in inj_w3
      and 'src="./app.js?v=' in inj_w3
      and inj_w3.index('<script type="importmap">') < inj_w3.index('<script type="module"'),
      inj_w3[:520])

# Wave 4: /api/logs/status short 2s per-language cache + invalidation
srv.invalidate_logs_status_cache()
st_ls1, b_ls1, _ = http_req(local_base, "/api/logs/status", headers={"X-GoDNS-Lang": "en"})
st_ls2, b_ls2, _ = http_req(local_base, "/api/logs/status", headers={"X-GoDNS-Lang": "en"})
check("Wave4: GET /api/logs/status populates short language-keyed cache and serves cached payload",
      st_ls1 == 200 and st_ls2 == 200 and "en" in srv._LOGS_STATUS_CACHE and b_ls1 == b_ls2,
      (st_ls1, st_ls2, list(srv._LOGS_STATUS_CACHE.keys())))
srv.invalidate_all_runtime_caches()
check("Wave4: invalidate_all_runtime_caches clears _LOGS_STATUS_CACHE",
      len(srv._LOGS_STATUS_CACHE) == 0, len(srv._LOGS_STATUS_CACHE))

st_imm, _, h_imm = http_req(local_base, f"/wave2_test.css?v={w2_css_ver}")
st_mis, _, h_mis = http_req(local_base, "/wave2_test.css?v=deadbeef0000")
cc_imm = h_imm.get("Cache-Control") or h_imm.get("cache-control") or ""
cc_mis = h_mis.get("Cache-Control") or h_mis.get("cache-control") or ""
check("Wave3: matching ?v= static asset serves immutable max-age=86400; mismatched ?v= falls back to no-cache",
      st_imm == 200 and "immutable" in cc_imm and "max-age=86400" in cc_imm
      and st_mis == 200 and "no-cache" in cc_mis and "immutable" not in cc_mis,
      (cc_imm, cc_mis))

# Startup / post-invalidation warmup helper populates overview & snippets caches
srv.invalidate_all_runtime_caches()
srv._catalog_invalidate()
srv.warm_runtime_caches()
check("Wave3: warm_runtime_caches() pre-populates catalog and snippets caches cleanly",
      srv._CATALOG_AT > 0.0 and len(srv._SNIPPETS_CACHE) >= 1,
      (srv._CATALOG_AT, len(srv._SNIPPETS_CACHE)))

local_srv.shutdown()
pub_srv.shutdown()

if failures:
    print("V11 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYV11
then
    ok "v1.1.0 server.py + bridge.sh end-to-end contract passed"
else
    bad "v1.1.0 server.py + bridge.sh contract failed (see details above)"
fi

echo ""
echo "== 5. lib/webui.sh v1.1.0: pending/auto password, reset, login, toggles & access screen =="

B11="$WORK/b11"
mkdir -p "$B11/etc/webui" "$B11/opt" "$B11/web" "$B11/systemd" "$B11/le/live/panel.example.org"
cat > "$B11/opt/config.json" <<'EOF'
{"doh_port": "443", "dot_port": "853", "doh_path": "RootPath1234"}
EOF
cat > "$B11/sshd_config" <<'EOF'
Port 2200
EOF

GODNS_ETC="$B11/etc"
GODNS_DIR="$B11/opt"
GODNS_CONFIG="$B11/opt/config.json"
GODNS_WEBUI_DIR="$B11/web"
GODNS_WEBUI_TOKEN_DIR="$B11/etc/webui"
GODNS_WEBUI_TOKEN_FILE="$B11/etc/webui/token"
GODNS_WEB_PASSWORD_FILE="$B11/etc/webui/password.json"
GODNS_WEB_BOT_ENV="$B11/etc/bot.env"
GODNS_SSHD_CONFIG="$B11/sshd_config"
GODNS_WEBUI_UNIT_DIR="$B11/systemd"
LE_ROOT="$B11/le"
export GODNS_ETC GODNS_DIR GODNS_CONFIG GODNS_WEBUI_DIR GODNS_WEBUI_TOKEN_DIR
export GODNS_WEBUI_TOKEN_FILE GODNS_WEB_PASSWORD_FILE GODNS_WEB_BOT_ENV
export GODNS_SSHD_CONFIG GODNS_WEBUI_UNIT_DIR LE_ROOT

godns_fw_open()  { printf 'fw_open %s %s\n' "$1" "${2:-}" >> "$SYS_CALLS"; return 0; }
godns_fw_close() { printf 'fw_close %s %s\n' "$1" "${2:-}" >> "$SYS_CALLS"; return 0; }

# 1) Install WITHOUT domain/cert -> webui_password_pending=yes, no password.json yet
: > "$SYS_CALLS"
if webui_install >/dev/null 2>&1; then ok "webui_install succeeds without domain/cert"; else bad "webui_install without cert"; fi
if [ "$(config_get webui_password_pending "")" = "yes" ] && [ ! -f "$GODNS_WEB_PASSWORD_FILE" ]; then
    ok "webui_install without cert marks webui_password_pending=yes"
else
    bad "expected webui_password_pending=yes and no password.json yet"
fi
if [ "$(config_get webui_trust_tunnel "")" = "yes" ] && [ "$(config_get webui_public_enabled "")" = "yes" ]; then
    ok "webui_install defaults webui_public_enabled=yes and webui_trust_tunnel=yes"
else
    bad "webui_install access defaults"
fi
if [ -n "$(config_get webui_app_fingerprint "")" ]; then
    ok "Wave2: webui_install writes webui_app_fingerprint to config.json"
else
    bad "Wave2: webui_install left webui_app_fingerprint empty"
fi
mkdir -p "$GODNS_WEBUI_DIR/static"
printf 'stale\n' > "$GODNS_WEBUI_DIR/static/stale_orphan_wave2.js"
if webui_sync_app >/dev/null 2>&1 && [ -e "$GODNS_WEBUI_DIR/static/stale_orphan_wave2.js" ]; then
    ok "Wave2: webui_sync_app is a fast no-op when webui_app_fingerprint already matches"
else
    bad "Wave2: webui_sync_app unexpectedly re-synced when fingerprint already matched"
fi
config_set webui_app_fingerprint "stale-fingerprint-for-test"
if webui_sync_app >/dev/null 2>&1 && [ ! -e "$GODNS_WEBUI_DIR/static/stale_orphan_wave2.js" ]; then
    ok "Wave2: webui_sync_app atomically prunes stale static assets on fingerprint change"
else
    bad "Wave2: webui_sync_app left stale_orphan_wave2.js behind"
fi
# Wave4 Catch C1: when config.json has NO webui_port and NO webui_local_port, webui_sync_app must NOT restart godns-web
_w4_saved_pub=$(config_get webui_port "")
_w4_saved_loc=$(config_get webui_local_port "")
config_set webui_port ""
config_set webui_local_port ""
config_set webui_app_fingerprint "stale-fp-no-ports"
: > "$SYS_CALLS"
if webui_sync_app >/dev/null 2>&1 && ! grep -q "restart" "$SYS_CALLS"; then
    ok "Wave4: webui_sync_app skips systemctl restart when webui_port & webui_local_port are unset"
else
    bad "Wave4: webui_sync_app restarted godns-web without configured ports: $(cat "$SYS_CALLS")"
fi
config_set webui_port "$_w4_saved_pub"
config_set webui_local_port "$_w4_saved_loc"

# 2) Add domain + cert and trigger webui_issue_pending_password -> auto-issues admin + 20-char password ONCE
cp "$V11_WORK/le/live/dns.example.org/fullchain.pem" "$B11/le/live/panel.example.org/fullchain.pem"
cp "$V11_WORK/le/live/dns.example.org/privkey.pem" "$B11/le/live/panel.example.org/privkey.pem"
config_set domain "panel.example.org"
config_set cert_path "$B11/le/live/panel.example.org/fullchain.pem"
config_set key_path "$B11/le/live/panel.example.org/privkey.pem"

WEBUI_LAST_GENERATED_PASSWORD=""
if webui_issue_pending_password >/dev/null 2>&1; then ok "webui_issue_pending_password issued pending password"; else bad "webui_issue_pending_password"; fi
GEN1="$WEBUI_LAST_GENERATED_PASSWORD"
if [ "${#GEN1}" -eq 20 ] && [ -s "$GODNS_WEB_PASSWORD_FILE" ] && [ "$(config_get webui_password_pending "")" = "no" ]; then
    ok "issued 20-char password, wrote password.json, cleared webui_password_pending=no"
else
    bad "pending password state: len=${#GEN1} pending=$(config_get webui_password_pending "")"
fi
HASH1=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["hash"])' "$GODNS_WEB_PASSWORD_FILE")

# 3) Reinstall MUST preserve existing password.json untouched
if webui_install >/dev/null 2>&1; then ok "reinstall over existing password.json succeeds"; else bad "reinstall webui_install"; fi
HASH2=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["hash"])' "$GODNS_WEB_PASSWORD_FILE")
if [ "$HASH1" = "$HASH2" ]; then ok "reinstall preserves existing password.json hash"; else bad "reinstall overwrote password.json!"; fi

# 4) webui_set_login updates login while keeping password hash valid; negative login rejected
if webui_set_login "bad login!" >/dev/null 2>&1; then bad "webui_set_login accepted invalid login"; else ok "NEGATIVE: webui_set_login rejects invalid login"; fi
if webui_set_login "ops.admin" >/dev/null 2>&1; then ok "webui_set_login updates login to ops.admin"; else bad "webui_set_login ops.admin"; fi
VERIFY_LOGIN=$(GODNS_WEB_PASSWORD_FILE="$GODNS_WEB_PASSWORD_FILE" python3 - "$REPO" "$GEN1" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("s", sys.argv[1] + "/godns-web/server.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
print("OK" if m.password_verify("ops.admin", sys.argv[2]) and not m.password_verify("admin", sys.argv[2]) else "FAIL")
PY
)
if [ "$VERIFY_LOGIN" = "OK" ]; then ok "password hash still verifies under new login ops.admin"; else bad "password_verify after webui_set_login: $VERIFY_LOGIN"; fi

# 5) webui_reset_password rotates hash and keeps login ops.admin
if webui_reset_password >/dev/null 2>&1; then ok "webui_reset_password rotates password"; else bad "webui_reset_password"; fi
HASH3=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["hash"])' "$GODNS_WEB_PASSWORD_FILE")
if [ "$HASH3" != "$HASH2" ] && [ "${#WEBUI_LAST_GENERATED_PASSWORD}" -eq 20 ]; then
    ok "webui_reset_password wrote new scrypt hash"
else
    bad "webui_reset_password did not rotate hash"
fi

# 6) webui_toggle_public, webui_toggle_trust_tunnel, and webui_show_access screen
if webui_toggle_public "no" >/dev/null 2>&1 && [ "$(config_get webui_public_enabled "")" = "no" ]; then
    ok "webui_toggle_public disables public HTTPS panel"
else
    bad "webui_toggle_public no"
fi
if webui_toggle_public "yes" >/dev/null 2>&1 && [ "$(config_get webui_public_enabled "")" = "yes" ]; then
    ok "webui_toggle_public re-enables public HTTPS panel"
else
    bad "webui_toggle_public yes"
fi
if webui_toggle_trust_tunnel "no" >/dev/null 2>&1 && [ "$(config_get webui_trust_tunnel "")" = "no" ]; then
    ok "webui_toggle_trust_tunnel disables tokenless tunnel trust"
else
    bad "webui_toggle_trust_tunnel no"
fi

WEBUI_LAST_GENERATED_PASSWORD=""
ACCESS_OUT=$(webui_show_access 2>&1)
if printf '%s' "$ACCESS_OUT" | grep -q "https://panel.example.org:" \
   && printf '%s' "$ACCESS_OUT" | grep -q "ops.admin" \
   && printf '%s' "$ACCESS_OUT" | grep -q "ssh -p 2200 -L "; then
    ok "webui_show_access renders HTTPS domain URL, ops.admin login, and ssh -p 2200 tunnel command"
else
    bad "webui_show_access output missing expected sections: $ACCESS_OUT"
fi

# 7) Structural argv guard on bridge.sh for v1.1.0 secrets/URLs/rules
BRIDGE_ARGV_BAD=""
if grep -vE '^[[:space:]]*#' "$REPO/godns-web/bridge.sh" | grep -qE 'webui_user_add[[:space:]].*\$\{4'; then
    BRIDGE_ARGV_BAD="${BRIDGE_ARGV_BAD}user_add_4th_arg; "
fi
if grep -vE '^[[:space:]]*#' "$REPO/godns-web/bridge.sh" | grep -qE 'webui_user_rotate[[:space:]].*\$\{2'; then
    BRIDGE_ARGV_BAD="${BRIDGE_ARGV_BAD}user_rotate_2nd_arg; "
fi
if grep -vE '^[[:space:]]*#' "$REPO/godns-web/bridge.sh" | grep -qE 'webui_filters_source_add[[:space:]].*\$\{3'; then
    BRIDGE_ARGV_BAD="${BRIDGE_ARGV_BAD}filters_source_add_3rd_arg; "
fi
if grep -vE '^[[:space:]]*#' "$REPO/godns-web/bridge.sh" | grep -qE 'webui_filters_custom_set[[:space:]]+"\$'; then
    BRIDGE_ARGV_BAD="${BRIDGE_ARGV_BAD}filters_custom_set_arg; "
fi
if [ -z "$BRIDGE_ARGV_BAD" ]; then
    ok "bridge.sh structural guard: zero secrets/URLs/rules in argv for users & filters"
else
    bad "bridge.sh argv guard failed: $BRIDGE_ARGV_BAD"
fi

# 8) UI-BUG-0: webui_install & webui_sync_app ensure qrencode when missing
QR_HOOK_LOG="$WORK/qr_hook_calls.log"
: > "$QR_HOOK_LOG"
if (
    GODNS_QR_TEST_ENSURE=1
    export GODNS_QR_TEST_ENSURE
    command() {
        if [ "${1:-}" = "-v" ] && [ "${2:-}" = "qrencode" ]; then
            return 1
        fi
        builtin command "$@"
    }
    apt_q() { printf 'apt_q %s\n' "$*" >> "$QR_HOOK_LOG"; return 0; }
    webui_sync_app >/dev/null 2>&1
); then
    if grep -q "apt_q install --no-install-recommends qrencode" "$QR_HOOK_LOG"; then
        ok "UI-BUG-0: webui_sync_app invokes godns_qr_ensure / apt_q when qrencode is absent"
    else
        bad "UI-BUG-0: webui_sync_app did not attempt qrencode install: $(cat "$QR_HOOK_LOG")"
    fi
else
    bad "UI-BUG-0: webui_sync_app subshell failed"
fi

# 9) UI-BUG-CRITICAL-1: U.btn({ dis: true }) attaches click listener and fires once enabled
if command -v node >/dev/null 2>&1; then
    BTN_RES=$(node --input-type=module - "$REPO/godns-web/static/ui.js" <<'NODE'
import { pathToFileURL } from 'node:url';

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag || '').toUpperCase();
    this.attributes = {};
    this.listeners = {};
    this.children = [];
    this.className = '';
    this.textContent = '';
    this._innerHTML = '';
    this.disabled = false;
    this.style = { setProperty() {} };
    this.classList = { toggle() {}, add() {}, remove() {} };
  }
  set innerHTML(v) { this._innerHTML = v; }
  get innerHTML() { return this._innerHTML; }
  get content() { return { firstElementChild: new FakeNode('svg') }; }
  setAttribute(k, v) {
    this.attributes[k] = v;
    if (k === 'disabled') this.disabled = true;
  }
  addEventListener(ev, fn) {
    (this.listeners[ev] ||= []).push(fn);
  }
  append(...items) { this.children.push(...items); }
  click() {
    if (this.disabled) return;
    for (const fn of (this.listeners.click || [])) {
      fn({ stopPropagation() {} });
    }
  }
}

globalThis.document = {
  documentElement: { dataset: { device: 'desktop', theme: 'light' } },
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (txt) => String(txt),
  getElementById: () => new FakeNode('div'),
};
globalThis.window = { __GODNS_LANG__: 'ru', __GODNS_I18N__: {} };

const uiUrl = pathToFileURL(process.argv[2]).href;
const { U } = await import(uiUrl);

let clicks = 0;
const btn = U.btn('Confirm', 'danger', () => { clicks += 1; }, { md: true, dis: true });
btn.click(); // disabled -> must not fire
const whileDisabled = clicks;
btn.disabled = false;
btn.click(); // enabled -> MUST fire!

// Wave5: U.sw locks disabled while async flip Promise is in flight, preventing duplicate clicks
let swCalls = 0;
let releaseSw;
const sw = U.sw('Toggle', '', false, () => new Promise((r) => { swCalls += 1; releaseSw = r; }));
sw.click();
const lockedDuringFlight = sw.disabled === true;
sw.click(); // must be ignored while in flight
const singleFlightCalls = swCalls;
await new Promise((r) => setTimeout(r, 0));
releaseSw();
await new Promise((r) => setTimeout(r, 0));
const unlockedAfterFlight = sw.disabled === false;

console.log(
  whileDisabled === 0 && clicks === 1 && lockedDuringFlight && singleFlightCalls === 1 && unlockedAfterFlight
    ? 'OK'
    : `FAIL:${whileDisabled}:${clicks}:${lockedDuringFlight}:${singleFlightCalls}:${unlockedAfterFlight}`,
);
NODE
    )
    if [ "$BTN_RES" = "OK" ]; then
        ok "UI-BUG-CRITICAL-1: U.btn({ dis: true }) blocks disabled click and fires once enabled"
    else
        bad "UI-BUG-CRITICAL-1: U.btn click dispatch check failed ($BTN_RES)"
    fi

    # 10) Frontend regressions: network.js ip_busy/wildcard_busy, overview.js w1d.count, settings.js S.boot.via_tunnel, logs.js lat_ms
    FE_RES=$(node --input-type=module - "$REPO/godns-web/static" <<'NODE_FE'
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const staticDir = process.argv[2];
const netSrc = fs.readFileSync(path.join(staticDir, 'pages/network.js'), 'utf8');
const ovSrc = fs.readFileSync(path.join(staticDir, 'pages/overview.js'), 'utf8');
const setSrc = fs.readFileSync(path.join(staticDir, 'pages/settings.js'), 'utf8');
const logSrc = fs.readFileSync(path.join(staticDir, 'pages/logs.js'), 'utf8');
const upSrc = fs.readFileSync(path.join(staticDir, 'pages/upstreams.js'), 'utf8');
const usrSrc = fs.readFileSync(path.join(staticDir, 'pages/users.js'), 'utf8');
const fltSrc = fs.readFileSync(path.join(staticDir, 'pages/filters.js'), 'utf8');
const apiSrc = fs.readFileSync(path.join(staticDir, 'api.js'), 'utf8');
const appSrc = fs.readFileSync(path.join(staticDir, 'app.js'), 'utf8');
const lookSrc = fs.readFileSync(path.join(staticDir, 'appearance.js'), 'utf8');
const cssSrc = fs.readFileSync(path.join(staticDir, 'styles.css'), 'utf8');

const checks = [
  ['network_isPortBusy', netSrc.includes("p.state !== 'free' && p.state !== 'self' && p.state !== 'ours'") && netSrc.includes("p.state === 'wildcard_busy'")],
  ['network_qps_100k', netSrc.includes('numVal > 100000') && netSrc.includes(': 200')],
  ['overview_w1d_count', ovSrc.includes('w1d.count') && !ovSrc.includes('w1d.queries')],
  ['overview_lazy_users', !ovSrc.includes("import { openConnectDrawer } from './users.js'") && ovSrc.includes("import('./users.js')")],
  ['overview_mid_1150_stack', ovSrc.includes("min: '440px'")],
  ['settings_via_tunnel', setSrc.includes('Boolean(S.boot && S.boot.via_tunnel)') && !setSrc.includes('isLoopbackHost')],
  ['settings_lang_maxw', setSrc.includes('gx-set-langwrap') && /\.gx-set-langwrap\s*\{[^}]*max-width:\s*360px/.test(cssSrc)],
  ['logs_lat_dash', logSrc.includes("item.lat_ms && item.lat_ms !== '—'") && logSrc.includes("t('ui_ups_ms', item.lat_ms)") && logSrc.includes("formatQueryAge") && logSrc.includes("id: 'logFilterInput'") && !logSrc.includes("U.chip('Auto 5s'")],
  ['upstreams_measure_del', upSrc.includes('delete measureMap[row.id]') && upSrc.includes("res.state === 'failed'") && upSrc.includes('addBtnLabel.textContent') && !upSrc.includes('addBtnNode.lastChild') && upSrc.includes('syncUpsSavebar') && upSrc.includes('removeUpsSavebar') && upSrc.includes("class: 'gx-savebar'")],
  ['filters_add_failed_guard', fltSrc.includes("if (res && res.state === 'failed')") && fltSrc.includes('normalizeDomainInput') && fltSrc.includes('localizeFilterReason') && fltSrc.includes('ui_flt_unsaved_chip') && fltSrc.includes("class: 'gx-quick'") && fltSrc.includes("s.id === 'custom'") && fltSrc.includes('::1|::0|::')],
  ['users_cols_rebalanced', usrSrc.includes("minW: '846px'") && usrSrc.includes('minmax(122px, 0.72fr)') && usrSrc.includes('208px') && usrSrc.includes('compact: true') && usrSrc.includes('ui_usr_btn_connect_qr') && !usrSrc.includes('ui_usr_btn_qr_short') && usrSrc.includes("id: 'usrSearchInput'")],
  ['network_quick_and_enter', netSrc.includes("class: 'gx-quick'") && netSrc.includes("class: 'gx-savebar'") && netSrc.includes('onEnter: () => savePorts()') && netSrc.includes('onEnter: () => saveQps()') && netSrc.includes("min: '440px'")],
  ['api_lang_header', apiSrc.includes("'X-GoDNS-Lang': getLang()")],
  ['app_lazy_and_focus', appSrc.includes("PAGE_LOADERS") && appSrc.includes("window.addEventListener('load'") && appSrc.includes("captureInputFocus") && appSrc.includes("restoreInputFocus") && appSrc.includes("hasEditingFocus")],
  ['ui_mid_desktop_680', fs.readFileSync(path.join(staticDir, 'ui.js'), 'utf8').includes('minWNum >= 680')],
  ['appearance_dark_blue_aa', lookSrc.includes("blue: ['oklch(0.68 0.175 253.83)', FG_INK]") && lookSrc.includes("applyHueLive") && lookSrc.includes("applyRadLive")],
  ['styles_toolbar_and_tabular', cssSrc.includes('.gx-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; flex: 1 1 auto; min-width: 0; }') && cssSrc.includes('.gx-tile__v--big { font-size: 20px; line-height: 26px; }') && cssSrc.includes('.gx-seg > button { position: relative; display: inline-flex; align-items: center; justify-content: center; gap: 6px; height: 32px; padding: 0 12px; border: 0; border-radius: var(--r-btn); background: transparent; color: var(--muted); font: 500 13px/1.2 var(--font); font-variant-numeric: tabular-nums;')],
];
const failed = checks.filter(([, pass]) => !pass).map(([name]) => name);
console.log(failed.length === 0 ? 'OK' : `FAIL:${failed.join(',')}`);
NODE_FE
    )
    if [ "$FE_RES" = "OK" ]; then
        ok "Frontend JS regressions: network.js ip_busy/wildcard_busy & 100k QPS, overview.js w1d.count, settings.js S.boot.via_tunnel, logs.js, upstreams.js"
    else
        bad "Frontend JS regression check failed ($FE_RES)"
    fi
fi

# 11) B-01 / COEX-01 / LIVE-01: webui_remove closes ONLY scoped UFW rule when bind_ip is concrete
FW_RM_LOG="$WORK/webui_rm_fw.log"
: > "$FW_RM_LOG"
if (
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 "none"
    config_set webui_bind_ip ""
    config_set webui_port "9445"
    config_set webui_fw_v4 "203.0.113.20"
    config_set webui_fw_v6 "none"
    godns_fw_close() { printf 'fw_close:%s:%s\n' "${1:-}" "${2:-GLOBAL}" >> "$FW_RM_LOG"; return 0; }
    webui_remove >/dev/null 2>&1
); then
    if grep -qx "fw_close:9445:203.0.113.20" "$FW_RM_LOG" && ! grep -qx "fw_close:9445:GLOBAL" "$FW_RM_LOG"; then
        ok "B-01/LIVE-01: webui_remove closes scoped (203.0.113.20, 9445) rule and never deletes global 9445 rule"
    else
        bad "B-01/LIVE-01: webui_remove UFW calls wrong: $(tr '\n' ' ' < "$FW_RM_LOG")"
    fi
else
    bad "B-01/LIVE-01: webui_remove subshell failed"
fi

# 12) R2-01, R2-03, R2-04 bash regressions in lib/webui.sh
if (
    owner_dnat=$(GODNS_IPMAP_SS_OUT="" \
                 GODNS_IPMAP_IPT_OUT="-A PREROUTING -d 203.0.113.20/32 -p tcp -m tcp --dport 443 -j DNAT --to-destination 172.18.0.5:8443" \
                 _webui_foreign_port_owner 443 "203.0.113.20" "dnsdist")
    [ "$owner_dnat" = "iptables-dnat" ]
); then
    ok "R2-01: _webui_foreign_port_owner detects iptables DNAT conflict even when ss output is empty"
else
    bad "R2-01: _webui_foreign_port_owner missed iptables DNAT conflict"
fi

if (
    config_set domain "dns.example.org"
    config_set bind_ip "10.10.10.5"
    config_set bind_ip6 "none"
    config_set webui_bind_ip ""
    config_set webui_local_port "8642"
    godns_public_ip() { printf '10.10.10.5'; }
    out_acc=$(GODNS_OFFLINE_TESTS=1 webui_show_access 2>&1)
    printf '%s' "$out_acc" | grep -q 'root@dns.example.org' \
        && ! printf '%s' "$out_acc" | grep -q 'root@10.10.10.5'
); then
    ok "R2-04: webui_show_access uses domain instead of private 1:1 NAT bind_ip 10.10.10.5 in SSH tunnel hint"
else
    bad "R2-04: webui_show_access leaked private 10.10.10.5 in SSH tunnel hint"
fi

if (
    config_set webui_port "9445"
    config_set webui_public_enabled "yes"
    GODNS_IPMAP_ADDR_OUT="2: eth0 inet6 2001:db8::20/64 scope global" \
    GODNS_IPMAP_SS_OUT="" \
    webui_set_bind "none" "2001:db8::20" "" "9445" >/dev/null 2>&1
); then
    bad "R2-03: webui_set_bind allowed IPv6-only doh_port == webui_port self-collision"
else
    ok "R2-03: webui_set_bind rejects IPv6-only doh_port == webui_port self-collision"
fi

# 13) Pre-push v1.0.1 -> v1.2.0 upgrade regression:
# _webui_server_py prefers GODNS_WEBUI_SRC over stale v1.0.1 GODNS_WEBUI_DIR,
# godns_migrate_normalize + webui_sync_app creates password.json via new server.py,
# refreshes godns-web.service with GODNS_WEB_PASSWORD_FILE, calls daemon-reload,
# and sets WEBUI_PASSWORD_JUST_ISSUED="yes".
UPG="$WORK/upg_v101"
mkdir -p "$UPG/etc/webui" "$UPG/opt" "$UPG/web" "$UPG/systemd" \
         "$UPG/le/live/upg.example.org" "$UPG/var/lib/godns" "$UPG/tmpfiles"
cp "$V11_WORK/le/live/dns.example.org/fullchain.pem" "$UPG/le/live/upg.example.org/fullchain.pem"
cp "$V11_WORK/le/live/dns.example.org/privkey.pem" "$UPG/le/live/upg.example.org/privkey.pem"
cat > "$UPG/opt/config.json" <<EOF
{
  "domain": "upg.example.org",
  "cert_path": "${UPG}/le/live/upg.example.org/fullchain.pem",
  "key_path": "${UPG}/le/live/upg.example.org/privkey.pem",
  "doh_port": "443",
  "dot_port": "853",
  "doh_path": "LegacyDoHPath123",
  "webui_port": "9445",
  "webui_local_port": "8642",
  "webui_path": "LegacyPanelPath1",
  "godns_version": "1.0.1"
}
EOF
cat > "$UPG/web/server.py" <<'EOF'
#!/usr/bin/env python3
# MOCK_V101_LEGACY_SERVER_MARKER
import os, sys
marker = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "legacy_server_called.log")
with open(marker, "a", encoding="utf-8") as fh:
    fh.write(" ".join(sys.argv) + "\n")
if "--set-password" in sys.argv:
    sys.exit(99)
sys.exit(98)
EOF
cat > "$UPG/systemd/godns-web.service" <<EOF
[Unit]
Description=goDNS pro web panel
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 ${UPG}/web/server.py
Environment=GODNS_PROGRAM_DIR=${REPO}
Environment=GODNS_CONFIG=${UPG}/opt/config.json
Environment=GODNS_ETC=${UPG}/etc
Restart=on-failure
RestartSec=3
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
UPG_CALLS="$UPG/syscalls.log"
UPG_STATE="$UPG/state.out"
: > "$UPG_CALLS"
: > "$UPG_STATE"
if (
    GODNS_ETC="$UPG/etc"
    GODNS_DIR="$UPG/opt"
    GODNS_CONFIG="$UPG/opt/config.json"
    GODNS_WEBUI_DIR="$UPG/web"
    GODNS_WEBUI_SRC="$REPO/godns-web"
    GODNS_WEBUI_TOKEN_DIR="$UPG/etc/webui"
    GODNS_WEBUI_TOKEN_FILE="$UPG/etc/webui/token"
    GODNS_WEB_PASSWORD_FILE="$UPG/etc/webui/password.json"
    GODNS_WEBUI_UNIT_DIR="$UPG/systemd"
    GODNS_STATS_DIR="$UPG/var/lib/godns"
    GODNS_STATS_TMPFILES="$UPG/tmpfiles/godns-stats.conf"
    LE_ROOT="$UPG/le"
    export GODNS_ETC GODNS_DIR GODNS_CONFIG GODNS_WEBUI_DIR GODNS_WEBUI_SRC
    export GODNS_WEBUI_TOKEN_DIR GODNS_WEBUI_TOKEN_FILE GODNS_WEB_PASSWORD_FILE
    export GODNS_WEBUI_UNIT_DIR GODNS_STATS_DIR GODNS_STATS_TMPFILES LE_ROOT
    systemctl() { printf 'systemctl %s\n' "$*" >> "$UPG_CALLS"; return 0; }
    engine_is_running() { return 1; }
    . "$REPO/lib/update.sh"

    spy_src=$(_webui_server_py)
    spy_fb=$(GODNS_WEBUI_SRC="$UPG/missing-src" _webui_server_py)
    WEBUI_PASSWORD_JUST_ISSUED="no"
    godns_migrate_normalize >/dev/null 2>&1
    webui_sync_app >/dev/null 2>&1
    printf 'spy_src=%s\nspy_fb=%s\njust_issued=%s\npending=%s\n' \
        "$spy_src" "$spy_fb" "${WEBUI_PASSWORD_JUST_ISSUED:-no}" \
        "$(config_get webui_password_pending "")" > "$UPG_STATE"
); then
    upg_spy_src=$(grep '^spy_src=' "$UPG_STATE" | cut -d= -f2-)
    upg_spy_fb=$(grep '^spy_fb=' "$UPG_STATE" | cut -d= -f2-)
    upg_issued=$(grep '^just_issued=' "$UPG_STATE" | cut -d= -f2-)
    upg_pending=$(grep '^pending=' "$UPG_STATE" | cut -d= -f2-)
    if [ "$upg_spy_src" = "$REPO/godns-web/server.py" ] \
       && [ "$upg_spy_fb" = "$UPG/web/server.py" ]; then
        ok "v1.0.1->v1.2.0: _webui_server_py prefers GODNS_WEBUI_SRC and falls back to GODNS_WEBUI_DIR"
    else
        bad "v1.0.1->v1.2.0: _webui_server_py mismatch (src=$upg_spy_src fb=$upg_spy_fb)"
    fi
    if [ ! -s "$UPG/legacy_server_called.log" ] \
       && [ -s "$UPG/etc/webui/password.json" ] \
       && [ "$upg_issued" = "yes" ] \
       && [ "$upg_pending" = "no" ]; then
        ok "v1.0.1->v1.2.0: godns_migrate_normalize + webui_sync_app creates password.json via GODNS_WEBUI_SRC (never invoking mock v1.0.1 server.py) and sets WEBUI_PASSWORD_JUST_ISSUED=yes"
    else
        bad "v1.0.1->v1.2.0: password issue failed (legacy=$(cat "$UPG/legacy_server_called.log" 2>/dev/null) issued=$upg_issued pending=$upg_pending pw=$(ls -l "$UPG/etc/webui/password.json" 2>&1))"
    fi
    if grep -q "Environment=GODNS_WEB_PASSWORD_FILE=${UPG}/etc/webui/password.json" "$UPG/systemd/godns-web.service" \
       && grep -qx "systemctl daemon-reload" "$UPG_CALLS" \
       && grep -qx "systemctl restart godns-web" "$UPG_CALLS" \
       && ! grep -q "MOCK_V101_LEGACY_SERVER_MARKER" "$UPG/web/server.py"; then
        ok "v1.0.1->v1.2.0: webui_sync_app updates godns-web.service with GODNS_WEB_PASSWORD_FILE, calls daemon-reload, replaces server.py, and restarts"
    else
        bad "v1.0.1->v1.2.0: unit/sync mismatch (calls=$(tr '\n' ';' < "$UPG_CALLS"))"
    fi
else
    bad "v1.0.1->v1.2.0: upgrade regression subshell failed"
fi

# 13b) webui_sync_app unit-only drift + pending password issuance when fingerprint already matches
UPG2="$WORK/upg_unit_only"
mkdir -p "$UPG2/etc/webui" "$UPG2/opt" "$UPG2/web" "$UPG2/systemd" \
         "$UPG2/le/live/upg2.example.org"
cp "$V11_WORK/le/live/dns.example.org/fullchain.pem" "$UPG2/le/live/upg2.example.org/fullchain.pem"
cp "$V11_WORK/le/live/dns.example.org/privkey.pem" "$UPG2/le/live/upg2.example.org/privkey.pem"
UPG2_FP="${GODNS_VERSION:-}:$(godns_app_fingerprint "$REPO/godns-web")"
cat > "$UPG2/opt/config.json" <<EOF
{
  "domain": "upg2.example.org",
  "cert_path": "${UPG2}/le/live/upg2.example.org/fullchain.pem",
  "key_path": "${UPG2}/le/live/upg2.example.org/privkey.pem",
  "webui_port": "9446",
  "webui_local_port": "8643",
  "webui_path": "LegacyPanelPath2",
  "webui_password_pending": "yes",
  "webui_app_fingerprint": "${UPG2_FP}"
}
EOF
cat > "$UPG2/systemd/godns-web.service" <<EOF
[Unit]
Description=goDNS pro web panel

[Service]
Type=simple
ExecStart=/usr/bin/python3 ${UPG2}/web/server.py
Environment=GODNS_PROGRAM_DIR=${REPO}
Environment=GODNS_CONFIG=${UPG2}/opt/config.json
Environment=GODNS_ETC=${UPG2}/etc
EOF
UPG2_CALLS="$UPG2/syscalls.log"
UPG2_ISSUED="$UPG2/issued.txt"
: > "$UPG2_CALLS"
if (
    GODNS_ETC="$UPG2/etc"
    GODNS_DIR="$UPG2/opt"
    GODNS_CONFIG="$UPG2/opt/config.json"
    GODNS_WEBUI_DIR="$UPG2/web"
    GODNS_WEBUI_SRC="$REPO/godns-web"
    GODNS_WEBUI_TOKEN_DIR="$UPG2/etc/webui"
    GODNS_WEBUI_TOKEN_FILE="$UPG2/etc/webui/token"
    GODNS_WEB_PASSWORD_FILE="$UPG2/etc/webui/password.json"
    GODNS_WEBUI_UNIT_DIR="$UPG2/systemd"
    LE_ROOT="$UPG2/le"
    export GODNS_ETC GODNS_DIR GODNS_CONFIG GODNS_WEBUI_DIR GODNS_WEBUI_SRC
    export GODNS_WEBUI_TOKEN_DIR GODNS_WEBUI_TOKEN_FILE GODNS_WEB_PASSWORD_FILE
    export GODNS_WEBUI_UNIT_DIR LE_ROOT
    systemctl() { printf 'systemctl %s\n' "$*" >> "$UPG2_CALLS"; return 0; }
    WEBUI_PASSWORD_JUST_ISSUED="no"
    webui_sync_app >/dev/null 2>&1
    printf '%s' "${WEBUI_PASSWORD_JUST_ISSUED:-no}" > "$UPG2_ISSUED"
); then
    if [ -s "$UPG2/etc/webui/password.json" ] \
       && [ "$(cat "$UPG2_ISSUED")" = "yes" ] \
       && grep -q "Environment=GODNS_WEB_PASSWORD_FILE=${UPG2}/etc/webui/password.json" "$UPG2/systemd/godns-web.service" \
       && grep -qx "systemctl daemon-reload" "$UPG2_CALLS" \
       && grep -qx "systemctl restart godns-web" "$UPG2_CALLS"; then
        ok "v1.0.1->v1.2.0: webui_sync_app updates drifted unit and issues pending password even when app fingerprint matches"
    else
        bad "v1.0.1->v1.2.0: unit-only sync failed (issued=$(cat "$UPG2_ISSUED") calls=$(tr '\n' ';' < "$UPG2_CALLS"))"
    fi
else
    bad "v1.0.1->v1.2.0: unit-only sync subshell failed"
fi

# ═══════════════════════════════════════════════════════════════════════
# PART 6 — v1.3.0 Wave 1: SNI Dual-Cert, HSTS Gating, /setup-<secret>/,
#          GitHub Key Store & Detached Self-Update APIs
# ═══════════════════════════════════════════════════════════════════════
echo ""
echo "== 6. v1.3.0 Wave 1: SNI dual-cert, HSTS, /setup-<secret>/, /api/github & /api/update/* =="

W13="$WORK/w13"
mkdir -p "$W13/etc/webui" "$W13/etc/tls/ip/stamp1" "$W13/etc/tls/self" \
         "$W13/opt/web" "$W13/le/live/dom.example.org" "$W13/ca" \
         "$W13/backups" "$W13/run" "$W13/bin" "$W13/static/setup" "$W13/static/lang"
cp -R "$REPO/godns-web/static/." "$W13/static/" 2>/dev/null || true

# Build CA + CA-signed domain cert + CA-signed IP cert + self-signed IP cert + self-signed domain cert
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$W13/ca/ca.key" -out "$W13/ca/ca.crt" \
    -days 365 -subj "/CN=goDNS Wave1 Test CA" >/dev/null 2>&1

openssl req -new -newkey rsa:2048 -nodes \
    -keyout "$W13/le/live/dom.example.org/privkey.pem" -out "$W13/ca/dom.csr" \
    -subj "/CN=dom.example.org" >/dev/null 2>&1
printf 'subjectAltName=DNS:dom.example.org\n' > "$W13/ca/dom.ext"
openssl x509 -req -in "$W13/ca/dom.csr" \
    -CA "$W13/ca/ca.crt" -CAkey "$W13/ca/ca.key" -CAcreateserial \
    -out "$W13/le/live/dom.example.org/fullchain.pem" \
    -days 30 -extfile "$W13/ca/dom.ext" >/dev/null 2>&1

openssl req -new -newkey rsa:2048 -nodes \
    -keyout "$W13/etc/tls/ip/stamp1/privkey.pem" -out "$W13/ca/ip.csr" \
    -subj "/CN=198.51.100.10" >/dev/null 2>&1
printf 'subjectAltName=IP:198.51.100.10\n' > "$W13/ca/ip.ext"
openssl x509 -req -in "$W13/ca/ip.csr" \
    -CA "$W13/ca/ca.crt" -CAkey "$W13/ca/ca.key" -CAcreateserial \
    -out "$W13/etc/tls/ip/stamp1/fullchain.pem" \
    -days 6 -extfile "$W13/ca/ip.ext" >/dev/null 2>&1
ln -sfn stamp1 "$W13/etc/tls/ip/current"
printf '{"staging": false, "ip": "198.51.100.10"}\n' > "$W13/etc/tls/ip/meta.json"

openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$W13/etc/tls/self/privkey.pem" -out "$W13/etc/tls/self/fullchain.pem" \
    -days 365 -subj "/CN=198.51.100.10" \
    -addext "subjectAltName=IP:198.51.100.10" >/dev/null 2>&1

openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$W13/ca/selfdom.key" -out "$W13/ca/selfdom.crt" \
    -days 30 -subj "/CN=dom.example.org" \
    -addext "subjectAltName=DNS:dom.example.org" >/dev/null 2>&1

cat > "$W13/opt/config.json" <<EOF
{
  "domain": "dom.example.org",
  "cert_path": "$W13/le/live/dom.example.org/fullchain.pem",
  "key_path": "$W13/le/live/dom.example.org/privkey.pem",
  "webui_path": "PanelSecretW13x",
  "webui_port": "9445",
  "webui_local_port": "8642",
  "webui_public_enabled": "yes",
  "webui_trust_tunnel": "yes",
  "doh_port": "443",
  "dot_port": "853",
  "dot_enabled": "yes",
  "doh_path": "DoHSecretW13Ab",
  "godns_version": "1.3.0"
}
EOF

# Mock detached updater binary
cat > "$W13/bin/godns-mock" <<EOF
#!/usr/bin/env python3
import json, os, sys, time
st = os.environ.get("GODNS_UPDATE_STATUS_FILE")
marker = "$W13/run/mock_update_called.json"
rec = {"argv": sys.argv[1:], "pid": os.getpid(), "sid": os.getsid(0), "marks": os.environ.get("GODNS_MARKS", "")}
open(marker, "w", encoding="utf-8").write(json.dumps(rec))
if st:
    open(st, "w", encoding="utf-8").write(json.dumps({"state": "done", "step": "finished", "pid": os.getpid(), "to_version": "1.4.0"}))
EOF
chmod +x "$W13/bin/godns-mock"

if GODNS_ETC="$W13/etc" \
   GODNS_DIR="$W13/opt" \
   GODNS_CONFIG="$W13/opt/config.json" \
   GODNS_WEB_DIR="$W13/opt/web" \
   GODNS_WEB_STATIC="$W13/static" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_PROGRAM_DIR="$REPO" \
   GODNS_WEB_TOKEN_FILE="$W13/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$W13/etc/webui/password.json" \
   GODNS_WEB_APPEARANCE_FILE="$W13/etc/webui/appearance.json" \
   GODNS_WEB_BOT_ENV="$W13/etc/bot.env" \
   GODNS_TLS_IP_DIR="$W13/etc/tls/ip" \
   GODNS_TLS_SELF_DIR="$W13/etc/tls/self" \
   GODNS_SETUP_FILE="$W13/etc/setup.json" \
   GODNS_GITHUB_ENV="$W13/etc/github.env" \
   GODNS_INSTALL_SOURCE="$W13/opt/.install-source" \
   GODNS_UPDATE_STATUS_FILE="$W13/run/self-update.json" \
   GODNS_WEB_SESSIONS_FILE="$W13/run/web-sessions.json" \
   GODNS_BACKUP_DIR="$W13/backups" \
   GODNS_BIN="$W13/bin/godns-mock" \
   GODNS_PUBLIC_IPS="198.51.100.10,2001:db8::10" \
   LE_ROOT="$W13/le" \
   python3 - "$REPO" "$W13" <<'PYW13'
import http.client
import http.server
import importlib.util
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

repo, w13 = sys.argv[1], sys.argv[2]
failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"     ok: {name}")
    else:
        print(f"   FAIL: {name} -> {detail}")
        failures.append(name)


# 1) Mock GitHub API + raw server for /api/github & /api/update/check
mock_gh_hits = []


class MockGH(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        pass

    def do_GET(self):
        auth = self.headers.get("Authorization") or ""
        mock_gh_hits.append((self.path, auth))
        if self.path.startswith("/repos/potap1978/go-all/commits/"):
            if self.path.endswith("/commits/main") and auth == "Bearer ghp_testSecretToken1234567890":
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"message":"No commit found for the ref main"}')
                return
            if auth != "Bearer ghp_testSecretToken1234567890":
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"message":"Not Found"}')
                return
            body = json.dumps({"sha": "abcdef1234567890abcdef1234567890abcdef12", "commit": {"committer": {"date": "2026-12-28T10:00:00Z"}}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.endswith("/lib/common.sh"):
            body = b'GODNS_VERSION="1.4.0"\n'
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.endswith("/README.md"):
            body = "### Что нового (1.4.0)\n- Автоматический тест обновления\n- Ускорение панели\n".encode("utf-8")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


gh_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockGH)
gh_port = gh_srv.server_address[1]
threading.Thread(target=gh_srv.serve_forever, daemon=True).start()
os.environ["GODNS_GITHUB_API_BASE"] = f"http://127.0.0.1:{gh_port}"

# Load server.py fresh
spec = importlib.util.spec_from_file_location("godns_web_w13", repo + "/godns-web/server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

pub_srv = srv.PublicTLSServer(("127.0.0.1", 0), srv.WebHandler)
pub_port = pub_srv.server_address[1]
threading.Thread(target=pub_srv.serve_forever, daemon=True).start()

loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
threading.Thread(target=loc_srv.serve_forever, daemon=True).start()


def tls_req(path, *, sni=None, host_hdr=None, method="GET", headers=None, body=None):
    ctx = ssl._create_unverified_context()
    raw_sock = socket.create_connection(("127.0.0.1", pub_port), timeout=5)
    tls_sock = ctx.wrap_socket(raw_sock, server_hostname=sni)
    der = tls_sock.getpeercert(binary_form=True)
    # Parse CN/SAN via openssl x509 on DER
    p = subprocess.run(["openssl", "x509", "-inform", "DER", "-noout", "-subject", "-ext", "subjectAltName"],
                       input=der, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
    cert_txt = p.stdout.decode("utf-8", "ignore")
    conn = http.client.HTTPSConnection("127.0.0.1", pub_port, context=ctx)
    conn.sock = tls_sock
    hdrs = dict(headers or {})
    if host_hdr:
        hdrs["Host"] = host_hdr
    if body is not None and isinstance(body, (dict, list)):
        body = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    r_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    set_cookies = [v for k, v in resp.getheaders() if k.lower() == "set-cookie"]
    conn.close()
    return resp.status, data, r_hdrs, set_cookies, cert_txt


def loc_req(path, *, method="GET", headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=5)
    hdrs = dict(headers or {})
    if body is not None and isinstance(body, (dict, list)):
        body = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    r_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    set_cookies = [v for k, v in resp.getheaders() if k.lower() == "set-cookie"]
    conn.close()
    return resp.status, data, r_hdrs, set_cookies


# ── A. SNI Dual-Cert TLS & Strict HSTS Gating ───────────────────────────
st1, _, h1, _, c1 = tls_req("/PanelSecretW13x/api/auth/methods", sni="dom.example.org", host_hdr=f"dom.example.org:{pub_port}")
check("SNI domain -> serves domain cert AND emits HSTS on CA-signed domain Host",
      st1 == 200 and "dom.example.org" in c1 and "max-age=" in h1.get("strict-transport-security", ""),
      (st1, h1.get("strict-transport-security"), c1[:120]))

st2, _, h2, _, c2 = tls_req("/PanelSecretW13x/api/auth/methods", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
check("SNI None (https://<IP>/) -> switches to ip_ctx, allows public IP Host, emits ZERO HSTS",
      st2 == 200 and "198.51.100.10" in c2 and "strict-transport-security" not in h2,
      (st2, h2.get("strict-transport-security"), c2[:120]))

st2b, _, h2b, _, _ = tls_req("/PanelSecretW13x/api/auth/methods", sni=None, host_hdr=f"[2001:db8::10]:{pub_port}")
check("Public IPv6 literal Host allowed on PublicTLSServer with ZERO HSTS",
      st2b == 200 and "strict-transport-security" not in h2b,
      (st2b, h2b.get("strict-transport-security")))

st_evil, _, _, _, _ = tls_req("/PanelSecretW13x/api/auth/methods", sni=None, host_hdr="evil.example:9445")
check("Unknown foreign Host still rejected with 403", st_evil == 403, st_evil)

# Self-signed domain cert MUST NOT emit HSTS even when Host matches domain
srv.save_config_updates({"cert_path": f"{w13}/ca/selfdom.crt", "key_path": f"{w13}/ca/selfdom.key"})
srv.invalidate_cert_info_cache()
pub_srv.refresh_tls()
st_sd, _, h_sd, _, _ = tls_req("/PanelSecretW13x/api/auth/methods", sni="dom.example.org", host_hdr=f"dom.example.org:{pub_port}")
check("Self-signed domain cert NEVER emits HSTS even on matching domain Host",
      st_sd == 200 and "strict-transport-security" not in h_sd,
      (st_sd, h_sd.get("strict-transport-security")))

# Bare VPS mode (ZERO domain, ONLY self-signed tls/self cert) -> PublicTLSServer starts & serves!
srv.save_config_updates({"domain": "", "cert_path": "", "key_path": ""})
os.unlink(f"{w13}/etc/tls/ip/current")
srv.invalidate_cert_info_cache()
pub_srv.refresh_tls()
spec4_bare, _ = srv._desired_public_specs()
st_bare, _, h_bare, _, c_bare = tls_req("/PanelSecretW13x/api/auth/methods", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
check("Bare VPS (zero domain, only tls/self cert) -> _desired_public_specs active, serves self-signed cert, ZERO HSTS",
      spec4_bare is not None and st_bare == 200 and "198.51.100.10" in c_bare and "strict-transport-security" not in h_bare,
      (spec4_bare, st_bare, h_bare.get("strict-transport-security")))

# Restore CA-signed domain & IP certs for setup tests
os.symlink("stamp1", f"{w13}/etc/tls/ip/current")
srv.save_config_updates({
    "domain": "dom.example.org",
    "cert_path": f"{w13}/le/live/dom.example.org/fullchain.pem",
    "key_path": f"{w13}/le/live/dom.example.org/privkey.pem",
})
srv.invalidate_cert_info_cache()
pub_srv.refresh_tls()

# ── B. CLI --setup-issue, /setup-<secret>/ Isolation & Anti-Preview-Bot ─
p_iss = subprocess.run(
    ["python3", repo + "/godns-web/server.py", "--setup-issue", "--new", "--bind", "--url-host=198.51.100.10", f"--port={pub_port}"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15,
)
check("CLI --setup-issue exits 0 and returns valid JSON with 32-char secret & one-time token",
      p_iss.returncode == 0, (p_iss.returncode, p_iss.stderr))
iss = json.loads(p_iss.stdout)
setup_path = iss["path"].rstrip("/")
setup_tok = iss["token"]
setup_raw = open(f"{w13}/etc/setup.json", encoding="utf-8").read()
setup_mode = oct(os.stat(f"{w13}/etc/setup.json").st_mode & 0o777)
check("setup.json is 0600 and stores ONLY SHA-256 hash of token (never plaintext token)",
      setup_mode == "0o600" and bool(setup_tok) and setup_tok not in setup_raw and len(setup_path) == len("/setup-") + 32,
      (setup_mode, setup_path))

# Wrong secret -> silent 404
st_w, body_w, _, _, _ = tls_req("/setup-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
check("Wrong /setup-<secret>/ returns silent 404", st_w == 404, st_w)

# Panel API under /setup-<secret>/ -> isolated silent 404
st_iso, _, _, _, _ = tls_req(f"{setup_path}/api/overview", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
check("Isolation: /setup-<secret>/api/overview returns silent 404", st_iso == 404, st_iso)

# Preview-bot UA -> silent 404 identical to wrong secret, token UNSPENT & UNBOUND!
for bot_ua in ("TelegramBot (like TwitterBot)", "WhatsApp/2.23.20.0", "Slackbot-LinkExpanding 1.0"):
    st_b, body_b, _, _, _ = tls_req(f"{setup_path}/?t={setup_tok}", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"User-Agent": bot_ua})
    check(f"Preview-bot ({bot_ua.split('/')[0]}) gets identical silent 404 without spending token",
          st_b == 404 and body_b == body_w, (st_b, len(body_b), len(body_w)))

# Real browser GET /setup-<secret>/?t=<tok> -> 200 HeroUI page, strict CSP script-src 'self', token STILL unspent!
st_lp, body_lp, h_lp, _, _ = tls_req(
    f"{setup_path}/?t={setup_tok}",
    sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/125.0"},
)
lp_html = body_lp.decode("utf-8", "ignore")
csp_lp = h_lp.get("content-security-policy", "")
check("Browser GET /setup-<secret>/?t= returns 200 HeroUI page with linkin.js, no-store, noindex, CSP script-src 'self'",
      st_lp == 200 and 'src="linkin.js"' in lp_html and "no-store" in h_lp.get("cache-control", "")
      and "noindex" in h_lp.get("x-robots-tag", "") and "no-referrer" in h_lp.get("referrer-policy", "")
      and "script-src 'self'" in csp_lp and "'unsafe-inline'" not in csp_lp.split("script-src", 1)[1],
      (st_lp, csp_lp, h_lp))

# linkin.js served cleanly under /setup-<secret>/linkin.js
st_js, body_js, _, _, _ = tls_req(f"{setup_path}/linkin.js", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
check("/setup-<secret>/linkin.js served with 200 and ev.isTrusted guard",
      st_js == 200 and b"isTrusted" in body_js, st_js)

# Unauthenticated backup-restore rejected with 401 before body read
st_bk_unauth, _, _, _, _ = tls_req(
    f"{setup_path}/api/setup/step/backup-restore",
    sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1"}, body={"name": "test.tar.gz"},
)
check("Unauthenticated POST /api/setup/step/backup-restore rejected with 401", st_bk_unauth == 401, st_bk_unauth)

# POST /api/setup/link without CSRF -> 403, token still unspent
st_nocsrf, _, _, _, _ = tls_req(
    f"{setup_path}/api/setup/link",
    sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", body={"t": setup_tok},
)
check("POST /api/setup/link without X-GoDNS-Admin rejected with 403", st_nocsrf == 403, st_nocsrf)

# POST /api/setup/link with CSRF -> 200, sets gd_setup cookie scoped to Path=/setup-<secret>/
st_rd, body_rd, _, sc_rd, _ = tls_req(
    f"{setup_path}/api/setup/link",
    sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Sec-Fetch-Site": "same-origin"},
    body={"t": setup_tok},
)
setup_cookie_hdr = next((c for c in sc_rd if c.startswith("gd_setup=")), "")
setup_cookie_kv = setup_cookie_hdr.split(";", 1)[0]
check("POST /api/setup/link redeems token once & sets gd_setup cookie scoped to /setup-<secret>/",
      st_rd == 200 and json.loads(body_rd).get("ok") is True and f"Path={setup_path}/" in setup_cookie_hdr,
      (st_rd, body_rd, setup_cookie_hdr))

# Replay same token -> 410 used
st_rep, body_rep, _, _, _ = tls_req(
    f"{setup_path}/api/setup/link",
    sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1"}, body={"t": setup_tok},
)
check("Replaying used setup token returns 410 link=used",
      st_rep == 410 and json.loads(body_rep).get("link") == "used", (st_rep, body_rep))

# Setup cookie does NOT grant access to main panel API
st_xpan, _, _, _, _ = tls_req(
    "/PanelSecretW13x/api/overview",
    sni="dom.example.org", host_hdr=f"dom.example.org:{pub_port}",
    headers={"Cookie": setup_cookie_kv},
)
check("Setup cookie gd_setup cannot authenticate to panel /<webui_path>/api/overview (401)",
      st_xpan == 401, st_xpan)

# Mint a SECOND unused token before setting password, then verify step/password revokes it & kills old link session!
p_iss2 = subprocess.run(
    ["python3", repo + "/godns-web/server.py", "--setup-issue", "--url-host=198.51.100.10", f"--port={pub_port}"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15,
)
tok2 = json.loads(p_iss2.stdout)["token"]
st_pw, body_pw, _, sc_pw, _ = tls_req(
    f"{setup_path}/api/setup/step/password",
    sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": setup_cookie_kv},
    body={"login": "admin", "password": "StrongSetupPass#2026"},
)
pw_res = json.loads(body_pw)
pw_cookie_kv = next((c.split(";", 1)[0] for c in sc_pw if c.startswith("gd_setup=")), "")
check("POST /api/setup/step/password sets password.json, revokes unused tokens, issues password session",
      st_pw == 200 and pw_res.get("ok") is True and pw_res.get("revoked_tokens", 0) >= 1 and bool(pw_cookie_kv) and pw_cookie_kv != setup_cookie_kv,
      (st_pw, pw_res, sc_pw))

# Old link session is dead (401), unused tok2 is revoked (410 link=revoked)
st_old_s, _, _, _, _ = tls_req(f"{setup_path}/api/setup/state", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": setup_cookie_kv})
st_rev, body_rev, _, _, _ = tls_req(
    f"{setup_path}/api/setup/link", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1"}, body={"t": tok2},
)
check("Old link session invalidated (401) and unused token revoked (410 link=revoked) after password set",
      st_old_s == 401 and st_rev == 410 and json.loads(body_rev).get("link") == "revoked",
      (st_old_s, st_rev, body_rev))

# GET /api/setup/state never leaks secret or token hashes
st_st, body_st, _, _, _ = tls_req(f"{setup_path}/api/setup/state", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": pw_cookie_kv})
st_txt = body_st.decode("utf-8", "ignore")
check("GET /api/setup/state returns sanitized state with zero secret/token leakage",
      st_st == 200 and setup_path[7:] not in st_txt and '"tokens"' not in st_txt, st_st)

# POST /api/setup/dns-check: Cloudflare orange-cloud + valid A record
os.environ["GODNS_SETUP_DNS_FIXTURE"] = json.dumps({
    "cf.example.org": {"a": ["104.16.10.20"], "aaaa": []},
    "ok.example.org": {"a": ["198.51.100.10"], "aaaa": []},
})
st_cf, body_cf, _, _, _ = tls_req(
    f"{setup_path}/api/setup/dns-check", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"domain": "cf.example.org"},
)
st_okd, body_okd, _, _, _ = tls_req(
    f"{setup_path}/api/setup/dns-check", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"domain": "ok.example.org"},
)
check("POST /api/setup/dns-check detects Cloudflare proxy and matching server A record",
      st_cf == 200 and json.loads(body_cf).get("cloudflare_proxied") is True and json.loads(body_cf).get("status") == "cloudflare"
      and st_okd == 200 and json.loads(body_okd).get("points_here") is True and json.loads(body_okd).get("status") == "ok",
      (body_cf, body_okd))

# ── B2. Wave 2 Quick-Setup SPA, Strict CSP, Immutable Assets & New Setup Endpoints ─
st_spa, body_spa, h_spa, _, _ = tls_req(
    f"{setup_path}/", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    headers={"Cookie": pw_cookie_kv},
)
spa_html = body_spa.decode("utf-8", "ignore")
csp_spa = h_spa.get("content-security-policy", "")
m_qsv = re.search(r'href="qs\.css\?v=([0-9a-f]+)"', spa_html)
m_jsv = re.search(r'src="setup\.js\?v=([0-9a-f]+)"', spa_html)
check("Wave 2: GET /setup-<secret>/ serves K-3 SPA with strict CSP (script-src 'self' + style-src 'self', zero unsafe-inline) & ?v= hash",
      st_spa == 200 and "__GODNS_V__" not in spa_html and "__GODNS_LANG__" not in spa_html
      and bool(m_qsv) and bool(m_jsv) and m_qsv.group(1) == m_jsv.group(1)
      and "script-src 'self'" in csp_spa and "style-src 'self'" in csp_spa
      and "'unsafe-inline'" not in csp_spa and "no-store" in h_spa.get("cache-control", ""),
      (st_spa, csp_spa, bool(m_qsv), bool(m_jsv)))

spa_ver = m_qsv.group(1) if m_qsv else ""
st_qcss, b_qcss, h_qcss, _, _ = tls_req(f"{setup_path}/qs.css?v={spa_ver}", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
st_qjs, b_qjs, h_qjs, _, _ = tls_req(f"{setup_path}/setup.js?v={spa_ver}", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
check("Wave 2: /setup-<secret>/qs.css?v= & setup.js?v= serve 200 with immutable cache + ETag",
      st_qcss == 200 and "immutable" in h_qcss.get("cache-control", "") and bool(h_qcss.get("etag"))
      and b"--accent:" in b_qcss
      and st_qjs == 200 and "immutable" in h_qjs.get("cache-control", "") and bool(h_qjs.get("etag"))
      and b"api/setup/step/finish" in b_qjs,
      (st_qcss, h_qcss.get("cache-control"), st_qjs, h_qjs.get("cache-control")))

# v1.3.3 Critic [S1]: _serve_setup_static 304 returns Content-Length: 0, and _send_silent_404 returns Connection: close
st_qs304, b_qs304, h_qs304, _, _ = tls_req(
    f"{setup_path}/qs.css?v={spa_ver}", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    headers={"If-None-Match": h_qcss.get("etag", "")},
)
st_s404, _, h_s404, _, _ = tls_req(
    "/setup-WrongSecret123456/api/setup/link", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1"}, body={"t": "invalid"},
)
check("v1.3.3 [S1]: setup static 304 emits Content-Length: 0 and silent 404 on POST emits Connection: close",
      st_qs304 == 304 and b_qs304 == b"" and h_qs304.get("content-length") == "0"
      and st_s404 == 404 and h_s404.get("connection", "").lower() == "close",
      (st_qs304, h_qs304.get("content-length"), st_s404, h_s404.get("connection")))

# Strict zero-CDN / zero-inline-style hygiene on static/setup/*
setup_js_src = open(repo + "/godns-web/static/setup/setup.js", encoding="utf-8").read()
setup_html_src = open(repo + "/godns-web/static/setup/index.html", encoding="utf-8").read()
setup_css_src = open(repo + "/godns-web/static/setup/qs.css", encoding="utf-8").read()
check("Wave 2: static/setup/* has zero inline style/script, zero .style. DOM writes, zero external CDN URLs",
      "style=" not in setup_html_src and "<style" not in setup_html_src
      and ".style." not in setup_js_src and "style=" not in setup_js_src
      and "fonts.googleapis" not in (setup_html_src + setup_css_src)
      and "cdn.jsdelivr" not in (setup_html_src + setup_css_src + setup_js_src)
      and "unpkg.com" not in (setup_html_src + setup_css_src + setup_js_src),
      "hygiene check failed")

# Unauthenticated calls to new Wave 2 setup endpoints -> 401
st_u_scan, _, _, _, _ = tls_req(f"{setup_path}/api/setup/scan", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
st_u_cert, _, _, _, _ = tls_req(f"{setup_path}/api/setup/certs", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
st_u_ups, _, _, _, _ = tls_req(f"{setup_path}/api/setup/upstreams", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
st_u_prot, _, _, _, _ = tls_req(
    f"{setup_path}/api/setup/step/protection", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1"}, body={"preset": "recommended"},
)
check("Wave 2: unauthenticated /api/setup/{scan,certs,upstreams,step/protection} return 401",
      (st_u_scan, st_u_cert, st_u_ups, st_u_prot) == (401, 401, 401, 401),
      (st_u_scan, st_u_cert, st_u_ups, st_u_prot))

# Authenticated Wave 2 setup endpoints
st_scan, b_scan, _, _, _ = tls_req(f"{setup_path}/api/setup/scan", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": pw_cookie_kv})
st_certs, b_certs, _, _, _ = tls_req(f"{setup_path}/api/setup/certs", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": pw_cookie_kv})
st_ups, b_ups, _, _, _ = tls_req(f"{setup_path}/api/setup/upstreams", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": pw_cookie_kv})
st_prot, b_prot, _, _, _ = tls_req(
    f"{setup_path}/api/setup/step/protection", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"preset": "basic", "schedule": "12h", "qps": 45},
)
st_stg, b_stg, _, _, _ = tls_req(
    f"{setup_path}/api/setup/stage", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"stage": "upstreams"},
)
st_lng, b_lng, _, _, _ = tls_req(
    f"{setup_path}/api/setup/lang", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"lang": "en"},
)
cfg_after_prot = json.loads(open(f"{w13}/opt/config.json", encoding="utf-8").read())
check("Wave 2: authenticated /api/setup/{scan,certs,upstreams,step/protection,stage,lang} succeed & persist config",
      st_scan == 200 and isinstance(json.loads(b_scan).get("ip_map"), dict)
      and st_certs == 200 and isinstance(json.loads(b_certs).get("certs"), list)
      and st_ups == 200 and isinstance(json.loads(b_ups).get("catalog"), list)
      and st_prot == 200 and cfg_after_prot.get("filters_enabled") == "yes" and cfg_after_prot.get("ratelimit_qps") == "45"
      and st_stg == 200 and json.loads(b_stg).get("current") == "upstreams"
      and st_lng == 200 and json.loads(b_lng).get("lang") == "en",
      (st_scan, st_certs, st_ups, st_prot, st_stg, st_lng, cfg_after_prot.get("ratelimit_qps")))
# Switch language back to ru for subsequent assertions
tls_req(
    f"{setup_path}/api/setup/lang", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv}, body={"lang": "ru"},
)

# v1.3.1 Multi-IP: Stage 1 smart pre-selection hint, 409 port-conflict validation,
# Stage 2 wrong_bind_ip vs exact-bind_ip DNS check, and ip_cert targeting bind_ip (not v4[0])!
_orig_cfg_v131 = open(f"{w13}/opt/config.json", encoding="utf-8").read()
_orig_pub_ips = os.environ.get("GODNS_PUBLIC_IPS", "")
os.environ["GODNS_PUBLIC_IPS"] = "198.51.100.10,198.51.100.20"
os.environ["GODNS_SETUP_IPMAP_FIXTURE"] = json.dumps({
    "all_interfaces": {
        "recommended_doh_port": 4443,
        "recommended_doh_port_v4": 4443,
        "ports": {"443": {"state": "busy", "owner": "goKaskad"}, "853": {"state": "free"}},
        "ports_v4": {"443": {"state": "busy", "owner": "goKaskad"}, "853": {"state": "free"}},
    },
    "ips": [
        {
            "ip": "198.51.100.10", "family": 4, "iface": "eth0", "is_primary": True, "is_public": True,
            "recommended_doh_port": 4443,
            "ports": {"443": {"state": "busy", "owner": "goKaskad"}, "853": {"state": "free"}, "80": {"state": "busy", "owner": "nginx"}},
        },
        {
            "ip": "198.51.100.20", "family": 4, "iface": "eth0", "is_primary": False, "is_public": True,
            "recommended_doh_port": 443,
            "ports": {"443": {"state": "free"}, "853": {"state": "free"}, "80": {"state": "free"}},
        },
    ],
    "components": [{"id": "kaskad", "name": "goKaskad pro", "active": True}],
})
st_sc_mi, b_sc_mi, _, _, _ = tls_req(f"{setup_path}/api/setup/scan", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": pw_cookie_kv})
sc_mi = json.loads(b_sc_mi)
mi_hint = sc_mi.get("multi_ip_hint") or {}
check("v1.3.1: GET /api/setup/scan returns multi_ip_hint recommending dedicated secondary IP with free :443",
      st_sc_mi == 200 and mi_hint.get("has_multiple_public_v4") is True
      and mi_hint.get("primary_443_busy") is True and mi_hint.get("primary_443_owner") == "goKaskad"
      and mi_hint.get("recommended_dedicated_ip") == "198.51.100.20",
      (st_sc_mi, mi_hint))

st_n409, b_n409, _, _, _ = tls_req(
    f"{setup_path}/api/setup/step/network", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"bind_ip": "198.51.100.10", "doh_port": "443", "dot_enabled": True, "dot_port": "853"},
)
n409 = json.loads(b_n409)
st_n200, b_n200, _, _, _ = tls_req(
    f"{setup_path}/api/setup/step/network", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"bind_ip": "198.51.100.20", "webui_bind_ip": "198.51.100.20", "doh_port": "443", "dot_enabled": True, "dot_port": "853"},
)
cfg_mi = json.loads(open(f"{w13}/opt/config.json", encoding="utf-8").read())
_sa_src_v132 = open(repo + "/godns-web/setup_api.py", encoding="utf-8").read()
_has_deferred_wbip = "setup_pending_webui_bind_ip" in _sa_src_v132
_wbip_step_ok = (
    (cfg_mi.get("setup_pending_webui_bind_ip") == "198.51.100.20" and cfg_mi.get("webui_bind_ip") == "all")
    if _has_deferred_wbip
    else (cfg_mi.get("webui_bind_ip") == "198.51.100.20")
)
check("v1.3.2: POST /api/setup/step/network rejects busy :443 with 409 (owner + suggested_port) and defers webui_bind_ip while setup is active",
      st_n409 == 409 and n409.get("reason") == "port_conflict" and n409.get("owner") == "goKaskad"
      and n409.get("suggested_port") == "4443"
      and st_n200 == 200 and cfg_mi.get("bind_ip") == "198.51.100.20" and _wbip_step_ok,
      (st_n409, n409, st_n200, cfg_mi.get("bind_ip"), cfg_mi.get("webui_bind_ip"), cfg_mi.get("setup_pending_webui_bind_ip")))

# v1.3.2: server.py keeps :9445 bound on 0.0.0.0 while setup.json is active even if bind_ip/webui_bind_ip is narrowed,
# and narrows strictly after setup finishes (status=done).
_saved_bind_ovr = os.environ.pop("GODNS_WEB_BIND_HOST", None)
_saved_cfg_for_spec = open(f"{w13}/opt/config.json", encoding="utf-8").read()
_saved_setup_for_spec = open(f"{w13}/etc/setup.json", encoding="utf-8").read()
try:
    srv.save_config_updates({"bind_ip": "198.51.100.20", "webui_bind_ip": "198.51.100.20"})
    spec4_active, _ = srv._desired_public_specs()
    _st_done = json.loads(_saved_setup_for_spec)
    _st_done["status"] = "done"
    open(f"{w13}/etc/setup.json", "w", encoding="utf-8").write(json.dumps(_st_done))
    spec4_done, _ = srv._desired_public_specs()
finally:
    open(f"{w13}/etc/setup.json", "w", encoding="utf-8").write(_saved_setup_for_spec)
    open(f"{w13}/opt/config.json", "w", encoding="utf-8").write(_saved_cfg_for_spec)
    srv.invalidate_config_cache()
    if _saved_bind_ovr is not None:
        os.environ["GODNS_WEB_BIND_HOST"] = _saved_bind_ovr
_cfg_wport = int(srv.cfg("webui_port", "9445") or 9445)
check("v1.3.2: server.py _desired_public_specs keeps 0.0.0.0 while setup.json is active and narrows to webui_bind_ip after setup finishes",
      spec4_active == ("0.0.0.0", _cfg_wport) and spec4_done == ("198.51.100.20", _cfg_wport),
      (spec4_active, spec4_done, _cfg_wport))

os.environ["GODNS_SETUP_DNS_FIXTURE"] = json.dumps({
    "wrong-ip.example.org": {"a": ["198.51.100.10"], "aaaa": []},
    "right-ip.example.org": {"a": ["198.51.100.20"], "aaaa": []},
})
st_wb, b_wb, _, _, _ = tls_req(
    f"{setup_path}/api/setup/dns-check", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"domain": "wrong-ip.example.org"},
)
wb = json.loads(b_wb)
st_rb, b_rb, _, _, _ = tls_req(
    f"{setup_path}/api/setup/dns-check", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"domain": "right-ip.example.org"},
)
rb = json.loads(b_rb)
check("v1.3.1: POST /api/setup/dns-check detects wrong_bind_ip (IP1 vs bound IP2) and passes exact bound IP2",
      st_wb == 200 and wb.get("status") == "wrong_bind_ip" and wb.get("expected_ip") == "198.51.100.20"
      and wb.get("resolved_ips") == ["198.51.100.10"] and wb.get("points_here") is False
      and st_rb == 200 and rb.get("status") == "ok" and rb.get("points_here") is True
      and rb.get("expected_ip") == "198.51.100.20",
      (wb, rb))

# Stage 2 ip_cert must target cfg("bind_ip") == 198.51.100.20, NOT v4[0] == 198.51.100.10
_seen_ip_calls = []
_orig_bd_v131 = srv.bridge_data
def _stub_bd_ip_v131(action, *args, **kwargs):
    if action == "setup_issue_ip":
        _seen_ip_calls.append(args)
        return 0, json.dumps({"ok": True, "cert": {"ip": args[0], "fullchain": f"{w13}/etc/tls/ip/current/fullchain.pem", "privkey": f"{w13}/etc/tls/ip/current/privkey.pem"}})
    return _orig_bd_v131(action, *args, **kwargs)
srv.bridge_data = _stub_bd_ip_v131
st_ipc_mi, _, _, _, _ = tls_req(
    f"{setup_path}/api/setup/step/cert", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"mode": "ip_cert"},
)
for _ in range(40):
    if _seen_ip_calls:
        break
    time.sleep(0.05)
time.sleep(0.1)
srv.bridge_data = _orig_bd_v131
check("v1.3.1: POST /api/setup/step/cert mode=ip_cert targets cfg('bind_ip') (198.51.100.20) instead of hardcoded v4[0]",
      st_ipc_mi == 200 and bool(_seen_ip_calls) and _seen_ip_calls[0][0] == "198.51.100.20",
      (st_ipc_mi, _seen_ip_calls))

os.environ.pop("GODNS_SETUP_IPMAP_FIXTURE", None)
os.environ["GODNS_PUBLIC_IPS"] = _orig_pub_ips
open(f"{w13}/opt/config.json", "w", encoding="utf-8").write(_orig_cfg_v131)

# Wave 3 #1: Token-authorized /api/setup/profile & /api/phone/profile serve 200 valid .mobileconfig WITHOUT desktop session cookie
sample_plist = b'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>PayloadType</key><string>Configuration</string></dict></plist>'
tok_prof = srv._profile_token_new(sample_plist, uses=3)
st_pr1, b_pr1, h_pr1, _, _ = tls_req(
    f"{setup_path}/api/setup/profile?t={tok_prof}", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
)
st_pr2, b_pr2, h_pr2, _, _ = tls_req(
    f"{setup_path}/api/phone/profile?t={tok_prof}", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
)
st_pr_bad, _, _, _, _ = tls_req(
    f"{setup_path}/api/setup/profile?t=nonexistent-tok-999", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
)
check("Wave 3 #1: /api/setup/profile & /api/phone/profile serve 200 Apple plist without session cookie and reject invalid token (404)",
      st_pr1 == 200 and "application/x-apple-aspen-config" in h_pr1.get("content-type", "")
      and "no-store" in h_pr1.get("cache-control", "") and b"<plist" in b_pr1
      and st_pr2 == 200 and b"<plist" in b_pr2 and st_pr_bad == 404,
      (st_pr1, h_pr1, st_pr2, st_pr_bad))

# POST /api/setup/move-token (15-min IP->domain handoff) -> GET has data-auto=""
st_mv, body_mv, _, _, _ = tls_req(
    f"{setup_path}/api/setup/move-token", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv},
    body={"host": "dom.example.org"},
)
mv_doc = json.loads(body_mv)
mv_tok = mv_doc.get("url", "").split("?t=", 1)[-1]
st_mget, body_mget, _, _, _ = tls_req(
    f"{setup_path}/?t={mv_tok}", sni="dom.example.org", host_hdr=f"dom.example.org:{pub_port}",
    headers={"User-Agent": "Mozilla/5.0 Chrome/125.0"},
)
check("POST /api/setup/move-token mints <=900s handoff token with data-auto landing page",
      st_mv == 200 and 0 < mv_doc.get("expires_in", 0) <= 900 and st_mget == 200 and b'data-auto=""' in body_mget,
      (st_mv, mv_doc, st_mget))

# POST /api/setup/step/finish -> status="done", burns sessions/tokens, mints panel gd_session AND cross-host ?h= ticket!
if _has_deferred_wbip:
    srv.save_config_updates({"webui_bind_ip": "all", "setup_pending_webui_bind_ip": "198.51.100.20"})
st_fin, body_fin, _, sc_fin, _ = tls_req(
    f"{setup_path}/api/setup/step/finish", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": pw_cookie_kv}, body={},
)
fin_doc = json.loads(body_fin)
panel_ck = next((c for c in sc_fin if c.startswith("gd_session=")), "")
clear_setup_ck = next((c for c in sc_fin if c.startswith("gd_setup=")), "")
st_after_fin, _, _, _, _ = tls_req(f"{setup_path}/", sni=None, host_hdr=f"198.51.100.10:{pub_port}")
_cfg_after_fin = json.loads(open(f"{w13}/opt/config.json", encoding="utf-8").read())
_fin_wbip_ok = (
    (_cfg_after_fin.get("webui_bind_ip") == "198.51.100.20" and not _cfg_after_fin.get("setup_pending_webui_bind_ip"))
    if _has_deferred_wbip else True
)
if _has_deferred_wbip:
    srv.save_config_updates({"webui_bind_ip": "", "setup_pending_webui_bind_ip": ""})
check("POST /api/setup/step/finish sets status=done, clears gd_setup, mints gd_session on Path=/PanelSecretW13x/, closes /setup-<secret>/",
      st_fin == 200 and fin_doc.get("status") == "done" and "PanelSecretW13x" in fin_doc.get("panel_url", "")
      and "Path=/PanelSecretW13x/" in panel_ck and "Max-Age=0" in clear_setup_ck and st_after_fin == 404
      and _fin_wbip_ok,
      (st_fin, fin_doc, sc_fin, st_after_fin, _cfg_after_fin.get("webui_bind_ip"), _cfg_after_fin.get("setup_pending_webui_bind_ip")))

# Wave 3 #2: Cross-host IP -> Domain handoff ticket (?h=) sets gd_session on domain & 303-redirects to clean URL once
fin_url = fin_doc.get("panel_url", "")
htok = fin_url.split("?h=", 1)[1] if "?h=" in fin_url else ""
st_ho, _, h_ho, sc_ho, _ = tls_req(
    f"/PanelSecretW13x/?h={htok}", sni="dom.example.org", host_hdr=f"dom.example.org:{pub_port}",
)
ho_ck = next((c for c in sc_ho if c.startswith("gd_session=")), "")
ho_ck_kv = ho_ck.split(";", 1)[0]
st_ho_replay, _, _, sc_ho_replay, _ = tls_req(
    f"/PanelSecretW13x/?h={htok}", sni="dom.example.org", host_hdr=f"dom.example.org:{pub_port}",
)
st_ho_ov, _, _, _, _ = tls_req(
    "/PanelSecretW13x/api/overview", sni="dom.example.org", host_hdr=f"dom.example.org:{pub_port}",
    headers={"Cookie": ho_ck_kv},
)
check("Wave 3 #2: Cross-host finish ?h= ticket 303-redirects to clean /PanelSecretW13x/, sets gd_session once, and authenticates domain panel",
      fin_doc.get("cross_host") is True and bool(htok)
      and st_ho == 303 and h_ho.get("location") == "/PanelSecretW13x/"
      and "no-store" in h_ho.get("cache-control", "") and "no-referrer" in h_ho.get("referrer-policy", "")
      and "Path=/PanelSecretW13x/" in ho_ck and "HttpOnly" in ho_ck and "Secure" in ho_ck
      and st_ho_replay != 303 and not any(c.startswith("gd_session=") for c in sc_ho_replay)
      and st_ho_ov == 200,
      (fin_doc, st_ho, h_ho, sc_ho, st_ho_replay, st_ho_ov))

# ── C. Panel /api/github & Detached /api/update/{status,check,run} ──────
st_gh0, b_gh0, _, _ = loc_req("/api/github")
check("GET /api/github unconfigured returns configured=false & default branch=main",
      st_gh0 == 200 and json.loads(b_gh0)["data"]["configured"] is False and json.loads(b_gh0)["data"]["branch"] == "main",
      (st_gh0, b_gh0))

st_gh1, b_gh1, _, _ = loc_req(
    "/api/github", method="POST",
    headers={"X-GoDNS-Admin": "1"},
    body={"token": "ghp_testSecretToken1234567890", "branch": "dev", "verify": True},
)
gh1 = json.loads(b_gh1)["data"]
gh_mode = oct(os.stat(f"{w13}/etc/github.env").st_mode & 0o777)
inst_src = open(f"{w13}/opt/.install-source", encoding="utf-8").read()
check("POST /api/github writes 0600 github.env + branch=dev, verifies mock API, masks token",
      st_gh1 == 200 and gh_mode == "0o600" and "branch=dev" in inst_src
      and gh1["configured"] is True and gh1["masked"] == "ghp_••••7890"
      and "ghp_testSecretToken1234567890" not in b_gh1.decode("utf-8")
      and gh1["check"]["ok"] is True and gh1["check"]["short_sha"] == "abcdef1",
      (st_gh1, gh_mode, gh1))

st_uc, b_uc, _, _ = loc_req("/api/update/check", method="POST", headers={"X-GoDNS-Admin": "1"}, body={})
uc = json.loads(b_uc)["data"]
check("POST /api/update/check resolves commit SHA, remote 1.4.0 > 1.3.0, and parses Что нового",
      st_uc == 200 and uc["ok"] is True and uc["update_available"] is True
      and uc["remote_version"] == "1.4.0" and len(uc["changelog"]) == 1
      and "Автоматический тест обновления" in uc["changelog"][0]["items"][0],
      (st_uc, uc))

# Wave 3 #5: Missing branch 404 ("No commit found for the ref") returns reason=branch_not_found (not token_needed!)
st_bnf, b_bnf, _, _ = loc_req("/api/update/check", method="POST", headers={"X-GoDNS-Admin": "1"}, body={"branch": "main"})
bnf = json.loads(b_bnf)["data"]
check("Wave 3 #5: POST /api/update/check distinguishes missing ref 404 as reason=branch_not_found",
      st_bnf == 200 and bnf["ok"] is False and bnf["reason"] == "branch_not_found",
      (st_bnf, bnf))

st_ur, b_ur, _, _ = loc_req("/api/update/run", method="POST", headers={"X-GoDNS-Admin": "1"}, body={"branch": "dev"})
ur = json.loads(b_ur)["data"]
marker_p = f"{w13}/run/mock_update_called.json"
for _ in range(40):
    if os.path.isfile(marker_p):
        break
    time.sleep(0.05)
mock_rec = json.loads(open(marker_p, encoding="utf-8").read()) if os.path.isfile(marker_p) else {}
st_us, b_us, _, _ = loc_req("/api/update/status")
us = json.loads(b_us)["data"]
check("POST /api/update/run launches detached self-update in new session, returns running=true & GET /api/update/status reads state",
      st_ur == 200 and ur["started"] is True and ur["detached"] is True and ur["running"] is True
      and mock_rec.get("argv") == ["--self-update", "--yes", "--branch", "dev"]
      and mock_rec.get("sid") != os.getsid(0) and mock_rec.get("marks") == "1"
      and st_us == 200 and us["state"] == "done",
      (st_ur, ur, mock_rec, us))

# Wave 4 #2: Persistent sha256-keyed GODNS_WEB_SESSIONS_FILE survives simulated restart & revokes on auth_generation change
sess_path = f"{w13}/run/web-sessions.json"
persisted_tok = srv.session_create()
sess_raw = open(sess_path, encoding="utf-8").read() if os.path.isfile(sess_path) else ""
sess_mode = oct(os.stat(sess_path).st_mode & 0o777) if os.path.isfile(sess_path) else ""
srv._SESSIONS.clear()
srv._sessions_load()
survives_restart = srv.session_valid(persisted_tok)
# Changing token file bumps auth_generation -> session revoked on load & check
old_tok_f = open(f"{w13}/etc/webui/token", encoding="utf-8").read() if os.path.isfile(f"{w13}/etc/webui/token") else ""
open(f"{w13}/etc/webui/token", "w", encoding="utf-8").write("rotated-gen-probe-token-999\n")
srv._GEN_CACHE["at"] = 0.0
srv._SESSIONS.clear()
srv._sessions_load()
revoked_on_gen = not srv.session_valid(persisted_tok)
if old_tok_f:
    open(f"{w13}/etc/webui/token", "w", encoding="utf-8").write(old_tok_f)
else:
    try:
        os.unlink(f"{w13}/etc/webui/token")
    except OSError:
        pass
srv._GEN_CACHE["at"] = 0.0
# Revoke on logout removes persisted hash
tok_lo = srv.session_create()
srv.session_revoke(tok_lo)
srv._SESSIONS.clear()
srv._sessions_load()
revoked_on_logout = not srv.session_valid(tok_lo)
check("Wave 4 #2: GODNS_WEB_SESSIONS_FILE (0600, sha256-only, zero raw token) survives restart and revokes on auth_generation/logout",
      sess_mode == "0o600" and persisted_tok not in sess_raw and survives_restart and revoked_on_gen and revoked_on_logout,
      (sess_mode, survives_restart, revoked_on_gen, revoked_on_logout))

st_gh_clr, b_gh_clr, _, _ = loc_req("/api/github", method="POST", headers={"X-GoDNS-Admin": "1"}, body={"clear": True, "verify": False})
check("POST /api/github clear=true removes github.env",
      st_gh_clr == 200 and not os.path.exists(f"{w13}/etc/github.env") and json.loads(b_gh_clr)["data"]["configured"] is False,
      (st_gh_clr, b_gh_clr))

# v1.3.1: /opt/go-installer/token (GODNS_GOINSTALLER_TOKEN_FILE) & GOINST_TOKEN/GITHUB_PAT/GOTELEGRAM_PAT fallback in server.py
goinst_tok_p = f"{w13}/etc/go-installer-token"
open(goinst_tok_p, "w", encoding="utf-8").write("ghp_goInstallerFallback99887766\n")
os.chmod(goinst_tok_p, 0o600)
os.environ["GODNS_GOINSTALLER_TOKEN_FILE"] = goinst_tok_p
tok_gi, src_gi = srv.github_read_token()
os.environ["GOINST_TOKEN"] = "ghp_envAliasGoinst112233"
tok_ea, src_ea = srv.github_read_token()
os.environ.pop("GOINST_TOKEN", None)
os.environ.pop("GODNS_GOINSTALLER_TOKEN_FILE", None)
check("v1.3.1: github_read_token reads raw /opt/go-installer/token (source=goinstaller) and GOINST_TOKEN env alias (source=env)",
      tok_gi == "ghp_goInstallerFallback99887766" and src_gi == "goinstaller"
      and tok_ea == "ghp_envAliasGoinst112233" and src_ea == "env",
      ((tok_gi, src_gi), (tok_ea, src_ea)))

# Wave 2: GET /api/overview exposes cert_mode, cert_host & ip_cert when running in IP-cert mode
orig_cfg_raw = open(f"{w13}/opt/config.json", encoding="utf-8").read()
cfg_ip = json.loads(orig_cfg_raw)
cfg_ip["domain"] = ""
cfg_ip["cert_mode"] = "ip"
cfg_ip["cert_host"] = "198.51.100.10"
open(f"{w13}/opt/config.json", "w", encoding="utf-8").write(json.dumps(cfg_ip))
st_ov_ip, b_ov_ip, _, _ = loc_req("/api/overview")
ov_ip_data = json.loads(b_ov_ip).get("data", {}) if st_ov_ip == 200 else {}
open(f"{w13}/opt/config.json", "w", encoding="utf-8").write(orig_cfg_raw)
check("Wave 2: GET /api/overview returns cert_mode=ip, cert_host & ip_cert metadata for IP-cert banner",
      st_ov_ip == 200 and ov_ip_data.get("cert_mode") == "ip"
      and ov_ip_data.get("cert_host") == "198.51.100.10"
      and isinstance(ov_ip_data.get("ip_cert"), dict)
      and ov_ip_data["ip_cert"].get("kind") == "le"
      and ov_ip_data["ip_cert"].get("hours_left") is not None,
      (st_ov_ip, ov_ip_data.get("cert_mode"), ov_ip_data.get("ip_cert")))

# Wave 2 & 3: Panel + Setup frontend integration & polish checks
set_src = open(repo + "/godns-web/static/pages/settings.js", encoding="utf-8").read()
ov_src = open(repo + "/godns-web/static/pages/overview.js", encoding="utf-8").read()
net_src = open(repo + "/godns-web/static/pages/network.js", encoding="utf-8").read()
usr_src = open(repo + "/godns-web/static/pages/users.js", encoding="utf-8").read()
flt_src = open(repo + "/godns-web/static/pages/filters.js", encoding="utf-8").read()
ups_src = open(repo + "/godns-web/static/pages/upstreams.js", encoding="utf-8").read()
ui_src = open(repo + "/godns-web/static/ui.js", encoding="utf-8").read()
app_src = open(repo + "/godns-web/static/app.js", encoding="utf-8").read()
css_src = open(repo + "/godns-web/static/styles.css", encoding="utf-8").read()
check("Wave 2 & 3: Panel JS/CSS & Quick-Setup CSS wire Updates+GitHub, IP-Cert cards, filtered topbar pill, and high-contrast QS rules",
      "activeTab === 'updates'" in set_src and "/update/check" in set_src and "/update/run" in set_src
      and "/github" in set_src and "ui_upd_reconnecting" in set_src and "branch_not_found" in set_src
      and "d.cert_mode === 'ip'" in ov_src and "ui_ipcert_btn_upgrade" in ov_src
      and "d.cert_mode !== 'ip'" in ov_src
      and "d.cert_mode === 'ip'" in net_src
      and "gx-updpill" in app_src and "refreshUpdateBadge" in app_src and ".filter(Boolean)" in app_src
      and ".gx-updpill" in css_src and ".gx-upd-prog" in css_src
      and "text-decoration: none;" in setup_css_src
      and '.qs-ups-row[aria-pressed="true"] .qs-box' in setup_css_src
      and ".qs-choice > .qs-chip" in setup_css_src,
      "panel/setup wiring check failed")

# v1.3.2 Panel UI UX/Layout overhaul assertions
_usr_minw_m = re.search(r"minW:\s*'(\d+)px'", usr_src)
_usr_minw_val = int(_usr_minw_m.group(1)) if _usr_minw_m else 9999
check("v1.3.2 Panel UI: equal-height grids, overflow armor, concise users CTA (<=860px), clean cert/owner/neighbours/GitHub cards",
      "align-items: stretch;" in css_src
      and ".gx-al__title--block" in css_src
      and ".gx-code__text--url" in css_src
      and "width: min(180px, 100%)" in css_src
      and "export function cleanOwnerLabel" in ui_src
      and "export function formatCertIssuer" in ui_src
      and "export function extractNeighbourPorts" in ui_src
      and "gx-al__title--block" in ui_src
      and "gx-nbr__ports" in ui_src
      and _usr_minw_val <= 860
      and "ui_usr_btn_qr_short" not in usr_src
      and "ui_usr_shared_dot_24h" not in usr_src
      and "ui_usr_btn_connect_qr" in usr_src
      and "cleanOwnerLabel" in ov_src and "extNeighbours.length > 0" in ov_src
      and "cleanOwnerLabel" in net_src and "formatCertIssuer" in net_src
      and "gx-details" in net_src and "ui_net_cert_issue_short" in net_src
      and "admin@example.com" in net_src and "ui_net_cert_email_ph" not in net_src
      and "hasCountChip" in flt_src
      and "ui_ups_not_measured" not in ups_src
      and "if (gh.configured)" in set_src and "ui_gh_current_lbl" in set_src,
      (_usr_minw_val,))

# ── D. Wave 1 Critic Fix Pass regressions (#1, #4a ip_cert, #5, #10) ────
# Finding #1: $GODNS_ETC 0750 MUST NOT be downgraded to 0700 by setup_api.update_state or github_save_token
os.chmod(f"{w13}/etc", 0o750)
sa = srv._setup_api()
sa.update_state(srv._SELF_MOD, lambda d: d["answers"].__setitem__("f1_probe", True))
srv.github_save_token("ghp_preserveModeTest123456")
etc_mode = os.stat(f"{w13}/etc").st_mode & 0o777
lock_mode = os.stat(f"{w13}/etc/setup.lock").st_mode & 0o777
gh2_mode = os.stat(f"{w13}/etc/github.env").st_mode & 0o777
check("Critic #1: setup_api.update_state & github_save_token preserve 0750 on GODNS_ETC while keeping files 0600",
      etc_mode == 0o750 and lock_mode == 0o600 and gh2_mode == 0o600,
      (oct(etc_mode), oct(lock_mode), oct(gh2_mode)))
srv.github_clear_token()

# Finding #5: /api/update/status reads from/to/percent/reason/short_sha & terminal states (done, rolled_back)
with open(f"{w13}/run/self-update.json", "w", encoding="utf-8") as fh:
    json.dump({
        "state": "done", "step": "finished", "percent": 100,
        "from": "1.3.0", "to": "1.4.0", "sha": "abcdef1234567890",
        "short_sha": "abcdef1", "reason": "",
        "unit": "godns-self-update-1", "launcher": "setsid", "pid": 999999,
    }, fh)
st_u5a, b_u5a, _, _ = loc_req("/api/update/status")
u5a = json.loads(b_u5a)["data"]
with open(f"{w13}/run/self-update.json", "w", encoding="utf-8") as fh:
    json.dump({
        "state": "rolled_back", "step": "rollback", "percent": 0,
        "from": "1.3.0", "to": "1.4.0", "reason": "engine_failed",
    }, fh)
st_u5b, b_u5b, _, _ = loc_req("/api/update/status")
u5b = json.loads(b_u5b)["data"]
check("Critic #5: GET /api/update/status maps from/to/percent/short_sha/reason & terminal rolled_back cleanly",
      st_u5a == 200 and u5a["running"] is False and u5a["percent"] == 100
      and u5a["from_version"] == "1.3.0" and u5a["to_version"] == "1.4.0"
      and u5a["short_sha"] == "abcdef1" and u5a["unit"] == "godns-self-update-1"
      and st_u5b == 200 and u5b["running"] is False and u5b["state"] == "rolled_back"
      and u5b["reason"] == "engine_failed",
      (u5a, u5b))

# Finding #4a: _issue_ip_worker uses bridge setup_issue_ip, reads nested cert{}, and surfaces port80 self-signed fallback
p_iss3 = subprocess.run(
    ["python3", repo + "/godns-web/server.py", "--setup-issue", "--new", "--url-host=198.51.100.10", f"--port={pub_port}"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15,
)
iss3 = json.loads(p_iss3.stdout)
sp3 = iss3["path"].rstrip("/")
# Authenticate via password (password_set=True since password.json exists)
st_l3, _, _, sc_l3, _ = tls_req(
    f"{sp3}/api/setup/login", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
    method="POST", headers={"X-GoDNS-Admin": "1"},
    body={"login": "admin", "password": "StrongSetupPass#2026"},
)
ck3 = next((c.split(";", 1)[0] for c in sc_l3 if c.startswith("gd_setup=")), "")
_real_bridge_data = srv.bridge_data
try:
    def _mock_bd_ok(action, *args, **kw):
        if action == "setup_issue_ip":
            return 0, json.dumps({
                "ok": True, "issued": True, "via": "standalone",
                "cert": {
                    "ip": "198.51.100.10",
                    "fullchain": f"{w13}/etc/tls/ip/current/fullchain.pem",
                    "privkey": f"{w13}/etc/tls/ip/current/privkey.pem",
                    "hours_left": 159.0, "sha256": "11:22:33",
                },
                "text": "Issued IP cert",
            })
        return _real_bridge_data(action, *args, **kw)

    srv.bridge_data = _mock_bd_ok
    st_ip1, _, _, _, _ = tls_req(
        f"{sp3}/api/setup/step/cert", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
        method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": ck3},
        body={"mode": "ip_cert", "ip": "198.51.100.10"},
    )
    job_ok = None
    for _ in range(40):
        _, b_j, _, _, _ = tls_req(f"{sp3}/api/setup/job", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": ck3})
        job_ok = json.loads(b_j).get("job")
        if job_ok and job_ok.get("state") in ("done", "failed"):
            break
        time.sleep(0.05)
    check("Critic #4a: step/cert ip_cert reads nested cert{} from bridge setup_issue_ip & saves cert_mode=ip",
          st_ip1 == 200 and job_ok and job_ok["state"] == "done"
          and srv.cfg("cert_mode") == "ip" and srv.cfg("cert_host") == "198.51.100.10"
          and srv.cfg("cert_path").endswith("/tls/ip/current/fullchain.pem"),
          (st_ip1, job_ok, srv.cfg("cert_mode"), srv.cfg("cert_path")))

    def _mock_bd_fb(action, *args, **kw):
        if action == "setup_issue_ip":
            return 3, json.dumps({
                "ok": False, "reason": "port80", "text": "port 80 busy",
                "fallback": "self_signed",
                "self_signed": {"sha256": "AA:BB:CC:DD"},
            })
        return _real_bridge_data(action, *args, **kw)

    srv.bridge_data = _mock_bd_fb
    st_ip2, _, _, _, _ = tls_req(
        f"{sp3}/api/setup/step/cert", sni=None, host_hdr=f"198.51.100.10:{pub_port}",
        method="POST", headers={"X-GoDNS-Admin": "1", "Cookie": ck3},
        body={"mode": "ip_cert", "ip": "198.51.100.10", "self_signed_fallback": True},
    )
    job_fb = None
    for _ in range(40):
        _, b_j2, _, _, _ = tls_req(f"{sp3}/api/setup/job", sni=None, host_hdr=f"198.51.100.10:{pub_port}", headers={"Cookie": ck3})
        job_fb = json.loads(b_j2).get("job")
        if job_fb and job_fb.get("state") in ("done", "failed"):
            break
        time.sleep(0.05)
    jres = (job_fb or {}).get("result") or {}
    check("Critic #4a: step/cert ip_cert refusal surfaces reason=port80, fallback=self_signed & sha256 fingerprint",
          st_ip2 == 200 and job_fb and job_fb["state"] == "failed"
          and jres.get("reason") == "port80" and jres.get("fallback") == "self_signed"
          and jres.get("fingerprint") == "AA:BB:CC:DD",
          (st_ip2, job_fb))
finally:
    srv.bridge_data = _real_bridge_data

# Finding #10: _SetupSessions caps entries at 64, evicting oldest
sa.SETUP_SESSIONS.clear()
created_toks = [sa.SETUP_SESSIONS.create("password", "127.0.0.1", now=1000.0 + i) for i in range(80)]
check("Critic #10: _SetupSessions caps in-memory sessions at 64 and evicts oldest",
      len(sa.SETUP_SESSIONS._items) == 64
      and sa.SETUP_SESSIONS.get(created_toks[0], now=1100.0) is None
      and sa.SETUP_SESSIONS.get(created_toks[-1], now=1100.0) is not None,
      len(sa.SETUP_SESSIONS._items))

# v1.3.1 Critic [F2]: POST /api/cert/ip calls bridge("apply") and rolls back config on apply failure
_f2_real_bd = srv.bridge_data
_f2_real_br = srv.bridge
_f2_calls = []
try:
    def _f2_bd(action, *args, **kw):
        if action == "setup_issue_ip":
            tip = args[0] if args else "198.51.100.20"
            return 0, json.dumps({
                "ok": True,
                "cert": {
                    "ip": tip,
                    "fullchain": os.path.join(w13, "etc", "tls", "ip", "current", "fullchain.pem"),
                    "privkey": os.path.join(w13, "etc", "tls", "ip", "current", "privkey.pem"),
                },
                "text": f"IP cert ready for {tip}",
            })
        return _f2_real_bd(action, *args, **kw)

    def _f2_br_ok(action, *args, **kw):
        _f2_calls.append(action)
        return 0, "applied ok"

    srv.bridge_data = _f2_bd
    srv.bridge = _f2_br_ok
    srv.save_config_updates({
        "cert_mode": "domain",
        "cert_host": "",
        "domain": "before.example.org",
        "cert_path": os.path.join(w13, "le", "live", "dns.example.test", "fullchain.pem"),
        "key_path": os.path.join(w13, "le", "live", "dns.example.test", "privkey.pem"),
        "cert_source": "Let's Encrypt",
    })
    st_f2a, b_f2a, _, _ = loc_req(
        "/api/cert/ip", method="POST",
        headers={"X-GoDNS-Admin": "1"},
        body={"ip": "198.51.100.20"},
    )
    jid_f2a = (json.loads(b_f2a).get("data") or {}).get("job") if st_f2a == 200 else None
    j_f2a = None
    for _ in range(40):
        _, bj, _, _ = loc_req(f"/api/jobs/{jid_f2a}")
        j_f2a = (json.loads(bj).get("data") or {})
        if j_f2a.get("state") in ("done", "failed"):
            break
        time.sleep(0.05)
    check("v1.3.1 [F2]: POST /api/cert/ip invokes bridge('apply') and switches to cert_mode=ip",
          st_f2a == 200 and j_f2a and j_f2a.get("state") == "done"
          and "apply" in _f2_calls and "service_restart" not in _f2_calls
          and srv.cfg("cert_mode") == "ip" and srv.cfg("cert_host") == "198.51.100.20"
          and srv.cfg("domain") == "",
          (st_f2a, j_f2a, _f2_calls, srv.cfg("cert_mode"), srv.cfg("cert_host"), srv.cfg("domain")))

    _f2_calls.clear()
    srv.save_config_updates({
        "cert_mode": "domain",
        "cert_host": "",
        "domain": "keep.example.org",
        "cert_path": "/old/keep/fullchain.pem",
        "key_path": "/old/keep/privkey.pem",
        "cert_source": "Let's Encrypt",
    })
    def _f2_br_fail(action, *args, **kw):
        _f2_calls.append(action)
        return 1, "dnsdist apply error"
    srv.bridge = _f2_br_fail
    st_f2b, b_f2b, _, _ = loc_req(
        "/api/cert/ip", method="POST",
        headers={"X-GoDNS-Admin": "1"},
        body={"ip": "198.51.100.20"},
    )
    jid_f2b = (json.loads(b_f2b).get("data") or {}).get("job") if st_f2b == 200 else None
    j_f2b = None
    for _ in range(40):
        _, bj2, _, _ = loc_req(f"/api/jobs/{jid_f2b}")
        j_f2b = (json.loads(bj2).get("data") or {})
        if j_f2b.get("state") in ("done", "failed"):
            break
        time.sleep(0.05)
    check("v1.3.1 [F2]: POST /api/cert/ip rolls back cert_mode/domain/cert_path when bridge('apply') fails",
          st_f2b == 200 and j_f2b and j_f2b.get("state") == "failed"
          and _f2_calls == ["apply"]
          and srv.cfg("cert_mode") == "domain" and srv.cfg("domain") == "keep.example.org"
          and srv.cfg("cert_path") == "/old/keep/fullchain.pem" and srv.cfg("cert_host") == "",
          (st_f2b, j_f2b, _f2_calls, srv.cfg("cert_mode"), srv.cfg("domain"), srv.cfg("cert_path")))
finally:
    srv.bridge_data = _f2_real_bd
    srv.bridge = _f2_real_br

pub_srv.shutdown()
loc_srv.shutdown()
gh_srv.shutdown()

if failures:
    print("W13 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW13
then
    ok "v1.3.0 Wave 1: SNI dual-cert, HSTS gating, /setup-<secret>/, /api/github & detached /api/update/* passed"
else
    bad "v1.3.0 Wave 1 contract failed (see details above)"
fi

# Bash checks for v1.3.0 Wave 1 + Critic Findings #2, #3, #4a
if (
    GODNS_DIR="$W13/bash_opt"
    GODNS_ETC="$W13/bash_etc"
    GODNS_CONFIG="$W13/bash_opt/config.json"
    GODNS_WEBUI_DIR="$W13/bash_web"
    GODNS_WEBUI_SRC="$REPO/godns-web"
    GODNS_WEBUI_TOKEN_DIR="$W13/bash_etc/webui"
    GODNS_WEBUI_TOKEN_FILE="$W13/bash_etc/webui/token"
    GODNS_WEB_PASSWORD_FILE="$W13/bash_etc/webui/password.json"
    GODNS_WEBUI_UNIT_DIR="$W13/bash_systemd"
    mkdir -p "$GODNS_DIR" "$GODNS_ETC" "$GODNS_WEBUI_DIR" "$GODNS_WEBUI_UNIT_DIR"
    printf '{"cert_mode":"ip","cert_host":"198.51.100.10","webui_port":"9445","webui_path":"IpModePath123456"}\n' > "$GODNS_CONFIG"
    u4=$(webui_url)
    [ "$u4" = "https://198.51.100.10:9445/IpModePath123456/" ] || exit 1
    config_set cert_host "2001:db8::10"
    u6=$(webui_url)
    [ "$u6" = "https://[2001:db8::10]:9445/IpModePath123456/" ] || exit 2
    webui_install >/dev/null 2>&1 || exit 3
    [ -f "$GODNS_WEBUI_DIR/setup_api.py" ] && [ -f "$GODNS_WEBUI_DIR/static/setup/linkin.js" ] || exit 4
); then
    ok "v1.3.0 Wave 1: webui_url supports IPv4/IPv6 IP-cert mode and webui_install copies setup_api.py & static/setup/*"
else
    bad "v1.3.0 Wave 1: bash webui_url/webui_install IP-cert & setup_api copy check failed"
fi

# Critic #2 regression: webui_setup_probe_doh passes secret doh_path & user token ONLY via stdin (never curl argv),
# handles IPv6-only bind_ip=none, and passes insecure ONLY for self-signed certs
if (
    P2="$W13/probe2"
    mkdir -p "$P2/bin" "$P2/opt" "$P2/etc"
    cat > "$P2/bin/curl" <<'CURLEOF'
#!/usr/bin/env python3
import os, struct, sys
log_dir = os.environ["PROBE_LOG_DIR"]
with open(os.path.join(log_dir, "argv.log"), "w", encoding="utf-8") as fh:
    fh.write(" ".join(sys.argv[1:]))
stdin_data = sys.stdin.read()
with open(os.path.join(log_dir, "stdin.log"), "w", encoding="utf-8") as fh:
    fh.write(stdin_data)
# Valid DNS response wire (QR=1, RCODE=0, QD=1, AN=1) + \n200
resp = struct.pack(">HHHHHH", 0x4242, 0x8180, 1, 1, 0, 0) + b"\x07example\x03com\x00" + struct.pack(">HH", 1, 1)
sys.stdout.buffer.write(resp + b"\n200")
CURLEOF
    chmod +x "$P2/bin/curl"
    PATH="$P2/bin:$PATH"
    PROBE_LOG_DIR="$P2"
    export PATH PROBE_LOG_DIR
    GODNS_DIR="$P2/opt"
    GODNS_ETC="$P2/etc"
    GODNS_CONFIG="$P2/opt/config.json"
    printf '{"domain":"dom.example.org","doh_port":"443","doh_path":"SuperSecretDoHPath99","bind_ip":"none","bind_ip6":"2001:db8::5","cert_path":"%s"}\n' \
        "$W13/le/live/dom.example.org/fullchain.pem" > "$GODNS_CONFIG"
    out_adm=$(webui_setup_probe_doh "_admin")
    argv_adm=$(cat "$P2/argv.log")
    stdin_adm=$(cat "$P2/stdin.log")
    [ "$argv_adm" = "-q -K -" ] || exit 10
    printf '%s' "$argv_adm" | grep -q "SuperSecretDoHPath99" && exit 11
    printf '%s' "$stdin_adm" | grep -q 'SuperSecretDoHPath99' || exit 12
    printf '%s' "$stdin_adm" | grep -q 'resolve = "dom.example.org:443:\[2001:db8::5\]"' || exit 13
    printf '%s' "$stdin_adm" | grep -qx 'insecure' && exit 14
    printf '%s' "$out_adm" | grep -q '"probe_ok": true' || exit 15

    # Personal user token check
    users_get_json() { printf '{"id":"u_11112222","token":"PersonalTokSecret77"}\n'; }
    out_usr=$(webui_setup_probe_doh "u_11112222")
    argv_usr=$(cat "$P2/argv.log")
    stdin_usr=$(cat "$P2/stdin.log")
    printf '%s' "$argv_usr" | grep -q "PersonalTokSecret77" && exit 16
    printf '%s' "$stdin_usr" | grep -q '/dns/PersonalTokSecret77' || exit 17

    # LE IP cert (non-self-signed) must NOT emit insecure; tls/self MUST emit insecure
    config_set domain ""
    config_set cert_mode "ip"
    config_set cert_host "198.51.100.10"
    config_set cert_path "$W13/etc/tls/ip/current/fullchain.pem"
    webui_setup_probe_doh "_admin" >/dev/null
    grep -qx 'insecure' "$P2/stdin.log" && exit 18
    config_set cert_path "$W13/etc/tls/self/fullchain.pem"
    webui_setup_probe_doh "_admin" >/dev/null
    grep -qx 'insecure' "$P2/stdin.log" || exit 19
); then
    ok "Critic #2: webui_setup_probe_doh keeps secrets out of curl argv, handles IPv6 bind_ip=none, and gates insecure strictly on self-signed certs"
else
    bad "Critic #2: webui_setup_probe_doh regression failed (rc=$?)"
fi

# Critic #3 & #4a bash regressions: cert_mode=ip -> domain reset + rollback, webui_apply IP grant, Stage 4 pre-deploy skip
if (
    . "$REPO/lib/webui.sh"
    P3="$W13/probe3"
    mkdir -p "$P3/opt" "$P3/etc"
    GODNS_DIR="$P3/opt"
    GODNS_ETC="$P3/etc"
    GODNS_CONFIG="$P3/opt/config.json"
    GRANT_LOG="$P3/grant.log"
    APPLY_LOG="$P3/apply.log"
    : > "$GRANT_LOG"; : > "$APPLY_LOG"
    certs_discover() {
        CERT_CANDIDATES=("dom.example.org|$W13/le/live/dom.example.org/fullchain.pem|$W13/le/live/dom.example.org/privkey.pem|LE|30|dom.example.org|yes|")
        return 0
    }
    certs_field() {
        local idx="$1" fld="$2"
        printf '%s' "${CERT_CANDIDATES[$((idx-1))]}" | cut -d'|' -f"$fld"
    }
    _certs_render_label() { printf '%s' "$1"; }
    certs_grant_read_access() { printf 'grant:%s:%s\n' "${1:-EMPTY}" "${2:-}" >> "$GRANT_LOG"; return 0; }
    certs_setup_renewal_reaction() { return 0; }
    engine_is_installed() { return 0; }
    engine_is_running() { return 0; }
    engine_service_user() { printf '_dnsdist'; }
    engine_apply() { printf 'apply\n' >> "$APPLY_LOG"; return 0; }
    godns_fw_apply_ports() { return 0; }
    godns_mark_applied() { return 0; }

    # 3a) webui_apply in cert_mode=ip grants IP cert access even when domain is empty
    printf '{"cert_mode":"ip","cert_host":"198.51.100.10","domain":"","cert_path":"%s","applied_fingerprint":"fp1","upstreams":"cloudflare|dot|1.1.1.1|853|one.one.one.one|"}\n' \
        "$W13/etc/tls/ip/current/fullchain.pem" > "$GODNS_CONFIG"
    webui_apply >/dev/null 2>&1 || exit 20
    grep -qx 'grant:EMPTY:_dnsdist' "$GRANT_LOG" || exit 21

    # 3b) webui_cert_select switches cert_mode=ip -> domain & clears cert_host
    webui_cert_select "dom.example.org" >/dev/null 2>&1 || exit 22
    [ "$(config_get cert_mode "")" = "domain" ] || exit 23
    [ -z "$(config_get cert_host "")" ] || exit 24
    [ "$(config_get domain "")" = "dom.example.org" ] || exit 25

    # 3c) webui_cert_select rolls back cert_mode & cert_host when webui_apply fails
    printf '{"cert_mode":"ip","cert_host":"198.51.100.10","domain":"","applied_fingerprint":"fp1","upstreams":"cloudflare|dot|1.1.1.1|853|one.one.one.one|"}\n' > "$GODNS_CONFIG"
    engine_apply() { return 1; }
    if webui_cert_select "dom.example.org" >/dev/null 2>&1; then exit 26; fi
    [ "$(config_get cert_mode "")" = "ip" ] || exit 27
    [ "$(config_get cert_host "")" = "198.51.100.10" ] || exit 28

    # 4a) Pre-deploy Stage 4 (applied_fingerprint="" & upstreams="") skips webui_apply even when dnsdist is installed!
    printf '{"cert_mode":"ip","cert_host":"198.51.100.10","domain":""}\n' > "$GODNS_CONFIG"
    webui_cert_select "dom.example.org" >/dev/null 2>&1 || exit 29
    [ "$(config_get cert_mode "")" = "domain" ] && [ "$(config_get domain "")" = "dom.example.org" ] || exit 30

    # Wave 3 #4: GODNS_SETUP_DEFER_APPLY=1 skips webui_apply on BOTH cert_select & set_upstreams even when already deployed!
    : > "$APPLY_LOG"
    printf '{"cert_mode":"ip","cert_host":"198.51.100.10","domain":"","applied_fingerprint":"fp_live","upstreams":"cloudflare|dot|1.1.1.1|853|one.one.one.one|"}\n' > "$GODNS_CONFIG"
    engine_apply() { printf 'apply\n' >> "$APPLY_LOG"; return 0; }
    prov_exists() { return 0; }
    engine_upstreams_store() { config_set upstream_ids "$1"; return 0; }
    GODNS_SETUP_DEFER_APPLY=1 webui_cert_select "dom.example.org" >/dev/null 2>&1 || exit 31
    GODNS_SETUP_DEFER_APPLY=1 webui_set_upstreams "cloudflare,google" "fastest" >/dev/null 2>&1 || exit 32
    [ ! -s "$APPLY_LOG" ] || exit 33
    [ "$(config_get domain "")" = "dom.example.org" ] && [ "$(config_get policy "")" = "fastest" ] || exit 34

    # Wave 4 #3: webui_sync_app triggers sync+restart when ONLY GODNS_VERSION changes (same godns-web/* files)
    mkdir -p "$P3/web" "$P3/systemd"
    GODNS_WEBUI_DIR="$P3/web"
    GODNS_WEBUI_SRC="$REPO/godns-web"
    GODNS_WEBUI_UNIT_DIR="$P3/systemd"
    _w4_ver_fp="1.2.9:$(godns_app_fingerprint "$REPO/godns-web")"
    printf '{"webui_port":"9445","webui_local_port":"8642","webui_path":"SyncVerPath","webui_app_fingerprint":"%s"}\n' "$_w4_ver_fp" > "$GODNS_CONFIG"
    _webui_ensure_qr() { return 0; }
    webui_installed() { return 0; }
    webui_issue_pending_password() { return 0; }
    _w4_sys="$P3/w4_sys.log"; : > "$_w4_sys"
    systemctl() { printf '%s\n' "$*" >> "$_w4_sys"; return 0; }
    GODNS_VERSION="1.3.0" webui_sync_app >/dev/null 2>&1 || exit 35
    grep -q "restart" "$_w4_sys" || exit 36
    case "$(config_get webui_app_fingerprint "")" in
        1.3.0:*) : ;;
        *) exit 37 ;;
    esac

    # v1.3.1: _webui_port_reserved & webui_pick_port avoid Kaskad K-3 panel port; webui_set_bind syncs cert_host in cert_mode=ip
    mkdir -p "$P3/kaskad/panel"
    printf '{"public":{"on":true,"port":9445}}\n' > "$P3/kaskad/panel/config.json"
    GODNS_KASKAD_PANEL_CONF="$P3/kaskad/panel/config.json" _webui_port_reserved 9445 || exit 38
    port_in_use_on_ip() { return 1; }
    _k3_picked=$(GODNS_KASKAD_PANEL_CONF="$P3/kaskad/panel/config.json" webui_pick_port) || exit 39
    [ "$_k3_picked" != "9445" ] || exit 40

    printf '{"cert_mode":"ip","cert_host":"198.51.100.10","domain":"","bind_ip":"198.51.100.10","cert_path":"%s","key_path":"%s","doh_port":"443","dot_port":"853","dot_enabled":"no","applied_fingerprint":"fp1"}\n' \
        "$P3/etc/tls/ip/old/fullchain.pem" "$P3/etc/tls/ip/old/privkey.pem" > "$GODNS_CONFIG"
    _webui_host_has_ip() { return 0; }
    _webui_foreign_port_owner() { return 1; }
    _f3_ipc_log="$P3/f3_ipcert.log"; : > "$_f3_ipc_log"
    ipcert_issue() {
        printf '%s\n' "$*" >> "$_f3_ipc_log"
        local _want=""
        while [ $# -gt 0 ]; do
            if [ "$1" = "--ip" ]; then _want="${2:-}"; shift 2; continue; fi
            shift
        done
        mkdir -p "$P3/etc/tls/ip/current"
        printf 'stub-cert-%s\n' "$_want" > "$P3/etc/tls/ip/current/fullchain.pem"
        printf 'stub-key-%s\n' "$_want" > "$P3/etc/tls/ip/current/privkey.pem"
        printf '{"ip":"%s"}\n' "$_want" > "$P3/etc/tls/ip/meta.json"
        return 0
    }
    ipcert_ensure_self() { return 0; }
    webui_apply() { return 0; }
    webui_sync_after_reconfigure() { return 0; }
    webui_set_bind "198.51.100.20" "none" "" "443" >/dev/null 2>&1 || exit 41
    [ "$(config_get bind_ip "")" = "198.51.100.20" ] && [ "$(config_get cert_host "")" = "198.51.100.20" ] || exit 42
    grep -q -- '--ip 198.51.100.20' "$_f3_ipc_log" || exit 45
    [ "$(config_get cert_path "")" = "$P3/etc/tls/ip/current/fullchain.pem" ] || exit 46
    # Rollback check: switching to .30 fails webui_apply -> cert_host & cert_path restore cleanly
    mkdir -p "$P3/etc/tls/self"
    printf 'self-cert\n' > "$P3/etc/tls/self/fullchain.pem"
    printf 'self-key\n' > "$P3/etc/tls/self/privkey.pem"
    ipcert_issue() {
        printf '%s\n' "$*" >> "$_f3_ipc_log"
        # Simulate ACME failure leaving meta.json on .20 -> falls back to tls/self before webui_apply fails
        return 3
    }
    webui_apply() { return 1; }
    if webui_set_bind "198.51.100.30" "none" "" "443" >/dev/null 2>&1; then exit 43; fi
    [ "$(config_get cert_host "")" = "198.51.100.20" ] || exit 44
    [ "$(config_get cert_path "")" = "$P3/etc/tls/ip/current/fullchain.pem" ] || exit 47
); then
    ok "Critic #3, #4a, Wave 3 #4, Wave 4 #3 & v1.3.1 [F1]/[F3]: K-3 port avoidance, ipcert sync/rollback, defer-apply, and version sync passed"
else
    bad "Critic #3 & #4a: bash cert_mode/pre-deploy regression failed (rc=$?)"
fi

if command -v node >/dev/null 2>&1; then
    if node -e '
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const mStr = src.match(/var STR = (\{[\s\S]*?\n  \});/);
const mMsg = src.match(/function msg\(key\) \{[\s\S]*?\n  \}/);
if (!mStr || !mMsg) { console.error("STR/msg not found"); process.exit(1); }
const fn = new Function("lang", mStr[0] + "; var state = { lang }; " + mMsg[0] + "; return msg(\"s2_dns_wrong_bind\", \"45.88.183.244\", \"83.141.80.142\");");
for (const l of ["ru", "en"]) {
  const rendered = fn(l);
  if (/\{[0-9]+\}/.test(rendered)) { console.error("unreplaced placeholder in", l, rendered); process.exit(2); }
  const count = rendered.split("83.141.80.142").length - 1;
  if (count < 2) { console.error("expected 2 occurrences of IP2 in", l, rendered); process.exit(3); }
}
' "$REPO/godns-web/static/setup/setup.js"; then
        ok "v1.3.1 [F4]: setup.js msg() globally replaces repeated {1} placeholders in RU & EN"
    else
        bad "v1.3.1 [F4]: setup.js msg() leaked literal placeholder in s2_dns_wrong_bind"
    fi

    if node -e '
const fs = require("fs");
const uiSrc = fs.readFileSync(process.argv[1], "utf8");
function grab(name) {
  const re = new RegExp("export function " + name + "\\([\\s\\S]*?\\n\\}");
  const m = uiSrc.match(re);
  if (!m) throw new Error("missing " + name);
  return m[0].replace(/^export /, "");
}
const helpers = new Function(
  grab("cleanOwnerLabel") + "\n" +
  grab("formatCertIssuer") + "\n" +
  grab("extractNeighbourPorts") + "\n" +
  "return { cleanOwnerLabel, formatCertIssuer, extractNeighbourPorts };"
)();
const eq = (got, want, label) => {
  const a = JSON.stringify(got), b = JSON.stringify(want);
  if (a !== b) { console.error("FAIL", label, "got:", a, "want:", b); process.exit(1); }
};
eq(helpers.cleanOwnerLabel("xray-linux-amd6 (pid=1783012)"), "Xray", "xray pid");
eq(helpers.cleanOwnerLabel("goVLESS pro (xray-linux-amd6)"), "goVLESS pro", "govless xray suffix");
eq(helpers.cleanOwnerLabel("0.0.0.0 · goVLESS pro (nginx)"), "goVLESS pro", "wildcard prefix + nginx suffix");
eq(helpers.cleanOwnerLabel("[::] · xray-linux-arm64 (pid=44)"), "Xray", "v6 wildcard xray");
eq(helpers.cleanOwnerLabel("nginx (pid=900)"), "nginx", "nginx pid");
eq(helpers.formatCertIssuer("C = US, O = Let\x27s Encrypt, CN = YE2"), "Let\x27s Encrypt (YE2)", "LE X509");
eq(helpers.formatCertIssuer("/C=US/O=Let\x27s Encrypt/CN=E6"), "Let\x27s Encrypt (E6)", "slash X509");
eq(helpers.formatCertIssuer("issuer=C=AT, O=ZeroSSL, CN=ZeroSSL ECC"), "ZeroSSL (ZeroSSL ECC)", "ZeroSSL");
eq(helpers.formatCertIssuer(""), "—", "empty issuer");
eq(
  helpers.extractNeighbourPorts({
    summary: "* (:46148 x-ui, :39547 x-ui); 0.0.0.0 (:80 nginx); [::] (:80 nginx); 127.0.0.1 (:5353 local)",
  }),
  [":80", ":46148", ":39547"],
  "summary dedupe + loopback filter"
);
eq(
  helpers.extractNeighbourPorts({
    ports: [
      { ip: "0.0.0.0", port: 80, proto: "tcp" },
      { ip: "::", port: 80, proto: "tcp" },
      { ip: "0.0.0.0", port: 443, proto: "tcp" },
      { ip: "127.0.0.1", port: 9000, proto: "tcp" },
    ],
  }),
  [":443", ":80"],
  "structured ports dedupe + 443 first"
);
' "$REPO/godns-web/static/ui.js"; then
        ok "v1.3.2: ui.js cleanOwnerLabel, formatCertIssuer & extractNeighbourPorts unit assertions passed"
    else
        bad "v1.3.2: ui.js helper unit assertions failed"
    fi
fi

echo ""
echo "== 7. v1.3.3 Wave 2: querydb.py SQLite WAL engine & SSE live logs APIs =="

W14="$WORK/w14"
mkdir -p "$W14/opt" "$W14/etc/webui" "$W14/var" "$W14/run" "$W14/static/lang"
printf '{"godns_version":"1.3.3","domain":"dns.example.org","doh_port":"443","dot_port":"853","dot_enabled":"yes","doh_path":"dns-query","webui_port":"9445","webui_local_port":"8642","webui_path":"W14SecretPath","webui_trust_tunnel":"no","webui_public_enabled":"yes","query_log":"on"}\n' > "$W14/opt/config.json"
printf '{"users":[{"id":"u_00000001","name":"Alice","slug":"alice"},{"id":"u_00000002","name":"Bob","slug":"bob"},{"id":"u_00000003","name":"Carol","slug":"carol"},{"id":"u_00000004","name":"Dave","slug":"dave"},{"id":"u_00000005","name":"Eve","slug":"eve"}]}\n' > "$W14/etc/users.json"
printf '{}\n' > "$W14/static/lang/ru.json"
printf '{}\n' > "$W14/static/lang/en.json"
printf '<!doctype html><html><head></head><body>ok</body></html>\n' > "$W14/static/index.html"
printf 'W14TestEmergToken1234567890abcd\n' > "$W14/etc/webui/token"
chmod 600 "$W14/etc/webui/token"

if GODNS_DIR="$W14/opt" \
   GODNS_ETC="$W14/etc" \
   GODNS_CONFIG="$W14/opt/config.json" \
   GODNS_STATS_DIR="$W14/var" \
   GODNS_STATS_FILE="$W14/var/stats.tsv" \
   GODNS_USERS_FILE="$W14/etc/users.json" \
   GODNS_WEB_STATIC="$W14/static" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_TOKEN_FILE="$W14/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$W14/etc/webui/password.json" \
   GODNS_WEB_APPEARANCE_FILE="$W14/etc/webui/appearance.json" \
   GODNS_WEB_SESSIONS_FILE="$W14/run/sessions.json" \
   GODNS_QUERYLOG_DB="$W14/var/querylog.db" \
   GODNS_QLOG_SOCK="$W14/run/godns/q.sock" \
   REPO_PATH="$REPO" \
   W14_DIR="$W14" \
   python3 - <<'PYW14'
import http.client
import importlib.util
import json
import os
import random
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

repo = Path(os.environ["REPO_PATH"])
w14 = Path(os.environ["W14_DIR"])
failures = []

def check(name, cond, detail=""):
    if cond:
        print(f"  [ok] {name}")
    else:
        print(f"  [FAIL] {name} :: {detail}")
        failures.append(name)

# 1. Load querydb.py directly (must NOT auto-start collector on import)
q_spec = importlib.util.spec_from_file_location("godns_querydb_w14", str(repo / "godns-web" / "querydb.py"))
qmod = importlib.util.module_from_spec(q_spec)
q_spec.loader.exec_module(qmod)

sock_p = Path(os.environ["GODNS_QLOG_SOCK"])
db_p = Path(os.environ["GODNS_QUERYLOG_DB"])
    # Guard macOS 104-byte sun_path limit if TMPDIR is unusually long
if len(str(sock_p).encode("utf-8")) > 95:
    short_dir = Path(tempfile.mkdtemp(prefix="gdq_", dir="/tmp"))
    sock_p = short_dir / "godns" / "q.sock"
    os.environ["GODNS_QLOG_SOCK"] = str(sock_p)
else:
    short_dir = None

check("W2-01: importing querydb.py does NOT create socket or DB automatically",
      not sock_p.exists() and not db_p.exists(), (sock_p.exists(), db_p.exists()))

def send_dgram(tx_sock, path_str, payload: bytes) -> None:
    while True:
        try:
            tx_sock.sendto(payload, path_str)
            return
        except OSError as exc:
            if exc.errno in (11, 35, 55, 105):
                time.sleep(0.002)
            else:
                raise

# 2. Direct QueryDB: 10,000 queries over AF_UNIX SOCK_DGRAM (500 domains, 5 users)
qdb = qmod.QueryDB(
    db_path=db_p,
    sock_path=sock_p,
    users_file=Path(os.environ["GODNS_USERS_FILE"]),
    max_mb=1024,
)
qdb.start()
try:
    check("W2-02: DB mode=0600, sock mode=0660, sock dir mode=0750",
          (os.stat(db_p).st_mode & 0o777) == 0o600
          and (os.stat(sock_p).st_mode & 0o777) == 0o660
          and (os.stat(sock_p.parent).st_mode & 0o777) == 0o750,
          (oct(os.stat(db_p).st_mode), oct(os.stat(sock_p).st_mode), oct(os.stat(sock_p.parent).st_mode)))

    domains = [f"sub{i}.service{i%50}.example{i%10}.com" for i in range(500)]
    domains[0] = "r1.sn-abc.googlevideo.com"
    domains[1] = "www.youtube.com"
    uids = [f"u_0000000{i}" for i in range(1, 6)]
    tx = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    rng = random.Random(17)
    try:
        for idx in range(10000):
            uid = uids[idx % 5]
            ip = f"10.10.0.{(idx % 5) + 1}:53123" if idx % 2 == 0 else f"[2a12:5940:a0::{(idx % 5) + 1}]:44321"
            proto = "DoH" if idx % 2 == 0 else "DoT"
            dom = domains[rng.randrange(500)]
            qtype = 65 if idx % 10 == 0 else (28 if idx % 3 == 0 else 1)
            rcode = 3 if idx % 10 == 7 else 0
            r = idx % 20
            if r < 11:
                kind, backend, blk, alw, frule = "ups", "cloudflare-dot", "0", "0", ""
            elif r < 16:
                kind, backend, blk, alw, frule = "cache", "", "0", "0", ""
            elif r < 18:
                kind, backend, blk, alw, frule = "self", "", "1", "0", "oisd-big"
            elif r == 18:
                kind, backend, blk, alw, frule = "self", "", "1", "0", "custom"
            else:
                kind, backend, blk, alw, frule = "ups", "quad9-dot", "0", "1", "custom"
            msg = f"v1\t{kind}\t{uid}\t{ip}\t{proto}\t{dom}\t{qtype}\t{rcode}\t300\t{rng.randint(100, 25000)}\t{backend}\t{blk}\t{alw}\t{frule}".encode()
            send_dgram(tx, str(sock_p), msg)
            if idx % 200 == 199:
                time.sleep(0.002)
        # Also send malformed datagrams (must be ignored safely without crashing collector)
        for bad_dg in (b"v2\tbad", b"v1\tonly\tfew", b"v1\tups\t_admin\t1.2.3.4\tDoH\t\t1\t0\t0\t0\tcf\t0\t0\t", b"v1\tups\t_admin\t1.2.3.4\tDoH\tbad\x01dom\t1\t0\t0\t0\tcf\t0\t0\t"):
            send_dgram(tx, str(sock_p), bad_dg)
    finally:
        tx.close()

    deadline = time.monotonic() + 8.0
    while qdb.bus.seq < 10000 and time.monotonic() < deadline:
        time.sleep(0.01)
    qdb.flush(checkpoint=True)
    st = qdb.storage_status()
    check("W2-03: 10,000 AF_UNIX datagrams ingested cleanly with bytes_per_row < 90",
          st["rows_count"] == 10000 and st["unique_domains"] == 500
          and 0 < st["bytes_per_row"] < 90.0 and st["total_1m"] == 10000
          and st["blocked_1m"] == 1500 and st["cached_1m"] == 2500,
          (st["rows_count"], st["unique_domains"], st["bytes_per_row"], st["total_1m"]))

    # Filtered search latency < 15 ms & accuracy
    for label, kw, pred in [
        ("user", {"user": "u_00000002"}, lambda it: it["user_id"] == "u_00000002" and it["user_name"] == "Bob"),
        ("substr", {"q": "youtube"}, lambda it: "youtube" in it["domain"]),
        ("wildcard", {"q": "*.googlevideo.com"}, lambda it: it["domain"].endswith(".googlevideo.com") or it["domain"] == "googlevideo.com"),
        ("outcome_blk", {"outcome": "blocked"}, lambda it: it["outcome"] in ("blocked_list", "blocked_custom")),
        ("qtype_https", {"qtype": "HTTPS"}, lambda it: it["qtype"] == "HTTPS"),
        ("ip_v6", {"ip": "2a12:5940:a0::3"}, lambda it: it["ip"] == "2a12:5940:a0::3"),
        ("q_ip", {"q": "10.10.0.4"}, lambda it: it["ip"] == "10.10.0.4"),
    ]:
        t0 = time.perf_counter()
        res = qdb.query_logs(**kw, limit=150)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        check(f"W2-04: query_logs({label}) < 15 ms and accurate",
              dt_ms < 15.0 and len(res["items"]) > 0 and all(pred(x) for x in res["items"]),
              (round(dt_ms, 2), len(res["items"]), res["items"][0] if res["items"] else None))

    # Cursor pagination & SQL injection resistance
    p1 = qdb.query_logs(limit=40)
    p2 = qdb.query_logs(before_id=p1["next_before_id"], limit=40)
    sqli = qdb.query_logs(q="'; DROP TABLE queries; --", user="u_1' OR '1'='1")
    check("W2-05: before_id pagination is disjoint/descending and SQLi payload is harmless",
          p1["has_more"] is True and len(p1["items"]) == 40 and len(p2["items"]) == 40
          and p1["items"][-1]["id"] > p2["items"][0]["id"]
          and not (set(i["id"] for i in p1["items"]) & set(i["id"] for i in p2["items"]))
          and sqli["items"] == [] and qdb.storage_status()["rows_count"] == 10000,
          (p1["next_before_id"], len(p2["items"]), sqli["items"]))

    # top_domains analytics
    t0 = time.perf_counter()
    top = qdb.top_domains(window="24h", limit=50)
    dt_top = (time.perf_counter() - t0) * 1000.0
    check("W2-06: top_domains returns top domains, blocked_domains, and clients with user_name",
          dt_top < 50.0 and len(top["domains"]) == 50 and len(top["blocked_domains"]) > 0
          and len(top["clients"]) == 5
          and all(c["user_name"] in ("Alice", "Bob", "Carol", "Dave", "Eve") for c in top["clients"]),
          (round(dt_top, 2), len(top["domains"]), len(top["blocked_domains"]), top["clients"][:2]))

    # [S2] Verify EXPLAIN QUERY PLAN on outcome="blocked" & windowed top_domains
    _rconn = qdb._get_reader_conn()
    _blk_sql, _blk_prm, _, _ = qdb._build_query_ids_sql(
        min_id=0, before_id=0, cids=None, q_dids=None, q_d_sql="", q_d_params=[], q_cids=None,
        outcomes=(qmod.OUTCOME_BLOCKED_LIST, qmod.OUTCOME_BLOCKED_CUSTOM), qtype_num=None, fetch_limit=151,
    )
    _blk_plan = " | ".join(r[3] for r in _rconn.execute("EXPLAIN QUERY PLAN " + _blk_sql, _blk_prm).fetchall())
    _top_sql, _top_prm = qdb._build_top_domains_sql(min_id=5000, cids=None, outcomes=None, limit=50)
    _top_plan = " | ".join(r[3] for r in _rconn.execute("EXPLAIN QUERY PLAN " + _top_sql, _top_prm).fetchall())
    check("W2-S2: EXPLAIN QUERY PLAN uses COVERING INDEX idx_q_outcome (UNION ALL) & PK tail scan (never idx_q_domain)",
          "COVERING INDEX idx_q_outcome" in _blk_plan and "UNION ALL" in _blk_plan
          and "INTEGER PRIMARY KEY (rowid>?)" in _top_plan and "idx_q_domain" not in _top_plan,
          (_blk_plan, _top_plan))

    # Quota ring pruning + disk safety reserve
    qdb.set_config(max_bytes_override=550 * 1024)
    qdb.flush(checkpoint=True)
    st_pr = qdb.storage_status()
    check("W2-07: incremental ring pruning shrinks DB below cap without dropping newest rows",
          1000 < st_pr["rows_count"] < 10000 and st_pr["total_bytes"] <= 550 * 1024,
          (st_pr["rows_count"], st_pr["total_bytes"]))

    qdb._safety_reserve_override = st_pr["disk_free_bytes"] + 10 * 1024 * 1024
    st_sr = qdb.storage_status()
    check("W2-08: disk-full safety reserve clamps effective_max_bytes to 0",
          st_sr["effective_max_bytes"] == 0, st_sr["effective_max_bytes"])
    qdb._safety_reserve_override = None

    # [S4] Wire & attribution regressions: _dot user, dnsdist 2.x protos, ttl=-1, allowed_flag source preservation
    p_dot = qmod.parse_datagram("v1\tups\t_dot\t2001:db8::9\tDoTCP\tdot.example.org\t1\t3\t-1\t900\tquad9-dot\t0\t1\tallow")
    p_cache_alw = qmod.parse_datagram("v1\tcache\t_dot\t10.0.0.9:53\tDNS over HTTPS\tcached.example.org\t1\t0\t60\t80\t\t0\t1\tallow_imp")
    check("W2-S4: _norm_proto handles dnsdist 2.x strings, ttl=-1 preserved, allowed_flag keeps upstream/cache source",
          p_dot is not None and p_dot["proto"] == "Do53" and p_dot["ttl"] == -1
          and p_dot["outcome"] == qmod.OUTCOME_ALLOWED_RULE and p_dot["source"] == "quad9-dot"
          and p_cache_alw is not None and p_cache_alw["proto"] == "DoH" and p_cache_alw["source"] == "cache"
          and qmod._norm_proto("DoUDP") == "Do53" and qmod._norm_proto("DoH3") == "DoH"
          and qmod._norm_proto("DNS over TLS") == "DoT" and qmod._norm_proto("DNS over QUIC") == "DoQ",
          (p_dot, p_cache_alw))
    ev_dot = qdb.ingest_datagram("v1\tups\t_dot\t2001:db8::9\tDNS over TLS\tdot-user.example.org\t1\t3\t-1\t400\tcf-dot\t0\t0\t")
    qdb.flush(checkpoint=True)
    res_dot = qdb.query_logs(user="dot", limit=10)
    check("W2-S4: _dot resolves to ('DoT', 'dot') and user='dot' filter matches _dot rows",
          ev_dot is not None and ev_dot["user_name"] == "DoT" and ev_dot["user_slug"] == "dot"
          and ev_dot["ttl"] == -1 and len(res_dot["items"]) == 1
          and res_dot["items"][0]["user_name"] == "DoT",
          (ev_dot, res_dot["items"]))

    # clear() truncates tables cleanly
    qdb.clear()
    st_cl = qdb.storage_status()
    check("W2-09: clear() empties queries and unique_domains cleanly",
          st_cl["rows_count"] == 0 and st_cl["unique_domains"] == 0 and st_cl["ram_rows"] == 0,
          (st_cl["rows_count"], st_cl["unique_domains"], st_cl["ram_rows"]))
finally:
    qdb.stop()

# 3. max_mb=0 RAM-only mode (no SQLite DB file created)
ram_db_p = w14 / "var" / "ram_only.db"
ram_qdb = qmod.QueryDB(db_path=ram_db_p, users_file=Path(os.environ["GODNS_USERS_FILE"]), max_mb=0)
for i in range(15):
    ram_qdb.ingest_datagram(f"v1\tups\tu_00000001\t10.0.0.1:5000\tDoH\tram{i}.example.net\t1\t0\t60\t800\tcf\t0\t0\t")
ram_res = ram_qdb.query_logs(q="ram", limit=50)
ram_top = ram_qdb.top_domains(window="24h", limit=10)
ram_st = ram_qdb.storage_status()
check("W2-10: max_mb=0 RAM-only mode creates no DB file and serves query_logs/top_domains from RAM",
      not ram_db_p.exists() and ram_res["source"] == "ram" and len(ram_res["items"]) == 15
      and ram_top["source"] == "ram" and len(ram_top["domains"]) == 10
      and ram_st["max_mb"] == 0 and ram_st["effective_max_bytes"] == 0,
      (ram_db_p.exists(), ram_res["source"], len(ram_res["items"]), ram_st["effective_max_bytes"]))
ram_qdb.stop()

# [B1] Safe parent dir chmod/chown guard + stale symlink sock + refused symlink db_path
b1_dir = Path(tempfile.mkdtemp(prefix="gdb1_", dir="/tmp"))
try:
    os.chmod(b1_dir, 0o755)
    b1_sock = b1_dir / "custom.sock"
    b1_sock.symlink_to("/tmp/nonexistent-stale-target")
    b1_db = b1_dir / "b1.db"
    b1_qdb = qmod.QueryDB(db_path=b1_db, sock_path=b1_sock, users_file=Path(os.environ["GODNS_USERS_FILE"]), max_mb=128)
    b1_qdb.start()
    try:
        check("W2-B1: custom sock_path keeps pre-existing 0755 parent untouched and unlinks stale symlink",
              (os.stat(b1_dir).st_mode & 0o777) == 0o755
              and (os.stat(b1_sock).st_mode & 0o777) == 0o660,
              (oct(os.stat(b1_dir).st_mode), oct(os.stat(b1_sock).st_mode)))
    finally:
        b1_qdb.stop()

    sym_db = b1_dir / "sym.db"
    sym_db.symlink_to(b1_dir / "target.db")
    sym_refused = False
    try:
        qmod.QueryDB(db_path=sym_db, max_mb=128)
    except OSError:
        sym_refused = True
    check("W2-B1: symlinked db_path is refused with OSError", sym_refused, sym_refused)
finally:
    import shutil as _shutil_b1
    _shutil_b1.rmtree(b1_dir, ignore_errors=True)

# 4. Server HTTP + SSE endpoint tests
s_spec = importlib.util.spec_from_file_location("godns_server_w14", str(repo / "godns-web" / "server.py"))
srv = importlib.util.module_from_spec(s_spec)
s_spec.loader.exec_module(srv)

srv_qdb = srv.reset_query_db(db_path=db_p, sock_path=sock_p, users_file=Path(os.environ["GODNS_USERS_FILE"]), max_mb=1024)
srv_qdb.start()

loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
threading.Thread(target=loc_srv.serve_forever, daemon=True).start()

tok = srv.admin_token()
H_AUTH = {"X-GoDNS-Token": tok}
H_WRITE = {"X-GoDNS-Token": tok, "X-GoDNS-Admin": "1"}

def req(path, method="GET", headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=10)
    try:
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", "replace")
        return resp.status, data, dict(resp.getheaders())
    finally:
        conn.close()

try:
    # Unauthenticated 401 on ALL new endpoints (and zero SSE semaphore leak!)
    for ep, meth in [
        ("/api/logs/stream", "GET"),
        ("/api/logs/queries", "GET"),
        ("/api/logs/top", "GET"),
        ("/api/logs/storage", "GET"),
        ("/api/logs/storage", "POST"),
        ("/api/logs/clear", "POST"),
    ]:
        st_u, _, _ = req(ep, method=meth, body=({"max_mb": 512} if meth == "POST" else None))
        check(f"W2-11: unauthenticated {meth} {ep} returns 401", st_u == 401, st_u)

    # Authenticated POST without X-GoDNS-Admin write guard -> 403
    st_wg1, _, _ = req("/api/logs/storage", method="POST", headers=H_AUTH, body={"max_mb": 512})
    st_wg2, _, _ = req("/api/logs/clear", method="POST", headers=H_AUTH, body={})
    check("W2-12: authenticated POST /api/logs/storage & /api/logs/clear without X-GoDNS-Admin return 403",
          st_wg1 == 403 and st_wg2 == 403, (st_wg1, st_wg2))

    # Helper to read one SSE event from an open HTTPResponse
    def read_sse_event(fp):
        ev_name = ""
        ev_id = ""
        data_lines = []
        while True:
            raw_line = fp.readline()
            if not raw_line:
                return None
            line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
            if line == "":
                if ev_name or data_lines:
                    return ev_name, ev_id, "\n".join(data_lines)
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("id:"):
                ev_id = line[3:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())

    # Live SSE test: hello + initial pulse + live datagram pushed in < 100 ms + since_seq replay
    c_sse = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=5)
    c_sse.request("GET", "/api/logs/stream", headers=H_AUTH)
    r_sse = c_sse.getresponse()
    ct_sse = r_sse.getheader("Content-Type") or ""
    ev_h = read_sse_event(r_sse.fp)
    h_data = json.loads(ev_h[2]) if ev_h else {}
    ev_p = read_sse_event(r_sse.fp)

    tx_live = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    t_push0 = time.perf_counter()
    tx_live.sendto(b"v1\tups\tu_00000001\t198.51.100.7:54321\tDoH\tlive-stream.example.com\t1\t0\t120\t4200\tcloudflare-dot\t0\t0\t", str(sock_p))
    ev_q = read_sse_event(r_sse.fp)
    while ev_q is not None and ev_q[0] == "pulse":
        ev_q = read_sse_event(r_sse.fp)
    dt_sse_ms = (time.perf_counter() - t_push0) * 1000.0
    q_data = json.loads(ev_q[2]) if ev_q else {}
    r_sse.close()
    c_sse.close()

    check("W2-13: GET /api/logs/stream emits hello + pulse and pushes live datagram in < 100 ms",
          r_sse.status == 200 and "text/event-stream" in ct_sse
          and ev_h is not None and ev_h[0] == "hello" and h_data.get("resync") is False
          and ev_p is not None and ev_p[0] == "pulse"
          and ev_q is not None and ev_q[0] == "queries" and dt_sse_ms < 100.0
          and len(q_data.get("items") or []) == 1
          and q_data["items"][0]["domain"] == "live-stream.example.com"
          and q_data["items"][0]["user_name"] == "Alice"
          and q_data["items"][0]["ip"] == "198.51.100.7",
          (r_sse.status, ct_sse, round(dt_sse_ms, 2), ev_h, ev_p and ev_p[0], q_data))

    last_seq = int(q_data["seq"])
    # Send 3 datagrams while client is disconnected, then reconnect with since_seq
    for k in range(3):
        tx_live.sendto(f"v1\tself\tu_00000002\t198.51.100.8:5555\tDoT\tmissed-{k}.ads.test\t1\t3\t0\t120\t\t1\t0\toisd-big".encode(), str(sock_p))
    deadline = time.monotonic() + 2.0
    while srv_qdb.bus.seq < last_seq + 3 and time.monotonic() < deadline:
        time.sleep(0.005)
    tx_live.close()

    c_rep = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=5)
    c_rep.request("GET", f"/api/logs/stream?since_seq={last_seq}", headers=H_AUTH)
    r_rep = c_rep.getresponse()
    rep_h = read_sse_event(r_rep.fp)
    rep_p = read_sse_event(r_rep.fp)
    rep_q = read_sse_event(r_rep.fp)
    rep_items = json.loads(rep_q[2])["items"] if rep_q else []
    r_rep.close()
    c_rep.close()
    check("W2-14: GET /api/logs/stream?since_seq= replays all 3 missed queries atomically",
          r_rep.status == 200 and rep_h is not None and rep_h[0] == "hello"
          and json.loads(rep_h[2]).get("resync") is False
          and rep_p is not None and rep_p[0] == "pulse"
          and rep_q is not None and rep_q[0] == "queries"
          and [x["domain"] for x in rep_items] == ["missed-0.ads.test", "missed-1.ads.test", "missed-2.ads.test"],
          (rep_h, rep_p and rep_p[0], [x["domain"] for x in rep_items]))

    # Allow prior 2 closed test SSE sockets to release slots automatically via TCP EOF detection
    time.sleep(0.3)

    # 16-client SSE cap -> 17th receives 503 with Connection: close, then slots release cleanly without events
    held_conns = []
    try:
        for _ in range(16):
            cc = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=5)
            cc.request("GET", "/api/logs/stream", headers=H_AUTH)
            rr = cc.getresponse()
            assert rr.status == 200, rr.status
            _ = read_sse_event(rr.fp)  # consume hello so slot is definitely held
            held_conns.append((cc, rr))
        st_17, _, hdrs_17 = req("/api/logs/stream", headers=H_AUTH)
        check("W2-15: 17th concurrent SSE client rejected with 503 and Connection: close",
              st_17 == 503 and (hdrs_17.get("Connection") or hdrs_17.get("connection") or "").lower() == "close",
              (st_17, hdrs_17))
    finally:
        for cc, rr in held_conns:
            try:
                rr.close()
            except Exception:
                pass
            try:
                cc.close()
            except Exception:
                pass
    # Disconnected idle clients MUST release their semaphore slots automatically via peer EOF probe
    reacquired = False
    for _ in range(30):
        c_ok = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=3)
        r_ok = None
        try:
            c_ok.request("GET", "/api/logs/stream", headers=H_AUTH)
            r_ok = c_ok.getresponse()
            if r_ok.status == 200:
                _ = read_sse_event(r_ok.fp)
                reacquired = True
                break
        finally:
            if r_ok is not None:
                try:
                    r_ok.close()
                except Exception:
                    pass
            c_ok.close()
        time.sleep(0.05)
    check("W2-16: idle SSE semaphore slots release cleanly after clients disconnect (no synthetic wakeup needed)",
          reacquired, reacquired)
    # Ingest 1 cache event to cover cache outcome + verify flush
    srv_qdb.ingest_datagram("v1\tcache\t_admin\t127.0.0.1:53\tDo53\twake-sse.test\t1\t0\t60\t50\t\t0\t0\t")

    srv_qdb.flush(checkpoint=True)

    # HTTP GET /api/logs/queries, /api/logs/top, /api/logs/storage
    st_q, b_q, _ = req("/api/logs/queries?user=u_00000002&outcome=blocked", headers=H_AUTH)
    d_q = json.loads(b_q)["data"]
    st_t, b_t, _ = req("/api/logs/top?window=24h&limit=10", headers=H_AUTH)
    d_t = json.loads(b_t)["data"]
    st_s, b_s, _ = req("/api/logs/storage", headers=H_AUTH)
    d_s = json.loads(b_s)["data"]
    st_qbad, _, _ = req("/api/logs/queries?limit=999", headers=H_AUTH)
    check("W2-17: GET /api/logs/queries, /api/logs/top, /api/logs/storage return 200 and validate limit",
          st_q == 200 and len(d_q["items"]) == 3
          and st_t == 200 and len(d_t["domains"]) >= 4 and len(d_t["blocked_domains"]) == 3
          and st_s == 200 and d_s["rows_count"] >= 5 and st_qbad == 400,
          (st_q, len(d_q.get("items") or []), st_t, st_s, st_qbad))

    # POST /api/logs/storage valid (5120 MB, 0 MB) + invalid -> 400
    st_set5g, b_set5g, _ = req("/api/logs/storage", method="POST", headers=H_WRITE, body={"max_mb": 5120, "live_enabled": True})
    d_set5g = json.loads(b_set5g)["data"]
    raw_cfg_5g = json.loads(Path(os.environ["GODNS_CONFIG"]).read_text(encoding="utf-8"))
    check("W2-18/N2: POST /api/logs/storage persists string querylog_max_mb='5120' in config.json and updates live QueryDB",
          st_set5g == 200 and d_set5g["max_mb"] == 5120 and raw_cfg_5g.get("querylog_max_mb") == "5120",
          (st_set5g, d_set5g.get("max_mb"), repr(raw_cfg_5g.get("querylog_max_mb"))))

    for bad_mb in (-1, 10, 63, 102401, True, "abc"):
        st_bm, _, _ = req("/api/logs/storage", method="POST", headers=H_WRITE, body={"max_mb": bad_mb})
        check(f"W2-19: POST /api/logs/storage rejects invalid max_mb={bad_mb!r} (400)", st_bm == 400, st_bm)

    # GET /api/logs/status < 10 ms and ZERO bridge.sh fork on hot path + legacy keys intact
    _orig_bd = srv.bridge_data
    _bd_calls = []
    def _spy_bd(action, *a, **kw):
        _bd_calls.append(action)
        return _orig_bd(action, *a, **kw)
    srv.bridge_data = _spy_bd
    try:
        t0 = time.perf_counter()
        st_ls, b_ls, _ = req("/api/logs/status", headers=H_AUTH)
        dt_ls_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        srv.bridge_data = _orig_bd
    d_ls = json.loads(b_ls)["data"]
    rq0 = (d_ls.get("recent_queries") or [{}])[0]
    legacy_keys = {"age", "client", "name", "type", "rcode", "server", "lat_ms"}
    check("W2-20: GET /api/logs/status responds in < 10 ms with ZERO bridge.sh forks and preserves legacy recent_queries keys",
          st_ls == 200 and dt_ls_ms < 10.0 and len(_bd_calls) == 0
          and legacy_keys.issubset(set(rq0.keys()))
          and isinstance(d_ls.get("storage"), dict) and d_ls["storage"]["max_mb"] == 5120,
          (st_ls, round(dt_ls_ms, 2), _bd_calls, set(rq0.keys())))

    # [S1] Cross-thread keep-alive reader safety across POST /api/logs/clear (zero HTTP 500 ProgrammingError)
    ka_a = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=5)
    try:
        ka_a.request("GET", "/api/logs/queries?limit=10", headers=H_AUTH)
        ra1 = ka_a.getresponse()
        _ = ra1.read()
        ka_sock1 = id(ka_a.sock)

        # POST /api/logs/clear on separate connection B
        st_clr, b_clr, _ = req("/api/logs/clear", method="POST", headers=H_WRITE, body={})
        d_clr = json.loads(b_clr)["data"]
        check("W2-21: POST /api/logs/clear empties history cleanly",
              st_clr == 200 and d_clr["rows_count"] == 0 and d_clr["ram_rows"] == 0,
              (st_clr, d_clr.get("rows_count"), d_clr.get("ram_rows")))

        # Reuse keep-alive connection A (same worker thread!) -> MUST return 200 OK
        ka_a.request("GET", "/api/logs/queries?limit=10", headers=H_AUTH)
        ra2 = ka_a.getresponse()
        ba2 = ra2.read().decode("utf-8", "replace")
        check("W2-S1: keep-alive worker thread survives cross-thread POST /api/logs/clear with 200 OK",
              ra1.status == 200 and ra2.status == 200 and ka_sock1 == id(ka_a.sock)
              and json.loads(ba2)["data"]["items"] == [],
              (ra1.status, ra2.status, ba2[:160]))
    finally:
        ka_a.close()

    # [S3] Switching persisted DB -> max_mb=0 unlinks querylog.db/-wal/-shm while preserving live RAM ring
    srv_qdb.ingest_datagram("v1\tups\tu_00000001\t198.51.100.9:5555\tDoH\tpersist-then-ram.test\t1\t0\t60\t400\tcf\t0\t0\t")
    srv_qdb.flush(checkpoint=True)
    assert db_p.exists()
    st_to0, b_to0, _ = req("/api/logs/storage", method="POST", headers=H_WRITE, body={"max_mb": 0})
    d_to0 = json.loads(b_to0)["data"]
    st_qram, b_qram, _ = req("/api/logs/queries?q=persist-then-ram", headers=H_AUTH)
    d_qram = json.loads(b_qram)["data"]
    check("W2-S3: POST /api/logs/storage max_mb=0 unlinks querylog.db, reports total_bytes==0, and preserves RAM ring",
          st_to0 == 200 and not db_p.exists() and d_to0["total_bytes"] == 0 and d_to0["max_mb"] == 0
          and st_qram == 200 and d_qram["source"] == "ram" and len(d_qram["items"]) == 1,
          (st_to0, db_p.exists(), d_to0.get("total_bytes"), d_qram))

    # [N1] Confirm _sse_peer_closed uses select.poll() (no FD_SETSIZE=1024 crash)
    import inspect as _insp
    sse_probe_src = _insp.getsource(srv.WebHandler._sse_peer_closed)
    check("W2-N1: _sse_peer_closed uses select.poll() when available",
          "select.poll()" in sse_probe_src, sse_probe_src[:120])
finally:
    srv.stop_query_db()
    loc_srv.shutdown()
    loc_srv.server_close()
    if short_dir is not None:
        import shutil
        shutil.rmtree(short_dir, ignore_errors=True)

if failures:
    print("W14 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW14
then
    ok "v1.3.3 Wave 2: querydb.py WAL engine, SSE stream, 16-slot cap & fast logs APIs passed"
else
    bad "v1.3.3 Wave 2: querydb/SSE verification failed (see details above)"
fi

echo ""
echo "== v1.3.4 Wave 3 Backend: Camera-ready .mobileconfig route & instant connect QR payloads =="
W3_PROF="$WORK/v134_w3_prof"
mkdir -p "$W3_PROF/etc/webui" "$W3_PROF/etc/tls/ip/current" "$W3_PROF/etc/certs" "$W3_PROF/opt" "$W3_PROF/var" "$W3_PROF/run"
chmod 0750 "$W3_PROF/etc"
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$W3_PROF/etc/certs/privkey.pem" \
    -out "$W3_PROF/etc/certs/fullchain.pem" \
    -subj "/CN=dns.example.org" \
    -addext "subjectAltName=DNS:dns.example.org,DNS:*.dns.example.org,IP:198.51.100.10" \
    -days 30 >/dev/null 2>&1
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$W3_PROF/etc/certs/single_privkey.pem" \
    -out "$W3_PROF/etc/certs/single_fullchain.pem" \
    -subj "/CN=dns.example.org" \
    -addext "subjectAltName=DNS:dns.example.org" \
    -days 30 >/dev/null 2>&1
cp "$W3_PROF/etc/certs/fullchain.pem" "$W3_PROF/etc/tls/ip/current/fullchain.pem"
cp "$W3_PROF/etc/certs/privkey.pem" "$W3_PROF/etc/tls/ip/current/privkey.pem"

if GODNS_ETC="$W3_PROF/etc" \
   GODNS_DIR="$W3_PROF/opt" \
   GODNS_CONFIG="$W3_PROF/opt/config.json" \
   GODNS_STATS_DIR="$W3_PROF/var" \
   GODNS_STATS_FILE="$W3_PROF/var/stats.tsv" \
   GODNS_USER_STATS_FILE="$W3_PROF/var/user_stats.tsv" \
   GODNS_USERS_FILE="$W3_PROF/etc/users.json" \
   GODNS_FILTERS_ETC="$W3_PROF/etc/filters" \
   GODNS_FILTERS_VAR="$W3_PROF/var/filters" \
   GODNS_WEB_DIR="$REPO/godns-web" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_STATIC="$REPO/godns-web/static" \
   GODNS_WEB_TOKEN_FILE="$W3_PROF/etc/webui/token" \
   GODNS_WEB_PROFILE_SECRET_FILE="$W3_PROF/etc/webui/profile.key" \
   GODNS_WEB_PASSWORD_FILE="$W3_PROF/etc/webui/password.json" \
   GODNS_WEB_SESSIONS_FILE="$W3_PROF/run/web-sessions.json" \
   GODNS_WEB_APPEARANCE_FILE="$W3_PROF/etc/webui/appearance.json" \
   GODNS_WEB_BOT_ENV="$W3_PROF/etc/bot.env" \
   GODNS_TLS_IP_DIR="$W3_PROF/etc/tls/ip" \
   GODNS_PUBLIC_IPS="203.0.113.20,198.51.100.10,2001:db8::20" \
   python3 - "$REPO" "$W3_PROF" <<'PYW3P'
import http.client, importlib.util, json, os, plistlib, re, ssl, sys, threading, urllib.parse
from pathlib import Path

repo, w3 = sys.argv[1], sys.argv[2]
failures = []
def check(label, cond, detail=""):
    if cond:
        print(f"  ✓ {label}")
    else:
        print(f"  ✗ {label}: {detail}")
        failures.append(label)

cfg_path = Path(w3) / "opt" / "config.json"
users_path = Path(w3) / "etc" / "users.json"
cert_p = str(Path(w3) / "etc" / "certs" / "fullchain.pem")
key_p = str(Path(w3) / "etc" / "certs" / "privkey.pem")
WPATH = "CamProfPath98765"

# Bind ephemeral TLS port first by writing initial config after server starts
cfg_base = {
    "domain": "dns.example.org",
    "cert_mode": "domain",
    "cert_path": cert_p,
    "key_path": key_p,
    "doh_port": "443",
    "doh_path": "/AdminRootPath01",
    "dot_enabled": "yes",
    "dot_port": "853",
    "bind_ip": "203.0.113.20",
    "bind_ip6": "2001:db8::20",
    "webui_public_enabled": "yes",
    "webui_trust_tunnel": "no",
    "webui_path": WPATH,
    "webui_port": "9445",
}
cfg_path.write_text(json.dumps(cfg_base), encoding="utf-8")

users_doc = {
    "version": 1,
    "users": [
        {
            "id": "u_11223344",
            "name": "iPhone Vitaly",
            "slug": "iphone-vitaly",
            "token": "UserTokInitial11",
            "path": "dns/UserTokInitial11",
            "enabled": True,
            "filter_mode": "global",
            "note": "",
            "created_at": "2026-01-01T00:00:00Z",
        },
        {
            "id": "u_55667788",
            "name": "Paused Pad",
            "slug": "paused-pad",
            "token": "PausedUserTok222",
            "path": "dns/PausedUserTok222",
            "enabled": False,
            "filter_mode": "global",
            "note": "",
            "created_at": "2026-01-01T00:00:00Z",
        },
    ],
}
users_path.write_text(json.dumps(users_doc), encoding="utf-8")

spec = importlib.util.spec_from_file_location("srv_w3p", repo + "/godns-web/server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
srv._base_snippets_cached = lambda: {"browsers": "https://dns.example.org/AdminRootPath01", "os": "os-snip", "routers": "rtr-snip"}

loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
pub_srv = srv.PublicTLSServer(("127.0.0.1", 0), srv.WebHandler)
pub_port = pub_srv.server_address[1]
os.environ["GODNS_WEB_PORT"] = str(pub_port)
cfg_base["webui_port"] = str(pub_port)
cfg_path.write_text(json.dumps(cfg_base), encoding="utf-8")

t_loc = threading.Thread(target=loc_srv.serve_forever, daemon=True)
t_pub = threading.Thread(target=pub_srv.serve_forever, daemon=True)
t_loc.start()
t_pub.start()

admin_tok = srv.admin_token()
H_LOC = {"X-GoDNS-Token": admin_tok, "Host": f"127.0.0.1:{loc_port}"}
cli_ssl = ssl._create_unverified_context()

def loc_req(path, method="GET", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=10)
    try:
        c.request(method, path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        set_cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
        return r.status, body, hdrs, set_cookies
    finally:
        c.close()

def pub_req(path, method="GET", headers=None, host_hdr=None):
    c = http.client.HTTPSConnection("127.0.0.1", pub_port, context=cli_ssl, timeout=10)
    try:
        h = dict(headers or {})
        h.setdefault("Host", host_hdr or f"dns.example.org:{pub_port}")
        c.request(method, path, headers=h)
        r = c.getresponse()
        body = r.read()
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        set_cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
        return r.status, body, hdrs, set_cookies
    finally:
        c.close()

try:
    # 1. Connect payload exposes profile_url, profile_public_url, profile_qr_svg, doh_qr_svg, dot_qr_svg, server_ip, server_ip6
    st_c, b_c, _, _ = loc_req("/api/users/connect?id=u_11223344", headers=H_LOC)
    cd = json.loads(b_c)["data"]
    pub_url = cd.get("profile_public_url", "")
    m_tok = re.fullmatch(
        rf"https://dns\.example\.org:{pub_port}/{WPATH}/profile/([0-9a-f]{{32}})/apple\.mobileconfig",
        pub_url,
    )
    key_mode = oct(os.stat(Path(w3) / "etc" / "webui" / "profile.key").st_mode & 0o777)
    etc_mode = oct(os.stat(Path(w3) / "etc").st_mode & 0o777)
    check("W3-01: /api/users/connect exposes profile_url, config-derived profile_public_url, QR SVGs & server IPs (profile.key 0600, etc 0750)",
          st_c == 200
          and cd.get("profile_url", "").startswith("./api/phone/profile?t=")
          and bool(m_tok)
          and "127.0.0.1" not in pub_url
          and "<svg" in cd.get("profile_qr_svg", "")
          and "<svg" in cd.get("doh_qr_svg", "")
          and "<svg" in cd.get("dot_qr_svg", "")
          and cd.get("dot_host") == "iphone-vitaly.dns.example.org"
          and cd.get("server_ip") == "203.0.113.20"
          and cd.get("server_ip6") == "2001:db8::20"
          and cd["ios"]["qr_url"] == pub_url
          and cd["ios"]["svg"] == cd["profile_qr_svg"]
          and key_mode == "0o600"
          and etc_mode == "0o750",
          (st_c, pub_url, cd.get("server_ip"), cd.get("server_ip6"), key_mode, etc_mode))
    user_dl_tok = m_tok.group(1) if m_tok else ""
    pub_path = urllib.parse.urlsplit(pub_url).path

    # dot_qr_svg is empty when dot_enabled=no
    cfg_nodot = dict(cfg_base, dot_enabled="no")
    cfg_path.write_text(json.dumps(cfg_nodot), encoding="utf-8")
    _, b_nd, _, _ = loc_req("/api/users/connect?id=u_11223344", headers=H_LOC)
    cd_nd = json.loads(b_nd)["data"]
    cfg_path.write_text(json.dumps(cfg_base), encoding="utf-8")
    check("W3-02: dot_qr_svg is empty string when dot_enabled=no",
          cd_nd.get("dot_host") == "" and cd_nd.get("dot_qr_svg") == "",
          (cd_nd.get("dot_host"), bool(cd_nd.get("dot_qr_svg"))))

    # 2. Public HTTPS camera-ready route: HEAD + repeated GET -> 200, Apple plist XML, strict headers, ZERO Set-Cookie
    st_hd, b_hd, h_hd, sc_hd = pub_req(pub_path, method="HEAD")
    st_g1, b_g1, h_g1, sc_g1 = pub_req(pub_path, method="GET")
    st_g2, b_g2, _, sc_g2 = pub_req(pub_path, method="GET")
    pl1 = plistlib.loads(b_g1) if st_g1 == 200 else {}
    dns_s = (pl1.get("PayloadContent") or [{}])[0].get("DNSSettings", {})
    check("W3-03: GET & HEAD /<webui_path>/profile/<dl_token>/apple.mobileconfig serve 200 reusable plist with strict headers & zero Set-Cookie",
          st_hd == 200 and len(b_hd) == 0 and len(sc_hd) == 0
          and st_g1 == 200 and st_g2 == 200 and b_g1 == b_g2
          and h_g1.get("content-type") == "application/x-apple-aspen-config"
          and h_g1.get("content-disposition") == 'attachment; filename="godns-iphone-vitaly.mobileconfig"'
          and "no-store" in h_g1.get("cache-control", "")
          and h_g1.get("x-content-type-options") == "nosniff"
          and h_g1.get("referrer-policy") == "no-referrer"
          and len(sc_g1) == 0 and len(sc_g2) == 0
          and dns_s.get("DNSProtocol") == "HTTPS"
          and dns_s.get("ServerURL") == "https://dns.example.org/dns/UserTokInitial11",
          (st_hd, st_g1, st_g2, h_g1, sc_g1, dns_s))

    # 3. Missing webui_path, wrong webui_path, forged/malformed dl_token -> 404; POST -> 401
    st_nopref, _, _, _ = pub_req(f"/profile/{user_dl_tok}/apple.mobileconfig")
    st_badpref, _, _, _ = pub_req(f"/WrongPrefix99/profile/{user_dl_tok}/apple.mobileconfig")
    st_forged, _, _, _ = pub_req(f"/{WPATH}/profile/{'0'*32}/apple.mobileconfig")
    st_badhex, _, _, _ = pub_req(f"/{WPATH}/profile/not-valid-hex/apple.mobileconfig")
    st_post, _, _, _ = pub_req(pub_path, method="POST")
    check("W3-04: missing/wrong webui_path and forged/malformed dl_token return 404; POST rejected (401)",
          st_nopref == 404 and st_badpref == 404 and st_forged == 404 and st_badhex == 404 and st_post == 401,
          (st_nopref, st_badpref, st_forged, st_badhex, st_post))

    # 4. Paused/disabled user -> 404 (both initially paused user and dynamically toggled user)
    paused_tok = srv._profile_dl_token("u_55667788", "PausedUserTok222")
    st_paused0, _, _, _ = pub_req(f"/{WPATH}/profile/{paused_tok}/apple.mobileconfig")
    # Toggle active user -> paused -> 404, then re-enable -> 200
    users_doc["users"][0]["enabled"] = False
    users_path.write_text(json.dumps(users_doc), encoding="utf-8")
    st_paused1, _, _, _ = pub_req(pub_path)
    _, b_pcon, _, _ = loc_req("/api/users/connect?id=u_11223344", headers=H_LOC)
    pcon_pub = json.loads(b_pcon)["data"].get("profile_public_url", "X")
    users_doc["users"][0]["enabled"] = True
    users_path.write_text(json.dumps(users_doc), encoding="utf-8")
    st_reen, _, _, _ = pub_req(pub_path)
    check("W3-05: paused/disabled users return 404 on public profile route (and empty profile_public_url) until re-enabled",
          st_paused0 == 404 and st_paused1 == 404 and pcon_pub == "" and st_reen == 200,
          (st_paused0, st_paused1, pcon_pub, st_reen))

    # 5. User token rotation invalidates old dl_token (404) and activates new dl_token (200 with new ServerURL)
    users_doc["users"][0]["token"] = "UserTokRotated99"
    users_doc["users"][0]["path"] = "dns/UserTokRotated99"
    users_path.write_text(json.dumps(users_doc), encoding="utf-8")
    st_old_rot, _, _, _ = pub_req(pub_path)
    _, b_c2, _, _ = loc_req("/api/users/connect?id=u_11223344", headers=H_LOC)
    pub_url2 = json.loads(b_c2)["data"]["profile_public_url"]
    st_new_rot, b_new_rot, _, _ = pub_req(urllib.parse.urlsplit(pub_url2).path)
    pl2 = plistlib.loads(b_new_rot) if st_new_rot == 200 else {}
    surl2 = (pl2.get("PayloadContent") or [{}])[0].get("DNSSettings", {}).get("ServerURL")
    check("W3-06: user token rotation invalidates old dl_token (404) and serves new dl_token (200) with updated ServerURL",
          st_old_rot == 404 and pub_url2 != pub_url and st_new_rot == 200
          and surl2 == "https://dns.example.org/dns/UserTokRotated99",
          (st_old_rot, st_new_rot, surl2))

    # 6. Admin profile token rotates with doh_path + filename="godns-admin.mobileconfig"
    _, b_ac1, _, _ = loc_req("/api/users/connect?id=_admin", headers=H_LOC)
    adm_url1 = json.loads(b_ac1)["data"]["profile_public_url"]
    adm_path1 = urllib.parse.urlsplit(adm_url1).path
    st_adm1, b_adm1, h_adm1, sc_adm1 = pub_req(adm_path1)
    pl_adm1 = plistlib.loads(b_adm1) if st_adm1 == 200 else {}
    adm_surl1 = (pl_adm1.get("PayloadContent") or [{}])[0].get("DNSSettings", {}).get("ServerURL")
    cfg_rot = dict(cfg_base, doh_path="/AdminRotatedPath02")
    cfg_path.write_text(json.dumps(cfg_rot), encoding="utf-8")
    st_adm_old, _, _, _ = pub_req(adm_path1)
    _, b_ac2, _, _ = loc_req("/api/users/connect?id=_admin", headers=H_LOC)
    adm_url2 = json.loads(b_ac2)["data"]["profile_public_url"]
    st_adm_new, b_adm_new, _, _ = pub_req(urllib.parse.urlsplit(adm_url2).path)
    pl_adm2 = plistlib.loads(b_adm_new) if st_adm_new == 200 else {}
    adm_surl2 = (pl_adm2.get("PayloadContent") or [{}])[0].get("DNSSettings", {}).get("ServerURL")
    cfg_path.write_text(json.dumps(cfg_base), encoding="utf-8")
    check("W3-07: _admin dl_token serves godns-admin.mobileconfig and rotates cleanly when doh_path changes",
          st_adm1 == 200 and len(sc_adm1) == 0
          and h_adm1.get("content-disposition") == 'attachment; filename="godns-admin.mobileconfig"'
          and adm_surl1 == "https://dns.example.org/AdminRootPath01"
          and st_adm_old == 404 and adm_url2 != adm_url1 and st_adm_new == 200
          and adm_surl2 == "https://dns.example.org/AdminRotatedPath02",
          (st_adm1, h_adm1.get("content-disposition"), st_adm_old, st_adm_new, adm_surl2))

    # 7. IP-cert mode builds profile_public_url from concrete cert_host (never Host header)
    cfg_ip = dict(cfg_base, domain="", cert_mode="ip", cert_host="198.51.100.10", dot_enabled="no")
    cfg_path.write_text(json.dumps(cfg_ip), encoding="utf-8")
    _, b_ipc, _, _ = loc_req("/api/users/connect?id=_admin", headers=H_LOC)
    ipc_url = json.loads(b_ipc)["data"]["profile_public_url"]
    st_ipc, b_ipc_mc, _, _ = pub_req(urllib.parse.urlsplit(ipc_url).path, host_hdr=f"198.51.100.10:{pub_port}")
    pl_ipc = plistlib.loads(b_ipc_mc) if st_ipc == 200 else {}
    ipc_surl = (pl_ipc.get("PayloadContent") or [{}])[0].get("DNSSettings", {}).get("ServerURL")
    cfg_path.write_text(json.dumps(cfg_base), encoding="utf-8")
    check("W3-08: IP-cert mode builds profile_public_url with concrete IP host and serves valid IP-DoH plist",
          ipc_url.startswith(f"https://198.51.100.10:{pub_port}/{WPATH}/profile/")
          and st_ipc == 200 and ipc_surl == "https://198.51.100.10/AdminRootPath01",
          (ipc_url, st_ipc, ipc_surl))

    # 8. Privilege isolation: dl_token CANNOT authenticate any /api/* or admin route
    new_dl_tok = re.search(r"/profile/([0-9a-f]{32})/apple\.mobileconfig$", pub_url2).group(1)
    st_api_ck, _, _, _ = pub_req(f"/{WPATH}/api/overview", headers={"Cookie": f"gd_session={new_dl_tok}"})
    st_api_hd, _, _, _ = pub_req(f"/{WPATH}/api/users", headers={"X-GoDNS-Token": new_dl_tok})
    st_api_qs, _, _, _ = pub_req(f"/{WPATH}/api/overview?token={new_dl_tok}")
    st_loc_tk, _, _, _ = loc_req("/api/overview", headers={"X-GoDNS-Token": new_dl_tok, "Host": f"127.0.0.1:{loc_port}"})
    st_tkt, _, _, sc_tkt = pub_req(f"/{WPATH}/?s={new_dl_tok}")
    check("W3-09: dl_token cannot authenticate /api/overview, /api/users, local token auth, or ?s= ticket",
          st_api_ck == 401 and st_api_hd == 401 and st_api_qs == 401 and st_loc_tk == 401
          and st_tkt == 200 and len(sc_tkt) == 0,
          (st_api_ck, st_api_hd, st_api_qs, st_loc_tk, st_tkt, sc_tkt))

    # 9. Per-IP rate limiting (20 req/min -> 21st returns 429 + Retry-After)
    with srv._PROFILE_RL_LOCK:
        srv._PROFILE_RL_HITS.clear()
    statuses = []
    rl_hdrs = {}
    new_pub_path = urllib.parse.urlsplit(pub_url2).path
    for _ in range(21):
        st_r, _, h_r, _ = pub_req(new_pub_path)
        statuses.append(st_r)
        rl_hdrs = h_r
    check("W3-10: per-IP rate limiter allows 20 req/min and rejects 21st with 429 + Retry-After",
          all(s == 200 for s in statuses[:20]) and statuses[20] == 429 and rl_hdrs.get("retry-after") == "60",
          (statuses[:5], statuses[18:], rl_hdrs.get("retry-after")))

    # 10. [S1] No invalid DNSProtocol=TLS fallback on IP-cert non-443 OR non-wildcard personal user non-443
    with srv._PROFILE_RL_LOCK:
        srv._PROFILE_RL_HITS.clear()
    # (a) IP-cert + doh_port=4443 + dot_enabled=yes -> ios.available=False, profile_public_url='', route -> 404
    cfg_ip_4443 = dict(cfg_base, domain="", cert_mode="ip", cert_host="198.51.100.10", doh_port="4443", dot_enabled="yes", dot_port="853")
    cfg_path.write_text(json.dumps(cfg_ip_4443), encoding="utf-8")
    _, b_ip4443, _, _ = loc_req("/api/users/connect?id=_admin", headers=H_LOC)
    d_ip4443 = json.loads(b_ip4443)["data"]
    adm_tok_cur = srv._profile_dl_token("_admin", srv._extract_user_secret("_admin", None))
    st_ip4443_dl, _, _, _ = pub_req(f"/{WPATH}/profile/{adm_tok_cur}/apple.mobileconfig", host_hdr=f"198.51.100.10:{pub_port}")

    # (b) Non-wildcard domain cert + doh_port=4443 + dot_enabled=yes -> personal user dl_token -> 404, _admin -> 200 (TLS)
    single_cert_p = str(Path(w3) / "etc" / "certs" / "single_fullchain.pem")
    single_key_p = str(Path(w3) / "etc" / "certs" / "single_privkey.pem")
    cfg_nw_4443 = dict(cfg_base, cert_path=single_cert_p, key_path=single_key_p, doh_port="4443", dot_enabled="yes", dot_port="853")
    cfg_path.write_text(json.dumps(cfg_nw_4443), encoding="utf-8")
    srv.invalidate_cert_info_cache()
    _, b_u_nw, _, _ = loc_req("/api/users/connect?id=u_11223344", headers=H_LOC)
    d_u_nw = json.loads(b_u_nw)["data"]
    st_u_nw_dl, _, _, _ = pub_req(new_pub_path)
    st_a_nw_dl, b_a_nw_dl, _, _ = pub_req(f"/{WPATH}/profile/{adm_tok_cur}/apple.mobileconfig")
    pl_a_nw = plistlib.loads(b_a_nw_dl) if st_a_nw_dl == 200 else {}
    dns_a_nw = (pl_a_nw.get("PayloadContent") or [{}])[0].get("DNSSettings", {})
    cfg_path.write_text(json.dumps(cfg_base), encoding="utf-8")
    srv.invalidate_cert_info_cache()
    check("W3-11: [S1] non-443 IP-cert & non-wildcard personal user refuse TLS fallback (404), while _admin non-443 serves TLS plist",
          d_ip4443["ios"]["available"] is False and d_ip4443["profile_public_url"] == "" and st_ip4443_dl == 404
          and d_u_nw["ios"]["available"] is False and d_u_nw["profile_public_url"] == "" and st_u_nw_dl == 404
          and st_a_nw_dl == 200 and dns_a_nw.get("DNSProtocol") == "TLS" and dns_a_nw.get("ServerName") == "dns.example.org",
          (d_ip4443["ios"]["available"], st_ip4443_dl, d_u_nw["ios"]["available"], st_u_nw_dl, st_a_nw_dl, dns_a_nw))

    # 11. [N1] empty webui_path returns empty profile_public_url; allowed_hosts includes configured concrete bind IPs (incl. [ipv6])
    cfg_nopath = dict(cfg_base, webui_path="", bind_ip="192.0.2.55", bind_ip6="2001:db8::55")
    cfg_path.write_text(json.dumps(cfg_nopath), encoding="utf-8")
    nopath_url = srv._public_profile_download_url(adm_tok_cur)
    ah = srv.allowed_hosts()
    cfg_path.write_text(json.dumps(cfg_base), encoding="utf-8")
    check("W3-12: [N1] empty webui_path suppresses public profile URL; allowed_hosts includes concrete bind_ip & bracketed [bind_ip6]",
          nopath_url == "" and "192.0.2.55" in ah and "2001:db8::55" in ah and "[2001:db8::55]" in ah,
          (nopath_url, sorted(x for x in ah if "55" in x)))
finally:
    os.environ.pop("GODNS_WEB_PORT", None)
    loc_srv.shutdown()
    loc_srv.server_close()
    pub_srv.shutdown()
    pub_srv.server_close()

if failures:
    print("W3P SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW3P
then
    ok "v1.3.4 Wave 3: camera-ready .mobileconfig route, HMAC rotation/pause, privilege isolation & rate limiting passed"
else
    bad "v1.3.4 Wave 3: camera-ready .mobileconfig backend checks failed (see details above)"
fi

echo "== v1.3.4 Overview Analytics Wave 1: /api/overview/analytics, categorizer, RAM-only & sni_summary =="
OA_DIR="$WORK/v134_oa"
mkdir -p "$OA_DIR/etc/webui" "$OA_DIR/etc/filters" "$OA_DIR/opt" "$OA_DIR/var/filters" "$OA_DIR/run/sni"

if GODNS_ETC="$OA_DIR/etc" \
   GODNS_DIR="$OA_DIR/opt" \
   GODNS_CONFIG="$OA_DIR/opt/config.json" \
   GODNS_STATS_DIR="$OA_DIR/var" \
   GODNS_STATS_FILE="$OA_DIR/var/stats.tsv" \
   GODNS_USER_STATS_FILE="$OA_DIR/var/user_stats.tsv" \
   GODNS_USERS_FILE="$OA_DIR/etc/users.json" \
   GODNS_FILTERS_ETC="$OA_DIR/etc/filters" \
   GODNS_FILTERS_VAR="$OA_DIR/var/filters" \
   GODNS_QUERYLOG_DB="$OA_DIR/var/querylog.db" \
   GODNS_QLOG_SOCK="$OA_DIR/run/qlog.sock" \
   GODNS_SNI_CONFIG="$OA_DIR/etc/sni-config.json" \
   GODNS_SNI_DOMAINS="$OA_DIR/etc/sni-domains.list" \
   GODNS_SNI_STATS_FILE="$OA_DIR/run/sni/stats.json" \
   GODNS_SNI_PERSIST_STATS_FILE="$OA_DIR/var/sni-stats.json" \
   GODNS_SNI_AUTH_FILE="$OA_DIR/run/sni/authorized_clients.json" \
   GODNS_WEB_DIR="$REPO/godns-web" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_STATIC="$REPO/godns-web/static" \
   GODNS_WEB_TOKEN_FILE="$OA_DIR/etc/webui/token" \
   GODNS_WEB_PROFILE_SECRET_FILE="$OA_DIR/etc/webui/profile.key" \
   GODNS_WEB_PASSWORD_FILE="$OA_DIR/etc/webui/password.json" \
   GODNS_WEB_SESSIONS_FILE="$OA_DIR/run/web-sessions.json" \
   GODNS_WEB_APPEARANCE_FILE="$OA_DIR/etc/webui/appearance.json" \
   GODNS_WEB_BOT_ENV="$OA_DIR/etc/bot.env" \
   GODNS_PUBLIC_IPS="203.0.113.20,2001:db8::20" \
   python3 - "$REPO" "$OA_DIR" <<'PYOA'
import http.client, importlib.util, json, os, sys, threading, time
from pathlib import Path

repo, oa = sys.argv[1], sys.argv[2]
oa_p = Path(oa)
failures = []
def check(label, cond, detail=""):
    if cond:
        print(f"  ✓ {label}")
    else:
        print(f"  ✗ {label}: {detail}")
        failures.append(label)

(oa_p / "opt" / "config.json").write_text(json.dumps({
    "domain": "dns.example.org",
    "cert_mode": "domain",
    "doh_port": "443",
    "doh_path": "/AdminRootPath01",
    "dot_enabled": "no",
    "bind_ip": "203.0.113.20",
    "bind_ip6": "2001:db8::20",
    "webui_public_enabled": "no",
    "webui_trust_tunnel": "no",
    "querylog_max_mb": "64",
    "querylog_live": "yes",
    "sni_proxy_enabled": "yes",
}), encoding="utf-8")

(oa_p / "etc" / "users.json").write_text(json.dumps({
    "version": 1,
    "users": [
        {"id": "alex", "name": "Alex iPhone", "slug": "alex", "token": "AlexTok12345678", "path": "dns/AlexTok12345678", "enabled": True},
        {"id": "kate", "name": "Kate MacBook", "slug": "kate", "token": "KateTok12345678", "path": "dns/KateTok12345678", "enabled": True},
    ],
}), encoding="utf-8")

(oa_p / "etc" / "sni-config.json").write_text(json.dumps({
    "presets": ["gemini", "openai", "claude"],
    "custom_domains": [],
    "exclude_domains": [],
    "acl_mode": "authorized",
    "auth_ttl_hours": 24,
    "exit_mode": "direct",
}), encoding="utf-8")

(oa_p / "run" / "sni" / "stats.json").write_text(json.dumps({
    "updated_at": int(time.time()),
    "active_conns": 3,
    "conns_total": 48,
    "bytes_down": 2_500_000,
    "bytes_up": 150_000,
    "by_preset": {
        "gemini": {"conns": 30, "bytes_down": 1_800_000, "bytes_up": 90_000},
        "openai": {"conns": 18, "bytes_down": 700_000, "bytes_up": 60_000},
    },
    "top_hosts": [
        {"host": "gemini.google.com", "preset": "gemini", "conns": 30, "bytes_down": 1_800_000, "bytes_up": 90_000},
        {"host": "chatgpt.com", "preset": "openai", "conns": 18, "bytes_down": 700_000, "bytes_up": 60_000},
    ],
    "by_client": [
        {"user_id": "alex", "user_name": "Alex iPhone", "conns": 35, "bytes_down": 2_000_000, "bytes_up": 120_000},
        {"user_id": "kate", "user_name": "Kate MacBook", "conns": 13, "bytes_down": 500_000, "bytes_up": 30_000},
    ],
}), encoding="utf-8")

spec = importlib.util.spec_from_file_location("srv_oa", repo + "/godns-web/server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

qdb_mod = srv._querydb_mod()
qdb = srv.query_db()

# Deterministic categorizer checks across all 7 categories
check("OA-CAT: categorize_domain maps all 7 categories accurately (incl. sni_catalog AI & blocked->ads)",
      qdb_mod.categorize_domain("gemini.google.com") == "ai"
      and qdb_mod.categorize_domain("chatgpt.com") == "ai"
      and qdb_mod.categorize_domain("api.anthropic.com") == "ai"
      and qdb_mod.categorize_domain("api.cursor.sh") == "ai"
      and qdb_mod.categorize_domain("api.github.com", sni_preset="dev_ai") == "ai"
      and qdb_mod.categorize_domain("web.telegram.org") == "messaging"
      and qdb_mod.categorize_domain("rr1.googlevideo.com") == "media"
      and qdb_mod.categorize_domain("p12-caldav.icloud.com") == "cloud_os"
      and qdb_mod.categorize_domain("registry.npmjs.org") == "dev"
      and qdb_mod.categorize_domain("doubleclick.net") == "ads"
      and qdb_mod.categorize_domain("example.org", outcome=qdb_mod.OUTCOME_BLOCKED_LIST) == "ads"
      and qdb_mod.categorize_domain("telemetry.custom-app.io") == "ads"
      and qdb_mod.categorize_domain("obscure-bakery.example") == "other",
      [qdb_mod.categorize_domain(d) for d in ("gemini.google.com", "web.telegram.org", "rr1.googlevideo.com", "p12-caldav.icloud.com", "registry.npmjs.org", "doubleclick.net", "obscure-bakery.example")])

# Seed realistic multi-window SQLite WAL queries (including 2,000 rows for speed test)
now_ms = int(time.time() * 1000)
def _dg(kind, uid, ip, qname, rcode, lat_us, blk, allow, frule):
    return f"v1\t{kind}\t{uid}\t{ip}\tDoH\t{qname}\t1\t{rcode}\t60\t{lat_us}\tcf-dot\t{blk}\t{allow}\t{frule}"

# 1) Exact recent rows inside 1h (also inside 24h and 7d): 20 queries total
#    - 4 SNI (3 gemini.google.com alex, 1 chatgpt.com kate) -> lat 10ms, 12ms, 14ms, 16ms
#    - 6 cached (3 web.telegram.org alex, 2 youtube.com kate, 1 github.com alex) -> lat 1ms
#    - 5 upstream (2 icloud.com alex, 2 github.com kate, 1 obscure.example alex) -> lat 20ms
#    - 4 blocked (3 doubleclick.net alex, 1 mc.yandex.ru kate) -> lat 0.5ms
#    - 1 error (servfail.example alex, SERVFAIL rcode=2) -> lat 50ms
recent_specs = [
    ("ups",   "alex", "198.51.100.1", "gemini.google.com", 0, 10000, 0, 0, "sni",    now_ms - 30_000),
    ("ups",   "alex", "198.51.100.1", "gemini.google.com", 0, 12000, 0, 0, "sni",    now_ms - 60_000),
    ("ups",   "alex", "198.51.100.1", "gemini.google.com", 0, 14000, 0, 0, "sni",    now_ms - 90_000),
    ("ups",   "kate", "198.51.100.2", "chatgpt.com",       0, 16000, 0, 0, "sni",    now_ms - 120_000),
    ("cache", "alex", "198.51.100.1", "web.telegram.org",  0,  1000, 0, 0, "",       now_ms - 150_000),
    ("cache", "alex", "198.51.100.1", "web.telegram.org",  0,  1000, 0, 0, "",       now_ms - 180_000),
    ("cache", "alex", "198.51.100.1", "web.telegram.org",  0,  1000, 0, 0, "",       now_ms - 210_000),
    ("cache", "kate", "198.51.100.2", "youtube.com",       0,  1000, 0, 0, "",       now_ms - 240_000),
    ("cache", "kate", "198.51.100.2", "youtube.com",       0,  1000, 0, 0, "",       now_ms - 270_000),
    ("cache", "alex", "198.51.100.1", "github.com",        0,  1000, 0, 0, "",       now_ms - 400_000),
    ("ups",   "alex", "198.51.100.1", "icloud.com",        0, 20000, 0, 0, "",       now_ms - 500_000),
    ("ups",   "alex", "198.51.100.1", "icloud.com",        0, 20000, 0, 0, "",       now_ms - 600_000),
    ("ups",   "kate", "198.51.100.2", "github.com",        0, 20000, 0, 0, "",       now_ms - 700_000),
    ("ups",   "kate", "198.51.100.2", "github.com",        0, 20000, 0, 0, "",       now_ms - 800_000),
    ("ups",   "alex", "198.51.100.1", "obscure.example",   0, 20000, 0, 0, "",       now_ms - 900_000),
    ("self",  "alex", "198.51.100.1", "doubleclick.net",   3,   500, 1, 0, "oisd",   now_ms - 1_000_000),
    ("self",  "alex", "198.51.100.1", "doubleclick.net",   3,   500, 1, 0, "oisd",   now_ms - 1_100_000),
    ("self",  "alex", "198.51.100.1", "doubleclick.net",   3,   500, 1, 0, "oisd",   now_ms - 1_200_000),
    ("self",  "kate", "198.51.100.2", "mc.yandex.ru",      3,   500, 1, 0, "custom", now_ms - 1_300_000),
    ("ups",   "alex", "198.51.100.1", "servfail.example",  2, 50000, 0, 0, "",       now_ms - 1_400_000),
]
# 2) Older rows in 24h (outside 1h): 1,500 realistic queries across 2h..20h ago
# 3) Even older rows in 7d (outside 24h): 500 realistic queries across 2d..5d ago
bulk_doms = ("google.com", "github.com", "youtube.com", "telegram.org", "doubleclick.net", "gemini.google.com")
for i in range(500):
    ts = now_ms - (2 * 86400_000) - i * 3600_00
    d = bulk_doms[i % len(bulk_doms)]
    blk = 1 if d == "doubleclick.net" else 0
    frule = "oisd" if blk else ("sni" if d == "gemini.google.com" else "")
    kind = "self" if blk else ("cache" if i % 2 == 0 and not frule else "ups")
    qdb.ingest_datagram(_dg(kind, "alex" if i % 2 == 0 else "kate", "198.51.100.1", d, 3 if blk else 0, 12000, blk, 0, frule), ts_ms=ts)
for i in range(1500):
    ts = now_ms - (2 * 3600_000) - i * 40_000
    d = bulk_doms[i % len(bulk_doms)]
    blk = 1 if d == "doubleclick.net" else 0
    frule = "oisd" if blk else ("sni" if d == "gemini.google.com" else "")
    kind = "self" if blk else ("cache" if i % 2 == 0 and not frule else "ups")
    qdb.ingest_datagram(_dg(kind, "alex" if i % 3 else "kate", "198.51.100.1", d, 3 if blk else 0, 15000, blk, 0, frule), ts_ms=ts)
for kind, uid, ip, dom, rc, lat, blk, alw, frule, ts in recent_specs:
    qdb.ingest_datagram(_dg(kind, uid, ip, dom, rc, lat, blk, alw, frule), ts_ms=ts)
qdb.flush(checkpoint=True)

loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
t_loc = threading.Thread(target=loc_srv.serve_forever, daemon=True)
t_loc.start()

admin_tok = srv.admin_token()
H_READ = {"X-GoDNS-Token": admin_tok, "Host": f"127.0.0.1:{loc_port}"}
H_WRITE = {"X-GoDNS-Token": admin_tok, "X-GoDNS-Admin": "1", "Host": f"127.0.0.1:{loc_port}", "Content-Type": "application/json"}

def req(path, method="GET", headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=10)
    try:
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        c.request(method, path, body=raw, headers=headers or {"Host": f"127.0.0.1:{loc_port}"})
        r = c.getresponse()
        return r.status, r.read().decode("utf-8", "replace")
    finally:
        c.close()

def req_full(path, method="GET", headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=10)
    try:
        if isinstance(body, (bytes, bytearray)):
            raw = bytes(body)
        elif body is not None:
            raw = json.dumps(body).encode("utf-8")
        else:
            raw = None
        c.request(method, path, body=raw, headers=headers or {"Host": f"127.0.0.1:{loc_port}"})
        r = c.getresponse()
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        return r.status, hdrs, r.read()
    finally:
        c.close()

try:
    # OA-01: Unauthenticated GET /api/overview/analytics -> 401
    st_unauth, _ = req("/api/overview/analytics")
    check("OA-01: unauthenticated GET /api/overview/analytics returns 401", st_unauth == 401, st_unauth)

    # OA-02: Invalid window -> 400 (30d is valid since v1.3.5)
    st_bad1, _ = req("/api/overview/analytics?window=999d", headers=H_READ)
    st_bad2, _ = req("/api/overview/analytics?window=90d", headers=H_READ)
    check("OA-02: invalid window params (999d, 90d) return 400", st_bad1 == 400 and st_bad2 == 400, (st_bad1, st_bad2))

    # OA-03: Authenticated 1h / 24h / 7d exact contract, bucket geometry, SNI joins & <15ms cold speed
    srv.invalidate_overview_analytics_cache()
    t0 = time.perf_counter()
    st_1h, b_1h = req("/api/overview/analytics?window=1h", headers=H_READ)
    dt_1h_ms = (time.perf_counter() - t0) * 1000.0
    d1 = json.loads(b_1h)["data"]

    t1 = time.perf_counter()
    st_24h, b_24h = req("/api/overview/analytics?window=24h", headers=H_READ)
    dt_24h_ms = (time.perf_counter() - t1) * 1000.0
    d24 = json.loads(b_24h)["data"]

    t2 = time.perf_counter()
    st_7d, b_7d = req("/api/overview/analytics?window=7d", headers=H_READ)
    dt_7d_ms = (time.perf_counter() - t2) * 1000.0
    d7 = json.loads(b_7d)["data"]

    # Default omitted window -> 24h
    st_def, b_def = req("/api/overview/analytics", headers=H_READ)
    ddef = json.loads(b_def)["data"]

    s1 = d1["summary"]
    dest1 = d1["destinations"]
    gem_all = next((x for x in dest1["top_allowed"] if x["domain"] == "gemini.google.com"), None)
    gem_sni = next((x for x in dest1["top_sni"] if x["domain"] == "gemini.google.com"), None)
    dbl_blk = next((x for x in dest1["top_blocked"] if x["domain"] == "doubleclick.net"), None)
    alex_c = next((x for x in d1["clients"] if x["user_id"] == "alex"), None)
    kate_c = next((x for x in d1["clients"] if x["user_id"] == "kate"), None)
    sni_blk = d1["sni"]
    cat_sum = sum(c["count"] for c in dest1["categories"])

    # In 1h: 20 queries total -> upstream=5, cached=6, sni_proxy=4, blocked=4, errors=1
    # Sorted latencies (us): 4x500, 6x1000, 10000, 12000, 14000, 16000, 5x20000, 50000
    # 10th=1000 (1.0ms), 11th=10000 (10.0ms) -> p50 = 5.5ms; qpm_now: 9 queries in last 5m -> 1.8 qpm
    perf_scale = float(os.environ.get("GODNS_PERF_SCALE") or ("2.8" if (os.cpu_count() or 1) <= 2 else "1.0"))
    oa_cold_budget_ms = 25.0 * perf_scale
    oa_budget_ms = 15.0 * perf_scale
    check(f"OA-03a: 1h/24h/7d bucket geometry (60/48/56), steps (60/1800/10800), defaults & <{oa_cold_budget_ms:.0f}/{oa_budget_ms:.0f}ms latency",
          st_1h == 200 and st_24h == 200 and st_7d == 200 and st_def == 200
          and ddef["window"] == "24h"
          and len(d1["series"]["total"]) == 60 and d1["series"]["step"] == 60 and d1["window_s"] == 3600
          and len(d24["series"]["total"]) == 48 and d24["series"]["step"] == 1800 and d24["window_s"] == 86400
          and len(d7["series"]["total"]) == 56 and d7["series"]["step"] == 10800 and d7["window_s"] == 604800
          and sum(d1["series"]["total"]) == 20 and d1["series"]["peak"] == max(d1["series"]["total"])
          and d24["summary"]["total"] == 1520 and d7["summary"]["total"] == 2020
          and dt_1h_ms < oa_cold_budget_ms and dt_24h_ms < oa_budget_ms and dt_7d_ms < oa_budget_ms,
          (dt_1h_ms, dt_24h_ms, dt_7d_ms, oa_cold_budget_ms, oa_budget_ms, d1["summary"]["total"], d24["summary"]["total"], d7["summary"]["total"]))

    check("OA-03b: exact 1h outcome summary, pcts, p50_latency_ms, qpm_now, destinations, clients & SNI joins",
          s1["total"] == 20 and s1["upstream"] == 5 and s1["cached"] == 6 and s1["sni_proxy"] == 4
          and s1["blocked"] == 4 and s1["errors"] == 1
          and s1["cache_hit_pct"] == 30.0 and s1["blocked_pct"] == 20.0 and s1["sni_pct"] == 20.0
          and s1["p50_latency_ms"] == 5.5 and s1["qpm_now"] == 1.8 and s1["active_clients"] == 2
          and cat_sum == 20
          and gem_all is not None and gem_all["is_sni"] is True and gem_all["preset"] == "gemini"
          and gem_all["category"] == "ai" and gem_all["bytes_down"] == 1_800_000 and gem_all["bytes_up"] == 90_000
          and gem_sni is not None and gem_sni["count"] == 3 and gem_sni["pct"] == 75.0
          and gem_sni["conns"] == 30 and gem_sni["bytes_down"] == 1_800_000
          and dbl_blk is not None and dbl_blk["count"] == 3 and dbl_blk["pct"] == 75.0 and dbl_blk["category"] == "ads"
          and alex_c is not None and alex_c["user_name"] == "Alex iPhone" and alex_c["count"] == 14
          and alex_c["blocked"] == 3 and alex_c["sni_queries"] == 3 and alex_c["bytes_down"] == 2_000_000
          and kate_c is not None and kate_c["user_name"] == "Kate MacBook" and kate_c["count"] == 6
          and kate_c["bytes_down"] == 500_000
          and sni_blk["enabled"] is True and sni_blk["running"] is True and sni_blk["eligible"] is True
          and sni_blk["active_conns"] == 3 and sni_blk["conns_total"] == 48 and sni_blk["bytes_down"] == 2_500_000
          and len(sni_blk["by_preset"]) == len(srv._sni_catalog_mod().PRESET_ORDER)
          and any(p["id"] == "gemini" and p["enabled"] is True and p["conns"] == 30 for p in sni_blk["by_preset"]),
          (s1, gem_all, gem_sni, alex_c, sni_blk))

    # OA-05: POST /api/logs/clear immediately invalidates the 2.0s analytics cache -> total == 0
    # Warm 24h cache first (total == 1520), then clear immediately and verify total == 0
    _, b_pre = req("/api/overview/analytics?window=24h", headers=H_READ)
    pre_tot = json.loads(b_pre)["data"]["summary"]["total"]
    st_clr, _ = req("/api/logs/clear", method="POST", headers=H_WRITE, body={})
    st_post, b_post = req("/api/overview/analytics?window=24h", headers=H_READ)
    d_post = json.loads(b_post)["data"]
    check("OA-05: POST /api/logs/clear immediately invalidates 2s analytics cache (total -> 0)",
          pre_tot == 1520 and st_clr == 200 and st_post == 200
          and d_post["summary"]["total"] == 0 and d_post["series"]["peak"] == 0
          and d_post["clients"] == [] and d_post["destinations"]["categories"] == [],
          (pre_tot, st_clr, d_post["summary"]["total"], d_post["clients"]))

    # OA-04: RAM-only (max_mb=0) mode produces identical contract with zero on-disk SQLite DB
    st_ram_cfg, _ = req("/api/logs/storage", method="POST", headers=H_WRITE, body={"max_mb": 0, "live_enabled": True})
    qdb.ingest_datagram(_dg("ups", "alex", "198.51.100.1", "gemini.google.com", 0, 12000, 0, 0, "sni"), ts_ms=int(time.time() * 1000))
    qdb.ingest_datagram(_dg("cache", "alex", "198.51.100.1", "github.com", 0, 1000, 0, 0, ""), ts_ms=int(time.time() * 1000))
    qdb.ingest_datagram(_dg("self", "kate", "198.51.100.2", "doubleclick.net", 3, 500, 1, 0, "oisd"), ts_ms=int(time.time() * 1000))
    srv.invalidate_overview_analytics_cache()
    st_ram, b_ram = req("/api/overview/analytics?window=1h", headers=H_READ)
    d_ram = json.loads(b_ram)["data"]
    check("OA-04: RAM-only (max_mb=0) mode returns exact analytics contract with zero on-disk querylog.db",
          st_ram_cfg == 200 and st_ram == 200
          and not (oa_p / "var" / "querylog.db").exists()
          and len(d_ram["series"]["total"]) == 60
          and d_ram["summary"]["total"] == 3 and d_ram["summary"]["sni_proxy"] == 1
          and d_ram["summary"]["cached"] == 1 and d_ram["summary"]["blocked"] == 1
          and d_ram["summary"]["active_clients"] == 2
          and any(x["domain"] == "gemini.google.com" and x["bytes_down"] == 1_800_000 for x in d_ram["destinations"]["top_sni"])
          and any(x["user_id"] == "alex" and x["bytes_down"] == 2_000_000 for x in d_ram["clients"]),
          (st_ram_cfg, st_ram, d_ram["summary"], (oa_p / "var" / "querylog.db").exists()))

    # OA-06: GET /api/overview includes sni_summary and preserves all existing keys
    srv.service_state = lambda: "active"
    srv.upstream_names = lambda: ["Cloudflare DoT"]
    srv.drift = lambda: False
    srv.ip_map_cached = lambda ttl=10.0: {"ips": [], "components": [], "multi_ip_hint": {}}
    srv.expiry_dates = lambda: {"registered": "", "reg_status": "ok", "cert": "2027-01-01"}
    srv.cert_days_left = lambda _c: 60
    st_ov, b_ov = req("/api/overview", headers=H_READ)
    ov = json.loads(b_ov)["data"]
    ss = ov.get("sni_summary") or {}
    check("OA-06: GET /api/overview includes sni_summary and preserves all existing overview keys",
          st_ov == 200
          and ss.get("enabled") is True and ss.get("running") is True and ss.get("eligible") is True
          and ss.get("bytes_down") == 2_500_000 and ss.get("bytes_up") == 150_000
          and ss.get("active_conns") == 3 and ss.get("presets_enabled") == 3
          and all(k in ov for k in ("service", "engine", "domain", "doh_port", "users_summary", "filters_summary", "panel_access")),
          (st_ov, ss))
finally:
    qdb.stop()
    loc_srv.shutdown()
    loc_srv.server_close()

if failures:
    print("OA SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYOA
then
    ok "v1.3.4 Overview Analytics Wave 1: /api/overview/analytics, categorizer, RAM-only, cache clear & sni_summary passed"
else
    bad "v1.3.4 Overview Analytics Wave 1 checks failed (see details above)"
fi

echo ""
echo "== v1.3.5 Wave 2: Live Users Telemetry, 30d Analytics, Per-User/Device SNI Toggles & SSE Pulse =="

W135="$WORK/w135"
mkdir -p "$W135/opt" "$W135/etc/webui" "$W135/var" "$W135/run/sni" "$W135/static/lang" "$W135/backups"
printf '{"godns_version":"1.3.4","domain":"dns.example.org","doh_port":"443","dot_port":"853","dot_enabled":"yes","doh_path":"dns-query","bind_ip":"203.0.113.10","webui_port":"9445","webui_local_port":"8642","webui_path":"W135SecretPath","webui_trust_tunnel":"no","webui_public_enabled":"yes","sni_proxy_enabled":"yes","sni_spoof_ipv4":"203.0.113.10","sni_admin_enabled":"yes","sni_dot_enabled":"yes","query_log":"on"}\n' > "$W135/opt/config.json"
printf '{"users":[{"id":"u_5a4d78a0","name":"Elena iPhone","slug":"elena","path":"dns-query-elena","enabled":true,"sni_enabled":true,"filter_mode":"global"},{"id":"u_9b1c2d3e","name":"Paused Tablet","slug":"paused","path":"dns-query-paused","enabled":false,"sni_enabled":true,"filter_mode":"global"}]}\n' > "$W135/etc/users.json"
printf '{"presets":["gemini","openai","claude"],"custom_domains":[],"exclude_domains":[],"acl_mode":"authorized","auth_ttl_hours":24,"allow_cidrs":[],"blocked_devices":[],"exit_mode":"direct"}\n' > "$W135/etc/sni-config.json"
printf '{}\n' > "$W135/static/lang/ru.json"
printf '{}\n' > "$W135/static/lang/en.json"
printf '<!doctype html><html><head></head><body>ok</body></html>\n' > "$W135/static/index.html"
printf 'W135TestEmergToken1234567890abcd\n' > "$W135/etc/webui/token"
chmod 600 "$W135/etc/webui/token"

if GODNS_DIR="$W135/opt" \
   GODNS_ETC="$W135/etc" \
   GODNS_CONFIG="$W135/opt/config.json" \
   GODNS_BACKUP_DIR="$W135/backups" \
   GODNS_STATS_DIR="$W135/var" \
   GODNS_STATS_FILE="$W135/var/stats.tsv" \
   GODNS_USERS_FILE="$W135/etc/users.json" \
   GODNS_WEB_STATIC="$W135/static" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_TOKEN_FILE="$W135/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$W135/etc/webui/password.json" \
   GODNS_WEB_APPEARANCE_FILE="$W135/etc/webui/appearance.json" \
   GODNS_WEB_SESSIONS_FILE="$W135/run/sessions.json" \
   GODNS_SETUP_FILE="$W135/etc/setup.json" \
   GODNS_QUERYLOG_DB="$W135/var/querylog.db" \
   GODNS_QLOG_SOCK="$W135/run/q.sock" \
   GODNS_SNI_CONF="$W135/etc/sni-config.json" \
   GODNS_SNI_DOMAINS="$W135/etc/sni-domains.list" \
   GODNS_SNI_RUN_DIR="$W135/run/sni" \
   GODNS_SNI_STATS_FILE="$W135/run/sni/stats.json" \
   GODNS_SNI_PERSIST_STATS_FILE="$W135/var/sni-stats.json" \
   GODNS_SNI_AUTH_FILE="$W135/run/sni/authorized_clients.json" \
   REPO_PATH="$REPO" \
   W135_DIR="$W135" \
   python3 - <<'PYW135'
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

repo = Path(os.environ["REPO_PATH"])
wdir = Path(os.environ["W135_DIR"])
failures = []

def check(name, cond, detail=""):
    if cond:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name} :: {detail}")
        failures.append(name)

spec = importlib.util.spec_from_file_location("godns_server_w135", str(repo / "godns-web" / "server.py"))
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

now_s = int(time.time())
now_ms = now_s * 1000
cur_m = (now_s // 60) * 60
cur_h = (now_s // 3600) * 3600

# Write fresh SNI stats.json with dim_1m, dim_1h, buckets_1h, active_by_*, by_device, by_client, by_preset
sni_stats_doc = {
    "updated_at": now_s,
    "updated_at_ms": now_ms,
    "active_conns": 2,
    "conns_total": 15,
    "bytes_up": 120_000,
    "bytes_down": 1_800_000,
    "active_by_user": {"_admin": 1, "u_5a4d78a0": 1},
    "active_by_preset": {"gemini": 1, "openai": 1},
    "active_by_device": {"198.51.100.11/32": 1, "198.51.100.22/32": 1},
    "by_preset": {
        "gemini": {"conns": 6, "bytes_up": 50_000, "bytes_down": 900_000},
        "openai": {"conns": 9, "bytes_up": 70_000, "bytes_down": 900_000},
    },
    "by_client": [
        {"user_id": "_admin", "user_name": "Admin", "conns": 6, "bytes_up": 50_000, "bytes_down": 900_000, "last_seen": now_s},
        {"user_id": "u_5a4d78a0", "user_name": "Elena iPhone", "conns": 9, "bytes_up": 70_000, "bytes_down": 900_000, "last_seen": now_s},
    ],
    "by_device": [
        {"prefix": "198.51.100.11/32", "ip": "198.51.100.11", "user_id": "_admin", "user_name": "Admin", "conns": 6, "bytes_up": 50_000, "bytes_down": 900_000, "last_seen": now_s, "last_host": "gemini.google.com"},
        {"prefix": "198.51.100.22/32", "ip": "198.51.100.22", "user_id": "u_5a4d78a0", "user_name": "Elena iPhone", "conns": 9, "bytes_up": 70_000, "bytes_down": 900_000, "last_seen": now_s, "last_host": "chatgpt.com"},
    ],
    "dim_1m": {
        str(cur_m): {
            "_admin\tgemini": [2, 10_000, 200_000],
            "u_5a4d78a0\topenai": [3, 20_000, 300_000],
        }
    },
    "dim_1h": {
        str(cur_h): {
            "_admin\tgemini": [4, 30_000, 600_000],
            "u_5a4d78a0\topenai": [5, 40_000, 600_000],
        },
        str(cur_h - 3600 * 24 * 12): {
            "_admin\tgemini": [2, 20_000, 300_000],
            "u_5a4d78a0\topenai": [4, 30_000, 300_000],
        },
    },
    "buckets_1h": [
        {"ts": cur_h, "conns": 9, "bytes_up": 70_000, "bytes_down": 1_200_000},
        {"ts": cur_h - 3600 * 24 * 12, "conns": 6, "bytes_up": 50_000, "bytes_down": 600_000},
    ],
}
(wdir / "run" / "sni" / "stats.json").write_text(json.dumps(sni_stats_doc), encoding="utf-8")

# Short unix socket path if TMPDIR is long (macOS 104B limit)
sock_p = wdir / "run" / "q.sock"
short_dir = None
if len(str(sock_p).encode("utf-8")) > 95:
    short_dir = Path(tempfile.mkdtemp(prefix="g135_", dir="/tmp"))
    sock_p = short_dir / "q.sock"

qdb = srv.reset_query_db(
    db_path=wdir / "var" / "querylog.db",
    sock_path=sock_p,
    users_file=wdir / "etc" / "users.json",
    config_file=wdir / "opt" / "config.json",
    sni_config_file=wdir / "etc" / "sni-config.json",
    sni_auth_file=wdir / "run" / "sni" / "authorized_clients.json",
    sni_auth_explicit=True,
    max_mb=64,
    live_enabled=True,
)
qdb.start()

# Stub bridge calls so toggle/apply/rollback tests run hermetically in <1s without systemd
bridge_calls = []
bridge_sni_flags = []
bridge_secret_snaps = []
bridge_fail_action = {"name": None}
warp_mock = {"key_reason": "ok", "setup_port": 40000}

def fake_bridge(action, *args, timeout=60, env=None):
    env_d = dict(env or {})
    bridge_calls.append((action, list(args), env_d))
    bridge_sni_flags.append((action, srv.cfg("sni_proxy_enabled", "no"), srv.cfg("sni_spoof_ipv4", "")))
    for ek in ("GODNS_WARP_KEY_FILE", "GODNS_GH_TOKEN_FILE"):
        p_s = env_d.get(ek, "")
        if p_s:
            pp = Path(p_s)
            bridge_secret_snaps.append((
                action,
                ek,
                p_s,
                pp.is_file(),
                (pp.stat().st_mode & 0o777) if pp.exists() else 0,
                pp.read_text(encoding="utf-8") if pp.is_file() else "",
            ))
    if bridge_fail_action["name"] == action:
        return 1, f"simulated {action} failure"
    if action == "warp-status":
        probed = "--probe" in args
        return 0, json.dumps({
            "ok": True,
            "installed": True,
            "gowarp_cli": True,
            "gowarp_managed": False,
            "gh_token_available": True,
            "gh_token_source": "github.env",
            "service_active": True,
            "connected": True,
            "tier": "plus" if probed else "free",
            "socks_port": warp_mock["setup_port"],
            "egress_ip": "104.28.1.99" if probed else "",
            "rtt_ms": 14 if probed else None,
            "masked_key": "***-***-***-5678",
            "last_reason": "ok",
        })
    if action == "warp-setup":
        key_val = ""
        if env_d.get("GODNS_WARP_KEY_FILE") and Path(env_d["GODNS_WARP_KEY_FILE"]).is_file():
            key_val = Path(env_d["GODNS_WARP_KEY_FILE"]).read_text(encoding="utf-8").strip()
        # Deliberately echo key_val in raw bridge output to verify server.py scrubs it from job output!
        return 0, f"setup raw {key_val}\n" + json.dumps({
            "ok": True,
            "tier": "plus" if key_val else "free",
            "socks_port": warp_mock["setup_port"],
            "egress_ip": "104.28.2.44",
            "rtt_ms": 18,
            "reason": "ok",
            "gowarp_cli": True,
            "sni_activated": (args[0] == "yes") if args else False,
        })
    if action == "warp-apply-key":
        rsn = warp_mock["key_reason"]
        if rsn == "device-limit-1056":
            return 1, json.dumps({
                "ok": False,
                "tier": "free",
                "reason": "device-limit-1056",
                "egress_ip": "104.28.2.44",
                "masked_key": "***-***-***-9999",
            })
        return 0, json.dumps({
            "ok": True,
            "tier": "plus",
            "reason": "ok",
            "egress_ip": "104.28.2.44",
            "masked_key": "***-***-***-5678",
        })
    if action == "warp-connect":
        return 0, json.dumps({"ok": True, "connected": True, "service_active": True, "tier": "free", "socks_port": 40000, "egress_ip": "104.28.2.44", "reason": "ok"})
    if action == "warp-disconnect":
        return 0, json.dumps({"ok": True, "connected": False, "service_active": True, "tier": "off", "socks_port": 40000, "egress_ip": "", "reason": "ok"})
    if action == "gh_token_save":
        return 0, "ok"
    if action == "users_set_sni":
        uid, flag = args[0], args[1]
        udoc = json.loads((wdir / "etc" / "users.json").read_text(encoding="utf-8"))
        for u in udoc["users"]:
            if u["id"] == uid:
                u["sni_enabled"] = (flag == "yes")
        (wdir / "etc" / "users.json").write_text(json.dumps(udoc), encoding="utf-8")
        return 0, "ok"
    if action == "user_add":
        udoc = json.loads((wdir / "etc" / "users.json").read_text(encoding="utf-8"))
        sni_env = (env or {}).get("GODNS_USER_SNI_ENABLED", "yes")
        new_id = "u_deadbeef"
        udoc["users"].append({
            "id": new_id, "name": args[0], "slug": "newdev", "path": "dns-query-newdev",
            "enabled": True, "sni_enabled": (sni_env != "no"), "filter_mode": args[1], "note": args[2],
        })
        (wdir / "etc" / "users.json").write_text(json.dumps(udoc), encoding="utf-8")
        return 0, f"id\t{new_id}\n"
    if action == "user_update":
        udoc = json.loads((wdir / "etc" / "users.json").read_text(encoding="utf-8"))
        sni_env = (env or {}).get("GODNS_USER_SNI_ENABLED", "")
        for u in udoc["users"]:
            if u["id"] == args[0]:
                u["name"] = args[1]
                u["filter_mode"] = args[2]
                u["note"] = args[3]
                if sni_env in ("yes", "no"):
                    u["sni_enabled"] = (sni_env == "yes")
        (wdir / "etc" / "users.json").write_text(json.dumps(udoc), encoding="utf-8")
        return 0, "ok"
    if action == "user_toggle":
        udoc = json.loads((wdir / "etc" / "users.json").read_text(encoding="utf-8"))
        for u in udoc["users"]:
            if u["id"] == args[0]:
                u["enabled"] = (args[1] == "yes")
        (wdir / "etc" / "users.json").write_text(json.dumps(udoc), encoding="utf-8")
        return 0, "ok"
    if action == "user_rotate":
        return 0, "ok"
    if action == "user_remove":
        udoc = json.loads((wdir / "etc" / "users.json").read_text(encoding="utf-8"))
        udoc["users"] = [u for u in udoc["users"] if u["id"] != args[0]]
        (wdir / "etc" / "users.json").write_text(json.dumps(udoc), encoding="utf-8")
        return 0, "ok"
    return 0, json.dumps({"ok": True, "status": "running"})

srv.bridge = fake_bridge
srv.user_stats_map = lambda: {
    "_admin": {"queries_1h": 0, "queries_24h": 0, "queries_7d": 50, "queries_total": 100, "blocked_7d": 5, "blocked_total": 10, "last_seen": now_s - 3600},
}

loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
threading.Thread(target=loc_srv.serve_forever, daemon=True).start()

admin_tok = srv.admin_token()
H_READ = {"X-GoDNS-Token": admin_tok, "Host": f"127.0.0.1:{loc_port}"}
H_WRITE = {"X-GoDNS-Token": admin_tok, "X-GoDNS-Admin": "1", "Host": f"127.0.0.1:{loc_port}", "Content-Type": "application/json"}

def req(path, method="GET", headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=10)
    try:
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        c.request(method, path, body=raw, headers=headers or {"Host": f"127.0.0.1:{loc_port}"})
        r = c.getresponse()
        return r.status, r.read().decode("utf-8", "replace")
    finally:
        c.close()

def req_full(path, method="GET", headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=10)
    try:
        if isinstance(body, (bytes, bytearray)):
            raw = bytes(body)
        elif body is not None:
            raw = json.dumps(body).encode("utf-8")
        else:
            raw = None
        c.request(method, path, body=raw, headers=headers or {"Host": f"127.0.0.1:{loc_port}"})
        r = c.getresponse()
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        return r.status, hdrs, r.read()
    finally:
        c.close()

def dg(src, uid, ip, dom, rcode=0, lat_us=2000, blk=0, proto="DoH", reason=""):
    ip_port = f"[{ip}]:51234" if ":" in ip else f"{ip}:51234"
    return f"v1\t{src}\t{uid}\t{ip_port}\t{proto}\t{dom}\t1\t{rcode}\t60\t{lat_us}\t\t{blk}\t0\t{reason}".encode("utf-8")

def read_sse_event(fp):
    ev_name = ""
    ev_id = ""
    data_lines = []
    while True:
        raw = fp.readline()
        if not raw:
            return None
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if ev_name or data_lines:
                return ev_name, ev_id, "\n".join(data_lines)
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            ev_name = line[6:].strip()
        elif line.startswith("id:"):
            ev_id = line[3:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())

try:
    # Ingest live queries in chronological order (including a 15-day-old query for 30d window verification)
    qdb.ingest_datagram(dg("ups", "u_5a4d78a0", "198.51.100.22", "old-15d.example.com", 0, 2200, 0, "DoH", ""), ts_ms=now_ms - 15 * 86400 * 1000)
    qdb.ingest_datagram(dg("ups", "_admin", "198.51.100.11", "gemini.google.com", 0, 3100, 0, "DoH", "sni"), ts_ms=now_ms - 5000)
    qdb.ingest_datagram(dg("ups", "u_5a4d78a0", "198.51.100.22", "chatgpt.com", 0, 4200, 0, "DoH", "sni"), ts_ms=now_ms - 3000)
    qdb.ingest_datagram(dg("self", "u_5a4d78a0", "198.51.100.22", "ads.tracker.test", 3, 250, 1, "DoH", "oisd"), ts_ms=now_ms - 2000)
    qdb.ingest_datagram(dg("ups", "_dot", "2001:db8:42:1::9", "android.googleapis.com", 0, 1800, 0, "DoT", ""), ts_ms=now_ms - 1000)
    qdb.flush(checkpoint=False)

    # W2V-01: GET /api/users merges live QueryDB + SNI windows + legacy max + devices
    st_u, b_u = req("/api/users", headers=H_READ)
    ud = json.loads(b_u)["data"]
    adm = ud["admin"]
    elena = next(u for u in ud["users"] if u["id"] == "u_5a4d78a0")
    dot_sh = ud["dot_shared"]
    check("W2V-01: GET /api/users merges live QueryDB, legacy max, SNI 1h-30d windows & devices",
          st_u == 200 and ud["sni_proxy_enabled"] is True and ud["sni_running"] is True
          and adm["sni_enabled"] is True and adm["stats"]["queries_1h"] == 1
          and adm["stats"]["queries_7d"] == 50 and adm["stats"]["queries_total"] == 100
          and adm["stats"]["last_domain"] == "gemini.google.com"
          and adm["stats"]["active_conns"] == 1
          and adm["stats"]["sni"]["windows"]["30d"]["bytes_down"] == 900_000
          and adm["stats"]["windows"]["1h"]["sni_bytes_down"] == 200_000
          and elena["sni_enabled"] is True
          and elena["stats"]["queries_1h"] == 2 and elena["stats"]["blocked_1h"] == 1
          and elena["stats"]["queries_30d"] == 3 and elena["stats"]["windows"]["30d"]["queries"] == 3
          and elena["stats"]["windows"]["1h"]["sni_queries"] == 1
          and elena["stats"]["windows"]["30d"]["sni_bytes_down"] == 900_000
          and any(d["prefix"] == "198.51.100.22/32" and d["authorized"] is True and d["sni_bytes_down"] == 900_000 and d["active_conns"] == 1 for d in elena["devices"])
          and dot_sh["sni_enabled"] is True and dot_sh["stats"]["queries_1h"] == 1,
          (st_u, adm["stats"], elena["stats"], elena["devices"]))

    # W2V-02: GET /api/overview/analytics?window=30d
    st_30, b_30 = req("/api/overview/analytics?window=30d", headers=H_READ)
    d30 = json.loads(b_30)["data"]
    st_inv, _ = req("/api/overview/analytics?window=90d", headers=H_READ)
    check("W2V-02: GET /api/overview/analytics?window=30d returns 60 buckets + buckets_1h SNI traffic; 90d -> 400",
          st_30 == 200 and st_inv == 400
          and d30["window"] == "30d" and d30["series"]["step"] == 43200
          and len(d30["series"]["total"]) == 60
          and d30["summary"]["total"] == 5
          and d30["sni"]["window_bytes_down"] == 1_800_000
          and sum(d30["series"]["sni_conns"]) == 15,
          (st_30, st_inv, d30["summary"], d30["sni"]))

    # W2V-03: GET /api/sni/status materializes auth, exposes windows, presets[].users/windows, users_access, authorized_devices
    (wdir / "run" / "sni" / "authorized_clients.json").unlink(missing_ok=True)
    st_ss, b_ss = req("/api/sni/status", headers=H_READ)
    sd = json.loads(b_ss)["data"]
    gem_p = next(p for p in sd["presets"] if p["id"] == "gemini")
    oai_p = next(p for p in sd["presets"] if p["id"] == "openai")
    check("W2V-03: GET /api/sni/status materializes auth, presets windows/users, users_access & authorized_devices",
          st_ss == 200 and (wdir / "run" / "sni" / "authorized_clients.json").is_file()
          and sd["authorized_clients_count"] == 3
          and sd["stats"]["windows"]["30d"]["bytes_down"] == 1_800_000
          and gem_p["active_conns"] == 1 and gem_p["windows"]["1h"]["bytes_down"] == 200_000
          and any(u["user_id"] == "_admin" and u["active"] is True for u in gem_p["users"])
          and any(u["user_id"] == "u_5a4d78a0" and u["user_name"] == "Elena iPhone" and u["active"] is True for u in oai_p["users"])
          and any(ua["id"] == "_admin" and ua["kind"] == "admin" and ua["sni_enabled"] is True for ua in sd["users_access"])
          and any(ua["id"] == "_dot" and ua["kind"] == "dot" for ua in sd["users_access"])
          and any(dv["prefix"] == "198.51.100.22/32" and dv["effective_allowed"] is True and dv["last_host"] == "chatgpt.com" for dv in sd["authorized_devices"]),
          (st_ss, sd["authorized_clients_count"], gem_p["windows"]["1h"], sd["users_access"], sd["authorized_devices"]))

    # W2V-04: POST /api/users/sni guards, validation, _admin & u_* toggle, auth flush & rollback on apply error
    st_noauth, _ = req("/api/users/sni", method="POST", body={"id": "_admin", "sni_enabled": False})
    st_nocsrf, _ = req("/api/users/sni", method="POST", headers={**H_READ, "Content-Type": "application/json"}, body={"id": "_admin", "sni_enabled": False})
    st_badid, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "../root", "sni_enabled": False})
    st_badbool, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": "no"})
    st_nf, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "u_ffffffff", "sni_enabled": False})
    bridge_calls.clear()
    st_off_u, b_off_u = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "u_5a4d78a0", "sni_enabled": False})
    d_off_u = json.loads(b_off_u)["data"]
    auth_after_off = json.loads((wdir / "run" / "sni" / "authorized_clients.json").read_text(encoding="utf-8"))["clients"]

    # Rollback test when apply fails
    bridge_fail_action["name"] = "apply"
    st_rb_u, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": False})
    bridge_fail_action["name"] = None
    cfg_after_rb = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))

    # Re-enable u_5a4d78a0 and toggle _admin cleanly
    st_on_u, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "u_5a4d78a0", "sni_enabled": True})
    st_off_adm, b_off_adm = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": False})
    d_off_adm = json.loads(b_off_adm)["data"]
    check("W2V-04: POST /api/users/sni auth/CSRF/validation, u_* & _admin toggle, auth flush & apply rollback",
          st_noauth == 401 and st_nocsrf == 403 and st_badid == 400 and st_badbool == 400 and st_nf == 404
          and st_off_u == 200 and d_off_u["sni_enabled"] is False
          and "198.51.100.22/32" not in auth_after_off and "198.51.100.11/32" in auth_after_off
          and any(c[0] == "users_set_sni" and c[1] == ["u_5a4d78a0", "no"] for c in bridge_calls)
          and any(c[0] == "apply" for c in bridge_calls)
          and st_rb_u == 502 and cfg_after_rb.get("sni_admin_enabled") == "yes"
          and st_on_u == 200 and st_off_adm == 200
          and d_off_adm["users_data"]["admin"]["sni_enabled"] is False
          and any(ua["id"] == "_admin" and ua["sni_enabled"] is False for ua in d_off_adm["sni"]["users_access"]),
          (st_noauth, st_nocsrf, st_badid, st_badbool, st_nf, st_off_u, st_rb_u, st_off_adm, auth_after_off))
    # Restore _admin sni_enabled=True for subsequent checks
    req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": True})

    # W2V-05: POST /api/users & /api/users/update optional sni_enabled
    bridge_calls.clear()
    st_bad_add, _ = req("/api/users", method="POST", headers=H_WRITE, body={"name": "BadBool", "sni_enabled": "yes"})
    st_add, b_add = req("/api/users", method="POST", headers=H_WRITE, body={"name": "New Dev", "filter_mode": "global", "sni_enabled": False})
    st_upd, b_upd = req("/api/users/update", method="POST", headers=H_WRITE, body={"id": "u_deadbeef", "name": "New Dev", "filter_mode": "global", "sni_enabled": True})
    check("W2V-05: POST /api/users & /api/users/update validate & forward GODNS_USER_SNI_ENABLED",
          st_bad_add == 400 and st_add == 200 and st_upd == 200
          and json.loads(b_add)["data"]["user"]["sni_enabled"] is False
          and json.loads(b_upd)["data"]["user"]["sni_enabled"] is True
          and any(c[0] == "user_add" and c[2].get("GODNS_USER_SNI_ENABLED") == "no" for c in bridge_calls)
          and any(c[0] == "user_update" and c[2].get("GODNS_USER_SNI_ENABLED") == "yes" for c in bridge_calls),
          (st_bad_add, st_add, st_upd, bridge_calls))

    # W2V-06: POST /api/sni/devices/toggle validation, normalization, rollback, blocked_devices preservation
    bad_prefixes = ["0.0.0.0/0", "::/0", "127.0.0.1", "::1", "0.0.0.0", "::", "224.0.0.1", "::ffff:127.0.0.1", "not-an-ip", ""]
    bad_statuses = [req("/api/sni/devices/toggle", method="POST", headers=H_WRITE, body={"prefix": bp, "enabled": False})[0] for bp in bad_prefixes]
    st_dt_noauth, _ = req("/api/sni/devices/toggle", method="POST", body={"prefix": "198.51.100.22", "enabled": False})
    st_dt_nocsrf, _ = req("/api/sni/devices/toggle", method="POST", headers={**H_READ, "Content-Type": "application/json"}, body={"prefix": "198.51.100.22", "enabled": False})
    st_dt_badb, _ = req("/api/sni/devices/toggle", method="POST", headers=H_WRITE, body={"prefix": "198.51.100.22", "enabled": "false"})

    st_blk_v4, b_blk_v4 = req("/api/sni/devices/toggle", method="POST", headers=H_WRITE, body={"prefix": "::ffff:198.51.100.22", "enabled": False})
    st_blk_v6, b_blk_v6 = req("/api/sni/devices/toggle", method="POST", headers=H_WRITE, body={"prefix": "2001:db8:42:1::9", "enabled": False})
    d_blk = json.loads(b_blk_v6)["data"]
    auth_after_dblk = json.loads((wdir / "run" / "sni" / "authorized_clients.json").read_text(encoding="utf-8"))["clients"]

    # Saving /api/sni/config must preserve blocked_devices!
    st_cfg_save, b_cfg_save = req("/api/sni/config", method="POST", headers=H_WRITE, body={"presets": ["gemini", "openai"]})
    d_cfg_save = json.loads(b_cfg_save)["data"]

    # Rollback test when sni-apply fails
    bridge_fail_action["name"] = "sni-apply"
    st_dt_rb, _ = req("/api/sni/devices/toggle", method="POST", headers=H_WRITE, body={"prefix": "198.51.100.11", "enabled": False})
    bridge_fail_action["name"] = None
    cfg_after_dt_rb = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))

    # Unblock v4 device
    st_unblk, b_unblk = req("/api/sni/devices/toggle", method="POST", headers=H_WRITE, body={"prefix": "198.51.100.22", "enabled": True})
    d_unblk = json.loads(b_unblk)["data"]
    check("W2V-06: POST /api/sni/devices/toggle validation, ::ffff:/IPv6 norm, preserve on /api/sni/config & rollback",
          all(s == 400 for s in bad_statuses) and st_dt_noauth == 401 and st_dt_nocsrf == 403 and st_dt_badb == 400
          and st_blk_v4 == 200 and st_blk_v6 == 200
          and "198.51.100.22/32" in d_blk["blocked_devices"] and "2001:db8:42:1::/64" in d_blk["blocked_devices"]
          and "198.51.100.22/32" not in auth_after_dblk and "2001:db8:42:1::/64" not in auth_after_dblk
          and any(dv["prefix"] == "198.51.100.22/32" and dv["device_sni_enabled"] is False and dv["effective_allowed"] is False for dv in d_blk["authorized_devices"])
          and st_cfg_save == 200 and "198.51.100.22/32" in d_cfg_save["blocked_devices"]
          and st_dt_rb == 502 and "198.51.100.11/32" not in cfg_after_dt_rb.get("blocked_devices", [])
          and st_unblk == 200 and "198.51.100.22/32" not in d_unblk["blocked_devices"],
          (bad_statuses, st_blk_v4, st_blk_v6, d_blk["blocked_devices"], st_cfg_save, st_dt_rb, st_unblk))

    # W2V-07: GET /api/logs/stream emits initial event: pulse (<4 KB) with users_live & sni_live, and updates on change
    c_sse = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=5)
    c_sse.request("GET", "/api/logs/stream", headers=H_READ)
    r_sse = c_sse.getresponse()
    ev1 = read_sse_event(r_sse.fp)
    ev2 = read_sse_event(r_sse.fp)
    p1 = json.loads(ev2[2]) if ev2 else {}
    p1_bytes = len(ev2[2].encode("utf-8")) if ev2 else 99999

    # Trigger live query -> expect queries immediately AND updated pulse within ~1.2s
    qdb.ingest_datagram(dg("ups", "_admin", "198.51.100.11", "pulse-check.example.com", 0, 1500, 0, "DoH", ""), ts_ms=int(time.time() * 1000))
    got_q = False
    got_p2 = None
    for _ in range(5):
        evx = read_sse_event(r_sse.fp)
        if not evx:
            break
        if evx[0] == "queries":
            got_q = True
        elif evx[0] == "pulse":
            got_p2 = json.loads(evx[2])
            if got_q:
                break
    r_sse.close()
    c_sse.close()
    gem_pulse = (p1.get("sni_live") or {}).get("presets", {}).get("gemini") or {}
    gem_pwins = gem_pulse.get("windows") or {}
    check("W2V-07: /api/logs/stream emits compact event: pulse with per-window users [N2] and updates on change",
          r_sse.status == 200 and ev1 is not None and ev1[0] == "hello"
          and ev2 is not None and ev2[0] == "pulse" and p1_bytes < 8192
          and "ts_ms" in p1 and "stats" in p1 and "_admin" in (p1.get("users_live") or {})
          and "u_9b1c2d3e" not in (p1.get("users_live") or {})
          and "sni_live" in p1 and "gemini" in (p1["sni_live"].get("presets") or {})
          and all(isinstance((gem_pwins.get(wk) or {}).get("users"), list) for wk in ("1h", "24h", "7d", "30d"))
          and any(u["user_id"] == "_admin" for u in gem_pwins["1h"]["users"])
          and isinstance(p1["sni_live"].get("devices"), list) and len(p1["sni_live"]["devices"]) >= 2
          and got_q and got_p2 is not None
          and (got_p2["users_live"]["_admin"]["last_domain"] == "pulse-check.example.com"),
          (ev1 and ev1[0], ev2 and ev2[0], p1_bytes, gem_pwins, got_q, got_p2 and got_p2["users_live"]["_admin"]))

    # W2V-08: [N2] quiet 1h window with 6h-old traffic reports empty 1h users and populated 24h users on pulse,
    # and [S2] /api/users/toggle, /api/users/rotate, and /api/users/remove all call flush_sni_auth()
    quiet_stats = dict(sni_stats_doc)
    quiet_stats["dim_1m"] = {}
    quiet_stats["dim_1h"] = {str(cur_h - 3600 * 6): {"_admin\tgemini": [4, 30_000, 600_000]}}
    quiet_stats["updated_at"] = int(time.time()) + 1
    (wdir / "run" / "sni" / "stats.json").write_text(json.dumps(quiet_stats), encoding="utf-8")
    p_quiet = srv._build_live_pulse_payload(qdb)
    gem_q_wins = (p_quiet["sni_live"]["presets"].get("gemini") or {}).get("windows") or {}

    flush_calls = [0]
    orig_flush_sni = qdb.flush_sni_auth
    def _counted_flush():
        flush_calls[0] += 1
        return orig_flush_sni()
    qdb.flush_sni_auth = _counted_flush
    st_tg, _ = req("/api/users/toggle", method="POST", headers=H_WRITE, body={"id": "u_deadbeef", "enabled": False})
    f_after_tg = flush_calls[0]
    st_rot, _ = req("/api/users/rotate", method="POST", headers=H_WRITE, body={"id": "u_deadbeef", "confirm": srv.confirm_word("rotate")})
    f_after_rot = flush_calls[0]
    st_rm, _ = req("/api/users/remove", method="POST", headers=H_WRITE, body={"id": "u_deadbeef", "confirm": "New Dev"})
    f_after_rm = flush_calls[0]
    qdb.flush_sni_auth = orig_flush_sni
    check("W2V-08: [N2] quiet 1h vs 24h pulse per-window users & [S2] flush_sni=True on toggle/rotate/remove",
          gem_q_wins.get("1h", {}).get("users") == []
          and any(u["user_id"] == "_admin" for u in gem_q_wins.get("24h", {}).get("users", []))
          and st_tg == 200 and f_after_tg == 1
          and st_rot == 200 and f_after_rot == 2
          and st_rm == 200 and f_after_rm == 3,
          (gem_q_wins.get("1h"), gem_q_wins.get("24h"), st_tg, f_after_tg, st_rot, f_after_rot, st_rm, f_after_rm))

    # VR-01: GET /api/overview/analytics?user=... validation + dim_1m/dim_1h/by_user in _sni_analytics_snapshot
    st_ua1, _ = req("/api/overview/analytics?window=24h&user=_admin", headers=H_READ)
    st_ua2, _ = req("/api/overview/analytics?window=24h&user=_admin_all", headers=H_READ)
    st_ua3, _ = req("/api/overview/analytics?window=24h&user=u_5a4d78a0", headers=H_READ)
    st_ubad1, _ = req("/api/overview/analytics?window=24h&user=../root", headers=H_READ)
    st_ubad2, _ = req("/api/overview/analytics?window=24h&user=admin", headers=H_READ)
    snap_oa = srv._sni_analytics_snapshot()
    check("VR-01: GET /api/overview/analytics?user=... validates filters and exposes dim_1m/dim_1h/by_user",
          st_ua1 == 200 and st_ua2 == 200 and st_ua3 == 200 and st_ubad1 == 400 and st_ubad2 == 400
          and isinstance(snap_oa.get("dim_1m"), dict) and isinstance(snap_oa.get("dim_1h"), dict)
          and isinstance(snap_oa.get("by_user"), dict),
          (st_ua1, st_ua2, st_ua3, st_ubad1, st_ubad2, sorted(snap_oa.keys())))

    # VR-02: POST /api/users/sni unified _admin + sync_dot (atomic update, sync_dot=False isolation, rollback of both keys)
    st_sd_bad, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": False, "sync_dot": "yes"})
    st_sd_off, b_sd_off = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": False})
    cfg_sd_off = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    st_sd_only, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": True, "sync_dot": False})
    cfg_sd_only = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    bridge_fail_action["name"] = "apply"
    st_sd_rb, _ = req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": False, "sync_dot": True})
    bridge_fail_action["name"] = None
    cfg_sd_rb = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    req("/api/users/sni", method="POST", headers=H_WRITE, body={"id": "_admin", "sni_enabled": True, "sync_dot": True})
    check("VR-02: POST /api/users/sni sync_dot=True updates & rolls back both sni_admin_enabled & sni_dot_enabled",
          st_sd_bad == 400 and st_sd_off == 200 and json.loads(b_sd_off)["data"].get("sync_dot") is True
          and cfg_sd_off.get("sni_admin_enabled") == "no" and cfg_sd_off.get("sni_dot_enabled") == "no"
          and st_sd_only == 200 and cfg_sd_only.get("sni_admin_enabled") == "yes" and cfg_sd_only.get("sni_dot_enabled") == "no"
          and st_sd_rb == 502 and cfg_sd_rb.get("sni_admin_enabled") == "yes" and cfg_sd_rb.get("sni_dot_enabled") == "no",
          (st_sd_bad, st_sd_off, cfg_sd_off, cfg_sd_only, st_sd_rb, cfg_sd_rb))

    # VR-03: POST /api/network/save atomic multi-field apply, confirm_dot_off gate & full rollback
    srv.ip_map_cached = lambda ttl=10.0, force=False: {
        "ips": [
            {"ip": "203.0.113.10", "family": 4},
            {"ip": "2001:db8:42::10", "family": 6},
        ],
        "components": [],
        "multi_ip_hint": {},
    }
    st_ns_noauth, _ = req("/api/network/save", method="POST", body={"ratelimit_qps": 150})
    st_ns_nocsrf, _ = req("/api/network/save", method="POST", headers={**H_READ, "Content-Type": "application/json"}, body={"ratelimit_qps": 150})
    st_ns_bothnone, _ = req("/api/network/save", method="POST", headers=H_WRITE, body={"bind_ip": "none", "bind_ip6": "none"})
    st_ns_eqports, _ = req("/api/network/save", method="POST", headers=H_WRITE, body={"doh_port": "853", "dot_port": "853", "dot_enabled": True})
    st_ns_dot_noconf, _ = req("/api/network/save", method="POST", headers=H_WRITE, body={"dot_enabled": False})
    st_ns_badqps, _ = req("/api/network/save", method="POST", headers=H_WRITE, body={"ratelimit_qps": 200000})

    bridge_calls.clear()
    st_ns_ok, b_ns_ok = req("/api/network/save", method="POST", headers=H_WRITE, body={
        "bind_ip": "203.0.113.10",
        "bind_ip6": "2001:db8:42::10",
        "doh_port": "443",
        "dot_port": "853",
        "dot_enabled": False,
        "confirm_dot_off": srv.confirm_word("dot_off"),
        "ratelimit_qps": 350,
    })
    d_ns_ok = json.loads(b_ns_ok)["data"]
    apply_cnt_1 = sum(1 for c in bridge_calls if c[0] == "apply")
    # Already False -> False must NOT require confirm_dot_off
    st_ns_noop_dot, _ = req("/api/network/save", method="POST", headers=H_WRITE, body={"dot_enabled": False, "ratelimit_qps": 360})

    # Rollback test when apply fails
    bridge_fail_action["name"] = "apply"
    st_ns_rb, _ = req("/api/network/save", method="POST", headers=H_WRITE, body={"doh_port": "4443", "ratelimit_qps": 999})
    bridge_fail_action["name"] = None
    cfg_ns_rb = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    check("VR-03: POST /api/network/save atomic multi-field apply, confirm_dot_off gate & full rollback",
          st_ns_noauth == 401 and st_ns_nocsrf == 403 and st_ns_bothnone == 400
          and st_ns_eqports == 400 and st_ns_dot_noconf == 400 and st_ns_badqps == 400
          and st_ns_ok == 200 and apply_cnt_1 == 1 and d_ns_ok["ratelimit_qps"] == 350
          and d_ns_ok["dot_enabled"] is False and d_ns_ok["bind_ip6"] == "2001:db8:42::10"
          and st_ns_noop_dot == 200
          and st_ns_rb == 502 and cfg_ns_rb.get("doh_port") == "443" and cfg_ns_rb.get("ratelimit_qps") == "360",
          (st_ns_noauth, st_ns_nocsrf, st_ns_bothnone, st_ns_eqports, st_ns_dot_noconf, st_ns_badqps, st_ns_ok, apply_cnt_1, st_ns_noop_dot, st_ns_rb, cfg_ns_rb))

    # VR-04: Quick-Setup Stage 4 SNI Proxy (/api/setup/state, /api/setup/step/protection & /api/setup/step/deploy rollback)
    sapi = srv._setup_api()
    srv.discover_host_ips = lambda: {"v4": ["203.0.113.10"], "v6": []}
    srv._config_set_many({"sni_proxy_enabled": "no", "doh_port": "443"})
    (wdir / "etc" / "sni-domains.list").unlink(missing_ok=True)
    setup_secret = "W135SetupSecretPath0001234567890"
    sapi.save_state(srv, {
        "status": "active",
        "password_set": True,
        "current": "deploy",
        "stages": {"password": "done", "network": "done", "cert": "done", "upstreams": "done"},
        "answers": {},
        "steps": {},
        "link": {"secret": setup_secret, "expires": int(time.time()) + 3600, "bind": False, "ip": ""},
    })
    st_view = sapi.public_state_view(srv, sapi.load_state(srv))

    # Create authenticated setup session cookie via _SetupSessions
    sess_tok = sapi.SETUP_SESSIONS.create("password", "127.0.0.1")
    H_SETUP = {
        "Host": f"127.0.0.1:{loc_port}",
        "Cookie": f"gd_setup={sess_tok}",
        "X-GoDNS-Admin": "1",
        "Content-Type": "application/json",
    }
    st_sp_bad, _ = req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200, "sni_enabled": True, "sni_presets": ["nonexistent_preset"]
    })
    st_sp_ok, b_sp_ok = req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200, "sni_enabled": True, "sni_presets": ["gemini", "openai", "claude"]
    })
    d_sp_ok = json.loads(b_sp_ok)
    sni_cfg_written = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    cfg_before_deploy = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    sni_doms_premature = (wdir / "etc" / "sni-domains.list").exists()
    st_view_after_prot = sapi.public_state_view(srv, sapi.load_state(srv))

    # S1 regression: deploy runs setup_deploy with sni_proxy_enabled=="no", then enables SNI & calls sni-apply;
    # when sni-apply fails (rc=1), sni_proxy_enabled is rolled back to "no" and bridge("apply") is invoked.
    def _wait_setup_job(timeout_s=5.0):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            jst = sapi.SETUP_JOBS.status()
            if jst and jst.get("state") in ("done", "failed"):
                return jst
            time.sleep(0.02)
        return sapi.SETUP_JOBS.status()

    bridge_calls.clear()
    bridge_sni_flags.clear()
    bridge_fail_action["name"] = "sni-apply"
    st_dep_rb, _ = req(f"/setup-{setup_secret}/api/setup/step/deploy", method="POST", headers=H_SETUP, body={})
    job_rb = _wait_setup_job()
    bridge_fail_action["name"] = None
    cfg_after_sni_fail = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    rb_actions = [c[0] for c in bridge_calls]
    rb_setup_flag = next((f[1] for f in bridge_sni_flags if f[0] == "setup_deploy"), None)
    rb_sni_flag = next((f[1] for f in bridge_sni_flags if f[0] == "sni-apply"), None)
    rb_sni_item = next((it for it in (job_rb or {}).get("items", []) if it.get("item") == "sni"), {})

    # Happy-path deploy when sni-apply succeeds: sni_proxy_enabled=="yes" & sni item "ok", no fallback apply
    bridge_calls.clear()
    bridge_sni_flags.clear()
    st_dep_ok, _ = req(f"/setup-{setup_secret}/api/setup/step/deploy", method="POST", headers=H_SETUP, body={})
    job_ok = _wait_setup_job()
    cfg_after_sni_ok = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    ok_actions = [c[0] for c in bridge_calls]
    ok_sni_item = next((it for it in (job_ok or {}).get("items", []) if it.get("item") == "sni"), {})

    st_sp_off, b_sp_off = req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200, "sni_enabled": False
    })
    cfg_after_off = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    st_view_after_off = sapi.public_state_view(srv, sapi.load_state(srv))
    # When DoH port != 443 -> sni_eligible=False and sni_enabled=True returns 409
    srv._config_set_many({"doh_port": "4443"})
    st_view_inelig = sapi.public_state_view(srv, sapi.load_state(srv))
    st_sp_409, _ = req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200, "sni_enabled": True, "sni_presets": ["gemini"]
    })
    check("VR-04: Quick-Setup Stage 4 SNI deferred activation, sni-apply failure rollback & 409 non-443 gate",
          st_view["sni_eligible"] is True and st_view["sni_enabled"] is False
          and st_view["sni_spoof_ipv4"] == "203.0.113.10"
          and len(st_view["sni_presets_catalog"]) == len(srv._sni_catalog_mod().PRESET_ORDER)
          and st_sp_bad == 400 and st_sp_ok == 200 and d_sp_ok.get("sni_enabled") is True
          and sni_cfg_written.get("presets") == ["gemini", "openai", "claude"]
          and cfg_before_deploy.get("sni_proxy_enabled") == "no"
          and not sni_doms_premature
          and st_view_after_prot["sni_enabled"] is True
          and st_view_after_prot["sni_presets"] == ["gemini", "openai", "claude"]
          and st_dep_rb == 200 and (job_rb or {}).get("state") == "done"
          and rb_setup_flag == "no" and rb_sni_flag == "yes"
          and "setup_deploy" in rb_actions and "sni-apply" in rb_actions and "apply" in rb_actions
          and rb_actions.index("setup_deploy") < rb_actions.index("sni-apply") < rb_actions.index("apply")
          and cfg_after_sni_fail.get("sni_proxy_enabled") == "no"
          and rb_sni_item.get("state") == "warn"
          and st_dep_ok == 200 and (job_ok or {}).get("state") == "done"
          and "apply" not in ok_actions
          and cfg_after_sni_ok.get("sni_proxy_enabled") == "yes"
          and cfg_after_sni_ok.get("sni_spoof_ipv4") == "203.0.113.10"
          and ok_sni_item.get("state") == "ok"
          and st_sp_off == 200 and json.loads(b_sp_off).get("sni_enabled") is False
          and cfg_after_off.get("sni_proxy_enabled") == "no"
          and st_view_after_off["sni_enabled"] is False
          and st_view_inelig["sni_eligible"] is False and st_view_inelig["sni_ineligible_reason"] == "port_not_443"
          and st_sp_409 == 409,
          (st_view.get("sni_eligible"), cfg_before_deploy.get("sni_proxy_enabled"), sni_doms_premature,
           st_view_after_prot.get("sni_enabled"), st_dep_rb, (job_rb or {}).get("state"), rb_setup_flag, rb_sni_flag,
           rb_actions, cfg_after_sni_fail.get("sni_proxy_enabled"), rb_sni_item,
           st_dep_ok, (job_ok or {}).get("state"), ok_actions, cfg_after_sni_ok.get("sni_proxy_enabled"), ok_sni_item,
           st_sp_off, cfg_after_off.get("sni_proxy_enabled"), st_sp_409))

    # VR-05: SETUP_SPA_CSP compliance & RU/EN STR parity on static/setup/setup.js
    import re as _re
    sjs_src = (repo / "godns-web" / "static" / "setup" / "setup.js").read_text(encoding="utf-8")
    shtml_src = (repo / "godns-web" / "static" / "setup" / "index.html").read_text(encoding="utf-8")
    m_str = _re.search(r"var STR = \{\s*ru:\s*\{(.*?)\n    \},\s*en:\s*\{(.*?)\n    \}\s*\};", sjs_src, _re.S)
    ru_k = set(_re.findall(r"^\s{6}([a-zA-Z0-9_]+):", m_str.group(1), _re.M)) if m_str else set()
    en_k = set(_re.findall(r"^\s{6}([a-zA-Z0-9_]+):", m_str.group(2), _re.M)) if m_str else set()
    check("VR-05: static/setup/* obeys SETUP_SPA_CSP (0 style=, 0 .style., 0 innerHTML) & RU/EN STR parity",
          ".style." not in sjs_src and "style=" not in sjs_src and "innerHTML" not in sjs_src
          and "style=" not in shtml_src and "<style" not in shtml_src
          and len(ru_k) > 300 and ru_k == en_k,
          (len(ru_k), len(en_k), ru_k ^ en_k))

    # W6-01: GET /api/backups/download auth, streaming, headers, traversal/symlink/missing rejection
    import base64 as _b64
    import csv as _csv
    import io as _io
    import shutil as _shutil
    import socket as _sock
    import subprocess as _subp
    import tarfile as _tarfile

    bk_dir = wdir / "backups"
    bk_dir.mkdir(parents=True, exist_ok=True)
    # Build a valid >64KB .tar.gz archive so multi-chunk streaming is exercised
    tar_buf = _io.BytesIO()
    with _tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
        cfg_bytes = b'{"domain":"dns.example.org","doh_port":"443"}\n'
        ti = _tarfile.TarInfo("godns-backup/state/config.json")
        ti.size = len(cfg_bytes)
        tf.addfile(ti, _io.BytesIO(cfg_bytes))
        pad_bytes = os.urandom(80 * 1024)
        ti2 = _tarfile.TarInfo("godns-backup/state/pad.bin")
        ti2.size = len(pad_bytes)
        tf.addfile(ti2, _io.BytesIO(pad_bytes))
    valid_tgz = tar_buf.getvalue()
    valid_arc = bk_dir / "godns-valid-2026.tar.gz"
    valid_arc.write_bytes(valid_tgz)
    enc_arc = bk_dir / "godns-valid-2026.tar.gz.enc"
    enc_dummy = b"Salted__" + b"01234567" + b"ciphertext-bytes"
    enc_arc.write_bytes(enc_dummy)
    sym_target = wdir / "etc" / "users.json"
    sym_arc = bk_dir / "godns-symlink.tar.gz"
    sym_arc.unlink(missing_ok=True)
    sym_arc.symlink_to(sym_target)

    st_dl_noauth, _, _ = req_full("/api/backups/download?name=godns-valid-2026.tar.gz")
    st_dl_ok, h_dl_ok, b_dl_ok = req_full("/api/backups/download?name=godns-valid-2026.tar.gz", headers=H_READ)
    st_dl_enc, h_dl_enc, b_dl_enc = req_full("/api/backups/download?name=godns-valid-2026.tar.gz.enc", headers=H_READ)
    st_dl_trav, _, _ = req_full("/api/backups/download?name=../etc/passwd", headers=H_READ)
    st_dl_trav2, _, _ = req_full("/api/backups/download?name=../../etc/passwd.tar.gz", headers=H_READ)
    st_dl_sym, _, _ = req_full("/api/backups/download?name=godns-symlink.tar.gz", headers=H_READ)
    st_dl_miss, _, _ = req_full("/api/backups/download?name=does-not-exist.tar.gz", headers=H_READ)
    check("W6-01: GET /api/backups/download auth, multi-chunk stream, headers & traversal/symlink/missing guards",
          st_dl_noauth == 401
          and st_dl_ok == 200 and b_dl_ok == valid_tgz
          and h_dl_ok.get("content-type") == "application/gzip"
          and h_dl_ok.get("content-disposition") == 'attachment; filename="godns-valid-2026.tar.gz"'
          and h_dl_ok.get("content-length") == str(len(valid_tgz))
          and h_dl_ok.get("cache-control") == "no-store"
          and h_dl_ok.get("x-content-type-options") == "nosniff"
          and st_dl_enc == 200 and b_dl_enc == enc_dummy
          and h_dl_enc.get("content-type") == "application/octet-stream"
          and st_dl_trav == 400 and st_dl_trav2 == 400 and st_dl_sym == 400 and st_dl_miss == 404,
          (st_dl_noauth, st_dl_ok, h_dl_ok, st_dl_enc, st_dl_trav, st_dl_trav2, st_dl_sym, st_dl_miss))

    # W6-02: POST /api/backups/upload auth/CSRF, >20MB 413, corrupt 400, traversal tar 400 & valid restore + cleanup
    valid_b64 = _b64.b64encode(valid_tgz).decode("ascii")
    st_up_noauth, _ = req("/api/backups/upload", method="POST", body={"filename": "a.tar.gz", "content_b64": valid_b64})
    st_up_nocsrf, _ = req("/api/backups/upload", method="POST", headers={**H_READ, "Content-Type": "application/json"},
                          body={"filename": "a.tar.gz", "content_b64": valid_b64})
    st_up_badname, _ = req("/api/backups/upload", method="POST", headers=H_WRITE,
                           body={"filename": "../evil.tar.gz", "content_b64": valid_b64})
    st_up_corrupt, _ = req("/api/backups/upload", method="POST", headers=H_WRITE,
                           body={"filename": "bad.tar.gz", "content_b64": _b64.b64encode(b"not-a-gzip-file").decode("ascii")})
    # Tar archive with unsafe traversal member -> 400
    evil_buf = _io.BytesIO()
    with _tarfile.open(fileobj=evil_buf, mode="w:gz") as tf:
        ti_e = _tarfile.TarInfo("../escape.txt")
        ti_e.size = 4
        tf.addfile(ti_e, _io.BytesIO(b"nope"))
    st_up_eviltar, _ = req("/api/backups/upload", method="POST", headers=H_WRITE,
                           body={"filename": "evil.tar.gz", "content_b64": _b64.b64encode(evil_buf.getvalue()).decode("ascii")})
    # >20MB oversized Content-Length (>28MB JSON cap) -> 413 without allocating 30MB
    with _sock.create_connection(("127.0.0.1", loc_port), timeout=5) as raw_s:
        raw_req = (
            f"POST /api/backups/upload HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{loc_port}\r\n"
            f"X-GoDNS-Token: {admin_tok}\r\n"
            f"X-GoDNS-Admin: 1\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: 30000000\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        raw_s.sendall(raw_req)
        raw_resp = raw_s.recv(4096).decode("utf-8", "replace")
    st_up_413_hdr = int(raw_resp.split(" ", 2)[1]) if raw_resp.startswith("HTTP/") else 0
    # >20MB decoded base64 payload (20MB + 3 bytes -> ~26.7MB b64, below 28MB JSON cap) -> 413
    big_b64 = "A" * ((20 * 1024 * 1024 // 3 + 2) * 4)
    st_up_413_dec, _ = req("/api/backups/upload", method="POST", headers=H_WRITE,
                           body={"filename": "huge.tar.gz", "content_b64": big_b64})

    # Valid upload invokes bridge("backup_restore", <staged_name>) and deletes staged temp archive in finally
    bridge_calls.clear()
    st_up_ok, b_up_ok = req("/api/backups/upload", method="POST", headers=H_WRITE,
                            body={"filename": "offserver-ok.tar.gz", "content_b64": valid_b64})
    d_up_ok = json.loads(b_up_ok)
    bk_restore_calls = [c for c in bridge_calls if c[0] == "backup_restore"]
    leftover_uploads = [p.name for p in bk_dir.glob("upload-*")]
    check("W6-02: POST /api/backups/upload auth/CSRF, >20MB 413, corrupt/traversal 400, backup_restore & cleanup",
          st_up_noauth == 401 and st_up_nocsrf == 403 and st_up_badname == 400
          and st_up_corrupt == 400 and st_up_eviltar == 400
          and st_up_413_hdr == 413 and st_up_413_dec == 413
          and st_up_ok == 200 and d_up_ok.get("ok") is True
          and d_up_ok.get("data", {}).get("restored") == "offserver-ok.tar.gz"
          and len(bk_restore_calls) == 1 and bk_restore_calls[0][1][0].startswith("upload-")
          and bk_restore_calls[0][1][0].endswith(".tar.gz")
          and not leftover_uploads,
          (st_up_noauth, st_up_nocsrf, st_up_badname, st_up_corrupt, st_up_eviltar,
           st_up_413_hdr, st_up_413_dec, st_up_ok, d_up_ok, bk_restore_calls, leftover_uploads))

    # W6-03: GET /api/logs/export?format=csv|json filters, auth, streaming headers & CSV formula neutralization
    qdb.ingest_datagram(
        dg("self", "u_5a4d78a0", "198.51.100.22", "=CMD('calc').evil.test", 3, 180, 1, "DoH", "+SUM(1,2)"),
        ts_ms=now_ms - 500,
    )
    qdb.flush(checkpoint=False)

    st_ex_noauth, _, _ = req_full("/api/logs/export?format=csv")
    st_ex_badfmt, _, _ = req_full("/api/logs/export?format=xml", headers=H_READ)
    st_ex_csv, h_ex_csv, b_ex_csv = req_full(
        "/api/logs/export?format=csv&client=u_5a4d78a0&outcome=blocked&q=evil.test&limit=100",
        headers=H_READ,
    )
    csv_rows = list(_csv.reader(_io.StringIO(b_ex_csv.decode("utf-8"))))
    st_ex_json, h_ex_json, b_ex_json = req_full(
        f"/api/logs/export?format=json&user=u_5a4d78a0&q=chatgpt&since_ms={now_ms - 10000}&until_ms={now_ms}",
        headers=H_READ,
    )
    json_rows = json.loads(b_ex_json.decode("utf-8"))
    csv_hdr = csv_rows[0] if csv_rows else []
    csv_data = csv_rows[1:] if len(csv_rows) > 1 else []
    dom_col = csv_hdr.index("domain") if "domain" in csv_hdr else -1
    src_col = csv_hdr.index("source") if "source" in csv_hdr else -1
    check("W6-03: GET /api/logs/export CSV/JSON filters, headers, auth & =CMD/+SUM CSV formula neutralization",
          st_ex_noauth == 401 and st_ex_badfmt == 400
          and st_ex_csv == 200
          and h_ex_csv.get("content-type", "").startswith("text/csv")
          and h_ex_csv.get("cache-control") == "no-store"
          and h_ex_csv.get("x-content-type-options") == "nosniff"
          and "attachment; filename=\"godns-queries-" in h_ex_csv.get("content-disposition", "")
          and h_ex_csv.get("content-disposition", "").endswith('.csv"')
          and len(csv_data) == 1 and dom_col >= 0 and src_col >= 0
          and csv_data[0][dom_col].startswith("'=")
          and csv_data[0][src_col].startswith("'+")
          and st_ex_json == 200
          and h_ex_json.get("content-type", "").startswith("application/json")
          and h_ex_json.get("content-disposition", "").endswith('.json"')
          and isinstance(json_rows, list) and len(json_rows) == 1
          and json_rows[0].get("domain") == "chatgpt.com"
          and json_rows[0].get("user_id") == "u_5a4d78a0",
          (st_ex_noauth, st_ex_badfmt, st_ex_csv, h_ex_csv, csv_rows, st_ex_json, h_ex_json, json_rows))

    # W6-04: GET /api/service includes additive multi-service health strip "units" while preserving existing fields
    srv.invalidate_service_cache()
    st_svc, b_svc = req("/api/service", headers=H_READ)
    d_svc = json.loads(b_svc)["data"]
    units = d_svc.get("units")
    expected_uids = [
        "dnsdist", "godns-web", "godns-sni", "godns-bot",
        "godns-ipcert.timer", "godns-filters-update.timer", "warp-svc",
    ]
    unit_ids = [u.get("id") for u in (units or [])]
    units_shape_ok = isinstance(units, list) and all(
        isinstance(u, dict)
        and isinstance(u.get("id"), str) and isinstance(u.get("unit"), str)
        and isinstance(u.get("installed"), bool) and isinstance(u.get("active"), bool)
        and isinstance(u.get("state"), str)
        for u in units
    )
    check("W6-04: GET /api/service preserves existing fields and adds 7-unit multi-service health strip",
          st_svc == 200
          and all(k in d_svc for k in ("service", "engine", "engine_version", "main_pid", "since", "listen", "drift", "domain"))
          and units_shape_ok and unit_ids == expected_uids,
          (st_svc, list(d_svc.keys()), unit_ids, units))

    # W6-05: POST /api/backups/upload encrypted .tar.gz.enc decrypt/validate + 502 cleanup on bridge failure
    enc_ok = True
    enc_detail = ""
    if _shutil.which("openssl"):
        enc_pw = "TestPass-W6-Secret!"
        enc_proc = _subp.run(
            ["openssl", "enc", "-aes-256-cbc", "-salt", "-pbkdf2", "-pass", f"pass:{enc_pw}"],
            input=valid_tgz,
            stdout=_subp.PIPE,
            stderr=_subp.DEVNULL,
            timeout=15,
            check=False,
        )
        if enc_proc.returncode == 0 and enc_proc.stdout.startswith(b"Salted__"):
            enc_b64 = _b64.b64encode(enc_proc.stdout).decode("ascii")
            st_enc_nopw, _ = req("/api/backups/upload", method="POST", headers=H_WRITE,
                                 body={"filename": "sec.tar.gz.enc", "content_b64": enc_b64})
            st_enc_badpw, _ = req("/api/backups/upload", method="POST", headers=H_WRITE,
                                  body={"filename": "sec.tar.gz.enc", "content_b64": enc_b64, "password": "wrong"})
            bridge_calls.clear()
            st_enc_good, b_enc_good = req("/api/backups/upload", method="POST", headers=H_WRITE,
                                          body={"filename": "sec.tar.gz.enc", "content_b64": enc_b64, "password": enc_pw})
            enc_ok = (
                st_enc_nopw == 400 and st_enc_badpw == 400
                and st_enc_good == 200 and json.loads(b_enc_good).get("ok") is True
                and any(c[0] == "backup_restore" for c in bridge_calls)
            )
            enc_detail = (st_enc_nopw, st_enc_badpw, st_enc_good)
    bridge_fail_action["name"] = "backup_restore"
    st_up_502, _ = req("/api/backups/upload", method="POST", headers=H_WRITE,
                       body={"filename": "fail-restore.tar.gz", "content_b64": valid_b64})
    bridge_fail_action["name"] = None
    leftover_after_502 = [p.name for p in bk_dir.glob("upload-*")]
    check("W6-05: POST /api/backups/upload encrypted .tar.gz.enc validation & temp cleanup on 502 failure",
          enc_ok and st_up_502 == 502 and not leftover_after_502,
          (enc_ok, enc_detail, st_up_502, leftover_after_502))

    # W3-01: /api/warp/status (TTL cache + ?probe=1), /api/warp/setup async job + 0600 temp file cleanup + scrub,
    #        /api/warp/key (bad-format 400, device-limit-1056 422, ok 200), /api/warp/toggle
    srv.invalidate_warp_status_cache()
    bridge_calls.clear()
    bridge_secret_snaps.clear()
    st_ws_noauth, _ = req("/api/warp/status")
    st_ws_1, b_ws_1 = req("/api/warp/status", headers=H_READ)
    st_ws_2, _ = req("/api/warp/status", headers=H_READ)
    st_ws_p, b_ws_p = req("/api/warp/status?probe=1", headers=H_READ)
    ws_calls = [c for c in bridge_calls if c[0] == "warp-status"]
    d_ws_1 = json.loads(b_ws_1)["data"]
    d_ws_p = json.loads(b_ws_p)["data"]

    st_wset_noauth, _ = req("/api/warp/setup", method="POST", body={"activate_sni": True})
    st_wset_nocsrf, _ = req("/api/warp/setup", method="POST", headers={**H_READ, "Content-Type": "application/json"}, body={"activate_sni": True})
    st_wset_badk, b_wset_badk = req("/api/warp/setup", method="POST", headers=H_WRITE, body={"plus_key": "not-a-valid-key"})
    bridge_calls.clear()
    bridge_secret_snaps.clear()
    test_wkey = "ABCD-1234-EFGH-5678"
    test_ghtok = "ghp_Wave3BTestToken1234567890"
    st_wset_ok, b_wset_ok = req("/api/warp/setup", method="POST", headers=H_WRITE, body={
        "plus_key": test_wkey,
        "gh_token": test_ghtok,
        "activate_sni": True,
    })
    jid_w = json.loads(b_wset_ok)["data"]["job"]
    job_w = None
    deadline_w = time.monotonic() + 5.0
    while time.monotonic() < deadline_w:
        st_j, b_j = req(f"/api/jobs/{jid_w}", headers=H_READ)
        if st_j == 200:
            jd = json.loads(b_j)["data"]
            if jd.get("state") in ("done", "failed"):
                job_w = jd
                break
        time.sleep(0.02)
    wk_snaps = [s for s in bridge_secret_snaps if s[0] == "warp-setup" and s[1] == "GODNS_WARP_KEY_FILE"]
    gh_snaps = [s for s in bridge_secret_snaps if s[0] == "gh_token_save" and s[1] == "GODNS_GH_TOKEN_FILE"]
    wset_argv_leak = any(test_wkey in str(c[1]) or test_ghtok in str(c[1]) for c in bridge_calls)
    wset_out_leak = test_wkey in str((job_w or {}).get("output", "")) or test_ghtok in str((job_w or {}).get("output", ""))
    wset_files_cleaned = all(not Path(s[2]).exists() for s in wk_snaps + gh_snaps)

    # POST /api/warp/key: bad-format 400, device-limit-1056 422, happy-path 200
    st_wk_bad, b_wk_bad = req("/api/warp/key", method="POST", headers=H_WRITE, body={"plus_key": "bad!"})
    warp_mock["key_reason"] = "device-limit-1056"
    bridge_secret_snaps.clear()
    st_wk_1056, b_wk_1056 = req("/api/warp/key", method="POST", headers=H_WRITE, body={"plus_key": "ZZZZ-1111-YYYY-9999"})
    d_wk_1056 = json.loads(b_wk_1056)
    wk_1056_cleaned = all(not Path(s[2]).exists() for s in bridge_secret_snaps)
    warp_mock["key_reason"] = "ok"
    st_wk_ok, b_wk_ok = req("/api/warp/key", method="POST", headers=H_WRITE, body={"plus_key": test_wkey})
    d_wk_ok = json.loads(b_wk_ok)["data"]

    # POST /api/warp/toggle
    st_wt_bad, _ = req("/api/warp/toggle", method="POST", headers=H_WRITE, body={"action": "restart"})
    st_wt_on, b_wt_on = req("/api/warp/toggle", method="POST", headers=H_WRITE, body={"action": "connect"})
    st_wt_off, b_wt_off = req("/api/warp/toggle", method="POST", headers=H_WRITE, body={"action": "disconnect"})
    check("W3-01: /api/warp/status cache/probe, /api/warp/setup async+0600+scrub, /api/warp/key 1056/400 & /api/warp/toggle",
          st_ws_noauth == 401 and st_ws_1 == 200 and st_ws_2 == 200 and st_ws_p == 200
          and len(ws_calls) == 2 and d_ws_1["tier"] == "free" and d_ws_p["tier"] == "plus" and d_ws_p["egress_ip"] == "104.28.1.99"
          and st_wset_noauth == 401 and st_wset_nocsrf == 403 and st_wset_badk == 400
          and json.loads(b_wset_badk).get("last_reason") == "bad-format"
          and st_wset_ok == 200 and (job_w or {}).get("state") == "done"
          and len(wk_snaps) == 1 and wk_snaps[0][3] is True and wk_snaps[0][4] == 0o600 and wk_snaps[0][5] == test_wkey
          and len(gh_snaps) == 1 and gh_snaps[0][3] is True and gh_snaps[0][4] == 0o600 and gh_snaps[0][5] == test_ghtok
          and not wset_argv_leak and not wset_out_leak and wset_files_cleaned
          and st_wk_bad == 400 and json.loads(b_wk_bad).get("last_reason") == "bad-format"
          and st_wk_1056 == 422 and d_wk_1056.get("last_reason") == "device-limit-1056" and wk_1056_cleaned
          and st_wk_ok == 200 and d_wk_ok.get("tier") == "plus" and d_wk_ok.get("masked_key") == "***-***-***-5678"
          and st_wt_bad == 400 and st_wt_on == 200 and json.loads(b_wt_on)["data"]["connected"] is True
          and st_wt_off == 200 and json.loads(b_wt_off)["data"]["connected"] is False,
          (len(ws_calls), st_wset_badk, job_w, wk_snaps, gh_snaps, wset_argv_leak, wset_out_leak,
           wset_files_cleaned, st_wk_bad, st_wk_1056, d_wk_1056, st_wk_ok, st_wt_bad, st_wt_on, st_wt_off))

    # W3-02: POST /api/sni/config socks5_user + socks5_pass persistence, masking, preserve-on-omit & clear-on-empty
    srv._config_set_many({"doh_port": "443", "sni_proxy_enabled": "yes"})
    s5_secret = "S5SuperSecretPass!42"
    st_s5_bad, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={"socks5_user": "bad\nuser"})
    st_s5_set, b_s5_set = req("/api/sni/config", method="POST", headers=H_WRITE, body={
        "enabled": True,
        "exit_mode": "socks5",
        "socks5_addr": "127.0.0.1:1080",
        "socks5_user": "proxyuser",
        "socks5_pass": s5_secret,
    })
    sni_cfg_s5 = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    sni_cfg_mode = (wdir / "etc" / "sni-config.json").stat().st_mode & 0o777
    st_s5_get, b_s5_get = req("/api/sni/status", headers=H_READ)
    d_s5_get = json.loads(b_s5_get)["data"]
    # Omit socks5_pass -> must preserve stored password
    st_s5_keep, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={"socks5_user": "proxyuser2"})
    sni_cfg_keep = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    # Explicit "" -> clears password
    st_s5_clr, b_s5_clr = req("/api/sni/config", method="POST", headers=H_WRITE, body={"socks5_pass": ""})
    sni_cfg_clr = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    # Also verify socks5_clear_pass: true
    req("/api/sni/config", method="POST", headers=H_WRITE, body={"socks5_pass": s5_secret})
    st_s5_clr2, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={"socks5_clear_pass": True, "exit_mode": "direct"})
    sni_cfg_clr2 = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    check("W3-02: POST /api/sni/config socks5_user/pass persistence, 0640 mode, masking, preserve-on-omit & clear",
          st_s5_bad == 400 and st_s5_set == 200 and st_s5_get == 200
          and sni_cfg_s5.get("socks5_user") == "proxyuser" and sni_cfg_s5.get("socks5_pass") == s5_secret
          and sni_cfg_mode == 0o640
          and d_s5_get.get("socks5_user") == "proxyuser" and d_s5_get.get("socks5_auth_set") is True
          and isinstance(d_s5_get.get("warp_port"), int)
          and s5_secret not in b_s5_set and s5_secret not in b_s5_get
          and st_s5_keep == 200 and sni_cfg_keep.get("socks5_user") == "proxyuser2" and sni_cfg_keep.get("socks5_pass") == s5_secret
          and st_s5_clr == 200 and sni_cfg_clr.get("socks5_pass") == "" and json.loads(b_s5_clr)["data"]["socks5_auth_set"] is False
          and st_s5_clr2 == 200 and sni_cfg_clr2.get("socks5_pass") == "",
          (st_s5_bad, st_s5_set, sni_cfg_mode, d_s5_get.get("socks5_user"), d_s5_get.get("socks5_auth_set"),
           sni_cfg_keep.get("socks5_pass"), sni_cfg_clr.get("socks5_pass"), sni_cfg_clr2.get("socks5_pass")))

    # W3-03: Quick-Setup Stage 4 sni_exit_mode="warp" + warp_plus_key (never in setup.json) & fallback to direct on WARP failure
    srv._config_set_many({"doh_port": "443", "sni_proxy_enabled": "no"})
    setup_wkey = "W333-4444-5555-6666"
    st_sp_wbad, _ = req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200, "sni_enabled": True, "sni_exit_mode": "invalid_exit"
    })
    st_sp_wkeybad, _ = req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200, "sni_enabled": True, "sni_exit_mode": "warp", "warp_plus_key": "bad"
    })
    st_sp_warp, b_sp_warp = req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200,
        "sni_enabled": True, "sni_presets": ["gemini", "openai"],
        "sni_exit_mode": "warp", "warp_plus_key": setup_wkey,
    })
    setup_json_raw = (wdir / "etc" / "setup.json").read_text(encoding="utf-8")
    st_view_warp = sapi.public_state_view(srv, sapi.load_state(srv))
    # Simulate warp-setup failure -> deploy must fall back to exit_mode="direct" and still activate SNI on :443
    bridge_calls.clear()
    bridge_secret_snaps.clear()
    bridge_fail_action["name"] = "warp-setup"
    st_dep_wfail, _ = req(f"/setup-{setup_secret}/api/setup/step/deploy", method="POST", headers=H_SETUP, body={})
    job_wfail = _wait_setup_job()
    bridge_fail_action["name"] = None
    wfail_cfg = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    wfail_main_cfg = json.loads((wdir / "opt" / "config.json").read_text(encoding="utf-8"))
    wfail_warp_item = next((it for it in (job_wfail or {}).get("items", []) if it.get("item") == "warp"), {})
    wfail_sni_item = next((it for it in (job_wfail or {}).get("items", []) if it.get("item") == "sni"), {})
    wfail_key_snaps = [s for s in bridge_secret_snaps if s[0] == "warp-setup" and s[1] == "GODNS_WARP_KEY_FILE"]
    wfail_key_cleaned = all(not Path(s[2]).exists() for s in wfail_key_snaps)
    check("W3-03: Quick-Setup Stage 4 WARP key never persisted in setup.json & WARP failure falls back to direct SNI",
          st_sp_wbad == 400 and st_sp_wkeybad == 400 and st_sp_warp == 200
          and json.loads(b_sp_warp).get("sni_exit_mode") == "warp"
          and json.loads(b_sp_warp).get("warp_key_staged") is True
          and setup_wkey not in setup_json_raw
          and setup_wkey not in json.dumps(st_view_warp)
          and st_view_warp.get("sni_exit_mode") == "warp"
          and isinstance(st_view_warp.get("warp_detected"), bool)
          and isinstance(st_view_warp.get("warp_port"), int)
          and isinstance(st_view_warp.get("gh_token_available"), bool)
          and st_dep_wfail == 200 and (job_wfail or {}).get("state") == "done"
          and len(wfail_key_snaps) == 1 and wfail_key_snaps[0][4] == 0o600 and wfail_key_snaps[0][5] == setup_wkey
          and wfail_key_cleaned
          and wfail_warp_item.get("state") == "warn"
          and wfail_cfg.get("exit_mode") == "direct"
          and wfail_sni_item.get("state") == "ok"
          and wfail_main_cfg.get("sni_proxy_enabled") == "yes",
          (st_sp_wbad, st_sp_wkeybad, st_sp_warp, setup_wkey in setup_json_raw, st_view_warp.get("sni_exit_mode"),
           wfail_key_snaps, wfail_key_cleaned, wfail_warp_item, wfail_cfg.get("exit_mode"), wfail_sni_item))

    # W3-04: Quick-Setup Stage 4 WARP happy-path sets exit_mode="warp" & custom socks_port before sni-apply
    srv._config_set_many({"doh_port": "443", "sni_proxy_enabled": "no"})
    warp_mock["setup_port"] = 40012
    req(f"/setup-{setup_secret}/api/setup/step/protection", method="POST", headers=H_SETUP, body={
        "preset": "basic", "schedule": "12h", "qps": 200,
        "sni_enabled": True, "sni_presets": ["gemini", "openai"],
        "sni_exit_mode": "warp",
    })
    bridge_calls.clear()
    st_dep_wok, _ = req(f"/setup-{setup_secret}/api/setup/step/deploy", method="POST", headers=H_SETUP, body={})
    job_wok = _wait_setup_job()
    warp_mock["setup_port"] = 40000
    wok_cfg = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    wok_actions = [c[0] for c in bridge_calls]
    wok_warp_item = next((it for it in (job_wok or {}).get("items", []) if it.get("item") == "warp"), {})
    wok_sni_item = next((it for it in (job_wok or {}).get("items", []) if it.get("item") == "sni"), {})
    check("W3-04: Quick-Setup Stage 4 WARP happy-path writes exit_mode=warp & port before sni-apply",
          st_dep_wok == 200 and (job_wok or {}).get("state") == "done"
          and "setup_deploy" in wok_actions and "warp-setup" in wok_actions and "sni-apply" in wok_actions
          and wok_actions.index("setup_deploy") < wok_actions.index("warp-setup") < wok_actions.index("sni-apply")
          and wok_warp_item.get("state") == "ok" and wok_sni_item.get("state") == "ok"
          and wok_cfg.get("exit_mode") == "warp" and wok_cfg.get("warp_socks5") == "127.0.0.1:40012",
          (st_dep_wok, wok_actions, wok_warp_item, wok_sni_item, wok_cfg.get("exit_mode"), wok_cfg.get("warp_socks5")))

    # W3-05: GET /api/logs/export uses Wave 7 iter_export_rows with client=<ip> filter & bridge.sh warp actions present
    st_ex_ip, _, b_ex_ip = req_full("/api/logs/export?format=json&client=198.51.100.11&limit=50", headers=H_READ)
    ex_ip_rows = json.loads(b_ex_ip.decode("utf-8"))
    bsh_src = (repo / "godns-web" / "bridge.sh").read_text(encoding="utf-8")
    check("W3-05: /api/logs/export iter_export_rows client=<ip> filter & bridge.sh WARP actions wired",
          hasattr(qdb, "iter_export_rows") and st_ex_ip == 200
          and isinstance(ex_ip_rows, list) and len(ex_ip_rows) >= 1
          and all(r.get("ip") == "198.51.100.11" for r in ex_ip_rows)
          and all(tok in bsh_src for tok in ("/warp.sh", "webui_warp_status", "webui_warp_setup", "webui_warp_apply_key", "webui_warp_connect", "webui_warp_disconnect", "gh_token_save")),
          (st_ex_ip, ex_ip_rows))

    # W9-n2: POST /api/sni/test respects custom SOCKS_PORT from GODNS_WARP_MANAGER_CONF when warp_socks5 is unset
    wm_conf = wdir / "etc" / "warp-manager.conf"
    dummy_warp = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
    dummy_warp.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
    dummy_warp.bind(("127.0.0.1", 0))
    dummy_warp.listen(4)
    custom_wp = dummy_warp.getsockname()[1]
    prev_wm_env = os.environ.get("GODNS_WARP_MANAGER_CONF")
    try:
        wm_conf.write_text(f'MODE="3xui"\nSOCKS_PORT="{custom_wp}"\n', encoding="utf-8")
        os.environ["GODNS_WARP_MANAGER_CONF"] = str(wm_conf)
        cur_sc = json.loads((wdir / "etc" / "sni-config.json").read_text(encoding="utf-8"))
        cur_sc.pop("warp_socks5", None)
        (wdir / "etc" / "sni-config.json").write_text(json.dumps(cur_sc), encoding="utf-8")
        srv.invalidate_warp_status_cache()
        st_st_wp, b_st_wp = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "gemini.google.com"})
        d_st_wp = json.loads(b_st_wp)["data"]
    finally:
        dummy_warp.close()
        if prev_wm_env is None:
            os.environ.pop("GODNS_WARP_MANAGER_CONF", None)
        else:
            os.environ["GODNS_WARP_MANAGER_CONF"] = prev_wm_env
    check("W9-n2: POST /api/sni/test honors custom SOCKS_PORT in warp-manager config when warp_socks5 unset",
          st_st_wp == 200 and d_st_wp.get("warp_detected") is True,
          (st_st_wp, custom_wp, d_st_wp))

    # ── v1.3.7 Phase B Backend Tests (W137-01..08) ───────────────────────
    # Ensure baseline config for W137 checks
    srv._config_set_many({"sni_proxy_enabled": "yes", "doh_port": "443", "bind_ip": "203.0.113.10", "sni_spoof_ipv4": "203.0.113.10", "dot_enabled": "yes"})
    srv.invalidate_all_runtime_caches()

    # W137-01: Own server IP (203.0.113.10, 127.0.0.1, 127.83.78.74) excluded from devices & authorized_clients.json;
    #          _dot device proto stays "DoT" (never "DoH", never overwritten by SNI stats by_device!)
    now_w137 = int(time.time())
    qdb.set_own_server_ips(srv._server_own_ips_set())
    qdb.ingest_datagram(dg("ups", "_admin", "203.0.113.10", "self-probe.example", 0, 900, 0, "DoH", ""), ts_ms=now_w137 * 1000)
    qdb.ingest_datagram(dg("ups", "_admin", "127.83.78.74", "bypass-probe.example", 0, 500, 0, "DoH", ""), ts_ms=now_w137 * 1000)
    qdb.ingest_datagram(dg("ups", "_dot", "105.235.146.106", "gemini.google.com", 0, 2100, 0, "DoT", "sni"), ts_ms=now_w137 * 1000)
    qdb.flush(checkpoint=False)
    qdb.flush_sni_auth()
    # Add by_device SNI telemetry for BOTH the server own IP (must still be filtered!) and _dot CGNAT sibling .210 (must default to DoT!)
    st_w137 = json.loads((wdir / "run" / "sni" / "stats.json").read_text(encoding="utf-8"))
    st_w137["updated_at"] = now_w137 + 5
    st_w137["by_device"] = list(st_w137.get("by_device") or []) + [
        {"prefix": "203.0.113.10/32", "ip": "203.0.113.10", "user_id": "_admin", "user_name": "Admin", "conns": 1, "bytes_up": 100, "bytes_down": 200, "last_seen": now_w137 + 5, "last_host": "gemini.google.com"},
        {"prefix": "105.235.146.106/32", "ip": "105.235.146.106", "user_id": "_dot", "user_name": "DoT", "conns": 4, "bytes_up": 2000, "bytes_down": 50000, "last_seen": now_w137 + 5, "last_host": "gemini.google.com"},
        {"prefix": "105.235.146.210/32", "ip": "105.235.146.210", "user_id": "_dot", "user_name": "DoT", "conns": 2, "bytes_up": 1000, "bytes_down": 25000, "last_seen": now_w137 + 5, "last_host": "gemini.google.com"},
    ]
    st_w137["top_hosts"] = [
        {"host": "gemini.google.com", "preset": "gemini", "conns": 12, "bytes_up": 10000, "bytes_down": 400000, "last_seen": now_w137},
        {"host": "chatgpt.com", "preset": "openai", "conns": 8, "bytes_up": 8000, "bytes_down": 300000, "last_seen": now_w137},
    ]
    st_w137["dim_1m"] = {
        str((now_w137 // 60) * 60): {
            "_admin\tgemini": [2, 1000, 9000],
            "_dot\tgemini": [1, 500, 4500],
            "u_5a4d78a0\topenai": [1, 200, 1800],
        }
    }
    st_w137["dim_1h"] = {
        str((now_w137 // 3600) * 3600): {
            "_admin\tgemini": [2, 1000, 9000],
            "_dot\tgemini": [1, 500, 4500],
            "u_5a4d78a0\topenai": [1, 200, 1800],
        }
    }
    (wdir / "run" / "sni" / "stats.json").write_text(json.dumps(st_w137), encoding="utf-8")
    srv.invalidate_all_runtime_caches()

    auth_w137 = json.loads((wdir / "run" / "sni" / "authorized_clients.json").read_text(encoding="utf-8"))["clients"]
    st_s137, b_s137 = req("/api/sni/status", headers=H_READ)
    d_s137 = json.loads(b_s137)["data"]
    st_u137, b_u137 = req("/api/users", headers=H_READ)
    d_u137 = json.loads(b_u137)["data"]
    sni_devs_137 = d_s137["authorized_devices"]
    dot_dev_106 = next((x for x in sni_devs_137 if x["prefix"] == "105.235.146.106/32"), None)
    dot_dev_210 = next((x for x in sni_devs_137 if x["prefix"] == "105.235.146.210/32"), None)
    dot_u_devs = d_u137["dot_shared"]["devices"]
    adm_u_devs = d_u137["admin"]["devices"]
    check("W137-01: own server IPs excluded from auth/devices & _dot proto stays DoT (never DoH/SNI)",
          "203.0.113.10/32" not in auth_w137 and "127.83.78.74/32" not in auth_w137
          and "105.235.146.106/32" in auth_w137
          and all(x["ip"] not in ("203.0.113.10", "127.83.78.74", "127.0.0.1") for x in sni_devs_137)
          and all(x["ip"] not in ("203.0.113.10", "127.83.78.74", "127.0.0.1") for x in adm_u_devs)
          and dot_dev_106 is not None and dot_dev_106["proto"] == "DoT"
          and dot_dev_210 is not None and dot_dev_210["proto"] == "DoT"
          and all(x["proto"] == "DoT" for x in dot_u_devs if x["prefix"].startswith("105.235.146.")),
          (list(auth_w137.keys()), dot_dev_106, dot_dev_210, dot_u_devs))

    # W137-02: POST /api/sni/devices/prune prunes inactive non-blocked devices (incl. visual suppression + _admin_all)
    qdb.ingest_datagram(dg("ups", "_dot", "105.235.146.99", "idle-phone.example", 0, 1200, 0, "DoT", ""), ts_ms=now_w137 * 1000)
    qdb.ingest_datagram(dg("ups", "_dot", "105.235.146.88", "blocked-phone.example", 0, 1200, 0, "DoT", ""), ts_ms=now_w137 * 1000)
    qdb.flush(checkpoint=False)
    qdb.flush_sni_auth()
    req("/api/sni/devices/toggle", method="POST", headers=H_WRITE, body={"prefix": "105.235.146.88/32", "enabled": False})
    st_pr_noauth, _ = req("/api/sni/devices/prune", method="POST", body={"mode": "inactive"})
    st_pr_bad, _ = req("/api/sni/devices/prune", method="POST", headers=H_WRITE, body={"mode": "all"})
    st_pr_ok, b_pr_ok = req("/api/sni/devices/prune", method="POST", headers=H_WRITE, body={"user_id": "_dot", "mode": "inactive"})
    d_pr_ok = json.loads(b_pr_ok)["data"]
    auth_after_prune = json.loads((wdir / "run" / "sni" / "authorized_clients.json").read_text(encoding="utf-8"))["clients"]
    dot_devs_after = [d["prefix"] for d in d_pr_ok["users_data"]["dot_shared"]["devices"]]
    sni_devs_after = [d["prefix"] for d in d_pr_ok["sni"]["authorized_devices"]]

    # [S1] Verify user_id="_admin_all" prunes inactive devices from BOTH _admin and _dot cleanly (no resurrection!)
    qdb.ingest_datagram(dg("ups", "_admin", "198.51.100.77", "idle-adm.example", 0, 1200, 0, "DoH", ""), ts_ms=now_w137 * 1000)
    qdb.ingest_datagram(dg("ups", "_dot", "105.235.146.77", "idle-dot2.example", 0, 1200, 0, "DoT", ""), ts_ms=now_w137 * 1000)
    qdb.flush(checkpoint=False)
    qdb.flush_sni_auth()
    st_pr_all, b_pr_all = req("/api/sni/devices/prune", method="POST", headers=H_WRITE, body={"user_id": "_admin_all", "mode": "inactive"})
    d_pr_all = json.loads(b_pr_all)["data"]
    adm_devs_after_all = [d["prefix"] for d in d_pr_all["users_data"]["admin"]["devices"]]
    dot_devs_after_all = [d["prefix"] for d in d_pr_all["users_data"]["dot_shared"]["devices"]]
    sni_devs_after_all = [d["prefix"] for d in d_pr_all["sni"]["authorized_devices"]]
    check("W137-02: POST /api/sni/devices/prune suppresses pruned devices in users_data & sni (incl. _admin_all) & preserves traffic/blocked",
          st_pr_noauth == 401 and st_pr_bad == 400 and st_pr_ok == 200 and st_pr_all == 200
          and d_pr_ok["pruned"] >= 1 and d_pr_all["pruned"] >= 2
          and "105.235.146.99/32" not in auth_after_prune
          and "105.235.146.99/32" not in dot_devs_after
          and "105.235.146.99/32" not in sni_devs_after
          and "198.51.100.77/32" not in adm_devs_after_all
          and "105.235.146.77/32" not in dot_devs_after_all
          and "198.51.100.77/32" not in sni_devs_after_all
          and "105.235.146.77/32" not in sni_devs_after_all
          and "105.235.146.106/32" in auth_after_prune
          and "105.235.146.88/32" in d_pr_ok["sni"]["blocked_devices"]
          and isinstance(d_pr_ok.get("sni"), dict) and isinstance(d_pr_ok.get("users_data"), dict),
          (st_pr_noauth, st_pr_bad, st_pr_ok, st_pr_all, dot_devs_after, adm_devs_after_all, dot_devs_after_all))

    # W137-03: GET /api/sni/status returns 8 presets with full domains[] (gemini>=31 incl. Robin), active_domains, external_catalog
    gem_137 = next((p for p in d_s137["presets"] if p["id"] == "gemini"), {})
    check("W137-03: GET /api/sni/status exposes 8 presets, full domains[] (gemini>=31 + Robin), active_domains & external_catalog",
          st_s137 == 200 and len(d_s137["presets"]) == 8
          and len(gem_137.get("domains") or []) >= 31
          and "robinfrontend-pa.googleapis.com" in (gem_137.get("domains") or [])
          and "gemini.google.com" in (gem_137.get("active_domains") or {})
          and d_s137["default_excludes_enabled"] is True
          and "full:api.unity.com" in d_s137["default_excludes"]
          and any(x["id"] == "itdog_geoblock" for x in d_s137["external_catalog"]),
          (len(d_s137["presets"]), len(gem_137.get("domains") or []), gem_137.get("active_domains")))

    # W137-04: POST /api/sni/config persists warp_presets/warp_domains/default_excludes_enabled/external_lists & rejects SSRF URLs;
    #          POST /api/sni/lists/sync handles per-list errors cleanly & updates status
    ext_dir = wdir / "var" / "sni-lists"
    ext_dir.mkdir(parents=True, exist_ok=True)
    os.environ["GODNS_SNI_LISTS_DIR"] = str(ext_dir)
    (ext_dir / "itdog_geoblock.list").write_text("geoblocked.example.org\n", encoding="utf-8")
    (ext_dir / "itdog_geoblock.meta.json").write_text(json.dumps({"id": "itdog_geoblock", "rule_count": 1, "updated_at": now_w137, "ok": True, "error": ""}), encoding="utf-8")

    bad_ext_urls = [
        "http://example.org/list.txt",
        "https://127.0.0.1/list.txt",
        "https://169.254.169.254/latest",
        "https://localhost/list.txt",
        "https://example.org:8443/list.txt",
    ]
    bad_ext_rcs = [
        req("/api/sni/config", method="POST", headers=H_WRITE, body={
            "external_lists": [{"id": "bad_u", "name": "Bad", "url": u, "enabled": True}]
        })[0]
        for u in bad_ext_urls
    ]
    st_cfg137, b_cfg137 = req("/api/sni/config", method="POST", headers=H_WRITE, body={
        "presets": ["gemini", "openai", "claude"],
        "exit_mode": "direct",
        "warp_presets": ["gemini"],
        "warp_domains": ["api.anthropic.com"],
        "default_excludes_enabled": False,
        "external_lists": [
            {"id": "itdog_geoblock", "name": "itdoginfo — Geoblock", "url": "https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Categories/geoblock.lst", "enabled": True}
        ],
    })
    d_cfg137 = json.loads(b_cfg137)["data"]
    st_ov137, b_ov137 = req("/api/overview", headers=H_READ)
    ov_sni137 = json.loads(b_ov137)["data"]["sni_summary"]

    # Sync external lists with mocked fetcher (one ok, one error -> non-aborting)
    cat_mod = srv._sni_catalog_mod()
    orig_fetch_ext = cat_mod.fetch_external_list
    def _mock_fetch_ext(lid, url, cache_dir=ext_dir, timeout=15.0):
        if lid == "itdog_geoblock":
            (Path(cache_dir) / f"{lid}.list").write_text("geoblocked.example.org\nextra-geo.example.org\n", encoding="utf-8")
            m = {"id": lid, "url": url, "rule_count": 2, "updated_at": now_w137 + 10, "ok": True, "error": ""}
            (Path(cache_dir) / f"{lid}.meta.json").write_text(json.dumps(m), encoding="utf-8")
            return m
        raise ValueError("simulated sync fail")
    try:
        cat_mod.fetch_external_list = _mock_fetch_ext
        # [S3] Syncing with unsaved external_lists persists them first before fetching
        st_sync_draft, b_sync_draft = req("/api/sni/lists/sync", method="POST", headers=H_WRITE, body={
            "external_lists": [
                {"id": "itdog_geoblock", "name": "itdoginfo — Geoblock", "url": "https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Categories/geoblock.lst", "enabled": True},
                {"id": "custom_fail", "name": "Custom", "url": "https://example.org/custom.lst", "enabled": True},
            ]
        })
        d_sync137 = json.loads(b_sync_draft)["data"]
        # [S3] sni-apply failure during sync returns HTTP 502
        bridge_fail_action["name"] = "sni-apply"
        st_sync_502, _ = req("/api/sni/lists/sync", method="POST", headers=H_WRITE, body={})
        bridge_fail_action["name"] = None
        # Restore single clean external list
        req("/api/sni/lists/sync", method="POST", headers=H_WRITE, body={
            "external_lists": [
                {"id": "itdog_geoblock", "name": "itdoginfo — Geoblock", "url": "https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Categories/geoblock.lst", "enabled": True}
            ]
        })
    finally:
        bridge_fail_action["name"] = None
        cat_mod.fetch_external_list = orig_fetch_ext

    xl_after_sync = next((x for x in d_sync137.get("external_lists", []) if x["id"] == "itdog_geoblock"), {})
    xl_fail_res = next((r for r in d_sync137.get("sync_results", []) if r["id"] == "custom_fail"), {})
    check("W137-04: /api/sni/config & /api/sni/lists/sync persist unsaved lists, reject SSRF URLs & return 502 on sni-apply fail",
          all(rc == 400 for rc in bad_ext_rcs) and st_cfg137 == 200 and st_ov137 == 200
          and st_sync_draft == 200 and st_sync_502 == 502
          and d_cfg137["warp_presets"] == ["gemini"]
          and d_cfg137["warp_domains"] == ["api.anthropic.com"]
          and d_cfg137["default_excludes_enabled"] is False
          and ov_sni137["exit_mode"] == "direct" and ov_sni137["warp_presets_count"] == 1
          and xl_after_sync.get("rules_count") == 2 and xl_after_sync.get("last_error") == ""
          and xl_fail_res.get("ok") is False and "simulated" in str(xl_fail_res.get("error") or ""),
          (bad_ext_rcs, st_cfg137, st_sync_draft, st_sync_502, ov_sni137, xl_after_sync, xl_fail_res))

    # W137-05: POST /api/sni/test honors hybrid warp_presets & warp_domains -> reports exit_used
    st_t_gem, b_t_gem = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "gemini.google.com"})
    st_t_ant, b_t_ant = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "api.anthropic.com"})
    st_t_oai, b_t_oai = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "chatgpt.com"})
    d_t_gem = json.loads(b_t_gem)["data"]
    d_t_ant = json.loads(b_t_ant)["data"]
    d_t_oai = json.loads(b_t_oai)["data"]
    check("W137-05: POST /api/sni/test honors warp_presets & warp_domains and reports exit_used",
          st_t_gem == 200 and st_t_ant == 200 and st_t_oai == 200
          and d_t_gem["exit_mode"] == "direct" and d_t_gem["exit_used"] == "warp"
          and d_t_ant["exit_mode"] == "direct" and d_t_ant["exit_used"] == "warp"
          and d_t_oai["exit_mode"] == "direct" and d_t_oai["exit_used"] == "direct",
          (d_t_gem, d_t_ant, d_t_oai))

    # W137-06: GET /api/users & SSE pulse include sni_series (admin=_admin_all); GET /api/users/cockpit returns {users, analytics, queries}
    adm_ser = d_u137["admin"]["stats"].get("sni_series") or {}
    elena_137 = next(u for u in d_u137["users"] if u["id"] == "u_5a4d78a0")
    elena_ser = elena_137["stats"].get("sni_series") or {}
    pulse_137 = srv._build_live_pulse_payload(qdb)
    pulse_adm_ser = (pulse_137["users_live"].get("_admin") or {}).get("sni_series") or {}
    st_ck_ok, b_ck_ok = req("/api/users/cockpit?user=_admin_all&window=24h&limit=80", headers=H_READ)
    d_ck_ok = json.loads(b_ck_ok)["data"]
    st_ck_bad, _ = req("/api/users/cockpit?user=bad!!&window=24h", headers=H_READ)
    ck_q_uids = {q.get("user_id") for q in d_ck_ok.get("queries") or []}
    check("W137-06: /api/users + SSE pulse include sni_series (_admin_all) & GET /api/users/cockpit returns {users, analytics, queries}",
          len(adm_ser.get("1h") or []) == 30 and len(adm_ser.get("24h") or []) == 24
          and len(adm_ser.get("7d") or []) == 28 and len(adm_ser.get("30d") or []) == 30
          and sum(adm_ser["1h"]) == 15000 and sum(elena_ser["1h"]) == 2000
          and sum(pulse_adm_ser.get("1h") or []) == 15000
          and st_ck_ok == 200 and st_ck_bad == 400
          and isinstance(d_ck_ok.get("users"), dict)
          and isinstance(d_ck_ok.get("analytics"), dict)
          and isinstance(d_ck_ok.get("queries"), list)
          and "_admin" in ck_q_uids and "_dot" in ck_q_uids,
          (sum(adm_ser.get("1h") or []), sum(elena_ser.get("1h") or []), st_ck_ok, st_ck_bad, ck_q_uids))

    # W137-07: Upstreams persistent benchmark cache (measured_at) & structured POST /api/upstreams/report rows[]
    m_cache_p = wdir / "var" / "upstreams-measure.json"
    os.environ["GODNS_MEASURE_CACHE_FILE"] = str(m_cache_p)
    orig_bridge_data = srv.bridge_data
    orig_bridge_fn = srv.bridge
    def _mock_bd_ups(action, *args, timeout=60, env=None):
        if action == "bench":
            return 0, json.dumps({"results": {"cf-dot": {"warm_ms": 11.4, "cold_ms": 28.0, "probes": 5, "probes_ok": 5}}})
        return orig_bridge_data(action, *args, timeout=timeout, env=env)
    def _mock_b_ups(action, *args, timeout=60, env=None):
        if action == "upstream_report":
            return 0, (
                "  Имя                  Адрес                    Сост.   Запросы   Задержка, мс\n"
                "  ────────────────────────────────────────────────────────────────────────────\n"
                "  cf-dot               1.1.1.1:853              up           4210         12.5\n"
                "  quad9-dot            9.9.9.9:853              down            0            -\n"
                "  All                                                        4210\n"
            )
        return orig_bridge_fn(action, *args, timeout=timeout, env=env)
    try:
        srv.bridge_data = _mock_bd_ups
        srv.bridge = _mock_b_ups
        st_mj, b_mj = req("/api/upstreams/measure", method="POST", headers=H_WRITE, body={})
        jid_m = json.loads(b_mj)["data"]["job"]
        for _ in range(40):
            j_m = srv.job_get(jid_m)
            if j_m and j_m["state"] != "running":
                break
            time.sleep(0.05)
        # Simulate restart by clearing in-memory _MEASURE and forcing reload from disk cache
        with srv._MEASURE_LOCK:
            srv._MEASURE.clear()
            srv._MEASURE_AT = 0
            srv._MEASURE_LOADED = False
        st_rep, b_rep = req("/api/upstreams/report", method="POST", headers=H_WRITE, body={})
        d_rep = json.loads(b_rep)["data"]
        st_ups, b_ups = req("/api/upstreams", headers=H_READ)
        d_ups = json.loads(b_ups)["data"]
    finally:
        srv.bridge_data = orig_bridge_data
        srv.bridge = orig_bridge_fn

    check("W137-07: upstreams persistent measure cache (measured_at) & structured POST /api/upstreams/report rows[]",
          st_mj == 200 and m_cache_p.is_file()
          and st_rep == 200 and len(d_rep.get("rows") or []) == 2
          and d_rep["rows"][0] == {"name": "cf-dot", "address": "1.1.1.1:853", "state": "UP", "queries": 4210, "latency_ms": 12.5}
          and d_rep["rows"][1] == {"name": "quad9-dot", "address": "9.9.9.9:853", "state": "DOWN", "queries": 0, "latency_ms": None}
          and st_ups == 200 and int(d_ups.get("measured_at") or 0) > 0
          and (d_ups.get("measure") or {}).get("cf-dot", {}).get("warm") == 11
          and len(d_ups.get("live_rows") or []) == 2,
          (st_rep, d_rep.get("rows"), d_ups.get("measured_at"), d_ups.get("measure"), d_ups.get("live_rows")))

    # W137-08: /api/service annotates active warp-svc with standby=True when direct & no warp_presets, False when warp active
    orig_svc_units = srv.service_units
    try:
        srv.service_units = lambda: [
            {"id": "dnsdist", "unit": "dnsdist.service", "installed": True, "active": True, "state": "active"},
            {"id": "warp-svc", "unit": "warp-svc.service", "installed": True, "active": True, "state": "active"},
        ]
        # Currently warp_presets == ["gemini"] -> NOT standby
        st_sv1, b_sv1 = req("/api/service", headers=H_READ)
        wu1 = next(u for u in json.loads(b_sv1)["data"]["units"] if u["id"] == "warp-svc")
        # Clear warp_presets & warp_domains while direct -> standby == True!
        req("/api/sni/config", method="POST", headers=H_WRITE, body={"exit_mode": "direct", "warp_presets": [], "warp_domains": []})
        st_sv2, b_sv2 = req("/api/service", headers=H_READ)
        wu2 = next(u for u in json.loads(b_sv2)["data"]["units"] if u["id"] == "warp-svc")
        # [n2] SNI Proxy globally disabled while sni-config.json retains exit_mode="warp" -> standby == True!
        req("/api/sni/config", method="POST", headers=H_WRITE, body={"enabled": False, "exit_mode": "warp"})
        st_sv3, b_sv3 = req("/api/service", headers=H_READ)
        wu3 = next(u for u in json.loads(b_sv3)["data"]["units"] if u["id"] == "warp-svc")
        req("/api/sni/config", method="POST", headers=H_WRITE, body={"enabled": True, "exit_mode": "direct"})
    finally:
        srv.service_units = orig_svc_units
    check("W137-08: /api/service sets warp-svc standby=True when direct/no-warp OR SNI disabled, False when warp active",
          st_sv1 == 200 and wu1.get("standby") is False
          and st_sv2 == 200 and wu2.get("standby") is True
          and st_sv3 == 200 and wu3.get("standby") is True,
          (wu1, wu2, wu3))
finally:
    qdb.stop()
    loc_srv.shutdown()
    loc_srv.server_close()
    if short_dir is not None:
        import shutil
        shutil.rmtree(short_dir, ignore_errors=True)

if failures:
    print("W135 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW135
then
    ok "v1.3.5 Wave 2: live /api/users, 30d analytics, /api/sni/status, /api/users/sni, /api/sni/devices/toggle & SSE pulse passed"
else
    bad "v1.3.5 Wave 2 checks failed (see details above)"
fi

echo ""
echo "== v1.3.8 Wave A: Configurable Login Cookie TTL, Stale Cookie Collision & Trailing-Slash Redirect =="

W138="$WORK/w138"
mkdir -p "$W138/opt" "$W138/etc/webui" "$W138/var" "$W138/run" \
         "$W138/static/lang" "$W138/le/live/dns.example.org" "$W138/backups"
printf '{"godns_version":"1.3.8","domain":"dns.example.org","cert_path":"%s/le/live/dns.example.org/fullchain.pem","key_path":"%s/le/live/dns.example.org/privkey.pem","doh_port":"443","dot_port":"853","dot_enabled":"yes","doh_path":"dns-query","webui_port":"9445","webui_local_port":"8642","webui_path":"W138SecretPath","webui_trust_tunnel":"no","webui_public_enabled":"yes"}\n' "$W138" "$W138" > "$W138/opt/config.json"
printf 'BOT_TOKEN="123456:TEST-W138-TOKEN"\nADMIN_IDS="424242"\n' > "$W138/etc/bot.env"
chmod 600 "$W138/etc/bot.env"
printf 'W138TestEmergToken1234567890abcd\n' > "$W138/etc/webui/token"
chmod 600 "$W138/etc/webui/token"
cp "$REPO/godns-web/static/lang/ru.json" "$W138/static/lang/ru.json" 2>/dev/null || printf '{}\n' > "$W138/static/lang/ru.json"
cp "$REPO/godns-web/static/lang/en.json" "$W138/static/lang/en.json" 2>/dev/null || printf '{}\n' > "$W138/static/lang/en.json"
printf '<!doctype html><html><head></head><body>W138-PANEL-INDEX-MARKER</body></html>\n' > "$W138/static/index.html"

openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$W138/le/live/dns.example.org/privkey.pem" \
    -out "$W138/le/live/dns.example.org/fullchain.pem" \
    -days 7 -subj "/CN=dns.example.org" \
    -addext "subjectAltName=DNS:dns.example.org,IP:127.0.0.1" >/dev/null 2>&1 || \
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$W138/le/live/dns.example.org/privkey.pem" \
    -out "$W138/le/live/dns.example.org/fullchain.pem" \
    -days 7 -subj "/CN=dns.example.org" >/dev/null 2>&1

if GODNS_DIR="$W138/opt" \
   GODNS_ETC="$W138/etc" \
   GODNS_CONFIG="$W138/opt/config.json" \
   GODNS_BACKUP_DIR="$W138/backups" \
   GODNS_STATS_DIR="$W138/var" \
   GODNS_STATS_FILE="$W138/var/stats.tsv" \
   GODNS_USERS_FILE="$W138/etc/users.json" \
   GODNS_WEB_STATIC="$W138/static" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_TOKEN_FILE="$W138/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$W138/etc/webui/password.json" \
   GODNS_WEB_APPEARANCE_FILE="$W138/etc/webui/appearance.json" \
   GODNS_WEB_SESSIONS_FILE="$W138/run/sessions.json" \
   GODNS_WEB_BOT_ENV="$W138/etc/bot.env" \
   GODNS_LE_LIVE="$W138/le/live" \
   GODNS_SETUP_FILE="$W138/etc/setup.json" \
   GODNS_QUERYLOG_DB="$W138/var/querylog.db" \
   python3 - "$REPO/godns-web/server.py" <<'PYW138'
import http.client
import http.cookies
import importlib.util
import json
import os
import re
import ssl
import sys
import threading
import time

server_py = sys.argv[1]
spec = importlib.util.spec_from_file_location("godns_web_w138", server_py)
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name} — {detail}")
        failures.append(name)


def raw_req(host, port, path, method="GET", body=None, headers=None, tls=False, extra_headers=None):
    """Low-level HTTP/HTTPS request preserving ALL repeated Set-Cookie & Cookie headers without following 302."""
    if tls:
        ctx = ssl._create_unverified_context()
        conn = http.client.HTTPSConnection(host, port, timeout=10, context=ctx)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=("Host" in (headers or {})))
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        if payload is not None:
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(payload)))
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        for k, v in (extra_headers or []):
            conn.putheader(k, v)
        conn.endheaders(payload)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", "replace")
        set_cookies = resp.headers.get_all("Set-Cookie") or []
        return resp.status, data, resp.headers, set_cookies
    finally:
        conn.close()


def find_root_cookie(set_cookies):
    """Return (cookie_value, raw_header) for the Path=/ gd_session Set-Cookie."""
    for sc in set_cookies:
        if "Path=/;" in sc or sc.endswith("Path=/"):
            c = http.cookies.SimpleCookie()
            c.load(sc)
            if "gd_session" in c:
                return c["gd_session"].value, sc
    return "", ""


INIT_PWD = "W138SecretPassword!2026"
srv.password_set("admin", INIT_PWD)

sent_codes = []
srv._telegram_send = lambda chat_id, text: (sent_codes.append(text) or True)

loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
pub_srv = srv.PublicTLSServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
pub_port = pub_srv.server_address[1]
threading.Thread(target=loc_srv.serve_forever, daemon=True).start()
threading.Thread(target=pub_srv.serve_forever, daemon=True).start()

try:
    # ── W138-01: Configurable login cookie/session TTL on password + 2FA + Login UI ─
    check("W138-01a: parse_login_ttl handles omitted, session, named, numeric clamping, and invalid safely",
          srv.parse_login_ttl(None) == ("12h", 43200)
          and srv.parse_login_ttl("") == ("12h", 43200)
          and srv.parse_login_ttl("session") == ("session", None)
          and srv.parse_login_ttl("0") == ("session", None)
          and srv.parse_login_ttl(0) == ("session", None)
          and srv.parse_login_ttl("12h") == ("12h", 43200)
          and srv.parse_login_ttl("24h") == ("24h", 86400)
          and srv.parse_login_ttl("7d") == ("7d", 604800)
          and srv.parse_login_ttl("30d") == ("30d", 2592000)
          and srv.parse_login_ttl("90d") == ("90d", 7776000)
          and srv.parse_login_ttl(100) == ("3600s", 3600)
          and srv.parse_login_ttl(99999999) == ("7776000s", 7776000)
          and srv.parse_login_ttl("86400") == ("86400s", 86400)
          and srv.parse_login_ttl(True) == ("12h", 43200)
          and srv.parse_login_ttl(False) == ("12h", 43200)
          and srv.parse_login_ttl(-5) == ("12h", 43200)
          and srv.parse_login_ttl("bogus") == ("12h", 43200)
          and srv.parse_login_ttl("²") == ("12h", 43200)
          and srv.parse_login_ttl("9" * 5000) == ("7776000s", 7776000)
          and srv.parse_login_ttl({"bad": 1}) == ("12h", 43200),
          (srv.parse_login_ttl("session"), srv.parse_login_ttl(True), srv.parse_login_ttl(100)))

    # Password login across TTL choices
    ttl_cases = [
        (None, "12h", 43200, "Max-Age=43200"),
        ("session", "session", None, None),
        ("12h", "12h", 43200, "Max-Age=43200"),
        ("7d", "7d", 604800, "Max-Age=604800"),
        ("30d", "30d", 2592000, "Max-Age=2592000"),
        ("90d", "90d", 7776000, "Max-Age=7776000"),
        ("invalid_garbage", "12h", 43200, "Max-Age=43200"),
        (True, "12h", 43200, "Max-Age=43200"),
    ]
    pwd_ttl_ok = True
    pwd_ttl_detail = []
    sess_browser_tok = ""
    sess_30d_tok = ""
    for req_ttl, exp_key, exp_age, exp_hdr_part in ttl_cases:
        body_req = {"login": "admin", "password": INIT_PWD}
        if req_ttl is not None:
            body_req["ttl"] = req_ttl
        st, raw_b, _, scs = raw_req("127.0.0.1", loc_port, "/api/auth/password", method="POST", body=body_req)
        doc = json.loads(raw_b)
        tok, root_sc = find_root_cookie(scs)
        if req_ttl == "session":
            sess_browser_tok = tok
            hdr_ok = bool(tok) and ("Max-Age=" not in root_sc)
        else:
            hdr_ok = bool(tok) and (exp_hdr_part in root_sc)
        if req_ttl == "30d":
            sess_30d_tok = tok
        if not (st == 200 and doc.get("ok") is True and doc.get("ttl") == exp_key and doc.get("max_age") == exp_age and hdr_ok):
            pwd_ttl_ok = False
            pwd_ttl_detail.append((req_ttl, st, doc, root_sc))
    now_t = time.time()
    # Browser-session cookie server expiry: alive within 24h, dead after 24h+10s
    # 30d session: still alive at 29d, dead after 30d+10s
    sess_exp_ok = (
        srv.session_valid(sess_browser_tok, now=now_t + 23 * 3600)
        and not srv.session_valid(sess_browser_tok, now=now_t + 24 * 3600 + 10)
        and srv.session_valid(sess_30d_tok, now=now_t + 29 * 86400)
        and not srv.session_valid(sess_30d_tok, now=now_t + 30 * 86400 + 10)
    )
    check("W138-01b: POST /api/auth/password honors omitted/session/12h/7d/30d/90d/invalid TTL + server expiry",
          pwd_ttl_ok and sess_exp_ok, (pwd_ttl_detail, sess_exp_ok))

    # 2FA verify login with ttl="30d" and ttl="session"
    srv._TFA_REQUESTS.clear()
    sent_codes.clear()
    st_r1, _, _, _ = raw_req("127.0.0.1", loc_port, "/api/auth/request", method="POST", body={})
    m1 = re.search(r"\b(\d{6})\b", sent_codes[-1]) if sent_codes else None
    code1 = m1.group(1) if m1 else ""
    st_v1, b_v1, _, scs_v1 = raw_req("127.0.0.1", loc_port, "/api/auth/verify", method="POST",
                                     body={"code": code1, "ttl": "30d"})
    d_v1 = json.loads(b_v1)
    tok_v1, root_sc_v1 = find_root_cookie(scs_v1)

    srv._TFA_REQUESTS.clear()
    srv._TFA_STATE["sent_at"] = 0.0
    sent_codes.clear()
    st_r2, _, _, _ = raw_req("127.0.0.1", loc_port, "/api/auth/request", method="POST", body={})
    m2 = re.search(r"\b(\d{6})\b", sent_codes[-1]) if sent_codes else None
    code2 = m2.group(1) if m2 else ""
    st_v2, b_v2, _, scs_v2 = raw_req("127.0.0.1", loc_port, "/api/auth/verify", method="POST",
                                     body={"code": code2, "ttl": "session"})
    d_v2 = json.loads(b_v2)
    tok_v2, root_sc_v2 = find_root_cookie(scs_v2)
    check("W138-01c: POST /api/auth/verify honors ttl='30d' (Max-Age=2592000) and ttl='session' (no Max-Age)",
          st_r1 == 200 and st_v1 == 200 and d_v1.get("ttl") == "30d" and d_v1.get("max_age") == 2592000
          and bool(tok_v1) and "Max-Age=2592000" in root_sc_v1
          and st_r2 == 200 and st_v2 == 200 and d_v2.get("ttl") == "session" and d_v2.get("max_age") is None
          and bool(tok_v2) and "Max-Age=" not in root_sc_v2,
          (d_v1, root_sc_v1, d_v2, root_sc_v2))

    # Login UI HTML renders all 5 data-ttl pills in both panes + localized RU/EN + hardened BASE
    lg_ru = srv.render_login_page("ru", {}).decode("utf-8")
    lg_en = srv.render_login_page("en", {}).decode("utf-8")
    all_pills = all(f'data-ttl="{p}"' in lg_ru for p in ("session", "12h", "7d", "30d", "90d"))
    both_panes_have_pills = lg_ru.count('data-ttl="30d"') == 2
    check("W138-01d: render_login_page includes all 5 data-ttl pills in both panes, RU/EN labels, 30d default & hardened BASE",
          all_pills and both_panes_have_pills
          and 'role="radiogroup"' in lg_ru
          and 'godns-login-ttl' in lg_ru
          and 'ttl:curTtl' in lg_ru
          and 'Срок входа (cookie)' in lg_ru
          and 'Keep signed in (cookie)' in lg_en
          and 'web_login_ttl_' not in lg_ru
          and "!/\\.[a-z0-9]+$/i.test(location.pathname)" in lg_ru,
          (all_pills, both_panes_have_pills))

    # ── W138-02: Bug B — duplicate Cookie header & stale path-scoped Set-Cookie clears ─
    pub_host = f"dns.example.org:{pub_port}"
    st_pl, _, _, scs_pl = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath/api/auth/password",
        method="POST", body={"login": "admin", "password": INIT_PWD, "ttl": "7d"},
        headers={"Host": pub_host}, tls=True,
    )
    valid_pub_tok, root_pub_sc = find_root_cookie(scs_pl)
    has_clear_slash = any("Path=/W138SecretPath/;" in sc and "Max-Age=0" in sc for sc in scs_pl)
    has_clear_noslash = any("Path=/W138SecretPath;" in sc and "Max-Age=0" in sc for sc in scs_pl)

    # Browser sends stale dead path-scoped cookie FIRST, valid root cookie SECOND
    st_dup_ok, _, _, _ = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath/api/ports",
        headers={"Host": pub_host, "Cookie": f"gd_session=dead_path_cookie; gd_session={valid_pub_tok}"},
        tls=True,
    )
    # Two separate Cookie: headers (HTTP/2 / proxy style)
    st_dup_hdrs, _, _, _ = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath/api/ports",
        headers={"Host": pub_host},
        extra_headers=[("Cookie", "gd_session=dead_first_hdr"), ("Cookie", f"gd_session={valid_pub_tok}")],
        tls=True,
    )
    # Two dead cookies MUST still return 401
    st_dup_dead, _, _, _ = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath/api/ports",
        headers={"Host": pub_host, "Cookie": "gd_session=dead1; gd_session=dead2"},
        tls=True,
    )
    # Logout revokes ALL presented gd_session tokens and emits stale-path Max-Age=0 clears
    tok_extra = srv.session_create()
    st_lo, _, _, scs_lo = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath/api/auth/logout",
        method="POST",
        headers={"Host": pub_host, "Cookie": f"gd_session={valid_pub_tok}; gd_session={tok_extra}"},
        tls=True,
    )
    lo_clear_slash = any("Path=/W138SecretPath/;" in sc and "Max-Age=0" in sc for sc in scs_lo)
    lo_clear_noslash = any("Path=/W138SecretPath;" in sc and "Max-Age=0" in sc for sc in scs_lo)
    lo_clear_root = any("Path=/;" in sc and "Max-Age=0" in sc for sc in scs_lo)
    both_revoked = (not srv.session_valid(valid_pub_tok)) and (not srv.session_valid(tok_extra))
    check("W138-02: duplicate gd_session (dead first, valid second) returns 200; login & logout clear Path=/<secret>/ and revoke all",
          st_pl == 200 and bool(valid_pub_tok) and "Secure" in root_pub_sc
          and has_clear_slash and has_clear_noslash
          and st_dup_ok == 200 and st_dup_hdrs == 200 and st_dup_dead == 401
          and st_lo == 200 and lo_clear_slash and lo_clear_noslash and lo_clear_root and both_revoked,
          (st_pl, has_clear_slash, has_clear_noslash, st_dup_ok, st_dup_hdrs, st_dup_dead,
           st_lo, lo_clear_slash, lo_clear_noslash, lo_clear_root, both_revoked))

    # ── W138-03: Bug A — public listener missing trailing slash 302 redirect ──
    st_r302, _, hdrs_r302, _ = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath",
        headers={"Host": pub_host}, tls=True,
    )
    st_h302, _, hdrs_h302, _ = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath",
        method="HEAD", headers={"Host": pub_host}, tls=True,
    )
    real_tkt = srv.ticket_create()
    st_q302, _, hdrs_q302, _ = raw_req(
        "127.0.0.1", pub_port, f"/W138SecretPath?s={real_tkt}",
        headers={"Host": pub_host}, tls=True,
    )
    # Following the 302 must still redeem the one-time ticket (NOT consumed during 302!)
    st_after_tkt, body_after_tkt, _, scs_after_tkt = raw_req(
        "127.0.0.1", pub_port, hdrs_q302.get("Location") or "",
        headers={"Host": pub_host}, tls=True,
    )
    # Disallowed Host on /<secret> MUST return 403 (never 302!)
    st_badhost, _, hdrs_badhost, _ = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath",
        headers={"Host": "evil.example:9445"}, tls=True,
    )
    # Wrong path -> silent 404; canonical /<secret>/ -> 200 (no redirect loop!)
    st_wrong, _, _, _ = raw_req(
        "127.0.0.1", pub_port, "/WrongSecretPath",
        headers={"Host": pub_host}, tls=True,
    )
    st_canon, body_canon, _, _ = raw_req(
        "127.0.0.1", pub_port, "/W138SecretPath/",
        headers={"Host": pub_host}, tls=True,
    )
    check("W138-03: public GET/HEAD /<secret> 302->/<secret>/ preserving ?s= ticket, bad Host->403, wrong->404, /<secret>/->200",
          st_r302 == 302 and hdrs_r302.get("Location") == "/W138SecretPath/"
          and hdrs_r302.get("Cache-Control") == "no-store"
          and hdrs_r302.get("Referrer-Policy") == "no-referrer"
          and st_h302 == 302 and hdrs_h302.get("Location") == "/W138SecretPath/"
          and st_q302 == 302 and hdrs_q302.get("Location") == f"/W138SecretPath/?s={real_tkt}"
          and st_after_tkt == 200 and "W138-PANEL-INDEX-MARKER" in body_after_tkt
          and bool(find_root_cookie(scs_after_tkt)[0])
          and st_badhost == 403 and not hdrs_badhost.get("Location")
          and st_wrong == 404
          and st_canon == 200 and 'data-ttl="30d"' in body_canon,
          (st_r302, hdrs_r302.get("Location"), st_h302, st_q302, hdrs_q302.get("Location"),
           st_after_tkt, st_badhost, st_wrong, st_canon))
finally:
    loc_srv.shutdown()
    loc_srv.server_close()
    pub_srv.shutdown()
    pub_srv.server_close()

if failures:
    print("W138 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW138
then
    ok "v1.3.8 Wave A: configurable login cookie TTL, stale cookie collision & trailing-slash redirect passed"
else
    bad "v1.3.8 Wave A checks failed (see details above)"
fi

echo ""
echo "== v1.3.9 Wave A: Custom SNI Blocks API/Telemetry & Quick-Setup Stage 4 Deploy Log Persistence =="

W139="$WORK/w139"
mkdir -p "$W139/opt" "$W139/etc/webui" "$W139/var" "$W139/run/sni" "$W139/static/lang" "$W139/backups" "$W139/log"
printf '{"godns_version":"1.3.9","domain":"dns.example.org","doh_port":"443","dot_port":"853","dot_enabled":"yes","doh_path":"dns-query","bind_ip":"203.0.113.10","webui_port":"9445","webui_local_port":"8642","webui_path":"W139SecretPath","webui_trust_tunnel":"yes","webui_public_enabled":"yes","sni_proxy_enabled":"yes","sni_spoof_ipv4":"203.0.113.10","sni_admin_enabled":"yes","sni_dot_enabled":"yes","query_log":"on"}\n' > "$W139/opt/config.json"
printf '{"users":[{"id":"u_alice139","name":"Alice Mac","slug":"alice","path":"dns-query-alice","enabled":true,"sni_enabled":true,"filter_mode":"global"}]}\n' > "$W139/etc/users.json"
printf '{"presets":["gemini"],"custom_blocks":[],"custom_domains":[],"exclude_domains":[],"acl_mode":"authorized","auth_ttl_hours":24,"allow_cidrs":[],"blocked_devices":[],"exit_mode":"direct","warp_presets":[],"warp_domains":[]}\n' > "$W139/etc/sni-config.json"
printf '{}\n' > "$W139/static/lang/ru.json"
printf '{}\n' > "$W139/static/lang/en.json"
printf '<!doctype html><html><head></head><body>W139-OK</body></html>\n' > "$W139/static/index.html"
printf 'W139TestEmergToken1234567890abcd\n' > "$W139/etc/webui/token"
chmod 600 "$W139/etc/webui/token"

if GODNS_DIR="$W139/opt" \
   GODNS_ETC="$W139/etc" \
   GODNS_CONFIG="$W139/opt/config.json" \
   GODNS_BACKUP_DIR="$W139/backups" \
   GODNS_STATS_DIR="$W139/var" \
   GODNS_STATS_FILE="$W139/var/stats.tsv" \
   GODNS_USERS_FILE="$W139/etc/users.json" \
   GODNS_WEB_STATIC="$W139/static" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_TOKEN_FILE="$W139/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$W139/etc/webui/password.json" \
   GODNS_WEB_APPEARANCE_FILE="$W139/etc/webui/appearance.json" \
   GODNS_WEB_SESSIONS_FILE="$W139/run/sessions.json" \
   GODNS_SETUP_FILE="$W139/etc/setup.json" \
   GODNS_QUERYLOG_DB="$W139/var/querylog.db" \
   GODNS_SNI_CONF="$W139/etc/sni-config.json" \
   GODNS_SNI_DOMAINS="$W139/etc/sni-domains.list" \
   GODNS_SNI_RUN_DIR="$W139/run/sni" \
   GODNS_SNI_STATS_FILE="$W139/run/sni/stats.json" \
   GODNS_SNI_PERSIST_STATS_FILE="$W139/var/sni-stats.json" \
   GODNS_SNI_AUTH_FILE="$W139/run/sni/authorized_clients.json" \
   GODNS_LOG_DIR="$W139/log" \
   python3 - "$REPO/godns-web/server.py" "$W139" <<'PYW139'
import importlib.util
import json
import os
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

server_py = sys.argv[1]
w139 = Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("godns_web_w139", server_py)
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name} — {detail}")
        failures.append(name)


loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
base = f"http://127.0.0.1:{loc_port}"
threading.Thread(target=loc_srv.serve_forever, daemon=True).start()


def req(path, method="GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(base + path, method=method, data=data)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


H_READ = {}
H_WRITE = {"X-GoDNS-Admin": "1"}

orig_bridge = srv.bridge
bridge_fail_output = [None]


def stub_bridge(action, *args, **kw):
    if action == "sni-apply":
        return 0, "ok"
    if action == "setup_deploy" and bridge_fail_output[0] is not None:
        return 1, bridge_fail_output[0]
    return 0, "ok"


srv.bridge = stub_bridge

try:
    # ── W139-01a: Custom SNI Blocks CRUD, preservation on omit, live telemetry, SSE pulse & /api/sni/test ─
    cb_work = {
        "id": "cb_work",
        "name": "Work Services",
        "icon": "code",
        "enabled": True,
        "domains": ["work.example.org", "full:api.work.example.org", "tiktok.com"],
    }
    cb_paused = {
        "id": "cb_paused",
        "name": "Paused Services",
        "icon": "play",
        "enabled": False,
        "domains": ["paused-blk.example.org"],
    }
    st_set, b_set = req("/api/sni/config", method="POST", headers=H_WRITE, body={
        "presets": ["gemini"],
        "custom_blocks": [cb_work, cb_paused],
        "warp_presets": ["gemini", "cb_work"],
        "exit_mode": "direct",
    })
    d_set = json.loads(b_set)
    dom_txt = (w139 / "etc" / "sni-domains.list").read_text(encoding="utf-8")

    # Updating an unrelated field (omitting custom_blocks) must preserve custom_blocks & warp_presets
    st_pres, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={"auth_ttl_hours": 12})
    cfg_after_pres = json.loads((w139 / "etc" / "sni-config.json").read_text(encoding="utf-8"))

    # Seed fresh live runtime stats for cb_work
    now_s = time.time()
    sni_mod = srv._sni_proxy_mod()
    st_obj = sni_mod.TrafficStats()
    st_obj.record_target_start("api.work.example.org", "cb_work", "u_alice139", "Alice Mac", now=now_s - 30)
    st_obj.record_target_bytes("api.work.example.org", "cb_work", "u_alice139", up=256, down=2048, now=now_s - 30)
    snap_live = st_obj.snapshot(now=now_s)
    snap_live["updated_at"] = now_s
    (w139 / "run" / "sni" / "stats.json").write_text(json.dumps(snap_live), encoding="utf-8")

    st_stat, b_stat = req("/api/sni/status", headers=H_READ)
    d_stat = json.loads(b_stat)["data"]
    cb_list = d_stat.get("custom_blocks") or []
    cb_map = {c["id"]: c for c in cb_list}
    w_entry = cb_map.get("cb_work") or {}
    p_entry = cb_map.get("cb_paused") or {}

    # Overview snapshot counts cb_work in warp_presets_count
    ov_snap = srv._sni_analytics_snapshot()
    # SSE pulse includes cb_work in sni_live.presets
    pulse = srv._build_live_pulse_payload(srv.query_db())
    pulse_cb = (pulse.get("sni_live") or {}).get("presets", {}).get("cb_work") or {}

    # /api/sni/test matches custom block domain -> preset="cb_work", exit_used="warp", in_domains_list=True
    st_t1, b_t1 = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "api.work.example.org"})
    d_t1 = json.loads(b_t1)["data"]
    # Disabled custom block does NOT match
    st_t2, b_t2 = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "paused-blk.example.org"})
    d_t2 = json.loads(b_t2)["data"]

    check("W139-01a: custom_blocks CRUD, preserve-on-omit, /api/sni/status telemetry, SSE pulse & /api/sni/test + WARP",
          st_set == 200 and d_set.get("ok") is True
          and "work.example.org\n" in dom_txt and "tiktok.com\n" in dom_txt
          and "paused-blk.example.org" not in dom_txt
          and st_pres == 200 and len(cfg_after_pres.get("custom_blocks") or []) == 2
          and "cb_work" in (cfg_after_pres.get("warp_presets") or [])
          and st_stat == 200 and len(cb_list) == 2
          and w_entry.get("custom") is True and w_entry.get("icon") == "code" and w_entry.get("enabled") is True
          and w_entry.get("domain_count") == 3 and len(w_entry.get("domains") or []) == 3
          and "api.work.example.org" in (w_entry.get("active_domains") or {})
          and w_entry.get("bytes_down") == 2048 and w_entry.get("bytes_up") == 256 and w_entry.get("conns") == 1
          and (w_entry.get("windows") or {}).get("1h", {}).get("bytes_total") == 2304
          and len(w_entry.get("users") or []) == 1 and w_entry["users"][0]["user_id"] == "u_alice139"
          and p_entry.get("enabled") is False and p_entry.get("custom") is True
          and "cb_work" in (d_stat.get("warp_presets") or [])
          and ov_snap.get("warp_presets_count") == 2
          and pulse_cb.get("bytes_down") == 2048 and pulse_cb.get("conns") == 1
          and st_t1 == 200 and d_t1.get("matched") is True and d_t1.get("preset") == "cb_work"
          and d_t1.get("exit_used") == "warp" and d_t1.get("in_domains_list") is True
          and st_t2 == 200 and d_t2.get("matched") is False and d_t2.get("preset") == "",
          (st_set, st_stat, w_entry, pulse_cb, d_t1, d_t2))

    # ── W139-01b: Deleting custom block auto-drops its ID from warp_presets + 400 validation guards ─
    # Delete cb_work while still sending old warp_presets=["gemini", "cb_work"] -> auto-dropped cleanly (200)
    st_del, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={
        "custom_blocks": [cb_paused],
        "warp_presets": ["gemini", "cb_work"],
    })
    cfg_after_del = json.loads((w139 / "etc" / "sni-config.json").read_text(encoding="utf-8"))

    # Validation 400 guards
    bad_payloads = [
        {"custom_blocks": "not-a-list"},
        {"custom_blocks": [{"id": f"cb_b{i}", "name": f"B{i}", "icon": "globe", "enabled": True, "domains": [f"d{i}.example.org"]} for i in range(33)]},
        {"custom_blocks": [{"id": "bad_id", "name": "No Prefix", "icon": "globe", "enabled": True, "domains": ["a.example.org"]}]},
        {"custom_blocks": [{"id": "gemini", "name": "BuiltIn", "icon": "globe", "enabled": True, "domains": ["a.example.org"]}]},
        {"custom_blocks": [
            {"id": "cb_dup", "name": "One", "icon": "globe", "enabled": True, "domains": ["a.example.org"]},
            {"id": "cb_dup", "name": "Two", "icon": "globe", "enabled": True, "domains": ["b.example.org"]},
        ]},
        {"custom_blocks": [{"id": "cb_x", "name": "", "icon": "globe", "enabled": True, "domains": ["a.example.org"]}]},
        {"custom_blocks": [{"id": "cb_x", "name": "A" * 49, "icon": "globe", "enabled": True, "domains": ["a.example.org"]}]},
        {"custom_blocks": [{"id": "cb_x", "name": "Bad\x07Name", "icon": "globe", "enabled": True, "domains": ["a.example.org"]}]},
        {"custom_blocks": [{"id": "cb_x", "name": "BadIcon", "icon": "rocket", "enabled": True, "domains": ["a.example.org"]}]},
        {"custom_blocks": [{"id": "cb_x", "name": "BadBool", "icon": "globe", "enabled": "yes", "domains": ["a.example.org"]}]},
        {"custom_blocks": [{"id": "cb_x", "name": "NoDoms", "icon": "globe", "enabled": True, "domains": []}]},
        {"custom_blocks": [{"id": "cb_x", "name": "TooMany", "icon": "globe", "enabled": True, "domains": [f"h{i}.example.org" for i in range(501)]}]},
        {"custom_blocks": [{"id": "cb_x", "name": "BadDom", "icon": "globe", "enabled": True, "domains": ["https://bad.example.org/x"]}]},
        {"warp_presets": ["cb_never_existed"]},
    ]
    bad_statuses = [req("/api/sni/config", method="POST", headers=H_WRITE, body=p)[0] for p in bad_payloads]
    check("W139-01b: deleting custom block auto-drops warp_presets entry & all 14 invalid payloads rejected (400)",
          st_del == 200 and cfg_after_del.get("warp_presets") == ["gemini"]
          and all(code == 400 for code in bad_statuses),
          (st_del, cfg_after_del.get("warp_presets"), bad_statuses))

    # ── W139-02: Quick-Setup Stage 4 failed deploy returns cleaned result.log & persists 0600 file ─
    setup_api = srv._setup_api()
    setup_secret = "W139SetupSecretPath0001234567890"
    setup_api.save_state(srv, {
        "status": "active",
        "password_set": True,
        "current": "deploy",
        "stages": {"password": "done", "network": "done", "cert": "done", "upstreams": "done"},
        "answers": {},
        "steps": {},
        "link": {"secret": setup_secret, "expires": int(time.time()) + 3600, "bind": False, "ip": ""},
    })
    sess_setup_tok = setup_api.SETUP_SESSIONS.create("password", "127.0.0.1")
    H_SETUP = {
        "Host": f"127.0.0.1:{loc_port}",
        "Cookie": f"gd_setup={sess_setup_tok}",
        "X-GoDNS-Admin": "1",
    }

    noisy_lines = [f"noise line {i:02d}" for i in range(55)]
    noisy_lines.append("@STEP:engine:wait:Installing dnsdist")
    noisy_lines.append("\x1b[0;33mspin |\rspin /\r\x1b[0;31mE: Unable to locate package dnsdist\x1b[0m")
    noisy_lines.append("@STEP:engine:err:APT dependency or dpkg error installing dnsdist")
    noisy_lines.append("final failure line")
    bridge_fail_output[0] = "\n".join(noisy_lines)

    st_dep, b_dep = req(f"/setup-{setup_secret}/api/setup/step/deploy", method="POST", headers=H_SETUP, body={})
    job_doc = {}
    for _ in range(80):
        st_j, b_j = req(f"/setup-{setup_secret}/api/setup/job", headers=H_SETUP)
        job_doc = json.loads(b_j).get("job") or {}
        if job_doc.get("state") in ("done", "failed"):
            break
        time.sleep(0.05)

    res = job_doc.get("result") or {}
    clean_log = res.get("log") or ""
    log_lines = [ln for ln in clean_log.splitlines() if ln.strip()]
    disk_log = w139 / "log" / "setup-deploy.log"
    disk_mode = stat.S_IMODE(disk_log.stat().st_mode) if disk_log.is_file() else 0
    disk_txt = disk_log.read_text(encoding="utf-8") if disk_log.is_file() else ""

    # Verify >4000-char cap AND non-fatal write when GODNS_LOG_DIR is unwritable
    os.environ["GODNS_LOG_DIR"] = "/dev/null/unwritable-godns-log"
    bridge_fail_output[0] = "\n".join([f"LONG-{i:02d}-" + ("X" * 180) for i in range(40)]) + "\nTAIL_MARKER"
    st_dep2, b_dep2 = req(f"/setup-{setup_secret}/api/setup/step/deploy", method="POST", headers=H_SETUP, body={})
    job_doc2 = {}
    for _ in range(80):
        st_j2, b_j2 = req(f"/setup-{setup_secret}/api/setup/job", headers=H_SETUP)
        job_doc2 = json.loads(b_j2).get("job") or {}
        if job_doc2.get("state") in ("done", "failed"):
            break
        time.sleep(0.05)
    res2 = job_doc2.get("result") or {}
    log2 = res2.get("log") or ""

    check("W139-02: Stage 4 failed deploy strips ANSI/CR/@STEP, caps 40 lines / 4000 chars, persists 0600 log & handles unwritable dir",
          st_dep == 200 and job_doc.get("state") == "failed"
          and res.get("ok") is False and res.get("log_path") == "/var/log/godns/setup-deploy.log"
          and "\x1b" not in clean_log and "\r" not in clean_log and "@STEP:" not in clean_log
          and "E: Unable to locate package dnsdist" in clean_log and "final failure line" in clean_log
          and "spin |" not in clean_log and len(log_lines) == 40 and len(clean_log) <= 4000
          and disk_log.is_file() and disk_mode == 0o600
          and "noise line 00" in disk_txt and "E: Unable to locate package dnsdist" in disk_txt
          and "\x1b" not in disk_txt and "@STEP:" not in disk_txt
          and st_dep2 == 200 and job_doc2.get("state") == "failed"
          and len(log2) <= 4000 and "TAIL_MARKER" in log2,
          (st_dep, job_doc.get("state"), len(log_lines), len(clean_log), disk_mode, st_dep2, len(log2)))
finally:
    srv.bridge = orig_bridge
    loc_srv.shutdown()
    loc_srv.server_close()

if failures:
    print("W139 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW139
then
    ok "v1.3.9 Wave A: Custom SNI blocks API/telemetry & Quick-Setup deploy log persistence passed"
else
    bad "v1.3.9 Wave A checks failed (see details above)"
fi

# ── W1310: v1.3.10 Wave 1C — Gemini Geo-IP Readiness, ACL stats & static hygiene ─
W1310="$WORK/w1310"
mkdir -p "$W1310/opt" "$W1310/etc/webui" "$W1310/var" "$W1310/run/sni" "$W1310/static/lang" "$W1310/backups" "$W1310/log"
printf '{"godns_version":"1.3.10","domain":"dns.example.org","doh_port":"443","dot_port":"853","dot_enabled":"yes","doh_path":"dns-query","bind_ip":"203.0.113.10","webui_port":"9446","webui_local_port":"8643","webui_path":"W1310SecretPath","webui_trust_tunnel":"no","webui_public_enabled":"yes","sni_proxy_enabled":"yes","sni_spoof_ipv4":"203.0.113.10","sni_admin_enabled":"yes","sni_dot_enabled":"yes","query_log":"on"}\n' > "$W1310/opt/config.json"
printf '{"users":[{"id":"u_alice1310","name":"Alice","slug":"alice","path":"dns-query-alice","enabled":true,"sni_enabled":true,"filter_mode":"global"}]}\n' > "$W1310/etc/users.json"
printf '{"presets":["gemini","openai"],"custom_blocks":[],"custom_domains":[],"exclude_domains":[],"acl_mode":"authorized","auth_ttl_hours":24,"allow_cidrs":[],"blocked_devices":[],"exit_mode":"direct","warp_presets":[],"warp_domains":[]}\n' > "$W1310/etc/sni-config.json"
printf '{}\n' > "$W1310/static/lang/ru.json"
printf '{}\n' > "$W1310/static/lang/en.json"
printf '<!doctype html><html><head></head><body>W1310-OK</body></html>\n' > "$W1310/static/index.html"
printf 'W1310TestEmergToken1234567890abc\n' > "$W1310/etc/webui/token"
chmod 600 "$W1310/etc/webui/token"

if GODNS_DIR="$W1310/opt" \
   GODNS_ETC="$W1310/etc" \
   GODNS_CONFIG="$W1310/opt/config.json" \
   GODNS_BACKUP_DIR="$W1310/backups" \
   GODNS_STATS_DIR="$W1310/var" \
   GODNS_STATS_FILE="$W1310/var/stats.tsv" \
   GODNS_USERS_FILE="$W1310/etc/users.json" \
   GODNS_WEB_STATIC="$W1310/static" \
   GODNS_WEB_TOKEN_FILE="$W1310/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$W1310/etc/webui/password.json" \
   GODNS_WEB_APPEARANCE_FILE="$W1310/etc/webui/appearance.json" \
   GODNS_WEB_SESSIONS_FILE="$W1310/run/sessions.json" \
   GODNS_SETUP_FILE="$W1310/etc/setup.json" \
   GODNS_QUERYLOG_DB="$W1310/var/querylog.db" \
   GODNS_SNI_CONF="$W1310/etc/sni-config.json" \
   GODNS_SNI_DOMAINS="$W1310/etc/sni-domains.list" \
   GODNS_SNI_RUN_DIR="$W1310/run/sni" \
   GODNS_SNI_STATS_FILE="$W1310/run/sni/stats.json" \
   GODNS_SNI_PERSIST_STATS_FILE="$W1310/var/sni-stats.json" \
   GODNS_SNI_AUTH_FILE="$W1310/run/sni/authorized_clients.json" \
   GODNS_LOG_DIR="$W1310/log" \
   python3 - "$REPO" "$REPO/godns-web/server.py" "$W1310" <<'PYW1310'
import importlib.util
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

repo = Path(sys.argv[1])
server_py = sys.argv[2]
w1310 = Path(sys.argv[3])
spec = importlib.util.spec_from_file_location("godns_web_w1310", server_py)
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name} — {detail}")
        failures.append(name)


loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
base = f"http://127.0.0.1:{loc_port}"
threading.Thread(target=loc_srv.serve_forever, daemon=True).start()


def req(path, method="GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(base + path, method=method, data=data)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


TOK = "W1310TestEmergToken1234567890abc"
H_AUTH = {"X-GoDNS-Token": TOK}
H_WRITE = {"X-GoDNS-Token": TOK, "X-GoDNS-Admin": "1"}

orig_bridge = srv.bridge
srv.bridge = lambda action, *a, **kw: (0, "ok")

try:
    # ── W1310-01: POST /api/sni/gemini-geo auth/CSRF gates + mocked direct OK, geo-restricted + WARP OK, and effective_exit == "warp" ─
    os.environ["GODNS_GEMINI_GEO_MOCK"] = json.dumps({
        "direct": {"reachable": True, "status": 200, "location": "", "body": "<html>Gemini App</html>", "latency_ms": 42.5},
        "warp": None,
        "warp_available": False,
    })
    st_noauth, _ = req("/api/sni/gemini-geo", method="POST", body={})
    st_nocsrf, _ = req("/api/sni/gemini-geo", method="POST", headers=H_AUTH, body={})
    st_dir_ok, b_dir_ok = req("/api/sni/gemini-geo", method="POST", headers=H_WRITE, body={})
    d_dir_ok = json.loads(b_dir_ok).get("data") or {}

    os.environ["GODNS_GEMINI_GEO_MOCK"] = json.dumps({
        "direct": {
            "reachable": True,
            "status": 302,
            "location": "https://gemini.google.com/faq#unsupported_country",
            "body": "",
            "latency_ms": 51.0,
        },
        "warp": {
            "reachable": True,
            "status": 200,
            "location": "",
            "body": "<html>Gemini Ready</html>",
            "latency_ms": 68.4,
        },
        "warp_available": True,
    })
    st_blk, b_blk = req("/api/sni/gemini-geo", method="POST", headers=H_WRITE, body={"force": True})
    d_blk = json.loads(b_blk).get("data") or {}

    # Also test body-based region restriction classification directly
    cls_ok_b, cls_rr_b = srv._classify_gemini_http_probe(200, "", "Gemini isn't currently supported in your country.")

    # Switch gemini into warp_presets under exit_mode="direct" -> effective_exit must report "warp"
    st_cfg_wp, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={
        "exit_mode": "direct",
        "warp_presets": ["gemini"],
    })
    st_wp_geo, b_wp_geo = req("/api/sni/gemini-geo", method="POST", headers=H_WRITE, body={})
    d_wp_geo = json.loads(b_wp_geo).get("data") or {}

    check("W1310-01: POST /api/sni/gemini-geo enforces 401/403, classifies direct OK / geo-restricted + WARP OK & reports effective_exit=warp",
          st_noauth == 401 and st_nocsrf == 403 and st_dir_ok == 200
          and d_dir_ok.get("effective_exit") == "direct"
          and d_dir_ok.get("gemini_on_warp") is False
          and (d_dir_ok.get("direct") or {}).get("ok") is True
          and (d_dir_ok.get("direct") or {}).get("region_restricted") is False
          and st_blk == 200
          and (d_blk.get("direct") or {}).get("region_restricted") is True
          and (d_blk.get("direct") or {}).get("ok") is False
          and (d_blk.get("warp") or {}).get("ok") is True
          and d_blk.get("warp_available") is True
          and cls_ok_b is False and cls_rr_b is True
          and st_cfg_wp == 200 and st_wp_geo == 200
          and d_wp_geo.get("effective_exit") == "warp"
          and d_wp_geo.get("gemini_on_warp") is True,
          (st_noauth, st_nocsrf, st_dir_ok, d_dir_ok, st_blk, d_blk, st_cfg_wp, d_wp_geo))

    # ── W1310-02: GET /api/sni/status & live_pulse_payload expose conns_denied_acl, conns_denied_sni, dial_errors ─
    now_s = int(time.time())
    (w1310 / "run" / "sni" / "stats.json").write_text(json.dumps({
        "updated_at": now_s,
        "active_conns": 2,
        "conns_total": 44,
        "conns_denied": 11,
        "conns_denied_acl": 7,
        "conns_denied_sni": 4,
        "dial_errors": 3,
        "bytes_up": 1024,
        "bytes_down": 4096,
    }), encoding="utf-8")
    srv.invalidate_all_runtime_caches()
    st_sni_st, b_sni_st = req("/api/sni/status", headers=H_AUTH)
    d_sni_st = json.loads(b_sni_st).get("data") or {}
    st_stats = d_sni_st.get("stats") or {}
    pulse = srv._build_live_pulse_payload(srv.query_db())
    sl = pulse.get("sni_live") or {}
    check("W1310-02: GET /api/sni/status & sni_live pulse expose stats.conns_denied_acl, conns_denied_sni, dial_errors",
          st_sni_st == 200
          and st_stats.get("conns_denied_acl") == 7
          and st_stats.get("conns_denied_sni") == 4
          and st_stats.get("dial_errors") == 3
          and sl.get("conns_denied_acl") == 7
          and sl.get("conns_denied_sni") == 4
          and sl.get("dial_errors") == 3,
          (st_sni_st, st_stats.get("conns_denied_acl"), st_stats.get("conns_denied_sni"), st_stats.get("dial_errors"), sl))

    # ── W1310-03: Static hygiene — sni.js 0 inline style:, setup.js hasSavedProt & VR-05, ru/en JSON 100% parity ─
    sni_js = (repo / "godns-web" / "static" / "pages" / "sni.js").read_text(encoding="utf-8")
    setup_js = (repo / "godns-web" / "static" / "setup" / "setup.js").read_text(encoding="utf-8")
    setup_html = (repo / "godns-web" / "static" / "setup" / "index.html").read_text(encoding="utf-8")
    ru_j = json.loads((repo / "godns-web" / "static" / "lang" / "ru.json").read_text(encoding="utf-8"))
    en_j = json.loads((repo / "godns-web" / "static" / "lang" / "en.json").read_text(encoding="utf-8"))
    m_str = re.search(r"var STR = \{\s*ru:\s*\{(.*?)\n    \},\s*en:\s*\{(.*?)\n    \}\s*\};", setup_js, re.S)
    ru_k = set(re.findall(r"^\s{6}([a-zA-Z0-9_]+):", m_str.group(1), re.M)) if m_str else set()
    en_k = set(re.findall(r"^\s{6}([a-zA-Z0-9_]+):", m_str.group(2), re.M)) if m_str else set()
    sni_inline_styles = re.findall(r"\bstyle\s*:", sni_js)
    need_keys = {"ui_sni_geo_btn", "ui_sni_geo_fix_warp", "ui_sni_acl_fix_open"}
    check("W1310-03: sni.js has 0 inline style:, setup.js hasSavedProt + VR-05 CSP/STR parity, ru/en JSON 100% parity",
          len(sni_inline_styles) == 0
          and "hasSavedProt" in setup_js
          and ".style." not in setup_js and "style=" not in setup_js and "innerHTML" not in setup_js
          and "style=" not in setup_html and "<style" not in setup_html
          and len(ru_k) > 300 and ru_k == en_k
          and set(ru_j.keys()) == set(en_j.keys())
          and need_keys.issubset(set(ru_j.keys())),
          (sni_inline_styles, "hasSavedProt" in setup_js, len(ru_k), len(en_k), set(ru_j.keys()) ^ set(en_j.keys())))
finally:
    os.environ.pop("GODNS_GEMINI_GEO_MOCK", None)
    srv.bridge = orig_bridge
    loc_srv.shutdown()
    loc_srv.server_close()

if failures:
    print("W1310 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW1310
then
    ok "v1.3.10 Wave 1C: Gemini Geo-IP Readiness, ACL stats & static hygiene passed"
else
    bad "v1.3.10 Wave 1C checks failed (see details above)"
fi

echo ""
echo "== v1.3.11 Wave 2B: Backend Hot-Path Caches & Single-Pass _admin_all SQL =="

W1311="$WORK/w1311"
mkdir -p "$W1311/opt" "$W1311/etc/webui" "$W1311/var" "$W1311/run/sni" "$W1311/lists" "$W1311/static/lang" "$W1311/backups"
printf '{"godns_version":"1.3.11","domain":"dns.example.org","doh_port":"443","dot_port":"853","dot_enabled":"yes","doh_path":"dns-query","bind_ip":"203.0.113.10","webui_port":"9445","webui_local_port":"8642","webui_path":"W1311SecretPath","webui_trust_tunnel":"yes","webui_public_enabled":"yes","sni_proxy_enabled":"yes","sni_spoof_ipv4":"203.0.113.10","sni_admin_enabled":"yes","sni_dot_enabled":"yes","query_log":"on"}\n' > "$W1311/opt/config.json"
printf '{"users":[{"id":"u_other1311","name":"Other Device","slug":"other","path":"dns-query-other","enabled":true,"sni_enabled":true,"filter_mode":"global"}]}\n' > "$W1311/etc/users.json"
printf 'ext-a.example.org\next-b.example.org\n' > "$W1311/lists/ext_w1311.list"
printf '{"presets":["gemini"],"custom_blocks":[],"custom_domains":["alpha.example.org"],"exclude_domains":[],"external_lists":[{"id":"ext_w1311","name":"Ext","url":"https://example.org/ext.lst","enabled":true}],"external_lists_cache_dir":"%s/lists","acl_mode":"authorized","auth_ttl_hours":24,"allow_cidrs":[],"blocked_devices":[],"exit_mode":"direct","warp_presets":[],"warp_domains":[]}\n' "$W1311" > "$W1311/etc/sni-config.json"
printf '{}\n' > "$W1311/static/lang/ru.json"
printf '{}\n' > "$W1311/static/lang/en.json"
printf '<!doctype html><html><head></head><body>W1311-OK</body></html>\n' > "$W1311/static/index.html"
printf 'W1311TestEmergToken1234567890abcd\n' > "$W1311/etc/webui/token"
chmod 600 "$W1311/etc/webui/token"

if GODNS_DIR="$W1311/opt" \
   GODNS_ETC="$W1311/etc" \
   GODNS_CONFIG="$W1311/opt/config.json" \
   GODNS_BACKUP_DIR="$W1311/backups" \
   GODNS_STATS_DIR="$W1311/var" \
   GODNS_STATS_FILE="$W1311/var/stats.tsv" \
   GODNS_USERS_FILE="$W1311/etc/users.json" \
   GODNS_WEB_STATIC="$W1311/static" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_TOKEN_FILE="$W1311/etc/webui/token" \
   GODNS_WEB_PASSWORD_FILE="$W1311/etc/webui/password.json" \
   GODNS_WEB_APPEARANCE_FILE="$W1311/etc/webui/appearance.json" \
   GODNS_WEB_SESSIONS_FILE="$W1311/run/sessions.json" \
   GODNS_QUERYLOG_DB="$W1311/var/querylog.db" \
   GODNS_QLOG_SOCK="$W1311/run/q.sock" \
   GODNS_SNI_CONF="$W1311/etc/sni-config.json" \
   GODNS_SNI_DOMAINS="$W1311/etc/sni-domains.list" \
   GODNS_SNI_RUN_DIR="$W1311/run/sni" \
   GODNS_SNI_STATS_FILE="$W1311/run/sni/stats.json" \
   GODNS_SNI_PERSIST_STATS_FILE="$W1311/var/sni-stats.json" \
   GODNS_SNI_AUTH_FILE="$W1311/run/sni/authorized_clients.json" \
   python3 - "$REPO/godns-web/server.py" "$W1311" <<'PYW1311'
import importlib.util
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

server_py = sys.argv[1]
w1311 = Path(sys.argv[2])
repo_root = Path(server_py).resolve().parent.parent
spec = importlib.util.spec_from_file_location("godns_web_w1311", server_py)
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name} — {detail}")
        failures.append(name)


loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
base = f"http://127.0.0.1:{loc_port}"
threading.Thread(target=loc_srv.serve_forever, daemon=True).start()


def req(path, method="GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(base + path, method=method, data=data)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


qdb = srv.query_db()
try:
    # ── W1311-01: Zero standalone 'redns' mentions + Slavic plural keys in ru/en JSON ─
    redns_re = re.compile(r"(?<![a-z0-9])redns", re.I)
    scan_paths = [
        repo_root / "README.md",
        repo_root / "godns-web" / "static" / "lang" / "ru.json",
        repo_root / "godns-web" / "static" / "lang" / "en.json",
        *sorted((repo_root / "godns-web" / "static").rglob("*.js")),
    ]
    redns_hits = []
    for sp in scan_paths:
        txt = sp.read_text(encoding="utf-8", errors="replace")
        if redns_re.search(txt):
            redns_hits.append(str(sp.relative_to(repo_root)))
    ru_dict = json.loads((repo_root / "godns-web" / "static" / "lang" / "ru.json").read_text(encoding="utf-8"))
    en_dict = json.loads((repo_root / "godns-web" / "static" / "lang" / "en.json").read_text(encoding="utf-8"))
    plural_keys = ("ui_sni_acl_warn_t_one", "ui_sni_acl_warn_t_few", "ui_sni_acl_warn_t")
    check("W1311-01: zero standalone redns mentions in static/lang/JS/README + ui_sni_acl_fix_open & Slavic plural keys",
          len(redns_hits) == 0
          and ru_dict.get("ui_sni_acl_fix_open") == "Разрешить всем устройствам"
          and en_dict.get("ui_sni_acl_fix_open") == "Allow all devices"
          and all(bool(ru_dict.get(k)) and bool(en_dict.get(k)) for k in plural_keys),
          (redns_hits, ru_dict.get("ui_sni_acl_fix_open"), en_dict.get("ui_sni_acl_fix_open"),
           {k: (ru_dict.get(k), en_dict.get(k)) for k in plural_keys}))

    # ── W1311-02: Native single-pass QueryDB.query_logs(user="_admin_all") (SQLite + RAM) & cockpit HTTP ─
    now_ms = int(time.time() * 1000)

    def _dg(uid, proto, dom, ip="198.51.100.11"):
        return f"v1\tups\t{uid}\t{ip}\t{proto}\t{dom}\t1\t0\t60\t8000\tcloudflare\t0\t0\t"

    # Flush first batch to SQLite, keep second batch unflushed in RAM to verify merged SQLite+RAM single pass
    qdb.ingest_datagram(_dg("_admin", "DoH", "adm-sql-1.example.org"), ts_ms=now_ms - 6000)
    qdb.ingest_datagram(_dg("_dot", "DoT", "dot-sql-2.example.org"), ts_ms=now_ms - 5000)
    qdb.ingest_datagram(_dg("u_other1311", "DoH", "other-sql-3.example.org"), ts_ms=now_ms - 4000)
    qdb.flush(checkpoint=True)
    qdb.ingest_datagram(_dg("_admin", "DoH", "adm-ram-4.example.org"), ts_ms=now_ms - 3000)
    qdb.ingest_datagram(_dg("_dot", "DoT", "dot-ram-5.example.org"), ts_ms=now_ms - 2000)
    qdb.ingest_datagram(_dg("u_other1311", "DoH", "other-ram-6.example.org"), ts_ms=now_ms - 1000)

    res_sql = qdb.query_logs(user="_admin_all", window="live", limit=20)
    items_sql = res_sql.get("items") or []
    doms_sql = [it["domain"] for it in items_sql]
    uids_sql = {it["user_id"] for it in items_sql}
    desc_sql = all(
        (items_sql[i]["ts_ms"], items_sql[i]["id"]) > (items_sql[i + 1]["ts_ms"], items_sql[i + 1]["id"])
        for i in range(len(items_sql) - 1)
    )

    # Verify /api/users/cockpit?user=_admin_all calls qdb.query_logs ONCE with user="_admin_all"
    orig_ql = qdb.query_logs
    ql_calls = []

    def _spy_ql(*a, **kw):
        ql_calls.append((a, kw))
        return orig_ql(*a, **kw)

    qdb.query_logs = _spy_ql
    try:
        st_ck, b_ck = req("/api/users/cockpit?user=_admin_all&window=24h&limit=20")
        d_ck = json.loads(b_ck)["data"]
    finally:
        qdb.query_logs = orig_ql

    ck_doms = [it["domain"] for it in (d_ck.get("queries") or [])]

    # Verify top_domains(window="24h", user="_admin_all") in SQLite + HTTP /api/logs/top
    top_sql = qdb.top_domains(window="24h", user="_admin_all")
    top_sql_doms = {d["domain"] for d in (top_sql.get("domains") or [])}
    st_top, b_top = req("/api/logs/top?window=24h&user=_admin_all")
    top_http_doms = {d["domain"] for d in (json.loads(b_top).get("data", {}).get("domains") or [])} if st_top == 200 else set()

    # Verify RAM-only mode (max_mb=0) for both query_logs and top_domains
    qdb_mod = srv._querydb_mod()
    qdb_ram = qdb_mod.QueryDB(
        db_path=w1311 / "var" / "ramonly.db",
        sock_path=w1311 / "run" / "qram.sock",
        users_file=w1311 / "etc" / "users.json",
        config_file=w1311 / "opt" / "config.json",
        max_mb=0,
    )
    qdb_ram.ingest_datagram(_dg("_admin", "DoH", "ram-adm-1.example.org"), ts_ms=now_ms - 3000)
    qdb_ram.ingest_datagram(_dg("u_other1311", "DoH", "ram-other-2.example.org"), ts_ms=now_ms - 2000)
    qdb_ram.ingest_datagram(_dg("_dot", "DoT", "ram-dot-3.example.org"), ts_ms=now_ms - 1000)
    res_ram = qdb_ram.query_logs(user="_admin_all", window="live", limit=20)
    items_ram = res_ram.get("items") or []
    doms_ram = [it["domain"] for it in items_ram]
    desc_ram = all(
        (items_ram[i]["ts_ms"], items_ram[i]["id"]) > (items_ram[i + 1]["ts_ms"], items_ram[i + 1]["id"])
        for i in range(len(items_ram) - 1)
    )
    top_ram = qdb_ram.top_domains(window="24h", user="_admin_all")
    top_ram_doms = {d["domain"] for d in (top_ram.get("domains") or [])}
    qdb_ram.stop()

    check("W1311-02: QueryDB query_logs & top_domains(user='_admin_all') merge _admin+_dot (SQLite & RAM) + cockpit/top HTTP succeed",
          doms_sql == ["dot-ram-5.example.org", "adm-ram-4.example.org", "dot-sql-2.example.org", "adm-sql-1.example.org"]
          and uids_sql == {"_admin", "_dot"} and desc_sql
          and st_ck == 200 and len(ql_calls) == 1 and ql_calls[0][1].get("user") == "_admin_all"
          and ck_doms == doms_sql
          and top_sql_doms == {"adm-sql-1.example.org", "dot-sql-2.example.org"}
          and st_top == 200 and top_http_doms == {"adm-sql-1.example.org", "dot-sql-2.example.org"}
          and doms_ram == ["ram-dot-3.example.org", "ram-adm-1.example.org"] and desc_ram
          and top_ram_doms == {"ram-adm-1.example.org", "ram-dot-3.example.org"},
          (doms_sql, ql_calls, st_ck, ck_doms, top_sql_doms, st_top, top_http_doms, doms_ram, top_ram_doms))

    # ── W1311-03: Collision-proof JSON cache, compiled domain count cache, WARP probe cache & pulse cache ─
    # A) _json_file_cached_nosymlink: cache hit, deepcopy isolation, same-size rapid overwrite, symlink rejection
    j_path = w1311 / "etc" / "cache-test.json"
    j_path.write_text('{"val":"AAA"}', encoding="utf-8")
    srv.invalidate_json_file_cache()
    orig_loads = srv.json.loads
    loads_n = [0]

    def _spy_loads(*a, **kw):
        loads_n[0] += 1
        return orig_loads(*a, **kw)

    srv.json.loads = _spy_loads
    try:
        r1 = srv._json_file_cached_nosymlink(j_path)
        r1["val"] = "MUTATED"
        r2 = srv._json_file_cached_nosymlink(j_path)
        # Same-size, same-second in-place overwrite MUST bust cache via blake2b
        j_path.write_text('{"val":"BBB"}', encoding="utf-8")
        r3 = srv._json_file_cached_nosymlink(j_path)
    finally:
        srv.json.loads = orig_loads

    # Symlink rejection (never serves cached value!)
    real_target = w1311 / "etc" / "sym-target.json"
    real_target.write_text('{"val":"SECRET"}', encoding="utf-8")
    j_path.unlink()
    os.symlink(real_target, j_path)
    r_sym = srv._json_file_cached_nosymlink(j_path)
    j_path.unlink()

    json_cache_ok = (
        r2 == {"val": "AAA"}
        and r3 == {"val": "BBB"}
        and loads_n[0] == 2
        and r_sym is None
    )

    # B) Compiled SNI domain count cache in sni_status_payload()
    cat = srv._sni_catalog_mod()
    srv.invalidate_all_runtime_caches()
    orig_compile = cat.compile_from_config_dict
    compile_n = [0]

    def _spy_compile(*a, **kw):
        compile_n[0] += 1
        return orig_compile(*a, **kw)

    cat.compile_from_config_dict = _spy_compile
    try:
        s1 = srv.sni_status_payload()
        s2 = srv.sni_status_payload()
        # Mutating external .list file busts cache immediately and reflects new domain count
        (w1311 / "lists" / "ext_w1311.list").write_text("ext-a.example.org\next-b.example.org\next-c.example.org\n", encoding="utf-8")
        s3 = srv.sni_status_payload()
    finally:
        cat.compile_from_config_dict = orig_compile

    compiled_cache_ok = (
        compile_n[0] == 2
        and s1["total_domains"] == s2["total_domains"]
        and s3["total_domains"] == s1["total_domains"] + 1
    )

    # C) Short-TTL WARP loopback detection cache (_warp_socks5_detected)
    srv.invalidate_warp_status_cache()
    probe_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe_srv.bind(("127.0.0.1", 0))
    probe_srv.listen(4)
    p_port = probe_srv.getsockname()[1]
    orig_sock = srv.socket.socket
    sock_n = [0]

    def _spy_sock(*a, **kw):
        sock_n[0] += 1
        return orig_sock(*a, **kw)

    srv.socket.socket = _spy_sock
    try:
        w1 = srv._warp_socks5_detected(f"127.0.0.1:{p_port}")
        w2 = srv._warp_socks5_detected(f"127.0.0.1:{p_port}")
        srv.invalidate_warp_status_cache()
        probe_srv.close()
        w3 = srv._warp_socks5_detected(f"127.0.0.1:{p_port}")
    finally:
        srv.socket.socket = orig_sock
        try:
            probe_srv.close()
        except OSError:
            pass

    warp_cache_ok = (w1 is True and w2 is True and w3 is False and sock_n[0] == 2)

    # D) Single-serialize + 0.8s shared cache in _build_live_pulse_payload(qdb)
    srv.invalidate_all_runtime_caches()
    orig_dumps = srv.json.dumps
    dumps_n = [0]

    def _spy_dumps(*a, **kw):
        dumps_n[0] += 1
        return orig_dumps(*a, **kw)

    # First verify typical <=3950 B pulse serializes ONCE (qdb_small with no extra devices)
    qdb_small = qdb_mod.QueryDB(
        db_path=w1311 / "var" / "small-pulse.db",
        sock_path=w1311 / "run" / "qsmall.sock",
        users_file=w1311 / "etc" / "users.json",
        config_file=w1311 / "opt" / "config.json",
        max_mb=0,
    )
    srv.json.dumps = _spy_dumps
    try:
        ps1 = srv._build_live_pulse_payload(qdb_small)
        dumps_small_first = dumps_n[0]
        ps1["sni_live"]["conns_total"] = 999999  # mutate caller copy
        ps2 = srv._build_live_pulse_payload(qdb_small)
        dumps_small_second = dumps_n[0]
        # New query increments qdb_small.bus.seq -> busts pulse cache immediately
        qdb_small.ingest_datagram(_dg("_admin", "DoH", "pulse-bust.example.org"), ts_ms=now_ms)
        ps3 = srv._build_live_pulse_payload(qdb_small)
        dumps_small_third = dumps_n[0]
    finally:
        srv.json.dumps = orig_dumps
        qdb_small.stop()

    pulse_cache_ok = (
        dumps_small_first == 1
        and dumps_small_second == 1
        and ps2["sni_live"]["conns_total"] != 999999
        and dumps_small_second < dumps_small_third <= dumps_small_second + 2
        and ps3["stats"]["seq"] > ps2["stats"]["seq"]
    )

    check("W1311-03: JSON file cache (blake2b+symlink), compiled count cache, WARP 2.5s probe cache & 1-pass pulse cache all verified",
          json_cache_ok and compiled_cache_ok and warp_cache_ok and pulse_cache_ok,
          (
              ("json", json_cache_ok, loads_n[0], r2, r3, r_sym),
              ("compiled", compiled_cache_ok, compile_n[0], s1["total_domains"], s3["total_domains"]),
              ("warp", warp_cache_ok, sock_n[0], w1, w2, w3),
              ("pulse", pulse_cache_ok, dumps_small_first, dumps_small_second, dumps_small_third),
          ))

    # ── W1311-04: Static CSS/JS alignment guards (styles.css grids & 0 inline style: in sni.js) ─
    css_txt = (repo_root / "godns-web" / "static" / "styles.css").read_text(encoding="utf-8")
    sni_js_txt = (repo_root / "godns-web" / "static" / "pages" / "sni.js").read_text(encoding="utf-8")
    has_cgnat_head = bool(re.search(
        r"\.gx-cgnat-grp__head--sni\s*\{[^}]*display:\s*grid[^}]*grid-template-columns:\s*var\(--sni-dev-cols\)",
        css_txt,
        re.S,
    ))
    has_qcell_res = bool(re.search(
        r"\.gx-qcell-res\s*\{[^}]*display:\s*grid[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s+68px",
        css_txt,
        re.S,
    ))
    has_udev_pills = bool(re.search(
        r"\.gx-udev-card__pills\s*\{[^}]*display:\s*grid[^}]*grid-template-columns:\s*112px\s+140px",
        css_txt,
        re.S,
    ))
    sni_inline_styles = re.findall(r"\bstyle\s*:", sni_js_txt)
    check("W1311-04: styles.css defines CGNAT/qcell-res(68px)/udev-pills grids & sni.js has 0 inline style: attrs",
          has_cgnat_head and has_qcell_res and has_udev_pills and len(sni_inline_styles) == 0,
          (has_cgnat_head, has_qcell_res, has_udev_pills, sni_inline_styles))

    # ── W1313-01: Phantom 2px horizontal scrollbar guard (.gx-tbl__c track + Users actions >= 208px) ─
    users_js_txt = (repo_root / "godns-web" / "static" / "pages" / "users.js").read_text(encoding="utf-8")
    has_tbl_c_grid = bool(re.search(
        r"\.gx-tbl__c\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)",
        css_txt,
        re.S,
    ))
    m_usr_cols = re.search(
        r"cols:\s*'([^']+)'[^}]+compact:\s*true\s*,?\s*\}\s*,?\s*\);\s*tblNode\.classList\.add\('gx-usr-tbl'\)",
        users_js_txt,
        re.S,
    )
    usr_act_px = 0
    usr_min_total = 9999
    if m_usr_cols:
        col_str = m_usr_cols.group(1).strip()
        m_last_px = re.search(r"(\d+)px\s*$", col_str)
        if m_last_px:
            usr_act_px = int(m_last_px.group(1))
        track_mins = [int(v) for pair in re.findall(r"(?:minmax\(\s*(\d+)px|\b(\d+)px\b)", col_str) for v in pair if v]
        if len(track_mins) == 6:
            usr_min_total = sum(track_mins) + 5 * 10 + 20  # 5×10px column-gap + 20px compact padding
    check("W1313-01: .gx-tbl__c constrains grid track to minmax(0,1fr), Users actions >= 208px & minWidth <= 854px",
          has_tbl_c_grid and usr_act_px >= 208 and usr_min_total <= 854,
          (has_tbl_c_grid, usr_act_px, usr_min_total))
finally:
    qdb.stop()
    loc_srv.shutdown()
    loc_srv.server_close()

if failures:
    print("W1311 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW1311
then
    ok "v1.3.11 Wave 2B: backend hot-path caches & single-pass _admin_all SQL passed"
else
    bad "v1.3.11 Wave 2B checks failed (see details above)"
fi

echo ""
echo "== v1.3.14 Wave 1: Zero-Waterfall ES Modules, Instant Cache-Bust & GET API Response Cache =="

if python3 - "$REPO" "$WORK" <<'PYW1314'
import gzip
import http.client
import importlib.util
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

repo_root = Path(sys.argv[1]).resolve()
work = Path(sys.argv[2]).resolve()
w14 = work / "w1314"
for d in (
    w14 / "etc" / "webui",
    w14 / "etc" / "filters" / "lists",
    w14 / "opt",
    w14 / "var" / "filters",
    w14 / "run-sni",
    w14 / "backups",
):
    d.mkdir(parents=True, exist_ok=True)

static_dir = w14 / "static"
shutil.copytree(repo_root / "godns-web" / "static", static_dir)

(w14 / "opt" / "config.json").write_text(json.dumps({
    "domain": "dns.example.org",
    "doh_port": "4443",
    "dot_port": "853",
    "dot_enabled": "yes",
    "doh_path": "W14DoHSecretPath",
    "webui_path": "W14PanelPath16ch",
    "webui_port": "9445",
    "webui_local_port": "8642",
    "webui_public_enabled": "yes",
    "webui_trust_tunnel": "yes",
    "policy": "roundrobin",
    "upstream_ids": "cloudflare,quad9",
    "filters_enabled": "yes",
    "filters_action": "nxdomain",
    "filters_schedule": "off",
    "ratelimit_qps": "200",
    "godns_version": "1.3.14",
}), encoding="utf-8")
(w14 / "etc" / "bot.env").write_text("BOT_TOKEN=123456:W14-TEST\nADMIN_IDS=424242\n", encoding="utf-8")
os.chmod(w14 / "etc" / "bot.env", 0o600)
(w14 / "etc" / "users.json").write_text(json.dumps({
    "users": [{"id": "u_aabbccdd", "name": "Alice", "slug": "alice", "path": "alice1234567", "enabled": True, "filter_mode": "global"}]
}), encoding="utf-8")
(w14 / "etc" / "filters" / "sources.json").write_text(json.dumps({
    "sources": [{"id": "oisd-small", "name": "OISD", "url": "https://small.oisd.nl/", "enabled": True, "preset": True, "count": 100}]
}), encoding="utf-8")
(w14 / "etc" / "filters" / "custom.rules").write_text("||ads.test^\n", encoding="utf-8")
(w14 / "var" / "filters" / "meta.json").write_text(json.dumps({"total_effective": 101}), encoding="utf-8")
(w14 / "etc" / "sni-config.json").write_text(json.dumps({"enabled": False, "presets": []}), encoding="utf-8")

os.environ.update({
    "GODNS_ETC": str(w14 / "etc"),
    "GODNS_DIR": str(w14 / "opt"),
    "GODNS_CONFIG": str(w14 / "opt" / "config.json"),
    "GODNS_WEB_STATIC": str(static_dir),
    "GODNS_WEB_BRIDGE": str(repo_root / "godns-web" / "bridge.sh"),
    "GODNS_PROGRAM_DIR": str(repo_root),
    "GODNS_STATS_DIR": str(w14 / "var"),
    "GODNS_STATS_FILE": str(w14 / "var" / "stats.tsv"),
    "GODNS_USER_STATS_FILE": str(w14 / "var" / "user_stats.tsv"),
    "GODNS_USERS_FILE": str(w14 / "etc" / "users.json"),
    "GODNS_FILTERS_ETC": str(w14 / "etc" / "filters"),
    "GODNS_FILTERS_VAR": str(w14 / "var" / "filters"),
    "GODNS_WEB_TOKEN_FILE": str(w14 / "etc" / "webui" / "token"),
    "GODNS_WEB_PASSWORD_FILE": str(w14 / "etc" / "webui" / "password.json"),
    "GODNS_WEB_APPEARANCE_FILE": str(w14 / "etc" / "webui" / "appearance.json"),
    "GODNS_WEB_SESSIONS_FILE": str(w14 / "sessions.json"),
    "GODNS_WEB_BOT_ENV": str(w14 / "etc" / "bot.env"),
    "GODNS_BACKUP_DIR": str(w14 / "backups"),
    "GODNS_SNI_CONF": str(w14 / "etc" / "sni-config.json"),
    "GODNS_SNI_DOMAINS": str(w14 / "etc" / "sni-domains.list"),
    "GODNS_SNI_RUN_DIR": str(w14 / "run-sni"),
    "GODNS_SNI_STATS_FILE": str(w14 / "run-sni" / "stats.json"),
    "GODNS_SNI_PERSIST_STATS_FILE": str(w14 / "var" / "sni-stats.json"),
    "GODNS_QUERYLOG_DB": str(w14 / "var" / "querylog.db"),
})

spec = importlib.util.spec_from_file_location("godns_web_w1314", str(repo_root / "godns-web" / "server.py"))
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

failures = []

def check(name, cond, detail=""):
    if cond:
        print(f"  ✓ {name}")
    else:
        failures.append(name)
        print(f"  ✗ {name}" + (f"  [{detail}]" if detail else ""))

# Stub bridge / systemctl so tests run fast and deterministically without root/systemd
srv.bridge_data = lambda action, *a, **kw: (
    (0, "cloudflare\tCloudflare\tnone\tno\tglobal\nquad9\tQuad9\tsec\tsec\tglobal\n") if action == "catalog"
    else (0, "b1.tar.gz\t1.3.14\t2026-12-30\tdns.example.org\t12K\tno\n") if action == "backup_list"
    else (0, "{}") if action == "ip_map"
    else (0, "domain\tdns.example.org\nregistered\tok 2028-01-01\ncert\t2027-03-01\n") if action == "expiry"
    else (1, "")
)
srv.bridge = lambda action, *a, **kw: (0, "ok\n")
srv._systemctl_show = lambda unit, props: {"ActiveState": "active", "MainPID": "4242", "ActiveEnterTimestamp": "2026-12-30"}

httpd = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
port = httpd.server_address[1]
threading.Thread(target=httpd.serve_forever, daemon=True).start()


def get_http(path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        raw = r.read()
        if (r.getheader("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return r.status, raw, dict(r.getheaders())
    finally:
        c.close()


def post_http(path, payload, headers=None):
    h = {"Content-Type": "application/json", "X-GoDNS-Admin": "1"}
    if headers:
        h.update(headers)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        c.request("POST", path, body=json.dumps(payload).encode("utf-8"), headers=h)
        r = c.getresponse()
        raw = r.read()
        if (r.getheader("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return r.status, raw, dict(r.getheaders())
    finally:
        c.close()


try:
    # ── W1314-01: Zero-waterfall index.html, importmap, modulepreload, favicon ?v= & instant cache-bust ─
    st0, raw0, hdr0 = get_http("/", headers={"Accept-Encoding": "gzip"})
    html0 = raw0.decode("utf-8")
    m_imap = re.search(r'<script type="importmap">(.*?)</script>', html0, re.S)
    imap_obj = json.loads(m_imap.group(1))["imports"] if m_imap else {}
    req_shell = ["./app.js", "./ui.js", "./api.js", "./i18n.js", "./appearance.js", "./live.js"]
    req_extra = ["./tg-webapp.js", "./connect-modal.js", "./connect-guides.js"]
    expected_pages = ["./pages/" + p.name for p in sorted((static_dir / "pages").glob("*.js"))]
    preloads_ok = all(f'<link rel="modulepreload" href="{imap_obj.get(m, "")}">' in html0 for m in req_shell)
    imap_ok = all(m in imap_obj and "?v=" in imap_obj[m] for m in (req_shell + req_extra + expected_pages))
    m_fav = re.search(r'href="(\./favicon\.svg\?v=[0-9a-f]+)"', html0)
    m_css = re.search(r'href="(\./styles\.css\?v=[0-9a-f]+)"', html0)
    m_app = re.search(r'src="(\./app\.js\?v=[0-9a-f]+)"', html0)
    csp_hdr = {k.lower(): v for k, v in hdr0.items()}.get("content-security-policy", "")
    # Verify immutable headers on favicon.svg?v= and pages/overview.js?v=
    st_fav, _, h_fav = get_http(m_fav.group(1).lstrip(".") if m_fav else "/favicon.svg")
    cc_fav = {k.lower(): v for k, v in h_fav.items()}.get("cache-control", "")
    ov_url = imap_obj.get("./pages/overview.js", "").lstrip(".")
    st_ov_js, _, h_ov_js = get_http(ov_url)
    cc_ov_js = {k.lower(): v for k, v in h_ov_js.items()}.get("cache-control", "")
    # Instant cache-bust on in-place edit (zero 2s stale manifest window!)
    app_file = static_dir / "app.js"
    app_file.write_bytes(app_file.read_bytes() + b"\n// w1314-bust-check\n")
    st1, raw1, _ = get_http("/")
    html1 = raw1.decode("utf-8")
    m_app_after = re.search(r'src="(\./app\.js\?v=[0-9a-f]+)"', html1)
    fav_file = static_dir / "favicon.svg"
    fav_file.write_bytes(fav_file.read_bytes() + b"<!-- w1314 -->")
    st2, raw2, _ = get_http("/")
    html2 = raw2.decode("utf-8")
    m_fav_after = re.search(r'href="(\./favicon\.svg\?v=[0-9a-f]+)"', html2)

    check(
        "W1314-01: index.html versions styles.css/favicon.svg/app.js, preloads 6+ shell mods, full importmap & instant in-place cache-bust",
        st0 == 200 and st1 == 200 and st2 == 200
        and preloads_ok and imap_ok
        and bool(m_fav) and bool(m_css) and bool(m_app)
        and html0.index('<script type="importmap">') < html0.index('<script type="module"')
        and "script-src 'self' 'unsafe-inline'" in csp_hdr
        and st_fav == 200 and "immutable" in cc_fav and "max-age=86400" in cc_fav
        and st_ov_js == 200 and "immutable" in cc_ov_js and "max-age=86400" in cc_ov_js
        and bool(m_app_after) and m_app_after.group(1) != m_app.group(1)
        and bool(m_fav_after) and m_fav_after.group(1) != m_fav.group(1),
        (preloads_ok, imap_ok, m_fav and m_fav.group(1), m_fav_after and m_fav_after.group(1),
         m_app and m_app.group(1), m_app_after and m_app_after.group(1), cc_fav, cc_ov_js),
    )

    # ── W1314-02: GET API hot-path response cache hit, lang isolation, POST bump, mtime bust & race guard ─
    srv.bump_api_mutation_gen()
    counts = {"overview": 0, "network": 0, "filters": 0, "panel_access": 0, "backups": 0}
    orig_ov = srv.overview_payload
    orig_net = srv.network_payload
    orig_flt = srv.filters_payload
    orig_pa = srv.panel_access_payload
    orig_bd = srv.bridge_data

    def _spy_ov():
        counts["overview"] += 1
        return orig_ov()

    def _spy_net():
        counts["network"] += 1
        return orig_net()

    def _spy_flt():
        counts["filters"] += 1
        return orig_flt()

    def _spy_pa(*a, **kw):
        counts["panel_access"] += 1
        return orig_pa(*a, **kw)

    def _spy_bd(action, *a, **kw):
        if action == "backup_list":
            counts["backups"] += 1
        return orig_bd(action, *a, **kw)

    srv.overview_payload = _spy_ov
    srv.network_payload = _spy_net
    srv.filters_payload = _spy_flt
    srv.panel_access_payload = _spy_pa
    srv.bridge_data = _spy_bd
    try:
        # 1) Repeat GETs hit cache (builder called ONCE per endpoint)
        for _ in range(5):
            st_a, b_a, _ = get_http("/api/overview", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "en"})
            st_b, b_b, _ = get_http("/api/network", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "en"})
            st_c, b_c, _ = get_http("/api/filters", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "en"})
            st_d, b_d, _ = get_http("/api/panel/access", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "en"})
            st_e, b_e, _ = get_http("/api/backups", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "en"})
            assert st_a == st_b == st_c == st_d == st_e == 200
        hits_ok = all(v == 1 for v in counts.values())

        # 2) Language isolation: RU does not reuse EN cache
        _, b_ru, _ = get_http("/api/overview", headers={"X-GoDNS-Lang": "ru"})
        _, b_en, _ = get_http("/api/overview", headers={"X-GoDNS-Lang": "en"})
        lang_ok = (
            counts["overview"] == 2
            and json.loads(b_ru)["data"]["policy_label"] == "По кругу"
            and json.loads(b_en)["data"]["policy_label"] == "Round-robin"
        )

        # 3) POST mutation bumps mutation_gen immediately BEFORE returning -> zero stale reads
        gen_before = srv.api_mutation_gen()
        st_p, _, _ = post_http("/api/filters/settings", {"enabled": True, "action": "nxdomain"})
        gen_after = srv.api_mutation_gen()
        _, _, _ = get_http("/api/filters", headers={"X-GoDNS-Lang": "en"})
        post_bust_ok = (st_p == 200 and gen_after > gen_before and counts["filters"] == 2)

        # 4) External file edit (config.json / custom.rules / users.json) busts cache via mtime/ino sig
        (w14 / "etc" / "filters" / "custom.rules").write_text("||ads.test^\n||tracker.test^\n", encoding="utf-8")
        _, b_f2, _ = get_http("/api/filters", headers={"X-GoDNS-Lang": "en"})
        mtime_flt_ok = (counts["filters"] == 3 and "tracker.test" in json.loads(b_f2)["data"]["custom_rules"])

        (w14 / "etc" / "users.json").write_text(json.dumps({
            "users": [
                {"id": "u_aabbccdd", "name": "Alice", "slug": "alice", "path": "alice1234567", "enabled": True, "filter_mode": "global"},
                {"id": "u_11223344", "name": "Bob", "slug": "bob", "path": "bob123456789", "enabled": True, "filter_mode": "global"},
            ]
        }), encoding="utf-8")
        _, b_ov2, _ = get_http("/api/overview", headers={"X-GoDNS-Lang": "en"})
        mtime_usr_ok = (counts["overview"] == 3 and json.loads(b_ov2)["data"]["users_summary"]["total"] == 2)

        # 5) Race guard: mutation occurring mid-builder prevents stale response from poisoning cache
        srv.bump_api_mutation_gen()
        race_calls = [0]

        def _racy_builder():
            race_calls[0] += 1
            if race_calls[0] == 1:
                srv.bump_api_mutation_gen()
                return {"ver": "stale-inflight"}
            return {"ver": "fresh-post-mutation"}

        raw_r1, _ = srv._api_get_cached_bytes("overview", _racy_builder)
        raw_r2, _ = srv._api_get_cached_bytes("overview", _racy_builder)
        race_ok = (
            json.loads(raw_r1)["data"]["ver"] == "stale-inflight"
            and json.loads(raw_r2)["data"]["ver"] == "fresh-post-mutation"
            and race_calls[0] == 2
        )

        # 6) TTL expiry refreshes cleanly
        srv.bump_api_mutation_gen()
        ttl_calls = [0]

        def _ttl_builder():
            ttl_calls[0] += 1
            return {"n": ttl_calls[0]}

        raw_t1, _ = srv._api_get_cached_bytes("network", _ttl_builder, ttl=0.05)
        raw_t2, _ = srv._api_get_cached_bytes("network", _ttl_builder, ttl=0.05)
        time.sleep(0.08)
        raw_t3, _ = srv._api_get_cached_bytes("network", _ttl_builder, ttl=0.05)
        ttl_ok = (
            json.loads(raw_t1)["data"]["n"] == 1
            and json.loads(raw_t2)["data"]["n"] == 1
            and json.loads(raw_t3)["data"]["n"] == 2
        )

        check(
            "W1314-02: GET API cache hits 5x/endpoint, isolates RU/EN, busts on POST/mtime, guards in-flight race & expires on TTL",
            hits_ok and lang_ok and post_bust_ok and mtime_flt_ok and mtime_usr_ok and race_ok and ttl_ok,
            (counts, hits_ok, lang_ok, post_bust_ok, mtime_flt_ok, mtime_usr_ok, race_ok, ttl_ok),
        )
    finally:
        srv.overview_payload = orig_ov
        srv.network_payload = orig_net
        srv.filters_payload = orig_flt
        srv.panel_access_payload = orig_pa
        srv.bridge_data = orig_bd

    # ── W1314-03: Login stacked mobile brand (#528 N1) & sys.modules registration (#528 m1) ─
    lg_ru_html = srv.render_login_page("ru", srv._load_lang_file("ru")).decode("utf-8")
    lg_en_html = srv.render_login_page("en", srv._load_lang_file("en")).decode("utf-8")
    login_brand_ok = (
        '<div class="brand-txt">' in lg_ru_html
        and "<h1>goDNS pro</h1>" in lg_ru_html
        and '<span class="brand-sub" data-i18n="panel">' in lg_ru_html
        and "@media (max-width:420px)" in lg_ru_html
        and ".ttl-pill:focus-visible" in lg_ru_html
        and "goDNS pro <span>·" not in lg_ru_html
        and "Panel" in lg_en_html
    )
    sa_mod = srv._setup_api()
    qd_mod = srv._querydb_mod()
    sc_mod = srv._sni_catalog_mod()
    sp_mod = srv._sni_proxy_mod()
    sys_mods_ok = (
        sys.modules.get("godns_setup_api") is sa_mod
        and sys.modules.get("godns_querydb") is qd_mod
        and sys.modules.get("godns_sni_catalog") is sc_mod
        and sys.modules.get("godns_sni_proxy") is sp_mod
    )
    check(
        "W1314-03: Login brand stacks subtitle cleanly (#528 N1) & dynamic module loaders register sys.modules (#528 m1)",
        login_brand_ok and sys_mods_ok,
        (login_brand_ok, sys_mods_ok),
    )

    # ── W1314-04: window.__GODNS_LANG_VER__ manifest + immutable ?v= lang/*.json caching (#531 #6) ─
    st_i0, raw_i0, _ = get_http("/")
    html_i0 = raw_i0.decode("utf-8")
    m_lv = re.search(r"window\.__GODNS_LANG_VER__=(\{[^;]+\});", html_i0)
    lvers0 = json.loads(m_lv.group(1)) if m_lv else {}
    en_ver0 = lvers0.get("en", "")
    ru_ver0 = lvers0.get("ru", "")
    st_len, raw_len, h_len = get_http(f"/lang/en.json?v={en_ver0}", headers={"Accept-Encoding": "gzip"})
    h_len_l = {k.lower(): v for k, v in h_len.items()}
    en_lang_p = static_dir / "lang" / "en.json"
    en_lang_orig = en_lang_p.read_bytes()
    try:
        en_lang_p.write_bytes(en_lang_orig + b"\n")
        st_i1, raw_i1, _ = get_http("/")
        m_lv1 = re.search(r"window\.__GODNS_LANG_VER__=(\{[^;]+\});", raw_i1.decode("utf-8"))
        en_ver1 = (json.loads(m_lv1.group(1)) if m_lv1 else {}).get("en", "")
    finally:
        en_lang_p.write_bytes(en_lang_orig)
    check(
        "W1314-04: index.html exposes __GODNS_LANG_VER__, serves immutable gzipped lang/*.json?v= & busts immediately on edit",
        st_i0 == 200 and st_i1 == 200 and len(en_ver0) == 12 and len(ru_ver0) == 12
        and st_len == 200 and "immutable" in h_len_l.get("cache-control", "")
        and "max-age=86400" in h_len_l.get("cache-control", "")
        and bool(h_len_l.get("etag"))
        and bool(en_ver1) and en_ver1 != en_ver0,
        (en_ver0, ru_ver0, en_ver1, st_len, h_len_l.get("cache-control"), h_len_l.get("etag")),
    )

    # ── W1314-05: Cockpit, /api/users, /api/sni/status, /api/logs/queries caches + pre-encoded SSE pulse frame ─
    srv.bump_api_mutation_gen()
    qdb = srv.query_db()
    now_ms = int(time.time() * 1000)
    qdb.ingest_datagram("v1\tups\t_admin\t100.64.12.10\tDoH\tw14-init.example.org\t1\t0\t60\t5000\tcloudflare\t0\t0\t", ts_ms=now_ms - 2000)
    qdb.flush()

    w2_counts = {"users": 0, "cockpit": 0, "sni": 0, "qlogs": 0}
    orig_up = srv.users_payload
    orig_ck = srv.users_cockpit_payload
    orig_sn = srv.sni_status_payload
    orig_ql = qdb.query_logs

    def _spy_up(*a, **kw):
        w2_counts["users"] += 1
        return orig_up(*a, **kw)

    def _spy_ck(*a, **kw):
        w2_counts["cockpit"] += 1
        return orig_ck(*a, **kw)

    def _spy_sn(*a, **kw):
        w2_counts["sni"] += 1
        return orig_sn(*a, **kw)

    def _spy_ql(*a, **kw):
        w2_counts["qlogs"] += 1
        return orig_ql(*a, **kw)

    srv.users_payload = _spy_up
    srv.users_cockpit_payload = _spy_ck
    srv.sni_status_payload = _spy_sn
    qdb.query_logs = _spy_ql
    try:
        for _ in range(5):
            assert get_http("/api/users", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "ru"})[0] == 200
            assert get_http("/api/users/cockpit?user=_admin_all&window=24h&limit=40", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "ru"})[0] == 200
            assert get_http("/api/sni/status", headers={"Accept-Encoding": "gzip", "X-GoDNS-Lang": "ru"})[0] == 200
            assert get_http("/api/logs/queries?user=_admin_all&window=live&limit=40", headers={"Accept-Encoding": "gzip"})[0] == 200
        # users_cockpit calls users_payload internally -> users runs twice (1x /api/users + 1x /api/users/cockpit)
        # qdb.query_logs runs twice (1x /api/users/cockpit + 1x /api/logs/queries)
        w2_hits_ok = (w2_counts == {"users": 2, "cockpit": 1, "sni": 1, "qlogs": 2})

        # Ingesting a new query increments qdb.bus.seq/_write_gen -> busts cockpit + logs/queries immediately
        qdb.ingest_datagram("v1\tups\t_admin\t100.64.12.10\tDoH\tw14-fresh.example.org\t1\t0\t60\t5000\tcloudflare\t0\t0\t", ts_ms=now_ms - 500)
        _, b_ql2, _ = get_http("/api/logs/queries?user=_admin_all&window=live&limit=40")
        ql_doms2 = [it["domain"] for it in json.loads(b_ql2)["data"]["items"]]
        _, b_ck2, _ = get_http("/api/users/cockpit?user=_admin_all&window=24h&limit=40")
        ck_doms2 = [it["domain"] for it in json.loads(b_ck2)["data"]["queries"]]
        qdb_bust_ok = ("w14-fresh.example.org" in ql_doms2 and "w14-fresh.example.org" in ck_doms2 and w2_counts["cockpit"] == 2)

        # Pre-encoded SSE pulse frame cache: 0 extra json.dumps calls on repeat hits
        srv.invalidate_pulse_cache()
        orig_jd = srv.json.dumps
        jd_n = [0]

        def _spy_jd(*a, **kw):
            jd_n[0] += 1
            return orig_jd(*a, **kw)

        srv.json.dumps = _spy_jd
        try:
            f1, _a1 = srv._build_live_pulse_frame(qdb)
            jd_after_first = jd_n[0]
            f2, _a2 = srv._build_live_pulse_frame(qdb)
            jd_after_second = jd_n[0]
        finally:
            srv.json.dumps = orig_jd
        pulse_frame_ok = (
            f1.startswith(b"event: pulse\ndata: ") and f1.endswith(b"\n\n")
            and f1 == f2 and jd_after_first >= 1 and jd_after_second == jd_after_first
        )

        check(
            "W1314-05: /api/users, cockpit, sni/status & logs/queries cache hits, instant QueryDB seq bust & 0-reserialize SSE pulse frame",
            w2_hits_ok and qdb_bust_ok and pulse_frame_ok,
            (w2_counts, w2_hits_ok, qdb_bust_ok, pulse_frame_ok, jd_after_first, jd_after_second),
        )
    finally:
        srv.users_payload = orig_up
        srv.users_cockpit_payload = orig_ck
        srv.sni_status_payload = orig_sn
        qdb.query_logs = orig_ql

    # ── W1314-06: setup_api cert-scan dedup cache & sanitized localized errors (zero tracebacks) ─
    sa = srv._setup_api()
    sa.invalidate_setup_scan_cache()
    scan_calls = [0]
    orig_bd2 = srv.bridge_data

    def _spy_scan(action, *a, **kw):
        if action == "setup_scan_certs":
            scan_calls[0] += 1
            return 0, json.dumps({"certs": [{"domain": "dns.example.org", "cert_path": "/etc/le/fullchain.pem", "source": "Let's Encrypt"}]})
        return orig_bd2(action, *a, **kw)

    srv.bridge_data = _spy_scan
    os.environ["GODNS_SETUP_DNS_FIXTURE"] = json.dumps({"dns.example.org": {"a": ["198.51.100.10"], "aaaa": []}})
    try:
        sc1 = sa._setup_scan_certs_cached(srv)
        dns_res = sa.check_domain_dns(srv, "dns.example.org")
        calls_shared = scan_calls[0]
        srv.bump_api_mutation_gen()
        sc2 = sa._setup_scan_certs_cached(srv)
        calls_after_bump = scan_calls[0]
    finally:
        srv.bridge_data = orig_bd2
        os.environ.pop("GODNS_SETUP_DNS_FIXTURE", None)

    san_tb = sa._sanitize_setup_error(RuntimeError('Traceback (most recent call last):\n  File "/opt/godns/x.py", line 9'), lang="en")
    san_os = sa._sanitize_setup_error(PermissionError("[Errno 13] Permission denied: '/etc/godns/sni-config.json'"), lang="ru")
    san_ok = (
        "Traceback" not in san_tb and "/opt/godns" not in san_tb
        and "/etc/godns" not in san_os and "PermissionError" not in san_os and "ошибка" in san_os.lower()
    )
    check(
        "W1314-06: setup_api shares 15s cert-scan cache across /certs & dns-check, busts on mutation & sanitizes errors",
        calls_shared == 1 and calls_after_bump == 2
        and bool(dns_res.get("existing_cert")) and len(sc1.get("certs") or []) == 1 and len(sc2.get("certs") or []) == 1
        and san_ok,
        (calls_shared, calls_after_bump, dns_res.get("existing_cert"), san_tb, san_os),
    )

    # ── W1314-07: /api/logs/queries & /api/logs/export domain= filter, subkey cache isolation & VERSION_FALLBACK ─
    w3_now = int(time.time() * 1000)
    qdb.ingest_datagram("v1\tups\t_admin\t100.64.99.1\tDoH\tw3dom.example.org\t1\t0\t60\t4200\tcloudflare\t0\t0\t", ts_ms=w3_now - 900)
    qdb.ingest_datagram("v1\tups\t_admin\t100.64.99.1\tDoH\tsub.w3dom.example.org\t1\t0\t60\t4300\tcloudflare\t0\t0\t", ts_ms=w3_now - 800)
    qdb.ingest_datagram("v1\tups\t_admin\t100.64.99.1\tDoH\tother-w3dom.test\t1\t0\t60\t4400\tcloudflare\t0\t0\t", ts_ms=w3_now - 700)
    qdb.flush()
    srv.bump_api_mutation_gen()

    dom_ql_calls = []
    orig_ql_w3 = qdb.query_logs

    def _spy_ql_w3(*a, **kw):
        dom_ql_calls.append(kw.get("domain", ""))
        return orig_ql_w3(*a, **kw)

    qdb.query_logs = _spy_ql_w3
    try:
        st_de, b_de, _ = get_http("/api/logs/queries?window=live&limit=50&domain=%3Dw3dom.example.org")
        st_dw, b_dw, _ = get_http("/api/logs/queries?window=live&limit=50&domain=*.w3dom.example.org")
        st_ds, b_ds, _ = get_http("/api/logs/queries?window=live&limit=50&domain=other-w3dom.test")
        st_dn, b_dn, _ = get_http("/api/logs/queries?window=live&limit=50&domain=%3Dnonexistent-w3dom.invalid")
        st_di, b_di, _ = get_http("/api/logs/queries?window=live&limit=50&domain=100.64.99.1")
        # Repeat cached calls must hit _API_GET_CACHE without re-invoking query_logs or colliding
        st_de2, b_de2, _ = get_http("/api/logs/queries?window=live&limit=50&domain=%3Dw3dom.example.org")
        st_dw2, b_dw2, _ = get_http("/api/logs/queries?window=live&limit=50&domain=*.w3dom.example.org")
    finally:
        qdb.query_logs = orig_ql_w3

    doms_exact = [it["domain"] for it in json.loads(b_de)["data"]["items"]]
    doms_exact2 = [it["domain"] for it in json.loads(b_de2)["data"]["items"]]
    doms_wild = {it["domain"] for it in json.loads(b_dw)["data"]["items"]}
    doms_wild2 = {it["domain"] for it in json.loads(b_dw2)["data"]["items"]}
    doms_sub = [it["domain"] for it in json.loads(b_ds)["data"]["items"]]
    doms_none = [it["domain"] for it in json.loads(b_dn)["data"]["items"]]
    doms_ipneg = [it["domain"] for it in json.loads(b_di)["data"]["items"]]

    st_ec, b_ec, _ = get_http("/api/logs/export?format=csv&window=live&domain=*.w3dom.example.org")
    st_ej, b_ej, _ = get_http("/api/logs/export?format=json&window=live&domain=%3Dw3dom.example.org")
    st_en, b_en, _ = get_http("/api/logs/export?format=json&window=live&domain=%3Dnonexistent-w3dom.invalid")
    csv_txt = b_ec.decode("utf-8")
    exp_json_exact = [it["domain"] for it in json.loads(b_ej)]
    exp_json_none = json.loads(b_en)

    dom_queries_ok = (
        st_de == st_dw == st_ds == st_dn == st_di == st_de2 == st_dw2 == 200
        and doms_exact == ["w3dom.example.org"] and doms_exact2 == ["w3dom.example.org"]
        and doms_wild == {"w3dom.example.org", "sub.w3dom.example.org"} and doms_wild2 == doms_wild
        and doms_sub == ["other-w3dom.test"]
        and doms_none == [] and doms_ipneg == []
        and dom_ql_calls == ["=w3dom.example.org", "*.w3dom.example.org", "other-w3dom.test", "=nonexistent-w3dom.invalid", "100.64.99.1"]
    )
    dom_export_ok = (
        st_ec == st_ej == st_en == 200
        and "w3dom.example.org" in csv_txt and "sub.w3dom.example.org" in csv_txt
        and "other-w3dom.test" not in csv_txt and "w14-init.example.org" not in csv_txt
        and exp_json_exact == ["w3dom.example.org"]
        and exp_json_none == []
    )
    m_gv = re.search(r'^GODNS_VERSION="([^"]+)"', (repo_root / "lib" / "common.sh").read_text(encoding="utf-8"), re.M)
    common_ver = m_gv.group(1) if m_gv else ""
    ver_ok = (
        bool(common_ver)
        and srv.VERSION_FALLBACK == common_ver
        and tuple(int(x) for x in srv.VERSION_FALLBACK.split(".")) >= (1, 3, 15)
    )
    check(
        "W1314-07: /api/logs/queries & /api/logs/export wire domain= exact/wildcard/negative filters, isolate cache subkey & VERSION_FALLBACK==GODNS_VERSION>=1.3.15",
        dom_queries_ok and dom_export_ok and ver_ok,
        (dom_queries_ok, dom_export_ok, ver_ok, dom_ql_calls, doms_exact, doms_wild, exp_json_exact, srv.VERSION_FALLBACK, common_ver),
    )

    # ── W1314-08: Login light-theme OKLCH accents match appearance.js WCAG AA palette (#547 W2-m1) ─
    app_js = (static_dir / "appearance.js").read_text(encoding="utf-8")
    m_fg_l = re.search(r"const\s+FG_LIGHT\s*=\s*'([^']+)'", app_js)
    fg_light = m_fg_l.group(1) if m_fg_l else ""
    m_acc_fn = re.search(r"export function accentsFor\(th,\s*hue\)\s*\{.*?if\s*\(th\s*===\s*'dark'\)\s*\{.*?\}\s*return\s*\{(.*?)\};", app_js, re.S)
    light_block = m_acc_fn.group(1) if m_acc_fn else ""
    app_light_named = dict(re.findall(r"(\w+):\s*\['(oklch\([^']+\))',\s*FG_LIGHT\]", light_block))
    m_app_cust = re.search(r"custom:\s*\[`(oklch\([^`]+\))`,\s*FG_LIGHT\]", light_block)
    app_cust_tpl = m_app_cust.group(1) if m_app_cust else ""

    m_al = re.search(r"var\s+AL=\{([^;]+)\};", srv.LOGIN_PAGE_HTML)
    al_str = m_al.group(1) if m_al else ""
    al_named = dict(re.findall(r"(\w+):\['(oklch\([^']+\))',W\]", al_str))
    m_al_cust = re.search(r"custom:\['(oklch\([^']+)'\+h\+'\)'\s*,W\]", al_str)

    py_light_ok = (
        bool(fg_light) and len(app_light_named) == 8
        and set(app_light_named.keys()) == {"dns", "ga", "blue", "sky", "lavender", "mint", "coral", "graphite"}
        and all(srv._LOGIN_ACCENTS["light"].get(k) == (v, fg_light) for k, v in app_light_named.items())
    )
    al_inline_ok = (
        al_named == app_light_named
        and bool(m_al_cust) and app_cust_tpl == f"{m_al_cust.group(1)}${{hue}})"
    )

    orig_ap_get = srv.appearance_get
    try:
        srv.appearance_get = lambda: {"theme": "light", "accent": "custom", "hue": 145, "tint": "neutral", "btn": "pill", "cards": "shadow", "radius": 10}
        lg_cust = srv.render_login_page("en", srv._load_lang_file("en")).decode("utf-8")
        srv.appearance_get = lambda: {"theme": "light", "accent": "sky", "hue": 205, "tint": "neutral", "btn": "pill", "cards": "shadow", "radius": 10}
        lg_sky = srv.render_login_page("en", srv._load_lang_file("en")).decode("utf-8")
        srv.appearance_get = lambda: {"theme": "light", "accent": "mint", "hue": 205, "tint": "neutral", "btn": "pill", "cards": "shadow", "radius": 10}
        lg_mint = srv.render_login_page("en", srv._load_lang_file("en")).decode("utf-8")
    finally:
        srv.appearance_get = orig_ap_get

    render_acc_ok = (
        f"--accent:{app_cust_tpl.replace('${hue}', '145')};" in lg_cust
        and f"--accent-fg:{fg_light};" in lg_cust
        and f"--accent:{app_light_named.get('sky', '')};" in lg_sky
        and f"--accent-fg:{fg_light};" in lg_sky
        and f"--accent:{app_light_named.get('mint', '')};" in lg_mint
        and f"--accent-fg:{fg_light};" in lg_mint
    )
    check(
        "W1314-08: Login _LOGIN_ACCENTS[light], inline AL & render_login_page custom/sky/mint match appearance.js WCAG AA light tokens",
        py_light_ok and al_inline_ok and render_acc_ok,
        (py_light_ok, al_inline_ok, render_acc_ok, app_light_named, al_named, app_cust_tpl),
    )
finally:
    httpd.shutdown()
    httpd.server_close()

if failures:
    print("W1314 SUMMARY: %d failure(s): %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
sys.exit(0)
PYW1314
then
    ok "v1.3.14 Wave 1+2+3: zero-waterfall ES modules, Login UX/WCAG AA, domain= filtering, caches & setup_api passed"
else
    bad "v1.3.14 Wave 1+2+3 checks failed (see details above)"
fi

echo ""
if [ "$fail" -eq 0 ]; then
    echo "  ✓ test_webui.sh: всё зелёное"
    exit 0
fi
echo "  ✗ test_webui.sh: провалов: $fail"
exit 1
