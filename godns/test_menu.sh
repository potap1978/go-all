#!/usr/bin/env bash
# goDNS — меню исполняется, а не только грепается.
#
# Мутационный аудит нашёл дыру размером в файл: godns.sh (около двух тысяч
# строк) не запускал ни один тест. Перепутанные местами пункты меню — 1↔2
# в разделе «Наблюдение» — прошли ВЕСЬ набор зелёными: структурные стражи
# смотрят на форму, а не на то, что случится по нажатию.
#
# Здесь меню действительно исполняется. Проверяется два разных
# утверждения:
#
#   1) НАЖАТИЕ N ЗОВЁТ ИМЕННО ЭТО ДЕЙСТВИЕ. Таблица ниже — контракт: она
#      закреплена руками, и любая перестановка пунктов её ломает. Да, она
#      повторяет код — в этом и смысл: без второй записи перестановку
#      нечем заметить.
#
#   2) ЧТО НАПЕЧАТАНО, ТО И ПРИНИМАЕТСЯ. Это утверждение выводится из
#      самого меню, а не из таблицы: каждый номер на экране обязан иметь
#      ветку в case, и каждая ветка — строку на экране. Именно так ловится
#      «пункт 6 напечатан, но не работает» и дубль «1)», уже случавшийся.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "${BASH_VERSINFO[0]}" -lt 4 ]; then
    echo "  test_menu.sh: нужен bash 4.0+ — сейчас ${BASH_VERSION}." >&2
    exit 0
fi

G=$'\033[0;32m'; R=$'\033[0;31m'; D=$'\033[2m'; B=$'\033[1m'; N=$'\033[0m'
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); printf "  ${G}✓${N} %s\n" "$1"; }
bad() { FAIL=$((FAIL+1)); printf "  ${R}✗${N} %s\n" "$1"
        [ -n "${2:-}" ] && printf "      ${D}%s${N}\n" "$2"; }
head_() { printf "\n${B}── %s${N}\n" "$1"; }

SB=$(mktemp -d) || exit 1
trap 'rm -rf "$SB"' EXIT

# ── песочница по путям И по действиям над системой ──────────────────────
# CLAUDE.md: заглушки объявляются ДО подключения библиотек и не молчат, а
# ПИШУТ вызовы — иначе они спрятали бы настоящую поломку.
SYSLOG="${SB}/system-calls.log"
: > "$SYSLOG"
systemctl() { echo "systemctl $*" >> "$SYSLOG"; return 0; }
userdel()   { echo "userdel $*"   >> "$SYSLOG"; return 0; }
useradd()   { echo "useradd $*"   >> "$SYSLOG"; return 0; }
journalctl() { echo "journalctl $*" >> "$SYSLOG"; return 0; }
ufw()       { echo "ufw $*"       >> "$SYSLOG"; return 0; }
nft()       { echo "nft $*"       >> "$SYSLOG"; return 1; }
export -f systemctl userdel useradd journalctl ufw nft

export GODNS_DIR="${SB}/opt" GODNS_ETC="${SB}/etc"
export GODNS_CONFIG="${SB}/opt/config.json"
export GODNS_BACKUP_DIR="${SB}/backups"
export GODNS_BOT_UNIT_DIR="${SB}/units"
export GODNS_STATS_DIR="${SB}/varlib"
export GODNS_STATS_FILE="${GODNS_STATS_DIR}/stats.tsv"
export GODNS_USER_STATS_FILE="${GODNS_STATS_DIR}/user_stats.tsv"
export GODNS_FILTERS_VAR="${GODNS_STATS_DIR}/filters"
export DNSDIST_CONF="${SB}/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="${SB}/etc/systemd/system/dnsdist.service.d"
mkdir -p "$GODNS_DIR" "$GODNS_ETC" "$GODNS_BACKUP_DIR" "$GODNS_BOT_UNIT_DIR" "$GODNS_STATS_DIR" "$GODNS_FILTERS_VAR" "$(dirname "$DNSDIST_CONF")"

source "${SCRIPT_DIR}/lib/common.sh"
source "${SCRIPT_DIR}/lib/i18n.sh"
load_language >/dev/null 2>&1 || true

# godns.sh при `source` запускает main() — берём функции меню и проверяемых экранов.
eval "$(sed -n '/^_back()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
eval "$(sed -n '/^_wiz_header()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
eval "$(sed -n '/^_port_is_ours()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
eval "$(sed -n '/^_port_warn_if_busy()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
eval "$(sed -n '/^_ask_port()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
for fn in main_menu submenu_connect submenu_observe submenu_dns submenu_godns \
          _tui_trunc _ipmap_clean_owner _wizard_render_cert_choices \
          wizard_entry wizard_ratelimit wizard_bind_ip wizard_ports \
          _wizard_resolve_ipcert_target _wizard_issue_ip_cert wizard_cert cli_setup_link \
          _dash_pad _dash_row show_dashboard \
          _webui_password_file_path _webui_password_status_tsv _webui_write_password_stdin \
          _webui_print_issued_credentials cli_webui_ensure_initial_password \
          cli_webui_detect_ssh_port cli_webui_bot_admins_count cli_webui_access_screen \
          submenu_remote submenu_backup_schedule; do
    eval "$(sed -n "/^${fn}()/,/^}/p" "${SCRIPT_DIR}/godns.sh")"
done

# ── подмены, превращающие меню в наблюдаемое ────────────────────────────
ACTIONS="${SB}/actions.log"
# Пишем ВЕСЬ вызов, а не только имя: в «Расписании» все четыре пункта зовут
# одну функцию и различаются аргументом (daily/weekly/monthly/off) — без
# аргумента перестановка пунктов была бы неотличима.
run_action() { echo "$*" >> "$ACTIONS"; return 0; }
show_dashboard() { :; }
_menu_stats_paint() { GODNS_MENU_STATS_ROWS=0; return 0; }
_menu_stats_repaint() { return 0; }
_say_bye() { return 0; }
godns_state_present() { [ "${_TEST_STATE_PRESENT:-yes}" = "yes" ]; }
# Заголовки и состояния пунктов зовут настоящие функции движка; в песочнице
# их нет и быть не должно — меню обязано рисоваться и без работающей службы.
engine_query_log_state() { echo off; }
engine_is_installed()    { return 1; }
engine_is_running()      { return 1; }
godns_bot_installed()    { return 1; }
webui_installed()        { return 1; }
webui_running()          { return 1; }
webui_status_line()      { echo "не установлена"; }
webui_url()              { echo "https://example.test:9445/PaNeLsEcReT12345/"; }
users_count()            { echo 2; }
users_active_count()     { echo 1; }
godns_backup_schedule_label() { echo "выключено"; }
prov_custom_count() { echo 0; }
# Настроенная машина: без домена «Как подключиться» честно выходит на
# первой же строке, и проверять там было бы нечего.
config_get() {
    case "$1" in
        domain)      echo "example.test" ;;
        doh_port)    echo 443 ;;
        dot_port)    echo 853 ;;
        doh_path)    echo "abcdefgh1234" ;;
        dot_enabled) echo yes ;;
        policy)      echo roundrobin ;;
        upstream_ids) echo "cloudflare" ;;
        *)           echo "" ;;
    esac
}
sleep() { :; }

# Одно нажатие: печатаем экран, жмём N, затем 0 (выход).
#
# Экран сам может звать действия при отрисовке: «Расписание» показывает
# состояние таймера через run_action, и наивный `head -1` возвращал ЕГО,
# а не выбранный пункт. Поэтому сначала снимаем базовый след «зашёл и
# сразу вышел», а потом вычитаем его из следа нажатия.
_press_raw() {
    : > "$ACTIONS"
    printf '%s' "$2" | "$1" >/dev/null 2>&1 || true
    cat "$ACTIONS" 2>/dev/null
}
press() {  # press <подменю> <клавиша> → вызванное действие с аргументами
    local base chosen
    base=$(_press_raw "$1" $'0\n')
    chosen=$(_press_raw "$1" "$2"$'\n0\n')
    # grep -vxF -f: убираем строки отрисовки, оставляя только новое.
    printf '%s\n' "$chosen" | grep -vxF -f <(printf '%s\n' "$base") 2>/dev/null | head -1
}
screen() { printf '0\n' | "$1" 2>&1 | sed 's/\x1b\[[0-9;]*m//g'; }

# ═══════════════════════════════════════════════════════════════════════
head_ "нажатие зовёт именно своё действие"
# Контракт. Ломается при любой перестановке пунктов.
while IFS='|' read -r menu key want; do
    [ -n "${menu:-}" ] || continue
    got=$(press "$menu" "$key")
    if [ "$got" = "$want" ]; then
        ok "${menu#submenu_} ${key} → ${want}"
    else
        bad "${menu#submenu_} ${key} → ${want}" "вызвалось: ${got:-<ничего>}"
    fi
done <<'TABLE'
main_menu|1|submenu_connect
main_menu|2|submenu_observe
main_menu|3|submenu_dns
main_menu|4|submenu_godns
main_menu|5|submenu_remote
submenu_connect|1|selftest_snip_phone_qr
submenu_connect|2|selftest_snip_apple_profile
submenu_connect|3|selftest_snip_routers
submenu_connect|4|selftest_snip_os
submenu_connect|5|selftest_snip_browsers
submenu_connect|6|selftest_snip_all
submenu_connect|7|cli_users_list
submenu_connect|8|cli_users_add_flow
submenu_connect|9|reconfigure cli_users_toggle
submenu_connect|10|reconfigure cli_users_filter_mode
submenu_connect|11|cli_users_rotate_flow
submenu_connect|12|reconfigure cli_users_remove
submenu_connect|13|reconfigure cli_users_sni_toggle
submenu_connect|14|cli_snip_local_vpn
submenu_observe|1|selftest_quick
submenu_observe|2|selftest_full
submenu_observe|3|selftest_leak_audit
submenu_observe|4|selftest_external_check
submenu_observe|5|engine_live_monitor
submenu_observe|6|engine_upstream_report
submenu_observe|7|godns_stats_screen
submenu_observe|8|engine_logs_follow
submenu_observe|9|godns_logs_report
submenu_observe|10|godns_logs_cleanup_now
submenu_observe|11|logs_rate_and_source
submenu_observe|12|toggle_query_log
submenu_dns|1|reconfigure wizard_upstreams
submenu_dns|2|reconfigure wizard_policy
submenu_dns|3|measure_only
submenu_dns|4|reconfigure custom_upstream_add
submenu_dns|5|reconfigure custom_upstream_remove
submenu_dns|6|reconfigure wizard_bind_ip
submenu_dns|7|reconfigure wizard_ports
submenu_dns|8|cli_rotate_path_ask
submenu_dns|9|reconfigure toggle_dot
submenu_dns|10|reconfigure cli_filters_toggle
submenu_dns|11|reconfigure cli_filters_presets
submenu_dns|12|reconfigure cli_filters_sources
submenu_dns|13|reconfigure cli_filters_custom_rules
submenu_dns|14|cli_filters_sync_and_schedule
submenu_dns|15|reconfigure cli_filters_action
submenu_dns|16|cli_filters_test_domain
submenu_dns|17|reconfigure wizard_cert
submenu_dns|18|cert_show_current
submenu_dns|19|cert_reinstall_hook
submenu_dns|20|reconfigure certs_issue_interactive
submenu_dns|21|reconfigure wizard_ratelimit
submenu_dns|22|cli_sni_toggle
submenu_dns|23|cli_sni_presets
submenu_dns|24|cli_sni_status
submenu_dns|25|cli_sni_warp
submenu_godns|1|engine_status
submenu_godns|2|service_restart
submenu_godns|3|engine_reload_certs
submenu_godns|4|engine_show_config
submenu_godns|5|godns_backup_interactive
submenu_godns|6|godns_backup_list
submenu_godns|7|godns_backup_restore_interactive
submenu_godns|8|prune_backups_ask
submenu_godns|9|submenu_backup_schedule
submenu_godns|10|godns_logs_apply_all
submenu_godns|11|language_menu
submenu_godns|12|submenu_about
submenu_godns|13|cli_update_interactive
submenu_godns|14|cli_github_settings
submenu_godns|99|uninstall_godns
submenu_remote|1|godns_bot_setup_wizard
submenu_remote|2|godns_bot_status
submenu_remote|3|godns_bot_claim_code_show
submenu_remote|4|godns_bot_admins_show
submenu_remote|5|godns_bot_restart
submenu_remote|6|godns_bot_logs
submenu_remote|7|godns_bot_remove
submenu_remote|8|cli_webui_install
submenu_remote|9|cli_webui_access_screen
submenu_remote|10|cli_webui_reset_password
submenu_remote|11|cli_webui_toggle_public
submenu_remote|12|cli_webui_toggle_trust_tunnel
submenu_remote|13|webui_restart
submenu_remote|14|cli_webui_rotate_path_ask
submenu_remote|15|cli_webui_remove_ask
submenu_backup_schedule|1|godns_backup_schedule_set daily
submenu_backup_schedule|2|godns_backup_schedule_set weekly
submenu_backup_schedule|3|godns_backup_schedule_set monthly
submenu_backup_schedule|4|godns_backup_schedule_set off
TABLE

# На ненастроенной машине main_menu показывает мастер под «1)», а «Как подключиться» под «6)».
_TEST_STATE_PRESENT="no"
got_wiz=$(press main_menu 1)
[ "$got_wiz" = "wizard_entry" ] && ok "main_menu (свежая машина) 1 → wizard_entry" || bad "main_menu (свежая) 1 → wizard_entry" "вызвалось: $got_wiz"
got_cn6=$(press main_menu 6)
[ "$got_cn6" = "submenu_connect" ] && ok "main_menu (свежая машина) 6 → submenu_connect" || bad "main_menu (свежая) 6 → submenu_connect" "вызвалось: $got_cn6"
_TEST_STATE_PRESENT="yes"

# K-3 chooser: wizard_entry 1 -> cli_setup_link, 2 -> wizard_full, 0 -> _back
: > "$ACTIONS"; printf '1\n' | wizard_entry >/dev/null 2>&1 || true
[ "$(cat "$ACTIONS")" = "cli_setup_link" ] \
    && ok "wizard_entry 1 → cli_setup_link" \
    || bad "wizard_entry 1 → cli_setup_link" "$(cat "$ACTIONS")"
: > "$ACTIONS"; printf '2\n' | wizard_entry >/dev/null 2>&1 || true
[ "$(cat "$ACTIONS")" = "wizard_full" ] \
    && ok "wizard_entry 2 → wizard_full" \
    || bad "wizard_entry 2 → wizard_full" "$(cat "$ACTIONS")"
: > "$ACTIONS"; GODNS_SUBMENU_BACK="no"; wizard_entry >/dev/null 2>&1 <<< '0' || true
[ "$GODNS_SUBMENU_BACK" = "yes" ] \
    && ok "wizard_entry 0 → _back" \
    || bad "wizard_entry 0 → _back" "GODNS_SUBMENU_BACK=$GODNS_SUBMENU_BACK"

# ═══════════════════════════════════════════════════════════════════════
head_ "что напечатано, то и принимается"
# Выводится из самого меню, а не из таблицы выше: сравниваем номера на
# экране с метками case. Так ловится «пункт напечатан, но мёртв» и дубль
# номера — обе ошибки в этом меню уже случались.
for menu in submenu_connect submenu_observe submenu_dns submenu_godns \
            submenu_remote submenu_backup_schedule; do
    shown=$(screen "$menu" \
        | grep -oE '^[[:space:]]+[0-9]+\)' | tr -d ' )' | sort -u)
    branches=$(sed -n "/^${menu}()/,/^}/p" "${SCRIPT_DIR}/godns.sh" \
        | sed -n '/case "\$choice" in/,/esac/p' \
        | grep -oE '^[[:space:]]+[0-9]+\)' | tr -d ' )' | sort -u)
    if [ -z "$shown" ]; then
        bad "${menu#submenu_}: экран не напечатал ни одного номера"
        continue
    fi
    dupes=$(printf '%s\n' "$shown" | uniq -d)
    if [ -n "$dupes" ]; then
        bad "${menu#submenu_}: номер напечатан дважды" "$(echo $dupes)"
    else
        ok "${menu#submenu_}: номера на экране не повторяются ($(echo $shown | wc -w | tr -d ' ') шт)"
    fi
    dead=$(comm -23 <(printf '%s\n' "$shown") <(printf '%s\n' "$branches"))
    if [ -n "$dead" ]; then
        bad "${menu#submenu_}: напечатан, но не принимается" "$(echo $dead)"
    else
        ok "${menu#submenu_}: каждый напечатанный номер принимается"
    fi
    hidden=$(comm -13 <(printf '%s\n' "$shown") <(printf '%s\n' "$branches"))
    if [ -n "$hidden" ]; then
        bad "${menu#submenu_}: ветка есть, строки нет" "$(echo $hidden)"
    else
        ok "${menu#submenu_}: каждая ветка видна на экране"
    fi
done

# ═══════════════════════════════════════════════════════════════════════
head_ "выход и неверный ввод"
: > "$ACTIONS"; GODNS_SUBMENU_BACK="no"
submenu_observe >/dev/null 2>&1 <<< '0' || true
[ "$GODNS_SUBMENU_BACK" = "yes" ] \
    && ok "«0» помечает выход по «Назад» (одно нажатие, не два)" \
    || bad "«0» не пометил выход" "GODNS_SUBMENU_BACK=$GODNS_SUBMENU_BACK"

: > "$ACTIONS"; GODNS_SUBMENU_BACK="no"
submenu_observe </dev/null >/dev/null 2>&1 || true
[ "$GODNS_SUBMENU_BACK" = "yes" ] \
    && ok "Ctrl-D тоже помечает выход по «Назад»" \
    || bad "Ctrl-D не пометил выход"

out=$(printf 'чепуха\n0\n' | submenu_observe 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
if printf '%s' "$out" | grep -q "$(t invalid_choice)"; then
    ok "неверный ввод ругается и остаётся в подменю"
else
    bad "неверный ввод не назван" "$(printf '%s' "$out" | tail -2)"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "меню не трогает систему"
# Тот же инвариант, что у остальных наборов: прогон на сервере с
# установленным goDNS однажды остановил живого бота и удалил его
# пользователя. Здесь действия заглушены run_action, но экраны рисуют
# состояние — и вот они системные команды звать МОГУТ.
if [ -s "$SYSLOG" ]; then
    bad "рисование меню позвало системные команды" "$(head -3 "$SYSLOG")"
else
    ok "рисование меню не позвало ни systemctl, ни userdel, ни ufw"
fi

head_ "wizard_ratelimit исполняется: Enter, Ctrl-D, мусор, нули, переполнение"
# Мастер лимита никем не исполнялся (мутация ревью: «Ctrl-D = Enter» и
# опечатки в проверке ввода проезжали все наборы). Гоняем его с подложенным
# движком и config_set: что записано и с каким кодом вышли.
_rl_run() {  # <stdin-текст или пусто для Ctrl-D>
    _RL=200
    engine_ratelimit_qps() { printf '%s' "$_RL"; }
    config_set() { _RL="$2"; return 0; }
    # НЕ через pipe: правая часть конвейера — подоболочка, и подложенный
    # config_set менял бы _RL только там (первая версия теста так и врала).
    if [ -n "${1:-}" ]; then wizard_ratelimit < <(printf '%b' "$1") >/dev/null 2>&1; else wizard_ratelimit </dev/null >/dev/null 2>&1; fi
    printf 'rc=%s|%s' "$?" "$_RL"
}
_w=$( _rl_run "" );               [ "$_w" = "rc=1|200" ] && ok "Ctrl-D — отмена, значение не тронуто" || bad "Ctrl-D: $_w"
_w=$( _rl_run '\n' );             [ "$_w" = "rc=0|200" ] && ok "Enter — оставить как есть" || bad "Enter: $_w"
_w=$( _rl_run '0\n' );            [ "$_w" = "rc=0|0" ]   && ok "0 — лимит выключен" || bad "0: $_w"
_w=$( _rl_run '08\n' );           [ "$_w" = "rc=0|8" ]   && ok "08 → 8 (не восьмеричное)" || bad "08: $_w"
_w=$( _rl_run 'abc\n300\n' );    [ "$_w" = "rc=0|300" ] && ok "мусор отвергнут, 300 принято" || bad "мусор→300: $_w"
_w=$( _rl_run '99999999999999999999\n250\n' ); [ "$_w" = "rc=0|250" ] && ok "двадцать знаков отвергнуты, 250 принято" || bad "переполнение: $_w"
_w=$( _rl_run '100001\n100000\n' ); [ "$_w" = "rc=0|100000" ] && ok "100001 отвергнуто, 100000 принято" || bad "потолок: $_w"

# ═══════════════════════════════════════════════════════════════════════
head_ "wizard_bind_ip и wizard_ports: карта соседей, выделенный IP под :443 и отмена"
(
    _BIP=""
    _BIP_PREV=""
    _BIP6=""
    _TEST_STATE_PRESENT="no"
    godns_ip_map_tsv() {
        cat <<'TSV'
C	govless	goVLESS pro	yes	vless.example.test	203.0.113.10 (:443 xray, :80 nginx)
C	gowarp	goWARP	yes	-	127.0.0.1:40000
I	203.0.113.20	4	no	free	-	-	-	443
I	203.0.113.10	4	yes	ip_busy	goVLESS pro (xray)	-	nginx	4443
A	all	0	no	ip_busy	goVLESS pro (xray)	-	nginx	4443
TSV
    }
    config_get() {
        case "$1" in
            bind_ip) echo "$_BIP" ;;
            bind_ip6) echo "$_BIP6" ;;
            doh_port) echo "" ;;
            dot_port) echo "" ;;
            dot_enabled) echo "no" ;;
            doh_path) echo "SecretPath123" ;;
            *) echo "${2:-}" ;;
        esac
    }
    config_set() {
        case "$1" in
            bind_ip) _BIP="$2" ;;
            bind_ip_prev) _BIP_PREV="$2" ;;
            bind_ip6) _BIP6="$2" ;;
            doh_port) _DOH_CHOSEN="$2" ;;
        esac
        return 0
    }
    port_in_use_on_ip() {
        # :443 busy on 203.0.113.10 and wildcard, FREE on dedicated 203.0.113.20!
        if [ "$1" = "443" ] && [ "$2" != "203.0.113.20" ]; then return 0; fi
        return 1
    }
    port_owner_on_ip() {
        if [ "$1" = "443" ] && [ "$2" != "203.0.113.20" ]; then echo "xray"; fi
        return 0
    }
    godns_neighbour_present() { echo "goVLESS"; return 0; }

    # 1. Ctrl-D cancels without modifying _BIP.
    wizard_bind_ip </dev/null >/dev/null 2>&1
    rc_eof=$?
    [ "$rc_eof" -ne 0 ] && [ -z "$_BIP" ] \
        && echo "OK_EOF" || echo "BAD_EOF:$rc_eof:$_BIP"

    # 2. Enter selects recommended free IP #1 (203.0.113.20) and renders neighbour map.
    # Run directly (not inside $(...) subshell) so shell-variable config_set persists!
    wizard_bind_ip < <(printf '\n') > "${SB}/wiz_ip_scr.raw" 2>&1
    rc_enter=$?
    scr_out=$(sed 's/\x1b\[[0-9;]*m//g' "${SB}/wiz_ip_scr.raw")
    if [ "$rc_enter" -eq 0 ] && [ "$_BIP" = "203.0.113.20" ] \
       && printf '%s' "$scr_out" | grep -q "goVLESS pro" \
       && printf '%s' "$scr_out" | grep -q "203.0.113.20"; then
        echo "OK_ENTER"
    else
        echo "BAD_ENTER:$rc_enter:$_BIP"
    fi

    # 3. With dedicated free Bind IP 203.0.113.20, wizard_ports offers 443 despite neighbour!
    _DOH_CHOSEN=""
    wizard_ports < <(printf '\nn\n\n') >/dev/null 2>&1
    [ "$_DOH_CHOSEN" = "443" ] && echo "OK_DEDICATED_443" || echo "BAD_DEDICATED:$_DOH_CHOSEN"

    # 4. Choosing option 3 (All interfaces) clears bind_ip, records bind_ip_prev, and wizard_ports offers 4443!
    wizard_bind_ip < <(printf '3\n') >/dev/null 2>&1
    _DOH_CHOSEN=""
    wizard_ports < <(printf '\nn\n\n') >/dev/null 2>&1
    [ -z "$_BIP" ] && [ "$_BIP_PREV" = "203.0.113.20" ] && [ "$_DOH_CHOSEN" = "4443" ] \
        && echo "OK_ALL_4443" || echo "BAD_ALL:$_BIP:$_BIP_PREV:$_DOH_CHOSEN"

    # 5. Dual-stack host where IPv6 :443 is BUSY: declining IPv6 writes bind_ip6="none" and defaults prompt to n!
    godns_ip_map_tsv() {
        printf 'I\t203.0.113.20\t4\tno\tfree\t-\t-\t-\t443\n'
        printf 'I\t2001:db8::10\t6\tyes\tbusy\tnginx\t-\t-\t4443\n'
        printf 'A\tall\t0\tno\tbusy\tnginx\t-\t-\t4443\n'
    }
    port_in_use_on_ip() {
        if [ "$1" = "443" ] && [ "$2" = "2001:db8::10" ]; then return 0; fi
        if [ "$1" = "4443" ]; then return 0; fi
        return 1
    }
    port_owner_on_ip() {
        if [ "$1" = "443" ] && [ "$2" = "2001:db8::10" ]; then echo "nginx"; fi
        if [ "$1" = "4443" ]; then echo "other"; fi
        return 0
    }
    # Pressing Enter twice (pick IP #1, then accept default [y/N] on busy IPv6) MUST leave _BIP6="none"!
    _BIP="203.0.113.20"
    _BIP6="2001:db8::10"
    wizard_bind_ip < <(printf '\n\n') >/dev/null 2>&1
    [ "$_BIP" = "203.0.113.20" ] && [ "$_BIP6" = "none" ] \
        && echo "OK_V6_BUSY_DEFAULT_NO" || echo "BAD_V6_BUSY:$_BIP:$_BIP6"

    # 6. Picking IPv6-only option (#2) sets bind_ip="none" and bind_ip6="2001:db8::10"
    wizard_bind_ip < <(printf '2\n') >/dev/null 2>&1
    [ "$_BIP" = "none" ] && [ "$_BIP6" = "2001:db8::10" ] \
        && echo "OK_V6_ONLY_NONE" || echo "BAD_V6_ONLY:$_BIP:$_BIP6"

    # 7. COEX-11: fallback DoH port skips 8444 (goVLESS panel) and picks 8453 when 443 and 4443 are busy!
    _BIP=""
    _BIP6=""
    _DOH_CHOSEN=""
    port_in_use_on_ip() {
        if [ "$1" = "443" ] || [ "$1" = "4443" ]; then return 0; fi
        return 1
    }
    wizard_ports < <(printf '\nn\n\n') >/dev/null 2>&1
    [ "$_DOH_CHOSEN" = "8453" ] && echo "OK_FALLBACK_8453" || echo "BAD_FALLBACK_8453:$_DOH_CHOSEN"

    # 8. R2-05: picking All interfaces (#3) on dual-stack host when bind_ip6=none defaults to [y/N] and preserves bind_ip6=none on Enter!
    _TEST_STATE_PRESENT="yes"
    godns_state_present() { [ "$_TEST_STATE_PRESENT" = "yes" ]; }
    port_in_use_on_ip() { return 1; }
    port_owner_on_ip() { return 0; }
    _BIP=""
    _BIP6="none"
    wizard_bind_ip < <(printf '\n\n') >/dev/null 2>&1
    [ -z "$_BIP" ] && [ "$_BIP6" = "none" ] && echo "OK_ALL_KEEP_V4ONLY" || echo "BAD_ALL_KEEP_V4ONLY:$_BIP:$_BIP6"
) > "${SB}/ipmap_test.out"

grep -q '^OK_EOF$' "${SB}/ipmap_test.out" \
    && ok "wizard_bind_ip: Ctrl-D отменяет без записи" \
    || bad "wizard_bind_ip Ctrl-D" "$(cat "${SB}/ipmap_test.out")"
grep -q '^OK_ENTER$' "${SB}/ipmap_test.out" \
    && ok "wizard_bind_ip: показывает соседей и по умолчанию берёт свободный IP под :443" \
    || bad "wizard_bind_ip Enter" "$(cat "${SB}/ipmap_test.out")"
grep -q '^OK_DEDICATED_443$' "${SB}/ipmap_test.out" \
    && ok "wizard_ports: на выделенном свободном IP предлагает 443 даже при соседе на VPS" \
    || bad "wizard_ports dedicated 443" "$(cat "${SB}/ipmap_test.out")"
grep -q '^OK_ALL_4443$' "${SB}/ipmap_test.out" \
    && ok "wizard_ports: на всех интерфейсах с соседом уходит на 4443 и сохраняет bind_ip_prev" \
    || bad "wizard_ports all 4443" "$(cat "${SB}/ipmap_test.out")"
grep -q '^OK_V6_BUSY_DEFAULT_NO$' "${SB}/ipmap_test.out" \
    && ok "wizard_bind_ip: при занятом [IPv6]:443 по умолчанию не привязывает IPv6 и пишет bind_ip6=none" \
    || bad "wizard_bind_ip v6 busy" "$(cat "${SB}/ipmap_test.out")"
grep -q '^OK_V6_ONLY_NONE$' "${SB}/ipmap_test.out" \
    && ok "wizard_bind_ip: выбор IPv6-only пишет bind_ip=none" \
    || bad "wizard_bind_ip v6 only" "$(cat "${SB}/ipmap_test.out")"
grep -q '^OK_FALLBACK_8453$' "${SB}/ipmap_test.out" \
    && ok "COEX-11: запасной порт DoH выбирает 8453 вместо 8444 (порт панели goVLESS)" \
    || bad "COEX-11 fallback 8453" "$(cat "${SB}/ipmap_test.out")"
grep -q '^OK_ALL_KEEP_V4ONLY$' "${SB}/ipmap_test.out" \
    && ok "R2-05: wizard_bind_ip сохраняет bind_ip6=none при выборе Все интерфейсы и Enter" \
    || bad "R2-05 wizard_bind_ip all v4only" "$(cat "${SB}/ipmap_test.out")"

# M-02 / LIVE-09: wizard_full resets GODNS_IN_WIZARD=no on abort & completion, and resets GODNS_SUBMENU_BACK=no
WIZ_STATE_OUT=$(
    eval "$(sed -n '/^wizard_full()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    run_action() { "$@" || true; }
    webui_install() { return 0; }
    _wizard_snapshot_config() { return 0; }
    _wizard_restore_config() { return 0; }
    wizard_bind_ip() { return 1; }
    wizard_full >/dev/null 2>&1 || true
    s_abort="$GODNS_IN_WIZARD"
    wizard_bind_ip() { return 0; }
    wizard_cert() { return 0; }
    wizard_upstreams() { return 0; }
    wizard_policy() { return 0; }
    wizard_ports() { return 0; }
    wizard_sni() { return 0; }
    show_plan() { return 0; }
    confirm() { return 0; }
    wizard_deploy() { return 0; }
    cli_webui_autodeploy() { WEBUI_PASSWORD_JUST_ISSUED="yes"; return 0; }
    selftest_quick() { return 0; }
    submenu_connect() { GODNS_SUBMENU_BACK="yes"; return 0; }
    wizard_full < <(printf '\n') >/dev/null 2>&1 || true
    printf '%s:%s\n' "$s_abort" "${GODNS_IN_WIZARD}:${GODNS_SUBMENU_BACK}"
)
[ "$WIZ_STATE_OUT" = "no:no:no" ] \
    && ok "M-02/LIVE-09: wizard_full сбрасывает GODNS_IN_WIZARD=no и GODNS_SUBMENU_BACK=no" \
    || bad "M-02/LIVE-09 wizard_full flags" "$WIZ_STATE_OUT"

# ═══════════════════════════════════════════════════════════════════════
head_ "экран доступа к веб-панели и scrypt password.json"
PWF_TEST="${SB}/etc/webui/password.json"
export GODNS_WEB_PASSWORD_FILE="$PWF_TEST"
_SAVED_WEBUI_LOGIN=""
config_set() {
    if [ "$1" = "webui_login" ]; then _SAVED_WEBUI_LOGIN="$2"; fi
    return 0
}
_webui_write_password_stdin "admin" < <(printf '%s\n' "StrongTestPass123456")
[ "$_SAVED_WEBUI_LOGIN" = "admin" ] \
    && ok "_webui_write_password_stdin синхронизирует webui_login в config.json" \
    || bad "webui_login не синхронизирован" "$_SAVED_WEBUI_LOGIN"
if [ -s "$PWF_TEST" ]; then
    pw_mode=$(stat -c '%a' "$PWF_TEST" 2>/dev/null || stat -f '%Lp' "$PWF_TEST" 2>/dev/null)
    [ "$pw_mode" = "600" ] && ok "password.json записан с правами 0600" || bad "права password.json" "$pw_mode"
    if grep -q "StrongTestPass123456" "$PWF_TEST"; then
        bad "открытый пароль попал в password.json!"
    else
        ok "в password.json только scrypt-хеш, открытого пароля нет"
    fi
else
    bad "password.json не создался"
fi
BOT_ENV_TEST="${SB}/etc/bot.env"
export GODNS_BOT_ENV_FILE="$BOT_ENV_TEST"
printf 'ADMIN_IDS=424242,777888\n' > "$BOT_ENV_TEST"
[ "$(cli_webui_bot_admins_count)" = "0" ] \
    && ok "cli_webui_bot_admins_count без BOT_TOKEN возвращает 0" \
    || bad "cli_webui_bot_admins_count без BOT_TOKEN" "$(cli_webui_bot_admins_count)"
printf 'BOT_TOKEN=123456:TEST_SYNTH_TOKEN\nADMIN_IDS=424242,777888\n' > "$BOT_ENV_TEST"
[ "$(cli_webui_bot_admins_count)" = "2" ] \
    && ok "cli_webui_bot_admins_count с BOT_TOKEN считает уникальных админов (2)" \
    || bad "cli_webui_bot_admins_count с BOT_TOKEN" "$(cli_webui_bot_admins_count)"
rm -f "$BOT_ENV_TEST"
acc_scr=$(
    _webui_ssh_port() { printf '22'; }
    cli_webui_detect_ssh_port() { printf '22'; }
    godns_public_ip() { printf '203.0.113.10'; }
    cli_webui_access_screen 2>&1 | sed 's/\x1b\[[0-9;]*m//g'
)
if printf '%s' "$acc_scr" | grep -q "https://example.test:9445/PaNeLsEcReT12345/" \
   && printf '%s' "$acc_scr" | grep -q "ssh " \
   && printf '%s' "$acc_scr" | grep -q "admin"; then
    ok "экран доступа к панели показывает HTTPS-адрес, статус пароля и SSH-туннель"
else
    bad "экран доступа к панели неполон" "$acc_scr"
fi
nat_acc_scr=$(
    _webui_ssh_port() { printf '22'; }
    cli_webui_detect_ssh_port() { printf '22'; }
    godns_public_ip() { printf '10.10.10.5'; }
    cli_webui_access_screen 2>&1 | sed 's/\x1b\[[0-9;]*m//g'
)
if printf '%s' "$nat_acc_scr" | grep -q "root@example.test" \
   && ! printf '%s' "$nat_acc_scr" | grep -q "root@10.10.10.5"; then
    ok "R2-04: cli_webui_access_screen не печатает приватный 10.10.10.5 в команде SSH-туннеля"
else
    bad "R2-04: cli_webui_access_screen напечатал приватный IP в SSH-туннеле" "$nat_acc_scr"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "main(): пауза перед main_menu при разовой выдаче пароля веб-панели"
_pw_pause_out=$(
    eval "$(sed -n '/^main() {/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    run_action()         { local _fn="$1"; shift; "$_fn" "$@" || true; }
    startup_checks()     { return 0; }
    init_language()      { return 0; }
    engine_select()      { return 0; }
    godns_state_present(){ return 1; }
    godns_update_finish(){ GODNS_UPDATE_SHOWN="no"; return 0; }
    godns_bot_sync_app() { return 0; }
    webui_sync_app()     { WEBUI_PASSWORD_JUST_ISSUED="yes"; return 0; }
    main_menu()          { printf 'MENU_STATE=%s\n' "${WEBUI_PASSWORD_JUST_ISSUED:-unset}"; }
    GODNS_UPDATE_SHOWN="no"
    WEBUI_PASSWORD_JUST_ISSUED="no"
    main <<< ""
)
if printf '%s' "$_pw_pause_out" | grep -qF "$(t press_enter_return)" \
   && printf '%s' "$_pw_pause_out" | grep -qF "MENU_STATE=no"; then
    ok "main() делает паузу перед main_menu при WEBUI_PASSWORD_JUST_ISSUED=yes и сбрасывает флаг"
else
    bad "main() пауза при WEBUI_PASSWORD_JUST_ISSUED=yes" "$_pw_pause_out"
fi

_pw_nopause_out=$(
    eval "$(sed -n '/^main() {/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    run_action()         { local _fn="$1"; shift; "$_fn" "$@" || true; }
    startup_checks()     { return 0; }
    init_language()      { return 0; }
    engine_select()      { return 0; }
    godns_state_present(){ return 1; }
    godns_update_finish(){ GODNS_UPDATE_SHOWN="no"; return 0; }
    godns_bot_sync_app() { return 0; }
    webui_sync_app()     { return 0; }
    main_menu()          { printf 'MENU_ENTERED\n'; }
    GODNS_UPDATE_SHOWN="no"
    WEBUI_PASSWORD_JUST_ISSUED="no"
    main <<< ""
)
if ! printf '%s' "$_pw_nopause_out" | grep -qF "$(t press_enter_return)" \
   && printf '%s' "$_pw_nopause_out" | grep -qF "MENU_ENTERED"; then
    ok "main() не паузит лишний раз, когда обновление не показано и пароль не выдавался"
else
    bad "main() без паузы" "$_pw_nopause_out"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.3.0: show_dashboard & submenu_connect с cert_mode=ip"
_ip_dash=$(
    eval "$(sed -n '/^show_dashboard()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    clear() { :; }
    godns_config_drifted() { return 1; }
    certs_days_left() { echo "5"; }
    certs_expiry_iso() { echo "2026-12-31"; }
    domain_date_human() { echo "31.12.2026"; }
    config_get() {
        case "$1" in
            cert_mode) echo "ip" ;;
            cert_host) echo "203.0.113.55" ;;
            domain)    echo "" ;;
            doh_port)  echo "443" ;;
            doh_path)  echo "IpPath123" ;;
            dot_enabled) echo "no" ;;
            *) echo "" ;;
        esac
    }
    show_dashboard 2>&1 | sed 's/\x1b\[[0-9;]*m//g'
)
if printf '%s' "$_ip_dash" | grep -q "203.0.113.55" \
   && printf '%s' "$_ip_dash" | grep -q "https://203.0.113.55/IpPath123"; then
    ok "show_dashboard отображает IP-сертификат и DoH URL в режиме cert_mode=ip"
else
    bad "show_dashboard в cert_mode=ip" "$_ip_dash"
fi

# Finding #8: bracketed IPv6 in show_dashboard DoT line
_ip6_dash=$(
    eval "$(sed -n '/^show_dashboard()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    clear() { :; }
    godns_config_drifted() { return 1; }
    certs_days_left() { echo "5"; }
    certs_expiry_iso() { echo "2026-12-31"; }
    domain_date_human() { echo "31.12.2026"; }
    config_get() {
        case "$1" in
            cert_mode) echo "ip" ;;
            cert_host) echo "2001:db8::55" ;;
            domain)    echo "" ;;
            doh_port)  echo "443" ;;
            dot_port)  echo "853" ;;
            doh_path)  echo "Ip6Path" ;;
            dot_enabled) echo "yes" ;;
            *) echo "" ;;
        esac
    }
    show_dashboard 2>&1 | sed 's/\x1b\[[0-9;]*m//g'
)
if printf '%s' "$_ip6_dash" | grep -qF "https://[2001:db8::55]/Ip6Path" \
   && printf '%s' "$_ip6_dash" | grep -qF "[2001:db8::55]:853"; then
    ok "Finding #8: show_dashboard заключает IPv6 в скобки для DoH и DoT ([2001:db8::55]:853)"
else
    bad "Finding #8: show_dashboard IPv6 DoT" "$_ip6_dash"
fi

# Finding #3: wizard_cert resets cert_mode=domain & cert_host="" when choosing domain cert
_wc_res=$(
    eval "$(sed -n '/^wizard_cert()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    _WC_LOG="${SB}/wc_sets.log"; : > "$_WC_LOG"
    certs_discover() { CERT_CANDIDATES=($'dns.example.test\t/etc/le/fullchain.pem\t/etc/le/privkey.pem\tletsencrypt\t89\t\tyes\t'); }
    certs_render_menu() { :; }
    _certs_render_label() { printf '%s' "$1"; }
    config_set() { printf '%s=%s\n' "$1" "$2" >> "$_WC_LOG"; return 0; }
    config_get() {
        case "$1" in
            cert_mode) echo "ip" ;;
            cert_host) echo "203.0.113.55" ;;
            *) echo "" ;;
        esac
    }
    wizard_cert >/dev/null 2>&1 <<< "1"
    grep -E '^(domain|cert_mode|cert_host)=' "$_WC_LOG" | tr '\n' '|'
)
if [ "$_wc_res" = "domain=dns.example.test|cert_mode=domain|cert_host=|" ]; then
    ok "Finding #3: wizard_cert сбрасывает cert_mode=domain и cert_host='' при выборе доменного сертификата"
else
    bad "Finding #3: wizard_cert reset" "$_wc_res"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.3.1: wizard_bind_ip 443 upgrade/downgrade, IP-cert sync, wizard_cert IP-cert, cli_setup_link & dashboard tip"
(
    _BIP="" _BIP6="" _DOH="4443" _CMODE="domain" _CHOST="" _DOM="dns.example.test"
    _CPATH="" _KPATH="" _CSRC="" _ISSUED_ARGS=""
    godns_ip_map_tsv() {
        cat <<'TSV'
C	gokaskad	goKaskad pro	yes	k3.example.test	203.0.113.10 (:443 nginx)
I	203.0.113.20	4	no	free	-	-	-	443
I	203.0.113.10	4	yes	ip_busy	goKaskad pro (nginx)	-	nginx	4443
A	all	0	no	ip_busy	goKaskad pro (nginx)	-	nginx	4443
TSV
    }
    config_get() {
        case "$1" in
            bind_ip)   echo "$_BIP" ;;
            bind_ip6)  echo "$_BIP6" ;;
            doh_port)  echo "$_DOH" ;;
            cert_mode) echo "$_CMODE" ;;
            cert_host) echo "$_CHOST" ;;
            domain)    echo "$_DOM" ;;
            *) echo "${2:-}" ;;
        esac
    }
    config_set() {
        case "$1" in
            bind_ip)     _BIP="$2" ;;
            bind_ip6)    _BIP6="$2" ;;
            doh_port)    _DOH="$2" ;;
            cert_mode)   _CMODE="$2" ;;
            cert_host)   _CHOST="$2" ;;
            domain)      _DOM="$2" ;;
            cert_path)   _CPATH="$2" ;;
            key_path)    _KPATH="$2" ;;
            cert_source) _CSRC="$2" ;;
        esac
        return 0
    }
    port_in_use_on_ip() {
        if [ "$1" = "443" ] && [ "$2" != "203.0.113.20" ]; then return 0; fi
        return 1
    }
    port_owner_on_ip() {
        if [ "$1" = "443" ] && [ "$2" != "203.0.113.20" ]; then echo "nginx"; fi
        return 0
    }
    ipcert_issue() {
        printf '%s\n' "$*" > "${SB}/v131_ipcert.args"
        printf '{"ok":true,"cert":{"ip":"203.0.113.20","fullchain":"/etc/godns/tls/ip/current/fullchain.pem","privkey":"/etc/godns/tls/ip/current/privkey.pem"}}\n'
        return 0
    }

    # 1) Moving from doh_port=4443 onto free dedicated IP #1 + 'y' switches doh_port -> 443
    GODNS_IN_WIZARD="no"
    _BIP="203.0.113.10"; _DOH="4443"; _CMODE="domain"
    wizard_bind_ip < <(printf '1\ny\n') >/dev/null 2>&1
    [ "$_BIP" = "203.0.113.20" ] && [ "$_DOH" = "443" ] \
        && echo "OK_UPGRADE_443" || echo "BAD_UPGRADE_443:$_BIP:$_DOH"

    # 2) Moving from doh_port=443 onto busy IP #2 (goKaskad pro) + 'y' warns naming neighbour & switches -> 4443
    _BIP="203.0.113.20"; _DOH="443"; _CMODE="domain"
    wizard_bind_ip < <(printf '2\ny\n') > "${SB}/v131_down.raw" 2>&1
    _down_scr=$(sed 's/\x1b\[[0-9;]*m//g' "${SB}/v131_down.raw")
    [ "$_BIP" = "203.0.113.10" ] && [ "$_DOH" = "4443" ] && printf '%s' "$_down_scr" | grep -q "goKaskad pro" \
        && echo "OK_DOWNGRADE_4443" || echo "BAD_DOWNGRADE_4443:$_BIP:$_DOH"

    # 3) Moving from doh_port=443 onto All interfaces (#3, busy) + 'y' switches -> 4443
    _BIP="203.0.113.20"; _DOH="443"; _CMODE="domain"
    wizard_bind_ip < <(printf '3\ny\n') >/dev/null 2>&1
    [ -z "$_BIP" ] && [ "$_DOH" = "4443" ] \
        && echo "OK_ALL_DOWNGRADE" || echo "BAD_ALL_DOWNGRADE:$_BIP:$_DOH"

    # 4) cert_mode=ip moving to another concrete IP offers re-issuing IP cert & updates cert_host
    _BIP="203.0.113.10"; _DOH="443"; _CMODE="ip"; _CHOST="203.0.113.10"; : > "${SB}/v131_ipcert.args"
    wizard_bind_ip < <(printf '1\ny\n') >/dev/null 2>&1
    _ISSUED_ARGS=$(cat "${SB}/v131_ipcert.args" 2>/dev/null || true)
    if [ "$_BIP" = "203.0.113.20" ] && [ "$_CHOST" = "203.0.113.20" ] \
       && printf '%s' "$_ISSUED_ARGS" | grep -q -- "--ip 203.0.113.20"; then
        echo "OK_IPCERT_SYNC"
    else
        echo "BAD_IPCERT_SYNC:$_BIP:$_CHOST:$_ISSUED_ARGS"
    fi

    # 5) Inside full wizard (GODNS_IN_WIZARD=yes), standalone port prompt is NOT asked
    GODNS_IN_WIZARD="yes"
    _BIP="203.0.113.10"; _DOH="4443"; _CMODE="domain"
    wizard_bind_ip < <(printf '1\n') >/dev/null 2>&1
    [ "$_BIP" = "203.0.113.20" ] && [ "$_DOH" = "4443" ] \
        && echo "OK_WIZARD_NO_PROMPT" || echo "BAD_WIZARD_NO_PROMPT:$_BIP:$_DOH"

    # 6) wizard_cert option 3 (1 existing cert) chooses LE IP cert targeting bind_ip
    GODNS_IN_WIZARD="no"
    _BIP="203.0.113.20"; _CMODE="domain"; _CHOST=""; _DOM="old.example.test"; : > "${SB}/v131_ipcert.args"
    certs_discover() { CERT_CANDIDATES=($'dns.example.test\t/etc/le/fullchain.pem\t/etc/le/privkey.pem\tletsencrypt\t89\t\tyes\t'); }
    certs_render_menu() { :; }
    wizard_cert < <(printf '3\n') >/dev/null 2>&1
    _ISSUED_ARGS=$(cat "${SB}/v131_ipcert.args" 2>/dev/null || true)
    if [ "$_CMODE" = "ip" ] && [ "$_CHOST" = "203.0.113.20" ] && [ -z "$_DOM" ] \
       && printf '%s' "$_ISSUED_ARGS" | grep -q -- "--ip 203.0.113.20"; then
        echo "OK_WCERT_IP_OPT3"
    else
        echo "BAD_WCERT_IP_OPT3:$_CMODE:$_CHOST:$_DOM:$_ISSUED_ARGS"
    fi

    # 7) wizard_cert with 0 existing certs: option 2 issues LE IP cert
    _BIP="203.0.113.20"; _CMODE=""; _CHOST=""; _DOM=""; : > "${SB}/v131_ipcert.args"
    certs_discover() { CERT_CANDIDATES=(); }
    wizard_cert < <(printf '2\n') >/dev/null 2>&1
    _ISSUED_ARGS=$(cat "${SB}/v131_ipcert.args" 2>/dev/null || true)
    if [ "$_CMODE" = "ip" ] && [ "$_CHOST" = "203.0.113.20" ] \
       && printf '%s' "$_ISSUED_ARGS" | grep -q -- "--ip 203.0.113.20"; then
        echo "OK_WCERT_IP_ZERO"
    else
        echo "BAD_WCERT_IP_ZERO:$_CMODE:$_CHOST:$_ISSUED_ARGS"
    fi

    # 8a) [F6] cli_setup_link when domain="" (or cert_mode="ip") passes --ip $bind_ip to ipcert_issue and --url-host=$bind_ip to server.py
    _BIP="83.141.80.142"; _DOM=""; _CMODE=""; : > "${SB}/v131_ipcert.args"; : > "${SB}/v131_self.args"
    _FAKE_SRV="${SB}/fake_setup_srv.py"
    cat > "$_FAKE_SRV" <<'PY'
import json, sys
print(json.dumps({"ok": True, "url": "https://83.141.80.142:9445/setup-abc/?t=tok", "argv": sys.argv[1:]}))
PY
    _webui_server_py() { printf '%s' "$_FAKE_SRV"; }
    webui_installed() { return 0; }
    webui_running() { return 0; }
    ipcert_ensure_self() { printf '%s\n' "$*" > "${SB}/v131_self.args"; return 0; }
    _sl_json=$(GODNS_SKIP_ACME=0 cli_setup_link --json 2>/dev/null)
    _ISSUED_ARGS=$(cat "${SB}/v131_ipcert.args" 2>/dev/null || true)
    if printf '%s' "$_ISSUED_ARGS" | grep -q -- "--ip 83.141.80.142" \
       && printf '%s' "$_sl_json" | grep -q -- "--url-host=83.141.80.142"; then
        echo "OK_SETUP_LINK_BIP"
    else
        echo "BAD_SETUP_LINK_BIP:$_ISSUED_ARGS:$_sl_json"
    fi

    # 8b) [F6] cli_setup_link when cert_mode="ip" (even if stale domain set) still targets bind_ip + ipcert_issue
    _BIP="83.141.80.142"; _DOM="stale.example.test"; _CMODE="ip"; : > "${SB}/v131_ipcert.args"
    _sl_ip_json=$(GODNS_SKIP_ACME=0 cli_setup_link --json 2>/dev/null)
    _ISSUED_ARGS=$(cat "${SB}/v131_ipcert.args" 2>/dev/null || true)
    if printf '%s' "$_ISSUED_ARGS" | grep -q -- "--ip 83.141.80.142" \
       && printf '%s' "$_sl_ip_json" | grep -q -- "--url-host=83.141.80.142"; then
        echo "OK_SETUP_LINK_IPMODE"
    else
        echo "BAD_SETUP_LINK_IPMODE:$_ISSUED_ARGS:$_sl_ip_json"
    fi

    # 8c) [F6] cli_setup_link when domain is active in domain mode skips ipcert_issue, ensures self-signed quietly & uses --url-host=$domain
    _BIP="83.141.80.142"; _DOM="dns2.example.test"; _CMODE="domain"
    : > "${SB}/v131_ipcert.args"; : > "${SB}/v131_self.args"
    _sl_dom_json=$(GODNS_SKIP_ACME=0 cli_setup_link --json 2>/dev/null)
    _ISSUED_ARGS=$(cat "${SB}/v131_ipcert.args" 2>/dev/null || true)
    _SELF_ARGS=$(cat "${SB}/v131_self.args" 2>/dev/null || true)
    if [ -z "$_ISSUED_ARGS" ] \
       && printf '%s' "$_SELF_ARGS" | grep -q -- "--ip 83.141.80.142" \
       && printf '%s' "$_sl_dom_json" | grep -q -- "--url-host=dns2.example.test"; then
        echo "OK_SETUP_LINK_DOMMODE"
    else
        echo "BAD_SETUP_LINK_DOMMODE:issue=$_ISSUED_ARGS:self=$_SELF_ARGS:json=$_sl_dom_json"
    fi
) > "${SB}/v131_menu.out"

for _tag_pair in \
    "OK_UPGRADE_443|v1.3.1: wizard_bind_ip offers switching doh_port -> 443 on free dedicated IP" \
    "OK_DOWNGRADE_4443|v1.3.1: wizard_bind_ip warns naming neighbour and switches doh_port -> recp on busy IP" \
    "OK_ALL_DOWNGRADE|v1.3.1: wizard_bind_ip switches doh_port -> recp when moving onto busy 0.0.0.0" \
    "OK_IPCERT_SYNC|v1.3.1: wizard_bind_ip offers IP-cert re-issue when cert_mode=ip moves to new IP" \
    "OK_WIZARD_NO_PROMPT|v1.3.1: wizard_bind_ip skips standalone port prompts during full wizard" \
    "OK_WCERT_IP_OPT3|v1.3.1: wizard_cert option 3 issues LE IP cert targeting bind_ip" \
    "OK_WCERT_IP_ZERO|v1.3.1: wizard_cert offers LE IP cert even when 0 domain certs exist" \
    "OK_SETUP_LINK_BIP|v1.3.1 [F6]: cli_setup_link uses --ip & --url-host=bind_ip when domain is empty" \
    "OK_SETUP_LINK_IPMODE|v1.3.1 [F6]: cli_setup_link uses --ip & --url-host=bind_ip in cert_mode=ip" \
    "OK_SETUP_LINK_DOMMODE|v1.3.1 [F6]: cli_setup_link keeps --url-host=domain & skips ACME ipcert_issue in cert_mode=domain"; do
    _tg="${_tag_pair%%|*}"; _lb="${_tag_pair#*|}"
    grep -q "^${_tg}$" "${SB}/v131_menu.out" && ok "$_lb" || bad "$_lb" "$(cat "${SB}/v131_menu.out")"
done

# show_dashboard multi-IP 1-line tip
_dash_mip=$(
    eval "$(sed -n '/^show_dashboard()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    clear() { :; }
    godns_config_drifted() { return 1; }
    certs_days_left() { echo "60"; }
    certs_expiry_iso() { echo "2027-02-01"; }
    domain_date_human() { echo "01.02.2027"; }
    domain_expiry_cached() { printf 'pending\t\n'; }
    godns_ip_map_json() {
        printf '%s\n' '{"multi_ip_hint":{"has_multiple_public_v4":true,"free_dedicated_ips":["203.0.113.88"],"primary_443_busy":true,"primary_443_owner":"goKaskad pro","recommended_dedicated_ip":"203.0.113.88"}}'
    }
    config_get() {
        case "$1" in
            domain)   echo "dns.example.test" ;;
            doh_port) echo "4443" ;;
            doh_path) echo "DashPath1" ;;
            dot_enabled) echo "no" ;;
            *) echo "" ;;
        esac
    }
    show_dashboard 2>&1 | sed 's/\x1b\[[0-9;]*m//g'
)
if printf '%s' "$_dash_mip" | grep -q "203.0.113.88"; then
    ok "v1.3.1: show_dashboard prints 1-line multi-IP :443 tip when secondary IP is free"
else
    bad "v1.3.1: show_dashboard missed multi-IP :443 tip" "$_dash_mip"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.3.2: 80-col SSH alignment, pid/raw-path stripping, compact setup box & <=76-col hints"
(
    _BIP="" _BIP6="" _DOH="4443"
    godns_ip_map_tsv() {
        cat <<'TSV'
C	govless	goVLESS pro	yes	godns-1222.lol123.uk	45.88.183.244 (:443 xray-linux-amd6 (pid=1783012), :80 nginx (pid=991), :46148 x-ui, :39547 x-ui)
I	83.141.80.142	4	no	free	-	-	-	443
I	45.88.183.244	4	yes	wildcard_busy	0.0.0.0 · xray-linux-amd6 (pid=1783012)	-	nginx (pid=991)	4443
A	all	0	no	wildcard_busy	goVLESS pro (xray-linux-amd6)	-	nginx (pid=991)	4443
TSV
    }
    config_get() {
        case "$1" in
            bind_ip)  echo "$_BIP" ;;
            bind_ip6) echo "$_BIP6" ;;
            doh_port) echo "$_DOH" ;;
            *) echo "${2:-}" ;;
        esac
    }
    config_set() { return 0; }
    port_in_use_on_ip() { return 1; }
    port_owner_on_ip() { return 0; }
    GODNS_IN_WIZARD="yes"
    wizard_bind_ip < <(printf '1\n') > "${SB}/v132_bip.raw" 2>&1
    sed 's/\x1b\[[0-9;]*m//g' "${SB}/v132_bip.raw" > "${SB}/v132_bip.txt"

    if ! grep -q '(pid=' "${SB}/v132_bip.txt" \
       && ! grep -q 'xray-linux-amd6' "${SB}/v132_bip.txt" \
       && grep -q 'Xray' "${SB}/v132_bip.txt" \
       && grep -q 'goVLESS pro' "${SB}/v132_bip.txt"; then
        echo "OK_BIP_CLEAN_OWNERS"
    else
        echo "BAD_BIP_CLEAN_OWNERS"
    fi

    _max_w=$(python3 - "${SB}/v132_bip.txt" <<'PY'
import sys
lines = [ln.rstrip("\r\n") for ln in open(sys.argv[1], encoding="utf-8", errors="replace")]
print(max((len(ln) for ln in lines), default=0))
PY
    )
    if [ "${_max_w:-999}" -le 78 ]; then
        echo "OK_BIP_80COL"
    else
        echo "BAD_BIP_80COL:max=${_max_w}"
    fi

    # wizard_cert must show "domain · source · N days" without raw PEM path or repeated domain ([n2])
    certs_discover() {
        CERT_CANDIDATES=(
            $'godns-ip2-1222.lol123.uk\t/etc/letsencrypt/live/godns-ip2-1222.lol123.uk/fullchain.pem\t/etc/letsencrypt/live/godns-ip2-1222.lol123.uk/privkey.pem\tcerts_src_letsencrypt|godns-ip2-1222.lol123.uk\t83\tgodns-ip2-1222.lol123.uk\tyes\t'
            $'godns-ip2-1222.lol123.uk\t/etc/kaskad/site/tls/current/fullchain.pem\t/etc/kaskad/site/tls/current/privkey.pem\tcerts_src_gokaskad|godns-ip2-1222.lol123.uk\t83\tgodns-ip2-1222.lol123.uk\tyes\t'
        )
    }
    _certs_render_label() {
        case "$1" in
            certs_src_letsencrypt\|*) printf "Let's Encrypt, линия %s" "${1#*|}" ;;
            certs_src_gokaskad\|*)    printf "goKaskad pro (%s)" "${1#*|}" ;;
            *)                        printf '%s' "$1" ;;
        esac
    }
    wizard_cert < <(printf '0\n') > "${SB}/v132_cert.raw" 2>&1 || true
    sed 's/\x1b\[[0-9;]*m//g' "${SB}/v132_cert.raw" > "${SB}/v132_cert.txt"
    _cert_dup=$(python3 - "${SB}/v132_cert.txt" <<'PY'
import sys
for ln in open(sys.argv[1], encoding="utf-8", errors="replace"):
    if ln.count("godns-ip2-1222.lol123.uk") > 1:
        print("DUP:" + ln.strip())
        break
else:
    print("OK")
PY
    )
    if ! grep -q '/etc/letsencrypt/live/' "${SB}/v132_cert.txt" \
       && ! grep -q 'fullchain.pem' "${SB}/v132_cert.txt" \
       && [ "$_cert_dup" = "OK" ] \
       && grep -q "godns-ip2-1222.lol123.uk · Let's Encrypt · 83" "${SB}/v132_cert.txt" \
       && grep -q "godns-ip2-1222.lol123.uk · goKaskad pro · 83" "${SB}/v132_cert.txt"; then
        echo "OK_WCERT_CLEAN_ROW"
    else
        echo "BAD_WCERT_CLEAN_ROW:${_cert_dup}"
    fi

    # cli_setup_link human box: URL on its own line, expiry & sudo godns hint, non-URL lines <= 76 cols
    _FAKE_SRV2="${SB}/fake_setup_srv_v132.py"
    cat > "$_FAKE_SRV2" <<'PY'
import json
print(json.dumps({"ok": True, "url": "https://83.141.80.142:9445/setup-abc123/?t=tok999", "self_signed": False}))
PY
    _webui_server_py() { printf '%s' "$_FAKE_SRV2"; }
    webui_installed() { return 0; }
    webui_running() { return 0; }
    ipcert_ensure_self() { return 0; }
    ipcert_issue() { return 0; }
    qr_print() { return 0; }
    GODNS_SKIP_ACME=1 cli_setup_link > "${SB}/v132_slink.raw" 2>&1
    sed 's/\x1b\[[0-9;]*m//g' "${SB}/v132_slink.raw" > "${SB}/v132_slink.txt"
    _sl_max=$(python3 - "${SB}/v132_slink.txt" <<'PY'
import sys
lines = [ln.rstrip("\r\n") for ln in open(sys.argv[1], encoding="utf-8", errors="replace")]
non_url = [ln for ln in lines if "https://" not in ln]
print(max((len(ln) for ln in non_url), default=0))
PY
    )
    if grep -qx '  https://83.141.80.142:9445/setup-abc123/?t=tok999' "${SB}/v132_slink.txt" \
       && grep -q 'sudo godns' "${SB}/v132_slink.txt" \
       && [ "${_sl_max:-999}" -le 76 ]; then
        echo "OK_SETUP_LINK_BOX"
    else
        echo "BAD_SETUP_LINK_BOX:max=${_sl_max}"
    fi

    # RU & EN width audit for multi_ip_443_tip and ipmap_rec_wild (<= 76 visible cols)
    _w_ok="yes"
    for _lc in ru en; do
        load_language "$_lc" >/dev/null 2>&1
        _t1="  ★ $(tf multi_ip_443_tip "255.255.255.255")"
        _t2="       └ $(tf ipmap_rec_wild "goVLESS pro" "4443")"
        [ "$(str_width "$_t1")" -le 76 ] || _w_ok="no:${_lc}:tip:$(str_width "$_t1")"
        [ "$(str_width "$_t2")" -le 76 ] || _w_ok="no:${_lc}:wild:$(str_width "$_t2")"
    done
    [ "$_w_ok" = "yes" ] && echo "OK_HINTS_76COL" || echo "BAD_HINTS_76COL:${_w_ok}"

    # v1.3.7 Wave 7: 8-preset CLI labels + v<N> domain inspection + toggle persistence
    eval "$(sed -n '/^_cli_sni_preset_label()/,/^cli_sni_toggle()/p' "${SCRIPT_DIR}/godns.sh" | sed '$d')"
    _sni7_ok="yes"
    for _lc in ru en; do
        load_language "$_lc" >/dev/null 2>&1
        for _pid in gemini openai claude dev_ai dev_vendors media_work games streaming; do
            _lbl=$(_cli_sni_preset_label "$_pid")
            if [ -z "$_lbl" ] || [ "$_lbl" = "$_pid" ]; then
                _sni7_ok="no:label:${_lc}:${_pid}"
            fi
        done
    done
    load_language ru >/dev/null 2>&1
    _SAVED_SNI_PRESETS=""
    sni_presets_get() { printf 'gemini,openai'; }
    sni_presets_set() { _SAVED_SNI_PRESETS="$1"; return 0; }
    GODNS_SNI_SRC_DIR="${SCRIPT_DIR}/godns-web" \
        _cli_sni_pick_presets < <(printf 'v1\n\n5 7 8\n\n') > "${SB}/v137_sni_pick.raw" 2>&1 || _sni7_ok="no:pick_rc"
    sed 's/\x1b\[[0-9;]*m//g' "${SB}/v137_sni_pick.raw" > "${SB}/v137_sni_pick.txt"
    grep -q "gemini.google.com" "${SB}/v137_sni_pick.txt" || _sni7_ok="no:dom_view"
    [ "$_SAVED_SNI_PRESETS" = "gemini,openai,dev_vendors,games,streaming" ] || _sni7_ok="no:saved:${_SAVED_SNI_PRESETS}"
    [ "$_sni7_ok" = "yes" ] && echo "OK_SNI_8PRESETS_DOMS" || echo "BAD_SNI_8PRESETS_DOMS:${_sni7_ok}"

    # v1.3.14 Wave 2: --help column alignment + _cli_parse_update_json single-pass parser
    _w2_help=$(GODNS_DIR="${SB}/w2h" "$BASH" "${SCRIPT_DIR}/godns.sh" --help 2>/dev/null) || _w2_help=""
    _w2_h_ok=$(python3 - "$_w2_help" <<'PYH'
import sys
lines = [ln for ln in sys.argv[1].splitlines() if ln.startswith("  godns")]
assert len(lines) >= 8, len(lines)
# Every description starts at column 28 ("  " + 25-char pad_label + " ")
cols = set()
for ln in lines:
    assert len(ln) > 28 and ln[27] == " " and ln[28] != " ", repr(ln)
    cols.add(28)
print("OK" if cols == {28} else "BAD")
PYH
    ) || _w2_h_ok="BAD"
    eval "$(sed -n '/^_cli_parse_update_json()/,/^}/p' "${SCRIPT_DIR}/godns.sh")"
    _w2_u=$(printf '%s' '{"ok":true,"remote":"1.4.0","short_sha":"deadbee","update_available":true,"same_version_new_sha":false,"whats_new":[{"version":"1.4.0","title":"Speed","items":["Fast cache"]}]}' | _cli_parse_update_json)
    _w2_u_err=$(printf '%s' '{"ok":false,"reason":"token_needed"}' | _cli_parse_update_json)
    if [ "$_w2_h_ok" = "OK" ] \
       && printf '%s' "$_w2_u" | grep -q $'^yes\tnetwork\t1.4.0\tdeadbee\tyes\tno$' \
       && printf '%s' "$_w2_u" | grep -q 'Fast cache' \
       && printf '%s' "$_w2_u_err" | grep -q $'^no\ttoken_needed\t'; then
        echo "OK_W2_CLI_HELP_UPD"
    else
        echo "BAD_W2_CLI_HELP_UPD:${_w2_h_ok}"
    fi
) > "${SB}/v132_menu.out"

for _tp in \
    "OK_BIP_CLEAN_OWNERS|v1.3.2: wizard_bind_ip strips (pid=...) & maps xray-linux-amd6 -> Xray" \
    "OK_BIP_80COL|v1.3.2: wizard_bind_ip keeps every rendered row <= 78 visible cols" \
    "OK_WCERT_CLEAN_ROW|v1.3.2: wizard_cert shows crisp domain · source · N days without raw PEM path" \
    "OK_SETUP_LINK_BOX|v1.3.2: cli_setup_link renders compact box with standalone URL & sudo godns fallback" \
    "OK_HINTS_76COL|v1.3.2: multi_ip_443_tip and ipmap_rec_wild fit <= 76 visible cols in RU & EN" \
    "OK_SNI_8PRESETS_DOMS|v1.3.7 Wave 7: CLI SNI picker renders all 8 presets (RU/EN), inspects domains via v<N> & saves new presets" \
    "OK_W2_CLI_HELP_UPD|v1.3.14 Wave 2: godns --help aligned at col 28 & _cli_parse_update_json single-pass parse"; do
    _tg="${_tp%%|*}"; _lb="${_tp#*|}"
    grep -q "^${_tg}$" "${SB}/v132_menu.out" && ok "$_lb" || bad "$_lb" "$(cat "${SB}/v132_menu.out")"
done

printf "\n${D}%s${N}\n" "────────────────────────────────────────────────────────────"
if [ "$FAIL" -eq 0 ]; then
    printf "  ${G}✓ все %d проверок пройдены${N}\n\n" "$PASS"; exit 0
fi
printf "  ${R}✗ провалено %d из %d${N}\n\n" "$FAIL" "$((PASS+FAIL))"; exit 1
