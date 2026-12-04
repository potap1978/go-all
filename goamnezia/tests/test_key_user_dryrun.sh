#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════════
# goAmnezia pro — выдача и удаление выходов на стоящем продукте (ТЗ U1, U1.1, U1.2; lib/keyinstall.sh, lib/keytask.py)
# без Docker и без сети (GOAMNEZIA_DRY_RUN=1). Вызов — как у goInstaller:
#   /usr/local/bin/goamnezia --action=key-user-add --json <задание     (здесь — ссылка в GOAMNEZIA_BIN_DIR)
#   /usr/local/bin/goamnezia --action=key-user-del --json <задание
#
# Запуск: ${BASH5:-/opt/homebrew/bin/bash} tests/test_key_user_dryrun.sh
# Нужны: bash ≥ 5, jq, python3, openssl.
#
# Сценарии:
#   A. продукт, поставленный по ключу (V2: addr4 192.0.2.10, addr6 2001:db8:10::2, awg2:443 и awg3:40443):
#      add v4 и v6 на основных адресах; имя уже есть — existed true и тот же ключ, второго пользователя нет; второй
#      IPv4 с хвостом имени; второй IPv6 — Docker 27 → E_UNSUPPORTED feature:addr6, Docker 28 → выдан; отказы до
#      изменений (стенд байт в байт прежний): чужой адрес, неверный хвост, адрес без хвоста, нет профиля, нет IPv6,
#      задание больше 4 КиБ; del: K15 снят, отсутствующий — в missing, ручное имя — E_NOT_ALLOWED, ничего не тронуто;
#      ключей нет в stderr, журналах и argv jq;
#   B. продукт, поставленный вручную (config.json + profile-install + user-add моста): основной адрес задания не на
#      интерфейсе и не server_ip (NAT) — выдан; ручной пользователь — E_NOT_ALLOWED на del; выданный — снят.
# ══════════════════════════════════════════════════════════════════════════════
set -u

if [ -z "${LC_ALL:-}${LANG:-}" ] && [ "$(uname -s 2>/dev/null)" = Darwin ]; then
    export LANG=C.UTF-8
fi

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
BASH5="${BASH5:-$BASH}"
TMP=$(mktemp -d "${TMPDIR:-/tmp}/goamnezia-kuser.XXXXXX") || exit 2
DONE=""
OUT="$TMP/stdout.log"
ERR="$TMP/stderr.log"
trap 'if [ -z "$DONE" ]; then printf "\n!! аварийный выход, последний stderr:\n"; tail -n 20 "$ERR" 2>/dev/null; fi; rm -rf "$TMP"' EXIT

export GOAMNEZIA_DRY_RUN=1
export GOAMNEZIA_EDGE_IPS_STUB=""
unset DOCKER_HOST DOCKER_CONTEXT GOAMNEZIA_SERVER_IP GOAMNEZIA_REF GOAMNEZIA_PAT GOAMNEZIA_EXPECT_VERSION
unset GOAMNEZIA_BOOTSTRAP_CHECK GOAMNEZIA_BS_LAYOUT_ONLY GOAMNEZIA_ACTIONS_JSON GOAMNEZIA_OWN_IPS6_STUB
unset GOAMNEZIA_DOCKER_VERSION_JSON
HOSTBIN="$TMP/hostbin"; mkdir -p "$HOSTBIN"
NETLOG="$TMP/net.log"; : >"$NETLOG"
printf '#!/bin/sh\nexit 1\n' >"$HOSTBIN/systemctl"
for t in curl wget git; do
    printf '#!/bin/sh\nprintf "%%s %%s\\n" "%s" "$*" >>"%s"\n[ "$*" = --version ] && { echo "%s 8.5.0"; exit 0; }\nexit 1\n' \
        "$t" "$NETLOG" "$t" >"$HOSTBIN/$t"
done
# jq — настоящий, но argv каждого вызова — в jq.log: ключ выхода в argv не должен попадать.
REALJQ=$(command -v jq) || { echo "нужен jq"; exit 2; }
JQLOG="$TMP/jq.log"; : >"$JQLOG"
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >>"%s"\nexec "%s" "$@"\n' "$JQLOG" "$REALJQ" >"$HOSTBIN/jq"
chmod +x "$HOSTBIN"/*
export PATH="$HOSTBIN:$PATH"

VER=$(sed -n 's/^GOAMNEZIA_VERSION="\([^"]*\)".*/\1/p' "$ROOT/lib/common.sh" | head -n 1)
UADD='["ok","code","message","detail","exits"]'
UDEL='["ok","code","message","detail","removed","missing"]'
XKEYS='["name","kind","profile","line","family","host","port","transport","format","key","addr","existed"]'

pass=0; fail=0; rc=0; last=""; nlines=0
ok()   { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
bad()  { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; [ -n "${2:-}" ] && printf '      %s\n' "$2" | head -c 900; return 0; }
check() { if ( eval "$2" ) >/dev/null 2>&1; then ok "$1"; else bad "$1" "${3:-}"; fi; }
section() { printf '\n── %s\n' "$1"; }
jget() { jq -r "$1" <<<"$last" 2>/dev/null; }
errs() { grep -v -e "^DRY: " -e "^[[:space:]]*$" "$ERR" 2>/dev/null | tail -n 6 | tr "\n" " " | head -c 600; }
# shown_last — ответ без ключей (для сообщения о сбое).
shown_last() {
    local s
    s=$(jq -c 'if (.exits | type) == "array" then .exits |= map(.key = "<key>") else . end' <<<"$last" 2>/dev/null) \
        || s=$last
    s=$(sed -E 's#[A-Za-z0-9+/]{42,43}=#<key>#g' <<<"$s")
    printf '%s' "${s:0:500}"
}

mkpkg() {
    local dst="$1" rel
    mkdir -p "$dst"
    while read -r _ rel; do
        [ -n "$rel" ] || continue
        mkdir -p "$dst/$(dirname "$rel")"
        cp -p "$ROOT/$rel" "$dst/$rel" || return 1
    done <"$ROOT/gopack.sha256"
}
PKG="$TMP/pkg/goamnezia"
mkpkg "$PKG" || { echo "не собран пакет из gopack.sha256"; exit 2; }

# stand <имя> — нода во временном каталоге (как в test_key_install_dryrun.sh).
stand() {
    S="$TMP/$1"
    mkdir -p "$S"/{shm,build,upstream,systemd,nginx,site,fx,bin}
    cp -R "$ROOT/lib/upstream/." "$S/upstream/"
    export GOAMNEZIA_DIR="$S/goamnezia" GOAMNEZIA_LOCK_DIR="$S/run" GOAMNEZIA_LOG_FILE="$S/goamnezia.log"
    export GOAMNEZIA_AUDIT_LOG="$S/audit.log" GOAMNEZIA_NOTIFY_DIR="$S/run/notify" GOAMNEZIA_BUILD_ROOT="$S/build"
    export UPSTREAM_DIR="$S/upstream" GOAMNEZIA_DOCKER_SOCK="$S/nosuch.sock" GOAMNEZIA_SECRET_TMPDIR="$S/shm"
    export BOT_DIR="$S/bot" ADMIN_DIR="$S/admin" MCP_DIR="$S/mcp"
    export NGINX_SITE_CONF="$S/nginx/sites-available/goamnezia" NGINX_SITE_LINK="$S/nginx/sites-enabled/goamnezia"
    export GOAMNEZIA_NGINX_DIR="$S/nginx" GOAMNEZIA_SITE_ROOT="$S/site" GOAMNEZIA_SYSTEMD_DIR="$S/systemd"
    export GOAMNEZIA_BIN_DIR="$S/bin" GOAMNEZIA_PORTS_DIR="$S/ports"
    printf 'State  Recv-Q Send-Q Local Address:Port  Peer Address:Port Process\n' >"$S/fx/ss_udp"
    cp "$S/fx/ss_udp" "$S/fx/ss_tcp"
    export GOAMNEZIA_SS_FIXTURE_UDP="$S/fx/ss_udp" GOAMNEZIA_SS_FIXTURE_TCP="$S/fx/ss_tcp"
}
# snap — файлы стенда (путь, права, сумма) без фикстур и журналов: «ничего не тронуто».
snap() {
    python3 -I - "$S" <<'PY'
import hashlib, os, stat, sys
root = sys.argv[1]
for d, dirs, files in os.walk(root):
    dirs.sort()
    rel = os.path.relpath(d, root)
    if rel == "fx" or rel.startswith("fx" + os.sep):
        continue
    for f in sorted(files):
        if rel == "." and f in ("goamnezia.log", "audit.log"):
            continue
        p = os.path.join(d, f)
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            print("L", os.path.join(rel, f), os.readlink(p))
        else:
            print("F", os.path.join(rel, f), oct(st.st_mode & 0o7777), hashlib.sha256(open(p, "rb").read()).hexdigest())
PY
}
same() {
    if diff <(printf '%s\n' "$2") <(snap) >"$TMP/snap.diff" 2>&1; then ok "$1"
    else bad "$1" "$(head -n 8 "$TMP/snap.diff" | tr '\n' ' ' | head -c 700)"; fi
}

# ku <add|del> <JSON задания> — вызов через команду продукта; last — последняя строка stdout, rc — код выхода.
ku() {
    printf '%s' "$2" >"$TMP/task.json"
    "$BASH5" "${KU_CMD:-$GOAMNEZIA_BIN_DIR/goamnezia}" --action="key-user-$1" --json <"$TMP/task.json" \
        >"$OUT" 2>"$ERR"; rc=$?
    last=$(tail -n 1 "$OUT")
    nlines=$(wc -l <"$OUT" | tr -d ' ')
    cat "$ERR" >>"$TMP/stderr.all"
    return 0
}
# uans <что> <add|del> <rc> <code> [detail JSON] — одна строка своей формы, код, rc и detail.
uans() {
    local what="$1" form="$UADD" want_rc="$3" code="$4" detail="${5:-}"
    [ "$2" = del ] && form="$UDEL"
    if [ "$nlines" = 1 ] && [ "$rc" = "$want_rc" ] \
       && jq -e --argjson k "$form" --arg c "$code" \
            'keys_unsorted == $k and .code == $c and .ok == ($c == "OK") and (.message | type == "string" and length > 0)' \
            <<<"$last" >/dev/null 2>&1 \
       && { [ -z "$detail" ] || jq -e --argjson d "$detail" '.detail == $d' <<<"$last" >/dev/null 2>&1; }; then
        ok "$what"
    else
        bad "$what" "rc=$rc lines=$nlines last=$(shown_last) | $(errs)"
    fi
}
endpoints() { jq -r '.exits[].key' <<<"$last" 2>/dev/null | sed -n 's/^Endpoint *= *//p' | tr '\n' ' '; }
ukeys() { jq -r '.exits[].key' <<<"$last" 2>/dev/null | sed -n 's/^PrivateKey *= *//p'; }
has_user() { jq -e --arg n "$1" '.users[] | select(.name == $n)' "$GOAMNEZIA_DIR/users.json" >/dev/null 2>&1; }
nusers() { jq '.users | length' "$GOAMNEZIA_DIR/users.json" 2>/dev/null; }
# tail4 <адрес> — хвост имени К15 (U1.2): первые 4 hex SHA-256 канонической записи.
tail4() { printf '%s' "$1" | python3 -I -c 'import hashlib,sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest()[:4])'; }
SECRETS="$TMP/secrets"; : >"$SECRETS"
keep_keys() { ukeys >>"$SECRETS"; }

V2='{"contract":1,"iid":"2b9e4d7a1c6f3058","lang":"en","node":{"addr4":"192.0.2.10","addr6":"2001:db8:10::2"},"pkg_dir":"/var/lib/kaskad-node/pkg/2b9e4d7a1c6f3058","product":{"id":"goamnezia","ref":"main","version":"1.0.14","mode":"lite","domain":null,"site":null,"terms":{"accepted":true,"at":1794312000},"profiles":[{"profile":"awg2","line":"2.0","port":443,"preset":"default"},{"profile":"awg3","line":"3.1","port":40443,"preset":"quic"}],"dns":["192.0.2.53","198.51.100.53"],"users":[{"name":"k-2b9e4d7a-awg2-v4","profile":"awg2","family":4},{"name":"k-2b9e4d7a-awg2-v6","profile":"awg2","family":6},{"name":"k-2b9e4d7a-awg3-v4","profile":"awg3","family":4},{"name":"k-2b9e4d7a-awg3-v6","profile":"awg3","family":6}]}}'
jq -c --arg v "$VER" '.product.version = $v' <<<"$V2" >"$TMP/v2.json"
MAIN='"addr4":"192.0.2.10","addr6":"2001:db8:10::2"'
A4=192.0.2.20; A6=2001:db8:10::3; FOREIGN4=198.51.100.99
T4=$(tail4 "$A4"); T6=$(tail4 "$A6"); TF=$(tail4 "$FOREIGN4")

# ══════════════════════════════════════════════════════════════════════════════
section "A. Продукт, поставленный по ключу"
stand a
GOAMNEZIA_LOCAL_TREE="$PKG" GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=en \
    "$BASH5" "$PKG/bootstrap.sh" --action=key-install --json <"$TMP/v2.json" >"$OUT" 2>"$ERR"; rc=$?
last=$(tail -n 1 "$OUT")
check "установка V2: rc 0" '[ "$rc" = 0 ] && [ "$(jget .code)" = OK ]' "rc=$rc $(errs)"
KEY_INSTALLED=$(jq -r '.exits[] | select(.name == "k-2b9e4d7a-awg2-v4") | .key' <<<"$last")
ukeys >>"$SECRETS"
# Адреса интерфейсов: основных среди них нет (за NAT) — основной всё равно годится (U1.2), второй — с интерфейса.
export GOAMNEZIA_EDGE_IPS_STUB="$A4" GOAMNEZIA_OWN_IPS6_STUB="$A6"
printf '{"Version":"27.5.1"}' >"$TMP/docker27.json"
printf '{"Version":"28.0.1"}' >"$TMP/docker28.json"
export GOAMNEZIA_DOCKER_VERSION_JSON="$TMP/docker27.json"

N0=$(nusers)
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-2b9e4d7a-awg2-v4\",\"family\":4,\"profile\":\"awg2\"},{\"name\":\"k-5c1d2e3f-awg2-v4\",\"family\":4},{\"name\":\"k-5c1d2e3f-awg3-v6\",\"family\":6,\"profile\":\"awg3\"}],$MAIN}"
uans "add v4 и v6 на основных адресах: rc 0, OK, форма {ok,code,message,detail,exits}" add 0 OK '{}'
keep_keys
check "поля выхода — как у установки плюс addr и existed" \
    'jq -e --argjson k "$XKEYS" "[.exits[] | keys_unsorted == \$k] | all" <<<"$last"' "$(shown_last)"
check "существующее имя: existed true и тот же ключ" \
    '[ "$(jq -r ".exits[0].existed" <<<"$last")" = true ] && [ "$(jq -r ".exits[0].key" <<<"$last")" = "$KEY_INSTALLED" ]' "$(shown_last)"
check "новые: existed false" '[ "$(jq -c "[.exits[1:][] | .existed]" <<<"$last")" = "[false,false]" ]' "$(shown_last)"
check "Endpoint: 192.0.2.10:443, 192.0.2.10:443 (профиль по умолчанию — первый установленный), [IPv6]:40443" \
    '[ "$(endpoints)" = "192.0.2.10:443 192.0.2.10:443 [2001:db8:10::2]:40443 " ]' "$(endpoints)"
check "host = addr, IPv6 без скобок; family, profile, line, port" \
    '[ "$(jq -c "[.exits[] | [.host == .addr, .addr, .family, .profile, .line, .port]]" <<<"$last")" = "[[true,\"192.0.2.10\",4,\"awg2\",\"2.0\",443],[true,\"192.0.2.10\",4,\"awg2\",\"2.0\",443],[true,\"2001:db8:10::2\",6,\"awg3\",\"3.1\",40443]]" ]' \
    "$(jq -c "[.exits[] | del(.key)]" <<<"$last")"
check "пользователей стало на два, второго k-2b9e4d7a-awg2-v4 нет" \
    '[ "$(nusers)" = $((N0 + 2)) ] && [ "$(jq "[.users[] | select(.name == \"k-2b9e4d7a-awg2-v4\")] | length" "$GOAMNEZIA_DIR/users.json")" = 1 ]' "$(nusers)"
check "сообщение — на языке установки (en)" '[ "$(jget .message)" = "Keys issued: 3, of them already existed: 1." ]' "$(jget .message)"

ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4\",\"family\":4}],$MAIN}"
uans "повтор того же имени: OK" add 0 OK
check "повтор: existed true, второго пользователя нет" \
    '[ "$(jget ".exits[0].existed")" = true ] && [ "$(nusers)" = $((N0 + 2)) ]' "$(shown_last)"

ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4-$T4\",\"family\":4,\"addr\":\"$A4\"}],$MAIN}"
uans "второй IPv4 с интерфейса, хвост = SHA-256 адреса: OK" add 0 OK
keep_keys
check "второй IPv4: Endpoint и addr — этот адрес" \
    '[ "$(endpoints)" = "$A4:443 " ] && [ "$(jget ".exits[0].addr")" = "$A4" ] && [ "$(jget ".exits[0].host")" = "$A4" ]' "$(endpoints)"

B=$(snap)
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v6-$T6\",\"family\":6,\"addr\":\"$A6\"}],$MAIN}"
uans "второй IPv6 при Docker 27 → E_UNSUPPORTED feature:addr6, rc 3" add 3 E_UNSUPPORTED '{"product":"goamnezia","what":"feature:addr6"}'
same "после отказа addr6 — стенд прежний" "$B"
export GOAMNEZIA_DOCKER_VERSION_JSON="$TMP/docker28.json"
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v6-$T6\",\"family\":6,\"addr\":\"$A6\"}],$MAIN}"
uans "второй IPv6 при Docker 28: OK" add 0 OK
keep_keys
check "второй IPv6: Endpoint [$A6]:443, addr без скобок" \
    '[ "$(endpoints)" = "[$A6]:443 " ] && [ "$(jget ".exits[0].addr")" = "$A6" ]' "$(endpoints)"
export GOAMNEZIA_DOCKER_VERSION_JSON="$TMP/docker27.json"

B=$(snap)
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4-$TF\",\"family\":4,\"addr\":\"$FOREIGN4\"}],$MAIN}"
uans "не основной адрес не с интерфейса → E_KEY_FIELD_VALUE field addr, rc 2" add 2 E_KEY_FIELD_VALUE '{"field":"addr"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4-0000\",\"family\":4,\"addr\":\"$A4\"}],$MAIN}"
uans "хвост не от адреса → field name" add 2 E_KEY_FIELD_VALUE '{"field":"name"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4\",\"family\":4,\"addr\":\"$A4\"}],$MAIN}"
uans "без хвоста, а адрес не основной → field name" add 2 E_KEY_FIELD_VALUE '{"field":"name"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v6\",\"family\":4}],$MAIN}"
uans "v6 в имени, family 4 → field name" add 2 E_KEY_FIELD_VALUE '{"field":"name"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"alice\",\"family\":4}],$MAIN}"
uans "имя не К15 → field name" add 2 E_KEY_FIELD_VALUE '{"field":"name"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4\",\"family\":4,\"addr\":\"10.0.0.5\"}],$MAIN}"
uans "частный адрес → field addr" add 2 E_KEY_FIELD_VALUE '{"field":"addr"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg1-v4\",\"family\":4,\"profile\":\"awg1\"}],$MAIN}"
uans "профиля awg1 на ноде нет → E_UNSUPPORTED feature:profile-awg1, rc 3" add 3 E_UNSUPPORTED '{"product":"goamnezia","what":"feature:profile-awg1"}'
ku add '{"contract":1,"users":[{"name":"k-5c1d2e3f-awg2-v6","family":6}],"addr4":"192.0.2.10","addr6":null}'
uans "семейства 6 нет (addr6 null) → E_UNSUPPORTED feature:family6" add 3 E_UNSUPPORTED '{"product":"goamnezia","what":"feature:family6"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4\",\"family\":4,\"colour\":\"red\"}],$MAIN}"
uans "неизвестное поле → E_KEY_FIELD_UNKNOWN" add 2 E_KEY_FIELD_UNKNOWN '{"path":"users[0].colour"}'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4\",\"family\":4,\"pad\":\"$(head -c 4100 /dev/zero | tr '\0' x)\"}],$MAIN}"
uans "задание больше 4 КиБ → E_KEY_FORMAT payload" add 2 E_KEY_FORMAT '{"reason":"payload"}'
ku add "{\"contract\":2,\"users\":[],$MAIN}"
uans "contract 2 → E_CONTRACT_VERSION" add 2 E_CONTRACT_VERSION '{"got":2,"supported":[1]}'
same "после отказов add — стенд прежний" "$B"

# Выключенный пользователь (r2): ключ не отдаём, не включаем, других из того же вызова не заводим. Правило — как у
# export_conf: .enabled == false у пользователя или .active == false у пира на профиле, который выбрал uplan.
# Выключение в панели ставит оба признака; здесь каждый — отдельно, правкой users.json стенда.
UF="$GOAMNEZIA_DIR/users.json"
cp -p "$UF" "$TMP/users.saved"
uedit() { jq -c "$1" "$TMP/users.saved" >"$UF.new" && chmod 600 "$UF.new" && mv "$UF.new" "$UF"; }
DIS='{"field":"name","reason":"disabled"}'
# nokey — exits пуст, в stdout ни строки PrivateKey, ни одного приватного ключа, выданного раньше.
nokey() {
    [ "$(jget ".exits | length")" = 0 ] && ! grep -q PrivateKey "$OUT" && [ -s "$SECRETS" ] \
        && ! grep -qFf <(sed '/^$/d' "$SECRETS") "$OUT"
}
uedit '.users |= map(if .name == "k-2b9e4d7a-awg2-v4" then .enabled = false else . end)'
cp -p "$UF" "$TMP/users.before"; B=$(snap)
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-2b9e4d7a-awg2-v4\",\"family\":4,\"profile\":\"awg2\"}],$MAIN}"
uans "имя есть, пользователь выключен → E_NOT_ALLOWED name/disabled, rc 2" add 2 E_NOT_ALLOWED "$DIS"
check "выключен: ключа в ответе нет" 'nokey' "$(shown_last)"
check "выключен: сообщение — что не так и что сделать" \
    '[ "$(jget .message)" = "User k-2b9e4d7a-awg2-v4 is disabled — no key issued. Enable the user and try again." ]' \
    "$(jget .message)"
check "выключен: users.json не изменился, пользователь выключен" \
    'cmp -s "$UF" "$TMP/users.before" && [ "$(jq -r ".users[] | select(.name == \"k-2b9e4d7a-awg2-v4\") | .enabled" "$UF")" = false ]'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-6d7e8f90-awg2-v4\",\"family\":4},{\"name\":\"k-2b9e4d7a-awg2-v4\",\"family\":4}],$MAIN}"
uans "новое имя и выключенный в одном вызове → тот же отказ" add 2 E_NOT_ALLOWED "$DIS"
check "новое имя из того же вызова не заведено, ключа нет" \
    '! has_user k-6d7e8f90-awg2-v4 && cmp -s "$UF" "$TMP/users.before" && nokey' "$(nusers) $(shown_last)"
same "после отказа выключенному — стенд прежний" "$B"

uedit '.users |= map(if .name == "k-2b9e4d7a-awg2-v4" then .peers.awg2.active = false else . end)'
cp -p "$UF" "$TMP/users.before"; B=$(snap)
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-2b9e4d7a-awg2-v4\",\"family\":4,\"profile\":\"awg2\"}],$MAIN}"
uans "выключен только пир на выбранном профиле (awg2) → тот же отказ" add 2 E_NOT_ALLOWED "$DIS"
check "пир выключен: ключа нет, users.json не изменился" 'nokey && cmp -s "$UF" "$TMP/users.before"' "$(shown_last)"
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-2b9e4d7a-awg2-v4\",\"family\":4,\"profile\":\"awg3\"}],$MAIN}"
uans "просили awg3, пир есть только на awg2 — uplan выбрал awg2 → тот же отказ" add 2 E_NOT_ALLOWED "$DIS"
check "выбор awg2: ключа нет" 'nokey' "$(shown_last)"
same "после отказа выключенному пиру — стенд прежний" "$B"
uedit '.users |= map(if .name == "k-2b9e4d7a-awg2-v4" then .peers.awg3 = {"active": false} else . end)'
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-2b9e4d7a-awg2-v4\",\"family\":4,\"profile\":\"awg2\"}],$MAIN}"
uans "пир выключен на другом профиле (awg3), на выбранном awg2 включён → выдан" add 0 OK
keep_keys
check "другой профиль: existed true и прежний ключ" \
    '[ "$(jget ".exits[0].existed")" = true ] && [ "$(jget ".exits[0].key")" = "$KEY_INSTALLED" ]' "$(shown_last)"
cp -p "$TMP/users.saved" "$UF"

ku del '{"contract":1,"names":["k-5c1d2e3f-awg2-v4","k-00000000-awg2-v4"]}'
uans "del: rc 0, OK, форма {ok,code,message,detail,removed,missing}" del 0 OK '{}'
check "del: removed и missing" \
    '[ "$(jq -c "[.removed, .missing]" <<<"$last")" = "[[\"k-5c1d2e3f-awg2-v4\"],[\"k-00000000-awg2-v4\"]]" ]' "$last"
check "del: пользователя нет, остальные на месте" \
    '! has_user k-5c1d2e3f-awg2-v4 && has_user k-2b9e4d7a-awg2-v4 && has_user k-5c1d2e3f-awg3-v6' "$(nusers)"
B=$(snap)
ku del '{"contract":1,"names":["k-5c1d2e3f-awg3-v6","alice"]}'
uans "del ручного имени → E_NOT_ALLOWED, rc 2" del 2 E_NOT_ALLOWED '{"name":"alice"}'
same "после E_NOT_ALLOWED ничего не тронуто (и К15-имя рядом)" "$B"
ku del '{"contract":1,"names":["k-5c1d2e3f-awg3-v6","k-5c1d2e3f-awg3-v6"]}'
uans "del повтор имени → field names" del 2 E_KEY_FIELD_VALUE '{"field":"names"}'
same "после отказа del — стенд прежний" "$B"

ku add "{\"contract\":1,\"users\":[{\"name\":\"k-5c1d2e3f-awg2-v4\",\"family\":4}]}"
uans "add без addr4 → E_KEY_FIELD_MISSING" add 2 E_KEY_FIELD_MISSING '{"path":"addr4"}'
"$BASH5" "$GOAMNEZIA_BIN_DIR/goamnezia" --action=key-user-add </dev/null >"$OUT" 2>"$ERR"; rc=$?
last=$(tail -n 1 "$OUT"); nlines=$(wc -l <"$OUT" | tr -d ' ')
uans "без --json → E_USAGE rc 64 в форме add" add 64 E_USAGE '{}'

# ══════════════════════════════════════════════════════════════════════════════
section "B. Продукт, поставленный вручную"
stand b
mkdir -p "$GOAMNEZIA_DIR" "$GOAMNEZIA_LOCK_DIR"
cat >"$GOAMNEZIA_DIR/config.json" <<EOF
{"schema": 1, "version": "$VER", "installed": true, "mode": "lite", "lang": "ru", "domain": "",
 "server_ip": "203.0.113.10", "endpoint_host": "", "client_dns": ["1.1.1.1", "1.0.0.1"], "profiles": {}}
EOF
chmod 600 "$GOAMNEZIA_DIR/config.json"
export GOAMNEZIA_EDGE_IPS_STUB="" GOAMNEZIA_OWN_IPS6_STUB=""
GOAMNEZIA_SERVER_IP=203.0.113.10 "$BASH5" "$ROOT/install.sh" --action=profile-install --profile=awg2 --port=443 --json \
    >"$OUT" 2>"$ERR"; rc=$?
check "ручная установка: profile-install awg2 :443" '[ "$rc" = 0 ] && [ "$(jq -r .status <"$OUT" | tail -n 1)" = success ]' "rc=$rc $(errs)"
GOAMNEZIA_SERVER_IP=203.0.113.10 "$BASH5" "$ROOT/install.sh" --action=user-add --name=alice --json >"$OUT" 2>"$ERR"; rc=$?
check "ручной пользователь alice (user-add моста)" '[ "$rc" = 0 ] && has_user alice' "rc=$rc $(errs)"
KU_CMD="$ROOT/install.sh"
ku add '{"contract":1,"users":[{"name":"k-7e8f9a0b-awg2-v4","family":4}],"addr4":"198.51.100.7","addr6":null}'
uans "основной адрес не на интерфейсе и не server_ip (NAT) — выдан" add 0 OK
keep_keys
check "Endpoint — основной адрес задания" '[ "$(endpoints)" = "198.51.100.7:443 " ] && [ "$(jget ".exits[0].existed")" = false ]' "$(endpoints)"
check "сообщение — на языке установки (ru)" '[ "$(jget .message)" = "Выдано ключей: 1, из них уже были: 0." ]' "$(jget .message)"
ku add "{\"contract\":1,\"users\":[{\"name\":\"k-7e8f9a0b-awg2-v4-$TF\",\"family\":4,\"addr\":\"$FOREIGN4\"}],\"addr4\":\"198.51.100.7\",\"addr6\":null}"
uans "чужой не основной адрес → field addr" add 2 E_KEY_FIELD_VALUE '{"field":"addr"}'
B=$(snap)
ku del '{"contract":1,"names":["alice"]}'
uans "del ручного alice → E_NOT_ALLOWED" del 2 E_NOT_ALLOWED '{"name":"alice"}'
same "alice и стенд на месте" "$B"
ku del '{"contract":1,"names":["k-7e8f9a0b-awg2-v4"]}'
uans "del выданного: OK" del 0 OK
check "снят выданный, alice на месте" '! has_user k-7e8f9a0b-awg2-v4 && has_user alice' "$(nusers)"
unset KU_CMD

# ══════════════════════════════════════════════════════════════════════════════
section "C. Ключ выхода — только в stdout"
sed '/^$/d' "$SECRETS" | sort -u >"$TMP/pk"
check "ключи собраны (есть что искать)" '[ "$(wc -l <"$TMP/pk")" -ge 5 ]' "$(wc -l <"$TMP/pk")"
leak() { local f; for f in "$@"; do [ -f "$f" ] && grep -qFf "$TMP/pk" "$f" && { echo "$f"; return 0; }; done; return 1; }
check "приватных ключей нет в stderr вызовов" '! leak "$TMP/stderr.all"' "$(leak "$TMP/stderr.all")"
check "нет в журналах продукта (goamnezia.log, audit.log)" '! leak "$TMP/a/goamnezia.log" "$TMP/a/audit.log" "$TMP/b/goamnezia.log" "$TMP/b/audit.log"' \
    "$(leak "$TMP/a/goamnezia.log" "$TMP/a/audit.log" "$TMP/b/goamnezia.log" "$TMP/b/audit.log")"
check "нет в argv jq" '! leak "$JQLOG"' "$(leak "$JQLOG")"
check "рабочих каталогов с ключами не осталось (shm пуст)" '[ -z "$(ls -A "$TMP/a/shm" "$TMP/b/shm" 2>/dev/null | grep -v ":$" | grep -v "^$")" ]' \
    "$(ls -A "$TMP/a/shm" "$TMP/b/shm" 2>/dev/null)"
check "ни сети, ни GitHub" '[ "$(grep -vc " --version$" "$NETLOG")" = 0 ]' "$(head -c 300 "$NETLOG")"

DONE=1
printf '\nИтог: ✓ %d  ✗ %d\n' "$pass" "$fail"
[ "$fail" = 0 ]
