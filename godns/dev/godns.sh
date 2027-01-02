#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# ╔═══════════════════════════════════════════════════════════════════╗
# ║  goDNS — DoH/DoT резолвер на сертификате goVLESS / goTelegram     ║
# ║                                                                   ║
# ║  Клиентам — только шифрованный DNS (DoH на своём пути, DoT).      ║
# ║  Наверх — только шифрованный DNS (DoT/DoH к публичным резолверам).║
# ║  Открытого :53 в этой схеме нет нигде.                            ║
# ╚═══════════════════════════════════════════════════════════════════╝

set -euo pipefail

# ── bash 4.0+ ───────────────────────────────────────────────────────────
# Таблица строк — ассоциативный массив. На bash 3.2 I18N[ключ] молча пишет
# в индекс 0, и весь интерфейс превращается в кашу. Не убирать.
if [ -z "${BASH_VERSINFO:-}" ] || [ "${BASH_VERSINFO[0]}" -lt 4 ]; then
    echo "goDNS pro требует bash 4.0+ (найден ${BASH_VERSION:-неизвестно})" >&2
    echo "goDNS pro requires bash 4.0+ (found ${BASH_VERSION:-unknown})" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

source "${SCRIPT_DIR}/lib/common.sh"
source "${SCRIPT_DIR}/lib/i18n.sh"
source "${SCRIPT_DIR}/lib/domain.sh"
source "${SCRIPT_DIR}/lib/certs.sh"
source "${SCRIPT_DIR}/lib/certs_issue.sh"
if [ -r "${SCRIPT_DIR}/lib/ipcert.sh" ]; then
    # shellcheck source=/dev/null
    source "${SCRIPT_DIR}/lib/ipcert.sh"
fi
source "${SCRIPT_DIR}/lib/providers.sh"
source "${SCRIPT_DIR}/lib/bench.sh"
source "${SCRIPT_DIR}/lib/engine.sh"
source "${SCRIPT_DIR}/lib/logs.sh"
source "${SCRIPT_DIR}/lib/stats.sh"
source "${SCRIPT_DIR}/lib/filters.sh"
source "${SCRIPT_DIR}/lib/users.sh"
source "${SCRIPT_DIR}/lib/qr.sh"
source "${SCRIPT_DIR}/lib/selftest.sh"
source "${SCRIPT_DIR}/lib/backup.sh"
source "${SCRIPT_DIR}/lib/update.sh"
source "${SCRIPT_DIR}/lib/bot.sh"
source "${SCRIPT_DIR}/lib/webui.sh"
if [ -r "${SCRIPT_DIR}/lib/sni.sh" ]; then
    # shellcheck source=/dev/null
    source "${SCRIPT_DIR}/lib/sni.sh"
fi
if [ -r "${SCRIPT_DIR}/lib/warp.sh" ]; then
    # shellcheck source=/dev/null
    source "${SCRIPT_DIR}/lib/warp.sh"
fi

trap cleanup_temp_files EXIT

# ═══════════════════════════════════════════════════════════════════════
# ЗАПУСК: root → ОС → язык
# ═══════════════════════════════════════════════════════════════════════
startup_checks() {
    require_root || exit 1

    # Проверка ОС ДО того, как что-либо поставлено. Это требование заказчика:
    # «проект должен ставиться на убунту 22 или 24, не старше».
    local rc=0
    os_gate || rc=$?
    case "$rc" in
        0) log_dim "$(tf startup_os_ok "${OS_PRETTY:-Ubuntu $OS_VERSION_ID}")" ;;
        2)
            # Более новая LTS: жёсткий список версий превратил бы установщик
            # в бомбу замедленного действия, поэтому спрашиваем, а не падаем.
            log_warning "$(tf startup_os_newer "${OS_PRETTY:-Ubuntu $OS_VERSION_ID}")"
            confirm "$(t startup_os_newer_ask)" n || {
                log_info "$(t startup_cancelled)"
                exit 0
            }
            ;;
        *)
            log_error "$(t startup_os_refused)"
            exit 1
            ;;
    esac
}

init_language() {
    local lang
    lang=$(detect_language) || lang="ru"
    if [ ! -f "${GODNS_DIR}/.language" ]; then
        lang=$(pick_language_interactive) || lang="ru"
    fi
    load_language "$lang" || true
    save_language "$lang" || true
}

# ═══════════════════════════════════════════════════════════════════════
# ПАНЕЛЬ СОСТОЯНИЯ
# ═══════════════════════════════════════════════════════════════════════
# Ширина подписи в колонке живёт в lib/common.sh (GODNS_LBL_W) вместе с
# pad_label: выравнивание одно на продукт, иначе каждый экран заводит своё.
# Выравниваем ВРУЧНУЮ, а не через printf '%-12s': bash считает в printf
# БАЙТЫ, а не символы, поэтому кириллическая подпись (2 байта на букву)
# разъезжается ровно на свою длину.
_dash_pad() { pad_label "$1" "${2:-${GODNS_LBL_W:-14}}"; }

_dash_row() {   # _dash_row <подпись С двоеточием> <значение с цветом>
    printf '  %s %b\n' "$(_dash_pad "$1")" "$2"
}

show_dashboard() {
    clear 2>/dev/null || true
    # Ширина и левый край — как у print_rule (55 знаков с отступа 2).
    # ГРАБЛИ: шапка рисовалась в 54 знака ОТ КРАЯ ЭКРАНА, а строки под ней —
    # с отступа 2. Левый край главного экрана получался рваным, и линейка
    # шапки не сходилась ни с одной другой линейкой в программе.
    echo ""
    echo -e "  ${MAGENTA}$(printf '*%.0s' $(seq 1 $w))${NC}"
    echo -e "  ${MAGENTA}potap1978  ·  ${BOLD}goDNS Pro${NC}${MAGENTA} v${GODNS_VERSION}${NC}"
    echo -e "  ${MAGENTA}$(t banner_subtitle)${NC}"
    echo -e "  ${MAGENTA}${_GODNS_STARS55}${NC}"

    local running="no" state_txt domain cert_mode="" cert_host="" host_disp="" dot_host_disp="" doh_port dot_port policy ups days secret
    local raw_bip="" raw_bip6="" bip="" bip6="" bip_txt="" u_tot="0" u_act="0" f_en="no" f_cnt="0" free_443_ip=""
    local _u_tok=""
    local -a _u_arr=()
    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
    engine_is_running && running="yes"
    if [ "$running" = "yes" ]; then
        state_txt="${GREEN}● $(t state_running)${NC}"
    elif engine_is_installed; then
        state_txt="${YELLOW}○ $(t state_stopped)${NC}"
    else
        state_txt="${DIM}○ $(t state_not_installed)${NC}"
    fi
    _dash_row "$(t dash_service):" "$state_txt"
    # Молчать о расхождении нельзя: панель — то место, откуда копируют
    # адрес, и она обязана признаться, что показывает намерение, а не факт.
    if godns_config_drifted; then
        _dash_row "" "${YELLOW}⚠ $(t dash_drift)${NC}"
    fi

    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    bip=$(godns_bind_ip) || bip=""
    bip6=$(godns_bind_ip6) || bip6=""
    case "$bip" in none|NONE|off|OFF) bip="" ; raw_bip="none" ;; esac
    case "$bip6" in none|NONE|off|OFF) bip6="" ; raw_bip6="none" ;; all|ALL|'*'|'::') bip6="" ;; esac
    if [ "$raw_bip" = "none" ]; then
        bip_txt="${WHITE}$(tf dash_bind_v6_only "${bip6:-::}")${NC}"
    elif [ -n "$bip" ] && [ -n "$bip6" ]; then
        bip_txt="${WHITE}${bip}${NC} ${DIM}+ ${bip6}${NC}"
    elif [ -n "$bip" ]; then
        bip_txt="${WHITE}${bip}${NC}"
    elif [ -n "$bip6" ]; then
        bip_txt="${WHITE}${bip6}${NC}"
    elif [ "$raw_bip6" = "none" ]; then
        bip_txt="${DIM}$(t dash_bind_v4_only)${NC}"
    else
        bip_txt="${DIM}$(t dash_bind_all)${NC}"
    fi
    if [ "$raw_bip" = "none" ] || [ "$raw_bip6" = "none" ] || [ -n "$bip" ] || [ -n "$bip6" ] || godns_state_present; then
        _dash_row "$(t dash_bind_ip):" "$bip_txt"
    fi

    domain=$(config_get domain "") || domain=""
    cert_mode=$(config_get cert_mode "") || cert_mode=""
    cert_host=$(config_get cert_host "") || cert_host=""
    host_disp="$domain"
    if [ "$cert_mode" = "ip" ] || { [ -z "$domain" ] && [ -n "$cert_host" ]; }; then
        host_disp="${cert_host:-$(godns_public_ip 2>/dev/null || true)}"
        _dash_row "$(t dash_ip_cert):" "${WHITE}${host_disp:-—}${NC} ${DIM}(IP-cert)${NC}"
        days=$(certs_days_left "$(config_get cert_path "")" 2>/dev/null) || days="?"
        local cert_iso="" cert_when="" days_txt=""
        cert_iso=$(certs_expiry_iso "$(config_get cert_path "")" 2>/dev/null) || cert_iso=""
        cert_when=$(domain_date_human "$cert_iso")
        case "$days" in
            ''|\?)      days_txt="${DIM}$(tf dash_cert_days "?")${NC}" ;;
            -*|0)        days_txt="${RED}${BOLD}$(tf dash_cert_gone "${cert_when:-?}")${NC}" ;;
            *)
                if [ "$days" -le 2 ] 2>/dev/null; then
                    days_txt="${YELLOW}$(tf dash_cert_soon2 "${cert_when:-?}" "$days")${NC}"
                else
                    days_txt="${DIM}$(tf dash_cert_until "${cert_when:-?}" "$days")${NC}"
                fi
                ;;
        esac
        _dash_row "$(t dash_cert):" "$days_txt"
    elif [ -n "$domain" ]; then
        # Две РАЗНЫЕ даты, и раньше они стояли одной строкой: рядом с
        # именем домена печаталось «осталось дней: 89», а считало это
        # сертификат. Читалось как срок домена. Сроки не связаны между
        # собой и чинятся по-разному: сертификат — перевыпуском за минуту,
        # регистрация — у регистратора и деньгами. Поэтому две строки,
        # и в каждой ДАТА, а не только число дней.
        local reg_st="" reg_iso="" reg_txt="" reg_days=""
        IFS=$'\t' read -r reg_st reg_iso <<<"$(domain_expiry_cached "$domain")"
        case "$reg_st" in
            ok)
                reg_days=$(domain_days_left "$reg_iso") || reg_days=""
                if [ -n "$reg_days" ] && [ "$reg_days" -le 0 ] 2>/dev/null; then
                    reg_txt="  ${RED}${BOLD}$(tf dash_reg_gone "$(domain_date_human "$reg_iso")")${NC}"
                elif [ -n "$reg_days" ] && [ "$reg_days" -le 30 ] 2>/dev/null; then
                    reg_txt="  ${YELLOW}$(tf dash_reg_soon "$(domain_date_human "$reg_iso")" "$reg_days")${NC}"
                else
                    reg_txt="  ${DIM}$(tf dash_reg_paid "$(domain_date_human "$reg_iso")")${NC}"
                fi
                ;;
            # pending — ответ WHOIS ещё в пути, молчим: через десять
            # секунд он появится сам, а мигать «неизвестно» ни к чему.
            pending) reg_txt="" ;;
            *)       reg_txt="  ${DIM}$(t dash_reg_unknown)${NC}" ;;
        esac
        _dash_row "$(t dash_domain):" "${WHITE}${domain}${NC}${reg_txt}"

        days=$(certs_days_left "$(config_get cert_path "")" 2>/dev/null) || days="?"
        local cert_iso="" cert_when="" days_txt=""
        cert_iso=$(certs_expiry_iso "$(config_get cert_path "")" 2>/dev/null) || cert_iso=""
        cert_when=$(domain_date_human "$cert_iso")
        # ГРАБЛИ: просроченный сертификат показывался как «осталось дней: -4»
        # тусклым серым — самым незаметным элементом экрана. В этот момент
        # НИ ОДИН клиент уже не подключается, и сказать об этом надо громко.
        case "$days" in
            ''|\?)      days_txt="${DIM}$(tf dash_cert_days "?")${NC}" ;;
            -*|0)        days_txt="${RED}${BOLD}$(tf dash_cert_gone "${cert_when:-?}")${NC}" ;;
            *)
                if [ "$days" -le 14 ] 2>/dev/null; then
                    days_txt="${YELLOW}$(tf dash_cert_soon2 "${cert_when:-?}" "$days")${NC}"
                else
                    days_txt="${DIM}$(tf dash_cert_until "${cert_when:-?}" "$days")${NC}"
                fi
                ;;
        esac
        _dash_row "$(t dash_cert):" "$days_txt"
    else
        _dash_row "$(t dash_domain):" "${DIM}$(t dash_none)${NC}"
    fi

    doh_port=$(config_get doh_port "") || doh_port=""
    dot_port=$(config_get dot_port "") || dot_port=""
    secret=$(config_get doh_path "") || secret=""
    if [ -n "$doh_port" ] && [ -n "$host_disp" ]; then
        dot_host_disp="$host_disp"
        case "$dot_host_disp" in
            \[*\]) ;;
            *:*)   dot_host_disp="[${dot_host_disp}]" ;;
        esac
        _dash_row "$(t dash_doh):" "${WHITE}$(godns_doh_url)${NC}"
        # ГРАБЛИ: эта проверка тут уже была и ПРОПАЛА при переписывании
        # блока под строки статистики. Оператор, выключивший DoT, снова
        # видел живой адрес несуществующей службы — и мог его кому-то
        # выдать. Регресс закрыт проверкой в test_structure.sh: ни один
        # экран не имеет права печатать адрес DoT без этого условия.
        if [ "$(config_get dot_enabled no)" = "yes" ]; then
            _dash_row "$(t dash_dot):" "${WHITE}${dot_host_disp}:${dot_port:-853}${NC}"
        else
            _dash_row "$(t dash_dot):" "${RED}$(t dash_dot_off)${NC}"
        fi
    elif [ -n "$doh_port" ]; then
        _dash_row "$(t dash_doh):" "${DIM}$(t dash_need_domain)${NC}"
    fi

    policy=$(config_get policy "") || policy=""
    [ -n "$policy" ] && _dash_row "$(t dash_policy):" "${WHITE}$(t "policy_${policy}")${NC}"

    ups=$(config_get upstream_ids "") || ups=""
    if [ -n "$ups" ]; then
        local n=0
        IFS=',' read -r -a _u_arr <<< "$ups"
        for _u_tok in "${_u_arr[@]}"; do
            [ -n "$_u_tok" ] && n=$((n + 1))
        done
        # Полный список из 10 id — это 130+ колонок: в терминале 80 строка
        # переносится и ломает панель. Режем по последней ЦЕЛОЙ запятой,
        # честно показывая «,…» — полный список живёт в меню апстримов.
        # id апстримов — ASCII, поэтому ${#…} здесь считает то, что видно.
        local ups_show="$ups"
        if [ "${#ups_show}" -gt 58 ]; then
            ups_show="${ups_show:0:58}"
            ups_show="${ups_show%,*},…"
        fi
        _dash_row "$(t dash_upstreams):" "${WHITE}${n}${NC} ${DIM}(${ups_show})${NC}"
    fi

    u_tot=$(users_count 2>/dev/null) || u_tot="0"
    case "$u_tot" in ''|*[!0-9]*) u_tot="0" ;; esac
    if [ "$u_tot" -gt 0 ]; then
        u_act=$(users_active_count 2>/dev/null) || u_act="0"
        case "$u_act" in ''|*[!0-9]*) u_act="0" ;; esac
        _dash_row "$(t dash_users):" "${WHITE}$(tf dash_users_fmt "$u_act" "$u_tot")${NC}"
    fi

    f_en=$(config_get filters_enabled "no") || f_en="no"
    if [ "$f_en" = "yes" ]; then
        f_cnt=$(json_get "${GODNS_FILTERS_VAR:-${GODNS_STATS_DIR:-/var/lib/godns}/filters}/meta.json" "total_effective" "0" 2>/dev/null) || f_cnt="0"
        _dash_row "$(t dash_filters):" "${GREEN}$(tf dash_filters_on "$(fmt_thousands "${f_cnt:-0}")")${NC}"
    elif [ -n "$doh_port" ]; then
        _dash_row "$(t dash_filters):" "${DIM}$(t dash_filters_off)${NC}"
    fi
    if declare -F godns_multi_ip_free_443 >/dev/null 2>&1; then
        free_443_ip=$(godns_multi_ip_free_443 2>/dev/null) || free_443_ip=""
    fi
    if [ -n "$free_443_ip" ]; then
        echo -e "  ${CYAN}★ $(tf multi_ip_443_tip "$free_443_ip")${NC}"
    fi
    print_rule
}

# ── Выход из раздела ────────────────────────────────────────────────────
# «0) Назад» стоил двух нажатий: подменю возвращалось, а main_menu всё
# равно печатал «Enter — назад в меню» на экране, где читать уже нечего.
# Флаг ставит подменю, снимает и проверяет главный цикл. Через код возврата
# это не сделать: действия меню идут через run_action, а он гасит код.
GODNS_SUBMENU_BACK="${GODNS_SUBMENU_BACK:-no}"
_back() { GODNS_SUBMENU_BACK="yes"; return 0; }

# ── Заголовок шага мастера ──────────────────────────────────────────────
# Один и тот же экран открывается двумя дорогами: из мастера (тогда «Шаг 4
# из 5» — правда и помогает) и из «Настроек DNS» отдельным пунктом (тогда
# это ложь: человек зашёл сменить одну настройку и видит себя внутри
# пятишагового мастера, ожидая продолжения). Заголовок выбирается по тому,
# как сюда пришли.
GODNS_IN_WIZARD="${GODNS_IN_WIZARD:-no}"
_wiz_header() {
    if [ "$GODNS_IN_WIZARD" = "yes" ]; then
        print_header "$(t "$1")"
    else
        print_header "$(t "$2")"
    fi
}

# Truncate a string to max visible columns using pad_label ... trunc only when
# it exceeds the limit (avoiding trailing spaces or 80-col terminal wrapping).
_tui_trunc() {
    local s="${1:-}" w="${2:-70}" sw=0
    sw=$(str_width "$s")
    if [ "$sw" -gt "$w" ]; then
        pad_label "$s" "$w" trunc
    else
        printf '%s' "$s"
    fi
}

# Strip raw "(pid=...)", leading wildcard prefixes, and redundant process noise
# from ipmap owner strings for crisp human-readable SSH display rows.
_ipmap_clean_owner() {
    local s="${1:-}"
    [ -n "$s" ] && [ "$s" != "-" ] || { printf '%s' "$s"; return 0; }
    s="${s#0.0.0.0 · }"
    s="${s#\[::\] · }"
    case "$s" in
        *" (pid="*")") s="${s% (pid=*)}" ;;
    esac
    case "$s" in
        goVLESS*|goTelegram*|goKaskad*|goAmnezia*|goDNS*|goWARP*)
            s="${s% (*)}"
            ;;
    esac
    case "$s" in
        xray-linux-*) s="Xray" ;;
    esac
    while [ "${s% }" != "$s" ]; do s="${s% }"; done
    printf '%s' "$s"
}

# ═══════════════════════════════════════════════════════════════════════
# STEP 1 — BIND IP SELECTION & NEIGHBOUR MAP
# ═══════════════════════════════════════════════════════════════════════
wizard_bind_ip() {
    local tsv="" line="" rest="" kind="" cid="" cname="" cact="" cdom="" csum="" cinfo=""
    local ip="" fam="" is_prim="" v443="" o443="" o853="" o80="" recp=""
    local o443_c="" o853_c="" o80_c="" all_o443_c=""
    local all_v443="free" all_o443="-" all_o853="-" all_o80="-" all_recp="443"
    local raw_cur_bip="" raw_cur_bip6="" cur_bip="" cur_bip6="" prev_bip="" prev_bip6="" new_bip="" new_bip6=""
    local comp_count=0 cdot="" cstate="" idx=0 total_choices=0 all_idx=0
    local def_idx=0 first_free_pub_idx=0 first_free_idx=0 prim_idx=0 k=0 badge="" badge_raw="" badge_col="" cur_tag="" cur_tag_w=0 max_b=36
    local p443_txt="" p853_txt="" p80_txt="" ports_line="" rec_raw="" rec_col="" rec_line="" all_rec_raw="" choice="" srv_fb=""
    local cur_doh="" conflict_who="" only_v6="" v6_chk_port="443" v6_busy_who="" v6_def="n"
    local sel_v443="" sel_o443="" sel_recp="" sel_target_ip="" alt_port="" can_use_443="no"
    local cur_cmode="" cur_chost="" target_ip="" busy_owner="" busy_owner_c=""
    local ip_col_w=16 sub_pad="       " _sw=0
    local -a ip_choices=() ip_fams=() ip_prim=() ip_v443=() ip_o443=() ip_o853=() ip_o80=() ip_rec=()
    local -a v6_pool=()

    _wiz_header wiz_ip_title wiz_ip_title_solo

    raw_cur_bip=$(config_get bind_ip "") || raw_cur_bip=""
    raw_cur_bip6=$(config_get bind_ip6 "") || raw_cur_bip6=""
    cur_bip=$(godns_bind_ip) || cur_bip=""
    cur_bip6=$(godns_bind_ip6) || cur_bip6=""
    case "$cur_bip" in none|NONE|off|OFF) cur_bip="" ; raw_cur_bip="none" ;; esac
    case "$cur_bip6" in none|NONE|off|OFF) cur_bip6="" ; raw_cur_bip6="none" ;; all|ALL|'*'|'::') cur_bip6="" ;; esac
    cur_doh=$(config_get doh_port "") || cur_doh=""
    tsv=$(godns_ip_map_tsv 2>/dev/null) || tsv=""

    echo -e "  ${WHITE}${BOLD}$(t ipmap_comp_hdr)${NC}"
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        kind="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        case "$kind" in
            C)
                cid="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                cname="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                cact="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                cdom="${rest%%$'\t'*}"; csum="${rest#*$'\t'}"
                csum="${csum%%$'\t'*}"
                comp_count=$((comp_count + 1))
                if [ "$cact" = "yes" ]; then
                    cdot="${GREEN}●${NC}"
                    cstate="$(t ipmap_comp_active)"
                else
                    cdot="${YELLOW}○${NC}"
                    cstate="$(t ipmap_comp_inactive)"
                fi
                cinfo="$cstate"
                if [ -n "$cdom" ] && [ "$cdom" != "-" ]; then
                    cinfo="${cinfo} · ${cdom}"
                fi
                if [ -n "$csum" ] && [ "$csum" != "-" ]; then
                    case "$csum" in
                        *"(pid="*) csum=$(printf '%s' "$csum" | sed -E 's/ \(pid=[0-9]+\)//g') ;;
                    esac
                    cinfo="${cinfo} · ${csum}"
                fi
                echo -e "    ${cdot} $(pad_label "$cname" 14 trunc) ${DIM}$(_tui_trunc "$cinfo" 55)${NC}"
                ;;
            I)
                ip="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                fam="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                is_prim="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                v443="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                o443="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                o853="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                o80="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                recp="${rest%%$'\t'*}"
                if [ "$fam" = "6" ]; then
                    v6_pool+=("$ip")
                fi
                ip_choices+=("$ip")
                ip_fams+=("$fam")
                ip_prim+=("$is_prim")
                ip_v443+=("$v443")
                ip_o443+=("$o443")
                ip_o853+=("$o853")
                ip_o80+=("$o80")
                ip_rec+=("$recp")
                ;;
            A)
                rest="${rest#*$'\t'}"
                rest="${rest#*$'\t'}"
                rest="${rest#*$'\t'}"
                all_v443="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                all_o443="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                all_o853="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                all_o80="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                all_recp="${rest%%$'\t'*}"
                ;;
        esac
    done <<< "$tsv"

    if [ "$comp_count" -eq 0 ]; then
        echo -e "    ${DIM}$(t ipmap_comp_none)${NC}"
    fi

    # Fallback if host IP discovery returned nothing in a minimal container.
    if [ "${#ip_choices[@]}" -eq 0 ]; then
        srv_fb=$(get_server_ip 2>/dev/null) || srv_fb=""
        if [ -n "$srv_fb" ] && valid_ip4 "$srv_fb"; then
            ip_choices+=("$srv_fb")
            ip_fams+=("4")
            ip_prim+=("yes")
            ip_v443+=("$all_v443")
            ip_o443+=("$all_o443")
            ip_o853+=("$all_o853")
            ip_o80+=("$all_o80")
            ip_rec+=("$all_recp")
        fi
    fi

    echo ""
    echo -e "  ${WHITE}${BOLD}$(t ipmap_ips_hdr)${NC}"

    for ((k = 0; k < ${#ip_choices[@]}; k++)); do
        _sw=$(str_width "${ip_choices[$k]}")
        if [ "$_sw" -gt "$ip_col_w" ]; then ip_col_w="$_sw"; fi
    done
    if [ "$ip_col_w" -gt 22 ]; then ip_col_w=22; fi

    for ((k = 0; k < ${#ip_choices[@]}; k++)); do
        idx=$((k + 1))
        ip="${ip_choices[$k]}"
        v443="${ip_v443[$k]}"
        o443="${ip_o443[$k]}"
        o853="${ip_o853[$k]}"
        o80="${ip_o80[$k]}"
        recp="${ip_rec[$k]}"
        o443_c=$(_ipmap_clean_owner "$o443")
        o853_c=$(_ipmap_clean_owner "$o853")
        o80_c=$(_ipmap_clean_owner "$o80")

        if { [ "$v443" = "free" ] || [ "$v443" = "ours" ]; } && [ "${ip_fams[$k]}" = "4" ]; then
            if [ "$first_free_idx" -eq 0 ]; then
                first_free_idx="$idx"
            fi
            if [ "$first_free_pub_idx" -eq 0 ] && ! godns_ip_is_private "$ip"; then
                first_free_pub_idx="$idx"
            fi
        fi
        if [ "$prim_idx" -eq 0 ] && [ "${ip_prim[$k]}" = "yes" ]; then
            prim_idx="$idx"
        fi
        if [ -n "$cur_bip" ] && [ "$ip" = "$cur_bip" ]; then
            def_idx="$idx"
        elif { [ "$raw_cur_bip" = "none" ] || [ -z "$cur_bip" ]; } && [ -n "$cur_bip6" ] && [ "$ip" = "$cur_bip6" ]; then
            def_idx="$idx"
        fi

        cur_tag=""
        cur_tag_w=0
        if [ -n "$cur_bip" ] && [ "$ip" = "$cur_bip" ]; then
            cur_tag=" ${CYAN}[$(t ipmap_badge_cur)]${NC}"
            cur_tag_w=$(( $(str_width "$(t ipmap_badge_cur)") + 3 ))
        elif { [ "$raw_cur_bip" = "none" ] || [ -z "$cur_bip" ]; } && [ -n "$cur_bip6" ] && [ "$ip" = "$cur_bip6" ]; then
            cur_tag=" ${CYAN}[$(t ipmap_badge_cur)]${NC}"
            cur_tag_w=$(( $(str_width "$(t ipmap_badge_cur)") + 3 ))
        fi

        case "$v443" in
            free)
                badge_col="$GREEN"
                badge_raw="$(t ipmap_badge_free)"
                rec_col="$GREEN"
                rec_raw="$(t ipmap_rec_free)"
                ;;
            ours)
                badge_col="$CYAN"
                badge_raw="$(t ipmap_badge_ours)"
                rec_col="$CYAN"
                rec_raw="$(t ipmap_rec_ours)"
                ;;
            wildcard_busy)
                badge_col="$YELLOW"
                badge_raw="$(t ipmap_badge_wild) — ${o443_c}"
                rec_col="$YELLOW"
                rec_raw="$(tf ipmap_rec_wild "$o443_c" "$recp")"
                ;;
            *)
                badge_col="$YELLOW"
                badge_raw="$(t ipmap_badge_busy) — ${o443_c}"
                rec_col="$DIM"
                rec_raw="$(tf ipmap_rec_coloc "$recp")"
                ;;
        esac
        max_b=$(( 74 - 7 - ip_col_w - 3 - cur_tag_w ))
        if [ "$max_b" -lt 16 ]; then max_b=16; fi
        badge="${badge_col}[$(_tui_trunc "$badge_raw" "$max_b")]${NC}"
        rec_line="${rec_col}└ $(_tui_trunc "$rec_raw" 67)${NC}"

        if [ "$o443_c" = "-" ] || [ "$v443" = "free" ]; then
            p443_txt=":443 $(t ipmap_port_free)"
        else
            p443_txt=":443 ${o443_c}"
        fi
        if [ "$o853_c" = "-" ]; then p853_txt=":853 $(t ipmap_port_free)"; else p853_txt=":853 ${o853_c}"; fi
        if [ "$o80_c" = "-" ];  then p80_txt=":80 $(t ipmap_port_free)";   else p80_txt=":80 ${o80_c}";   fi
        ports_line=$(_tui_trunc "${p443_txt} · ${p853_txt} · ${p80_txt}" 69)

        echo -e "    ${CYAN}${idx})${NC} $(pad_label "$ip" "$ip_col_w" trunc) ${badge}${cur_tag}"
        echo -e "${sub_pad}${DIM}${ports_line}${NC}"
        echo -e "${sub_pad}${rec_line}"
    done

    if [ "$first_free_pub_idx" -gt 0 ]; then
        first_free_idx="$first_free_pub_idx"
    fi

    all_idx=$(( ${#ip_choices[@]} + 1 ))
    total_choices="$all_idx"
    cur_tag=""
    if [ "$raw_cur_bip" != "none" ] && [ -z "$cur_bip" ] && [ -z "$cur_bip6" ] && godns_state_present; then
        cur_tag=" ${CYAN}[$(t ipmap_badge_cur)]${NC}"
    fi
    all_o443_c=$(_ipmap_clean_owner "$all_o443")
    echo -e "    ${CYAN}${all_idx})${NC} $(t ipmap_all_label)${cur_tag}"
    if [ "$all_v443" = "free" ] || [ "$all_v443" = "ours" ]; then
        echo -e "${sub_pad}${GREEN}└ $(_tui_trunc "$(t ipmap_all_free)" 67)${NC}"
    else
        all_rec_raw="$(tf ipmap_all_busy "$all_o443_c" "$all_recp")"
        echo -e "${sub_pad}${DIM}└ $(_tui_trunc "$all_rec_raw" 67)${NC}"
    fi

    if [ "$def_idx" -eq 0 ]; then
        if godns_state_present && [ "$raw_cur_bip" != "none" ] && [ -z "$cur_bip" ] && [ -z "$cur_bip6" ]; then
            def_idx="$all_idx"
        elif [ "$first_free_idx" -gt 0 ]; then
            def_idx="$first_free_idx"
        elif [ "$prim_idx" -gt 0 ]; then
            def_idx="$prim_idx"
        else
            def_idx="$all_idx"
        fi
    fi

    echo ""
    while true; do
        echo -ne "  $(tf ipmap_pick_prompt "$def_idx") " >&2
        godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
        choice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
        [ -z "$choice" ] && choice="$def_idx"
        if [ "$choice" = "0" ]; then
            log_info "$(t startup_cancelled)"
            return 1
        fi
        case "$choice" in
            *[!0-9]*) log_warning "$(t invalid_choice)"; continue ;;
        esac
        if [ "$choice" -lt 1 ] || [ "$choice" -gt "$total_choices" ]; then
            log_warning "$(t invalid_choice)"
            continue
        fi
        break
    done

    if [ "$choice" -eq "$all_idx" ]; then
        sel_v443="$all_v443"
        sel_o443="$all_o443"
        sel_recp="$all_recp"
        sel_target_ip=""
        new_bip=""
        new_bip6=""
        if [ "${#v6_pool[@]}" -gt 0 ]; then
            v6_chk_port="${cur_doh:-443}"
            v6_busy_who=""
            if port_in_use_on_ip "$v6_chk_port" "::"; then
                v6_busy_who=$(port_owner_on_ip "$v6_chk_port" "::") || v6_busy_who=""
                if _port_is_ours "$v6_busy_who"; then
                    v6_busy_who=""
                elif [ -z "$v6_busy_who" ]; then
                    v6_busy_who="busy"
                fi
            fi
            v6_def="y"
            if [ "$raw_cur_bip6" = "none" ]; then
                v6_def="n"
            fi
            if [ -n "$v6_busy_who" ]; then
                log_warning "$(tf ipmap_v6_busy_warn "::" "$v6_chk_port" "$v6_busy_who")"
                v6_def="n"
            fi
            if confirm "$(tf ipmap_v6_pair_ask "::")" "$v6_def"; then
                new_bip6=""
            else
                new_bip6="none"
            fi
        fi
    else
        k=$((choice - 1))
        sel_v443="${ip_v443[$k]}"
        sel_o443="${ip_o443[$k]}"
        sel_recp="${ip_rec[$k]}"
        sel_target_ip="${ip_choices[$k]}"
        if [ "${ip_fams[$k]}" = "6" ]; then
            new_bip="none"
            new_bip6="${ip_choices[$k]}"
        else
            new_bip="${ip_choices[$k]}"
            new_bip6="none"
            if [ "${#v6_pool[@]}" -gt 0 ]; then
                if [ -n "$cur_bip6" ] && valid_ip6 "$cur_bip6"; then
                    only_v6="$cur_bip6"
                    v6_def="y"
                else
                    only_v6="${v6_pool[0]}"
                    v6_def="n"
                fi
                v6_chk_port="${cur_doh:-443}"
                v6_busy_who=""
                if port_in_use_on_ip "$v6_chk_port" "$only_v6"; then
                    v6_busy_who=$(port_owner_on_ip "$v6_chk_port" "$only_v6") || v6_busy_who=""
                    if _port_is_ours "$v6_busy_who"; then
                        v6_busy_who=""
                    elif [ -z "$v6_busy_who" ]; then
                        v6_busy_who="busy"
                    fi
                fi
                if [ -n "$v6_busy_who" ]; then
                    log_warning "$(tf ipmap_v6_busy_warn "$only_v6" "$v6_chk_port" "$v6_busy_who")"
                    v6_def="n"
                fi
                if confirm "$(tf ipmap_v6_pair_ask "$only_v6")" "$v6_def"; then
                    new_bip6="$only_v6"
                fi
            fi
        fi
    fi

    prev_bip="${raw_cur_bip:-$cur_bip}"
    prev_bip6="${raw_cur_bip6:-$cur_bip6}"
    if [ "$prev_bip" != "$new_bip" ]; then
        config_set bind_ip_prev "${prev_bip:-all}" || return 1
    fi
    if [ "$prev_bip6" != "$new_bip6" ]; then
        config_set bind_ip6_prev "${prev_bip6:-all}" || return 1
    fi
    config_set bind_ip "$new_bip" || return 1
    config_set bind_ip6 "$new_bip6" || return 1

    if [ "$new_bip" = "none" ]; then
        log_success "$(tf ipmap_saved_v6_only "$new_bip6")"
    elif [ -n "$new_bip" ] && [ -n "$new_bip6" ] && [ "$new_bip6" != "none" ]; then
        log_success "$(tf ipmap_saved_ip "${new_bip} + ${new_bip6}")"
    elif [ -n "$new_bip" ]; then
        log_success "$(tf ipmap_saved_ip "$new_bip")"
    elif [ "$new_bip6" = "none" ]; then
        log_success "$(t ipmap_saved_v4_only)"
    else
        log_success "$(t ipmap_saved_all)"
    fi

    # Standalone reconfigure UX: offer switching DoH port to :443 on free
    # dedicated IP, or off :443 when moving onto a busy IP / 0.0.0.0, and
    # offer re-issuing IP cert when cert_mode=ip moves to another concrete IP.
    if [ "$GODNS_IN_WIZARD" != "yes" ]; then
        if [ -n "$cur_doh" ] && [ "$cur_doh" != "443" ] && [ -n "$sel_target_ip" ]; then
            can_use_443="no"
            if [ "$sel_v443" = "free" ] || [ "$sel_v443" = "ours" ]; then
                can_use_443="yes"
                if [ "$new_bip" != "none" ] && valid_ip6 "$new_bip6" && port_in_use_on_ip 443 "$new_bip6"; then
                    busy_owner=$(port_owner_on_ip 443 "$new_bip6") || busy_owner=""
                    if ! _port_is_ours "$busy_owner"; then
                        can_use_443="no"
                    fi
                fi
            fi
            if [ "$can_use_443" = "yes" ]; then
                echo ""
                log_info "$(tf ipmap_443_free_upgrade_hint "$sel_target_ip" "$cur_doh")"
                if confirm "$(t ipmap_443_free_upgrade_ask)" y; then
                    config_set doh_port "443" || return 1
                    cur_doh="443"
                    log_success "$(t ipmap_443_upgraded)"
                fi
            fi
        elif [ "$cur_doh" = "443" ]; then
            busy_owner=""
            if [ "$sel_v443" != "free" ] && [ "$sel_v443" != "ours" ] && [ -n "$sel_o443" ] && [ "$sel_o443" != "-" ] && ! _port_is_ours "$sel_o443"; then
                busy_owner="$sel_o443"
            fi
            if [ -z "$busy_owner" ] && [ "$new_bip" != "none" ] && port_in_use_on_ip 443 "${new_bip:-0.0.0.0}"; then
                busy_owner=$(port_owner_on_ip 443 "${new_bip:-0.0.0.0}") || busy_owner=""
                if _port_is_ours "$busy_owner"; then
                    busy_owner=""
                elif [ -z "$busy_owner" ]; then
                    busy_owner="busy"
                fi
            fi
            if [ -z "$busy_owner" ] && valid_ip6 "$new_bip6" && port_in_use_on_ip 443 "$new_bip6"; then
                busy_owner=$(port_owner_on_ip 443 "$new_bip6") || busy_owner=""
                if _port_is_ours "$busy_owner"; then
                    busy_owner=""
                elif [ -z "$busy_owner" ]; then
                    busy_owner="busy"
                fi
            fi
            if [ -n "$busy_owner" ]; then
                busy_owner_c=$(_ipmap_clean_owner "$busy_owner")
                alt_port="$sel_recp"
                if [ -z "$alt_port" ] || [ "$alt_port" = "443" ] || ! valid_port "$alt_port"; then
                    alt_port=$(first_free_port_on_ip "${new_bip:-0.0.0.0}" 4443 8453 8443 9443 2>/dev/null) || alt_port="4443"
                fi
                echo ""
                log_warning "$(tf ipmap_443_busy_downgrade_warn "$busy_owner_c" "$alt_port")"
                if confirm "$(tf ipmap_443_busy_downgrade_ask "$alt_port")" y; then
                    config_set doh_port "$alt_port" || return 1
                    cur_doh="$alt_port"
                    log_success "$(tf ipmap_443_downgraded "$alt_port")"
                fi
            fi
        fi

        cur_cmode=$(config_get cert_mode "") || cur_cmode=""
        cur_chost=$(config_get cert_host "") || cur_chost=""
        target_ip=""
        if [ -n "$new_bip" ] && [ "$new_bip" != "none" ]; then
            target_ip="$new_bip"
        elif valid_ip6 "$new_bip6"; then
            target_ip="$new_bip6"
        fi
        if [ "$cur_cmode" = "ip" ] && [ -n "$target_ip" ] && [ "$target_ip" != "$cur_chost" ]; then
            echo ""
            log_warning "$(tf ipmap_ipcert_changed_warn "${cur_chost:-—}" "$target_ip")"
            if confirm "$(tf ipmap_ipcert_reissue_ask "$target_ip")" y; then
                _wizard_issue_ip_cert "$target_ip" || true
            fi
        fi
    fi

    if [ -n "$cur_doh" ]; then
        if [ "$new_bip" != "none" ] && port_in_use_on_ip "$cur_doh" "${new_bip:-0.0.0.0}"; then
            conflict_who=$(port_owner_on_ip "$cur_doh" "${new_bip:-0.0.0.0}") || conflict_who=""
            if ! _port_is_ours "$conflict_who"; then
                log_warning "$(tf ipmap_port_conflict_warn "$cur_doh" "${conflict_who:-?}")"
            fi
        fi
        if valid_ip6 "$new_bip6" && port_in_use_on_ip "$cur_doh" "$new_bip6"; then
            conflict_who=$(port_owner_on_ip "$cur_doh" "$new_bip6") || conflict_who=""
            if ! _port_is_ours "$conflict_who"; then
                log_warning "$(tf ipmap_port_conflict_warn "$cur_doh" "${conflict_who:-?}")"
            fi
        fi
    fi
    return 0
}

# Resolve target IP for Let's Encrypt shortlived IP cert: configured bind_ip
# (or concrete bind_ip6) first, then primary public server IP.
_wizard_resolve_ipcert_target() {
    local bip="" bip6="" pub=""
    bip=$(godns_bind_ip 2>/dev/null) || bip=""
    case "$bip" in none|NONE|off|OFF|all|ALL|'*') bip="" ;; esac
    if [ -n "$bip" ] && valid_ip "$bip"; then
        printf '%s' "$bip"
        return 0
    fi
    bip6=$(godns_bind_ip6 2>/dev/null) || bip6=""
    case "$bip6" in none|NONE|off|OFF|all|ALL|'*'|'::') bip6="" ;; esac
    if [ -n "$bip6" ] && valid_ip6 "$bip6"; then
        printf '%s' "$bip6"
        return 0
    fi
    pub=$(godns_public_ip 2>/dev/null) || pub=""
    if [ -n "$pub" ] && valid_ip "$pub"; then
        printf '%s' "$pub"
        return 0
    fi
    pub=$(get_server_ip 2>/dev/null) || pub=""
    printf '%s' "$pub"
    return 0
}

_wizard_issue_ip_cert() {
    local target_ip="${1:-}" out="" rc=0 parsed="" ok_flag="" chosen_ip="" cert_p="" key_p="" err_txt=""
    if [ -z "$target_ip" ]; then
        target_ip=$(_wizard_resolve_ipcert_target) || target_ip=""
    fi
    if [ -z "$target_ip" ]; then
        log_error "$(t certs_ip_no_ip)"
        return 1
    fi
    if ! declare -F ipcert_issue >/dev/null 2>&1; then
        log_error "$(t ipcert_unavailable)"
        return 1
    fi
    log_info "$(tf certs_ip_issuing "$target_ip")"
    out=$(ipcert_issue --ip "$target_ip" --json 2>/dev/null) || rc=$?
    parsed=$(printf '%s' "$out" | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
doc = {}
for line in reversed(raw.splitlines()):
    s = line.strip()
    if s.startswith("{") and s.endswith("}"):
        try:
            cand = json.loads(s)
            if isinstance(cand, dict):
                doc = cand
                break
        except Exception:
            pass
ok = "yes" if doc.get("ok") else "no"
cd = doc.get("cert") if isinstance(doc.get("cert"), dict) else {}
ip = str(cd.get("ip") or doc.get("ip") or "").replace("\t", " ")
fc = str(cd.get("fullchain") or doc.get("fullchain") or "").replace("\t", " ")
pk = str(cd.get("privkey") or doc.get("privkey") or "").replace("\t", " ")
txt = str(doc.get("text") or doc.get("reason") or "").replace("\t", " ").replace("\n", " ")
print("%s\t%s\t%s\t%s\t%s" % (ok, ip, fc, pk, txt))
' 2>/dev/null) || parsed=$'no\t\t\t\t'
    IFS=$'\t' read -r ok_flag chosen_ip cert_p key_p err_txt <<< "$parsed"
    if [ "$rc" -ne 0 ] || [ "$ok_flag" != "yes" ]; then
        log_error "$(tf certs_ip_issue_failed "${err_txt:-ACME error}")"
        return 1
    fi
    [ -n "$chosen_ip" ] || chosen_ip="$target_ip"
    [ -n "$cert_p" ] || cert_p="${GODNS_ETC}/tls/ip/current/fullchain.pem"
    [ -n "$key_p" ] || key_p="${GODNS_ETC}/tls/ip/current/privkey.pem"

    config_set cert_mode "ip" || return 1
    config_set cert_host "$chosen_ip" || return 1
    config_set domain "" || return 1
    config_set cert_path "$cert_p" || return 1
    config_set key_path "$key_p" || return 1
    config_set cert_source "Let's Encrypt IP (shortlived)" || return 1
    config_set cert_owned_by_godns "no" || return 1
    log_success "$(tf certs_ip_issued "$chosen_ip")"
    return 0
}

# Render crisp single-line certificate choices (domain · source · N days)
# without dumping raw /etc/letsencrypt/live/.../fullchain.pem paths.
_wizard_render_cert_choices() {
    local n="${#CERT_CANDIDATES[@]}" i=0 rec="" dom="" dom_show="" lbl="" days="" usable="" why=""
    local src_txt="" meta="" meta_w=24 any=0
    while [ "$i" -lt "$n" ]; do
        rec="${CERT_CANDIDATES[$i]}"
        dom=$(printf '%s' "$rec" | cut -f1)
        lbl=$(printf '%s' "$rec" | cut -f4)
        days=$(printf '%s' "$rec" | cut -f5)
        usable=$(printf '%s' "$rec" | cut -f7)
        why=$(printf '%s' "$rec" | cut -f8)
        if declare -F _certs_render_label >/dev/null 2>&1; then
            src_txt=$(_certs_render_label "$lbl") || src_txt="$lbl"
        else
            src_txt="$lbl"
        fi
        src_txt="${src_txt%, линия ${dom}}"
        src_txt="${src_txt%, lineage ${dom}}"
        src_txt="${src_txt%, line ${dom}}"
        src_txt="${src_txt%, домен ${dom}}"
        src_txt="${src_txt%, domain ${dom}}"
        src_txt="${src_txt% (${dom})}"
        dom_show=$(_tui_trunc "$dom" 42)
        meta_w=$(( 71 - $(str_width "$dom_show") - 3 ))
        if [ "$meta_w" -lt 14 ]; then meta_w=14; fi
        if [ "$usable" = "yes" ]; then
            any=1
            meta="${src_txt} · $(tf certs_days_short "${days:-?}")"
            echo -e "  ${CYAN}$((i + 1)))${NC} ${BOLD}${dom_show}${NC} ${DIM}· $(_tui_trunc "$meta" "$meta_w")${NC}"
        else
            meta="${src_txt} · $(t "${why:-certs_why_no_files}")"
            echo -e "  ${DIM}$((i + 1))) $(_tui_trunc "${dom_show} · ${meta}" 71)${NC}"
        fi
        i=$((i + 1))
    done
    echo ""
    if [ "$any" -eq 0 ]; then
        log_warning "$(t certs_none_usable)"
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ШАГ 2 — СЕРТИФИКАТ
# ═══════════════════════════════════════════════════════════════════════
wizard_cert() {
    local total=0 issue_num=1 ipcert_num=2 target_ip="" choice="" idx=0 rec=""
    local usable="" domain="" cert="" key="" src="" src_txt="" prev_domain="" prev_owned=""
    _wiz_header wiz_cert_title wiz_cert_title_solo
    # certs_discover сам объявляет и поиск, и «не найдено» — дублировать эти
    # строки здесь значило показывать оператору одно и то же дважды подряд.
    certs_discover || true

    total="${#CERT_CANDIDATES[@]}"
    if [ "$total" -eq 0 ]; then
        log_dim "$(t certs_none_hint)"
        echo ""
    elif declare -F _wizard_render_cert_choices >/dev/null 2>&1; then
        _wizard_render_cert_choices
    else
        certs_render_menu
    fi

    if declare -F _wizard_resolve_ipcert_target >/dev/null 2>&1; then
        target_ip=$(_wizard_resolve_ipcert_target) || target_ip=""
    fi
    issue_num=$((total + 1))
    ipcert_num=$((total + 2))
    echo -e "  ${CYAN}${issue_num})${NC} $(t certs_issue_new)"
    if [ -n "$target_ip" ]; then
        echo -e "  ${CYAN}${ipcert_num})${NC} $(tf certs_issue_ip_opt "$target_ip")"
    else
        echo -e "  ${CYAN}${ipcert_num})${NC} $(t certs_issue_ip_opt_plain)"
    fi
    echo -e "  ${CYAN}0)${NC} $(t back)"

    while true; do
        echo ""
        echo -ne "  $(t certs_pick) " >&2
        read -r choice || { echo ""; return 1; }
        [ "$choice" = "0" ] && return 1
        case "$choice" in ''|*[!0-9]*) log_warning "$(t invalid_choice)"; continue ;; esac
        if [ "$choice" -eq "$issue_num" ]; then
            certs_issue_interactive && return 0
            return 1
        fi
        if [ "$choice" -eq "$ipcert_num" ]; then
            _wizard_issue_ip_cert "$target_ip" && return 0
            return 1
        fi
        idx=$((choice - 1))
        if [ "$idx" -lt 0 ] || [ "$idx" -ge "$total" ]; then
            log_warning "$(t invalid_choice)"; continue
        fi
        rec="${CERT_CANDIDATES[$idx]}"
        usable=$(printf '%s' "$rec" | cut -f7)
        if [ "$usable" != "yes" ]; then
            log_warning "$(t certs_unusable_pick)"
            log_dim "$(printf '%s' "$rec" | cut -f8)"
            confirm "$(t certs_unusable_force)" n || continue
        fi
        break
    done

    domain=$(printf '%s' "$rec" | cut -f1)
    cert=$(printf '%s' "$rec" | cut -f2)
    key=$(printf '%s' "$rec" | cut -f3)
    src=$(printf '%s' "$rec" | cut -f4)

    # ГРАБЛИ: метка источника — это КЛЮЧ строки, а не текст. В сообщение
    # уходил сырой `certs_src_letsencrypt|iwanttowatchyoutube.site`, и
    # оператор читал внутренний идентификатор вместо фразы — ровно тот
    # класс, ради которого написан check-str-usage.
    src_txt=$(_certs_render_label "$src") || src_txt="$src"

    # ГРАБЛИ вторые: признак «сертификат выпущен нами» сбрасывался ВСЕГДА,
    # даже когда оператор пересканировал и выбрал ТОТ ЖЕ наш сертификат.
    # А от него зависит снятие: `_uninstall_cron` убирает строку
    # «certbot renew … # goDNS» только у своей линии. Потеряв признак,
    # удаление оставляло чужому виду свою строку в crontab навсегда.
    # Сбрасываем, только если выбрали ДРУГОЙ домен.
    prev_domain=$(config_get domain "") || prev_domain=""
    prev_owned=$(config_get cert_owned_by_godns "no") || prev_owned="no"

    config_set domain "$domain"
    config_set cert_mode "domain"
    config_set cert_host ""
    config_set cert_path "$cert"
    config_set key_path "$key"
    config_set cert_source "$src_txt"
    if [ "$prev_owned" = "yes" ] && [ "$prev_domain" = "$domain" ]; then
        : # тот же наш сертификат — владение сохраняем
    else
        config_set cert_owned_by_godns "no"
    fi
    log_success "$(tf certs_chosen "$domain" "$src_txt")"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ШАГ 2 — АПСТРИМЫ (с реальным замером задержки)
# ═══════════════════════════════════════════════════════════════════════
wizard_upstreams() {
    _wiz_header wiz_ups_title wiz_ups_title_solo

    local region preselect
    region=$(prov_geo_hint) || region="eu"
    preselect=$(prov_default_set "$region") || preselect=""
    log_dim "$(tf prov_region_guess "$region")"

    # Замер запускаем СРАЗУ, не спрашивая: без цифр список бесполезен, а
    # вопрос «мерить ли» оператор всё равно всегда отвечает «да».
    # Это не ping: ICMP идёт другим путём, другим портом, и многие
    # endpoint'ы его режут. Меряем настоящий DoT — рукопожатие плюс запрос
    # на живом соединении.
    log_info "$(t prov_measuring)"
    bench_note
    local results=""
    results=$(bench_run_all) || results=""
    [ -z "$results" ] && log_warning "$(t prov_measure_failed)"
    # Сводка перед развёртыванием покажет те же цифры, не гоняя замер заново.
    GODNS_BENCH_RESULTS="$results"

    declare -A SEL=()
    local id saved=""
    saved=$(config_get upstream_ids "") || saved=""
    [ -n "$saved" ] && preselect="${saved//,/ }"
    for id in $preselect; do SEL["$id"]=1; done

    local ids=() split=0 rc=0
    while true; do
        ids=()
        while IFS= read -r id; do [ -n "$id" ] && ids+=("$id"); done < <(prov_menu_ids)
        split=$(prov_menu_split) || split=0
        # Третья группа — свои апстримы. Заголовок печатается на позиции, с
        # которой они начинаются; нет своих — позиция равна длине списка, и
        # заголовок не печатается вовсе.
        PROV_SPLIT_CUSTOM=$(prov_menu_split_custom) || PROV_SPLIT_CUSTOM=999999

        rc=0
        _ups_select ids SEL "$split" "$results" || rc=$?
        case "$rc" in
            0) break ;;
            2)  # «+»: добавить свой здесь же — и в список, уже отмеченным.
                # Без «включить в набор?»: набор выбирается прямо сейчас.
                CUSTOM_UPSTREAM_ADDED_ID=""
                custom_upstream_add --no-enable || true
                if [ -n "$CUSTOM_UPSTREAM_ADDED_ID" ]; then
                    SEL["$CUSTOM_UPSTREAM_ADDED_ID"]=1
                fi
                continue ;;
            *) return 1 ;;
        esac
    done

    local chosen=""
    for id in "${ids[@]}"; do
        [ -n "${SEL[$id]:-}" ] && chosen="${chosen}${chosen:+,}${id}"
    done
    if [ -z "$chosen" ]; then
        log_error "$(t prov_none_selected)"
        return 1
    fi


    # ГРАБЛИ: движок ждёт КАНОНИЧЕСКУЮ запись `id|proto|host|port|sni|path`,
    # а не список идентификаторов. Раньше сюда клался «cloudflare,google,…»,
    # dnsdist_upstreams_parse не находил протокола и отбрасывал ВСЁ, после
    # чего служба поднималась без единого апстрима и не слушала ни один порт.
    # Расхождение форматов не ловится ни проверкой графа вызовов, ни bash -n —
    # только живым запуском.
    # Фильтрующий апстрим молча отдаёт NXDOMAIN на домены клиентов туннеля,
    # и со стороны это выглядит как сломанный туннель, а не как фильтр.
    # Сказать об этом надо ДО записи, пока выбор ещё можно передумать.
    for id in ${chosen//,/ }; do prov_warn_if_filtered "$id" || true; done

    local skipped=""
    skipped=$(engine_upstreams_store "$chosen") || {
        log_error "$(t prov_none_usable)"
        return 1
    }
    [ -n "$skipped" ] && log_warning "$(tf prov_skipped "$skipped")"
    log_success "$(tf prov_selected "$chosen")"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# СВОЙ АПСТРИМ: ДОБАВИТЬ / УДАЛИТЬ
# ═══════════════════════════════════════════════════════════════════════
# Вписал адрес, выбрал протокол, добавил. Всё остальное — чтобы человек не
# добавил мёртвое: имя разрешается в адрес здесь же, кандидат ПРОБУЕТСЯ до
# записи, у открытого :53 честно названа цена. Проверка сертификата у
# DoT/DoH всегда включена. Вызывается через reconfigure: если апстрим
# попал в рабочий набор, конфигурация применяется; если нет — «ничего не
# изменилось», службу не трогаем.
CUSTOM_UPSTREAM_ADDED_ID=""
custom_upstream_add() {
    # --no-enable: из мастера, где набор выбирается прямо сейчас — вопрос
    # «включить в рабочий набор?» там лишний, id отдаём переменной.
    local no_enable="no"
    [ "${1:-}" = "--no-enable" ] && no_enable="yes"
    CUSTOM_UPSTREAM_ADDED_ID=""
    print_header "$(t ups_custom_add_title)"
    echo -e "  ${DIM}$(t ups_custom_intro)${NC}"
    echo ""
    echo -e "  ${CYAN}1)${NC} $(t ups_custom_proto_dot)"
    echo -e "  ${CYAN}2)${NC} $(t ups_custom_proto_doh)"
    echo -e "  ${CYAN}3)${NC} $(t ups_custom_proto_plain)"
    echo -ne "  $(t ups_custom_proto_ask) " >&2
    local proto=""
    while true; do
        godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 0; }
        case "$GODNS_REPLY" in
            1|dot|DoT)   proto="dot";   break ;;
            2|doh|DoH)   proto="doh";   break ;;
            3|plain|udp) proto="plain"; break ;;
            0|"")        log_info "$(t startup_cancelled)"; return 0 ;;
            *) log_warning "$(t invalid_choice)"; echo -ne "  $(t ups_custom_proto_ask) " >&2 ;;
        esac
    done

    # ── адрес ────────────────────────────────────────────────────────────
    local ask="" raw="" host="" port="" path="" sni="" ip=""
    case "$proto" in
        dot)   ask=$(t ups_custom_addr_dot) ;;
        doh)   ask=$(t ups_custom_addr_doh) ;;
        plain) ask=$(t ups_custom_addr_plain) ;;
    esac
    echo -ne "  ${ask}: " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 0; }
    raw=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    [ -n "$raw" ] || { log_info "$(t startup_cancelled)"; return 0; }
    raw="${raw#https://}"; raw="${raw#http://}"
    if [ "$proto" = "doh" ]; then
        case "$raw" in */*) path="/${raw#*/}"; raw="${raw%%/*}" ;; esac
    fi
    # [v6]:port · host:port · host
    case "$raw" in
        \[*\]:*) host="${raw#[}"; host="${host%%]*}"; port="${raw##*:}" ;;
        \[*\])   host="${raw#[}"; host="${host%]}" ;;
        *:*:*)   host="$raw" ;;                       # голый IPv6
        *:*)     host="${raw%%:*}"; port="${raw##*:}" ;;
        *)       host="$raw" ;;
    esac
    if [ -z "$host" ] || [[ "$host" =~ [^A-Za-z0-9.:_-] ]]; then
        log_error "$(t ups_custom_bad_url)"
        return 1
    fi

    # ── порт ─────────────────────────────────────────────────────────────
    local def_port=""
    case "$proto" in dot) def_port=853 ;; doh) def_port=443 ;; *) def_port=53 ;; esac
    if [ -z "$port" ]; then
        echo -ne "  $(t ups_custom_port_ask) ${DIM}[${def_port}]${NC} " >&2
        godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 0; }
        port=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
        [ -n "$port" ] || port="$def_port"
    fi
    if ! valid_port "$port"; then
        log_error "$(tf prov_custom_bad_port "$port")"
        return 1
    fi

    # ── имя → адрес ──────────────────────────────────────────────────────
    if valid_ip "$host"; then
        ip="$host"
        [ "$proto" = "plain" ] || sni="$host"
    else
        if ! valid_domain "$host"; then
            log_error "$(t ups_custom_bad_url)"
            return 1
        fi
        log_info "$(tf ups_custom_resolving "$host")"
        local addrs=""
        addrs=$(godns_resolve_host "$host") || addrs=""
        if [ -z "$addrs" ]; then
            log_error "$(tf ups_custom_resolve_failed "$host")"
            return 1
        fi
        ip="${addrs%%$'\n'*}"
        log_dim "$(tf ups_custom_resolved "$host" "$(printf '%s' "$addrs" | tr '\n' ' ')")"
        sni="$host"
    fi
    # Для TLS с IP вместо имени сертификат проверить нельзя — сервер обязан
    # иметь имя. IP в SNI dnsdist примет, но валидация не пройдёт.
    if [ "$proto" != "plain" ] && valid_ip "$sni"; then
        log_error "$(tf prov_custom_bad_sni "$sni")"
        return 1
    fi

    # ── открытый :53 — цена названа до записи ───────────────────────────
    if [ "$proto" = "plain" ]; then
        if godns_ip_is_private "$ip"; then
            log_dim "$(t ups_custom_plain_private)"
        else
            log_warning "$(t ups_custom_plain_public)"
            if ! confirm "$(t ups_custom_plain_confirm)" n; then
                log_info "$(t startup_cancelled)"
                return 0
            fi
        fi
    fi

    # ── живая проба до записи ────────────────────────────────────────────
    local line="" url="" lat="" probe_ok="yes"
    case "$proto" in
        doh)
            url="https://${sni}"; [ "$port" = "443" ] || url="${url}:${port}"
            url="${url}${path:-/dns-query}"
            line="probe|doh|${sni}||${url}|${ip}" ;;
        dot)   line="probe|dot|${sni}|${port}||${ip}" ;;
        plain) line="probe|plain|${ip}|${port}||${ip}" ;;
    esac
    log_info "$(t ups_custom_probing)"
    lat=$(bench_probe_line "$line") || probe_ok="no"
    lat="${lat#"${lat%%[![:space:]]*}"}"
    if [ "$probe_ok" = "yes" ]; then
        log_success "$(tf ups_custom_probe_result "$lat")"
    else
        log_warning "$(tf ups_custom_probe_failed "${lat:-?}")"
        if ! confirm "$(t ups_custom_probe_failed_ask)" n; then
            log_info "$(t startup_cancelled)"
            return 0
        fi
    fi

    # ── имя и запись ─────────────────────────────────────────────────────
    local name="" id=""
    echo -ne "  $(t ups_custom_name_ask) ${DIM}[${sni:-$ip}]${NC} " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 0; }
    name="$GODNS_REPLY"
    [ -n "$name" ] || name="${sni:-$ip}"
    # Напрямую, не через `$( )`: в подоболочке таблица перечиталась бы
    # только там, а здесь осталась бы старой (см. prov_custom_add).
    prov_custom_add "$proto" "$ip" "$port" "$sni" "$path" "$name" >/dev/null || return 1
    id="$PROV_CUSTOM_LAST_ID"
    [ -n "$id" ] || return 1
    CUSTOM_UPSTREAM_ADDED_ID="$id"
    log_success "$(tf ups_custom_added "$(prov_name "$id")")"
    [ "$no_enable" = "yes" ] && return 0

    # ── в рабочий набор? ────────────────────────────────────────────────
    if confirm "$(t ups_custom_enable_ask)" y; then
        local cur="" skipped=""
        cur=$(config_get upstream_ids "") || cur=""
        skipped=$(engine_upstreams_store "${cur}${cur:+,}${id}") || {
            log_error "$(t prov_none_usable)"
            return 1
        }
        [ -n "$skipped" ] && log_warning "$(tf prov_skipped "$skipped")"
        return 0
    fi
    log_dim "$(t ups_custom_enable_hint)"
    return 0
}

custom_upstream_remove() {
    print_header "$(t ups_custom_remove_title)"
    local ids=() id="" n=0
    while IFS= read -r id; do [ -n "$id" ] && ids+=("$id"); done < <(prov_custom_list)
    if [ "${#ids[@]}" -eq 0 ]; then
        log_info "$(t ups_custom_none)"
        return 0
    fi
    for id in "${ids[@]}"; do
        n=$((n + 1))
        prov_render_row "$id" "$n" "no" ""
        echo -e "           ${DIM}$(prov_bootstrap_ips "$id" all):$(prov_field "$id" dot_port)${NC}"
    done
    echo -e "  ${CYAN}0)${NC} $(t back)"
    echo -ne "  $(t ups_custom_which) ▸ " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 0; }
    case "$GODNS_REPLY" in
        ''|0) log_info "$(t startup_cancelled)"; return 0 ;;
        *[!0-9]*) log_warning "$(t invalid_choice)"; return 0 ;;
    esac
    local i=$((GODNS_REPLY - 1))
    if [ "$i" -lt 0 ] || [ "$i" -ge "${#ids[@]}" ]; then
        log_warning "$(t invalid_choice)"; return 0
    fi
    id="${ids[$i]}"

    # Единственный апстрим в наборе снимать нельзя — резолвер останется
    # без единого сервера. Проверяем ДО записи, чтобы отказ ничего не
    # оставил полусделанным.
    local cur="" rest="" x=""
    cur=$(config_get upstream_ids "") || cur=""
    for x in ${cur//,/ }; do [ "$x" = "$id" ] || rest="${rest}${rest:+,}${x}"; done
    if [ -n "$cur" ] && [ -z "$rest" ]; then
        log_error "$(t ups_custom_last_one)"
        return 1
    fi
    if ! confirm "$(tf ups_custom_remove_ask "$(prov_name "$id")")" n; then
        log_info "$(t startup_cancelled)"
        return 0
    fi
    local shown=""
    shown=$(prov_name "$id") || shown="$id"
    prov_custom_remove "$id" || return 1
    if [ "$rest" != "$cur" ]; then
        engine_upstreams_store "$rest" >/dev/null || {
            log_error "$(t prov_none_usable)"
            return 1
        }
    fi
    log_success "$(tf ups_custom_removed "$shown")"
    return 0
}

# ── Список с галочками: стрелки + пробел ────────────────────────────────
# Оператор просил именно так: пробел ставит галочку, Enter продолжает.
#
# Клавиши читаем посимвольно через `read -rsn1`. Стрелка приходит тремя
# байтами (ESC [ A), поэтому после ESC дочитываем хвост с коротким
# таймаутом — без него одиночное нажатие Esc повисло бы в ожидании.
#
# Если стандартный ввод не терминал (запуск по SSH одной командой, из
# скрипта, из cron), посимвольный ввод невозможен — там остаётся ввод
# номеров. Молча ломаться в этом случае нельзя.
# ЗАМЕЧАНИЕ: `local -n` (nameref) требует bash 4.3+. Общий страж проекта
# требует 4.0+, но Ubuntu 22.04 несёт bash 5.1, а 24.04 — 5.2, так что на
# целевых системах это безопасно.
_ups_select() {
    local -n _ids="$1"
    local -n _sel="$2"
    local split="$3" results="$4"
    local cur=0 prev=0 total="${#_ids[@]}" key rest id i n

    if [ ! -t 0 ]; then
        # ГРАБЛИ: передавать «_ids» нельзя — это имя НАШЕЙ ссылки, и внутри
        # получится ссылка на саму себя (bash: circular name reference), а
        # массив приедет пустым. `${!_ids}` даёт имя ИСХОДНОЙ переменной.
        _ups_select_numeric "${!_ids}" "${!_sel}" "$split" "$results"
        return $?
    fi

    # ── Строки готовим ОДИН раз ─────────────────────────────────────────
    # prov_render_row внутри дёргает prov_name, prov_filter_text, _prov_pad —
    # это около шести подпроцессов на строку. На девятнадцати строках выходит
    # за сотню подпроцессов на КАЖДОЕ нажатие клавиши: список заметно
    # «перезагружается». Собираем оба варианта каждой строки заранее, дальше
    # перерисовка — чистый printf.
    local -a row_on=() row_off=() lat=()
    for ((i = 0; i < total; i++)); do
        id="${_ids[$i]}"
        lat[i]=""
        [ -n "$results" ] && { lat[i]=$(bench_fmt_latency "$results" "$id") || lat[i]=""; }
        row_on[i]=$(prov_render_row "$id" "" "yes" "${lat[$i]}")
        row_off[i]=$(prov_render_row "$id" "" "no"  "${lat[$i]}")
    done

    # ── Перерисовка: от начала экрана, без арифметики ───────────────────
    # ГРАБЛИ: здесь дважды была попытка считать номер строки каждого пункта
    # и прыгать к нему через \033[NA. Оба раза расчёт врал на единицу, и
    # перерисовка затирала соседнюю строку — с экрана пропадал заголовок
    # группы, а пункты задваивались. Арифметика по строкам хрупка: любая
    # правка раскладки (лишний echo, перенос длинной строки) её ломает, и
    # ломает молча.
    #
    # Надёжнее не считать вовсе: ставим курсор в начало экрана (\033[H) и
    # печатаем блок заново. Строки уже собраны заранее, поэтому это чистый
    # printf без единого подпроцесса — мерцания нет, потому что нет clear:
    # экран не гасится, а переписывается поверх. Каждая строка гасит свой
    # хвост через \033[K, иначе от длинной строки остался бы обрывок.
    local rows=""
    rows=$( { tput lines; } 2>/dev/null ) || rows=""
    case "$rows" in ''|*[!0-9]*) rows="${LINES:-24}" ;; esac
    local need=$((total + 10))
    local home="yes"
    [ "$rows" -lt "$need" ] && home="no"

    _ups_paint_all() {
        if [ "$home" = "yes" ]; then
            printf '\033[H'
        else
            clear 2>/dev/null || true
        fi
        printf '\033[K\n'
        printf '  %b%s%b\033[K\n' "${BOLD}${WHITE}" "$(t prov_menu_title)" "$NC"
        printf '  %b%s%b\033[K\n' "$DIM" "${_GODNS_RULE55}" "$NC"
        printf '  %b%s%b\033[K\n' "$DIM" "$(t prov_group_unfiltered)" "$NC"
        local k
        for ((k = 0; k < total; k++)); do
            if [ "$k" -eq "$split" ]; then
                printf '\033[K\n'
                printf '  %b%s%b\033[K\n' "$DIM" "$(t prov_group_filtered)" "$NC"
            fi
            if [ "$k" -eq "${PROV_SPLIT_CUSTOM:-999999}" ]; then
                printf '\033[K\n'
                printf '  %b%s%b\033[K\n' "$DIM" "$(t prov_group_custom)" "$NC"
            fi
            if [ "$k" -eq "$cur" ]; then printf '%b▸%b' "$CYAN" "$NC"; else printf ' '; fi
            if [ -n "${_sel[${_ids[$k]}]:-}" ]; then
                printf '%b\033[K\n' "${row_on[$k]}"
            else
                printf '%b\033[K\n' "${row_off[$k]}"
            fi
        done
        printf '\033[K\n'
        printf '  %b%s%b\033[K\n' "$DIM" "$(t prov_legend_warn)" "$NC"
        printf '  %b%s%b\033[K\n' "$DIM" "$(t prov_help_keys)" "$NC"
        local c=0 x
        for x in "${_ids[@]}"; do [ -n "${_sel[$x]:-}" ] && c=$((c + 1)); done
        printf '  %b%s%b\033[K' "$BOLD" "$(tf prov_chosen_count "$c")" "$NC"
        # Дочистить экран НИЖЕ списка. Мы рисуем от \033[H поверх прежнего
        # содержимого, и без этого под списком оставались хвосты прошлого
        # экрана («Файл: …», «Осталось дней: …»), а первая строка после
        # выхода из списка печаталась ПОВЕРХ старой строки, склеиваясь с её
        # хвостом: «1) Кто быстрее определён как «eu»…».
        printf '\033[J'
    }

    _ups_paint_all
    while true; do
        IFS= read -rsn1 key || { echo ""; return 1; }
        if [ "$key" = $'\e' ]; then
            read -rsn2 -t 0.05 rest || rest=""
            key="${key}${rest}"
        fi

        case "$key" in
            $'\e[A'|k|K)  cur=$(( (cur - 1 + total) % total )) ;;
            $'\e[B'|j|J)  cur=$(( (cur + 1) % total )) ;;
            " ")
                id="${_ids[$cur]}"
                if [ -n "${_sel[$id]:-}" ]; then unset "_sel[$id]"; else _sel["$id"]=1; fi
                ;;
            "")
                n=0
                for id in "${_ids[@]}"; do [ -n "${_sel[$id]:-}" ] && n=$((n + 1)); done
                if [ "$n" -gt 0 ]; then echo ""; echo ""; return 0; fi
                continue
                ;;
            a|A) for id in "${_ids[@]}"; do _sel["$id"]=1; done ;;
            n|N) for id in "${_ids[@]}"; do unset "_sel[$id]"; done ;;
            d|D) for id in "${_ids[@]}"; do unset "_sel[$id]"; done
                 for id in $(prov_default_set); do _sel["$id"]=1; done ;;
            i|I|"ш"|"Ш")
                # Карточка была написана и переведена, но дотянуться до неё
                # было нечем: адрес, bootstrap-IP и политику логирования
                # оператор нигде не видел.
                clear 2>/dev/null || true
                prov_render_detail "${_ids[$cur]}"
                echo ""
                echo -ne "  $(t press_enter_return) " >&2
                read -rsn1 _ || true
                ;;
            q|Q) echo ""; return 1 ;;
            # «+» — добавить свой апстрим прямо отсюда. Код 2: вызывающий
            # откроет экран добавления и вернётся в список с новой записью
            # уже отмеченной. Иначе человек, у которого свой резолвер и есть
            # главный, обязан был бы сначала выбрать чужой и идти менять.
            +|=) echo ""; echo ""; return 2 ;;
            *) continue ;;
        esac

        _ups_paint_all
    done
}

# Запасной ввод номерами — когда stdin не терминал.
_ups_select_numeric() {
    local -n _ids="$1"
    local -n _sel="$2"
    local split="$3" results="$4"
    local input tok i id n mark lat cnt

    while true; do
        echo ""
        print_header "$(t prov_menu_title)"
        echo -e "  ${DIM}$(t prov_group_unfiltered)${NC}"
        n=0
        for id in "${_ids[@]}"; do
            n=$((n + 1))
            [ "$n" -eq $((split + 1)) ] && { echo ""; echo -e "  ${DIM}$(t prov_group_filtered)${NC}"; }
            [ "$n" -eq $(( ${PROV_SPLIT_CUSTOM:-999999} + 1 )) ] && { echo ""; echo -e "  ${DIM}$(t prov_group_custom)${NC}"; }
            lat=""
            [ -n "$results" ] && { lat=$(bench_fmt_latency "$results" "$id") || lat=""; }
            mark="no"; [ -n "${_sel[$id]:-}" ] && mark="yes"
            prov_render_row "$id" "$n" "$mark" "$lat"
        done
        cnt=0
        for id in "${_ids[@]}"; do [ -n "${_sel[$id]:-}" ] && cnt=$((cnt + 1)); done
        echo ""
        echo -e "  ${DIM}$(t prov_legend_warn)${NC}"
        echo -e "  ${DIM}$(t prov_help)${NC}"
        echo -ne "  ${DIM}$(tf prov_chosen_count "$cnt")${NC}  ▸ " >&2
        read -r input || return 1
        if [ -z "$input" ]; then
            [ "$cnt" -gt 0 ] && return 0
            log_warning "$(t prov_none_selected)"
            continue
        fi
        case "$input" in
            a|A) for id in "${_ids[@]}"; do _sel["$id"]=1; done; continue ;;
            n|N) for id in "${_ids[@]}"; do unset "_sel[$id]"; done; continue ;;
            d|D) for id in "${_ids[@]}"; do unset "_sel[$id]"; done
                 for id in $(prov_default_set "$(prov_geo_hint)"); do _sel["$id"]=1; done; continue ;;
            +)   return 2 ;;
        esac
        for tok in ${input//,/ }; do
            case "$tok" in ''|*[!0-9]*) continue ;; esac
            i=$((tok - 1))
            [ "$i" -lt 0 ] && continue
            [ "$i" -ge "${#_ids[@]}" ] && continue
            id="${_ids[$i]}"
            if [ -n "${_sel[$id]:-}" ]; then unset "_sel[$id]"; else _sel["$id"]=1; fi
        done
    done
}

# ═══════════════════════════════════════════════════════════════════════
# ШАГ 3 — ПОЛИТИКА
# ═══════════════════════════════════════════════════════════════════════
wizard_policy() {
    _wiz_header wiz_policy_title wiz_policy_title_solo
    echo -e "  ${CYAN}1)${NC} $(t policy_fastest)"
    echo -e "     ${DIM}$(t policy_fastest_hint)${NC}"
    echo -e "  ${CYAN}2)${NC} $(t policy_roundrobin)"
    echo -e "     ${DIM}$(t policy_roundrobin_hint)${NC}"
    echo ""
    local choice=""
    while true; do
        echo -ne "  ▸ " >&2
        read -r choice || { echo ""; return 1; }
        case "$choice" in
            1) config_set policy "fastest";    log_success "$(t policy_fastest)";    return 0 ;;
            2) config_set policy "roundrobin"; log_success "$(t policy_roundrobin)"; return 0 ;;
            *) log_warning "$(t invalid_choice)" ;;
        esac
    done
}

# ═══════════════════════════════════════════════════════════════════════
# ЛИМИТ ЗАПРОСОВ НА КЛИЕНТА
# ═══════════════════════════════════════════════════════════════════════
# Один адрес — не всегда один человек: роутер (OpenWrt с Forkop/Podkop,
# Keenetic) приносит DNS всей квартиры, а туннель — всех своих клиентов
# разом. Поэтому лимит поштучный (лишнее отбрасывается в ту же секунду), а
# не бан, и его можно поднять или снять здесь. 0 — без лимита. Значение
# читается через движок, а не из config.json напрямую: умолчание и
# прижатие живут в одном месте — там, где значение уезжает в конфиг.
wizard_ratelimit() {
    print_header "$(t rl_title)"
    local cur
    cur=$(engine_ratelimit_qps) || cur="200"
    echo -e "  ${DIM}$(t rl_hint_1)${NC}"
    echo -e "  ${DIM}$(t rl_hint_2)${NC}"
    echo -e "  ${DIM}$(t rl_hint_3)${NC}"
    echo ""
    local ans=""
    while true; do
        echo -ne "  $(t rl_prompt) ${DIM}[${cur}]${NC} " >&2
        # Ctrl-D — отмена; Enter — оставить как есть.
        godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
        ans="$GODNS_REPLY"
        [ -z "$ans" ] && ans="$cur"
        case "$ans" in
            ''|*[!0-9]*) log_warning "$(t rl_invalid)"; continue ;;
        esac
        # Длина — до арифметики (двадцать знаков ломают -gt), 10# снимает
        # ведущие нули: «08» иначе доезжало до рендера и валило $((08 * 2)).
        if [ "${#ans}" -gt 6 ]; then log_warning "$(t rl_invalid)"; continue; fi
        ans=$((10#$ans))
        if [ "$ans" -gt 100000 ]; then log_warning "$(t rl_invalid)"; continue; fi
        break
    done
    if [ "$ans" = "$cur" ]; then
        log_dim "$(t rl_unchanged)"
        return 0
    fi
    config_set ratelimit_qps "$ans" || return 1
    if [ "$ans" = "0" ]; then
        log_success "$(t rl_set_off)"
    else
        log_success "$(tf rl_set "$ans")"
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ШАГ 4 — ПОРТЫ И СЕКРЕТНЫЙ ПУТЬ
# ═══════════════════════════════════════════════════════════════════════
# У обоих соседей :443 занят: goVLESS pro отдаёт его xray, goTelegram pro —
# nginx-диспетчеру ssl_preread. Поэтому свой порт здесь не прихоть, а
# единственный рабочий вариант.
wizard_ports() {
    _wiz_header wiz_ports_title wiz_ports_title_solo

    # ГРАБЛИ: умолчанием предлагался «первый свободный» порт, а не текущий.
    # Оператор заходил посмотреть, жал Enter дважды — и подписывался на
    # переезд резолвера на другой порт, отключая всех клиентов. Текущее
    # значение всегда важнее свободного.
    local doh_default dot_default raw_bip="" bip="" bip6="" chk_target="" v6_443_busy="no" nb="" doh_port="" dot_port=""
    local dot_now="n" dot_want="no" suggested="" path="" why="" prev_doh="" prev_dot=""
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    bip=$(godns_bind_ip) || bip=""
    bip6=$(godns_bind_ip6) || bip6=""
    case "$bip" in none|NONE|off|OFF) bip=""; raw_bip="none" ;; esac
    case "$bip6" in none|NONE|off|OFF|all|ALL|'*'|'::') bip6="" ;; esac
    if valid_ip6 "$bip6" && port_in_use_on_ip 443 "$bip6" && ! _port_is_ours "$(port_owner_on_ip 443 "$bip6")"; then
        v6_443_busy="yes"
    fi
    doh_default=$(config_get doh_port "") || doh_default=""
    dot_default=$(config_get dot_port "") || dot_default=""
    if [ -z "$doh_default" ]; then
        if [ "$raw_bip" = "none" ] && valid_ip6 "$bip6"; then
            if [ "$v6_443_busy" = "no" ]; then
                doh_default="443"
            else
                doh_default=$(first_free_port_on_ip "$bip6" 4443 8453 9444 5443 7444) \
                    || doh_default="4443"
            fi
        elif [ -n "$bip" ]; then
            if { ! port_in_use_on_ip 443 "$bip" || _port_is_ours "$(port_owner_on_ip 443 "$bip")"; } \
               && [ "$v6_443_busy" = "no" ]; then
                doh_default="443"
            else
                doh_default=$(first_free_port_on_ip "$bip" 4443 8453 9444 5443 7444) \
                    || doh_default="4443"
            fi
        elif godns_neighbour_present >/dev/null 2>&1; then
            doh_default=$(godns_first_free_port 4443 8453 9444 5443 7444) \
                || doh_default="4443"
        else
            doh_default=$(first_free_port 443 8443 4443 8453 9443) || doh_default="8443"
        fi
    fi
    if [ -z "$dot_default" ]; then
        dot_default="853"
        chk_target="${bip:-0.0.0.0}"
        [ "$raw_bip" = "none" ] && chk_target="$bip6"
        if port_in_use_on_ip 853 "$chk_target"; then
            dot_default=$(first_free_port_on_ip "$chk_target" 8853 9853 1853) || dot_default="8853"
        fi
    fi

    chk_target="${bip:-0.0.0.0}"
    [ "$raw_bip" = "none" ] && chk_target="$bip6"
    if port_in_use_on_ip 443 "$chk_target"; then
        if ! _port_is_ours "$(port_owner_on_ip 443 "$chk_target")"; then
            _port_warn_if_busy 443 "$(t ports_443_note)"
        fi
    else
        nb=$(godns_neighbour_present) || nb=""
        if [ -n "$nb" ] && [ -z "$bip" ] && [ "$raw_bip" != "none" ]; then
            log_warning "$(tf ports_443_neighbour "$nb")"
            log_dim "$(t ports_443_neighbour_why)"
        elif [ -n "$bip" ] || { [ "$raw_bip" = "none" ] && [ -n "$chk_target" ]; }; then
            log_success "$(tf ports_443_dedicated_ip "$chk_target")"
        else
            log_success "$(t ports_443_free)"
            log_dim "$(t ports_443_future)"
        fi
    fi

    doh_port=$(_ask_port "$(t ports_ask_doh)" "$doh_default") || return 1

    # Честно и СРАЗУ, а не когда человек уже раздал адрес клиентам.
    # Нестандартный порт DoH закрывает целые классы устройств:
    #   • iPhone/iPad/Mac — системный профиль Apple игнорирует порт в
    #     ServerURL и всегда идёт на 443 (профиль ставится и молча не
    #     работает). Остаётся DoT — и только если он включён на 853;
    #   • часть прошивок роутеров ходит по DoH только на 443;
    #   • гостевые и корпоративные сети часто выпускают наружу лишь 80/443.
    # Это не запрет: у нестандартного порта своя причина (сосед на 443).
    # Но узнать цену человек обязан здесь, а не через неделю жалоб.
    if [ "$doh_port" != "443" ]; then
        echo ""
        log_warning "$(tf ports_nonstd_warn "$doh_port")"
        log_dim "$(t ports_nonstd_apple)"
        log_dim "$(t ports_nonstd_routers)"
        log_dim "$(t ports_nonstd_nets)"
        if port_in_use 443 && ! _port_is_ours "$(port_owner 443)"; then
            log_dim "$(tf ports_nonstd_why_busy "$(port_owner 443)")"
        else
            log_dim "$(t ports_nonstd_hint_free)"
        fi
        echo ""
    fi
    # DoT спрашиваем ОТДЕЛЬНО и по умолчанию отвечаем «нет».
    #
    # У DoT нет секретного пути — протокол его не предусматривает. Значит
    # включённый DoT открыт любому, кто знает домен, а домен виден в
    # сертификате. Проверено на стенде: посторонний клиент нашёл резолвер и
    # начал им пользоваться в первые минуты после установки.
    #
    # Держать его стоит ровно ради Android: «Частный DNS» в настройках
    # системы умеет ТОЛЬКО DoT, только по имени хоста, только порт 853.
    # Для всего остального DoH и удобнее, и безопаснее.
    echo ""
    echo -e "  ${DIM}$(t ports_dot_why)${NC}"
    echo -e "  ${DIM}$(t ports_dot_android)${NC}"
    echo ""
    [ "$(config_get dot_enabled "no")" = "yes" ] && dot_now="y"
    dot_want="no"
    if confirm "$(t ports_dot_ask)" "$dot_now"; then
        dot_want="yes"
        dot_port=$(_ask_port "$(t ports_ask_dot)" "$dot_default") || return 1
        if [ "$doh_port" = "$dot_port" ]; then
            log_error "$(t ports_same)"
            return 1
        fi
    else
        dot_port="$dot_default"
        log_dim "$(t ports_dot_off)"
    fi

    suggested=$(config_get doh_path "") || suggested=""
    [ -z "$suggested" ] && suggested=$(random_path 12)
    echo ""
    echo -ne "  $(tf ports_ask_path "$suggested") " >&2
    godns_read_line || { echo "" >&2; return 1; }
    path="$GODNS_REPLY"
    [ -z "$path" ] && path="$suggested"
    path="${path#/}"
    why=$(godns_doh_path_ok "$path") || {
        case "$why" in
            short) log_warning "$(tf ports_path_short "$GODNS_DOH_PATH_MIN")" ;;
            long)  log_warning "$(tf ports_path_long  "$GODNS_DOH_PATH_MAX")" ;;
            *)     log_warning "$(t ports_path_bad)" ;;
        esac
        path="$suggested"
    }

    prev_doh=$(config_get doh_port "") || prev_doh=""
    prev_dot=$(config_get dot_port "") || prev_dot=""
    [ -n "$prev_doh" ] && [ "$prev_doh" != "$doh_port" ] && config_set doh_port_prev "$prev_doh"
    [ -n "$prev_dot" ] && [ "$prev_dot" != "$dot_port" ] && config_set dot_port_prev "$prev_dot"

    config_set dot_enabled "$dot_want"
    config_set doh_port "$doh_port"
    config_set dot_port "$dot_port"
    config_set doh_path "${path#/}"
    log_success "$(tf ports_set "$doh_port" "$dot_port" "$path")"
    return 0
}

# Порт держит наша же служба?
_port_is_ours() {
    local owner="${1:-}" svc
    [ -n "$owner" ] || return 1
    svc=$(engine_name 2>/dev/null) || svc=""
    case "$owner" in
        *dnsdist*) return 0 ;;
        *"${svc}"*) [ -n "$svc" ] && return 0 ;;
    esac
    return 1
}

_port_warn_if_busy() {
    local p="$1" note="${2:-}"
    if port_in_use "$p"; then
        local who; who=$(port_owner "$p") || who=""
        log_dim "$(tf ports_busy "$p" "${who:-$(t ports_unknown_owner)}")"
        [ -n "$note" ] && log_dim "$note"
    fi
    return 0
}

_ask_port() {
    local prompt="$1" default="$2" ans=""
    while true; do
        echo -ne "  ${prompt} ${DIM}[${default}]${NC} " >&2
        # Ctrl-D — отмена, а не «согласен с умолчанием»: иначе жест выхода
        # проводил мастер до конца и перезапускал службу. Enter (пустая
        # строка при коде 0) по-прежнему берёт текущее значение.
        godns_read_line || { echo "" >&2; return 1; }
        ans="$GODNS_REPLY"
        [ -z "$ans" ] && ans="$default"
        if ! valid_port "$ans"; then
            log_warning "$(t ports_invalid)"
            continue
        fi
        if port_in_use "$ans"; then
            local who; who=$(port_owner "$ans") || who=""
            # Свой же работающий dnsdist занятым не считаем — иначе смена
            # настроек на живой службе каждый раз требует подтверждения
            # «занять порт», который и так наш.
            if ! _port_is_ours "$who"; then
                log_warning "$(tf ports_busy "$ans" "${who:-$(t ports_unknown_owner)}")"
                confirm "$(t ports_use_anyway)" n || continue
            fi
        fi
        printf '%s' "$ans"
        return 0
    done
}

# ═══════════════════════════════════════════════════════════════════════
# OPTIONAL STEP — ZERO-MITM SNI PROXY (:443)
# ═══════════════════════════════════════════════════════════════════════
wizard_sni() {
    local cur_def="n" raw_sni_cfg="" csv="" id="" n_sel=0 warp_def="n"
    if ! declare -F sni_check_eligible >/dev/null 2>&1 \
       || ! sni_check_eligible >/dev/null 2>&1; then
        return 0
    fi

    print_header "$(t sni_wiz_title)"
    echo -e "  ${DIM}$(t sni_wiz_desc_1)${NC}"
    echo -e "  ${DIM}$(t sni_wiz_desc_2)${NC}"
    echo ""

    raw_sni_cfg=$(config_get sni_proxy_enabled "") || raw_sni_cfg=""
    if [ -z "$raw_sni_cfg" ] || [ "$raw_sni_cfg" = "yes" ]; then
        cur_def="y"
    else
        cur_def="n"
    fi
    if ! confirm "$(t sni_wiz_ask)" "$cur_def"; then
        config_set sni_proxy_enabled "no" || return 1
        log_dim "$(t sni_wiz_disabled)"
        return 0
    fi

    config_set sni_proxy_enabled "yes" || return 1
    if confirm "$(t sni_wiz_presets_ask)" y; then
        if declare -F sni_presets_set >/dev/null 2>&1; then
            sni_presets_set "gemini,openai,claude,dev_ai" || return 1
        fi
        csv="gemini,openai,claude,dev_ai"
    else
        _cli_sni_pick_presets || return 1
        csv="${_SNI_PICKED_PRESETS:-}"
    fi
    n_sel=0
    for id in ${csv//,/ }; do
        [ -n "$id" ] && n_sel=$((n_sel + 1))
    done
    log_success "$(tf sni_wiz_presets_saved "$n_sel")"

    if declare -F warp_oneclick_setup >/dev/null 2>&1; then
        echo ""
        if { declare -F _warp_is_gowarp_managed >/dev/null 2>&1 && _warp_is_gowarp_managed; } \
           || command -v warp-cli >/dev/null 2>&1; then
            echo -e "  ${CYAN}$(t warp_wiz_detected)${NC}"
            warp_def="y"
        else
            echo -e "  ${DIM}$(t warp_wiz_offer)${NC}"
            warp_def="n"
        fi
        if confirm "$(t warp_wiz_ask)" "$warp_def"; then
            config_set sni_warp_wizard_want "yes" || return 1
        else
            config_set sni_warp_wizard_want "no" || return 1
        fi
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ШАГ 5 — РАЗВЁРТЫВАНИЕ
# ═══════════════════════════════════════════════════════════════════════
wizard_deploy() {
    print_header "$(t wiz_deploy_title)"

    wait_for_cloud_init
    ensure_packages curl openssl ca-certificates || return 1

    engine_install || return 1

    # Сертификат: dnsdist с 1.5.0 не работает от root и не прочитает privkey
    # certbot'а. Группа ssl-cert — штатный для дистрибутива способ, и certbot
    # сохраняет владельца-группу при перевыпуске.
    local domain; domain=$(config_get domain "") || domain=""
    # ГРАБЛИ: certs_grant_read_access трёхзначна. rc=2 значит «права выданы,
    # но проверить нечем» (нет runuser) — это НЕ отказ. Раньше здесь ловился
    # любой ненулевой код, и установка вставала на пятом шаге с диагнозом
    # «Служба не смогла прочитать приватный ключ», которого никто не
    # устанавливал. В reconfigure разбор уже был правильный — переносим.
    local _grc=0
    certs_grant_read_access "$domain" "$(engine_service_user)" || _grc=$?
    if [ "$_grc" -eq 1 ]; then
        log_error "$(t deploy_cert_access_failed)"
        return 1
    fi
    [ "$_grc" -eq 2 ] && log_warning "$(t deploy_cert_access_unproven)"

    # Initialize personal users and filter lists stores before rendering dnsdist.conf.
    users_ensure_init >/dev/null 2>&1 || true
    filters_ensure_init >/dev/null 2>&1 || true

    # Бюджет логов — ДО engine_apply, а не после. Порядок обязателен:
    # drop-in юнита уводит вывод службы в /var/log/godns/dnsdist.log через
    # StandardOutput=append:, и systemd открывает этот файл сам. Если каталога
    # ещё нет, юнит не стартует вовсе — то есть цена перепутанного порядка
    # здесь не «нет логов», а «нет резолвера».
    godns_logs_apply_all || log_warning "$(t logs_deploy_failed)"

    # engine_apply сам рендерит во временный файл, проверяет его
    # `dnsdist --check-config` и только потом ставит на место. Отдельный
    # вызов engine_render_config здесь был лишним и вдобавок обходил бы эту
    # защиту — а поскольку реализация требует путь к файлу, он ещё и всегда
    # возвращал 1, из-за чего развёртывание падало, ни разу не дойдя до apply.
    #
    # Optional Zero-MITM SNI proxy handling:
    # - When godns-sni is NOT active yet, deploy direct :443 dnsdist first
    #   (never bind dnsdist to 127.0.0.1:<int_port> before godns-sni is up).
    # - If sni_apply fails, explicitly roll back via sni_disable (or
    #   sni_proxy_enabled="no" + engine_apply) so external :443 dnsdist stands.
    local want_sni="no" sni_was_running="no"
    want_sni=$(config_get sni_proxy_enabled "no") || want_sni="no"
    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null; then
        sni_was_running="yes"
    fi

    if [ "$want_sni" = "yes" ] && declare -F sni_apply >/dev/null 2>&1; then
        if [ "$sni_was_running" != "yes" ]; then
            config_set sni_proxy_enabled "no" 2>/dev/null || true
            engine_apply || return 1
            config_set sni_proxy_enabled "yes" 2>/dev/null || true
        fi
        if ! sni_apply; then
            if declare -F sni_disable >/dev/null 2>&1; then
                sni_disable >/dev/null 2>&1 || true
            else
                config_set sni_proxy_enabled "no" 2>/dev/null || true
                engine_apply >/dev/null 2>&1 || true
            fi
            config_set sni_warp_wizard_want "no" 2>/dev/null || true
            log_warning "$(t sni_deploy_warn)"
        elif [ "$(config_get sni_warp_wizard_want "no")" = "yes" ] \
             && declare -F warp_oneclick_setup >/dev/null 2>&1; then
            warp_oneclick_setup "" "yes" >/dev/null 2>&1 \
                || log_warning "$(t warp_deploy_warn)"
            config_set sni_warp_wizard_want "no" 2>/dev/null || true
        fi
    else
        if [ "$sni_was_running" = "yes" ] && declare -F sni_disable >/dev/null 2>&1; then
            sni_disable >/dev/null 2>&1 || return 1
        else
            engine_apply || return 1
        fi
    fi

    # Счётчик запросов: минутный таймер срезов — та же обвязка вокруг
    # службы, что и бюджет логов, но ставится ПОСЛЕ engine_apply: первый
    # срез (точка отсчёта окон) снимается сразу, и с уже работающего
    # движка, — панель раньше перестаёт показывать прочерки.
    godns_stats_install || log_warning "$(t stats_deploy_failed)"

    # Реакция на перевыпуск подбирается по месту хранения сертификата:
    # certbot-линия → deploy-hook, любой другой путь → .path-юнит systemd.
    certs_setup_renewal_reaction "$domain" "$(config_get cert_path "")" \
        || log_warning "$(t deploy_hook_failed)"
    firewall_open_ports || true

    if engine_is_running; then
        godns_mark_applied
        log_success "$(t deploy_ok)"
        return 0
    fi
    log_error "$(t deploy_failed)"
    engine_status || true
    return 1
}

# Тонкая обёртка над общей godns_fw_apply_ports (lib/common.sh): SSH,
# панель и бот зовут одну и ту же логику. Имя оставлено — на него завязаны
# вызовы в wizard_deploy и reconfigure.
firewall_open_ports() { godns_fw_apply_ports; }


# ufw «Status: active» переведён gettext'ом — читаем конфиг, не вывод.

# ═══════════════════════════════════════════════════════════════════════
# МАСТЕР ЦЕЛИКОМ
# ═══════════════════════════════════════════════════════════════════════
wizard_full() {
    _wizard_snapshot_config
    GODNS_IN_WIZARD="yes"
    print_header "$(t wiz_title)"
    echo -e "  ${DIM}$(t wiz_intro)${NC}"
    echo ""

    wizard_bind_ip   || { GODNS_IN_WIZARD="no"; log_warning "$(t wiz_aborted)"; _wizard_restore_config; return 1; }
    wizard_cert      || { GODNS_IN_WIZARD="no"; log_warning "$(t wiz_aborted)"; _wizard_restore_config; return 1; }
    wizard_upstreams || { GODNS_IN_WIZARD="no"; log_warning "$(t wiz_aborted)"; _wizard_restore_config; return 1; }
    wizard_policy    || { GODNS_IN_WIZARD="no"; log_warning "$(t wiz_aborted)"; _wizard_restore_config; return 1; }
    wizard_ports     || { GODNS_IN_WIZARD="no"; log_warning "$(t wiz_aborted)"; _wizard_restore_config; return 1; }
    wizard_sni       || { GODNS_IN_WIZARD="no"; log_warning "$(t wiz_aborted)"; _wizard_restore_config; return 1; }

    echo ""
    print_header "$(t wiz_summary_title)"
    show_plan
    echo ""
    confirm "$(t wiz_confirm)" y || {
        GODNS_IN_WIZARD="no"
        log_info "$(t startup_cancelled)"
        _wizard_restore_config
        return 1
    }

    wizard_deploy || { GODNS_IN_WIZARD="no"; return 1; }
    GODNS_IN_WIZARD="no"

    if declare -F webui_install >/dev/null 2>&1; then
        echo ""
        WEBUI_PASSWORD_JUST_ISSUED="no"
        run_action cli_webui_autodeploy
        if [ "${WEBUI_PASSWORD_JUST_ISSUED:-no}" = "yes" ]; then
            WEBUI_PASSWORD_JUST_ISSUED="no"
            echo ""
            echo -ne "  $(t webui_pwd_save_enter) "
            read -r || true
        fi
    fi

    echo ""
    run_action selftest_quick
    echo ""
    run_action submenu_connect
    GODNS_SUBMENU_BACK="no"
    # Отдельным БЛОКОМ в конце мастера: это тот момент, когда человек
    # закончил настройку и сейчас закроет терминал. Строкой в общем потоке
    # она тонет между выводом самопроверки и подсказками клиентам.
    echo ""
    echo -e "  ${DIM}${_GODNS_RULE55}${NC}"
    echo -e "  ${BOLD}$(t wiz_menu_label)${NC}  ${CYAN}${BOLD}godns${NC}"
    echo -e "  ${DIM}$(t wiz_menu_note)${NC}"
    echo -e "  ${DIM}${_GODNS_RULE55}${NC}"
    return 0
}

# Сводка перед развёртыванием.
#
# ГРАБЛИ: отступы здесь были забиты пробелами вручную под длину русских
# подписей — пять подписей давали пять разных колонок, а в английском всё
# разъезжалось ещё сильнее. Выравнивание одно на продукт: _dash_row.
#
# И вторая: апстримы печатались значением ключа `upstreams`, то есть сырыми
# каноническими записями «cloudflare|dot|1.1.1.1|853|one.one.one.one|;…».
# Оператор должен увидеть то же, что выбирал в списке: имя, фильтрацию и
# задержку.
show_plan() {
    local d="" raw_bip="" raw_bip6="" bip="" bip6="" bip_txt="" ids="" n=0 id=""
    local sni_p_csv="" sni_p_n=0
    d=$(config_get domain "") || d=""
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    bip=$(godns_bind_ip) || bip=""
    bip6=$(godns_bind_ip6) || bip6=""
    case "$bip" in none|NONE|off|OFF) bip=""; raw_bip="none" ;; esac
    case "$bip6" in none|NONE|off|OFF) bip6=""; raw_bip6="none" ;; all|ALL|'*'|'::') bip6="" ;; esac
    if [ "$raw_bip" = "none" ]; then
        bip_txt="${WHITE}$(tf dash_bind_v6_only "${bip6:-::}")${NC}"
    elif [ -n "$bip" ] && [ -n "$bip6" ]; then
        bip_txt="${WHITE}${bip}${NC} ${DIM}+ ${bip6}${NC}"
    elif [ -n "$bip" ]; then
        bip_txt="${WHITE}${bip}${NC}"
    elif [ -n "$bip6" ]; then
        bip_txt="${WHITE}${bip6}${NC}"
    elif [ "$raw_bip6" = "none" ]; then
        bip_txt="${DIM}$(t dash_bind_v4_only)${NC}"
    else
        bip_txt="${DIM}$(t dash_bind_all)${NC}"
    fi
    _dash_row "$(t plan_bind_ip):"   "$bip_txt"
    _dash_row "$(t plan_domain):"    "${WHITE}${d}${NC}"
    _dash_row "$(t plan_cert):"      "${DIM}$(config_get cert_path "")${NC}"
    _dash_row "$(t plan_doh):"       "${WHITE}$(godns_doh_url)${NC}"
    if [ "$(config_get dot_enabled no)" = "yes" ]; then
        _dash_row "$(t plan_dot):" "${WHITE}${d}:$(config_get dot_port "")${NC}"
    else
        _dash_row "$(t plan_dot):" "${RED}$(t dash_dot_off)${NC}"
    fi
    if [ "$(config_get sni_proxy_enabled no)" = "yes" ]; then
        if declare -F sni_presets_get >/dev/null 2>&1; then
            sni_p_csv=$(sni_presets_get 2>/dev/null) || sni_p_csv=""
        else
            sni_p_csv="gemini,openai,claude,dev_ai"
        fi
        sni_p_n=0
        for id in ${sni_p_csv//,/ }; do
            [ -n "$id" ] && sni_p_n=$((sni_p_n + 1))
        done
        _dash_row "$(t plan_sni):" "${GREEN}$(tf plan_sni_on "$sni_p_n")${NC}"
    else
        _dash_row "$(t plan_sni):" "${DIM}$(t plan_sni_off)${NC}"
    fi
    _dash_row "$(t plan_policy):"    "${WHITE}$(t "policy_$(config_get policy fastest)")${NC}"

    ids=$(config_get upstream_ids "") || ids=""
    if [ -z "$ids" ]; then
        _dash_row "$(t plan_upstreams):" "${DIM}—${NC}"
    else
        n=0
        for id in ${ids//,/ }; do n=$((n + 1)); done
        _dash_row "$(t plan_upstreams):" "${WHITE}${n}${NC}"
        for id in ${ids//,/ }; do
            _plan_upstream_row "$id"
        done
    fi
    echo -e "  ${DIM}$(t plan_encrypted_only)${NC}"
}

# Одна строка апстрима в сводке: имя, фильтрация, задержка из последнего
# замера. Замер переиспользуем, а не гоняем заново: он только что прошёл
# на шаге выбора, и повторять 13 секунд ожидания перед подтверждением —
# худшее, что можно сделать с человеком, который уже всё выбрал.
_plan_upstream_row() {
    local id="$1" name filt lat=""
    name=$(prov_name "$id" 2>/dev/null) || name="$id"
    filt=$(prov_filter_text "$id" 2>/dev/null) || filt=""
    if [ -n "${GODNS_BENCH_RESULTS:-}" ] && [ -f "${GODNS_BENCH_RESULTS}" ]; then
        lat=$(bench_fmt_latency "$GODNS_BENCH_RESULTS" "$id" 2>/dev/null) || lat=""
    fi
    # Колонки те же, что в списке выбора (prov_render_row): оператор
    # сверяет сводку со списком, из которого только что выбирал.
    printf '    %b%s%b%b%s%b%b%s%b\n' \
        "$WHITE" "$(_prov_pad "$name" 26)" "$NC" \
        "$DIM"   "$(_prov_pad "$filt" 19)" "$NC" \
        "$DIM"   "$lat" "$NC"
    return 0
}


# ═══════════════════════════════════════════════════════════════════════
# МЕНЮ
# ═══════════════════════════════════════════════════════════════════════
# ── Счётчик запросов в главном меню ─────────────────────────────────────
# Две строки статистики стоят ПОСЛЕДНИМИ перед приглашением. Пока оператор
# молчит, они обновляются НА МЕСТЕ раз в 10 секунд — без перерисовки
# экрана: ожидание ввода и таймер обновления — это ОДИН `read -t 10`.
#
# ГРАБЛИ (дважды наступали в перерисовке списка апстримов): прыжок курсора
# не вычисляется по содержимому экрана — курсор ставится в ИЗВЕСТНУЮ
# точку. Здесь она известна по построению: строки статистики — ровно две
# и ровно над строкой приглашения, значит смещение всегда «вверх на 2».
# Если строка могла бы перенестись (терминал уже 80 колонок) или это не
# TTY — обновление на месте выключается совсем (GODNS_MENU_STATS_ROWS=0),
# и меню ведёт себя как раньше: обычный read без таймаута.
GODNS_MENU_STATS_ROWS=0
GODNS_MENU_STATS_L1=""
GODNS_MENU_STATS_L2=""

_menu_stats_fetch() {
    GODNS_MENU_STATS_L1=""
    GODNS_MENU_STATS_L2=""
    local out=""
    out=$(godns_stats_line 2>/dev/null) || return 1
    [ -n "$out" ] || return 1
    GODNS_MENU_STATS_L1="${out%%$'\n'*}"
    GODNS_MENU_STATS_L2="${out#*$'\n'}"
    return 0
}

_menu_stats_paint() {
    GODNS_MENU_STATS_ROWS=0
    # Нет файла срезов (goDNS ещё не развёрнут) — нет и блока: прочерки
    # на пустой машине были бы шумом, а не информацией.
    _menu_stats_fetch || return 0
    printf '%b\n%b\n' "$GODNS_MENU_STATS_L1" "$GODNS_MENU_STATS_L2"
    if [ ! -t 0 ] || [ ! -t 1 ]; then return 0; fi
    local cols=0
    cols=$(tput cols 2>/dev/null) || cols=0
    case "$cols" in ''|*[!0-9]*) cols=0 ;; esac
    if [ "$cols" -ge 80 ]; then GODNS_MENU_STATS_ROWS=2; fi
    return 0
}

_menu_stats_repaint() {
    [ "${GODNS_MENU_STATS_ROWS:-0}" -eq 2 ] || return 0
    _menu_stats_fetch || return 0
    # \r — в нулевую колонку строки приглашения; вверх ровно на 2; каждую
    # строку стереть целиком (\033[2K) и напечатать заново; два \n
    # возвращают курсор на строку приглашения, последний \033[2K стирает
    # старое приглашение — read напечатает его заново.
    printf '\r\033[2A\033[2K%b\n\033[2K%b\n\r\033[2K' \
        "$GODNS_MENU_STATS_L1" "$GODNS_MENU_STATS_L2"
    return 0
}

# Прощание — в одной функции. Мест выхода из меню три (пункт 0, Ctrl-D в
# приглашении и Ctrl-D на «нажмите Enter»), и подсказку пришлось бы
# дописывать в каждое: одно забыли бы наверняка.
#
# ЗАЧЕМ ОНА: установщик печатает «Команда: godns» и тут же делает exec в
# мастер — к концу установки строка уезжает на сотни строк вверх. Человек
# заканчивал настройку, выходил и не знал, чем открыть меню обратно.
_say_bye() {
    echo -e "  $(t bye)"
    # Оформление то же, что у «DoH URL:» в подсказках клиентам: жирная
    # подпись, значение голубым. Раньше вся строка была ${DIM} — самым
    # незаметным, что есть в продукте, — то есть ровно наоборот тому, чего
    # мы от неё хотим.
    echo -e "  ${BOLD}$(t menu_again_hint)${NC}  ${CYAN}${BOLD}godns${NC}"
}

main_menu() {
    while true; do
        show_dashboard
        # Мастер — только пока настраивать нечего. На настроенной машине он
        # ничего не даёт (всё то же есть в разделах), а строку занимает
        # навсегда и стоит первым, оттесняя то, ради чего сюда заходят.
        # ГРАБЛИ: мастер печатался как «1)» И следом безусловный блок тоже
        # начинался с «1)». На свежей машине оператор видел ДВА пункта с
        # номером один, а «Как подключиться» был недостижим никаким числом.
        # Мастер — это «0-й шаг»: он и стоит отдельно, под своим номером.
        local _connect_n=" 1"
        if ! godns_state_present; then
            echo -e "  ${CYAN} 1)${NC} $(t menu_wizard)"
            echo -e "  ${DIM}     $(t menu_wizard_hint)${NC}"
            echo ""
            _connect_n=" 6"
        fi
        echo -e "  ${CYAN}${_connect_n})${NC} $(t menu_connect)"
        echo -e "  ${CYAN} 2)${NC} $(t menu_observe)"
        echo -e "  ${CYAN} 3)${NC} $(t menu_dns)"
        echo -e "  ${CYAN} 4)${NC} $(t menu_godns)"
        echo -e "  ${CYAN} 5)${NC} $(t menu_remote)"
        echo -e "  ${CYAN} 0)${NC} $(t exit)"
        echo -e "  ${DIM}${_GODNS_RULE55}${NC}"
        _menu_stats_paint

        # Истёкший таймаут read возвращает код >128, а НЕДОБРАННЫЙ ввод
        # оставляет в переменной — копим его в pending и показываем в
        # приглашении, чтобы обновление статистики не съедало уже
        # набранное. EOF (Ctrl-D) — код 1: выходим, как и раньше.
        local choice="" pending="" _rrc=0
        while true; do
            choice=""; _rrc=0
            if [ "${GODNS_MENU_STATS_ROWS:-0}" -gt 0 ]; then
                read -rp "  $(t choose): ${pending}" -t 10 choice || _rrc=$?
            else
                read -rp "  $(t choose): ${pending}" choice || _rrc=$?
            fi
            if [ "$_rrc" -gt 128 ]; then
                pending="${pending}${choice}"
                _menu_stats_repaint
                continue
            fi
            if [ "$_rrc" -ne 0 ]; then echo ""; _say_bye; exit 0; fi
            choice="${pending}${choice}"
            break
        done
        GODNS_SUBMENU_BACK="no"
        case "$choice" in
            1)  # «1» — мастер, пока настраивать нечего; дальше это
                # подключение. Номера на экране совпадают: на свежей машине
                # подключение печатается как «6», и оно же принимается.
                if godns_state_present; then
                    run_action submenu_connect
                else
                    run_action wizard_entry
                fi
                ;;
            6) run_action submenu_connect ;;
            2) run_action submenu_observe ;;
            3) run_action submenu_dns ;;
            4) run_action submenu_godns ;;
            5) run_action submenu_remote ;;
            0) run_action _say_bye; exit 0 ;;
            *)
                log_warning "$(t invalid_choice)"
                sleep 1
                continue
                ;;
        esac
        # Раздел вышел по «0) Назад» — читать нечего, пауза лишняя.
        if [ "$GODNS_SUBMENU_BACK" = "yes" ]; then continue; fi
        echo -ne "  $(t press_enter_return) "
        # `|| …`: main_menu — единственный цикл ВНЕ run_action, здесь errexit
        # жив, и голый read на Ctrl-D убивал бы скрипт с кодом 1 без слов.
        read -r || { echo ""; _say_bye; exit 0; }
    done
}

# ── Раздел 1: как подключиться ──────────────────────────────────────────
# Самое частое действие после установки — дать человеку адрес. Раньше оно
# лежало на третьем уровне (5→3), глубже, чем «удалить goDNS».
submenu_connect() {
    local dom="" cm="" ch="" host="" host_dot="" doh="" dot="" u_tot="0" u_act="0" choice=""
    while true; do
        _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
        print_header "$(t menu_connect)"
        dom=$(config_get domain "") || dom=""
        cm=$(config_get cert_mode "") || cm=""
        ch=$(config_get cert_host "") || ch=""
        host="$dom"
        if [ "$cm" = "ip" ] || [ -z "$host" ]; then
            host="${ch:-$dom}"
        fi
        if [ -z "$host" ]; then
            log_error "$(t test_no_domain)"
            echo -ne "  $(t press_enter_return) "; read -r; return
        fi
        host_dot="$host"
        case "$host_dot" in
            \[*\]) ;;
            *:*)   host_dot="[${host_dot}]" ;;
        esac
        doh=$(godns_doh_url) || doh=""
        echo -e "  ${BOLD}$(t test_snip_url)${NC}  ${CYAN}${doh}${NC}"
        if [ "$(config_get dot_enabled "no")" = "yes" ]; then
            dot="${host_dot}:$(config_get dot_port 853)"
            echo -e "  ${BOLD}$(t test_snip_dot)${NC}  ${CYAN}${dot}${NC}"
        else
            echo -e "  ${BOLD}$(t test_snip_dot)${NC}  ${DIM}$(t test_snip_dot_off)${NC}"
        fi
        print_rule
        echo -e "  ${DIM}── $(t cn_grp_general) ──${NC}"
        echo -e "  ${CYAN} 1)${NC} $(t test_snip_sec_qr)"
        echo -e "  ${CYAN} 2)${NC} $(t test_snip_sec_profile)"
        echo -e "  ${CYAN} 3)${NC} $(t test_snip_sec_routers)"
        echo -e "  ${CYAN} 4)${NC} $(t test_snip_sec_os)"
        echo -e "  ${CYAN} 5)${NC} $(t test_snip_sec_browsers)"
        echo -e "  ${CYAN} 6)${NC} $(t test_snip_sec_all)"
        u_tot=$(users_count 2>/dev/null) || u_tot="0"
        u_act=$(users_active_count 2>/dev/null) || u_act="0"
        case "$u_tot" in ''|*[!0-9]*) u_tot="0" ;; esac
        case "$u_act" in ''|*[!0-9]*) u_act="0" ;; esac
        echo -e "  ${DIM}── $(t cn_grp_users) ──  [$(tf users_m_badge "$u_act" "$u_tot")]${NC}"
        echo -e "  ${CYAN} 7)${NC} $(t users_m_list)"
        echo -e "  ${CYAN} 8)${NC} $(t users_m_add)"
        echo -e "  ${CYAN} 9)${NC} $(t users_m_toggle)"
        echo -e "  ${CYAN}10)${NC} $(t users_m_fmode)"
        echo -e "  ${CYAN}11)${NC} $(t users_m_rotate)"
        echo -e "  ${CYAN}12)${NC} $(t users_m_remove)"
        echo -e "  ${CYAN}13)${NC} $(t users_m_sni)"
        print_rule
        echo -e "  ${CYAN}14)${NC} $(t cn_m_local_vpn)"
        echo -e "  ${CYAN} 0)${NC} $(t back)"
        echo ""
        read -rp "  ▸ " choice || { echo ""; _back; return; }
        GODNS_SUBMENU_BACK="no"
        case "$choice" in
            1) run_action selftest_snip_phone_qr ;;
            2) run_action selftest_snip_apple_profile ;;
            3) run_action selftest_snip_routers ;;
            4) run_action selftest_snip_os ;;
            5) run_action selftest_snip_browsers ;;
            6) run_action selftest_snip_all ;;
            7) run_action cli_users_list ;;
            8) run_action cli_users_add_flow ;;
            9) run_action reconfigure cli_users_toggle ;;
            10) run_action reconfigure cli_users_filter_mode ;;
            11) run_action cli_users_rotate_flow ;;
            12) run_action reconfigure cli_users_remove ;;
            13) run_action reconfigure cli_users_sni_toggle ;;
            14) run_action cli_snip_local_vpn ;;
            0) _back; return ;;
            *) log_warning "$(t invalid_choice)"; sleep 1; continue ;;
        esac
        if [ "$GODNS_SUBMENU_BACK" = "yes" ]; then continue; fi
        echo -ne "  $(t press_enter_return) "
        read -r || { echo ""; _back; return 0; }
    done
}

# ── Раздел 2: наблюдение и отладка ──────────────────────────────────────
# Проверки, живое наблюдение и журналы — один инструментальный раздел.
# Журналы переехали сюда из «Службы»: их ищут при разборе, а не в настройках.
submenu_observe() {
    while true; do
        print_header "$(t menu_observe)"
        local qs=""
        case "$(engine_query_log_state 2>/dev/null)" in
            on)  qs="${GREEN}$(t qlog_state_on)${NC}" ;;
            off) qs="${DIM}$(t qlog_state_off)${NC}" ;;
            *)   qs="${DIM}$(t qlog_state_unknown)${NC}" ;;
        esac
        echo -e "  ${DIM}── $(t obs_grp_checks) ──${NC}"
        echo -e "  ${CYAN} 1)${NC} $(t test_quick)"
        echo -e "  ${CYAN} 2)${NC} $(t test_full)"
        echo -e "  ${CYAN} 3)${NC} $(t test_leak)"
        echo -e "  ${CYAN} 4)${NC} $(t test_external)"
        echo -e "  ${DIM}── $(t obs_grp_live) ──${NC}"
        echo -e "  ${CYAN} 5)${NC} $(t mon_item_live)"
        echo -e "  ${CYAN} 6)${NC} $(t mon_item_upstreams)"
        echo -e "  ${CYAN} 7)${NC} $(t mon_item_stats)"
        echo -e "  ${DIM}── $(t obs_grp_logs) ──${NC}"
        echo -e "  ${CYAN} 8)${NC} $(t mon_item_follow)"
        echo -e "  ${CYAN} 9)${NC} $(t logs_menu_report)"
        echo -e "  ${CYAN}10)${NC} $(t logs_menu_sweep)"
        echo -e "  ${CYAN}11)${NC} $(t logs_menu_rate)"
        echo -e "  ${CYAN}12)${NC} $(t mon_qlog_label)   ${DIM}[${NC}${qs}${DIM}]${NC}"
        echo -e "  ${CYAN} 0)${NC} $(t back)"
        echo ""
        local choice
        read -rp "  ▸ " choice || { echo ""; _back; return; }
        GODNS_SUBMENU_BACK="no"
        case "$choice" in
            1) run_action selftest_quick ;;
            2) run_action selftest_full ;;
            3) run_action selftest_leak_audit ;;
            4) run_action selftest_external_check ;;
            5) run_action engine_live_monitor ;;
            6) run_action engine_upstream_report ;;
            7) run_action godns_stats_screen ;;
            8) run_action engine_logs_follow ;;
            9) run_action godns_logs_report ;;
            10) run_action godns_logs_cleanup_now ;;
            11) run_action logs_rate_and_source ;;
            12) run_action toggle_query_log ;;
            0) _back; return ;;
            *) log_warning "$(t invalid_choice)"; sleep 1; continue ;;
        esac
        # Вложенный экран вышел по «0) Назад» — читать нечего.
        if [ "$GODNS_SUBMENU_BACK" = "yes" ]; then continue; fi
        echo -ne "  $(t press_enter_return) "
        read -r || { echo ""; _back; return 0; }
    done
}

# Один пункт вместо двух («включить» и «выключить» рядом читались как
# выбор из двух состояний, хотя это переключатель одного).
toggle_query_log() {
    if [ "$(engine_query_log_state 2>/dev/null)" = "on" ]; then
        engine_query_log_disable
    else
        engine_query_log_enable
    fi
}

# ── Раздел 3: настройки DNS ─────────────────────────────────────────────
submenu_dns() {
    local pol="" dot_state="" ncust=0 raw_bip_cur="" raw_bip6_cur="" bind_ip_cur="" bind_ip6_cur="" bind_lbl=""
    local fl_en="no" fl_cnt="0" fl_state="" fl_sched="" fl_sched_lbl="" fl_act="" fl_act_lbl="" rl_state="" choice=""
    local sni_en="no" sni_st="" sni_state="" sni_p_csv="" sni_p_n=0 sni_p_tok="" sni_presets_badge="" warp_badge=""
    while true; do
        _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
        print_header "$(t menu_dns)"
        pol=$(config_get policy "roundrobin") || pol="roundrobin"
        case "$pol" in
            roundrobin) pol=$(t policy_roundrobin) ;;
            *)          pol=$(t policy_fastest) ;;
        esac
        if [ "$(config_get dot_enabled "no")" = "yes" ]; then
            dot_state="${GREEN}$(t state_on)${NC} :$(config_get dot_port 853)"
        else
            dot_state="${RED}$(t dash_dot_off)${NC}"
        fi
        raw_bip_cur=$(config_get bind_ip "") || raw_bip_cur=""
        raw_bip6_cur=$(config_get bind_ip6 "") || raw_bip6_cur=""
        bind_ip_cur=$(godns_bind_ip) || bind_ip_cur=""
        bind_ip6_cur=$(godns_bind_ip6) || bind_ip6_cur=""
        case "$bind_ip_cur" in none|NONE|off|OFF) bind_ip_cur=""; raw_bip_cur="none" ;; esac
        case "$bind_ip6_cur" in none|NONE|off|OFF) bind_ip6_cur=""; raw_bip6_cur="none" ;; all|ALL|'*'|'::') bind_ip6_cur="" ;; esac
        if [ "$raw_bip_cur" = "none" ]; then
            bind_lbl="$(tf dash_bind_v6_only "${bind_ip6_cur:-::}")"
        elif [ -n "$bind_ip_cur" ] && [ -n "$bind_ip6_cur" ]; then
            bind_lbl="${bind_ip_cur} + ${bind_ip6_cur}"
        elif [ -n "$bind_ip_cur" ]; then
            bind_lbl="$bind_ip_cur"
        elif [ -n "$bind_ip6_cur" ]; then
            bind_lbl="$bind_ip6_cur"
        elif [ "$raw_bip6_cur" = "none" ]; then
            bind_lbl="0.0.0.0"
        else
            bind_lbl="$(t ports_bind_all_short)"
        fi
        fl_en=$(config_get filters_enabled "no") || fl_en="no"
        if [ "$fl_en" = "yes" ]; then
            fl_cnt=$(json_get "${GODNS_FILTERS_VAR:-${GODNS_STATS_DIR:-/var/lib/godns}/filters}/meta.json" "total_effective" "0" 2>/dev/null) || fl_cnt="0"
            fl_state="${GREEN}$(tf filters_c_state_on "$(fmt_thousands "${fl_cnt:-0}")")${NC}"
        else
            fl_state="${DIM}$(t filters_c_state_off)${NC}"
        fi
        fl_sched=$(config_get filters_schedule "off") || fl_sched="off"
        case "$fl_sched" in
            6h)  fl_sched_lbl=$(t fl_badge_sched_6h) ;;
            12h) fl_sched_lbl=$(t fl_badge_sched_12h) ;;
            24h) fl_sched_lbl=$(t fl_badge_sched_24h) ;;
            *)   fl_sched_lbl=$(t fl_badge_sched_off) ;;
        esac
        fl_act=$(config_get filters_action "nxdomain") || fl_act="nxdomain"
        case "$fl_act" in
            zero)    fl_act_lbl=$(t fl_badge_act_zero) ;;
            refused) fl_act_lbl=$(t fl_badge_act_refused) ;;
            *)       fl_act_lbl=$(t fl_badge_act_nxdomain) ;;
        esac

        echo -e "  ${DIM}── $(t dns_grp_upstreams) ──${NC}"
        echo -e "  ${CYAN} 1)${NC} $(t ups_reselect)"
        echo -e "  ${CYAN} 2)${NC} $(t ups_policy)   ${DIM}[${pol}]${NC}"
        echo -e "  ${CYAN} 3)${NC} $(t ups_measure)"
        ncust=$(prov_custom_count 2>/dev/null) || ncust=0
        echo -e "  ${CYAN} 4)${NC} $(t ups_custom_add)   ${DIM}[$(tf ups_custom_count "${ncust:-0}")]${NC}"
        echo -e "  ${CYAN} 5)${NC} $(t ups_custom_remove)"
        echo -e "  ${DIM}── $(t dns_grp_ports) ──${NC}"
        echo -e "  ${CYAN} 6)${NC} $(t ports_bind_menu)   ${DIM}[${bind_lbl}]${NC}"
        echo -e "  ${CYAN} 7)${NC} $(t ports_change)   ${DIM}[DoH $(config_get doh_port 443)]${NC}"
        echo -e "  ${CYAN} 8)${NC} $(t ports_newpath)"
        echo -e "  ${CYAN} 9)${NC} $(t ports_dot_toggle)   ${DIM}[${NC}${dot_state}${DIM}]${NC}"
        echo -e "  ${DIM}── $(t dns_grp_filters) ──${NC}"
        echo -e "  ${CYAN}10)${NC} $(t filters_m_toggle)   ${DIM}[${NC}${fl_state}${DIM}]${NC}"
        echo -e "  ${CYAN}11)${NC} $(t filters_m_presets)"
        echo -e "  ${CYAN}12)${NC} $(t filters_m_sources)"
        echo -e "  ${CYAN}13)${NC} $(t filters_m_custom)"
        echo -e "  ${CYAN}14)${NC} $(t filters_m_sync)   ${DIM}[${fl_sched_lbl}]${NC}"
        echo -e "  ${CYAN}15)${NC} $(t filters_m_action)   ${DIM}[${fl_act_lbl}]${NC}"
        echo -e "  ${CYAN}16)${NC} $(t filters_m_test)"
        echo -e "  ${DIM}── $(t dns_grp_cert) ──${NC}"
        echo -e "  ${CYAN}17)${NC} $(t cert_rescan)"
        echo -e "  ${CYAN}18)${NC} $(t cert_show)"
        echo -e "  ${CYAN}19)${NC} $(t cert_renew_hook)"
        echo -e "  ${CYAN}20)${NC} $(t certs_issue_new)"
        echo -e "  ${DIM}── $(t dns_grp_limit) ──${NC}"
        rl_state=$(engine_ratelimit_qps 2>/dev/null) || rl_state=""
        if [ "$rl_state" = "0" ]; then
            rl_state=$(t rl_state_off)
        elif [ -n "$rl_state" ]; then
            rl_state=$(tf rl_state_on "$rl_state")
        else
            rl_state="?"
        fi
        echo -e "  ${CYAN}21)${NC} $(t rl_menu)   ${DIM}[${rl_state}]${NC}"
        sni_en=$(config_get sni_proxy_enabled "no") || sni_en="no"
        if [ "$sni_en" = "yes" ]; then
            if declare -F sni_status >/dev/null 2>&1; then
                sni_st=$(sni_status 2>/dev/null) || sni_st="stopped"
            else
                sni_st="running"
            fi
            case "$sni_st" in
                running) sni_state="${GREEN}$(t sni_state_running)${NC}" ;;
                *)       sni_state="${YELLOW}$(t sni_state_stopped)${NC}" ;;
            esac
        else
            sni_state="${DIM}$(t sni_state_off)${NC}"
        fi
        sni_p_csv=""
        if declare -F sni_presets_get >/dev/null 2>&1; then
            sni_p_csv=$(sni_presets_get 2>/dev/null) || sni_p_csv=""
        fi
        sni_p_n=0
        for sni_p_tok in ${sni_p_csv//,/ }; do
            [ -n "$sni_p_tok" ] && sni_p_n=$((sni_p_n + 1))
        done
        if [ "$sni_p_n" -gt 0 ]; then
            sni_presets_badge="$(tf sni_presets_badge_n "$sni_p_n")"
        else
            sni_presets_badge="$(t sni_presets_badge_none)"
        fi
        if [ -x "${GODNS_GOWARP_BIN:-/usr/local/bin/gowarp}" ] \
           || [ -f "${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}" ]; then
            warp_badge="${GREEN}$(t warp_badge_gowarp)${NC}"
        elif command -v warp-cli >/dev/null 2>&1; then
            warp_badge="${CYAN}$(t warp_badge_installed)${NC}"
        else
            warp_badge="${DIM}$(t warp_badge_off)${NC}"
        fi
        echo -e "  ${DIM}── $(t dns_grp_sni) ──${NC}"
        echo -e "  ${CYAN}22)${NC} $(t sni_m_toggle)   ${DIM}[${NC}${sni_state}${DIM}]${NC}"
        echo -e "  ${CYAN}23)${NC} $(t sni_m_presets)   ${DIM}[${sni_presets_badge}]${NC}"
        echo -e "  ${CYAN}24)${NC} $(t sni_m_status)"
        echo -e "  ${CYAN}25)${NC} $(t warp_m_setup)   ${DIM}[${NC}${warp_badge}${DIM}]${NC}"
        echo -e "  ${CYAN} 0)${NC} $(t back)"
        echo ""
        read -rp "  ▸ " choice || { echo ""; _back; return; }
        GODNS_SUBMENU_BACK="no"
        case "$choice" in
            1) run_action reconfigure wizard_upstreams ;;
            2) run_action reconfigure wizard_policy ;;
            3) run_action measure_only ;;
            4) run_action reconfigure custom_upstream_add ;;
            5) run_action reconfigure custom_upstream_remove ;;
            6) run_action reconfigure wizard_bind_ip ;;
            7) run_action reconfigure wizard_ports ;;
            8) run_action cli_rotate_path_ask ;;
            9) run_action reconfigure toggle_dot ;;
            10) run_action reconfigure cli_filters_toggle ;;
            11) run_action reconfigure cli_filters_presets ;;
            12) run_action reconfigure cli_filters_sources ;;
            13) run_action reconfigure cli_filters_custom_rules ;;
            14) run_action cli_filters_sync_and_schedule ;;
            15) run_action reconfigure cli_filters_action ;;
            16) run_action cli_filters_test_domain ;;
            17) run_action reconfigure wizard_cert ;;
            18) run_action cert_show_current ;;
            19) run_action cert_reinstall_hook ;;
            20) run_action reconfigure certs_issue_interactive ;;
            21) run_action reconfigure wizard_ratelimit ;;
            22) run_action cli_sni_toggle ;;
            23) run_action cli_sni_presets ;;
            24) run_action cli_sni_status ;;
            25) run_action cli_sni_warp ;;
            0) _back; return ;;
            *) log_warning "$(t invalid_choice)"; sleep 1; continue ;;
        esac
        if [ "$GODNS_SUBMENU_BACK" = "yes" ]; then continue; fi
        echo -ne "  $(t press_enter_return) "
        read -r || { echo ""; _back; return 0; }
    done
}

# ── Раздел 4: настройки самого goDNS ────────────────────────────────────
submenu_godns() {
    while true; do
        _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
        print_header "$(t menu_godns)"
        local sched lang
        sched=$(config_get backup_schedule "off") || sched="off"
        sched=$(godns_backup_schedule_label "$sched") || sched="?"
        lang=$(detect_language) || lang="ru"
        echo -e "  ${DIM}── $(t gd_grp_service) ──${NC}"
        echo -e "  ${CYAN} 1)${NC} $(t svc_status)"
        echo -e "  ${CYAN} 2)${NC} $(t svc_restart)"
        echo -e "  ${CYAN} 3)${NC} $(t svc_reload_certs)"
        echo -e "  ${CYAN} 4)${NC} $(t svc_showconf)"
        echo -e "  ${DIM}── $(t gd_grp_backup) ──${NC}"
        echo -e "  ${CYAN} 5)${NC} $(t bk_m_create)"
        echo -e "  ${CYAN} 6)${NC} $(t bk_m_list)"
        echo -e "  ${CYAN} 7)${NC} $(t bk_m_restore)"
        echo -e "  ${CYAN} 8)${NC} $(t bk_m_prune)"
        echo -e "  ${CYAN} 9)${NC} $(t bk_m_schedule)   ${DIM}[${sched}]${NC}"
        echo -e "  ${DIM}── $(t gd_grp_program) ──${NC}"
        echo -e "  ${CYAN}10)${NC} $(t logs_menu_install)"
        echo -e "  ${CYAN}11)${NC} $(t menu_language)   ${DIM}[${lang}]${NC}"
        echo -e "  ${CYAN}12)${NC} $(t menu_about)"
        echo -e "  ${CYAN}13)${NC} $(t upd_menu_check)"
        echo -e "  ${CYAN}14)${NC} $(t gh_menu_settings)"
        print_rule
        echo -e "  ${CYAN}99)${NC} ${RED}$(t svc_uninstall)${NC}"
        echo -e "  ${CYAN} 0)${NC} $(t back)"
        echo ""
        local choice
        read -rp "  ▸ " choice || { echo ""; _back; return; }
        GODNS_SUBMENU_BACK="no"
        case "$choice" in
            1) run_action engine_status ;;
            2) run_action service_restart ;;
            3) run_action engine_reload_certs ;;
            4) run_action engine_show_config ;;
            5) run_action godns_backup_interactive ;;
            6) run_action godns_backup_list ;;
            7) run_action godns_backup_restore_interactive ;;
            8) run_action prune_backups_ask ;;
            9) run_action submenu_backup_schedule ;;
            10) run_action godns_logs_apply_all ;;
            11) run_action language_menu ;;
            12) run_action submenu_about ;;
            13) run_action cli_update_interactive ;;
            14) run_action cli_github_settings ;;
            99) run_action uninstall_godns ;;
            0) _back; return ;;
            *) log_warning "$(t invalid_choice)"; sleep 1; continue ;;
        esac
        # Вложенный экран вышел по «0) Назад» — читать нечего.
        if [ "$GODNS_SUBMENU_BACK" = "yes" ]; then continue; fi
        echo -ne "  $(t press_enter_return) "
        read -r || { echo ""; _back; return 0; }
    done
}


cert_show_current() {
    local c=""
    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
    c=$(config_get cert_path "") || c=""
    if [ -z "$c" ] || [ ! -f "$c" ]; then
        log_warning "$(t cert_none_configured)"
        return 0
    fi
    print_header "$(t cert_show)"
    # ГРАБЛИ: отступы тут были забиты пробелами вручную под длину русских
    # подписей — четыре подписи давали четыре разные колонки, а «Days left»
    # против «Осталось дней» разъезжало их ещё и по-английски. kv_row.
    kv_row "$(t plan_domain)" "${WHITE}$(config_get domain "")${NC}"     14
    kv_row "$(t cert_file)"   "${DIM}${c}${NC}"                          14
    kv_row "$(t cert_days)"   "${WHITE}$(certs_days_left "$c")${NC}"     14
    kv_row "$(t cert_san)"    "${DIM}$(certs_san_list "$c")${NC}"        14
    return 0
}

cert_reinstall_hook() {
    local d; d=$(config_get domain "") || d=""
    if [ -z "$d" ]; then log_warning "$(t cert_none_configured)"; return 0; fi
    # ГРАБЛИ: certs_setup_renewal_reaction уже печатает свой успех с
    # именем файла, и второе «Хук продления установлен.» подряд читалось
    # как «установлен дважды». Сообщение оставляем ОДНО — то, что называет
    # файл; здесь только честный отказ, если не получилось.
    certs_setup_renewal_reaction "$d" "$(config_get cert_path "")" \
        || log_warning "$(t deploy_hook_failed)"
    return 0
}


# Замер БЕЗ выбора. Экран рисуется теми же строками, что и настоящий выбор,
# и от этого читался как выбор: заголовок «Выбор апстримов», у всех строк
# пустые [ ] — включая три работающих, — и ничего нельзя нажать. Оператор
# читал это как «выбор слетел». Свой заголовок, галочки по ФАКТУ конфига,
# и прямо сказано, что здесь ничего не меняется.
measure_only() {
    local results
    log_info "$(t prov_measuring)"
    results=$(bench_run_all) || results=""
    if [ -z "$results" ]; then log_warning "$(t prov_measure_failed)"; return 0; fi
    print_header "$(t prov_measure_title)"
    local chosen=""
    chosen=$(config_get upstream_ids "") || chosen=""
    local n=0 id sel
    while IFS= read -r id; do
        [ -n "$id" ] || continue
        n=$((n + 1))
        sel="no"
        case ",${chosen}," in *",${id},"*) sel="yes" ;; esac
        prov_render_row "$id" "$n" "$sel" "$(bench_fmt_latency "$results" "$id")"
    done < <(prov_menu_ids)
    echo ""
    echo -e "  ${DIM}$(t prov_measure_readonly)${NC}"
    return 0
}

# Меняем настройку и, если служба уже развёрнута, перегенерируем конфиг.
# Меняем настройку и, если служба уже развёрнута, применяем.
#
# ГРАБЛИ: раньше функция ВСЕГДА возвращала 0, даже когда engine_apply падал.
# Настройка при этом уже записана в config.json. Получалось «сохранено, но
# не применено» без единого признака: панель рисует новые значения, служба
# работает по старым. Это корень почти всех расхождений между конфигом и
# реальностью.
reconfigure() {
    local step="$1" rc=0 sni_en="" sni_active_svc="no" apply_ok="no"
    shift || true
    # Отпечаток ДО шага. ГРАБЛИ: шаг возвращает 0 и когда что-то изменил,
    # и когда оператор отказался («Включить DoT? n» → «Отменено»), а
    # reconfigure применял конфигурацию в обоих случаях — перезапускал
    # службу и печатал «Изменения применены» под словом «Отменено».
    # Человек, зашедший посмотреть и передумавший, ронял соединения
    # клиентов на ровном месте.
    local fp_before=""
    fp_before=$(godns_config_fingerprint) || fp_before=""
    "$step" "$@" || return 1

    # Ничего не изменилось И прежнее уже применено — применять нечего.
    # Второе условие обязательно: при дрейфе (правка извне, оборванное
    # применение) пункт меню обязан оставаться способом всё вправить.
    local fp_after=""
    fp_after=$(godns_config_fingerprint) || fp_after=""
    if [ -n "$fp_before" ] && [ "$fp_before" = "$fp_after" ] \
       && ! godns_config_drifted; then
        log_dim "$(t reconf_nothing_changed)"
        return 0
    fi

    if ! engine_is_installed; then
        log_dim "$(t reconf_not_installed)"
        return 0
    fi

    # Домен мог смениться — права на ключ и хук продления привязаны к нему,
    # и без переоформления служба не прочитает новый сертификат, а продление
    # будет сторожить старую линию.
    local dom; dom=$(config_get domain "") || dom=""
    if [ -n "$dom" ]; then
        certs_grant_read_access "$dom" "$(engine_service_user)" || rc=$?
        if [ "$rc" -eq 1 ]; then
            log_error "$(t deploy_cert_access_failed)"
            log_warning "$(t reconf_saved_not_applied)"
            return 1
        fi
        certs_setup_renewal_reaction "$dom" "$(config_get cert_path "")" \
            || log_warning "$(t deploy_hook_failed)"
    fi

    sni_en=$(config_get sni_proxy_enabled "no" 2>/dev/null) || sni_en="no"
    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null; then
        sni_active_svc="yes"
    fi
    if { [ "$sni_en" = "yes" ] || [ "$sni_active_svc" = "yes" ]; } \
       && declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
        if sni_sync_after_reconfigure; then
            apply_ok="yes"
        fi
    elif engine_apply; then
        apply_ok="yes"
    fi
    if [ "$apply_ok" = "yes" ]; then
        firewall_open_ports || true
        godns_mark_applied
        webui_sync_after_reconfigure || true
        log_success "$(t reconf_applied)"
        return 0
    fi
    log_error "$(t reconf_apply_failed)"
    log_warning "$(t reconf_saved_not_applied)"
    return 1
}


# Включить или выключить DoT одним пунктом, не проходя весь шаг портов.
#
# DoT выключен по умолчанию не из осторожности, а по устройству протокола:
# секретного пути у него нет и быть не может, поэтому включённый он открыт
# любому, кто знает домен — а домен виден в сертификате.
toggle_dot() {
    local on; on=$(config_get dot_enabled "no")
    if [ "$on" = "yes" ]; then
        log_warning "$(tf ports_dot_now_on "$(config_get dot_port 853)")"
        # Умолчание «нет»: Enter на этом вопросе отключал ВСЕХ клиентов
        # Android разом. Разрушающий ответ не должен быть умолчанием.
        if confirm "$(t ports_dot_disable_ask)" n; then
            config_set dot_enabled "no"
            log_success "$(t ports_dot_off)"
            log_dim "$(t ports_dot_android_lost)"
            return 0
        fi
        log_info "$(t startup_cancelled)"
        return 0
    fi

    log_dim "$(t ports_dot_why)"
    log_dim "$(t ports_dot_android)"
    if ! confirm "$(t ports_dot_enable_ask)" n; then
        log_info "$(t startup_cancelled)"
        return 0
    fi

    # 853 не просто «по умолчанию»: Android ходит только туда и порт задать
    # не даёт. На другом порту DoT для Android бесполезен.
    local port; port=$(config_get dot_port "853")
    if [ "$port" != "853" ]; then
        log_warning "$(tf ports_dot_nonstd "$port")"
    fi
    if port_in_use "$port" && ! _port_is_ours "$(port_owner "$port")"; then
        log_error "$(tf ports_busy "$port" "$(port_owner "$port")")"
        return 1
    fi
    config_set dot_enabled "yes"
    config_set dot_port "$port"
    log_success "$(tf ports_dot_on "$port")"
    return 0
}

# ГРАБЛИ: раньше здесь стоял log_success, потом engine_apply || true, потом
# показ нового адреса клиентам. При провале применения оператор получал
# зелёную галку и рассылал URL, которого нет: dnsdist сверяет путь ТОЧНО и
# отдаёт 404 — DNS отваливался разом у всех. Сначала применяем.
rotate_path() {
    local p old
    old=$(config_get doh_path "") || old=""
    # Внутри действий меню errexit мёртв, поэтому коды проверяем сами.
    # Раньше обе строки шли без проверки: не записался config.json (нет
    # места) — engine_apply применял СТАРЫЙ путь, а log_success печатал
    # НОВЫЙ. Оператор рассылал клиентам адрес, которого нет. Зеркала в
    # боте и панели это уже проверяли, здесь — нет.
    p=$(random_path 12) || p=""
    if [ -z "$p" ]; then
        log_error "$(t ports_path_gen_failed)"
        return 1
    fi
    if ! config_set doh_path "${p#/}"; then
        log_error "$(t cfg_write_failed)"
        return 1
    fi

    if engine_is_installed; then
        if ! engine_apply; then
            config_set doh_path "$old"
            log_error "$(t reconf_apply_failed)"
            log_warning "$(t ports_newpath_rolled_back)"
            return 1
        fi
        # Без штампа панель после УСПЕШНОЙ смены пути показывала бы
        # «есть непринятые изменения»: отпечаток включает doh_path.
        godns_mark_applied
    fi
    log_success "$(tf ports_newpath_ok "$p")"
    run_action submenu_connect
    GODNS_SUBMENU_BACK="no"
    return 0
}

cli_rotate_path_ask() {
    if typed_confirm "$(t ports_newpath_word)" "$(t ports_newpath_warn)"; then
        rotate_path
        return $?
    fi
    log_info "$(t startup_cancelled)"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# PERSONAL USERS (/dns/<token>) — CLI MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════
_PICKED_UID=""
_PICKED_UNAME=""
_PICKED_UENABLED=""
_PICKED_UFMODE=""
_PICKED_UPATH=""
_PICKED_USLUG=""

_cli_users_fmode_label() {
    case "${1:-global}" in
        on)  t users_c_fm_on ;;
        off) t users_c_fm_off ;;
        *)   t users_c_fm_global ;;
    esac
    return 0
}

_cli_users_pick() {
    local utsv="" line="" rest="" uid="" uname="" uslug="" upath="" uen="" ufmode=""
    local idx=0 choice="" st_lbl="" fm_lbl=""
    local -a ids=() names=() slugs=() paths=() enableds=() fmodes=()

    _PICKED_UID=""
    _PICKED_UNAME=""
    _PICKED_UENABLED=""
    _PICKED_UFMODE=""
    _PICKED_UPATH=""
    _PICKED_USLUG=""

    utsv=$(users_list_tsv 2>/dev/null) || utsv=""
    if [ -z "$utsv" ]; then
        log_info "$(t users_c_none)"
        return 1
    fi

    while IFS= read -r line; do
        [ -n "$line" ] || continue
        uid="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        uname="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        uslug="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        upath="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        uen="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        ufmode="${rest%%$'\t'*}"
        ids+=("$uid")
        names+=("$uname")
        slugs+=("$uslug")
        paths+=("$upath")
        enableds+=("$uen")
        fmodes+=("$ufmode")
        idx=$((idx + 1))
        if [ "$uen" = "true" ]; then
            st_lbl="${GREEN}$(t users_c_state_on)${NC}"
        else
            st_lbl="${YELLOW}$(t users_c_state_paused)${NC}"
        fi
        fm_lbl=$(_cli_users_fmode_label "$ufmode")
        echo -e "  ${CYAN}${idx})${NC} $(pad_label "$uname" 22 trunc) [${st_lbl}] ${DIM}[${fm_lbl}]${NC}"
    done <<< "$utsv"

    echo ""
    echo -ne "  $(t users_c_pick_prompt) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    choice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$choice" in
        ''|0) log_info "$(t startup_cancelled)"; return 1 ;;
        *[!0-9]*) log_warning "$(t invalid_choice)"; return 1 ;;
    esac
    if [ "$choice" -lt 1 ] || [ "$choice" -gt "${#ids[@]}" ]; then
        log_warning "$(t invalid_choice)"
        return 1
    fi
    idx=$((choice - 1))
    _PICKED_UID="${ids[$idx]}"
    _PICKED_UNAME="${names[$idx]}"
    _PICKED_USLUG="${slugs[$idx]}"
    _PICKED_UPATH="${paths[$idx]}"
    _PICKED_UENABLED="${enableds[$idx]}"
    _PICKED_UFMODE="${fmodes[$idx]}"
    return 0
}

cli_users_show_card() {
    local uid="${1:-}" ujson="" parsed="" rest="" uname="" uslug="" upath=""
    local q1h="0" q24="0" qtot="0" b24="0" spark="" udoh="" udot="" dom=""
    local prof_out="" prof_rc=0

    [ -n "$uid" ] || return 1
    ujson=$(users_get_json "$uid" 2>/dev/null) || return 1
    parsed=$(GODNS_UJSON="$ujson" python3 - <<'UPY' 2>/dev/null
import json, os, sys
d = json.loads(os.environ.get("GODNS_UJSON", "{}"))
st = d.get("stats") or {}
vals = [
    str(d.get("name", "")).replace("\t", " "),
    str(d.get("slug", "")),
    str(d.get("path", "")),
    str(st.get("queries_1h", 0)),
    str(st.get("queries_24h", 0)),
    str(st.get("queries_total", 0)),
    str(st.get("blocked_24h", 0)),
    str(st.get("spark_24h", "")),
]
sys.stdout.write("\t".join(vals))
UPY
    ) || parsed=""

    uname="${parsed%%$'\t'*}"; rest="${parsed#*$'\t'}"
    uslug="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    upath="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    q1h="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    q24="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    qtot="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    b24="${rest%%$'\t'*}"; spark="${rest#*$'\t'}"

    udoh=$(users_doh_url "$uid" 2>/dev/null) || udoh=""
    if [ "$(config_get dot_enabled "no")" = "yes" ]; then
        udot=$(users_dot_host "$uid" 2>/dev/null) || udot=""
    fi
    dom=$(config_get domain "example.com") || dom="example.com"

    print_header "$(tf users_c_card_title "${uname:-$uid}")"
    kv_row "$(t users_c_card_doh)" "${CYAN}${BOLD}${udoh:-—}${NC}" 25
    if [ -n "$udot" ]; then
        kv_row "$(t users_c_card_dot)" "${CYAN}${BOLD}${udot}${NC}" 25
    else
        kv_row "$(t users_c_card_dot)" "${DIM}$(tf users_c_card_dot_none "${dom:-example.com}")${NC}" 25
    fi
    kv_row "$(t users_c_card_stats)" "${WHITE}${q1h} / ${q24} / ${qtot}${NC} ${DIM}($(tf users_c_card_blocked24 "${b24}")) ${spark}${NC}" 25

    if [ -n "$upath" ] && [ -n "$(config_get domain "")" ]; then
        prof_out=$(st_apple_profile_write "${GODNS_DIR}/godns-${uslug:-$uid}.mobileconfig" "$upath" "$uname") || prof_rc=$?
        if [ "$prof_rc" -eq 0 ] && [ -n "$prof_out" ]; then
            kv_row "$(t users_c_card_profile)" "${WHITE}${prof_out}${NC}" 25
        else
            kv_row "$(t users_c_card_profile)" "${DIM}$(t users_c_card_profile_na)${NC}" 25
        fi
    fi

    if [ -n "$udoh" ] && [ -t 0 ]; then
        echo ""
        if confirm "$(t users_c_card_qr_ask)" n; then
            if ! godns_qr_available; then
                godns_qr_ensure || true
            fi
            if godns_qr_available; then
                echo ""
                godns_qr_term "$udoh" | sed 's/^/    /'
            else
                log_warning "$(t qr_no_pkg)"
            fi
        fi
    fi
    return 0
}

cli_users_list() {
    local utsv="" stsv="" line="" rest="" uid="" uname="" uslug="" upath="" uen="" ufmode=""
    local idx=0 st_lbl="" fm_lbl="" q24="0" b24="0" udoh="" choice=""
    local sline="" skey="" srest="" sq24="" sb24=""
    local sni_active="no" sni_off_ids="" sni_badge=""
    local -a ids=()

    print_header "$(t users_c_list_title)"
    utsv=$(users_list_tsv 2>/dev/null) || utsv=""
    if [ -z "$utsv" ]; then
        log_info "$(t users_c_none)"
        return 0
    fi
    stsv=$(godns_user_stats_tsv 2>/dev/null) || stsv=""
    sni_active=$(config_get sni_proxy_enabled "no") || sni_active="no"
    if [ "$sni_active" = "yes" ] && declare -F users_sni_disabled_ids >/dev/null 2>&1; then
        sni_off_ids=$(users_sni_disabled_ids 2>/dev/null) || sni_off_ids=""
    fi

    echo -e "  ${DIM}#   $(pad_label "$(t users_c_col_name)" 20) $(pad_label "$(t users_c_col_state)" 10) $(pad_label "$(t users_c_col_filter)" 12) $(t users_c_col_q24)${NC}"
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        uid="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        uname="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        uslug="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        upath="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        uen="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        ufmode="${rest%%$'\t'*}"
        ids+=("$uid")
        idx=$((idx + 1))

        q24="0"; b24="0"
        if [ -n "$stsv" ]; then
            while IFS= read -r sline; do
                [ -n "$sline" ] || continue
                skey="${sline%%$'\t'*}"
                if [ "$skey" = "$uid" ]; then
                    srest="${sline#*$'\t'}"
                    srest="${srest#*$'\t'}"
                    sq24="${srest%%$'\t'*}"; srest="${srest#*$'\t'}"
                    srest="${srest#*$'\t'}"
                    srest="${srest#*$'\t'}"
                    srest="${srest#*$'\t'}"
                    sb24="${srest%%$'\t'*}"
                    q24="${sq24:-0}"
                    b24="${sb24:-0}"
                    break
                fi
            done <<< "$stsv"
        fi

        if [ "$uen" = "true" ]; then
            st_lbl="${GREEN}$(pad_label "$(t users_c_state_on)" 10)${NC}"
        else
            st_lbl="${YELLOW}$(pad_label "$(t users_c_state_paused)" 10)${NC}"
        fi
        fm_lbl=$(pad_label "$(_cli_users_fmode_label "$ufmode")" 12)
        udoh=$(users_doh_url "$uid" 2>/dev/null) || udoh="/${upath}"
        sni_badge=""
        if [ "$sni_active" = "yes" ]; then
            case $'\n'"${sni_off_ids}"$'\n' in
                *$'\n'"${uid}"$'\n'*) sni_badge=" ${YELLOW}[$(t users_c_sni_badge_off)]${NC}" ;;
                *)                    sni_badge=" ${GREEN}[$(t users_c_sni_badge_on)]${NC}" ;;
            esac
        fi
        echo -e "  ${CYAN}$(pad_label "${idx})" 3)${NC} ${WHITE}$(pad_label "$uname" 20 trunc)${NC} ${st_lbl} ${DIM}${fm_lbl}${NC} ${WHITE}${q24}/${b24}${NC}${sni_badge}"
        echo -e "      ${DIM}└${NC} ${CYAN}${udoh}${NC}"
    done <<< "$utsv"

    echo ""
    echo -ne "  $(t users_c_card_ask) " >&2
    godns_read_line || { echo "" >&2; return 0; }
    choice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$choice" in
        ''|0) return 0 ;;
        *[!0-9]*) log_warning "$(t invalid_choice)"; return 0 ;;
    esac
    if [ "$choice" -ge 1 ] && [ "$choice" -le "${#ids[@]}" ]; then
        cli_users_show_card "${ids[$((choice - 1))]}"
    else
        log_warning "$(t invalid_choice)"
    fi
    return 0
}

cli_users_add() {
    local uname="" fchoice="" fmode="global" unote=""

    print_header "$(t users_c_add_title)"
    echo -ne "  $(t users_c_add_name_ask) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    uname="$GODNS_REPLY"
    if [ -z "$uname" ]; then
        log_info "$(t startup_cancelled)"
        return 1
    fi

    echo ""
    echo -e "  ${DIM}$(t users_c_add_fmode_hdr)${NC}"
    echo -e "    ${CYAN}1)${NC} $(t users_c_add_fm_1)"
    echo -e "    ${CYAN}2)${NC} $(t users_c_add_fm_2)"
    echo -e "    ${CYAN}3)${NC} $(t users_c_add_fm_3)"
    echo -ne "  $(t users_c_add_fmode_ask) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    fchoice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "${fchoice:-1}" in
        1|global) fmode="global" ;;
        2|on)     fmode="on" ;;
        3|off)    fmode="off" ;;
        0)        log_info "$(t startup_cancelled)"; return 1 ;;
        *)        log_warning "$(t invalid_choice)"; return 1 ;;
    esac

    echo -ne "  $(t users_c_add_note_ask) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    unote="$GODNS_REPLY"

    users_add "$uname" "$fmode" "$unote" >/dev/null || return 1
    log_success "$(tf users_c_added_ok "$uname" "$USERS_LAST_ID")"
    return 0
}

cli_users_add_flow() {
    USERS_LAST_ID=""
    reconfigure cli_users_add || return 1
    if [ -n "${USERS_LAST_ID:-}" ]; then
        cli_users_show_card "$USERS_LAST_ID" || true
    fi
    return 0
}

cli_users_toggle() {
    print_header "$(t users_m_toggle)"
    _cli_users_pick || return 1
    if [ "$_PICKED_UENABLED" = "true" ]; then
        users_set_enabled "$_PICKED_UID" "no" || return 1
        log_success "$(tf users_c_toggled_off "$_PICKED_UNAME")"
    else
        users_set_enabled "$_PICKED_UID" "yes" || return 1
        log_success "$(tf users_c_toggled_on "$_PICKED_UNAME")"
    fi
    return 0
}

cli_users_filter_mode() {
    local fchoice="" fmode=""
    print_header "$(t users_m_fmode)"
    _cli_users_pick || return 1
    echo ""
    echo -e "  ${DIM}$(t users_c_add_fmode_hdr)${NC}"
    echo -e "    ${CYAN}1)${NC} $(t users_c_add_fm_1)"
    echo -e "    ${CYAN}2)${NC} $(t users_c_add_fm_2)"
    echo -e "    ${CYAN}3)${NC} $(t users_c_add_fm_3)"
    echo -ne "  $(t users_c_add_fmode_ask) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    fchoice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "${fchoice:-1}" in
        1|global) fmode="global" ;;
        2|on)     fmode="on" ;;
        3|off)    fmode="off" ;;
        0)        log_info "$(t startup_cancelled)"; return 1 ;;
        *)        log_warning "$(t invalid_choice)"; return 1 ;;
    esac
    users_set_filter_mode "$_PICKED_UID" "$fmode" || return 1
    log_success "$(tf users_c_fmode_saved "$_PICKED_UNAME" "$fmode")"
    return 0
}

cli_users_rotate() {
    print_header "$(t users_m_rotate)"
    _cli_users_pick || return 1
    if ! typed_confirm "$(t users_c_rotate_word)" "$(tf users_c_rotate_warn "$_PICKED_UNAME")"; then
        log_info "$(t startup_cancelled)"
        return 1
    fi
    users_rotate_token "$_PICKED_UID" || return 1
    USERS_LAST_ID="$_PICKED_UID"
    log_success "$(tf users_c_rotated_ok "$_PICKED_UNAME")"
    return 0
}

cli_users_rotate_flow() {
    USERS_LAST_ID=""
    reconfigure cli_users_rotate || return 1
    if [ -n "${USERS_LAST_ID:-}" ]; then
        cli_users_show_card "$USERS_LAST_ID" || true
    fi
    return 0
}

cli_users_remove() {
    print_header "$(t users_m_remove)"
    _cli_users_pick || return 1
    if ! typed_confirm "$(t users_c_remove_word)" "$(tf users_c_remove_warn "$_PICKED_UNAME")"; then
        log_info "$(t startup_cancelled)"
        return 1
    fi
    users_remove "$_PICKED_UID" || return 1
    log_success "$(tf users_c_removed_ok "$_PICKED_UNAME")"
    return 0
}

cli_users_sni_toggle() {
    local adm_raw="" adm_en="yes" dot_en="no" dot_raw="" dot_sni="yes"
    local utsv="" off_ids="" line="" rest="" uid="" uname="" u_sni="yes"
    local k=0 idx=0 badge="" choice="" pick_id="" pick_name="" pick_cur="" next_val=""
    local -a ids=() names=() states=()

    print_header "$(t users_c_sni_title)"

    adm_raw=$(config_get sni_admin_enabled "yes") || adm_raw="yes"
    case "$adm_raw" in no|NO|false|FALSE|0) adm_en="no" ;; *) adm_en="yes" ;; esac
    ids+=("_admin")
    names+=("$(t users_c_sni_admin)")
    states+=("$adm_en")

    dot_en=$(config_get dot_enabled "no") || dot_en="no"
    dot_raw=$(config_get sni_dot_enabled "yes") || dot_raw="yes"
    case "$dot_raw" in no|NO|false|FALSE|0) dot_sni="no" ;; *) dot_sni="yes" ;; esac
    if [ "$dot_en" = "yes" ] || [ "$dot_sni" = "no" ]; then
        ids+=("_dot")
        names+=("$(t users_c_sni_dot)")
        states+=("$dot_sni")
    fi

    if declare -F users_list_tsv >/dev/null 2>&1; then
        utsv=$(users_list_tsv 2>/dev/null) || utsv=""
    fi
    if [ -n "$utsv" ] && declare -F users_sni_disabled_ids >/dev/null 2>&1; then
        off_ids=$(users_sni_disabled_ids 2>/dev/null) || off_ids=""
    fi
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        uid="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        uname="${rest%%$'\t'*}"
        u_sni="yes"
        case $'\n'"${off_ids}"$'\n' in
            *$'\n'"${uid}"$'\n'*) u_sni="no" ;;
        esac
        ids+=("$uid")
        names+=("$uname")
        states+=("$u_sni")
    done <<< "$utsv"

    for ((k = 0; k < ${#ids[@]}; k++)); do
        idx=$((k + 1))
        if [ "${states[$k]}" = "yes" ]; then
            badge="${GREEN}$(t users_c_sni_on)${NC}"
        else
            badge="${YELLOW}$(t users_c_sni_off)${NC}"
        fi
        echo -e "  ${CYAN}$(pad_label "${idx})" 3)${NC} ${WHITE}$(pad_label "${names[$k]}" 28 trunc)${NC} ${DIM}[${NC}${badge}${DIM}]${NC}"
    done

    echo ""
    echo -ne "  $(t users_c_sni_pick) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    choice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$choice" in
        ''|0) log_info "$(t startup_cancelled)"; return 1 ;;
        *[!0-9]*) log_warning "$(t invalid_choice)"; return 1 ;;
    esac
    if [ "$choice" -lt 1 ] || [ "$choice" -gt "${#ids[@]}" ]; then
        log_warning "$(t invalid_choice)"
        return 1
    fi

    k=$((choice - 1))
    pick_id="${ids[$k]}"
    pick_name="${names[$k]}"
    pick_cur="${states[$k]}"
    if [ "$pick_cur" = "yes" ]; then
        next_val="no"
    else
        next_val="yes"
    fi

    case "$pick_id" in
        _admin)
            config_set sni_admin_enabled "$next_val" || return 1
            if [ -n "$(config_get applied_fingerprint "")" ] || engine_is_installed; then
                config_set applied_fingerprint "sni-pending" || true
            fi
            ;;
        _dot)
            config_set sni_dot_enabled "$next_val" || return 1
            if [ -n "$(config_get applied_fingerprint "")" ] || engine_is_installed; then
                config_set applied_fingerprint "sni-pending" || true
            fi
            ;;
        *)
            users_set_sni "$pick_id" "$next_val" || return 1
            ;;
    esac

    if [ "$next_val" = "yes" ]; then
        log_success "$(tf users_c_sni_toggled_on "$pick_name")"
    else
        log_success "$(tf users_c_sni_toggled_off "$pick_name")"
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# ZERO-MITM SNI PROXY (:443) — CLI MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════
_SNI_PICKED_PRESETS=""

_cli_sni_preset_label() {
    case "${1:-}" in
        gemini)      t sni_preset_gemini ;;
        openai)      t sni_preset_openai ;;
        claude)      t sni_preset_claude ;;
        dev_ai)      t sni_preset_dev_ai ;;
        dev_vendors) t sni_preset_dev_vendors ;;
        media_work)  t sni_preset_media_work ;;
        games)       t sni_preset_games ;;
        streaming)   t sni_preset_streaming ;;
        *)           printf '%s' "${1:-}" ;;
    esac
    return 0
}

_cli_sni_preset_domains() {
    local pid="${1:-}" cat_py=""
    for cand in \
        "${GODNS_SNI_APP_DIR:-/opt/godns/sni}/sni_catalog.py" \
        "${GODNS_WEBUI_DIR:-/opt/godns/web}/sni_catalog.py" \
        "${GODNS_SNI_SRC_DIR:-}/sni_catalog.py" \
        "${SCRIPT_DIR:-/opt/godns-installer}/godns-web/sni_catalog.py"
    do
        if [ -n "$cand" ] && [ -r "$cand" ] && [ ! -L "$cand" ]; then
            cat_py="$cand"
            break
        fi
    done
    [ -n "$cat_py" ] || return 1
    python3 - "$cat_py" "$pid" <<'PYDOM' 2>/dev/null
import importlib.util
import sys

cat_path, pid = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("_godns_sni_cat", cat_path)
if spec is None or spec.loader is None:
    sys.exit(1)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
preset = getattr(mod, "PRESETS", {}).get(pid)
if not isinstance(preset, dict):
    sys.exit(1)
for dom in preset.get("domains") or ():
    sys.stdout.write(f"{dom}\n")
PYDOM
}

_cli_sni_show_preset_domains() {
    local pid="${1:-}" raw_doms="" dom="" cnt=0
    if ! raw_doms=$(_cli_sni_preset_domains "$pid"); then
        log_warning "$(t sni_c_preset_doms_empty)"
        return 1
    fi
    while IFS= read -r dom; do
        [ -n "$dom" ] && cnt=$((cnt + 1))
    done <<< "$raw_doms"
    print_header "$(tf sni_c_preset_doms_title "$(_cli_sni_preset_label "$pid")" "$cnt")"
    while IFS= read -r dom; do
        [ -n "$dom" ] || continue
        echo -e "  ${CYAN}•${NC} ${WHITE}${dom}${NC}"
    done <<< "$raw_doms"
    echo ""
    echo -ne "  ${DIM}$(t sni_c_preset_doms_back)${NC} " >&2
    godns_read_line || true
    return 0
}

_cli_sni_pick_presets() {
    local cur_csv="" k=0 idx=0 mark="" input="" tok="" out_csv="" pid="" view_n=""
    local -a ids=(gemini openai claude dev_ai dev_vendors media_work games streaming)
    local -a cur_en=()

    _SNI_PICKED_PRESETS=""
    if declare -F sni_presets_get >/dev/null 2>&1; then
        cur_csv=$(sni_presets_get 2>/dev/null) || cur_csv="gemini,openai,claude,dev_ai"
    else
        cur_csv="gemini,openai,claude,dev_ai"
    fi

    for ((k = 0; k < ${#ids[@]}; k++)); do
        pid="${ids[$k]}"
        case ",${cur_csv}," in
            *",${pid},"*) cur_en+=("yes") ;;
            *)            cur_en+=("no") ;;
        esac
    done

    while true; do
        print_header "$(t sni_c_presets_title)"
        for ((k = 0; k < ${#ids[@]}; k++)); do
            idx=$((k + 1))
            if [ "${cur_en[$k]}" = "yes" ]; then
                mark="${GREEN}[✓]${NC}"
            else
                mark="${DIM}[ ]${NC}"
            fi
            echo -e "  ${CYAN}${idx})${NC} ${mark} ${WHITE}$(pad_label "$(_cli_sni_preset_label "${ids[$k]}")" 42 trunc)${NC} ${DIM}[${ids[$k]}]${NC}"
        done
        echo ""
        echo -ne "  $(t sni_c_presets_hint) " >&2
        godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
        input="$GODNS_REPLY"
        if [ "$input" = "0" ]; then
            log_info "$(t startup_cancelled)"
            return 1
        fi
        if [ -z "$input" ]; then
            break
        fi
        case "$input" in
            [vVdD][0-9]*|[vVdD]\ [0-9]*)
                view_n="${input#?}"
                view_n="${view_n# }"
                case "$view_n" in
                    ''|*[!0-9]*) ;;
                    *)
                        if [ "$view_n" -ge 1 ] && [ "$view_n" -le "${#ids[@]}" ]; then
                            _cli_sni_show_preset_domains "${ids[$((view_n - 1))]}" || true
                            continue
                        fi
                        ;;
                esac
                ;;
        esac
        for tok in ${input//,/ }; do
            case "$tok" in ''|*[!0-9]*) continue ;; esac
            if [ "$tok" -ge 1 ] && [ "$tok" -le "${#ids[@]}" ]; then
                k=$((tok - 1))
                if [ "${cur_en[$k]}" = "yes" ]; then
                    cur_en[$k]="no"
                else
                    cur_en[$k]="yes"
                fi
            fi
        done
    done

    for ((k = 0; k < ${#ids[@]}; k++)); do
        if [ "${cur_en[$k]}" = "yes" ]; then
            if [ -n "$out_csv" ]; then
                out_csv="${out_csv},${ids[$k]}"
            else
                out_csv="${ids[$k]}"
            fi
        fi
    done

    if declare -F sni_presets_set >/dev/null 2>&1; then
        sni_presets_set "$out_csv" || return 1
    fi
    _SNI_PICKED_PRESETS="$out_csv"
    return 0
}

cli_sni_toggle() {
    local cur="" reason="" rc=0 doh_p=""
    print_header "$(t sni_c_toggle_title)"
    cur=$(config_get sni_proxy_enabled "no") || cur="no"

    if [ "$cur" = "yes" ]; then
        if ! confirm "$(t sni_c_disable_ask)" n; then
            log_info "$(t startup_cancelled)"
            return 0
        fi
        if sni_disable; then
            godns_mark_applied 2>/dev/null || true
            log_success "$(t sni_c_disabled_ok)"
            return 0
        fi
        log_error "$(t sni_c_disable_fail)"
        return 1
    fi

    reason=$(sni_check_eligible 2>/dev/null) || rc=$?
    if [ "$rc" -ne 0 ]; then
        if [ "$reason" = "port_not_443" ]; then
            doh_p=$(config_get doh_port "8443") || doh_p="8443"
            log_error "$(tf sni_c_inelig_port "$doh_p")"
        else
            log_error "$(t sni_c_inelig_ip)"
        fi
        return 1
    fi

    if ! confirm "$(t sni_c_enable_ask)" y; then
        log_info "$(t startup_cancelled)"
        return 0
    fi

    if sni_enable; then
        godns_mark_applied 2>/dev/null || true
        log_success "$(t sni_c_enabled_ok)"
        return 0
    fi
    log_error "$(t sni_c_enable_fail)"
    return 1
}

cli_sni_presets() {
    local saved_lbl=""
    _cli_sni_pick_presets || return 1
    saved_lbl="${_SNI_PICKED_PRESETS:-}"
    if [ -z "$saved_lbl" ]; then
        saved_lbl="$(t sni_c_presets_none)"
    fi
    log_success "$(tf sni_c_presets_saved "$saved_lbl")"
    if [ "$(config_get sni_proxy_enabled "no")" = "yes" ] \
       && declare -F sni_apply >/dev/null 2>&1; then
        sni_apply || return 1
        log_success "$(t sni_c_presets_reloaded)"
    fi
    return 0
}

cli_sni_status() {
    local en="no" st="disabled" st_txt="" sp4="" sp6="" sp_ips=""
    local parsed="" line="" kind="" rest="" exit_m="" p_csv=""
    local c_act="0" c_tot="0" c_den="0" b_dn="0 B" b_up="0 B" own_ips=""
    local p_id="" p_conns="" p_dn="" p_up="" d_ip="" d_usr="" d_ttl=""
    local has_presets="no" has_devs="no"
    local conf_f="${GODNS_SNI_CONF:-${GODNS_ETC:-/etc/godns}/sni-config.json}"
    local stats_f="${GODNS_SNI_RUN_DIR:-/run/godns-sni}/stats.json"
    local persist_f="${GODNS_SNI_STATS_PERSIST:-${GODNS_STATS_DIR:-/var/lib/godns}/sni-stats.json}"
    local auth_f="${GODNS_SNI_RUN_DIR:-/run/godns-sni}/authorized_clients.json"

    print_header "$(t sni_c_status_title)"
    en=$(config_get sni_proxy_enabled "no") || en="no"
    if declare -F sni_status >/dev/null 2>&1; then
        st=$(sni_status 2>/dev/null) || st="disabled"
    elif [ "$en" = "yes" ]; then
        st="running"
    fi

    case "$st" in
        running) st_txt="${GREEN}$(t sni_state_running)${NC}" ;;
        stopped) st_txt="${YELLOW}$(t sni_state_stopped)${NC}" ;;
        *)       st_txt="${DIM}$(t sni_state_off)${NC}" ;;
    esac
    kv_row "$(t sni_c_st_state)" "$st_txt" 22

    if [ "$en" != "yes" ] && [ "$st" = "disabled" ]; then
        echo ""
        log_dim "$(t sni_c_st_not_active)"
        return 0
    fi

    parsed=$(python3 - "$conf_f" "$stats_f" "$persist_f" "$auth_f" <<'PY' 2>/dev/null
import json
import os
import sys
import time

cfg_p, st_p, pst_p, au_p = sys.argv[1:5]

def load_obj(path):
    if not path or os.path.islink(path) or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}

def fmt_b(n):
    try:
        val = float(max(0, int(n)))
    except Exception:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} {unit}" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return "0 B"

def clean(v):
    return str(v).replace("\t", " ").replace("\n", " ").strip()

cfg = load_obj(cfg_p)
st = load_obj(st_p) or load_obj(pst_p)
au = load_obj(au_p)

exit_m = clean(cfg.get("exit_mode") or "direct")
p_list = cfg.get("presets") if isinstance(cfg.get("presets"), list) else []
p_csv = ",".join(clean(x) for x in p_list if isinstance(x, str) and x.strip())
own_list = cfg.get("own_ips") if isinstance(cfg.get("own_ips"), list) else []
own_ips = ", ".join(clean(x) for x in own_list if isinstance(x, str) and x.strip())

c_act = int(st.get("active_conns", 0) or 0)
c_tot = int(st.get("conns_total", 0) or 0)
c_den = int(st.get("conns_denied", 0) or 0)
b_dn = fmt_b(st.get("bytes_down", 0))
b_up = fmt_b(st.get("bytes_up", 0))
sys.stdout.write(f"META\t{exit_m}\t{p_csv}\t{c_act}\t{c_tot}\t{c_den}\t{b_dn}\t{b_up}\t{own_ips}\n")

by_p = st.get("by_preset") if isinstance(st.get("by_preset"), dict) else {}
known_pids = ("gemini", "openai", "claude", "dev_ai", "dev_vendors", "media_work", "games", "streaming", "custom")
extra_pids = [k for k in sorted(by_p) if k not in known_pids]
for pid in (*known_pids, *extra_pids):
    rec = by_p.get(pid)
    if isinstance(rec, dict) and (int(rec.get("conns", 0) or 0) > 0 or int(rec.get("bytes_down", 0) or 0) > 0):
        sys.stdout.write(
            f"PRESET\t{clean(pid)}\t{int(rec.get('conns', 0) or 0)}\t"
            f"{fmt_b(rec.get('bytes_down', 0))}\t{fmt_b(rec.get('bytes_up', 0))}\n"
        )

now = time.time()
devs = []
raw_devs = au.get("clients") if isinstance(au.get("clients"), dict) else au
if isinstance(raw_devs, dict):
    for ip_k, entry in raw_devs.items():
        if not isinstance(ip_k, str) or ip_k in ("version", "updated_at", "auth_ttl_s"):
            continue
        if isinstance(entry, dict):
            exp = float(entry.get("expires_at", 0) or 0)
            disp_ip = clean(entry.get("ip") or ip_k)
            uname = clean(entry.get("user_name") or entry.get("user_id") or "_admin")
        elif isinstance(entry, (int, float)):
            exp = float(entry)
            disp_ip = clean(ip_k)
            uname = "_admin"
        else:
            continue
        if exp > 0 and exp < now:
            continue
        rem_min = max(0, int((exp - now) / 60)) if exp > now else 0
        devs.append((exp, disp_ip, uname, rem_min))
devs.sort(key=lambda item: item[0], reverse=True)
for _, disp_ip, uname, rem_min in devs[:15]:
    if rem_min >= 60:
        ttl_s = f"{rem_min // 60}h {rem_min % 60}m"
    elif rem_min > 0:
        ttl_s = f"{rem_min}m"
    else:
        ttl_s = "-"
    sys.stdout.write(f"DEV\t{disp_ip}\t{uname}\t{ttl_s}\n")
PY
    ) || parsed=""

    while IFS= read -r line; do
        [ -n "$line" ] || continue
        kind="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        case "$kind" in
            META)
                exit_m="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                p_csv="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                c_act="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                c_tot="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                c_den="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                b_dn="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
                b_up="${rest%%$'\t'*}"; own_ips="${rest#*$'\t'}"
                ;;
        esac
    done <<< "$parsed"

    sp4=$(config_get sni_spoof_ipv4 "") || sp4=""
    sp6=$(config_get sni_spoof_ipv6 "") || sp6=""
    if [ -n "$sp4" ] && [ -n "$sp6" ]; then
        sp_ips="${sp4}, ${sp6}"
    elif [ -n "$sp4" ]; then
        sp_ips="$sp4"
    else
        sp_ips="${own_ips:-—}"
    fi

    kv_row "$(t sni_c_st_spoof)" "${WHITE}${sp_ips}${NC}" 22
    kv_row "$(t sni_c_st_exit)" "${WHITE}${exit_m:-direct}${NC}" 22
    kv_row "$(t sni_c_st_conns)" "${WHITE}$(tf sni_c_st_conns_fmt "${c_act:-0}" "${c_tot:-0}" "${c_den:-0}")${NC}" 22
    kv_row "$(t sni_c_st_traffic)" "${CYAN}↓ ${b_dn}${NC}  ${DIM}·${NC}  ${WHITE}↑ ${b_up}${NC}" 22
    kv_row "$(t sni_c_st_presets)" "${WHITE}${p_csv:-$(t sni_c_presets_none)}${NC}" 22

    while IFS= read -r line; do
        [ -n "$line" ] || continue
        kind="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        if [ "$kind" = "PRESET" ]; then
            if [ "$has_presets" = "no" ]; then
                echo ""
                echo -e "  ${DIM}── $(t sni_c_st_preset_hdr) ──${NC}"
                has_presets="yes"
            fi
            p_id="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
            p_conns="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
            p_dn="${rest%%$'\t'*}"; p_up="${rest#*$'\t'}"
            echo -e "    ${WHITE}$(pad_label "$p_id" 14 trunc)${NC} ${DIM}$(pad_label "$p_conns" 6)${NC} ${CYAN}↓ ${p_dn}${NC}  ${DIM}↑ ${p_up}${NC}"
        fi
    done <<< "$parsed"

    echo ""
    echo -e "  ${DIM}── $(t sni_c_st_devices) ──${NC}"
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        kind="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        if [ "$kind" = "DEV" ]; then
            has_devs="yes"
            d_ip="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
            d_usr="${rest%%$'\t'*}"; d_ttl="${rest#*$'\t'}"
            echo -e "    ${CYAN}$(pad_label "$d_ip" 22 trunc)${NC} ${WHITE}$(pad_label "$d_usr" 22 trunc)${NC} ${DIM}${d_ttl}${NC}"
        fi
    done <<< "$parsed"
    if [ "$has_devs" = "no" ]; then
        echo -e "    ${DIM}$(t sni_c_st_no_devices)${NC}"
    fi
    return 0
}

cli_sni_warp() {
    local st_json="" parsed="" rest="" inst="no" gw_mgr="no" conn="no" tier="off"
    local port="40000" eip="" rtt="0" mkey="" st_txt="" gw_txt="" tier_txt="" eip_txt=""
    local act="" raw_key="" kf="" out_json="" out_tsv="" out_ok="no" out_tier="off"
    local out_port="40000" out_ip="" out_rsn="unknown" rc=0

    print_header "$(t warp_c_title)"
    if ! declare -F warp_status_json >/dev/null 2>&1; then
        log_error "$(tf warp_c_setup_fail "warp-lib-missing")"
        return 1
    fi

    st_json=$(warp_status_json --probe 2>/dev/null) || st_json='{}'
    parsed=$(python3 - "$st_json" <<'PY' 2>/dev/null
import json, sys
try:
    d = json.loads(sys.argv[1])
    if not isinstance(d, dict):
        d = {}
except Exception:
    d = {}
vals = [
    "yes" if d.get("installed") else "no",
    "yes" if d.get("gowarp_managed") else "no",
    "yes" if d.get("connected") else "no",
    str(d.get("tier") or "off"),
    str(d.get("socks_port") or 40000),
    str(d.get("egress_ip") or ""),
    str(d.get("rtt_ms") or 0),
    str(d.get("masked_key") or ""),
]
sys.stdout.write("\t".join(v.replace("\t", " ").replace("\n", " ") for v in vals))
PY
    ) || parsed="no"$'\t'"no"$'\t'"no"$'\t'"off"$'\t'"40000"$'\t'""$'\t'"0"$'\t'""

    inst="${parsed%%$'\t'*}"; rest="${parsed#*$'\t'}"
    gw_mgr="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    conn="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    tier="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    port="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    eip="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
    rtt="${rest%%$'\t'*}"; mkey="${rest#*$'\t'}"

    if [ "$conn" = "yes" ]; then
        st_txt="${GREEN}● $(t state_running)${NC}"
    elif [ "$inst" = "yes" ]; then
        st_txt="${YELLOW}○ $(t state_stopped)${NC}"
    else
        st_txt="${DIM}○ $(t state_not_installed)${NC}"
    fi
    if [ "$gw_mgr" = "yes" ]; then
        gw_txt="${GREEN}$(t warp_badge_gowarp)${NC}"
    else
        gw_txt="${DIM}—${NC}"
    fi
    case "$tier" in
        plus) tier_txt="${GREEN}WARP+${NC}" ;;
        free) tier_txt="${CYAN}Free${NC}" ;;
        *)    tier_txt="${DIM}off${NC}" ;;
    esac
    if [ -n "$eip" ]; then
        eip_txt="${WHITE}${eip}${NC} ${DIM}(${rtt} ms)${NC}"
    else
        eip_txt="${DIM}—${NC}"
    fi

    kv_row "$(t warp_c_st_installed)" "$st_txt" 22
    kv_row "$(t warp_c_st_gowarp)"    "$gw_txt" 22
    kv_row "$(t warp_c_st_tier)"      "$tier_txt" 22
    kv_row "$(t warp_c_st_socks)"     "${WHITE}127.0.0.1:${port}${NC}" 22
    kv_row "$(t warp_c_st_egress)"    "$eip_txt" 22
    kv_row "$(t warp_c_st_key)"       "${WHITE}${mkey:-—}${NC}" 22
    if [ "$gw_mgr" != "yes" ]; then
        echo -e "  ${DIM}$(t warp_c_gowarp_hint)${NC}"
    fi
    echo ""
    echo -e "  ${CYAN}1)${NC} $(t warp_c_act_setup)"
    echo -e "  ${CYAN}2)${NC} $(t warp_c_act_key)"
    echo -e "  ${CYAN}3)${NC} $(t warp_c_act_toggle)"
    echo -e "  ${CYAN}0)${NC} $(t back)"
    echo -ne "  ▸ " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    act=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$act" in
        ''|0)
            log_info "$(t startup_cancelled)"
            return 0
            ;;
        1)
            echo -ne "  $(t warp_c_key_opt_ask) " >&2
            raw_key=""
            if ! IFS= read -rs raw_key && [ -z "$raw_key" ]; then
                echo "" >&2
                log_info "$(t startup_cancelled)"
                return 1
            fi
            echo "" >&2
            kf=""
            if [ -n "$raw_key" ]; then
                kf=$(godns_mktemp) || return 1
                chmod 0600 "$kf" 2>/dev/null || true
                printf '%s\n' "$raw_key" > "$kf"
                raw_key=""
            fi
            out_json=$(GODNS_WARP_KEY_FILE="$kf" warp_oneclick_setup "" "yes") || rc=$?
            [ -n "$kf" ] && rm -f "$kf" 2>/dev/null || true
            out_tsv=$(python3 - "$out_json" <<'PY' 2>/dev/null
import json, sys
try:
    d = json.loads(sys.argv[1])
    if not isinstance(d, dict):
        d = {}
except Exception:
    d = {}
vals = [
    "yes" if d.get("ok") else "no",
    str(d.get("tier") or "off"),
    str(d.get("socks_port") or 40000),
    str(d.get("egress_ip") or "—"),
    str(d.get("reason") or "unknown"),
]
sys.stdout.write("\t".join(v.replace("\t", " ").replace("\n", " ") for v in vals))
PY
            ) || out_tsv="no"$'\t'"off"$'\t'"40000"$'\t'"—"$'\t'"unknown"
            out_ok="${out_tsv%%$'\t'*}"; rest="${out_tsv#*$'\t'}"
            out_tier="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
            out_port="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
            out_ip="${rest%%$'\t'*}"; out_rsn="${rest#*$'\t'}"
            if [ "$rc" -eq 0 ] && [ "$out_ok" = "yes" ]; then
                log_success "$(tf warp_c_setup_ok "$out_tier" "$out_port" "$out_ip")"
                return 0
            fi
            log_error "$(tf warp_c_setup_fail "$out_rsn")"
            return 1
            ;;
        2)
            echo -ne "  $(t warp_c_key_ask) " >&2
            raw_key=""
            if ! IFS= read -rs raw_key && [ -z "$raw_key" ]; then
                echo "" >&2
                log_info "$(t startup_cancelled)"
                return 1
            fi
            echo "" >&2
            if [ -z "$raw_key" ]; then
                log_info "$(t startup_cancelled)"
                return 0
            fi
            kf=$(godns_mktemp) || return 1
            chmod 0600 "$kf" 2>/dev/null || true
            printf '%s\n' "$raw_key" > "$kf"
            raw_key=""
            GODNS_WARP_KEY_FILE="$kf" warp_apply_key "" || rc=$?
            rm -f "$kf" 2>/dev/null || true
            if [ "$rc" -eq 0 ]; then
                log_success "$(t warp_c_key_ok)"
                return 0
            fi
            log_error "$(tf warp_c_key_fail "${GODNS_WARP_LAST_REASON:-unknown}")"
            return 1
            ;;
        3)
            if [ "$conn" = "yes" ]; then
                if warp_disconnect; then
                    log_success "$(t warp_c_disc_ok)"
                    return 0
                fi
                log_error "$(t warp_c_conn_fail)"
                return 1
            fi
            if warp_connect; then
                log_success "$(t warp_c_conn_ok)"
                return 0
            fi
            log_error "$(t warp_c_conn_fail)"
            return 1
            ;;
        *)
            log_warning "$(t invalid_choice)"
            return 1
            ;;
    esac
}

cli_snip_local_vpn() {
    local plain="" host="127.0.0.1" port="53"
    print_header "$(t cn_vpn_title)"
    plain=$(config_get plain_listen "127.0.0.1:53") || plain="127.0.0.1:53"
    case "$plain" in
        ""|off|OFF|none|NONE|disabled|DISABLED)
            log_warning "$(t cn_vpn_disabled)"
            echo ""
            plain="127.0.0.1:53"
            ;;
        *)
            echo -e "  ${DIM}$(tf cn_vpn_desc "$plain")${NC}"
            echo ""
            ;;
    esac
    case "$plain" in
        *:*) host="${plain%:*}"; port="${plain##*:}" ;;
        *)   host="$plain"; port="53" ;;
    esac
    [ -n "$host" ] || host="127.0.0.1"
    [ -n "$port" ] || port="53"

    echo -e "  ${BOLD}$(t cn_vpn_xui_hdr)${NC}"
    if [ "$port" = "53" ]; then
        echo -e "    ${CYAN}\"dns\": { \"servers\": [\"${host}\"] }${NC}"
    else
        echo -e "    ${CYAN}\"dns\": { \"servers\": [{\"address\": \"${host}\", \"port\": ${port}}] }${NC}"
    fi
    echo ""
    echo -e "  ${BOLD}$(t cn_vpn_amz_hdr)${NC}"
    echo -e "    ${CYAN}DNS = ${host}${NC}  ${DIM}(loopback ${host}:${port})${NC}"
    echo ""
    echo -e "  ${BOLD}$(t cn_vpn_k3_hdr)${NC}"
    echo -e "    ${CYAN}nameserver ${host}${NC}  ${DIM}(${host}:${port})${NC}"
    echo ""
    echo -e "  ${DIM}$(t cn_vpn_undo_note)${NC}"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# DNS FILTER LISTS & CUSTOM RULES — CLI MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════
cli_filters_toggle() {
    local cur=""
    cur=$(config_get filters_enabled "no") || cur="no"
    if [ "$cur" = "yes" ]; then
        filters_set_enabled "no" || return 1
    else
        filters_set_enabled "yes" || return 1
    fi
    filters_status_json >/dev/null 2>&1 || true
    return 0
}

cli_filters_presets() {
    local tsv="" line="" rest="" sid="" sname="" spreset="" sen="" srules=""
    local k=0 idx=0 mark="" input="" tok="" need_sync="no"
    local -a ids=() names=() orig_en=() cur_en=() counts=()

    tsv=$(filters_list_tsv) || return 1
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        sid="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        sname="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        spreset="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        sen="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        srules="${rest%%$'\t'*}"
        [ "$spreset" = "yes" ] || continue
        ids+=("$sid")
        names+=("$sname")
        orig_en+=("$sen")
        cur_en+=("$sen")
        counts+=("$srules")
    done <<< "$tsv"

    while true; do
        print_header "$(t filters_c_presets_title)"
        for ((k = 0; k < ${#ids[@]}; k++)); do
            idx=$((k + 1))
            if [ "${cur_en[$k]}" = "yes" ]; then
                mark="${GREEN}[✓]${NC}"
            else
                mark="${DIM}[ ]${NC}"
            fi
            echo -e "  ${CYAN}${idx})${NC} ${mark} ${WHITE}$(pad_label "${names[$k]}" 28 trunc)${NC} ${DIM}($(tf filters_c_rules_fmt "$(fmt_thousands "${counts[$k]}")")) [${ids[$k]}]${NC}"
        done
        echo ""
        echo -ne "  $(t filters_c_presets_hint) " >&2
        godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
        input="$GODNS_REPLY"
        if [ "$input" = "0" ]; then
            log_info "$(t startup_cancelled)"
            return 1
        fi
        if [ -z "$input" ]; then
            break
        fi
        for tok in ${input//,/ }; do
            case "$tok" in ''|*[!0-9]*) continue ;; esac
            if [ "$tok" -ge 1 ] && [ "$tok" -le "${#ids[@]}" ]; then
                k=$((tok - 1))
                if [ "${cur_en[$k]}" = "yes" ]; then
                    cur_en[$k]="no"
                else
                    cur_en[$k]="yes"
                fi
            fi
        done
    done

    for ((k = 0; k < ${#ids[@]}; k++)); do
        if [ "${cur_en[$k]}" != "${orig_en[$k]}" ]; then
            filters_preset_toggle "${ids[$k]}" "${cur_en[$k]}" || return 1
            if [ "${cur_en[$k]}" = "yes" ]; then
                need_sync="yes"
            fi
        fi
    done

    if [ "$need_sync" = "yes" ]; then
        filters_sync_all || true
    fi
    return 0
}

cli_filters_sources() {
    local tsv="" line="" rest="" sid="" sname="" spreset="" sen="" srules="" sstat=""
    local k=0 idx=0 mark="" act="" furl="" def_name="" fname="" pick="" next_en=""
    local -a ids=() names=() ens=() counts=() stats=()

    print_header "$(t filters_c_sources_title)"
    tsv=$(filters_list_tsv) || return 1
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        sid="${line%%$'\t'*}"; rest="${line#*$'\t'}"
        sname="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        spreset="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        sen="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        srules="${rest%%$'\t'*}"; rest="${rest#*$'\t'}"
        sstat="${rest%%$'\t'*}"
        [ "$spreset" = "no" ] || continue
        ids+=("$sid")
        names+=("$sname")
        ens+=("$sen")
        counts+=("$srules")
        stats+=("$sstat")
    done <<< "$tsv"

    if [ "${#ids[@]}" -eq 0 ]; then
        log_dim "$(t filters_c_sources_none)"
    else
        for ((k = 0; k < ${#ids[@]}; k++)); do
            idx=$((k + 1))
            if [ "${ens[$k]}" = "yes" ]; then
                mark="${GREEN}●${NC}"
            else
                mark="${DIM}○${NC}"
            fi
            echo -e "  ${CYAN}${idx})${NC} ${mark} ${WHITE}$(pad_label "${names[$k]}" 26 trunc)${NC} ${DIM}$(fmt_thousands "${counts[$k]}") · ${stats[$k]} [${ids[$k]}]${NC}"
        done
    fi

    echo ""
    echo -e "  ${CYAN}1)${NC} $(t filters_c_src_act_1)"
    echo -e "  ${CYAN}2)${NC} $(t filters_c_src_act_2)"
    echo -e "  ${CYAN}3)${NC} $(t filters_c_src_act_3)"
    echo -e "  ${CYAN}0)${NC} $(t back)"
    echo -ne "  ▸ " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    act=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$act" in
        ''|0)
            log_info "$(t startup_cancelled)"
            return 1
            ;;
        1)
            echo -ne "  $(t filters_c_src_url_ask) " >&2
            godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
            furl=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
            if [ -z "$furl" ]; then
                log_info "$(t startup_cancelled)"
                return 1
            fi
            def_name="${furl#https://}"
            def_name="${def_name%%/*}"
            echo -ne "  $(tf filters_c_src_name_ask "${def_name:-Custom list}") " >&2
            godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
            fname="$GODNS_REPLY"
            [ -n "$fname" ] || fname="${def_name:-Custom list}"
            # CRITICAL: URL passes ONLY via GODNS_FILTER_URL environment variable, NEVER argv!
            FILTERS_LAST_SOURCE_ID=""
            GODNS_FILTER_URL="$furl" filters_source_add "$fname" "yes" >/dev/null || return 1
            if [ -n "$FILTERS_LAST_SOURCE_ID" ]; then
                filters_sync_all "$FILTERS_LAST_SOURCE_ID" || true
            fi
            return 0
            ;;
        2)
            if [ "${#ids[@]}" -eq 0 ]; then
                log_info "$(t filters_c_sources_none)"
                return 1
            fi
            echo -ne "  $(t filters_c_src_pick_ask) " >&2
            godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
            pick=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
            case "$pick" in ''|0|*[!0-9]*) log_info "$(t startup_cancelled)"; return 1 ;; esac
            if [ "$pick" -lt 1 ] || [ "$pick" -gt "${#ids[@]}" ]; then
                log_warning "$(t invalid_choice)"
                return 1
            fi
            k=$((pick - 1))
            if [ "${ens[$k]}" = "yes" ]; then next_en="no"; else next_en="yes"; fi
            filters_source_toggle "${ids[$k]}" "$next_en" || return 1
            if [ "$next_en" = "yes" ]; then
                filters_sync_all "${ids[$k]}" || true
            fi
            return 0
            ;;
        3)
            if [ "${#ids[@]}" -eq 0 ]; then
                log_info "$(t filters_c_sources_none)"
                return 1
            fi
            echo -ne "  $(t filters_c_src_pick_ask) " >&2
            godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
            pick=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
            case "$pick" in ''|0|*[!0-9]*) log_info "$(t startup_cancelled)"; return 1 ;; esac
            if [ "$pick" -lt 1 ] || [ "$pick" -gt "${#ids[@]}" ]; then
                log_warning "$(t invalid_choice)"
                return 1
            fi
            k=$((pick - 1))
            if ! typed_confirm "$(t filters_c_src_rm_word)" "$(tf filters_c_src_rm_warn "${names[$k]}")"; then
                log_info "$(t startup_cancelled)"
                return 1
            fi
            filters_source_remove "${ids[$k]}" || return 1
            return 0
            ;;
        *)
            log_warning "$(t invalid_choice)"
            return 1
            ;;
    esac
}

cli_filters_custom_rules() {
    local cur_rules="" cnt=0 line="" trimmed="" act="" new_rule="" buf="" tmp="" rc=0

    print_header "$(t filters_c_custom_title)"
    cur_rules=$(filters_custom_get) || cur_rules=""
    while IFS= read -r line; do
        trimmed="${line#"${line%%[![:space:]]*}"}"
        case "$trimmed" in ''|'#'*|'!'*) continue ;; esac
        cnt=$((cnt + 1))
    done <<< "$cur_rules"

    echo -e "  ${WHITE}$(tf filters_c_custom_count "$cnt")${NC}"
    echo -e "  ${DIM}$(t filters_c_custom_syntax)${NC}"
    echo ""
    echo -e "  ${CYAN}1)${NC} $(t filters_c_custom_act_1)"
    echo -e "  ${CYAN}2)${NC} $(t filters_c_custom_act_2)"
    echo -e "  ${CYAN}3)${NC} $(t filters_c_custom_act_3)"
    echo -e "  ${CYAN}4)${NC} $(t filters_c_custom_act_4)"
    echo -e "  ${CYAN}0)${NC} $(t back)"
    echo -ne "  ▸ " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    act=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$act" in
        ''|0)
            log_info "$(t startup_cancelled)"
            return 1
            ;;
        1)
            echo ""
            if [ -z "$cur_rules" ]; then
                log_dim "$(t filters_c_custom_empty)"
            else
                printf '%s\n' "$cur_rules" | sed 's/^/    /'
            fi
            return 0
            ;;
        2)
            echo -ne "  $(t filters_c_custom_add_ask) " >&2
            godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
            new_rule="$GODNS_REPLY"
            if [ -z "$new_rule" ]; then
                log_info "$(t startup_cancelled)"
                return 1
            fi
            tmp=$(godns_mktemp) || return 1
            chmod 0600 "$tmp" 2>/dev/null || true
            if [ -n "$cur_rules" ]; then
                printf '%s\n%s\n' "$cur_rules" "$new_rule" > "$tmp"
            else
                printf '%s\n' "$new_rule" > "$tmp"
            fi
            GODNS_FILTER_RULES_FILE="$tmp" filters_custom_set || rc=$?
            rm -f "$tmp" 2>/dev/null || true
            return "$rc"
            ;;
        3)
            log_info "$(t filters_c_custom_multi_hint)"
            buf=""
            while true; do
                godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
                if [ "$GODNS_REPLY" = "END" ]; then
                    break
                fi
                buf="${buf}${GODNS_REPLY}"$'\n'
            done
            tmp=$(godns_mktemp) || return 1
            chmod 0600 "$tmp" 2>/dev/null || true
            printf '%s' "$buf" > "$tmp"
            GODNS_FILTER_RULES_FILE="$tmp" filters_custom_set || rc=$?
            rm -f "$tmp" 2>/dev/null || true
            return "$rc"
            ;;
        4)
            if ! confirm "$(t filters_c_custom_clear_ask)" n; then
                log_info "$(t startup_cancelled)"
                return 1
            fi
            tmp=$(godns_mktemp) || return 1
            chmod 0600 "$tmp" 2>/dev/null || true
            : > "$tmp"
            GODNS_FILTER_RULES_FILE="$tmp" filters_custom_set || rc=$?
            rm -f "$tmp" 2>/dev/null || true
            return "$rc"
            ;;
        *)
            log_warning "$(t invalid_choice)"
            return 1
            ;;
    esac
}

cli_filters_sync_and_schedule() {
    local sched="" choice=""
    print_header "$(t filters_c_sync_title)"
    sched=$(config_get filters_schedule "off") || sched="off"
    echo -e "  ${DIM}$(tf filters_c_sync_cur "$sched")${NC}"
    echo ""
    echo -e "  ${CYAN}1)${NC} $(t filters_c_sync_now)"
    echo -e "  ${CYAN}2)${NC} $(t filters_c_sync_24h)"
    echo -e "  ${CYAN}3)${NC} $(t filters_c_sync_12h)"
    echo -e "  ${CYAN}4)${NC} $(t filters_c_sync_6h)"
    echo -e "  ${CYAN}5)${NC} $(t filters_c_sync_off)"
    echo -e "  ${CYAN}0)${NC} $(t back)"
    echo -ne "  ▸ " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 0; }
    choice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$choice" in
        ''|0) log_info "$(t startup_cancelled)"; return 0 ;;
        1) filters_sync_all ;;
        2) filters_schedule_set "24h" ;;
        3) filters_schedule_set "12h" ;;
        4) filters_schedule_set "6h" ;;
        5) filters_schedule_set "off" ;;
        *) log_warning "$(t invalid_choice)"; return 1 ;;
    esac
}

cli_filters_action() {
    local choice="" act=""
    print_header "$(t filters_c_act_title)"
    echo -e "  ${CYAN}1)${NC} $(t filters_c_act_nxdomain)"
    echo -e "  ${CYAN}2)${NC} $(t filters_c_act_zero)"
    echo -e "  ${CYAN}3)${NC} $(t filters_c_act_refused)"
    echo -e "  ${CYAN}0)${NC} $(t back)"
    echo -ne "  ▸ " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    choice=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    case "$choice" in
        ''|0)        log_info "$(t startup_cancelled)"; return 1 ;;
        1|nxdomain)  act="nxdomain" ;;
        2|zero)      act="zero" ;;
        3|refused)   act="refused" ;;
        *)           log_warning "$(t invalid_choice)"; return 1 ;;
    esac
    filters_set_action "$act" || return 1
    return 0
}

cli_filters_test_domain() {
    local dom="" res_json="" parsed="" line="" tag="" v1="" v2="" v3=""
    local verdict="" reason="" matched="" src_count=0

    print_header "$(t filters_c_test_title)"
    echo -ne "  $(t filters_c_test_ask) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 0; }
    dom=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    if [ -z "$dom" ]; then
        log_info "$(t startup_cancelled)"
        return 0
    fi

    res_json=$(filters_test_domain --json "$dom") || return 1
    parsed=$(GODNS_FTEST="$res_json" python3 - <<'FPY' 2>/dev/null
import json, os, sys
d = json.loads(os.environ.get("GODNS_FTEST", "{}"))
sys.stdout.write("V\t%s\t%s\t%s\n" % (
    d.get("verdict", "pass"),
    d.get("reason", "none"),
    d.get("matched_domain", "") or "-",
))
for s in d.get("sources") or []:
    sys.stdout.write("S\t%s\t%s\t%s\n" % (
        str(s.get("name") or s.get("id") or "").replace("\t", " "),
        str(s.get("rule") or "").replace("\t", " "),
        str(s.get("line") or ""),
    ))
FPY
    ) || parsed=""

    echo ""
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        tag="${line%%$'\t'*}"; v1="${line#*$'\t'}"
        v2="${v1#*$'\t'}"; v1="${v1%%$'\t'*}"
        v3="${v2#*$'\t'}"; v2="${v2%%$'\t'*}"
        if [ "$tag" = "V" ]; then
            verdict="$v1"; reason="$v2"; matched="$v3"
            case "$verdict" in
                blocked)
                    echo -e "  ${RED}✗ $(tf filters_c_test_blocked "$reason" "$matched")${NC}"
                    ;;
                allowed)
                    echo -e "  ${GREEN}✓ $(tf filters_c_test_allowed "$reason" "$matched")${NC}"
                    ;;
                *)
                    echo -e "  ${CYAN}● $(t filters_c_test_pass)${NC}"
                    ;;
            esac
        elif [ "$tag" = "S" ]; then
            if [ "$src_count" -eq 0 ]; then
                echo -e "  ${DIM}$(t filters_c_test_src_hdr)${NC}"
            fi
            src_count=$((src_count + 1))
            echo -e "    ${WHITE}${v1}${NC} ${DIM}(line ${v3}):${NC} ${CYAN}${v2}${NC}"
        fi
    done <<< "$parsed"

    if [ "$(config_get filters_enabled "no")" != "yes" ]; then
        echo ""
        log_dim "$(t filters_c_global_off_note)"
    fi
    return 0
}



# «Перезапустить» у dnsdist на деле означает «применить текущий config.json»:
# перечитать конфиг иначе движок не умеет (engine_apply = render + check +
# restart). Значит после успеха отпечаток обязан обновиться — иначе панель
# продолжает показывать «есть непринятые изменения», которых уже нет.
service_restart() {
    engine_apply || return 1
    godns_mark_applied
    return 0
}



# Замер потока + разбор источника одним действием: голое число «строк в
# минуту» без ответа «почему их столько» оператору бесполезно.
logs_rate_and_source() {
    print_header "$(t logs_cut_title)"
    godns_logs_apply_source_cut || true
    echo ""
    godns_logs_rate_report 20 || true
    return 0
}


submenu_backup_schedule() {
    while true; do
        print_header "$(t bk_sched_title)"
        run_action godns_backup_schedule_status
        echo ""
        echo -e "  ${CYAN}1)${NC} $(t bk_sched_daily)"
        echo -e "  ${CYAN}2)${NC} $(t bk_sched_weekly)"
        echo -e "  ${CYAN}3)${NC} $(t bk_sched_monthly)"
        echo -e "  ${CYAN}4)${NC} $(t bk_sched_off)"
        echo -e "  ${CYAN}0)${NC} $(t back)"
        echo ""
        local choice
        read -rp "  ▸ " choice || { echo ""; _back; return; }
        GODNS_SUBMENU_BACK="no"
        case "$choice" in
            1) run_action godns_backup_schedule_set daily ;;
            2) run_action godns_backup_schedule_set weekly ;;
            3) run_action godns_backup_schedule_set monthly ;;
            4) run_action godns_backup_schedule_set off ;;
            0) _back; return ;;
            *) log_warning "$(t invalid_choice)"; sleep 1; continue ;;
        esac
        # Вложенный экран вышел по «0) Назад» — читать нечего.
        if [ "$GODNS_SUBMENU_BACK" = "yes" ]; then continue; fi
        echo -ne "  $(t press_enter_return) "
        read -r || { echo ""; _back; return 0; }
    done
}

# Полное удаление. Единственное, к чему не прикасаемся, — чужие
# сертификаты: они принадлежат goVLESS или goTelegram.
#
# ГРАБЛИ: раньше здесь снимались только служба, хук и /etc/godns. На сервере
# оставались сама команда godns, каталог программы и настройки — оператор
# видел работающее меню и справедливо решал, что ничего не удалилось.
# Прореживание копий удаляет архивы НАВСЕГДА. Сам godns_backup_prune
# спрашивать не может: его молча зовут godns_update_finish и создание
# копии. Поэтому вопрос живёт здесь, у пункта меню, и называет поимённо
# то, что исчезнет, — как это делает опись при удалении goDNS.
prune_backups_ask() {
    local keep="$GODNS_BACKUP_KEEP" files="" f n=0 doomed=()
    files=$(godns_backup_files) || files=""
    if [ -z "$files" ]; then
        log_info "$(tf bk_none "$GODNS_BACKUP_DIR")"
        return 0
    fi
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        n=$((n + 1))
        [ "$n" -le "$keep" ] && continue
        doomed+=("$f")
    done <<EOF
$files
EOF
    if [ "${#doomed[@]}" -eq 0 ]; then
        log_info "$(tf bk_prune_nothing "$n" "$keep")"
        return 0
    fi
    log_warning "$(tf bk_prune_will_remove "${#doomed[@]}" "$keep")"
    for f in "${doomed[@]}"; do echo -e "    ${DIM}$(basename "$f")${NC}"; done
    echo ""
    if ! confirm "$(t bk_prune_confirm)" n; then
        log_info "$(t startup_cancelled)"
        return 0
    fi
    godns_backup_prune "$keep"
}

uninstall_godns() {
    print_header "$(t uninstall_title)"

    # Опись ДО вопроса: человек должен видеть, на что соглашается.
    local -a targets=()
    local p
    for p in "$GODNS_ETC" "$GODNS_DIR" "$GODNS_INSTALLER_DIR" \
             /usr/local/bin/godns \
             "$LE_HOOK_FILE" \
             /etc/systemd/system/godns-cert-reload.path \
             /etc/systemd/system/godns-cert-reload.service \
             "${GODNS_SYSTEMD_DIR}/${GODNS_BACKUP_TIMER}.timer" \
             "${GODNS_SYSTEMD_DIR}/${GODNS_BACKUP_TIMER}.service" \
             "$GODNS_LOGROTATE_CONF" "$GODNS_LOG_TMPFILES" \
             "${GODNS_LOG_UNIT_DIR}/${GODNS_LOG_ROT_UNIT}.timer" \
             "${GODNS_LOG_UNIT_DIR}/${GODNS_LOG_SWEEP_UNIT}.timer" \
             "${GODNS_STATS_UNIT_DIR}/${GODNS_STATS_UNIT}.timer" \
             "${GODNS_STATS_UNIT_DIR}/${GODNS_STATS_UNIT}.service" \
             "${GODNS_FILTERS_UNIT_DIR}/${GODNS_FILTERS_UNIT}.timer" \
             "${GODNS_FILTERS_UNIT_DIR}/${GODNS_FILTERS_UNIT}.service" \
             /etc/systemd/system/godns-ipcert.timer \
             /etc/systemd/system/godns-ipcert.service \
             "${GODNS_SNI_UNIT_DIR:-/etc/systemd/system}/${GODNS_SNI_UNIT:-godns-sni}.service" \
             "${GODNS_WARP_RSYSLOG_CONF:-/etc/rsyslog.d/99-godns-warp-silence.conf}" \
             "$GODNS_STATS_TMPFILES" "$GODNS_STATS_DIR" \
             "$GODNS_LOG_DIR"; do
        [ -e "$p" ] && targets+=("$p")
    done

    echo -e "  ${DIM}$(t uninstall_will_remove)${NC}"
    for p in "${targets[@]:-}"; do [ -n "$p" ] && echo -e "    ${DIM}${p}${NC}"; done
    echo -e "    ${DIM}$(t uninstall_will_remove_svc)${NC}"
    # Бот и панель снимаются вместе с goDNS, но в описи их не было: она
    # перечисляла пути и «служба dnsdist», а Telegram-бот с его отдельным
    # пользователем и веб-панель с её адресом человек в этом списке не
    # видел. Подтверждать снос надо, зная, что именно исчезнет.
    if godns_bot_installed 2>/dev/null; then
        echo -e "    ${DIM}$(tf uninstall_will_remove_bot "$GODNS_BOT_USER")${NC}"
    fi
    if webui_installed 2>/dev/null; then
        echo -e "    ${DIM}$(t uninstall_will_remove_web)${NC}"
    fi
    echo ""
    log_success "$(t uninstall_keeps_cert)"
    echo ""

    typed_confirm "$(t uninstall_word)" "$(t uninstall_type)" \
        || { log_info "$(t startup_cancelled)"; return 0; }

    # Предложить копию настроек: путь и апстримы восстанавливать вручную
    # дороже, чем нажать «да».
    if [ -f "$GODNS_CONFIG" ] && confirm "$(t uninstall_backup_ask)" y; then
        # Метка — чтобы копия перед удалением опознавалась в списке спустя
        # месяцы. stdout гасим: путь к архиву godns_backup_create печатает
        # в stdout как возвращаемое значение, а человеку его уже показал
        # log_success — второй раз, голой строкой, он только мешает.
        # Сообщение о копии — только СНЯВ её. Безусловная печать означала,
        # что при нехватке места оператор читал «копия лежит там-то» и
        # подтверждал снос, не имея отката.
        if godns_backup_create pre-uninstall >/dev/null; then
            log_dim "$(tf bk_kept_after_uninstall "$GODNS_BACKUP_DIR")"
        else
            log_warning "$(t bk_pre_uninstall_failed)"
        fi
    fi

    engine_uninstall || true

    # Бот и панель — до сноса /opt/godns и /etc/godns: их юниты, сокет и
    # пользователь живут отдельно, и `rm -rf` состояния их не снимет.
    # Оставленный юнит — это failed-служба в systemd навсегда, ровно тот
    # мусор, из-за которого снятие уже однажды признали блокирующим.
    godns_bot_remove --no-ask || true
    webui_remove || true
    if declare -F sni_remove >/dev/null 2>&1; then
        sni_remove || true
    else
        systemctl disable --now godns-sni >/dev/null 2>&1 || true
        rm -f /etc/systemd/system/godns-sni.service 2>/dev/null || true
    fi

    # Хук продления и слежение за сертификатом — наши, снимаем.
    # Через функцию, а не голым `rm -f … || true`: наш файл лежит в ЧУЖОМ
    # каталоге certbot, и если снять его не удалось (только чтение,
    # immutable), молчаливое удаление отрапортует об успехе, а сосед будет
    # вечно исполнять хук, зовущий несуществующую службу.
    certs_remove_renewal_hook || true
    rm -f "${LE_ROOT}/renewal-hooks/pre/50-godns-fw.sh" \
          "${LE_ROOT}/renewal-hooks/post/50-godns-fw.sh" 2>/dev/null || true
    if [ -f "${GODNS_NGINX_ACME_CONF:-/etc/nginx/conf.d/godns-acme.conf}" ]; then
        rm -f "${GODNS_NGINX_ACME_CONF:-/etc/nginx/conf.d/godns-acme.conf}" 2>/dev/null || true
        if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then
            systemctl reload nginx >/dev/null 2>&1 || true
        fi
    fi
    rm -rf "${GODNS_ACME_WEBROOT:-/var/lib/godns/acme-webroot}" /var/lib/godns/acme 2>/dev/null || true
    if [ -f "${GODNS_WARP_RSYSLOG_CONF:-/etc/rsyslog.d/99-godns-warp-silence.conf}" ]; then
        rm -f "${GODNS_WARP_RSYSLOG_CONF:-/etc/rsyslog.d/99-godns-warp-silence.conf}" 2>/dev/null || true
        if command -v systemctl >/dev/null 2>&1; then
            systemctl reload-or-restart rsyslog >/dev/null 2>&1 || true
        fi
    fi
    rm -rf "${GODNS_WARP_LOCK:-/run/godns-warp.lock}" 2>/dev/null || true
    if [ ! -x "${GODNS_GOWARP_BIN:-/usr/local/bin/gowarp}" ] \
       && [ ! -f "${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}" ]; then
        rm -f "${GODNS_WARP_APT_LIST:-/etc/apt/sources.list.d/godns-cloudflare-warp.list}" \
              "${GODNS_WARP_APT_KEYRING:-/etc/apt/keyrings/godns-cloudflare-warp.gpg}" 2>/dev/null || true
    fi
    # Unconditional: `list-unit-files` exits 0 even with zero matches, so the
    # old gate never skipped anything. Stop the companion oneshot too, or a
    # reload already triggered by the path unit outlives its unit file.
    systemctl disable --now godns-cert-reload.path >/dev/null 2>&1 || true
    systemctl stop godns-cert-reload.service >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/godns-cert-reload.path \
          /etc/systemd/system/godns-cert-reload.service 2>/dev/null || true

    # Таймер расписания копий — тоже наш. Оставленный включённым, он после
    # удаления /opt/godns-installer падал бы при КАЖДОМ срабатывании: его
    # ExecStart сорсит lib/*.sh из каталога, которого больше нет, — и
    # systemd копил бы failed-юниты на «чистой» машине.
    systemctl disable --now "${GODNS_BACKUP_TIMER}.timer" >/dev/null 2>&1 || true
    systemctl stop "${GODNS_BACKUP_TIMER}.service" >/dev/null 2>&1 || true
    rm -f "${GODNS_SYSTEMD_DIR}/${GODNS_BACKUP_TIMER}.timer" \
          "${GODNS_SYSTEMD_DIR}/${GODNS_BACKUP_TIMER}.service" 2>/dev/null || true
    systemctl daemon-reload >/dev/null 2>&1 || true
    # A oneshot that failed before removal stays as a `not-found failed`
    # phantom in `systemctl --failed` until reset.
    systemctl reset-failed godns-cert-reload.path godns-cert-reload.service \
        "${GODNS_BACKUP_TIMER}.timer" "${GODNS_BACKUP_TIMER}.service" >/dev/null 2>&1 || true

    # Правила ротации, таймеры и tmpfiles — наши файлы, снимаем их сами.
    # Чужие конфиги в /etc/logrotate.d/ и /etc/tmpfiles.d/ не читаем и не
    # трогаем: каталоги аддитивные, соседи там живут своей жизнью.
    godns_logs_remove || true

    # Таймер срезов статистики и автообновления списков — наши, снимаем.
    godns_stats_remove || true
    filters_remove_units || true
    if declare -F ipcert_remove >/dev/null 2>&1; then
        ipcert_remove || true
    else
        systemctl disable --now godns-ipcert.timer >/dev/null 2>&1 || true
        systemctl stop godns-ipcert.service >/dev/null 2>&1 || true
        rm -f /etc/systemd/system/godns-ipcert.timer \
              /etc/systemd/system/godns-ipcert.service 2>/dev/null || true
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl reset-failed godns-ipcert.timer godns-ipcert.service >/dev/null 2>&1 || true
    fi

    _uninstall_firewall
    _uninstall_cron
    _uninstall_cert_group

    # Сами логи — отдельным вопросом. Молча стирать журнал службы нельзя:
    # именно по нему разбирают, почему goDNS пришлось удалять.
    if [ -d "$GODNS_LOG_DIR" ]; then
        if confirm "$(t logs_remove_files_ask)" n; then
            rm -rf "$GODNS_LOG_DIR" 2>/dev/null || true
        else
            log_dim "$(tf logs_remove_files_kept "$GODNS_LOG_DIR")"
        fi
    fi

    # Статистика запросов — тем же отдельным вопросом и по той же причине:
    # история нагрузки может понадобиться уже после удаления.
    if [ -d "$GODNS_STATS_DIR" ]; then
        if confirm "$(t stats_remove_file_ask)" n; then
            rm -rf "$GODNS_STATS_DIR" 2>/dev/null || true
        else
            log_dim "$(tf stats_remove_file_kept "$GODNS_STATS_DIR")"
        fi
    fi

    rm -f "${GODNS_ETC}/github.env" "${GODNS_ETC}/setup.json" \
          "${GODNS_UPDATE_STATUS_FILE:-/run/godns-self-update.json}" \
          "${GODNS_BOT_UPDATED_FILE:-${GODNS_BOT_STATE:-/opt/godns/bot/state}/updated.json}" \
          /run/godns-bot-updated.json 2>/dev/null || true
    rm -rf "$GODNS_ETC" "$GODNS_DIR" 2>/dev/null || true

    # Временные файлы. Уборка по EXIT их не гарантирует: подстановка $(…)
    # плодила файлы в подоболочках (историческое имя без PID), а процесс,
    # убитый kill -9, не убирает ничего. На живом стенде после одной
    # установки осталось 26 сирот /tmp/godns.* — и лежали бы до перезагрузки.
    # Удаление — последний шанс подмести весь наш неймспейс. Имена строго
    # наши: godns.* и godns-progress.*; чужой godns-cleanup.* не трогаем —
    # это скрипт финальной уборки, свой удалит себя сам.
    rm -f /tmp/godns.* /tmp/godns-progress.* 2>/dev/null || true

    log_success "$(t uninstall_done)"

    # Каталог программы и обёртку сносим ПОСЛЕДНИМИ и чужими руками: bash
    # дочитывает скрипт по мере выполнения, и удаление файла из-под себя
    # обрывает его на середине.
    #
    # mktemp, а не предсказуемое имя с $$: PID угадываем, /tmp общий, и
    # заранее подложенный симлинк /tmp/godns-cleanup.<pid> заставил бы root
    # писать скрипт СКВОЗЬ симлинк в чужой файл. mktemp создаёт файл с
    # O_EXCL и правами 0600 — по симлинку он не пойдёт.
    local cleanup=""
    cleanup=$(mktemp /tmp/godns-cleanup.XXXXXX) || cleanup=""
    if [ -z "$cleanup" ]; then
        # /tmp недоступен — каталог программы остаётся, но небезопасную
        # запись по предсказуемому имени не делаем ни при каких условиях.
        exit 0
    fi
    {
        printf '%s\n' '#!/bin/sh'
        printf 'sleep 1\n'
        printf 'rm -rf %s /usr/local/bin/godns\n' "$GODNS_INSTALLER_DIR"
        printf 'rm -f "$0"\n'
    } > "$cleanup"
    chmod +x "$cleanup"
    setsid "$cleanup" >/dev/null 2>&1 &
    exit 0
}

# Закрыть порты, которые открывали мы.
_uninstall_firewall() {
    local _fn="" p="" raw_bip="" raw_bip6="" bip="" bip6=""
    if declare -F godns_fw_remove_all >/dev/null 2>&1; then
        _fn="godns_fw_remove_all"
        "$_fn" || true
        return 0
    fi
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    bip=$(godns_bind_ip) || bip=""
    bip6=$(godns_bind_ip6) || bip6=""
    case "$bip" in none|NONE|off|OFF) bip=""; raw_bip="none" ;; esac
    case "$bip6" in none|NONE|off|OFF|all|ALL|'*'|'::') bip6="" ;; esac
    for p in "$(config_get doh_port "")" "$(config_get dot_port "")"; do
        valid_port "$p" || continue
        if [ -n "$bip" ] || [ "$raw_bip" = "none" ]; then
            if valid_ip4 "$bip"; then
                godns_fw_close "$p" "$bip"
            fi
            if valid_ip6 "$bip6"; then
                godns_fw_close "$p" "$bip6"
            fi
        else
            if valid_ip6 "$bip6"; then
                godns_fw_close "$p" "$bip6"
            fi
            if { [ "$p" = "443" ] || [ "$p" = "80" ]; } && godns_neighbour_present >/dev/null 2>&1; then
                continue
            fi
            if ! port_in_use_on_ip "$p" ""; then
                godns_fw_close "$p"
            fi
        fi
    done
    return 0
}

# Снять крон-строку продления, если её добавляли мы (при выпуске своего
# сертификата). Чужие строки не трогаем.
#
# ГРАБЛИ: фильтр по подстроке «certbot renew --quiet» сносил и ЧУЖУЮ строку
# — у goVLESS/оператора она отличается только хвостом («--deploy-hook …»),
# и после удаления goDNS чужое автопродление тихо умирало; поломка всплыла
# бы при следующем перевыпуске, до 60 дней спустя. Поэтому наша строка
# помечена маркером «# goDNS» (certs_enable_autorenew), и удаляется ТОЛЬКО
# строка с маркером. Строку без маркера (старые установки) не трогаем:
# лишний «certbot renew» безвреден, а снесённый чужой — нет.
_uninstall_cron() {
    command -v crontab >/dev/null 2>&1 || return 0
    [ "$(config_get cert_owned_by_godns "no")" = "yes" ] || return 0
    crontab -l 2>/dev/null | grep -qF "certbot renew --quiet # goDNS" || return 0
    crontab -l 2>/dev/null | grep -vF "certbot renew --quiet # goDNS" | crontab - 2>/dev/null \
        && log_dim "$(t uninstall_cron_removed)"
    return 0
}

# Вернуть права на каталоги Let's Encrypt, если после нас группа ssl-cert
# больше никому не нужна. Сами сертификаты не трогаем — только режим
# каталогов, который меняли мы.
_uninstall_cert_group() {
    local others="0" def_chmod="y"
    getent group ssl-cert >/dev/null 2>&1 || return 0
    if id -nG _dnsdist 2>/dev/null | tr ' ' '\n' | grep -qx 'ssl-cert'; then
        if command -v gpasswd >/dev/null 2>&1; then
            gpasswd -d _dnsdist ssl-cert >/dev/null 2>&1 || true
        fi
    fi
    others=$(getent group ssl-cert | cut -d: -f4 | tr ',' '\n' | grep -v '^$' | grep -v '^_dnsdist$' | wc -l) || others="0"
    others=$(printf '%s' "$others" | tr -d ' ')
    if [ "${others:-0}" -gt 0 ]; then
        log_dim "$(tf uninstall_group_kept "$others")"
        return 0
    fi
    if godns_neighbour_present >/dev/null 2>&1; then
        def_chmod="n"
    fi
    if confirm "$(t uninstall_group_ask)" "$def_chmod"; then
        chmod 0700 "${LE_ROOT}/live" "${LE_ROOT}/archive" 2>/dev/null || true
        chgrp root "${LE_ROOT}/live" "${LE_ROOT}/archive" 2>/dev/null || true
        log_dim "$(t uninstall_group_restored)"
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# UNIFIED WEB PANEL ACCESS SCREEN & PASSWORD HELPERS (v1.1.0)
# ═══════════════════════════════════════════════════════════════════════
_webui_password_file_path() {
    printf '%s' "${GODNS_WEB_PASSWORD_FILE:-${GODNS_ETC:-/etc/godns}/webui/password.json}"
}

_webui_password_status_tsv() {
    local pwf=""
    pwf=$(_webui_password_file_path)
    GODNS_PWF="$pwf" python3 - <<'PWST' 2>/dev/null || printf 'no\tadmin\t—\n'
import json, os, re, sys
p = os.environ.get("GODNS_PWF", "")
login_re = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
hex_salt = re.compile(r"^(?:[0-9a-f]{2}){8,64}$")
hex_hash = re.compile(r"^(?:[0-9a-f]{2}){16,64}$")
try:
    with open(p, "r", encoding="utf-8") as fh:
        rec = json.load(fh)
    login = str(rec.get("login") or "")
    algo = str(rec.get("algo") or "")
    salt = str(rec.get("salt") or "")
    digest = str(rec.get("hash") or "")
    upd = str(rec.get("updated") or "")[:10]
    if login_re.fullmatch(login) and algo in ("scrypt", "pbkdf2") and hex_salt.fullmatch(salt) and hex_hash.fullmatch(digest):
        sys.stdout.write("yes\t%s\t%s\n" % (login, upd or "—"))
        raise SystemExit(0)
except Exception:
    pass
sys.stdout.write("no\tadmin\t—\n")
PWST
    return 0
}

_webui_write_password_stdin() {
    local login="${1:-admin}" pwf="" srv=""
    pwf=$(_webui_password_file_path)
    for srv in "${GODNS_WEBUI_DIR:-/opt/godns/web}/server.py" "${GODNS_WEBUI_SRC:-}/server.py"; do
        if [ -n "$srv" ] && [ -f "$srv" ] && grep -q -- '--set-password' "$srv" 2>/dev/null; then
            if GODNS_ETC="${GODNS_ETC:-/etc/godns}" \
               GODNS_CONFIG="$GODNS_CONFIG" \
               GODNS_WEB_PASSWORD_FILE="$pwf" \
               python3 "$srv" --set-password "--login=${login}" >/dev/null 2>&1; then
                config_set webui_login "$login" 2>/dev/null || true
                config_set webui_password_pending "no" 2>/dev/null || true
                return 0
            fi
        fi
    done

    GODNS_PWF="$pwf" GODNS_PW_LOGIN="$login" python3 - 3<&0 <<'PWW' || return 1
import datetime, hashlib, json, os, re, sys, tempfile

pwf = os.environ["GODNS_PWF"]
login = os.environ.get("GODNS_PW_LOGIN", "admin").strip() or "admin"
if not re.fullmatch(r"^[A-Za-z0-9_.-]{3,32}$", login):
    raise SystemExit(2)
with os.fdopen(3, "r", encoding="utf-8") as pw_fh:
    password = pw_fh.readline().rstrip("\n").rstrip("\r")
if not (12 <= len(password) <= 128):
    raise SystemExit(3)

raw = password.encode("utf-8")
salt = os.urandom(16)
now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
if hasattr(hashlib, "scrypt"):
    dk = hashlib.scrypt(raw, salt=salt, n=16384, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024)
    rec = {
        "login": login,
        "algo": "scrypt",
        "salt": salt.hex(),
        "hash": dk.hex(),
        "n": 16384,
        "r": 8,
        "p": 1,
        "updated": now_iso,
    }
else:
    dk = hashlib.pbkdf2_hmac("sha256", raw, salt, 600000, dklen=32)
    rec = {
        "login": login,
        "algo": "pbkdf2",
        "salt": salt.hex(),
        "hash": dk.hex(),
        "rounds": 600000,
        "updated": now_iso,
    }

parent = os.path.dirname(pwf) or "."
os.makedirs(parent, mode=0o700, exist_ok=True)
try:
    os.chmod(parent, 0o700)
except OSError:
    pass
fd, tmp = tempfile.mkstemp(dir=parent, prefix=".pw.")
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, pwf)
    try:
        dfd = os.open(parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass
except Exception:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PWW
    config_set webui_login "$login" 2>/dev/null || true
    config_set webui_password_pending "no" 2>/dev/null || true
    return 0
}

_webui_print_issued_credentials() {
    local login="$1" pw="$2" pwf=""
    WEBUI_PASSWORD_JUST_ISSUED="yes"
    pwf=$(_webui_password_file_path)
    echo ""
    print_rule
    echo -e "  ${GREEN}${BOLD}$(t webui_p_issued_hdr)${NC}"
    kv_row "$(t webui_p_issued_login)" "${WHITE}${login}${NC}" 16
    kv_row "$(t webui_p_issued_pass)"  "${CYAN}${BOLD}${pw}${NC}" 16
    echo -e "  ${DIM}$(tf webui_p_issued_note "$pwf")${NC}"
    print_rule
    return 0
}

cli_webui_ensure_initial_password() {
    local st_line="" pset="" dom="" cert="" gen_pw="" _fn=""
    if declare -F webui_issue_pending_password >/dev/null 2>&1; then
        _fn="webui_issue_pending_password"
        "$_fn" || true
    fi
    st_line=$(_webui_password_status_tsv)
    pset="${st_line%%$'\t'*}"
    if [ "$pset" = "yes" ]; then
        return 0
    fi
    dom=$(config_get domain "") || dom=""
    cert=$(config_get cert_path "") || cert=""
    if [ -z "$dom" ] || [ -z "$cert" ]; then
        config_set webui_password_pending "yes" 2>/dev/null || true
        return 0
    fi
    gen_pw=$(random_path 20) || gen_pw=""
    [ "${#gen_pw}" -ge 12 ] || return 1
    if printf '%s\n' "$gen_pw" | _webui_write_password_stdin "admin"; then
        _webui_print_issued_credentials "admin" "$gen_pw"
    fi
    return 0
}

cli_webui_detect_ssh_port() {
    local p="" cfg="/etc/ssh/sshd_config"
    if [ -n "${SSH_CONNECTION:-}" ]; then
        p=$(printf '%s' "$SSH_CONNECTION" | awk '{print $4}')
    fi
    if [ -z "$p" ] && [ -r "$cfg" ]; then
        p=$(awk '/^[[:space:]]*Port[[:space:]]+[0-9]+/{print $2; exit}' "$cfg" 2>/dev/null) || p=""
    fi
    case "$p" in ''|*[!0-9]*) p="22" ;; esac
    printf '%s' "$p"
    return 0
}

cli_webui_bot_admins_count() {
    local envf="" _fnb=""
    if declare -F _webui_bot_admins_count >/dev/null 2>&1; then
        _fnb="_webui_bot_admins_count"
        "$_fnb" 2>/dev/null || true
        return 0
    fi
    envf="${GODNS_BOT_ENV_FILE:-${GODNS_ETC:-/etc/godns}/bot.env}"
    [ -r "$envf" ] || { printf '0'; return 0; }
    GODNS_BENV="$envf" python3 - <<'BPY' 2>/dev/null || printf '0'
import os, re, sys
p = os.environ.get("GODNS_BENV", "")
env = {}
try:
    for line in open(p, encoding="utf-8", errors="ignore"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
except OSError:
    pass
if not (env.get("BOT_TOKEN") or env.get("TOKEN")):
    sys.stdout.write("0")
    raise SystemExit(0)
for key in ("ADMIN_IDS", "ALLOWED_IDS", "ADMIN_ID", "CHAT_ID"):
    raw = env.get(key, "")
    ids = [x for x in re.split(r"[,\s]+", raw) if x.isdigit()]
    if ids:
        sys.stdout.write(str(len(set(ids))))
        raise SystemExit(0)
sys.stdout.write("0")
BPY
    return 0
}

cli_webui_access_screen() {
    local dom="" cert="" url="" local_p="" wbip="" pub_en="" trust_tun=""
    local svc_txt="" cert_days="" cert_iso="" cert_when="" cert_txt=""
    local pw_tsv="" pw_set="" pw_rest="" pw_login="" pw_upd="" pw_txt=""
    local https_badge="" adm_cnt="0" tg_txt="" mini_txt=""
    local ssh_p="22" ssh_ip="" ssh_flag="" tok="" step2_url="" notok_txt=""

    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
    if [ "$(config_get webui_password_pending "no")" = "yes" ]; then
        cli_webui_ensure_initial_password || true
    fi

    # If web-backend's upgraded webui_show_access (with password.json awareness)
    # is loaded from lib/webui.sh, delegate directly so there is one source of truth.
    if declare -F webui_show_access >/dev/null 2>&1 \
       && grep -q 'password\.json' "${SCRIPT_DIR}/lib/webui.sh" 2>/dev/null; then
        webui_show_access
        return $?
    fi

    print_header "$(t webui_p_scr_title)"

    wbip=$(config_get webui_bind_ip "") || wbip=""
    case "$wbip" in
        all|ALL|'*'|0.0.0.0|'::') wbip="0.0.0.0" ;;
        '')
            wbip=$(godns_bind_ip) || wbip=""
            [ -n "$wbip" ] || wbip="0.0.0.0"
            ;;
    esac

    if webui_installed; then
        if webui_running; then
            svc_txt="${GREEN}● $(tf webui_p_svc_active "$wbip")${NC}"
        else
            svc_txt="${YELLOW}○ $(t webui_p_svc_stopped)${NC}"
        fi
    else
        svc_txt="${DIM}○ $(t webui_p_svc_absent)${NC}"
    fi
    kv_row "$(t webui_p_lbl_service)" "$svc_txt" 20

    dom=$(config_get domain "") || dom=""
    cert=$(config_get cert_path "") || cert=""
    if [ -n "$dom" ] && [ -n "$cert" ] && [ -f "$cert" ]; then
        cert_days=$(certs_days_left "$cert" 2>/dev/null) || cert_days="?"
        cert_iso=$(certs_expiry_iso "$cert" 2>/dev/null) || cert_iso=""
        cert_when=$(domain_date_human "$cert_iso")
        cert_txt="${GREEN}●${NC} ${WHITE}${dom}${NC} ${DIM}($(tf dash_cert_until "${cert_when:-?}" "${cert_days:-?}"))${NC}"
    else
        cert_txt="${DIM}○ $(t webui_access_url_none)${NC}"
    fi
    kv_row "$(t webui_p_lbl_cert)" "$cert_txt" 20

    pub_en=$(config_get webui_public_enabled "yes") || pub_en="yes"
    if [ "$pub_en" = "no" ]; then
        https_badge="${RED}[$(t webui_p_https_off)]${NC}"
    else
        https_badge="${GREEN}[$(t webui_p_https_on)]${NC}"
    fi
    echo ""
    echo -e "  ${DIM}── $(t webui_p_sec_https) ──${NC}  ${https_badge}"

    url=$(webui_url) || url=""
    if [ -n "$url" ] && [ "$pub_en" != "no" ]; then
        kv_row "$(t webui_p_lbl_url)" "${CYAN}${BOLD}${url}${NC}" 20
    elif [ -n "$url" ]; then
        kv_row "$(t webui_p_lbl_url)" "${DIM}${url} ($(t webui_p_pub_off_badge))${NC}" 20
    else
        kv_row "$(t webui_p_lbl_url)" "${DIM}$(t webui_access_url_none)${NC}" 20
    fi

    pw_tsv=$(_webui_password_status_tsv)
    pw_set="${pw_tsv%%$'\t'*}"; pw_rest="${pw_tsv#*$'\t'}"
    pw_login="${pw_rest%%$'\t'*}"; pw_upd="${pw_rest#*$'\t'}"
    if [ "$pw_set" = "yes" ]; then
        pw_txt="${GREEN}●${NC} $(tf webui_p_pw_active "$pw_login" "$pw_upd")"
    else
        pw_txt="${YELLOW}○${NC} ${DIM}$(t webui_p_pw_missing)${NC}"
    fi
    kv_row "$(t webui_p_lbl_pw)" "$pw_txt" 20

    if godns_bot_installed 2>/dev/null; then
        adm_cnt=$(cli_webui_bot_admins_count) || adm_cnt="0"
        if [ "${adm_cnt:-0}" -gt 0 ] 2>/dev/null; then
            tg_txt="${GREEN}●${NC} $(tf webui_p_tg_active "$adm_cnt")"
        else
            tg_txt="${YELLOW}○${NC} ${DIM}$(t webui_p_tg_unlinked)${NC}"
        fi
    else
        tg_txt="${DIM}○ $(t webui_p_tg_off)${NC}"
    fi
    kv_row "$(t webui_p_lbl_tgcode)" "$tg_txt" 20

    if [ -n "$url" ] && [ "$pub_en" != "no" ] && [ "${adm_cnt:-0}" -gt 0 ] 2>/dev/null; then
        mini_txt="${GREEN}●${NC} $(t webui_p_mini_active)"
    else
        mini_txt="${DIM}○ $(t webui_p_mini_wait)${NC}"
    fi
    kv_row "$(t webui_p_lbl_miniapp)" "$mini_txt" 20

    echo ""
    echo -e "  ${DIM}── $(t webui_p_sec_tunnel) ──${NC}"
    local_p=$(config_get webui_local_port "8642") || local_p="8642"
    [ -n "$local_p" ] || local_p="8642"
    if declare -F godns_public_ip >/dev/null 2>&1; then
        ssh_ip=$(godns_public_ip 2>/dev/null) || ssh_ip=""
    else
        ssh_ip=$(godns_effective_server_ip 2>/dev/null) || ssh_ip=""
    fi
    if [ -n "$ssh_ip" ] && valid_ip4 "$ssh_ip" && ! godns_ip_is_public "$ssh_ip" && [ -n "$dom" ]; then
        ssh_ip="$dom"
    fi
    [ -n "$ssh_ip" ] || ssh_ip="${dom:-<SERVER_IP>}"
    ssh_p=$(cli_webui_detect_ssh_port) || ssh_p="22"
    if [ "$ssh_p" != "22" ]; then
        ssh_flag="-p ${ssh_p} "
    fi
    kv_row "$(t webui_p_lbl_step1)" "${WHITE}ssh ${ssh_flag}-L ${local_p}:127.0.0.1:${local_p} root@${ssh_ip}${NC}" 20

    trust_tun=$(config_get webui_trust_tunnel "no") || trust_tun="no"
    if [ -r "${GODNS_WEBUI_TOKEN_FILE:-}" ]; then
        tok=$(cat "$GODNS_WEBUI_TOKEN_FILE" 2>/dev/null) || tok=""
    fi
    if [ "$trust_tun" = "yes" ]; then
        step2_url="http://127.0.0.1:${local_p}/"
        notok_txt="${GREEN}$(t webui_p_notoken_yes)${NC}"
    else
        if [ -n "$tok" ]; then
            step2_url="http://127.0.0.1:${local_p}/?token=${tok}"
        else
            step2_url="http://127.0.0.1:${local_p}/?token=<${GODNS_WEBUI_TOKEN_FILE:-/etc/godns/webui/token}>"
        fi
        notok_txt="${DIM}$(tf webui_p_notoken_no "${GODNS_WEBUI_TOKEN_FILE:-/etc/godns/webui/token}")${NC}"
    fi
    kv_row "$(t webui_p_lbl_step2)"   "${CYAN}${step2_url}${NC}" 20
    kv_row "$(t webui_p_lbl_notoken)" "$notok_txt" 20
    return 0
}

cli_webui_install() {
    webui_install || return 1
    cli_webui_ensure_initial_password || true
    cli_webui_access_screen
    return 0
}

cli_webui_autodeploy() {
    if ! webui_install; then
        return 1
    fi
    cli_webui_ensure_initial_password || true
    cli_webui_access_screen || true
    return 0
}

cli_webui_reset_password() {
    local pw_tsv="" pw_rest="" cur_login="admin" login="" new_pw="" _fnl="" _fnr=""

    print_header "$(t webui_p_reset_title)"
    pw_tsv=$(_webui_password_status_tsv)
    pw_rest="${pw_tsv#*$'\t'}"
    cur_login="${pw_rest%%$'\t'*}"
    [ -n "$cur_login" ] || cur_login="admin"

    echo -ne "  $(tf webui_p_login_ask "$cur_login") " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    login=$(printf '%s' "$GODNS_REPLY" | tr -d '[:space:]')
    [ -n "$login" ] || login="$cur_login"
    if [[ ! "$login" =~ ^[A-Za-z0-9_.-]{3,32}$ ]]; then
        log_error "$(t webui_p_login_bad)"
        return 1
    fi

    if [ "$login" != "$cur_login" ] && declare -F webui_set_login >/dev/null 2>&1; then
        _fnl="webui_set_login"
        "$_fnl" "$login" || true
    fi

    echo -ne "  $(t webui_p_pass_ask) " >&2
    godns_read_line || { echo "" >&2; log_info "$(t startup_cancelled)"; return 1; }
    new_pw="$GODNS_REPLY"
    if [ -z "$new_pw" ]; then
        if declare -F webui_reset_password >/dev/null 2>&1; then
            _fnr="webui_reset_password"
            "$_fnr" "$login"
            return $?
        fi
        new_pw=$(random_path 20) || new_pw=""
    fi
    if [ "${#new_pw}" -lt 12 ] || [ "${#new_pw}" -gt 128 ]; then
        log_error "$(t webui_p_pass_short)"
        return 1
    fi
    if ! printf '%s\n' "$new_pw" | _webui_write_password_stdin "$login"; then
        log_error "$(t webui_p_pass_write_err)"
        return 1
    fi
    _webui_print_issued_credentials "$login" "$new_pw"
    return 0
}

cli_webui_toggle_public() {
    local cur="" next="" _fnp=""
    if declare -F webui_toggle_public >/dev/null 2>&1; then
        _fnp="webui_toggle_public"
        "$_fnp"
        return $?
    fi
    cur=$(config_get webui_public_enabled "yes") || cur="yes"
    if [ "$cur" = "no" ]; then
        next="yes"
    else
        next="no"
    fi
    config_set webui_public_enabled "$next" || return 1
    if webui_installed; then
        webui_restart >/dev/null 2>&1 || true
    fi
    if [ "$next" = "yes" ]; then
        log_success "$(t webui_p_pub_enabled_msg)"
    else
        log_success "$(t webui_p_pub_disabled_msg)"
    fi
    return 0
}

cli_webui_toggle_trust_tunnel() {
    local cur="" next="" _fnt=""
    if declare -F webui_toggle_trust_tunnel >/dev/null 2>&1; then
        _fnt="webui_toggle_trust_tunnel"
        "$_fnt"
        return $?
    fi
    cur=$(config_get webui_trust_tunnel "no") || cur="no"
    if [ "$cur" = "yes" ]; then
        next="no"
    else
        next="yes"
    fi
    config_set webui_trust_tunnel "$next" || return 1
    if [ "$next" = "yes" ]; then
        log_success "$(t webui_p_tun_enabled_msg)"
    else
        log_success "$(t webui_p_tun_disabled_msg)"
    fi
    return 0
}

cli_webui_rotate_path_ask() {
    if typed_confirm "$(t webui_newpath_word)" "$(t webui_newpath_warn)"; then
        webui_rotate_panel_path
        return $?
    fi
    log_info "$(t startup_cancelled)"
    return 0
}

cli_webui_remove_ask() {
    if confirm "$(t webui_remove_ask)" n; then
        webui_remove
        return $?
    fi
    log_info "$(t startup_cancelled)"
    return 0
}

# ── Раздел 5: удалённое управление ──────────────────────────────────────
submenu_remote() {
    local bot_st="" web_st="" pw_tsv="" pw_set="" pw_rest="" pw_login="" pw_badge=""
    local pub_en="" pub_port="" pub_badge="" tun_en="" tun_badge="" choice=""
    while true; do
        _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
        print_header "$(t menu_remote)"
        if godns_bot_installed 2>/dev/null; then
            if godns_bot_running; then
                bot_st="${GREEN}$(t state_running)${NC}"
            else
                bot_st="${YELLOW}$(t state_stopped)${NC}"
            fi
        else
            bot_st="${DIM}$(t state_not_installed)${NC}"
        fi
        web_st="${DIM}$(webui_status_line 2>/dev/null || t state_not_installed)${NC}"

        pw_tsv=$(_webui_password_status_tsv 2>/dev/null) || pw_tsv="no"$'\t'"admin"$'\t'"—"
        pw_set="${pw_tsv%%$'\t'*}"; pw_rest="${pw_tsv#*$'\t'}"
        pw_login="${pw_rest%%$'\t'*}"
        if [ "$pw_set" = "yes" ]; then
            pw_badge="${GREEN}$(tf webui_p_pw_set_badge "$pw_login")${NC}"
        else
            pw_badge="${DIM}$(t webui_p_pw_unset_badge)${NC}"
        fi

        pub_en=$(config_get webui_public_enabled "yes") || pub_en="yes"
        pub_port=$(config_get webui_port "9445") || pub_port="9445"
        [ -n "$pub_port" ] || pub_port="9445"
        if [ "$pub_en" = "no" ]; then
            pub_badge="${DIM}$(t webui_p_pub_off_badge)${NC}"
        else
            pub_badge="${GREEN}$(tf webui_p_pub_on_badge "$pub_port")${NC}"
        fi

        tun_en=$(config_get webui_trust_tunnel "no") || tun_en="no"
        if [ "$tun_en" = "yes" ]; then
            tun_badge="${GREEN}$(t webui_p_tun_trust_on)${NC}"
        else
            tun_badge="${DIM}$(t webui_p_tun_trust_off)${NC}"
        fi

        echo -e "  ${DIM}── $(t menu_remote_bot) ──${NC}  ${bot_st}"
        echo -e "  ${CYAN} 1)${NC} $(t bot_menu_install)"
        echo -e "  ${CYAN} 2)${NC} $(t bot_menu_status)"
        echo -e "  ${CYAN} 3)${NC} $(t bot_menu_claim)"
        echo -e "  ${CYAN} 4)${NC} $(t bot_menu_admins)"
        echo -e "  ${CYAN} 5)${NC} $(t bot_menu_restart)"
        echo -e "  ${CYAN} 6)${NC} $(t bot_menu_logs)"
        echo -e "  ${CYAN} 7)${NC} ${RED}$(t bot_menu_remove)${NC}"
        echo -e "  ${DIM}── $(t menu_remote_web) ──${NC}  ${web_st}"
        echo -e "  ${CYAN} 8)${NC} $(t webui_menu_install)"
        echo -e "  ${CYAN} 9)${NC} $(t webui_p_menu_access)"
        echo -e "  ${CYAN}10)${NC} $(t webui_p_menu_reset_pw)   ${DIM}[${NC}${pw_badge}${DIM}]${NC}"
        echo -e "  ${CYAN}11)${NC} $(t webui_p_menu_public)   ${DIM}[${NC}${pub_badge}${DIM}]${NC}"
        echo -e "  ${CYAN}12)${NC} $(t webui_p_menu_trust_tun)   ${DIM}[${NC}${tun_badge}${DIM}]${NC}"
        echo -e "  ${CYAN}13)${NC} $(t webui_menu_restart)"
        echo -e "  ${CYAN}14)${NC} $(t webui_menu_newpath)"
        echo -e "  ${CYAN}15)${NC} ${RED}$(t webui_menu_remove)${NC}"
        echo -e "  ${CYAN} 0)${NC} $(t back)"
        echo ""
        read -rp "  ▸ " choice || { echo ""; _back; return; }
        GODNS_SUBMENU_BACK="no"
        case "$choice" in
            1) run_action godns_bot_setup_wizard ;;
            2) run_action godns_bot_status ;;
            3) run_action godns_bot_claim_code_show ;;
            4) run_action godns_bot_admins_show ;;
            5) run_action godns_bot_restart ;;
            6) run_action godns_bot_logs ;;
            7) run_action godns_bot_remove ;;
            8) run_action cli_webui_install ;;
            9) run_action cli_webui_access_screen ;;
            10) run_action cli_webui_reset_password ;;
            11) run_action cli_webui_toggle_public ;;
            12) run_action cli_webui_toggle_trust_tunnel ;;
            13) run_action webui_restart ;;
            14) run_action cli_webui_rotate_path_ask ;;
            15) run_action cli_webui_remove_ask ;;
            0) _back; return ;;
            *) log_warning "$(t invalid_choice)"; sleep 1; continue ;;
        esac
        if [ "$GODNS_SUBMENU_BACK" = "yes" ]; then continue; fi
        echo -ne "  $(t press_enter_return) "
        read -r || { echo ""; _back; return 0; }
    done
}

submenu_about() {
    print_header "$(t submenu_about_title)"
    echo -e "  ${BOLD}goDNS pro${NC} v${GODNS_VERSION}"
    echo -e "  ${DIM}$(t about_engine): $(engine_name)${NC}"
    echo -e "  ${DIM}$(t about_os): ${OS_PRETTY:-?}${NC}"
    echo ""
    echo -e "  ${DIM}$(t about_caps):${NC}"
    local c
    for c in can_enforce_doh_path can_true_roundrobin can_reload_certs_live has_console; do
        printf '    %s %s\n' "$(pad_label "$c" 24)" "$(engine_cap "$c")"
    done
    echo ""
    print_rule
    echo -e "  ${DIM}dnsdist: powerdns.com  •  goDNS Pro: potap1978${NC}"
    print_rule
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# КВИК-СТАРТ В БРАУЗЕРЕ, САМООБНОВЛЕНИЕ И ХРАНИЛИЩЕ КЛЮЧА GITHUB
# ═══════════════════════════════════════════════════════════════════════
cli_setup_link() {
    local rotate="no" as_json="no" srv_py="" host="" port="" out="" rc=0
    local url="" self_signed="no" fp="" bip="" bip6="" target_ip=""
    local cur_dom="" cur_cm="" parsed="" rest=""
    local -a ipcert_args=() cmd_args=()
    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --new)  rotate="yes"; shift ;;
            --json) as_json="yes"; shift ;;
            *)      shift ;;
        esac
    done

    bip=$(godns_bind_ip 2>/dev/null) || bip=""
    case "$bip" in none|NONE|off|OFF|all|ALL|'*') bip="" ;; esac
    bip6=$(godns_bind_ip6 2>/dev/null) || bip6=""
    case "$bip6" in none|NONE|off|OFF|all|ALL|'*'|'::') bip6="" ;; esac
    if [ -n "$bip" ] && valid_ip "$bip"; then
        target_ip="$bip"
    elif [ -n "$bip6" ] && valid_ip6 "$bip6"; then
        target_ip="$bip6"
    fi

    cur_dom=$(config_get domain "") || cur_dom=""
    cur_cm=$(config_get cert_mode "") || cur_cm=""

    if [ -n "$cur_dom" ] && [ "$cur_cm" != "ip" ]; then
        if declare -F ipcert_ensure_self >/dev/null 2>&1; then
            ipcert_args=()
            [ -n "$target_ip" ] && ipcert_args=(--ip "$target_ip")
            ipcert_ensure_self "${ipcert_args[@]}" >/dev/null 2>&1 || true
        fi
    elif [ "${GODNS_SKIP_ACME:-0}" != "1" ] && declare -F ipcert_issue >/dev/null 2>&1; then
        ipcert_args=(--self-signed-fallback --json)
        [ -n "$target_ip" ] && ipcert_args=(--ip "$target_ip" "${ipcert_args[@]}")
        ipcert_issue "${ipcert_args[@]}" >/dev/null 2>&1 || true
    elif declare -F ipcert_ensure_self >/dev/null 2>&1; then
        ipcert_args=()
        [ -n "$target_ip" ] && ipcert_args=(--ip "$target_ip")
        ipcert_ensure_self "${ipcert_args[@]}" >/dev/null 2>&1 || true
    fi
    if declare -F webui_installed >/dev/null 2>&1 && ! webui_installed 2>/dev/null; then
        if declare -F webui_install >/dev/null 2>&1; then
            webui_install >/dev/null 2>&1 || true
        fi
    elif declare -F webui_running >/dev/null 2>&1 && ! webui_running 2>/dev/null; then
        if declare -F webui_restart >/dev/null 2>&1; then
            webui_restart >/dev/null 2>&1 || true
        fi
    fi

    if declare -F _webui_server_py >/dev/null 2>&1; then
        srv_py=$(_webui_server_py 2>/dev/null) || srv_py=""
    fi
    if [ -z "$srv_py" ] && [ -f "${SCRIPT_DIR}/godns-web/server.py" ]; then
        srv_py="${SCRIPT_DIR}/godns-web/server.py"
    fi
    if [ -z "$srv_py" ] || [ ! -f "$srv_py" ]; then
        if [ "$as_json" = "yes" ]; then
            printf '{"ok":false,"reason":"webui_missing"}\n'
        else
            log_error "$(t setup_link_failed)"
        fi
        return 1
    fi

    if [ -n "$cur_dom" ] && [ "$cur_cm" != "ip" ]; then
        host="$cur_dom"
    elif [ -n "$target_ip" ]; then
        host="$target_ip"
    else
        host=$(config_get cert_host "") || host=""
        if [ -z "$host" ]; then
            host=$(godns_public_ip 2>/dev/null) || host=""
        fi
        if [ -z "$host" ]; then
            host=$(get_server_ip 2>/dev/null) || host=""
        fi
    fi
    port=$(config_get webui_port "9445") || port="9445"
    [ -n "$port" ] || port="9445"

    cmd_args=(--setup-issue)
    [ "$rotate" = "yes" ] && cmd_args+=(--new)
    [ -n "$host" ] && cmd_args+=("--url-host=${host}")
    cmd_args+=("--port=${port}")

    out=$(python3 "$srv_py" "${cmd_args[@]}" 2>/dev/null) || rc=$?
    if [ "$rc" -ne 0 ] || [ -z "$out" ]; then
        if [ "$as_json" = "yes" ]; then
            printf '{"ok":false,"reason":"issue_failed"}\n'
        else
            log_error "$(t setup_link_failed)"
        fi
        return 1
    fi

    if [ "$as_json" = "yes" ]; then
        printf '%s\n' "$out"
        return 0
    fi

    parsed=$(printf '%s' "$out" | python3 -c '
import json, sys
d = json.load(sys.stdin)
ss = "yes" if (d.get("self_signed") or d.get("cert_kind") == "self") else "no"
fp = str(d.get("fingerprint") or d.get("fingerprint_sha256") or "")
sys.stdout.write("%s\t%s\t%s" % (str(d.get("url") or ""), ss, fp))
' 2>/dev/null) || parsed=""
    url="${parsed%%$'\t'*}"
    rest="${parsed#*$'\t'}"
    if [ "$rest" = "$parsed" ]; then
        self_signed="no"
        fp=""
    else
        self_signed="${rest%%$'\t'*}"
        fp="${rest#*$'\t'}"
        [ "$fp" = "$rest" ] && fp=""
    fi
    if [ -z "$url" ]; then
        log_error "$(t setup_link_failed)"
        return 1
    fi

    print_header "$(t setup_link_title)"
    echo -e "  ${DIM}$(t setup_link_url) · $(t setup_link_ttl)${NC}"
    echo -e "  ${CYAN}${BOLD}${url}${NC}"
    if [ "$self_signed" = "yes" ]; then
        log_warning "$(t setup_link_self_warn)"
        if [ -n "$fp" ]; then
            echo -e "  ${DIM}$(t setup_link_fp):${NC} ${WHITE}${fp}${NC}"
        fi
    fi
    if declare -F qr_print >/dev/null 2>&1; then
        qr_print "$url" || true
    fi
    echo -e "  ${DIM}$(t setup_link_rotate_hint)${NC}"
    print_rule
    return 0
}

wizard_entry() {
    local choice=""
    print_header "$(t wiz_entry_title)"
    echo -e "  ${CYAN} 1)${NC} ${BOLD}$(t wiz_entry_browser)${NC}"
    echo -e "  ${DIM}     $(t wiz_entry_browser_hint)${NC}"
    echo -e "  ${CYAN} 2)${NC} $(t wiz_entry_ssh)"
    echo -e "  ${CYAN} 0)${NC} $(t wiz_entry_menu)"
    echo ""
    read -rp "  ▸ " choice || { echo ""; _back; return 0; }
    case "$choice" in
        1|"") run_action cli_setup_link ;;
        2)    run_action wizard_full ;;
        0)    _back; return 0 ;;
        *)    log_warning "$(t invalid_choice)"; return 0 ;;
    esac
    return 0
}

_cli_parse_update_json() {
    python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    if not isinstance(d, dict):
        d = {}
except Exception:
    d = {}
ok = "yes" if d.get("ok") else "no"
reason = str(d.get("reason") or "network").replace("\t", " ").replace("\n", " ")
remote = str(d.get("remote") or "").replace("\t", " ").replace("\n", " ")
sha = str(d.get("short_sha") or "").replace("\t", " ").replace("\n", " ")
avail = "yes" if d.get("update_available") else "no"
same = "yes" if d.get("same_version_new_sha") else "no"
sys.stdout.write("%s\t%s\t%s\t%s\t%s\t%s\n" % (ok, reason, remote, sha, avail, same))
for b in (d.get("whats_new") or []):
    if not isinstance(b, dict):
        continue
    hdr = str(b.get("version") or "") + (" — " + str(b["title"]) if b.get("title") else "")
    if hdr:
        sys.stdout.write("  " + hdr + "\n")
    for it in (b.get("items") or []):
        sys.stdout.write("    • " + str(it) + "\n")
' 2>/dev/null
    return 0
}

cli_update_interactive() {
    local br="" cur="" chk="" ok_flag="" reason="" remote="" short_sha="" avail="" same_sha=""
    local wn="" tok="" parsed="" head_line=""
    print_header "$(t upd_check_title)"
    br=$(godns_update_branch_get)
    cur="${GODNS_VERSION:-0.0.0}"
    kv_row "$(t upd_check_current)" "${WHITE}${cur}${NC}" 17
    kv_row "$(t upd_check_branch)"  "${WHITE}${br}${NC}"  17
    echo ""

    chk=$(godns_update_check --json --branch "$br") || true
    parsed=$(printf '%s' "$chk" | _cli_parse_update_json) || parsed=""
    head_line="${parsed%%$'\n'*}"
    if [ "$head_line" != "$parsed" ]; then wn="${parsed#*$'\n'}"; else wn=""; fi
    IFS=$'\t' read -r ok_flag reason remote short_sha avail same_sha <<< "$head_line"
    ok_flag="${ok_flag:-no}"; reason="${reason:-network}"
    if [ "$ok_flag" != "yes" ]; then
        case "$reason" in
            token_needed)
                log_warning "$(t upd_err_token_needed)"
                if confirm "$(t gh_ask_token_now)" y; then
                    echo -ne "  $(t gh_token_prompt) " >&2
                    if read -rs tok; then
                        echo "" >&2
                        if [ -n "$tok" ] && godns_gh_token_save "$tok"; then
                            log_success "$(t gh_token_saved)"
                            chk=$(godns_update_check --json --branch "$br") || true
                            parsed=$(printf '%s' "$chk" | _cli_parse_update_json) || parsed=""
                            head_line="${parsed%%$'\n'*}"
                            if [ "$head_line" != "$parsed" ]; then wn="${parsed#*$'\n'}"; else wn=""; fi
                            IFS=$'\t' read -r ok_flag reason remote short_sha avail same_sha <<< "$head_line"
                            ok_flag="${ok_flag:-no}"
                        elif [ -n "$tok" ]; then
                            log_error "$(t gh_token_bad)"
                        fi
                    fi
                fi
                ;;
            token_invalid) log_error "$(t upd_err_token_invalid)" ;;
            rate_limit)    log_warning "$(t upd_err_rate_limit)" ;;
            *)             log_error "$(t upd_err_network)" ;;
        esac
        [ "$ok_flag" = "yes" ] || return 0
    fi

    [ -n "$remote" ] || remote="$cur"
    avail="${avail:-no}"; same_sha="${same_sha:-no}"
    kv_row "$(t upd_check_remote)" "${WHITE}${remote}${NC}${short_sha:+ ${DIM}(${short_sha})${NC}}" 17

    if [ "$avail" = "yes" ] || [ "$same_sha" = "yes" ]; then
        log_success "$(tf upd_check_available "$cur" "$remote" "$br" "$short_sha")"
        if [ -n "$wn" ]; then
            echo ""
            printf '%s\n' "$wn"
        fi
        echo ""
        if confirm "$(tf upd_self_confirm "$cur" "$remote" "$br")" y; then
            godns_self_update --branch "$br" --yes || true
        fi
    else
        log_info "$(tf upd_check_up_to_date "$cur" "$br")"
        if confirm "$(tf upd_self_force_confirm "$cur" "$br")" n; then
            godns_self_update --branch "$br" --yes --force || true
        fi
    fi
    return 0
}

cli_github_settings() {
    local choice="" br="" tok_mask="" tok_src="" tok_disp="" new_tok="" new_br=""
    while true; do
        print_header "$(t gh_title)"
        br=$(godns_update_branch_get)
        tok_src=$(godns_gh_token_source)
        tok_mask=$(godns_gh_token_masked 2>/dev/null) || tok_mask=""
        if [ -n "$tok_mask" ]; then
            tok_disp="${GREEN}${tok_mask}${NC} ${DIM}(${tok_src})${NC}"
        else
            tok_disp="${DIM}$(t gh_token_none)${NC}"
        fi
        kv_row "$(t gh_token_lbl)"  "$tok_disp"         17
        kv_row "$(t gh_branch_lbl)" "${WHITE}${br}${NC}" 17
        print_rule
        echo -e "  ${CYAN} 1)${NC} $(t gh_m_set_token)"
        echo -e "  ${CYAN} 2)${NC} $(t gh_m_switch_branch)"
        echo -e "  ${CYAN} 3)${NC} $(t gh_m_clear_token)"
        echo -e "  ${CYAN} 0)${NC} $(t back)"
        echo ""
        read -rp "  ▸ " choice || { echo ""; _back; return 0; }
        case "$choice" in
            1)
                echo -ne "  $(t gh_token_prompt) " >&2
                new_tok=""
                if read -rs new_tok; then
                    echo "" >&2
                    if [ -z "$new_tok" ]; then
                        log_info "$(t startup_cancelled)"
                    elif godns_gh_token_save "$new_tok"; then
                        log_success "$(t gh_token_saved)"
                    else
                        log_error "$(t gh_token_bad)"
                    fi
                fi
                ;;
            2)
                echo -ne "  $(t gh_branch_prompt) " >&2
                new_br=""
                if godns_read_line; then
                    case "$GODNS_REPLY" in
                        1|main) new_br="main" ;;
                        2|dev)  new_br="dev" ;;
                        "")     new_br="" ;;
                        *)      log_warning "$(t invalid_choice)"; new_br="" ;;
                    esac
                    if [ -n "$new_br" ] && godns_update_branch_set "$new_br"; then
                        log_success "$(tf gh_branch_saved "$new_br")"
                    fi
                fi
                ;;
            3)
                godns_gh_token_clear
                log_success "$(t gh_token_cleared)"
                ;;
            0) _back; return 0 ;;
            *) log_warning "$(t invalid_choice)"; sleep 1 ;;
        esac
    done
}

# ═══════════════════════════════════════════════════════════════════════
# NON-INTERACTIVE HEADLESS INSTALLATION (--install-headless)
# ═══════════════════════════════════════════════════════════════════════
cli_install_headless() {
    local bind_ip="${GODNS_HL_BIND_IP:-all}" bind_ip6="${GODNS_HL_BIND_IP6:-none}"
    local doh_port="${GODNS_HL_DOH_PORT:-443}" dot_raw="${GODNS_HL_DOT_PORT:-off}"
    local cert_mode="${GODNS_HL_CERT_MODE:-}" domain="${GODNS_HL_DOMAIN:-}"
    local email="${GODNS_HL_EMAIL:-}" upstreams="${GODNS_HL_UPSTREAMS:-}"
    local policy="${GODNS_HL_POLICY:-fastest}" sni_raw="${GODNS_HL_SNI:-off}"
    local warp_raw="${GODNS_HL_WARP:-off}"
    local opt="" val="" save_bip="" save_bip6="" dot_en="no" dot_port="853"
    local sni_en="no" warp_en="no" rc=0 cur_path="" new_path="" region="" skipped=""
    local rec="" c_dom="" c_cert="" c_key="" c_src="" c_src_txt="" c_use="" picked="no"
    local target_ip="" ip_json="" ip_parsed="" ip_cert="" ip_key="" ip_host="" rest=""
    local sni_reason=""

    while [ "$#" -gt 0 ]; do
        opt="$1"
        case "$opt" in
            -h|--help)
                printf '%s\n' "$(t hl_usage)"
                return 0
                ;;
            --bind-ip=*)   bind_ip="${opt#*=}"; shift ;;
            --bind-ip)     [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; bind_ip="$2"; shift 2 ;;
            --bind-ip6=*)  bind_ip6="${opt#*=}"; shift ;;
            --bind-ip6)    [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; bind_ip6="$2"; shift 2 ;;
            --doh-port=*)  doh_port="${opt#*=}"; shift ;;
            --doh-port)    [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; doh_port="$2"; shift 2 ;;
            --dot-port=*)  dot_raw="${opt#*=}"; shift ;;
            --dot-port)    [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; dot_raw="$2"; shift 2 ;;
            --cert-mode=*) cert_mode="${opt#*=}"; shift ;;
            --cert-mode)   [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; cert_mode="$2"; shift 2 ;;
            --domain=*)    domain="${opt#*=}"; shift ;;
            --domain)      [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; domain="$2"; shift 2 ;;
            --email=*)     email="${opt#*=}"; shift ;;
            --email)       [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; email="$2"; shift 2 ;;
            --upstreams=*) upstreams="${opt#*=}"; shift ;;
            --upstreams)   [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; upstreams="$2"; shift 2 ;;
            --policy=*)    policy="${opt#*=}"; shift ;;
            --policy)      [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; policy="$2"; shift 2 ;;
            --sni=*)       sni_raw="${opt#*=}"; shift ;;
            --sni)         [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; sni_raw="$2"; shift 2 ;;
            --warp=*)      warp_raw="${opt#*=}"; shift ;;
            --warp)        [ "$#" -ge 2 ] || { log_error "$(tf hl_err_missing_val "$opt")"; return 2; }; warp_raw="$2"; shift 2 ;;
            *)
                log_error "$(tf hl_err_unknown_opt "$opt")"
                printf '%s\n' "$(t hl_usage)" >&2
                return 2
                ;;
        esac
    done

    # Strict validation BEFORE touching root/system state (never blocks on read).
    case "$cert_mode" in
        existing|ip|domain) ;;
        *)
            log_error "$(t hl_err_cert_mode)"
            printf '%s\n' "$(t hl_usage)" >&2
            return 2
            ;;
    esac

    domain=$(printf '%s' "$domain" | tr -d '[:space:]' | tr 'A-Z' 'a-z')
    email=$(printf '%s' "$email" | tr -d '[:space:]')
    if [ "$cert_mode" = "domain" ]; then
        if [ -z "$domain" ] || ! valid_domain "$domain"; then
            log_error "$(t hl_err_domain_req)"
            return 2
        fi
    elif [ -n "$domain" ] && ! valid_domain "$domain"; then
        log_error "$(t hl_err_domain_req)"
        return 2
    fi

    if [ -n "$email" ] && ! printf '%s' "$email" | grep -qE '^[^@[:space:]]+@[^@[:space:]]+\.[a-zA-Z]{2,}$'; then
        log_error "$(tf hl_err_email "$email")"
        return 2
    fi

    case "$bind_ip" in
        ""|all|ALL|'*'|0.0.0.0) save_bip="" ;;
        none|NONE|off|OFF)      save_bip="none" ;;
        *)
            if ! valid_ip4 "$bind_ip"; then
                log_error "$(tf hl_err_bind_ip "$bind_ip")"
                return 2
            fi
            save_bip="$bind_ip"
            ;;
    esac

    case "$bind_ip6" in
        ""|none|NONE|off|OFF) save_bip6="none" ;;
        all|ALL|'*'|'::')     save_bip6="all" ;;
        *)
            if ! valid_ip6 "$bind_ip6"; then
                log_error "$(tf hl_err_bind_ip6 "$bind_ip6")"
                return 2
            fi
            save_bip6="$bind_ip6"
            ;;
    esac

    if [ "$save_bip" = "none" ] && [ "$save_bip6" = "none" ]; then
        log_error "$(t hl_err_no_bind)"
        return 2
    fi

    if ! valid_port "$doh_port"; then
        log_error "$(tf hl_err_port "DoH" "$doh_port")"
        return 2
    fi

    case "$dot_raw" in
        ""|off|OFF|no|NO|none|NONE|0)
            dot_en="no"
            dot_port="853"
            ;;
        *)
            if ! valid_port "$dot_raw"; then
                log_error "$(tf hl_err_port "DoT" "$dot_raw")"
                return 2
            fi
            dot_en="yes"
            dot_port="$dot_raw"
            ;;
    esac

    case "$policy" in
        fastest|roundrobin) ;;
        *)
            log_error "$(tf hl_err_policy "$policy")"
            return 2
            ;;
    esac

    case "$sni_raw" in
        on|ON|yes|YES|true|TRUE|1)   sni_en="yes" ;;
        off|OFF|no|NO|false|FALSE|0) sni_en="no" ;;
        *)
            log_error "$(tf hl_err_toggle "--sni" "$sni_raw")"
            return 2
            ;;
    esac

    case "$warp_raw" in
        on|ON|yes|YES|true|TRUE|1)   warp_en="yes" ;;
        off|OFF|no|NO|false|FALSE|0) warp_en="no" ;;
        *)
            log_error "$(tf hl_err_toggle "--warp" "$warp_raw")"
            return 2
            ;;
    esac

    if [ "$sni_en" = "yes" ] && [ "$doh_port" != "443" ]; then
        log_error "$(t hl_err_sni_port)"
        return 2
    fi

    if [ "${GODNS_SKIP_ROOT_CHECK:-0}" != "1" ]; then
        require_root || return 1
    fi

    rc=0
    os_gate || rc=$?
    case "$rc" in
        0|2) ;;
        *)
            log_error "$(t startup_os_refused)"
            return 1
            ;;
    esac

    engine_select "$(config_get engine dnsdist)" || return 1

    # Persist network, port, policy & upstream choices.
    config_set bind_ip "$save_bip" || return 1
    config_set bind_ip6 "$save_bip6" || return 1
    config_set doh_port "$doh_port" || return 1
    config_set dot_enabled "$dot_en" || return 1
    config_set dot_port "$dot_port" || return 1
    config_set policy "$policy" || return 1

    cur_path=$(config_get doh_path "") || cur_path=""
    if [ -z "$cur_path" ]; then
        new_path=$(random_path 12) || new_path=""
        [ -n "$new_path" ] || { log_error "$(t ports_path_gen_failed)"; return 1; }
        config_set doh_path "${new_path#/}" || return 1
    fi

    if [ -z "$upstreams" ]; then
        region=$(prov_geo_hint 2>/dev/null) || region="eu"
        upstreams=$(prov_default_set "$region" 2>/dev/null | tr ' ' ',') || upstreams="cloudflare,quad9,google"
    fi
    upstreams=$(printf '%s' "$upstreams" | tr ' ' ',' | sed -E 's/,+/,/g; s/^,//; s/,$//')
    skipped=$(engine_upstreams_store "$upstreams") || {
        log_error "$(t prov_none_usable)"
        return 1
    }
    [ -n "$skipped" ] && log_warning "$(tf prov_skipped "$skipped")"

    # Configure TLS certificate non-interactively.
    case "$cert_mode" in
        existing)
            certs_discover >/dev/null 2>&1 || true
            picked="no"
            for rec in "${CERT_CANDIDATES[@]:-}"; do
                [ -n "$rec" ] || continue
                c_dom=$(printf '%s' "$rec" | cut -f1)
                c_cert=$(printf '%s' "$rec" | cut -f2)
                c_key=$(printf '%s' "$rec" | cut -f3)
                c_src=$(printf '%s' "$rec" | cut -f4)
                c_use=$(printf '%s' "$rec" | cut -f7)
                [ "$c_use" = "yes" ] || continue
                if [ -n "$domain" ] && [ "$(printf '%s' "$c_dom" | tr 'A-Z' 'a-z')" != "$domain" ]; then
                    continue
                fi
                c_src_txt=$(_certs_render_label "$c_src" 2>/dev/null) || c_src_txt="$c_src"
                config_set domain "$c_dom" || return 1
                config_set cert_mode "domain" || return 1
                config_set cert_host "" || return 1
                config_set cert_path "$c_cert" || return 1
                config_set key_path "$c_key" || return 1
                config_set cert_source "$c_src_txt" || return 1
                config_set cert_owned_by_godns "no" || return 1
                picked="yes"
                break
            done
            if [ "$picked" != "yes" ]; then
                log_error "$(t hl_err_no_cert)"
                return 1
            fi
            ;;
        ip)
            if valid_ip4 "$save_bip"; then
                target_ip="$save_bip"
            elif valid_ip6 "$save_bip6"; then
                target_ip="$save_bip6"
            elif declare -F godns_public_ip >/dev/null 2>&1; then
                target_ip=$(godns_public_ip 2>/dev/null) || target_ip=""
            else
                target_ip=$(get_server_ip 2>/dev/null) || target_ip=""
            fi
            if [ -z "$target_ip" ] || ! valid_ip "$target_ip"; then
                log_error "$(t hl_err_ipcert_ip)"
                return 1
            fi
            if ! declare -F ipcert_issue >/dev/null 2>&1; then
                log_error "$(t ipcert_unavailable)"
                return 1
            fi
            ip_json=$(ipcert_issue --ip "$target_ip" --json 2>/dev/null) || {
                log_error "$(tf hl_err_ipcert_fail "$target_ip")"
                return 1
            }
            ip_parsed=$(python3 - "$ip_json" <<'PY' 2>/dev/null
import json, sys
try:
    d = json.loads(sys.argv[1])
except Exception:
    sys.exit(1)
if not isinstance(d, dict) or not d.get("ok"):
    sys.exit(1)
print("\t".join([
    str(d.get("cert") or d.get("cert_path") or ""),
    str(d.get("key") or d.get("key_path") or ""),
    str(d.get("ip") or ""),
]))
PY
            ) || {
                log_error "$(tf hl_err_ipcert_fail "$target_ip")"
                return 1
            }
            ip_cert="${ip_parsed%%$'\t'*}"; rest="${ip_parsed#*$'\t'}"
            ip_key="${rest%%$'\t'*}"; ip_host="${rest#*$'\t'}"
            [ -n "$ip_cert" ] && [ -n "$ip_key" ] || {
                log_error "$(tf hl_err_ipcert_fail "$target_ip")"
                return 1
            }
            config_set domain "" || return 1
            config_set cert_mode "ip" || return 1
            config_set cert_host "${ip_host:-$target_ip}" || return 1
            config_set cert_path "$ip_cert" || return 1
            config_set key_path "$ip_key" || return 1
            config_set cert_source "goDNS pro (Let's Encrypt IP)" || return 1
            config_set cert_owned_by_godns "yes" || return 1
            ;;
        domain)
            certs_issue_noninteractive "$domain" "$email" || return 1
            ;;
    esac

    # Optional SNI Proxy eligibility & staging.
    if [ "$sni_en" = "yes" ]; then
        if ! declare -F sni_check_eligible >/dev/null 2>&1; then
            log_error "$(tf hl_err_sni_inelig "sni-lib-missing")"
            return 1
        fi
        sni_reason=$(sni_check_eligible 2>/dev/null) || {
            log_error "$(tf hl_err_sni_inelig "${sni_reason:-ineligible}")"
            return 1
        }
        config_set sni_proxy_enabled "yes" || return 1
        if [ ! -f "${GODNS_SNI_CONF:-${GODNS_ETC:-/etc/godns}/sni-config.json}" ] \
           && declare -F sni_presets_set >/dev/null 2>&1; then
            sni_presets_set "gemini,openai,claude,dev_ai" || return 1
        fi
    else
        config_set sni_proxy_enabled "no" || return 1
    fi
    config_set sni_warp_wizard_want "no" 2>/dev/null || true

    # Deploy dnsdist (+ SNI Proxy when enabled).
    GODNS_NONINTERACTIVE=1 wizard_deploy || return 1

    # Optional 1-click Cloudflare WARP egress setup.
    if [ "$warp_en" = "yes" ] && declare -F warp_oneclick_setup >/dev/null 2>&1; then
        warp_oneclick_setup "" "$sni_en" >/dev/null 2>&1 \
            || log_warning "$(t warp_deploy_warn)"
    fi

    if declare -F selftest_quick >/dev/null 2>&1; then
        selftest_quick || true
    fi
    log_success "$(t hl_done)"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
main() {
    # Таблицу строк поднимаем ПЕРВОЙ: её просит и справка ниже, и
    # startup_checks. Только загрузка, без записи на диск — до os_gate мы
    # на диск не пишем ничего.
    load_language "$(detect_language)" || true

    # Флаги — сразу за ней: `godns --version` запускал ПОЛНОЕ меню,
    # потому что обёртка честно передаёт "$@", а godns.sh про аргументы не
    # знал вовсе. Человек, спросивший версию у скрипта, получал
    # интерактивный экран на сервере без терминала.
    case "${1:-}" in
        -v|--version)
            printf 'goDNS pro %s\n' "$GODNS_VERSION"
            exit 0
            ;;
        --ip-map)
            godns_ip_map_json --pretty
            exit 0
            ;;
        --update-check)
            shift
            godns_update_check "$@"
            exit $?
            ;;
        --self-update)
            shift
            require_root || exit 1
            engine_select "$(config_get engine dnsdist)" >/dev/null 2>&1 || true
            godns_self_update "$@"
            exit $?
            ;;
        --setup-link)
            shift
            require_root || exit 1
            cli_setup_link "$@"
            exit $?
            ;;
        --install-headless)
            shift
            cli_install_headless "$@"
            exit $?
            ;;
        --ipcert-tick)
            shift
            require_root || exit 1
            engine_select "$(config_get engine dnsdist)" >/dev/null 2>&1 || true
            if declare -F ipcert_tick >/dev/null 2>&1; then
                ipcert_tick "$@"
                exit $?
            fi
            log_error "$(t ipcert_unavailable)"
            exit 1
            ;;
        -h|--help)
            printf 'goDNS pro %s\n\n' "$GODNS_VERSION"
            printf '  %s %s\n' "$(pad_label "godns" 25)" "$(t cli_help_menu)"
            printf '  %s %s\n' "$(pad_label "godns --setup-link" 25)" "$(t cli_help_setup_link)"
            printf '  %s %s\n' "$(pad_label "godns --install-headless" 25)" "$(t cli_help_headless)"
            printf '  %s %s\n' "$(pad_label "godns --update-check" 25)" "$(t cli_help_update_check)"
            printf '  %s %s\n' "$(pad_label "godns --self-update" 25)" "$(t cli_help_self_update)"
            printf '  %s %s\n' "$(pad_label "godns --ipcert-tick" 25)" "$(t cli_help_ipcert_tick)"
            printf '  %s %s\n' "$(pad_label "godns --ip-map" 25)" "$(t cli_help_ipmap)"
            printf '  %s %s\n' "$(pad_label "godns --version" 25)" "$(t cli_help_version)"
            printf '  %s %s\n' "$(pad_label "godns --help" 25)" "$(t cli_help_help)"
            exit 0
            ;;
    esac

    # startup_checks печатает строки через t()/tf(): на чистой машине без
    # загрузки выше оператор видел голый ключ «startup_os_ok Ubuntu 24.04»
    # первой же строкой.
    startup_checks
    init_language
    engine_select "$(config_get engine dnsdist)" || exit 1

    # Установки, сделанные ДО появления бюджета логов, донастраиваем один
    # раз при первом же запуске. Без этого logrotate и таймеры появились бы
    # только после следующего полного развёртывания, а до тех пор
    # /var/log/godns рос бы вообще без ограничений.
    #
    # Условие одноразовое по построению: как только конфиг ротации лёг на
    # место, ветка больше не срабатывает никогда.
    # Гейт — godns_state_present, а НЕ существование config.json. Файл
    # создаёт уже save_language при первом входе в меню: язык выбирают до
    # того, как что-либо установлено. Человек, зашедший посмотреть меню на
    # чистой машине и вышедший, оставлял после себя /var/log/godns,
    # /etc/logrotate.d/godns, /etc/tmpfiles.d/godns.conf и два таймера.
    # Ровно ту же ловушку CLAUDE.md описывает для гейта обновления.
    if godns_state_present && [ ! -f "$GODNS_LOGROTATE_CONF" ]; then
        run_action godns_logs_apply_all
    fi

    # Той же логикой — счётчик запросов: установки, сделанные ДО его
    # появления (0.5.0), получают минутный таймер срезов при первом же
    # запуске. Гейт по факту, а не по версии: движок стоит, таймера нет.
    # Тот же гейт. Вторая ветка опаснее первой: engine_is_installed для
    # dnsdist — это «бинарник есть», а штатное снятие goDNS пакет
    # осознанно оставляет. На вычищенной машине один выбор языка возвращал
    # минутный таймер срезов.
    if godns_state_present && engine_is_installed && ! godns_stats_installed; then
        run_action godns_stats_install
    fi

    # Обновление поверх. Зовём ПОСЛЕ engine_select — иначе проверка «а
    # поднялась ли служба после обновления» некому было бы ответить, и
    # предложить откат было бы не на чем.
    #
    # На совпадающих версиях и на первой установке это молчаливый no-op:
    # ни строчки на экране, ни файла на диске. Через run_action, потому
    # что «не удалось мигрировать» — исход, а не повод закрыть терминал.
    run_action godns_update_finish
    # Код бота и панели живёт КОПИЕЙ в своём каталоге состояния, поэтому
    # подмена дерева программы их не касается. Без этих двух строк
    # обновление goDNS оставляло бы работать старые бот и панель — на
    # диске новый код, в памяти старый, и ни слова об этом. Обе функции
    # молчат и ничего не делают, если приложение не установлено или
    # исходники не изменились.
    run_action godns_bot_sync_app
    run_action webui_sync_app
    # Пауза, а не косметика: следующая же строка — main_menu, а он начинает
    # с show_dashboard, то есть с clear. Без остановки «обновлено с X до Y,
    # настройки сохранены» или разовый пароль веб-панели стёрлись бы, не
    # успев быть прочитанными.
    if [ "${GODNS_UPDATE_SHOWN:-no}" = "yes" ] \
       || [ "${WEBUI_PASSWORD_JUST_ISSUED:-no}" = "yes" ]; then
        echo -ne "  $(t press_enter_return) "
        read -r || true
        WEBUI_PASSWORD_JUST_ISSUED="no"
    fi

    if [ "${GODNS_FRESH_INSTALL:-0}" = "1" ] && ! godns_state_present \
       && [ -t 0 ] && [ -t 1 ]; then
        GODNS_FRESH_INSTALL=0
        run_action wizard_entry
        if [ "${GODNS_SUBMENU_BACK:-no}" != "yes" ]; then
            echo -ne "  $(t press_enter_return) "
            read -r || true
        fi
    fi

    main_menu
}

main "$@"
