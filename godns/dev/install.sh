#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# Установщик-загрузчик. Продукт лежит в публичном монорепозитории
# potap1978/go-all (подкаталог godns/dev), поэтому исходники тянутся через
# api.github.com/…/tarball анонимно; GH_TOKEN нужен только для форка.
#
#   bash install.sh                                 # из репозитория
#   GODNS_LOCAL_SRC=/путь bash install.sh          # из принесённого дерева
#
# Ветка — GODNS_REF (по умолчанию main).
# Умолчание обязано совпадать с README.md (проверяется test_structure.sh).
#
# Что делает: проверяет ОС и root, тянет исходники, кладёт в /opt/godns-installer,
# ставит обёртку /usr/local/bin/godns и запускает мастер.

set -euo pipefail

# B+ монорепо: potap1978/go-all, код dev-ветки — в подкаталоге godns/dev.
REPO_OWNER="${GODNS_REPO_OWNER:-potap1978}"
REPO_NAME="${GODNS_REPO_NAME:-go-all}"
SUBDIR="godns/dev"
TARBALL_REF="main"
REPO_REF="${GODNS_REF:-main}"
INSTALL_DIR="${GODNS_INSTALL_DIR:-/opt/godns-installer}"
OS_RELEASE_FILE="${OS_RELEASE_FILE:-/etc/os-release}"
GODNS_BIN_LINK="${GODNS_BIN_LINK:-/usr/local/bin/godns}"
GODNS_SKIP_ROOT_CHECK="${GODNS_SKIP_ROOT_CHECK:-0}"
GODNS_SKIP_EXEC="${GODNS_SKIP_EXEC:-0}"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; DIM='\033[2m'; BOLD='\033[1m'; NC='\033[0m'

# ── Язык установщика ────────────────────────────────────────────────────
# Установщик работает ДО того, как оператор выберет язык в меню, поэтому
# таблицы строк проекта здесь нет — она лежит в дереве, которого ещё нет.
# Свою маленькую таблицу держим прямо тут: файл запускают через curl, и
# ничего рядом с ним может не оказаться вовсе.
#
# Язык выбираем в том же порядке, что и сама программа, плюс локаль
# системы — единственный внятный сигнал на чистой машине:
#   1) маркер goDNS (значит, это обновление и выбор уже сделан);
#   2) маркер соседа (тот же оператор, тот же язык);
#   3) LC_ALL / LANG начинается с ru;
#   4) русский — язык проекта по умолчанию.
_pick_lang() {
    local f="" code=""
    for f in \
        "${GODNS_DIR:-/opt/godns}/.language" \
        "${GOINSTALLER_LANG_MARKER:-/opt/go-installer/.language}" \
        "${GOVLESS_LANG_MARKER:-/opt/govless/.language}" \
        "${GOTELEGRAM_LANG_MARKER:-/opt/gotelegram/.language}" \
        "${GOAMNEZIA_LANG_MARKER:-/opt/goamnezia/.language}" \
        "${GOKASKAD_LANG_MARKER:-/opt/kaskad/.language}"; do
        if [ -r "$f" ]; then
            code=$(tr -d '[:space:]' < "$f" 2>/dev/null | cut -c1-2) || code=""
            case "$code" in
                en) printf 'en'; return 0 ;;
                ru) printf 'ru'; return 0 ;;
            esac
        fi
    done
    case "${LC_ALL:-${LANG:-}}" in
        ru*|RU*) printf 'ru'; return 0 ;;
    esac
    case "${LC_ALL:-${LANG:-}}" in
        en*|EN*) printf 'en'; return 0 ;;
    esac
    printf 'ru'
}
LANG_CODE="$(_pick_lang)"

# bi <русский> <english> — двуязычный выбор.
# Имя НЕ `t`: так называется обращение к таблице строк во всём остальном
# проекте, и проверка check-str-usage принимала первый аргумент за ключ.
# Одно имя должно значить одно.
bi() { if [ "$LANG_CODE" = "en" ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }

say()  { echo -e "  ${CYAN}ℹ${NC}  $*" >&2; }
ok()   { echo -e "  ${GREEN}✓${NC}  $*" >&2; }
warn() { echo -e "  ${YELLOW}!${NC}  $*" >&2; }
die()  { echo -e "  ${RED}✗${NC}  $*" >&2; exit 1; }

echo ""
echo -e "  ${CYAN}${BOLD}goDNS Pro${NC} ${DIM}$(bi "— шифрованный DoH/DoT-резолвер" "— encrypted DoH/DoT resolver")${NC}"
echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"

# ── root ────────────────────────────────────────────────────────────────
if [ "$GODNS_SKIP_ROOT_CHECK" != "1" ]; then
    [ "$(id -u)" -eq 0 ] || die "$(bi "Запустите от root: sudo bash …" "Run as root: sudo bash …")"
fi

# ── bash 4.0+ ───────────────────────────────────────────────────────────
if [ -z "${BASH_VERSINFO:-}" ] || [ "${BASH_VERSINFO[0]}" -lt 4 ]; then
    die "$(bi "Нужен bash 4.0+ (найден ${BASH_VERSION:-неизвестно})" "bash 4.0+ is required (found ${BASH_VERSION:-unknown})")"
fi

# ── ОС: проверяем ДО того, как что-либо поставлено ──────────────────────
# /etc/os-release не source-им: файл управляем извне и затрёт наши переменные.
osr() {
    local v
    v=$(sed -n -E "s/^[[:space:]]*$1=(.*)\$/\1/p" "$OS_RELEASE_FILE" 2>/dev/null) || v=""
    v="${v%%$'\n'*}"
    v="${v%\"}"; v="${v#\"}"; printf '%s' "$v"
}
OS_ID="$(osr ID)"; OS_VER="$(osr VERSION_ID)"; OS_PRETTY="$(osr PRETTY_NAME)"
OS_LIKE="$(osr ID_LIKE)"

if [ "$OS_ID" != "ubuntu" ]; then
    case " $OS_LIKE " in
        *" ubuntu "*) die "$(bi "Это производная Ubuntu (ID=${OS_ID}), а не Ubuntu. Нужна оригинальная Ubuntu LTS." "This is an Ubuntu derivative (ID=${OS_ID}), not Ubuntu. Original Ubuntu LTS is required.")" ;;
        *) die "$(bi "Неподдерживаемая система: ${OS_PRETTY:-ID=$OS_ID}. Нужна Ubuntu 22.04 / 24.04 / 26.04." "Unsupported system: ${OS_PRETTY:-ID=$OS_ID}. Ubuntu 22.04 / 24.04 / 26.04 is required.")" ;;
    esac
fi
_maj="${OS_VER%%.*}"; _min="${OS_VER#*.}"; _min="${_min%%.*}"
case "${_maj}${_min}" in ''|*[!0-9]*) die "$(bi "Некорректный VERSION_ID='${OS_VER}'" "Malformed VERSION_ID='${OS_VER}'")" ;; esac
if [ "$((10#$_maj))" -lt 22 ]; then
    die "$(bi "${OS_PRETTY} слишком старая. Нужна Ubuntu 22.04 LTS или новее." "${OS_PRETTY} is too old. Ubuntu 22.04 LTS or newer is required.")"
fi
case "$OS_VER" in
    22.04|24.04|26.04) ok "$(bi "Система: ${OS_PRETTY}" "System: ${OS_PRETTY}")" ;;
    *) warn "$(bi "Система: ${OS_PRETTY} — новее протестированных 22.04/24.04/26.04, продолжаю." "System: ${OS_PRETTY} — newer than the tested 22.04/24.04/26.04, continuing.")" ;;
esac

# ── зависимости загрузчика ──────────────────────────────────────────────
need_pkgs=()
command -v curl     >/dev/null 2>&1 || need_pkgs+=(curl)
command -v tar      >/dev/null 2>&1 || need_pkgs+=(tar)
command -v python3  >/dev/null 2>&1 || need_pkgs+=(python3)
command -v openssl  >/dev/null 2>&1 || need_pkgs+=(openssl)
command -v qrencode >/dev/null 2>&1 || need_pkgs+=(qrencode)
if [ ${#need_pkgs[@]} -gt 0 ]; then
    say "$(bi "Ставлю: ${need_pkgs[*]}" "Installing: ${need_pkgs[*]}")"
    # unattended-upgrades стоит на каждом облачном образе и держит dpkg-lock
    # в первые минуты жизни VPS. Ждём его, а не воюем с ним.
    if command -v cloud-init >/dev/null 2>&1; then
        timeout 300 cloud-init status --wait >/dev/null 2>&1 || true
    fi
    DEBIAN_FRONTEND=noninteractive apt-get -y -o DPkg::Lock::Timeout=600 update >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive apt-get -y -o DPkg::Lock::Timeout=600 \
        install --no-install-recommends "${need_pkgs[@]}" >/dev/null 2>&1 \
        || die "$(bi "Не удалось поставить: ${need_pkgs[*]}" "Could not install: ${need_pkgs[*]}")"
fi

# ── скачивание ──────────────────────────────────────────────────────────
# Токен читается из окружения (GH_TOKEN, GOINST_TOKEN, GITHUB_PAT, GOTELEGRAM_PAT)
# либо из файла (/etc/godns/github.env, /opt/go-installer/token, legacy-файлов
# goInstaller) построчно — никогда через source и никогда в argv curl.
_clean_gh_token() {
    local s="${1:-}"
    s=$(printf '%s' "$s" | tr -d '\r')
    s="${s#"${s%%[![:space:]]*}"}"
    s="${s%"${s##*[![:space:]]}"}"
    case "$s" in
        \"*\") s="${s#\"}"; s="${s%\"}" ;;
        \'*\') s="${s#\'}"; s="${s%\'}" ;;
        *)     s="${s%%#*}" ;;
    esac
    s="${s#"${s%%[![:space:]]*}"}"
    s="${s%"${s##*[![:space:]]}"}"
    [ -n "$s" ] || return 1
    [ "${#s}" -le 256 ] || return 1
    case "$s" in
        *[[:space:]]*|*[[:cntrl:]]*) return 1 ;;
    esac
    printf '%s' "$s"
    return 0
}

_read_gh_token_file() {
    local file="${1:-}" line="" k="" v="" cleaned=""
    [ -r "$file" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        line=$(printf '%s' "$line" | tr -d '\r')
        line="${line#"${line%%[![:space:]]*}"}"
        case "$line" in ''|'#'*) continue ;; esac
        case "$line" in export\ *) line="${line#export }"; line="${line#"${line%%[![:space:]]*}"}" ;; esac
        case "$line" in
            *=*)
                k="${line%%=*}"
                v="${line#*=}"
                case "$k" in
                    GH_TOKEN|GITHUB_TOKEN|GOINST_TOKEN|GITHUB_PAT|GOTELEGRAM_PAT)
                        if cleaned=$(_clean_gh_token "$v"); then
                            printf '%s' "$cleaned"
                            return 0
                        fi
                        ;;
                esac
                ;;
            *)
                if cleaned=$(_clean_gh_token "$line"); then
                    printf '%s' "$cleaned"
                    return 0
                fi
                ;;
        esac
    done < "$file"
    return 1
}

_pick_gh_token() {
    local cand="" tok="" f=""
    for cand in "${GH_TOKEN:-}" "${GOINST_TOKEN:-}" "${GITHUB_PAT:-}" "${GOTELEGRAM_PAT:-}"; do
        if [ -n "$cand" ] && tok=$(_clean_gh_token "$cand"); then
            printf '%s' "$tok"
            return 0
        fi
    done
    for f in \
        "${GODNS_GITHUB_ENV:-${GODNS_ETC:-/etc/godns}/github.env}" \
        "${GODNS_GOINSTALLER_TOKEN_FILE:-/opt/go-installer/token}" \
        "${GODNS_GOINSTALLER_ENV:-/etc/goinstaller/github.env}" \
        "${GODNS_GOINSTALLER_TOK:-/opt/goinstaller/.gh_token}"; do
        if tok=$(_read_gh_token_file "$f"); then
            printf '%s' "$tok"
            return 0
        fi
    done
    return 1
}

INSTALL_GH_TOKEN="$(_pick_gh_token 2>/dev/null || true)"
TARBALL="https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}/tarball/${TARBALL_REF}"
TARBALL="https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}/tarball/${REPO_REF}"
API_BASE="${GODNS_API_BASE:-https://api.github.com}"
API_BASE="${API_BASE%/}"
RESOLVED_SHA=""
TARBALL="${API_BASE}/repos/${REPO_OWNER}/${REPO_NAME}/tarball/${TARBALL_REF}"
TMP="$(mktemp -d /tmp/godns-dl.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

CURL_CFG="${TMP}/curl.cfg"
# umask — в подоболочке. Голый `umask 077` тут не возвращался, и его
# наследовало ВСЁ, что установщик создаёт дальше: каталог программы
# выходил 0700, а /usr/local/bin/godns — 0700 на чистой машине и 0755
# там, где файл уже лежал. Режим установки не должен зависеть от того,
# ставили ли раньше.
(
umask 077
{
    echo 'silent'
    echo 'show-error'
    echo 'location'
    echo 'fail'
    echo 'connect-timeout = 15'
    echo 'max-time = 180'
    if [ -n "${INSTALL_GH_TOKEN:-}" ]; then
        printf 'header = "Authorization: Bearer %s"\n' "$INSTALL_GH_TOKEN"
    fi
} > "$CURL_CFG"
)
chmod 600 "$CURL_CFG"

# Установка из локального дерева или архива: GODNS_LOCAL_SRC=/путь.
# Нужна там, где до GitHub не дотянуться, — офлайн-сервер, своя копия,
# проверка правки до публикации. Без неё единственный способ поставить
# приватный репозиторий — принести на сервер токен, а токен на сервере
# живёт дольше, чем задача, ради которой его принесли.
mkdir -p "$TMP/x"
if [ -n "${GODNS_LOCAL_SRC:-}" ]; then
    rm -f "$CURL_CFG"
    if [ -d "$GODNS_LOCAL_SRC" ]; then
        say "$(bi "Ставлю из локального каталога ${GODNS_LOCAL_SRC}…" "Installing from the local directory ${GODNS_LOCAL_SRC}…")"
        [ -f "${GODNS_LOCAL_SRC}/godns.sh" ] || die "$(bi "В каталоге нет godns.sh." "No godns.sh in the directory.")"
        mkdir -p "$TMP/x/godns-local"
        # --no-same-owner: каталог может быть принесён откуда угодно, а
        # разворачиваем мы его от root.
        ( cd "$GODNS_LOCAL_SRC" && tar cf - . ) \
            | tar xf - -C "$TMP/x/godns-local" --no-same-owner --no-same-permissions \
            || die "$(bi "Локальный каталог не скопировался." "The local directory could not be copied.")"
    elif [ -f "$GODNS_LOCAL_SRC" ]; then
        say "$(bi "Ставлю из локального архива ${GODNS_LOCAL_SRC}…" "Installing from the local archive ${GODNS_LOCAL_SRC}…")"
        tar xzf "$GODNS_LOCAL_SRC" -C "$TMP/x" --no-same-owner --no-same-permissions \
            || die "$(bi "Локальный архив не распаковался." "The local archive could not be unpacked.")"
        # Архив может быть как с корневым каталогом, так и без него.
        if [ -f "$TMP/x/godns.sh" ]; then
            mkdir -p "$TMP/x/godns-local"
            find "$TMP/x" -maxdepth 1 -mindepth 1 ! -name godns-local \
                -exec mv {} "$TMP/x/godns-local/" \; 2>/dev/null || true
        fi
    else
        die "$(bi "GODNS_LOCAL_SRC=${GODNS_LOCAL_SRC} — нет такого каталога или файла." "GODNS_LOCAL_SRC=${GODNS_LOCAL_SRC} — no such directory or file.")"
    fi
else
# Resolve exact 40-hex commit SHA to bypass GitHub branch-ref caching; fall back
# gracefully to REPO_REF if the commit lookup fails or returns a non-SHA body.
SHA_CFG="${TMP}/curl-sha.cfg"
SHA_OUT="${TMP}/commit.sha"
(
umask 077
{
    echo 'silent'
    echo 'location'
    echo 'fail'
    echo 'connect-timeout = 10'
    echo 'max-time = 15'
    echo 'header = "Accept: application/vnd.github.sha"'
    echo 'header = "User-Agent: goDNS-Pro"'
    if [ -n "${INSTALL_GH_TOKEN:-}" ]; then
        printf 'header = "Authorization: Bearer %s"\n' "$INSTALL_GH_TOKEN"
    fi
} > "$SHA_CFG"
)
chmod 600 "$SHA_CFG"
if curl --config "$SHA_CFG" -o "$SHA_OUT" "${API_BASE}/repos/${REPO_OWNER}/${REPO_NAME}/commits/${REPO_REF}" 2>/dev/null; then
    _cand_sha=""
    _cand_sha=$(python3 - "$SHA_OUT" <<'PY' 2>/dev/null
import json, re, sys
try:
    raw = open(sys.argv[1], "rb").read(65536).decode("utf-8", "ignore").strip()
except OSError:
    sys.exit(1)
if re.fullmatch(r"[0-9a-f]{40}", raw):
    print(raw)
    sys.exit(0)
try:
    obj = json.loads(raw)
    sha = str(obj.get("sha") or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{40}", sha):
        print(sha)
        sys.exit(0)
except Exception:
    pass
sys.exit(1)
PY
    ) || _cand_sha=""
    case "$_cand_sha" in
        *[!0-9a-f]*) _cand_sha="" ;;
    esac
    if [ "${#_cand_sha}" -eq 40 ]; then
        RESOLVED_SHA="$_cand_sha"
        TARBALL="${API_BASE}/repos/${REPO_OWNER}/${REPO_NAME}/tarball/${RESOLVED_SHA}"
    fi
fi
rm -f "$SHA_CFG" "$SHA_OUT"

if [ -n "$RESOLVED_SHA" ]; then
    say "$(bi "Скачиваю goDNS Pro (${REPO_REF} @ ${RESOLVED_SHA:0:7})…" "Downloading goDNS Pro (${REPO_REF} @ ${RESOLVED_SHA:0:7})…")"
else
    say "$(bi "Скачиваю goDNS Pro (${REPO_REF})…" "Downloading goDNS Pro (${REPO_REF})…")"
fi
http_code=""
curl_rc=0
http_code=$(curl --config "$CURL_CFG" -w '%{http_code}' -o "${TMP}/src.tar.gz" "$TARBALL") || curl_rc=$?
rm -f "$CURL_CFG"
if [ "$curl_rc" -ne 0 ]; then
    case "$http_code" in
        401|403)
            die "$(bi "GitHub отклонил запрос (HTTP ${http_code}). Проверьте GH_TOKEN и права чтения репозитория." "GitHub rejected the request (HTTP ${http_code}). Check GH_TOKEN and repository read access.")"
            ;;
        404)
            die "$(bi "Репозиторий или ветка ${REPO_OWNER}/${REPO_NAME}@${REPO_REF} не найдены (HTTP 404). Для приватного репозитория задайте GH_TOKEN." "Repository or branch ${REPO_OWNER}/${REPO_NAME}@${REPO_REF} not found (HTTP 404). For a private repository set GH_TOKEN.")"
            ;;
        *)
            die "$(bi "Не скачалось (HTTP ${http_code:-000}). Проверьте сеть; для приватного репозитория задайте GH_TOKEN." "Download failed (HTTP ${http_code:-000}). Check the network; for a private repository set GH_TOKEN.")"
            ;;
    esac
fi

[ -s "${TMP}/src.tar.gz" ] || die "$(bi "Скачан пустой архив." "The downloaded archive is empty.")"

tar xzf "${TMP}/src.tar.gz" -C "$TMP/x" || die "$(bi "Архив не распаковался." "The archive could not be unpacked.")"
fi
SRC="$(find "$TMP/x" -maxdepth 1 -mindepth 1 -type d 2>/dev/null)" || SRC=""
SRC="${SRC%%$'\n'*}"
# Монорепо: корень архива — <owner>-<repo>-<sha>/, код продукта — <product>/<branch>/.
if [ -n "$SRC" ] && [ -f "$SRC/$SUBDIR/godns.sh" ]; then
    SRC="$SRC/$SUBDIR"
fi
[ -n "$SRC" ] && [ -f "$SRC/godns.sh" ] || die "$(bi "В архиве нет godns.sh." "No godns.sh in the archive.")"

# ── обновление поверх ───────────────────────────────────────────────────
# Момент выбран точно: НОВЫЙ lib/backup.sh уже распакован в $SRC, а старая
# программа и старое состояние ещё на месте. Значит копию снимает свежий
# код (он умеет манифест), а видит она ровно то состояние, которое было до
# обновления.
#
# Признак «уже стоит» — только config.json. Каталог для этого не годится:
# /etc/godns остаётся после неполного удаления, и человек на ЧИСТОЙ машине
# получал бы разговор про обновление там, где обновлять нечего.
#
# Всё в подоболочке: lib/common.sh определяет свои log_*, а у загрузчика
# есть say/ok/warn/die. Смешивать эти пространства имён незачем, а после
# подоболочки от продукта здесь не остаётся ни одной переменной.
GODNS_STATE_CONFIG="${GODNS_DIR:-/opt/godns}/config.json"
IS_FRESH_INSTALL="no"
[ ! -f "$GODNS_STATE_CONFIG" ] && IS_FRESH_INSTALL="yes"
UPDATE_SNAPSHOT="no"
if [ -f "$GODNS_STATE_CONFIG" ]; then
    say "$(bi "Найдена установка goDNS Pro — сохраняю настройки перед обновлением…" "goDNS Pro is already installed — saving the settings before the upgrade…")"
    if (
        set +e
        # shellcheck source=/dev/null
        . "$SRC/lib/common.sh" || exit 1
        # shellcheck source=/dev/null
        . "$SRC/lib/i18n.sh"   || exit 1
        # shellcheck source=/dev/null
        . "$SRC/lib/backup.sh" || exit 1
        # shellcheck source=/dev/null
        . "$SRC/lib/update.sh" || exit 1
        load_language "$(detect_language)" >/dev/null 2>&1
        godns_update_prepare
    ); then
        # Только если копия ДЕЙСТВИТЕЛЬНО снята. На совпадающих версиях
        # godns_update_prepare возвращает 0, ничего не сняв (это
        # переустановка), а флаг взводился и печатал «перенос доделается
        # при первом запуске» — переноса не будет, finish на same молчит.
        # Маркер пишет godns_update_prepare и ТОЛЬКО при настоящем
        # обновлении: на fresh и на same он возвращает 0, ничего не сняв.
        # Раньше флаг взводился на любом нуле, и переустановка той же
        # версии печатала подряд «Та же версия — это переустановка» и
        # «перенос доделается при первом запуске». Переноса не будет:
        # godns_update_finish на same — молчаливый no-op.
        if [ -f "${GODNS_ETC:-/etc/godns}/.pre-update-backup" ]; then
            UPDATE_SNAPSHOT="yes"
        fi
    else
        # Отказ здесь установку НЕ отменяет: подмена программы состояния не
        # касается вовсе. Но человек обязан знать, что страховки нет — а
        # настоящий запрет «нет копии — нет миграции» стоит там, где конфиг
        # действительно переписывается (godns_update_finish).
        warn "$(bi "Копию настроек снять не удалось (нет места в /root?)." "Could not take a copy of the settings (no space in /root?).")"
        warn "$(bi "Установка продолжится; настройки в ${GODNS_DIR:-/opt/godns} не тронутся." "The install continues; the settings in ${GODNS_DIR:-/opt/godns} stay untouched.")"
    fi
fi

# ── установка ───────────────────────────────────────────────────────────
# Старую версию сносим целиком, но /etc/godns и /opt/godns (состояние и
# конфиг оператора) не трогаем — они живут отдельно от исходников.
# Здесь же проходит граница «код vs данные»: в $INSTALL_DIR не должно быть
# ничего, что оператор настраивал руками, иначе эта строка съедала бы это
# при каждом обновлении.
# ГРАБЛИ: раньше здесь было `rm -rf $INSTALL_DIR` и следом `cp -R`. Обрыв
# между ними (потеря связи, нехватка места, Ctrl-C) оставлял обёртку
# /usr/local/bin/godns указывающей на полудерево, и продукт переставал
# запускаться — причём именно при ОБНОВЛЕНИИ поверх рабочей установки.
# Собираем рядом и подменяем одним движением: в худшем случае остаётся
# прежняя рабочая копия и мусорный .new.
NEW_DIR="${INSTALL_DIR}.new"
OLD_DIR="${INSTALL_DIR}.old"
rm -rf "$NEW_DIR" "$OLD_DIR"
mkdir -p "$NEW_DIR"
cp -R "$SRC/." "$NEW_DIR/" || die "$(bi "Не удалось разложить файлы в ${NEW_DIR}." "Could not lay out the files in ${NEW_DIR}.")"
# Режимы задаём явно, а не оставляем на umask: `chmod +x` поверх 0600
# даёт 0700, поверх 0644 — 0755, и одна и та же установка получалась
# разной на чистой машине и поверх прежней.
chmod 0755 "$NEW_DIR"
# AppleDouble-мусор из архивов, собранных штатным tar на macOS (._foo,
# .DS_Store). На сервере он безвреден для работы, но test_structure на
# цели честно падал на нём, приняв за посторонние файлы. Чистим при
# раскладке — на чистом дереве это no-op.
find "$NEW_DIR" \( -name '._*' -o -name '.DS_Store' \) -delete 2>/dev/null || true
find "$NEW_DIR" -type d -exec chmod 0755 {} + 2>/dev/null || true
find "$NEW_DIR" -type f -exec chmod 0644 {} + 2>/dev/null || true
chmod 0755 "$NEW_DIR/godns.sh" 2>/dev/null || true
find "$NEW_DIR" -name '*.sh' -exec chmod 0755 {} + 2>/dev/null || true
[ -x "$NEW_DIR/godns.sh" ] || die "$(bi "Дерево разложено не полностью — установка отменена." "The tree is incomplete — the install is cancelled.")"

if [ -d "$INSTALL_DIR" ]; then
    mv "$INSTALL_DIR" "$OLD_DIR" || die "$(bi "Не удалось убрать прежнюю версию." "Could not move the previous version away.")"
fi
if ! mv "$NEW_DIR" "$INSTALL_DIR"; then
    # Подмена не удалась — возвращаем прежнюю, чтобы не оставить оператора
    # без работающей программы.
    [ -d "$OLD_DIR" ] && mv "$OLD_DIR" "$INSTALL_DIR"
    die "$(bi "Не удалось установить новую версию, прежняя возвращена." "Could not install the new version; the previous one is back in place.")"
fi
rm -rf "$OLD_DIR"

# Record installation source for goInstaller branch tracking (preserving any
# pre-existing .install-source when deploying via GODNS_LOCAL_SRC).
INSTALL_SRC_MARKER="${GODNS_DIR:-/opt/godns}/.install-source"
if [ -z "${GODNS_LOCAL_SRC:-}" ]; then
    mkdir -p "${GODNS_DIR:-/opt/godns}"
    chmod 0700 "${GODNS_DIR:-/opt/godns}" 2>/dev/null || true
    (
        umask 077
        printf 'repo=%s/%s\nbranch=%s\n' "$REPO_OWNER" "$REPO_NAME" "$REPO_REF" > "$INSTALL_SRC_MARKER"
        if [ -n "${RESOLVED_SHA:-}" ]; then
            printf 'sha=%s\n' "$RESOLVED_SHA" >> "$INSTALL_SRC_MARKER"
        fi
    )
    chmod 0600 "$INSTALL_SRC_MARKER" 2>/dev/null || true
elif [ ! -f "$INSTALL_SRC_MARKER" ]; then
    if [ -n "${GODNS_REF:-}" ]; then
        mkdir -p "${GODNS_DIR:-/opt/godns}"
        chmod 0700 "${GODNS_DIR:-/opt/godns}" 2>/dev/null || true
        (
            umask 077
            printf 'repo=%s/%s\nbranch=%s\n' "$REPO_OWNER" "$REPO_NAME" "$REPO_REF" > "$INSTALL_SRC_MARKER"
        )
        chmod 0600 "$INSTALL_SRC_MARKER" 2>/dev/null || true
    elif [ -f "${SRC}/.install-source" ]; then
        mkdir -p "${GODNS_DIR:-/opt/godns}"
        chmod 0700 "${GODNS_DIR:-/opt/godns}" 2>/dev/null || true
        cp -f "${SRC}/.install-source" "$INSTALL_SRC_MARKER" 2>/dev/null || true
        chmod 0600 "$INSTALL_SRC_MARKER" 2>/dev/null || true
    fi
fi

# Persist validated GH_TOKEN atomically (0600 root:root) for future 1-click self-updates.
if [ -z "${GODNS_LOCAL_SRC:-}" ] && [ -n "${INSTALL_GH_TOKEN:-}" ]; then
    _gh_etc="${GODNS_ETC:-/etc/godns}"
    if [ ! -d "$_gh_etc" ]; then
        mkdir -p "$_gh_etc" 2>/dev/null || true
        chmod 0700 "$_gh_etc" 2>/dev/null || true
    fi
    _gh_tmp=$(mktemp "${_gh_etc}/.github.env.XXXXXX" 2>/dev/null) || _gh_tmp=""
    if [ -n "$_gh_tmp" ]; then
        (
        umask 077
        printf 'GH_TOKEN=%s\n' "$INSTALL_GH_TOKEN" > "$_gh_tmp"
        )
        chmod 0600 "$_gh_tmp" 2>/dev/null || true
        chown root:root "$_gh_tmp" 2>/dev/null || true
        mv -f "$_gh_tmp" "${_gh_etc}/github.env" 2>/dev/null || rm -f "$_gh_tmp" 2>/dev/null || true
    fi
fi

mkdir -p "$(dirname "$GODNS_BIN_LINK")" 2>/dev/null || true
cat > "$GODNS_BIN_LINK" <<WRAP
#!/bin/bash
exec bash "${INSTALL_DIR}/godns.sh" "\$@"
WRAP
chmod 0755 "$GODNS_BIN_LINK"

ok "$(bi "Установлено в ${INSTALL_DIR} · команда: ${BOLD}sudo godns${NC}" "Installed to ${INSTALL_DIR} · command: ${BOLD}sudo godns${NC}")"
if [ "$UPDATE_SNAPSHOT" = "yes" ]; then
    ok "$(bi "Настройки, порты и путь DoH сохранены — миграция завершится при запуске." "Settings, ports, and DoH path preserved — migration finishes on launch.")"
fi

# ГРАБЛИ: exec ЗАМЕНЯЕТ процесс, и trap EXIT не срабатывает — каждый запуск
# установщика оставлял бы в /tmp распакованное дерево исходников целиком.
# Убираем руками ДО exec.
rm -rf "$TMP"
trap - EXIT

if [ "$GODNS_SKIP_EXEC" = "1" ]; then
    exit 0
fi

if [ "$IS_FRESH_INSTALL" = "yes" ]; then
    export GODNS_FRESH_INSTALL=1
fi
exec bash "${INSTALL_DIR}/godns.sh"
