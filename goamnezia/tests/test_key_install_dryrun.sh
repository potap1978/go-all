#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════════
# goAmnezia pro — установка по ключу goInstaller (ТЗ установки выходного узла, К7.2–К14; lib/keyinstall.sh,
# lib/keytask.py) без Docker и без сети (GOAMNEZIA_DRY_RUN=1). Вызов — как у goInstaller (К7.2): каталог пакета
# собирается из gopack.sha256 (ровно компонент К5.3), задание — в stdin загрузчика:
#   GOAMNEZIA_LOCAL_TREE=<пакет> GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=<язык> bash <пакет>/bootstrap.sh \
#       --action=key-install --json <задание
#   откат — /usr/local/bin/goamnezia (здесь — ссылка в GOAMNEZIA_BIN_DIR) --action=key-rollback --json <задание
#
# Запуск: ${BASH5:-/opt/homebrew/bin/bash} tests/test_key_install_dryrun.sh
# Нужны: bash ≥ 5, jq, python3, openssl.
#
# Сценарии — каждый на своём чистом стенде:
#   A. V1 (задание product_tasks[0] векторов К15, версия — текущая): rc 0, одна строка К9.1, поля и их порядок,
#      ключ с Endpoint на addr4, секретов нет в stderr, журналах и отметке, реестр портов = ports ответа,
#      status --json: installed true, mode lite; GitHub и сеть не вызывались (подставные curl, wget, git);
#   B. повтор того же задания (К14.1): replayed true, changed false, контейнеры не перезапускаются, те же ключи;
#   C. откат: чужой iid — E_IID_CONFLICT, ничего не тронуто; свой — rc 0, стенд как до установки; второй — «нечего»;
#   D. V2 (goamnezia, семейство 6): Endpoint = [IPv6]:порт, host без скобок, оба профиля в ports и в реестре;
#   E. отказы до изменений — после каждого стенд байт в байт прежний, каталог замков не остаётся:
#      E_PORT_BUSY (V5, слушатель openvpn), E_PORT_BUSY по реестру (holder = owner записи — ответ заказчика 9),
#      E_PRODUCT_PRESENT (config.json и контейнер приложения Amnezia), E_TERMS_REQUIRED, contract 2 —
#      E_CONTRACT_VERSION, неизвестное поле продукта — E_KEY_FIELD_UNKNOWN, битый stdin — E_KEY_FORMAT payload
#      (ответ заказчика 2; и у отката), лишний аргумент — E_USAGE, режим pro и awg1 с чужой линией — E_UNSUPPORTED;
#   F. сбой установки: пакет без файла (шаг files) и без каталога образов (шаг профиля) — E_INSTALL_FAILED rc 4,
#      step по ^[a-z0-9:_-]{1,32}$, стенд как до установки; W_LEFT — все поставленные пакеты строками pkg:<имя>,
#      changed true; все значения GK_STEP в lib/keyinstall.sh — по тому же выражению;
#   H. установка, остановленная на шаге (GOAMNEZIA_KEY_TEST_HOLD, только сухой прогон): вторая, пока первая идёт, —
#      E_BUSY, первая не тронута, снимок пакетов «до» уже рядом с отметкой (0600); kill -9 на шаге files — тот же
#      key-install (и с новым iid) снимает брошенное и ставит заново, rc 0; kill -9 после keys — E_ROLLBACK_PENDING,
#      откат снимает и рабочий каталог с ключами; откат не трогает amnezia-awg1 не своей установки; помеха при
#      снятии — rc 5, changed true, отметка остаётся, после помехи откат или тот же key-install доводят дело;
#      таймеры и службы снимаются до профилей. Откат везде — через ссылку, которую поставила установка;
#   G. gopack: gopack.json, gopack.sha256 и тексты условий свежие (tools/gopack.py --check), суммы сходятся с файлами,
#      templates_catalog.json — в компоненте.
# Что из V3–V8 векторов относится к продукту: V3 (неизвестное поле) — в E; V5 — в E; V4, V6, V7, V8 — отказы
# goInstaller до продукта (версия ключа, контрольная сумма, срок метки, память): заданий продукту в них нет.
# ══════════════════════════════════════════════════════════════════════════════
set -uo pipefail
# Локаль — как в run_static.sh (TEST-FLAKE-11): запуск этого файла напрямую на macOS с пустыми LANG/LC_ALL ронял
# bs_width загрузчика (local LC_ALL=C в $(…)) с SIGSEGV в CoreFoundation — установка вставала на шаге files, rc 4.
# На Linux и при заданной локали — ничего.
if [ -z "${LC_ALL:-}${LANG:-}" ] && [ "$(uname -s 2>/dev/null)" = Darwin ]; then
    export LANG=C.UTF-8
fi

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
BASH5="${BASH5:-$BASH}"
TMP=$(mktemp -d "${TMPDIR:-/tmp}/goamnezia-key.XXXXXX") || exit 2
DONE=""
OUT="$TMP/stdout.log"
ERR="$TMP/stderr.log"
trap 'if [ -z "$DONE" ]; then printf "\n!! аварийный выход, последний stderr:\n"; tail -n 20 "$ERR" 2>/dev/null; fi; rm -rf "$TMP"' EXIT

export GOAMNEZIA_DRY_RUN=1
export GOAMNEZIA_EDGE_IPS_STUB=""
unset DOCKER_HOST DOCKER_CONTEXT GOAMNEZIA_SERVER_IP GOAMNEZIA_REF GOAMNEZIA_PAT GOAMNEZIA_EXPECT_VERSION
unset GOAMNEZIA_BOOTSTRAP_CHECK GOAMNEZIA_BS_LAYOUT_ONLY GOAMNEZIA_ACTIONS_JSON GOAMNEZIA_OWN_IPS6_STUB
# systemctl машины прогону не нужен (как в test_actions_dryrun.sh). curl, wget и git — подставные: пишут вызов в
# net.log и отказывают — установка по ключу не ходит ни в GitHub, ни в сеть (К7.2: код только из каталога пакета).
HOSTBIN="$TMP/hostbin"; mkdir -p "$HOSTBIN"
NETLOG="$TMP/net.log"; : >"$NETLOG"
printf '#!/bin/sh\nexit 1\n' >"$HOSTBIN/systemctl"
# «curl --version» — проверка зависимостей (lib/deps.sh), в сеть не ходит: отвечаем как установленный curl.
for t in curl wget git; do
    printf '#!/bin/sh\nprintf "%%s %%s\\n" "%s" "$*" >>"%s"\n[ "$*" = --version ] && { echo "%s 8.5.0"; exit 0; }\nexit 1\n' \
        "$t" "$NETLOG" "$t" >"$HOSTBIN/$t"
done
# jq — настоящий, но каждый вызов пишет свои аргументы в jq.log: значения-секреты (HeaderProtectionKey, пароль
# панели) не должны попадать в argv (виден любому пользователю машины в /proc/*/cmdline; HPK-ARGV-01).
REALJQ=$(command -v jq) || { echo "нужен jq"; exit 2; }
JQLOG="$TMP/jq.log"; : >"$JQLOG"
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >>"%s"\nexec "%s" "$@"\n' "$JQLOG" "$REALJQ" >"$HOSTBIN/jq"
chmod +x "$HOSTBIN"/*
export PATH="$HOSTBIN:$PATH"

VER=$(sed -n 's/^GOAMNEZIA_VERSION="\([^"]*\)".*/\1/p' "$ROOT/lib/common.sh" | head -n 1)
STEP_RE='^[a-z0-9:_-]{1,32}$'
K91='["contract","iid","id","status","code","message","detail","changed","replayed","version","ref","mode","domain","ports","exits","access","warnings"]'

pass=0; fail=0; rc=0; last=""; nlines=0
ok()   { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
bad()  { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; [ -n "${2:-}" ] && printf '      %s\n' "$2" | head -c 900; return 0; }
check() { if ( eval "$2" ) >/dev/null 2>&1; then ok "$1"; else bad "$1" "${3:-}"; fi; }
section() { printf '\n── %s\n' "$1"; }
jget() { jq -r "$1" <<<"$last" 2>/dev/null; }
errs() { grep -v -e "^DRY: " -e "^[[:space:]]*$" "$ERR" 2>/dev/null | tail -n 6 | tr "\n" " " | head -c 600; }

# ── Пакет goInstaller: ровно файлы gopack.sha256 (К5.3), как их распакует узел ────────────────────────────────
# mkpkg <каталог> — копия компонента; без неё тест проверял бы рабочую копию, а не то, что уедет на ноду. Сам список
# gopack.sha256 в дереве пакета тоже есть (goInstaller сверяет по нему дерево) — его загрузчик кладёт рядом (Н-73).
mkpkg() {
    local dst="$1" rel
    mkdir -p "$dst"
    while read -r _ rel; do
        [ -n "$rel" ] || continue
        mkdir -p "$dst/$(dirname "$rel")"
        cp -p "$ROOT/$rel" "$dst/$rel" || return 1
    done <"$ROOT/gopack.sha256"
    cp -p "$ROOT/gopack.sha256" "$dst/gopack.sha256"
}
PKG="$TMP/pkg/goamnezia"
mkpkg "$PKG" || { echo "не собран пакет из gopack.sha256"; exit 2; }

# ── Стенд ────────────────────────────────────────────────────────────────────
# stand <имя> — чистая нода: всё продукта — во временном каталоге. Каталоги продукта, замков, ссылок и реестра не
# заводим: их появление после отказа и есть «след».
stand() {
    S="$TMP/$1"
    # bin — как /usr/local/bin: на ноде он есть всегда.
    mkdir -p "$S"/{shm,build,upstream,systemd,nginx,site,fx,bin}
    cp -R "$ROOT/lib/upstream/." "$S/upstream/"
    export GOAMNEZIA_DIR="$S/goamnezia" GOAMNEZIA_LOCK_DIR="$S/run" GOAMNEZIA_LOG_FILE="$S/goamnezia.log"
    export GOAMNEZIA_AUDIT_LOG="$S/audit.log" GOAMNEZIA_NOTIFY_DIR="$S/run/notify" GOAMNEZIA_BUILD_ROOT="$S/build"
    export UPSTREAM_DIR="$S/upstream" GOAMNEZIA_DOCKER_SOCK="$S/nosuch.sock" GOAMNEZIA_SECRET_TMPDIR="$S/shm"
    export BOT_DIR="$S/bot" ADMIN_DIR="$S/admin" MCP_DIR="$S/mcp"
    export NGINX_SITE_CONF="$S/nginx/sites-available/goamnezia" NGINX_SITE_LINK="$S/nginx/sites-enabled/goamnezia"
    export GOAMNEZIA_NGINX_DIR="$S/nginx" GOAMNEZIA_SITE_ROOT="$S/site" GOAMNEZIA_SYSTEMD_DIR="$S/systemd"
    export GOAMNEZIA_BIN_DIR="$S/bin" GOAMNEZIA_PORTS_DIR="$S/ports"
    unset GOAMNEZIA_SS_FIXTURE_TCP GOAMNEZIA_SS_FIXTURE_UDP GOAMNEZIA_SS_FIXTURE GOAMNEZIA_DOCKER_PS_FIXTURE
    unset GOAMNEZIA_CONTAINER_FS_DIR GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW
    unset GOAMNEZIA_DOCKER_IMAGES_FIXTURE GOAMNEZIA_DOCKER_IMAGES_FIXTURE_NOW GOAMNEZIA_KEY_STATE_DIR
    unset GOAMNEZIA_JOURNALD_DIR GOAMNEZIA_LE_DIR GOAMNEZIA_ACME_ROOT GOAMNEZIA_PROC_ROOT GOAMNEZIA_DRY_CERTBOT
    unset GOAMNEZIA_LE_LOG_DIR GOAMNEZIA_LE_WORK_DIR
    # UDP- и TCP-порты ноды: ничего не слушает (без фикстуры ss стенд спросил бы ss машины).
    printf 'State  Recv-Q Send-Q Local Address:Port  Peer Address:Port Process\n' >"$S/fx/ss_udp"
    cp "$S/fx/ss_udp" "$S/fx/ss_tcp"
    export GOAMNEZIA_SS_FIXTURE_UDP="$S/fx/ss_udp" GOAMNEZIA_SS_FIXTURE_TCP="$S/fx/ss_tcp"
}

# snap — состояние стенда: путь, вид, права и сумма каждого файла (каталог фикстур не считаем).
snap() {
    python3 -I - "$S" <<'PY'
import hashlib, os, stat, sys
root = sys.argv[1]
for d, dirs, files in os.walk(root):
    dirs.sort()
    rel = os.path.relpath(d, root)
    if rel == "fx" or rel.startswith("fx" + os.sep):
        continue
    print("D", rel, oct(os.stat(d).st_mode & 0o7777))
    for f in sorted(files):
        p = os.path.join(d, f)
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            print("L", os.path.join(rel, f), os.readlink(p))
        else:
            print("F", os.path.join(rel, f), oct(st.st_mode & 0o7777), hashlib.sha256(open(p, "rb").read()).hexdigest())
PY
}
# same <что> <снимок> — стенд совпал со снимком; нет — первые строки разницы.
same() {
    if diff <(printf '%s\n' "$2") <(snap) >"$TMP/snap.diff" 2>&1; then ok "$1"
    else bad "$1" "$(head -n 8 "$TMP/snap.diff" | tr '\n' ' ' | head -c 700)"; fi
}

# key <install|rollback> <файл задания> [язык] — вызов К7.2; last — последняя строка stdout, rc — код выхода.
key() {
    local act="$1" task="$2" lang="${3:-ru}"
    if [ "$act" = install ]; then
        # KPKG — другой пакет (раздел I: с компонентом site-template и подставными функциями шаблонов).
        GOAMNEZIA_LOCAL_TREE="${KPKG:-$PKG}" GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG="$lang" \
            "$BASH5" "${KPKG:-$PKG}/bootstrap.sh" --action=key-install --json <"$task" >"$OUT" 2>"$ERR"; rc=$?
    else
        "$BASH5" "$GOAMNEZIA_BIN_DIR/goamnezia" --action=key-rollback --json <"$task" >"$OUT" 2>"$ERR"; rc=$?
    fi
    last=$(tail -n 1 "$OUT")
    nlines=$(wc -l <"$OUT" | tr -d ' ')
    return 0
}
# key_rb_pkg <файл задания> — откат, когда ссылки нет (отказ установки): тот же install.sh из пакета.
key_rb_pkg() {
    "$BASH5" "$PKG/install.sh" --action=key-rollback --json <"$1" >"$OUT" 2>"$ERR"; rc=$?
    last=$(tail -n 1 "$OUT"); nlines=$(wc -l <"$OUT" | tr -d ' ')
}
# answer <что> <rc> <status> <code> [detail JSON] — одна строка К9.1: поля по порядку, код, rc и detail.
answer() {
    local what="$1" want_rc="$2" status="$3" code="$4" detail="${5:-}"
    if [ "$nlines" = 1 ] && [ "$rc" = "$want_rc" ] \
       && jq -e --argjson k "$K91" --arg s "$status" --arg c "$code" \
            'keys_unsorted == $k and .status == $s and .code == $c and (.message | type == "string" and length > 0)' \
            <<<"$last" >/dev/null 2>&1 \
       && { [ -z "$detail" ] || jq -e --argjson d "$detail" '.detail == $d' <<<"$last" >/dev/null 2>&1; }; then
        ok "$what"
    else
        bad "$what" "rc=$rc lines=$nlines last=$(shown_last) | $(errs)"
    fi
}
# shown_last — ответ для сообщения о сбое: exits[].key, адрес и пароль панели (access) и всё похожее на ключ
# WireGuard скрыто, ≤ 500 знаков.
shown_last() {
    local s
    s=$(jq -c 'if (.exits | type) == "array"
               then .exits |= map(if type == "object" and has("key") then .key = "<key>" else . end) else . end
            | if (.access | type) == "array"
               then .access |= map(if type == "object" then .password = "<pw>" | .url = "<url>" else . end) else . end' \
            <<<"$last" 2>/dev/null) || s=$last
    s=$(sed -E 's#[A-Za-z0-9+/]{42,43}=#<key>#g; s#vpn://[A-Za-z0-9_=-]+#vpn://<key>#g' <<<"$s")
    printf '%s' "${s:0:500}"
}
# netcalls — вызовы подставных curl, wget, git, кроме «--version» (ноль — установка по ключу в сеть не ходит).
netcalls() { grep -vc ' --version$' "$NETLOG" 2>/dev/null || true; }
# mode_of <файл> — права восьмерично: GNU stat (Linux) первым — BSD-вариант «-f» на Linux значит «файловая система»
# и отвечает без ошибки (находка F7).
mode_of() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1" 2>/dev/null; }

# key_bg <файл задания> <точка> — установка в фоне, остановленная на точке files, panel (режимы с доменом) или keys
# (GOAMNEZIA_KEY_TEST_HOLD, только сухой прогон): ждём, пока дойдёт до неё. BG — pid, BGOUT — её stdout. Дальше —
# bg_kill или bg_release. Пакет — KPKG, если задан (раздел I).
key_bg() {
    local n=0
    HOLD="$S/fx/hold"; BGOUT="$S/fx/bg.out"
    : >"$HOLD"; rm -f "$HOLD.at"
    GOAMNEZIA_KEY_TEST_HOLD="$2:$HOLD" GOAMNEZIA_LOCAL_TREE="${KPKG:-$PKG}" GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=ru \
        "$BASH5" "${KPKG:-$PKG}/bootstrap.sh" --action=key-install --json <"$1" >"$BGOUT" 2>"$S/fx/bg.err" &
    BG=$!
    while [ ! -e "$HOLD.at" ] && [ "$n" -lt 900 ] && kill -0 "$BG" 2>/dev/null; do
        sleep 0.1; n=$((n + 1))
    done
    [ -e "$HOLD.at" ]
}
# bg_kill — kill -9, как обрыв SSH или К13 timeout у goInstaller: ловушка EXIT не сработает.
bg_kill() { kill -9 "$BG" 2>/dev/null; { wait "$BG"; } 2>/dev/null; rm -f "$HOLD" "$HOLD.at"; }
# bg_release — отпустить и дождаться; rc, last, nlines — её.
bg_release() {
    rm -f "$HOLD"; wait "$BG"; rc=$?; rm -f "$HOLD.at"
    last=$(tail -n 1 "$BGOUT"); nlines=$(wc -l <"$BGOUT" | tr -d ' ')
}

# ── Задания (векторы К15: V1 и V2 product_tasks[0], версия — текущая) ─────────────────────────────────────────
TASKS="$TMP/tasks"; mkdir -p "$TASKS"
V1='{"contract":1,"iid":"7f3a9c21d4e85b60","lang":"ru","node":{"addr4":"192.0.2.10","addr6":null},"pkg_dir":"/var/lib/kaskad-node/pkg/7f3a9c21d4e85b60","product":{"id":"goamnezia","ref":"main","version":"1.0.14","mode":"lite","domain":null,"site":null,"terms":{"accepted":true,"at":1794312000},"profiles":[{"profile":"awg2","line":"2.0","port":443,"preset":"default"}],"dns":["192.0.2.53","198.51.100.53"],"users":[{"name":"k-7f3a9c21-awg2-v4","profile":"awg2","family":4}]}}'
V2='{"contract":1,"iid":"2b9e4d7a1c6f3058","lang":"en","node":{"addr4":"192.0.2.10","addr6":"2001:db8:10::2"},"pkg_dir":"/var/lib/kaskad-node/pkg/2b9e4d7a1c6f3058","product":{"id":"goamnezia","ref":"main","version":"1.0.14","mode":"lite","domain":null,"site":null,"terms":{"accepted":true,"at":1794312000},"profiles":[{"profile":"awg2","line":"2.0","port":443,"preset":"default"},{"profile":"awg3","line":"3.1","port":40443,"preset":"quic"}],"dns":["192.0.2.53","198.51.100.53"],"users":[{"name":"k-2b9e4d7a-awg2-v4","profile":"awg2","family":4},{"name":"k-2b9e4d7a-awg2-v6","profile":"awg2","family":6},{"name":"k-2b9e4d7a-awg3-v4","profile":"awg3","family":4},{"name":"k-2b9e4d7a-awg3-v6","profile":"awg3","family":6}]}}'
jq -c --arg v "$VER" '.product.version = $v' <<<"$V1" >"$TASKS/v1.json"
jq -c --arg v "$VER" '.product.version = $v' <<<"$V2" >"$TASKS/v2.json"
jq -c '.product.terms.accepted = false' "$TASKS/v1.json" >"$TASKS/terms.json"
jq -c '.product.terms.at = 5' "$TASKS/v1.json" >"$TASKS/terms-at-low.json"
jq -c '.product.terms.at = 4102444800' "$TASKS/v1.json" >"$TASKS/terms-at-high.json"
jq -c '.contract = 2' "$TASKS/v1.json" >"$TASKS/contract2.json"
jq -c '.product.colour = "red"' "$TASKS/v1.json" >"$TASKS/unknown.json"
jq -c '.product.dns = ["192.0.2.54"]' "$TASKS/v1.json" >"$TASKS/dns.json"
jq -c '.product.mode = "pro" | .product.domain = "vpn.example.com" | .product.site = {"template":"random"}' \
    "$TASKS/v1.json" >"$TASKS/pro.json"
jq -c '.product.profiles = [{"profile":"awg1","line":"1.0","port":443,"preset":"default"}] | .product.users[0].profile = "awg1"' \
    "$TASKS/v1.json" >"$TASKS/awg1.json"
printf '{"contract":1,"iid":"7f3a9c21d4e85b60","id":"goamnezia"}' >"$TASKS/rb-own.json"
printf '{"contract":1,"iid":"0123456789abcdef","id":"goamnezia"}' >"$TASKS/rb-foreign.json"
printf '{"contract":1,"iid":"2b9e4d7a1c6f3058","id":"goamnezia"}' >"$TASKS/rb-v2.json"
printf '{"contract":1,"iid":"7f3a9c21d4e85b60"' >"$TASKS/broken.json"
printf '{"contract":1,"contract":1,"iid":"7f3a9c21d4e85b60","id":"goamnezia"}' >"$TASKS/dupkey.json"
: >"$TASKS/empty.json"
# Ответ V1 из векторов (message и key — переменные: текст и секрет), версия — текущая.
V1_RES=$(jq -nc --arg v "$VER" '{"contract":1,"iid":"7f3a9c21d4e85b60","id":"goamnezia","status":"ok","code":"OK","detail":{},"changed":true,"replayed":false,"version":$v,"ref":"main","mode":"lite","domain":null,"ports":[{"proto":"udp","port":443,"bind":"public","role":"awg","note":"awg2"}],"exits":[{"name":"k-7f3a9c21-awg2-v4","kind":"awg","profile":"awg2","line":"2.0","family":4,"host":"192.0.2.10","port":443,"transport":"udp","format":"conf"}],"access":[],"warnings":[]}')
V2_RES=$(jq -nc --arg v "$VER" '{"contract":1,"iid":"2b9e4d7a1c6f3058","id":"goamnezia","status":"ok","code":"OK","detail":{},"changed":true,"replayed":false,"version":$v,"ref":"main","mode":"lite","domain":null,"ports":[{"proto":"udp","port":443,"bind":"public","role":"awg","note":"awg2"},{"proto":"udp","port":40443,"bind":"public","role":"awg","note":"awg3"}],"exits":[{"name":"k-2b9e4d7a-awg2-v4","kind":"awg","profile":"awg2","line":"2.0","family":4,"host":"192.0.2.10","port":443,"transport":"udp","format":"conf"},{"name":"k-2b9e4d7a-awg2-v6","kind":"awg","profile":"awg2","line":"2.0","family":6,"host":"2001:db8:10::2","port":443,"transport":"udp","format":"conf"},{"name":"k-2b9e4d7a-awg3-v4","kind":"awg","profile":"awg3","line":"3.1","family":4,"host":"192.0.2.10","port":40443,"transport":"udp","format":"conf"},{"name":"k-2b9e4d7a-awg3-v6","kind":"awg","profile":"awg3","line":"3.1","family":6,"host":"2001:db8:10::2","port":40443,"transport":"udp","format":"conf"}],"access":[],"warnings":[]}')
nokeys() { jq -c 'del(.message) | .exits |= map(del(.key))' <<<"$last" 2>/dev/null; }
# endpoints — строки Endpoint из ключей по порядку exits.
endpoints() { jq -r '.exits[].key' <<<"$last" 2>/dev/null | sed -n 's/^Endpoint *= *//p' | tr '\n' ' '; }

# ══════════════════════════════════════════════════════════════════════════════
section "A. V1: установка по заданию goInstaller (версия $VER)"
stand a
CLEAN_A=$(snap)
key install "$TASKS/v1.json"
answer "rc 0, одна строка К9.1 со всеми полями по порядку" 0 ok OK
check "ответ = V1 векторов (кроме message и key)" '[ "$(nokeys)" = "$V1_RES" ]' "$(nokeys)"
check "сообщение — по-русски (lang ru)" 'jget .message | grep -q "[А-Яа-я]"' "$(jget .message)"
check "ключ — .conf с Endpoint на addr4" '[ "$(endpoints)" = "192.0.2.10:443 " ] && jget ".exits[0].key" | grep -q "^PrivateKey = "' "$(endpoints)"
# Н-29: после удачной сборки — prune висячих слоёв продукта (образ прежней попытки), под общим замком, до снимка
# «после» (Н-23): порядок — по DRY-строкам и чтением _gk_install_locked.
prune_after_build_ok() {
    local b p body pr sn
    b=$(grep -n "^DRY: docker build -t amnezia-awg2 " "$ERR" | tail -n 1 | cut -d: -f1)
    p=$(grep -n "^DRY: docker image prune -f --filter label=goamnezia.build=1$" "$ERR" | tail -n 1 | cut -d: -f1)
    [ -n "$b" ] && [ -n "$p" ] && [ "$p" -gt "$b" ] || return 1
    body=$(sed -n '/^_gk_install_locked() {/,/^}/p' "$ROOT/lib/keyinstall.sh")
    pr=$(grep -n 'docker_prune_build_layers' <<<"$body" | head -n 1 | cut -d: -f1)
    sn=$(grep -n '_gk_snapshot now' <<<"$body" | head -n 1 | cut -d: -f1)
    [ -n "$pr" ] && [ -n "$sn" ] && [ "$pr" -lt "$sn" ]
}
check "Н-29: после сборки amnezia-awg2 — docker image prune по метке продукта, до снимка «после»" prune_after_build_ok \
    "$(grep -E "^DRY: docker (build|image prune)" "$ERR" | tr '\n' ' ' | head -c 400)"
PK=$(jget '.exits[0].key' | sed -n 's/^PrivateKey *= *//p')
PSK=$(jget '.exits[0].key' | sed -n 's/^PresharedKey *= *//p')
check "закрытый ключ и PSK не в stderr, журналах и отметке" \
    '[ -n "$PK" ] && ! grep -rqF -e "$PK" ${PSK:+-e "$PSK"} "$ERR" "$S/goamnezia.log" "$S/audit.log" "$S/goamnezia/.key-install.json"'
check "отметка установки 0600, state done, iid задания" \
    '[ "$(mode_of "$S/goamnezia/.key-install.json")" = 600 ] && jq -e ".state == \"done\" and .iid == \"7f3a9c21d4e85b60\"" "$S/goamnezia/.key-install.json"'
check "реестр портов К11.2: owner goamnezia, порты = ports ответа" \
    'jq -e --argjson p "$(jget "[.ports[] | {proto, port}]")" ".owner == \"goamnezia\" and ([.ports[] | {proto, port}] == \$p)" "$S/ports/goamnezia.json"' \
    "$(cat "$S/ports/goamnezia.json" 2>/dev/null)"
check "условия приняты временем задания (К3.4 terms.at)" '[ "$(cat "$S/goamnezia/.disclaimer-accepted")" = 2026-11-10T12:00:00Z ]'
"$BASH5" "$S/goamnezia/install.sh" --action=status --json </dev/null >"$OUT" 2>"$ERR"; rc=$?
last=$(tail -n 1 "$OUT")
check "status --json: installed true, mode lite" '[ "$rc" = 0 ] && jq -e ".installed == true and .mode == \"lite\"" <<<"$last"' "rc=$rc ${last:0:300}"
check "ни GitHub, ни сети: подставные curl, wget и git не вызывались" '[ "$(netcalls)" = 0 ] && ! grep -qi github "$NETLOG" "$ERR"' "$(head -c 400 "$NETLOG")"
# Ссылку /usr/local/bin/goamnezia ставит установка (сухой прогон — в GOAMNEZIA_BIN_DIR): откат ниже идёт через неё,
# тем же входом, что у goInstaller (К7.2).
check "команда отката на месте: ссылка на install.sh продукта" \
    '[ -L "$S/bin/goamnezia" ] && [ "$(readlink "$S/bin/goamnezia")" = "$S/goamnezia/install.sh" ]' "$(ls -l "$S/bin" 2>&1 | tail -n +2)"
# Н-73: goinstall --install-key caps читает caps из gopack.json каталога установки — без него caps:[].
check "Н-73: gopack.json и gopack.sha256 — в каталоге установки, как в пакете; caps — key-user-add, key-user-del, upgrade" \
    'cmp -s "$PKG/gopack.json" "$S/goamnezia/gopack.json" && cmp -s "$PKG/gopack.sha256" "$S/goamnezia/gopack.sha256" && [ "$(jq -c .caps "$S/goamnezia/gopack.json")" = "[\"key-user-add\",\"key-user-del\",\"upgrade\"]" ]' \
    "$(ls "$S/goamnezia" 2>&1 | tr '\n' ' ')"
INSTALLED_A=$(snap)

# ══════════════════════════════════════════════════════════════════════════════
section "B. Повтор того же задания (К14.1)"
key install "$TASKS/v1.json"
answer "rc 0, OK" 0 ok OK
check "replayed true, changed false, остальное — как у первого ответа" \
    'jq -e ".replayed == true and .changed == false" <<<"$last" && [ "$(nokeys | jq -c "del(.changed, .replayed)")" = "$(jq -c "del(.changed, .replayed)" <<<"$V1_RES")" ]' "$(nokeys)"
check "тот же ключ (ключи заново из users.json, не новые)" '[ "$(jget ".exits[0].key" | sed -n "s/^PrivateKey *= *//p")" = "$PK" ]'
check "контейнеры не создаются и не перезапускаются" '! grep -Eq "DRY: docker (run|rm|restart|stop|start|create|build)" "$ERR"' "$(grep -E 'DRY: docker' "$ERR" | head -n 3)"
same "на ноде ничего не поменялось" "$INSTALLED_A"

# ══════════════════════════════════════════════════════════════════════════════
section "C. Откат (key-rollback)"
key rollback "$TASKS/rb-foreign.json"
answer "чужой iid — E_IID_CONFLICT, rc 2" 2 refused E_IID_CONFLICT '{"iid":"0123456789abcdef"}'
same "чужой iid — ничего не тронуто" "$INSTALLED_A"
key install "$TASKS/dns.json"
answer "другое задание под тем же iid — E_IID_CONFLICT (К14.1)" 2 refused E_IID_CONFLICT '{"iid":"7f3a9c21d4e85b60"}'
key rollback "$TASKS/rb-own.json"
answer "свой iid — rc 0, OK" 0 ok OK
check "changed true" 'jq -e ".changed == true" <<<"$last"'
check "Н-73: после отката нет ни gopack.json, ни gopack.sha256" \
    '[ ! -e "$S/goamnezia/gopack.json" ] && [ ! -e "$S/goamnezia/gopack.sha256" ]' "$(ls -a "$S/goamnezia" 2>&1 | tr '\n' ' ')"
same "стенд как до установки (продукт, реестр, ссылка, журналы, замки)" "$CLEAN_A"
key_rb_pkg "$TASKS/rb-own.json"
answer "второй откат — OK, снимать нечего" 0 ok OK
check "второй откат — changed false" 'jq -e ".changed == false" <<<"$last"'
same "второй откат следов не оставил" "$CLEAN_A"
# Контекст сборки с тем же именем, что был до установки (приложение Amnezia, /opt/amnezia/amnezia-awgN), откат не трогает.
stand c2
mkdir -p "$S/build/amnezia-awg3" && echo app >"$S/build/amnezia-awg3/start.sh"
key install "$TASKS/v1.json"
key_rb_pkg "$TASKS/rb-own.json"
check "откат: свой контекст сборки снят, бывший до установки — на месте" \
    '[ "$rc" = 0 ] && [ ! -e "$S/build/amnezia-awg2" ] && [ "$(cat "$S/build/amnezia-awg3/start.sh")" = app ]' \
    "rc=$rc $(ls "$S/build" | tr '\n' ' ')"
# Н-23: два продукта в одном ключе. После нашей установки другой продукт (goVLESS) поставил свои пакеты и образ, а
# один наш пакет сняли. W_LEFT отката — только своя разница (снимки до и сразу после нашей установки), что из неё
# ещё стоит; чужое называет и снимает его продукт, сводит goInstaller.
stand c3
printf 'base-files\nlibc6\n' >"$S/fx/dpkg"
printf 'base-files\ncurl\ndocker.io\nlibc6\npigz\n' >"$S/fx/dpkg_now"
printf 'amnezia-awg2\n' >"$S/fx/img_now"
export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg" GOAMNEZIA_DPKG_FIXTURE_NOW="$S/fx/dpkg_now"
export GOAMNEZIA_DOCKER_IMAGES_FIXTURE_NOW="$S/fx/img_now"
key install "$TASKS/v1.json"
INST_C3="install rc=$rc"
printf 'base-files\ncurl\ndocker.io\nlibc6\nnginx\nxray-core\n' >"$S/fx/dpkg_now"
printf 'amnezia-awg2\namneziavpn/amneziawg-go\n' >"$S/fx/img_now"
key rollback "$TASKS/rb-own.json"
WL23='[.warnings[] | select(.code == "W_LEFT") | .detail.left[]] | sort'
check "Н-23: W_LEFT отката — своя разница, что ещё стоит (curl, docker.io, образ профиля); чужих nginx, xray-core, образа — нет" \
    '[ "$rc" = 0 ] && jq -e "($WL23) == [\"image:amnezia-awg2\",\"pkg:curl\",\"pkg:docker.io\"]" <<<"$last"' \
    "$INST_C3 rollback rc=$rc $(jq -c "$WL23" <<<"$last" 2>&1)"
unset GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW GOAMNEZIA_DOCKER_IMAGES_FIXTURE_NOW
# Н-19: journald.conf.d. Потолки журнала пишет logb_apply_journald (на стенде не идёт — кладём его файл сами).
# Каталога до установки не было — откат убирает и файл, и пустой каталог; был — только файл; в нём чужое — каталог
# остаётся.
jd_case() {
    stand "$1"
    export GOAMNEZIA_JOURNALD_DIR="$S/journald.conf.d"
    [ "$2" = had ] && mkdir -p "$GOAMNEZIA_JOURNALD_DIR"
    key install "$TASKS/v1.json"
    mkdir -p "$GOAMNEZIA_JOURNALD_DIR" && echo '[Journal]' >"$GOAMNEZIA_JOURNALD_DIR/99-goamnezia.conf"
    [ "$2" = foreign ] && echo '[Journal]' >"$GOAMNEZIA_JOURNALD_DIR/50-admin.conf"
    key rollback "$TASKS/rb-own.json"
}
# Н-21: метка продукта — сразу после FROM (до первого RUN: её несут все слои сборки); откат снимает висячие слои по
# ней (на стенде — строка DRY).
stand c7
key install "$TASKS/v1.json"
DF21="$S/build/amnezia-awg2/Dockerfile"
check "Н-21: в Dockerfile профиля сразу после FROM — LABEL goamnezia.build=\"1\"" \
    '[ "$rc" = 0 ] && grep -q "^FROM " "$DF21" && [ "$(sed -n 2p "$DF21")" = "LABEL goamnezia.build=\"1\"" ]' \
    "rc=$rc $(head -n 3 "$DF21" 2>&1 | tr '\n' '|')"
key rollback "$TASKS/rb-own.json"
check "Н-21: откат снимает висячие слои сборки по метке продукта" \
    '[ "$rc" = 0 ] && grep -qF "DRY: docker image prune -f --filter label=goamnezia.build=1" "$ERR"' "rc=$rc"
jd_case c4 none
check "Н-19: каталога journald.conf.d до установки не было — откат убрал файл и пустой каталог" \
    '[ "$rc" = 0 ] && [ ! -e "$S/journald.conf.d" ]' "rc=$rc $(ls -la "$S/journald.conf.d" 2>&1 | tr '\n' ' ')"
jd_case c5 had
check "Н-19: каталог был до установки — откат убрал только файл" \
    '[ "$rc" = 0 ] && [ -d "$S/journald.conf.d" ] && [ ! -e "$S/journald.conf.d/99-goamnezia.conf" ]' \
    "rc=$rc $(ls -la "$S/journald.conf.d" 2>&1 | tr '\n' ' ')"
jd_case c6 foreign
check "Н-19: в созданном каталоге чужой файл — каталог и файл на месте, наш снят" \
    '[ "$rc" = 0 ] && [ -f "$S/journald.conf.d/50-admin.conf" ] && [ ! -e "$S/journald.conf.d/99-goamnezia.conf" ]' \
    "rc=$rc $(ls -la "$S/journald.conf.d" 2>&1 | tr '\n' ' ')"

# ══════════════════════════════════════════════════════════════════════════════
section "D. V2: семейство 6 — Endpoint = [IPv6]:порт"
stand d
key install "$TASKS/v2.json" en
answer "rc 0, OK" 0 ok OK
check "ответ = V2 векторов для goamnezia (кроме message и key)" '[ "$(nokeys)" = "$V2_RES" ]' "$(nokeys)"
check "Endpoint: IPv4 как есть, IPv6 в скобках" \
    '[ "$(endpoints)" = "192.0.2.10:443 [2001:db8:10::2]:443 192.0.2.10:40443 [2001:db8:10::2]:40443 " ]' "$(endpoints)"
check "сообщение — по-английски (lang en)" '! jget .message | grep -q "[А-Яа-я]"' "$(jget .message)"
check "P6: «profiles: 2, keys: 4», без «1 profiles»" \
    '[ "$(jget .message)" = "goAmnezia pro installed: profiles: 2, keys: 4." ]' "$(jget .message)"
check "реестр портов — оба профиля" 'jq -e "[.ports[] | {proto, port}] == [{\"proto\":\"udp\",\"port\":443},{\"proto\":\"udp\",\"port\":40443}]" "$S/ports/goamnezia.json"' "$(cat "$S/ports/goamnezia.json" 2>/dev/null)"
check "config.json: server_ip = addr4 (IPv6 задания — только в ключах семейства 6)" 'jq -e ".server_ip == \"192.0.2.10\"" "$S/goamnezia/config.json"' "$(jq -c '{server_ip, key_host}' "$S/goamnezia/config.json" 2>/dev/null)"
check "ни GitHub, ни сети" '[ "$(netcalls)" = 0 ] && ! grep -qi github "$NETLOG" "$ERR"' "$(head -c 400 "$NETLOG")"
HPK=$(jq -r '.profiles.awg3.params.HeaderProtectionKey // empty' "$S/goamnezia/config.json" 2>/dev/null)
check "HPK-ARGV-01: HeaderProtectionKey профиля 3.1 не в аргументах jq (журнал подставного jq)" \
    '[ -n "$HPK" ] && [ -s "$JQLOG" ] && ! grep -qF -- "$HPK" "$JQLOG"' "$(grep -c -F -- "$HPK" "$JQLOG" 2>/dev/null) вызовов с ключом"

# ══════════════════════════════════════════════════════════════════════════════
section "E. Отказы до изменений: стенд прежний, каталога замков нет"
# refusal <имя стенда> <что> <rc> <код> <detail> <файл задания> [подготовка] [действие]
refusal() {
    local name="$1" what="$2" want_rc="$3" code="$4" detail="$5" task="$6" prep="${7:-}" act="${8:-install}" before
    stand "$name"
    [ -n "$prep" ] && eval "$prep"
    before=$(snap)
    if [ "$act" = install ]; then key install "$task"; else key_rb_pkg "$task"; fi
    answer "$what — $code, rc $want_rc" "$want_rc" refused "$code" "$detail"
    same "$what — следов нет (и каталога замков)" "$before"
}
refusal e1 "V5: UDP 443 слушает openvpn" 3 E_PORT_BUSY '{"product":"goamnezia","proto":"udp","port":443,"holder":"openvpn"}' \
    "$TASKS/v1.json" 'printf "UNCONN 0      0            0.0.0.0:443        0.0.0.0:*     users:((\"openvpn\",pid=900,fd=6))\n" >>"$S/fx/ss_udp"'
refusal e2 "UDP 443 в реестре соседа, слушателя нет" 3 E_PORT_BUSY '{"product":"goamnezia","proto":"udp","port":443,"holder":"govless"}' \
    "$TASKS/v1.json" 'mkdir -p "$S/ports" && printf "{\"owner\":\"govless\",\"ports\":[{\"proto\":\"udp\",\"port\":443}]}\n" >"$S/ports/govless.json"'
refusal e3 "продукт уже стоит (config.json)" 3 E_PRODUCT_PRESENT '{"product":"goamnezia","version":"1.0.12","mode":"lite"}' \
    "$TASKS/v1.json" 'mkdir -p "$S/goamnezia" && printf "{\"installed\":true,\"version\":\"1.0.12\",\"mode\":\"lite\"}\n" >"$S/goamnezia/config.json"'
refusal e4 "контейнер приложения Amnezia" 3 E_PRODUCT_PRESENT '{"product":"goamnezia","version":null,"mode":null}' \
    "$TASKS/v1.json" 'printf "amnezia-awg2 0.0.0.0:51820->51820/udp\n" >"$S/fx/ps" && export GOAMNEZIA_DOCKER_PS_FIXTURE="$S/fx/ps"'
refusal e5 "условия не приняты" 2 E_TERMS_REQUIRED '{"product":"goamnezia"}' "$TASKS/terms.json"
refusal e6 "contract 2" 2 E_CONTRACT_VERSION '{"got":2,"supported":[1]}' "$TASKS/contract2.json"
refusal e7 "неизвестное поле продукта (как V3)" 2 E_KEY_FIELD_UNKNOWN '{"path":"product.colour"}' "$TASKS/unknown.json"
refusal e8 "битый JSON в stdin установки" 2 E_KEY_FORMAT '{"reason":"payload"}' "$TASKS/broken.json"
refusal e9 "пустой stdin установки" 2 E_KEY_FORMAT '{"reason":"payload"}' "$TASKS/empty.json"
refusal e10 "повтор ключа в JSON отката" 2 E_KEY_FORMAT '{"reason":"payload"}' "$TASKS/dupkey.json" "" rollback
refusal e11 "битый JSON в stdin отката" 2 E_KEY_FORMAT '{"reason":"payload"}' "$TASKS/broken.json" "" rollback
# Режимы с доменом — с сайтом из пакета (EXIT-NODE-KEY-2, раздел I); awg1: линия — из пресета (вопрос 14).
refusal e13 "режим pro, а сайта в пакете нет (К0 п. 1)" 3 E_PKG_MISSING '{"name":"site-template"}' "$TASKS/pro.json"
refusal e14 "awg1: линия 1.0 с пресетом default" 3 E_UNSUPPORTED '{"product":"goamnezia","what":"feature:awg1-1.0-default"}' \
    "$TASKS/awg1.json"
stand e12
before=$(snap)
GOAMNEZIA_LOCAL_TREE="$PKG" "$BASH5" "$PKG/bootstrap.sh" --action=key-install --json --extra <"$TASKS/v1.json" >"$OUT" 2>"$ERR"; rc=$?
last=$(tail -n 1 "$OUT"); nlines=$(wc -l <"$OUT" | tr -d ' ')
answer "лишний аргумент командной строки — E_USAGE, rc 64" 64 refused E_USAGE '{}'
same "лишний аргумент — следов нет" "$before"
# P3: К7.2 — вызов всегда с --json.
stand e15
before=$(snap)
GOAMNEZIA_LOCAL_TREE="$PKG" "$BASH5" "$PKG/bootstrap.sh" --action=key-install <"$TASKS/v1.json" >"$OUT" 2>"$ERR"; rc=$?
last=$(tail -n 1 "$OUT"); nlines=$(wc -l <"$OUT" | tr -d ' ')
answer "вызов без --json — E_USAGE, rc 64 (P3)" 64 refused E_USAGE '{}'
same "без --json — следов нет" "$before"
# P5: terms.at — Unix-секунды 2000–2099 годов.
refusal e16 "terms.at = 5 (1970 год, P5)" 2 E_KEY_FIELD_VALUE '{"path":"product.terms.at"}' "$TASKS/terms-at-low.json"
refusal e17 "terms.at = 4102444800 (2100 год, P5)" 2 E_KEY_FIELD_VALUE '{"path":"product.terms.at"}' "$TASKS/terms-at-high.json"
# P1: каталог для rm -rf — после realpath; системные каталоги глубины 2 — нет.
dirok() { "$BASH5" -c 'source "$1/lib/keyinstall.sh" >/dev/null 2>&1; _gk_dir_ok "$2"' _ "$ROOT" "$1"; }
p1_bad=""
for p in /opt/goamnezia /opt/goamnezia-admin "$TMP/x/y"; do dirok "$p" || p1_bad+=" ok?$p"; done
for p in / /opt /opt/../etc /var/lib /usr/local /etc/ssl /home/user //etc /tmp/../usr/lib /opt/goamnezia/..; do
    dirok "$p" && p1_bad+=" no?$p"
done
check "P1: /opt/goamnezia — можно; /opt/../etc, /var/lib, /usr/local, /etc/ssl, /home/<имя>, //etc — нет" \
    '[ -z "$p1_bad" ]' "$p1_bad"
# Р5-4: каталог certbot по боевому пути — правило _gk_le_real на временном дереве (как /var/log/letsencrypt):
# родитель — ссылка (вынесен на другой диск) — можно; сам каталог — ссылка, путь с «..», «.», «//», «/» в конце,
# относительный, каталога нет — нельзя. _gk_le_dir_ok боевые пути проверяет им. Корень дерева — без «//» (TMPDIR
# macOS кончается на «/»), с ссылкой выше по пути (/var → /private/var на macOS).
leok() { "$BASH5" -c 'source "$1/lib/keyinstall.sh" >/dev/null 2>&1; _gk_le_real "$2"' _ "$ROOT" "$1"; }
LR="$(cd "$TMP" && pwd)/le-real"
mkdir -p "$LR/disk/log/letsencrypt" "$LR/var/lib/letsencrypt" "$LR/var/etc" "$LR/var/run/x" "$LR/other/letsencrypt"
ln -s ../disk/log "$LR/var/log"
ln -s ../../other/letsencrypt "$LR/var/etc/letsencrypt"
r54_bad=""
for p in "$LR/var/log/letsencrypt" "$LR/var/lib/letsencrypt"; do leok "$p" || r54_bad+=" ok?$p"; done
for p in "$LR/var/etc/letsencrypt" "$LR/var/run/x/../../lib/letsencrypt" "$LR/var/lib/./letsencrypt" \
         "$LR/var//lib/letsencrypt" "$LR/var/lib/letsencrypt/" "${LR#/}/var/lib/letsencrypt" "$LR/var/run/letsencrypt"; do
    leok "$p" && r54_bad+=" no?$p"
done
check "Р5-4: каталог certbot — родитель ссылкой можно; сам каталог ссылкой, путь с «..», «.», «//» — нельзя" \
    '[ -z "$r54_bad" ]' "$r54_bad"
le_route_ok() {
    sed -n '/^_gk_le_dir_ok() {/,/^}/p' "$ROOT/lib/keyinstall.sh" \
        | grep -qE '^ +/etc/letsencrypt\|/var/log/letsencrypt\|/var/lib/letsencrypt\) _gk_le_real "\$d" ;;$'
}
check "Р5-4: _gk_le_dir_ok — /etc/letsencrypt, /var/log/letsencrypt, /var/lib/letsencrypt по одному правилу _gk_le_real" \
    le_route_ok
# P2: ports_dir_created — в отметке до создания каталога реестра: makedirs упал (родитель — файл), признак уже есть.
P2D="$TMP/p2"; mkdir -p "$P2D/w" "$P2D/g"; : >"$P2D/file"
printf '{"iid":"7f3a9c21d4e85b60","state":"installing"}\n' >"$P2D/g/.key-install.json"
cp "$TASKS/v1.json" "$P2D/w/task.json"
python3 -I "$ROOT/lib/keytask.py" --work "$P2D/w" --gdir "$P2D/g" --config "$P2D/g/config.json" --bin "$P2D" \
    --ports-dir "$P2D/file/ports" --version "$VER" --others "::" --dry 1 --action install --lang ru registry write \
    >/dev/null 2>&1
check "P2: ports_dir_created — в отметке раньше, чем создан каталог реестра" \
    'jq -e ".ports_dir_created == true" "$P2D/g/.key-install.json" >/dev/null' "$(cat "$P2D/g/.key-install.json")"

# ══════════════════════════════════════════════════════════════════════════════
section "F. Сбой установки: всё снято, rc 4, step по выражению"
# Пакет без файла, который ставит загрузчик (шаг files), — как недокачанный архив.
BROKEN="$TMP/pkg-broken/goamnezia"
mkpkg "$BROKEN"
rm -f "$BROKEN/templates_catalog.json"
stand f1
CLEAN_F=$(snap)
GOAMNEZIA_LOCAL_TREE="$BROKEN" GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=ru \
    "$BASH5" "$BROKEN/bootstrap.sh" --action=key-install --json <"$TASKS/v1.json" >"$OUT" 2>"$ERR"; rc=$?
last=$(tail -n 1 "$OUT"); nlines=$(wc -l <"$OUT" | tr -d ' ')
answer "пакет без файла — E_INSTALL_FAILED, rc 4" 4 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"files"}'
same "пакет без файла — стенд как до установки" "$CLEAN_F"
# Нет каталога образов: профиль не собрать (шаг profile:awg2) — к этому времени уже есть код, config.json и пользователи.
stand f2
rm -rf "$S/upstream"; mkdir -p "$S/upstream"
# Пакеты ноды (dpkg-query): до установки — без docker.io, pigz и curl; после сбоя — с ними (поставили бы apt за
# docker.io и apt-get загрузчика). В W_LEFT — все три строками pkg:<имя> (К0 п. 7–8), бывшие до неё — нет.
printf 'base-files\nlibc6\n' >"$S/fx/dpkg"
printf 'base-files\ncurl\ndocker.io\nlibc6\npigz\n' >"$S/fx/dpkg_now"
export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg" GOAMNEZIA_DPKG_FIXTURE_NOW="$S/fx/dpkg_now"
CLEAN_F=$(snap)
key install "$TASKS/v1.json"
answer "профиль не собрать — E_INSTALL_FAILED, rc 4" 4 failed E_INSTALL_FAILED
STEP=$(jget .detail.step)
check "step = profile:awg2 и по выражению ^[a-z0-9:_-]{1,32}$" '[ "$STEP" = profile:awg2 ] && [[ "$STEP" =~ $STEP_RE ]]' "step=$STEP"
WLEFT='[.warnings[] | select(.code == "W_LEFT") | .detail.left[]]'
check "W_LEFT: поставленные пакеты — pkg:docker.io, pkg:pigz, pkg:curl; бывших до установки нет; всё — pkg: или image:" \
    'jq -e "$WLEFT as \$l | (\$l | index(\"pkg:docker.io\")) != null and (\$l | index(\"pkg:pigz\")) != null
        and (\$l | index(\"pkg:curl\")) != null and (\$l | index(\"pkg:libc6\")) == null
        and (\$l | all(startswith(\"pkg:\") or startswith(\"image:\")))" <<<"$last"' "$(jq -c "$WLEFT" <<<"$last" 2>&1)"
check "changed true: на ноде остались пакеты (К9.1, rc 4 с непустым W_LEFT)" 'jq -e ".changed == true" <<<"$last"' "$(jq -c .changed <<<"$last")"
same "профиль не собрать — стенд как до установки" "$CLEAN_F"
key_rb_pkg "$TASKS/rb-own.json"
check "после сбоя — откат снимать нечего" '[ "$rc" = 0 ] && jq -e ".code == \"OK\" and .changed == false" <<<"$last"' "rc=$rc ${last:0:300}"
same "после сбоя и отката — стенд как до установки" "$CLEAN_F"
# Н-22: неудачная попытка поставила curl, docker.io и pigz (W_LEFT сбоя). Снимок её остатка — вне каталога продукта
# (каталог снимков, 0700, файл <iid>.json 0600) и живёт до полного отката, ответ которого назвал остаток.
WLS='[.warnings[] | select(.code == "W_LEFT") | .detail.left[]] | sort'
WANT22='["pkg:curl","pkg:docker.io","pkg:pigz"]'
fail_attempt() {
    rm -rf "$S/upstream"; mkdir -p "$S/upstream"
    printf 'base-files\nlibc6\n' >"$S/fx/dpkg"
    printf 'base-files\ncurl\ndocker.io\nlibc6\npigz\n' >"$S/fx/dpkg_now"
    export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg" GOAMNEZIA_DPKG_FIXTURE_NOW="$S/fx/dpkg_now"
    export GOAMNEZIA_KEY_STATE_DIR="$S/keystate"
    key install "$TASKS/v1.json"
    R1="attempt1 rc=$rc"
    # Следующий вызов: пакеты первой попытки на ноде уже есть («до» — с ними), каталог образов на месте.
    cp -R "$ROOT/lib/upstream/." "$S/upstream/"
    cp "$S/fx/dpkg_now" "$S/fx/dpkg"
}
# Повтор с тем же iid — OK; откат называет и поставленное первой попыткой.
stand f3
fail_attempt
check "Н-22: сбой — снимок остатка попытки вне каталога продукта: 0700/0600, продукта нет" \
    '[ "$(mode_of "$S/keystate")" = 700 ] && [ "$(mode_of "$S/keystate/7f3a9c21d4e85b60.json")" = 600 ] \
     && [ ! -e "$GOAMNEZIA_DIR" ] && jq -e ".pkgs_own == [\"curl\",\"docker.io\",\"pigz\"]" "$S/keystate/7f3a9c21d4e85b60.json"' \
    "$R1 $(ls -la "$S/keystate" 2>&1 | tr '\n' ' ')"
key install "$TASKS/v1.json"
check "Н-22: повтор с тем же iid — OK, снимок попыток свёрнут в отметку" '[ "$rc" = 0 ] && [ ! -e "$S/keystate" ]' \
    "rc=$rc $(ls -la "$S/keystate" 2>&1 | tr '\n' ' ')"
key rollback "$TASKS/rb-own.json"
check "Н-22: W_LEFT отката — и поставленное первой попыткой (curl, docker.io, pigz)" \
    '[ "$rc" = 0 ] && jq -e "($WLS) == $WANT22" <<<"$last"' "rc=$rc $(jq -c "$WLS" <<<"$last" 2>&1)"
# Откат после сбоя (установки нет): ответ называет остаток попытки, снимок убран.
stand f4
fail_attempt
key_rb_pkg "$TASKS/rb-own.json"
check "Н-22: откат после сбоя — OK, changed false, W_LEFT — остаток попытки; снимка больше нет" \
    '[ "$rc" = 0 ] && jq -e ".code == \"OK\" and .changed == false and (($WLS) == $WANT22)" <<<"$last" \
     && [ ! -e "$S/keystate" ]' "rc=$rc ${last:0:300} $(ls "$S/keystate" 2>&1)"
key_rb_pkg "$TASKS/rb-own.json"
check "Н-22: второй откат — без W_LEFT" '[ "$rc" = 0 ] && jq -e "($WLS) == []" <<<"$last"' "rc=$rc ${last:0:300}"
# Другой iid после сбоя: снимок не след продукта (не E_PRODUCT_PRESENT), снимок прежнего iid убран.
stand f5
fail_attempt
jq -c '.iid = "0123456789abcdef"' "$TASKS/v1.json" >"$TASKS/v1-other-iid.json"
key install "$TASKS/v1-other-iid.json"
check "Н-22: другой iid после сбоя — OK, снимок прежнего iid убран" '[ "$rc" = 0 ] && [ ! -e "$S/keystate" ]' \
    "rc=$rc ${last:0:200} $(ls "$S/keystate" 2>&1)"
# Н-33: повтор тем же iid снова неудачен (поставил ещё jq) — снимок обновлён: остаток обеих попыток, 0600 в каталоге
# 0700; W_LEFT второго сбоя называет и остаток первой. Удачный третий повтор сворачивает обновлённый снимок (как f3),
# откат называет остаток всех попыток. Удачный повтор после одного сбоя — f3, откат после сбоя — f4.
stand f6
fail_attempt
WANT33='["pkg:curl","pkg:docker.io","pkg:jq","pkg:pigz"]'
rm -rf "$S/upstream"; mkdir -p "$S/upstream"
printf 'base-files\ncurl\ndocker.io\njq\nlibc6\npigz\n' >"$S/fx/dpkg_now"
key install "$TASKS/v1.json"
answer "Н-33: повтор тем же iid снова неудачен — E_INSTALL_FAILED, rc 4" 4 failed E_INSTALL_FAILED
check "Н-33: W_LEFT второго сбоя — остаток обеих попыток (curl, docker.io, jq, pigz)" \
    'jq -e "($WLS) == $WANT33" <<<"$last"' "$(jq -c "$WLS" <<<"$last" 2>&1)"
check "Н-33: снимок обновлён — остаток обеих попыток; файл 0600, каталог 0700" \
    '[ "$(mode_of "$S/keystate")" = 700 ] && [ "$(mode_of "$S/keystate/7f3a9c21d4e85b60.json")" = 600 ] \
     && jq -e ".pkgs_own == [\"curl\",\"docker.io\",\"jq\",\"pigz\"] and .images_own == []" "$S/keystate/7f3a9c21d4e85b60.json"' \
    "$(ls -la "$S/keystate" 2>&1 | tr '\n' ' ') $(cat "$S/keystate/7f3a9c21d4e85b60.json" 2>&1)"
cp -R "$ROOT/lib/upstream/." "$S/upstream/"
cp "$S/fx/dpkg_now" "$S/fx/dpkg"
key install "$TASKS/v1.json"
check "Н-33: третья попытка удачна — снимок и каталог снимков сняты" '[ "$rc" = 0 ] && [ ! -e "$S/keystate" ]' \
    "rc=$rc $(ls -la "$S/keystate" 2>&1 | tr '\n' ' ')"
key rollback "$TASKS/rb-own.json"
check "Н-33: W_LEFT отката — остаток всех попыток" '[ "$rc" = 0 ] && jq -e "($WLS) == $WANT33" <<<"$last"' \
    "rc=$rc $(jq -c "$WLS" <<<"$last" 2>&1)"
unset GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW GOAMNEZIA_KEY_STATE_DIR
# Все значения шага в коде: литералы GK_STEP=… и profile:<профиль> для каждого профиля продукта.
steps_ok() {
    local s n=0
    while read -r s; do
        n=$((n + 1))
        if [ "$s" = 'profile:$p' ]; then
            for p in awg1 awg2 awg3; do [[ "profile:$p" =~ $STEP_RE ]] || return 1; done
        else
            [[ "$s" =~ $STEP_RE ]] || return 1
        fi
    done < <(sed -n 's/^[[:space:]]*GK_STEP="\{0,1\}\([^";[:space:]]*\)"\{0,1\}[[:space:]]*$/\1/p' "$ROOT/lib/keyinstall.sh" | grep -v '^$')
    [ "$n" -ge 10 ]
}
check "все значения GK_STEP в lib/keyinstall.sh — по ^[a-z0-9:_-]{1,32}$" steps_ok \
    "$(grep -n 'GK_STEP=' "$ROOT/lib/keyinstall.sh" | head -n 14 | tr '\n' ' ')"

# ══════════════════════════════════════════════════════════════════════════════
section "H. Идущая, убитая и брошенная установка; чужие профили; помеха при снятии"
# H1. Вторая установка, пока первая идёт (замок установки по ключу, К14.1) — E_BUSY; первую это не задевает.
stand h1
printf 'base-files\nlibc6\n' >"$S/fx/dpkg"
export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg"
CLEAN_H=$(snap)
if key_bg "$TASKS/v1.json" files; then
    check "снимок пакетов «до» — рядом с отметкой, 0600, уже на шаге files (до apt-get загрузчика)" \
        '[ "$(mode_of "$S/goamnezia/.key-install.pkgs")" = 600 ] && [ "$(cat "$S/goamnezia/.key-install.pkgs")" = "$(cat "$S/fx/dpkg")" ] &&
         jq -e ".state == \"installing\"" "$S/goamnezia/.key-install.json"' "$(ls -la "$S/goamnezia/.key-install.json" "$S/goamnezia/.key-install.pkgs" 2>&1)"
    key install "$TASKS/v1.json"
    answer "второй key-install, пока первый идёт — E_BUSY, rc 75" 75 refused E_BUSY '{}'
    bg_release
    answer "первая установка после E_BUSY второй — rc 0, OK" 0 ok OK
    check "первая установка не тронута: ответ = V1" '[ "$(nokeys)" = "$V1_RES" ]' "$(nokeys)"
    key rollback "$TASKS/rb-own.json"
    answer "откат через ссылку — rc 0, OK" 0 ok OK
    same "стенд как до установки (и снимка пакетов рядом с отметкой нет)" "$CLEAN_H"
else
    bad "установка не дошла до шага files" "$(tail -n 5 "$S/fx/bg.err" | tr '\n' ' ')"; bg_kill
fi

# H2–H3. kill -9 на шаге files (отметка installing, команды отката ещё нет) — по К7.2 goInstaller считает откат
# выполненным и шлёт ключ снова: key-install снимает брошенное и ставит заново — с тем же iid и с новым.
abandon_files() {
    if key_bg "$TASKS/v1.json" files; then bg_kill; else bad "установка не дошла до шага files"; bg_kill; fi
    check "kill -9 на шаге files: отметка installing, команды отката нет" \
        'jq -e ".state == \"installing\"" "$S/goamnezia/.key-install.json" && [ ! -e "$S/bin/goamnezia" ] &&
         [ -n "$(find "$S/shm" -name ".gk.*" -type d)" ]' "$(ls -A "$S/goamnezia" "$S/bin" "$S/shm" 2>&1 | tr '\n' ' ')"
}
stand h2
CLEAN_H=$(snap)
abandon_files
key install "$TASKS/v1.json"
answer "тот же key-install после kill -9 — rc 0, OK" 0 ok OK
check "ответ = V1" '[ "$(nokeys)" = "$V1_RES" ]' "$(nokeys)"
check "рабочий каталог убитой установки снят" '[ -z "$(find "$S/shm" -name ".gk.*")" ]' "$(ls -A "$S/shm" | tr '\n' ' ')"
key rollback "$TASKS/rb-own.json"
answer "откат через ссылку — rc 0, OK" 0 ok OK
same "стенд как до установки" "$CLEAN_H"
stand h3
CLEAN_H=$(snap)
abandon_files
key install "$TASKS/v2.json" en
answer "key-install с новым iid после kill -9 — rc 0, OK" 0 ok OK
check "ответ = V2" '[ "$(nokeys)" = "$V2_RES" ]' "$(nokeys)"
key rollback "$TASKS/rb-v2.json"
answer "откат нового iid через ссылку — rc 0, OK" 0 ok OK
same "стенд как до установки" "$CLEAN_H"

# H4. kill -9 после шага keys: команда отката уже есть — key-install отказывает E_ROLLBACK_PENDING; откат через неё
# снимает и рабочий каталог убитой установки с ключами выходов (tmpfs).
stand h4
CLEAN_H=$(snap)
if key_bg "$TASKS/v1.json" keys; then bg_kill; else bad "установка не дошла до шага keys"; bg_kill; fi
check "kill -9 после keys: закрытые ключи — в рабочем каталоге убитой установки" \
    '[ -n "$(find "$S/shm" -name ".gk.*" -type d)" ] && grep -rq "^PrivateKey" "$S/shm"'
key install "$TASKS/v1.json"
answer "команда отката есть — key-install: E_ROLLBACK_PENDING, rc 3" 3 refused E_ROLLBACK_PENDING '{"iid":"7f3a9c21d4e85b60"}'
key rollback "$TASKS/rb-own.json"
answer "откат через ссылку — rc 0, OK" 0 ok OK
check "в tmpfs нет ни каталогов .gk.*, ни закрытых ключей" \
    '[ -z "$(find "$S/shm" -name ".gk.*")" ] && ! grep -rq PrivateKey "$S/shm"' "$(find "$S/shm" | head -n 5 | tr '\n' ' ')"
same "стенд как до установки" "$CLEAN_H"

# H5. Откат снимает только профили своей установки: amnezia-awg1 (контейнер и контекст сборки) появился после неё —
# приложение Amnezia на свободный слот (К14.2).
stand h5
key install "$TASKS/v1.json"
check "профили установки — в отметке" 'jq -e ".profiles == [\"awg2\"]" "$S/goamnezia/.key-install.json"'
mkdir -p "$S/fx/cfs/amnezia-awg1" "$S/build/amnezia-awg1"
echo app >"$S/build/amnezia-awg1/start.sh"
export GOAMNEZIA_CONTAINER_FS_DIR="$S/fx/cfs"
key rollback "$TASKS/rb-own.json"
answer "откат при чужом amnezia-awg1 — rc 0, OK" 0 ok OK
check "amnezia-awg1 не тронут: контекст сборки на месте, в W_LEFT его нет" \
    '[ "$(cat "$S/build/amnezia-awg1/start.sh")" = app ] && [ ! -e "$S/build/amnezia-awg2" ] && [ ! -e "$S/goamnezia" ] &&
     jq -e "[.warnings[].detail.left[]?] | index(\"container:amnezia-awg1\") == null" <<<"$last"' "rc=$rc $(shown_last)"

# H6–H7. Помеха при снятии (lib/ каталога продукта без права записи): отметка остаётся (partial), ответ rc 5 и
# changed true. Н-28: команда отката — последней и только при пустом остатке; её снятие не вышло — она возвращается
# из копии: ссылка, install.sh и lib/ на месте, повтор key-rollback — ею же (H6). Сбой установки с той же помехой (H7)
# тоже оставляет команду: тот же key-install — E_ROLLBACK_PENDING (К14.1), а не самолечение; откат ею доводит дело и
# снимает снимок Н-22 неудачной попытки. Под root права каталога не мешают — проверку пропускаем.
# cmd_ok — команда отката на стенде есть: ссылка, install.sh и lib/ каталога продукта.
cmd_ok() { [ -L "$S/bin/goamnezia" ] && [ -f "$S/goamnezia/install.sh" ] && [ -f "$S/goamnezia/lib/common.sh" ] \
    && [ -f "$S/goamnezia/lib/keyinstall.sh" ] && [ -f "$S/goamnezia/lib/keytask.py" ]; }
if [ "$(id -u)" = 0 ]; then
    printf '  – H6–H7, Н-28 пропущены: под root каталог без права записи снимается\n'
else
    stand h6
    CLEAN_H=$(snap)
    key install "$TASKS/v1.json"
    chmod 555 "$S/goamnezia/lib"
    key rollback "$TASKS/rb-own.json"
    answer "каталог продукта не снять — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
    check "changed true, в detail.left каталог продукта, отметка на месте (partial)" \
        'jq -e --arg d "dir:$S/goamnezia" ".changed == true and (.detail.left | index(\$d)) != null" <<<"$last" &&
         jq -e ".state == \"partial\"" "$S/goamnezia/.key-install.json"' "$(shown_last)"
    check "Н-28: снятие команды не вышло — она возвращена: ссылка, install.sh, lib/ целиком" \
        'cmd_ok && [ "$(cd "$S/goamnezia/lib" && find . | sort)" = "$(cd "$PKG/lib" && find . | sort)" ]' \
        "$(ls -la "$S/bin" "$S/goamnezia" 2>&1 | tr '\n' ' ' | head -c 500)"
    chmod 755 "$S/goamnezia/lib"
    key rollback "$TASKS/rb-own.json"
    answer "Н-28: помеха снята — повтор командой на ноде: rc 0, OK" 0 ok OK
    same "стенд как до установки" "$CLEAN_H"
    key_rb_pkg "$TASKS/rb-own.json"
    check "ещё повтор — OK, changed false" '[ "$rc" = 0 ] && jq -e ".code == \"OK\" and .changed == false" <<<"$last"' \
        "rc=$rc $(shown_last)"

    stand h7
    CLEAN_H=$(snap)
    mv "$S/upstream" "$S/fx/upstream"; mkdir "$S/upstream"
    # Н-22: попытка ставит curl (снимок её остатка — вне каталога продукта).
    printf 'base-files\nlibc6\n' >"$S/fx/dpkg"; printf 'base-files\ncurl\nlibc6\n' >"$S/fx/dpkg_now"
    export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg" GOAMNEZIA_DPKG_FIXTURE_NOW="$S/fx/dpkg_now"
    export GOAMNEZIA_KEY_STATE_DIR="$S/keystate"
    if key_bg "$TASKS/v1.json" files; then
        chmod 555 "$S/goamnezia/lib"
        bg_release
        answer "сбой профиля, каталог продукта не снять — E_INSTALL_FAILED, rc 5" 5 failed E_INSTALL_FAILED \
            '{"product":"goamnezia","step":"profile:awg2"}'
        check "changed true (rc 5), отметка partial, Н-28: команда отката на месте, снимок Н-22 есть" \
            'jq -e ".changed == true" <<<"$last" && jq -e ".state == \"partial\"" "$S/goamnezia/.key-install.json" &&
             cmd_ok && [ -f "$S/keystate/7f3a9c21d4e85b60.json" ]' "$(shown_last)"
        chmod 755 "$S/goamnezia/lib"
        rm -rf "$S/upstream"; mv "$S/fx/upstream" "$S/upstream"
        cp "$S/fx/dpkg_now" "$S/fx/dpkg"
        key install "$TASKS/v1.json"
        answer "команда отката есть — тот же key-install: E_ROLLBACK_PENDING, rc 3 (К14.1)" 3 refused \
            E_ROLLBACK_PENDING '{"iid":"7f3a9c21d4e85b60"}'
        key rollback "$TASKS/rb-own.json"
        answer "откат командой на ноде — rc 0, OK" 0 ok OK
        check "снимок Н-22 снят, W_LEFT — остаток попытки (curl), команды и отметки нет" \
            '[ ! -e "$S/keystate" ] && [ ! -e "$S/goamnezia" ] && [ ! -L "$S/bin/goamnezia" ] &&
             jq -e "[.warnings[] | select(.code == \"W_LEFT\") | .detail.left[]] == [\"pkg:curl\"]" <<<"$last"' \
            "$(shown_last) $(ls -la "$S/keystate" 2>&1 | head -c 200)"
        unset GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW GOAMNEZIA_KEY_STATE_DIR
        same "стенд как до установки" "$CLEAN_H"
        key install "$TASKS/v1.json"
        answer "та же установка — rc 0, OK" 0 ok OK
        check "ответ = V1" '[ "$(nokeys)" = "$V1_RES" ]' "$(nokeys)"
        key rollback "$TASKS/rb-own.json"
        answer "откат через ссылку — rc 0, OK" 0 ok OK
        same "стенд как до установки" "$CLEAN_H"
    else
        bad "установка не дошла до шага files" "$(tail -n 5 "$S/fx/bg.err" | tr '\n' ' ')"; bg_kill
    fi

    # Н-33: сбой rc 5 (каталог продукта не снять), откат с той же помехой — rc 5: снимок Н-22 на месте байт в байт (он
    # нужен повтору отката), тот же key-install — отказ E_ROLLBACK_PENDING, снимок не тронут; помеху сняли — повтор
    # отката rc 0: снимка и каталога снимков нет, W_LEFT — остаток попытки (curl).
    stand h7b
    CLEAN_H=$(snap)
    mv "$S/upstream" "$S/fx/upstream"; mkdir "$S/upstream"
    printf 'base-files\nlibc6\n' >"$S/fx/dpkg"; printf 'base-files\ncurl\nlibc6\n' >"$S/fx/dpkg_now"
    export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg" GOAMNEZIA_DPKG_FIXTURE_NOW="$S/fx/dpkg_now"
    export GOAMNEZIA_KEY_STATE_DIR="$S/keystate"
    ks="$S/keystate/7f3a9c21d4e85b60.json"
    if key_bg "$TASKS/v1.json" files; then
        chmod 555 "$S/goamnezia/lib"
        bg_release
        answer "Н-33: сбой профиля, каталог продукта не снять — E_INSTALL_FAILED, rc 5" 5 failed E_INSTALL_FAILED \
            '{"product":"goamnezia","step":"profile:awg2"}'
        KS=$(cat "$ks" 2>/dev/null)
        key rollback "$TASKS/rb-own.json"
        answer "Н-33: откат после сбоя, помеха на месте — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
        check "Н-33: откат rc 5 — снимок на месте байт в байт (pkgs_own curl), 0600, каталог 0700" \
            '[ -n "$KS" ] && [ "$(cat "$ks")" = "$KS" ] && jq -e ".pkgs_own == [\"curl\"]" "$ks" \
             && [ "$(mode_of "$ks")" = 600 ] && [ "$(mode_of "$S/keystate")" = 700 ]' \
            "$(ls -la "$S/keystate" 2>&1 | tr '\n' ' ') $(cat "$ks" 2>&1)"
        rm -rf "$S/upstream"; mv "$S/fx/upstream" "$S/upstream"
        cp "$S/fx/dpkg_now" "$S/fx/dpkg"
        key install "$TASKS/v1.json"
        answer "Н-33: тот же key-install — E_ROLLBACK_PENDING, rc 3" 3 refused E_ROLLBACK_PENDING '{"iid":"7f3a9c21d4e85b60"}'
        check "Н-33: отказ — снимок не тронут" '[ -n "$KS" ] && [ "$(cat "$ks")" = "$KS" ]' "$(cat "$ks" 2>&1)"
        chmod 755 "$S/goamnezia/lib"
        key rollback "$TASKS/rb-own.json"
        answer "Н-33: помеха снята — повтор отката rc 0, OK" 0 ok OK
        check "Н-33: снимок и каталог снимков сняты; W_LEFT — остаток попытки (curl)" \
            '[ ! -e "$S/keystate" ] && jq -e "[.warnings[] | select(.code == \"W_LEFT\") | .detail.left[]] == [\"pkg:curl\"]" <<<"$last"' \
            "$(shown_last) $(ls -la "$S/keystate" 2>&1 | head -c 200)"
        unset GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW GOAMNEZIA_KEY_STATE_DIR
        same "Н-33: стенд как до установки" "$CLEAN_H"
    else
        bad "Н-33: установка не дошла до шага files" "$(tail -n 5 "$S/fx/bg.err" | tr '\n' ' ')"; bg_kill
        unset GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW GOAMNEZIA_KEY_STATE_DIR
    fi

    # Н-28. Помеха вне команды отката (каталог stuck без права записи): rc 5, в detail.left каталог продукта, команда
    # на месте и запускается — помеха не снята, повтор снова rc 5. Помеху убрали — повтор командой: rc 0, нет
    # каталога, ссылки, отметки и снимка Н-22; ещё повтор — OK, changed false.
    stand h28
    CLEAN_H=$(snap)
    key install "$TASKS/v1.json"
    mkdir "$S/goamnezia/stuck"; echo x >"$S/goamnezia/stuck/f"; chmod 500 "$S/goamnezia/stuck"
    # Снимок Н-22 неудачной попытки этого iid (как после сбоя с пакетами): повтор с пустым остатком его снимает.
    export GOAMNEZIA_KEY_STATE_DIR="$S/keystate"
    mkdir -m 700 "$S/keystate"
    printf '{"iid":"7f3a9c21d4e85b60","images_own":[],"pkgs_own":[]}\n' >"$S/keystate/7f3a9c21d4e85b60.json"
    chmod 600 "$S/keystate/7f3a9c21d4e85b60.json"
    key rollback "$TASKS/rb-own.json"
    answer "Н-28: помеха в каталоге продукта — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
    check "Н-28: в detail.left каталог продукта; команда отката, отметка (partial) и снимок Н-22 на месте" \
        'jq -e --arg d "dir:$S/goamnezia" ".changed == true and (.detail.left | index(\$d)) != null" <<<"$last" &&
         cmd_ok && jq -e ".state == \"partial\"" "$S/goamnezia/.key-install.json" &&
         [ -f "$S/keystate/7f3a9c21d4e85b60.json" ]' "$(shown_last) $(ls -la "$S/bin" "$S/goamnezia" 2>&1 | tr '\n' ' ' | head -c 400)"
    key rollback "$TASKS/rb-own.json"
    answer "Н-28: команда запускается; помеха не снята — повтор снова rc 5" 5 failed E_ROLLBACK_FAILED
    check "Н-28: повтор — тот же left, команда на месте" \
        'jq -e --arg d "dir:$S/goamnezia" "(.detail.left | index(\$d)) != null" <<<"$last" && cmd_ok' "$(shown_last)"
    chmod 700 "$S/goamnezia/stuck"
    key rollback "$TASKS/rb-own.json"
    answer "Н-28: помеха снята — повтор командой: rc 0, OK" 0 ok OK
    check "Н-28: changed true; нет каталога продукта, ссылки, отметки и снимка Н-22" \
        'jq -e ".changed == true" <<<"$last" && [ ! -e "$S/goamnezia" ] && [ ! -L "$S/bin/goamnezia" ] &&
         [ ! -e "$S/keystate" ]' "$(shown_last)"
    same "Н-28: стенд как до установки" "$CLEAN_H"
    key_rb_pkg "$TASKS/rb-own.json"
    answer "Н-28: ещё повтор — rc 0, OK" 0 ok OK
    check "Н-28: changed false" 'jq -e ".changed == false" <<<"$last"' "$(shown_last)"
    unset GOAMNEZIA_KEY_STATE_DIR

    # Н-28, вариант: команды на ноде нет (ссылку убрали) — повтор из копии дерева продукта: rc 0, чисто.
    stand h28b
    CLEAN_H=$(snap)
    key install "$TASKS/v1.json"
    mkdir "$S/goamnezia/stuck"; echo x >"$S/goamnezia/stuck/f"; chmod 500 "$S/goamnezia/stuck"
    key rollback "$TASKS/rb-own.json"
    answer "Н-28: помеха — rc 5" 5 failed E_ROLLBACK_FAILED
    mkdir "$TMP/h28copy"; cp -R "$S/goamnezia/install.sh" "$S/goamnezia/lib" "$TMP/h28copy/"
    rm -f "$S/bin/goamnezia"
    chmod 700 "$S/goamnezia/stuck"
    "$BASH5" "$TMP/h28copy/install.sh" --action=key-rollback --json <"$TASKS/rb-own.json" >"$OUT" 2>"$ERR"; rc=$?
    last=$(tail -n 1 "$OUT"); nlines=$(wc -l <"$OUT" | tr -d ' ')
    answer "Н-28: команды нет — повтор из копии дерева: rc 0, OK" 0 ok OK
    same "Н-28: стенд как до установки" "$CLEAN_H"

    # Р5-1 (Н-28): ссылку команды не снять (каталог ссылок без права записи) — в detail.left она сама
    # (file:<каталог>/goamnezia) и каталог продукта; команда возвращена. Помеху убрали — повтор командой: rc 0, чисто.
    stand h28c
    CLEAN_H=$(snap)
    key install "$TASKS/v1.json"
    chmod u-w "$S/bin"
    key rollback "$TASKS/rb-own.json"
    answer "Р5-1: ссылку команды не снять — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
    check "Р5-1: в detail.left ссылка file:<каталог>/goamnezia и каталог продукта; команда отката на месте" \
        'jq -e --arg f "file:$S/bin/goamnezia" --arg d "dir:$S/goamnezia" \
            ".changed == true and (.detail.left | index(\$f)) != null and (.detail.left | index(\$d)) != null" \
            <<<"$last" && cmd_ok' "$(shown_last)"
    chmod u+w "$S/bin"
    key rollback "$TASKS/rb-own.json"
    answer "Р5-1: помеха снята — повтор командой: rc 0, OK" 0 ok OK
    same "Р5-1: стенд как до установки" "$CLEAN_H"
fi

# H8. Таймеры и службы продукта откат останавливает первыми — до профилей (тик посреди снятия ждал бы замка и
# создал бы заново каталог продукта или журнал). Порядок — чтением _gk_remove_all.
remove_order_ok() {
    local body t u p
    body=$(sed -n '/^_gk_remove_all() {/,/^}/p' "$ROOT/lib/keyinstall.sh")
    t=$(grep -n 'timers_remove' <<<"$body" | head -n 1 | cut -d: -f1)
    u=$(grep -n 'systemctl disable --now' <<<"$body" | head -n 1 | cut -d: -f1)
    p=$(grep -n 'amnezia_profile_remove' <<<"$body" | head -n 1 | cut -d: -f1)
    [ -n "$t" ] && [ -n "$u" ] && [ -n "$p" ] && [ "$t" -lt "$p" ] && [ "$u" -lt "$p" ]
}
check "снятие: таймеры и службы — до профилей" remove_order_ok
# Н-24, Р5-2: daemon-reload и reset-failed своих юнитов — в конце снятия: после _gk_site_remove (за ним website_wipe
# снимает goamnezia-cert-renew), до снятия команды (stop служб таймеров и reset-failed в самом timers_remove —
# tests/test_timers_dryrun.sh).
reset_failed_ok() {
    local body s d r c
    body=$(sed -n '/^_gk_remove_all() {/,/^}/p' "$ROOT/lib/keyinstall.sh")
    s=$(grep -n '^ *_gk_site_remove *$' <<<"$body" | tail -n 1 | cut -d: -f1)
    d=$(grep -n 'systemctl daemon-reload' <<<"$body" | tail -n 1 | cut -d: -f1)
    r=$(grep -n "systemctl reset-failed 'goamnezia-\*'" <<<"$body" | tail -n 1 | cut -d: -f1)
    c=$(grep -n '_gk_cmd_remove "\$left"' <<<"$body" | tail -n 1 | cut -d: -f1)
    [ -n "$s" ] && [ -n "$d" ] && [ -n "$r" ] && [ -n "$c" ] && [ "$s" -lt "$d" ] && [ "$d" -lt "$r" ] && [ "$r" -lt "$c" ]
}
check "Н-24, Р5-2: снятие — daemon-reload, затем reset-failed goamnezia-* — после _gk_site_remove, до снятия команды" \
    reset_failed_ok

# H9. Долгоживущий процесс, запущенный установкой (как воркер зеркала или раздача через nohup), не получает ни
# замок key-install.lock, ни stdout goInstaller: ответ приходит сразу, следующий вызов — не E_BUSY. Процесс
# порождает подменённый python keytask на шаге записи реестра (внутри замка).
spawn_py() {
    SPAWN="$S/fx/spawn.pid"
    printf '#!/bin/sh\ncase "$*" in *"registry write"*) sleep 60 </dev/null >/dev/null 2>&1 & echo $! >>"%s" ;; esac\nexec python3 "$@"\n' \
        "$SPAWN" >"$S/fx/py"
    chmod +x "$S/fx/py"
}
spawn_alive() { [ -s "$SPAWN" ] && kill -0 "$(head -n 1 "$SPAWN")" 2>/dev/null; }
stand h9
spawn_py
GOAMNEZIA_KEY_PYTHON="$S/fx/py" GOAMNEZIA_LOCAL_TREE="$PKG" GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=ru \
    "$BASH5" "$PKG/bootstrap.sh" --action=key-install --json <"$TASKS/v1.json" >"$OUT" 2>"$ERR"
key install "$TASKS/v1.json"
answer "повтор, пока жив процесс первой установки, — OK, не E_BUSY: замок ему не достался" 0 ok OK
check "процесс первой установки при этом жив" spawn_alive
[ -s "$SPAWN" ] && while read -r spid; do kill "$spid" 2>/dev/null; done <"$SPAWN"
stand h9b
spawn_py
t0=$(date +%s)
GOAMNEZIA_KEY_PYTHON="$S/fx/py" GOAMNEZIA_LOCAL_TREE="$PKG" GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=ru \
    "$BASH5" "$PKG/bootstrap.sh" --action=key-install --json <"$TASKS/v1.json" 2>"$ERR" | cat >"$OUT"
t1=$(date +%s)
last=$(tail -n 1 "$OUT")
check "процесс установки жив, а ответ через канал пришёл сразу ($((t1 - t0)) с): stdout ему не достался" \
    'spawn_alive && [ $((t1 - t0)) -lt 40 ] && jq -e ".code == \"OK\"" <<<"$last" >/dev/null' "$(head -c 200 <<<"$last")"
[ -s "$SPAWN" ] && while read -r spid; do kill "$spid" 2>/dev/null; done <"$SPAWN"

# P-e. Ребёнок с открытым fd 2 (stderr не закрыт, как у демона, запущенного прямо в фоне). Поток ошибок goInstaller
# ему не достаётся: keytask идёт со stderr в /dev/null (_gk_py), а долгоживущие службы продукта — панель, nginx,
# docker, certbot — запускает systemd, не установка. stdout и stderr вызова закрываются сразу после ответа (SSH
# goInstaller ждёт конца обоих).
spawn_py_fd2() {
    SPAWN="$S/fx/spawn.pid"
    printf '#!/bin/sh\ncase "$*" in *"registry write"*) sleep 60 </dev/null >/dev/null & echo $! >>"%s" ;; esac\nexec python3 "$@"\n' \
        "$SPAWN" >"$S/fx/py"
    chmod +x "$S/fx/py"
}
stand h9c
spawn_py_fd2
t0=$(date +%s)
{ GOAMNEZIA_KEY_PYTHON="$S/fx/py" GOAMNEZIA_LOCAL_TREE="$PKG" GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=ru \
    "$BASH5" "$PKG/bootstrap.sh" --action=key-install --json <"$TASKS/v1.json" 2>&1 >&3 3>&- | cat >"$ERR"; } 3>&1 \
    | cat >"$OUT"
t1=$(date +%s)
last=$(tail -n 1 "$OUT")
check "P-e: ребёнок с открытым fd 2 жив, а stdout и stderr закрылись сразу ($((t1 - t0)) с)" \
    'spawn_alive && [ $((t1 - t0)) -lt 40 ] && jq -e ".code == \"OK\"" <<<"$last" >/dev/null' "$(head -c 200 <<<"$last")"
[ -s "$SPAWN" ] && while read -r spid; do kill "$spid" 2>/dev/null; done <"$SPAWN"

# H10 (Н-20, живой стенд). Временные файлы продукта — с признаком продукта и pid хозяина в имени; откат снимает
# брошенные убитыми процессами: только по шаблону, свои, не ссылки, хозяина нет. Живые, чужие и ссылки — остаются.
# G5: и с `2>/dev/null` внутри подстановки; старые имена goamnezia_<метка>.XXXXXXXX без pid уборка тоже не узнаёт —
# их нет в файлах пути ключа (templates_lib.sh и backup.sh — загрузка шаблона с GitHub и резервная копия, ключ их
# не зовёт).
PLAIN_RE='\$\(mktemp( -d)?( 2>/dev/null)?\)'
OLD_RE='mktemp( -d)? "\$\{TMPDIR:-/tmp\}/goamnezia_'
KEY_PATH_SH=("$ROOT"/lib/{common,deps,docker,website,keyinstall,amnezia}.sh "$ROOT/install.sh" "$ROOT/bootstrap.sh")
no_plain_mktemp() { ! grep -nE "$PLAIN_RE" "$ROOT"/lib/*.sh "$ROOT/install.sh" "$ROOT/bootstrap.sh"; }
check "Н-20: в lib/*.sh и install.sh нет mktemp без шаблона (общее имя tmp.XXXXXXXXXX)" no_plain_mktemp \
    "$(grep -nE "$PLAIN_RE" "$ROOT"/lib/*.sh "$ROOT/install.sh" "$ROOT/bootstrap.sh" | head -n 3)"
no_old_tmp_name() { ! grep -nE "$OLD_RE" "${KEY_PATH_SH[@]}"; }
check "Н-20: на пути ключа нет временных имён goamnezia_<метка> без pid хозяина" no_old_tmp_name \
    "$(grep -nE "$OLD_RE" "${KEY_PATH_SH[@]}" | head -n 3)"
stand h10
key install "$TASKS/v1.json"
mkdir -p "$S/tmp"
sleep 0 & DEAD=$!; wait "$DEAD"
: >"$S/tmp/goamnezia-build.$DEAD.AbC123"
mkdir "$S/tmp/goamnezia-build.$DEAD.DdD456" && : >"$S/tmp/goamnezia-build.$DEAD.DdD456/x"
: >"$S/shm/.gacap.$DEAD.AbCdEf12"
: >"$S/tmp/goamnezia-build.$$.LiVe12"
: >"$S/tmp/tmp.Foreign123"
: >"$S/fx/target"; ln -s "$S/fx/target" "$S/tmp/goamnezia-x.$DEAD.LnK123"
TMPDIR="$S/tmp" key rollback "$TASKS/rb-own.json"
answer "откат с брошенными временными файлами — OK" 0 ok OK
tmp_swept() {
    [ ! -e "$S/tmp/goamnezia-build.$DEAD.AbC123" ] && [ ! -e "$S/tmp/goamnezia-build.$DEAD.DdD456" ] \
        && [ ! -e "$S/shm/.gacap.$DEAD.AbCdEf12" ] && [ -e "$S/tmp/goamnezia-build.$$.LiVe12" ] \
        && [ -e "$S/tmp/tmp.Foreign123" ] && [ -L "$S/tmp/goamnezia-x.$DEAD.LnK123" ] && [ -e "$S/fx/target" ]
}
check "Н-20: брошенные (файл, каталог, секретный) сняты; живой, чужой, ссылка и её цель — на месте" tmp_swept \
    "$(ls -A "$S/tmp" "$S/shm" | tr '\n' ' ')"

# H11: SIGTERM during key-install (e.g. needrestart) right after awg3 profile install leaves
# config.json with installed:false, .key-install.json with state:installing, and symlink intact.
# Dry-run docker_rm does not mutate .state fixtures, so live docker stop/rm + network rm are tested
# in tests/test_apt_batch_and_diag.sh; here we verify SIGTERM trap cleanup and end-to-end rollback.
stand h11
jq -c '.product.profiles = [{"profile":"awg3","line":"3.1","port":443,"preset":"quic"}] | .product.users = [{"name":"k-7f3a9c21-awg3-v4","profile":"awg3","family":4}]' \
    "$TASKS/v1.json" >"$TASKS/v1-awg3.json"
if key_bg "$TASKS/v1-awg3.json" keys; then
    jq '.installed = false' "$S/goamnezia/config.json" >"$S/goamnezia/config.json.tmp" \
        && mv "$S/goamnezia/config.json.tmp" "$S/goamnezia/config.json"
    jq '.state = "installing"' "$S/goamnezia/.key-install.json" >"$S/goamnezia/.key-install.json.tmp" \
        && mv "$S/goamnezia/.key-install.json.tmp" "$S/goamnezia/.key-install.json"
    kill -TERM "$BG" 2>/dev/null
    wait "$BG"; sig_rc=$?
    rm -f "$HOLD" "$HOLD.at"
    check "H11: SIGTERM exits 143 and wipes temp .gk.* immediately" \
        '[ "$sig_rc" = 143 ] && [ -z "$(find "$S/shm" -name ".gk.*")" ]' \
        "sig_rc=$sig_rc shm=$(ls -A "$S/shm" | tr '\n' ' ')"
    check "H11: interrupted state matches incident (installed:false, state:installing, symlink intact)" \
        'jq -e ".installed == false" "$S/goamnezia/config.json" &&
         jq -e ".state == \"installing\" and .profiles == [\"awg3\"]" "$S/goamnezia/.key-install.json" &&
         [ -L "$S/bin/goamnezia" ]'
    key rollback "$TASKS/rb-own.json"
    answer "H11: key-rollback cleans interrupted awg3 install — OK" 0 ok OK
    check "H11: /opt/goamnezia, symlink and awg3 build context gone" \
        '[ ! -e "$S/goamnezia" ] && [ ! -L "$S/bin/goamnezia" ] && [ ! -e "$S/build/amnezia-awg3" ]' \
        "$(ls -A "$S" "$S/bin" "$S/build" 2>&1 | tr '\n' ' ')"
else
    bad "H11: install did not reach keys hold point"; bg_kill
fi

# H12: Variant where SIGTERM interrupted before config.json recorded awg3 installed_at.
stand h12
if key_bg "$TASKS/v1-awg3.json" keys; then
    jq '.installed = false | .profiles = {}' "$S/goamnezia/config.json" >"$S/goamnezia/config.json.tmp" \
        && mv "$S/goamnezia/config.json.tmp" "$S/goamnezia/config.json"
    jq '.state = "installing"' "$S/goamnezia/.key-install.json" >"$S/goamnezia/.key-install.json.tmp" \
        && mv "$S/goamnezia/.key-install.json.tmp" "$S/goamnezia/.key-install.json"
    kill -TERM "$BG" 2>/dev/null
    wait "$BG"; sig_rc=$?
    rm -f "$HOLD" "$HOLD.at"
    key rollback "$TASKS/rb-own.json"
    answer "H12: key-rollback cleans interrupted install without installed_at — OK" 0 ok OK
    check "H12: SIGTERM exited 143, temp dir, /opt/goamnezia and symlink removed" \
        '[ "$sig_rc" = 143 ] && [ -z "$(find "$S/shm" -name ".gk.*")" ] &&
         [ ! -e "$S/goamnezia" ] && [ ! -L "$S/bin/goamnezia" ] && [ ! -e "$S/build/amnezia-awg3" ]' \
        "sig_rc=$sig_rc $(ls -A "$S" "$S/bin" "$S/build" 2>&1 | tr '\n' ' ')"
else
    bad "H12: install did not reach keys hold point"; bg_kill
fi

# ══════════════════════════════════════════════════════════════════════════════
section "I. Режимы с доменом (lite_site, pro): сайт из пакета, сертификат, панель (EXIT-NODE-KEY-2)"
# Пакет узла: компонент site-template рядом с goamnezia (К0 п. 1 и 5) — index.html и файлы сайта, .template-id, README
# и ссылка наружу (её быть в веб-корне не должно). Подставные download_template и pick_random_template_id пишут свой
# вызов в tpl.log: сайт берётся из пакета, а не из каталога на GitHub.
PKGD="$TMP/pkgd"; mkdir -p "$PKGD"; cp -R "$PKG" "$PKGD/goamnezia"
TPLLOG="$TMP/tpl.log"; : >"$TPLLOG"
printf '\ndownload_template() { echo "download_template $*" >>"%s"; return 1; }\npick_random_template_id() { echo "pick_random_template_id $*" >>"%s"; return 1; }\n' \
    "$TPLLOG" "$TPLLOG" >>"$PKGD/goamnezia/lib/templates_lib.sh"
TPLID=h5up_aerial
# mksite <каталог> <строка .template-id> [без index.html: noindex]
mksite() {
    rm -rf "$1"; mkdir -p "$1/css"
    [ "${3:-}" = noindex ] || printf '<!doctype html><html><head><link rel="stylesheet" href="css/s.css"></head><body>ok</body></html>\n' >"$1/index.html"
    printf 'body{}\n' >"$1/css/s.css"
    printf '# readme\n' >"$1/README.md"
    printf '%s\n' "$2" >"$1/.template-id"
    ln -s /etc/hosts "$1/leak"
}
mksite "$PKGD/site-template" "$TPLID"
mkdir -p "$TMP/pk-nodir" "$TMP/pk-link"
mksite "$TMP/pk-noidx/site-template" "$TPLID" noindex
mksite "$TMP/pk-badid/site-template" "Bad ID"
mksite "$TMP/pk-longid/site-template" "$(printf 'a%.0s' $(seq 1 65))"
ln -s "$PKGD/site-template" "$TMP/pk-link/site-template"
dtask() { jq -c --arg d "$1" --arg m "$2" --arg dom "$3" --arg t "${4:-random}" \
    '.pkg_dir = $d | .product.mode = $m | .product.domain = $dom | .product.site = {"template": $t}' "$TASKS/v1.json"; }
dtask "$PKGD" lite_site vpn.example.com | jq -c '.product.profiles[0].port = 40443' >"$TASKS/ls.json"
dtask "$PKGD" pro pro.example.com "$TPLID" >"$TASKS/pro-ok.json"
for v in nodir noidx badid longid link; do
    dtask "$TMP/pk-$v" lite_site vpn.example.com | jq -c '.product.profiles[0].port = 40443' >"$TASKS/ls-$v.json"
done
dtask "$PKGD" lite_site vpn.example.com h5up_alpha | jq -c '.product.profiles[0].port = 40443' >"$TASKS/ls-otherid.json"
printf '{"contract":1,"iid":"7f3a9c21d4e85b60","id":"goamnezia"}' >"$TASKS/rb-ls.json"

# dstand <имя> [ipv6 0|1] — стенд с доменом: Let's Encrypt, ACME и /proc (IPv6) — на стенде; certbot — подставной
# (GOAMNEZIA_DRY_CERTBOT=issue кладёт сертификат, как настоящий).
dstand() {
    stand "$1"
    mkdir -p "$S/fx/proc/net" "$S/fx/proc/sys/net/ipv6/conf/all"
    printf '00000000000000000000000000000001 01 80 10 80       lo\n' >"$S/fx/proc/net/if_inet6"
    if [ "${2:-1}" = 1 ]; then echo 0; else echo 1; fi >"$S/fx/proc/sys/net/ipv6/conf/all/disable_ipv6"
    export GOAMNEZIA_LE_DIR="$S/le" GOAMNEZIA_ACME_ROOT="$S/acme" GOAMNEZIA_PROC_ROOT="$S/fx/proc"
    export GOAMNEZIA_DRY_CERTBOT=issue
    # Н-27: журнал и рабочий каталог certbot (как /var/log/letsencrypt и /var/lib/letsencrypt); /var/log и /var/lib
    # на ноде есть всегда.
    mkdir -p "$S/varlog" "$S/varlib"
    export GOAMNEZIA_LE_LOG_DIR="$S/varlog/letsencrypt" GOAMNEZIA_LE_WORK_DIR="$S/varlib/letsencrypt"
}
KPKG="$PKGD/goamnezia"

# ── сайта в пакете нет или он не тот — E_PKG_MISSING до любых изменений (К4 п. 16)
dref() { local name="$1"; shift; dstand "$name"; refusal_body "$@"; }
refusal_body() {
    local what="$1" task="$2" prep="${3:-}" before
    [ -n "$prep" ] && eval "$prep"
    before=$(snap)
    key install "$task"
    answer "$what — E_PKG_MISSING, rc 3" 3 refused E_PKG_MISSING '{"name":"site-template"}'
    same "$what — следов нет (и каталога замков)" "$before"
}
dref i1 "нет каталога site-template" "$TASKS/ls-nodir.json"
check "сообщение называет компонент" 'jget .message | grep -q "site-template"' "$(jget .message)"
dref i2 "нет index.html" "$TASKS/ls-noidx.json"
dref i3 ".template-id не по К3.4" "$TASKS/ls-badid.json"
dref i4 ".template-id длиннее 64 знаков" "$TASKS/ls-longid.json"
dref i5 "site.template не совпал с .template-id" "$TASKS/ls-otherid.json"
check "P-h: компонент есть, но не годится — сообщение так и говорит (не «нет компонента»)" \
    'jget .message | grep -qF "Компонент site-template в пакете отсутствует или не годится"' "$(jget .message)"
dref i6 "site-template — ссылка" "$TASKS/ls-link.json"
dref i7 "К4: п. 16 раньше п. 17 — продукт стоит, а сайта нет" "$TASKS/ls-nodir.json" \
    'mkdir -p "$S/goamnezia" && printf "{\"installed\":true}\n" >"$S/goamnezia/config.json"'
check "ни download_template, ни GitHub при отказах" '[ ! -s "$TPLLOG" ] && [ "$(netcalls)" = 0 ]' "$(head -c 300 "$TPLLOG")"

# ── lite_site: установка
dstand ia
CLEAN_I=$(snap)
key install "$TASKS/ls.json"
answer "lite_site: rc 0, одна строка К9.1" 0 ok OK
check "mode lite_site, домен задания" 'jq -e ".mode == \"lite_site\" and .domain == \"vpn.example.com\" and .changed == true and .replayed == false" <<<"$last"' "$(shown_last)"
IPORTS='[{"proto":"tcp","port":443,"bind":"public","role":"site","note":"nginx"},{"proto":"tcp","port":80,"bind":"public","role":"acme","note":"nginx"},{"proto":"udp","port":40443,"bind":"public","role":"awg","note":"awg2"},{"proto":"tcp","port":1985,"bind":"loopback","role":"panel","note":"goamnezia-admin"}]'
check "ports (К11.1, К11.3): 443 site, 80 acme, UDP профиля, 1985 panel на петле — и только они" \
    '[ "$(jq -c .ports <<<"$last")" = "$IPORTS" ]' "$(jq -c .ports <<<"$last")"
check "реестр К11.2 = ports ответа" 'jq -e --argjson p "$IPORTS" ".owner == \"goamnezia\" and .ports == \$p" "$S/ports/goamnezia.json"' \
    "$(cat "$S/ports/goamnezia.json" 2>/dev/null)"
check "access: один вход в панель — https://<домен>/<путь>/, admin, пароль 20 знаков" \
    'jq -e "(.access | length) == 1 and .access[0].kind == \"panel\" and (.access[0] | keys == [\"kind\",\"login\",\"password\",\"url\"]) and (.access[0].url | test(\"^https://vpn\\\\.example\\\\.com/[A-Za-z0-9_-]{6,160}/$\")) and .access[0].login == \"admin\" and (.access[0].password | test(\"^[A-Za-z0-9]{20}$\"))" <<<"$last"' \
    "$(jq -c '.access | map(.password = "<pw>" | .url = (.url | sub("/[^/]+/$"; "/<path>/")))' <<<"$last" 2>/dev/null)"
check "сообщение: профилей — 1, ключей — 1 (порты сайта и панели — не профили)" 'jget .message | grep -qF "профилей — 1, ключей — 1"' "$(jget .message)"
PW=$(jget '.access[0].password'); PURL=$(jget '.access[0].url'); PPATH=${PURL#https://vpn.example.com/}; PPATH=${PPATH%/}
check "пароль панели — нигде на стенде, в stderr, аргументах jq и журналах" \
    '[ -n "$PW" ] && ! grep -rqF "$PW" "$S" "$ERR" "$JQLOG" "$NETLOG"' "$(grep -rlF "$PW" "$S" "$ERR" "$JQLOG" 2>/dev/null | head -n 3)"
check "адрес панели — не в stderr, аргументах jq, журналах, отметке и реестре" \
    '[ -n "$PPATH" ] && [ -s "$JQLOG" ] && ! grep -qF "$PPATH" "$ERR" "$JQLOG" "$S/goamnezia.log" "$S/audit.log" "$S/goamnezia/.key-install.json" "$S/ports/goamnezia.json" 2>/dev/null' \
    "$(grep -lF "$PPATH" "$ERR" "$JQLOG" "$S/goamnezia.log" "$S/audit.log" "$S/goamnezia/.key-install.json" 2>/dev/null)"
check "рабочих файлов со входом не осталось (access.json)" '[ -z "$(find "$S" -name access.json 2>/dev/null)" ]'
check "сайт из пакета: index.html и css на месте, .goamnezia_template_id = .template-id, служебного нет" \
    '[ -f "$S/site/index.html" ] && [ -f "$S/site/css/s.css" ] && [ "$(cat "$S/site/.goamnezia_template_id")" = "$TPLID" ] && [ ! -e "$S/site/.template-id" ] && [ ! -e "$S/site/README.md" ] && [ ! -L "$S/site/leak" ] && [ ! -e "$S/site/leak" ]' \
    "$(ls -A "$S/site" | tr '\n' ' ')"
check "config.json: шаблон из пакета, сертификат letsencrypt, режим lite_site" \
    'jq -e --arg t "$TPLID" ".site.template_id == \$t and .site.cert == \"letsencrypt\" and .mode == \"lite_site\" and .domain == \"vpn.example.com\" and .panel.password_pending != true" "$S/goamnezia/config.json"' \
    "$(jq -c '{site, mode, domain}' "$S/goamnezia/config.json" 2>/dev/null)"
check "без download_template, pick_random_template_id и GitHub" '[ ! -s "$TPLLOG" ] && [ "$(netcalls)" = 0 ] && ! grep -qi github "$NETLOG"' \
    "$(head -c 300 "$TPLLOG") $(head -c 300 "$NETLOG")"
check "сертификат выпущен (подставной certbot): live/vpn.example.com" '[ -e "$S/le/live/vpn.example.com/fullchain.pem" ] && grep -q "DRY: certbot certonly" "$ERR"'
CONF_I="$S/nginx/sites-available/goamnezia"
check "IPv6 на ноде: vhost слушает [::]:443 и [::]:80" 'grep -qE "^\s*listen \[::\]:443 ssl" "$CONF_I" && grep -qE "^\s*listen \[::\]:80;" "$CONF_I"' "$(grep -n listen "$CONF_I" 2>/dev/null)"
check "отметка: режим, домен и что было до установки (сертификата не было)" \
    'jq -e ".mode == \"lite_site\" and .domain == \"vpn.example.com\" and .cert_before == false and .le_before == false and .site_root_before == true and .nginx_sa_before == false" "$S/goamnezia/.key-install.json"' \
    "$(jq -c 'del(.digest)' "$S/goamnezia/.key-install.json" 2>/dev/null)"
cp "$OUT" "$S/fx/first.out"
INSTALLED_I=$(snap)

# ── повтор: тот же ответ без входа, без выпуска сертификата и перезапусков (К14.1)
key install "$TASKS/ls.json"
answer "повтор lite_site — OK" 0 ok OK
check "replayed true, changed false, access [] (пароль отдан один раз), ports — те же" \
    'jq -e --argjson p "$IPORTS" ".replayed == true and .changed == false and .access == [] and .ports == \$p" <<<"$last"' "$(shown_last)"
check "повтор: certbot не звали, nginx и службы не трогали" '! grep -Eq "DRY: (certbot|systemctl|nginx)" "$ERR"' "$(grep -E 'DRY: (certbot|systemctl|nginx)' "$ERR" | head -n 3)"
same "повтор: на ноде ничего не поменялось (и сертификат тот же)" "$INSTALLED_I"

# ── откат: vhost, сайт, сертификат, хук и таймер продления — сняты; стенд — как до установки
key rollback "$TASKS/rb-ls.json"
answer "key-rollback lite_site — OK" 0 ok OK
check "changed true, предупреждений нет" 'jq -e ".changed == true and .warnings == [] and .access == []" <<<"$last"' "$(shown_last)"
same "после отката стенд — как до установки (vhost, веб-корни, сертификат, каталоги nginx и Let's Encrypt)" "$CLEAN_I"

# ── сбой выпуска сертификата: rc 4, шаг cert, всё снято (К10, К14)
dstand ib
CLEAN_IB=$(snap)
GOAMNEZIA_DRY_CERTBOT=fail key install "$TASKS/ls.json"
answer "certbot отказал — E_INSTALL_FAILED rc 4, шаг cert" 4 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"cert"}'
check "сбой: access [] и ports []" 'jq -e ".access == [] and .ports == []" <<<"$last"' "$(shown_last)"
same "сбой сертификата: всё снято, стенд — как до установки" "$CLEAN_IB"

# ── Н-30: сбой на cert снял установку целиком — каталог замков тоже, с отметкой проверки зависимостей (deps-core.ok:
#    lib/deps.sh пишет её на Linux; на стенде — подкладываем, пока установка стоит на точке files).
dstand n30
CLEAN_N30=$(snap)
if GOAMNEZIA_DRY_CERTBOT=fail key_bg "$TASKS/ls.json" files; then
    printf '1\nfp\n' >"$S/run/deps-core.ok"
    bg_release
else bad "Н-30: установка не дошла до точки files"; bg_kill; fi
answer "Н-30: certbot отказал — E_INSTALL_FAILED rc 4, шаг cert" 4 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"cert"}'
check "Н-30: каталога замков нет (deps-core.ok снят с ним)" '[ ! -e "$S/run" ]' "$(ls -la "$S/run" 2>&1 | tr '\n' ' ')"
same "Н-30: стенд как до установки" "$CLEAN_N30"

# ── kill -9 после выпуска сертификата (команда отката уже есть): key-install отказывает E_ROLLBACK_PENDING, ничего не
#    трогая; key-rollback снимает сайт, vhost и сертификат брошенной установки — стенд как до неё (К7.2, К14)
dstand id
CLEAN_ID=$(snap)
if key_bg "$TASKS/ls.json" panel; then bg_kill; else bad "установка не дошла до шага panel"; bg_kill; fi
check "kill -9 на шаге panel: сайт, vhost и сертификат уже на стенде" \
    '[ -e "$S/le/live/vpn.example.com/fullchain.pem" ] && [ -f "$S/nginx/sites-available/goamnezia" ] && [ -f "$S/site/index.html" ]'
key install "$TASKS/ls.json"
answer "key-install после kill -9 на шаге panel — E_ROLLBACK_PENDING, rc 3" 3 refused E_ROLLBACK_PENDING '{"iid":"7f3a9c21d4e85b60"}'
key rollback "$TASKS/rb-ls.json"
answer "откат брошенной установки — OK" 0 ok OK
same "откат после kill -9: сайт, vhost и сертификат сняты, стенд — как до установки" "$CLEAN_ID"

# ── kill -9 на шаге files (команды отката ещё нет): тот же key-install снимает брошенное (самоисцеление, отметка
#    режима с доменом наследуется) и ставит заново; откат после — стенд как до установки
dstand ie
CLEAN_IE=$(snap)
if key_bg "$TASKS/ls.json" files; then bg_kill; else bad "установка не дошла до шага files"; bg_kill; fi
key install "$TASKS/ls.json"
answer "тот же key-install после kill -9 на шаге files — rc 0, OK" 0 ok OK
check "самоисцеление: changed true, один вход в панель, ports — как у обычной установки" \
    'jq -e --argjson p "$IPORTS" ".changed == true and (.access | length) == 1 and .ports == \$p" <<<"$last"' "$(shown_last)"
check "самоисцеление: отметка — что было до брошенной установки (сертификата и Let's Encrypt не было)" \
    'jq -e ".mode == \"lite_site\" and .cert_before == false and .le_before == false" "$S/goamnezia/.key-install.json"'
key rollback "$TASKS/rb-ls.json"
answer "откат после самоисцеления — OK" 0 ok OK
same "самоисцеление и откат: стенд — как до установки" "$CLEAN_IE"

# ── pro без IPv6 на ноде; до установки — свой Let's Encrypt с чужим сертификатом и ссылка default у nginx
dstand ic 0
mkdir -p "$S/le/live/other.example.com" "$S/le/archive/other.example.com" "$S/le/renewal" \
    "$S/le/renewal-hooks/deploy" "$S/le/renewal-hooks/pre" "$S/le/renewal-hooks/post" \
    "$S/le/accounts/acme-v02.api.letsencrypt.org/directory/feedface" "$S/nginx/sites-available" "$S/nginx/sites-enabled"
# Учётная запись certbot уже есть (Q8): certbot берёт её, откат её не трогает и не называет.
printf '{}\n' >"$S/le/accounts/acme-v02.api.letsencrypt.org/directory/feedface/regr.json"
printf 'cert\n' >"$S/le/archive/other.example.com/fullchain1.pem"
ln -s ../../archive/other.example.com/fullchain1.pem "$S/le/live/other.example.com/fullchain.pem"
printf '[renewalparams]\n' >"$S/le/renewal/other.example.com.conf"
printf 'server { listen 8081; }\n' >"$S/nginx/sites-available/default"
ln -s /etc/nginx/sites-available/default "$S/nginx/sites-enabled/default"
CLEAN_IC=$(snap)
key install "$TASKS/pro-ok.json"
answer "pro (site.template = id из пакета) — OK" 0 ok OK
check "pro: UDP 443 профиля рядом с TCP 443 и 80 сайта" \
    'jq -e ".mode == \"pro\" and ([.ports[] | \"\(.proto)/\(.port)/\(.role)\"] == [\"tcp/443/site\",\"tcp/80/acme\",\"udp/443/awg\",\"tcp/1985/panel\"])" <<<"$last"' "$(jq -c .ports <<<"$last")"
check "IPv6 выключен: строк [::] в vhost нет" '! grep -q "listen \[::\]" "$S/nginx/sites-available/goamnezia" && grep -qE "^\s*listen 443 ssl" "$S/nginx/sites-available/goamnezia"' \
    "$(grep -n listen "$S/nginx/sites-available/goamnezia" 2>/dev/null)"
check "ссылка default снята на время установки (перехватывала бы проверку Let's Encrypt)" '[ ! -L "$S/nginx/sites-enabled/default" ]'
key rollback "$TASKS/rb-ls.json"
answer "key-rollback pro — OK" 0 ok OK
# № 16 (К0 п. 11): в Let's Encrypt чужой сертификат — журнал и рабочий каталог certbot, которых до установки не было
# (их завёл certbot этой установки, Р5-3), остаются и названы в W_LEFT; учётная запись была до установки — не названа.
check "учётная запись certbot была до установки — не названа; № 16: в W_LEFT ровно журнал и рабочий каталог certbot" \
    'jq -e --arg a "dir:$S/varlog/letsencrypt" --arg b "dir:$S/varlib/letsencrypt" \
        "[.warnings[] | {code, left: (.detail.left | sort)}] == [{code: \"W_LEFT\", left: ([\$a, \$b] | sort)}]" \
        <<<"$last"' "$(shown_last)"
check "после отката: чужой сертификат, учётная запись и каталоги Let's Encrypt на месте, ссылка default возвращена; \
журналы certbot (№ 16) на месте" \
    '[ "$(snap | grep -vE "^[DFL] var(log|lib)/letsencrypt( |/)")" = "$CLEAN_IC" ] &&
     [ -d "$S/varlog/letsencrypt" ] && [ -d "$S/varlib/letsencrypt" ]' \
    "$(diff <(printf '%s\n' "$CLEAN_IC") <(snap) | head -n 8 | tr '\n' ' ' | head -c 700)"

# ── G1 (Q8): каталог Let's Encrypt после отката. Не было — удалён целиком вместе с учётной записью certbot; был без
#    учётной записи — она остаётся и названа в W_LEFT (dir:<le>/accounts); была — ничего не названо (стенд ic); снять не
#    вышло — откат неполный, rc 5, dir:<le> в left (key-rollback, сбой шага и самолечение), а не W_LEFT с rc 0.
wleft() { jq -r '[.warnings[] | select(.code == "W_LEFT") | .detail.left[]] | .[]' <<<"$last" 2>/dev/null; }
# Журнал и рабочий каталог certbot стенда (Н-27, № 16) — как /var/log/letsencrypt и /var/lib/letsencrypt на ноде.
lelog() { printf '%s' "$S/varlog/letsencrypt"; }
lework() { printf '%s' "$S/varlib/letsencrypt"; }
# lesnap — снимок журнала и рабочего каталога certbot (пути, права, суммы); logs_named — в W_LEFT ровно они два из
# журналов certbot.
lesnap() { snap | grep -E '^[DFL] var(log|lib)/letsencrypt( |/)'; }
logs_named() {
    [ "$(wleft | grep -E '^dir:.*/var(log|lib)/letsencrypt$' | sort)" = "$(printf '%s\n' "dir:$(lelog)" "dir:$(lework)" | sort)" ]
}
dstand g1a
CLEAN_G1A=$(snap)
key install "$TASKS/ls.json"
check "G1: certbot завёл учётную запись в новом каталоге Let's Encrypt" '[ -n "$(ls -A "$S/le/accounts" 2>/dev/null)" ]'
key rollback "$TASKS/rb-ls.json"
answer "G1: Let's Encrypt не было — откат OK" 0 ok OK
check "G1: каталог Let's Encrypt удалён целиком, dir: о нём в W_LEFT нет" \
    '[ ! -e "$S/le" ] && ! wleft | grep -q "^dir:"' "$(shown_last) | $(ls -A "$S/le" 2>/dev/null | tr '\n' ' ')"
same "G1: стенд — как до установки" "$CLEAN_G1A"

dstand g1b
mkdir -p "$S/le/live" "$S/le/renewal-hooks/deploy"; printf 'hook\n' >"$S/le/renewal-hooks/deploy/own.sh"
key install "$TASKS/ls.json"
key rollback "$TASKS/rb-ls.json"
answer "G1: Let's Encrypt был без учётной записи — откат OK" 0 ok OK
check "G1: учётная запись certbot осталась и названа в W_LEFT dir:<le>/accounts; каталог и чужое — на месте" \
    'wleft | grep -qxF "dir:$S/le/accounts" && [ "$(wleft | grep -c "^dir:")" = 1 ] && [ -n "$(ls -A "$S/le/accounts")" ] && [ -f "$S/le/renewal-hooks/deploy/own.sh" ]' \
    "$(shown_last)"

dstand g1d
key install "$TASKS/ls.json"
mkdir -p "$S/le/live/other.example.com"; printf 'x\n' >"$S/le/live/other.example.com/cert.pem"
LOGS=$(lesnap)
key rollback "$TASKS/rb-ls.json"
answer "G1: после установки в Let's Encrypt появился чужой сертификат — откат OK" 0 ok OK
check "G1: каталог остаётся, в W_LEFT — dir:<le>/accounts (а не dir:<le>), чужой сертификат на месте, свой снят" \
    'wleft | grep -qxF "dir:$S/le/accounts" && ! wleft | grep -qxF "dir:$S/le" && [ -f "$S/le/live/other.example.com/cert.pem" ] && [ ! -e "$S/le/live/vpn.example.com" ] && [ ! -e "$S/le/archive/vpn.example.com" ]' \
    "$(shown_last)"
# № 16 (К0 п. 11): журнал и рабочий каталог certbot при чужом сертификате не удаляются и называются.
check "№ 16: журнал и рабочий каталог certbot на месте байт в байт; в W_LEFT ровно три dir: — accounts, журнал, рабочий" \
    '[ -n "$LOGS" ] && [ "$(lesnap)" = "$LOGS" ] && [ "$(wleft | grep "^dir:" | sort)" = "$(printf "%s\n" "dir:$S/le/accounts" "dir:$(lelog)" "dir:$(lework)" | sort)" ]' \
    "$(shown_last)"

# Q8 (а): учётной записи нет (пустой accounts) — при чужом сертификате строки нет совсем.
dstand g1d2
key install "$TASKS/ls.json"
rm -rf "$S/le/accounts"; mkdir "$S/le/accounts"
mkdir -p "$S/le/live/other.example.com"; printf 'x\n' >"$S/le/live/other.example.com/cert.pem"
key rollback "$TASKS/rb-ls.json"
answer "G1: чужой сертификат, учётной записи нет — откат OK" 0 ok OK
check "G1: каталог остаётся; dir:<le>/accounts в W_LEFT нет, из dir: — только журнал и рабочий каталог certbot (№ 16)" \
    '[ -f "$S/le/live/other.example.com/cert.pem" ] && ! wleft | grep -qxF "dir:$S/le/accounts" && [ "$(wleft | grep "^dir:" | sort)" = "$(printf "%s\n" "dir:$(lelog)" "dir:$(lework)" | sort)" ]' \
    "$(shown_last)"

# Несъём: учётная запись под chmod 500 — rm -rf каталога Let's Encrypt не проходит. Под root права не мешают —
# пропуск.
if [ "$(id -u)" = 0 ]; then
    ok "G1: несъём каталога Let's Encrypt — пропуск под root (chmod не мешает удалению)"
else
    accdir() { find "$S/le/accounts" -mindepth 3 -maxdepth 3 -type d 2>/dev/null | head -n 1; }
    dstand g1e
    CLEAN_G1E=$(snap)
    key install "$TASKS/ls.json"
    A=$(accdir); chmod 500 "$A"
    key rollback "$TASKS/rb-ls.json"
    answer "G1: key-rollback, каталог Let's Encrypt не снялся — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
    check "G1: key-rollback — dir:<le> в detail.left, а не в W_LEFT; отметка partial" \
        'jq -e --arg l "dir:$S/le" "(.detail.left | index(\$l)) != null and ([.warnings[] | select(.code == \"W_LEFT\") | .detail.left[] | select(. == \$l)] | length) == 0" <<<"$last" && jq -e ".state == \"partial\"" "$S/goamnezia/.key-install.json"' \
        "$(shown_last)"
    chmod 700 "$A"
    key_rb_pkg "$TASKS/rb-ls.json"
    answer "G1: помеха снята — повторный откат OK" 0 ok OK
    same "G1: после повторного отката стенд — как до установки" "$CLEAN_G1E"

    # Сбой шага: подставной python отказывает на записи входа в панель (access) — снятие после сбоя. Учётная запись
    # под chmod 500 к этому времени уже есть (установка остановлена на точке panel).
    dstand g1f
    CLEAN_G1F=$(snap)
    printf '#!/bin/sh\ncase "$*" in *" access "*) exit 1 ;; esac\nexec python3 "$@"\n' >"$S/fx/py"; chmod +x "$S/fx/py"
    if GOAMNEZIA_KEY_PYTHON="$S/fx/py" key_bg "$TASKS/ls.json" panel; then
        A=$(accdir); chmod 500 "$A"; bg_release
    else bad "G1: установка не дошла до точки panel"; bg_kill; fi
    answer "G1: сбой шага panel, каталог Let's Encrypt не снялся — E_INSTALL_FAILED rc 5" 5 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"panel"}'
    check "G1: сбой шага — dir:<le> в W_LEFT не уходит с rc 0 (строка есть, rc 5)" \
        'wleft | grep -qxF "dir:$S/le"' "$(shown_last)"
    chmod 700 "$A"
    key_rb_pkg "$TASKS/rb-ls.json"
    answer "G1: после сбоя и снятия помехи откат OK" 0 ok OK
    same "G1: стенд — как до установки" "$CLEAN_G1F"

    # Самолечение: kill -9 на точке panel, затем стереть ссылку отката — тот же key-install снимает брошенное.
    dstand g1g
    CLEAN_G1G=$(snap)
    if key_bg "$TASKS/ls.json" panel; then bg_kill; else bad "G1: установка не дошла до точки panel"; bg_kill; fi
    rm -f "$S/bin/goamnezia"
    A=$(accdir); chmod 500 "$A"
    key install "$TASKS/ls.json"
    answer "G1: самолечение, каталог Let's Encrypt не снялся — E_INSTALL_FAILED rc 5, шаг heal" 5 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"heal"}'
    check "G1: самолечение — dir:<le> в остатке" 'wleft | grep -qxF "dir:$S/le"' "$(shown_last)"
    chmod 700 "$A"
    key_rb_pkg "$TASKS/rb-ls.json"
    answer "G1: после снятия помехи откат OK" 0 ok OK
    same "G1: стенд — как до установки" "$CLEAN_G1G"
fi

# ── Н-27: журнал и рабочий каталог certbot (/var/log/letsencrypt, /var/lib/letsencrypt). Не было до установки — их
#    заводит certbot установки; откат и сбой шага cert их снимают. Были (с содержимым) — на месте и не названы. Снять
#    не вышло — откат неполный: rc 5, dir:<путь> в left. Самолечение — G1 (g1g): стенд как до установки. lelog,
#    lework — у G1.
dstand n27a
CLEAN_N27=$(snap)
key install "$TASKS/ls.json"
check "Н-27: certbot установки завёл журнал и рабочий каталог; в отметке le_log_before и le_work_before — false" \
    '[ -f "$(lelog)/letsencrypt.log" ] && [ -d "$(lework)" ] &&
     jq -e ".le_log_before == false and .le_work_before == false" "$S/goamnezia/.key-install.json"' \
    "$(jq -c '{le_before, le_log_before, le_work_before}' "$S/goamnezia/.key-install.json" 2>&1)"
key rollback "$TASKS/rb-ls.json"
answer "Н-27: откат — OK" 0 ok OK
check "Н-27: после отката журнала и рабочего каталога certbot нет, в W_LEFT не названы" \
    '[ ! -e "$(lelog)" ] && [ ! -e "$(lework)" ] && ! wleft | grep -q letsencrypt' "$(shown_last)"
same "Н-27: стенд как до установки" "$CLEAN_N27"

dstand n27b
CLEAN_N27=$(snap)
GOAMNEZIA_DRY_CERTBOT=fail key install "$TASKS/ls.json"
answer "Н-27: certbot отказал — E_INSTALL_FAILED rc 4, шаг cert" 4 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"cert"}'
check "Н-27: после сбоя на cert журнала и рабочего каталога certbot нет" '[ ! -e "$(lelog)" ] && [ ! -e "$(lework)" ]' \
    "$(ls -la "$S/varlog" "$S/varlib" 2>&1 | tr '\n' ' ')"
same "Н-27: сбой — стенд как до установки" "$CLEAN_N27"

dstand n27c
mkdir -p "$(lelog)" "$(lework)/backups"
printf 'old\n' >"$(lelog)/letsencrypt.log.1"; printf 'b\n' >"$(lework)/backups/keep"
key install "$TASKS/ls.json"
key rollback "$TASKS/rb-ls.json"
answer "Н-27: журнал и рабочий каталог были до установки — откат OK" 0 ok OK
check "Н-27: были — на месте с содержимым, в W_LEFT не названы" \
    '[ "$(cat "$(lelog)/letsencrypt.log.1")" = old ] && [ "$(cat "$(lework)/backups/keep")" = b ] &&
     ! wleft | grep -q letsencrypt' "$(shown_last)"

if [ "$(id -u)" = 0 ]; then
    ok "Н-27: несъём журнала certbot — пропуск под root (chmod не мешает удалению)"
else
    dstand n27d
    CLEAN_N27=$(snap)
    key install "$TASKS/ls.json"
    chmod 500 "$(lelog)"
    key rollback "$TASKS/rb-ls.json"
    answer "Н-27: журнал certbot не снялся — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
    check "Н-27: dir:<журнал> в detail.left; рабочий каталог снят" \
        'jq -e --arg l "dir:$(lelog)" "(.detail.left | index(\$l)) != null" <<<"$last" && [ ! -e "$(lework)" ]' \
        "$(shown_last)"
    chmod 700 "$(lelog)"
    key rollback "$TASKS/rb-ls.json"
    answer "Н-27: помеха снята — повтор командой: OK" 0 ok OK
    same "Н-27: стенд как до установки" "$CLEAN_N27"
fi

# ── № 16 (К0 п. 11): в Let's Encrypt чужой сертификат — журнал и рабочий каталог certbot, которых не было до установки,
#    не удаляются (в них записи и замок чужого certbot) и называются в W_LEFT, откат полный, rc 0 — при откате, сбое
#    шага и самолечении. Были до установки — не трогаются и не называются. Без чужого сертификата — n27a–n27d.
#    Le_before=0 с чужим сертификатом — g1d, g1d2.
foreign_cert() { mkdir -p "$S/le/live/other.example.com"; printf 'x\n' >"$S/le/live/other.example.com/cert.pem"; }
dstand n16a
mkdir -p "$S/le/live"
key install "$TASKS/ls.json"
check "№ 16: Let's Encrypt был, журналов не было — в отметке le_before true, le_log_before и le_work_before false" \
    'jq -e ".le_before == true and .le_log_before == false and .le_work_before == false" "$S/goamnezia/.key-install.json"' \
    "$(jq -c '{le_before, le_log_before, le_work_before}' "$S/goamnezia/.key-install.json" 2>&1)"
foreign_cert
LOGS=$(lesnap)
key rollback "$TASKS/rb-ls.json"
answer "№ 16: Let's Encrypt был, после установки — чужой сертификат: откат OK" 0 ok OK
check "№ 16: журнал и рабочий каталог certbot на месте байт в байт и названы в W_LEFT" \
    '[ -n "$LOGS" ] && [ "$(lesnap)" = "$LOGS" ] && logs_named' "$(shown_last)"

dstand n16b
mkdir -p "$(lelog)" "$(lework)/backups"
printf 'old\n' >"$(lelog)/letsencrypt.log.1"; printf 'b\n' >"$(lework)/backups/keep"
key install "$TASKS/ls.json"
foreign_cert
key rollback "$TASKS/rb-ls.json"
answer "№ 16: журналы были до установки, чужой сертификат — откат OK" 0 ok OK
check "№ 16: журналы были — на месте с содержимым, в W_LEFT не названы" \
    '[ "$(cat "$(lelog)/letsencrypt.log.1")" = old ] && [ "$(cat "$(lework)/backups/keep")" = b ] &&
     ! wleft | grep -qE "var(log|lib)/letsencrypt"' "$(shown_last)"

# Сбой шага cert: чужой сертификат был до установки, свой certbot отказал (журналы он уже завёл).
dstand n16c
foreign_cert
GOAMNEZIA_DRY_CERTBOT=fail key install "$TASKS/ls.json"
answer "№ 16: чужой сертификат, свой certbot отказал — E_INSTALL_FAILED rc 4, шаг cert" 4 failed E_INSTALL_FAILED \
    '{"product":"goamnezia","step":"cert"}'
check "№ 16: сбой шага — журнал и рабочий каталог на месте, названы в W_LEFT, changed true, каталога продукта нет" \
    '[ -f "$(lelog)/letsencrypt.log" ] && [ -d "$(lework)" ] && logs_named && jq -e ".changed == true" <<<"$last" &&
     [ ! -e "$S/goamnezia" ]' "$(shown_last)"

# Самолечение: брошенная после выпуска (журналы завёл её certbot), затем чужой сертификат, тот же key-install.
dstand n16d
if key_bg "$TASKS/ls.json" panel; then bg_kill; else bad "№ 16: установка не дошла до точки panel"; bg_kill; fi
rm -f "$S/bin/goamnezia"
foreign_cert
key install "$TASKS/ls.json"
answer "№ 16: самолечение брошенной после cert при чужом сертификате — OK" 0 ok OK
check "№ 16: после самолечения журналы на месте; в отметке новой установки le_log_before и le_work_before false (унаследовано)" \
    '[ -f "$(lelog)/letsencrypt.log" ] && [ -d "$(lework)" ] &&
     jq -e ".le_log_before == false and .le_work_before == false" "$S/goamnezia/.key-install.json"' \
    "$(jq -c '{le_before, le_log_before, le_work_before}' "$S/goamnezia/.key-install.json" 2>&1)"
key rollback "$TASKS/rb-ls.json"
answer "№ 16: откат после самолечения — OK" 0 ok OK
check "№ 16: журнал и рабочий каталог на месте и названы в W_LEFT" \
    '[ -f "$(lelog)/letsencrypt.log" ] && [ -d "$(lework)" ] && logs_named' "$(shown_last)"

# На ноде (не сухой прогон) строки — ровно dir:/var/log/letsencrypt и dir:/var/lib/letsencrypt: пути стенда из
# окружения там не действуют.
check "№ 16: вне сухого прогона журналы certbot — /var/log/letsencrypt и /var/lib/letsencrypt (окружение не действует)" \
    '[ "$(env -u GOAMNEZIA_DRY_RUN GOAMNEZIA_LE_LOG_DIR=/x GOAMNEZIA_LE_WORK_DIR=/y "$BASH5" -c "source \"\$1/lib/website.sh\" >/dev/null 2>&1; ga_site_le_log_dir; echo; ga_site_le_work_dir" _ "$PKG")" = "$(printf "/var/log/letsencrypt\n/var/lib/letsencrypt")" ]'

# ── Р5-3 (К0 п. 10): учётная запись certbot (Q8) и журналы (№ 16) при чужом сертификате называются, только если certbot
#    звала эта установка — признак certbot_called в отметке: false до шага cert, true до вызова certbot (убитый certbot
#    тоже считается), самолечение его наследует. Не звала — их завёл чужой certbot: не трогать, не называть (G4c).
#    Отметка прежней версии без признака — как звала.
mk_flag() { jq -e --argjson v "$1" '.certbot_called == $v' "$S/goamnezia/.key-install.json"; }
# Задание с доменом b.example.com (Р5-3, G4) и его откат.
jq -c '.iid = "1122334455667788" | .product.domain = "b.example.com"' "$TASKS/ls.json" >"$TASKS/ls-b.json"
printf '{"contract":1,"iid":"1122334455667788","id":"goamnezia"}' >"$TASKS/rb-b.json"
# certb — живой (90 дней) сертификат b.example.com с расположением certbot: его оставит и выпуск (≥ 30 дней).
certb() {
    mkdir -p "$S/le/live/b.example.com" "$S/le/archive/b.example.com" "$S/le/renewal"
    openssl req -x509 -newkey rsa:2048 -nodes -days 90 -subj "/CN=b.example.com" \
        -keyout "$S/le/archive/b.example.com/privkey1.pem" -out "$S/le/archive/b.example.com/fullchain1.pem" >/dev/null 2>&1
    ln -s ../../archive/b.example.com/fullchain1.pem "$S/le/live/b.example.com/fullchain.pem"
    ln -s ../../archive/b.example.com/privkey1.pem "$S/le/live/b.example.com/privkey.pem"
    printf '[renewalparams]\n' >"$S/le/renewal/b.example.com.conf"
}
dstand r53a
CLEAN_R53=$(snap)
if key_bg "$TASKS/ls.json" files; then
    check "Р5-3: до шага cert — в отметке certbot_called false" 'mk_flag false' \
        "$(jq -c '{certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
else bad "Р5-3: установка не дошла до точки files"; fi
bg_kill
if key_bg "$TASKS/ls.json" panel; then
    check "Р5-3: после шага cert (certbot звали) — certbot_called true" 'mk_flag true' \
        "$(jq -c '{certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
else bad "Р5-3: установка не дошла до точки panel"; fi
bg_kill
rm -f "$S/bin/goamnezia"
if key_bg "$TASKS/ls.json" files; then
    check "Р5-3: самолечение брошенной после cert — новая попытка до шага cert: certbot_called true (унаследован)" \
        'mk_flag true' "$(jq -c '{certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
    bg_release
    answer "Р5-3: самолечение — OK" 0 ok OK
else bad "Р5-3: установка не дошла до точки files"; bg_kill; fi
key rollback "$TASKS/rb-ls.json"
answer "Р5-3: откат — OK" 0 ok OK
same "Р5-3: стенд как до установки" "$CLEAN_R53"
# Отметка — до вызова certbot (и подставного): крючок в _website_issue_cert_locked раньше обоих.
certbot_mark_first() {
    local body m d r
    body=$(sed -n '/^_website_issue_cert_locked() {/,/^}/p' "$ROOT/lib/website.sh")
    m=$(grep -n 'ga_key_certbot_mark' <<<"$body" | head -n 1 | cut -d: -f1)
    d=$(grep -n 'ga_dry_echo "certbot ' <<<"$body" | head -n 1 | cut -d: -f1)
    r=$(grep -n 'if ! certbot "\${args\[@\]}"' <<<"$body" | head -n 1 | cut -d: -f1)
    [ -n "$m" ] && [ -n "$d" ] && [ -n "$r" ] && [ "$m" -lt "$d" ] && [ "$m" -lt "$r" ]
}
check "Р5-3: признак ставится до вызова certbot (крючок раньше подставного и настоящего certbot)" certbot_mark_first

dstand r53b
key install "$TASKS/ls.json"
jq -c 'del(.certbot_called)' "$S/goamnezia/.key-install.json" >"$S/fx/marker" && cat "$S/fx/marker" >"$S/goamnezia/.key-install.json"
foreign_cert
key rollback "$TASKS/rb-ls.json"
answer "Р5-3: отметка без certbot_called (прежняя версия), чужой сертификат — откат OK" 0 ok OK
check "Р5-3: признака нет в отметке — как звала: dir:<le>/accounts и журналы названы в W_LEFT" \
    'wleft | grep -qxF "dir:$S/le/accounts" && logs_named' "$(shown_last)"

# Р5б-2 (а): признак не записался (отметка — не этой установки: iid подменён на точке files) — certbot не зовём, шаг
# cert не удался: rc 4, ни сертификата, ни журналов certbot.
dstand r53c
if key_bg "$TASKS/ls.json" files; then
    jq -c '.iid = "aaaaaaaaaaaaaaaa"' "$S/goamnezia/.key-install.json" >"$S/fx/marker" \
        && cat "$S/fx/marker" >"$S/goamnezia/.key-install.json"
    bg_release
    check "Р5-3: признак не записался — E_INSTALL_FAILED rc 4, шаг cert; ни сертификата, ни журналов certbot" \
        '[ "$rc" = 4 ] && [ "$nlines" = 1 ] &&
         jq -e ".status == \"failed\" and .code == \"E_INSTALL_FAILED\" and .detail == {\"product\":\"goamnezia\",\"step\":\"cert\"}" <<<"$last" &&
         [ ! -e "$S/le/live/vpn.example.com" ] && [ ! -e "$(lelog)" ]' \
        "rc=$rc $(shown_last) | $(ls -A "$S/le/live" "$S/varlog" 2>&1 | tr '\n' ' ')"
    # Р5б-3: причина — в stderr, а не только «шаг cert» (иначе ищут DNS и порт 80).
    check "Р5-3: признак не записался — в stderr «не записана отметка установки»" \
        'grep -qF "не записана отметка установки" "$S/fx/bg.err"' "$(grep -v '^DRY: ' "$S/fx/bg.err" | tail -n 4 | tr '\n' ' ')"
else bad "Р5-3: установка не дошла до точки files"; bg_kill; fi

# Р5б-2 (б): Let's Encrypt был, сертификат b годен — certbot установка не звала (certbot_called false); после установки
# чужой certbot завёл учётную запись — откат её не трогает и не называет (le_before=1).
acc_snap() { snap | grep -E '^[DFL] le/accounts( |/)'; }
dstand r53d
certb
key install "$TASKS/ls-b.json"
check "Р5-3: Let's Encrypt был без учётной записи, сертификат b годен — le_before true, le_accounts_before false, \
certbot_called false" \
    'jq -e ".le_before == true and .le_accounts_before == false and .cert_before == true and .certbot_called == false" "$S/goamnezia/.key-install.json"' \
    "$(jq -c '{le_before, le_accounts_before, cert_before, certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
mkdir -p "$S/le/accounts/acme-v02.api.letsencrypt.org/directory/feedbeef"
printf '{}\n' >"$S/le/accounts/acme-v02.api.letsencrypt.org/directory/feedbeef/regr.json"
ACC=$(acc_snap)
key rollback "$TASKS/rb-b.json"
answer "Р5-3: le_before true, certbot не звала, чужой certbot завёл учётную запись — откат OK" 0 ok OK
check "Р5-3: учётная запись чужого certbot на месте байт в байт; dir: в W_LEFT нет" \
    '[ -n "$ACC" ] && [ "$(acc_snap)" = "$ACC" ] && ! wleft | grep -q "^dir:"' "$(shown_last)"

# ── G2 (Q13): обычный файл sites-enabled/default (правленый вручную) — копией рядом с отметкой (0600), права — в
#    отметку; хранится до отката или удаления продукта; откат (и после сбоя шага) возвращает содержимое и права.
g2stand() {
    dstand "$1"
    mkdir -p "$S/nginx/sites-enabled"
    printf 'server{listen 8081;}\n#mark\n' >"$S/nginx/sites-enabled/default"
    chmod 640 "$S/nginx/sites-enabled/default"
    cp -p "$S/nginx/sites-enabled/default" "$S/fx/default.ref"
    NDF="$S/nginx/sites-enabled/default"; NDC="$S/goamnezia/.key-install.nginx-default"
}
g2back() { [ -f "$NDF" ] && [ ! -L "$NDF" ] && cmp -s "$NDF" "$S/fx/default.ref" && [ "$(mode_of "$NDF")" = 640 ]; }
g2stand g2a
CLEAN_G2A=$(snap)
key install "$TASKS/ls.json"
answer "G2: lite_site, default — обычный файл: OK" 0 ok OK
check "G2: файл снят на время установки; копия рядом с отметкой — 0600, байт в байт; в отметке права 0640" \
    '[ ! -e "$NDF" ] && cmp -s "$NDC" "$S/fx/default.ref" && [ "$(mode_of "$NDC")" = 600 ] && jq -e ".nginx_default_file.mode == \"0640\" and (.nginx_default_file.uid | type) == \"number\"" "$S/goamnezia/.key-install.json"' \
    "$(ls -l "$NDC" 2>&1) $(jq -c .nginx_default_file "$S/goamnezia/.key-install.json" 2>&1)"
key install "$TASKS/ls.json"
answer "G2: повтор — OK" 0 ok OK
check "G2: повтор — копия та же, права в отметке те же" \
    'cmp -s "$NDC" "$S/fx/default.ref" && jq -e ".nginx_default_file.mode == \"0640\"" "$S/goamnezia/.key-install.json"'
key rollback "$TASKS/rb-ls.json"
answer "G2: откат — OK" 0 ok OK
check "G2: откат вернул файл default: содержимое и права 640 совпадают, копии нет" 'g2back && [ ! -e "$NDC" ]' \
    "$(ls -l "$NDF" "$NDC" 2>&1 | tr '\n' ' ')"
same "G2: стенд — как до установки" "$CLEAN_G2A"

g2stand g2b
CLEAN_G2B=$(snap)
GOAMNEZIA_DRY_CERTBOT=fail key install "$TASKS/ls.json"
answer "G2: сбой выпуска сертификата — E_INSTALL_FAILED rc 4, шаг cert" 4 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"cert"}'
check "G2: сбой шага — файл default возвращён (содержимое и права)" g2back
same "G2: сбой шага — стенд как до установки" "$CLEAN_G2B"

# «Удалить всё» зовёт тот же помощник до сноса каталога продукта (и до ветки стенда); помощник возвращает файл.
g2stand g2c
key install "$TASKS/ls.json"
ndrestore() {
    "$BASH5" -c 'source "$1/lib/common.sh" && source "$1/lib/website.sh" && source "$1/lib/keyinstall.sh" \
        && ga_key_nginx_default_restore' _ "$ROOT" 2>/dev/null
}
NDOUT=$(ndrestore); NDRC=$?
check "G2: ga_key_nginx_default_restore («Удалить всё») вернул файл: содержимое и права совпадают" \
    '[ "$NDRC" = 0 ] && [ -z "$NDOUT" ] && g2back' "rc=$NDRC out=$NDOUT $(ls -l "$NDF" 2>&1)"
NDOUT=$(ndrestore); NDRC=$?
check "G2: файл на месте — помощник его не трогает (rc 0)" '[ "$NDRC" = 0 ] && g2back'
wipe_order_ok() {
    local body r d s
    body=$(sed -n '/^_wipe_everything() {/,/^}/p' "$ROOT/install.sh")
    r=$(grep -n 'ga_key_nginx_default_restore' <<<"$body" | head -n 1 | cut -d: -f1)
    s=$(grep -n '^    if ga_dry; then' <<<"$body" | tail -n 1 | cut -d: -f1)
    d=$(grep -n 'rm -rf "\$GOAMNEZIA_DIR"' <<<"$body" | head -n 1 | cut -d: -f1)
    [ -n "$r" ] && [ -n "$s" ] && [ -n "$d" ] && [ "$r" -lt "$s" ] && [ "$r" -lt "$d" ]
}
check "G2: «Удалить всё» возвращает файл до ветки стенда и до сноса каталога продукта" wipe_order_ok
key rollback "$TASKS/rb-ls.json"
answer "G2: откат после возврата помощником — OK, файл не тронут" 0 ok OK
check "G2: файл на месте, копии нет" 'g2back && [ ! -e "$NDC" ]'

# Вернуть не вышло (sites-enabled под chmod 500): откат неполный — rc 5, file:<путь> в left, копия остаётся для
# повторного отката. Под root права не мешают — пропуск.
if [ "$(id -u)" = 0 ]; then
    ok "G2: несъём — пропуск под root"
else
    g2stand g2d
    CLEAN_G2D=$(snap)
    key install "$TASKS/ls.json"
    chmod 500 "$S/nginx/sites-enabled"
    key rollback "$TASKS/rb-ls.json"
    answer "G2: файл default не вернуть — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
    check "G2: file:<default> в detail.left, копия осталась" \
        'jq -e --arg l "file:$NDF" "(.detail.left | index(\$l)) != null" <<<"$last" && cmp -s "$NDC" "$S/fx/default.ref"' "$(shown_last)"
    NDOUT=$(ndrestore); NDRC=$?
    check "G2: помощник «Удалить всё» при той же помехе — rc 1 и путь файла (его называют человеку)" \
        '[ "$NDRC" = 1 ] && [ "$NDOUT" = "$NDF" ]' "rc=$NDRC out=$NDOUT"
    chmod 755 "$S/nginx/sites-enabled"
    key_rb_pkg "$TASKS/rb-ls.json"
    answer "G2: помеха снята — повторный откат OK" 0 ok OK
    check "G2: файл возвращён, копии нет" 'g2back && [ ! -e "$NDC" ]'
    same "G2: стенд — как до установки" "$CLEAN_G2D"
fi

# ── G3 (Q1): петля режимов с доменом — только TCP 1985 панели. Чужой процесс на 127.0.0.1:1986 и :1987 (MCP и
#    страницы другого продукта) установке не мешает; на 127.0.0.1:1985 — E_PORT_BUSY до изменений.
SS_HEAD='State  Recv-Q Send-Q Local Address:Port  Peer Address:Port Process'
dstand g3a
printf '%s\nLISTEN 0 511 127.0.0.1:1986 0.0.0.0:* users:(("python3",pid=701,fd=5))\nLISTEN 0 511 127.0.0.1:1987 0.0.0.0:* users:(("python3",pid=702,fd=5))\n' \
    "$SS_HEAD" >"$S/fx/ss_tcp"
CLEAN_G3A=$(snap)
key install "$TASKS/ls.json"
answer "G3: 127.0.0.1:1986 и :1987 слушает чужой процесс — установка lite_site OK" 0 ok OK
key rollback "$TASKS/rb-ls.json"
answer "G3: откат — OK" 0 ok OK
same "G3: стенд — как до установки" "$CLEAN_G3A"
dstand g3b
printf '%s\nLISTEN 0 511 127.0.0.1:1985 0.0.0.0:* users:(("python3",pid=703,fd=5))\n' "$SS_HEAD" >"$S/fx/ss_tcp"
before=$(snap)
key install "$TASKS/ls.json"
answer "G3: 127.0.0.1:1985 слушает чужой процесс — E_PORT_BUSY" 3 refused E_PORT_BUSY '{"product":"goamnezia","proto":"tcp","port":1985,"holder":"python3"}'
same "G3: занятый 1985 — следов нет" "$before"

# ── G4: самолечение не наследует cert_before брошенной установки (её домен — другой): живой чужой сертификат домена
#    новой установки после её отката — на месте (К14.2). Вариант b — каталог Let's Encrypt появился уже после
#    брошенной установки (le_before=0 унаследован): чужой сертификат того же домена каталог не даёт удалить. certb,
#    ls-b.json, rb-b.json — у Р5-3.
certb_snap() { snap | grep -E '^[FL] le/(live|archive)/b\.example\.com/'; }
# g4c_certbot — то, что заводит чужой certbot (человек выпускал b): учётная запись, журнал и рабочий каталог.
g4c_certbot() {
    mkdir -p "$S/le/accounts/acme-v02.api.letsencrypt.org/directory/feedbeef" "$(lelog)" "$(lework)"
    printf '{}\n' >"$S/le/accounts/acme-v02.api.letsencrypt.org/directory/feedbeef/regr.json"
    printf 'foreign\n' >"$(lelog)/letsencrypt.log"; : >"$(lework)/.certbot.lock"
}
xtra_snap() { snap | grep -E '^[DFL] (le/accounts|var(log|lib)/letsencrypt)( |/)'; }
g4run() {
    local v="$1"
    if key_bg "$TASKS/ls.json" files; then bg_kill; else bad "G4$v: установка не дошла до шага files"; bg_kill; fi
    check "G4$v: брошенная установка vpn.example.com — отметка installing, cert_before false" \
        'jq -e ".state == \"installing\" and .domain == \"vpn.example.com\" and .cert_before == false" "$S/goamnezia/.key-install.json"'
    [ "$v" = a ] || certb
    [ "$v" = c ] && g4c_certbot
    CERT_B=$(certb_snap)
    XTRA=$(xtra_snap)
    key install "$TASKS/ls-b.json"
    answer "G4$v: новая установка b.example.com (самолечение брошенной) — OK" 0 ok OK
    check "G4$v: в отметке новой установки cert_before true — сертификат b.example.com был до неё" \
        'jq -e ".domain == \"b.example.com\" and .cert_before == true" "$S/goamnezia/.key-install.json"' \
        "$(jq -c '{domain, cert_before, le_before}' "$S/goamnezia/.key-install.json" 2>&1)"
    # Р5-3: сертификат b годен — certbot не звала ни новая установка, ни брошенная (убита на files).
    check "G4$v: в отметке новой установки certbot_called false" 'mk_flag false' \
        "$(jq -c '{certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
    key rollback "$TASKS/rb-b.json"
    answer "G4$v: откат новой установки — OK" 0 ok OK
    check "G4$v: чужой сертификат b.example.com на месте (live, archive байт в байт; renewal есть)" \
        '[ -n "$CERT_B" ] && [ "$(certb_snap)" = "$CERT_B" ] && [ -f "$S/le/renewal/b.example.com.conf" ]' \
        "$(ls -A "$S/le" "$S/le/live" 2>&1 | tr '\n' ' ')"
}
dstand g4a
certb
g4run a
dstand g4b
g4run b
# Q8 (а): сертификат b был до новой установки — certbot она не звала, учётной записи нет: строки dir: в W_LEFT нет
# (ни dir:<le>, ни dir:<le>/accounts).
check "G4b: каталог Let's Encrypt остался (чужой сертификат); учётной записи нет — dir: в W_LEFT нет" \
    '[ -d "$S/le" ] && ! wleft | grep -q "^dir:" && ! { [ -d "$S/le/accounts" ] && [ -n "$(ls -A "$S/le/accounts")" ]; }' \
    "$(shown_last)"
# Р5-3: вариант c — после брошенной установки человек выпустил b своим certbot: тот завёл учётную запись, журнал и
# рабочий каталог (le_before, le_log_before, le_work_before — 0, унаследованы). Certbot эта установка не звала — всё
# это чужое: на месте байт в байт, в W_LEFT не названо.
dstand g4c
g4run c
check "G4c (Р5-3): учётная запись, журнал и рабочий каталог чужого certbot на месте байт в байт; dir: в W_LEFT нет" \
    '[ -n "$XTRA" ] && [ "$(xtra_snap)" = "$XTRA" ] && ! wleft | grep -q "^dir:"' "$(shown_last)"

# ── Р5б-1 (К0 п. 11): брошенную установку с доменом лечит новая установка lite. Флаги certbot брошенной (le_before,
#    le_log_before, le_work_before, certbot_called) — в отметке lite (marker inherit); откат, сбой шага и самолечение
#    lite выполняют часть certbot (_gk_certbot_remove) по тем же правилам Q8 а, № 16, Р5-3: при чужом сертификате
#    каталог Let's Encrypt, учётная запись и журналы certbot на месте и названы в W_LEFT, rc 0; без чужого — стенд как
#    до установки; certbot брошенная не звала — не трогаем и не называем (как G4c). Обычный lite — разделы A–H.
jq -c '.iid = "0123456789abcdef"' "$TASKS/v1.json" >"$TASKS/lite2.json"
printf '{"contract":1,"iid":"0123456789abcdef","id":"goamnezia"}' >"$TASKS/rb-lite2.json"
# hl_abandon <точка> — брошенная lite_site vpn.example.com: kill -9 на точке, ссылки отката нет.
hl_abandon() {
    if key_bg "$TASKS/ls.json" "$1"; then bg_kill; else bad "Р5б-1: установка не дошла до точки $1"; bg_kill; fi
    rm -f "$S/bin/goamnezia"
}
hl_named() { [ "$(wleft | grep "^dir:" | sort)" = "$(printf '%s\n' "dir:$S/le/accounts" "dir:$(lelog)" "dir:$(lework)" | sort)" ]; }
dstand hla
hl_abandon panel
foreign_cert
XTRA=$(xtra_snap)
key install "$TASKS/lite2.json"
answer "Р5б-1: брошенная lite_site после cert, чужой сертификат — установка lite (самолечение) OK" 0 ok OK
check "Р5б-1: в отметке lite — флаги certbot брошенной: le_before, le_log_before, le_work_before false, certbot_called true" \
    'jq -e ".mode == \"lite\" and .le_before == false and .le_log_before == false and .le_work_before == false and .certbot_called == true" "$S/goamnezia/.key-install.json"' \
    "$(jq -c '{mode, le_before, le_log_before, le_work_before, certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
key rollback "$TASKS/rb-lite2.json"
answer "Р5б-1: откат lite — OK" 0 ok OK
check "Р5б-1: учётная запись, журнал и рабочий каталог certbot на месте байт в байт, чужой сертификат на месте; в W_LEFT \
ровно dir: учётной записи, журнала и рабочего каталога" \
    '[ -n "$XTRA" ] && [ "$(xtra_snap)" = "$XTRA" ] && [ -f "$S/le/live/other.example.com/cert.pem" ] && hl_named' \
    "$(shown_last)"

dstand hlb
CLEAN_HLB=$(snap)
hl_abandon panel
key install "$TASKS/lite2.json"
answer "Р5б-1: то же без чужого сертификата — установка lite (самолечение) OK" 0 ok OK
key rollback "$TASKS/rb-lite2.json"
answer "Р5б-1: откат lite без чужого сертификата — OK" 0 ok OK
check "Р5б-1: без чужого сертификата — dir: в W_LEFT нет" '! wleft | grep -q "^dir:"' "$(shown_last)"
same "Р5б-1: без чужого сертификата — стенд как до установки" "$CLEAN_HLB"

# Р5в-4: удаление веткой lite при откате (hlb снимает всё ещё при самолечении). Брошенная lite_site после cert,
# самолечение lite при чужом сертификате (каталоги certbot остались, названы); человек снял свой сертификат — откат
# lite снимает каталог Let's Encrypt, журнал и рабочий каталог certbot: стенд как до установки.
dstand hlb2
CLEAN_HLB2=$(snap)
hl_abandon panel
foreign_cert
key install "$TASKS/lite2.json"
answer "Р5в-4: брошенная lite_site после cert, чужой сертификат — установка lite (самолечение) OK" 0 ok OK
check "Р5в-4: после самолечения каталог Let's Encrypt, журнал и рабочий каталог certbot на месте (чужой сертификат)" \
    '[ -d "$S/le/accounts" ] && [ -d "$(lelog)" ] && [ -d "$(lework)" ]' "$(ls -A "$S/le" 2>&1 | tr '\n' ' ')"
rm -rf "$S/le/live/other.example.com"
key rollback "$TASKS/rb-lite2.json"
answer "Р5в-4: откат lite, чужого сертификата больше нет — OK" 0 ok OK
check "Р5в-4: dir: в W_LEFT нет" '! wleft | grep -q "^dir:"' "$(shown_last)"
same "Р5в-4: откат lite снял каталог Let's Encrypt и журналы certbot — стенд как до установки" "$CLEAN_HLB2"

# Р5в-4: то же, но каталог Let's Encrypt — ссылка (удалять её откат не вправе): откат неполный — rc 5,
# E_ROLLBACK_FAILED, в detail.left ровно dir:<каталог>.
dstand hlx3
hl_abandon panel
foreign_cert
key install "$TASKS/lite2.json"
answer "Р5в-4: самолечение lite при чужом сертификате — OK" 0 ok OK
rm -rf "$S/le/live/other.example.com"
mv "$S/le" "$S/le.real"; ln -s le.real "$S/le"
key rollback "$TASKS/rb-lite2.json"
answer "Р5в-4: каталог Let's Encrypt — ссылка — E_ROLLBACK_FAILED, rc 5" 5 failed E_ROLLBACK_FAILED
check "Р5в-4: detail.left — ровно dir:<каталог Let's Encrypt>; ссылка на месте" \
    'jq -e --arg l "dir:$S/le" ".detail.left == [\$l]" <<<"$last" && [ -L "$S/le" ]' "$(shown_last)"

# Брошенная убита до cert (certbot не звала), затем человек выпустил b своим certbot, самолечение — установкой lite.
dstand hlc
hl_abandon files
certb
g4c_certbot
CERT_B=$(certb_snap)
XTRA=$(xtra_snap)
key install "$TASKS/lite2.json"
answer "Р5б-1: брошенная до cert, чужой certbot — установка lite (самолечение) OK" 0 ok OK
check "Р5б-1: в отметке lite certbot_called false (брошенная certbot не звала)" 'mk_flag false' \
    "$(jq -c '{mode, certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
key rollback "$TASKS/rb-lite2.json"
answer "Р5б-1: откат lite — OK" 0 ok OK
check "Р5б-1: certbot брошенная не звала — сертификат b, учётная запись, журнал и рабочий каталог чужого certbot на месте \
байт в байт; dir: в W_LEFT нет" \
    '[ -n "$CERT_B" ] && [ "$(certb_snap)" = "$CERT_B" ] && [ -n "$XTRA" ] && [ "$(xtra_snap)" = "$XTRA" ] &&
     ! wleft | grep -q "^dir:"' "$(shown_last)"

# Р5в-1 (X6): то же без чужого сертификата — брошенная убита до cert (certbot не звала), самолечение установкой lite;
# потом человек запустил certbot, а сертификата не выпустил: учётная запись, журнал, рабочий каталог. Lite в Let's
# Encrypt не пишет — всё это его: откат lite не удаляет и не называет (Р5-3, № 17).
dstand hlf
hl_abandon files
key install "$TASKS/lite2.json"
answer "Р5в-1: брошенная до cert, чужого certbot ещё нет — установка lite (самолечение) OK" 0 ok OK
check "Р5в-1: в отметке lite le_before false, certbot_called false" \
    'jq -e ".mode == \"lite\" and .le_before == false and .certbot_called == false" "$S/goamnezia/.key-install.json"' \
    "$(jq -c '{mode, le_before, certbot_called}' "$S/goamnezia/.key-install.json" 2>&1)"
g4c_certbot
XTRA=$(xtra_snap)
key rollback "$TASKS/rb-lite2.json"
answer "Р5в-1: откат lite — OK" 0 ok OK
check "Р5в-1: certbot брошенная не звала, чужого сертификата нет — учётная запись, журнал и рабочий каталог чужого \
certbot на месте байт в байт; dir: в W_LEFT нет" \
    '[ -n "$XTRA" ] && [ "$(xtra_snap)" = "$XTRA" ] && ! wleft | grep -q "^dir:"' \
    "le=$([ -e "$S/le" ] && echo есть || echo снят) log=$([ -e "$(lelog)" ] && echo есть || echo снят) $(shown_last)"

# Сбой шага lite после самолечения (каталога образов нет — профиль не собрать), чужой сертификат.
dstand hld
hl_abandon panel
foreign_cert
rm -rf "$S/upstream"; mkdir -p "$S/upstream"
XTRA=$(xtra_snap)
key install "$TASKS/lite2.json"
answer "Р5б-1: сбой шага lite после самолечения — E_INSTALL_FAILED rc 4, шаг профиля" 4 failed E_INSTALL_FAILED \
    '{"product":"goamnezia","step":"profile:awg2"}'
check "Р5б-1: сбой шага — учётная запись, журнал и рабочий каталог certbot на месте байт в байт и названы в W_LEFT" \
    '[ -n "$XTRA" ] && [ "$(xtra_snap)" = "$XTRA" ] && hl_named' "$(shown_last)"

# Самолечение lite: lite, вылечившую брошенную lite_site при чужом сертификате, тоже бросили; человек снял свой
# сертификат — следующая установка lite снимает то, что завёл certbot первой (Q8 а, Н-27).
dstand hle
CLEAN_HLE=$(snap)
hl_abandon panel
foreign_cert
if key_bg "$TASKS/lite2.json" files; then bg_kill; else bad "Р5б-1: lite не дошла до точки files"; bg_kill; fi
rm -f "$S/bin/goamnezia"
rm -rf "$S/le/live/other.example.com"
key install "$TASKS/lite2.json"
answer "Р5б-1: самолечение брошенной lite (с флагами certbot), чужого сертификата больше нет — OK" 0 ok OK
check "Р5б-1: самолечение lite — каталог Let's Encrypt, журнал и рабочий каталог certbot сняты" \
    '[ ! -e "$S/le" ] && [ ! -e "$(lelog)" ] && [ ! -e "$(lework)" ]' "$(ls -A "$S/le" "$(lelog)" 2>&1 | tr '\n' ' ')"
key rollback "$TASKS/rb-lite2.json"
answer "Р5б-1: откат lite после самолечения — OK" 0 ok OK
same "Р5б-1: стенд как до установки" "$CLEAN_HLE"

# ── Н-33 (К0 п. 10): снимок Н-22 после сбоя — без секретов. Здесь, а не в F: вход в панель и путь app- есть только в
#    режимах с доменом. pro, профиль 3.1 (HeaderProtectionKey); сбой — на шаге finish, когда ключи, PSK, вход в панель
#    уже выданы: подставной python отказывает на «marker set done», сперва скопировав рабочий каталог вызова и
#    config.json в fx/sec (вне snap). В снимке — ровно iid, pkgs_own, images_own и ни одного значения оттуда; значения
#    не печатаются.
jq -c '.product.profiles = [{"profile":"awg3","line":"3.1","port":443,"preset":"quic"}]
       | .product.users = [{"name":"k-7f3a9c21-awg3-v4","profile":"awg3","family":4}]' "$TASKS/pro-ok.json" >"$TASKS/pro-31.json"
dstand n33
printf 'base-files\nlibc6\n' >"$S/fx/dpkg"; printf 'base-files\ncurl\nlibc6\n' >"$S/fx/dpkg_now"
export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg" GOAMNEZIA_DPKG_FIXTURE_NOW="$S/fx/dpkg_now" GOAMNEZIA_KEY_STATE_DIR="$S/keystate"
printf '#!/bin/sh\ncase "$*" in *" marker set done")\n  mkdir -p "%s/fx/sec" && cp -R "%s/shm/." "%s/fx/sec/" && cp "%s/goamnezia/config.json" "%s/fx/sec/"\n  exit 1 ;;\nesac\nexec python3 "$@"\n' \
    "$S" "$S" "$S" "$S" "$S" >"$S/fx/py"
chmod +x "$S/fx/py"
GOAMNEZIA_KEY_PYTHON="$S/fx/py" key install "$TASKS/pro-31.json"
answer "Н-33: pro 3.1, сбой на шаге finish — E_INSTALL_FAILED, rc 4" 4 failed E_INSTALL_FAILED '{"product":"goamnezia","step":"finish"}'
ks="$S/keystate/7f3a9c21d4e85b60.json"
# Секреты этой установки: ключи WireGuard из выданных .conf и config.json (закрытые, PSK), HeaderProtectionKey, пароль
# и путь панели (access.json вызова и panel.miniapp_path) — по строке в fx/sec/values.
{
    grep -hoE '[A-Za-z0-9+/]{42,43}=' "$S"/fx/sec/.gk.*/exits/*.conf "$S/fx/sec/config.json"
    jq -r '.profiles[]?.params.HeaderProtectionKey // empty' "$S/fx/sec/config.json"
    jq -r '.panel.miniapp_path // empty' "$S/fx/sec/config.json"
    jq -r '.[]? | .password, (.url | sub("^https://[^/]+/"; "") | rtrimstr("/"))' "$S"/fx/sec/.gk.*/access.json
} 2>/dev/null | grep -v '^$' | sort -u >"$S/fx/sec/values"
n33_have() {
    local pk psk hpk pw
    pk=$(sed -n 's/^PrivateKey *= *//p' "$S"/fx/sec/.gk.*/exits/0.conf); psk=$(sed -n 's/^PresharedKey *= *//p' "$S"/fx/sec/.gk.*/exits/0.conf)
    hpk=$(jq -r '.profiles.awg3.params.HeaderProtectionKey // empty' "$S/fx/sec/config.json")
    pw=$(jq -r '.[0].password // empty' "$S"/fx/sec/.gk.*/access.json)
    [ -n "$pk" ] && [ -n "$psk" ] && [ -n "$hpk" ] && [ -n "$pw" ] && grep -qxF -- "$pk" "$S/fx/sec/values" \
        && grep -qxF -- "$psk" "$S/fx/sec/values" && grep -qxF -- "$hpk" "$S/fx/sec/values" \
        && grep -qxF -- "$pw" "$S/fx/sec/values" && grep -qx 'app-[A-Za-z0-9_-]*' "$S/fx/sec/values"
}
check "Н-33: значения собраны — закрытый ключ, PSK, HeaderProtectionKey, пароль и путь app- панели" n33_have \
    "строк: $(wc -l <"$S/fx/sec/values" 2>/dev/null | tr -d ' ')"
check "Н-33: снимок 0600 в каталоге 0700; ровно поля iid, pkgs_own, images_own; iid задания, pkgs_own — curl" \
    '[ "$(mode_of "$S/keystate")" = 700 ] && [ "$(mode_of "$ks")" = 600 ] &&
     jq -e "keys == [\"iid\",\"images_own\",\"pkgs_own\"] and .iid == \"7f3a9c21d4e85b60\" and .pkgs_own == [\"curl\"]
            and (.images_own | all(type == \"string\"))" "$ks"' \
    "$(ls -la "$S/keystate" 2>&1 | tr '\n' ' ') поля: $(jq -c keys "$ks" 2>&1)"
check "Н-33: в снимке ни одного секрета установки (ключи, PSK, HeaderProtectionKey, вход в панель), путей /p- /s- /app-" \
    '[ -s "$S/fx/sec/values" ] && [ -s "$ks" ] && ! grep -qF -f "$S/fx/sec/values" "$ks" &&
     ! grep -qE "/(p|s)-|app-|PrivateKey|PresharedKey" "$ks"' \
    "совпадений: $(grep -cF -f "$S/fx/sec/values" "$ks" 2>&1)"
rm -rf "$S/fx/sec"
unset GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW GOAMNEZIA_KEY_STATE_DIR

# ── P-b: панель на петле в ports — по факту службы (server.py в каталоге панели), не только по пути на домене: путь
#    сняли, служба стоит — 1985 в ответе повтора; ни службы, ни пути — панели в ports нет.
dstand pb
key install "$TASKS/ls.json"
answer "P-b: lite_site — OK" 0 ok OK
mkdir -p "$S/admin" && : >"$S/admin/server.py"
jq -c '.panel.miniapp_path = ""' "$S/goamnezia/config.json" >"$S/fx/cfg.pb" && cat "$S/fx/cfg.pb" >"$S/goamnezia/config.json"
key install "$TASKS/ls.json"
answer "P-b: повтор при снятом пути — OK" 0 ok OK
check "P-b: путь снят, служба панели стоит — TCP 1985 panel на петле в ports" \
    'jq -e "[.ports[] | select(.role == \"panel\" and .port == 1985 and .bind == \"loopback\")] | length == 1" <<<"$last"' \
    "$(jq -c .ports <<<"$last")"
rm -f "$S/admin/server.py"
key install "$TASKS/ls.json"
check "P-b: ни службы, ни пути — панели в ports нет" \
    'jq -e "[.ports[] | select(.role == \"panel\")] | length == 0" <<<"$last"' "$(jq -c .ports <<<"$last")"
key rollback "$TASKS/rb-ls.json"
answer "P-b: откат — OK" 0 ok OK

# ── P-f: сироты vhost после kill -9 — копия `goamnezia.prev.XXXXXX` и времянка `goamnezia.XXXXXX` рядом с vhost (в них
#    путь панели): откат снимает их; ссылки и чужие имена не трогает.
dstand pf
key install "$TASKS/ls.json"
answer "P-f: lite_site — OK" 0 ok OK
SA="$S/nginx/sites-available"
cp -p "$SA/goamnezia" "$SA/goamnezia.prev.AbC123"; cp -p "$SA/goamnezia" "$SA/goamnezia.XyZ789"
: >"$SA/other.QwE456"; : >"$S/fx/pf-target"; ln -s "$S/fx/pf-target" "$SA/goamnezia.LnK123"
key rollback "$TASKS/rb-ls.json"
answer "P-f: откат — OK" 0 ok OK
check "P-f: копия и времянка vhost сняты; чужой файл, ссылка и её цель — на месте" \
    '[ ! -e "$SA/goamnezia.prev.AbC123" ] && [ ! -e "$SA/goamnezia.XyZ789" ] && [ -e "$SA/other.QwE456" ] && [ -L "$SA/goamnezia.LnK123" ] && [ -e "$S/fx/pf-target" ]' \
    "$(ls -A "$SA" | tr '\n' ' ')"

# ── P-i: cert_before — любое из live/<домен>, archive/<домен>, renewal/<домен>.conf: откат снимает все три, и чужой
#    остаток цепочки без live/ (ручная правка, сбой certbot) он не трогает. Содержимое файла на стенде перепишет
#    подставной certbot, поэтому проверка — по наличию.
dstand pi
mkdir -p "$S/le/renewal"; printf '[renewalparams]\n#pi\n' >"$S/le/renewal/vpn.example.com.conf"
key install "$TASKS/ls.json"
answer "P-i: lite_site при остатке renewal/<домен>.conf — OK" 0 ok OK
check "P-i: в отметке cert_before true" 'jq -e ".cert_before == true" "$S/goamnezia/.key-install.json"' \
    "$(jq -c '{cert_before, le_before}' "$S/goamnezia/.key-install.json" 2>&1)"
key rollback "$TASKS/rb-ls.json"
answer "P-i: откат — OK" 0 ok OK
check "P-i: renewal/vpn.example.com.conf после отката на месте" '[ -f "$S/le/renewal/vpn.example.com.conf" ]' \
    "$(ls -A "$S/le/renewal" 2>&1 | tr '\n' ' ')"

# ── P-k: пакеты режима с доменом — своя разница dpkg: nginx и certbot (с зависимостью), поставленные установкой
#    lite_site, откат называет в W_LEFT строками pkg:…; что стояло до установки — нет.
dstand pk
printf 'base-files\nlibc6\n' >"$S/fx/dpkg"
printf 'base-files\ncertbot\nlibc6\nnginx\npython3-certbot\n' >"$S/fx/dpkg_now"
export GOAMNEZIA_DPKG_FIXTURE="$S/fx/dpkg" GOAMNEZIA_DPKG_FIXTURE_NOW="$S/fx/dpkg_now"
key install "$TASKS/ls.json"
answer "P-k: lite_site — OK" 0 ok OK
key rollback "$TASKS/rb-ls.json"
answer "P-k: откат — OK" 0 ok OK
WLK='[.warnings[] | select(.code == "W_LEFT") | .detail.left[]] | sort'
check "P-k: W_LEFT отката — pkg:certbot, pkg:nginx, pkg:python3-certbot; base-files и libc6 — нет" \
    'jq -e "[($WLK)[] | select(startswith(\"pkg:\"))] == [\"pkg:certbot\",\"pkg:nginx\",\"pkg:python3-certbot\"]" <<<"$last"' \
    "$(jq -c "$WLK" <<<"$last" 2>&1)"
unset GOAMNEZIA_DPKG_FIXTURE GOAMNEZIA_DPKG_FIXTURE_NOW

# ── TCP 443 занят чужим nginx — E_PORT_BUSY до изменений
dstand id
printf 'State  Recv-Q Send-Q Local Address:Port  Peer Address:Port Process\nLISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=700,fd=6))\n' >"$S/fx/ss_tcp"
before=$(snap)
key install "$TASKS/ls.json"
answer "TCP 443 слушает nginx соседа — E_PORT_BUSY" 3 refused E_PORT_BUSY '{"product":"goamnezia","proto":"tcp","port":443,"holder":"nginx"}'
same "занятый TCP 443 — следов нет" "$before"
# ── сайт продукта на ноде уже есть (vhost) — «стоит» (К0 п. 6)
dstand ie
mkdir -p "$S/nginx/sites-available"; printf 'server {}\n' >"$S/nginx/sites-available/goamnezia"
before=$(snap)
key install "$TASKS/ls.json"
answer "vhost goamnezia уже на ноде — E_PRODUCT_PRESENT" 3 refused E_PRODUCT_PRESENT
same "vhost на ноде — следов нет" "$before"
unset KPKG GOAMNEZIA_LE_DIR GOAMNEZIA_ACME_ROOT GOAMNEZIA_PROC_ROOT GOAMNEZIA_DRY_CERTBOT

# ══════════════════════════════════════════════════════════════════════════════
section "R. «Удалить всё» после установки по ключу (R14-1, К11.2)"
# «Удалить всё» снимает и следы установки по ключу вне каталога продукта: свой файл реестра портов (каталог реестра —
# только если его создала установка и он пуст) и каталог снимков Н-22. Без этого новая установка по ключу получала
# E_PRODUCT_PRESENT (реестр — след продукта), откат того же iid — E_IID_CONFLICT. Снос — настоящий _wipe_everything из
# install.sh (стендовая ветка: копии в GOAMNEZIA_WIPE_HOME, машину не трогает); что снос делает только на сервере
# (каталоги продукта, ссылки, журналы, каталог замков; контексты сборки профилей снимает удаление профиля, юниты —
# снятие таймеров и служб) — здесь руками (wipe_rest).
wipe_dry() {
    GOAMNEZIA_WIPE_HOME="$S/fx/home" GOAMNEZIA_NETDEPS_STASH_DIR="$S/fx/stash" LIB_DIR="$ROOT/lib" \
    "$BASH5" -c '
        r="$1"
        for m in common i18n docker amnezia users export backup website keyinstall; do
            source "$r/lib/$m.sh" || exit 90
        done
        load_language ru >/dev/null 2>&1
        for f in _cfg _profile_installed _wipe_everything _wipe_restore_hint; do
            eval "$(sed -n "/^$f() {/,/^}/p" "$r/install.sh")"
        done
        eval "$(grep -m1 "^_ui_w() {" "$r/install.sh")"
        confirm() { return 0; }
        confirm_phrase() { return 0; }
        _wipe_everything' _ "$ROOT" >"$OUT" 2>"$ERR"
    rc=$?
}
wipe_rest() {
    rm -rf "$GOAMNEZIA_DIR" "$BOT_DIR" "$ADMIN_DIR" "$MCP_DIR" "$GOAMNEZIA_LOCK_DIR"
    rm -f "$S/bin/goamnezia" "$S/bin/goamnezia-mcp" "$GOAMNEZIA_LOG_FILE" "$GOAMNEZIA_AUDIT_LOG"
    rm -rf "$S"/build/amnezia-awg*
    rm -f "$S"/systemd/goamnezia-*
}
wiped_ok() { [ "$rc" = 0 ] && grep -qF "goAmnezia удалён." "$ERR"; }
# r14a: каталог реестра создала установка; остался снимок неудачной попытки — снос снимает файл реестра, каталог
# реестра и каталог снимков; после сноса откат того же iid — «нечего» (rc 0), новая установка — OK.
stand r14a
export GOAMNEZIA_KEY_STATE_DIR="$S/keystate"
CLEAN_R14A=$(snap)
key install "$TASKS/v1.json"
answer "R14-1: установка lite по ключу — OK" 0 ok OK
check "R14-1: реестр портов записан, каталог реестра создала установка (ports_dir_created в отметке)" \
    '[ -f "$S/ports/goamnezia.json" ] && jq -e ".ports_dir_created == true" "$S/goamnezia/.key-install.json"'
mkdir -m 700 "$S/keystate"
printf '{"iid":"0123456789abcdef","pkgs_own":["curl"],"images_own":[]}\n' >"$S/keystate/0123456789abcdef.json"
chmod 600 "$S/keystate/0123456789abcdef.json"
wipe_dry
check "R14-1: «Удалить всё» прошёл: rc 0, «goAmnezia удалён.», без предупреждения о следах ключа" \
    'wiped_ok && ! grep -qF "Не удалось снять след установки по ключу" "$ERR"' "rc=$rc $(errs)"
check "R14-1: после сноса нет ни файла реестра, ни созданного установкой каталога реестра, ни каталога снимков" \
    '[ ! -e "$S/ports/goamnezia.json" ] && [ ! -e "$S/ports" ] && [ ! -e "$S/keystate" ]' \
    "$(ls -la "$S/ports" "$S/keystate" 2>&1 | tr '\n' ' ')"
wipe_rest
same "R14-1: после сноса стенд — как до установки" "$CLEAN_R14A"
key_rb_pkg "$TASKS/rb-own.json"
answer "R14-1: откат того же iid после сноса — OK, снимать нечего (не E_IID_CONFLICT)" 0 ok OK
check "R14-1: откат после сноса — changed false" 'jq -e ".changed == false" <<<"$last"' "$(shown_last)"
key install "$TASKS/v1.json"
answer "R14-1: новая установка по ключу после сноса — OK (не E_PRODUCT_PRESENT)" 0 ok OK
key rollback "$TASKS/rb-own.json"
answer "R14-1: откат новой установки — OK" 0 ok OK
same "R14-1: стенд — как до установки" "$CLEAN_R14A"
# r14b: каталог реестра был до установки (пустой, создан не ею) — снос снимает только свой файл, каталог остаётся.
stand r14b
mkdir -m 755 "$S/ports"
CLEAN_R14B=$(snap)
key install "$TASKS/v1.json"
check "R14-1: каталог реестра был до установки — ports_dir_created false" \
    '[ "$rc" = 0 ] && [ -f "$S/ports/goamnezia.json" ] && jq -e ".ports_dir_created == false" "$S/goamnezia/.key-install.json"' \
    "rc=$rc $(shown_last)"
wipe_dry
check "R14-1: снос снял свой файл реестра, пустой каталог реестра, созданный не установкой, — на месте" \
    'wiped_ok && [ ! -e "$S/ports/goamnezia.json" ] && [ -d "$S/ports" ] && [ -z "$(ls -A "$S/ports")" ]' \
    "rc=$rc $(ls -la "$S/ports" 2>&1 | tr '\n' ' ') $(errs)"
wipe_rest
same "R14-1: после сноса стенд — как до установки (каталог реестра на месте)" "$CLEAN_R14B"
key install "$TASKS/v1.json"
answer "R14-1: новая установка по ключу после сноса — OK" 0 ok OK
key rollback "$TASKS/rb-own.json"
same "R14-1: откат — стенд как до установки" "$CLEAN_R14B"
# r14c: файл реестра не снять (каталог реестра без права записи) — снос называет его человеку. Под root права не
# мешают — пропуск.
if [ "$(id -u)" = 0 ]; then
    ok "R14-1: несъём файла реестра — пропуск под root"
else
    stand r14c
    key install "$TASKS/v1.json"
    chmod 555 "$S/ports"
    wipe_dry
    check "R14-1: файл реестра не снять — снос прошёл и назвал файл человеку" \
        'wiped_ok && tr -s " \n" "  " <"$ERR" | grep -qF "Не удалось снять след установки по ключу: $S/ports/goamnezia.json"' \
        "rc=$rc $(errs)"
    chmod 755 "$S/ports"
fi
unset GOAMNEZIA_KEY_STATE_DIR
# Пути на ноде — боевые: переменные с путями — только в ветке сухого прогона; вызов — до ветки стенда и до сноса
# каталога продукта (отметка нужна, чтобы знать, кто создал каталог реестра).
wipe_traces_paths_ok() {
    local body
    body=$(sed -n '/^ga_key_wipe_traces() {/,/^}/p' "$ROOT/lib/keyinstall.sh")
    [ -n "$body" ] \
        && [ -z "$(awk '/^    if ga_dry; then$/ { f = 1; next } /^    else$/ { f = 0 }
                        /GOAMNEZIA_(PORTS_DIR|KEY_STATE_DIR)/ && !f' <<<"$body")" ] \
        && grep -qx '        pd=/etc/go-ports.d' <<<"$body" && grep -qx '        sd=/var/lib/goamnezia-key' <<<"$body"
}
check "R14-1: ga_key_wipe_traces — на ноде /etc/go-ports.d и /var/lib/goamnezia-key, переменные — только в сухом прогоне" \
    wipe_traces_paths_ok
wipe_traces_order_ok() {
    local body w s d
    body=$(sed -n '/^_wipe_everything() {/,/^}/p' "$ROOT/install.sh")
    w=$(grep -n 'ga_key_wipe_traces' <<<"$body" | head -n 1 | cut -d: -f1)
    s=$(grep -n '^    if ga_dry; then' <<<"$body" | tail -n 1 | cut -d: -f1)
    d=$(grep -n 'rm -rf "\$GOAMNEZIA_DIR"' <<<"$body" | head -n 1 | cut -d: -f1)
    [ -n "$w" ] && [ -n "$s" ] && [ -n "$d" ] && [ "$w" -lt "$s" ] && [ "$w" -lt "$d" ]
}
check "R14-1: «Удалить всё» снимает следы ключа до ветки стенда и до сноса каталога продукта" wipe_traces_order_ok

# ══════════════════════════════════════════════════════════════════════════════
section "G. gopack (К5.3)"
check "gopack.json, gopack.sha256 и тексты условий свежие" 'python3 -I "$ROOT/tools/gopack.py" --check' "$(python3 -I "$ROOT/tools/gopack.py" --check 2>&1)"
check "суммы gopack.sha256 сходятся с файлами" '(cd "$ROOT" && python3 -I -c "
import hashlib, sys
for ln in open(\"gopack.sha256\"):
    h, p = ln.rstrip(\"\n\").split(\"  \", 1)
    if hashlib.sha256(open(p, \"rb\").read()).hexdigest() != h: sys.exit(1)
")'
check "templates_catalog.json — в компоненте" 'grep -Eq "^[0-9a-f]{64}  templates_catalog.json$" "$ROOT/gopack.sha256"'
check "gopack.json: id, версия, режимы lite, lite_site и pro, вход bootstrap.sh" \
    'jq -e --arg v "$VER" ".gopack == 1 and .id == \"goamnezia\" and .version == \$v and .modes == [\"lite\",\"lite_site\",\"pro\"] and .entry == \"bootstrap.sh\" and .contract == [1]" "$ROOT/gopack.json"'
check "gopack.sha256 не содержит самого себя" '! grep -q "  gopack.sha256$" "$ROOT/gopack.sha256"'

DONE=1
printf '\nИтого: %d ✓, %d ✗\n' "$pass" "$fail"
[ "$fail" = 0 ]
