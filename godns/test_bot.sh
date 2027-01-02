#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — тесты Telegram-бота: чистая логика, без root и сети.
#
# Что покрыто и почему:
#   • bot.env: разбор и атомарная запись — значения с `$` и `=` обязаны
#     выживать (файл никогда не source-ится: bcrypt-подобное значение под
#     set -u уронило бы скрипт — этими граблями отличился .govless_credentials);
#   • токен: формат BotFather, отрицательные случаи;
#   • демон botd.py: привязка админа одноразовым кодом (неверный код,
#     закрытое окно, ОДНОразовость), отказ исполнять действия без
#     привязанного админа, валидация аргументов, снятие ANSI;
#   • контракт бот↔демон↔фасад: каждое действие бота есть у демона,
#     каждое действие демона есть в диспетчере actions.sh;
#   • свои апстримы: allowlist аргументов и окружения демона (путь DoH —
#     только окружением GODNS_CUSTOM_PATH, порт 70000 отвергается, а не
#     прижимается), разбор адреса в боте, регэкспы границ тождественны
#     регэкспам панели;
#   • юниты: имена только godns-*, бот без root, токена в юнитах нет;
#   • установка файлов идемпотентна, снятие не оставляет юнитов.
#
# NB: файл не под `set -e` — половина утверждений «это возвращает 1».

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TEST_DIR=$(mktemp -d "${TMPDIR:-/tmp}/godns-bot-test.XXXXXX") || {
    echo "cannot create a temp dir" >&2; exit 1; }
trap 'rm -rf "$TEST_DIR"' EXIT

# Все записываемые пути — в песочницу ДО source, чтобы ни один тест не мог
# коснуться настоящих /opt/godns, /etc/godns или /etc/systemd.
export GODNS_DIR="${TEST_DIR}/opt"
export GODNS_ETC="${TEST_DIR}/etc"
export GODNS_CONFIG="${TEST_DIR}/opt/config.json"
export GODNS_INSTALLER_DIR="${SCRIPT_DIR}"
export GODNS_BOT_UNIT_DIR="${TEST_DIR}/units"
export GODNS_BOTD_SOCK="${TEST_DIR}/botd.sock"
export GODNS_STATS_DIR="${TEST_DIR}/varlib"
export GODNS_STATS_FILE="${GODNS_STATS_DIR}/stats.tsv"
export GODNS_USER_STATS_FILE="${GODNS_STATS_DIR}/user_stats.tsv"
export GODNS_FILTERS_VAR="${GODNS_STATS_DIR}/filters"
export DNSDIST_CONF="${TEST_DIR}/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="${TEST_DIR}/etc/systemd/system/dnsdist.service.d"
mkdir -p "$GODNS_DIR" "$GODNS_ETC" "$GODNS_BOT_UNIT_DIR" "$GODNS_STATS_DIR" "$GODNS_FILTERS_VAR" "$(dirname "$DNSDIST_CONF")"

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
SYS_CALLS="${TEST_DIR}/syscalls.log"
: > "$SYS_CALLS"
systemctl() { printf 'systemctl %s\n' "$*" >> "$SYS_CALLS"; return 0; }
userdel()   { printf 'userdel %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
groupdel()  { printf 'groupdel %s\n'  "$*" >> "$SYS_CALLS"; return 0; }
deluser()   { printf 'deluser %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
useradd()   { printf 'useradd %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
adduser()   { printf 'adduser %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
runuser()   { printf 'runuser %s\n'   "$*" >> "$SYS_CALLS"; return 0; }

# Заглушки i18n: тесты не поднимают таблицу строк (bash 3.2 её и не может).
t()  { printf '%s' "$1"; }
tf() { local _k="$1"; shift; printf '%s %s' "$_k" "$*"; }

# shellcheck source=lib/common.sh
. "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=lib/bot.sh
. "${SCRIPT_DIR}/lib/bot.sh"

PASS=0
FAIL=0

ok()  { PASS=$((PASS+1)); printf "  \033[0;32m✓\033[0m %s\n" "$1"; }
bad() {
    FAIL=$((FAIL+1))
    printf "  \033[0;31m✗\033[0m %s\n       expected: %s\n       got:      %s\n" \
        "$1" "$2" "$3"
}
section() { printf "\n\033[1m── %s\033[0m\n" "$1"; }

eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "$2" "$3"; fi; }

rc() {
    local label="$1" want="$2" got=0
    shift 2
    "$@" >/dev/null 2>&1
    got=$?
    if [ "$got" = "$want" ]; then ok "$label"; else bad "$label" "rc $want" "rc $got"; fi
}
succeeds() { local l="$1"; shift; rc "$l" 0 "$@"; }
fails()    {
    local label="$1" got=0
    shift
    "$@" >/dev/null 2>&1
    got=$?
    if [ "$got" -ne 0 ]; then ok "$label"; else bad "$label" "non-zero rc" "rc 0"; fi
}

file_mode() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null; }

PYBOT="${SCRIPT_DIR}/godns-bot"

# ═══════════════════════════════════════════════════════════════════════
section "bot.env — разбор и запись (никогда не source)"
# ═══════════════════════════════════════════════════════════════════════
eq "env_get на отсутствующем файле → умолчание" \
    "def" "$(godns_bot_env_get NOPE def)"

succeeds "env_set пишет ключ" godns_bot_env_set BOT_TOKEN "12345:abc"
eq "env_get возвращает записанное" "12345:abc" "$(godns_bot_env_get BOT_TOKEN)"
eq "права на bot.env — 600" "600" "$(file_mode "$GODNS_BOT_ENV_FILE")"

# Значение с `$` — как bcrypt-пароль в .govless_credentials: выжить обязано.
succeeds "env_set: значение с \$ принимается" \
    godns_bot_env_set TRICKY 'x$2a$10$QqZz'
eq "значение с \$ не раскрывается шелом" 'x$2a$10$QqZz' "$(godns_bot_env_get TRICKY)"

succeeds "env_set: значение с =" godns_bot_env_set EQ "a=b=c"
eq "значение с = целиком" "a=b=c" "$(godns_bot_env_get EQ)"

# Чужие ключи и комментарии выживают при обновлении.
echo "# comment survives" >> "$GODNS_BOT_ENV_FILE"
echo "WEBUI_KEEP=yes" >> "$GODNS_BOT_ENV_FILE"
succeeds "env_set поверх" godns_bot_env_set BOT_TOKEN "67890:xyz"
eq "обновление не плодит дублей" "1" \
    "$(grep -c '^BOT_TOKEN=' "$GODNS_BOT_ENV_FILE")"
eq "комментарий выжил" "1" "$(grep -c '^# comment survives' "$GODNS_BOT_ENV_FILE")"
eq "чужой ключ выжил" "yes" "$(godns_bot_env_get WEBUI_KEEP)"
eq "новое значение читается" "67890:xyz" "$(godns_bot_env_get BOT_TOKEN)"

# env_init идемпотентен: существующий токен не затирает.
succeeds "env_init" godns_bot_env_init
succeeds "env_init повторно" godns_bot_env_init
eq "env_init не тронул токен" "67890:xyz" "$(godns_bot_env_get BOT_TOKEN)"

if grep -nE '(^|[[:space:]])(source|\.)[[:space:]]+.*(bot\.env|BOT_ENV_FILE)' \
    "${SCRIPT_DIR}/lib/bot.sh" >/dev/null 2>&1; then
    bad "bot.env не source-ится в lib/bot.sh" "нет source" "source найден"
else
    ok "bot.env не source-ится в lib/bot.sh"
fi

# ═══════════════════════════════════════════════════════════════════════
section "токен BotFather — формат"
# Токены здесь ЗАВЕДОМО поддельные. Настоящий токен в репозитории
# считается скомпрометированным и подлежит отзыву у BotFather, а не
# удалению строки: он остаётся в истории git навсегда.
# ═══════════════════════════════════════════════════════════════════════
succeeds "валидный токен принят" \
    godns_bot_token_valid "1234567890:AAFakeBBBBccccDDDDeeeeFFFFgggg12345678"
fails "пустой токен отвергнут"        godns_bot_token_valid ""
fails "токен без двоеточия отвергнут" godns_bot_token_valid "1234567890AAFakeTokenForTestsOnly_0123456789xyz"
fails "короткий секрет отвергнут"     godns_bot_token_valid "1234567890:AAshort"
fails "пробел внутри отвергнут"       godns_bot_token_valid "1234567890:AAFakeToken ForTestsOnly_0123456789"
fails "кириллица отвергнута"          godns_bot_token_valid "1234567890:AAFakeTokenForTestsOnlyггггг12345678"
fails "мусор с URL отвергнут"         godns_bot_token_valid "https://t.me/godnstest_bot"

# ═══════════════════════════════════════════════════════════════════════
section "код привязки"
# ═══════════════════════════════════════════════════════════════════════
CODE1=$(godns_bot_gen_code) || CODE1=""
CODE2=$(godns_bot_gen_code) || CODE2=""
if [ "${#CODE1}" -ge 8 ]; then ok "код не короче 8 знаков"; else bad "код не короче 8 знаков" ">=8" "${#CODE1}"; fi
case "$CODE1" in
    *[!A-Za-z0-9]*) bad "код только из A-Za-z0-9" "буквы-цифры" "$CODE1" ;;
    *) ok "код только из A-Za-z0-9" ;;
esac
if [ "$CODE1" != "$CODE2" ]; then ok "коды не повторяются"; else bad "коды не повторяются" "разные" "одинаковые"; fi

# claim_code_show требует существующий bot.env (иначе бот не установлен).
succeeds "claim_code_show при наличии bot.env" godns_bot_claim_code_show
CLAIM_NOW=$(godns_bot_env_get ADMIN_CLAIM_TOKEN "")
if [ "${#CLAIM_NOW}" -ge 8 ]; then ok "код записан в bot.env"; else bad "код записан в bot.env" ">=8 знаков" "'$CLAIM_NOW'"; fi

# TTL: рядом с кодом обязан лечь срок годности в будущем.
CLAIM_EXP=$(godns_bot_env_get ADMIN_CLAIM_EXPIRES "0")
NOW_TS=$(date +%s)
case "$CLAIM_EXP" in ''|*[!0-9]*) CLAIM_EXP=0 ;; esac
if [ "$CLAIM_EXP" -gt "$NOW_TS" ] && [ "$CLAIM_EXP" -le $((NOW_TS + 3600)) ]; then
    ok "срок кода в будущем и разумен (TTL)"
else
    bad "срок кода в будущем и разумен (TTL)" "now < exp <= now+1h" "$CLAIM_EXP (now=$NOW_TS)"
fi
case "$(godns_bot_fmt_time "$NOW_TS")" in
    [0-9][0-9]:[0-9][0-9]) ok "fmt_time даёт ЧЧ:ММ на этой ОС" ;;
    *) bad "fmt_time даёт ЧЧ:ММ на этой ОС" "HH:MM" "$(godns_bot_fmt_time "$NOW_TS")" ;;
esac

# Отрицательный: без bot.env — отказ, а не пустой код.
_saved_env="$GODNS_BOT_ENV_FILE"
GODNS_BOT_ENV_FILE="${TEST_DIR}/nope/bot.env"
fails "claim_code_show без bot.env → отказ" godns_bot_claim_code_show
GODNS_BOT_ENV_FILE="$_saved_env"

# ═══════════════════════════════════════════════════════════════════════
section "systemd-юниты — рендер"
# ═══════════════════════════════════════════════════════════════════════
BOT_UNIT_TXT=$(godns_bot_render_bot_unit)
BOTD_UNIT_TXT=$(godns_bot_render_botd_unit)

case "$BOT_UNIT_TXT" in
    *"User=godns-bot"*) ok "бот работает НЕ от root (User=godns-bot)" ;;
    *) bad "бот работает НЕ от root (User=godns-bot)" "User=godns-bot" "нет" ;;
esac
case "$BOT_UNIT_TXT" in
    *"EnvironmentFile=${GODNS_BOT_ENV_FILE}"*) ok "токен приходит через EnvironmentFile" ;;
    *) bad "токен приходит через EnvironmentFile" "EnvironmentFile=..." "нет" ;;
esac
case "$BOT_UNIT_TXT" in
    *"NoNewPrivileges=yes"*) ok "у бота NoNewPrivileges" ;;
    *) bad "у бота NoNewPrivileges" "NoNewPrivileges=yes" "нет" ;;
esac
case "$BOT_UNIT_TXT" in
    *"SyslogIdentifier=godns-bot"*) ok "журнал бота под своим именем" ;;
    *) bad "журнал бота под своим именем" "SyslogIdentifier=godns-bot" "нет" ;;
esac
case "$BOTD_UNIT_TXT" in
    *"botd.py"*) ok "демон запускает botd.py" ;;
    *) bad "демон запускает botd.py" "botd.py в ExecStart" "нет" ;;
esac
case "$BOTD_UNIT_TXT" in
    *"GODNS_BOT_ACTIONS="*) ok "демону указан фасад actions.sh" ;;
    *) bad "демону указан фасад actions.sh" "GODNS_BOT_ACTIONS=" "нет" ;;
esac

# Токен уже лежит в bot.env — в юнитах его быть не должно.
TOK_NOW=$(godns_bot_env_get BOT_TOKEN "")
case "$BOT_UNIT_TXT$BOTD_UNIT_TXT" in
    *"$TOK_NOW"*) bad "токен не попадает в юниты" "нет токена" "токен в юните" ;;
    *) ok "токен не попадает в юниты" ;;
esac

# Ничего чужого и всё своё — с префиксом godns-.
case "$BOT_UNIT_TXT$BOTD_UNIT_TXT" in
    *govless*|*gotelegram*|*x-ui*|*telemt*|*gocdn*)
        bad "в юнитах нет чужих имён" "чисто" "чужое имя" ;;
    *) ok "в юнитах нет чужих имён" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "установка файлов — идемпотентность"
# ═══════════════════════════════════════════════════════════════════════
succeeds "install_files (первый раз)"  godns_bot_install_files
succeeds "install_files (повторно)"    godns_bot_install_files
for f in bot.py botd.py i18n.py lang/ru.json lang/en.json; do
    if [ -f "${GODNS_BOT_APP}/$f" ]; then ok "скопирован $f"; else bad "скопирован $f" "есть" "нет"; fi
done
if [ -d "$GODNS_BOT_STATE_DIR" ]; then ok "каталог состояния создан"; else bad "каталог состояния создан" "есть" "нет"; fi

# Отрицательный: источник без bot.py — отказ.
_saved_src="$GODNS_BOT_SRC"
GODNS_BOT_SRC="${TEST_DIR}/empty-src"
mkdir -p "$GODNS_BOT_SRC"
fails "install_files без исходников → отказ" godns_bot_install_files
GODNS_BOT_SRC="$_saved_src"

# ═══════════════════════════════════════════════════════════════════════
section "запись юнитов и снятие"
# ═══════════════════════════════════════════════════════════════════════
succeeds "write_units" godns_bot_write_units
if [ -s "${GODNS_BOT_UNIT_DIR}/godns-bot.service" ] \
    && [ -s "${GODNS_BOT_UNIT_DIR}/godns-botd.service" ]; then
    ok "оба юнита записаны и непустые"
else
    bad "оба юнита записаны и непустые" "2 файла" "$(ls "$GODNS_BOT_UNIT_DIR" 2>/dev/null | tr '\n' ' ')"
fi
succeeds "godns_bot_installed видит установку" godns_bot_installed

# Снятие: подтверждения кормим («снять» = y, «удалить bot.env» = y).
printf 'y\ny\n' | godns_bot_remove >/dev/null 2>&1
REMOVE_RC=$?
eq "remove завершился rc 0" "0" "$REMOVE_RC"
LEFT=$(ls "$GODNS_BOT_UNIT_DIR" 2>/dev/null | grep -c 'godns-bot')
eq "юнитов после снятия не осталось" "0" "$LEFT"
if [ ! -d "$GODNS_BOT_HOME" ]; then ok "каталог бота удалён"; else bad "каталог бота удалён" "нет каталога" "есть"; fi
if [ ! -f "$GODNS_BOT_ENV_FILE" ]; then ok "bot.env удалён по согласию"; else bad "bot.env удалён по согласию" "нет файла" "есть"; fi

# Повторное снятие на чистой машине — тихий no-op, не падение.
rc "remove повторно → rc 0 (нечего снимать)" 0 godns_bot_remove
fails "godns_bot_installed после снятия → нет" godns_bot_installed

# Отказ оператора: ничего не удаляется.
succeeds "write_units снова" godns_bot_write_units
printf 'n\n' | godns_bot_remove >/dev/null 2>&1
if [ -s "${GODNS_BOT_UNIT_DIR}/godns-bot.service" ]; then
    ok "отказ в confirm ничего не удалил"
else
    bad "отказ в confirm ничего не удалил" "юнит на месте" "удалён"
fi
printf 'y\nn\n' | godns_bot_remove >/dev/null 2>&1
if [ ! -s "${GODNS_BOT_UNIT_DIR}/godns-bot.service" ]; then
    ok "снятие с сохранением bot.env убрало юниты"
else
    bad "снятие с сохранением bot.env убрало юниты" "юнитов нет" "юнит остался"
fi

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — привязка админа одноразовым кодом"
# ═══════════════════════════════════════════════════════════════════════
BOTD_ENV="${TEST_DIR}/claim.env"
BOTD_AUDIT="${TEST_DIR}/audit.log"

py_claim() {   # <env-файл> <python-выражение с claim/env-функциями>
    GODNS_BOT_ENV="$1" GODNS_BOT_AUDIT="$BOTD_AUDIT" \
    python3 -c "
import sys
sys.path.insert(0, '${PYBOT}')
import botd
$2
"
}

# Импорт без побочных эффектов: ни сокета, ни файлов.
succeeds "import botd — без побочных эффектов" \
    py_claim "$BOTD_ENV" "pass"
if [ ! -e "$GODNS_BOTD_SOCK" ]; then ok "сокет при импорте не создаётся"; else bad "сокет при импорте не создаётся" "нет сокета" "есть"; fi

printf 'BOT_TOKEN=tt\nADMIN_IDS=\nADMIN_CLAIM_TOKEN=\n' > "$BOTD_ENV"
eq "claim при пустом коде в env → closed" "closed" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_admin('whatever', 111)['reason'])")"

printf 'BOT_TOKEN=tt\nADMIN_IDS=\nADMIN_CLAIM_TOKEN=SeCrEt123\nADMIN_CLAIM_EXPIRES=9999999999\n' > "$BOTD_ENV"
eq "неверный код → wrong_code" "wrong_code" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_admin('nope', 111)['reason'])")"
eq "неверный код не привязал никого" "ADMIN_IDS=" \
    "$(grep '^ADMIN_IDS=' "$BOTD_ENV")"
eq "кривой tg_id → bad_id" "bad_id" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_admin('SeCrEt123', 0)['reason'])")"

eq "верный код → ok + список админов" "True [111]" \
    "$(py_claim "$BOTD_ENV" "r = botd.claim_admin('SeCrEt123', 111); print(r['ok'], r['admins'])")"
eq "код погашен после успеха" "ADMIN_CLAIM_TOKEN=" \
    "$(grep '^ADMIN_CLAIM_TOKEN=' "$BOTD_ENV")"
eq "срок кода погашен после успеха" "ADMIN_CLAIM_EXPIRES=" \
    "$(grep '^ADMIN_CLAIM_EXPIRES=' "$BOTD_ENV")"
eq "админ записан в env" "ADMIN_IDS=111" \
    "$(grep '^ADMIN_IDS=' "$BOTD_ENV")"

# ОДНОразовость: тот же код второй раз не работает — окно закрыто.
eq "тот же код повторно → closed" "closed" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_admin('SeCrEt123', 222)['reason'])")"

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — исторические имена ключа админов"
# ═══════════════════════════════════════════════════════════════════════
# ГРАБЛИ, пойманные на живом сервере: ключ переименовали с ALLOWED_IDS на
# ADMIN_IDS, env_write бережно сохранил незнакомую строку, а читатель её
# не искал. Демон отвечал admins: [] при заполненном файле — бот жив,
# отвечает и НЕ СЛУШАЕТСЯ владельца. Отказ немой, поэтому закреплён здесь.
LEG_ENV="${TEST_DIR}/legacy.env"

printf 'BOT_TOKEN=tt\nALLOWED_IDS=424242\n' > "$LEG_ENV"
eq "старый ALLOWED_IDS подхватывается" "[424242]" \
    "$(py_claim "$LEG_ENV" "print(botd.admins_from_env(botd.env_read()))")"

printf 'BOT_TOKEN=tt\nADMIN_IDS=777\nALLOWED_IDS=424242\n' > "$LEG_ENV"
eq "нынешний ADMIN_IDS главнее старого" "[777]" \
    "$(py_claim "$LEG_ENV" "print(botd.admins_from_env(botd.env_read()))")"

printf 'BOT_TOKEN=tt\nADMIN_IDS=\nALLOWED_IDS=\n' > "$LEG_ENV"
eq "пустые оба → админов нет" "[]" \
    "$(py_claim "$LEG_ENV" "print(botd.admins_from_env(botd.env_read()))")"

printf 'BOT_TOKEN=tt\nALLOWED_IDS=не-число\n' > "$LEG_ENV"
eq "мусор вместо ID → админов нет" "[]" \
    "$(py_claim "$LEG_ENV" "print(botd.admins_from_env(botd.env_read()))")"

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — TTL кода привязки"
# ═══════════════════════════════════════════════════════════════════════
# Истёкший код — отдельная причина: «выпусти новый», а не «ты опечатался».
printf 'BOT_TOKEN=tt\nADMIN_IDS=\nADMIN_CLAIM_TOKEN=OldCode99\nADMIN_CLAIM_EXPIRES=1000\n' > "$BOTD_ENV"
eq "истёкший код → expired (даже верный)" "expired" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_admin('OldCode99', 111)['reason'])")"
eq "истёкший код гасится в env" "ADMIN_CLAIM_TOKEN=" \
    "$(grep '^ADMIN_CLAIM_TOKEN=' "$BOTD_ENV")"

# Fail-closed: код без срока = истёкший, а не вечный.
printf 'BOT_TOKEN=tt\nADMIN_IDS=\nADMIN_CLAIM_TOKEN=NoTtl1234\n' > "$BOTD_ENV"
eq "код без ADMIN_CLAIM_EXPIRES → expired" "expired" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_admin('NoTtl1234', 111)['reason'])")"

# claim_is_open согласован с TTL (его показывает ping как claim_open).
printf 'ADMIN_CLAIM_TOKEN=Live12345\nADMIN_CLAIM_EXPIRES=9999999999\n' > "$BOTD_ENV"
eq "claim_is_open: живой код → True" "True" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_is_open(botd.env_read()))")"
printf 'ADMIN_CLAIM_TOKEN=Dead12345\nADMIN_CLAIM_EXPIRES=1000\n' > "$BOTD_ENV"
eq "claim_is_open: истёкший код → False" "False" \
    "$(py_claim "$BOTD_ENV" "print(botd.claim_is_open(botd.env_read()))")"

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — тормоз перебора кодов"
# ═══════════════════════════════════════════════════════════════════════
# Один процесс — одна серия: состояние счётчика живёт в памяти демона.
RL_ENV="${TEST_DIR}/ratelimit.env"
printf 'BOT_TOKEN=tt\nADMIN_IDS=\nADMIN_CLAIM_TOKEN=RightCode1\nADMIN_CLAIM_EXPIRES=9999999999\n' > "$RL_ENV"
RL_OUT=$(GODNS_BOT_ENV="$RL_ENV" GODNS_BOT_AUDIT="$BOTD_AUDIT" python3 -c "
import sys
sys.path.insert(0, '${PYBOT}')
import botd
# 5 промахов подряд взводят замок…
for i in range(botd.CLAIM_FAIL_LIMIT):
    r = botd.claim_admin('miss%d' % i, 111)
    assert r['reason'] == 'wrong_code', r
# …и дальше отлуп получает даже ВЕРНЫЙ код.
r = botd.claim_admin('RightCode1', 111)
assert r['reason'] == 'rate_limited', r
# Замок истёк (симулируем время) — верный код проходит и сбрасывает счётчик.
botd._CLAIM_STATE['until'] = 0.0
r = botd.claim_admin('RightCode1', 111)
assert r['ok'] and r['admins'] == [111], r
assert botd._CLAIM_STATE['fails'] == 0
print('ratelimit-ok')
") || RL_OUT="fail"
eq "5 промахов → замок; замок держит верный код; успех сбрасывает" \
    "ratelimit-ok" "$RL_OUT"
# Промахи видны оператору: каждый — строка в аудите.
RL_FAILS=$(grep -c '"event": "claim_failed"' "$BOTD_AUDIT" 2>/dev/null)
if [ "${RL_FAILS:-0}" -ge 6 ]; then
    ok "неудачные попытки пишутся в аудит (${RL_FAILS})"
else
    bad "неудачные попытки пишутся в аудит" ">=6 записей" "${RL_FAILS:-0}"
fi

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — маскировка секретов в выводе"
# ═══════════════════════════════════════════════════════════════════════
# Ключ консоли dnsdist и секретный путь DoH не должны уезжать в Telegram:
# история переписки хранится на чужих серверах вечно.
SCRUB_CFG="${TEST_DIR}/scrub-config.json"
printf '{"console_key":"rRJNkSecretKey0=","doh_path":"AbCdSecret12"}' > "$SCRUB_CFG"

py_scrub() {   # <python-выражение>
    GODNS_CONFIG="$SCRUB_CFG" python3 -c "
import sys
sys.path.insert(0, '${PYBOT}')
import botd
$1
"
}

eq "setKey('…') маскируется" "setKey('***')" \
    "$(py_scrub "print(botd.scrub_secrets(\"setKey('rRJNkSecretKey0=')\"))")"
eq "setKey(\"…\") маскируется" "setKey('***')" \
    "$(py_scrub "print(botd.scrub_secrets('setKey(\"whatever\")'))")"
eq "значение ключа консоли маскируется и вне setKey" "err: *** rejected" \
    "$(py_scrub "print(botd.scrub_secrets('err: rRJNkSecretKey0= rejected'))")"
eq "путь DoH маскируется при mask_path" "GET /*** 404" \
    "$(py_scrub "print(botd.scrub_secrets('GET /AbCdSecret12 404', mask_path=True))")"
eq "персональный путь /dns/<token> маскируется при mask_path" "HTTPPathRule('/dns/***')" \
    "$(py_scrub "print(botd.scrub_secrets(\"HTTPPathRule('/dns/k9Xm2pQ7vR4nL8wZ')\", mask_path=True))")"
eq "без mask_path персональный путь остаётся (ссылка для клиента)" "https://d.test/dns/k9Xm2pQ7vR4nL8wZ" \
    "$(py_scrub "print(botd.scrub_secrets('https://d.test/dns/k9Xm2pQ7vR4nL8wZ'))")"
eq "без mask_path путь остаётся (это адрес для клиентов)" "url /AbCdSecret12" \
    "$(py_scrub "print(botd.scrub_secrets('url /AbCdSecret12'))")"
eq "показ конфига — в списке маскировки пути" "True" \
    "$(py_scrub "print('svc_showconf' in botd.MASK_PATH_ACTIONS)")"

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — без админа действия не исполняются"
# ═══════════════════════════════════════════════════════════════════════
STUB_ACTIONS="${TEST_DIR}/stub-actions.sh"
# Заглушка печатает окружение ОТДЕЛЬНО от args: так утечка пути DoH в
# argv (см. секцию «свои апстримы») была бы видна, а не спрятана.
cat > "$STUB_ACTIONS" <<'STUB'
#!/bin/bash
echo "stub-ran action=$1 args=$* env=${GODNS_CUSTOM_PATH-unset} utok=${GODNS_USER_TOKEN-unset} furl=${GODNS_FILTER_URL-unset}"
exit 0
STUB
chmod +x "$STUB_ACTIONS"

py_rpc() {   # <env-файл> <json-запрос>  → печатает ответ JSON
    GODNS_BOT_ENV="$1" GODNS_BOT_AUDIT="$BOTD_AUDIT" \
    GODNS_BOT_ACTIONS="$STUB_ACTIONS" \
    python3 -c "
import asyncio, json, sys
sys.path.insert(0, '${PYBOT}')
import botd
resp = asyncio.run(botd.handle_request(json.loads('''$2''')))
print(json.dumps(resp, ensure_ascii=False))
"
}

NOADMIN_ENV="${TEST_DIR}/noadmin.env"
printf 'BOT_TOKEN=tt\nADMIN_IDS=\nADMIN_CLAIM_TOKEN=\n' > "$NOADMIN_ENV"
OUT=$(py_rpc "$NOADMIN_ENV" '{"jsonrpc":"2.0","id":1,"method":"action","params":{"name":"panel","tg_id":999}}')
case "$OUT" in
    *'"code": 403'*) ok "без привязанного админа — отказ 403" ;;
    *) bad "без привязанного админа — отказ 403" "403" "$OUT" ;;
esac

ADMIN_ENV="${TEST_DIR}/admin.env"
printf 'BOT_TOKEN=tt\nADMIN_IDS=111\nADMIN_CLAIM_TOKEN=\n' > "$ADMIN_ENV"
OUT=$(py_rpc "$ADMIN_ENV" '{"jsonrpc":"2.0","id":2,"method":"action","params":{"name":"panel","tg_id":111}}')
case "$OUT" in
    *stub-ran*) ok "админу действие исполняется (через фасад)" ;;
    *) bad "админу действие исполняется (через фасад)" "stub-ran" "$OUT" ;;
esac
# Чужой id, даже «соседний» — отказ.
OUT=$(py_rpc "$ADMIN_ENV" '{"jsonrpc":"2.0","id":3,"method":"action","params":{"name":"panel","tg_id":112}}')
case "$OUT" in
    *'"code": 403'*) ok "не-админу — отказ 403" ;;
    *) bad "не-админу — отказ 403" "403" "$OUT" ;;
esac
# Неизвестное действие — ошибка валидации, не запуск.
OUT=$(py_rpc "$ADMIN_ENV" '{"jsonrpc":"2.0","id":4,"method":"action","params":{"name":"rm_rf_slash","tg_id":111}}')
case "$OUT" in
    *'"code": -32602'*) ok "неизвестное действие отвергнуто" ;;
    *) bad "неизвестное действие отвергнуто" "-32602" "$OUT" ;;
esac
# Кривой аргумент — тоже.
OUT=$(py_rpc "$ADMIN_ENV" '{"jsonrpc":"2.0","id":5,"method":"action","params":{"name":"policy_set","args":["evil"],"tg_id":111}}')
case "$OUT" in
    *'"code": -32602'*) ok "кривой аргумент policy_set отвергнут" ;;
    *) bad "кривой аргумент policy_set отвергнут" "-32602" "$OUT" ;;
esac
# Неизвестный метод.
OUT=$(py_rpc "$ADMIN_ENV" '{"jsonrpc":"2.0","id":6,"method":"shutdown","params":{}}')
case "$OUT" in
    *'"code": -32601'*) ok "неизвестный метод отвергнут" ;;
    *) bad "неизвестный метод отвергнут" "-32601" "$OUT" ;;
esac
# svc_logs: аргумент прижимается к границам.
OUT=$(py_rpc "$ADMIN_ENV" '{"jsonrpc":"2.0","id":7,"method":"action","params":{"name":"svc_logs","args":["99999"],"tg_id":111}}')
case "$OUT" in
    *"args=svc_logs 200"*) ok "svc_logs: 99999 прижат к 200" ;;
    *) bad "svc_logs: 99999 прижат к 200" "args=svc_logs 200" "$OUT" ;;
esac

# ping отвечает и без админов (бот показывает «демон жив»).
OUT=$(py_rpc "$NOADMIN_ENV" '{"jsonrpc":"2.0","id":8,"method":"ping","params":{}}')
case "$OUT" in
    *'"pong": true'*) ok "ping отвечает без авторизации" ;;
    *) bad "ping отвечает без авторизации" "pong" "$OUT" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — свои апстримы: allowlist аргументов и окружения"
# ═══════════════════════════════════════════════════════════════════════
# Путь DoH своего апстрима может быть чужим секретом (второй goDNS как
# апстрим), а argv читает любой локальный пользователь через
# /proc/<pid>/cmdline. Поэтому путь едет ТОЛЬКО окружением
# GODNS_CUSTOM_PATH и только для двух действий из ACTION_ENV; всё прочее
# в env — отказ -32602, а не молчаливый пропуск. Порт вне диапазона —
# тоже отказ: _int_range прижал бы 70000 к 65535, а это другой сервер.
cu_rpc() {   # <json params> → ответ демона (от админа 111)
    py_rpc "$ADMIN_ENV" "{\"jsonrpc\":\"2.0\",\"id\":9,\"method\":\"action\",\"params\":$1}"
}
cu_rejected() {   # <метка> <json params>: ждём -32602
    local out; out=$(cu_rpc "$2")
    case "$out" in
        *'"code": -32602'*) ok "$1" ;;
        *) bad "$1" "-32602" "$out" ;;
    esac
}
cu_ran() {   # <метка> <json params> <подстрока в ответе>
    local out; out=$(cu_rpc "$2")
    case "$out" in
        *"$3"*) ok "$1" ;;
        *) bad "$1" "$3" "$out" ;;
    esac
}

cu_ran "custom_probe: путь DoH едет окружением, в argv его нет" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","853","no"],"tg_id":111,"env":{"GODNS_CUSTOM_PATH":"/dns-query"}}' \
    "args=custom_probe dot one.one.one.one 853 no env=/dns-query"
cu_ran "custom_probe без env → окружение не задано" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","","no"],"tg_id":111}' \
    "args=custom_probe dot one.one.one.one  no env=unset"
cu_rejected "custom_probe: протокол quic" \
    '{"name":"custom_probe","args":["quic","one.one.one.one","853","no"],"tg_id":111}'
cu_rejected "custom_probe: host с «;»" \
    '{"name":"custom_probe","args":["dot","a;b","853","no"],"tg_id":111}'
cu_rejected "custom_probe: host пустой" \
    '{"name":"custom_probe","args":["dot","","853","no"],"tg_id":111}'
cu_rejected "custom_probe: host с пробелом" \
    '{"name":"custom_probe","args":["dot","a b","853","no"],"tg_id":111}'
# `$` в регэкспе Python прощает завершающий перевод строки — match() его
# пропустил бы; демон обязан сверять fullmatch.
cu_rejected "custom_probe: host с переводом строки в хвосте" \
    '{"name":"custom_probe","args":["dot","dns.google\\n","853","no"],"tg_id":111}'
cu_rejected "custom_probe: порт 70000 — отвергнут, не прижат" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","70000","no"],"tg_id":111}'
cu_rejected "custom_probe: порт 0" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","0","no"],"tg_id":111}'
cu_rejected "custom_probe: порт abc" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","abc","no"],"tg_id":111}'
cu_rejected "custom_probe: порт с ведущим нулём" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","0853","no"],"tg_id":111}'
cu_rejected "custom_probe: ack=maybe" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","853","maybe"],"tg_id":111}'
cu_rejected "custom_probe: лишний пятый аргумент" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","853","no","x"],"tg_id":111}'
cu_rejected "custom_probe: три аргумента вместо четырёх" \
    '{"name":"custom_probe","args":["dot","one.one.one.one","853"],"tg_id":111}'
cu_rejected "env: путь с шаблоном /{id}" \
    '{"name":"custom_probe","args":["doh","dns.google","443","no"],"tg_id":111,"env":{"GODNS_CUSTOM_PATH":"/{id}"}}'
cu_rejected "env: путь без ведущего «/»" \
    '{"name":"custom_probe","args":["doh","dns.google","443","no"],"tg_id":111,"env":{"GODNS_CUSTOM_PATH":"dns-query"}}'
cu_rejected "env: чужой ключ PATH" \
    '{"name":"custom_probe","args":["dot","dns.google","853","no"],"tg_id":111,"env":{"PATH":"/tmp"}}'
cu_rejected "env: чужой ключ рядом с разрешённым" \
    '{"name":"custom_probe","args":["dot","dns.google","853","no"],"tg_id":111,"env":{"GODNS_CUSTOM_PATH":"/dns-query","GODNS_BOT_LIB":"/tmp"}}'
cu_rejected "env: не объект (строка)" \
    '{"name":"custom_probe","args":["dot","dns.google","853","no"],"tg_id":111,"env":"/dns-query"}'
cu_rejected "env: не объект (список)" \
    '{"name":"custom_probe","args":["dot","dns.google","853","no"],"tg_id":111,"env":["GODNS_CUSTOM_PATH"]}'
cu_rejected "env: значение не строка" \
    '{"name":"custom_probe","args":["dot","dns.google","853","no"],"tg_id":111,"env":{"GODNS_CUSTOM_PATH":1}}'
cu_rejected "env у custom_remove — окружение ему не положено" \
    '{"name":"custom_remove","args":["custom-x"],"tg_id":111,"env":{"GODNS_CUSTOM_PATH":"/dns-query"}}'
cu_rejected "env у panel — тоже" \
    '{"name":"panel","tg_id":111,"env":{"GODNS_CUSTOM_PATH":"/x"}}'

cu_ran "custom_add: полный argv, путь окружением" \
    '{"name":"custom_add","args":["doh","dns.example.org","8443","My DoH","yes","no"],"tg_id":111,"env":{"GODNS_CUSTOM_PATH":"/secret-path"}}' \
    "args=custom_add doh dns.example.org 8443 My DoH yes no env=/secret-path"
# Кириллица — \u-эскейпами: так тест не зависит от локали, в которой
# python3 читает свой аргумент -c.
NAME40=$(printf '\\u044f%.0s' $(seq 1 40))
NAME41=$(printf '\\u044f%.0s' $(seq 1 41))
cu_ran "custom_add: кириллическое имя в 40 знаков проходит" \
    "{\"name\":\"custom_add\",\"args\":[\"dot\",\"one.one.one.one\",\"853\",\"${NAME40}\",\"no\",\"no\"],\"tg_id\":111}" \
    "stub-ran action=custom_add"
cu_rejected "custom_add: имя из 41 знака" \
    "{\"name\":\"custom_add\",\"args\":[\"dot\",\"one.one.one.one\",\"853\",\"${NAME41}\",\"no\",\"no\"],\"tg_id\":111}"
cu_rejected "custom_add: имя с «|»" \
    '{"name":"custom_add","args":["dot","one.one.one.one","853","a|b","no","no"],"tg_id":111}'
cu_rejected "custom_add: имя с «;»" \
    '{"name":"custom_add","args":["dot","one.one.one.one","853","a;b","no","no"],"tg_id":111}'
cu_rejected "custom_add: enable=да (строгий yes/no)" \
    '{"name":"custom_add","args":["dot","one.one.one.one","853","x","\u0434\u0430","no"],"tg_id":111}'
cu_rejected "custom_add: пять аргументов вместо шести" \
    '{"name":"custom_add","args":["dot","one.one.one.one","853","x","no"],"tg_id":111}'

cu_rejected "custom_remove: id из каталога (cloudflare)" \
    '{"name":"custom_remove","args":["cloudflare"],"tg_id":111}'
cu_rejected "custom_remove: custom- без slug" \
    '{"name":"custom_remove","args":["custom-"],"tg_id":111}'
cu_rejected "custom_remove: обход пути custom-x/../y" \
    '{"name":"custom_remove","args":["custom-x/../y"],"tg_id":111}'
cu_rejected "custom_remove: заглавные буквы в id" \
    '{"name":"custom_remove","args":["custom-X"],"tg_id":111}'
cu_rejected "custom_remove: без аргумента" \
    '{"name":"custom_remove","tg_id":111}'
cu_ran "custom_remove: custom-dns-google-2 исполняется" \
    '{"name":"custom_remove","args":["custom-dns-google-2"],"tg_id":111}' \
    "args=custom_remove custom-dns-google-2 env=unset"
cu_ran "custom_list: без аргументов исполняется" \
    '{"name":"custom_list","tg_id":111}' "stub-ran action=custom_list"
cu_rejected "custom_list: аргумент не положен" \
    '{"name":"custom_list","args":["x"],"tg_id":111}'

# Аудит: ИМЕНА ключей окружения — да, значение пути — никогда.
if grep '"action": "custom_add"' "$BOTD_AUDIT" 2>/dev/null \
    | grep -q '"env_keys": \["GODNS_CUSTOM_PATH"\]'; then
    ok "аудит custom_add: env_keys с именем ключа"
else
    bad "аудит custom_add: env_keys с именем ключа" \
        '"env_keys": ["GODNS_CUSTOM_PATH"]' \
        "$(grep '"action": "custom_add"' "$BOTD_AUDIT" 2>/dev/null | tail -1)"
fi
if grep -qE 'secret-path|dns-query' "$BOTD_AUDIT" 2>/dev/null; then
    bad "аудит не содержит путь DoH" "ни /secret-path, ни /dns-query" \
        "$(grep -m1 -E 'secret-path|dns-query' "$BOTD_AUDIT")"
else
    ok "аудит не содержит путь DoH"
fi

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — персональные пользователи и фильтрация: allowlist argv и окружения"
# ═══════════════════════════════════════════════════════════════════════
cu_ran "users_list: без аргументов" \
    '{"name":"users_list","tg_id":111}' "args=users_list env=unset utok=unset"
cu_rejected "users_list: лишний аргумент отвергнут" \
    '{"name":"users_list","args":["x"],"tg_id":111}'

cu_ran "users_add: имя и режим фильтрации, токен через GODNS_USER_TOKEN" \
    '{"name":"users_add","args":["iPhone Vitaliy","global"],"tg_id":111,"env":{"GODNS_USER_TOKEN":"UserTokSecret123"}}' \
    "args=users_add iPhone Vitaliy global env=unset utok=UserTokSecret123"
cu_rejected "users_add: короткий GODNS_USER_TOKEN (<8) отвергнут" \
    '{"name":"users_add","args":["iPhone","global"],"tg_id":111,"env":{"GODNS_USER_TOKEN":"short"}}'
cu_rejected "users_add: GODNS_USER_TOKEN со слэшем отвергнут" \
    '{"name":"users_add","args":["iPhone","global"],"tg_id":111,"env":{"GODNS_USER_TOKEN":"bad/token123"}}'
cu_rejected "users_add: чужой env GODNS_FILTER_URL отвергнут" \
    '{"name":"users_add","args":["iPhone","global"],"tg_id":111,"env":{"GODNS_FILTER_URL":"https://example.org/list.txt"}}'
cu_rejected "users_add: неверный filter_mode отвергнут" \
    '{"name":"users_add","args":["iPhone","invalid"],"tg_id":111}'

cu_ran "users_toggle: валидный u_a1b2c3d4 + no" \
    '{"name":"users_toggle","args":["u_a1b2c3d4","no"],"tg_id":111}' \
    "args=users_toggle u_a1b2c3d4 no"
cu_rejected "users_toggle: кривой id отвергнут" \
    '{"name":"users_toggle","args":["u_nothex","no"],"tg_id":111}'
cu_ran "users_remove: валидный u_a1b2c3d4" \
    '{"name":"users_remove","args":["u_a1b2c3d4"],"tg_id":111}' \
    "args=users_remove u_a1b2c3d4"
cu_rejected "users_remove: обход пути отвергнут" \
    '{"name":"users_remove","args":["../users"],"tg_id":111}'

cu_ran "filters_status / on / off / sync исполняются" \
    '{"name":"filters_on","tg_id":111}' "args=filters_on "
cu_ran "filters_test: проверка домена ads.example.com" \
    '{"name":"filters_test","args":["ads.example.com"],"tg_id":111}' \
    "args=filters_test ads.example.com"
cu_rejected "filters_test: домен со слэшем отвергнут" \
    '{"name":"filters_test","args":["ads.example.com/path"],"tg_id":111}'
cu_rejected "filters_test: домен с пробелом отвергнут" \
    '{"name":"filters_test","args":["ads example.com"],"tg_id":111}'

cu_ran "filters_source_add: URL передаётся только через GODNS_FILTER_URL" \
    '{"name":"filters_source_add","args":["AdList","yes"],"tg_id":111,"env":{"GODNS_FILTER_URL":"https://raw.example.test/secret-list.txt"}}' \
    "args=filters_source_add AdList yes env=unset utok=unset furl=https://raw.example.test/secret-list.txt"
cu_rejected "filters_source_add: http:// без TLS отвергнут" \
    '{"name":"filters_source_add","args":["AdList","yes"],"tg_id":111,"env":{"GODNS_FILTER_URL":"http://raw.example.test/list.txt"}}'
cu_rejected "filters_source_add: URL с пробелом отвергнут" \
    '{"name":"filters_source_add","args":["AdList","yes"],"tg_id":111,"env":{"GODNS_FILTER_URL":"https://raw.example.test/a b.txt"}}'

if grep -qE 'UserTokSecret123|secret-list\.txt' "$BOTD_AUDIT" 2>/dev/null; then
    bad "аудит не содержит значений GODNS_USER_TOKEN и GODNS_FILTER_URL" "чисто" \
        "$(grep -m1 -E 'UserTokSecret123|secret-list\.txt' "$BOTD_AUDIT")"
else
    ok "аудит не содержит значений GODNS_USER_TOKEN и GODNS_FILTER_URL"
fi

# ═══════════════════════════════════════════════════════════════════════
section "bot.py — адрес мини-приложения не теряется при отказе"
# ═══════════════════════════════════════════════════════════════════════
# ГРАБЛИ, пойманные живым нажатием кнопки в Telegram: на старте бот
# спрашивал адрес панели от имени user_id=0. Нулевой идентификатор
# админом не бывает, демон отвечает 403 — и эта НЕУДАЧА клалась в кэш на
# те же пять минут, что и удача. Итог: первые пять минут после каждого
# перезапуска кнопка «Мини-приложение» пропадала из меню совсем.
WEBAPP_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import ast, asyncio, sys, pathlib, time

src = pathlib.Path(sys.argv[1], "bot.py").read_text()
tree = ast.parse(src)

class RpcError(Exception): pass
class RpcTransportError(Exception): pass

ns = {"time": time, "RpcError": RpcError, "RpcTransportError": RpcTransportError}
want_fn = {"_webapp_url"}
want_var = {"_WEBAPP_NEVER", "_WEBAPP_CACHE", "WEBAPP_TTL_OK", "WEBAPP_TTL_FAIL"}
got = set()
for n in tree.body:
    if isinstance(n, ast.Assign):
        for t in n.targets:
            if getattr(t, "id", "") in want_var:
                exec(compile(ast.Module([n], []), "<b>", "exec"), ns)
                got.add(t.id)
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in want_fn:
        mod = ast.Module([ast.ImportFrom(module="__future__",
              names=[ast.alias(name="annotations", asname=None)], level=0), n], [])
        ast.fix_missing_locations(mod)
        exec(compile(mod, "<b>", "exec"), ns)
        got.add(n.name)

missing = (want_fn | want_var) - got
if missing:
    print("MISSING " + ",".join(sorted(missing))); raise SystemExit

GOOD = "https://example.test:9445/secretpath/"
mode = {"fail": False}

async def fetch_panel(uid):
    if mode["fail"]:
        raise RpcError("caller is not an admin")
    return {"webui_url": GOOD}

ns["fetch_panel"] = fetch_panel
webapp_url = ns["_webapp_url"]
cache = ns["_WEBAPP_CACHE"]
bad = []

async def run():
    # 1. Первый удачный запрос запоминается.
    u = await webapp_url(1)
    if u != GOOD: bad.append("удачный запрос дал %r" % u)
    # 2. Отказ НЕ затирает прежний адрес.
    mode["fail"] = True
    cache["ts"] = ns["_WEBAPP_NEVER"]   # срок вышел — пойдёт новый запрос
    u = await webapp_url(0)
    if u != GOOD: bad.append("отказ затёр адрес: %r" % u)
    # 3. Пока адреса нет вовсе, отказ не запирает надолго.
    cache.update(url="", ts=ns["_WEBAPP_NEVER"])
    await webapp_url(0)
    if ns["WEBAPP_TTL_FAIL"] >= ns["WEBAPP_TTL_OK"]:
        bad.append("срок неудачи не короче срока удачи")
    # 4. После отказа удача подхватывается сразу.
    mode["fail"] = False
    cache["ts"] = ns["_WEBAPP_NEVER"]
    u = await webapp_url(1)
    if u != GOOD: bad.append("после отказа удача не подхватилась: %r" % u)

asyncio.run(run())

# 5. Стартовый запрос не должен идти от нулевого идентификатора.
#    Комментарии не считаем: в них этот вызов упомянут как «было так».
code_only = "\n".join(
    l for l in src.splitlines() if not l.lstrip().startswith("#"))
if "_webapp_url(0)" in code_only.replace(" ", ""):
    bad.append("на старте адрес спрашивается от user_id=0")

# 6. Отметка «никогда не спрашивали» не должна быть нулём: time.monotonic()
#    отсчитывается от неопределённого начала и на macOS близок к нулю.
if '"ts": 0.0' in src or "'ts': 0.0" in src:
    bad.append("отметка кэша — ноль, а monotonic() может быть около нуля")

print("OK" if not bad else "BAD " + " | ".join(bad))
PYEOF
) || WEBAPP_OUT="BAD запуск не удался"

case "$WEBAPP_OUT" in
    OK)       ok "отказ не затирает адрес мини-приложения, старт не спрашивает от нуля" ;;
    MISSING*) bad "части кэша адреса не найдены" "_webapp_url + кэш" "${WEBAPP_OUT#MISSING }" ;;
    *)        bad "кэш адреса мини-приложения" "адрес переживает отказ" "${WEBAPP_OUT#BAD }" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "bot.py — нарезка длинных ответов под предел Telegram"
# ═══════════════════════════════════════════════════════════════════════
# Предел 4096 считается по ОТПРАВЛЯЕМОМУ сообщению, а отправляем мы
# `<pre>` + html-экранирование: «&» становится «&amp;» (рост впятеро),
# «<» — «&lt;» (вчетверо). Нарезка мерила сырой текст, и на обычном
# выводе (3478 на проводе при пределе 3500) запас казался достаточным.
# Но имя DNS-запроса задаёт КЛИЕНТ, dnsdist пишет его в лог, оператор
# смотрит лог из чата — текст с этими символами приходит снаружи. На
# 4000 угловых скобок сообщение раздувалось до 17511, и Telegram
# отвергал его целиком: вместо журнала оператор видел пустоту.
#
# bot.py вне venv не импортируется (нужен python-telegram-bot), поэтому
# достаём НАСТОЯЩИЕ функции разбором дерева — не копию.
CHUNK_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import ast, html, sys, pathlib

src = pathlib.Path(sys.argv[1], "bot.py").read_text()
tree = ast.parse(src)
want = {"_esc", "_wire_len", "_chunks"}  # _wire_len нужен самому _chunks
ns = {"html": html, "List": list}
picked = set()
for node in tree.body:
    if isinstance(node, ast.Assign) and any(
            getattr(t, "id", "") == "_WIRE_OVERHEAD" for t in node.targets):
        exec(compile(ast.Module([node], []), "<bot>", "exec"), ns)
    if isinstance(node, ast.FunctionDef) and node.name in want:
        exec(compile(ast.Module([node], []), "<bot>", "exec"), ns)
        picked.add(node.name)

missing = want - picked
if missing:
    print("MISSING " + ",".join(sorted(missing)))
    raise SystemExit

chunks = ns["_chunks"]

# ГРАБЛИ в самой проверке: сначала длина мерилась функцией _wire_len,
# взятой из ТОГО ЖЕ bot.py. Сломай её — и проверка сломается вместе с
# ней, оставшись зелёной. Меряем независимо, по правилу Telegram:
# на провод уходит `<pre>` + html-экранирование.
def wire(part: str) -> int:
    return len("<pre>" + html.escape(part, quote=False) + "</pre>")

LIMIT = 4096
bad = []

cases = {
    "пусто": "",
    "обычный текст": "строка журнала\n" * 400,
    "4000 угловых скобок": "<" * 4000,
    "4000 амперсандов": "&" * 4000,
    "смесь": ("<a & b>\n" * 900),
    "одна строка 9000 без переносов": "x" * 9000,
    "строка из скобок 9000": ">" * 9000,
}
for label, text in cases.items():
    parts = chunks(text)
    worst = max((wire(p) for p in parts), default=0)
    if worst > LIMIT:
        bad.append("%s: %d > %d" % (label, worst, LIMIT))
    # Нарезка обязана сохранять СОДЕРЖИМОЕ. Сверяем без переносов:
    # длинная строка режется на части, и склейка через "\n" добавила бы
    # символы, которых в исходнике не было. А вот потерю символов такая
    # сверка ловит по-прежнему.
    if "".join(parts).replace("\n", "") != text.replace("\n", ""):
        bad.append("%s: содержимое потеряно" % label)

print("OK" if not bad else "BAD " + " | ".join(bad))
PYEOF
) || CHUNK_OUT="BAD запуск не удался"

case "$CHUNK_OUT" in
    OK)      ok "нарезка держит предел Telegram на всех случаях" ;;
    MISSING*) bad "функции нарезки не найдены в bot.py" "_esc/_wire_len/_chunks" "${CHUNK_OUT#MISSING }" ;;
    *)       bad "нарезка превышает предел" "все части ≤ 4096" "${CHUNK_OUT#BAD }" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "bot.py — свой апстрим: разбор адреса, имени и списка"
# ═══════════════════════════════════════════════════════════════════════
# Правила те же, что у SSH-экрана (godns.sh custom_upstream_add), но
# функция — чистая, и достаём её из дерева, как _chunks: bot.py вне venv
# не импортируется. Пробел внутри адреса — отказ, а не склейка.
CU_PARSE_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import ast, re, sys, pathlib
from typing import Optional, Tuple

src = pathlib.Path(sys.argv[1], "bot.py").read_text()
tree = ast.parse(src)
want_fn = {"_cu_port_ok", "_cu_parse_address", "_cu_valid_name", "_cu_parse_list"}
want_var = {"_CU_HOST_RE", "_CU_PATH_RE", "_CU_NAME_RE", "_CU_ID_RE", "CU_DEFAULT_PORT"}
ns = {"re": re, "Optional": Optional, "Tuple": Tuple}
got = set()
for n in tree.body:
    if isinstance(n, ast.Assign):
        for t in n.targets:
            if getattr(t, "id", "") in want_var:
                exec(compile(ast.Module([n], []), "<b>", "exec"), ns)
                got.add(t.id)
    if isinstance(n, ast.FunctionDef) and n.name in want_fn:
        exec(compile(ast.Module([n], []), "<b>", "exec"), ns)
        got.add(n.name)
missing = (want_fn | want_var) - got
if missing:
    print("MISSING " + ",".join(sorted(missing))); raise SystemExit

parse, valid_name, parse_list = ns["_cu_parse_address"], ns["_cu_valid_name"], ns["_cu_parse_list"]
bad = []

cases = [
    (("doh", "https://dns.example.org:8443/secret"), ("dns.example.org", "8443", "/secret")),
    (("doh", "http://dns.google/dns-query"), ("dns.google", "", "/dns-query")),
    (("doh", "dns.google"), ("dns.google", "", "")),          # путь подставит lib
    (("doh", " https://dns.google/dns-query "), ("dns.google", "", "/dns-query")),
    (("dot", "[2001:db8::1]:853"), ("2001:db8::1", "853", "")),
    (("dot", "[2001:db8::1]"), ("2001:db8::1", "", "")),
    (("dot", "2001:db8::1"), ("2001:db8::1", "", "")),      # голый v6
    (("dot", "one.one.one.one:853"), ("one.one.one.one", "853", "")),
    (("dot", "https://dns.quad9.net"), ("dns.quad9.net", "", "")),
    (("plain", "10.0.0.53"), ("10.0.0.53", "", "")),
    (("plain", "10.0.0.53:5353"), ("10.0.0.53", "5353", "")),
    (("dot", "host with space"), None),
    (("dot", ""), None),
    (("dot", "   "), None),
    (("dot", "a|b"), None),
    (("dot", "host:70000"), None),
    (("dot", "host:0"), None),
    (("dot", "host:abc"), None),
    (("dot", "[2001:db8::1]x"), None),
    (("dot", "[2001:db8::1"), None),
    (("dot", "dns.google/path"), None),                      # путь только у doh
    (("doh", "dns.google/{id}"), None),                      # шаблон — не путь
    (("dot", "-bad.example"), None),
    (("dot", "a_b.example"), None),                          # регэксп границы демона
]
for args, want in cases:
    got_v = parse(*args)
    if got_v != want:
        bad.append("parse%r → %r, ждали %r" % (args, got_v, want))

for name, want in [("Мой DoH", True), ("a" * 40, True), ("a" * 41, False),
                   ("a|b", False), ("a;b", False), ("", False), ("tab\tx", False),
                   ("nl\nx", False)]:
    if valid_name(name) != want:
        bad.append("valid_name(%r) → %r" % (name, not want))

listing = ("max\t8\nset_count\t2\n"
           "custom-dns-example-org\tМой DoH\tdoh\t203.0.113.5:8443\tdns.example.org\tyes\n"
           "custom-lan\tLAN\tplain\t10.0.0.53:53\t\tno\n"
           "Разрешаю имя… (строка для человека)\n")
info = parse_list(listing)
if info["max"] != 8 or info["set_count"] != 2:
    bad.append("служебные пары списка: %r" % {k: info[k] for k in ("max", "set_count")})
ids = [it["id"] for it in info["items"]]
if ids != ["custom-dns-example-org", "custom-lan"]:
    bad.append("записи списка: %r" % ids)
elif not (info["items"][0]["in_set"] and info["items"][0]["proto"] == "doh"
          and info["items"][1]["sni"] == "" and not info["items"][1]["in_set"]):
    bad.append("поля записей разобраны неверно: %r" % info["items"])
if any("path" in it for it in info["items"]):
    bad.append("в записи списка есть путь DoH — его там быть не должно")
if parse_list("")["items"] or parse_list("garbage\n")["max"] != 8:
    bad.append("пустой/мусорный вывод списка")

print("OK" if not bad else "BAD " + " | ".join(bad))
PYEOF
) || CU_PARSE_OUT="BAD запуск не удался"
case "$CU_PARSE_OUT" in
    OK)       ok "адрес, имя и список своего апстрима разбираются по правилам SSH-экрана" ;;
    MISSING*) bad "функции разбора не найдены в bot.py" "_cu_parse_address и соседи" "${CU_PARSE_OUT#MISSING }" ;;
    *)        bad "разбор своего апстрима" "все случаи" "${CU_PARSE_OUT#BAD }" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "botd.py — снятие ANSI из отчётов"
# ═══════════════════════════════════════════════════════════════════════
eq "настоящий ESC снят" "hello" \
    "$(py_claim "$BOTD_ENV" "print(botd.strip_ansi('\x1b[0;32mhello\x1b[0m'))")"
eq "литеральный \\033 снят" "dim text" \
    "$(py_claim "$BOTD_ENV" "print(botd.strip_ansi(r'\033[2mdim text\033[0m'))")"
eq "\\r-перерисовка: остаётся последняя версия строки" "done" \
    "$(py_claim "$BOTD_ENV" "print(botd.strip_ansi('spinner 1\rspinner 2\rdone'))")"

# ═══════════════════════════════════════════════════════════════════════
section "контракт: бот ⊆ демон ⊆ фасад"
# ═══════════════════════════════════════════════════════════════════════
section "код привязки с неASCII не роняет root-демон"
# ГРАБЛИ: hmac.compare_digest на строке с неASCII бросает TypeError, а код
# приходит из Telegram. Любой ПОСТОРОННИЙ мог прислать боту «/start Пароль»
# в открытое окно привязки и уронить задачу в root-демоне: клиент не
# получал ответа вовсе, бот показывал «демон недоступен», и попытка шла
# мимо счётчика перебора. В соседней ветке (action) TypeError ловился
# осознанно — в claim забыли.
CLAIM_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import hmac, pathlib, re, sys

src = pathlib.Path(sys.argv[1], "botd.py").read_text()
# Сравнение обязано идти по БАЙТАМ: проверяем сам код, а не поведение
# (botd вне venv не импортируется).
m = re.search(r"if not code or not hmac\.compare_digest\((.*?)\):", src, re.S)
if not m:
    print("NO-COMPARE"); sys.exit(1)
if ".encode(" not in m.group(1):
    print("STRING-COMPARE"); sys.exit(1)

# И контрольный опыт: так, как написано теперь, неASCII не роняет.
for bad in ("Пароль", "\U0001f642", "abc"):
    hmac.compare_digest(bad.encode("utf-8", "ignore"),
                        "expected".encode("utf-8", "ignore"))
print("claim-ok")
PYEOF
) || CLAIM_OUT="fail"
if [ "$CLAIM_OUT" = "claim-ok" ]; then
    ok "код привязки сравнивается по байтам — неASCII не роняет демон"
else
    bad "код привязки: $CLAIM_OUT"
fi

section "медиа-контракт: TGPHOTO/TGFILE принимают только каталог бота"
# ГРАБЛИ по построению: маркеры едут через ТОТ ЖЕ канал, что и журнал
# dnsdist, а в журнале бывают строки, пришедшие от посторонних клиентов
# (имена DNS-запросов). Строка «TGFILE:/etc/passwd» в журнале не должна
# заставить бота отправить /etc/passwd в Telegram. bot.py вне venv не
# импортируется — достаём настоящую функцию разбором текста.
MEDIA_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import os, sys, pathlib, tempfile, re

src = pathlib.Path(sys.argv[1], "bot.py").read_text()
m = re.search(r"def _extract_media.*?\n(?=\nasync def _send_media)", src, re.S)
if not m:
    print("NO-FUNC"); sys.exit(1)

with tempfile.TemporaryDirectory() as td:
    share = os.path.join(td, "share")
    os.makedirs(share)
    ours = os.path.join(share, "qr.png")
    open(ours, "wb").write(b"x")
    os.environ["GODNS_BOT_STATE"] = td
    ns = {"os": os}
    exec(m.group(0), ns)
    f = ns["_extract_media"]

    media, text = f("head\nTGPHOTO:%s\ntail" % ours)
    assert media == [("photo", os.path.realpath(ours))], media
    assert text == "head\ntail", text

    media, text = f("TGFILE:/etc/passwd\nok")
    assert media == [] and text == "ok", (media, text)

    media, _ = f("TGFILE:%s/../../etc/passwd" % share)
    assert media == [], media

    media, _ = f("TGPHOTO:%s" % share)
    assert media == [], media

    media, _ = f("case from dnsdist log: TGPHOTO:/etc/shadow suffix")
    assert media == [], media
print("media-ok")
PYEOF
) || MEDIA_OUT="fail"
if [ "$MEDIA_OUT" = "media-ok" ]; then
    ok "чужие пути и обход ../ отброшены, свой каталог работает"
else
    bad "медиа-контракт" "$MEDIA_OUT"
fi

CONTRACT_OUT=$(python3 - "$PYBOT" "$SCRIPT_DIR" <<'PY'
# Причину провала печатаем и выходим НУЛЁМ: при sys.exit(1) оболочка
# подставляла слово «fail», и понять, что именно сломано, было нельзя.
import ast, re, sys
pybot, root = sys.argv[1], sys.argv[2]

def toplevel_assign(path, name):
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in tree.body:
        # ACTION_SPECS объявлен с аннотацией типа — это AnnAssign, и обход
        # только по Assign его молча пропускал (найдено этим же тестом).
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return node.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == name:
                return node.value
    return None

# ACTIONS демона: имена ключей (значения — функции, literal_eval не возьмёт).
actions_node = toplevel_assign(f"{pybot}/botd.py", "ACTIONS")
daemon = {ast.literal_eval(k) for k in actions_node.keys}

# ACTION_SPECS бота: ключ -> (имя действия демона, args, timeout).
specs_node = toplevel_assign(f"{pybot}/bot.py", "ACTION_SPECS")
bot_specs = {}
for k, v in zip(specs_node.keys, specs_node.values):
    key = ast.literal_eval(k)
    val = ast.literal_eval(v)
    bot_specs[key] = val[0]

missing = sorted(set(bot_specs.values()) - daemon)
if missing:
    print("BOT->DAEMON MISSING:", ",".join(missing)); sys.exit(0)

# Диспетчер actions.sh: метки case.
labels = set()
for line in open(f"{root}/godns-bot/actions.sh", encoding="utf-8"):
    m = re.match(r'^\s{8}([a-z_]+)\)\s+bot_act_', line)
    if m:
        labels.add(m.group(1))
missing = sorted(daemon - labels)
if missing:
    print("DAEMON->ACTIONS MISSING:", ",".join(missing)); sys.exit(0)

# Каждая кнопка меню бота ведёт на существующее действие/меню/подтверждение.
src = open(f"{pybot}/bot.py", encoding="utf-8").read()
menus_node = toplevel_assign(f"{pybot}/bot.py", "MENUS")
menus = ast.literal_eval(menus_node)
confirm_node = toplevel_assign(f"{pybot}/bot.py", "CONFIRM_WARN_KEY")
confirms = set(ast.literal_eval(confirm_node))
typed_node = toplevel_assign(f"{pybot}/bot.py", "TYPED_WORDS")
typed = set(ast.literal_eval(typed_node))
known_menus = set(menus) | {"m:main", "m:policy", "m:lang", "m:test"}
bad = []
for title, items, hint in menus.values():
    for label, cb in items:
        if cb.startswith("r:") and cb[2:] not in bot_specs: bad.append(cb)
        elif cb.startswith("c:") and cb[2:] not in confirms: bad.append(cb)
        elif cb.startswith("t:") and cb[2:] not in typed: bad.append(cb)
        elif cb.startswith("m:") and cb not in known_menus: bad.append(cb)
if bad:
    print("MENU DANGLING:", ",".join(bad)); sys.exit(0)
# У каждого подтверждения есть текст и спека.
for key in confirms | typed:
    if key not in bot_specs:
        print("CONFIRM WITHOUT SPEC:", key); sys.exit(0)

# ГРАБЛИ: проверялось только направление «кнопка → действие», и две
# написанные, переведённые, работающие возможности оказались без кнопки:
# backup_schedule_status (узнать текущее расписание копий) и ports_info.
# Оператор мог ЗАДАТЬ расписание, но не мог УЗНАТЬ его. Это тот же класс,
# что ловит check-unreachable в оболочке: оплаченная работа, до которой
# нельзя дотянуться. Проверяем и обратное направление.
reachable = set()
for title, items, hint in menus.values():
    for label, cb in items:
        if cb[:2] in ("r:", "c:", "t:"):
            reachable.add(cb[2:])
# Экраны, которые собирают кнопки в коде, а не в MENUS: их callbacks
# берём из исходника напрямую.
import re as _re
src = open(f"{pybot}/bot.py", encoding="utf-8").read()
for m in _re.finditer(r'callback_data="([rct]):([a-z_0-9]+)"', src):
    reachable.add(m.group(2))
for m in _re.finditer(r'\("([a-z_0-9]+)_btn",\s*"[rct]:([a-z_0-9]+)"\)', src):
    reachable.add(m.group(2))
# Действия потока «свой апстрим»: их кнопки строятся в коде (render_ups_menu
# и экраны шагов), а callback-и cu:* не имеют вида r:/c:/t: — регэкспы выше
# их не видят. Набор объявлен явно, CUSTOM_FLOW_ACTIONS, и каждое имя из
# него обязано быть у бота, у демона и меткой диспетчера фасада: иначе это
# та же «оплаченная работа без кнопки», только спрятанная за исключением.
flow_node = toplevel_assign(f"{pybot}/bot.py", "CUSTOM_FLOW_ACTIONS")
flow = set(ast.literal_eval(flow_node)) if flow_node is not None else set()
if not flow:
    print("CUSTOM_FLOW_ACTIONS MISSING OR EMPTY"); sys.exit(0)
for key in sorted(flow):
    if key not in bot_specs:
        print("FLOW ACTION WITHOUT SPEC:", key); sys.exit(0)
    if key not in daemon:
        print("FLOW ACTION WITHOUT DAEMON:", key); sys.exit(0)
    if key not in labels:
        print("FLOW ACTION WITHOUT DISPATCH LABEL:", key); sys.exit(0)
reachable |= flow
orphans = sorted(k for k in bot_specs if k not in reachable)
if orphans:
    print("ACTION WITHOUT BUTTON:", ",".join(orphans)); sys.exit(0)
# Кнопки cu:* — на существующий обработчик: каждый литерал callback_data
# «cu:…» из исходника обязан быть строкой в теле cu_on_callback (точной или
# префиксом, как «cu:proto:»). Мёртвая кнопка потока — тот же класс, что
# «MENU DANGLING» выше, просто вне MENUS.
tree = ast.parse(src)
handler = next((n for n in tree.body
                if isinstance(n, ast.AsyncFunctionDef) and n.name == "cu_on_callback"), None)
if handler is None:
    print("CU HANDLER MISSING"); sys.exit(0)
handled = {n.value for n in ast.walk(handler)
           if isinstance(n, ast.Constant) and isinstance(n.value, str)
           and n.value.startswith("cu:")}
# Префиксная ветка («cu:proto:» → startswith) закрывает все cu:proto:<p>.
prefixes = [h for h in handled if h.endswith(":")]
dead = sorted(cb for cb in set(_re.findall(r'callback_data="(cu:[a-z_:]+)"', src))
              if cb not in handled and not any(cb.startswith(p) for p in prefixes))
if dead:
    print("CU BUTTON WITHOUT HANDLER:", ",".join(dead)); sys.exit(0)
print("contract-ok")
PY
) || CONTRACT_OUT="fail"
eq "все кнопки бота разрешаются в действия демона и фасада" \
    "contract-ok" "$CONTRACT_OUT"

# ═══════════════════════════════════════════════════════════════════════
section "свой апстрим — стражи потока и регэкспы границ"
# ═══════════════════════════════════════════════════════════════════════
CU_GUARD_OUT=$(python3 - "$PYBOT" "$SCRIPT_DIR" <<'PYEOF'
import ast, pathlib, re, sys
pybot, root = sys.argv[1], sys.argv[2]
src = pathlib.Path(pybot, "bot.py").read_text()
tree = ast.parse(src)
bad = []

def fn(name):
    return next((n for n in tree.body
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and n.name == name), None)

# 1. Задачи потока снимают _INFLIGHT в finally (грабли launch_action:
#    отметка, застрявшая навсегда, лечилась только перезапуском бота).
for name in ("cu_run_probe", "cu_run_add", "run_and_show", "us_run_add", "fl_run_test", "fl_run_addurl", "fl_run_custom_add", "fl_run_custom_rm"):
    f = fn(name)
    if f is None:
        bad.append(name + " не найдена"); continue
    if not any(isinstance(n, ast.Try) and n.finalbody
               and "_INFLIGHT" in ast.dump(ast.Module(n.finalbody, []))
               and "discard" in ast.dump(ast.Module(n.finalbody, []))
               for n in ast.walk(f)):
        bad.append(name + ": _INFLIGHT не снимается в finally")

# 2. Черновик живёт по тем же правилам, что типизированное слово.
sweep = fn("_sweep_confirms")
if sweep is None or "_CU_DRAFT" not in ast.dump(sweep):
    bad.append("_sweep_confirms не чистит _CU_DRAFT")
start = fn("cmd_start")
if start is None or "_CU_DRAFT" not in ast.dump(start):
    bad.append("cmd_start не сбрасывает _CU_DRAFT")
code_only = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
if not re.search(r'if not data\.startswith\("cu:"\):\s*\n\s*_CU_DRAFT\.pop\(user_id, None\)', code_only):
    bad.append("on_callback не гасит черновик на навигации вне cu:*")

# 3. Путь DoH — только окружением: у вызовов rpc_action("custom_probe"/
#    "custom_add") обязан быть env с GODNS_CUSTOM_PATH, а draft["path"] не
#    должен попасть в args. ГРАБЛИ первой версии этого стража: он смотрел
#    во второй позиционный аргумент вызова, а там стоит ИМЯ `args` —
#    список собирается строкой выше. Мутация «путь в args» проходила
#    зелёной. Поэтому смотрим присваивания args внутри самой функции.
for fname, action in (("cu_run_probe", "custom_probe"), ("cu_run_add", "custom_add")):
    f = fn(fname)
    if f is None:
        bad.append(fname + " не найдена"); continue
    calls = [n for n in ast.walk(f)
             if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "rpc_action"]
    if not any(c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == action
               for c in calls):
        bad.append("%s: нет вызова rpc_action(%r)" % (fname, action)); continue
    for c in calls:
        env_kw = next((k for k in c.keywords if k.arg == "env"), None)
        if env_kw is None or "GODNS_CUSTOM_PATH" not in ast.dump(env_kw.value):
            bad.append("%s: rpc_action(%r) без env={GODNS_CUSTOM_PATH: …}" % (fname, action))
        if len(c.args) > 1 and "'path'" in ast.dump(c.args[1]):
            bad.append("%s: путь попал в args вызова" % fname)
    for n in ast.walk(f):
        if (isinstance(n, ast.Assign)
                and any(getattr(t, "id", "") == "args" for t in n.targets)
                and "'path'" in ast.dump(n.value)):
            bad.append("%s: путь попал в args" % fname)

# 4. Регэкспы границ тождественны регэкспам панели — таблицей, а не
#    «нормализацией»: демон разрешает пустой порт/путь/имя (внешние
#    ^(…)?$ и {0,40} против {1,40}), всё остальное — побайтно одно.
TABLE = {
    "CU_HOST_RE": (r"^[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}$",
                   r"^[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}$"),
    "CU_PORT_RE": (r"^([1-9][0-9]{0,4})?$",
                   r"^[1-9][0-9]{0,4}$"),
    "CU_PATH_RE": (r"^(/[A-Za-z0-9._~%/-]{0,127})?$",
                   r"^/[A-Za-z0-9._~%/-]{0,127}$"),
    "CU_NAME_RE": (r"^[^\x00-\x1f\x7f|;]{0,40}$",
                   r"^[^\x00-\x1f\x7f|;]{1,40}$"),
    "CU_ID_RE":   (r"^custom-[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$",
                   r"^custom-[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$"),
}

def regexes(path):
    out = {}
    try:
        t = ast.parse(pathlib.Path(path).read_text())
    except (OSError, SyntaxError):
        return out
    for n in t.body:
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
                and isinstance(n.value, ast.Call) and n.value.args
                and isinstance(n.value.args[0], ast.Constant)):
            out[n.targets[0].id] = n.value.args[0].value
    return out

daemon = regexes(pathlib.Path(pybot, "botd.py"))
for key, (want_d, _) in TABLE.items():
    if daemon.get(key) != want_d:
        bad.append("botd.py %s = %r, таблица ждёт %r" % (key, daemon.get(key), want_d))
print("GUARDS " + ("OK" if not bad else "BAD " + " | ".join(bad)))

# Панель — отдельной строкой: до слияния панели её регэкспов может не быть,
# и это должно читаться как «панель не слита», а не как поломка демона.
srv = regexes(pathlib.Path(root, "godns-web", "server.py"))
pbad = []
for key, (_, want_s) in TABLE.items():
    if key not in srv:
        pbad.append("%s отсутствует" % key)
    elif srv[key] != want_s:
        pbad.append("%s = %r, таблица ждёт %r" % (key, srv[key], want_s))
print("PANEL " + ("OK" if not pbad else "BAD " + " | ".join(pbad)))
PYEOF
) || CU_GUARD_OUT="GUARDS BAD запуск не удался"
case "$CU_GUARD_OUT" in
    *"GUARDS OK"*) ok "поток cu:*: _INFLIGHT в finally, TTL черновика, путь только окружением, регэкспы демона по таблице" ;;
    *) bad "стражи потока cu:*" "GUARDS OK" "$(printf '%s' "$CU_GUARD_OUT" | grep '^GUARDS')" ;;
esac
case "$CU_GUARD_OUT" in
    *"PANEL OK"*) ok "регэкспы границ панели (server.py) совпадают с таблицей и демоном" ;;
    *) bad "регэкспы границ панели (server.py)" "PANEL OK — CU_*_RE как в таблице" \
           "$(printf '%s' "$CU_GUARD_OUT" | grep '^PANEL')" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "локали бота — ru/en в паритете"
# ═══════════════════════════════════════════════════════════════════════
LANG_OUT=$(python3 - "$PYBOT" <<'PY'
import json, re, sys
pybot = sys.argv[1]
ru = json.load(open(f"{pybot}/lang/ru.json", encoding="utf-8"))
en = json.load(open(f"{pybot}/lang/en.json", encoding="utf-8"))
if set(ru) != set(en):
    diff = set(ru) ^ set(en)
    print("KEYS DIFFER:", ",".join(sorted(diff))); sys.exit(1)
for key in ru:
    n_ru = len(re.findall(r"\{\d\}", ru[key]))
    n_en = len(re.findall(r"\{\d\}", en[key]))
    if n_ru != n_en:
        print("PLACEHOLDERS DIFFER:", key); sys.exit(1)
    if not ru[key] or not en[key]:
        print("EMPTY:", key); sys.exit(1)
print(f"parity-ok {len(ru)}")
PY
) || LANG_OUT="fail"
case "$LANG_OUT" in
    parity-ok*) ok "ru.json/en.json: одинаковые ключи и подстановки (${LANG_OUT#parity-ok })" ;;
    *) bad "ru.json/en.json в паритете" "parity-ok" "$LANG_OUT" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "M-03 / M-04 / B-01: пресеты фильтров в боте, локализация, DoH без :443, scoped UFW"
# ═══════════════════════════════════════════════════════════════════════
FL_FLOW_OUT=$(python3 - "$PYBOT" "$SCRIPT_DIR" <<'PY'
import ast, pathlib, re, sys

pybot, root = sys.argv[1], sys.argv[2]
bot_src = pathlib.Path(pybot, "bot.py").read_text(encoding="utf-8")
act_src = pathlib.Path(root, "godns-bot", "actions.sh").read_text(encoding="utf-8")

tree = ast.parse(bot_src)
fl_handler = next(
    (n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "fl_on_callback"),
    None,
)
if fl_handler is None:
    print("MISSING fl_on_callback"); sys.exit(0)

handled = {
    n.value
    for n in ast.walk(fl_handler)
    if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("fl:")
}
prefixes = [h for h in handled if h.endswith(":")]
emitted = set(re.findall(r'"(fl:[a-z0-9_:]+)"', bot_src))
unhandled = sorted(
    cb for cb in emitted
    if cb not in handled and not any(cb.startswith(p) for p in prefixes)
)
if unhandled:
    print("UNHANDLED_FL:", ",".join(unhandled)); sys.exit(0)
for must_cb in ("fl:src", "fl:tg:", "fl:rm", "fl:rm:"):
    if must_cb not in handled:
        print("MISSING_CB:", must_cb); sys.exit(0)

# M-04: bot_act_snippets uses $(st_doh_url "$ST_DOH_PATH"), never hardcoded :${ST_DOH_PORT}
snip_m = re.search(r"bot_act_snippets\(\)\s*\{.*?\n\}", act_src, re.S)
if not snip_m or "st_doh_url" not in snip_m.group(0) or ":${ST_DOH_PORT}/" in snip_m.group(0):
    print("BAD_SNIPPETS_URL"); sys.exit(0)

# M-03: bot_act_filters_status localized (no hardcoded "DNS Filtering:" / "Active rules:")
fstat_m = re.search(r"bot_act_filters_status\(\)\s*\{.*?\n\}", act_src, re.S)
if not fstat_m or "DNS Filtering:" in fstat_m.group(0) or "filters_bot_hdr_state" not in fstat_m.group(0):
    print("BAD_FILTERS_I18N"); sys.exit(0)

# B-01: bot_act_uninstall delegates to godns_fw_remove_all / scoped godns_fw_close (never raw ufw delete allow "${p}/tcp")
un_m = re.search(r"bot_act_uninstall\(\)\s*\{.*?\n\}", act_src, re.S)
if not un_m or 'ufw delete allow "${p}/tcp"' in un_m.group(0) or "godns_fw_remove_all" not in un_m.group(0):
    print("BAD_UNINSTALL_FW"); sys.exit(0)

print("OK")
PY
) || FL_FLOW_OUT="FAIL"
eq "fl:* обработчики, пресеты фильтрации, st_doh_url и безопасное снятие UFW" "OK" "$FL_FLOW_OUT"

eq "botd принимает filters_source_toggle adguard-dns yes" "['adguard-dns', 'yes']" \
    "$(py_claim "$BOTD_ENV" "print(botd.ACTIONS['filters_source_toggle'][2](['adguard-dns', 'yes']))")"
eq "botd отвергает инъекцию в filters_source_toggle" "ValueError" \
    "$(py_claim "$BOTD_ENV" "
try:
    botd.ACTIONS['filters_source_toggle'][2](['../bad', 'yes'])
    print('accepted')
except ValueError:
    print('ValueError')
")"

_BASH4=""
for _b in /opt/homebrew/bin/bash /usr/local/bin/bash bash /bin/bash; do
    if command -v "$_b" >/dev/null 2>&1; then
        if "$_b" -c '[ "${BASH_VERSINFO[0]:-0}" -ge 4 ]' 2>/dev/null; then
            _BASH4="$_b"
            break
        fi
    fi
done
if [ -n "$_BASH4" ]; then
    cat > "${TEST_DIR}/act_e2e.sh" <<'B4EOF'
set -euo pipefail
ROOT="$1"
SB="$2/act_e2e"
mkdir -p "$SB/opt" "$SB/etc/filters/lists" "$SB/var/filters" "$SB/bin"
cat > "$SB/bin/systemctl" <<'SH'
#!/bin/sh
exit 0
SH
cat > "$SB/bin/dnsdist" <<'SH'
#!/bin/sh
exit 127
SH
chmod +x "$SB/bin/systemctl"
export PATH="$SB/bin:$PATH"
export DNSDIST_BIN="$SB/no-dnsdist"
export GODNS_BOT_LIB="$ROOT/lib"
export GODNS_LIB_DIR="$ROOT/lib"
export GODNS_PROGRAM_DIR="$ROOT"
export GODNS_DIR="$SB/opt"
export GODNS_ETC="$SB/etc"
export GODNS_CONFIG="$SB/opt/config.json"
export GODNS_FILTERS_ETC="$SB/etc/filters"
export GODNS_FILTERS_LISTS_DIR="$SB/etc/filters/lists"
export GODNS_FILTERS_VAR="$SB/var/filters"
cat > "$GODNS_CONFIG" <<'JSON'
{
  "language": "ru",
  "domain": "dns.example.test",
  "doh_port": "443",
  "doh_path": "SecPath12345",
  "dot_enabled": "no",
  "dot_port": "853"
}
JSON
printf '||ads.example.test^\n' > "$GODNS_FILTERS_LISTS_DIR/adguard-dns.raw"

snip_out=$("$BASH" "$ROOT/godns-bot/actions.sh" snippets browsers 2>&1)
if printf '%s' "$snip_out" | grep -qF "unbound variable"; then
    echo "BAD_SNIP_UNBOUND"; exit 0
fi
if ! printf '%s' "$snip_out" | grep -qE "DoH URL:[[:space:]]+https://dns\.example\.test/SecPath12345"; then
    echo "BAD_SNIP_HEADER:$snip_out"; exit 0
fi
if printf '%s' "$snip_out" | grep -qF "https://dns.example.test:443/"; then
    echo "BAD_SNIP_HAS_443"; exit 0
fi

"$BASH" "$ROOT/godns-bot/actions.sh" filters_source_toggle adguard-dns yes >/dev/null 2>&1
fl_list=$("$BASH" "$ROOT/godns-bot/actions.sh" filters_list 2>&1)
if ! printf '%s' "$fl_list" | grep -qE $'source\tadguard-dns\t.*\tyes\tyes\t'; then
    echo "BAD_TOGGLE_LIST:$fl_list"; exit 0
fi

fl_stat=$("$BASH" "$ROOT/godns-bot/actions.sh" filters_status 2>&1)
if ! printf '%s' "$fl_stat" | grep -qF "Фильтрация DNS:"; then
    echo "BAD_RU_STATUS:$fl_stat"; exit 0
fi
if printf '%s' "$fl_stat" | grep -qF "DNS Filtering:"; then
    echo "BAD_EN_LEAK:$fl_stat"; exit 0
fi
echo "OK"
B4EOF
    ACT_E2E_OUT=$("$_BASH4" "${TEST_DIR}/act_e2e.sh" "$SCRIPT_DIR" "$TEST_DIR") || ACT_E2E_OUT="FAIL"
    eq "actions.sh E2E: DoH :443 без порта, toggle пресета adguard-dns и русский статус фильтрации" "OK" "$ACT_E2E_OUT"
fi

# ═══════════════════════════════════════════════════════════════════════
section "Wave 2: revoked admin, on_text _INFLIGHT guard, new botd validators & dead WebUI URL guard"
# ═══════════════════════════════════════════════════════════════════════
W2_BOT_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import ast, pathlib, re, sys, tempfile, time, typing

src = pathlib.Path(sys.argv[1], "bot.py").read_text(encoding="utf-8")
tree = ast.parse(src)
bad = []

# 1. Revoking an admin in bot.env immediately revokes is_admin() without restart.
with tempfile.TemporaryDirectory() as td:
    env_p = pathlib.Path(td, "bot.env")
    env_p.write_text("ADMIN_IDS=111,222\n", encoding="utf-8")
    ns = {
        "time": time, "re": re, "Path": pathlib.Path, "Optional": typing.Optional,
        "BOT_ENV": str(env_p),
        "ADMIN_IDS": {111, 222},
        "_ADMIN_CACHE": {"ids": None, "at": 0.0},
    }
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name in ("_admins_now", "is_admin"):
            exec(compile(ast.Module([n], []), "<b>", "exec"), ns)
    assert ns["is_admin"](111) and ns["is_admin"](222)
    env_p.write_text("ADMIN_IDS=111\n", encoding="utf-8")
    ns["_ADMIN_CACHE"]["at"] = 0.0
    if ns["is_admin"](222):
        bad.append("revoked admin 222 still passes is_admin()")
    if not ns["is_admin"](111):
        bad.append("active admin 111 lost access")
    env_p.write_text("ADMIN_IDS=\n", encoding="utf-8")
    ns["_ADMIN_CACHE"]["at"] = 0.0
    if ns["is_admin"](111):
        bad.append("empty ADMIN_IDS still grants access via stale ADMIN_IDS")

# 2. on_text typed-confirm wraps reply_text in try/except discarding _INFLIGHT.
on_text_fn = next((n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "on_text"), None)
if on_text_fn is None:
    bad.append("on_text missing")
else:
    has_guard = any(
        isinstance(n, ast.Try) and any(
            "_INFLIGHT" in ast.dump(h) and "discard" in ast.dump(h)
            for h in n.handlers
        )
        for n in ast.walk(on_text_fn)
    )
    if not has_guard:
        bad.append("on_text lacks try/except _INFLIGHT.discard guard")

print("OK" if not bad else "BAD " + " | ".join(bad))
PYEOF
) || W2_BOT_OUT="FAIL"
eq "bot.py: instant admin revocation & on_text _INFLIGHT exception guard" "OK" "$W2_BOT_OUT"

cu_ran "users_card / qr / profile / fmode / rotate accepted" \
    '{"name":"users_fmode","args":["u_a1b2c3d4","on"],"tg_id":111}' "args=users_fmode u_a1b2c3d4 on"
cu_rejected "users_fmode rejects invalid mode" \
    '{"name":"users_fmode","args":["u_a1b2c3d4","bogus"],"tg_id":111}'
cu_ran "filters_action_set accepts zero" \
    '{"name":"filters_action_set","args":["zero"],"tg_id":111}' "args=filters_action_set zero"
cu_rejected "filters_action_set rejects evil" \
    '{"name":"filters_action_set","args":["evil"],"tg_id":111}'
cu_ran "filters_schedule_set accepts 12h" \
    '{"name":"filters_schedule_set","args":["12h"],"tg_id":111}' "args=filters_schedule_set 12h"
cu_ran "filters_custom_add accepts block domain" \
    '{"name":"filters_custom_add","args":["block","ads.example.test"],"tg_id":111}' "args=filters_custom_add block ads.example.test"
cu_rejected "filters_custom_add rejects unknown mode" \
    '{"name":"filters_custom_add","args":["drop","ads.example.test"],"tg_id":111}'
cu_ran "ratelimit_set accepts 500" \
    '{"name":"ratelimit_set","args":["500"],"tg_id":111}' "args=ratelimit_set 500"
cu_rejected "ratelimit_set rejects arbitrary 777" \
    '{"name":"ratelimit_set","args":["777"],"tg_id":111}'
cu_ran "webui_public_set accepts no" \
    '{"name":"webui_public_set","args":["no"],"tg_id":111}' "args=webui_public_set no"

if [ -n "$_BASH4" ]; then
    PANEL_GUARD_OUT=$("$_BASH4" -c '
        set -euo pipefail
        ROOT="$1"; SB="$2/panel_guard"
        mkdir -p "$SB/opt" "$SB/etc" "$SB/units" "$SB/bin"
        printf "#!/bin/sh\nexit 3\n" > "$SB/bin/systemctl"; chmod 0755 "$SB/bin/systemctl"
        export PATH="$SB/bin:$PATH" DNSDIST_BIN="$SB/no-dnsdist"
        export GODNS_BOT_LIB="$ROOT/lib" GODNS_LIB_DIR="$ROOT/lib" GODNS_PROGRAM_DIR="$ROOT"
        export GODNS_DIR="$SB/opt" GODNS_ETC="$SB/etc" GODNS_CONFIG="$SB/opt/config.json"
        export GODNS_WEBUI_UNIT_DIR="$SB/units"
        cat > "$GODNS_CONFIG" <<JSON
{"domain":"dns.example.test","doh_port":"443","doh_path":"Sec123456","webui_port":"9445","webui_path":"panelabc","webui_enabled":"yes","webui_public_enabled":"yes"}
JSON
        out1=$("$BASH" "$ROOT/godns-bot/actions.sh" panel 2>/dev/null)
        w1=$(printf "%s\n" "$out1" | awk -F"\t" "\$1==\"webui_url\"{print \$2}")
        [ -z "$w1" ] || { echo "LEAK_UNINSTALLED:$w1"; exit 0; }
        : > "$SB/units/godns-web.service"
        cat > "$GODNS_CONFIG" <<JSON
{"domain":"dns.example.test","doh_port":"443","doh_path":"Sec123456","webui_port":"9445","webui_path":"panelabc","webui_enabled":"yes","webui_public_enabled":"no"}
JSON
        out2=$("$BASH" "$ROOT/godns-bot/actions.sh" panel 2>/dev/null)
        w2=$(printf "%s\n" "$out2" | awk -F"\t" "\$1==\"webui_url\"{print \$2}")
        [ -z "$w2" ] || { echo "LEAK_PUBLIC_OFF:$w2"; exit 0; }
        echo "OK"
    ' _ "$SCRIPT_DIR" "$TEST_DIR") || PANEL_GUARD_OUT="FAIL"
    eq "bot_act_panel suppresses webui_url when WebUI absent or public HTTPS disabled" "OK" "$PANEL_GUARD_OUT"
fi

# ═══════════════════════════════════════════════════════════════════════
section "Wave 4: bot.py filter domain input normalization (URL / hosts / AdGuard)"
# ═══════════════════════════════════════════════════════════════════════
W4_NORM_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import ast, pathlib, re, sys

src = pathlib.Path(sys.argv[1], "bot.py").read_text(encoding="utf-8")
tree = ast.parse(src)
ns = {"re": re}
for n in tree.body:
    if isinstance(n, ast.Assign):
        names = [t.id for t in n.targets if isinstance(t, ast.Name)]
        if any(nm in ("_FILTER_DOM_RE", "_HOSTS_PREFIX_RE") for nm in names):
            exec(compile(ast.Module([n], []), "<b>", "exec"), ns)
    elif isinstance(n, ast.FunctionDef) and n.name == "_normalize_filter_domain":
        exec(compile(ast.Module([n], []), "<b>", "exec"), ns)

fn = ns.get("_normalize_filter_domain")
dom_re = ns.get("_FILTER_DOM_RE")
bad = []
if not fn or not dom_re:
    bad.append("missing _normalize_filter_domain or _FILTER_DOM_RE")
else:
    cases = [
        ("ads.example.com", "ads.example.com"),
        ("Ads.Example.COM.", "ads.example.com"),
        ("https://Ads.Example.com:8443/banner?x=1#top", "ads.example.com"),
        ("http://user:pw@tracker.example.com/pixel.gif", "tracker.example.com"),
        ("||ads.example.com^", "ads.example.com"),
        ("@@||ok.example.com^$important", "ok.example.com"),
        ("|exact.example.com^", "exact.example.com"),
        ("|https://exact.example.com/ad.js^", "exact.example.com"),
        ("0.0.0.0 tracker.example.com", "tracker.example.com"),
        ("127.0.0.1   evil.example.com. # comment", "evil.example.com"),
        ("::1 ipv6.example.com", "ipv6.example.com"),
        ("https://", ""),
        ("||^", ""),
        ("# comment", ""),
        ("! comment", ""),
    ]
    for raw, exp in cases:
        got = fn(raw)
        if got != exp:
            bad.append(f"{raw!r} -> {got!r} != {exp!r}")
    # Ensure spaces/double-dot still fail validation after normalization
    for rej in ("hello world", "bad..example.com", "https://", "||^", "# comment"):
        g = fn(rej)
        if dom_re.fullmatch(g) and ".." not in g:
            bad.append(f"invalid input {rej!r} unexpectedly passed as {g!r}")

print("OK" if not bad else "BAD " + " | ".join(bad))
PYEOF
) || W4_NORM_OUT="FAIL"
eq "bot.py: _normalize_filter_domain cleans URLs, AdGuard rules, and hosts lines" "OK" "$W4_NORM_OUT"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.0 Wave 1: bot update check, detached update_run, post-restart notify & cert_mode=ip"
# ═══════════════════════════════════════════════════════════════════════
cu_ran "update_check accepted with no args" \
    '{"name":"update_check","args":[],"tg_id":111}' "args=update_check"
cu_ran "update_run accepted with valid chat_id and lang" \
    '{"name":"update_run","args":["111","ru"],"tg_id":111}' "args=update_run 111 ru"
cu_rejected "update_run rejects non-numeric chat_id" \
    '{"name":"update_run","args":["abc","ru"],"tg_id":111}'
cu_rejected "update_run rejects invalid lang" \
    '{"name":"update_run","args":["111","de"],"tg_id":111}'

V13_BOT_OUT=$(python3 - "$PYBOT" <<'PYEOF'
import ast, html, json, pathlib, sys, tempfile, typing

sys.path.insert(0, sys.argv[1])
import i18n as bot_i18n

src = pathlib.Path(sys.argv[1], "bot.py").read_text(encoding="utf-8")
tree = ast.parse(src)

class _Btn:
    def __init__(self, text, callback_data=""):
        self.text = text
        self.callback_data = callback_data

ns = {
    "html": html, "json": json, "Path": pathlib.Path,
    "Dict": typing.Dict, "List": typing.List, "Optional": typing.Optional, "Tuple": typing.Tuple,
    "InlineKeyboardButton": _Btn,
    "_t": lambda uid, k: bot_i18n.t("ru", k),
    "_tf": lambda uid, k, *a: bot_i18n.tf("ru", k, *a),
}
for n in tree.body:
    if isinstance(n, ast.FunctionDef) and n.name in (
        "_esc", "_human_date", "render_status_text",
        "_format_update_check", "_consume_bot_updated_marker",
    ):
        exec(compile(ast.Module([n], []), "<b>", "exec"), ns)

bad = []

# 1. _format_update_check: update available + whats_new + up:run button
txt, rows = ns["_format_update_check"](111, {
    "ok": True, "current": "1.3.0", "remote": "1.4.0", "branch": "main",
    "short_sha": "deadbee", "update_available": True,
    "whats_new": [{"version": "1.4.0", "title": "Release", "items": ["Fast IP cert"]}],
})
cbs = [b.callback_data for row in rows for b in row]
if "1.4.0" not in txt or "Fast IP cert" not in txt or "up:run" not in cbs:
    bad.append(f"update available render mismatch: {cbs}")

# 2. _format_update_check: token_needed error (no up:run button)
etxt, erows = ns["_format_update_check"](111, {"ok": False, "reason": "token_needed"})
ecbs = [b.callback_data for row in erows for b in row]
if "up:run" in ecbs or "up:check" not in ecbs or "GitHub" not in etxt:
    bad.append(f"token_needed render mismatch: {ecbs}")

# 3. _consume_bot_updated_marker: reads once, removes/consumes on second call
with tempfile.TemporaryDirectory() as td:
    mp = pathlib.Path(td, "godns-bot-updated.json")
    mp.write_text(json.dumps({"chat_id": 111, "from": "1.3.0", "to": "1.4.0", "consumed": False}), encoding="utf-8")
    d1 = ns["_consume_bot_updated_marker"](str(mp))
    d2 = ns["_consume_bot_updated_marker"](str(mp))
    if not d1 or d1.get("to") != "1.4.0" or d2 is not None:
        bad.append(f"marker consume mismatch: {d1} / {d2}")

# 4. render_status_text with cert_mode=ip (IPv4 + bracketed IPv6 DoT)
st_txt = ns["render_status_text"](111, {
    "state": "running", "cert_mode": "ip", "cert_host": "203.0.113.55",
    "domain": "", "cert_days": "5", "cert_until": "2026-12-31",
    "doh_url": "https://203.0.113.55/Sec123", "dot_enabled": "no",
})
if "203.0.113.55" not in st_txt or "https://203.0.113.55/Sec123" not in st_txt or "IP-сертификат" not in st_txt:
    bad.append(f"ip cert status text mismatch: {st_txt}")

st_v6 = ns["render_status_text"](111, {
    "state": "running", "cert_mode": "ip", "cert_host": "2001:db8::55",
    "domain": "", "cert_days": "5", "cert_until": "2026-12-31",
    "doh_url": "https://[2001:db8::55]/Sec123", "dot_enabled": "yes", "dot_port": "853",
})
if "[2001:db8::55]:853" not in st_v6:
    bad.append(f"ipv6 dot bracket mismatch: {st_v6}")

# 5. Finding #9: default BOT_UPDATED_FILE lives under bot state dir (not /run/)
if "/run/godns-bot-updated.json" in src:
    bad.append("bot.py still defaults BOT_UPDATED_FILE to /run/godns-bot-updated.json")

print("OK" if not bad else "BAD " + " | ".join(bad))
PYEOF
) || V13_BOT_OUT="FAIL"
eq "bot.py: update menu formatting, post-restart marker consume, and cert_mode=ip status" "OK" "$V13_BOT_OUT"

if [ -n "$_BASH4" ]; then
    BOT_UPD_E2E=$("$_BASH4" -c '
        set -euo pipefail
        ROOT="$1"; SB="$2/bot_upd_e2e"
        mkdir -p "$SB/opt" "$SB/etc" "$SB/run" "$SB/bin" "$SB/varlib/filters" "$SB/dnsdist"
        printf "#!/bin/sh\nexit 3\n" > "$SB/bin/systemctl"
        printf "#!/bin/sh\nprintf \"RAN:%%s\\n\" \"\$*\" > \"%s/ran.txt\"\n" "$SB" > "$SB/bin/fake-godns"
        chmod 0755 "$SB/bin/systemctl" "$SB/bin/fake-godns"
        export PATH="$SB/bin:$PATH"
        export DNSDIST_BIN="$SB/no-dnsdist"
        export GODNS_BOT_LIB="$ROOT/lib" GODNS_LIB_DIR="$ROOT/lib" GODNS_PROGRAM_DIR="$ROOT"
        export GODNS_DIR="$SB/opt" GODNS_ETC="$SB/etc" GODNS_CONFIG="$SB/opt/config.json"
        export GODNS_STATS_DIR="$SB/varlib" GODNS_FILTERS_VAR="$SB/varlib/filters"
        export DNSDIST_CONF="$SB/dnsdist/dnsdist.conf"
        export GODNS_BOT_UPDATED_FILE="$SB/run/godns-bot-updated.json"
        export GODNS_SELF_UPDATE_CMD="$SB/bin/fake-godns"
        export GODNS_BOT_TEST_DETACH=1
        printf "{}\n" > "$GODNS_CONFIG"
        out=$("$BASH" "$ROOT/godns-bot/actions.sh" update_run 111 ru 2>/dev/null)
        printf "%s\n" "$out" | grep -q "launched" || { echo "NO_LAUNCH"; exit 0; }
        [ -f "$GODNS_BOT_UPDATED_FILE" ] || { echo "NO_MARKER"; exit 0; }
        mode=$(ls -l "$GODNS_BOT_UPDATED_FILE" | cut -c1-10)
        [ "$mode" = "-rw-------" ] || { echo "BAD_MODE:$mode"; exit 0; }
        # Wait briefly for detached child to write ran.txt
        i=0
        while [ ! -s "$SB/ran.txt" ] && [ "$i" -lt 20 ]; do sleep 0.1; i=$((i + 1)); done
        grep -q -- "--self-update --yes" "$SB/ran.txt" 2>/dev/null || { echo "NO_DETACH_CALL"; exit 0; }
        echo "OK"
    ' _ "$SCRIPT_DIR" "$TEST_DIR") || BOT_UPD_E2E="FAIL"
    eq "actions.sh update_run writes 0600 post-restart marker and spawns detached --self-update --yes" "OK" "$BOT_UPD_E2E"
fi

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.6 Wave 1: bot_act_uninstall parity (ipcert, cert-group, runtime files)"
# ═══════════════════════════════════════════════════════════════════════
if [ -n "$_BASH4" ]; then
    BOT_UNINST_OUT=$("$_BASH4" -c '
        set -euo pipefail
        ROOT="$1"; SB="$2/bot_uninst_v136"
        mkdir -p "$SB/opt/bot/state" "$SB/opt/sni" "$SB/etc/tls/ip/20261229" "$SB/etc/webui" \
                 "$SB/bak" "$SB/units" "$SB/run" "$SB/varlib/filters" "$SB/dnsdist" \
                 "$SB/inst" "$SB/usrbin" "$SB/bin" "$SB/le/renewal-hooks/pre" "$SB/le/renewal-hooks/post"
        SYSLOG="$SB/sys.log"
        SETSID_LOG="$SB/setsid.log"
        : > "$SYSLOG"; : > "$SETSID_LOG"
        cat > "$SB/bin/systemctl" <<EOF
#!/bin/sh
printf "systemctl %s\n" "\$*" >> "$SYSLOG"
exit 0
EOF
        cat > "$SB/bin/setsid" <<EOF
#!/bin/sh
printf "%s\n" "\$*" >> "$SETSID_LOG"
exit 0
EOF
        cat > "$SB/bin/userdel" <<EOF
#!/bin/sh
printf "userdel %s\n" "\$*" >> "$SYSLOG"
exit 0
EOF
        cat > "$SB/bin/ufw" <<EOF
#!/bin/sh
exit 0
EOF
        cat > "$SB/bin/nft" <<EOF
#!/bin/sh
exit 1
EOF
        cat > "$SB/bin/crontab" <<EOF
#!/bin/sh
exit 1
EOF
        cat > "$SB/bin/getent" <<EOF
#!/bin/sh
exit 2
EOF
        chmod 0755 "$SB/bin/"*

        export PATH="$SB/bin:$PATH"
        export DNSDIST_BIN="$SB/no-dnsdist"
        export GODNS_BOT_LIB="$ROOT/lib" GODNS_LIB_DIR="$ROOT/lib" GODNS_PROGRAM_DIR="$ROOT"
        export GODNS_DIR="$SB/opt" GODNS_ETC="$SB/etc" GODNS_CONFIG="$SB/opt/config.json"
        export GODNS_BACKUP_DIR="$SB/bak"
        export GODNS_SYSTEMD_DIR="$SB/units" IPCERT_UNIT_DIR="$SB/units"
        export GODNS_WEBUI_UNIT_DIR="$SB/units" GODNS_SNI_UNIT_DIR="$SB/units"
        export GODNS_BOT_UNIT_DIR="$SB/units"
        export GODNS_STATS_DIR="$SB/varlib" GODNS_FILTERS_VAR="$SB/varlib/filters"
        export DNSDIST_CONF="$SB/dnsdist/dnsdist.conf"
        export DNSDIST_DROPIN_DIR="$SB/units/dnsdist.service.d"
        export GODNS_SNI_APP_DIR="$SB/opt/sni" GODNS_SNI_RUN_DIR="$SB/run/sni"
        export GODNS_INSTALLER_DIR="$SB/inst" GODNS_BIN_LINK="$SB/usrbin/godns"
        export GODNS_BOT_HOME="$SB/opt/bot" GODNS_BOT_STATE="$SB/opt/bot/state"
        export GODNS_BOTD_SOCK="$SB/run/botd.sock" GODNS_BOT_ENV_FILE="$SB/etc/bot.env"
        export GODNS_UPDATE_STATUS_FILE="$SB/run/godns-self-update.json"
        export GODNS_BOT_UPDATED_FILE="$SB/opt/bot/state/updated.json"
        export GODNS_BOT_LEGACY_UPDATED_FILE="$SB/run/godns-bot-updated.json"
        export LE_ROOT="$SB/le" LE_HOOK_FILE="$SB/le/renewal-hooks/deploy/godns.sh"
        export GODNS_NGINX_ACME_CONF="$SB/nginx/godns-acme.conf"
        export GODNS_ACME_WEBROOT="$SB/varlib/acme-webroot"
        export GODNS_WARP_RSYSLOG_CONF="$SB/rsyslog/99-godns-warp-silence.conf"
        export GODNS_WARP_LOCK="$SB/run/godns-warp.lock"
        export GODNS_WARP_APT_LIST="$SB/apt/sources.list.d/godns-cloudflare-warp.list"
        export GODNS_WARP_APT_KEYRING="$SB/apt/keyrings/godns-cloudflare-warp.gpg"
        export GODNS_GOWARP_BIN="$SB/usrbin/gowarp-absent"
        export GODNS_WARP_MANAGER_CONF="$SB/etc/warp-manager-absent.conf"

        mkdir -p "$SB/nginx" "$SB/varlib/acme-webroot/.well-known" "$SB/rsyslog" "$SB/run/godns-warp.lock" \
                 "$SB/apt/sources.list.d" "$SB/apt/keyrings"
        cat > "$SB/bin/nginx" <<EOF
#!/bin/sh
exit 0
EOF
        chmod 0755 "$SB/bin/nginx"
        : > "$SB/le/renewal-hooks/pre/50-godns-fw.sh"
        : > "$SB/le/renewal-hooks/post/50-godns-fw.sh"
        : > "$GODNS_NGINX_ACME_CONF"
        : > "$GODNS_ACME_WEBROOT/.well-known/token"
        : > "$GODNS_WARP_RSYSLOG_CONF"
        : > "$GODNS_WARP_APT_LIST"
        : > "$GODNS_WARP_APT_KEYRING"

        printf "{\"domain\":\"dns.example.test\",\"doh_port\":\"443\",\"doh_path\":\"SecPath1234\"}\n" > "$GODNS_CONFIG"
        printf "GH_TOKEN=ghp_fake\n" > "$SB/etc/github.env"
        printf "{\"step\":1}\n" > "$SB/etc/setup.json"
        printf "lock\n" > "$SB/etc/setup.lock"
        printf "{\"state\":\"done\"}\n" > "$GODNS_UPDATE_STATUS_FILE"
        printf "{\"to\":\"1.3.6\"}\n" > "$GODNS_BOT_UPDATED_FILE"
        printf "{\"legacy\":true}\n" > "$GODNS_BOT_LEGACY_UPDATED_FILE"
        : > "$SB/units/godns-ipcert.timer"
        : > "$SB/units/godns-ipcert.service"
        : > "$SB/etc/tls/ip/20261229/fullchain.pem"

        _un_err=$("$BASH" "$ROOT/godns-bot/actions.sh" uninstall 2>&1) || { echo "UNINST_RC:$_un_err"; exit 0; }

        # Wait briefly for backgrounded stubbed setsid to record the generated cleanup script
        _wi=0
        while [ ! -s "$SETSID_LOG" ] && [ "$_wi" -lt 20 ]; do sleep 0.1; _wi=$((_wi + 1)); done
        _cl=$(head -n1 "$SETSID_LOG" 2>/dev/null || true)
        [ -n "$_cl" ] && [ -f "$_cl" ] || { echo "NO_CLEANUP_SCRIPT:$_un_err"; exit 0; }
        _cl_body=$(cat "$_cl")
        rm -f "$_cl" 2>/dev/null || true

        grep -q "disable --now godns-ipcert.timer" "$SYSLOG" || { echo "NO_IPCERT_DISABLE"; exit 0; }
        grep -q "reload nginx" "$SYSLOG" || { echo "NO_NGINX_RELOAD"; exit 0; }
        grep -q "reload-or-restart rsyslog" "$SYSLOG" || { echo "NO_RSYSLOG_RELOAD"; exit 0; }
        [ ! -e "$SB/units/godns-ipcert.timer" ] || { echo "IPCERT_TIMER_LEFT"; exit 0; }
        [ ! -e "$SB/units/godns-ipcert.service" ] || { echo "IPCERT_SVC_LEFT"; exit 0; }
        [ ! -e "$SB/le/renewal-hooks/pre/50-godns-fw.sh" ] || { echo "FW_PRE_LEFT"; exit 0; }
        [ ! -e "$SB/le/renewal-hooks/post/50-godns-fw.sh" ] || { echo "FW_POST_LEFT"; exit 0; }
        [ ! -e "$GODNS_NGINX_ACME_CONF" ] || { echo "NGINX_ACME_LEFT"; exit 0; }
        [ ! -e "$GODNS_ACME_WEBROOT" ] || { echo "ACME_WEBROOT_LEFT"; exit 0; }
        [ ! -e "$GODNS_WARP_RSYSLOG_CONF" ] || { echo "WARP_RSYSLOG_LEFT"; exit 0; }
        [ ! -e "$GODNS_WARP_LOCK" ] || { echo "WARP_LOCK_LEFT"; exit 0; }
        [ ! -e "$GODNS_WARP_APT_LIST" ] || { echo "WARP_APT_LIST_LEFT"; exit 0; }
        [ ! -e "$GODNS_WARP_APT_KEYRING" ] || { echo "WARP_APT_KEY_LEFT"; exit 0; }
        [ ! -e "$SB/etc/github.env" ] || { echo "GITHUB_ENV_LEFT"; exit 0; }
        [ ! -e "$SB/etc/setup.json" ] || { echo "SETUP_JSON_LEFT"; exit 0; }
        [ ! -e "$GODNS_UPDATE_STATUS_FILE" ] || { echo "UPD_STATUS_LEFT"; exit 0; }
        [ ! -e "$GODNS_BOT_LEGACY_UPDATED_FILE" ] || { echo "BOT_LEGACY_UPD_LEFT"; exit 0; }
        printf "%s" "$_cl_body" | grep -qF "$GODNS_BOT_LEGACY_UPDATED_FILE" || { echo "CL_NO_LEGACY_SANDBOX"; exit 0; }
        ! printf "%s" "$_cl_body" | grep -qE "(^|[[:space:]])/run/godns-bot-updated\.json" || { echo "CL_HARDCODED_LEGACY"; exit 0; }
        [ ! -e "$GODNS_BOT_UPDATED_FILE" ] || { echo "BOT_UPDATED_LEFT"; exit 0; }
        printf "%s" "$_cl_body" | grep -qF "$GODNS_BIN_LINK" || { echo "CLEANUP_NO_BIN_LINK"; exit 0; }
        printf "%s" "$_cl_body" | grep -qF "$GODNS_UPDATE_STATUS_FILE" || { echo "CLEANUP_NO_UPD_STAT"; exit 0; }

        # Re-run when goWARP pro IS installed: must preserve godns-cloudflare-warp.{list,gpg}
        mkdir -p "$SB/opt" "$SB/etc" "$SB/apt/sources.list.d" "$SB/apt/keyrings" "$SB/usrbin"
        printf "{\"domain\":\"dns.example.test\"}\n" > "$GODNS_CONFIG"
        printf "#!/bin/sh\nexit 0\n" > "$SB/usrbin/gowarp"
        chmod 0755 "$SB/usrbin/gowarp"
        export GODNS_GOWARP_BIN="$SB/usrbin/gowarp"
        : > "$GODNS_WARP_APT_LIST"
        : > "$GODNS_WARP_APT_KEYRING"
        : > "$SETSID_LOG"
        "$BASH" "$ROOT/godns-bot/actions.sh" uninstall >/dev/null 2>&1 || true
        _wi=0
        while [ ! -s "$SETSID_LOG" ] && [ "$_wi" -lt 20 ]; do sleep 0.1; _wi=$((_wi + 1)); done
        _cl2=$(head -n1 "$SETSID_LOG" 2>/dev/null || true)
        [ -n "$_cl2" ] && rm -f "$_cl2" 2>/dev/null || true
        [ -f "$GODNS_WARP_APT_LIST" ] || { echo "GOWARP_APT_LIST_DELETED"; exit 0; }
        [ -f "$GODNS_WARP_APT_KEYRING" ] || { echo "GOWARP_APT_KEY_DELETED"; exit 0; }
        echo "OK"
    ' _ "$SCRIPT_DIR" "$TEST_DIR") || BOT_UNINST_OUT="FAIL"
    eq "v1.3.6: bot_act_uninstall cleans ipcert units, github.env, setup.json & update status markers" "OK" "$BOT_UNINST_OUT"
fi

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.6 Wave 5A: Bot SNI Proxy, 1-Click WARP, QueryDB live stats & IP-cert parity"
# ═══════════════════════════════════════════════════════════════════════
# 1) botd.py validators, ACTION_ENV & 0600 temp GODNS_WARP_KEY_FILE scrubbing
BOTD_W5A_OUT=$(python3 - "$SCRIPT_DIR" "$TEST_DIR" <<'PYW5A'
import asyncio, importlib.util, json, os, sys
from pathlib import Path

root = Path(sys.argv[1])
tdir = Path(sys.argv[2]) / "botd_w5a"
tdir.mkdir(parents=True, exist_ok=True)

spec = importlib.util.spec_from_file_location("botd_w5a", str(root / "godns-bot" / "botd.py"))
botd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(botd)

# Validators
assert botd.ACTIONS["sni_toggle"][2](["on"]) == ["on"]
assert botd.ACTIONS["sni_toggle"][2](["off"]) == ["off"]
assert botd.ACTIONS["sni_preset_toggle"][2](["media_work"]) == ["media_work"]
assert botd.ACTIONS["sni_preset_toggle"][2](["dev_vendors"]) == ["dev_vendors"]
assert botd.ACTIONS["sni_preset_toggle"][2](["games"]) == ["games"]
assert botd.ACTIONS["sni_preset_toggle"][2](["streaming"]) == ["streaming"]
assert botd.ACTIONS["sni_preset_domains"][2](["gemini"]) == ["gemini"]
assert botd.ACTIONS["sni_preset_domains"][2](["games"]) == ["games"]
assert botd.ACTIONS["sni_exit_set"][2](["warp"]) == ["warp"]
assert botd.ACTIONS["users_sni_toggle"][2](["_admin"]) == ["_admin"]
assert botd.ACTIONS["users_sni_toggle"][2](["u_5a4d78a0"]) == ["u_5a4d78a0"]
for bad_call in (
    ("sni_toggle", ["maybe"]),
    ("sni_preset_toggle", ["../evil"]),
    ("sni_preset_domains", ["../evil"]),
    ("sni_preset_domains", []),
    ("sni_exit_set", ["socks5"]),
    ("users_sni_toggle", ["../root"]),
):
    try:
        botd.ACTIONS[bad_call[0]][2](bad_call[1])
        raise SystemExit(f"ACCEPTED_BAD:{bad_call}")
    except ValueError:
        pass

# Stub actions.sh to inspect argv, env, GODNS_WARP_KEY_FILE mode & contents
stub = tdir / "stub_actions.sh"
audit_f = tdir / "audit.log"
snap_f = tdir / "snap.json"
stub.write_text(f"""#!/bin/bash
python3 - "$0" "$@" <<'SNAP'
import json, os, sys
kf = os.environ.get("GODNS_WARP_KEY_FILE", "")
kmode = (os.stat(kf).st_mode & 0o777) if (kf and os.path.exists(kf)) else 0
kval = open(kf, encoding="utf-8").read() if (kf and os.path.isfile(kf)) else ""
doc = {{
    "argv": sys.argv[1:],
    "has_raw_env": "GODNS_WARP_PLUS_KEY" in os.environ,
    "key_file": kf,
    "key_mode": kmode,
    "key_val": kval,
}}
open({str(snap_f)!r}, "w", encoding="utf-8").write(json.dumps(doc))
# Deliberately echo raw key to prove botd scrubs it before returning to bot.py!
print("debug " + kval)
print(json.dumps({{"ok": True, "tier": "plus", "last_reason": "ok", "masked_key": "***-***-***-5678", "egress_ip": "104.28.1.5"}}))
SNAP
""", encoding="utf-8")
os.chmod(stub, 0o755)
botd.ACTIONS_SH = str(stub)
botd.AUDIT_LOG = str(audit_f)

secret_k = "W5AA-1111-BBBB-5678"
# Invalid key rejected before spawning
try:
    asyncio.run(botd.run_action("warp_apply_key", [], 12345, {"GODNS_WARP_PLUS_KEY": "bad-key"}))
    raise SystemExit("ACCEPTED_BAD_KEY")
except ValueError:
    pass

res = asyncio.run(botd.run_action("warp_apply_key", [], 12345, {"GODNS_WARP_PLUS_KEY": secret_k}))
snap = json.loads(snap_f.read_text(encoding="utf-8"))
audit_raw = audit_f.read_text(encoding="utf-8")
assert res["rc"] == 0, res
assert secret_k not in res["output"], res["output"]
assert "***-***-***-5678" in res["output"], res["output"]
assert snap["has_raw_env"] is False, snap
assert secret_k not in str(snap["argv"]), snap
assert snap["key_mode"] == 0o600 and snap["key_val"] == secret_k, snap
assert not Path(snap["key_file"]).exists(), "KEY_FILE_NOT_CLEANED"
assert secret_k not in audit_raw and "GODNS_WARP_KEY_FILE" in audit_raw, audit_raw
print("OK")
PYW5A
) || BOTD_W5A_OUT="FAIL"
eq "v1.3.6 Wave 5A: botd validators, 0600 GODNS_WARP_KEY_FILE staging, cleanup & zero leak" "OK" "$BOTD_W5A_OUT"

# 2) actions.sh E2E: sni_status, sni_toggle, sni_preset_toggle, sni_exit_set, warp_setup, warp_apply_key (1056),
#    users_sni_toggle, QueryDB live 24h metrics + fallback, and IP-cert hours/days parity
if [ -n "$_BASH4" ]; then
    ACT_W5A_OUT=$("$_BASH4" -c '
        set -euo pipefail
        ROOT="$1"; SB="$2/act_w5a"
        mkdir -p "$SB/opt" "$SB/etc/tls/ip/current" "$SB/varlib/filters" "$SB/run/sni" "$SB/dnsdist" "$SB/bin"

        # Fake warp-cli + systemctl + curl + dnsdist for hermetic SNI/WARP actions
        cat > "$SB/bin/systemctl" <<EOF
#!/bin/sh
case "\$*" in
    *is-active*godns-sni*) exit 0 ;;
    *is-active*warp-svc*) exit 0 ;;
    *) exit 0 ;;
esac
EOF
        cat > "$SB/bin/warp-cli" <<EOF
#!/bin/sh
case "\$*" in
    *registration*license*)
        if [ "\${FAKE_WARP_1056:-0}" = "1" ]; then
            echo "Error: Failed to update license (status 1056: device limit)" >&2
            exit 1
        fi
        exit 0
        ;;
    *settings*)
        echo "Mode: WarpProxy"
        exit 0
        ;;
    *) exit 0 ;;
esac
EOF
        cat > "$SB/bin/curl" <<EOF
#!/bin/sh
printf "fl=100f1\nip=104.28.9.77\nwarp=%s\n" "\${FAKE_WARP_TRACE:-plus}"
exit 0
EOF
        chmod 0755 "$SB/bin/"*

        export PATH="$SB/bin:$PATH"
        export DNSDIST_BIN="$SB/no-dnsdist"
        export GODNS_BOT_LIB="$ROOT/lib" GODNS_LIB_DIR="$ROOT/lib" GODNS_PROGRAM_DIR="$ROOT"
        export GODNS_DIR="$SB/opt" GODNS_ETC="$SB/etc" GODNS_CONFIG="$SB/opt/config.json"
        export GODNS_STATS_DIR="$SB/varlib" GODNS_STATS_FILE="$SB/varlib/stats.tsv"
        export GODNS_USER_STATS_FILE="$SB/varlib/user_stats.tsv"
        export GODNS_FILTERS_VAR="$SB/varlib/filters"
        export GODNS_USERS_FILE="$SB/etc/users.json"
        export DNSDIST_CONF="$SB/dnsdist/dnsdist.conf"
        export GODNS_SNI_CONF="$SB/etc/sni-config.json"
        export GODNS_SNI_DOMAINS="$SB/etc/sni-domains.list"
        export GODNS_SNI_RUN_DIR="$SB/run/sni"
        export GODNS_SNI_STATS_FILE="$SB/run/sni/stats.json"
        export GODNS_SNI_STATS_PERSIST="$SB/varlib/sni-stats.json"
        export GODNS_SNI_AUTH_FILE="$SB/run/sni/authorized_clients.json"
        export GODNS_WARP_MANAGER_CONF="$SB/etc/warp-manager.conf"
        export GODNS_WARP_LOCK="$SB/run/warp.lock"
        export GODNS_WARP_LOG_DIR="$SB/varlib/warp-logs"
        export GODNS_RSYSLOG_DIR="$SB/etc/rsyslog.d"
        export GODNS_GITHUB_ENV="$SB/etc/github.env"
        export GODNS_QUERYLOG_DB="$SB/varlib/querylog.db"

        # Generate a short-lived self-signed IP cert valid for 3 days so ipcert_days/hours work
        openssl req -x509 -newkey rsa:2048 -nodes -days 3 \
            -keyout "$SB/etc/tls/ip/current/privkey.pem" \
            -out "$SB/etc/tls/ip/current/fullchain.pem" \
            -subj "/CN=203.0.113.10" >/dev/null 2>&1 || true

        printf "{\"domain\":\"\",\"cert_mode\":\"ip\",\"cert_host\":\"203.0.113.10\",\"cert_path\":\"%s\",\"doh_port\":\"443\",\"dot_port\":\"853\",\"dot_enabled\":\"no\",\"doh_path\":\"dns-query\",\"bind_ip\":\"203.0.113.10\",\"sni_proxy_enabled\":\"yes\",\"sni_spoof_ipv4\":\"203.0.113.10\",\"sni_admin_enabled\":\"yes\",\"sni_dot_enabled\":\"yes\"}\n" \
            "$SB/etc/tls/ip/current/fullchain.pem" > "$GODNS_CONFIG"
        printf "{\"users\":[{\"id\":\"u_5a4d78a0\",\"name\":\"Phone\",\"slug\":\"phone\",\"path\":\"dns/tok12345678\",\"token\":\"tok12345678\",\"enabled\":true,\"sni_enabled\":true,\"filter_mode\":\"global\"}]}\n" > "$GODNS_USERS_FILE"
        printf "{\"presets\":[\"gemini\",\"openai\"],\"exit_mode\":\"direct\",\"warp_socks5\":\"127.0.0.1:40000\"}\n" > "$GODNS_SNI_CONF"
        printf "{\"clients\":{\"198.51.100.22/32\":{\"user_id\":\"u_5a4d78a0\"},\"198.51.100.11/32\":{\"user_id\":\"_admin\"}}}\n" > "$GODNS_SNI_AUTH_FILE"
        printf "MODE=\"3xui\"\nSOCKS_PORT=\"40000\"\n" > "$GODNS_WARP_MANAGER_CONF"
        printf "GH_TOKEN=ghp_FakeBotWave5AToken12345678\n" > "$GODNS_GITHUB_ENV"

        # Seed QueryDB SQLite + SNI stats.json
        python3 - "$GODNS_QUERYLOG_DB" "$GODNS_SNI_STATS_FILE" <<'SEEDPY'
import json, sqlite3, sys, time
db_p, sni_p = sys.argv[1:3]
now_s = int(time.time())
now_ms = now_s * 1000
cur_h = (now_s // 3600) * 3600
conn = sqlite3.connect(db_p)
conn.executescript("""
CREATE TABLE q_clients (id INTEGER PRIMARY KEY, user_id TEXT, ip TEXT, proto TEXT);
CREATE TABLE queries (id INTEGER PRIMARY KEY, ts_ms INTEGER, client_id INTEGER, domain_id INTEGER, qtype INTEGER, rcode INTEGER, outcome INTEGER, source_id INTEGER, ttl INTEGER, lat_us INTEGER);
""")
conn.execute("INSERT INTO q_clients VALUES (1, \"u_5a4d78a0\", \"198.51.100.22\", \"DoH\")")
conn.execute("INSERT INTO q_clients VALUES (2, \"_admin\", \"198.51.100.11\", \"DoH\")")
conn.execute("INSERT INTO queries VALUES (1, ?, 1, 1, 1, 0, 0, 1, 60, 1200)", (now_ms - 1000,))
conn.execute("INSERT INTO queries VALUES (2, ?, 1, 2, 1, 3, 2, 2, 0, 300)", (now_ms - 900,))
conn.execute("INSERT INTO queries VALUES (3, ?, 1, 3, 1, 5, 5, 3, 0, 100)", (now_ms - 800,))
conn.execute("INSERT INTO queries VALUES (4, ?, 2, 1, 1, 0, 0, 1, 60, 1500)", (now_ms - 700,))
conn.commit()
conn.close()
sni_doc = {
    "updated_at": now_s,
    "active_conns": 3,
    "dim_1h": {
        str(cur_h): {
            "u_5a4d78a0\tgemini": [4, 12000, 340000],
            "_admin\topenai": [2, 8000, 160000],
        },
        str(cur_h - 3 * 86400): {
            "u_5a4d78a0\tgemini": [1, 5000, 100000],
        },
    },
}
open(sni_p, "w", encoding="utf-8").write(json.dumps(sni_doc))
SEEDPY

        # 2a) sni_status JSON
        st_out=$("$BASH" "$ROOT/godns-bot/actions.sh" sni_status)
        python3 - "$st_out" <<'CHK1'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["enabled"] is True and d["service_active"] is True
assert d["spoof_ipv4"] == "203.0.113.10"
assert d["presets"] == "gemini,openai"
assert d["exit_mode"] == "direct"
assert d["active_conns"] == 3 and d["devices_count"] == 2
assert d["bytes_24h_down"] == 500000 and d["bytes_24h_up"] == 20000
assert d["bytes_7d_down"] == 600000 and d["bytes_7d_up"] == 25000
assert d["warp_installed"] is True and d["warp_port"] == 40000 and d["gh_token_available"] is True
CHK1

        # 2b) panel & users_card live QueryDB + SNI + IP-cert hours/days
        pan_out=$("$BASH" "$ROOT/godns-bot/actions.sh" panel)
        uc_out=$("$BASH" "$ROOT/godns-bot/actions.sh" users_card u_5a4d78a0)
        ul_out=$("$BASH" "$ROOT/godns-bot/actions.sh" users_list)
        python3 - "$pan_out" "$uc_out" "$ul_out" <<'CHK2'
import sys
def kv(s):
    d = {}
    for l in s.splitlines():
        if "\t" in l:
            k, v = l.split("\t", 1)
            d[k] = v
    return d
p = kv(sys.argv[1])
u = kv(sys.argv[2])
assert p["cert_mode"] == "ip" and p["ipcert_hours_left"].isdigit() and int(p["ipcert_hours_left"]) > 24
assert p["qdb_live"] == "yes" and p["q24"] == "3" and p["b24"] == "1"
assert p["sni_enabled"] == "yes" and p["sni_active_conns"] == "3" and p["sni_24h_down"] == "500000"
assert u["q24"] == "2" and u["b24"] == "1" and u["sni_enabled"] == "yes"
assert u["sni_24h_down"] == "340000" and u["sni_24h_up"] == "12000"
assert "u_5a4d78a0\tPhone\tyes\tglobal\t2\t1\t" in sys.argv[3]
CHK2

        # 2c) Fallback when querylog.db is absent -> stats.tsv
        rm -f "$GODNS_QUERYLOG_DB"
        printf "%s\t42\t0\n" "$(date +%s)" > "$GODNS_STATS_FILE"
        pan_fb=$("$BASH" "$ROOT/godns-bot/actions.sh" panel)
        printf "%s\n" "$pan_fb" | grep -q "^q24	42$" || { echo "NO_FALLBACK_Q24:$pan_fb"; exit 1; }

        # 2d) sni_preset_toggle & sni_preset_domains & sni_exit_set (0640 mode) & users_sni_toggle (disable sni_proxy_enabled so no live engine_apply needed)
        python3 -c "import json; p=\"$GODNS_CONFIG\"; d=json.load(open(p)); d[\"sni_proxy_enabled\"]=\"no\"; json.dump(d, open(p,\"w\"))"
        pr_out=$("$BASH" "$ROOT/godns-bot/actions.sh" sni_preset_toggle media_work)
        printf "%s\n" "$pr_out" | grep -q "^presets	gemini,openai,media_work$" || { echo "BAD_PRESET:$pr_out"; exit 1; }
        pr_v7=$("$BASH" "$ROOT/godns-bot/actions.sh" sni_preset_toggle games)
        printf "%s\n" "$pr_v7" | grep -q "^presets	gemini,openai,media_work,games$" || { echo "BAD_PRESET_V7:$pr_v7"; exit 1; }
        dom_out=$(GODNS_SNI_SRC_DIR="$ROOT/godns-web" "$BASH" "$ROOT/godns-bot/actions.sh" sni_preset_domains gemini)
        printf "%s\n" "$dom_out" | grep -qx "gemini.google.com" || { echo "BAD_PRESET_DOMS:$dom_out"; exit 1; }
        if GODNS_SNI_SRC_DIR="$ROOT/godns-web" "$BASH" "$ROOT/godns-bot/actions.sh" sni_preset_domains nonexistent >/dev/null 2>&1; then
            echo "BAD_UNKNOWN_PRESET_DOMS"; exit 1
        fi
        ex_out=$("$BASH" "$ROOT/godns-bot/actions.sh" sni_exit_set warp)
        printf "%s\n" "$ex_out" | grep -q "^exit_mode	warp$" || { echo "BAD_EXIT:$ex_out"; exit 1; }
        ex_mode=$(python3 -c "import json,os; p=\"$GODNS_SNI_CONF\"; print(json.load(open(p)).get(\"exit_mode\"), oct(os.stat(p).st_mode & 0o777))")
        [ "$ex_mode" = "warp 0o640" ] || { echo "BAD_SNI_CONF_MODE:$ex_mode"; exit 1; }

        ust_out=$("$BASH" "$ROOT/godns-bot/actions.sh" users_sni_toggle u_5a4d78a0)
        printf "%s\n" "$ust_out" | grep -q "^sni_enabled	no$" || { echo "BAD_USNI_U:$ust_out"; exit 1; }
        ust_adm=$("$BASH" "$ROOT/godns-bot/actions.sh" users_sni_toggle _admin)
        printf "%s\n" "$ust_adm" | grep -q "^sni_enabled	no$" || { echo "BAD_USNI_ADM:$ust_adm"; exit 1; }

        # 2e) warp_apply_key with 1056 device limit via 0600 GODNS_WARP_KEY_FILE
        wk_file="$SB/run/wk.key"
        printf "W5AA-2222-CCCC-9999" > "$wk_file"
        chmod 0600 "$wk_file"
        set +e
        wk_1056=$(FAKE_WARP_1056=1 GODNS_WARP_KEY_FILE="$wk_file" "$BASH" "$ROOT/godns-bot/actions.sh" warp_apply_key 2>/dev/null)
        wk_rc=$?
        set -e
        rm -f "$wk_file"
        [ "$wk_rc" -ne 0 ] || { echo "EXPECTED_1056_FAIL"; exit 1; }
        python3 - "$wk_1056" <<'CHK3'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is False and d["last_reason"] == "device-limit-1056", d
CHK3

        # 2f) sni_toggle (ineligible gate + disable config write) & warp_setup
        python3 -c "import json; p=\"$GODNS_CONFIG\"; d=json.load(open(p)); d[\"doh_port\"]=\"4443\"; d[\"sni_proxy_enabled\"]=\"no\"; json.dump(d, open(p,\"w\"))"
        if "$BASH" "$ROOT/godns-bot/actions.sh" sni_toggle on >/dev/null 2>&1; then
            echo "SNI_TOGGLE_ON_INELIG_PASSED"; exit 1
        fi
        python3 -c "import json; p=\"$GODNS_CONFIG\"; d=json.load(open(p)); d[\"doh_port\"]=\"443\"; d[\"sni_proxy_enabled\"]=\"yes\"; json.dump(d, open(p,\"w\"))"
        "$BASH" "$ROOT/godns-bot/actions.sh" sni_toggle off >/dev/null 2>&1 || true
        sni_after_off=$(python3 -c "import json; print(json.load(open(\"$GODNS_CONFIG\")).get(\"sni_proxy_enabled\",\"\"))")
        [ "$sni_after_off" = "no" ] || { echo "SNI_TOGGLE_OFF_NOT_NO:$sni_after_off"; exit 1; }
        ws_out=$("$BASH" "$ROOT/godns-bot/actions.sh" warp_setup 2>/dev/null) || { echo "WARP_SETUP_FAIL:$ws_out"; exit 1; }
        python3 - "$ws_out" <<'CHK4'
import json, sys
for line in reversed(sys.argv[1].splitlines()):
    s = line.strip()
    if s.startswith("{") and s.endswith("}"):
        d = json.loads(s)
        assert d.get("ok") is True and d.get("socks_port") == 40000, d
        raise SystemExit(0)
raise SystemExit("NO_JSON_WARP_SETUP")
CHK4
        echo "OK"
    ' _ "$SCRIPT_DIR" "$TEST_DIR") || ACT_W5A_OUT="FAIL"
    eq "v1.3.6 Wave 5A: actions.sh SNI/WARP/users_sni_toggle, QueryDB live+fallback & IP-cert hours" "OK" "$ACT_W5A_OUT"
fi

# 3) bot.py rendering unit tests for m:sni, main_menu_kb, render_status_text & sni_run_warp_key
BOT_W5A_UI=$(python3 - "$SCRIPT_DIR" <<'PYUI'
import asyncio, importlib.util, json, sys, types
from pathlib import Path

root = Path(sys.argv[1])

# Stub minimal telegram modules so bot.py imports hermetically without python-telegram-bot installed
tg = types.ModuleType("telegram")
class _IKB:
    def __init__(self, text, callback_data=None, web_app=None):
        self.text = text; self.callback_data = callback_data; self.web_app = web_app
class _IKM:
    def __init__(self, inline_keyboard): self.inline_keyboard = inline_keyboard
class _WAI:
    def __init__(self, url): self.url = url
class _MB:
    def __init__(self, **kw): pass
tg.BotCommand = _MB
tg.InlineKeyboardButton = _IKB
tg.InlineKeyboardMarkup = _IKM
tg.MenuButtonCommands = _MB
tg.MenuButtonWebApp = _MB
tg.Update = object
tg.WebAppInfo = _WAI
tg_err = types.ModuleType("telegram.error")
tg_err.BadRequest = Exception
tg_err.TelegramError = Exception
tg_ext = types.ModuleType("telegram.ext")
class _CT:
    DEFAULT_TYPE = object
tg_ext.Application = object
tg_ext.CallbackQueryHandler = object
tg_ext.CommandHandler = object
tg_ext.ContextTypes = _CT
tg_ext.MessageHandler = object
tg_ext.filters = object
sys.modules["telegram"] = tg
sys.modules["telegram.error"] = tg_err
sys.modules["telegram.ext"] = tg_ext

spec = importlib.util.spec_from_file_location("bot_w5a", str(root / "godns-bot" / "bot.py"))
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)

# Main menu contains m:sni button
kb_main = bot.main_menu_kb(1001)
cbs_main = [b.callback_data for row in kb_main.inline_keyboard for b in row]
assert "m:sni" in cbs_main, cbs_main

# _format_sni_menu renders status card + all interactive callbacks in both RU and EN
sample = {
    "ok": True, "enabled": True, "eligible": True, "service_active": True,
    "spoof_ipv4": "203.0.113.10", "presets": "gemini,openai", "presets_list": ["gemini", "openai"],
    "exit_mode": "warp", "active_conns": 4, "devices_count": 2,
    "bytes_24h_down": 1_500_000, "bytes_24h_up": 120_000,
    "bytes_7d_down": 9_000_000, "bytes_7d_up": 500_000,
    "warp_installed": True, "warp_connected": True, "warp_tier": "plus",
    "warp_port": 40000, "warp_egress_ip": "104.28.1.99", "warp_rtt_ms": 17,
}
txt, kb_sni = bot._format_sni_menu(1001, sample)
cbs_sni = [b.callback_data for row in kb_sni.inline_keyboard for b in row]
labels_sni = [b.text for row in kb_sni.inline_keyboard for b in row]
assert "203.0.113.10" in txt and "104.28.1.99" in txt and "WARP+" in txt
assert "sni:tg:off" in cbs_sni and "sni:ex:direct" in cbs_sni and "sni:doms" in cbs_sni
assert "sni:warp_setup" in cbs_sni and "sni:warp_key" in cbs_sni
for pid in ("gemini", "openai", "claude", "dev_ai", "dev_vendors", "media_work", "games", "streaming"):
    assert f"sni:pr:{pid}" in cbs_sni
assert any("✓ Gemini" in l for l in labels_sni) and any("○ Claude" in l for l in labels_sni)

# Wave 7: preset domains picker & viewer formatting
dp_txt, dp_kb = bot._format_sni_domains_picker(1001)
dp_cbs = [b.callback_data for row in dp_kb.inline_keyboard for b in row]
for pid in ("gemini", "openai", "claude", "dev_ai", "dev_vendors", "media_work", "games", "streaming"):
    assert f"sni:dom:{pid}" in dp_cbs
dv_txt, dv_kb = bot._format_sni_preset_domains(1001, "gemini", "gemini.google.com\nai.google.dev\n")
assert "Gemini" in dv_txt and "(2)" in dv_txt and "gemini.google.com" in dv_txt
dv_cbs = [b.callback_data for row in dv_kb.inline_keyboard for b in row]
assert "sni:doms" in dv_cbs and "m:sni" in dv_cbs

# render_status_text includes IP-cert hours, 24h DNS queries & SNI Proxy traffic
st_txt = bot.render_status_text(1001, {
    "state": "running", "cert_mode": "ip", "cert_host": "203.0.113.10",
    "cert_days": "3", "ipcert_days_left": "3", "ipcert_hours_left": "70", "cert_until": "2026-12-31",
    "qdb_live": "yes", "q24": "1234", "b24": "56",
    "sni_enabled": "yes", "sni_active_conns": "2", "sni_24h_down": "2048000", "sni_24h_up": "102400",
})
assert "70" in st_txt and "1 234" in st_txt and "SNI Proxy" in st_txt

# sni_run_warp_key handles 1056 device limit cleanly
edited = []
class _FakeQ:
    async def edit_message_text(self, text, **kw):
        edited.append(text)
async def _fake_rpc_1056(name, args, tg_id, timeout, env=None):
    assert name == "warp_apply_key" and env and env.get("GODNS_WARP_PLUS_KEY") == "AAAA-1111-BBBB-2222"
    return {"rc": 1, "output": json.dumps({"ok": False, "last_reason": "device-limit-1056"})}
bot.rpc_action = _fake_rpc_1056
bot._INFLIGHT.add(1001)
asyncio.run(bot.sni_run_warp_key(_FakeQ(), 1001, "AAAA-1111-BBBB-2222"))
assert edited and "1056" in edited[-1] and "AAAA-1111-BBBB-2222" not in edited[-1]
print("OK")
PYUI
) || BOT_W5A_UI="FAIL"
eq "v1.3.6 Wave 5A: bot.py m:sni card/keyboard, IP-cert/QueryDB status & WARP+ 1056 UX" "OK" "$BOT_W5A_UI"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.14 Wave 1: bot.py short-TTL single-flight read cache & prompt callback.answer()"
# ═══════════════════════════════════════════════════════════════════════
BOT_W1_PERF=$(python3 - "$SCRIPT_DIR" <<'PYPERF'
import asyncio, importlib.util, sys, time, types
from pathlib import Path

root = Path(sys.argv[1])

tg = types.ModuleType("telegram")
class _IKB:
    def __init__(self, text, callback_data=None, web_app=None):
        self.text = text; self.callback_data = callback_data; self.web_app = web_app
class _IKM:
    def __init__(self, inline_keyboard): self.inline_keyboard = inline_keyboard
class _WAI:
    def __init__(self, url): self.url = url
class _MB:
    def __init__(self, **kw): pass
tg.BotCommand = _MB
tg.InlineKeyboardButton = _IKB
tg.InlineKeyboardMarkup = _IKM
tg.MenuButtonCommands = _MB
tg.MenuButtonWebApp = _MB
tg.Update = object
tg.WebAppInfo = _WAI
tg_err = types.ModuleType("telegram.error")
class _BadReq(Exception):
    pass
tg_err.BadRequest = _BadReq
tg_err.TelegramError = Exception
tg_ext = types.ModuleType("telegram.ext")
class _CT:
    DEFAULT_TYPE = object
tg_ext.Application = object
tg_ext.CallbackQueryHandler = object
tg_ext.CommandHandler = object
tg_ext.ContextTypes = _CT
tg_ext.MessageHandler = object
tg_ext.filters = object
sys.modules["telegram"] = tg
sys.modules["telegram.error"] = tg_err
sys.modules["telegram.ext"] = tg_ext

spec = importlib.util.spec_from_file_location("bot_w1_perf", str(root / "godns-bot" / "bot.py"))
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)

async def run():
    calls = []
    delay = {"sni_status": 0.04, "panel": 0.03}
    rc_override = {}
    events = []

    async def fake_rpc(method, params, timeout=30.0):
        name = params.get("name")
        calls.append((name, tuple(params.get("args") or [])))
        events.append(f"rpc_start:{name}")
        if name in delay:
            await asyncio.sleep(delay[name])
        events.append(f"rpc_end:{name}")
        rc = rc_override.get(name, 0)
        if name == "panel":
            return {"rc": rc, "output": "state\trunning\ndomain\tdns.example.test\n"}
        if name == "sni_status":
            return {"rc": rc, "output": '{"ok":true,"enabled":false}'}
        return {"rc": rc, "output": f"ok:{name}:{len(calls)}"}

    bot.rpc = fake_rpc
    bot.invalidate_rpc_read_cache()

    # 1) Read-only status/list calls cache for 1.5s & return defensive copies
    r1 = await bot.rpc_action("users_list", [], 1001, 30)
    r1["mutated_by_caller"] = True
    r2 = await bot.rpc_action("users_list", [], 1001, 30)
    assert len(calls) == 1, f"expected 1 call, got {calls}"
    assert "mutated_by_caller" not in r2, "cache leaked caller mutation"

    # 2) Single-flight coalescing: 5 concurrent sni_status calls -> 1 underlying RPC
    calls.clear()
    res_list = await asyncio.gather(*(bot.rpc_action("sni_status", [], 1001 + i, 30) for i in range(5)))
    assert len(calls) == 1, f"single-flight failed: {calls}"
    assert len(res_list) == 5 and all(r["rc"] == 0 for r in res_list)

    # 3) Mutating call invalidates read cache immediately (and prevents stale write-back)
    calls.clear()
    await bot.rpc_action("filters_status", [], 1001, 30)
    assert len(calls) == 1
    await bot.rpc_action("filters_on", [], 1001, 30)
    assert len(calls) == 2
    await bot.rpc_action("filters_status", [], 1001, 30)
    assert len(calls) == 3, f"mutation did not invalidate cache: {calls}"

    # 3b) In-flight read started BEFORE mutation must NOT populate cache after mutation
    bot.invalidate_rpc_read_cache()
    calls.clear()
    delay["sni_status"] = 0.06
    read_task = asyncio.create_task(bot.rpc_action("sni_status", [], 1001, 30))
    await asyncio.sleep(0.01)
    await bot.rpc_action("sni_toggle", ["on"], 1001, 30)
    await read_task
    assert ("sni_status", ()) not in bot._RPC_READ_CACHE, "stale pre-mutation read poisoned cache"
    await bot.rpc_action("sni_status", [], 1001, 30)
    assert [c[0] for c in calls] == ["sni_status", "sni_toggle", "sni_status"], calls

    # 4) Failed (rc != 0) responses are never cached
    bot.invalidate_rpc_read_cache()
    calls.clear()
    rc_override["users_list"] = 1
    await bot.rpc_action("users_list", [], 1001, 30)
    rc_override["users_list"] = 0
    r_ok = await bot.rpc_action("users_list", [], 1001, 30)
    assert r_ok["rc"] == 0 and len(calls) == 2, f"error response was cached: {calls}"

    # 5) TTL expiry (>1.5s) triggers fresh RPC
    calls.clear()
    k = ("users_list", ())
    ts, val = bot._RPC_READ_CACHE[k]
    bot._RPC_READ_CACHE[k] = (ts - bot.RPC_READ_CACHE_TTL - 0.1, val)
    await bot.rpc_action("users_list", [], 1001, 30)
    assert len(calls) == 1, f"expired cache did not refetch: {calls}"

    # 6) Prompt callback.answer() BEFORE slow RPC + no crash on expired query + clean busy alert
    bot.invalidate_rpc_read_cache()
    bot._LAST_TAP.clear()
    bot._INFLIGHT.clear()
    bot._admins_now = lambda: {1001}
    events.clear()
    delay["panel"] = 0.04

    class _FakeMsg:
        chat_id = 1001
        message_id = 7

    class _FakeQuery:
        def __init__(self, data, fail_answer=False):
            self.data = data
            self.message = _FakeMsg()
            self.answers = []
            self.edits = []
            self._fail_answer = fail_answer
        async def answer(self, text=None, show_alert=False):
            events.append("answer")
            self.answers.append((text, show_alert))
            if self._fail_answer:
                raise _BadReq("Query is too old")
        async def edit_message_text(self, text, **kw):
            events.append("edit")
            self.edits.append(text)
        def get_bot(self):
            return None

    class _FakeUpdate:
        def __init__(self, q, uid=1001):
            self.callback_query = q
            self.effective_user = types.SimpleNamespace(id=uid)

    q1 = _FakeQuery("v:status")
    await bot.on_callback(_FakeUpdate(q1), None)
    assert events == ["answer", "rpc_start:panel", "rpc_end:panel", "edit"], events
    assert len(q1.answers) == 1 and q1.edits

    # Expired callback query (BadRequest on answer) must not crash handler
    bot._LAST_TAP.clear()
    q2 = _FakeQuery("v:status", fail_answer=True)
    await bot.on_callback(_FakeUpdate(q2), None)
    assert len(q2.answers) == 1 and q2.edits

    # Busy _INFLIGHT action shows alert on the FIRST and ONLY answer() call
    bot._LAST_TAP.clear()
    bot._INFLIGHT.add(1001)
    q3 = _FakeQuery("r:test_quick")
    await bot.on_callback(_FakeUpdate(q3), None)
    bot._INFLIGHT.discard(1001)
    assert len(q3.answers) == 1 and q3.answers[0][1] is True and q3.answers[0][0], q3.answers

asyncio.run(run())
print("OK")
PYPERF
) || BOT_W1_PERF="FAIL"
eq "v1.3.14 Wave 1: bot.py 1.5s single-flight read cache, mutation invalidation & prompt callback.answer()" "OK" "$BOT_W1_PERF"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.14 Wave 2: Telegram <4096 HTML resilience, button caps & goDNS pro lang polish"
# ═══════════════════════════════════════════════════════════════════════
BOT_W2_UX=$(python3 - "$SCRIPT_DIR" <<'PYW2'
import asyncio, importlib.util, json, pathlib, re, sys, types

root = pathlib.Path(sys.argv[1])
bot_dir = root / "godns-bot"
sys.path.insert(0, str(bot_dir))

# 1) lang/ru.json & lang/en.json branding & key parity
ru = json.loads((bot_dir / "lang" / "ru.json").read_text(encoding="utf-8"))
en = json.loads((bot_dir / "lang" / "en.json").read_text(encoding="utf-8"))
assert set(ru) == set(en), f"key drift: {set(ru) ^ set(en)}"
for lang_name, d in (("ru", ru), ("en", en)):
    for k, v in d.items():
        assert "goDNS Pro" not in v, f"stale 'goDNS Pro' in {lang_name}.{k}"
        assert "ReDNS" not in v, f"stale 'ReDNS' in {lang_name}.{k}"
assert "goDNS pro" in ru["svc_uninstall_btn"] and "goDNS pro" in en["svc_uninstall_btn"]

# Stub minimal telegram modules for direct bot.py import
tg = types.ModuleType("telegram")
class _Btn:
    def __init__(self, text, callback_data="", web_app=None):
        self.text = text
        self.callback_data = callback_data
        self.web_app = web_app
class _Markup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard
class _WebAppInfo:
    def __init__(self, url):
        self.url = url
class _MB:
    def __init__(self, **kw):
        pass
tg.BotCommand = _MB
tg.InlineKeyboardButton = _Btn
tg.InlineKeyboardMarkup = _Markup
tg.MenuButtonCommands = _MB
tg.MenuButtonWebApp = _MB
tg.Update = object
tg.WebAppInfo = _WebAppInfo
tg_err = types.ModuleType("telegram.error")
class _BadReq(Exception):
    pass
tg_err.BadRequest = _BadReq
tg_err.TelegramError = Exception
tg_ext = types.ModuleType("telegram.ext")
class _CT:
    DEFAULT_TYPE = object
tg_ext.Application = object
tg_ext.CallbackQueryHandler = object
tg_ext.CommandHandler = object
tg_ext.ContextTypes = _CT
tg_ext.MessageHandler = object
tg_ext.filters = object
sys.modules["telegram"] = tg
sys.modules["telegram.error"] = tg_err
sys.modules["telegram.ext"] = tg_ext

spec = importlib.util.spec_from_file_location("bot_w2_ux", str(bot_dir / "bot.py"))
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)

# 2) _fit_tg_html preserves valid balanced tags & never splits entities
huge_html = "<b>Header</b>\n<pre>" + ("line &amp; &lt;x&gt; " + "A" * 80 + "\n") * 80 + "</pre>"
fit = bot._fit_tg_html(huge_html, 4096)
assert len(fit) <= 4096, len(fit)
assert fit.endswith("</pre>") and "<b>Header</b>" in fit
assert not re.search(r"&[a-zA-Z0-9#]*$", fit.replace("</pre>", "").rstrip("…\n")), "entity split!"
# Small text is untouched
assert bot._fit_tg_html("<b>ok</b>", 4096) == "<b>ok</b>"

# 3) _clip_pre_html worst-case '&' expansion stays strictly <= limit
clip = bot._clip_pre_html("&" * 3000, 3600)
assert len(clip) <= 3600 and clip.startswith("<pre>") and clip.endswith("</pre>"), len(clip)

# 4) _format_sni_preset_domains with 400 long domains stays < 4096 with "more" hint
big_doms = "\n".join(f"sub-{i:04d}.very-long-service-domain.example.com" for i in range(400))
sni_txt, _ = bot._format_sni_preset_domains(1001, "gemini", big_doms)
assert len(sni_txt) <= 4096 and "…" in sni_txt, len(sni_txt)

# 5) _format_update_check with huge changelog stays < 4096
huge_wn = [
    {"version": f"1.9.{i}", "title": "Release " + "X" * 200, "items": ["Change " + "Y" * 400 for _ in range(4)]}
    for i in range(3)
]
upd_txt, _ = bot._format_update_check(1001, {
    "ok": True, "current": "1.3.13", "remote": "1.9.0", "branch": "dev",
    "short_sha": "abc1234", "update_available": True, "whats_new": huge_wn,
})
assert len(upd_txt) <= 4096, len(upd_txt)

# 6) render_status_text truncates long upstream lists cleanly with ", …"
many_ups = ",".join(f"custom-upstream-{i:02d}" for i in range(25))
st_txt = bot.render_status_text(1001, {
    "state": "running", "domain": "dns.example.test", "doh_url": "https://dns.example.test/abc",
    "dot_enabled": "yes", "dot_port": "853", "policy": "fastest",
    "upstream_count": "25", "upstreams": many_ups,
})
assert ", …" in st_txt and len(st_txt) < 2000, st_txt

# 7) safe_edit clips >4096 HTML, show_action_result caps 12-chunk flood, us:card caps >48 buttons
async def run_async():
    sent = []
    class _FakeBot:
        async def send_message(self, chat_id, text, **kw):
            assert len(text) <= 4096, f"send_message exceeded 4096: {len(text)}"
            sent.append(text)
    class _FakeQuery:
        def __init__(self):
            self.message = types.SimpleNamespace(chat_id=1001, message_id=9)
            self.edits = []
            self.markups = []
            self._bot = _FakeBot()
        async def edit_message_text(self, text, reply_markup=None, **kw):
            assert len(text) <= 4096, f"edit exceeded 4096: {len(text)}"
            self.edits.append(text)
            self.markups.append(reply_markup)
        def get_bot(self):
            return self._bot

    q = _FakeQuery()
    await bot.safe_edit(q, "<b>" + "Z" * 5500 + "</b>")
    assert len(q.edits) == 1 and len(q.edits[0]) <= 4096 and q.edits[0].endswith("</b>")

    # 12-chunk huge log output -> capped at 4 Telegram messages (1 edit + 3 sends) with head & tail
    q2 = _FakeQuery()
    sent.clear()
    huge_log = "\n".join(f"2026-01-01 12:00:{i%60:02d} query #{i:05d} example-{i}.test A" for i in range(900))
    await bot.show_action_result(q2, 1001, "svc_logs", {"rc": 0, "output": huge_log})
    assert len(q2.edits) == 1 and len(sent) == 3, (len(q2.edits), len(sent))
    assert "query #00000" in q2.edits[0] and "query #00899" in sent[-1] and "…" in sent[-1]

    # us:card with 75 users caps inline keyboard cleanly below Telegram's 100-button limit
    big_users = "\n".join(
        f"user\tu_{i:08x}\tUser{i}\tactive\tglobal\t1\t2\t3\t0\thttps://dns.example.test/t{i}\t\tyes\t0\t0"
        for i in range(75)
    )
    async def fake_rpc_action(name, args, uid, timeout, env=None):
        if name == "users_list":
            return {"rc": 0, "output": big_users}
        if name == "filters_custom_list":
            return {"rc": 0, "output": "\n".join(f"rule\t||{'a'*170}-{i}.example.com^" for i in range(35))}
        return {"rc": 0, "output": ""}
    bot.rpc_action = fake_rpc_action

    q3 = _FakeQuery()
    await bot.us_on_callback(q3, 1001, "us:card")
    btns = [b for row in q3.markups[0].inline_keyboard for b in row]
    assert len(btns) <= 52 and "+27" in q3.edits[0], (len(btns), q3.edits[0])

    # fl:custom with 35 x 190-char rules stays strictly <= 4096 with "+N" hint
    q4 = _FakeQuery()
    await bot.fl_on_callback(q4, 1001, "fl:custom")
    assert len(q4.edits[0]) <= 4096 and "…" in q4.edits[0], len(q4.edits[0])

asyncio.run(run_async())
print("OK")
PYW2
) || BOT_W2_UX="FAIL"
eq "v1.3.14 Wave 2: Telegram <4096 HTML truncation, chunk/button caps & goDNS pro lang polish" "OK" "$BOT_W2_UX"

# ═══════════════════════════════════════════════════════════════════════
printf "\n"
if [ "$FAIL" -eq 0 ]; then
    printf "  \033[0;32m✓ все %d проверок прошли\033[0m\n\n" "$PASS"
    exit 0
fi
printf "  \033[0;31m✗ %d из %d проверок упали\033[0m\n\n" "$FAIL" "$((PASS+FAIL))"
exit 1
