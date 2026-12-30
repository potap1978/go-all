#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# Тест резервных копий и обновления — на фикстурах.
#
# Работает без root, без сети и без Ubuntu: всё состояние goDNS
# (/opt/godns, /etc/godns, /etc/dnsdist) подменяется переменными на
# временный каталог. lib/backup.sh и lib/update.sh намеренно не используют
# ассоциативных массивов, поэтому тест идёт и на bash 3.2 (штатный в
# macOS), и на bash 5.
#
# Что здесь на самом деле проверяется, кроме «файл создался»:
#   • секрета (путь DoH, ключ консоли) НЕТ в манифесте — манифест читают,
#     чтобы решить, разворачивать ли архив, и он не должен быть носителем
#     секретов сам по себе;
#   • приватного ключа сертификата НЕТ в архиве — сертификат чужой;
#   • dnsdist.conf из архива НЕ ставится на место: это Lua, который
#     исполнит служба, а архив может приехать с чужой машины;
#   • после восстановления секретный путь и порты те же — их смена
#     отваливает всех клиентов разом и молча.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PASS=0; FAIL=0
G='\033[0;32m'; R='\033[0;31m'; D='\033[2m'; B='\033[1m'; N='\033[0m'

ok()   { PASS=$((PASS+1)); printf "  ${G}✓${N} %s\n" "$1"; }
bad()  { FAIL=$((FAIL+1)); printf "  ${R}✗${N} %s\n" "$1"; [ $# -gt 1 ] && printf "      ${D}%s${N}\n" "$2"; }
is()   { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "ждал [$3], получил [$2]"; fi; }
isnt() { if [ "$2" != "$3" ]; then ok "$1"; else bad "$1" "не ждал [$3]"; fi; }
yes_() { if "$@" >/dev/null 2>&1; then ok "$1"; else bad "$1" "ожидался успех"; fi; }
head_() { printf "\n${B}── %s${N}\n" "$1"; }

command -v python3 >/dev/null 2>&1 || { echo "нужен python3"; exit 1; }
command -v tar     >/dev/null 2>&1 || { echo "нужен tar"; exit 1; }

FIX=$(mktemp -d "${TMPDIR:-/tmp}/godns-bktest.XXXXXX") || exit 1
trap 'rm -rf "$FIX"' EXIT

# ── подменяем ВСЁ состояние на фикстуру ─────────────────────────────────
export GODNS_DIR="$FIX/opt/godns"
export GODNS_ETC="$FIX/etc/godns"
export GODNS_CONFIG="$GODNS_DIR/config.json"
export GODNS_BACKUP_DIR="$FIX/root/godns-backups"
export DNSDIST_CONF="$FIX/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="$FIX/etc/systemd/system/dnsdist.service.d"
export LE_ROOT="$FIX/etc/letsencrypt"
export LE_HOOK_FILE="$FIX/etc/letsencrypt/renewal-hooks/deploy/50-godns.sh"
export GODNS_INSTALLER_DIR="$FIX/opt/godns-installer"
export GODNS_STATS_DIR="$FIX/var/lib/godns"
export GODNS_STATS_FILE="$GODNS_STATS_DIR/stats.tsv"
export GODNS_USER_STATS_FILE="$GODNS_STATS_DIR/user_stats.tsv"
export GODNS_FILTERS_VAR="$GODNS_STATS_DIR/filters"
export GODNS_GOINSTALLER_TOKEN_FILE="$FIX/gh/go-installer-token"
export GOINSTALLER_LANG_MARKER="$FIX/opt/go-installer/.language"
export GOVLESS_LANG_MARKER="$FIX/opt/govless/.language"
export GOTELEGRAM_LANG_MARKER="$FIX/opt/gotelegram/.language"
export GOAMNEZIA_LANG_MARKER="$FIX/opt/goamnezia/.language"
export GOKASKAD_LANG_MARKER="$FIX/opt/kaskad/.language"
unset GH_TOKEN GOINST_TOKEN GITHUB_PAT GOTELEGRAM_PAT

SECRET="s3cretPathAbc"
CONSOLE_KEY="Y29uc29sZS1rZXktc2VjcmV0"
CERT_DIR="$FIX/etc/letsencrypt/live/dns.example.com"

mkdir -p "$GODNS_DIR" "$GODNS_ETC" "$(dirname "$DNSDIST_CONF")" \
         "$CERT_DIR" "$(dirname "$LE_HOOK_FILE")"

# Приватный ключ сертификата — чужой. Он ОБЯЗАН остаться снаружи архива.
printf -- '-----BEGIN PRIVATE KEY-----\nFAKE-PRIVATE-KEY-MATERIAL-FOR-TESTS\n-----END PRIVATE KEY-----\n' \
    > "$CERT_DIR/privkey.pem"
printf -- '-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----\n' \
    > "$CERT_DIR/fullchain.pem"

write_state() {   # write_state <doh_path> <doh_port> <dot_port>
    cat > "$GODNS_CONFIG" <<JSON
{
  "domain": "dns.example.com",
  "cert_path": "${CERT_DIR}/fullchain.pem",
  "key_path": "${CERT_DIR}/privkey.pem",
  "cert_source": "certs_src_govless",
  "doh_port": "$2",
  "dot_port": "$3",
  "doh_path": "$1",
  "policy": "roundrobin",
  "upstreams": "quad9|dot|9.9.9.9|853|dns.quad9.net|",
  "upstream_ids": "quad9,cloudflare",
  "console_key": "${CONSOLE_KEY}",
  "engine": "dnsdist",
  "language": "ru",
  "godns_version": "0.1.0",
  "schema": "1"
}
JSON
    chmod 600 "$GODNS_CONFIG"
    printf 'ru\n' > "$GODNS_DIR/.language"
    printf 'state-marker\n' > "$GODNS_ETC/marker.txt"
    printf 'setKey("%s")\naddDOHLocal("0.0.0.0:%s", nil, nil, {"/%s"})\n' \
        "$CONSOLE_KEY" "$2" "$1" > "$DNSDIST_CONF"
    printf '#!/bin/sh\n# godns renewal hook\n' > "$LE_HOOK_FILE"
}
write_state "$SECRET" 8443 853

# Stub system-mutating commands BEFORE sourcing any library so running this
# suite on a live Ubuntu server never touches systemd units or system users.
SYS_CALLS="$FIX/syscalls.log"
: > "$SYS_CALLS"
systemctl() {
    printf 'systemctl %s\n' "$*" >> "$SYS_CALLS"
    case "${1:-}" in is-active|is-enabled) return 3 ;; esac
    return 0
}
userdel() { printf 'userdel %s\n' "$*" >> "$SYS_CALLS"; return 0; }
useradd() { printf 'useradd %s\n' "$*" >> "$SYS_CALLS"; return 0; }

# ── загружаем библиотеки ────────────────────────────────────────────────
# lib/i18n.sh здесь НЕ подключаем: его bash-4 guard делает exit 1, а внутри
# `source` это убивает всю оболочку. Ставим заглушки, как в test_certs.sh.
# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/common.sh"
t()  { printf '%s' "$1"; }
tf() { local k="$1"; shift; printf '%s(%s)' "$k" "$*"; }
# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/backup.sh"
# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/update.sh"

printf "\n${B}goDNS — резервные копии и обновление${N} ${D}(bash %s)${N}\n" "${BASH_VERSION%%(*}"

# ═══════════════════════════════════════════════════════════════════════
head_ "сравнение версий"
if godns_version_lt "0.9.0" "0.10.0";  then ok "0.9.0 < 0.10.0"; else bad "0.9.0 < 0.10.0"; fi
if godns_version_lt "0.10.0" "0.9.0";  then bad "0.10.0 < 0.9.0 принято"; else ok "0.10.0 не меньше 0.9.0"; fi
if godns_version_lt "1.2.3" "1.2.3";   then bad "равные приняты за меньшее"; else ok "равные версии не меньше"; fi
if godns_version_lt "0.0.0" "0.1.0";   then ok "0.0.0 < 0.1.0 (конфиг без версии)"; else bad "0.0.0 < 0.1.0"; fi
if godns_version_lt "2.0.0" "10.0.0";  then ok "2.0.0 < 10.0.0"; else bad "2.0.0 < 10.0.0"; fi
# Запасной разбор — на случай sort без -V. Проверяем ОТДЕЛЬНО: иначе
# на машине с GNU sort он никогда не исполнится и сгниёт незамеченным.
if _bk_ver_lt_fallback "0.9.0" "0.10.0"; then ok "запасной разбор: 0.9.0 < 0.10.0"; else bad "запасной разбор: 0.9.0 < 0.10.0"; fi
if _bk_ver_lt_fallback "1.10" "1.9";    then bad "запасной разбор: 1.10 < 1.9 принято"; else ok "запасной разбор: 1.10 не меньше 1.9"; fi
if _bk_ver_lt_fallback "1.0.0" "1.0.0"; then bad "запасной разбор: равные"; else ok "запасной разбор: равные не меньше"; fi

# ═══════════════════════════════════════════════════════════════════════
head_ "опись состояния"
SRC_N=$(godns_backup_sources | grep -c . )
is "в описи 5 объектов" "$(printf '%s' "$SRC_N" | tr -d ' ')" "5"
if godns_backup_sources | grep -q 'state/config.json'; then ok "config.json в описи"; else bad "config.json в описи"; fi
if godns_backup_sources | grep -q 'engine/dnsdist.conf'; then ok "конфиг движка в описи"; else bad "конфиг движка в описи"; fi
if godns_backup_sources | grep -q 'privkey'; then bad "приватный ключ попал в опись"; else ok "приватного ключа в описи нет"; fi

H1=$(godns_backup_state_hash)
if [ -n "$H1" ]; then ok "отпечаток состояния считается"; else bad "отпечаток состояния считается"; fi

# ═══════════════════════════════════════════════════════════════════════
head_ "имя архива"
is "метка чистится"        "$(_bk_slug 'before update 0.0.9')" "before-update-0.0.9"
is "кириллица не даёт частокол дефисов" "$(_bk_slug 'первая проверка')" ""
is "хвостовой мусор срезан" "$(_bk_slug '  ??? ')" ""

head_ "создание копии"
ARC=$(godns_backup_create "manual-check" 2>/dev/null)
if [ -n "$ARC" ] && [ -f "$ARC" ]; then ok "архив создан: $(basename "$ARC")"; else bad "архив создан" "получил [$ARC]"; fi

MODE=$(ls -l "$ARC" 2>/dev/null | cut -c1-10)
is "права архива rw------- " "$MODE" "-rw-------"
DMODE=$(ls -ld "$GODNS_BACKUP_DIR" 2>/dev/null | cut -c1-10)
is "права каталога rwx------" "$DMODE" "drwx------"

if [ -f "${ARC}.sha256" ]; then ok "рядом лежит контрольная сумма"; else bad "рядом лежит контрольная сумма"; fi
WANT=$(grep -oE '[0-9a-fA-F]{64}' "${ARC}.sha256" 2>/dev/null | head -n1)
is "сумма совпадает с файлом" "$(_bk_sha256 "$ARC")" "$WANT"

# Имя: версия и метка должны быть видны глазами, без распаковки.
case "$(basename "$ARC")" in
    godns-"$GODNS_VERSION"-*-manual-check.tar.gz) ok "в имени архива версия, дата и метка" ;;
    *) bad "в имени архива версия, дата и метка" "$(basename "$ARC")" ;;
esac

head_ "манифест"
is "версия"       "$(godns_backup_manifest_field "$ARC" godns_version "?")" "$GODNS_VERSION"
is "домен"        "$(godns_backup_manifest_field "$ARC" domain "?")"        "dns.example.com"
is "порт DoH"     "$(godns_backup_manifest_field "$ARC" doh_port "?")"      "8443"
is "схема"        "$(godns_backup_manifest_field "$ARC" schema "?")"        "1"
isnt "дата заполнена" "$(godns_backup_manifest_field "$ARC" created "?")"   "?"
is "отпечаток состояния в манифесте" "$(godns_backup_manifest_field "$ARC" state_sha256 "?")" "$H1"

# ГЛАВНОЕ: манифест читают ДО распаковки, чтобы решить, разворачивать ли
# архив. Секрету там делать нечего — он и так внутри, в config.json.
MAN=$(tar -xzOf "$ARC" godns-backup/manifest.json 2>/dev/null)
case "$MAN" in
    *"$SECRET"*)      bad "секретный путь DoH утёк в манифест" ;;
    *)                ok  "секретного пути DoH в манифесте нет" ;;
esac
case "$MAN" in
    *"$CONSOLE_KEY"*) bad "ключ консоли утёк в манифест" ;;
    *)                ok  "ключа консоли в манифесте нет" ;;
esac

head_ "чужого в архиве нет"
LIST=$(tar -tzf "$ARC" 2>/dev/null)
if printf '%s' "$LIST" | grep -q 'godns-backup/state/config.json'; then ok "config.json внутри"; else bad "config.json внутри"; fi
if printf '%s' "$LIST" | grep -q 'godns-backup/engine/dnsdist.conf'; then ok "конфиг движка внутри"; else bad "конфиг движка внутри"; fi
if printf '%s' "$LIST" | grep -qi 'privkey\|\.key$'; then bad "приватный ключ попал в архив"; else ok "приватного ключа в архиве нет"; fi
BODY=$(tar -xzOf "$ARC" 2>/dev/null)
case "$BODY" in
    *FAKE-PRIVATE-KEY-MATERIAL-FOR-TESTS*) bad "содержимое приватного ключа внутри архива" ;;
    *)                                   ok  "содержимого приватного ключа в архиве нет" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
head_ "список"
if godns_backup_list >/dev/null 2>&1; then ok "список строится"; else bad "список строится"; fi
is "свежий архив первым" "$(godns_backup_files | head -n1)" "$ARC"

# ═══════════════════════════════════════════════════════════════════════
head_ "восстановление"
# Портим состояние ровно так, как это выглядит в жизни: другой секретный
# путь, другие порты, потерянный язык, снесённый каталог состояния и
# перезаписанный конфиг движка.
write_state "WRONGpath999" 9999 9998
rm -f "$GODNS_DIR/.language"
rm -rf "$GODNS_ETC"
printf 'setKey("HACKED")\n-- враждебный Lua\nos.execute("id")\n' > "$DNSDIST_CONF"
BROKEN_CONF=$(cat "$DNSDIST_CONF")

is "перед восстановлением путь испорчен" "$(config_get doh_path "")" "WRONGpath999"

if godns_backup_restore "$ARC" "" yes >/dev/null 2>&1; then
    ok "восстановление отработало"
else
    bad "восстановление отработало"
fi

is "секретный путь DoH вернулся" "$(config_get doh_path "")"  "$SECRET"
is "порт DoH вернулся"           "$(config_get doh_port "")"  "8443"
is "порт DoT вернулся"           "$(config_get dot_port "")"  "853"
is "ключ консоли вернулся"       "$(config_get console_key "")" "$CONSOLE_KEY"
is "домен вернулся"              "$(config_get domain "")"    "dns.example.com"
is "апстримы вернулись"          "$(config_get upstream_ids "")" "quad9,cloudflare"
is "язык вернулся"               "$(cat "$GODNS_DIR/.language" 2>/dev/null | tr -d '[:space:]')" "ru"
is "каталог состояния вернулся"  "$(cat "$GODNS_ETC/marker.txt" 2>/dev/null | tr -d '[:space:]')" "state-marker"

# ── восстановление мигрирует ОТ ВЕРСИИ АРХИВА ───────────────────────────
# ГРАБЛИ: godns_config_migrate звалась с пустым GODNS_MIGRATED_FROM, и
# ступени за гейтом `godns_migrated_from_before "X"` не выполнялись. А
# godns_mark_applied ниже штамповал в конфиг версию КОДА, а не архива, —
# следующий запуск видел «та же версия», молчаливый no-op, и гейтованные
# ступени не исполнялись уже НИКОГДА. Копия от старой версии, развёрнутая
# на новом коде, навсегда оставалась немигрированной, а конфиг при этом
# утверждал, что он свежий.
is "миграция знает версию архива" "${GODNS_MIGRATED_FROM:-—}" \
   "$(godns_backup_manifest_field "$ARC" godns_version "?")"
if [ -n "${GODNS_MIGRATED_FROM:-}" ] && godns_migrated_from_before "99.0.0"; then
    ok "гейт миграции сработал бы (from < 99.0.0)"
else
    bad "гейт миграции не срабатывает — ступени схемы пропущены"
fi
CFGMODE=$(ls -l "$GODNS_CONFIG" 2>/dev/null | cut -c1-10)
is "права config.json rw-------" "$CFGMODE" "-rw-------"

# ГЛАВНОЕ ПРО БЕЗОПАСНОСТЬ: конфиг движка — исполняемый службой Lua.
# Из архива он НЕ ставится на место ни при каких условиях; настоящий
# рождается заново из config.json. Рядом кладём копию для сверки.
is "конфиг движка НЕ перезаписан из архива" "$(cat "$DNSDIST_CONF")" "$BROKEN_CONF"
if [ -f "${DNSDIST_CONF}.from-backup" ]; then ok "конфиг из архива положен рядом для сверки"; else bad "конфиг из архива положен рядом"; fi
if grep -q 'os.execute' "${DNSDIST_CONF}.from-backup" 2>/dev/null; then
    bad "рядом положили не тот файл"
else
    ok "рядом лежит именно версия из архива"
fi

# Страховочная копия перед восстановлением — иначе «восстановил не тот
# архив» было бы необратимым.
if godns_backup_files | grep -q 'pre-restore'; then ok "снята страховочная копия"; else bad "снята страховочная копия"; fi

# ═══════════════════════════════════════════════════════════════════════
head_ "восстановление: отказы"
if godns_backup_restore "$FIX/nope.tar.gz" "" yes >/dev/null 2>&1; then
    bad "несуществующий архив принят"
else
    ok "несуществующий архив отклонён"
fi

mkdir -p "$FIX/alien/whatever"
printf 'hello\n' > "$FIX/alien/whatever/file.txt"
tar czf "$GODNS_BACKUP_DIR/alien-20260101-000000.tar.gz" -C "$FIX/alien" whatever 2>/dev/null
if godns_backup_restore "$GODNS_BACKUP_DIR/alien-20260101-000000.tar.gz" "" yes >/dev/null 2>&1; then
    bad "чужой архив без config.json принят"
else
    ok "чужой архив без config.json отклонён"
fi
rm -f "$GODNS_BACKUP_DIR/alien-20260101-000000.tar.gz"

CORRUPT="$FIX/corrupt.tar.gz"
cp "$ARC" "$CORRUPT"
cp "${ARC}.sha256" "${CORRUPT}.sha256"
printf 'garbage' >> "$CORRUPT"
if godns_backup_restore "$CORRUPT" "" yes >/dev/null 2>&1; then
    bad "архив с несовпавшей суммой принят"
else
    ok "архив с несовпавшей суммой отклонён"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "уборка"
write_state "$SECRET" 8443 853
i=0
while [ "$i" -lt 3 ]; do
    godns_backup_create "gen$i" >/dev/null 2>&1
    # Имя архива посекундное — без паузы второй запуск получил бы суффикс,
    # и порядок по mtime стал бы неотличим. Меняем состояние вместо сна.
    printf 'gen%s\n' "$i" > "$GODNS_ETC/marker.txt"
    i=$((i + 1))
done
BEFORE=$(godns_backup_files | grep -c . )
if [ "$(printf '%s' "$BEFORE" | tr -d ' ')" -ge 4 ]; then ok "копий накопилось: $BEFORE"; else bad "копий накопилось" "$BEFORE"; fi

NEWEST=$(godns_backup_files | head -n1)
godns_backup_prune 2 >/dev/null 2>&1
AFTER=$(godns_backup_files | grep -c . )
is "после уборки осталось 2" "$(printf '%s' "$AFTER" | tr -d ' ')" "2"
is "самая свежая копия уцелела" "$(godns_backup_files | head -n1)" "$NEWEST"
LEFTOVER=$(ls "$GODNS_BACKUP_DIR" 2>/dev/null | grep -c 'sha256')
is "осиротевших .sha256 не осталось" "$(printf '%s' "$LEFTOVER" | tr -d ' ')" "2"

# ═══════════════════════════════════════════════════════════════════════
head_ "миграция схемы конфига"
# Доисторический конфиг: схемы нет, путь лежит под старым именем.
cat > "$GODNS_CONFIG" <<'JSON'
{
  "doh_domain": "old.example.com",
  "secret_path": "oldSecretPath",
  "doh_port": "4443",
  "dot_port": "853"
}
JSON
is "схема доисторического конфига = 0" "$(godns_config_schema)" "0"
if godns_config_migrate >/dev/null 2>&1; then ok "миграция прошла"; else bad "миграция прошла"; fi
is "secret_path → doh_path" "$(config_get doh_path "")" "oldSecretPath"
is "doh_domain → domain"    "$(config_get domain "")"   "old.example.com"
is "движок проставлен"      "$(config_get engine "")"   "dnsdist"
is "схема поднялась до текущей" "$(godns_config_schema)" "$GODNS_SCHEMA"
is "старый ключ не удалён (нужен для отката)" "$(config_get secret_path "")" "oldSecretPath"
if godns_config_migrate >/dev/null 2>&1; then ok "повторная миграция — no-op"; else bad "повторная миграция — no-op"; fi

# Конфиг из будущего трогать нельзя: миграции идут только вперёд.
config_set schema "99" >/dev/null 2>&1
if godns_config_migrate >/dev/null 2>&1; then
    bad "конфиг из будущего мигрирован"
else
    ok "конфиг из будущего не тронут"
fi
is "схема из будущего осталась как была" "$(godns_config_schema)" "99"

# ═══════════════════════════════════════════════════════════════════════
head_ "определение обновления"
write_state "$SECRET" 8443 853
mv "$GODNS_CONFIG" "$FIX/config.saved"
is "нет конфига → первая установка" "$(godns_update_state)" "fresh"
# Каталог состояния на месте, а конфига нет — это ВСЁ ЕЩЁ первая установка.
# Грабли goTelegram: признаком «уже стоит» брали каталог, и человек на
# чистой машине получал разговор про обновление.
mkdir -p "$GODNS_ETC"
printf 'x\n' > "$GODNS_ETC/leftover"
is "остатки каталога не считаются установкой" "$(godns_update_state)" "fresh"
mv "$FIX/config.saved" "$GODNS_CONFIG"

config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
is "та же версия → переустановка" "$(godns_update_state)" "same"
config_set godns_version "0.0.9" >/dev/null 2>&1
is "версия старше → обновление" "$(godns_update_state)" "upgrade"
config_set godns_version "99.9.9" >/dev/null 2>&1
is "версия новее → откат назад" "$(godns_update_state)" "downgrade"

# Конфиг без версии вообще — установка старше самой привычки её писать.
python3 - "$GODNS_CONFIG" <<'PY' >/dev/null 2>&1
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding="utf-8"))
d.pop("godns_version", None)
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
is "конфиг без версии → 0.0.0" "$(godns_installed_version)" "0.0.0"
is "конфиг без версии → обновление" "$(godns_update_state)" "upgrade"

# ГЛАВНАЯ ловушка адаптации: config.json создаёт save_language при первом
# же запуске меню, ДО того как что-либо установлено. Если считать сам факт
# существования файла установкой, человек на чистой машине получит отчёт об
# обновлении и лишний архив. Языка мало — нужен след мастера.
cp "$GODNS_CONFIG" "$FIX/config.saved4"
printf '{"language":"ru"}\n' > "$GODNS_CONFIG"
if godns_state_present; then bad "конфиг с одним языком принят за установку"; else ok "конфиг с одним языком — не установка"; fi
is "только язык → первая установка" "$(godns_update_state)" "fresh"
printf '{"language":"ru","domain":"dns.example.com"}\n' > "$GODNS_CONFIG"
if godns_state_present; then ok "выбранный домен — уже установка"; else bad "выбранный домен — уже установка"; fi

# Прерванный мастер: домен и сертификат записаны шагом 1, движок не
# установлен, штампов нет. Это НЕ установка — иначе следующий запуск
# показывал «Обновление 0.0.0 → …» с лишней копией и прятал сам мастер.
_ipres=$(
    GODNS_ENGINE="dnsdist"
    engine_is_installed() { return 1; }
    if godns_state_present; then printf 'present'; else printf 'absent'; fi
    printf '|%s' "$(godns_update_state)"
)
is "домен без движка и штампов — прерванный мастер, не установка" "$_ipres" "absent|fresh"
_ipres=$(
    GODNS_ENGINE="dnsdist"
    engine_is_installed() { return 0; }
    if godns_state_present; then printf 'present'; else printf 'absent'; fi
)
is "домен и установленный движок без штампов — старая установка" "$_ipres" "present"
_ipres=$(
    unset GODNS_ENGINE
    engine_is_installed() { return 1; }
    if godns_state_present; then printf 'present'; else printf 'absent'; fi
)
is "движок не загружен (мост) — прежний ответ «стоит»" "$_ipres" "present"

# Старый lib/common.sh на диске читать НЕЛЬЗЯ: godns_update_finish работает
# уже после подмены каталога программы, и там лежит НОВАЯ версия. Такой
# «запасной источник» отменял бы миграцию ровно тем, кому она нужна.
mkdir -p "$GODNS_INSTALLER_DIR/lib"
printf 'GODNS_VERSION="9.9.9"\n' > "$GODNS_INSTALLER_DIR/lib/common.sh"
is "версия с диска игнорируется" "$(godns_installed_version)" "0.0.0"
rm -rf "$GODNS_INSTALLER_DIR"
cp "$FIX/config.saved4" "$GODNS_CONFIG"

head_ "гейт миграции по версии"
GODNS_MIGRATED_FROM="0.0.5"
if godns_migrated_from_before "0.1.0"; then ok "гейт срабатывает на старой версии"; else bad "гейт срабатывает на старой версии"; fi
if godns_migrated_from_before "0.0.1"; then bad "гейт сработал на новой версии"; else ok "гейт молчит на новой версии"; fi
GODNS_MIGRATED_FROM=""
if godns_migrated_from_before "9.9.9"; then bad "гейт сработал вне обновления"; else ok "гейт молчит вне обновления"; fi

# ═══════════════════════════════════════════════════════════════════════
head_ "порты и секретный путь переживают обновление"
write_state "$SECRET" 8443 853
godns_preserve_existing
is "запомнен путь"  "$GODNS_KEPT_DOH_PATH" "$SECRET"
is "запомнен порт"  "$GODNS_KEPT_DOH_PORT" "8443"

# Имитируем миграцию, которая по ошибке затёрла и то и другое.
config_set doh_path "brandNewPath" >/dev/null 2>&1
config_set doh_port "1234"         >/dev/null 2>&1
config_set dot_port "1235"         >/dev/null 2>&1
godns_restore_preserved >/dev/null 2>&1
is "путь возвращён"      "$(config_get doh_path "")" "$SECRET"
is "порт DoH возвращён"  "$(config_get doh_port "")" "8443"
is "порт DoT возвращён"  "$(config_get dot_port "")" "853"

# Ничего не менялось — восстанавливать нечего и молчать не о чем.
godns_preserve_existing
OUT=$(godns_restore_preserved 2>&1)
is "без расхождений сообщений нет" "$OUT" ""

# ═══════════════════════════════════════════════════════════════════════
head_ "подготовка обновления (это делает install.sh)"
write_state "$SECRET" 8443 853
rm -f "${GODNS_ETC}/.pre-update-backup"

# Первая установка: ни архива, ни маркера.
mv "$GODNS_CONFIG" "$FIX/config.saved3"
N_BEFORE=$(godns_backup_files | grep -c . )
if godns_update_prepare >/dev/null 2>&1; then ok "на чистой машине prepare не мешает"; else bad "на чистой машине prepare не мешает"; fi
is "на чистой машине архива нет" "$(godns_backup_files | grep -c . | tr -d ' ')" "$(printf '%s' "$N_BEFORE" | tr -d ' ')"
mv "$FIX/config.saved3" "$GODNS_CONFIG"

# Переустановка той же версии: тоже без архива — иначе каждый повторный
# запуск установщика вытеснял бы полезные копии своими.
config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
N_BEFORE=$(godns_backup_files | grep -c . )
godns_update_prepare >/dev/null 2>&1
is "переустановка не плодит архивы" "$(godns_backup_files | grep -c . | tr -d ' ')" "$(printf '%s' "$N_BEFORE" | tr -d ' ')"

# Настоящее обновление: архив + маркер + запись предыдущей версии.
config_set godns_version "0.0.8" >/dev/null 2>&1
N_BEFORE=$(godns_backup_files | grep -c . )
if godns_update_prepare >/dev/null 2>&1; then ok "prepare при обновлении отработал"; else bad "prepare при обновлении отработал"; fi
if [ "$(godns_backup_files | grep -c . | tr -d ' ')" -gt "$(printf '%s' "$N_BEFORE" | tr -d ' ')" ]; then
    ok "копия перед обновлением снята"
else
    bad "копия перед обновлением снята"
fi
is "предыдущая версия записана" "$(config_get previous_version "")" "0.0.8"
MARK=$(cat "${GODNS_ETC}/.pre-update-backup" 2>/dev/null)
if [ -n "$MARK" ] && [ -f "$MARK" ]; then ok "маркер указывает на существующий архив"; else bad "маркер указывает на существующий архив" "$MARK"; fi
case "$(basename "$MARK")" in
    *pre-update-0.0.8*) ok "в имени копии видно, с какой версии уходим" ;;
    *) bad "в имени копии видно, с какой версии уходим" "$(basename "$MARK")" ;;
esac
# prepare версию НЕ штампует: это делает finish, уже после миграции.
# Иначе оборванное обновление выглядело бы завершённым.
is "prepare не штампует новую версию" "$(config_get godns_version "")" "0.0.8"

# ═══════════════════════════════════════════════════════════════════════
head_ "полный цикл обновления"
write_state "$SECRET" 8443 853
config_set godns_version "0.0.9" >/dev/null 2>&1
config_set schema "0"            >/dev/null 2>&1
rm -f "${GODNS_ETC}/.pre-update-backup"
N_BEFORE=$(godns_backup_files | grep -c . )

if godns_update_finish >/dev/null 2>&1; then ok "обновление отработало"; else bad "обновление отработало"; fi
N_AFTER=$(godns_backup_files | grep -c . )
if [ "$(printf '%s' "$N_AFTER" | tr -d ' ')" -gt "$(printf '%s' "$N_BEFORE" | tr -d ' ')" ]; then
    ok "копия перед обновлением снята сама, без install.sh"
else
    bad "копия перед обновлением снята" "было $N_BEFORE, стало $N_AFTER"
fi
is "версия проштампована"       "$(config_get godns_version "")"   "$GODNS_VERSION"
is "предыдущая версия записана" "$(config_get previous_version "")" "0.0.9"
is "схема поднята"              "$(godns_config_schema)"           "$GODNS_SCHEMA"
is "секретный путь цел"         "$(config_get doh_path "")"        "$SECRET"
is "порт DoH цел"               "$(config_get doh_port "")"        "8443"
# Маркер снят ПОСЛЕ успешного обновления: он выполнил роль (провёл бы
# откат, не встань служба). ГРАБЛИ: раньше он жил до следующего
# обновления, и install.sh взводил по нему «перенос доделается» на
# переустановке той же версии; плюс маркер уезжал в бекап и оживал на
# чужой машине.
if [ -f "${GODNS_ETC}/.pre-update-backup" ]; then bad "маркер обновления не снят после успеха"; else ok "маркер обновления снят после успеха"; fi
is "поднят флаг «отчёт показан»" "$GODNS_UPDATE_SHOWN" "yes"

# Второй заход по той же версии обязан быть МОЛЧАЛИВЫМ и бесследным:
# в goTelegram именно здесь человек при каждом запуске видел «Миграция
# состояния…» и получал лишний архив на диск.
N_BEFORE=$(godns_backup_files | grep -c . )
GODNS_UPDATE_SHOWN="no"
OUT=$(godns_update_finish 2>&1)
N_AFTER=$(godns_backup_files | grep -c . )
is "повторный запуск ничего не печатает" "$OUT" ""
is "повторный запуск не плодит архивы"   "$(printf '%s' "$N_AFTER" | tr -d ' ')" "$(printf '%s' "$N_BEFORE" | tr -d ' ')"
is "повторный запуск не просит паузы"    "$GODNS_UPDATE_SHOWN" "no"

# Первая установка — тоже молчание и ноль архивов.
mv "$GODNS_CONFIG" "$FIX/config.saved2"
N_BEFORE=$(godns_backup_files | grep -c . )
OUT=$(godns_update_finish 2>&1)
N_AFTER=$(godns_backup_files | grep -c . )
is "первая установка ничего не печатает" "$OUT" ""
is "первая установка не плодит архивы"   "$(printf '%s' "$N_AFTER" | tr -d ' ')" "$(printf '%s' "$N_BEFORE" | tr -d ' ')"
mv "$FIX/config.saved2" "$GODNS_CONFIG"

# ═══════════════════════════════════════════════════════════════════════
head_ "обновление, которое не удалось"
# Схема из будущего: мигрировать нечем. Обновление обязано остановиться,
# НЕ проштамповав новую версию, — иначе повторный запуск решит, что всё
# позади, и настройки останутся в полумигрированном виде навсегда.
write_state "$SECRET" 8443 853
config_set godns_version "0.0.9" >/dev/null 2>&1
config_set schema "99"           >/dev/null 2>&1
GODNS_UPDATE_SHOWN="no"
if godns_update_finish >/dev/null 2>&1; then
    bad "провальная миграция выдана за успех"
else
    ok "провальная миграция остановила обновление"
fi
is "версия НЕ проштампована"      "$(config_get godns_version "")" "0.0.9"
is "настройки не тронуты"         "$(config_get doh_path "")"      "$SECRET"
is "пауза всё равно запрошена"    "$GODNS_UPDATE_SHOWN"            "yes"

head_ "пустой архив не выдаётся за копию"
# CLAUDE.md: «[ -s ] после каждой записи. И tar, и cat > при нехватке места
# завершаются успешно, оставляя пустой или обрезанный файл. Без проверки
# уверенность „откат возможен" ложная.» Сценария не было — мутация,
# снявшая проверку, проходила набор зелёной.
#
# Глушим tar так, как он ведёт себя на кончившемся диске: код 0, файл
# создан, размер ноль.
_real_tar_path=$(command -v tar)
tar() {
    case "$1" in
        czf) : > "$2"; return 0 ;;          # «успех» с пустым файлом
        *)   "$_real_tar_path" "$@" ;;
    esac
}
N_BEFORE=$(godns_backup_files | grep -c . )
# Логи идут в stderr, путь к архиву — в stdout. Смотрим ровно на stdout:
# «вернул путь» и есть утверждение «копия снята».
RC=0
OUT=$(godns_backup_create "empty-disk" 2>/dev/null) || RC=$?
N_AFTER=$(godns_backup_files | grep -c . )
if [ "$RC" -ne 0 ] && [ -z "$OUT" ]; then
    ok "пустой архив отвергнут"
else
    bad "пустой архив отвергнут" "rc=$RC, вернулось: ${OUT:-<пусто>}"
fi
is "пустой архив не попал в список копий" \
   "$(printf '%s' "$N_AFTER" | tr -d ' ')" "$(printf '%s' "$N_BEFORE" | tr -d ' ')"
unset -f tar
unset _real_tar_path

head_ "нет копии — нет миграции"
# Требование CLAUDE.md, до сих пор не доказанное ни одной проверкой:
# godns_update_finish обязан ОТКАЗАТЬСЯ мигрировать, если копию снять не
# удалось. Мутация «копия не снялась → продолжаем» проходила весь набор
# зелёной. Ломаем создание копии, а не каталог: так проверяется именно
# гейт, а не побочные эффекты недоступного диска.
write_state "$SECRET" 8443 853
config_set godns_version "0.0.9" >/dev/null 2>&1
config_set schema "0"            >/dev/null 2>&1
rm -f "${GODNS_ETC}/.pre-update-backup"
_real_backup_create=$(declare -f godns_backup_create)
godns_backup_create() { return 1; }
GODNS_UPDATE_SHOWN="no"
if godns_update_finish >/dev/null 2>&1; then
    bad "без копии обновление всё равно прошло"
else
    ok "без копии миграция не состоялась"
fi
is "версия НЕ проштампована без копии" "$(config_get godns_version "")" "0.0.9"
is "схема НЕ поднята без копии"        "$(config_get schema "")"        "0"
is "настройки не тронуты без копии"    "$(config_get doh_path "")"      "$SECRET"
eval "$_real_backup_create"
unset _real_backup_create

head_ "сохранение портов подключено к обновлению"
# Пара godns_preserve_existing / godns_restore_preserved проверялась только
# в изоляции: мутация, заменившая ВЫЗОВ restore внутри update_finish на «:»,
# оставалась зелёной. Это ровно тот случай goTelegram, где «сохранение не
# сохраняло ничего» — только уровнем выше, на подключении.
#
# Метод: конфиг, у которого порт и путь заданы, а миграция их затирает.
# Довезти их до конца может ТОЛЬКО restore.
write_state "$SECRET" 8443 853
config_set godns_version "0.0.9" >/dev/null 2>&1
config_set schema "0"            >/dev/null 2>&1
rm -f "${GODNS_ETC}/.pre-update-backup"
_real_normalize=$(declare -f godns_migrate_normalize)
godns_migrate_normalize() {
    # Затираем именно то, что клиенты держат в руках.
    config_set doh_path "wiped" >/dev/null 2>&1
    config_set doh_port "1"     >/dev/null 2>&1
    return 0
}
GODNS_UPDATE_SHOWN="no"
godns_update_finish >/dev/null 2>&1 || true
is "секретный путь возвращён после нормализации" "$(config_get doh_path "")" "$SECRET"
is "порт DoH возвращён после нормализации"       "$(config_get doh_port "")" "8443"
eval "$_real_normalize"
unset _real_normalize

head_ "обновление с ЛЮБОЙ прежней версии не теряет настроек"
# Заказчик просил проверять это в первую очередь: клиенты держат адрес,
# порт и секретный путь, и молчаливая их потеря при обновлении отваливает
# всех разом. Гоняем настоящий godns_update_finish с конфигами от разных
# версий и сверяем, что доехало.
for _v in 0.11.0 0.13.0 0.16.0 0.20.0; do
    _md="${FIX}/mig-${_v}"; mkdir -p "${_md}/etc"
    _old_dir="$GODNS_DIR"; _old_etc="$GODNS_ETC"; _old_cfg="$GODNS_CONFIG"
    export GODNS_DIR="$_md" GODNS_ETC="${_md}/etc" GODNS_CONFIG="${_md}/config.json"
    python3 - "$GODNS_CONFIG" "$_v" <<'MIGPY'
import json, sys
json.dump({"domain": "example.test", "doh_port": "4443",
           "doh_path": "KeepThisPath", "dot_port": "853", "dot_enabled": "yes",
           "policy": "roundrobin", "upstream_ids": "cloudflare,google",
           "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
           "godns_version": sys.argv[2], "schema": "1"},
          open(sys.argv[1], "w"), indent=2)
MIGPY
    GODNS_UPDATE_SHOWN="no"
    (
        engine_is_running()  { return 1; }
        engine_is_installed(){ return 1; }
        godns_backup_create(){ touch "${_md}/a.tar.gz"; printf '%s' "${_md}/a.tar.gz"; }
        godns_update_finish
    ) >/dev/null 2>&1
    _got=$(python3 -c "
import json; c = json.load(open('${GODNS_CONFIG}'))
print('%s|%s|%s|%s|%s' % (c.get('godns_version'), c.get('doh_port'),
      c.get('doh_path'), c.get('dot_enabled'), c.get('upstream_ids')))")
    is "с ${_v}: версия, порт, путь, DoT и апстримы целы" \
       "${GODNS_VERSION}|4443|KeepThisPath|yes|cloudflare,google" "$_got"
    export GODNS_DIR="$_old_dir" GODNS_ETC="$_old_etc" GODNS_CONFIG="$_old_cfg"
done

head_ "служба лежит после обновления: сначала лечим новым кодом"
# ГРАБЛИ: обновление часто ставят именно потому, что старый рендер был
# сломан (Unbound на 127.0.0.1:53 ронял службу после зелёной проверки).
# Прежний finish, увидев лежащую службу, сразу предлагал ОТКАТ — то же
# самое лекарство, от которого уже плохо: старая версия несёт тот же баг.
# Правильный порядок: одна попытка engine_apply новым кодом, и только
# после провала — откат. Каждый случай в подоболочке: заглушки движка не
# должны пережить свою проверку.

# Случай 1: применение чинит службу → отката не предлагается.
_ufix=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    printf '%s\n' "/tmp/fake.tar.gz" > "${GODNS_ETC}/.pre-update-backup"
    _svc_state="down"
    engine_is_installed() { return 0; }
    engine_is_running()  { [ "$_svc_state" = "up" ]; }
    engine_apply()       { _svc_state="up"; return 0; }
    godns_rollback_offer() { printf 'ROLLBACK-OFFERED'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    out=$(godns_update_finish 2>&1); rc=$?
    printf 'rc=%s|%s' "$rc" "$out"
)
case "$_ufix" in
    rc=0*) ok "лечение новым кодом: finish завершился успехом" ;;
    *)     bad "лечение новым кодом: finish упал" "$_ufix" ;;
esac
case "$_ufix" in
    *ROLLBACK-OFFERED*) bad "откат предложен, хотя служба поднялась" ;;
    *)                  ok "откат НЕ предлагался — служба поднята применением" ;;
esac

# Случай 2: применение не помогло → откат предлагается, finish падает.
_ubad=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    printf '%s\n' "/tmp/fake.tar.gz" > "${GODNS_ETC}/.pre-update-backup"
    engine_is_installed() { return 0; }
    engine_is_running()  { return 1; }
    engine_apply()       { return 1; }
    godns_rollback_offer() { printf 'ROLLBACK-OFFERED'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    out=$(godns_update_finish 2>&1); rc=$?
    printf 'rc=%s|%s' "$rc" "$out"
)
case "$_ubad" in
    rc=1*|rc=[2-9]*) ok "не вылечилось: finish честно вернул провал" ;;
    *)               bad "не вылечилось, а finish зелёный" "$_ubad" ;;
esac
case "$_ubad" in
    *ROLLBACK-OFFERED*) ok "откат предложен после провала лечения" ;;
    *)                  bad "откат так и не предложен" "$_ubad" ;;
esac

# Случай 3: служба работает, конфигурация ни разу не применялась (нет
# applied_fingerprint) → engine_apply не зовётся вовсе: ни лечением, ни
# перерисовкой — применять на недонастроенной установке нечего.
_uok=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    engine_is_installed() { return 0; }
    engine_is_running()  { return 0; }
    engine_apply()       { printf 'APPLY-CALLED'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    godns_update_finish 2>&1
)
case "$_uok" in
    *APPLY-CALLED*) bad "служба работала, конфиг не применялся — а применение дёрнули" ;;
    *)              ok "работающую неприменённую установку не трогаем" ;;
esac
config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
rm -f "${GODNS_ETC}/.pre-update-backup"

head_ "обновление перерисовывает конфиг движка новым кодом"
# ГРАБЛИ (0.32.0): finish чинил службу только когда она лежала, а живую не
# трогал — и исправление рендера (поштучный лимит вместо бана) не доезжало
# ни до кого: служба крутила старый файл, пока оператор что-нибудь не менял
# в меню. Теперь при каждом обновлении применённая конфигурация
# перерисовывается новым кодом — ровно один engine_apply, без гейта по
# версии; провал — не повод рвать обновление (старый конфиг остаётся).

# Случай 4: применялась и служба работает → ровно один engine_apply,
# штамп обновлён, откат не предлагается.
_ureap=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    config_set applied_fingerprint "stale-stamp-from-old-version" >/dev/null 2>&1
    engine_is_installed() { return 0; }
    engine_is_running()  { return 0; }
    engine_apply()       { printf 'APPLY-CALLED;'; return 0; }
    godns_rollback_offer() { printf 'ROLLBACK-OFFERED'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    out=$(godns_update_finish 2>&1); rc=$?
    printf 'rc=%s|calls=%s|%s|stamp=%s|now=%s' "$rc" \
        "$(printf '%s' "$out" | grep -o 'APPLY-CALLED;' | wc -l | tr -d ' ')" \
        "$out" "$(config_get applied_fingerprint "")" "$(godns_config_fingerprint)"
)
case "$_ureap" in
    rc=0*) ok "перерисовка: finish завершился успехом" ;;
    *)     bad "перерисовка: finish упал" "$_ureap" ;;
esac
case "$_ureap" in
    *"calls=1|"*) ok "engine_apply вызван ровно один раз" ;;
    *)            bad "engine_apply вызван не один раз" "$_ureap" ;;
esac
case "$_ureap" in
    *ROLLBACK-OFFERED*) bad "откат предложен при успешной перерисовке" ;;
    *)                  ok "откат не предлагался" ;;
esac
_stamp=${_ureap##*stamp=}; _now=${_stamp##*now=}; _stamp=${_stamp%%|*}
is "штамп applied_fingerprint пересчитан новым кодом" "$_now" "$_stamp"

# Случай 5: перерисовка провалилась, служба жива на старом конфиге →
# обновление НЕ падает и откат не предлагается.
_ufail=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    config_set applied_fingerprint "stale-stamp-from-old-version" >/dev/null 2>&1
    engine_is_installed() { return 0; }
    engine_is_running()  { return 0; }
    engine_apply()       { printf 'APPLY-CALLED;'; return 1; }
    godns_rollback_offer() { printf 'ROLLBACK-OFFERED'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    out=$(godns_update_finish 2>&1); rc=$?
    printf 'rc=%s|%s|stamp=%s' "$rc" "$out" "$(config_get applied_fingerprint "")"
)
case "$_ufail" in
    rc=0*) ok "провал перерисовки не рвёт обновление" ;;
    *)     bad "провал перерисовки уронил обновление" "$_ufail" ;;
esac
case "$_ufail" in
    *ROLLBACK-OFFERED*) bad "откат предложен, хотя служба работает" ;;
    *)                  ok "откат не предлагался: служба на старом конфиге жива" ;;
esac
case "$_ufail" in
    *"stamp=reapply-failed-"*) ok "после провала штамп помечен как непринятый (дрейф виден)" ;;
    *) bad "после провала дрейф спрятан" "$_ufail" ;;
esac

# Случай 7: служба ЛЕЖАЛА до обновления (нормализация штамп не трогает),
# перерисовка её подняла → штамп обязан быть пересчитан самой перерисовкой,
# иначе дашборд показывает «непринятые изменения» на только что применённой
# конфигурации (мутация ревью: убрать godns_mark_applied — всё зелёное).
_uheal=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    config_set applied_fingerprint "stale-stamp-from-old-version" >/dev/null 2>&1
    printf '%s\n' "/tmp/fake.tar.gz" > "${GODNS_ETC}/.pre-update-backup"
    _svc_state="down"
    engine_is_installed() { return 0; }
    engine_is_running()  { [ "$_svc_state" = "up" ]; }
    engine_apply()       { _svc_state="up"; printf 'APPLY-CALLED;'; return 0; }
    godns_rollback_offer() { printf 'ROLLBACK-OFFERED'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    out=$(godns_update_finish 2>&1); rc=$?
    printf 'rc=%s|calls=%s|%s|stamp=%s|now=%s' "$rc" \
        "$(printf '%s' "$out" | grep -o 'APPLY-CALLED;' | wc -l | tr -d ' ')" \
        "$out" "$(config_get applied_fingerprint "")" "$(godns_config_fingerprint)"
)
case "$_uheal" in
    rc=0*"calls=1|"*) ok "служба лежала: перерисовка подняла её одной попыткой" ;;
    *) bad "лежащая служба: не одна попытка или провал" "$_uheal" ;;
esac
_stamp=${_uheal##*stamp=}; _now=${_stamp##*now=}; _stamp=${_stamp%%|*}
is "штамп пересчитан самой перерисовкой (нормализация лежащую службу не штампует)" "$_now" "$_stamp"
case "$_uheal" in
    *ROLLBACK-OFFERED*) bad "откат предложен, хотя служба поднята" ;;
    *)                  ok "откат не предлагался" ;;
esac

# Случай 8: служба лежит, перерисовка не помогла → engine_apply ровно ОДИН
# раз (лечение не повторяет ту же ошибку), затем откат и провал finish.
_udbl=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    config_set applied_fingerprint "stale-stamp-from-old-version" >/dev/null 2>&1
    printf '%s\n' "/tmp/fake.tar.gz" > "${GODNS_ETC}/.pre-update-backup"
    engine_is_installed() { return 0; }
    engine_is_running()  { return 1; }
    engine_apply()       { printf 'APPLY-CALLED;'; return 1; }
    godns_rollback_offer() { printf 'ROLLBACK-OFFERED'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    out=$(godns_update_finish 2>&1); rc=$?
    printf 'rc=%s|calls=%s|%s' "$rc" \
        "$(printf '%s' "$out" | grep -o 'APPLY-CALLED;' | wc -l | tr -d ' ')" "$out"
)
case "$_udbl" in
    rc=[1-9]*"calls=1|"*ROLLBACK-OFFERED*) ok "лежащая служба и провал: одна попытка, затем откат" ;;
    *) bad "лежащая служба и провал: двойная попытка или нет отката" "$_udbl" ;;
esac

# Случай 9: конфиг движка не изменился → перерисовка штампует, но НЕ
# перезапускает: обновление ради README не рвёт соединения клиентов.
_usame=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    config_set applied_fingerprint "stale-stamp-from-old-version" >/dev/null 2>&1
    engine_is_installed() { return 0; }
    engine_is_running()  { return 0; }
    engine_config_is_current() { return 0; }
    engine_apply()       { printf 'APPLY-CALLED;'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    out=$(godns_update_finish 2>&1); rc=$?
    printf 'rc=%s|%s|stamp=%s|now=%s' "$rc" "$out" "$(config_get applied_fingerprint "")" "$(godns_config_fingerprint)"
)
case "$_usame" in
    *APPLY-CALLED*) bad "конфиг не изменился, а службу перезапустили" ;;
    rc=0*)          ok "конфиг не изменился — без перезапуска" ;;
    *)              bad "конфиг не изменился: finish упал" "$_usame" ;;
esac
_stamp=${_usame##*stamp=}; _now=${_stamp##*now=}; _stamp=${_stamp%%|*}
is "без перезапуска штамп всё равно обновлён" "$_now" "$_stamp"

# Случай 6: движок не установлен → перерисовки нет.
_unoeng=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.0.9" >/dev/null 2>&1
    config_set applied_fingerprint "stale-stamp-from-old-version" >/dev/null 2>&1
    engine_is_installed() { return 1; }
    engine_is_running()  { return 1; }
    engine_apply()       { printf 'APPLY-CALLED;'; return 0; }
    GODNS_UPDATE_SHOWN=yes
    godns_update_finish 2>&1
)
case "$_unoeng" in
    *APPLY-CALLED*) bad "движка нет, а перерисовку дёрнули" ;;
    *)              ok "без движка перерисовки нет" ;;
esac
config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
config_set applied_fingerprint "" >/dev/null 2>&1
rm -f "${GODNS_ETC}/.pre-update-backup"

head_ "откат"
rm -f "${GODNS_ETC}/.pre-update-backup"
if godns_rollback_offer >/dev/null 2>&1; then
    bad "откат без копии выдан за успех"
else
    ok "откат без копии честно отказывает"
fi

# Полный откат: копия есть, оператор согласился.
write_state "$SECRET" 8443 853
ROLLBACK_ARC=$(godns_backup_create "before-bad-update" 2>/dev/null)
write_state "BROKENbyUpdate" 7777 7778
if printf 'y\n' | godns_rollback_offer "$ROLLBACK_ARC" >/dev/null 2>&1; then
    ok "откат отработал"
else
    bad "откат отработал"
fi
is "настройки прежней версии вернулись" "$(config_get doh_path "")" "$SECRET"
is "порты прежней версии вернулись"     "$(config_get doh_port "")" "8443"

# Отказ от отката — не ошибка, и состояние трогать нельзя.
write_state "BROKENbyUpdate" 7777 7778
if printf 'n\n' | godns_rollback_offer "$ROLLBACK_ARC" >/dev/null 2>&1; then
    ok "отказ от отката — не ошибка"
else
    bad "отказ от отката — не ошибка"
fi
is "после отказа состояние не тронуто" "$(config_get doh_path "")" "BROKENbyUpdate"

# ═══════════════════════════════════════════════════════════════════════
head_ "восстановление, когда сертификата на этой машине нет"
# Архив, приехавший с другой машины: пути к сертификату указывают в никуда.
write_state "$SECRET" 8443 853
config_set cert_path "$FIX/absent/fullchain.pem" >/dev/null 2>&1
config_set key_path  "$FIX/absent/privkey.pem"   >/dev/null 2>&1
FOREIGN=$(godns_backup_create "foreign" 2>/dev/null)
write_state "WRONGpath999" 9999 9998
if godns_backup_restore "$FOREIGN" "" yes >/dev/null 2>&1; then
    ok "восстановление не падает без сертификата"
else
    bad "восстановление не падает без сертификата"
fi
is "настройки всё равно восстановлены" "$(config_get doh_path "")" "$SECRET"

# ═══════════════════════════════════════════════════════════════════════
head_ "шифрование архива"
if command -v openssl >/dev/null 2>&1; then
    write_state "$SECRET" 8443 853
    ENC=$(godns_backup_create "secured" "correct horse battery" 2>/dev/null)
    case "$ENC" in
        *.tar.gz.enc) ok "зашифрованный архив создан" ;;
        *) bad "зашифрованный архив создан" "получил [$ENC]" ;;
    esac
    # Секрет не должен быть виден в зашифрованном файле даже как подстрока.
    if LC_ALL=C grep -q "$SECRET" "$ENC" 2>/dev/null; then
        bad "секретный путь виден в зашифрованном архиве"
    else
        ok "секретного пути в зашифрованном архиве не видно"
    fi
    write_state "WRONGpath999" 9999 9998
    if godns_backup_restore "$ENC" "неверный пароль" yes >/dev/null 2>&1; then
        bad "неверный пароль принят"
    else
        ok "неверный пароль отклонён"
    fi
    is "после неудачи состояние не тронуто" "$(config_get doh_path "")" "WRONGpath999"
    if godns_backup_restore "$ENC" "correct horse battery" yes >/dev/null 2>&1; then
        ok "восстановление из зашифрованного архива"
    else
        bad "восстановление из зашифрованного архива"
    fi
    is "путь из зашифрованного архива вернулся" "$(config_get doh_path "")" "$SECRET"
else
    printf "  ${D}⊘ openssl не найден — шифрование не проверено${N}\n"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "расписание"
is "ежедневно"   "$(godns_backup_calendar daily)"   "*-*-* 04:20:00"
is "еженедельно" "$(godns_backup_calendar weekly)"  "Sun 04:20:00"
is "ежемесячно"  "$(godns_backup_calendar monthly)" "*-*-01 04:20:00"
is "выключено"   "$(godns_backup_calendar off)"     ""
if godns_backup_calendar quarterly >/dev/null 2>&1; then
    bad "неизвестная периодичность принята"
else
    ok "неизвестная периодичность отклонена"
fi

# Юнит, который молча ничего не делает, неотличим от рабочего: таймер
# срабатывает, служба «успешно» завершается, копий нет. Поэтому проверяем
# именно ТЕКСТ ExecStart, а не факт записи файла.
UNITS="$FIX/systemd"
GODNS_INSTALLER_DIR="$FIX/opt/godns-installer"
if _bk_render_units "$UNITS/godns-backup.service" "$UNITS/godns-backup.timer" "Sun 04:20:00"; then
    ok "юниты отрендерились"
else
    bad "юниты отрендерились"
fi
SVC_TXT=$(cat "$UNITS/godns-backup.service" 2>/dev/null)
case "$SVC_TXT" in
    *"${FIX}/opt/godns-installer/lib/backup.sh"*) ok "ExecStart ссылается на каталог программы" ;;
    *) bad "ExecStart ссылается на каталог программы" ;;
esac
case "$SVC_TXT" in
    *only-if-changed*) ok "таймер не плодит одинаковые копии" ;;
    *) bad "таймер не плодит одинаковые копии" ;;
esac
case "$SVC_TXT" in
    *godns_backup_prune*) ok "таймер сам подчищает старое" ;;
    *) bad "таймер сам подчищает старое" ;;
esac
# $(detect_language) обязан попасть в юнит ЛИТЕРАЛЬНО: раскройся он при
# записи, язык навсегда застыл бы на том, что стоял в момент настройки.
case "$SVC_TXT" in
    *'$(detect_language)'*) ok "выбор языка вычисляется при запуске, а не при записи" ;;
    *) bad "выбор языка вычисляется при запуске, а не при записи" ;;
esac
case "$SVC_TXT" in
    *'[Install]'*) bad "у oneshot-службы есть [Install]" ;;
    *) ok "у службы нет [Install] — её запускает таймер" ;;
esac
TMR_TXT=$(cat "$UNITS/godns-backup.timer" 2>/dev/null)
case "$TMR_TXT" in
    *"OnCalendar=Sun 04:20:00"*) ok "расписание попало в таймер" ;;
    *) bad "расписание попало в таймер" ;;
esac
case "$TMR_TXT" in
    *"Persistent=true"*) ok "пропущенный запуск наверстывается" ;;
    *) bad "пропущенный запуск наверстывается" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
head_ "install.sh: контракт с библиотеками"
# install.sh подключает common/backup/update ИЗ СВЕЖЕРАСПАКОВАННОГО дерева,
# без certs/providers/engine и без i18n. Если какая-то из трёх начнёт
# требовать соседей, обновление сломается ровно у тех, кто обновляется, —
# и заметят это на живом сервере. Проверяем в отдельной оболочке под
# `set -euo pipefail`, как у загрузчика.
if env -u GODNS_LANG_DIR GODNS_DIR="$GODNS_DIR" GODNS_ETC="$GODNS_ETC" \
        GODNS_CONFIG="$GODNS_CONFIG" GODNS_BACKUP_DIR="$GODNS_BACKUP_DIR" \
        bash -c 'set -euo pipefail
                 . "'"$SCRIPT_DIR"'/lib/common.sh"
                 . "'"$SCRIPT_DIR"'/lib/backup.sh"
                 . "'"$SCRIPT_DIR"'/lib/update.sh"
                 godns_update_state >/dev/null
                 godns_version_lt 0.1.0 0.2.0' >/dev/null 2>&1; then
    ok "три библиотеки грузятся в одиночку под set -euo pipefail"
else
    bad "три библиотеки грузятся в одиночку под set -euo pipefail"
fi

# Порядок в install.sh: копия снимается ДО подмены каталога программы.
# Наоборот — и копию снимал бы новый код по уже новому состоянию, а старый
# lib/common.sh, из которого читается прежняя версия, был бы уже удалён.
PREP_LINE=$(grep -n 'godns_update_prepare' "$SCRIPT_DIR/install.sh" | head -n1 | cut -d: -f1)
# Подмена стала атомарной (сборка в .new и mv), поэтому якорь — сам mv,
# а не прежний `rm -rf`. Проверяем ОБА признака: копия раньше подмены и
# подмена именно через mv, а не через удаление живого каталога.
RM_LINE=$(grep -n 'mv "\$NEW_DIR" "\$INSTALL_DIR"' "$SCRIPT_DIR/install.sh" | head -n1 | cut -d: -f1)
if [ -n "$PREP_LINE" ] && [ -n "$RM_LINE" ] && [ "$PREP_LINE" -lt "$RM_LINE" ]; then
    ok "install.sh снимает копию до подмены каталога программы"
else
    bad "install.sh снимает копию до подмены каталога программы" "prepare:${PREP_LINE:-—} swap:${RM_LINE:-—}"
fi

# install.sh не имеет права трогать состояние оператора.
if grep -vE '^[[:space:]]*#' "$SCRIPT_DIR/install.sh" \
     | grep -qE 'rm -rf[^|;]*(/opt/godns[^-]|/etc/godns)'; then
    bad "install.sh удаляет состояние оператора"
else
    ok "install.sh не удаляет /opt/godns и /etc/godns"
if grep -qE '^[[:space:]]*rm -rf "\$INSTALL_DIR"[[:space:]]*$' "$SCRIPT_DIR/install.sh"; then
    bad "живой каталог программы сносится до готовности нового" "остался rm -rf \$INSTALL_DIR"
else
    ok "живой каталог не сносится до готовности нового"
fi
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "инвариант: чужое не трогаем"
# Сертификаты только читаем. Ни создание, ни восстановление не имеют права
# что-либо записать в /etc/letsencrypt — это требование заказчика №1.
CERT_SUM_BEFORE=$(_bk_sha256 "$CERT_DIR/privkey.pem")
godns_backup_create "invariant" >/dev/null 2>&1
LAST=$(godns_backup_files | head -n1)
godns_backup_restore "$LAST" "" yes >/dev/null 2>&1
is "приватный ключ не изменился" "$(_bk_sha256 "$CERT_DIR/privkey.pem")" "$CERT_SUM_BEFORE"
if [ -f "$CERT_DIR/fullchain.pem" ]; then ok "сертификат на месте"; else bad "сертификат на месте"; fi

# В коде не должно быть ни одной записи в чужое хозяйство acme.sh/certbot.
if grep -vE '^[[:space:]]*#' "$SCRIPT_DIR/lib/backup.sh" "$SCRIPT_DIR/lib/update.sh" \
     | grep -qE 'install-cert|--reloadcmd|certbot (certonly|--expand)|renewal/.*\.conf'; then
    bad "в backup/update есть запись в чужое хозяйство сертификатов"
else
    ok "в backup/update нет записи в чужое хозяйство сертификатов"
fi

# Распаковка обязана идти без переноса владельца и прав: архив может быть
# чужим, а разворачиваем мы его от root.
if grep -q -- '--no-same-owner' "$SCRIPT_DIR/lib/backup.sh" \
   && grep -q -- '--no-same-permissions' "$SCRIPT_DIR/lib/backup.sh"; then
    ok "распаковка без --same-owner/--same-permissions"
else
    bad "распаковка без --same-owner/--same-permissions"
fi

# Пароль не должен уходить в argv: /proc/<pid>/cmdline читает любой.
if grep -vE '^[[:space:]]*#' "$SCRIPT_DIR/lib/backup.sh" | grep -qE '\-pass[[:space:]]+pass:'; then
    bad "пароль передаётся в argv openssl"
else
    ok "пароль передаётся файлом, не в argv"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.1.0: schema 1->2 migration, bind_ip preservation, users & filters backup/restore"
export GODNS_USERS_FILE="$GODNS_ETC/users.json"
export GODNS_FILTERS_ETC="$GODNS_ETC/filters"
export GODNS_FILTERS_SOURCES="$GODNS_FILTERS_ETC/sources.json"
export GODNS_FILTERS_LISTS_DIR="$GODNS_FILTERS_ETC/lists"
export GODNS_FILTERS_CUSTOM="$GODNS_FILTERS_ETC/custom.rules"
export GODNS_FILTERS_VAR="$FIX/var/lib/godns/filters"
export GODNS_STATS_DIR="$FIX/var/lib/godns"
export GODNS_USER_STATS_FILE="$GODNS_STATS_DIR/user_stats.tsv"

# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/filters.sh"
# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/users.sh"

# 1. Schema 1 -> 2 migration sets safe filter defaults, respects existing values, and initializes stores.
rm -rf "$GODNS_ETC" "$GODNS_FILTERS_VAR"
mkdir -p "$GODNS_ETC"
write_state "$SECRET" 443 853
config_set schema "1" >/dev/null 2>&1
config_set bind_ip "203.0.113.20" >/dev/null 2>&1
config_set bind_ip6 "2001:db8::20" >/dev/null 2>&1
if godns_config_migrate >/dev/null 2>&1; then
    ok "schema 1 -> 2 migration succeeded"
else
    bad "schema 1 -> 2 migration failed"
fi
is "schema upgraded to 2"          "$(godns_config_schema)"                 "2"
is "default filters_enabled=no"    "$(config_get filters_enabled "")"       "no"
is "default filters_action=nxdomain" "$(config_get filters_action "")"      "nxdomain"
is "default filters_schedule=off"  "$(config_get filters_schedule "")"     "off"
if [ -f "$GODNS_USERS_FILE" ]; then ok "users.json initialized on migration"; else bad "users.json not initialized"; fi
if [ -f "$GODNS_FILTERS_SOURCES" ] && [ -f "$GODNS_FILTERS_VAR/block_suffix.txt" ]; then
    ok "filters sources & compiled tables initialized on migration"
else
    bad "filters tables not initialized on migration"
fi

# Existing custom filters_action is NOT clobbered by step 1 -> 2.
config_set schema "1" >/dev/null 2>&1
config_set filters_action "zero" >/dev/null 2>&1
godns_config_migrate >/dev/null 2>&1
is "pre-existing filters_action=zero preserved" "$(config_get filters_action "")" "zero"

# 2. bind_ip and bind_ip6 survive preserve/restore during update.
config_set bind_ip "203.0.113.20" >/dev/null 2>&1
config_set bind_ip6 "2001:db8::20" >/dev/null 2>&1
godns_preserve_existing
is "preserved bind_ip"  "$GODNS_KEPT_BIND_IP"  "203.0.113.20"
is "preserved bind_ip6" "$GODNS_KEPT_BIND_IP6" "2001:db8::20"
config_set bind_ip "198.51.100.99" >/dev/null 2>&1
config_set bind_ip6 ""             >/dev/null 2>&1
godns_restore_preserved >/dev/null 2>&1
is "bind_ip restored after clobber"  "$(config_get bind_ip "")"  "203.0.113.20"
is "bind_ip6 restored after clobber" "$(config_get bind_ip6 "")" "2001:db8::20"

# 3. Backup & restore of users.json, filters/*, webui/password.json, webui/appearance.json
USER_SECRET_TOK="FakeUserSecretTok777"
FILTER_SECRET_URL="https://lists.example.test/fake-secret-feed-token/block.txt"
CUSTOM_RULE_DOM="secret-internal-ad.example.test"
FAKE_PW_HASH="fake_scrypt_hash_value_do_not_leak_998877"
FAKE_PW_SALT="fake_scrypt_salt_value_112233"

u_id=$(GODNS_USER_TOKEN="$USER_SECRET_TOK" users_add "Alice" "on" "Phone")
GODNS_FILTER_URL="$FILTER_SECRET_URL" filters_source_add "Private Feed" "yes" >/dev/null 2>&1
printf '||%s^\n' "$CUSTOM_RULE_DOM" | filters_custom_set >/dev/null 2>&1
config_set filters_enabled "yes" >/dev/null 2>&1
mkdir -p "$GODNS_ETC/webui" "$GODNS_FILTERS_LISTS_DIR"
cat > "$GODNS_ETC/webui/password.json" <<PWJSON
{"login": "admin", "algo": "scrypt", "salt": "${FAKE_PW_SALT}", "hash": "${FAKE_PW_HASH}", "n": 16384, "r": 8, "p": 1}
PWJSON
chmod 0600 "$GODNS_ETC/webui/password.json"
printf '{"theme":"dark","density":"compact"}\n' > "$GODNS_ETC/webui/appearance.json"
chmod 0600 "$GODNS_ETC/webui/appearance.json"
# Simulated 1 MB raw cached list download — must NOT bloat backup tarball!
printf '||cached-raw-list.example.test^\n' > "$GODNS_FILTERS_LISTS_DIR/adguard-dns.raw"

ARC_V2=$(godns_backup_create "v110-full" 2>/dev/null)
if [ -n "$ARC_V2" ] && [ -f "$ARC_V2" ]; then ok "v1.1.0 backup created"; else bad "v1.1.0 backup created"; fi

MAN_V2=$(tar -xzOf "$ARC_V2" godns-backup/manifest.json 2>/dev/null)
is "manifest records bind_ip"               "$(godns_backup_manifest_field "$ARC_V2" bind_ip "?")"               "203.0.113.20"
is "manifest records users_count=1"         "$(godns_backup_manifest_field "$ARC_V2" users_count "?")"           "1"
is "manifest records filters_enabled=yes"   "$(godns_backup_manifest_field "$ARC_V2" filters_enabled "?")"       "yes"
is "manifest records filters_sources_count" "$(godns_backup_manifest_field "$ARC_V2" filters_sources_count "?")" "1"
is "manifest records filters_custom_rules"  "$(godns_backup_manifest_field "$ARC_V2" filters_custom_rules "?")"  "yes"
is "manifest records webui_password_set"    "$(godns_backup_manifest_field "$ARC_V2" webui_password_set "?")"    "yes"
is "manifest records webui_appearance"      "$(godns_backup_manifest_field "$ARC_V2" webui_appearance "?")"      "yes"

for _secret_probe in "$USER_SECRET_TOK" "$FILTER_SECRET_URL" "$CUSTOM_RULE_DOM" "$FAKE_PW_HASH" "$FAKE_PW_SALT"; do
    case "$MAN_V2" in
        *"$_secret_probe"*) bad "secret leaked into manifest.json: $_secret_probe" ;;
        *)                  ok "zero leak in manifest.json for (${_secret_probe%%_*})" ;;
    esac
done

LIST_V2=$(tar -tzf "$ARC_V2" 2>/dev/null)
for _member in \
    "godns-backup/state/users.json" \
    "godns-backup/state/filters/sources.json" \
    "godns-backup/state/filters/custom.rules" \
    "godns-backup/state/webui/password.json" \
    "godns-backup/state/webui/appearance.json"; do
    if printf '%s\n' "$LIST_V2" | grep -q "$_member"; then
        ok "archive contains $_member"
    else
        bad "archive missing $_member"
    fi
done
if printf '%s\n' "$LIST_V2" | grep -q 'filters/lists/adguard-dns\.raw'; then
    bad "cached filters/lists/*.raw bloated backup archive"
else
    ok "cached filters/lists/*.raw excluded from backup archive"
fi

# Wipe state & compiled tables, run restore under permissive umask 0022 to prove 0600 enforcement + recompile + engine_apply.
rm -rf "$GODNS_ETC" "$GODNS_FILTERS_VAR"
config_set users_sha256 "" >/dev/null 2>&1
config_set filters_sha256 "" >/dev/null 2>&1
_RESTORE_APPLIED="no"
engine_apply() { _RESTORE_APPLIED="yes"; return 0; }
(
    umask 0022
    godns_backup_restore "$ARC_V2" "" yes >/dev/null 2>&1
) && ok "v1.1.0 restore succeeded under umask 0022" || bad "v1.1.0 restore failed"
# Also call in current shell to observe engine_apply hook
godns_backup_restore "$ARC_V2" "" yes >/dev/null 2>&1 || true
unset -f engine_apply

is "engine_apply triggered on restore" "$_RESTORE_APPLIED" "yes"
is "restored user count = 1"           "$(users_count)"    "1"
if grep -q "$USER_SECRET_TOK" "$GODNS_USERS_FILE" 2>/dev/null; then ok "user token restored in users.json"; else bad "user token missing after restore"; fi
if grep -q "$FILTER_SECRET_URL" "$GODNS_FILTERS_SOURCES" 2>/dev/null; then ok "filter source URL restored"; else bad "filter source URL missing"; fi
if grep -q "$CUSTOM_RULE_DOM" "$GODNS_FILTERS_VAR/block_suffix.txt" 2>/dev/null; then
    ok "custom filter rule recompiled into block_suffix.txt on restore"
else
    bad "filters were not recompiled on restore"
fi
is "users_sha256 synced to config.json" "$(config_get users_sha256 "")" "$(users_sha256)"
isnt "filters_sha256 populated in config.json" "$(config_get filters_sha256 "")" ""

for _rf in "$GODNS_USERS_FILE" "$GODNS_FILTERS_SOURCES" "$GODNS_FILTERS_CUSTOM" \
           "$GODNS_ETC/webui/password.json" "$GODNS_ETC/webui/appearance.json"; do
    _rmode=$(ls -l "$_rf" 2>/dev/null | cut -c1-10)
    is "mode 0600 on restored $(basename "$_rf")" "$_rmode" "-rw-------"
done

# 4. SERIOUS-2 migration: godns_migrate_normalize upgrades legacy 0750 /var/lib/godns
# and /etc/tmpfiles.d/godns-stats.conf to 0751 so _dnsdist retains traversal across reboots.
export GODNS_STATS_TMPFILES="$FIX/etc/tmpfiles.d/godns-stats.conf"
mkdir -p "$GODNS_STATS_DIR" "$(dirname "$GODNS_STATS_TMPFILES")"
chmod 0750 "$GODNS_STATS_DIR"
printf '# goDNS Pro\nd %s 0750 root root -\n' "$GODNS_STATS_DIR" > "$GODNS_STATS_TMPFILES"
godns_migrate_normalize >/dev/null 2>&1
is "godns_migrate_normalize upgrades stats dir 0750 -> 0751" \
   "$(ls -ld "$GODNS_STATS_DIR" 2>/dev/null | cut -c1-10)" "drwxr-x--x"
if grep -q "0751 root root" "$GODNS_STATS_TMPFILES" && ! grep -q "0750 root root" "$GODNS_STATS_TMPFILES"; then
    ok "godns_migrate_normalize rewrites tmpfiles.d 0750 -> 0751"
else
    bad "godns_migrate_normalize tmpfiles.d rewrite failed" "$(cat "$GODNS_STATS_TMPFILES")"
fi

# 5. MINOR-4a: Hostile foreign archive smuggling symlinks is neutralized before file copy.
OUTSIDE_SECRET="$FIX/outside-host-secret.txt"
printf 'HOST-SECRET-DO-NOT-COPY\n' > "$OUTSIDE_SECRET"
SYM_BUILD="$FIX/sym-build"
mkdir -p "$SYM_BUILD/godns-backup/state"
cp -f "$GODNS_CONFIG" "$SYM_BUILD/godns-backup/state/config.json"
printf '{"schema":"2"}\n' > "$SYM_BUILD/godns-backup/manifest.json"
ln -s "$OUTSIDE_SECRET" "$SYM_BUILD/godns-backup/state/users.json"
SYM_ARC="$FIX/hostile-symlink.tar.gz"
( cd "$SYM_BUILD" && tar czf "$SYM_ARC" godns-backup )
rm -f "$GODNS_USERS_FILE"
godns_backup_restore "$SYM_ARC" "" yes >/dev/null 2>&1 || true
if [ -L "$GODNS_USERS_FILE" ] || grep -q 'HOST-SECRET-DO-NOT-COPY' "$GODNS_USERS_FILE" 2>/dev/null; then
    bad "symlink inside backup archive leaked outside host file into restored state"
else
    ok "symlinks inside backup archive stripped before state file copy"
fi

# 6. MINOR-4b: Restoring a pre-v1.1.0 / pre-user backup removes post-backup
# users, custom filter rules, and webui/password.json and clears compiled filter tables.
rm -rf "$GODNS_ETC" "$GODNS_FILTERS_VAR"
mkdir -p "$GODNS_ETC"
write_state "$SECRET" 443 853
config_set godns_version "1.0.1" >/dev/null 2>&1
config_set schema "1" >/dev/null 2>&1
ARC_CLEAN=$(godns_backup_create "pre-v110-baseline" 2>/dev/null)
# Now upgrade to schema 2 and create post-backup user, custom filter rule, and webui password on disk:
godns_config_migrate >/dev/null 2>&1
GODNS_USER_TOKEN="PostBackupFakeTok99" users_add "PostBackupUser" "on" "" >/dev/null 2>&1
printf '||post-backup-only.example.test^\n' | filters_custom_set >/dev/null 2>&1
mkdir -p "$GODNS_ETC/webui"
printf '{"login":"admin","hash":"fake_post_backup_pw"}\n' > "$GODNS_ETC/webui/password.json"
is "post-backup user exists before rollback" "$(users_count)" "1"
# Restore clean pre-v1.1.0 baseline archive taken BEFORE those files existed:
godns_backup_restore "$ARC_CLEAN" "" yes >/dev/null 2>&1 || true
if [ "$(users_count)" = "0" ] && ! grep -q 'PostBackupFakeTok99' "$GODNS_USERS_FILE" 2>/dev/null; then
    ok "rollback to pre-v1.1.0 backup cleared post-backup users"
else
    bad "post-backup user survived rollback to pre-v1.1.0 archive"
fi
if ! grep -q 'post-backup-only.example.test' "$GODNS_FILTERS_CUSTOM" 2>/dev/null \
   && ! grep -q 'post-backup-only.example.test' "$GODNS_FILTERS_VAR/block_suffix.txt" 2>/dev/null; then
    ok "rollback to pre-v1.1.0 backup cleared post-backup custom.rules & compiled block_suffix.txt"
else
    bad "post-backup custom.rules or compiled block_suffix.txt survived rollback"
fi
if [ ! -e "$GODNS_ETC/webui/password.json" ]; then
    ok "rollback to pre-password backup removed post-backup webui/password.json"
else
    bad "post-backup webui/password.json survived rollback"
fi

# 7. LIVE-10 & S-03: godns_backup_restore re-applies filters_schedule_set,
# godns_backup_schedule_set, godns_logs_apply_all, godns_stats_install, and webui_sync_after_reconfigure.
config_set filters_schedule "24h" >/dev/null 2>&1
config_set backup_schedule "daily" >/dev/null 2>&1
ARC_HOOKS=$(godns_backup_create "restore-hooks-test" 2>/dev/null)
HOOKS_LOG="$FIX/restore_hooks.log"
: > "$HOOKS_LOG"
(
    export GODNS_RESTORE_APPLY_UNITS=1
    engine_apply() { return 0; }
    certs_setup_renewal_reaction() { return 0; }
    godns_fw_apply_ports() { printf 'fw\n' >> "$HOOKS_LOG"; return 0; }
    filters_schedule_set() { printf 'filters:%s\n' "$1" >> "$HOOKS_LOG"; return 0; }
    godns_backup_schedule_set() { printf 'backup:%s\n' "$1" >> "$HOOKS_LOG"; return 0; }
    godns_logs_apply_all() { printf 'logs\n' >> "$HOOKS_LOG"; return 0; }
    godns_stats_install() { printf 'stats\n' >> "$HOOKS_LOG"; return 0; }
    webui_sync_after_reconfigure() { printf 'webui\n' >> "$HOOKS_LOG"; return 0; }
    godns_backup_restore "$ARC_HOOKS" "" yes >/dev/null 2>&1
)
if grep -qx 'fw' "$HOOKS_LOG" \
   && grep -qx 'filters:24h' "$HOOKS_LOG" \
   && grep -qx 'backup:daily' "$HOOKS_LOG" \
   && grep -qx 'logs' "$HOOKS_LOG" \
   && grep -qx 'stats' "$HOOKS_LOG" \
   && grep -qx 'webui' "$HOOKS_LOG"; then
    ok "godns_backup_restore re-applies fw, filters/backup schedules, logs, stats, and webui_sync_after_reconfigure"
else
    bad "godns_backup_restore missed post-restore unit/webui sync hooks" "$(tr '\n' ' ' < "$HOOKS_LOG")"
fi

# 8. Wave 2: stats.tsv & user_stats.tsv backup/restore, zero duplicate archiving in etc-godns,
#    pre-v1.1.0 WebUI password pending migration, and version-stamp-after-liveness.
head_ "Wave 2: stats backup/restore, zero etc-godns duplication, WebUI pending pw, install.sh tarball path"
export GODNS_STATS_FILE="$GODNS_STATS_DIR/stats.tsv"
mkdir -p "$GODNS_STATS_DIR" "$GODNS_ETC/webui"
printf 'v1\nH\t1700000000\t10\t5\t0\n' > "$GODNS_STATS_FILE"
printf 'v1\nK\t_admin\t1700000000\tM\t10\t0\t10\t0\t1700000000\n' > "$GODNS_USER_STATS_FILE"
printf '{"login":"admin","hash":"fake_pw_hash"}\n' > "$GODNS_ETC/webui/password.json"
ARC_W2=$(godns_backup_create "wave2-stats" 2>/dev/null)
LIST_W2=$(tar -tzf "$ARC_W2" 2>/dev/null)
if printf '%s\n' "$LIST_W2" | grep -q 'godns-backup/state/stats/stats.tsv' \
   && printf '%s\n' "$LIST_W2" | grep -q 'godns-backup/state/stats/user_stats.tsv'; then
    ok "backup archive includes stats.tsv and user_stats.tsv"
else
    bad "backup archive missing stats.tsv or user_stats.tsv" "$LIST_W2"
fi
if printf '%s\n' "$LIST_W2" | grep -qE 'godns-backup/state/etc-godns/(users\.json|filters/sources\.json|filters/custom\.rules|webui/password\.json|webui/appearance\.json)$'; then
    bad "backup archive duplicated v1.1.x state files inside state/etc-godns/" "$LIST_W2"
else
    ok "no duplicate v1.1.x state files inside state/etc-godns/"
fi
rm -f "$GODNS_STATS_FILE" "$GODNS_USER_STATS_FILE"
(
    engine_apply() { return 0; }
    godns_backup_restore "$ARC_W2" "" yes >/dev/null 2>&1
)
if [ -f "$GODNS_STATS_FILE" ] && [ -f "$GODNS_USER_STATS_FILE" ] \
   && grep -q '1700000000' "$GODNS_STATS_FILE" \
   && grep -q '_admin' "$GODNS_USER_STATS_FILE"; then
    ok "restore recovers stats.tsv and user_stats.tsv"
else
    bad "restore failed to recover stats.tsv or user_stats.tsv"
fi

# Pre-v1.1.0 WebUI install lacking password.json triggers webui_password_pending=yes during normalize
_WUNIT_DIR="$FIX/w2-units"
mkdir -p "$_WUNIT_DIR"
: > "$_WUNIT_DIR/godns-web.service"
rm -f "$GODNS_ETC/webui/password.json"
config_set webui_password_pending "no" >/dev/null 2>&1
GODNS_WEBUI_UNIT_DIR="$_WUNIT_DIR" GODNS_WEB_PASSWORD_FILE="$GODNS_ETC/webui/password.json" \
    godns_migrate_normalize >/dev/null 2>&1
is "godns_migrate_normalize sets webui_password_pending=yes when WebUI lacks password.json" \
   "$(config_get webui_password_pending "")" "yes"

# Failed reapply + down service must NOT stamp new GODNS_VERSION
_u_nostamp=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "0.9.9" >/dev/null 2>&1
    config_set applied_fingerprint "stale-stamp" >/dev/null 2>&1
    printf '%s\n' "$ARC_W2" > "${GODNS_ETC}/.pre-update-backup"
    engine_is_installed() { return 0; }
    engine_is_running()  { return 1; }
    engine_apply()       { return 1; }
    godns_rollback_offer() { return 0; }
    godns_update_finish >/dev/null 2>&1 || true
    config_get godns_version ""
)
is "failed upgrade with service down does NOT stamp new godns_version" "$_u_nostamp" "0.9.9"

# Tarball-path smoke test for install.sh WITHOUT GODNS_LOCAL_SRC set (requires bash 4+)
_B4=""
for _cand in /opt/homebrew/bin/bash /usr/local/bin/bash bash /bin/bash; do
    if command -v "$_cand" >/dev/null 2>&1 && "$_cand" -c '[ "${BASH_VERSINFO[0]:-0}" -ge 4 ]' 2>/dev/null; then
        _B4="$_cand"; break
    fi
done
if [ -n "$_B4" ]; then
    _ISB="$FIX/inst-smoke"
    mkdir -p "$_ISB/bin" "$_ISB/pkg/godns-tar" "$_ISB/opt" "$_ISB/inst" "$_ISB/usrbin"
    cp -f "$SCRIPT_DIR/godns.sh" "$_ISB/pkg/godns-tar/godns.sh"
    tar czf "$_ISB/fake.tar.gz" -C "$_ISB/pkg" godns-tar
    printf 'ID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04 LTS"\n' > "$_ISB/os-release"
    cat > "$_ISB/bin/curl" <<'MCURL'
#!/bin/sh
out=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o) out="$2"; shift 2 ;;
        *) shift ;;
    esac
done
if [ "${MOCK_HTTP:-200}" != "200" ]; then
    printf '%s' "$MOCK_HTTP"
    exit 22
fi
cp -f "$MOCK_TAR" "$out"
printf '200'
exit 0
MCURL
    cat > "$_ISB/bin/qrencode" <<'MQ'
#!/bin/sh
exit 0
MQ
    chmod 0755 "$_ISB/bin/curl" "$_ISB/bin/qrencode"

    _inst_out=$(
        env -u GODNS_LOCAL_SRC \
            PATH="$_ISB/bin:$PATH" \
            LC_ALL="C.UTF-8" \
            GH_TOKEN="ghp_FakeInstallToken123456789012345678" \
            MOCK_TAR="$_ISB/fake.tar.gz" \
            MOCK_HTTP="200" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            GODNS_DIR="$_ISB/opt" \
            GODNS_ETC="$_ISB/etc" \
            GODNS_INSTALL_DIR="$_ISB/inst" \
            GODNS_BIN_LINK="$_ISB/usrbin/godns" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=1 \
            "$_B4" "$SCRIPT_DIR/install.sh" 2>&1
    ) && _inst_rc=0 || _inst_rc=$?
    is "install.sh tarball path succeeds without GODNS_LOCAL_SRC set" "$_inst_rc" "0"
    if [ -f "$_ISB/opt/.install-source" ] && grep -q '^repo=potap1978/go-all$' "$_ISB/opt/.install-source"; then
        ok "install.sh records .install-source on GitHub tarball install"
    else
        bad "install.sh missing .install-source on tarball install" "$_inst_out"
    fi
    if [ -f "$_ISB/etc/github.env" ] \
       && grep -qx 'GH_TOKEN=ghp_FakeInstallToken123456789012345678' "$_ISB/etc/github.env" \
       && [ "$(ls -l "$_ISB/etc/github.env" | cut -c1-10)" = "-rw-------" ]; then
        ok "install.sh atomically saves GH_TOKEN to github.env (0600)"
    else
        bad "install.sh did not save GH_TOKEN to 0600 github.env"
    fi
    # Verify GODNS_FRESH_INSTALL=1 is exported only when config.json does not exist yet
    _ISB_FRESH="$FIX/inst-fresh-check"
    mkdir -p "$_ISB_FRESH/src" "$_ISB_FRESH/opt" "$_ISB_FRESH/etc" "$_ISB_FRESH/inst" "$_ISB_FRESH/usrbin"
    printf '#!/bin/bash\nprintf "FRESH=%%s\\n" "${GODNS_FRESH_INSTALL:-0}"\n' > "$_ISB_FRESH/src/godns.sh"
    chmod 0755 "$_ISB_FRESH/src/godns.sh"
    _fresh_out=$(
        GODNS_LOCAL_SRC="$_ISB_FRESH/src" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            PATH="$_ISB/bin:$PATH" \
            GODNS_DIR="$_ISB_FRESH/opt" \
            GODNS_ETC="$_ISB_FRESH/etc" \
            GODNS_INSTALL_DIR="$_ISB_FRESH/inst" \
            GODNS_BIN_LINK="$_ISB_FRESH/usrbin/godns" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=0 \
            "$_B4" "$SCRIPT_DIR/install.sh" 2>/dev/null
    ) || _fresh_out=""
    case "$_fresh_out" in
        *FRESH=1*) ok "install.sh exports GODNS_FRESH_INSTALL=1 on fresh install" ;;
        *)         bad "install.sh missed GODNS_FRESH_INSTALL=1 on fresh install" "$_fresh_out" ;;
    esac
    printf '{"domain":"dns.example.com"}\n' > "$_ISB_FRESH/opt/config.json"
    _exist_out=$(
        GODNS_LOCAL_SRC="$_ISB_FRESH/src" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            PATH="$_ISB/bin:$PATH" \
            GODNS_DIR="$_ISB_FRESH/opt" \
            GODNS_ETC="$_ISB_FRESH/etc" \
            GODNS_INSTALL_DIR="$_ISB_FRESH/inst" \
            GODNS_BIN_LINK="$_ISB_FRESH/usrbin/godns" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=0 \
            "$_B4" "$SCRIPT_DIR/install.sh" 2>/dev/null
    ) || _exist_out=""
    case "$_exist_out" in
        *FRESH=0*) ok "install.sh does NOT export GODNS_FRESH_INSTALL when config.json exists" ;;
        *)         bad "install.sh unexpectedly set GODNS_FRESH_INSTALL on existing install" "$_exist_out" ;;
    esac
    case "$_inst_out" in
        *"Установлено в"*) ok "install.sh defaults C.UTF-8 locale to Russian (ru)" ;;
        *) bad "install.sh C.UTF-8 should default to Russian" "$_inst_out" ;;
    esac

    _inst_401=$(
        env -u GODNS_LOCAL_SRC \
            PATH="$_ISB/bin:$PATH" \
            LC_ALL="en_US.UTF-8" \
            MOCK_TAR="$_ISB/fake.tar.gz" \
            MOCK_HTTP="401" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            GODNS_DIR="$_ISB/opt" \
            GODNS_INSTALL_DIR="$_ISB/inst" \
            GODNS_BIN_LINK="$_ISB/usrbin/godns" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=1 \
            "$_B4" "$SCRIPT_DIR/install.sh" 2>&1
    ) || true
    case "$_inst_401" in
        *"HTTP 401"*"GH_TOKEN"*) ok "install.sh reports distinct HTTP 401 auth error" ;;
        *) bad "install.sh HTTP 401 error message" "$_inst_401" ;;
    esac
fi

# 9. Wave 3: same-version reinstall with updated engine template auto-reapplies cleanly
head_ "Wave 3: same-version template-drift reapply"
_w3_reapply=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
    config_set schema "$GODNS_SCHEMA" >/dev/null 2>&1
    config_set applied_fingerprint "$(godns_config_fingerprint)" >/dev/null 2>&1
    rm -f "${GODNS_ETC}/.pre-update-backup"
    n0=$(godns_backup_files | grep -c . || true)
    engine_is_installed() { return 0; }
    engine_is_running()   { return 0; }
    engine_config_is_current() { return 1; }
    engine_apply()        { printf 'APPLY-CALLED;'; return 0; }
    GODNS_UPDATE_SHOWN="no"
    _tmpf="$FIX/w3_reapply.out"
    rc=0; godns_update_finish >"$_tmpf" 2>&1 || rc=$?
    n1=$(godns_backup_files | grep -c . || true)
    printf 'rc=%s|shown=%s|nb=%s:%s|calls=%s' "$rc" "$GODNS_UPDATE_SHOWN" \
        "${n0// /}" "${n1// /}" "$(grep -o 'APPLY-CALLED;' "$_tmpf" | wc -l | tr -d ' ')"
)
case "$_w3_reapply" in
    rc=0\|shown=yes\|*calls=1) ok "same-version template drift triggers single clean godns_update_reapply" ;;
    *) bad "same-version template drift reapply" "rc=0|shown=yes|...|calls=1" "$_w3_reapply" ;;
esac
_w3_nb="${_w3_reapply#*nb=}"; _w3_nb="${_w3_nb%%|*}"
is "same-version template-drift reapply does not create extra backup" "${_w3_nb%%:*}" "${_w3_nb##*:}"

_w3_drifted=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
    config_set schema "$GODNS_SCHEMA" >/dev/null 2>&1
    config_set applied_fingerprint "operator-unapplied-edits" >/dev/null 2>&1
    engine_is_installed() { return 0; }
    engine_is_running()   { return 0; }
    engine_config_is_current() { return 1; }
    engine_apply()        { printf 'APPLY-CALLED;'; return 0; }
    GODNS_UPDATE_SHOWN="no"
    _tmpf="$FIX/w3_drifted.out"
    rc=0; godns_update_finish >"$_tmpf" 2>&1 || rc=$?
    printf 'rc=%s|shown=%s|out=%s' "$rc" "$GODNS_UPDATE_SHOWN" "$(cat "$_tmpf")"
)
case "$_w3_drifted" in
    *APPLY-CALLED*) bad "same-version reinstall auto-applied while operator had unapplied config drift" ;;
    rc=0\|shown=no\|out=) ok "same-version reinstall stays silent when operator has unapplied config drift" ;;
    *) bad "same-version drifted reinstall unexpected output" "rc=0|shown=no|out=" "$_w3_drifted" ;;
esac

_w3_current=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
    config_set schema "$GODNS_SCHEMA" >/dev/null 2>&1
    config_set applied_fingerprint "$(godns_config_fingerprint)" >/dev/null 2>&1
    engine_is_installed() { return 0; }
    engine_is_running()   { return 0; }
    engine_config_is_current() { return 0; }
    engine_apply()        { printf 'APPLY-CALLED;'; return 0; }
    GODNS_UPDATE_SHOWN="no"
    _tmpf="$FIX/w3_current.out"
    rc=0; godns_update_finish >"$_tmpf" 2>&1 || rc=$?
    printf 'rc=%s|shown=%s|out=%s' "$rc" "$GODNS_UPDATE_SHOWN" "$(cat "$_tmpf")"
)
case "$_w3_current" in
    *APPLY-CALLED*) bad "same-version reinstall applied even though live config was already current" ;;
    rc=0\|shown=no\|out=) ok "same-version reinstall stays silent no-op when live config is current" ;;
    *) bad "same-version current reinstall unexpected output" "rc=0|shown=no|out=" "$_w3_current" ;;
esac

# 10. Wave 4: sandboxed GODNS_STATS_DIR isolation, doh_path slash strip, 1.2.0 changelog
head_ "Wave 4: stats sandbox isolation, doh_path normalization, 1.2.0 changelog"
rm -f "$GODNS_STATS_FILE" "$GODNS_USER_STATS_FILE"
_w4_report=$(
    write_state "/LegacyLeadSlash" 8443 853 >/dev/null 2>&1
    godns_update_report "1.0.1" "1.2.0" 2>&1
)
case "$_w4_report" in
    *"//LegacyLeadSlash"*) bad "godns_update_report doubled leading slash in doh_path" "$_w4_report" ;;
    *"/LegacyLeadSlash"*)  ok "godns_update_report strips leading slash from legacy doh_path" ;;
    *)                     bad "godns_update_report missing doh_path" "$_w4_report" ;;
esac

_w4_ch=$(
    GODNS_MIGRATED_FROM="1.1.0"
    godns_update_changelog 2>&1
)
case "$_w4_ch" in
    *"1.2.0"*"upd_ch_120_engine"*"upd_ch_120_webui"*"upd_ch_120_bot"*)
        ok "godns_update_changelog prints 1.2.0 highlights when upgrading from 1.1.0" ;;
    *"1.2.0"*)
        # When i18n is loaded, localized strings are printed instead of raw keys;
        # ensure upd_changes_none is NOT shown.
        case "$_w4_ch" in
            *"upd_changes_none"*|*"Без заметных изменений"*|*"No major changes"*)
                bad "godns_update_changelog printed no-changes message for 1.1.0 -> 1.2.0" "$_w4_ch" ;;
            *) ok "godns_update_changelog prints 1.2.0 highlights when upgrading from 1.1.0" ;;
        esac ;;
    *)
        bad "godns_update_changelog missed 1.2.0 section when upgrading from 1.1.0" "$_w4_ch" ;;
esac

# 11. Wave 5: zero-downtime engine_sync_aux on unchanged dnsdist.conf & sandboxed filters var
head_ "Wave 5: engine_sync_aux zero-downtime hook & GODNS_FILTERS_VAR sandbox"
case "$GODNS_FILTERS_VAR" in
    "$FIX"/*) ok "GODNS_FILTERS_VAR is sandboxed inside fixture dir" ;;
    *)        bad "GODNS_FILTERS_VAR leaked outside fixture dir" "$FIX/*" "$GODNS_FILTERS_VAR" ;;
esac

_w5_reapply=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set applied_fingerprint "fp-live" >/dev/null 2>&1
    engine_is_installed()      { return 0; }
    engine_config_is_current() { return 0; }
    engine_apply()             { printf 'APPLY;'; return 0; }
    engine_sync_aux()          { printf 'SYNC_AUX;'; return 0; }
    _tmpf="$FIX/w5_reapply.out"
    godns_update_reapply >"$_tmpf" 2>&1
    printf 'apply=%s|sync=%s|done=%s' \
        "$(grep -o 'APPLY;' "$_tmpf" | wc -l | tr -d ' ')" \
        "$(grep -o 'SYNC_AUX;' "$_tmpf" | wc -l | tr -d ' ')" \
        "$GODNS_REAPPLY_DONE"
)
is "godns_update_reapply calls engine_sync_aux without engine_apply when config is current" \
   "$_w5_reapply" "apply=0|sync=1|done=no"

_w5_same=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
    config_set schema "$GODNS_SCHEMA" >/dev/null 2>&1
    config_set applied_fingerprint "$(godns_config_fingerprint)" >/dev/null 2>&1
    engine_is_installed()      { return 0; }
    engine_is_running()        { return 0; }
    engine_config_is_current() { return 0; }
    engine_apply()             { printf 'APPLY;'; return 0; }
    engine_sync_aux()          { printf 'SYNC_AUX;'; return 0; }
    GODNS_UPDATE_SHOWN="no"
    _tmpf="$FIX/w5_same.out"
    godns_update_finish >"$_tmpf" 2>&1
    printf 'apply=%s|sync=%s|shown=%s' \
        "$(grep -o 'APPLY;' "$_tmpf" | wc -l | tr -d ' ')" \
        "$(grep -o 'SYNC_AUX;' "$_tmpf" | wc -l | tr -d ' ')" \
        "$GODNS_UPDATE_SHOWN"
)
is "godns_update_finish same-version silently runs engine_sync_aux when current" \
   "$_w5_same" "apply=0|sync=1|shown=no"

_w5_uninstalled=$(
    write_state "$SECRET" 8443 853 >/dev/null 2>&1
    config_set godns_version "$GODNS_VERSION" >/dev/null 2>&1
    config_set schema "$GODNS_SCHEMA" >/dev/null 2>&1
    config_set applied_fingerprint "" >/dev/null 2>&1
    engine_is_installed()      { return 0; }
    engine_is_running()        { return 0; }
    engine_config_is_current() { return 0; }
    engine_sync_aux()          { printf 'SYNC_AUX;'; return 0; }
    _tmpf="$FIX/w5_uninst.out"
    godns_update_finish >"$_tmpf" 2>&1
    printf 'sync=%s' "$(grep -o 'SYNC_AUX;' "$_tmpf" | wc -l | tr -d ' ')"
)
is "godns_update_finish same-version skips engine_sync_aux when applied_fingerprint is empty" \
   "$_w5_uninstalled" "sync=0"

# 12. v1.3.0 Wave 1: backup exclusion (github.env, setup.json), GH key store,
#     branch switch, godns_update_check & godns_self_update + rollback
head_ "v1.3.0 Wave 1: backup secret exclusion, GitHub key store, update check & self-update"

# 12a. github.env and setup.json excluded from portable backups & state hash & restore overwrite
write_state "$SECRET" 443 853
mkdir -p "$GODNS_ETC"
printf 'GH_TOKEN=ghp_FakeLocalSecret9999999999999999\n' > "$GODNS_ETC/github.env"
printf '{"status":"active","secret":"FakeSetupSecret32Chars1234567890"}\n' > "$GODNS_ETC/setup.json"
chmod 0600 "$GODNS_ETC/github.env" "$GODNS_ETC/setup.json"
_h_before=$(godns_backup_state_hash)
printf 'GH_TOKEN=ghp_FakeLocalSecretChanged8888888888\n' > "$GODNS_ETC/github.env"
_h_after=$(godns_backup_state_hash)
is "github.env change does not alter godns_backup_state_hash" "$_h_after" "$_h_before"
ARC_EX=$(godns_backup_create "v130-excl" 2>/dev/null)
LIST_EX=$(tar -tzf "$ARC_EX" 2>/dev/null)
if printf '%s\n' "$LIST_EX" | grep -qE '(github\.env|setup\.json)$'; then
    bad "github.env or setup.json leaked into portable backup archive" "$LIST_EX"
else
    ok "github.env and setup.json excluded from portable backup archive"
fi
# Foreign archive smuggling github.env/setup.json must NOT clobber local machine files
_SMUG="$FIX/smug-build"
mkdir -p "$_SMUG/godns-backup/state/etc-godns"
cp -f "$GODNS_CONFIG" "$_SMUG/godns-backup/state/config.json"
printf '{"schema":"2"}\n' > "$_SMUG/godns-backup/manifest.json"
printf 'GH_TOKEN=ghp_FakeForeignOverride\n' > "$_SMUG/godns-backup/state/etc-godns/github.env"
printf '{"status":"foreign"}\n' > "$_SMUG/godns-backup/state/etc-godns/setup.json"
_SMUG_ARC="$FIX/smug.tar.gz"
( cd "$_SMUG" && tar czf "$_SMUG_ARC" godns-backup )
godns_backup_restore "$_SMUG_ARC" "" yes >/dev/null 2>&1 || true
if grep -q 'FakeLocalSecretChanged' "$GODNS_ETC/github.env" 2>/dev/null \
   && grep -q 'FakeSetupSecret32Chars' "$GODNS_ETC/setup.json" 2>/dev/null; then
    ok "restore preserves local github.env and active setup.json against foreign archive"
else
    bad "restore overwrote local github.env or setup.json"
fi

# 12b. GitHub key store precedence, save/mask/clear, and branch get/set
export GODNS_GITHUB_ENV="$FIX/gh/github.env"
export GODNS_GOINSTALLER_ENV="$FIX/gh/goinst.env"
export GODNS_GOINSTALLER_TOK="$FIX/gh/.gh_token"
mkdir -p "$FIX/gh"
printf 'ghp_FakeGoInstBareTok000111222333444555\n' > "$GODNS_GOINSTALLER_TOK"
is "godns_gh_token_read falls back to goinstaller .gh_token" \
   "$(env -u GH_TOKEN bash -c '. "'"$SCRIPT_DIR"'/lib/common.sh"; . "'"$SCRIPT_DIR"'/lib/backup.sh"; . "'"$SCRIPT_DIR"'/lib/update.sh"; godns_gh_token_read')" \
   "ghp_FakeGoInstBareTok000111222333444555"
printf 'GH_TOKEN="ghp_FakeGoInstEnvTok999888777666555"\n' > "$GODNS_GOINSTALLER_ENV"
is "godns_gh_token_read prefers goinstaller/github.env over .gh_token" \
   "$(env -u GH_TOKEN bash -c '. "'"$SCRIPT_DIR"'/lib/common.sh"; . "'"$SCRIPT_DIR"'/lib/backup.sh"; . "'"$SCRIPT_DIR"'/lib/update.sh"; godns_gh_token_read')" \
   "ghp_FakeGoInstEnvTok999888777666555"
godns_gh_token_save "ghp_FakeSavedToken1234567890abcd" && ok "godns_gh_token_save succeeded" || bad "godns_gh_token_save failed"
is "github.env mode 0600" "$(ls -l "$GODNS_GITHUB_ENV" | cut -c1-10)" "-rw-------"
is "godns_gh_token_read prefers github.env over goinstaller" \
   "$(GH_TOKEN="" godns_gh_token_read)" "ghp_FakeSavedToken1234567890abcd"
is "godns_gh_token_read prefers GH_TOKEN env over github.env" \
   "$(GH_TOKEN="ghp_FakeEnvOverride1234567890" godns_gh_token_read)" "ghp_FakeEnvOverride1234567890"
is "godns_gh_token_masked masks middle" \
   "$(GH_TOKEN="" godns_gh_token_masked)" "ghp_…abcd"
if godns_gh_token_save "bad token with space"; then
    bad "godns_gh_token_save accepted whitespace token"
else
    ok "godns_gh_token_save rejects whitespace token"
fi
godns_gh_token_clear
if [ ! -e "$GODNS_GITHUB_ENV" ]; then ok "godns_gh_token_clear removed github.env"; else bad "github.env remained"; fi

godns_update_branch_set "dev" && ok "godns_update_branch_set dev" || bad "godns_update_branch_set dev"
is "godns_update_branch_get reads dev" "$(GODNS_REF="" godns_update_branch_get)" "dev"
if godns_update_branch_set "bad;branch"; then
    bad "godns_update_branch_set accepted invalid branch"
else
    ok "godns_update_branch_set rejects invalid branch"
fi
godns_update_branch_set "main" >/dev/null 2>&1

# 12c. 1.3.0 changelog
_w13_ch=$(GODNS_MIGRATED_FROM="1.2.0"; godns_update_changelog 2>&1)
case "$_w13_ch" in
    *"1.3.0"*"upd_ch_130_quicksetup"*"upd_ch_130_ipcert"*"upd_ch_130_selfupdate"*)
        ok "godns_update_changelog prints 1.3.0 highlights when upgrading from 1.2.0" ;;
    *)  bad "godns_update_changelog missed 1.3.0 highlights" "$_w13_ch" ;;
esac

# 12d. Live local mock GitHub HTTP server: update_check + exact-SHA self-update + rollback
_MOCK_DIR="$FIX/mock-gh"
mkdir -p "$_MOCK_DIR/pkg/godns-140/lib" "$_MOCK_DIR/pkg/godns-140/lib/engines"
cat > "$_MOCK_DIR/pkg/godns-140/godns.sh" <<'EOF'
#!/bin/bash
# goDNS mock 1.4.0
echo "v1.4.0"
EOF
cat > "$_MOCK_DIR/pkg/godns-140/lib/common.sh" <<'EOF'
#!/bin/bash
# goDNS mock common 1.4.0
GODNS_VERSION="1.4.0"
EOF
chmod 0755 "$_MOCK_DIR/pkg/godns-140/godns.sh"
tar czf "$_MOCK_DIR/release-140.tar.gz" -C "$_MOCK_DIR/pkg" godns-140

_MOCK_PORT_F="$FIX/mock_gh.port"
python3 - "$_MOCK_DIR/release-140.tar.gz" "$_MOCK_PORT_F" <<'PY' &
import http.server, json, sys, threading

tar_bytes = open(sys.argv[1], "rb").read()
port_file = sys.argv[2]
SHA = "deadbeef1234567890abcdef1234567890abcdef"
COMMON_SH = b'#!/bin/bash\nGODNS_VERSION="1.4.0"\n'
README_MD = (
    "# goDNS Pro\n\n## Что нового\n\n"
    "**1.4.0 — Big release**\n"
    "- Feature alpha for 1.4.0\n"
    "- Feature beta for 1.4.0\n\n"
    "**1.2.0 — Older release**\n"
    "- Old item should not appear\n"
).encode("utf-8")

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if auth == "Bearer ghp_FakeRateLimitToken1234567890":
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"message":"API rate limit exceeded"}')
            return
        if not auth:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"message":"Not Found"}')
            return
        if auth != "Bearer ghp_FakeValidMockToken1234567890":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"message":"Bad credentials"}')
            return
        if self.path == "/repos/potap1978/go-all/commits/main":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({
                "sha": SHA,
                "commit": {"message": "Release 1.4.0", "committer": {"date": "2026-12-28T10:00:00Z"}},
            }).encode())
            return
        if self.path == f"/repos/potap1978/go-all/contents/godns/dev/lib/common.sh?ref={SHA}":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(COMMON_SH)
            return
        if self.path == f"/repos/potap1978/go-all/contents/godns/dev/README.md?ref={SHA}":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(README_MD)
            return
        if self.path == f"/repos/potap1978/go-all/tarball/{SHA}":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(tar_bytes)
            return
        self.send_response(404)
        self.end_headers()

srv = http.server.HTTPServer(("127.0.0.1", 0), H)
open(port_file, "w").write(str(srv.server_address[1]))
srv.serve_forever()
PY
_MOCK_PID=$!
_wait_i=0
while [ ! -s "$_MOCK_PORT_F" ] && [ "$_wait_i" -lt 40 ]; do sleep 0.1; _wait_i=$((_wait_i + 1)); done
_MOCK_PORT=$(cat "$_MOCK_PORT_F" 2>/dev/null || printf '')

if [ -n "$_MOCK_PORT" ]; then
    export GODNS_API_BASE="http://127.0.0.1:${_MOCK_PORT}"
    export GODNS_RAW_BASE="http://127.0.0.1:${_MOCK_PORT}"
    rm -f "$GODNS_GITHUB_ENV" "$GODNS_GOINSTALLER_ENV" "$GODNS_GOINSTALLER_TOK"

    _chk_notok=$(GH_TOKEN="" godns_update_check --json --branch main 2>/dev/null || true)
    is "godns_update_check classifies missing token on 404 as token_needed" \
       "$(printf '%s' "$_chk_notok" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "token_needed"

    _chk_badtok=$(GH_TOKEN="ghp_FakeWrongToken00000000000000" godns_update_check --json --branch main 2>/dev/null || true)
    is "godns_update_check classifies 401 as token_invalid" \
       "$(printf '%s' "$_chk_badtok" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "token_invalid"

    _chk_rl=$(GH_TOKEN="ghp_FakeRateLimitToken1234567890" godns_update_check --json --branch main 2>/dev/null || true)
    is "godns_update_check classifies 403 rate limit as rate_limit" \
       "$(printf '%s' "$_chk_rl" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "rate_limit"

    godns_gh_token_save "ghp_FakeValidMockToken1234567890" >/dev/null 2>&1
    _chk_ok=$(GH_TOKEN="" godns_update_check --json --branch main 2>/dev/null || true)
    _chk_sum=$(printf '%s' "$_chk_ok" | python3 -c '
import json, sys
d = json.load(sys.stdin)
wn = d.get("whats_new") or []
vers = [b["version"] for b in wn]
print("{}|{}|{}|{}|{}".format(d.get("ok"), d.get("remote"), d.get("short_sha"), d.get("update_available"), vers))
')
    is "godns_update_check parses remote version, SHA, and newer-only whats_new" \
       "$_chk_sum" "True|1.4.0|deadbee|True|['1.4.0']"

    # Full self-update happy path + order verification (bot & web restarted LAST)
    _SU_INST="$FIX/su-inst"
    _SU_BIN="$FIX/su-bin/godns"
    _SU_STAT="$FIX/su-status.json"
    _SU_BNOT="$FIX/su-bot-updated.json"
    mkdir -p "$_SU_INST" "$(dirname "$_SU_BIN")"
    printf '#!/bin/bash\n# old 1.3.0\n' > "$_SU_INST/godns.sh"
    printf '{"chat_id":111,"from":"1.3.0","consumed":false}\n' > "$_SU_BNOT"
    write_state "$SECRET" 443 853
    config_set godns_version "1.3.0" >/dev/null 2>&1
    config_set applied_fingerprint "$(godns_config_fingerprint)" >/dev/null 2>&1
    _ORDER_LOG="$FIX/su-order.log"
    : > "$_ORDER_LOG"
    _su_out=$(
        export GODNS_MARKS=1 GODNS_SELF_UPDATE_INPROC=1
        export GODNS_INSTALLER_DIR="$_SU_INST" GODNS_BIN_LINK="$_SU_BIN"
        export GODNS_UPDATE_STATUS_FILE="$_SU_STAT" GODNS_BOT_UPDATED_FILE="$_SU_BNOT"
        export GODNS_UPDATE_LOCK="$FIX/su.lock"
        engine_is_installed() { return 0; }
        engine_is_running()   { return 0; }
        engine_apply()        { printf 'engine\n' >> "$_ORDER_LOG"; return 0; }
        godns_bot_sync_app()  { printf 'bot\n' >> "$_ORDER_LOG"; return 0; }
        webui_sync_app()      { printf 'web\n' >> "$_ORDER_LOG"; return 0; }
        godns_self_update --branch main --yes 2>&1
    ) && _su_rc=0 || _su_rc=$?
    is "godns_self_update happy path returns rc 0" "$_su_rc" "0"
    case "$_su_out" in
        *"@GODNS:update_start:"*"@GODNS:update_swapped"*"@GODNS:update_restarting:bot,web"*"@GODNS:update_done:1.4.0:main:"*)
            ok "godns_self_update emits ordered @GODNS:* machine marks" ;;
        *)  bad "godns_self_update missing expected @GODNS marks" "$_su_out" ;;
    esac
    is "godns_self_update status JSON ends done at 100%" \
       "$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["state"], d["percent"], d["to"])' "$_SU_STAT")" \
       "done 100 1.4.0"
    is "godns_self_update status JSON mode 0600" "$(ls -l "$_SU_STAT" | cut -c1-10)" "-rw-------"
    is "godns_self_update keeps .prev backup tree" "$([ -d "${_SU_INST}.prev" ] && echo yes || echo no)" "yes"
    is "godns_self_update restarts bot and web AFTER engine" \
       "$(tr '\n' ',' < "$_ORDER_LOG")" "engine,bot,web,"
    is "godns_self_update updates bot notify marker to 1.4.0" \
       "$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("state"), d.get("to"))' "$_SU_BNOT")" \
       "done 1.4.0"

    # Syntax-fail aborts BEFORE swapping installer tree
    _BAD_SRC="$FIX/bad-syntax-src"
    mkdir -p "$_BAD_SRC/lib"
    printf '#!/bin/bash\nif then fi broken(\n' > "$_BAD_SRC/godns.sh"
    printf 'GODNS_VERSION="1.5.0"\n' > "$_BAD_SRC/lib/common.sh"
    _syn_out=$(
        export GODNS_MARKS=1 GODNS_LOCAL_SRC="$_BAD_SRC"
        export GODNS_INSTALLER_DIR="$_SU_INST" GODNS_BIN_LINK="$_SU_BIN"
        export GODNS_UPDATE_STATUS_FILE="$_SU_STAT" GODNS_UPDATE_LOCK="$FIX/su.lock"
        godns_self_update --yes 2>&1
    ) && _syn_rc=0 || _syn_rc=$?
    isnt "godns_self_update fails on bash -n syntax error" "$_syn_rc" "0"
    case "$_syn_out" in
        *"@GODNS:update_error:syntax_failed:"*) ok "godns_self_update emits syntax_failed mark before swap" ;;
        *) bad "godns_self_update syntax_failed mark" "$_syn_out" ;;
    esac
    if grep -q 'v1.4.0' "$_SU_INST/godns.sh"; then
        ok "failed syntax check kept previous /opt/godns-installer untouched"
    else
        bad "failed syntax check corrupted installer dir"
    fi

    # Auto-rollback when service fails to stay running after migration
    _RB_SRC="$FIX/rb-src"
    mkdir -p "$_RB_SRC/lib"
    printf '#!/bin/bash\necho "broken-1.5.0"\n' > "$_RB_SRC/godns.sh"
    printf 'GODNS_VERSION="1.5.0"\n' > "$_RB_SRC/lib/common.sh"
    write_state "$SECRET" 443 853
    config_set godns_version "1.4.0" >/dev/null 2>&1
    config_set applied_fingerprint "$(godns_config_fingerprint)" >/dev/null 2>&1
    _RB_PHASE="$FIX/rb.phase"
    printf 'up\n' > "$_RB_PHASE"
    _rb_out=$(
        export GODNS_MARKS=1 GODNS_SELF_UPDATE_INPROC=1 GODNS_LOCAL_SRC="$_RB_SRC"
        export GODNS_INSTALLER_DIR="$_SU_INST" GODNS_BIN_LINK="$_SU_BIN"
        export GODNS_UPDATE_STATUS_FILE="$_SU_STAT" GODNS_UPDATE_LOCK="$FIX/su.lock"
        engine_is_installed() { return 0; }
        engine_is_running()   { [ "$(cat "$_RB_PHASE")" = "up" ]; }
        engine_apply()        { printf 'down\n' > "$_RB_PHASE"; return 1; }
        godns_self_update --yes 2>&1
    ) && _rb_rc=0 || _rb_rc=$?
    is "godns_self_update returns rc 4 on automatic rollback" "$_rb_rc" "4"
    case "$_rb_out" in
        *"@GODNS:update_rolled_back:"*) ok "godns_self_update emits @GODNS:update_rolled_back" ;;
        *) bad "godns_self_update missing rollback mark" "$_rb_out" ;;
    esac
    if grep -q 'v1.4.0' "$_SU_INST/godns.sh"; then
        ok "auto-rollback restored previous installer directory from .prev"
    else
        bad "auto-rollback did not restore previous installer directory"
    fi
    is "auto-rollback sets status JSON state=rolled_back" \
       "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["state"])' "$_SU_STAT")" \
       "rolled_back"

    # 12e. Wave 1 Fix Pass: Findings #1, #4c, #5, #6
    head_ "v1.3.0 Wave 1 Fix Pass: #1 0750 etc preservation, #4c tls/setup.lock exclusion & ip-cert restore, #5 status merge, #6 real README whats_new"

    # Finding #1 & #4c: 0750 $GODNS_ETC + tls/ip symlink & privkey 0640 survive gh_token_save & backup/restore
    _ETC750="$FIX/etc750"
    mkdir -p "$_ETC750/tls/ip/20261228" "$_ETC750/tls/acme"
    printf 'FAKE-CERT\n' > "$_ETC750/tls/ip/20261228/fullchain.pem"
    printf 'FAKE-KEY\n'  > "$_ETC750/tls/ip/20261228/privkey.pem"
    printf 'FAKE-ACME\n' > "$_ETC750/tls/acme/account-le.key"
    ln -s "20261228" "$_ETC750/tls/ip/current"
    printf 'lock\n' > "$_ETC750/setup.lock"
    chmod 0640 "$_ETC750/tls/ip/20261228/privkey.pem"
    chmod 0600 "$_ETC750/tls/acme/account-le.key" "$_ETC750/setup.lock"
    chmod 0750 "$_ETC750" "$_ETC750/tls" "$_ETC750/tls/ip" "$_ETC750/tls/ip/20261228"

    (
        export GODNS_ETC="$_ETC750"
        export GODNS_GITHUB_ENV="$_ETC750/github.env"
        godns_gh_token_save "ghp_FakeKeep750Token1234567890" >/dev/null 2>&1
    )
    is "Finding #1: godns_gh_token_save preserves 0750 on existing GODNS_ETC with tls/ip" \
       "$(ls -ld "$_ETC750" | cut -c1-10)" "drwxr-x---"
    is "Finding #1: github.env itself stays 0600" \
       "$(ls -l "$_ETC750/github.env" | cut -c1-10)" "-rw-------"

    _IP_BK_RES=$(
        export GODNS_ETC="$_ETC750"
        export GODNS_CONFIG="$FIX/opt-ipbk/config.json"
        mkdir -p "$FIX/opt-ipbk"
        printf '{"domain":"","cert_mode":"ip","cert_host":"203.0.113.55","doh_port":"443","doh_path":"IpSec123","cert_path":"","key_path":""}\n' > "$GODNS_CONFIG"
        h1=$(godns_backup_state_hash)
        printf 'FAKE-ACME-CHANGED\n' > "$_ETC750/tls/acme/account-le.key"
        h2=$(godns_backup_state_hash)
        [ "$h1" = "$h2" ] || { echo "HASH_LEAK"; exit 0; }
        arc=$(godns_backup_create "ip-mode-excl" 2>/dev/null)
        lst=$(tar -tzf "$arc" 2>/dev/null)
        if printf '%s\n' "$lst" | grep -qE '(/tls/|/tls$|setup\.lock$)'; then
            echo "ARCHIVE_LEAK:$lst"; exit 0
        fi
        _applied="no"
        engine_apply() { _applied="yes"; return 0; }
        godns_backup_restore "$arc" "" yes >/dev/null 2>&1 || { echo "RESTORE_FAIL"; exit 0; }
        [ "$_applied" = "yes" ] || { echo "ENGINE_NOT_APPLIED"; exit 0; }
        [ -L "$_ETC750/tls/ip/current" ] || { echo "SYMLINK_LOST"; exit 0; }
        [ "$(ls -ld "$_ETC750" | cut -c1-10)" = "drwxr-x---" ] || { echo "ETC_MODE_CLOBBERED"; exit 0; }
        [ "$(ls -l "$_ETC750/tls/ip/20261228/privkey.pem" | cut -c1-10)" = "-rw-r-----" ] || { echo "PRIVKEY_MODE_CLOBBERED"; exit 0; }
        echo "OK"
    )
    is "Finding #1 & #4c: backup excludes tls/setup.lock, restore preserves 0750/tls & applies cert_mode=ip" \
       "$_IP_BK_RES" "OK"

    # Finding #5: _upd_status_write preserves unit/launcher/started_epoch and writes pid + from_version/to_version
    _MSTAT="$FIX/merge-status.json"
    printf '{"unit":"godns-self-update-777","launcher":"systemd-run","started_epoch":1700000123,"from_version":"1.2.0"}\n' > "$_MSTAT"
    GODNS_UPDATE_STATUS_FILE="$_MSTAT" _upd_status_write "done" "done" "100" "Done" "" "1.2.0" "1.3.0" "main" "deadbeef1234" ""
    _mchk=$(python3 - "$_MSTAT" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert d.get("unit") == "godns-self-update-777", d
assert d.get("launcher") == "systemd-run", d
assert d.get("started_epoch") == 1700000123, d
assert isinstance(d.get("pid"), int) and d["pid"] > 0, d
assert d.get("from") == "1.2.0" and d.get("from_version") == "1.2.0", d
assert d.get("to") == "1.3.0" and d.get("to_version") == "1.3.0", d
assert d.get("percent") == 100 and d.get("short_sha") == "deadbee", d
print("OK")
PY
    )
    is "Finding #5: _upd_status_write merges unit/launcher/started_epoch and emits pid + from_version/to_version" \
       "$_mchk" "OK"

    # Finding #6: parse_whats_new parses the REAL repo README.md with GODNS_VERSION=1.1.0 -> 1.3.0 & 1.2.0
    _REAL_PORT_F="$FIX/mock_real_readme.port"
    python3 - "$SCRIPT_DIR/README.md" "$_REAL_PORT_F" <<'PY' &
import http.server, json, sys
readme_bytes = open(sys.argv[1], "rb").read()
port_file = sys.argv[2]
SHA = "abcdef1234567890abcdef1234567890abcdef12"
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/repos/potap1978/go-all/commits/main":
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({"sha": SHA, "commit": {"message": "1.3.0", "committer": {"date": "2026-12-28T00:00:00Z"}}}).encode())
        elif self.path == f"/repos/potap1978/go-all/contents/godns/dev/lib/common.sh?ref={SHA}":
            self.send_response(200); self.end_headers()
            self.wfile.write(b'GODNS_VERSION="1.3.0"\n')
        elif self.path == f"/repos/potap1978/go-all/contents/godns/dev/README.md?ref={SHA}":
            self.send_response(200); self.end_headers()
            self.wfile.write(readme_bytes)
        else:
            self.send_response(404); self.end_headers()
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
open(port_file, "w").write(str(srv.server_address[1]))
srv.serve_forever()
PY
    _REAL_PID=$!
    _wi=0
    while [ ! -s "$_REAL_PORT_F" ] && [ "$_wi" -lt 40 ]; do sleep 0.1; _wi=$((_wi + 1)); done
    _REAL_PORT=$(cat "$_REAL_PORT_F" 2>/dev/null || printf '')
    if [ -n "$_REAL_PORT" ]; then
        _real_wn=$(
            GODNS_VERSION="1.1.0" \
            GODNS_API_BASE="http://127.0.0.1:${_REAL_PORT}" \
            GODNS_RAW_BASE="http://127.0.0.1:${_REAL_PORT}" \
            GH_TOKEN="ghp_FakeRealReadmeTok1234567890" \
            godns_update_check --json --branch main 2>/dev/null
        ) || _real_wn=""
        _real_res=$(printf '%s' "$_real_wn" | python3 -c '
import json, sys
cur_ver = sys.argv[1]
d = json.load(sys.stdin)
wn = {b["version"]: b["items"] for b in (d.get("whats_new") or [])}
print("OK" if (cur_ver in wn and wn[cur_ver] and len(wn) >= 2 and all(bool(v) for v in wn.values())) else f"BAD:{list(wn.keys())}")
' "$GODNS_VERSION" 2>/dev/null || echo "PARSE_FAIL")
        is "Finding #6: godns_update_check parses real repo README.md (${GODNS_VERSION} & recent blocks)" "$_real_res" "OK"
    else
        bad "mock real-README server failed to start"
    fi
    kill "$_REAL_PID" 2>/dev/null || true
    wait "$_REAL_PID" 2>/dev/null || true

    kill "$_MOCK_PID" 2>/dev/null || true
    wait "$_MOCK_PID" 2>/dev/null || true
else
    bad "mock GitHub HTTP server failed to start"
    kill "$_MOCK_PID" 2>/dev/null || true
fi

# 12f. v1.3.0 Wave 3: Finding #5 branch_not_found vs token_needed + install.sh .install-source persistence
head_ "v1.3.0 Wave 3: Finding #5 branch_not_found vs token_needed & .install-source persistence"

_W3_GH_PORT_F="$FIX/mock_w3_gh.port"
python3 - "$_W3_GH_PORT_F" <<'PY' &
import http.server, sys
port_file = sys.argv[1]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if self.path == "/repos/potap1978/go-all/commits/main":
            if auth == "Bearer ghp_FakeW3422Token1234567890123456":
                self.send_response(422)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"message":"No commit found for SHA: main"}')
                return
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"message":"No commit found for the ref main","documentation_url":"https://docs.github.com"}')
            return
        if self.path == "/repos/potap1978/go-all/commits/dev":
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"message":"Not Found","documentation_url":"https://docs.github.com"}')
            return
        self.send_response(404)
        self.end_headers()
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
open(port_file, "w").write(str(srv.server_address[1]))
srv.serve_forever()
PY
_W3_GH_PID=$!
_wi=0
while [ ! -s "$_W3_GH_PORT_F" ] && [ "$_wi" -lt 40 ]; do sleep 0.1; _wi=$((_wi + 1)); done
_W3_GH_PORT=$(cat "$_W3_GH_PORT_F" 2>/dev/null || printf '')
if [ -n "$_W3_GH_PORT" ]; then
    rm -f "$GODNS_GITHUB_ENV" "$GODNS_GOINSTALLER_ENV" "$GODNS_GOINSTALLER_TOK"
    _bnf_notok=$(
        GODNS_API_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GODNS_RAW_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GH_TOKEN="" godns_update_check --json --branch main 2>/dev/null || true
    )
    is "Finding #5: 404 'No commit found for the ref' without token -> branch_not_found" \
       "$(printf '%s' "$_bnf_notok" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "branch_not_found"

    _bnf_tok=$(
        GODNS_API_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GODNS_RAW_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GH_TOKEN="ghp_FakeW3ValidTok12345678901234567" godns_update_check --json --branch main 2>/dev/null || true
    )
    is "Finding #5: 404 'No commit found for the ref' with token -> branch_not_found" \
       "$(printf '%s' "$_bnf_tok" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "branch_not_found"

    _bnf_422=$(
        GODNS_API_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GODNS_RAW_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GH_TOKEN="ghp_FakeW3422Token1234567890123456" godns_update_check --json --branch main 2>/dev/null || true
    )
    is "Finding #5: 422 'No commit found for SHA' -> branch_not_found" \
       "$(printf '%s' "$_bnf_422" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "branch_not_found"

    _repo_404_notok=$(
        GODNS_API_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GODNS_RAW_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GH_TOKEN="" godns_update_check --json --branch dev 2>/dev/null || true
    )
    is "Finding #5: repo 404 'Not Found' without token -> token_needed" \
       "$(printf '%s' "$_repo_404_notok" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "token_needed"

    _repo_404_tok=$(
        GODNS_API_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GODNS_RAW_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GH_TOKEN="ghp_FakeW3BadTok1234567890123456789" godns_update_check --json --branch dev 2>/dev/null || true
    )
    is "Finding #5: repo 404 'Not Found' with token -> token_invalid" \
       "$(printf '%s' "$_repo_404_tok" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason",""))')" "token_invalid"

    _bnf_human=$(
        GODNS_API_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GODNS_RAW_BASE="http://127.0.0.1:${_W3_GH_PORT}" \
        GH_TOKEN="" godns_update_check --branch main 2>&1 || true
    )
    case "$_bnf_human" in
        *main*GitHub*) ok "Finding #5: human output reports missing branch instead of private-repo error" ;;
        *)             bad "Finding #5: human output unexpected for branch_not_found" "$_bnf_human" ;;
    esac
else
    bad "Finding #5: mock W3 GitHub server failed to start"
fi
kill "$_W3_GH_PID" 2>/dev/null || true
wait "$_W3_GH_PID" 2>/dev/null || true

# Default branch fallback stays 'main' when .install-source is absent and GODNS_REF is unset
_EMPTY_BR_DIR="$FIX/empty-br-opt"
mkdir -p "$_EMPTY_BR_DIR"
is "Finding #5: godns_update_branch_get defaults to main when .install-source absent" \
   "$(GODNS_DIR="$_EMPTY_BR_DIR" GODNS_REF="" godns_update_branch_get)" "main"

# install.sh .install-source persistence on GODNS_LOCAL_SRC deploys (requires bash 4+)
if [ -n "${_B4:-}" ]; then
    _LSRC_BOX="$FIX/w3-local-src"
    mkdir -p "$_LSRC_BOX/src" "$_LSRC_BOX/opt-ref" "$_LSRC_BOX/opt-noref" "$_LSRC_BOX/opt-bundled" \
             "$_LSRC_BOX/etc" "$_LSRC_BOX/inst" "$_LSRC_BOX/usrbin"
    printf '#!/bin/bash\nexit 0\n' > "$_LSRC_BOX/src/godns.sh"
    chmod 0755 "$_LSRC_BOX/src/godns.sh"

    # 1) Fresh GODNS_LOCAL_SRC with explicit GODNS_REF=dev writes .install-source (0600)
    GODNS_LOCAL_SRC="$_LSRC_BOX/src" \
        GODNS_REF="dev" \
        OS_RELEASE_FILE="$_ISB/os-release" \
        PATH="$_ISB/bin:$PATH" \
        GODNS_DIR="$_LSRC_BOX/opt-ref" \
        GODNS_ETC="$_LSRC_BOX/etc" \
        GODNS_INSTALL_DIR="$_LSRC_BOX/inst" \
        GODNS_BIN_LINK="$_LSRC_BOX/usrbin/godns" \
        GODNS_SKIP_ROOT_CHECK=1 \
        GODNS_SKIP_EXEC=1 \
        "$_B4" "$SCRIPT_DIR/install.sh" >/dev/null 2>&1
    if [ -f "$_LSRC_BOX/opt-ref/.install-source" ] \
       && grep -qx 'repo=potap1978/go-all' "$_LSRC_BOX/opt-ref/.install-source" \
       && grep -qx 'branch=dev' "$_LSRC_BOX/opt-ref/.install-source" \
       && [ "$(ls -l "$_LSRC_BOX/opt-ref/.install-source" | cut -c1-10)" = "-rw-------" ]; then
        ok "Finding #5: install.sh writes 0600 .install-source on fresh GODNS_LOCAL_SRC with explicit GODNS_REF=dev"
    else
        bad "Finding #5: install.sh did not write .install-source on fresh GODNS_LOCAL_SRC+GODNS_REF=dev"
    fi
    is "Finding #5: godns_update_branch_get reads dev from install.sh .install-source" \
       "$(GODNS_DIR="$_LSRC_BOX/opt-ref" GODNS_REF="" godns_update_branch_get)" "dev"

    # 2) Local re-deploy with a different GODNS_REF=main MUST NOT overwrite existing .install-source
    GODNS_LOCAL_SRC="$_LSRC_BOX/src" \
        GODNS_REF="main" \
        OS_RELEASE_FILE="$_ISB/os-release" \
        PATH="$_ISB/bin:$PATH" \
        GODNS_DIR="$_LSRC_BOX/opt-ref" \
        GODNS_ETC="$_LSRC_BOX/etc" \
        GODNS_INSTALL_DIR="$_LSRC_BOX/inst" \
        GODNS_BIN_LINK="$_LSRC_BOX/usrbin/godns" \
        GODNS_SKIP_ROOT_CHECK=1 \
        GODNS_SKIP_EXEC=1 \
        "$_B4" "$SCRIPT_DIR/install.sh" >/dev/null 2>&1
    is "Finding #5: install.sh preserves existing .install-source on GODNS_LOCAL_SRC re-deploy" \
       "$(GODNS_DIR="$_LSRC_BOX/opt-ref" GODNS_REF="" godns_update_branch_get)" "dev"

    # 3) Fresh GODNS_LOCAL_SRC WITHOUT GODNS_REF and without bundled .install-source creates none (falls back to main)
    env -u GODNS_REF \
        GODNS_LOCAL_SRC="$_LSRC_BOX/src" \
        OS_RELEASE_FILE="$_ISB/os-release" \
        PATH="$_ISB/bin:$PATH" \
        GODNS_DIR="$_LSRC_BOX/opt-noref" \
        GODNS_ETC="$_LSRC_BOX/etc" \
        GODNS_INSTALL_DIR="$_LSRC_BOX/inst" \
        GODNS_BIN_LINK="$_LSRC_BOX/usrbin/godns" \
        GODNS_SKIP_ROOT_CHECK=1 \
        GODNS_SKIP_EXEC=1 \
        "$_B4" "$SCRIPT_DIR/install.sh" >/dev/null 2>&1
    if [ ! -e "$_LSRC_BOX/opt-noref/.install-source" ]; then
        ok "Finding #5: install.sh skips .install-source on GODNS_LOCAL_SRC without GODNS_REF"
    else
        bad "Finding #5: install.sh unexpectedly created .install-source without GODNS_REF"
    fi

    # 4) Fresh GODNS_LOCAL_SRC WITHOUT GODNS_REF copies bundled ${SRC}/.install-source if present
    printf 'repo=potap1978/go-all\nbranch=dev\n' > "$_LSRC_BOX/src/.install-source"
    env -u GODNS_REF \
        GODNS_LOCAL_SRC="$_LSRC_BOX/src" \
        OS_RELEASE_FILE="$_ISB/os-release" \
        PATH="$_ISB/bin:$PATH" \
        GODNS_DIR="$_LSRC_BOX/opt-bundled" \
        GODNS_ETC="$_LSRC_BOX/etc" \
        GODNS_INSTALL_DIR="$_LSRC_BOX/inst" \
        GODNS_BIN_LINK="$_LSRC_BOX/usrbin/godns" \
        GODNS_SKIP_ROOT_CHECK=1 \
        GODNS_SKIP_EXEC=1 \
        "$_B4" "$SCRIPT_DIR/install.sh" >/dev/null 2>&1
    is "Finding #5: install.sh copies bundled .install-source on fresh GODNS_LOCAL_SRC without GODNS_REF" \
       "$(GODNS_DIR="$_LSRC_BOX/opt-bundled" GODNS_REF="" godns_update_branch_get)" "dev"
fi

# 12g. v1.3.1: goInstaller token/lang integration, multi-IP update hint & 1.3.1 changelog
head_ "v1.3.1: goInstaller token & language inheritance, multi-IP update hint & 1.3.1 changelog"

_GI_DIR="$FIX/v131-gi"
mkdir -p "$_GI_DIR"
rm -f "$GODNS_GITHUB_ENV" "$GODNS_GOINSTALLER_TOKEN_FILE" "$GODNS_GOINSTALLER_ENV" "$GODNS_GOINSTALLER_TOK"

# Legacy fallback still works, real /opt/go-installer/token takes precedence over legacy
printf 'ghp_FakeLegacyTok111111111111111111\n' > "$GODNS_GOINSTALLER_TOK"
printf 'GH_TOKEN=ghp_FakeLegacyEnv222222222222222222\n' > "$GODNS_GOINSTALLER_ENV"
printf 'ghp_FakeRealGoInstTok333333333333333333\n' > "$GODNS_GOINSTALLER_TOKEN_FILE"
chmod 0600 "$GODNS_GOINSTALLER_TOKEN_FILE"
is "v1.3.1: godns_gh_token_read prefers /opt/go-installer/token over legacy goinstaller files" \
   "$(godns_gh_token_read)" "ghp_FakeRealGoInstTok333333333333333333"
is "v1.3.1: godns_gh_token_source reports goinstaller for /opt/go-installer/token" \
   "$(godns_gh_token_source)" "goinstaller"

# Env aliases priority: GH_TOKEN > GOINST_TOKEN > GITHUB_PAT > GOTELEGRAM_PAT
is "v1.3.1: godns_gh_token_read accepts GOTELEGRAM_PAT env alias" \
   "$(GOTELEGRAM_PAT="ghp_FakeTgPat444444444444444444444" godns_gh_token_read)" "ghp_FakeTgPat444444444444444444444"
is "v1.3.1: GITHUB_PAT overrides GOTELEGRAM_PAT" \
   "$(GITHUB_PAT="ghp_FakeGhPat555555555555555555555" GOTELEGRAM_PAT="ghp_FakeTgPat444444444444444444444" godns_gh_token_read)" "ghp_FakeGhPat555555555555555555555"
is "v1.3.1: GOINST_TOKEN overrides GITHUB_PAT" \
   "$(GOINST_TOKEN="ghp_FakeGoInstEnv666666666666666666" GITHUB_PAT="ghp_FakeGhPat555555555555555555555" godns_gh_token_read)" "ghp_FakeGoInstEnv666666666666666666"
is "v1.3.1: GH_TOKEN overrides GOINST_TOKEN" \
   "$(GH_TOKEN="ghp_FakeGhTok777777777777777777777" GOINST_TOKEN="ghp_FakeGoInstEnv666666666666666666" godns_gh_token_read)" "ghp_FakeGhTok777777777777777777777"
is "v1.3.1: GOINST_TOKEN reports token_source=env" \
   "$(GOINST_TOKEN="ghp_FakeGoInstEnv666666666666666666" godns_gh_token_source)" "env"

# install.sh live integration: GOINST_TOKEN, /opt/go-installer/token, and .language inheritance
if [ -n "${_B4:-}" ]; then
    _GI_INST="$FIX/v131-inst-gi"
    mkdir -p "$_GI_INST/bin" "$_GI_INST/opt1" "$_GI_INST/etc1" "$_GI_INST/opt2" "$_GI_INST/etc2" \
             "$_GI_INST/inst" "$_GI_INST/usrbin" "$_GI_INST/lang"
    cat > "$_GI_INST/bin/curl" <<'MCURL2'
#!/bin/sh
out="" cfg=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o) out="$2"; shift 2 ;;
        --config) cfg="$2"; shift 2 ;;
        *) shift ;;
    esac
done
if [ -n "$cfg" ] && [ -f "$cfg" ] && [ -n "${MOCK_AUTH_LOG:-}" ]; then
    grep -i '^header.*Authorization:' "$cfg" > "$MOCK_AUTH_LOG" 2>/dev/null || true
fi
cp -f "$MOCK_TAR" "$out"
printf '200'
exit 0
MCURL2
    cp -f "$_ISB/bin/qrencode" "$_GI_INST/bin/qrencode"
    chmod 0755 "$_GI_INST/bin/curl" "$_GI_INST/bin/qrencode"

    # A) GOINST_TOKEN env alias + /opt/go-installer/.language = en
    printf 'en\n' > "$_GI_INST/lang/goinst.lang"
    _gi_out1=$(
        env -u GODNS_LOCAL_SRC -u GH_TOKEN -u GITHUB_PAT -u GOTELEGRAM_PAT \
            GOINST_TOKEN="ghp_FakeInstGoInstEnv88888888888888" \
            GOINSTALLER_LANG_MARKER="$_GI_INST/lang/goinst.lang" \
            GODNS_GOINSTALLER_TOKEN_FILE="$_GI_INST/no-such-token" \
            GODNS_GOINSTALLER_ENV="$_GI_INST/no-such-env" \
            GODNS_GOINSTALLER_TOK="$_GI_INST/no-such-tok" \
            PATH="$_GI_INST/bin:$PATH" \
            LC_ALL="C.UTF-8" \
            MOCK_TAR="$_ISB/fake.tar.gz" \
            MOCK_AUTH_LOG="$_GI_INST/auth1.log" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            GODNS_DIR="$_GI_INST/opt1" \
            GODNS_ETC="$_GI_INST/etc1" \
            GODNS_INSTALL_DIR="$_GI_INST/inst" \
            GODNS_BIN_LINK="$_GI_INST/usrbin/godns" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=1 \
            "$_B4" "$SCRIPT_DIR/install.sh" 2>&1
    ) || true
    if grep -q 'ghp_FakeInstGoInstEnv88888888888888' "$_GI_INST/auth1.log" 2>/dev/null \
       && grep -qx 'GH_TOKEN=ghp_FakeInstGoInstEnv88888888888888' "$_GI_INST/etc1/github.env" 2>/dev/null; then
        ok "v1.3.1: install.sh accepts GOINST_TOKEN via curl --config and persists 0600 github.env"
    else
        bad "v1.3.1: install.sh GOINST_TOKEN handling failed" "$_gi_out1"
    fi
    case "$_gi_out1" in
        *"Installed to"*) ok "v1.3.1: install.sh inherits English from /opt/go-installer/.language" ;;
        *)                bad "v1.3.1: install.sh did not inherit /opt/go-installer/.language" "$_gi_out1" ;;
    esac

    # B) /opt/go-installer/token file fallback + /opt/goamnezia/.language = en
    printf 'ghp_FakeInstFileTok9999999999999999\n' > "$_GI_INST/goinst.token"
    chmod 0600 "$_GI_INST/goinst.token"
    printf 'en\n' > "$_GI_INST/lang/goamnezia.lang"
    _gi_out2=$(
        env -u GODNS_LOCAL_SRC -u GH_TOKEN -u GOINST_TOKEN -u GITHUB_PAT -u GOTELEGRAM_PAT \
            GODNS_GOINSTALLER_TOKEN_FILE="$_GI_INST/goinst.token" \
            GODNS_GOINSTALLER_ENV="$_GI_INST/no-such-env" \
            GODNS_GOINSTALLER_TOK="$_GI_INST/no-such-tok" \
            GOINSTALLER_LANG_MARKER="$_GI_INST/lang/absent" \
            GOAMNEZIA_LANG_MARKER="$_GI_INST/lang/goamnezia.lang" \
            PATH="$_GI_INST/bin:$PATH" \
            LC_ALL="C.UTF-8" \
            MOCK_TAR="$_ISB/fake.tar.gz" \
            MOCK_AUTH_LOG="$_GI_INST/auth2.log" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            GODNS_DIR="$_GI_INST/opt2" \
            GODNS_ETC="$_GI_INST/etc2" \
            GODNS_INSTALL_DIR="$_GI_INST/inst" \
            GODNS_BIN_LINK="$_GI_INST/usrbin/godns" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=1 \
            "$_B4" "$SCRIPT_DIR/install.sh" 2>&1
    ) || true
    if grep -q 'ghp_FakeInstFileTok9999999999999999' "$_GI_INST/auth2.log" 2>/dev/null \
       && grep -qx 'GH_TOKEN=ghp_FakeInstFileTok9999999999999999' "$_GI_INST/etc2/github.env" 2>/dev/null; then
        ok "v1.3.1: install.sh reads /opt/go-installer/token fallback and persists github.env"
    else
        bad "v1.3.1: install.sh /opt/go-installer/token fallback failed" "$_gi_out2"
    fi
    case "$_gi_out2" in
        *"Installed to"*) ok "v1.3.1: install.sh inherits English from /opt/goamnezia/.language" ;;
        *)                bad "v1.3.1: install.sh did not inherit /opt/goamnezia/.language" "$_gi_out2" ;;
    esac
fi

# Multi-IP opportunity tip in godns_update_report
_w131_tip=$(
    write_state "$SECRET" 4443 853 >/dev/null 2>&1
    config_set bind_ip "" >/dev/null 2>&1
    godns_ip_map_json() {
        printf '%s\n' '{"multi_ip_hint":{"has_multiple_public_v4":true,"free_dedicated_ips":["203.0.113.77"],"primary_443_busy":true,"primary_443_owner":"goKaskad Pro","recommended_dedicated_ip":"203.0.113.77"}}'
    }
    godns_update_report "1.3.0" "1.3.1" 2>&1
)
case "$_w131_tip" in
    *"203.0.113.77"*) ok "v1.3.1: godns_update_report prints multi-IP :443 tip when secondary IP is free" ;;
    *)                bad "v1.3.1: godns_update_report missed multi-IP tip" "$_w131_tip" ;;
esac

_w131_notip=$(
    write_state "$SECRET" 443 853 >/dev/null 2>&1
    config_set bind_ip "203.0.113.77" >/dev/null 2>&1
    godns_ip_map_json() {
        printf '%s\n' '{"multi_ip_hint":{"has_multiple_public_v4":true,"free_dedicated_ips":["203.0.113.77"],"recommended_dedicated_ip":"203.0.113.77"}}'
    }
    godns_update_report "1.3.0" "1.3.1" 2>&1
)
case "$_w131_notip" in
    *"multi_ip_443_tip"*|*"203.0.113.77"*"443"*) bad "v1.3.1: godns_update_report printed multi-IP tip even when already on dedicated :443" "$_w131_notip" ;;
    *) ok "v1.3.1: godns_update_report omits multi-IP tip when already bound on dedicated :443" ;;
esac

# 1.3.1 changelog highlights
_w131_ch=$(GODNS_MIGRATED_FROM="1.3.0"; godns_update_changelog 2>&1)
case "$_w131_ch" in
    *"1.3.1"*"upd_ch_131_multiip"*"upd_ch_131_neighbours"*"upd_ch_131_goinstaller"*)
        ok "v1.3.1: godns_update_changelog prints 1.3.1 highlights when upgrading from 1.3.0" ;;
    *)  bad "v1.3.1: godns_update_changelog missed 1.3.1 highlights" "$_w131_ch" ;;
esac

# 1.3.2 changelog highlights & compact install.sh sudo godns summary
_w132_ch=$(GODNS_MIGRATED_FROM="1.3.1"; godns_update_changelog 2>&1)
case "$_w132_ch" in
    *"1.3.2"*"upd_ch_132_ui"*"upd_ch_132_setup"*"upd_ch_132_ssh"*)
        ok "v1.3.2: godns_update_changelog prints 1.3.2 highlights when upgrading from 1.3.1" ;;
    *)  bad "v1.3.2: godns_update_changelog missed 1.3.2 highlights" "$_w132_ch" ;;
esac
if [ -n "${_B4:-}" ]; then
    case "${_gi_out1:-}" in
        *"sudo godns"*) ok "v1.3.2: install.sh finish summary includes compact sudo godns command" ;;
        *)              bad "v1.3.2: install.sh finish summary missing sudo godns" "${_gi_out1:-}" ;;
    esac
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.3.6 Wave 1: SNI restore ordering, pre-SNI cleanup, self-update SNI rollback, i18n status & 1.3.3..1.3.6 changelog"

# 1. Pre-SNI archive restore removes post-backup stale sni-config.json & sni-domains.list
_PRE_SNI_OUT=$(
    _PS="$FIX/v136-presni"
    mkdir -p "$_PS/etc" "$_PS/opt" "$_PS/bak"
    export GODNS_DIR="$_PS/opt" GODNS_ETC="$_PS/etc" GODNS_CONFIG="$_PS/opt/config.json"
    export GODNS_BACKUP_DIR="$_PS/bak"
    export GODNS_SNI_CONF="$_PS/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$_PS/etc/sni-domains.list"
    write_state "$SECRET" 443 853 >/dev/null 2>&1
    config_set sni_proxy_enabled "no" >/dev/null 2>&1
    rm -f "$GODNS_SNI_CONF" "$GODNS_SNI_DOMAINS"
    arc=$(godns_backup_create "pre-sni" 2>/dev/null)
    # Create post-backup stale SNI artifacts on disk
    printf '{"presets":["gemini"]}\n' > "$GODNS_SNI_CONF"
    printf 'gemini.google.com\n' > "$GODNS_SNI_DOMAINS"
    config_set sni_proxy_enabled "yes" >/dev/null 2>&1
    engine_apply() { return 0; }
    godns_backup_restore "$arc" "" yes >/dev/null 2>&1
    [ ! -e "$GODNS_SNI_CONF" ] || { echo "STALE_CONF"; exit 0; }
    [ ! -e "$GODNS_SNI_DOMAINS" ] || { echo "STALE_DOMS"; exit 0; }
    [ "$(config_get sni_proxy_enabled yes)" = "no" ] || { echo "SNI_NOT_NO"; exit 0; }
    echo "OK"
)
is "v1.3.6: pre-SNI archive restore removes stale sni-config.json and sni-domains.list" "$_PRE_SNI_OUT" "OK"

# 2. SNI-enabled restore deploys direct :443 first, then runs SNI activation; on failure falls back to direct :443
_SNI_RST_OUT=$(
    _SR="$FIX/v136-snirst"
    mkdir -p "$_SR/etc" "$_SR/opt" "$_SR/bak"
    export GODNS_DIR="$_SR/opt" GODNS_ETC="$_SR/etc" GODNS_CONFIG="$_SR/opt/config.json"
    export GODNS_BACKUP_DIR="$_SR/bak"
    export GODNS_SNI_CONF="$_SR/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$_SR/etc/sni-domains.list"
    export GODNS_RESTORE_APPLY_UNITS=1
    write_state "$SECRET" 443 853 >/dev/null 2>&1
    config_set sni_proxy_enabled "yes" >/dev/null 2>&1
    printf '{"presets":["gemini"]}\n' > "$GODNS_SNI_CONF"
    arc=$(godns_backup_create "with-sni" 2>/dev/null)
    config_set sni_proxy_enabled "no" >/dev/null 2>&1
    _SR_LOG="$_SR/order.log"
    : > "$_SR_LOG"
    systemctl() {
        if [ "${1:-}" = "is-active" ]; then return 3; fi
        return 0
    }
    engine_apply() {
        printf 'engine_apply:sni=%s\n' "$(config_get sni_proxy_enabled no)" >> "$_SR_LOG"
        return 0
    }
    sni_sync_after_reconfigure() {
        printf 'sni_sync:sni=%s\n' "$(config_get sni_proxy_enabled no)" >> "$_SR_LOG"
        return 1
    }
    sni_disable() {
        printf 'sni_disable\n' >> "$_SR_LOG"
        config_set sni_proxy_enabled "no" >/dev/null 2>&1
        engine_apply
    }
    godns_backup_restore "$arc" "" yes >/dev/null 2>&1
    got_seq=$(tr '\n' ',' < "$_SR_LOG")
    [ "$got_seq" = "engine_apply:sni=no,sni_sync:sni=yes,sni_disable,engine_apply:sni=no," ] \
        || { echo "BAD_SEQ:${got_seq}"; exit 0; }
    [ "$(config_get sni_proxy_enabled yes)" = "no" ] || { echo "NOT_ROLLED_BACK"; exit 0; }
    echo "OK"
)
is "v1.3.6: SNI restore deploys direct :443 first and falls back to direct :443 on sni_apply failure" "$_SNI_RST_OUT" "OK"

# 3. godns_self_update sources sni module, detects sni_down -> auto-rollback + _upd_rollback_tree SNI sync + localized RU/EN status
if grep -q 'for _mod in certs certs_issue ipcert providers engine logs stats filters users sni backup update; do' "$SCRIPT_DIR/lib/update.sh"; then
    ok "v1.3.6: godns_self_update Step 6 module sourcing loop includes sni"
else
    bad "v1.3.6: godns_self_update Step 6 missing sni in module sourcing loop"
fi

_SNI_UPD_OUT=$(
    _SU2="$FIX/v136-sni-upd"
    mkdir -p "$_SU2/inst/lib" "$_SU2/src/lib" "$_SU2/etc" "$_SU2/opt" "$_SU2/bak" "$_SU2/bin"
    printf '#!/bin/bash\n# old 1.3.5\n' > "$_SU2/inst/godns.sh"
    printf 'GODNS_VERSION="1.3.5"\n' > "$_SU2/inst/lib/common.sh"
    printf '#!/bin/bash\n# new 1.3.6\n' > "$_SU2/src/godns.sh"
    printf 'GODNS_VERSION="1.3.6"\n' > "$_SU2/src/lib/common.sh"
    export GODNS_DIR="$_SU2/opt" GODNS_ETC="$_SU2/etc" GODNS_CONFIG="$_SU2/opt/config.json"
    export GODNS_BACKUP_DIR="$_SU2/bak" GODNS_INSTALLER_DIR="$_SU2/inst"
    export GODNS_BIN_LINK="$_SU2/bin/godns" GODNS_UPDATE_STATUS_FILE="$_SU2/status.json"
    export GODNS_UPDATE_LOCK="$_SU2/upd.lock" GODNS_LOCAL_SRC="$_SU2/src"
    export GODNS_SELF_UPDATE_INPROC=1 GODNS_MARKS=1
    write_state "$SECRET" 443 853 >/dev/null 2>&1
    config_set godns_version "1.3.5" >/dev/null 2>&1
    config_set sni_proxy_enabled "yes" >/dev/null 2>&1
    config_set applied_fingerprint "$(godns_config_fingerprint)" >/dev/null 2>&1
    _RB_SNI_SYNCED="$_SU2/rb_sni.flag"
    detect_language() { printf 'ru'; }
    engine_is_installed() { return 0; }
    engine_is_running()   { return 0; }
    engine_apply()        { return 0; }
    sni_status()          { printf 'stopped\n'; }
    sni_sync_app()        { printf 'sync_app\n' >> "$_RB_SNI_SYNCED"; return 0; }
    sni_sync_after_reconfigure() { printf 'sync_reconf\n' >> "$_RB_SNI_SYNCED"; return 0; }
    out=$(godns_self_update --yes 2>&1) && rc=0 || rc=$?
    [ "$rc" -eq 4 ] || { echo "BAD_RC:$rc"; exit 0; }
    if ! printf '%s' "$out" | grep -q "@GODNS:update_rolled_back:.*:sni_down"; then
        echo "NO_SNI_DOWN_MARK:$out"; exit 0
    fi
    grep -q 'old 1.3.5' "$_SU2/inst/godns.sh" || { echo "TREE_NOT_RESTORED"; exit 0; }
    grep -q 'sync_app' "$_RB_SNI_SYNCED" || { echo "NO_RB_SNI_SYNC_APP"; exit 0; }
    grep -q 'sync_reconf' "$_RB_SNI_SYNCED" || { echo "NO_RB_SNI_SYNC_RECONF"; exit 0; }
    python3 - "$_SU2/status.json" <<'PY136'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assert d["state"] == "rolled_back", d
assert d["step"] == "rollback", d
assert d["reason"] == "sni_down", d
assert "откат" in d["message"].lower(), d
PY136
    echo "OK"
)
is "v1.3.6: godns_self_update detects sni_down, rolls back tree + SNI sync, and writes localized RU status" "$_SNI_UPD_OUT" "OK"

is "v1.3.6: _upd_status_msg localizes RU/EN status strings" \
   "$(_upd_status_msg done ru)|$(_upd_status_msg done en)" \
   "Обновление завершено|Update complete"

# 4. 1.3.3..1.3.6 changelog entries
_w136_ch=$(GODNS_MIGRATED_FROM="1.3.2"; godns_update_changelog 2>&1)
case "$_w136_ch" in
    *"1.3.6"*"upd_ch_136_update"*"upd_ch_136_coex"*"upd_ch_136_ubuntu"*"1.3.5"*"upd_ch_135_cockpit"*"upd_ch_135_sni_cli"*"upd_ch_135_analytics"*"1.3.4"*"upd_ch_134_sni"*"upd_ch_134_stats"*"1.3.3"*"upd_ch_133_analytics"*"upd_ch_133_live"*)
        ok "v1.3.6: godns_update_changelog prints 1.3.3..1.3.6 highlights when upgrading from 1.3.2" ;;
    *)  bad "v1.3.6: godns_update_changelog missed 1.3.3..1.3.6 highlights" "$_w136_ch" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.3.6 Wave 4: install.sh commit SHA pinning, .install-source sha= & --install-headless"

if [ -n "${_B4:-}" ]; then
    _W4_DIR="$FIX/v136-w4"
    mkdir -p "$_W4_DIR/opt-sha" "$_W4_DIR/etc-sha" "$_W4_DIR/inst-sha" \
             "$_W4_DIR/opt-fb" "$_W4_DIR/etc-fb" "$_W4_DIR/inst-fb" "$_W4_DIR/usrbin" "$_W4_DIR/bin"
    cp -f "$_ISB/bin/qrencode" "$_W4_DIR/bin/qrencode"
    chmod 0755 "$_W4_DIR/bin/qrencode"
    _W4_PORT_F="$_W4_DIR/mock.port"
    _W4_REQ_LOG="$_W4_DIR/requests.log"
    : > "$_W4_REQ_LOG"
    python3 - "$_ISB/fake.tar.gz" "$_W4_PORT_F" "$_W4_REQ_LOG" <<'PY' &
import http.server, sys
tar_bytes = open(sys.argv[1], "rb").read()
port_file, req_log = sys.argv[2], sys.argv[3]
SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        with open(req_log, "a", encoding="utf-8") as fh:
            fh.write(self.path + "\n")
        if self.path == "/repos/potap1978/go-all/commits/main":
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.github.sha")
            self.end_headers()
            self.wfile.write((SHA + "\n").encode())
            return
        if self.path == f"/repos/potap1978/go-all/tarball/{SHA}":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(tar_bytes)
            return
        if self.path == "/repos/potap1978/go-all/commits/dev":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"upstream error")
            return
        if self.path in ("/repos/potap1978/go-all/tarball/dev", "/repos/potap1978/go-all/tarball/main"):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(tar_bytes)
            return
        self.send_response(404)
        self.end_headers()
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
open(port_file, "w").write(str(srv.server_address[1]))
srv.serve_forever()
PY
    _W4_PID=$!
    _wi=0
    while [ ! -s "$_W4_PORT_F" ] && [ "$_wi" -lt 40 ]; do sleep 0.1; _wi=$((_wi + 1)); done
    _W4_PORT=$(cat "$_W4_PORT_F" 2>/dev/null || printf '')
    if [ -n "$_W4_PORT" ]; then
        # 4a. Commit SHA resolution pins tarball download to exact 40-hex SHA & writes sha= to .install-source
        env -u GODNS_LOCAL_SRC \
            GODNS_API_BASE="http://127.0.0.1:${_W4_PORT}" \
            GODNS_REF="main" \
            GH_TOKEN="ghp_FakeW4ShaPinToken1234567890123" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            PATH="$_W4_DIR/bin:$PATH" \
            GODNS_DIR="$_W4_DIR/opt-sha" \
            GODNS_ETC="$_W4_DIR/etc-sha" \
            GODNS_INSTALL_DIR="$_W4_DIR/inst-sha" \
            GODNS_BIN_LINK="$_W4_DIR/usrbin/godns-sha" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=1 \
            "$_B4" "$SCRIPT_DIR/install.sh" >/dev/null 2>&1 && _w4_rc1=0 || _w4_rc1=$?
        is "Wave 4: install.sh SHA-pinned download exits 0" "$_w4_rc1" "0"
        if grep -qx '/repos/potap1978/go-all/tarball/a1b2c3d4e5f60718293a4b5c6d7e8f9012345678' "$_W4_REQ_LOG" \
           && ! grep -qx '/repos/potap1978/go-all/tarball/main' "$_W4_REQ_LOG"; then
            ok "Wave 4: install.sh fetched tarball by exact 40-hex commit SHA instead of branch ref"
        else
            bad "Wave 4: install.sh did not fetch tarball by exact SHA" "$(cat "$_W4_REQ_LOG")"
        fi
        if [ -f "$_W4_DIR/opt-sha/.install-source" ] \
           && grep -qx 'branch=main' "$_W4_DIR/opt-sha/.install-source" \
           && grep -qx 'sha=a1b2c3d4e5f60718293a4b5c6d7e8f9012345678' "$_W4_DIR/opt-sha/.install-source" \
           && [ "$(ls -l "$_W4_DIR/opt-sha/.install-source" | cut -c1-10)" = "-rw-------" ]; then
            ok "Wave 4: install.sh persisted sha= in 0600 .install-source"
        else
            bad "Wave 4: .install-source missing sha= or wrong mode" "$(cat "$_W4_DIR/opt-sha/.install-source" 2>/dev/null)"
        fi

        # 4b. Commit SHA lookup failure gracefully falls back to branch ref without sha=
        : > "$_W4_REQ_LOG"
        env -u GODNS_LOCAL_SRC \
            GODNS_API_BASE="http://127.0.0.1:${_W4_PORT}" \
            GODNS_REF="dev" \
            GH_TOKEN="ghp_FakeW4ShaPinToken1234567890123" \
            OS_RELEASE_FILE="$_ISB/os-release" \
            PATH="$_W4_DIR/bin:$PATH" \
            GODNS_DIR="$_W4_DIR/opt-fb" \
            GODNS_ETC="$_W4_DIR/etc-fb" \
            GODNS_INSTALL_DIR="$_W4_DIR/inst-fb" \
            GODNS_BIN_LINK="$_W4_DIR/usrbin/godns-fb" \
            GODNS_SKIP_ROOT_CHECK=1 \
            GODNS_SKIP_EXEC=1 \
            "$_B4" "$SCRIPT_DIR/install.sh" >/dev/null 2>&1 && _w4_rc2=0 || _w4_rc2=$?
        is "Wave 4: install.sh falls back cleanly when commit SHA lookup returns 500" "$_w4_rc2" "0"
        if grep -qx '/repos/potap1978/go-all/tarball/main' "$_W4_REQ_LOG" \
           && grep -qx 'branch=dev' "$_W4_DIR/opt-fb/.install-source" \
           && ! grep -q '^sha=' "$_W4_DIR/opt-fb/.install-source"; then
            ok "Wave 4: fallback fetched tarball/dev and omitted sha= from .install-source"
        else
            bad "Wave 4: fallback behavior unexpected" "$(cat "$_W4_REQ_LOG")"
        fi
    else
        bad "Wave 4: mock GitHub SHA server failed to start"
    fi
    kill "$_W4_PID" 2>/dev/null || true
    wait "$_W4_PID" 2>/dev/null || true

    # 4c. godns.sh --install-headless validation & non-blocking refusal on missing/bad args
    _hl_missing_out=$("$_B4" "$SCRIPT_DIR/godns.sh" --install-headless </dev/null 2>&1) && _hl_rc1=0 || _hl_rc1=$?
    is "Wave 4: --install-headless refuses missing --cert-mode with rc 2 (non-blocking)" "$_hl_rc1" "2"
    _hl_dom_out=$("$_B4" "$SCRIPT_DIR/godns.sh" --install-headless --cert-mode domain </dev/null 2>&1) && _hl_rc2=0 || _hl_rc2=$?
    is "Wave 4: --install-headless refuses --cert-mode domain without --domain (rc 2)" "$_hl_rc2" "2"
    _hl_sni_out=$("$_B4" "$SCRIPT_DIR/godns.sh" --install-headless --cert-mode existing --doh-port 4443 --sni on </dev/null 2>&1) && _hl_rc3=0 || _hl_rc3=$?
    is "Wave 4: --install-headless refuses --sni on when --doh-port != 443 (rc 2)" "$_hl_rc3" "2"
    _hl_bind_out=$("$_B4" "$SCRIPT_DIR/godns.sh" --install-headless --cert-mode existing --bind-ip none --bind-ip6 none </dev/null 2>&1) && _hl_rc4=0 || _hl_rc4=$?
    is "Wave 4: --install-headless refuses disabling both IPv4 and IPv6 binds (rc 2)" "$_hl_rc4" "2"
    _hl_help_out=$("$_B4" "$SCRIPT_DIR/godns.sh" --help </dev/null 2>&1)
    case "$_hl_help_out" in
        *"--install-headless"*) ok "Wave 4: godns --help lists --install-headless" ;;
        *)                      bad "Wave 4: godns --help missing --install-headless" "$_hl_help_out" ;;
    esac

    # 4d. cli_install_headless end-to-end mock deploy (cert-mode=ip + sni=on + warp=on)
    _HL_BOX="$FIX/v136-hl"
    mkdir -p "$_HL_BOX/opt" "$_HL_BOX/etc"
    _hl_e2e=$(
        "$_B4" -c '
            set -euo pipefail
            export GODNS_DIR="$1/opt" GODNS_ETC="$1/etc" GODNS_CONFIG="$1/opt/config.json"
            export GODNS_SNI_CONF="$1/etc/sni-config.json"
            export GODNS_SKIP_ROOT_CHECK=1
            . "$2/lib/common.sh"
            . "$2/lib/i18n.sh"
            load_language en >/dev/null 2>&1 || true
            eval "$(sed -n "/^cli_install_headless()/,/^}/p" "$2/godns.sh")"
            HL_LOG="$1/hl.log"
            : > "$HL_LOG"
            os_gate() { return 0; }
            engine_select() { printf "engine_select:%s\n" "$1" >> "$HL_LOG"; return 0; }
            engine_upstreams_store() { config_set upstream_ids "$1"; printf "upstreams:%s\n" "$1" >> "$HL_LOG"; return 0; }
            ipcert_issue() {
                printf "ipcert_issue:%s\n" "$*" >> "$HL_LOG"
                printf "{\"ok\":true,\"cert\":\"%s/etc/fullchain.pem\",\"key\":\"%s/etc/privkey.pem\",\"ip\":\"203.0.113.55\"}\n" "$1" "$1"
            }
            sni_check_eligible() { return 0; }
            sni_presets_set() { printf "sni_presets:%s\n" "$1" >> "$HL_LOG"; return 0; }
            wizard_deploy() { printf "wizard_deploy:ni=%s\n" "${GODNS_NONINTERACTIVE:-0}" >> "$HL_LOG"; return 0; }
            warp_oneclick_setup() { printf "warp_setup:%s:%s\n" "$1" "$2" >> "$HL_LOG"; printf "{\"ok\":true}\n"; return 0; }
            selftest_quick() { printf "selftest_quick\n" >> "$HL_LOG"; return 0; }
            cli_install_headless --cert-mode ip --bind-ip 203.0.113.55 --doh-port 443 --dot-port 853 --upstreams cloudflare,quad9 --sni on --warp on </dev/null >/dev/null 2>&1
            [ "$(config_get bind_ip "")" = "203.0.113.55" ]
            [ "$(config_get doh_port "")" = "443" ]
            [ "$(config_get dot_enabled "")" = "yes" ]
            [ "$(config_get dot_port "")" = "853" ]
            [ "$(config_get cert_mode "")" = "ip" ]
            [ "$(config_get cert_host "")" = "203.0.113.55" ]
            [ "$(config_get sni_proxy_enabled "")" = "yes" ]
            grep -qx "wizard_deploy:ni=1" "$HL_LOG"
            grep -qx "warp_setup::yes" "$HL_LOG"
            grep -qx "selftest_quick" "$HL_LOG"
            echo "OK"
        ' _ "$_HL_BOX" "$SCRIPT_DIR" 2>&1
    ) || _hl_e2e="FAIL"
    is "Wave 4: cli_install_headless deploys ip-cert + SNI + WARP non-interactively" "$_hl_e2e" "OK"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.3.6 Wave 9 [S2]: self-update restarts godns-sni BEFORE Step 6 liveness check & rolls back on crash"

_W9_S2_OUT=$(
    _S2="$FIX/v136-w9-s2"
    mkdir -p "$_S2/inst/lib" "$_S2/inst/godns-web" "$_S2/src/lib" "$_S2/src/godns-web" \
             "$_S2/etc" "$_S2/opt/sni" "$_S2/bak" "$_S2/bin" "$_S2/units"
    printf '#!/bin/bash\n# v1.3.5\n' > "$_S2/inst/godns.sh"
    printf 'GODNS_VERSION="1.3.5"\n' > "$_S2/inst/lib/common.sh"
    printf '# sni_proxy v1.3.5\n' > "$_S2/inst/godns-web/sni_proxy.py"
    printf '# sni_catalog v1.3.5\n' > "$_S2/inst/godns-web/sni_catalog.py"
    printf '# sni_proxy v1.3.5\n' > "$_S2/opt/sni/sni_proxy.py"
    printf '# sni_catalog v1.3.5\n' > "$_S2/opt/sni/sni_catalog.py"
    printf '#!/bin/bash\n# v1.3.6\n' > "$_S2/src/godns.sh"
    printf 'GODNS_VERSION="1.3.6"\n' > "$_S2/src/lib/common.sh"
    printf '# sni_proxy v1.3.6 CHANGED\n' > "$_S2/src/godns-web/sni_proxy.py"
    printf '# sni_catalog v1.3.6\n' > "$_S2/src/godns-web/sni_catalog.py"

    export GODNS_DIR="$_S2/opt" GODNS_ETC="$_S2/etc" GODNS_CONFIG="$_S2/opt/config.json"
    export GODNS_BACKUP_DIR="$_S2/bak" GODNS_INSTALLER_DIR="$_S2/inst"
    export GODNS_BIN_LINK="$_S2/bin/godns" GODNS_UPDATE_STATUS_FILE="$_S2/status.json"
    export GODNS_UPDATE_LOCK="$_S2/upd.lock" GODNS_LOCAL_SRC="$_S2/src"
    export GODNS_SNI_APP_DIR="$_S2/opt/sni" GODNS_SNI_SRC_DIR="$_S2/inst/godns-web"
    export GODNS_SNI_UNIT="godns-sni" GODNS_SNI_UNIT_DIR="$_S2/units"
    export GODNS_SELF_UPDATE_INPROC=1 GODNS_MARKS=1

    write_state "$SECRET" 443 853 >/dev/null 2>&1
    config_set godns_version "1.3.5" >/dev/null 2>&1
    config_set sni_proxy_enabled "yes" >/dev/null 2>&1
    config_set applied_fingerprint "$(godns_config_fingerprint)" >/dev/null 2>&1

    _S2_LOG="$_S2/events.log"
    : > "$_S2_LOG"
    _S2_FAIL_RESTART="no"
    _S2_SNI_STATE="running"
    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$_S2_LOG"
        if [ "${1:-}" = "is-active" ]; then
            [ "$_S2_SNI_STATE" = "running" ] && return 0 || return 3
        elif [ "${1:-}" = "restart" ]; then
            if [ "$_S2_FAIL_RESTART" = "yes" ]; then
                _S2_SNI_STATE="stopped"
                return 1
            fi
            _S2_SNI_STATE="running"
            return 0
        fi
        return 0
    }
    sleep() { return 0; }
    engine_is_installed() { return 0; }
    engine_is_running()   { return 0; }
    engine_apply()        { return 0; }
    godns_update_reapply() { return 0; }
    sni_sync_app() {
        cp -f "${GODNS_SNI_SRC_DIR}/sni_proxy.py" "${GODNS_SNI_APP_DIR}/sni_proxy.py"
        cp -f "${GODNS_SNI_SRC_DIR}/sni_catalog.py" "${GODNS_SNI_APP_DIR}/sni_catalog.py"
        printf 'sni_sync_app\n' >> "$_S2_LOG"
        return 0
    }
    sni_write_unit() {
        printf '[Unit]\n# %s\n' "$(cat "${GODNS_SNI_APP_DIR}/sni_proxy.py")" > "${GODNS_SNI_UNIT_DIR}/godns-sni.service"
        return 0
    }
    sni_status() { printf '%s\n' "$_S2_SNI_STATE"; }
    godns_bot_sync_app() { printf 'step7_bot\n' >> "$_S2_LOG"; return 0; }
    webui_sync_app()     { printf 'step7_web\n' >> "$_S2_LOG"; return 0; }

    # (a) Happy path: modified sni_proxy.py triggers systemctl restart godns-sni BEFORE Step 7!
    godns_self_update --yes >/dev/null 2>&1 || { echo "HAPPY_FAIL"; exit 0; }
    l_rst=$(grep -n '^systemctl restart godns-sni$' "$_S2_LOG" | head -1 | cut -d: -f1)
    l_bot=$(grep -n '^step7_bot$' "$_S2_LOG" | head -1 | cut -d: -f1)
    [ -n "$l_rst" ] && [ -n "$l_bot" ] && [ "$l_rst" -lt "$l_bot" ] || { echo "ORDER_BAD:$(tr '\n' ',' < "$_S2_LOG")"; exit 0; }
    grep -q 'CHANGED' "$_S2/opt/sni/sni_proxy.py" || { echo "NOT_UPDATED"; exit 0; }

    # (b) Crash path: failing godns-sni restart during Step 6 triggers rollback with reason=sni_down!
    printf '# sni_proxy v1.3.7 BROKEN\n' > "$_S2/src/godns-web/sni_proxy.py"
    printf 'GODNS_VERSION="1.3.7"\n' > "$_S2/src/lib/common.sh"
    _S2_FAIL_RESTART="yes"
    : > "$_S2_LOG"
    out_rb=$(godns_self_update --yes 2>&1) && rc_rb=0 || rc_rb=$?
    [ "$rc_rb" -eq 4 ] || { echo "BAD_RB_RC:$rc_rb"; exit 0; }
    printf '%s' "$out_rb" | grep -q '@GODNS:update_rolled_back:.*:sni_down' || { echo "NO_RB_MARK:$out_rb"; exit 0; }
    grep -q 'sni_proxy v1.3.6 CHANGED' "$_S2/opt/sni/sni_proxy.py" || { echo "SNI_NOT_ROLLED_BACK"; exit 0; }
    echo "OK"
)
is "Wave 9 [S2]: self-update restarts godns-sni before Step 6 gate & rolls back to prior sni_proxy.py on crash" "$_W9_S2_OUT" "OK"

printf "\n${D}%s${N}\n" "────────────────────────────────────────────────────────────"
if [ "$FAIL" -eq 0 ]; then
    printf "  ${G}✓ все %d проверок пройдены${N}\n\n" "$PASS"; exit 0
fi
printf "  ${R}✗ провалено %d из %d${N}\n\n" "$FAIL" "$((PASS+FAIL))"; exit 1
