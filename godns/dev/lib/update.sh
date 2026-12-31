#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — обновление поверх: определение, бэкап, миграция схемы, откат.
#
# ── Что именно должно пережить обновление ───────────────────────────────
# Секретный путь DoH и оба порта. Их смена — это не «неудобство»: клиенты
# настроены руками, по одному, и новый адрес им никто не разошлёт. Смена
# пути отваливает ВСЕХ разом и без сообщения — у клиента просто перестаёт
# работать интернет. Поэтому значения читаются в глобальные переменные ДО
# любой записи и сверяются ПОСЛЕ (godns_preserve_existing/_restore_preserved).
#
# ── Как install.sh участвует ────────────────────────────────────────────
#   install.sh  →  godns_update_prepare   (ДО подмены /opt/godns-installer:
#                                          копия снимается СТАРЫМ кодом,
#                                          пока он ещё на диске)
#   godns.sh    →  godns_update_finish    (при каждом старте; на совпадающих
#                                          версиях — молчаливый no-op)
#
# prepare необязателен: кто обновляется руками (git pull в каталог
# программы), prepare не вызовет вовсе. Поэтому гарантию «перед обновлением
# всегда есть копия» держит finish — он сам делает копию, если её нет.
#
# ── Версионирование схемы конфига ───────────────────────────────────────
# Два независимых числа, и это не дублирование:
#   GODNS_VERSION — версия ПРОГРАММЫ. Меняется каждый релиз.
#   GODNS_SCHEMA  — версия ФОРМАТА config.json. Меняется только когда
#                   ключ переименован, удалён или сменил смысл.
# Схема хранится в самом config.json (ключ `schema`). Миграция крутится
# ступенями: godns_migrate_step_<n> переводит схему n → n+1.
#
# Требует: lib/common.sh, lib/backup.sh (и, желательно, lib/i18n.sh).
# Ассоциативных массивов нет: файл обязан работать на bash 3.2.

if ! declare -F t >/dev/null 2>&1; then
    t()  { printf '%s' "$1"; }
    tf() {
        local _k="$1"; shift
        printf '%s' "$_k"
        if [ "$#" -gt 0 ]; then printf ' [%s]' "$*"; fi
        return 0
    }
fi

# Версия, С КОТОРОЙ обновляемся. Пусто — не обновление.
# Приём из goTelegram: миграции пишутся как
#     if godns_migrated_from_before "0.4.0"; then … fi
# — то есть гейт по версии, а не по факту существования файла.
GODNS_MIGRATED_FROM=""

# «Отчёт об обновлении был напечатан». Флаг нужен вызывающему: сразу после
# godns_update_finish главное меню делает clear, и «обновлено с X до Y,
# настройки сохранены» мелькнуло бы и исчезло — то самое сообщение, ради
# которого вся эта машинерия и написана. Пауза живёт в godns.sh: читать
# stdin ради оформления — не дело библиотеки, и тесты за это платят
# зависанием на `read`.
GODNS_UPDATE_SHOWN="no"

# Файл-указатель на копию, снятую перед обновлением. Живёт в нашем
# каталоге состояния, а не в /tmp: откат может понадобиться после
# перезагрузки.
_upd_marker_file() { printf '%s' "${GODNS_ETC}/.pre-update-backup"; }

# ── Хранилище ключа GitHub, ветки и статуса самообновления ──────────────
GODNS_GITHUB_ENV="${GODNS_GITHUB_ENV:-${GODNS_ETC}/github.env}"
GODNS_GOINSTALLER_ENV="${GODNS_GOINSTALLER_ENV:-/etc/goinstaller/github.env}"
GODNS_GOINSTALLER_TOK="${GODNS_GOINSTALLER_TOK:-/opt/goinstaller/.gh_token}"
GODNS_UPDATE_STATUS_FILE="${GODNS_UPDATE_STATUS_FILE:-/run/godns-self-update.json}"
GODNS_BOT_UPDATED_FILE="${GODNS_BOT_UPDATED_FILE:-${GODNS_BOT_STATE:-/opt/godns/bot/state}/updated.json}"
GODNS_API_BASE="${GODNS_API_BASE:-https://api.github.com}"
GODNS_RAW_BASE="${GODNS_RAW_BASE:-https://raw.githubusercontent.com}"
GODNS_SUBDIR="${GODNS_REPO_DIR:-godns/dev}"

# ═══════════════════════════════════════════════════════════════════════
# ЧТО ЗНАЧИТ «УЖЕ УСТАНОВЛЕНО»
# ═══════════════════════════════════════════════════════════════════════
# ГРАБЛИ, унаследованные из goTelegram (install.sh:1035) и адаптированные:
# там признаком «уже стоит» брали каталог, и человек на ЧИСТОЙ машине
# получал вопрос «продолжить обновление?». Гейтом сделали config.json —
# у них он пишется в самом конце установки.
#
# У НАС ПРОСТО КОПИРОВАТЬ ЭТОТ ГЕЙТ НЕЛЬЗЯ. config.json здесь создаёт уже
# save_language при первом запуске меню: язык выбирают ДО того, как
# что-нибудь установлено, и файл `{"language":"ru"}` появляется на
# абсолютно чистой машине. Гейт по существованию файла означал бы отчёт об
# обновлении и лишний архив у того, кто просто открыл меню.
#
# Признак настоящей установки — след мастера: выбранный домен (шаг 1) или
# штамп успешного применения. Языка мало.
godns_state_present() {
    [ -f "$GODNS_CONFIG" ] || return 1
    local v=""
    v=$(config_get applied_fingerprint "") || v=""
    [ -n "$v" ] && return 0
    v=$(config_get godns_version "") || v=""
    [ -n "$v" ] && return 0
    v=$(config_get domain "") || v=""
    [ -n "$v" ] || return 1
    # Домен есть, а штампа применения и версии нет. Так выглядят ДВА разных
    # состояния: установка старше привычки писать версию (движок стоит) и
    # ПРЕРВАННЫЙ мастер — домен и сертификат записаны шагом 1, до
    # развёртывания дело не дошло. ГРАБЛИ со стенда (0.32.0): во втором
    # случае следующий запуск печатал «Обновление 0.0.0 → …», снимал лишнюю
    # копию, показывал «что нового» за все версии и — главное — прятал пункт
    # «Быстрая установка»: довести установку из меню было нечем. Различаем
    # по движку: не установлен — это не установка, а недоделанный первый
    # шаг. Без загруженного движка (мост панели до engine_select) ответ
    # прежний — «стоит»: ошибочное «стоит» безопаснее ошибочного «чисто».
    if [ -n "${GODNS_ENGINE:-}" ] && declare -F engine_is_installed >/dev/null 2>&1; then
        if ! engine_is_installed 2>/dev/null; then return 1; fi
    fi
    return 0
}

# Какая версия стоит СЕЙЧАС. Источник ровно один — config.json, куда версия
# попадает в момент успешного применения (godns_mark_applied).
#
# Читать версию со СТАРОГО lib/common.sh на диске соблазнительно и вредно:
# godns_update_finish запускается уже ПОСЛЕ подмены каталога программы, и
# там этот файл содержит НОВУЮ версию. Такой «запасной источник» отвечал бы
# «стоит 0.2.0» на установке, где стоит 0.0.9, — то есть тихо отменял бы
# миграцию ровно тем, кому она нужна. Один честный источник лучше двух, из
# которых один врёт в половине вызовов.
#
# Конфиг без версии — установка старше самой привычки её писать. Возвращаем
# 0.0.0, чтобы гейты миграций сработали, а не молча пропустились.
godns_installed_version() {
    local v=""
    v=$(config_get godns_version "") || v=""
    [ -n "$v" ] || v="0.0.0"
    printf '%s' "$v"
    return 0
}

# fresh | same | upgrade | downgrade  — только в stdout, без логов.
godns_update_state() {
    if ! godns_state_present; then
        printf 'fresh'
        return 0
    fi
    local old new="${GODNS_VERSION:-0.0.0}"
    old=$(godns_installed_version) || old="0.0.0"
    if [ "$old" = "$new" ]; then
        printf 'same'
        return 0
    fi
    if godns_version_lt "$old" "$new"; then
        printf 'upgrade'
        return 0
    fi
    printf 'downgrade'
    return 0
}

# rc0, если обновляемся с версии СТАРШЕ указанной.
# Шаблон гейта миграции:  godns_migrated_from_before "0.4.0" && …
godns_migrated_from_before() {
    local want="${1:-}"
    [ -n "${GODNS_MIGRATED_FROM:-}" ] || return 1
    [ -n "$want" ] || return 1
    godns_version_lt "$GODNS_MIGRATED_FROM" "$want"
}

# ═══════════════════════════════════════════════════════════════════════
# СОХРАНИТЬ ЖИВЫЕ ЗНАЧЕНИЯ
# ═══════════════════════════════════════════════════════════════════════
# Результат — ТОЛЬКО в глобальных переменных. В goTelegram эта же функция
# однажды вызывалась через $(…), исполнялась в подоболочке, присваивания
# гибли вместе с ней, и «сохранение» молча не сохраняло ничего.
GODNS_KEPT_DOH_PATH=""
GODNS_KEPT_DOH_PORT=""
GODNS_KEPT_DOT_PORT=""
GODNS_KEPT_DOMAIN=""
GODNS_KEPT_BIND_IP=""
GODNS_KEPT_BIND_IP6=""

godns_preserve_existing() {
    GODNS_KEPT_DOH_PATH=$(config_get doh_path "") || GODNS_KEPT_DOH_PATH=""
    GODNS_KEPT_DOH_PORT=$(config_get doh_port "") || GODNS_KEPT_DOH_PORT=""
    GODNS_KEPT_DOT_PORT=$(config_get dot_port "") || GODNS_KEPT_DOT_PORT=""
    GODNS_KEPT_DOMAIN=$(config_get domain "")     || GODNS_KEPT_DOMAIN=""
    GODNS_KEPT_BIND_IP=$(config_get bind_ip "")   || GODNS_KEPT_BIND_IP=""
    GODNS_KEPT_BIND_IP6=$(config_get bind_ip6 "") || GODNS_KEPT_BIND_IP6=""
    return 0
}

# Сверка ПОСЛЕ миграции. Не «на всякий случай»: миграция пишет в тот же
# файл, и ошибка в ней стоила бы всех клиентов сразу. Восстанавливаем и
# говорим вслух — молчаливое исправление скрыло бы поломку миграции.
godns_restore_preserved() {
    local now="" fixed=0
    now=$(config_get doh_path "") || now=""
    if [ -n "$GODNS_KEPT_DOH_PATH" ] && [ "$now" != "$GODNS_KEPT_DOH_PATH" ]; then
        config_set doh_path "$GODNS_KEPT_DOH_PATH" || true
        fixed=1
    fi
    now=$(config_get doh_port "") || now=""
    if [ -n "$GODNS_KEPT_DOH_PORT" ] && [ "$now" != "$GODNS_KEPT_DOH_PORT" ]; then
        config_set doh_port "$GODNS_KEPT_DOH_PORT" || true
        fixed=1
    fi
    now=$(config_get dot_port "") || now=""
    if [ -n "$GODNS_KEPT_DOT_PORT" ] && [ "$now" != "$GODNS_KEPT_DOT_PORT" ]; then
        config_set dot_port "$GODNS_KEPT_DOT_PORT" || true
        fixed=1
    fi
    now=$(config_get domain "") || now=""
    if [ -n "$GODNS_KEPT_DOMAIN" ] && [ "$now" != "$GODNS_KEPT_DOMAIN" ]; then
        config_set domain "$GODNS_KEPT_DOMAIN" || true
        fixed=1
    fi
    now=$(config_get bind_ip "") || now=""
    if [ -n "$GODNS_KEPT_BIND_IP" ] && [ "$now" != "$GODNS_KEPT_BIND_IP" ]; then
        config_set bind_ip "$GODNS_KEPT_BIND_IP" || true
        fixed=1
    fi
    now=$(config_get bind_ip6 "") || now=""
    if [ -n "$GODNS_KEPT_BIND_IP6" ] && [ "$now" != "$GODNS_KEPT_BIND_IP6" ]; then
        config_set bind_ip6 "$GODNS_KEPT_BIND_IP6" || true
        fixed=1
    fi
    if [ "$fixed" -eq 1 ]; then
        log_warning "$(t upd_preserved_restored)"
        return 0
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# СХЕМА КОНФИГА
# ═══════════════════════════════════════════════════════════════════════
godns_config_schema() {
    local s=""
    s=$(config_get schema "") || s=""
    case "$s" in ''|*[!0-9]*) s="0" ;; esac
    printf '%s' "$s"
    return 0
}

# Ступень 0 → 1: первое версионирование формата.
#   secret_path → doh_path,  doh_domain → domain
# Старые ключи НЕ удаляем: lib/selftest.sh читает их как запасной вариант,
# и удаление сделало бы откат на предыдущую версию хуже, чем он есть.
godns_migrate_step_0() {
    local v=""
    v=$(config_get doh_path "") || v=""
    if [ -z "$v" ]; then
        v=$(config_get secret_path "") || v=""
        if [ -n "$v" ]; then
            config_set doh_path "${v#/}" || return 1
            log_dim "$(tf upd_moved_key "secret_path" "doh_path")"
        fi
    fi
    v=$(config_get domain "") || v=""
    if [ -z "$v" ]; then
        v=$(config_get doh_domain "") || v=""
        if [ -n "$v" ]; then
            config_set domain "$v" || return 1
            log_dim "$(tf upd_moved_key "doh_domain" "domain")"
        fi
    fi
    if [ -z "$(config_get engine "")" ]; then
        config_set engine "dnsdist" || return 1
    fi
    return 0
}

# Step 1 -> 2 (v1.1.0): safe defaults for DNS filter lists and per-user resolvers.
godns_migrate_step_1() {
    local usha=""
    if [ -z "$(config_get filters_enabled "")" ]; then
        config_set filters_enabled "no" || return 1
    fi
    if [ -z "$(config_get filters_action "")" ]; then
        config_set filters_action "nxdomain" || return 1
    fi
    if [ -z "$(config_get filters_schedule "")" ]; then
        config_set filters_schedule "off" || return 1
    fi
    if declare -F users_ensure_init >/dev/null 2>&1; then
        users_ensure_init >/dev/null 2>&1 || true
        if [ -z "$(config_get users_sha256 "")" ] && declare -F users_sha256 >/dev/null 2>&1; then
            usha=$(users_sha256 2>/dev/null) || usha=""
            if [ -n "$usha" ]; then
                config_set users_sha256 "$usha" || true
            fi
        fi
    fi
    if declare -F filters_ensure_init >/dev/null 2>&1; then
        if [ -n "${GODNS_FILTERS_VAR:-}" ] || [ -w "/var/lib" ] 2>/dev/null; then
            filters_ensure_init >/dev/null 2>&1 || true
            if [ -z "$(config_get filters_sha256 "")" ] && declare -F filters_compile >/dev/null 2>&1; then
                filters_compile >/dev/null 2>&1 || true
            fi
        fi
    fi
    return 0
}

# Крутим ступенями до текущей схемы. Ступень n переводит n → n+1.
godns_config_migrate() {
    local have want="${GODNS_SCHEMA:-1}" step
    have=$(godns_config_schema) || have="0"

    if [ "$have" -gt "$want" ] 2>/dev/null; then
        # Конфиг из будущего. Миграции идут только вперёд, и «понизить»
        # схему нечем. Трогать такой файл опаснее, чем оставить как есть.
        log_warning "$(tf upd_schema_future "$have" "$want")"
        return 1
    fi
    if [ "$have" -eq "$want" ] 2>/dev/null; then
        return 0
    fi

    step="$have"
    while [ "$step" -lt "$want" ] 2>/dev/null; do
        if declare -F "godns_migrate_step_${step}" >/dev/null 2>&1; then
            if ! "godns_migrate_step_${step}"; then
                log_error "$(tf upd_schema_step_failed "$step" "$((step + 1))")"
                return 1
            fi
        fi
        step=$((step + 1))
    done

    config_set schema "$want" || return 1
    log_dim "$(tf upd_schema_done "$have" "$want")"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# НОРМАЛИЗАЦИЯ — НА ЛЮБОМ ОБНОВЛЕНИИ, БЕЗ ВЕРСИОННОГО ГЕЙТА
# ═══════════════════════════════════════════════════════════════════════
# ГРАБЛИ (goTelegram install.sh:1014): нормализацию однажды спрятали за
# `_ver_lt "$MIGRATED_FROM" "2.7.4"` — и гейт отсёк ровно всех живых
# пользователей, потому что все они были новее. Приводить состояние к
# текущей модели надо на КАЖДОМ обновлении; гейт по версии — только для
# правок, осмысленных ровно для одной старой версии.
godns_migrate_normalize() {
    local st_dir="${GODNS_STATS_DIR:-/var/lib/godns}"
    local st_tmpf="${GODNS_STATS_TMPFILES:-/etc/tmpfiles.d/godns-stats.conf}"
    local wunit="${GODNS_WEBUI_UNIT_DIR:-/etc/systemd/system}/${GODNS_WEBUI_UNIT:-godns-web}.service"
    local wpw="${GODNS_WEB_PASSWORD_FILE:-${GODNS_ETC:-/etc/godns}/webui/password.json}"
    local fp=""
    # Ensure /var/lib/godns keeps 0751 traversal so _dnsdist can read filters/*.txt
    # across upgrades and reboots (legacy v1.0.1 tmpfiles wrote 0750).
    if [ -d "$st_dir" ] && [ -w "$st_dir" ] 2>/dev/null; then
        chmod 0751 "$st_dir" 2>/dev/null || true
    fi
    if [ -f "$st_tmpf" ] && [ -w "$st_tmpf" ] 2>/dev/null; then
        if grep -q ' 0750 root root ' "$st_tmpf" 2>/dev/null; then
            python3 -c '
import sys
p = sys.argv[1]
txt = open(p, "r", encoding="utf-8").read().replace(" 0750 root root ", " 0751 root root ")
open(p, "w", encoding="utf-8").write(txt)
' "$st_tmpf" 2>/dev/null || true
            chmod 0644 "$st_tmpf" 2>/dev/null || true
        fi
    fi
    # Pre-v1.1.0 WebUI upgrades may have an active godns-web unit with no
    # password.json yet; flag pending and issue initial password when ready.
    if [ -f "$wunit" ] && [ ! -s "$wpw" ]; then
        config_set webui_password_pending "yes" || true
        if declare -F webui_issue_pending_password >/dev/null 2>&1; then
            webui_issue_pending_password || true
        fi
    fi
    # Отпечаток применённого хешируется по фиксированному набору полей.
    # Стоит набору поменяться в новой версии — и панель у всех, кто
    # обновился, показывает «есть непринятые изменения», хотя никто ничего
    # не менял. Обновляем только applied_fingerprint (не godns_version — её
    # штампует финал godns_update_finish после reapply и проверки службы).
    if declare -F engine_is_running >/dev/null 2>&1 \
       && declare -F godns_config_fingerprint >/dev/null 2>&1; then
        if engine_is_running && godns_config_drifted; then
            fp=$(godns_config_fingerprint) || fp=""
            if [ -n "$fp" ]; then
                config_set applied_fingerprint "$fp" || true
                log_dim "$(t upd_fingerprint_refreshed)"
            fi
        fi
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ПЕРЕД ОБНОВЛЕНИЕМ  (зовёт install.sh, пока старый код ещё на диске)
# ═══════════════════════════════════════════════════════════════════════
godns_update_prepare() {
    local state old new="${GODNS_VERSION:-?}"
    state=$(godns_update_state) || state="fresh"

    if [ "$state" = "fresh" ]; then
        log_dim "$(t upd_fresh)"
        return 0
    fi

    old=$(godns_installed_version) || old="?"
    if [ "$state" = "same" ]; then
        # Переустановка той же версии — не обновление. Отдельная копия на
        # каждый повторный запуск установщика засорила бы хранилище и
        # вытеснила бы полезные архивы.
        log_dim "$(tf upd_same "$new")"
        return 0
    fi

    if [ "$state" = "downgrade" ]; then
        log_warning "$(tf upd_downgrade "$old" "$new")"
    else
        log_info "$(tf upd_detected "$old" "$new")"
    fi

    local arc=""
    arc=$(godns_backup_create "pre-update-${old}") || arc=""
    if [ -z "$arc" ]; then
        # Нет копии — нет обновления. В goTelegram провал tar однажды
        # проглатывался, и конфиг переписывался без возможности отката.
        log_error "$(t upd_backup_failed)"
        return 1
    fi

    _upd_ensure_etc_dir "$GODNS_ETC" || true
    printf '%s\n' "$arc" > "$(_upd_marker_file)" 2>/dev/null || true
    chmod 0600 "$(_upd_marker_file)" 2>/dev/null || true

    config_set previous_version "$old" || true
    godns_backup_prune >/dev/null 2>&1 || true

    log_success "$(tf upd_backup_ok "$arc")"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ПОСЛЕ ОБНОВЛЕНИЯ  (зовёт godns.sh при каждом старте)
# ═══════════════════════════════════════════════════════════════════════
# Конфиг движка перерисовать НОВЫМ кодом — на каждом обновлении, без гейта
# по версии. Рендер меняется почти в каждом выпуске, а служба крутила бы
# старый файл, пока оператор что-нибудь не поменяет: так исправление
# 0.32.0 (поштучный лимит вместо бана) не доехало бы ни до одного из тех,
# у кого роутеры сидели под баном. Только если конфигурация уже
# применялась (есть applied_fingerprint): на недонастроенной установке
# применять нечего. Неудача — не повод рвать обновление: старый конфиг
# остаётся на месте (dnsdist_apply меняет файл только после проверки).
godns_update_reapply() {
    GODNS_REAPPLY_DONE="no"
    declare -F engine_is_installed >/dev/null 2>&1 || return 0
    declare -F engine_apply        >/dev/null 2>&1 || return 0
    local fp="" sni_en="" _upd_sni_lib=""
    fp=$(config_get applied_fingerprint "") || fp=""
    [ -n "$fp" ] || return 0
    engine_is_installed || return 0
    sni_en=$(config_get sni_proxy_enabled "no" 2>/dev/null) || sni_en="no"
    if [ "$sni_en" = "yes" ]; then
        _upd_sni_lib="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}/sni.sh"
        if ! declare -F sni_sync_after_reconfigure >/dev/null 2>&1 && [ -r "$_upd_sni_lib" ]; then
            # shellcheck source=/dev/null
            . "$_upd_sni_lib" || true
        fi
    fi
    # Нечего перерисовывать — не перезапускаем: обновление ради README не
    # должно рвать соединения клиентов (урок «ничего не изменилось — не
    # повод применять»). Сравниваются строки Lua, без заголовка с датой.
    if declare -F engine_config_is_current >/dev/null 2>&1 && engine_config_is_current; then
        if declare -F engine_sync_aux >/dev/null 2>&1; then
            engine_sync_aux || true
        fi
        if [ "$sni_en" = "yes" ] && declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
            sni_sync_after_reconfigure || true
        fi
        if declare -F godns_config_fingerprint >/dev/null 2>&1; then
            config_set applied_fingerprint "$(godns_config_fingerprint)" || true
        fi
        log_dim "$(t upd_reapply_same)"
        return 0
    fi
    GODNS_REAPPLY_DONE="yes"
    log_info "$(t upd_reapply)"
    if [ "$sni_en" = "yes" ] && declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
        if sni_sync_after_reconfigure; then
            if declare -F godns_config_fingerprint >/dev/null 2>&1; then
                config_set applied_fingerprint "$(godns_config_fingerprint)" || true
            fi
            log_success "$(t upd_reapply_ok)"
            return 0
        fi
    elif engine_apply; then
        if declare -F godns_config_fingerprint >/dev/null 2>&1; then
            config_set applied_fingerprint "$(godns_config_fingerprint)" || true
        fi
        log_success "$(t upd_reapply_ok)"
        return 0
    fi
    # Провал — дрейф настоящий: служба осталась на старом конфиге. Штамп к
    # этому моменту уже пересчитан нормализацией (она идёт раньше и обязана
    # идти раньше восстановления портов), поэтому метку ставим явно:
    # значение, которое ни с одним отпечатком не совпадёт. «Настройки DNS»
    # увидят непринятые изменения и применят при первом же действии.
    config_set applied_fingerprint "reapply-failed-${GODNS_VERSION:-?}" || true
    log_error "$(t upd_reapply_failed)"
    return 0
}

# Combined digest of /opt/godns/sni app code + godns-sni.service unit file so
# upgrades detect when godns-sni MUST be restarted (not merely SIGHUP-reloaded).
_upd_sni_digest() {
    local app_dir="${1:-${GODNS_SNI_APP_DIR:-${GODNS_DIR:-/opt/godns}/sni}}"
    local unit_f="${2:-${GODNS_SNI_UNIT_DIR:-/etc/systemd/system}/${GODNS_SNI_UNIT:-godns-sni}.service}"
    local app_fp="" unit_fp=""
    app_fp=$(godns_app_fingerprint "$app_dir" 2>/dev/null) || app_fp=""
    if [ -r "$unit_f" ]; then
        if command -v sha256sum >/dev/null 2>&1; then
            unit_fp=$(sha256sum "$unit_f" 2>/dev/null | awk '{print $1}') || unit_fp=""
        elif command -v shasum >/dev/null 2>&1; then
            unit_fp=$(shasum -a 256 "$unit_f" 2>/dev/null | awk '{print $1}') || unit_fp=""
        else
            unit_fp=$(cksum < "$unit_f" 2>/dev/null | awk '{print $1":"$2}') || unit_fp=""
        fi
    fi
    printf '%s|%s' "$app_fp" "$unit_fp"
    return 0
}

# Sync sni_proxy.py / sni_catalog.py + godns-sni.service unit and restart
# godns-sni BEFORE Step 6 liveness verification whenever code/unit changed or
# unit is inactive. Returns 7 on sni_down so godns_self_update rolls back cleanly.
_upd_sync_and_restart_sni() {
    local force_restart="${1:-no}"
    local sni_dir="${GODNS_SNI_APP_DIR:-${GODNS_DIR:-/opt/godns}/sni}"
    local sni_unit="${GODNS_SNI_UNIT:-godns-sni}"
    local sni_unit_f="${GODNS_SNI_UNIT_DIR:-/etc/systemd/system}/${sni_unit}.service"
    local sni_en="no" sni_before="" sni_after="" sni_lib="" need_restart="no"
    local att=0 sni_up="no" dom_state="unchanged"

    sni_en=$(config_get sni_proxy_enabled no 2>/dev/null) || sni_en="no"
    [ -d "$sni_dir" ] || [ "$sni_en" = "yes" ] || return 0

    sni_before=$(_upd_sni_digest "$sni_dir" "$sni_unit_f")
    sni_lib="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}/sni.sh"
    if ! declare -F sni_sync_app >/dev/null 2>&1 && [ -r "$sni_lib" ]; then
        # shellcheck source=/dev/null
        . "$sni_lib" || true
    fi
    if declare -F sni_sync_app >/dev/null 2>&1; then
        sni_sync_app || true
    fi
    if [ "$sni_en" = "yes" ] && declare -F sni_write_unit >/dev/null 2>&1; then
        sni_write_unit >/dev/null 2>&1 || true
    fi
    if [ "$sni_en" = "yes" ] && declare -F sni_refresh_compiled_domains >/dev/null 2>&1; then
        dom_state=$(sni_refresh_compiled_domains 2>/dev/null) || dom_state="unchanged"
        dom_state="${dom_state%%$'\n'*}"
        if [ "$dom_state" = "changed" ]; then
            need_restart="yes"
            if declare -F _sni_apply_engine >/dev/null 2>&1; then
                _sni_apply_engine >/dev/null 2>&1 || true
            elif declare -F engine_apply >/dev/null 2>&1; then
                engine_apply >/dev/null 2>&1 || true
            fi
        fi
    fi
    sni_after=$(_upd_sni_digest "$sni_dir" "$sni_unit_f")
    if [ "$force_restart" = "yes" ] || [ "$sni_before" != "$sni_after" ]; then
        need_restart="yes"
    fi

    [ "$sni_en" = "yes" ] || return 0

    if [ "$need_restart" = "yes" ] \
       || { command -v systemctl >/dev/null 2>&1 && ! systemctl is-active --quiet "$sni_unit" 2>/dev/null; }; then
        if command -v systemctl >/dev/null 2>&1; then
            systemctl daemon-reload >/dev/null 2>&1 || true
            if systemctl restart "$sni_unit" >/dev/null 2>&1; then
                for att in 1 2 3; do
                    if declare -F sni_status >/dev/null 2>&1; then
                        [ "$(sni_status 2>/dev/null)" = "running" ] && { sni_up="yes"; break; }
                    elif systemctl is-active --quiet "$sni_unit" 2>/dev/null; then
                        sni_up="yes"; break
                    fi
                    [ "$att" -lt 3 ] && sleep 1
                done
            fi
            if [ "$sni_up" != "yes" ]; then
                return 7
            fi
        fi
    fi
    return 0
}

godns_update_finish() {
    local state old new="${GODNS_VERSION:-?}" _sni_rc=0
    local _sni_pre_dir="" _sni_pre_uf="" _sni_pre_dig="" _sni_post_dig="" _sni_changed="no"
    state=$(godns_update_state) || state="fresh"

    # Молчаливый no-op — это ТРЕБОВАНИЕ, а не оптимизация. В goTelegram
    # чистая установка той же версии выходила из миграции, не поставив
    # маркер, и человек при каждом заходе видел «Миграция состояния…»,
    # вопрос «продолжить обновление?» и лишний архив на диске.
    # Единственное исключение для `same`: если служба работает, оператор
    # НЕ вносил непринятых правок (! godns_config_drifted), но шаблон
    # движка в дистрибутиве обновился (! engine_config_is_current) —
    # перерисовываем dnsdist.conf новым шаблоном без лишней копии.
    case "$state" in
        fresh) return 0 ;;
        same)
            if declare -F engine_is_running >/dev/null 2>&1 \
               && declare -F engine_config_is_current >/dev/null 2>&1 \
               && declare -F godns_config_drifted >/dev/null 2>&1 \
               && [ -n "$(config_get applied_fingerprint "")" ] \
               && engine_is_running \
               && ! godns_config_drifted \
               && ! engine_config_is_current; then
                GODNS_UPDATE_SHOWN="yes"
                godns_update_reapply
            elif declare -F engine_is_installed >/dev/null 2>&1 \
               && declare -F engine_config_is_current >/dev/null 2>&1 \
               && [ -n "$(config_get applied_fingerprint "")" ] \
               && engine_is_installed \
               && engine_config_is_current; then
                if declare -F engine_sync_aux >/dev/null 2>&1; then
                    engine_sync_aux || true
                fi
            fi
            _sni_rc=0
            _upd_sync_and_restart_sni "no" || _sni_rc=$?
            if [ "$_sni_rc" -eq 7 ]; then
                log_error "$(t upd_service_down)"
                if [ "${GODNS_SELF_UPDATE:-0}" = "1" ]; then
                    return 7
                fi
                return 1
            fi
            return 0
            ;;
    esac

    old=$(godns_installed_version) || old="0.0.0"
    GODNS_MIGRATED_FROM="$old"

    # Флаг поднимаем ЗДЕСЬ, а не после отчёта: пауза нужна и тогда, когда
    # обновление сорвалось на середине. Иначе сообщение об ошибке стёр бы
    # clear в show_dashboard — то есть громче всего молчали бы как раз в
    # том случае, ради которого всё и написано.
    GODNS_UPDATE_SHOWN="yes"

    print_header "$(t upd_title)"
    if [ "$state" = "downgrade" ]; then
        log_warning "$(tf upd_downgrade "$old" "$new")"
    else
        log_info "$(tf upd_detected "$old" "$new")"
    fi

    # Гарантия «перед обновлением всегда есть копия». prepare зовёт только
    # install.sh; тот, кто обновился руками, до сюда доходит без копии.
    local arc=""
    arc=$(_upd_recorded_backup) || arc=""
    if [ -z "$arc" ]; then
        arc=$(godns_backup_create "pre-update-${old}") || arc=""
        if [ -z "$arc" ]; then
            log_error "$(t upd_backup_failed)"
            log_warning "$(t upd_aborted)"
            return 1
        fi
        mkdir -p "$GODNS_ETC" 2>/dev/null || true
        printf '%s\n' "$arc" > "$(_upd_marker_file)" 2>/dev/null || true
        chmod 0600 "$(_upd_marker_file)" 2>/dev/null || true
        log_success "$(tf upd_backup_ok "$arc")"
    else
        log_dim "$(tf upd_backup_reused "$arc")"
    fi

    # Значения, потеря которых отваливает всех клиентов, — в глобальные
    # переменные ДО первой записи.
    godns_preserve_existing

    # Run normalize before config_migrate so /var/lib/godns permissions (0751)
    # and pre-v1.1.0 WebUI password flags are set before schema steps run.
    godns_migrate_normalize

    if ! godns_config_migrate; then
        log_error "$(t upd_migrate_failed)"
        log_warning "$(tf upd_migrate_hint "$arc")"
        return 1
    fi
    godns_restore_preserved

    _sni_pre_dir="${GODNS_SNI_APP_DIR:-${GODNS_DIR:-/opt/godns}/sni}"
    _sni_pre_uf="${GODNS_SNI_UNIT_DIR:-/etc/systemd/system}/${GODNS_SNI_UNIT:-godns-sni}.service"
    _sni_pre_dig=$(_upd_sni_digest "$_sni_pre_dir" "$_sni_pre_uf")
    if [ -d "$_sni_pre_dir" ] \
       || [ "$(config_get sni_proxy_enabled no 2>/dev/null || printf 'no')" = "yes" ]; then
        local _upd_sni_app_lib="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}/sni.sh"
        if ! declare -F sni_sync_app >/dev/null 2>&1 && [ -r "$_upd_sni_app_lib" ]; then
            # shellcheck source=/dev/null
            . "$_upd_sni_app_lib" || true
        fi
        if declare -F sni_sync_app >/dev/null 2>&1; then
            sni_sync_app || true
        fi
        if [ "$(config_get sni_proxy_enabled no 2>/dev/null || printf 'no')" = "yes" ] \
           && declare -F sni_write_unit >/dev/null 2>&1; then
            sni_write_unit >/dev/null 2>&1 || true
        fi
    fi
    _sni_post_dig=$(_upd_sni_digest "$_sni_pre_dir" "$_sni_pre_uf")
    if [ "$_sni_pre_dig" != "$_sni_post_dig" ]; then
        _sni_changed="yes"
    fi

    if [ "$_sni_changed" = "yes" ]; then
        GODNS_SNI_FORCE_RESTART=1 godns_update_reapply
    else
        godns_update_reapply
    fi

    _sni_rc=0
    _upd_sync_and_restart_sni "$_sni_changed" || _sni_rc=$?
    if [ "$_sni_rc" -eq 7 ]; then
        log_error "$(t upd_service_down)"
        if [ "${GODNS_SELF_UPDATE:-0}" = "1" ]; then
            return 7
        fi
        godns_rollback_offer "$arc"
        return 1
    fi

    # Обновилось ≠ работает. Молчать об упавшей службе нельзя: оператор
    # уйдёт в уверенности, что всё поднялось, а клиенты уже отвалились.
    #
    # Но ПЕРЕД предложением отката — одна попытка применить конфигурацию
    # НОВЫМ кодом. Обновление часто ставят именно потому, что старый рендер
    # был сломан (Unbound на 127.0.0.1:53 ронял службу после зелёной
    # проверки — починено в 0.17.2); откат в этой ситуации — то же самое
    # лекарство, от которого уже плохо: старая версия несёт тот же баг.
    # Не помогло применение — тогда честно предлагаем откат, как раньше.
    if declare -F engine_is_installed >/dev/null 2>&1 \
       && declare -F engine_is_running >/dev/null 2>&1; then
        if engine_is_installed && ! engine_is_running; then
            log_warning "$(t upd_service_down_retry)"
            # Перерисовка выше уже пробовала применить новым кодом и не
            # смогла — вторая попытка даст ту же ошибку и второй рестарт;
            # сразу к откату (ревью 0.32.0).
            if [ "${GODNS_REAPPLY_DONE:-no}" != "yes" ] \
               && declare -F engine_apply >/dev/null 2>&1; then
                engine_apply || true
            fi
            if engine_is_running; then
                log_success "$(t upd_service_down_fixed)"
            else
                log_error "$(t upd_service_down)"
                if [ "${GODNS_SELF_UPDATE:-0}" != "1" ]; then
                    godns_rollback_offer "$arc"
                fi
                return 1
            fi
        fi
    fi

    # Stamp new version only after migration, reapply, and liveness check pass.
    config_set godns_version "$new" || true
    config_set previous_version "$old" || true

    godns_update_report "$old" "$new"
    if [ "$state" = "upgrade" ]; then
        godns_update_changelog
    fi

    # Маркер снимаем: он выполнил роль (провёл откат, если бы служба не
    # встала). ГРАБЛИ: он жил до следующего обновления, и install.sh взводил
    # по нему «перенос доделается при первом запуске» при переустановке ТОЙ
    # ЖЕ версии — переноса нет, finish на same молчит. Плюс маркер уезжал
    # в бекап и оживал на чужой машине.
    rm -f "$(_upd_marker_file)" 2>/dev/null || true

    godns_backup_prune >/dev/null 2>&1 || true
    return 0
}

# Путь к записанной копии — только если файл действительно на месте.
_upd_recorded_backup() {
    local f p=""
    f=$(_upd_marker_file)
    [ -r "$f" ] || { printf ''; return 0; }
    p=$(head -n1 "$f" 2>/dev/null) || p=""
    p="${p%%$'\n'*}"
    if [ -n "$p" ] && [ -f "$p" ]; then
        printf '%s' "$p"
        return 0
    fi
    printf ''
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ОТЧЁТ ОПЕРАТОРУ
# ═══════════════════════════════════════════════════════════════════════
# Обновление, о котором не отчитались, читается как «что-то произошло».
# Показываем именно то, из-за чего человек волнуется: путь и порты целы.
godns_update_report() {
    local old="${1:-?}" new="${2:-?}"
    local dom path path_disp doh dot free_443_ip=""

    dom=$(config_get domain "")   || dom=""
    if [ -z "$dom" ]; then
        dom=$(config_get cert_host "") || dom=""
    fi
    path=$(config_get doh_path "") || path=""
    doh=$(config_get doh_port "") || doh=""
    dot=$(config_get dot_port "") || dot=""
    while [ "${path#/}" != "$path" ]; do path="${path#/}"; done
    if [ -n "$path" ]; then path_disp="/${path}"; else path_disp="—"; fi

    echo ""
    echo -e "  ${GREEN}${BOLD}$(tf upd_done "$old" "$new")${NC}"
    print_rule
    kv_row "$(t upd_kept_domain)" "${WHITE}${dom:-—}${NC}"                      17
    kv_row "$(t upd_kept_ports)"  "${WHITE}DoH ${doh:-—} · DoT ${dot:-—}${NC}"   17
    kv_row "$(t upd_kept_path)"   "${WHITE}${path_disp}${NC}"                    17
    if declare -F godns_doh_url >/dev/null 2>&1; then
        local url; url=$(godns_doh_url) || url=""
        if [ -n "$url" ]; then kv_row "$(t upd_kept_url)" "${WHITE}${url}${NC}" 17; fi
    fi
    print_rule
    echo -e "  ${DIM}$(t upd_clients_note)${NC}"
    if declare -F godns_multi_ip_free_443 >/dev/null 2>&1; then
        free_443_ip=$(godns_multi_ip_free_443 2>/dev/null) || free_443_ip=""
    fi
    if [ -n "$free_443_ip" ]; then
        echo -e "  ${CYAN}★ $(tf multi_ip_443_tip "$free_443_ip")${NC}"
    fi
    echo ""
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ЧТО НОВОГО
# ═══════════════════════════════════════════════════════════════════════
# Гейт по версии здесь на своём месте — в отличие от нормализации, где он
# однажды отсёк всех живых пользователей. «Что нового» по определению
# относительно ТОЙ версии, с которой человек обновляется: строки про 0.1.0
# не нужны тому, кто идёт с 0.1.0 на 0.2.0.
#
# Новый релиз — новый блок сверху, гейт на СВОЮ версию. Ничего удалять не
# надо: тот, кто перепрыгнул три версии, увидит все три блока.
godns_update_changelog() {
    local shown=0

    echo ""
    echo -e "  ${BOLD}${WHITE}$(t upd_changes_title)${NC}"
    if godns_migrated_from_before "1.3.12"; then
        echo -e "  ${DIM}1.3.12${NC}"
        echo -e "    • $(t upd_ch_1312_warp)"
        echo -e "    • $(t upd_ch_1312_audit)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.10"; then
        echo -e "  ${DIM}1.3.10${NC}"
        echo -e "    • $(t upd_ch_1310_gemini)"
        echo -e "    • $(t upd_ch_1310_cgnat)"
        echo -e "    • $(t upd_ch_1310_geo)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.9"; then
        echo -e "  ${DIM}1.3.9${NC}"
        echo -e "    • $(t upd_ch_139_blocks)"
        echo -e "    • $(t upd_ch_139_deploy)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.8"; then
        echo -e "  ${DIM}1.3.8${NC}"
        echo -e "    • $(t upd_ch_138_ttl)"
        echo -e "    • $(t upd_ch_138_login)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.7"; then
        echo -e "  ${DIM}1.3.7${NC}"
        echo -e "    • $(t upd_ch_137_catalog)"
        echo -e "    • $(t upd_ch_137_hybrid)"
        echo -e "    • $(t upd_ch_137_ux)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.6"; then
        echo -e "  ${DIM}1.3.6${NC}"
        echo -e "    • $(t upd_ch_136_update)"
        echo -e "    • $(t upd_ch_136_coex)"
        echo -e "    • $(t upd_ch_136_ubuntu)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.5"; then
        echo -e "  ${DIM}1.3.5${NC}"
        echo -e "    • $(t upd_ch_135_cockpit)"
        echo -e "    • $(t upd_ch_135_sni_cli)"
        echo -e "    • $(t upd_ch_135_analytics)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.4"; then
        echo -e "  ${DIM}1.3.4${NC}"
        echo -e "    • $(t upd_ch_134_sni)"
        echo -e "    • $(t upd_ch_134_stats)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.3"; then
        echo -e "  ${DIM}1.3.3${NC}"
        echo -e "    • $(t upd_ch_133_analytics)"
        echo -e "    • $(t upd_ch_133_live)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.2"; then
        echo -e "  ${DIM}1.3.2${NC}"
        echo -e "    • $(t upd_ch_132_ui)"
        echo -e "    • $(t upd_ch_132_setup)"
        echo -e "    • $(t upd_ch_132_ssh)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.1"; then
        echo -e "  ${DIM}1.3.1${NC}"
        echo -e "    • $(t upd_ch_131_multiip)"
        echo -e "    • $(t upd_ch_131_neighbours)"
        echo -e "    • $(t upd_ch_131_goinstaller)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.3.0"; then
        echo -e "  ${DIM}1.3.0${NC}"
        echo -e "    • $(t upd_ch_130_quicksetup)"
        echo -e "    • $(t upd_ch_130_ipcert)"
        echo -e "    • $(t upd_ch_130_selfupdate)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.2.0"; then
        echo -e "  ${DIM}1.2.0${NC}"
        echo -e "    • $(t upd_ch_120_engine)"
        echo -e "    • $(t upd_ch_120_webui)"
        echo -e "    • $(t upd_ch_120_bot)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.1.0"; then
        echo -e "  ${DIM}1.1.0${NC}"
        echo -e "    • $(t upd_ch_110_bindip)"
        echo -e "    • $(t upd_ch_110_filters)"
        echo -e "    • $(t upd_ch_110_users)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "1.0.1"; then
        echo -e "  ${DIM}1.0.1${NC}"
        echo -e "    • $(t upd_ch_101_ratelimit)"
        echo -e "    • $(t upd_ch_101_brand)"
        echo -e "    • $(t upd_ch_101_main)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "0.5.0"; then
        echo -e "  ${DIM}0.5.0${NC}"
        echo -e "    • $(t upd_ch_050_stats)"
        shown=$((shown + 1))
    fi
    if godns_migrated_from_before "0.1.0"; then
        echo -e "  ${DIM}0.1.0${NC}"
        echo -e "    • $(t upd_ch_010_backup)"
        echo -e "    • $(t upd_ch_010_update)"
        shown=$((shown + 1))
    fi
    if [ "$shown" -eq 0 ]; then
        echo -e "  ${DIM}$(t upd_changes_none)${NC}"
    fi
    echo ""
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ОТКАТ
# ═══════════════════════════════════════════════════════════════════════
# Честная формулировка: копия возвращает НАСТРОЙКИ, а не программу.
# Обещать «откат версии» тем, у кого на диске уже новый код, — обман;
# для возврата самой версии есть переустановка с GODNS_REF.
godns_rollback_offer() {
    local arc="${1:-}" prev=""
    [ -n "$arc" ] || arc=$(_upd_recorded_backup) || arc=""
    if [ -z "$arc" ] || [ ! -f "$arc" ]; then
        log_warning "$(t upd_no_rollback)"
        return 1
    fi

    prev=$(config_get previous_version "") || prev=""
    [ -n "$prev" ] || prev="?"

    echo ""
    log_warning "$(tf upd_rollback_intro "$prev")"
    log_dim "$(tf upd_rollback_what "$arc")"
    log_dim "$(t upd_rollback_code)"
    log_dim "$(tf upd_rollback_code_2 "$prev")"
    echo ""

    if ! confirm "$(t upd_rollback_ask)" y; then
        log_info "$(t upd_rollback_declined)"
        return 0
    fi

    if godns_backup_restore "$arc" "" yes; then
        log_success "$(t upd_rollback_done)"
        return 0
    fi
    log_error "$(t upd_rollback_failed)"
    return 1
}

# ═══════════════════════════════════════════════════════════════════════
# ХРАНИЛИЩЕ КЛЮЧА GITHUB И ВЕТКИ ОБНОВЛЕНИЙ (bash 3.2 compatible)
# ═══════════════════════════════════════════════════════════════════════
_upd_clean_token() {
    local raw="${1:-}" s=""
    s=$(printf '%s' "$raw" | tr -d '\r')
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

# Never `source` credentials or marker files — parse line by line.
_upd_read_env_key() {
    local file="${1:-}" want="${2:-}" line="" k="" v="" cleaned=""
    [ -r "$file" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        line=$(printf '%s' "$line" | tr -d '\r')
        line="${line#"${line%%[![:space:]]*}"}"
        case "$line" in ''|'#'*) continue ;; esac
        case "$line" in export\ *) line="${line#export }" ; line="${line#"${line%%[![:space:]]*}"}" ;; esac
        if [ -n "$want" ]; then
            case "$line" in
                "${want}"=*)
                    v="${line#*=}"
                    if cleaned=$(_upd_clean_token "$v"); then
                        printf '%s' "$cleaned"
                        return 0
                    fi
                    ;;
            esac
        else
            case "$line" in
                *=*)
                    k="${line%%=*}"
                    v="${line#*=}"
                    case "$k" in
                        GH_TOKEN|GITHUB_TOKEN|GOINST_TOKEN|GITHUB_PAT|GOTELEGRAM_PAT)
                            if cleaned=$(_upd_clean_token "$v"); then
                                printf '%s' "$cleaned"
                                return 0
                            fi
                            ;;
                    esac
                    ;;
                *)
                    if cleaned=$(_upd_clean_token "$line"); then
                        printf '%s' "$cleaned"
                        return 0
                    fi
                    ;;
            esac
        fi
    done < "$file"
    return 1
}

_upd_install_source_get() {
    local key="${1:-}" f="${GODNS_DIR}/.install-source"
    [ -n "$key" ] && [ -r "$f" ] || return 1
    _upd_read_env_key "$f" "$key"
}

_upd_env_token() {
    local cand="" tok=""
    for cand in "${GH_TOKEN:-}" "${GOINST_TOKEN:-}" "${GITHUB_PAT:-}" "${GOTELEGRAM_PAT:-}"; do
        if [ -n "$cand" ] && tok=$(_upd_clean_token "$cand"); then
            printf '%s' "$tok"
            return 0
        fi
    done
    return 1
}

godns_gh_token_source() {
    local tok="" gf="${GODNS_GITHUB_ENV:-${GODNS_ETC}/github.env}"
    local gi_real="${GODNS_GOINSTALLER_TOKEN_FILE:-/opt/go-installer/token}"
    local gi_env="${GODNS_GOINSTALLER_ENV:-/etc/goinstaller/github.env}"
    local gi_tok="${GODNS_GOINSTALLER_TOK:-/opt/goinstaller/.gh_token}"
    if tok=$(_upd_env_token); then
        printf 'env'; return 0
    fi
    if tok=$(_upd_read_env_key "$gf" ""); then
        printf 'github.env'; return 0
    fi
    if tok=$(_upd_read_env_key "$gi_real" "") || tok=$(_upd_read_env_key "$gi_env" "") || tok=$(_upd_read_env_key "$gi_tok" ""); then
        printf 'goinstaller'; return 0
    fi
    printf 'none'
    return 0
}

godns_gh_token_read() {
    local tok="" gf="${GODNS_GITHUB_ENV:-${GODNS_ETC}/github.env}"
    local gi_real="${GODNS_GOINSTALLER_TOKEN_FILE:-/opt/go-installer/token}"
    local gi_env="${GODNS_GOINSTALLER_ENV:-/etc/goinstaller/github.env}"
    local gi_tok="${GODNS_GOINSTALLER_TOK:-/opt/goinstaller/.gh_token}"
    if tok=$(_upd_env_token); then
        printf '%s' "$tok"; return 0
    fi
    if tok=$(_upd_read_env_key "$gf" ""); then
        printf '%s' "$tok"; return 0
    fi
    if tok=$(_upd_read_env_key "$gi_real" ""); then
        printf '%s' "$tok"; return 0
    fi
    if tok=$(_upd_read_env_key "$gi_env" ""); then
        printf '%s' "$tok"; return 0
    fi
    if tok=$(_upd_read_env_key "$gi_tok" ""); then
        printf '%s' "$tok"; return 0
    fi
    return 1
}

# Ensure $GODNS_ETC exists without ever downgrading 0750 root:ssl-cert
# (required so _dnsdist can traverse $GODNS_ETC/tls/ip/current/privkey.pem).
_upd_ensure_etc_dir() {
    local dir="${1:-$GODNS_ETC}" mode=""
    if [ ! -d "$dir" ]; then
        mkdir -p "$dir" 2>/dev/null || return 1
        chmod 0700 "$dir" 2>/dev/null || true
        return 0
    fi
    if [ -d "${dir}/tls/ip" ]; then
        return 0
    fi
    mode=$(stat -c '%a' "$dir" 2>/dev/null || stat -f '%Lp' "$dir" 2>/dev/null || printf '')
    case "$mode" in
        *50|*51|*70|*71|*55|*75) return 0 ;;
    esac
    chmod 0700 "$dir" 2>/dev/null || true
    return 0
}

godns_gh_token_save() {
    local raw="${1:-}" tok="" gf="${GODNS_GITHUB_ENV:-${GODNS_ETC}/github.env}" dir="" tmp=""
    tok=$(_upd_clean_token "$raw") || return 1
    dir=$(dirname "$gf")
    _upd_ensure_etc_dir "$dir" || return 1
    tmp=$(mktemp "${dir}/.github.env.XXXXXX" 2>/dev/null) || return 1
    (
        umask 077
        printf 'GH_TOKEN=%s\n' "$tok" > "$tmp"
    ) || { rm -f "$tmp" 2>/dev/null || true; return 1; }
    chmod 0600 "$tmp" 2>/dev/null || true
    chown root:root "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$gf" 2>/dev/null || { rm -f "$tmp" 2>/dev/null || true; return 1; }
    return 0
}

godns_gh_token_clear() {
    local gf="${GODNS_GITHUB_ENV:-${GODNS_ETC}/github.env}"
    rm -f "$gf" 2>/dev/null || true
    return 0
}

godns_gh_token_masked() {
    local tok="${1:-}" n=0 head4="" tail4=""
    if [ -z "$tok" ]; then
        tok=$(godns_gh_token_read) || return 1
    fi
    n="${#tok}"
    if [ "$n" -ge 10 ]; then
        head4="${tok:0:4}"
        tail4="${tok:$((n - 4)):4}"
        printf '%s…%s' "$head4" "$tail4"
    else
        printf '****'
    fi
    return 0
}

godns_update_repo_get() {
    local r=""
    r=$(_upd_install_source_get "repo" 2>/dev/null) || r=""
    case "$r" in
        [A-Za-z0-9._-]*/[A-Za-z0-9._-]*) printf '%s' "$r"; return 0 ;;
    esac
    printf '%s/%s' "${GODNS_REPO_OWNER:-potap1978}" "${GODNS_REPO_NAME:-go-all}"
    return 0
}

godns_update_branch_get() {
    local b="${GODNS_REF:-}"
    if [ -z "$b" ]; then
        b=$(_upd_install_source_get "branch" 2>/dev/null) || b=""
    fi
    case "$b" in
        main|dev) printf '%s' "$b"; return 0 ;;
    esac
    printf 'main'
    return 0
}

godns_update_branch_set() {
    local b="${1:-}" repo="" f="${GODNS_DIR}/.install-source" dir="" tmp=""
    case "$b" in
        main|dev) ;;
        *) return 1 ;;
    esac
    repo=$(godns_update_repo_get) || repo="potap1978/go-all"
    dir=$(dirname "$f")
    mkdir -p "$dir" 2>/dev/null || return 1
    chmod 0700 "$dir" 2>/dev/null || true
    tmp=$(mktemp "${dir}/.install-source.XXXXXX" 2>/dev/null) || return 1
    (
        umask 077
        printf 'repo=%s\nbranch=%s\n' "$repo" "$b" > "$tmp"
    ) || { rm -f "$tmp" 2>/dev/null || true; return 1; }
    chmod 0600 "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$f" 2>/dev/null || { rm -f "$tmp" 2>/dev/null || true; return 1; }
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ПРОВЕРКА ОБНОВЛЕНИЙ И САМООБНОВЛЕНИЕ В 1 КЛИК
# ═══════════════════════════════════════════════════════════════════════
# Fetch URL with 0600 temp curl config (GH_TOKEN never enters /proc/*/cmdline).
# Echoes HTTP status code (or 000 on transport failure); returns curl rc.
_upd_curl_fetch() {
    local url="${1:-}" out="${2:-}" accept="${3:-}" max_t="${4:-25}"
    local tok="" cfg="" code="" rc=0
    tok=$(godns_gh_token_read 2>/dev/null) || tok=""
    cfg=$(godns_mktemp) || { printf '000'; return 1; }
    (
        umask 077
        {
            printf 'silent\n'
            printf 'show-error\n'
            printf 'location\n'
            printf 'max-redirs = 5\n'
            printf 'connect-timeout = 10\n'
            printf 'max-time = %s\n' "$max_t"
            printf 'user-agent = "goDNS-Pro/%s"\n' "${GODNS_VERSION:-1.3.0}"
            if [ -n "$accept" ]; then
                printf 'header = "Accept: %s"\n' "$accept"
            fi
            if [ -n "$tok" ]; then
                printf 'header = "Authorization: Bearer %s"\n' "$tok"
            fi
        } > "$cfg"
    )
    chmod 0600 "$cfg" 2>/dev/null || true
    code=$(curl -q --config "$cfg" -w '%{http_code}' -o "$out" "$url" 2>/dev/null) || rc=$?
    rm -f "$cfg" 2>/dev/null || true
    code="${code%%$'\n'*}"
    case "$code" in [0-9][0-9][0-9]) ;; *) code="000" ;; esac
    printf '%s' "$code"
    return "$rc"
}

_upd_log_branch_not_found() {
    local repo="${1:-}" br="${2:-}" lang="${3:-ru}"
    if [ "$lang" = "en" ]; then
        log_warning "Branch '${br}' was not found in ${repo} — switch branch in GitHub settings."
    else
        log_warning "Ветка «${br}» не найдена в ${repo} — переключите ветку в настройках GitHub."
    fi
}

godns_update_check() {
    local as_json="no" branch="" repo="" cur="" inst="" tok="" tok_src="" tok_mask="" has_tok="no"
    local tmp="" commit_f="" common_f="" readme_f="" code="" rc=0 reason=""
    local sha="" c_code="" r_code="" local_sha="" lang="ru" out_py=""
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --json)   as_json="yes"; shift ;;
            --branch) branch="${2:-}"; shift 2 ;;
            *)        shift ;;
        esac
    done
    if [ -n "$branch" ]; then
        case "$branch" in
            main|dev) ;;
            *)
                if [ "$as_json" = "yes" ]; then
                    printf '{"ok":false,"reason":"bad_branch","message":"invalid branch"}\n'
                else
                    log_error "Invalid branch: $branch"
                fi
                return 1
                ;;
        esac
    else
        branch=$(godns_update_branch_get)
    fi
    repo=$(godns_update_repo_get)
    cur="${GODNS_VERSION:-0.0.0}"
    if godns_state_present; then
        inst=$(godns_installed_version) || inst="$cur"
    else
        inst="$cur"
    fi
    tok_src=$(godns_gh_token_source)
    if tok=$(godns_gh_token_read 2>/dev/null); then
        has_tok="yes"
        tok_mask=$(godns_gh_token_masked "$tok" 2>/dev/null) || tok_mask="****"
    fi
    local_sha=$(_upd_install_source_get "sha" 2>/dev/null) || local_sha=""
    if declare -F detect_language >/dev/null 2>&1; then
        lang=$(detect_language 2>/dev/null) || lang="ru"
    fi

    tmp=$(mktemp -d "${TMPDIR:-/tmp}/godns-uchk.XXXXXX" 2>/dev/null) || return 1
    chmod 0700 "$tmp" 2>/dev/null || true
    commit_f="${tmp}/commit.json"
    common_f="${tmp}/common.sh"
    readme_f="${tmp}/README.md"

    code=$(_upd_curl_fetch "${GODNS_API_BASE}/repos/${repo}/commits/${branch}" "$commit_f" "application/vnd.github+json" 25) || rc=$?
    if [ "$code" != "200" ]; then
        if [ "$code" = "000" ] || [ "$rc" -ne 0 ] && [ "$code" = "000" ]; then
            reason="network"
        elif [ "$code" = "401" ]; then
            reason="token_invalid"
        elif [ "$code" = "429" ]; then
            reason="rate_limit"
        elif [ "$code" = "403" ]; then
            if grep -qi 'rate limit' "$commit_f" 2>/dev/null; then
                reason="rate_limit"
            elif [ "$has_tok" = "yes" ]; then
                reason="token_invalid"
            else
                reason="token_needed"
            fi
        elif [ "$code" = "404" ]; then
            if grep -qiE 'no commit found for|branch not found' "$commit_f" 2>/dev/null; then
                reason="branch_not_found"
            elif [ "$has_tok" = "yes" ]; then
                reason="token_invalid"
            else
                reason="token_needed"
            fi
        elif [ "$code" = "422" ] && grep -qiE 'no commit found for|branch not found' "$commit_f" 2>/dev/null; then
            reason="branch_not_found"
        else
            reason="network"
        fi
        if [ "$as_json" = "yes" ]; then
            python3 - "$repo" "$branch" "$cur" "$inst" "$reason" "$code" "$has_tok" "$tok_src" "$tok_mask" <<'PY'
import json, sys
repo, br, cur, inst, reason, code, has_tok, tok_src, tok_mask = sys.argv[1:10]
print(json.dumps({
    "ok": False, "repo": repo, "branch": br, "current": cur, "installed": inst,
    "reason": reason, "http_code": int(code) if code.isdigit() else 0,
    "has_token": has_tok == "yes", "token_source": tok_src, "token_masked": tok_mask,
}, ensure_ascii=False))
PY
        else
            case "$reason" in
                token_needed)     log_warning "$(t upd_err_token_needed)" ;;
                token_invalid)    log_error   "$(t upd_err_token_invalid)" ;;
                rate_limit)       log_warning "$(t upd_err_rate_limit)" ;;
                branch_not_found) _upd_log_branch_not_found "$repo" "$branch" "$lang" ;;
                *)                log_error   "$(t upd_err_network)" ;;
            esac
        fi
        rm -rf "$tmp" 2>/dev/null || true
        return 1
    fi

    sha=$(python3 - "$commit_f" <<'PY' 2>/dev/null
import json, re, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8", errors="replace"))
    s = str(d.get("sha") or "").strip()
    if re.fullmatch(r"[0-9a-f]{7,40}", s):
        sys.stdout.write(s)
except Exception:
    pass
PY
    ) || sha=""
    if [ -z "$sha" ]; then
        if [ "$as_json" = "yes" ]; then
            printf '{"ok":false,"repo":"%s","branch":"%s","current":"%s","reason":"network"}\n' "$repo" "$branch" "$cur"
        else
            log_error "$(t upd_err_network)"
        fi
        rm -rf "$tmp" 2>/dev/null || true
        return 1
    fi

    c_code=$(_upd_curl_fetch "${GODNS_API_BASE}/repos/${repo}/contents/${GODNS_SUBDIR}/lib/common.sh?ref=${sha}" "$common_f" "application/vnd.github.raw+json" 25) || true
    if [ "$c_code" != "200" ] || [ ! -s "$common_f" ]; then
        c_code=$(_upd_curl_fetch "${GODNS_RAW_BASE}/${repo}/${sha}/${GODNS_SUBDIR}/lib/common.sh" "$common_f" "text/plain" 25) || true
    fi
    r_code=$(_upd_curl_fetch "${GODNS_API_BASE}/repos/${repo}/contents/${GODNS_SUBDIR}/README.md?ref=${sha}" "$readme_f" "application/vnd.github.raw+json" 15) || true
    if [ "$r_code" != "200" ] || [ ! -s "$readme_f" ]; then
        _upd_curl_fetch "${GODNS_RAW_BASE}/${repo}/${sha}/${GODNS_SUBDIR}/README.md" "$readme_f" "text/plain" 15 >/dev/null || true
    fi

    out_py=$(python3 - "$commit_f" "$common_f" "$readme_f" \
        "$repo" "$branch" "$cur" "$inst" "$sha" "$local_sha" "$has_tok" "$tok_src" "$tok_mask" "$lang" <<'PY'
import json, os, re, sys

(commit_f, common_f, readme_f,
 repo, br, cur, inst, sha, local_sha, has_tok, tok_src, tok_mask, lang) = sys.argv[1:14]

def ver_tuple(v):
    nums = re.findall(r"\d+", str(v or ""))
    return tuple(int(x) for x in nums[:4]) + (0,) * max(0, 4 - len(nums[:4]))

def read_text(p, cap=262144):
    try:
        with open(p, "rb") as fh:
            return fh.read(cap).decode("utf-8", errors="replace")
    except OSError:
        return ""

cjson = {}
try:
    cjson = json.loads(read_text(commit_f))
except Exception:
    pass
commit_info = cjson.get("commit") if isinstance(cjson.get("commit"), dict) else {}
committer = commit_info.get("committer") if isinstance(commit_info.get("committer"), dict) else {}
commit_date = str(committer.get("date") or "")
commit_msg = str(commit_info.get("message") or "").splitlines()[0][:120] if commit_info.get("message") else ""

common_txt = read_text(common_f, 32768)
m_ver = re.search(r'^GODNS_VERSION="([^"]+)"', common_txt, re.M)
remote = m_ver.group(1).strip() if m_ver else ""

def strip_md(s):
    s = re.sub(r"\x60([^\x60]*)\x60", r"\1", s or "")
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    return " ".join(s.split())

def parse_whats_new(txt, cur_ver, want_lang):
    lines = txt.splitlines()
    # Matches BOTH real repo README.md headings ("## Новое в goDNS pro 1.3.0" /
    # "### Что нового (1.3.0)") AND classic K-3 "## Что нового" + "**1.4.0 — ...**" blocks.
    sec_ver_re = re.compile(
        r"^#{2,4}\s+.*?(?:Новое в goDNS pro|What['’]s new in goDNS pro|Что нового|What['’]s new|История версий|Changelog)"
        r"(?:.*?\(?v?([0-9]+\.[0-9]+(?:\.[0-9]+)?)\)?)?\s*$",
        re.I,
    )
    rel_en = re.compile(r"^\*In English\.\*\s+\*\*v?([0-9][0-9A-Za-z._-]*)(?:\s*[—-]\s*(.+?))?\*\*\s*$")
    rel_ru = re.compile(r"^(?:#{3,4}\s+v?|\*\*v?)([0-9][0-9A-Za-z._-]*)(?:\s*[—-]\s*(.+?))?(?:\*\*)?\s*$")
    blocks = []
    cur_blk = None
    in_release_section = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("## "):
            ms = sec_ver_re.match(s)
            if ms:
                in_release_section = True
                ver = ms.group(1) or ""
                if ver:
                    cur_blk = {"version": ver, "title": "", "items": [], "lang": "ru"}
                    blocks.append(cur_blk)
                else:
                    cur_blk = None
                continue
            in_release_section = False
            cur_blk = None
            continue
        if not in_release_section:
            ms = sec_ver_re.match(s)
            if ms:
                in_release_section = True
                ver = ms.group(1) or ""
                if ver:
                    cur_blk = {"version": ver, "title": "", "items": [], "lang": "ru"}
                    blocks.append(cur_blk)
                continue
            continue
        me = rel_en.match(s)
        mr = None if me else rel_ru.match(s)
        if me or mr:
            m = me or mr
            ver = m.group(1)
            title = strip_md(m.group(2) or "")
            if cur_blk is not None and cur_blk["version"] == ver and cur_blk["lang"] == ("en" if me else "ru"):
                if title and not cur_blk["title"]:
                    cur_blk["title"] = title
            else:
                cur_blk = {"version": ver, "title": title, "items": [], "lang": "en" if me else "ru"}
                blocks.append(cur_blk)
            continue
        if s.startswith("### "):
            ms = sec_ver_re.match(s)
            if ms and ms.group(1):
                ver = ms.group(1)
                if cur_blk is None or cur_blk["version"] != ver:
                    cur_blk = {"version": ver, "title": "", "items": [], "lang": "ru"}
                    blocks.append(cur_blk)
            continue
        if cur_blk is not None and re.match(r"^[-*]\s+", ln):
            item = strip_md(re.sub(r"^[-*]\s+", "", ln).strip())
            if item and len(cur_blk["items"]) < 5:
                if len(item) > 200:
                    item = item[:199].rsplit(" ", 1)[0] + "…"
                cur_blk["items"].append(item)
    cur_t = ver_tuple(cur_ver)
    newer = [b for b in blocks if b["items"] and ver_tuple(b["version"]) > cur_t]
    # Deduplicate same version preferring requested language
    by_ver = {}
    for b in newer:
        v = b["version"]
        if v not in by_ver or b["lang"] == want_lang[:2]:
            by_ver[v] = {"version": v, "title": b["title"], "items": b["items"]}
    return list(by_ver.values())[:5]

readme_txt = read_text(readme_f)
whats_new = parse_whats_new(readme_txt, cur, lang)
upd_avail = bool(remote and ver_tuple(remote) > ver_tuple(cur))
same_ver_new_sha = bool(remote and ver_tuple(remote) == ver_tuple(cur) and local_sha and local_sha != sha)

doc = {
    "ok": True,
    "repo": repo,
    "branch": br,
    "current": cur,
    "installed": inst,
    "remote": remote or cur,
    "sha": sha,
    "short_sha": sha[:7],
    "commit_date": commit_date,
    "commit_message": commit_msg,
    "update_available": upd_avail,
    "same_version_new_sha": same_ver_new_sha,
    "has_token": has_tok == "yes",
    "token_source": tok_src,
    "token_masked": tok_mask,
    "whats_new": whats_new,
    "reason": "",
}
print(json.dumps(doc, ensure_ascii=False))
PY
    ) || out_py=""
    rm -rf "$tmp" 2>/dev/null || true

    if [ -z "$out_py" ]; then
        if [ "$as_json" = "yes" ]; then
            printf '{"ok":false,"repo":"%s","branch":"%s","current":"%s","reason":"network"}\n' "$repo" "$branch" "$cur"
        else
            log_error "$(t upd_err_network)"
        fi
        return 1
    fi

    if [ "$as_json" = "yes" ]; then
        printf '%s\n' "$out_py"
        return 0
    fi

    # Human output
    local rem="" short_s="" avail="no" wn_lines=""
    rem=$(printf '%s' "$out_py" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("remote",""))' 2>/dev/null) || rem=""
    short_s=$(printf '%s' "$out_py" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("short_sha",""))' 2>/dev/null) || short_s=""
    avail=$(printf '%s' "$out_py" | python3 -c 'import json,sys; print("yes" if json.load(sys.stdin).get("update_available") else "no")' 2>/dev/null) || avail="no"
    if [ "$avail" = "yes" ]; then
        log_success "$(tf upd_check_available "$cur" "$rem" "$branch" "$short_s")"
        wn_lines=$(printf '%s' "$out_py" | python3 -c '
import json, sys
d = json.load(sys.stdin)
for b in d.get("whats_new") or []:
    hdr = b["version"] + (" — " + b["title"] if b.get("title") else "")
    print("  " + hdr)
    for it in b.get("items") or []:
        print("    • " + it)
' 2>/dev/null) || wn_lines=""
        if [ -n "$wn_lines" ]; then
            printf '%s\n' "$wn_lines"
        fi
    else
        log_info "$(tf upd_check_up_to_date "$cur" "$branch")"
    fi
    return 0
}

_upd_mark() {
    [ "${GODNS_MARKS:-0}" = "1" ] || return 0
    local code="${1:-}" out="" arg=""
    out="@GODNS:${code}"
    shift || true
    for arg in "$@"; do
        out="${out}:${arg}"
    done
    printf '%s\n' "$out"
    return 0
}

_upd_status_msg() {
    local key="${1:-}" lang="${2:-ru}" arg="${3:-}"
    if [ "$lang" = "ru" ]; then
        case "$key" in
            check)            printf 'Проверка обновлений' ;;
            local_copy_fail)  printf 'Ошибка копирования локальных файлов' ;;
            local_unpack_fail) printf 'Ошибка распаковки локального архива' ;;
            local_missing)    printf 'Каталог GODNS_LOCAL_SRC не найден' ;;
            check_fail)       printf 'Не удалось проверить обновления' ;;
            up_to_date)       printf 'Установлена последняя версия' ;;
            cancelled)        printf 'Обновление отменено' ;;
            backup)           printf 'Создание резервной копии перед обновлением' ;;
            backup_fail)      printf 'Не удалось создать резервную копию' ;;
            download)         printf 'Загрузка архива релиза' ;;
            download_fail)    printf 'Ошибка загрузки архива (HTTP %s)' "$arg" ;;
            unpack_fail)      printf 'Ошибка распаковки архива' ;;
            validate)         printf 'Проверка синтаксиса файлов' ;;
            validate_fail)    printf 'Проверка синтаксиса не прошла' ;;
            swap)             printf 'Установка новых файлов' ;;
            swap_mkdir_fail)  printf 'Не удалось создать временный каталог' ;;
            swap_copy_fail)   printf 'Ошибка копирования файлов' ;;
            swap_prev_fail)   printf 'Не удалось перенести предыдущий каталог' ;;
            swap_fail)        printf 'Атомарная замена файлов не удалась' ;;
            migrate)          printf 'Миграция состояния и проверка служб' ;;
            rollback)         printf 'Откат к предыдущей версии' ;;
            rolled_back)      printf 'Выполнен автоматический откат после сбоя проверки' ;;
            restart_services) printf 'Синхронизация и перезапуск бота и веб-панели' ;;
            done)             printf 'Обновление завершено' ;;
            *)                printf '%s' "$key" ;;
        esac
    else
        case "$key" in
            check)            printf 'Checking for updates' ;;
            local_copy_fail)  printf 'Local copy failed' ;;
            local_unpack_fail) printf 'Local archive unpack failed' ;;
            local_missing)    printf 'GODNS_LOCAL_SRC not found' ;;
            check_fail)       printf 'Update check failed' ;;
            up_to_date)       printf 'Already up to date' ;;
            cancelled)        printf 'Cancelled' ;;
            backup)           printf 'Creating pre-update backup' ;;
            backup_fail)      printf 'Backup failed' ;;
            download)         printf 'Downloading release tarball' ;;
            download_fail)    printf 'Tarball download failed (HTTP %s)' "$arg" ;;
            unpack_fail)      printf 'Archive unpack failed' ;;
            validate)         printf 'Validating syntax' ;;
            validate_fail)    printf 'Syntax validation failed' ;;
            swap)             printf 'Installing new files' ;;
            swap_mkdir_fail)  printf 'Cannot create staging dir' ;;
            swap_copy_fail)   printf 'File copy failed' ;;
            swap_prev_fail)   printf 'Cannot move previous dir' ;;
            swap_fail)        printf 'Atomic swap failed' ;;
            migrate)          printf 'Migrating state and verifying service' ;;
            rollback)         printf 'Rolling back to previous version' ;;
            rolled_back)      printf 'Rolled back after verification failure' ;;
            restart_services) printf 'Syncing and restarting bot and web panel' ;;
            done)             printf 'Update complete' ;;
            *)                printf '%s' "$key" ;;
        esac
    fi
    return 0
}

_upd_status_write() {
    local st="${1:-running}" step="${2:-}" pct="${3:-0}" msg="${4:-}" reason="${5:-}"
    local from_v="${6:-}" to_v="${7:-}" br="${8:-}" sha="${9:-}" started="${10:-}"
    local sf="${GODNS_UPDATE_STATUS_FILE:-/run/godns-self-update.json}" dir=""
    dir=$(dirname "$sf")
    [ -d "$dir" ] && [ -w "$dir" ] || return 0
    python3 - "$sf" "$st" "$step" "$pct" "$msg" "$reason" "$from_v" "$to_v" "$br" "$sha" "$started" "$$" <<'PY' 2>/dev/null || true
import json, os, sys, tempfile, time
sf, st, step, pct, msg, reason, fv, tv, br, sha, started, sh_pid = sys.argv[1:13]
now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
prev = {}
try:
    with open(sf, "r", encoding="utf-8", errors="replace") as fh:
        raw = json.load(fh)
        if isinstance(raw, dict):
            prev = raw
except Exception:
    prev = {}
doc = {}
for keep in ("unit", "launcher", "started_epoch"):
    if keep in prev and prev[keep] not in (None, ""):
        doc[keep] = prev[keep]
pid_val = int(sh_pid) if sh_pid.isdigit() else os.getpid()
doc.update({
    "pid": pid_val,
    "state": st,
    "step": step,
    "percent": int(pct) if pct.isdigit() else 0,
    "from": fv or prev.get("from") or prev.get("from_version") or "",
    "from_version": fv or prev.get("from_version") or prev.get("from") or "",
    "to": tv,
    "to_version": tv,
    "branch": br,
    "sha": sha,
    "short_sha": sha[:7] if sha else "",
    "message": msg,
    "reason": reason,
    "started_at": started or prev.get("started_at") or now,
    "updated_at": now,
    "finished_at": now if st in ("done", "latest", "rolled_back", "error") else "",
})
d = os.path.dirname(sf) or "."
fd, tmp = tempfile.mkstemp(prefix=".godns-upd-", dir=d)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    json.dump(doc, fh, ensure_ascii=False, indent=2)
os.chmod(tmp, 0o600)
os.replace(tmp, sf)
PY
    return 0
}

_upd_validate_tree() {
    local src="${1:-}" f=""
    [ -f "${src}/godns.sh" ] && [ -f "${src}/lib/common.sh" ] || return 1
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        bash -n "$f" >/dev/null 2>&1 || return 1
    done <<EOF
$(find "$src" -maxdepth 3 -name '*.sh' -type f 2>/dev/null)
EOF
    return 0
}

_upd_rollback_tree() {
    local inst_dir="${1:-}" prev_dir="${2:-}" bk_arc="${3:-}"
    local rb_sni_en="no" rb_sni_lib=""
    if [ -d "$prev_dir" ]; then
        rm -rf "${inst_dir}.failed" 2>/dev/null || true
        [ -d "$inst_dir" ] && mv "$inst_dir" "${inst_dir}.failed" 2>/dev/null || true
        mv "$prev_dir" "$inst_dir" 2>/dev/null || true
        rm -rf "${inst_dir}.failed" 2>/dev/null || true
    fi
    if [ -n "$bk_arc" ] && [ -f "$bk_arc" ] && declare -F godns_backup_restore >/dev/null 2>&1; then
        godns_backup_restore "$bk_arc" "" yes >/dev/null 2>&1 || true
    fi
    # Ensure godns-sni matches the rolled-back tree and config (re-synced/restarted
    # when enabled, or stopped/disabled when rolled-back config has SNI disabled).
    rb_sni_en=$(config_get sni_proxy_enabled "no" 2>/dev/null) || rb_sni_en="no"
    rb_sni_lib="${inst_dir}/lib/sni.sh"
    if [ ! -r "$rb_sni_lib" ]; then
        rb_sni_lib="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}/sni.sh"
    fi
    if [ "$rb_sni_en" = "yes" ]; then
        if [ "${GODNS_SELF_UPDATE_INPROC:-0}" = "1" ]; then
            if declare -F sni_sync_app >/dev/null 2>&1; then
                GODNS_SNI_SRC_DIR="${inst_dir}/godns-web" sni_sync_app >/dev/null 2>&1 || true
            fi
            if declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
                GODNS_SNI_FORCE_RESTART=1 sni_sync_after_reconfigure >/dev/null 2>&1 || true
            elif declare -F sni_apply >/dev/null 2>&1; then
                GODNS_SNI_FORCE_RESTART=1 sni_apply >/dev/null 2>&1 || true
            fi
        elif [ -r "$rb_sni_lib" ]; then
            (
                # shellcheck source=/dev/null
                . "${inst_dir}/lib/common.sh" 2>/dev/null || true
                # shellcheck source=/dev/null
                . "$rb_sni_lib" 2>/dev/null || true
                if declare -F sni_sync_app >/dev/null 2>&1; then
                    GODNS_SNI_SRC_DIR="${inst_dir}/godns-web" sni_sync_app >/dev/null 2>&1 || true
                fi
                if declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
                    GODNS_SNI_FORCE_RESTART=1 sni_sync_after_reconfigure >/dev/null 2>&1 || true
                elif declare -F sni_apply >/dev/null 2>&1; then
                    GODNS_SNI_FORCE_RESTART=1 sni_apply >/dev/null 2>&1 || true
                fi
            ) || true
        fi
    elif command -v systemctl >/dev/null 2>&1 \
         && systemctl is-active --quiet "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null; then
        systemctl disable --now "${GODNS_SNI_UNIT:-godns-sni}" >/dev/null 2>&1 \
            || systemctl stop "${GODNS_SNI_UNIT:-godns-sni}" >/dev/null 2>&1 || true
    fi
    return 0
}

godns_self_update() {
    local branch="" assume_yes="no" force="no"
    local repo="" cur="" remote="" sha="" chk_json="" ok_flag="" avail="" same_sha="" reason=""
    local inst_dir="${GODNS_INSTALLER_DIR:-/opt/godns-installer}"
    local prev_dir="${inst_dir}.prev" new_dir="${inst_dir}.new"
    local bin_link="${GODNS_BIN_LINK:-/usr/local/bin/godns}"
    local lock_dir="${GODNS_UPDATE_LOCK:-${GODNS_ETC}/.self-update.lock}"
    local started_at="" tmp="" src="" tar_f="" dl_code="" bk_arc="" was_running="no"
    local sni_was_running="no" sni_en_now="no" sni_app_dir="" sni_fp_before="" sni_fp_after=""
    local mig_rc=0 fail_reason="" live_ok="yes" marker_f="" bnotify="" lang="ru"

    while [ "$#" -gt 0 ]; do
        case "$1" in
            --branch) branch="${2:-}"; shift 2 ;;
            --yes|-y) assume_yes="yes"; shift ;;
            --force)  force="yes"; shift ;;
            *)        shift ;;
        esac
    done

    if [ -n "$branch" ]; then
        case "$branch" in
            main|dev) ;;
            *) log_error "Invalid branch: $branch"; return 1 ;;
        esac
    else
        branch=$(godns_update_branch_get)
    fi
    repo=$(godns_update_repo_get)
    cur="${GODNS_VERSION:-0.0.0}"
    started_at=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || printf '')
    if declare -F detect_language >/dev/null 2>&1; then
        lang=$(detect_language 2>/dev/null) || lang="ru"
    fi

    mkdir -p "$(dirname "$lock_dir")" 2>/dev/null || true
    if ! mkdir "$lock_dir" 2>/dev/null; then
        local old_pid=""
        old_pid=$(cat "${lock_dir}/pid" 2>/dev/null) || old_pid=""
        if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
            log_warning "$(t upd_self_busy)"
            _upd_mark "update_error" "busy" "$branch"
            return 1
        fi
        rm -rf "$lock_dir" 2>/dev/null || true
        mkdir "$lock_dir" 2>/dev/null || { log_warning "$(t upd_self_busy)"; return 1; }
    fi
    printf '%s\n' "$$" > "${lock_dir}/pid" 2>/dev/null || true

    _upd_mark "update_start" "$cur" "$branch"
    _upd_status_write "running" "check" "10" "$(_upd_status_msg check "$lang")" "" "$cur" "" "$branch" "" "$started_at"

    tmp=$(mktemp -d "${TMPDIR:-/tmp}/godns-selfupd.XXXXXX" 2>/dev/null) || {
        rm -rf "$lock_dir" 2>/dev/null || true
        return 1
    }
    chmod 0700 "$tmp" 2>/dev/null || true
    mkdir -p "${tmp}/x"

    if [ -n "${GODNS_LOCAL_SRC:-}" ]; then
        sha="local"
        if [ -d "$GODNS_LOCAL_SRC" ]; then
            mkdir -p "${tmp}/x/godns-local"
            ( cd "$GODNS_LOCAL_SRC" && tar cf - . ) \
                | tar xf - -C "${tmp}/x/godns-local" --no-same-owner --no-same-permissions 2>/dev/null || {
                _upd_status_write "error" "download" "15" "$(_upd_status_msg local_copy_fail "$lang")" "local_src" "$cur" "" "$branch" "local" "$started_at"
                _upd_mark "update_error" "local_src" "$branch"
                rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
                return 1
            }
        elif [ -f "$GODNS_LOCAL_SRC" ]; then
            tar xzf "$GODNS_LOCAL_SRC" -C "${tmp}/x" --no-same-owner --no-same-permissions 2>/dev/null || {
                _upd_status_write "error" "download" "15" "$(_upd_status_msg local_unpack_fail "$lang")" "local_src" "$cur" "" "$branch" "local" "$started_at"
                _upd_mark "update_error" "local_src" "$branch"
                rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
                return 1
            }
            if [ -f "${tmp}/x/godns.sh" ]; then
                mkdir -p "${tmp}/x/godns-local"
                find "${tmp}/x" -maxdepth 1 -mindepth 1 ! -name godns-local \
                    -exec mv {} "${tmp}/x/godns-local/" \; 2>/dev/null || true
            fi
        else
            _upd_status_write "error" "download" "15" "$(_upd_status_msg local_missing "$lang")" "local_src" "$cur" "" "$branch" "local" "$started_at"
            _upd_mark "update_error" "local_src" "$branch"
            rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
            return 1
        fi
        src=$(find "${tmp}/x" -maxdepth 1 -mindepth 1 -type d 2>/dev/null | head -n1) || src=""
        if [ -n "$src" ] && [ -f "$src/$GODNS_SUBDIR/godns.sh" ]; then src="$src/$GODNS_SUBDIR"; fi
        remote=$(sed -n 's/^GODNS_VERSION="\([^"]*\)".*/\1/p' "${src}/lib/common.sh" 2>/dev/null | head -n1) || remote=""
        [ -n "$remote" ] || remote="$cur"
    else
        chk_json=$(godns_update_check --json --branch "$branch") || true
        ok_flag=$(printf '%s' "$chk_json" | python3 -c 'import json,sys; print("yes" if json.load(sys.stdin).get("ok") else "no")' 2>/dev/null) || ok_flag="no"
        if [ "$ok_flag" != "yes" ]; then
            reason=$(printf '%s' "$chk_json" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("reason","network"))' 2>/dev/null) || reason="network"
            _upd_status_write "error" "check" "10" "$(_upd_status_msg check_fail "$lang")" "$reason" "$cur" "" "$branch" "" "$started_at"
            _upd_mark "update_error" "$reason" "$branch"
            case "$reason" in
                token_needed)     log_warning "$(t upd_err_token_needed)" ;;
                token_invalid)    log_error   "$(t upd_err_token_invalid)" ;;
                rate_limit)       log_warning "$(t upd_err_rate_limit)" ;;
                branch_not_found) _upd_log_branch_not_found "$repo" "$branch" "$lang" ;;
                *)                log_error   "$(t upd_err_network)" ;;
            esac
            rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
            return 1
        fi
        remote=$(printf '%s' "$chk_json" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("remote",""))' 2>/dev/null) || remote=""
        sha=$(printf '%s' "$chk_json" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("sha",""))' 2>/dev/null) || sha=""
        avail=$(printf '%s' "$chk_json" | python3 -c 'import json,sys; print("yes" if json.load(sys.stdin).get("update_available") else "no")' 2>/dev/null) || avail="no"
        same_sha=$(printf '%s' "$chk_json" | python3 -c 'import json,sys; print("yes" if json.load(sys.stdin).get("same_version_new_sha") else "no")' 2>/dev/null) || same_sha="no"
        _upd_mark "update_checked" "$remote" "$sha"
        if [ "$avail" != "yes" ] && [ "$same_sha" != "yes" ] && [ "$force" != "yes" ]; then
            _upd_status_write "latest" "done" "100" "$(_upd_status_msg up_to_date "$lang")" "" "$cur" "$cur" "$branch" "$sha" "$started_at"
            _upd_mark "update_latest" "$cur" "$branch"
            log_info "$(tf upd_check_up_to_date "$cur" "$branch")"
            rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
            return 0
        fi
    fi

    if [ "$assume_yes" != "yes" ]; then
        if ! confirm "$(tf upd_self_confirm "$cur" "$remote" "$branch")" y; then
            _upd_status_write "latest" "done" "100" "$(_upd_status_msg cancelled "$lang")" "cancelled" "$cur" "$cur" "$branch" "$sha" "$started_at"
            rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
            return 0
        fi
    fi

    # Step 2: pre-update backup
    _upd_status_write "running" "backup" "25" "$(_upd_status_msg backup "$lang")" "" "$cur" "$remote" "$branch" "$sha" "$started_at"
    if godns_state_present; then
        bk_arc=$(godns_backup_create "pre-update-${cur}") || bk_arc=""
        if [ -z "$bk_arc" ]; then
            log_error "$(t upd_backup_failed)"
            _upd_status_write "error" "backup" "25" "$(_upd_status_msg backup_fail "$lang")" "backup_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
            _upd_mark "update_error" "backup_failed" "$branch"
            rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
            return 1
        fi
        _upd_ensure_etc_dir "$GODNS_ETC" || true
        printf '%s\n' "$bk_arc" > "$(_upd_marker_file)" 2>/dev/null || true
        chmod 0600 "$(_upd_marker_file)" 2>/dev/null || true
        config_set previous_version "$cur" || true
        _upd_mark "update_backup" "$bk_arc"
    fi

    # Step 3: download exact <sha> tarball (when not GODNS_LOCAL_SRC)
    if [ -z "${GODNS_LOCAL_SRC:-}" ]; then
        _upd_status_write "running" "download" "45" "$(_upd_status_msg download "$lang")" "" "$cur" "$remote" "$branch" "$sha" "$started_at"
        log_info "$(tf upd_self_downloading "$branch" "${sha:0:7}")"
        tar_f="${tmp}/src.tar.gz"
        dl_code=$(_upd_curl_fetch "${GODNS_API_BASE}/repos/${repo}/tarball/${sha}" "$tar_f" "application/vnd.github+json" 180) || true
        if [ "$dl_code" != "200" ] || [ ! -s "$tar_f" ]; then
            _upd_status_write "error" "download" "45" "$(_upd_status_msg download_fail "$lang" "$dl_code")" "download_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
            _upd_mark "update_error" "download_failed" "$branch"
            rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
            return 1
        fi
        tar xzf "$tar_f" -C "${tmp}/x" --no-same-owner --no-same-permissions 2>/dev/null || {
            _upd_status_write "error" "download" "45" "$(_upd_status_msg unpack_fail "$lang")" "unpack_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
            _upd_mark "update_error" "unpack_failed" "$branch"
            rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
            return 1
        }
        src=$(find "${tmp}/x" -maxdepth 1 -mindepth 1 -type d 2>/dev/null | head -n1) || src=""
        if [ -n "$src" ] && [ -f "$src/$GODNS_SUBDIR/godns.sh" ]; then src="$src/$GODNS_SUBDIR"; fi
        _upd_mark "update_downloaded" "$sha"
    fi

    # Step 4: syntax validation BEFORE touching /opt/godns-installer
    _upd_status_write "running" "validate" "60" "$(_upd_status_msg validate "$lang")" "" "$cur" "$remote" "$branch" "$sha" "$started_at"
    log_info "$(t upd_self_validating)"
    if [ -z "$src" ] || ! _upd_validate_tree "$src"; then
        log_error "$(t upd_self_syntax_fail)"
        _upd_status_write "error" "validate" "60" "$(_upd_status_msg validate_fail "$lang")" "syntax_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
        _upd_mark "update_error" "syntax_failed" "$branch"
        rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
        return 1
    fi
    _upd_mark "update_validated" "$remote"

    # Record godns-sni active state before swapping the installer tree.
    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null; then
        sni_was_running="yes"
    fi

    # Step 5: atomic swap keeping .prev
    _upd_status_write "running" "swap" "70" "$(_upd_status_msg swap "$lang")" "" "$cur" "$remote" "$branch" "$sha" "$started_at"
    rm -rf "$new_dir" 2>/dev/null || true
    mkdir -p "$new_dir" "$(dirname "$inst_dir")" 2>/dev/null || {
        _upd_status_write "error" "swap" "70" "$(_upd_status_msg swap_mkdir_fail "$lang")" "swap_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
        _upd_mark "update_error" "swap_failed" "$branch"
        rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
        return 1
    }
    cp -R "${src}/." "${new_dir}/" 2>/dev/null || {
        rm -rf "$new_dir" "$tmp" "$lock_dir" 2>/dev/null || true
        _upd_status_write "error" "swap" "70" "$(_upd_status_msg swap_copy_fail "$lang")" "swap_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
        _upd_mark "update_error" "swap_failed" "$branch"
        return 1
    }
    find "$new_dir" \( -name '._*' -o -name '.DS_Store' \) -delete 2>/dev/null || true
    find "$new_dir" -type d -exec chmod 0755 {} + 2>/dev/null || true
    find "$new_dir" -type f -exec chmod 0644 {} + 2>/dev/null || true
    find "$new_dir" -name '*.sh' -exec chmod 0755 {} + 2>/dev/null || true

    rm -rf "$prev_dir" 2>/dev/null || true
    if [ -d "$inst_dir" ]; then
        mv "$inst_dir" "$prev_dir" 2>/dev/null || {
            rm -rf "$new_dir" "$tmp" "$lock_dir" 2>/dev/null || true
            _upd_status_write "error" "swap" "70" "$(_upd_status_msg swap_prev_fail "$lang")" "swap_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
            _upd_mark "update_error" "swap_failed" "$branch"
            return 1
        }
    fi
    if ! mv "$new_dir" "$inst_dir" 2>/dev/null; then
        [ -d "$prev_dir" ] && mv "$prev_dir" "$inst_dir" 2>/dev/null || true
        rm -rf "$new_dir" "$tmp" "$lock_dir" 2>/dev/null || true
        _upd_status_write "error" "swap" "70" "$(_upd_status_msg swap_fail "$lang")" "swap_failed" "$cur" "$remote" "$branch" "$sha" "$started_at"
        _upd_mark "update_error" "swap_failed" "$branch"
        return 1
    fi

    # Record installed source + commit SHA
    marker_f="${GODNS_DIR}/.install-source"
    mkdir -p "$GODNS_DIR" 2>/dev/null || true
    chmod 0700 "$GODNS_DIR" 2>/dev/null || true
    (
        umask 077
        printf 'repo=%s\nbranch=%s\nsha=%s\n' "$repo" "$branch" "$sha" > "$marker_f"
    )
    chmod 0600 "$marker_f" 2>/dev/null || true

    if [ -w "$(dirname "$bin_link")" ] 2>/dev/null; then
        cat > "$bin_link" <<WRAP
#!/bin/bash
exec bash "${inst_dir}/godns.sh" "\$@"
WRAP
        chmod 0755 "$bin_link" 2>/dev/null || true
    fi
    _upd_mark "update_swapped"

    # Step 6: run new version's migration & verify engine + SNI liveness
    _upd_status_write "running" "migrate" "80" "$(_upd_status_msg migrate "$lang")" "" "$cur" "$remote" "$branch" "$sha" "$started_at"
    if declare -F engine_is_running >/dev/null 2>&1 && engine_is_running; then
        was_running="yes"
    fi
    if [ "${GODNS_SELF_UPDATE_INPROC:-0}" = "1" ]; then
        GODNS_VERSION="$remote" GODNS_SELF_UPDATE=1 godns_update_finish || mig_rc=$?
    else
        (
            export GODNS_SELF_UPDATE=1
            # shellcheck source=/dev/null
            . "${inst_dir}/lib/common.sh" || exit 1
            if [ "${BASH_VERSINFO[0]:-0}" -ge 4 ] && [ -r "${inst_dir}/lib/i18n.sh" ]; then
                # shellcheck source=/dev/null
                . "${inst_dir}/lib/i18n.sh" || true
                load_language "$(detect_language)" >/dev/null 2>&1 || true
            fi
            for _mod in certs certs_issue ipcert providers engine logs stats filters users sni backup update; do
                if [ -r "${inst_dir}/lib/${_mod}.sh" ]; then
                    # shellcheck source=/dev/null
                    . "${inst_dir}/lib/${_mod}.sh" || true
                fi
            done
            if declare -F engine_select >/dev/null 2>&1; then
                engine_select "$(config_get engine dnsdist)" >/dev/null 2>&1 || true
            fi
            godns_update_finish
        ) || mig_rc=$?
    fi

    if [ "$mig_rc" -eq 7 ]; then
        live_ok="no"
        fail_reason="sni_down"
    elif [ "$mig_rc" -ne 0 ]; then
        live_ok="no"
        fail_reason="migrate_failed"
    elif [ "$was_running" = "yes" ] && declare -F engine_is_running >/dev/null 2>&1; then
        if ! engine_is_running; then
            live_ok="no"
            fail_reason="service_down"
        fi
    fi

    # Verify godns-sni liveness when SNI proxy is enabled (live systemctl or sni_status).
    if [ "$live_ok" = "yes" ]; then
        sni_en_now=$(config_get sni_proxy_enabled "no" 2>/dev/null) || sni_en_now="no"
        if [ "$sni_en_now" = "yes" ]; then
            if declare -F sni_status >/dev/null 2>&1; then
                if [ "$(sni_status 2>/dev/null)" != "running" ]; then
                    live_ok="no"
                    fail_reason="sni_down"
                fi
            elif command -v systemctl >/dev/null 2>&1; then
                if ! systemctl is-active --quiet "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null; then
                    live_ok="no"
                    fail_reason="sni_down"
                fi
            fi
        fi
    fi

    if [ "$live_ok" != "yes" ]; then
        _upd_status_write "running" "rollback" "85" "$(_upd_status_msg rollback "$lang")" "$fail_reason" "$cur" "$cur" "$branch" "$sha" "$started_at"
        _upd_rollback_tree "$inst_dir" "$prev_dir" "$bk_arc"
        bnotify="${GODNS_BOT_UPDATED_FILE:-${GODNS_BOT_STATE:-/opt/godns/bot/state}/updated.json}"
        if [ -f "$bnotify" ] && [ -w "$bnotify" ]; then
            python3 - "$bnotify" "$cur" "$fail_reason" <<'PY' 2>/dev/null || true
import json, sys
p, fv, reason = sys.argv[1:4]
try:
    d = json.load(open(p, encoding="utf-8"))
except Exception:
    d = {}
if isinstance(d, dict):
    d["to"] = fv
    d["state"] = "rolled_back"
    d["reason"] = reason
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False)
PY
        fi
        _upd_status_write "rolled_back" "rollback" "100" "$(_upd_status_msg rolled_back "$lang")" "$fail_reason" "$cur" "$cur" "$branch" "$sha" "$started_at"
        _upd_mark "update_rolled_back" "$cur" "$fail_reason"
        log_error "$(tf upd_self_rolled_back "$cur")"
        rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
        return 4
    fi
    _upd_mark "update_migrated"

    # Step 7: restart godns-bot & godns-web LAST (so detached caller stays alive until here).
    # Note: godns-sni sync, unit refresh, restart & liveness check already completed in Step 6.
    _upd_status_write "running" "restart_services" "90" "$(_upd_status_msg restart_services "$lang")" "" "$cur" "$remote" "$branch" "$sha" "$started_at"
    log_info "$(t upd_self_restarting)"
    _upd_mark "update_restarting" "bot,web"

    bnotify="${GODNS_BOT_UPDATED_FILE:-${GODNS_BOT_STATE:-/opt/godns/bot/state}/updated.json}"
    if [ -f "$bnotify" ] && [ -w "$bnotify" ]; then
        python3 - "$bnotify" "$cur" "$remote" "$branch" <<'PY' 2>/dev/null || true
import json, sys
p, fv, tv, br = sys.argv[1:5]
try:
    d = json.load(open(p, encoding="utf-8"))
except Exception:
    d = {}
if isinstance(d, dict):
    d["from"] = d.get("from") or fv
    d["to"] = tv
    d["branch"] = br
    d["state"] = "done"
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False)
PY
    fi

    if [ "${GODNS_SELF_UPDATE_INPROC:-0}" = "1" ]; then
        if declare -F godns_bot_sync_app >/dev/null 2>&1; then godns_bot_sync_app || true; fi
        if declare -F webui_sync_app     >/dev/null 2>&1; then webui_sync_app     || true; fi
    else
        (
            # shellcheck source=/dev/null
            . "${inst_dir}/lib/common.sh" || exit 0
            if [ "${BASH_VERSINFO[0]:-0}" -ge 4 ] && [ -r "${inst_dir}/lib/i18n.sh" ]; then
                # shellcheck source=/dev/null
                . "${inst_dir}/lib/i18n.sh" || true
                load_language "$(detect_language)" >/dev/null 2>&1 || true
            fi
            for _smod in bot webui; do
                if [ -r "${inst_dir}/lib/${_smod}.sh" ]; then
                    # shellcheck source=/dev/null
                    . "${inst_dir}/lib/${_smod}.sh" || true
                fi
            done
            if declare -F godns_bot_sync_app >/dev/null 2>&1; then godns_bot_sync_app || true; fi
            if declare -F webui_sync_app     >/dev/null 2>&1; then webui_sync_app     || true; fi
        ) || true
    fi

    _upd_status_write "done" "done" "100" "$(_upd_status_msg done "$lang")" "" "$cur" "$remote" "$branch" "$sha" "$started_at"
    _upd_mark "update_done" "$remote" "$branch" "$sha"
    log_success "$(tf upd_self_done "$remote" "$branch")"
    rm -rf "$tmp" "$lock_dir" 2>/dev/null || true
    return 0
}
