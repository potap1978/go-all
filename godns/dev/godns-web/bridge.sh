#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — мост веб-панели: server.py зовёт отсюда те же функции lib/*.sh,
# что выполняет SSH-меню. Один вызов = одно действие, всё неинтерактивно.
#
# Аргументы — только идентификаторы (порт, id провайдера, имя файла копии).
# Секретов в argv не бывает по построению: /proc/<pid>/cmdline читает любой
# локальный пользователь. Путь DoH своего апстрима (custom_probe/custom_add)
# приходит переменной окружения GODNS_CUSTOM_PATH: /proc/<pid>/environ
# читает только владелец процесса, а у чужого резолвера путь может быть
# чужим секретом.
#
# Дерево программы задаёт GODNS_PROGRAM_DIR (пишется в юнит godns-web при
# установке). Мост НЕ исполняет godns.sh — тот запускает main() при source;
# грузятся только библиотеки.
set -euo pipefail

GODNS_PROGRAM_DIR="${GODNS_PROGRAM_DIR:-/opt/godns-installer}"
LIB="${GODNS_PROGRAM_DIR}/lib"
# engine_load и stats.sh ищут файлы через GODNS_LIB_DIR — задаём до source.
GODNS_LIB_DIR="${GODNS_LIB_DIR:-$LIB}"
export GODNS_LIB_DIR

if [ ! -r "${LIB}/common.sh" ]; then
    # Двуязычно: это печатается ДО подключения lib/i18n.sh, то есть
    # таблицы строк ещё нет. Тот же приём, что у ранних стражей проекта.
    echo "bridge: нет ${LIB}/common.sh — проверьте GODNS_PROGRAM_DIR" >&2
    echo "bridge: no ${LIB}/common.sh — check GODNS_PROGRAM_DIR" >&2
    exit 3
fi

ACTION="${1:-}"
shift || true

# ── лёгкий путь: только common.sh ───────────────────────────────────────
# «drifted» дёргается панелью каждые десять секунд; полная загрузка всех
# библиотек на каждый тик — сотни миллисекунд впустую.
. "${LIB}/common.sh"

if [ "$ACTION" = "drifted" ]; then
    if godns_config_drifted; then exit 0; else exit 1; fi
fi

# Сроки: до какого числа ОПЛАЧЕН домен и до какого годен СЕРТИФИКАТ.
# Два разных срока с разными последствиями, поэтому и отдаются раздельно.
# domain_expiry_cached сети не касается: читает кэш, а протухший обновляет
# в фоне — панель не должна ждать WHOIS.
if [ "$ACTION" = "expiry" ]; then
    . "${LIB}/domain.sh"
    . "${LIB}/certs.sh"
    _d=$(config_get domain "") || _d=""
    _c=$(config_get cert_path "") || _c=""
    printf 'domain\t%s\n' "$_d"
    printf 'registered\t%s\n' "$(domain_expiry_cached "$_d" 2>/dev/null | tr '\t' ' ')"
    printf 'cert\t%s\n' "$(certs_expiry_iso "$_c" 2>/dev/null)"
    exit 0
fi

# ── полный набор — как в godns.sh, минус мастера и update ───────────────
. "${LIB}/i18n.sh"
. "${LIB}/certs.sh"
. "${LIB}/certs_issue.sh"
if [ -r "${LIB}/ipcert.sh" ]; then
    . "${LIB}/ipcert.sh"
fi
if [ -r "${LIB}/sni.sh" ]; then
    . "${LIB}/sni.sh"
fi
if [ -r "${LIB}/warp.sh" ]; then
    . "${LIB}/warp.sh"
fi
. "${LIB}/providers.sh"
. "${LIB}/bench.sh"
. "${LIB}/engine.sh"
. "${LIB}/logs.sh"
. "${LIB}/stats.sh"
. "${LIB}/filters.sh"
. "${LIB}/users.sh"
. "${LIB}/qr.sh"
. "${LIB}/selftest.sh"
. "${LIB}/backup.sh"
# update.sh — ради godns_config_migrate: восстановление копии
# зовёт её через `declare -F`, и без этой строки миграция схемы
# молча не выполнялась именно здесь, а в SSH выполнялась.
. "${LIB}/update.sh"
. "${LIB}/webui.sh"
# bot.sh — ради godns_bot_installed. Восстановление копии проверяет, на
# месте ли бот, и в процессе панели этой функции не было: command not
# found под `!` читается как «не установлен», то есть панель ВСЕГДА
# сообщала «бот пропал» при развороте архива с ботом.
. "${LIB}/bot.sh"

_bridge_lang="${GODNS_LANG:-}"
if [ "$_bridge_lang" != "ru" ] && [ "$_bridge_lang" != "en" ]; then
    _bridge_lang=$(detect_language) || _bridge_lang="ru"
fi
load_language "$_bridge_lang" || true
engine_select "$(config_get engine dnsdist)" || exit 3

# Мост неинтерактивен: stdin закрыт, чтобы ни один случайный read не
# завис в ожидании оператора, которого здесь нет.
exec </dev/null

# Разрешаем только известные имена файлов копий — и никогда пути.
_bridge_backup_path() {
    local name="$1"
    case "$name" in
        */*|*..*) return 1 ;;
        *.tar.gz|*.tar.gz.enc) : ;;
        *) return 1 ;;
    esac
    printf '%s/%s' "${GODNS_BACKUP_DIR:-/root/godns-backups}" "$name"
    return 0
}

rc=0
case "$ACTION" in
    # ── данные (stdout — только машинный вывод) ─────────────────────────
    catalog)          webui_catalog_tsv || rc=$? ;;
    custom_list)      webui_custom_list_tsv || rc=$? ;;
    backup_list)      webui_backup_list_tsv || rc=$? ;;
    users_list)       webui_users_list_json || rc=$? ;;
    user_get)         webui_user_get_json "${1:-}" || rc=$? ;;
    filters_status)   webui_filters_status_json || rc=$? ;;
    filters_custom_get) webui_filters_custom_get || rc=$? ;;
    filters_test)     webui_filters_test "${1:-}" || rc=$? ;;
    ip_map)           webui_ip_map_json "$@" || rc=$? ;;
    logs_status)      webui_logs_status_json || rc=$? ;;
    cert_list)        webui_cert_list_json || rc=$? ;;
    setup_scan_certs) webui_setup_scan_certs_json || rc=$? ;;
    setup_issue_ip)   webui_setup_issue_ip "${1:-}" "${2:-no}" "${3:-yes}" || rc=$? ;;
    setup_probe_doh)  webui_setup_probe_doh "${1:-_admin}" || rc=$? ;;
    bench)
        # bench_run_all печатает в stdout путь к JSON результатов —
        # его содержимое и есть ответ моста.
        p=$(bench_run_all) || p=""
        if [ -n "$p" ] && [ -s "$p" ]; then cat "$p"; else rc=1; fi
        ;;

    # ── действия (stdout+stderr — текст для оператора) ──────────────────
    show_config)      engine_show_config || rc=$? ;;
    logs)             engine_logs "${1:-60}" || rc=$? ;;
    upstream_report)  engine_upstream_report || rc=$? ;;
    reload_certs)     engine_reload_certs || rc=$? ;;
    service_restart)  webui_service_restart || rc=$? ;;
    apply)            webui_apply || rc=$? ;;
    cert_rehook)      webui_cert_rehook || rc=$? ;;
    cert_select)      webui_cert_select "${1:-}" || rc=$? ;;
    cert_issue)       webui_cert_issue "${1:-}" || rc=$? ;;
    setup_issue_domain) webui_setup_issue_domain "${1:-}" || rc=$? ;;
    setup_deploy)     webui_setup_deploy || rc=$? ;;
    rotate_path)      webui_rotate_path || rc=$? ;;
    set_ports)        webui_set_ports "${1:-}" "${2:-}" || rc=$? ;;
    set_dot)          webui_set_dot "${1:-}" || rc=$? ;;
    set_upstreams)    webui_set_upstreams "${1:-}" "${2:-}" || rc=$? ;;
    set_bind)         webui_set_bind "${1:-}" "${2:-}" "${3:-}" "${4:-}" || rc=$? ;;
    set_ratelimit)    webui_set_ratelimit "${1:-}" || rc=$? ;;
    set_querylog)     webui_set_querylog "${1:-}" || rc=$? ;;
    logs_sweep)       godns_logs_cleanup_now || rc=$? ;;
    qr_ensure)        godns_qr_ensure >/dev/null 2>&1 || rc=$? ;;
    # ── panel access management ─────────────────────────────────────────
    panel_set_access) webui_panel_set_access "${1:-}" "${2:-}" "no_restart" || rc=$? ;;
    panel_rotate_path) webui_rotate_panel_path "no_restart" || rc=$? ;;
    panel_reset_password) webui_reset_password "${1:-}" || rc=$? ;;
    panel_set_login)  webui_set_login "${1:-}" || rc=$? ;;
    panel_toggle_public) webui_toggle_public "${1:-}" || rc=$? ;;
    panel_toggle_trust_tunnel) webui_toggle_trust_tunnel "${1:-}" || rc=$? ;;
    panel_issue_pending) webui_issue_pending_password || rc=$? ;;
    # ── personal users (secret token strictly in GODNS_USER_TOKEN env) ──
    user_add)         webui_user_add "${1:-}" "${2:-global}" "${3:-}" || rc=$? ;;
    user_update)      webui_user_update "${1:-}" "${2:-}" "${3:-global}" "${4:-}" || rc=$? ;;
    user_toggle)      webui_user_toggle "${1:-}" "${2:-}" || rc=$? ;;
    users_set_sni)    users_ensure_init && users_set_sni "${1:-}" "${2:-}" || rc=$? ;;
    user_rotate)      webui_user_rotate "${1:-}" || rc=$? ;;
    user_remove)      webui_user_remove "${1:-}" || rc=$? ;;
    user_profile)     webui_user_profile_write "${1:-}" "${2:-_admin}" || rc=$? ;;
    # ── filter lists (URL strictly in GODNS_FILTER_URL, rules in GODNS_FILTER_RULES_FILE) ──
    filters_settings) webui_filters_settings "${1:-}" "${2:-}" "${3:-}" || rc=$? ;;
    filters_source_toggle) webui_filters_source_toggle "${1:-}" "${2:-}" || rc=$? ;;
    filters_source_add) webui_filters_source_add "${1:-}" "${2:-yes}" || rc=$? ;;
    filters_source_remove) webui_filters_source_remove "${1:-}" || rc=$? ;;
    filters_custom_set) webui_filters_custom_set || rc=$? ;;
    filters_sync)     webui_filters_sync "${1:-}" || rc=$? ;;
    # ── свои апстримы. Путь DoH — ТОЛЬКО из окружения: в argv он был бы
    # виден любому локальному пользователю через /proc/<pid>/cmdline, а у
    # чужого резолвера путь может быть чужим секретом. Порядок argv:
    # custom_probe proto host port ack · custom_add proto host port name
    # enable ack · custom_remove id ──
    custom_probe)     webui_custom_probe  "${1:-}" "${2:-}" "${3:-}" "${GODNS_CUSTOM_PATH:-}" "${4:-no}" || rc=$? ;;
    custom_add)       webui_custom_add    "${1:-}" "${2:-}" "${3:-}" "${GODNS_CUSTOM_PATH:-}" "${4:-}" "${5:-no}" "${6:-no}" || rc=$? ;;
    custom_remove)    webui_custom_remove "${1:-}" || rc=$? ;;
    check_quick)      selftest_quick || rc=$? ;;
    check_full)       selftest_full || rc=$? ;;
    check_leak)       selftest_leak_audit || rc=$? ;;
    check_external)   webui_external_check || rc=$? ;;
    snip_routers)     selftest_snip_routers || rc=$? ;;
    snip_os)          selftest_snip_os || rc=$? ;;
    snip_browsers)    selftest_snip_browsers || rc=$? ;;
    phone_profile)    st_apple_profile_write || rc=$? ;;
    # ── SNI proxy lifecycle (soft opt-in, returns JSON) ─────────────────
    sni-apply|sni_apply)
        if declare -F sni_apply >/dev/null 2>&1; then
            _sni_out=""
            if _sni_out=$(sni_apply 2>&1); then
                _sni_st="disabled"
                if declare -F sni_status >/dev/null 2>&1; then
                    _sni_st=$(sni_status 2>/dev/null) || _sni_st="disabled"
                fi
                python3 -c 'import json,sys; print(json.dumps({"ok":True,"status":sys.argv[1],"output":sys.argv[2]},ensure_ascii=False))' "$_sni_st" "$_sni_out"
            else
                rc=$?
                python3 -c 'import json,sys; print(json.dumps({"ok":False,"error":sys.argv[1] or "sni_apply failed","output":sys.argv[1]},ensure_ascii=False))' "$_sni_out"
            fi
        else
            printf '{"ok":false,"error":"sni_module_missing"}\n'
            rc=1
        fi
        ;;
    sni-status|sni_status)
        if declare -F sni_status >/dev/null 2>&1; then
            _sni_st=$(sni_status 2>/dev/null) || _sni_st="disabled"
            _sni_el="true"; _sni_er=""
            if declare -F sni_check_eligible >/dev/null 2>&1; then
                if ! _sni_er=$(sni_check_eligible 2>/dev/null); then
                    _sni_el="false"
                fi
            fi
            python3 -c 'import json,sys; print(json.dumps({"ok":True,"status":sys.argv[1],"eligible":sys.argv[2]=="true","ineligible_reason":sys.argv[3]},ensure_ascii=False))' "$_sni_st" "$_sni_el" "$_sni_er"
        else
            printf '{"ok":false,"status":"disabled","error":"sni_module_missing"}\n'
            rc=1
        fi
        ;;
    # ── Cloudflare WARP egress lifecycle (secrets strictly via GODNS_WARP_KEY_FILE) ──
    warp-status|warp_status)         webui_warp_status "${1:-}" || rc=$? ;;
    warp-setup|warp_setup)           webui_warp_setup "${1:-no}" || rc=$? ;;
    warp-apply-key|warp_apply_key)   webui_warp_apply_key || rc=$? ;;
    warp-connect|warp_connect)       webui_warp_connect || rc=$? ;;
    warp-disconnect|warp_disconnect) webui_warp_disconnect || rc=$? ;;
    gh_token_save)
        if [ -n "${GODNS_GH_TOKEN_FILE:-}" ] && [ -f "${GODNS_GH_TOKEN_FILE}" ] && [ ! -L "${GODNS_GH_TOKEN_FILE}" ]; then
            _gh_tok=$(head -n1 "${GODNS_GH_TOKEN_FILE}" 2>/dev/null | tr -d '\r\n') || _gh_tok=""
            godns_gh_token_save "$_gh_tok" || rc=$?
            _gh_tok=""
        else
            rc=1
        fi
        ;;
    backup_create)    godns_backup_create "${1:-}" || rc=$? ;;
    backup_prune)     godns_backup_prune || rc=$? ;;
    backup_schedule_set) godns_backup_schedule_set "${1:-off}" || rc=$? ;;
    backup_restore)
        arc=$(_bridge_backup_path "${1:-}") || arc=""
        if [ -z "$arc" ] || [ ! -f "$arc" ]; then
            log_error "$(tf bk_not_found "${1:-?}")"
            rc=1
        else
            # Третий аргумент yes = без confirm: слово-подтверждение уже
            # введено в браузере. Пароль копии через argv не передаётся —
            # шифрованные копии восстанавливаются только из SSH-меню.
            godns_backup_restore "$arc" "" "yes" || rc=$?
        fi
        ;;
    *)
        echo "$(tf webui_bridge_unknown "${ACTION}")" >&2
        rc=2
        ;;
esac

# Мусор от временных файлов подчищается всегда: мост живёт секунды, но
# зовётся часто.
cleanup_temp_files || true
exit "$rc"
