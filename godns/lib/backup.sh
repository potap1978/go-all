#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — резервные копии состояния: создание, список, восстановление,
# уборка и расписание.
#
# ── Что считается состоянием ────────────────────────────────────────────
#   /opt/godns/config.json     — ВСЁ: домен, пути сертификата, порты,
#                                СЕКРЕТНЫЙ путь DoH, политика, апстримы,
#                                ключ консоли dnsdist, отпечаток applied
#   /opt/godns/.language       — выбранный язык
#   /etc/godns/                — каталог состояния (может быть пуст)
#   /etc/dnsdist/dnsdist.conf  — СГЕНЕРИРОВАННЫЙ конфиг движка
#
# Сертификаты в архив НЕ кладутся. Они принадлежат goVLESS или goTelegram,
# goDNS их только читает — а копия чужого приватного ключа в нашем архиве
# была бы вторым местом, где он лежит, и первым, про которое забудут.
#
# ── Почему конфиг движка не восстанавливается, а перегенерируется ───────
# dnsdist.conf — это Lua, который исполняется службой. Архив может приехать
# с чужого сервера («вот мой бекап, разверни»), а разворачиваем мы его от
# root. Поэтому dnsdist.conf кладётся в архив ТОЛЬКО для диагностики, а при
# восстановлении рождается заново из config.json через engine_apply. Тот же
# урок, что в goTelegram: код и исполняемое приезжают из дистрибутива,
# бекап — канал данных, а не кода.
#
# ── Права ───────────────────────────────────────────────────────────────
# Внутри архива — секретный путь DoH и ключ консоли dnsdist. Каталог 0700,
# файлы 0600, владелец root. Это ровно та же защита, что у оригиналов
# (/opt/godns/config.json — 0600 root). Шифрование добавляет ровно одно:
# защиту архива ПОСЛЕ того, как он уехал с сервера (scp, облако, почта).
# Поэтому оно есть, но по умолчанию выключено — см. godns_backup_create.
#
# Требует: lib/common.sh (и, желательно, lib/i18n.sh) до себя.
# Ассоциативных массивов здесь нет намеренно: файл обязан работать на
# bash 3.2, чтобы test_backup.sh шёл на macOS без контейнера.

# ── i18n: мягкая подстраховка (как в lib/engine.sh) ─────────────────────
if ! declare -F t >/dev/null 2>&1; then
    t()  { printf '%s' "$1"; }
    tf() {
        local _k="$1"; shift
        printf '%s' "$_k"
        if [ "$#" -gt 0 ]; then printf ' [%s]' "$*"; fi
        return 0
    }
fi

# ── Пути и константы ────────────────────────────────────────────────────
GODNS_BACKUP_DIR="${GODNS_BACKUP_DIR:-/root/godns-backups}"
# Держим 10, а не 30 как у goTelegram: там в архиве живая статистика и
# ключи пользователей, у нас — один config.json, который меняется, только
# когда оператор что-то настроил.
GODNS_BACKUP_KEEP="${GODNS_BACKUP_KEEP:-10}"
# Имя каталога ВНУТРИ архива. Фиксированное намеренно: только так работает
# `tar -xzOf архив godns-backup/manifest.json` — чтение манифеста без
# распаковки всего архива.
GODNS_BACKUP_MEMBER="godns-backup"
GODNS_BACKUP_FORMAT="1"
GODNS_BACKUP_TIMER="godns-backup"

# ═══════════════════════════════════════════════════════════════════════
# МЕЛОЧИ
# ═══════════════════════════════════════════════════════════════════════

# Конфиг движка. Определён в lib/engines/dnsdist.sh, но backup.sh должен
# работать и когда движок не загружен (install.sh при обновлении).
_bk_engine_conf()     { printf '%s' "${DNSDIST_CONF:-/etc/dnsdist/dnsdist.conf}"; }
_bk_users_file()      { printf '%s' "${GODNS_USERS_FILE:-${GODNS_ETC}/users.json}"; }
_bk_filters_sources() { printf '%s' "${GODNS_FILTERS_SOURCES:-${GODNS_FILTERS_ETC:-${GODNS_ETC}/filters}/sources.json}"; }
_bk_filters_custom()  { printf '%s' "${GODNS_FILTERS_CUSTOM:-${GODNS_FILTERS_ETC:-${GODNS_ETC}/filters}/custom.rules}"; }
_bk_webui_password()  { printf '%s' "${GODNS_WEB_PASSWORD_FILE:-${GODNS_ETC}/webui/password.json}"; }
_bk_webui_appear()    { printf '%s' "${GODNS_WEB_APPEARANCE_FILE:-${GODNS_ETC}/webui/appearance.json}"; }

# Compute secret-free summary metadata ("users_count\tfilters_sources_count\tfilters_custom_rules\twebui_password_set\twebui_appearance").
_bk_meta_summary() {
    python3 - "$(_bk_users_file)" "$(_bk_filters_sources)" "$(_bk_filters_custom)" \
              "$(_bk_webui_password)" "$(_bk_webui_appear)" <<'PY' 2>/dev/null || printf '0\t0\tno\tno\tno'
import json, os, sys

uf, fsf, fcf, wpf, waf = sys.argv[1:6]
u_cnt = 0
if os.path.isfile(uf):
    try:
        d = json.load(open(uf, encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("users"), list):
            u_cnt = len(d["users"])
    except Exception:
        pass

fs_cnt = 0
if os.path.isfile(fsf):
    try:
        d = json.load(open(fsf, encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("sources"), list):
            fs_cnt = sum(1 for s in d["sources"] if isinstance(s, dict) and bool(s.get("enabled")))
    except Exception:
        pass

fc_has = "no"
if os.path.isfile(fcf):
    try:
        for ln in open(fcf, encoding="utf-8", errors="replace"):
            s = ln.strip()
            if s and not s.startswith("#") and not s.startswith("!"):
                fc_has = "yes"
                break
    except Exception:
        pass

wp_has = "no"
if os.path.isfile(wpf):
    try:
        d = json.load(open(wpf, encoding="utf-8"))
        if isinstance(d, dict) and d.get("hash"):
            wp_has = "yes"
    except Exception:
        pass

wa_has = "yes" if os.path.isfile(waf) and os.path.getsize(waf) > 0 else "no"
sys.stdout.write("%d\t%d\t%s\t%s\t%s" % (u_cnt, fs_cnt, fc_has, wp_has, wa_has))
PY
    return 0
}

# sha256sum есть на Ubuntu, но не на macOS; shasum — наоборот. openssl —
# везде. Тот же приём, что в godns_config_fingerprint.
_bk_sha256() {
    local f="${1:-}" out=""
    [ -f "$f" ] || return 1
    if command -v sha256sum >/dev/null 2>&1; then
        out=$(sha256sum "$f" 2>/dev/null) || out=""
        printf '%s' "${out%% *}"
        return 0
    fi
    if command -v shasum >/dev/null 2>&1; then
        out=$(shasum -a 256 "$f" 2>/dev/null) || out=""
        printf '%s' "${out%% *}"
        return 0
    fi
    out=$(openssl dgst -sha256 "$f" 2>/dev/null) || out=""
    printf '%s' "${out##*= }"
    return 0
}

# `date -Iseconds` есть не всюду в одинаковом виде — формат задаём явно.
_bk_iso()   { date +%Y-%m-%dT%H:%M:%S%z 2>/dev/null || printf '?'; }
_bk_stamp() { date +%Y%m%d-%H%M%S 2>/dev/null || printf '00000000-000000'; }

# Человекочитаемый размер файла.
_bk_size() {
    local f="${1:-}" s=""
    [ -f "$f" ] || { printf '?'; return 0; }
    s=$(du -h "$f" 2>/dev/null | cut -f1) || s=""
    s="${s%%$'\n'*}"
    printf '%s' "${s:-?}"
    return 0
}

# Метка в имени файла: только то, что не превратит имя в сюрприз.
#
# `tr -s` обязателен. Без него метка «первая проверка» (кириллица — по два
# байта на букву) превращалась в godns-0.1.0-…-------------------------,
# потому что каждый негодный БАЙТ становился отдельным дефисом. Метку
# целиком хранит манифест; в имени файла она лишь подсказка глазу.
_bk_slug() {
    local s="${1:-}"
    s=$(printf '%s' "$s" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-' 2>/dev/null \
        | LC_ALL=C tr -s '-' 2>/dev/null) || s=""
    s="${s%%$'\n'*}"
    s=$(printf '%s' "$s" | cut -c1-24) || s=""
    # Схлопываем подряд идущие точки и обрезаем разделители по краям, пока
    # что-то обрезается. Без этого «../../etc/evil» превращалось в
    # «..-..-etc-evil»: траверсала тут нет (слэши уже заменены), но точки
    # в имени архива пугают того, кто выбирает, что разворачивать.
    s=$(printf '%s' "$s" | LC_ALL=C tr -s '.' 2>/dev/null) || s=""
    while : ; do
        case "$s" in
            [-.]*) s="${s#?}" ;;
            *[-.]) s="${s%?}" ;;
            *) break ;;
        esac
    done
    # Метка без единой буквы или цифры («..», «-», «.-.») даёт имя файла,
    # по которому потом ничего не выбрать, а «..» в имени ещё и пугает.
    # Такую метку считаем отсутствующей.
    case "$s" in
        *[A-Za-z0-9]*) : ;;
        *) s="" ;;
    esac
    printf '%s' "$s"
    return 0
}

# Каталог для копий: существует, 0700, наш.
_bk_ensure_dir() {
    local d="${1:-$GODNS_BACKUP_DIR}"
    mkdir -p "$d" 2>/dev/null || { log_error "$(tf bk_dir_failed "$d")"; return 1; }
    chmod 0700 "$d" 2>/dev/null || true
    return 0
}

# Можно ли писать в каталог состояния. Заменяет require_root: пути
# переопределяемы (тесты), и «нет прав» надо проверять по факту, а не по uid.
_bk_state_writable() {
    local d
    d=$(dirname "$GODNS_CONFIG")
    mkdir -p "$d" 2>/dev/null || true
    if [ -w "$d" ]; then return 0; fi
    return 1
}

# ── Сравнение версий ────────────────────────────────────────────────────
# godns_version_lt A B → rc0, если A СТРОГО меньше B.
# Приём взят из goTelegram (install.sh:864): sort -V делает всю работу и
# не путается на 0.9.0 против 0.10.0. Запасной разбор нужен ровно на
# случай урезанного sort — без него «не смог сравнить» молча означало бы
# «не старее», то есть тихо пропущенную миграцию.
godns_version_lt() {
    local a="${1:-0}" b="${2:-0}" first=""
    [ "$a" = "$b" ] && return 1
    first=$(printf '%s\n%s\n' "$a" "$b" | sort -V 2>/dev/null) || first=""
    first="${first%%$'\n'*}"
    if [ -n "$first" ]; then
        if [ "$first" = "$a" ]; then return 0; fi
        return 1
    fi
    _bk_ver_lt_fallback "$a" "$b"
}

# Почленное числовое сравнение. Нечисловой хвост (rc1, beta) отбрасываем:
# для гейтов миграции важен только номер выпуска.
_bk_ver_lt_fallback() {
    local a="${1:-0}" b="${2:-0}" i=0 pa pb na nb
    local IFS_SAVE="$IFS"
    IFS='.'
    # shellcheck disable=SC2206
    pa=($a)
    # shellcheck disable=SC2206
    pb=($b)
    IFS="$IFS_SAVE"
    while [ "$i" -lt 4 ]; do
        na="${pa[$i]:-0}"; nb="${pb[$i]:-0}"
        na="${na%%[!0-9]*}"; nb="${nb%%[!0-9]*}"
        [ -n "$na" ] || na=0
        [ -n "$nb" ] || nb=0
        if [ "$na" -lt "$nb" ]; then return 0; fi
        if [ "$na" -gt "$nb" ]; then return 1; fi
        i=$((i + 1))
    done
    return 1
}

# ── Манифест ────────────────────────────────────────────────────────────
# JSON пишем python3, не jq: jq нет на Ubuntu 22.04 standard и на всех
# minimal-образах. Секретов в манифесте НЕТ намеренно — ни пути DoH, ни
# ключа консоли: манифест читают, чтобы решить, разворачивать ли архив.
_bk_manifest_write() {   # <файл> <ключ> <значение> …
    local out="$1"; shift
    python3 - "$out" "$@" <<'PY' || return 1
import json, os, sys, tempfile
out = sys.argv[1]
pairs = sys.argv[2:]
data = {}
for i in range(0, len(pairs) - 1, 2):
    data[pairs[i]] = pairs[i + 1]
d = os.path.dirname(out) or "."
fd, tmp = tempfile.mkstemp(dir=d)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
os.chmod(tmp, 0o600)
os.replace(tmp, out)
PY
    return 0
}

# Одно поле манифеста ПРЯМО ИЗ АРХИВА, без полной распаковки.
godns_backup_manifest_field() {   # <архив> <ключ> [умолчание]
    local arc="${1:-}" key="${2:-}" def="${3:-}" tmp="" val=""
    case "$arc" in
        *.enc) printf '%s' "$def"; return 0 ;;   # зашифрован — читать нечем
    esac
    [ -f "$arc" ] || { printf '%s' "$def"; return 0; }
    tmp=$(godns_mktemp) || { printf '%s' "$def"; return 0; }
    tar -xzOf "$arc" "${GODNS_BACKUP_MEMBER}/manifest.json" > "$tmp" 2>/dev/null || true
    if [ ! -s "$tmp" ]; then
        rm -f "$tmp" 2>/dev/null || true
        printf '%s' "$def"
        return 0
    fi
    val=$(json_get "$tmp" "$key" "$def") || val="$def"
    rm -f "$tmp" 2>/dev/null || true
    printf '%s' "$val"
    return 0
}

# ── Опись состояния ─────────────────────────────────────────────────────
# Единственный источник правды о том, что такое «состояние goDNS».
# Печатает построчно:  <путь на диске> TAB <путь внутри архива>
# Только то, что реально существует.
#
# Из /opt/godns берём ДВА НАЗВАННЫХ файла, а не каталог целиком. Там же
# живёт бухгалтерия, которая настройками не является и восстановлению
# только вредит: `logrotate.state` — отметка «этот журнал уже провернули»,
# и старая отметка из архива заставит logrotate решить, что ротация была.
# Новый файл в /opt/godns — повод осознанно решить, состояние он или нет,
# а не попасть в архив по умолчанию. /etc/godns, наоборот, целиком наш.
godns_backup_sources() {
    local conf="${DNSDIST_CONF:-/etc/dnsdist/dnsdist.conf}"
    local uf="${GODNS_USERS_FILE:-${GODNS_ETC}/users.json}"
    local fetc="${GODNS_FILTERS_ETC:-${GODNS_ETC}/filters}"
    local fsf="${GODNS_FILTERS_SOURCES:-${fetc}/sources.json}"
    local fcf="${GODNS_FILTERS_CUSTOM:-${fetc}/custom.rules}"
    local wpf="${GODNS_WEB_PASSWORD_FILE:-${GODNS_ETC}/webui/password.json}"
    local waf="${GODNS_WEB_APPEARANCE_FILE:-${GODNS_ETC}/webui/appearance.json}"
    local sdir="${GODNS_STATS_DIR:-/var/lib/godns}"
    local sf="${GODNS_STATS_FILE:-${sdir}/stats.tsv}"
    local usf="${GODNS_USER_STATS_FILE:-${sdir}/user_stats.tsv}"
    local out=""
    [ -f "$GODNS_CONFIG" ]          && out="${out}${GODNS_CONFIG}"$'\t'"state/config.json"$'\n'
    [ -f "${GODNS_DIR}/.language" ] && out="${out}${GODNS_DIR}/.language"$'\t'"state/language"$'\n'
    [ -d "$GODNS_ETC" ]             && out="${out}${GODNS_ETC}"$'\t'"state/etc-godns"$'\n'
    [ -f "$uf" ]                    && out="${out}${uf}"$'\t'"state/users.json"$'\n'
    [ -f "$fsf" ]                   && out="${out}${fsf}"$'\t'"state/filters/sources.json"$'\n'
    [ -f "$fcf" ]                   && out="${out}${fcf}"$'\t'"state/filters/custom.rules"$'\n'
    [ -f "$wpf" ]                   && out="${out}${wpf}"$'\t'"state/webui/password.json"$'\n'
    [ -f "$waf" ]                   && out="${out}${waf}"$'\t'"state/webui/appearance.json"$'\n'
    [ -f "$sf" ]                    && out="${out}${sf}"$'\t'"state/stats/stats.tsv"$'\n'
    [ -f "$usf" ]                   && out="${out}${usf}"$'\t'"state/stats/user_stats.tsv"$'\n'
    [ -f "$conf" ]                  && out="${out}${conf}"$'\t'"engine/dnsdist.conf"$'\n'
    if [ -n "${LE_HOOK_FILE:-}" ] && [ -f "${LE_HOOK_FILE:-}" ]; then
        out="${out}${LE_HOOK_FILE}"$'\t'"hooks/50-godns.sh"$'\n'
    fi
    if [ -n "$out" ]; then
        printf '%s' "$out" 2>/dev/null || true
    fi
    return 0
}

# Отпечаток состояния — чтобы таймер не плодил десять одинаковых архивов.
godns_backup_state_hash() {
    local line src dst tmp="" h=""
    tmp=$(godns_mktemp) || { printf ''; return 0; }
    : > "$tmp"
    while IFS=$'\t' read -r src dst; do
        [ -n "$src" ] || continue
        printf '%s\n' "$dst" >> "$tmp"
        if [ -f "$src" ]; then
            cat "$src" >> "$tmp" 2>/dev/null || true
        elif [ -d "$src" ]; then
            find "$src" -type f \
                -not -path '*/filters/lists/*' \
                -not -name '*.lock' \
                -not -path "${src}/users.json" \
                -not -path "${src}/filters/sources.json" \
                -not -path "${src}/filters/custom.rules" \
                -not -path "${src}/webui/password.json" \
                -not -path "${src}/webui/appearance.json" \
                -not -path "${src}/github.env" \
                -not -path "${src}/setup.json" \
                -not -path "${src}/setup.lock" \
                -not -path "${src}/tls" \
                -not -path "${src}/tls/*" 2>/dev/null \
                | sort | while IFS= read -r f; do
                printf '%s\n' "$f"
                cat "$f" 2>/dev/null || true
            done >> "$tmp"
        fi
    done <<EOF
$(godns_backup_sources)
EOF
    h=$(_bk_sha256 "$tmp") || h=""
    rm -f "$tmp" 2>/dev/null || true
    printf '%s' "$h"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# СОЗДАНИЕ
# ═══════════════════════════════════════════════════════════════════════
# godns_backup_create [метка] [пароль] [only-if-changed]
#
# stdout — ПУТЬ к созданному архиву (и только он). Всё остальное в stderr.
#
# Тело — подоболочка "( … )": umask 077 действует внутри и не протекает
# наружу. Приём из goTelegram; там он спас .env с токеном бота, здесь —
# секретный путь DoH и ключ консоли dnsdist.
godns_backup_create() (
    umask 077

    local label="${1:-}" password="${2:-}" only_changed="${3:-}"
    local out_dir="$GODNS_BACKUP_DIR"

    _bk_ensure_dir "$out_dir" || return 1

    local n=0
    n=$(godns_backup_sources | grep -c . 2>/dev/null) || n=0
    n="${n//[^0-9]/}"; [ -n "$n" ] || n=0
    if [ "$n" -eq 0 ]; then
        log_warning "$(t bk_nothing_to_save)"
        return 1
    fi

    local state_hash=""
    state_hash=$(godns_backup_state_hash) || state_hash=""

    # Таймер зовёт с only-if-changed: конфиг меняется, только когда оператор
    # что-то настроил, а глубина хранения конечна — десять одинаковых копий
    # вытеснили бы единственную полезную.
    if [ "$only_changed" = "only-if-changed" ] && [ -n "$state_hash" ]; then
        local newest="" prev=""
        newest=$(godns_backup_files | head -n1) || newest=""
        if [ -n "$newest" ]; then
            prev=$(godns_backup_manifest_field "$newest" state_sha256 "") || prev=""
            if [ "$prev" = "$state_hash" ]; then
                log_dim "$(t bk_unchanged_skip)"
                printf '%s' "$newest"
                return 0
            fi
        fi
    fi

    # Приватная песочница со случайным именем: фиксированный /tmp/<имя>
    # позволял бы локальному пользователю заранее подложить симлинк и
    # подставить root'у чужой путь.
    local stage=""
    stage=$(mktemp -d "${TMPDIR:-/tmp}/godns-backup.XXXXXXXX") || {
        log_error "$(t bk_tmp_failed)"; return 1; }
    chmod 0700 "$stage" 2>/dev/null || true

    local root="${stage}/${GODNS_BACKUP_MEMBER}"
    mkdir -p "$root" || { rm -rf "$stage"; log_error "$(t bk_tmp_failed)"; return 1; }

    # ── собираем ────────────────────────────────────────────────────────
    log_info "$(t bk_collecting)"
    local line src dst files=""
    while IFS=$'\t' read -r src dst; do
        [ -n "$src" ] || continue
        mkdir -p "${root}/$(dirname "$dst")" 2>/dev/null || true
        if [ -d "$src" ]; then
            mkdir -p "${root}/${dst}" 2>/dev/null || true
            cp -a "$src/." "${root}/${dst}/" 2>/dev/null || true
            # Never bloat backups with multi-megabyte cached raw download lists or transient flock files.
            rm -rf "${root}/${dst}/filters/lists" 2>/dev/null || true
            find "${root}/${dst}" -name '*.lock' -type f -delete 2>/dev/null || true
            # Avoid duplicating v1.1.x canonical state files already archived under state/*.
            if [ "$dst" = "state/etc-godns" ]; then
                rm -rf "${root}/${dst}/tls" 2>/dev/null || true
                rm -f "${root}/${dst}/users.json" \
                      "${root}/${dst}/filters/sources.json" \
                      "${root}/${dst}/filters/custom.rules" \
                      "${root}/${dst}/webui/password.json" \
                      "${root}/${dst}/webui/appearance.json" \
                      "${root}/${dst}/github.env" \
                      "${root}/${dst}/setup.json" \
                      "${root}/${dst}/setup.lock" 2>/dev/null || true
            fi
        else
            cp -a "$src" "${root}/${dst}" 2>/dev/null || true
        fi
        files="${files}${dst} "
    done <<EOF
$(godns_backup_sources)
EOF

    # ── манифест ────────────────────────────────────────────────────────
    local eng_ver="" os_pretty="" host=""
    # Без `command -v` строка «bash: dnsdist: command not found» уезжала бы
    # в манифест как версия движка: 2>&1 ловит и сообщение шелла тоже.
    if command -v dnsdist >/dev/null 2>&1; then
        eng_ver=$(dnsdist --version 2>&1 | head -n1) || eng_ver=""
        eng_ver="${eng_ver%%$'\n'*}"
    fi
    os_pretty="${OS_PRETTY:-}"
    if [ -z "$os_pretty" ] && declare -F os_release_get >/dev/null 2>&1; then
        os_pretty=$(os_release_get PRETTY_NAME) || os_pretty=""
    fi
    host=$(hostname 2>/dev/null) || host=""

    # ВНИМАНИЕ: doh_path и console_key в манифест НЕ кладём. Манифест —
    # то, что читают, чтобы РЕШИТЬ, разворачивать ли архив; секретам там
    # делать нечего, они и так внутри, в config.json.
    #
    # Пары складываем в массив, а не пишем в столбик через `\`: имена полей
    # `godns_version` и `engine_version` в начале строки неотличимы от
    # ВЫЗОВА функции с таким именем, и tools/check-callgraph.py справедливо
    # ругался на несуществующие функции. `mf+=(…)` снимает двусмысленность.
    local meta_sum="" m_users="0" m_fsrc="0" m_fcust="no" m_wpass="no" m_wapp="no" _mr=""
    local m_bip="" m_bip6=""
    meta_sum=$(_bk_meta_summary) || meta_sum=$'0\t0\tno\tno\tno'
    _mr="$meta_sum"
    m_users="${_mr%%$'\t'*}"; _mr="${_mr#*$'\t'}"
    m_fsrc="${_mr%%$'\t'*}";  _mr="${_mr#*$'\t'}"
    m_fcust="${_mr%%$'\t'*}"; _mr="${_mr#*$'\t'}"
    m_wpass="${_mr%%$'\t'*}"; _mr="${_mr#*$'\t'}"
    m_wapp="${_mr%%$'\t'*}"
    if declare -F godns_bind_ip >/dev/null 2>&1; then
        m_bip=$(godns_bind_ip) || m_bip=""
        m_bip6=$(godns_bind_ip6) || m_bip6=""
    fi

    local -a mf=()
    mf+=(backup_format       "$GODNS_BACKUP_FORMAT")
    mf+=(godns_version       "${GODNS_VERSION:-?}")
    mf+=(schema              "$(config_get schema "${GODNS_SCHEMA:-1}")")
    mf+=(created             "$(_bk_iso)")
    mf+=(label               "${label:-manual}")
    mf+=(hostname            "${host:-?}")
    mf+=(os                  "${os_pretty:-?}")
    mf+=(engine              "$(config_get engine dnsdist)")
    mf+=(engine_version      "${eng_ver:-?}")
    mf+=(domain              "$(config_get domain "")")
    mf+=(bind_ip             "$m_bip")
    mf+=(bind_ip6            "$m_bip6")
    mf+=(doh_port            "$(config_get doh_port "")")
    mf+=(dot_port            "$(config_get dot_port "")")
    mf+=(policy              "$(config_get policy "")")
    # Manifest holds ONLY non-sensitive IDs, counts and booleans — NEVER tokens,
    # DoH paths, console keys, filter list URLs, custom rules, or password hashes.
    mf+=(upstreams           "$(config_get upstream_ids "")")
    mf+=(users_count         "${m_users:-0}")
    mf+=(filters_enabled     "$(config_get filters_enabled "no")")
    mf+=(filters_sources_count "${m_fsrc:-0}")
    mf+=(filters_custom_rules  "${m_fcust:-no}")
    mf+=(webui_password_set    "${m_wpass:-no}")
    mf+=(webui_appearance      "${m_wapp:-no}")
    mf+=(applied_fingerprint "$(config_get applied_fingerprint "")")
    mf+=(state_sha256        "${state_hash:-?}")
    mf+=(files               "$files")
    if ! _bk_manifest_write "${root}/manifest.json" "${mf[@]}"; then
        rm -rf "$stage"
        log_error "$(t bk_manifest_failed)"
        return 1
    fi

    # ── имя ─────────────────────────────────────────────────────────────
    local slug="" name="" suffix=0
    slug=$(_bk_slug "$label") || slug=""
    while : ; do
        name="godns-${GODNS_VERSION:-0}-$(_bk_stamp)"
        [ -n "$slug" ] && name="${name}-${slug}"
        [ "$suffix" -gt 0 ] && name="${name}-${suffix}"
        if [ ! -e "${out_dir}/${name}.tar.gz" ] && [ ! -e "${out_dir}/${name}.tar.gz.enc" ]; then
            break
        fi
        suffix=$((suffix + 1))
        [ "$suffix" -gt 50 ] && break
    done

    # ── упаковка ────────────────────────────────────────────────────────
    local tar_file="${stage}/${name}.tar.gz"
    if ! tar czf "$tar_file" -C "$stage" "$GODNS_BACKUP_MEMBER" 2>/dev/null; then
        rm -rf "$stage"
        log_error "$(t bk_archive_failed)"
        return 1
    fi
    # `-s`: tar умеет «успешно» создать пустой архив при нехватке места.
    # Без этой проверки уверенность «откат возможен» была бы ложной.
    if [ ! -s "$tar_file" ]; then
        rm -rf "$stage"
        log_error "$(t bk_archive_empty)"
        return 1
    fi

    local final=""
    if [ -n "$password" ]; then
        final="${out_dir}/${name}.tar.gz.enc"
        # Пароль — через ФАЙЛ (0600 благодаря umask 077), не через argv:
        # `-pass pass:…` читается любым локальным пользователем в
        # /proc/<pid>/cmdline всё время шифрования.
        local pass_file="${stage}/.pass"
        printf '%s' "$password" > "$pass_file" || { rm -rf "$stage"; return 1; }
        if ! openssl enc -aes-256-cbc -salt -pbkdf2 \
                -in "$tar_file" -out "$final" -pass "file:${pass_file}" 2>/dev/null; then
            rm -f "$final" 2>/dev/null || true
            rm -rf "$stage"
            log_error "$(t bk_encrypt_failed)"
            return 1
        fi
        # Незашифрованный tar и файл пароля не держим ни секунды дольше нужного.
        rm -f "$tar_file" "$pass_file" 2>/dev/null || true
        log_success "$(t bk_encrypted)"
    else
        final="${out_dir}/${name}.tar.gz"
        # /tmp и каталог копий часто на разных ФС: mv здесь = копирование,
        # и при ENOSPC файл окажется обрезанным. Без сверки суммы «успех»
        # был бы фиктивным.
        local src_sum="" dst_sum=""
        src_sum=$(_bk_sha256 "$tar_file") || src_sum=""
        if ! mv "$tar_file" "$final" 2>/dev/null; then
            rm -f "$final" 2>/dev/null || true
            rm -rf "$stage"
            log_error "$(t bk_archive_failed)"
            return 1
        fi
        dst_sum=$(_bk_sha256 "$final") || dst_sum=""
        if [ -n "$src_sum" ] && [ "$src_sum" != "$dst_sum" ]; then
            rm -f "$final" 2>/dev/null || true
            rm -rf "$stage"
            log_error "$(t bk_archive_truncated)"
            return 1
        fi
    fi

    chmod 0600 "$final" 2>/dev/null || true

    # Контрольная сумма рядом — сверяется ДО распаковки при восстановлении.
    local sum=""
    sum=$(_bk_sha256 "$final") || sum=""
    if [ -n "$sum" ]; then
        printf '%s  %s\n' "$sum" "$(basename "$final")" > "${final}.sha256" 2>/dev/null || true
        chmod 0600 "${final}.sha256" 2>/dev/null || true
    fi

    rm -rf "$stage"

    log_success "$(tf bk_created "$final" "$(_bk_size "$final")")"
    printf '%s\n' "$final"
    return 0
)

# ═══════════════════════════════════════════════════════════════════════
# СПИСОК
# ═══════════════════════════════════════════════════════════════════════
# Пути к архивам, СВЕЖИЕ СНАЧАЛА. Сортируем по mtime, а не по имени:
# в имени первым идёт версия, и лексически godns-0.10.0-… оказалось бы
# «старше» godns-0.9.0-…. find -printf и stat -c — GNU-only, поэтому
# python3, который в проекте и так обязателен.
godns_backup_files() {
    local dir="${1:-$GODNS_BACKUP_DIR}"
    [ -d "$dir" ] || return 0
    python3 - "$dir" <<'PY' 2>/dev/null || return 0
import os, sys
d = sys.argv[1]
items = []
try:
    names = os.listdir(d)
except OSError:
    names = []
for name in names:
    if not (name.endswith(".tar.gz") or name.endswith(".tar.gz.enc")):
        continue
    p = os.path.join(d, name)
    if not os.path.isfile(p):
        continue
    try:
        items.append((os.path.getmtime(p), p))
    except OSError:
        continue
items.sort(key=lambda x: (-x[0], x[1]))
for _, p in items:
    sys.stdout.write(p + "\n")
PY
    return 0
}

godns_backup_list() {
    local dir="$GODNS_BACKUP_DIR"
    local files="" f i=1 ver date_str dom size enc

    files=$(godns_backup_files "$dir") || files=""
    if [ -z "$files" ]; then
        log_info "$(tf bk_none "$dir")"
        return 1
    fi

    print_header "$(t bk_list_title)"
    echo -e "  ${DIM}$(t bk_list_dir): ${dir}${NC}"
    echo ""
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        ver=$(godns_backup_manifest_field "$f" godns_version "?")  || ver="?"
        date_str=$(godns_backup_manifest_field "$f" created "?")   || date_str="?"
        dom=$(godns_backup_manifest_field "$f" domain "")          || dom=""
        size=$(_bk_size "$f") || size="?"
        enc=""
        case "$f" in *.enc) enc=" ${YELLOW}🔒${NC}" ;; esac
        printf '  %b%2d)%b %s%b  %bv%s · %s · %s%b\n' \
            "$CYAN" "$i" "$NC" "$(basename "$f")" "$enc" \
            "$DIM" "$ver" "$date_str" "$size" "$NC"
        [ -n "$dom" ] && echo -e "      ${DIM}${dom}${NC}"
        i=$((i + 1))
    done <<EOF
$files
EOF
    echo ""
    echo -e "  ${DIM}$(tf bk_keep_note "$GODNS_BACKUP_KEEP")${NC}"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# УБОРКА
# ═══════════════════════════════════════════════════════════════════════
godns_backup_prune() {
    local keep="${1:-$GODNS_BACKUP_KEEP}"
    case "$keep" in ''|*[!0-9]*) keep="$GODNS_BACKUP_KEEP" ;; esac
    [ "$keep" -ge 1 ] 2>/dev/null || keep=1

    local files="" f n=0 removed=0
    files=$(godns_backup_files) || files=""
    [ -n "$files" ] || { log_info "$(tf bk_none "$GODNS_BACKUP_DIR")"; return 0; }

    while IFS= read -r f; do
        [ -n "$f" ] || continue
        n=$((n + 1))
        [ "$n" -le "$keep" ] && continue
        rm -f "$f" "${f}.sha256" 2>/dev/null || continue
        removed=$((removed + 1))
        log_dim "$(tf bk_pruned_one "$(basename "$f")")"
    done <<EOF
$files
EOF

    if [ "$removed" -eq 0 ]; then
        log_info "$(tf bk_prune_nothing "$n" "$keep")"
        return 0
    fi
    log_success "$(tf bk_pruned "$removed" "$keep")"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ВОССТАНОВЛЕНИЕ
# ═══════════════════════════════════════════════════════════════════════
# godns_backup_restore <файл> [пароль] [yes]
#
# Третий аргумент "yes" снимает подтверждения — им пользуются тест и
# автоматический откат после неудачного обновления. Из меню он не
# передаётся никогда.
godns_backup_restore() {
    local arc="${1:-}" password="${2:-}" assume_yes="${3:-}"

    if [ -z "$arc" ] || [ ! -f "$arc" ]; then
        log_error "$(tf bk_not_found "${arc:-?}")"
        return 1
    fi
    if ! _bk_state_writable; then
        log_error "$(tf bk_need_write "$(dirname "$GODNS_CONFIG")")"
        return 1
    fi

    # ── целостность ─────────────────────────────────────────────────────
    if [ -f "${arc}.sha256" ]; then
        local want got
        want=$(grep -oE '[0-9a-fA-F]{64}' "${arc}.sha256" 2>/dev/null | head -n1) || want=""
        want=$(printf '%s' "$want" | LC_ALL=C tr 'A-F' 'a-f') || want=""
        got=$(_bk_sha256 "$arc") || got=""
        got=$(printf '%s' "$got" | LC_ALL=C tr 'A-F' 'a-f') || got=""
        if [ -n "$want" ] && [ "$want" != "$got" ]; then
            log_error "$(t bk_sha_mismatch)"
            log_dim "$(tf bk_sha_detail "$want" "${got:-—}")"
            return 1
        fi
        [ -n "$want" ] && log_dim "$(t bk_sha_ok)"
    fi

    local work=""
    work=$(mktemp -d "${TMPDIR:-/tmp}/godns-restore.XXXXXXXX") || {
        log_error "$(t bk_tmp_failed)"; return 1; }
    chmod 0700 "$work" 2>/dev/null || true

    # ── расшифровка ─────────────────────────────────────────────────────
    local tar_file="$arc" made_plain="no"
    case "$arc" in
        *.enc)
            if [ -z "$password" ]; then
                echo -ne "  $(t bk_enter_pass): " >&2
                if ! IFS= read -rs password; then
                    echo "" >&2
                    rm -rf "$work"
                    log_info "$(t startup_cancelled)"
                    return 1
                fi
                echo "" >&2
            fi
            tar_file="${work}/plain.tar.gz"
            local pass_file="${work}/.pass"
            printf '%s' "$password" > "$pass_file" 2>/dev/null || { rm -rf "$work"; return 1; }
            chmod 0600 "$pass_file" 2>/dev/null || true
            if ! openssl enc -aes-256-cbc -d -pbkdf2 \
                    -in "$arc" -out "$tar_file" -pass "file:${pass_file}" 2>/dev/null; then
                rm -f "$pass_file" 2>/dev/null || true
                rm -rf "$work"
                log_error "$(t bk_bad_pass)"
                return 1
            fi
            rm -f "$pass_file" 2>/dev/null || true
            made_plain="yes"
            ;;
    esac

    # ── распаковка ──────────────────────────────────────────────────────
    # --no-same-owner / --no-same-permissions: архив может быть ЧУЖИМ
    # («вот мой бекап, разверни»), а распаковываем мы его от root. Без этих
    # флагов чужой архив внёс бы в систему файлы с чужим владельцем и, при
    # желании автора, с setuid-root.
    mkdir -p "${work}/x" 2>/dev/null || true
    if ! tar xzf "$tar_file" -C "${work}/x" --no-same-owner --no-same-permissions 2>/dev/null; then
        rm -rf "$work"
        log_error "$(t bk_extract_failed)"
        return 1
    fi
    # Strip any symbolic links from extracted archive so a hostile foreign tarball
    # can never smuggle symlinks into cp/chmod during state restoration.
    find "${work}/x" -type l -delete 2>/dev/null || true

    local base="${work}/x/${GODNS_BACKUP_MEMBER}"
    [ -d "$base" ] || base="${work}/x"

    # Совместимость: архив, собранный руками из абсолютных путей.
    local cfg_in="${base}/state/config.json"
    if [ ! -f "$cfg_in" ] && [ -f "${work}/x/opt/godns/config.json" ]; then
        cfg_in="${work}/x/opt/godns/config.json"
    fi
    if [ ! -f "$cfg_in" ]; then
        rm -rf "$work"
        log_error "$(t bk_no_config_inside)"
        return 1
    fi
    # config.json из архива обязан быть валидным JSON-объектом: иначе
    # восстановление положит на место файл, из-за которого не заведётся ни
    # один config_get.
    #
    # ГРАБЛИ: раньше тут стояло `[ -z "$(json_get … domain __none__)" ]`.
    # json_get печатает УМОЛЧАНИЕ при любой ошибке разбора, то есть битый
    # файл давал НЕПУСТУЮ строку и проходил проверку — обрезанный на
    # середине config.json затирал живой с зелёной галкой. А валидный ранний
    # архив с domain="" (копия до шага 1 мастера), наоборот, отвергался как
    # «нечитаемый». Проверка обязана спрашивать про сам JSON, а не про ключ.
    if ! python3 -c 'import json,sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
sys.exit(0 if isinstance(d, dict) else 1)' "$cfg_in" 2>/dev/null; then
        rm -rf "$work"
        log_error "$(t bk_config_unreadable)"
        return 1
    fi

    # ── что внутри ──────────────────────────────────────────────────────
    local m_ver="?" m_date="?" m_dom="" m_doh="" m_dot="" m_host="?"
    if [ -f "${base}/manifest.json" ]; then
        m_ver=$(json_get "${base}/manifest.json" godns_version "?")  || m_ver="?"
        m_date=$(json_get "${base}/manifest.json" created "?")       || m_date="?"
        m_dom=$(json_get "${base}/manifest.json" domain "")          || m_dom=""
        m_doh=$(json_get "${base}/manifest.json" doh_port "")        || m_doh=""
        m_dot=$(json_get "${base}/manifest.json" dot_port "")        || m_dot=""
        m_host=$(json_get "${base}/manifest.json" hostname "?")      || m_host="?"
    fi

    print_header "$(t bk_restore_title)"
    # Отступы здесь были забиты пробелами под русские подписи: по-русски
    # колонка гуляла на три знака, по-английски — на два в другую сторону.
    kv_row "$(t bk_f_file)"    "${WHITE}$(basename "$arc")${NC}"                              9
    kv_row "$(t bk_f_version)" "${WHITE}${m_ver}${NC}   ${DIM}$(t bk_f_date): ${m_date}${NC}" 9
    kv_row "$(t bk_f_host)"    "${DIM}${m_host}${NC}"                                         9
    kv_row "$(t bk_f_domain)"  "${WHITE}${m_dom:-—}${NC}"                                     9
    kv_row "$(t bk_f_ports)"   "${WHITE}DoH ${m_doh:-—} · DoT ${m_dot:-—}${NC}"               9
    echo ""
    log_success "$(t bk_certs_untouched)"

    # Откат назад опаснее отката вперёд: конфиг, написанный НОВОЙ версией,
    # может содержать ключи, которых старая не понимает, а миграции идут
    # только вперёд — обратной дороги в схеме не предусмотрено.
    if [ "$m_ver" != "?" ] && godns_version_lt "${GODNS_VERSION:-0}" "$m_ver"; then
        echo ""
        log_warning "$(tf bk_newer_warn "$m_ver" "${GODNS_VERSION:-?}")"
        log_dim "$(t bk_newer_hint)"
    fi

    echo ""
    if [ "$assume_yes" != "yes" ]; then
        if ! confirm "$(t bk_restore_ask)" n; then
            rm -rf "$work"
            log_info "$(t startup_cancelled)"
            return 0
        fi
    fi

    # ── страховка: копия ТЕКУЩЕГО состояния ─────────────────────────────
    # Восстановление — тоже перезапись. Без этой копии «восстановил не тот
    # архив» было бы необратимым.
    local safety=""
    if [ -f "$GODNS_CONFIG" ]; then
        safety=$(godns_backup_create "pre-restore") || safety=""
        if [ -n "$safety" ]; then
            log_dim "$(tf bk_safety_made "$safety")"
        else
            log_warning "$(t bk_safety_failed)"
            if [ "$assume_yes" != "yes" ]; then
                confirm "$(t bk_safety_continue)" n || { rm -rf "$work"; return 1; }
            fi
        fi
    fi

    # ── укладываем ──────────────────────────────────────────────────────
    mkdir -p "$(dirname "$GODNS_CONFIG")" 2>/dev/null || true
    if ! cp -f "$cfg_in" "$GODNS_CONFIG" 2>/dev/null; then
        rm -rf "$work"
        log_error "$(tf bk_write_failed "$GODNS_CONFIG")"
        return 1
    fi
    chmod 0600 "$GODNS_CONFIG" 2>/dev/null || true
    if declare -F _godns_cfg_cache_invalidate >/dev/null 2>&1; then
        _godns_cfg_cache_invalidate
    fi
    log_success "$(t bk_restored_config)"

    if [ -f "${base}/state/language" ]; then
        cp -f "${base}/state/language" "${GODNS_DIR}/.language" 2>/dev/null || true
        log_dim "$(t bk_restored_lang)"
    fi

    local has_manifest="no"
    if [ -f "${base}/manifest.json" ]; then
        has_manifest="yes"
    fi

    local _etc_existed="no" _etc_mode=""
    if [ -d "$GODNS_ETC" ]; then
        _etc_existed="yes"
        _etc_mode=$(stat -c '%a' "$GODNS_ETC" 2>/dev/null || stat -f '%Lp' "$GODNS_ETC" 2>/dev/null || printf '')
    fi

    if [ -d "${base}/state/etc-godns" ]; then
        # Never overwrite machine-local GitHub credentials, active Quick-Setup state,
        # or host-bound TLS material (tls/ip, tls/self, tls/acme), and never downgrade
        # an existing 0750 root:ssl-cert $GODNS_ETC back to 0700.
        rm -rf "${base}/state/etc-godns/tls" 2>/dev/null || true
        rm -f "${base}/state/etc-godns/github.env" \
              "${base}/state/etc-godns/setup.json" \
              "${base}/state/etc-godns/setup.lock" 2>/dev/null || true
        mkdir -p "$GODNS_ETC" 2>/dev/null || true
        cp -a "${base}/state/etc-godns/." "$GODNS_ETC/" 2>/dev/null || true
        find "$GODNS_ETC" -path "${GODNS_ETC}/tls" -prune -o -type d ! -path "$GODNS_ETC" -exec chmod 0700 {} + 2>/dev/null || true
        find "$GODNS_ETC" -path "${GODNS_ETC}/tls" -prune -o -type f -exec chmod 0600 {} + 2>/dev/null || true
        if [ "$_etc_existed" = "no" ]; then
            chmod 0700 "$GODNS_ETC" 2>/dev/null || true
        elif [ -d "${GODNS_ETC}/tls/ip" ]; then
            chmod "0${_etc_mode#0}" "$GODNS_ETC" 2>/dev/null || chmod 0750 "$GODNS_ETC" 2>/dev/null || true
        else
            case "$_etc_mode" in
                *50|*51|*70|*71|*55|*75) chmod "0${_etc_mode#0}" "$GODNS_ETC" 2>/dev/null || true ;;
                *) chmod 0700 "$GODNS_ETC" 2>/dev/null || true ;;
            esac
        fi
        log_dim "$(t bk_restored_etc)"
    fi

    # Restore explicit v1.1.0 data files (supports custom path overrides and guarantees 0600).
    # When restoring an older archive (with manifest.json) that did NOT contain one of these
    # files, remove any post-backup copy on disk so post-backup /dns/<token> users, custom
    # rules, or panel passwords do not remain active after rollback.
    local _rrel="" _rsrc="" _retc_src="" _rdst="" _rdir="" _pair=""
    for _pair in \
        "users.json:$(_bk_users_file)" \
        "filters/sources.json:$(_bk_filters_sources)" \
        "filters/custom.rules:$(_bk_filters_custom)" \
        "webui/password.json:$(_bk_webui_password)" \
        "webui/appearance.json:$(_bk_webui_appear)"
    do
        _rrel="${_pair%%:*}"
        _rdst="${_pair#*:}"
        _rsrc="${base}/state/${_rrel}"
        _retc_src="${base}/state/etc-godns/${_rrel}"
        [ -n "$_rdst" ] || continue
        _rdir=$(dirname "$_rdst")
        if [ -f "$_rsrc" ]; then
            mkdir -p "$_rdir" 2>/dev/null || true
            [ "$_rdir" != "$GODNS_ETC" ] && chmod 0700 "$_rdir" 2>/dev/null || true
            if cp -f "$_rsrc" "$_rdst" 2>/dev/null; then
                chmod 0600 "$_rdst" 2>/dev/null || true
            fi
        elif [ -f "$_retc_src" ]; then
            mkdir -p "$_rdir" 2>/dev/null || true
            [ "$_rdir" != "$GODNS_ETC" ] && chmod 0700 "$_rdir" 2>/dev/null || true
            if cp -f "$_retc_src" "$_rdst" 2>/dev/null; then
                chmod 0600 "$_rdst" 2>/dev/null || true
            fi
        elif [ "$has_manifest" = "yes" ]; then
            rm -f "$_rdst" 2>/dev/null || true
        fi
    done

    # SNI Proxy state: restore sni-config.json if present; when restoring a
    # pre-SNI archive (with manifest.json) that did NOT contain sni-config.json
    # and restored sni_proxy_enabled != "yes", purge any post-backup stale
    # sni-config.json and sni-domains.list on disk.
    local _bk_sni_conf="" _bk_sni_doms="" _bk_sni_cfg_en=""
    _bk_sni_conf="${GODNS_SNI_CONF:-${GODNS_SNI_CONFIG:-${GODNS_ETC}/sni-config.json}}"
    _bk_sni_doms="${GODNS_SNI_DOMAINS:-${GODNS_ETC}/sni-domains.list}"
    if [ -f "${base}/state/sni-config.json" ]; then
        mkdir -p "$(dirname "$_bk_sni_conf")" 2>/dev/null || true
        if cp -f "${base}/state/sni-config.json" "$_bk_sni_conf" 2>/dev/null; then
            chmod 0640 "$_bk_sni_conf" 2>/dev/null || true
        fi
    elif [ -f "${base}/state/etc-godns/sni-config.json" ]; then
        mkdir -p "$(dirname "$_bk_sni_conf")" 2>/dev/null || true
        if cp -f "${base}/state/etc-godns/sni-config.json" "$_bk_sni_conf" 2>/dev/null; then
            chmod 0640 "$_bk_sni_conf" 2>/dev/null || true
        fi
    elif [ "$has_manifest" = "yes" ]; then
        _bk_sni_cfg_en=$(config_get sni_proxy_enabled "no" 2>/dev/null) || _bk_sni_cfg_en="no"
        if [ "$_bk_sni_cfg_en" != "yes" ]; then
            rm -f "$_bk_sni_conf" "$_bk_sni_doms" 2>/dev/null || true
        fi
    fi

    # Restore query and per-user statistics snapshots when present in the archive.
    local _st_dir="${GODNS_STATS_DIR:-/var/lib/godns}"
    local _st_main="${GODNS_STATS_FILE:-${_st_dir}/stats.tsv}"
    local _st_users="${GODNS_USER_STATS_FILE:-${_st_dir}/user_stats.tsv}"
    local _spair="" _srel="" _sdst="" _ssrc=""
    for _spair in \
        "stats/stats.tsv:${_st_main}" \
        "stats/user_stats.tsv:${_st_users}"
    do
        _srel="${_spair%%:*}"
        _sdst="${_spair#*:}"
        _ssrc="${base}/state/${_srel}"
        if [ -f "$_ssrc" ] && [ -n "$_sdst" ]; then
            mkdir -p "$(dirname "$_sdst")" 2>/dev/null || true
            chmod 0751 "$(dirname "$_sdst")" 2>/dev/null || true
            if cp -f "$_ssrc" "$_sdst" 2>/dev/null; then
                chmod 0640 "$_sdst" 2>/dev/null || true
            fi
        fi
    done

    # Копия помнит, что бот и панель были включены, и возвращает их ключи
    # в /etc/godns — но САМИ юниты на этой машине могут быть не
    # установлены (архив приехал с другой). Молча оставлять оператора без
    # панели нельзя: config говорит «включено», а служба не стоит.
    if [ "$(config_get webui_enabled "no")" = "yes" ] \
       && ! webui_installed 2>/dev/null; then
        log_warning "$(t bk_restore_webui_absent)"
    fi
    # Признак «бот был» — bot_app_fingerprint: отдельного флага установки
    # бот в конфиг не пишет, а отпечаток кладёт при каждой сборке.
    if [ -n "$(config_get bot_app_fingerprint "")" ] \
       && ! godns_bot_installed 2>/dev/null; then
        log_warning "$(t bk_restore_bot_absent)"
    fi

    # Конфиг движка НЕ ставим на место. Это Lua, который исполнит служба;
    # архив мог приехать с чужой машины. Кладём рядом как справку и
    # перегенерируем настоящий из восстановленного config.json.
    if [ -f "${base}/engine/dnsdist.conf" ]; then
        local ref="$(_bk_engine_conf).from-backup"
        mkdir -p "$(dirname "$ref")" 2>/dev/null || true
        if cp -f "${base}/engine/dnsdist.conf" "$ref" 2>/dev/null; then
            chmod 0600 "$ref" 2>/dev/null || true
            log_dim "$(tf bk_engine_conf_kept "$ref")"
        fi
    fi

    rm -rf "$work"
    [ "$made_plain" = "yes" ] && rm -f "$tar_file" 2>/dev/null

    # ── схема ───────────────────────────────────────────────────────────
    # ГРАБЛИ: миграция звалась с ПУСТЫМ GODNS_MIGRATED_FROM, поэтому
    # ступени, закрытые гейтом `godns_migrated_from_before "X"`, не
    # выполнялись. А ниже godns_mark_applied штамповал в конфиг версию
    # КОДА, а не архива, — и следующий запуск видел «та же версия»,
    # молчаливый no-op, и гейтованные ступени не исполнялись уже НИКОГДА.
    # Развёрнутая копия от 0.13.0 под кодом 0.14.1 навсегда оставалась
    # немигрированной, а конфиг при этом утверждал, что он от 0.14.1.
    #
    # Версию архива знает манифест — он прочитан выше как m_ver.
    if declare -F godns_config_migrate >/dev/null 2>&1; then
        if [ "$m_ver" != "?" ] && [ -n "$m_ver" ]; then
            GODNS_MIGRATED_FROM="$m_ver"
            export GODNS_MIGRATED_FROM
        fi
        godns_config_migrate || log_warning "$(t bk_migrate_failed)"
    fi

    # Sync users_sha256 and recompile DNS filter tables from restored sources/custom.rules
    # (including clearing stale compiled tables when rolling back to a pre-user/pre-filter backup).
    local _bk_lib="" _usha=""
    _bk_lib="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}"
    if [ -f "$(_bk_users_file)" ] || [ -n "$(config_get users_sha256 "")" ]; then
        if ! declare -F users_sha256 >/dev/null 2>&1 && [ -n "$_bk_lib" ] && [ -r "${_bk_lib}/users.sh" ]; then
            # shellcheck source=/dev/null
            . "${_bk_lib}/users.sh" || true
        fi
        if declare -F users_sha256 >/dev/null 2>&1; then
            _usha=$(users_sha256 2>/dev/null) || _usha=""
            config_set users_sha256 "$_usha" || true
        fi
    fi
    local _fvar_check="${GODNS_FILTERS_VAR:-${GODNS_STATS_DIR:-/var/lib/godns}/filters}"
    if [ -f "$(_bk_filters_sources)" ] || [ -f "$(_bk_filters_custom)" ] \
       || [ -d "$_fvar_check" ] \
       || [ -n "$(config_get filters_sha256 "")" ] || [ "$(config_get filters_enabled "no")" = "yes" ]; then
        if [ -n "${GODNS_FILTERS_VAR:-}" ] || [ -w "/var/lib" ] 2>/dev/null; then
            if ! declare -F filters_compile >/dev/null 2>&1 && [ -n "$_bk_lib" ] && [ -r "${_bk_lib}/filters.sh" ]; then
                # shellcheck source=/dev/null
                . "${_bk_lib}/filters.sh" || true
            fi
            if declare -F filters_compile >/dev/null 2>&1; then
                filters_compile >/dev/null 2>&1 || true
            fi
        fi
    fi

    # ── сертификат: пути из архива могут указывать в никуда ─────────────
    # Ровно тот же класс, из-за которого goTelegram не восстанавливает код
    # из архива: чужой архив несёт чужую правду о системе. Здесь она
    # безобидна, но молча приводит к службе, которая не поднимется.
    local cert key cm=""
    cm=$(config_get cert_mode "") || cm=""
    cert=$(config_get cert_path "") || cert=""
    key=$(config_get key_path "")  || key=""
    if [ "$cm" = "ip" ]; then
        [ -n "$cert" ] || cert="${GODNS_ETC}/tls/ip/current/fullchain.pem"
        [ -n "$key" ]  || key="${GODNS_ETC}/tls/ip/current/privkey.pem"
    fi
    if [ -z "$cert" ] || [ ! -r "$cert" ] || [ -z "$key" ] || [ ! -r "$key" ]; then
        log_warning "$(tf bk_cert_missing_now "${cert:-—}")"
        log_dim "$(t bk_cert_missing_hint)"
        log_dim "$(t bk_cert_missing_hint_2)"
        log_success "$(t bk_restore_partial)"
        return 0
    fi

    # ── применяем ───────────────────────────────────────────────────────
    if ! declare -F engine_apply >/dev/null 2>&1; then
        log_success "$(t bk_restore_done_noapply)"
        return 0
    fi
    # Safe SNI restore ordering:
    # - When restored config disables SNI while godns-sni holds :443, stop
    #   godns-sni BEFORE engine_apply so dnsdist reclaims :443 cleanly.
    # - When restored config enables SNI and godns-sni is NOT active yet,
    #   deploy direct :443 dnsdist first (sni_proxy_enabled="no" -> engine_apply),
    #   then re-enable SNI and activate via sni_sync_after_reconfigure / sni_apply;
    #   if SNI activation fails, roll back explicitly so direct :443 dnsdist stands.
    local _bk_sni_en="" _bk_sni_active="no" _bk_apply_ok="no"
    _bk_sni_en=$(config_get sni_proxy_enabled "no" 2>/dev/null) || _bk_sni_en="no"
    if [ -n "$_bk_lib" ] && [ -r "${_bk_lib}/sni.sh" ] \
       && ! declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
        # shellcheck source=/dev/null
        . "${_bk_lib}/sni.sh" || true
    fi
    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null; then
        _bk_sni_active="yes"
    fi

    if [ "$_bk_sni_en" = "yes" ]; then
        if [ "$_bk_sni_active" != "yes" ]; then
            config_set sni_proxy_enabled "no" 2>/dev/null || true
            if engine_apply; then
                _bk_apply_ok="yes"
                config_set sni_proxy_enabled "yes" 2>/dev/null || true
                if [ "${GODNS_DIR:-/opt/godns}" = "/opt/godns" ] \
                   || [ "${GODNS_RESTORE_APPLY_UNITS:-0}" = "1" ]; then
                    if declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
                        if ! sni_sync_after_reconfigure; then
                            if declare -F sni_disable >/dev/null 2>&1; then
                                sni_disable >/dev/null 2>&1 || true
                            else
                                config_set sni_proxy_enabled "no" 2>/dev/null || true
                                engine_apply >/dev/null 2>&1 || true
                            fi
                        fi
                    elif declare -F sni_apply >/dev/null 2>&1; then
                        if ! sni_apply; then
                            if declare -F sni_disable >/dev/null 2>&1; then
                                sni_disable >/dev/null 2>&1 || true
                            else
                                config_set sni_proxy_enabled "no" 2>/dev/null || true
                                engine_apply >/dev/null 2>&1 || true
                            fi
                        fi
                    fi
                fi
            fi
        else
            if declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
                if sni_sync_after_reconfigure; then
                    _bk_apply_ok="yes"
                else
                    if declare -F sni_disable >/dev/null 2>&1; then
                        if sni_disable >/dev/null 2>&1; then
                            _bk_apply_ok="yes"
                        fi
                    else
                        config_set sni_proxy_enabled "no" 2>/dev/null || true
                        if command -v systemctl >/dev/null 2>&1; then
                            systemctl disable --now "${GODNS_SNI_UNIT:-godns-sni}" >/dev/null 2>&1 \
                                || systemctl stop "${GODNS_SNI_UNIT:-godns-sni}" >/dev/null 2>&1 || true
                        fi
                        if engine_apply; then
                            _bk_apply_ok="yes"
                        fi
                    fi
                fi
            elif engine_apply; then
                _bk_apply_ok="yes"
            fi
        fi
    else
        if [ "$_bk_sni_active" = "yes" ] && command -v systemctl >/dev/null 2>&1; then
            systemctl disable --now "${GODNS_SNI_UNIT:-godns-sni}" >/dev/null 2>&1 \
                || systemctl stop "${GODNS_SNI_UNIT:-godns-sni}" >/dev/null 2>&1 || true
        fi
        if engine_apply; then
            _bk_apply_ok="yes"
        fi
    fi

    if [ "$_bk_apply_ok" = "yes" ]; then
        declare -F godns_mark_applied >/dev/null 2>&1 && godns_mark_applied
        # Хук/страж перевыпуска сертификата из архива НЕ восстанавливается
        # (исполняемое из архива на место не кладём) — переоформляем заново
        # из дистрибутива: после восстановления на чистой машине его нет.
        if declare -F certs_setup_renewal_reaction >/dev/null 2>&1; then
            certs_setup_renewal_reaction \
                "$(config_get domain "")" "$(config_get cert_path "")" \
                || log_warning "$(t deploy_hook_failed)"
        fi

        # Re-apply firewall ports, auxiliary systemd timers (filters, backup,
        # logbudget/logrotate, stats), and WebUI listener sync from restored config.
        if [ "${GODNS_DIR:-/opt/godns}" = "/opt/godns" ] \
           || [ "${GODNS_RESTORE_APPLY_UNITS:-0}" = "1" ]; then
            if declare -F godns_fw_apply_ports >/dev/null 2>&1; then
                godns_fw_apply_ports || true
            fi
            if ! declare -F filters_schedule_set >/dev/null 2>&1 \
               && [ -n "$_bk_lib" ] && [ -r "${_bk_lib}/filters.sh" ]; then
                # shellcheck source=/dev/null
                . "${_bk_lib}/filters.sh" || true
            fi
            if declare -F filters_schedule_set >/dev/null 2>&1; then
                filters_schedule_set "$(config_get filters_schedule "off")" >/dev/null 2>&1 || true
            fi
            if declare -F godns_backup_schedule_set >/dev/null 2>&1; then
                godns_backup_schedule_set "$(config_get backup_schedule "off")" >/dev/null 2>&1 || true
            fi
            if ! declare -F godns_logs_apply_all >/dev/null 2>&1 \
               && [ -n "$_bk_lib" ] && [ -r "${_bk_lib}/logs.sh" ]; then
                # shellcheck source=/dev/null
                . "${_bk_lib}/logs.sh" || true
            fi
            if declare -F godns_logs_apply_all >/dev/null 2>&1; then
                godns_logs_apply_all >/dev/null 2>&1 || true
            fi
            if ! declare -F godns_stats_install >/dev/null 2>&1 \
               && [ -n "$_bk_lib" ] && [ -r "${_bk_lib}/stats.sh" ]; then
                # shellcheck source=/dev/null
                . "${_bk_lib}/stats.sh" || true
            fi
            if declare -F godns_stats_install >/dev/null 2>&1; then
                godns_stats_install >/dev/null 2>&1 || true
            fi
        fi
        declare -F webui_sync_after_reconfigure >/dev/null 2>&1 && webui_sync_after_reconfigure || true

        log_success "$(t bk_restore_done)"
        if declare -F godns_doh_url >/dev/null 2>&1; then
            log_dim "$(tf bk_restore_doh "$(godns_doh_url)")"
        fi
        return 0
    fi
    log_error "$(t bk_restore_apply_failed)"
    [ -n "$safety" ] && log_dim "$(tf bk_safety_hint "$safety")"
    return 1
}

# ═══════════════════════════════════════════════════════════════════════
# РАСПИСАНИЕ
# ═══════════════════════════════════════════════════════════════════════
godns_backup_calendar() {
    case "${1:-off}" in
        off)     printf '' ;;
        daily)   printf '*-*-* 04:20:00' ;;
        weekly)  printf 'Sun 04:20:00' ;;
        monthly) printf '*-*-01 04:20:00' ;;
        *) return 1 ;;
    esac
    return 0
}

# Каталог юнитов — переменной, а не константой: только так тест может
# доказать, что ExecStart отрендерился правильно. Юнит, который молча
# ничего не делает, неотличим от юнита, который работает: таймер срабатывает,
# служба «успешно» завершается, копий нет.
GODNS_SYSTEMD_DIR="${GODNS_SYSTEMD_DIR:-/etc/systemd/system}"

# Рендер юнитов отделён от systemctl намеренно: собственно текст юнита —
# чистая логика, и её надо проверять на фикстуре, без root и без systemd.
# _bk_render_units <файл службы> <файл таймера> <OnCalendar>
_bk_render_units() {
    local svc="${1:-}" tmr="${2:-}" calendar="${3:-}"
    local inst="${GODNS_INSTALLER_DIR:-/opt/godns-installer}"

    mkdir -p "$(dirname "$svc")" 2>/dev/null || true

    # only-if-changed: конфиг меняется, только когда оператор что-то
    # настроил. Без него ежедневный таймер за десять дней вытеснил бы
    # единственную полезную копию десятью одинаковыми.
    #
    # Своего [Install] у службы нет намеренно: её запускает таймер, и
    # `systemctl enable` на ней означал бы ещё один запуск при загрузке.
    cat > "$svc" <<SVC
[Unit]
Description=goDNS pro scheduled backup
After=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash -c 'set -u; . ${inst}/lib/common.sh; . ${inst}/lib/i18n.sh; . ${inst}/lib/backup.sh; load_language "\$(detect_language)" >/dev/null 2>&1 || true; godns_backup_create auto "" only-if-changed >/dev/null; godns_backup_prune'
SVC

    cat > "$tmr" <<TMR
[Unit]
Description=goDNS pro scheduled backup

[Timer]
OnCalendar=${calendar}
Persistent=true
RandomizedDelaySec=15m
Unit=${GODNS_BACKUP_TIMER}.service

[Install]
WantedBy=timers.target
TMR

    # Проверяем РЕЗУЛЬТАТ, а не код возврата: при нехватке места на диске
    # `cat >` завершается успешно, а файл остаётся обрезанным. Ровно тот же
    # приём, что с `[ -s ]` после tar в godns_backup_create.
    if [ ! -s "$svc" ] || [ ! -s "$tmr" ]; then
        rm -f "$svc" "$tmr" 2>/dev/null || true
        return 1
    fi
    return 0
}

godns_backup_schedule_set() {
    local freq="${1:-off}" calendar=""
    calendar=$(godns_backup_calendar "$freq") || {
        log_error "$(tf bk_sched_bad "$freq")"; return 1; }

    if ! command -v systemctl >/dev/null 2>&1; then
        log_warning "$(t bk_sched_no_systemd)"
        return 1
    fi

    local svc="${GODNS_SYSTEMD_DIR}/${GODNS_BACKUP_TIMER}.service"
    local tmr="${GODNS_SYSTEMD_DIR}/${GODNS_BACKUP_TIMER}.timer"

    if [ "$freq" = "off" ]; then
        systemctl disable --now "${GODNS_BACKUP_TIMER}.timer" >/dev/null 2>&1 || true
        # A copy already started by the timer keeps running after the timer
        # is gone; stop it before the unit files disappear under it.
        systemctl stop "${GODNS_BACKUP_TIMER}.service" >/dev/null 2>&1 || true
        rm -f "$tmr" "$svc" 2>/dev/null || true
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl reset-failed "${GODNS_BACKUP_TIMER}.timer" \
            "${GODNS_BACKUP_TIMER}.service" >/dev/null 2>&1 || true
        config_set backup_schedule "off" || true
        log_success "$(t bk_sched_off)"
        return 0
    fi

    _bk_ensure_dir "$GODNS_BACKUP_DIR" || return 1

    if ! _bk_render_units "$svc" "$tmr" "$calendar"; then
        log_error "$(t bk_sched_write_failed)"
        return 1
    fi

    systemctl daemon-reload >/dev/null 2>&1 || true
    if ! systemctl enable --now "${GODNS_BACKUP_TIMER}.timer" >/dev/null 2>&1; then
        log_error "$(t bk_sched_enable_failed)"
        return 1
    fi
    config_set backup_schedule "$freq" || true
    log_success "$(tf bk_sched_on "$freq" "$calendar")"
    return 0
}

godns_backup_schedule_status() {
    local freq
    freq=$(config_get backup_schedule "off") || freq="off"
    echo -e "  $(t bk_sched_current): ${WHITE}$(godns_backup_schedule_label "$freq")${NC}"
    if command -v systemctl >/dev/null 2>&1; then
        # `--no-pager` не убирает подсказку «Pass --all to see loaded but
        # inactive timers, too.» — она попадала в отчёт оператору как
        # непонятный служебный шум. Берём только строки самого таймера.
        #
        # И не только её: при нуле таймеров systemd всё равно печатает
        # английскую шапку `NEXT LEFT LAST PASSED UNIT ACTIVATES` — на
        # русском экране это выглядело как вылезший наружу служебный вывод.
        # Шапку узнаём по слову UNIT в строке заголовка.
        local rows=""
        rows=$(systemctl list-timers "${GODNS_BACKUP_TIMER}.timer" --no-pager 2>/dev/null \
            | grep -vE '^\s*$|Pass --all|^[0-9]+ timers listed|(^|[[:space:]])UNIT[[:space:]]+ACTIVATES') || rows=""
        if [ -n "$rows" ]; then
            printf '%s\n' "$rows"
        else
            echo -e "  ${DIM}$(t bk_sched_none)${NC}"
        fi
    fi
    return 0
}

# Значение конфига — машинное слово (off/daily/weekly/monthly). На экран оно
# попадало как есть: «Сейчас: off» посреди русского текста.
godns_backup_schedule_label() {
    case "$1" in
        daily)   t bk_sched_daily ;;
        weekly)  t bk_sched_weekly ;;
        monthly) t bk_sched_monthly ;;
        *)       t bk_sched_val_off ;;
    esac
}

# ═══════════════════════════════════════════════════════════════════════
# ИНТЕРАКТИВНЫЕ ОБЁРТКИ
# ═══════════════════════════════════════════════════════════════════════
godns_backup_interactive() {
    print_header "$(t bk_create_title)"
    echo -e "  ${DIM}$(t bk_create_note)${NC}"
    echo -e "  ${DIM}$(t bk_create_note_2)${NC}"
    echo ""

    local password="" p2=""
    # По умолчанию НЕТ: на сервере архив лежит в /root с правами 0600 —
    # ровно как оригиналы. Шифрование нужно тому, кто увезёт архив с
    # сервера, и спрашивать об этом надо честно, а не подразумевать.
    if confirm "$(t bk_encrypt_ask)" n; then
        echo -ne "  $(t bk_enter_pass): " >&2
        if ! IFS= read -rs password; then
            echo "" >&2
            log_info "$(t startup_cancelled)"
            return 1
        fi
        echo "" >&2
        echo -ne "  $(t bk_repeat_pass): " >&2
        if ! IFS= read -rs p2; then
            echo "" >&2
            log_info "$(t startup_cancelled)"
            return 1
        fi
        echo "" >&2
        if [ "$password" != "$p2" ]; then
            log_error "$(t bk_pass_mismatch)"
            return 1
        fi
        if [ "${#password}" -lt 8 ]; then
            log_error "$(t bk_pass_short)"
            return 1
        fi
        log_warning "$(t bk_pass_lost_warn)"
    fi

    local label=""
    echo -ne "  $(t bk_label_ask) " >&2
    godns_read_line || { echo "" >&2; return 1; }
    label="$GODNS_REPLY"

    local out=""
    out=$(godns_backup_create "$label" "$password") || out=""
    [ -n "$out" ] || return 1
    # ГРАБЛИ: прореживание внутри создания молчало (`>/dev/null 2>&1`), и
    # копии сверх лимита исчезали без единого слова — оператор насчитывал
    # одиннадцать архивов, создавал двенадцатый и получал десять, не зная,
    # что два старейших только что удалены навсегда. Отдельный пункт
    # «Проредить» при этом честно называет каждый удалённый. Создание
    # обязано говорить то же самое: тихая потеря копии — худшее, что может
    # сделать система резервного копирования.
    godns_backup_prune || true
    return 0
}

godns_backup_restore_interactive() {
    godns_backup_list || return 1

    local choice="" files="" f i=1 pick=""
    echo -ne "  $(t bk_pick_ask) " >&2
    read -r choice || { echo ""; return 0; }
    [ -z "$choice" ] && return 0
    [ "$choice" = "0" ] && return 0

    files=$(godns_backup_files) || files=""
    case "$choice" in
        ''|*[!0-9]*)
            if [ -f "$choice" ]; then pick="$choice"; fi
            ;;
        *)
            while IFS= read -r f; do
                [ -n "$f" ] || continue
                if [ "$i" -eq "$choice" ]; then pick="$f"; break; fi
                i=$((i + 1))
            done <<EOF
$files
EOF
            ;;
    esac

    if [ -z "$pick" ]; then
        log_warning "$(t bk_not_in_list)"
        return 1
    fi
    godns_backup_restore "$pick"
}
