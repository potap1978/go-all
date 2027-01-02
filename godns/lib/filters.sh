#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — DNS filter lists & custom AdGuard/hosts rules management.
#
# Security & portability invariants:
#   - Valid bash 3.2 (no associative arrays, no ${var,,}, runs on macOS & Ubuntu).
#   - All log_* output goes strictly to STDERR; stdout carries return payloads.
#   - NEVER pass any filter URL on curl argv or python3 argv (/proc/<pid>/cmdline
#     is world-readable). Remote URLs are piped to `curl -q -K -` via stdin,
#     and new source URLs enter via GODNS_FILTER_URL environment variable.
#   - Self-bootstraps lib/common.sh and localized t()/tf() fallbacks when
#     invoked standalone by godns-filters-update.service.

# ── Fallback logging & i18n when invoked standalone by systemd timer ────
if ! declare -F log_warning >/dev/null 2>&1; then
    log_info()    { echo "  $*" >&2; }
    log_success() { echo "  $*" >&2; }
    log_warning() { echo "  $*" >&2; }
    log_error()   { echo "  $*" >&2; }
    log_dim()     { echo "  $*" >&2; }
    log_step()    { echo "  $*" >&2; }
fi

if ! declare -F t >/dev/null 2>&1; then
    _filters_lang_file() {
        local d="" lang="ru"
        d=$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd) || d=""
        [ -n "$d" ] || return 1
        if [ -r "${GODNS_DIR:-/opt/godns}/.language" ]; then
            lang=$(cat "${GODNS_DIR:-/opt/godns}/.language" 2>/dev/null) || lang="ru"
        fi
        case "$lang" in en) : ;; *) lang="ru" ;; esac
        [ -r "${d}/lang/${lang}.sh" ] || return 1
        printf '%s' "${d}/lang/${lang}.sh"
        return 0
    }
    GODNS_FILTERS_LANG_FILE=$(_filters_lang_file) || GODNS_FILTERS_LANG_FILE=""

    t() {
        local _v=""
        if [ -n "${GODNS_FILTERS_LANG_FILE:-}" ]; then
            _v=$(sed -n "s/^I18N\[$1\]=\"\(.*\)\"\$/\1/p" "$GODNS_FILTERS_LANG_FILE" 2>/dev/null) || _v=""
            _v="${_v%%$'\n'*}"
        fi
        if [ -n "$_v" ]; then printf '%s' "$_v"; else printf '%s' "${1:-}"; fi
        return 0
    }
    tf() {
        local _k="${1:-}" _fmt=""
        shift 2>/dev/null || true
        _fmt=$(t "$_k")
        case "$_fmt" in
            *%*)
                if [ "$#" -gt 0 ]; then
                    printf "$_fmt" "$@"
                else
                    printf '%s' "$_fmt"
                fi
                ;;
            *)
                printf '%s' "$_fmt"
                if [ "$#" -gt 0 ]; then printf ' [%s]' "$*"; fi
                ;;
        esac
        return 0
    }
fi

if ! declare -F config_get >/dev/null 2>&1; then
    _FILTERS_BOOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd) || _FILTERS_BOOT_DIR=""
    if [ -n "$_FILTERS_BOOT_DIR" ] && [ -r "${_FILTERS_BOOT_DIR}/common.sh" ]; then
        # shellcheck source=/dev/null
        . "${_FILTERS_BOOT_DIR}/common.sh"
    fi
fi

# ── Overridable paths (every variable respects test sandboxes) ──────────
GODNS_FILTERS_ETC="${GODNS_FILTERS_ETC:-${GODNS_ETC:-/etc/godns}/filters}"
GODNS_FILTERS_SOURCES="${GODNS_FILTERS_SOURCES:-${GODNS_FILTERS_ETC}/sources.json}"
GODNS_FILTERS_LISTS_DIR="${GODNS_FILTERS_LISTS_DIR:-${GODNS_FILTERS_ETC}/lists}"
GODNS_FILTERS_CUSTOM="${GODNS_FILTERS_CUSTOM:-${GODNS_FILTERS_ETC}/custom.rules}"
GODNS_FILTERS_VAR="${GODNS_FILTERS_VAR:-${GODNS_STATS_DIR:-/var/lib/godns}/filters}"
GODNS_FILTERS_UNIT="${GODNS_FILTERS_UNIT:-godns-filters-update}"
GODNS_FILTERS_UNIT_DIR="${GODNS_FILTERS_UNIT_DIR:-/etc/systemd/system}"
GODNS_FILTERS_CURL_BIN="${GODNS_FILTERS_CURL_BIN:-curl}"

if [ -z "${GODNS_FILTERS_PY:-}" ]; then
    if [ -n "${GODNS_LIB_DIR:-}" ] && [ -r "${GODNS_LIB_DIR}/filters.py" ]; then
        GODNS_FILTERS_PY="${GODNS_LIB_DIR}/filters.py"
    else
        GODNS_FILTERS_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/filters.py"
    fi
fi

# Last created source ID (avoids subshell loss when called directly).
FILTERS_LAST_SOURCE_ID=""

_filters_py() {
    GODNS_ETC="${GODNS_ETC:-/etc/godns}" \
    GODNS_FILTERS_ETC="$GODNS_FILTERS_ETC" \
    GODNS_FILTERS_SOURCES="$GODNS_FILTERS_SOURCES" \
    GODNS_FILTERS_LISTS_DIR="$GODNS_FILTERS_LISTS_DIR" \
    GODNS_FILTERS_CUSTOM="$GODNS_FILTERS_CUSTOM" \
    GODNS_FILTERS_VAR="$GODNS_FILTERS_VAR" \
    python3 "$GODNS_FILTERS_PY" "$@"
}

_filters_norm_bool() {
    local raw="${1:-}"
    case "$raw" in
        yes|YES|Yes|true|TRUE|True|1|on|ON)  printf 'yes'; return 0 ;;
        no|NO|No|false|FALSE|False|0|off|OFF) printf 'no';  return 0 ;;
    esac
    return 1
}

_filters_dnsdist_group_exists() {
    local grp="${DNSDIST_GROUP:-_dnsdist}"
    if command -v getent >/dev/null 2>&1; then
        if getent group "$grp" >/dev/null 2>&1; then return 0; fi
    elif [ -r /etc/group ]; then
        if grep -q "^${grp}:" /etc/group 2>/dev/null; then return 0; fi
    fi
    return 1
}

_filters_apply_var_perms() {
    local grp="${DNSDIST_GROUP:-_dnsdist}" parent="" f=""
    [ -d "$GODNS_FILTERS_VAR" ] || return 0
    chmod 0750 "$GODNS_FILTERS_VAR" 2>/dev/null || true
    for f in "${GODNS_FILTERS_VAR}/allow_suffix.txt" \
             "${GODNS_FILTERS_VAR}/allow_exact.txt" \
             "${GODNS_FILTERS_VAR}/block_suffix.txt" \
             "${GODNS_FILTERS_VAR}/block_exact.txt" \
             "${GODNS_FILTERS_VAR}/imp_allow_suffix.txt" \
             "${GODNS_FILTERS_VAR}/imp_allow_exact.txt" \
             "${GODNS_FILTERS_VAR}/imp_block_suffix.txt" \
             "${GODNS_FILTERS_VAR}/imp_block_exact.txt" \
             "${GODNS_FILTERS_VAR}/meta.json"; do
        if [ -f "$f" ]; then
            chmod 0640 "$f" 2>/dev/null || true
        fi
    done

    # Ensure _dnsdist can traverse /var/lib/godns to reach filters/*.txt
    # without exposing sibling state files (stats.tsv stays 0640 root:root).
    parent=$(dirname "$GODNS_FILTERS_VAR")
    if [ -d "$parent" ]; then
        if [ "$parent" = "${GODNS_STATS_DIR:-/var/lib/godns}" ] || [ "$parent" = "/var/lib/godns" ]; then
            chmod 0751 "$parent" 2>/dev/null || true
        fi
    fi

    if _filters_dnsdist_group_exists; then
        chown "root:${grp}" "$GODNS_FILTERS_VAR" 2>/dev/null || true
        for f in "${GODNS_FILTERS_VAR}/allow_suffix.txt" \
                 "${GODNS_FILTERS_VAR}/allow_exact.txt" \
                 "${GODNS_FILTERS_VAR}/block_suffix.txt" \
                 "${GODNS_FILTERS_VAR}/block_exact.txt" \
                 "${GODNS_FILTERS_VAR}/imp_allow_suffix.txt" \
                 "${GODNS_FILTERS_VAR}/imp_allow_exact.txt" \
                 "${GODNS_FILTERS_VAR}/imp_block_suffix.txt" \
                 "${GODNS_FILTERS_VAR}/imp_block_exact.txt" \
                 "${GODNS_FILTERS_VAR}/meta.json"; do
            if [ -f "$f" ]; then
                chown "root:${grp}" "$f" 2>/dev/null || true
                chmod 0640 "$f" 2>/dev/null || true
            fi
        done
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# INITIALIZATION & STATUS
# ═══════════════════════════════════════════════════════════════════════

filters_ensure_init() {
    if ! _filters_py ensure-init; then
        log_error "$(t filters_init_failed)"
        return 1
    fi
    _filters_apply_var_perms
    return 0
}

_filters_timer_installed() {
    if [ -f "${GODNS_FILTERS_UNIT_DIR}/${GODNS_FILTERS_UNIT}.timer" ]; then
        printf 'yes'
    else
        printf 'no'
    fi
    return 0
}

_filters_timer_active() {
    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "${GODNS_FILTERS_UNIT}.timer" 2>/dev/null; then
        printf 'yes'
    else
        printf 'no'
    fi
    return 0
}

filters_status_json() {
    local en="" act="" sched="" sha="" t_inst="" t_act=""
    filters_ensure_init || return 1
    en=$(config_get filters_enabled "no") || en="no"
    act=$(config_get filters_action "nxdomain") || act="nxdomain"
    sched=$(config_get filters_schedule "off") || sched="off"
    sha=$(config_get filters_sha256 "") || sha=""
    t_inst=$(_filters_timer_installed) || t_inst="no"
    t_act=$(_filters_timer_active) || t_act="no"

    _filters_py status-json \
        --enabled "$en" \
        --action "$act" \
        --schedule "$sched" \
        --sha256 "$sha" \
        --timer-installed "$t_inst" \
        --timer-active "$t_act" || return 1
    return 0
}

filters_list_tsv() {
    filters_ensure_init || return 1
    _filters_py list-tsv "$@" || return 1
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# COMPILATION & CONFIGURATION MUTATIONS
# ═══════════════════════════════════════════════════════════════════════

filters_compile() {
    local out="" sha="" total="0"
    filters_ensure_init || return 1
    out=$(_filters_py compile) || {
        log_error "$(t filters_compile_failed)"
        return 1
    }
    _filters_apply_var_perms
    sha="${out%%$'\t'*}"
    total="${out#*$'\t'}"
    if [ -n "$sha" ]; then
        config_set filters_sha256 "$sha" || return 1
    fi
    log_dim "$(tf filters_sync_done "${total:-0}")"
    return 0
}

filters_set_enabled() {
    local raw="${1:-}" val=""
    val=$(_filters_norm_bool "$raw") || {
        log_error "$(tf filters_bad_bool "$raw")"
        return 1
    }
    filters_ensure_init || return 1
    config_set filters_enabled "$val" || return 1
    filters_compile || return 1
    if [ "$val" = "yes" ]; then
        log_success "$(t filters_enabled_on)"
    else
        log_success "$(t filters_enabled_off)"
    fi
    return 0
}

filters_set_action() {
    local act="${1:-}"
    case "$act" in
        nxdomain|zero|refused) ;;
        *)
            log_error "$(tf filters_bad_action "$act")"
            return 1
            ;;
    esac
    filters_ensure_init || return 1
    config_set filters_action "$act" || return 1
    log_success "$(tf filters_action_saved "$act")"
    return 0
}

filters_preset_toggle() {
    local id="${1:-}" raw="${2:-}" val="" rc=0
    val=$(_filters_norm_bool "$raw") || {
        log_error "$(tf filters_bad_bool "$raw")"
        return 1
    }
    filters_ensure_init || return 1
    _filters_py preset-toggle "$id" "$val" || rc=$?
    if [ "$rc" -ne 0 ]; then
        log_error "$(tf filters_preset_unknown "$id")"
        return 1
    fi
    filters_compile || return 1
    log_success "$(tf filters_source_toggled "$id" "$val")"
    return 0
}

filters_source_toggle() {
    local id="${1:-}" raw="${2:-}" val="" rc=0
    val=$(_filters_norm_bool "$raw") || {
        log_error "$(tf filters_bad_bool "$raw")"
        return 1
    }
    filters_ensure_init || return 1
    _filters_py source-toggle "$id" "$val" || rc=$?
    if [ "$rc" -ne 0 ]; then
        log_error "$(tf filters_source_unknown "$id")"
        return 1
    fi
    filters_compile || return 1
    log_success "$(tf filters_source_toggled "$id" "$val")"
    return 0
}

# filters_source_add <name> [enable:yes|no]
# URL MUST be passed in GODNS_FILTER_URL environment variable — NEVER argv!
filters_source_add() {
    local name="${1:-}" raw_en="${2:-yes}" val="" new_id="" rc=0
    if [ "$#" -gt 2 ]; then
        log_error "$(t filters_url_in_argv)"
        return 1
    fi
    case "${1:-}" in
        http://*|https://*)
            log_error "$(t filters_url_in_argv)"
            return 1
            ;;
    esac
    case "${2:-}" in
        http://*|https://*)
            log_error "$(t filters_url_in_argv)"
            return 1
            ;;
    esac
    if [ -z "$name" ]; then
        log_error "$(t filters_name_missing)"
        return 1
    fi
    if [ -z "${GODNS_FILTER_URL:-}" ]; then
        log_error "$(t filters_url_missing)"
        return 1
    fi
    val=$(_filters_norm_bool "$raw_en") || {
        log_error "$(tf filters_bad_bool "$raw_en")"
        return 1
    }

    filters_ensure_init || return 1
    new_id=$(GODNS_FILTER_URL="$GODNS_FILTER_URL" _filters_py source-add "$name" "$val") || rc=$?
    if [ "$rc" -ne 0 ] || [ -z "$new_id" ]; then
        log_error "$(tf filters_url_bad "$rc")"
        return 1
    fi
    FILTERS_LAST_SOURCE_ID="$new_id"
    log_success "$(tf filters_source_added "$name" "$new_id")"
    printf '%s\n' "$new_id"
    return 0
}

filters_source_remove() {
    local id="${1:-}" rc=0
    filters_ensure_init || return 1
    _filters_py source-remove "$id" || rc=$?
    if [ "$rc" -eq 3 ]; then
        log_error "$(tf filters_source_is_preset "$id")"
        return 1
    fi
    if [ "$rc" -ne 0 ]; then
        log_error "$(tf filters_source_unknown "$id")"
        return 1
    fi
    filters_compile || return 1
    log_success "$(tf filters_source_removed "$id")"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# CUSTOM RULES (stdin or GODNS_FILTER_RULES_FILE — NEVER argv)
# ═══════════════════════════════════════════════════════════════════════

filters_custom_get() {
    filters_ensure_init || return 1
    if [ -f "$GODNS_FILTERS_CUSTOM" ]; then
        cat "$GODNS_FILTERS_CUSTOM" || return 1
    fi
    return 0
}

filters_custom_set() {
    local total="0"
    if [ "$#" -gt 0 ]; then
        log_error "$(t filters_rules_in_argv)"
        return 1
    fi
    if [ -n "${GODNS_FILTER_RULES_FILE:-}" ] && [ ! -r "$GODNS_FILTER_RULES_FILE" ]; then
        log_error "$(tf filters_rules_file_unreadable "$GODNS_FILTER_RULES_FILE")"
        return 1
    fi
    filters_ensure_init || return 1
    if ! GODNS_FILTER_RULES_FILE="${GODNS_FILTER_RULES_FILE:-}" _filters_py custom-set; then
        log_error "$(t filters_compile_failed)"
        return 1
    fi
    filters_compile || return 1
    total=$(json_get "${GODNS_FILTERS_VAR}/meta.json" "total_effective" "0") || total="0"
    log_success "$(tf filters_custom_saved "$total")"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# REMOTE LIST SYNC (curl -q -K - via stdin — ZERO URLs in argv!)
# ═══════════════════════════════════════════════════════════════════════

_filters_mktemp() {
    local f=""
    if declare -F godns_mktemp >/dev/null 2>&1; then
        f=$(godns_mktemp) || return 1
    else
        f=$(mktemp "${TMPDIR:-/tmp}/godns-filters.$$.XXXXXX") || return 1
    fi
    chmod 0600 "$f" 2>/dev/null || true
    printf '%s' "$f"
    return 0
}

_filters_fetch_one() {
    local id="$1" label="${2:-$1}" tmp="" cfg="" curl_rc=0 inst_rc=0 cnt="0" raw_cache="" reason=""
    raw_cache="${GODNS_FILTERS_LISTS_DIR}/${id}.raw"

    if ! command -v "$GODNS_FILTERS_CURL_BIN" >/dev/null 2>&1; then
        _filters_py record-error "$id" "curl_missing" >/dev/null 2>&1 || true
        log_error "$(t filters_curl_missing)"
        return 1
    fi

    tmp=$(_filters_mktemp) || return 1
    cfg=$(_filters_py curl-config "$id" "$tmp") || {
        rm -f "$tmp" 2>/dev/null || true
        _filters_py record-error "$id" "invalid_url" >/dev/null 2>&1 || true
        if [ -f "$raw_cache" ]; then
            log_warning "$(tf filters_sync_cached_fallback "$label" "invalid_url")"
        else
            log_warning "$(tf filters_sync_failed_nocache "$label" "invalid_url")"
        fi
        return 1
    }

    log_info "$(tf filters_sync_fetching "$label")"
    # CRITICAL: URL and output path travel ONLY over stdin via `curl -q -K -`.
    printf '%s\n' "$cfg" | "$GODNS_FILTERS_CURL_BIN" -q -K - >/dev/null 2>&1 || curl_rc=$?
    cfg=""

    if [ "$curl_rc" -ne 0 ]; then
        rm -f "$tmp" 2>/dev/null || true
        _filters_py record-error "$id" "curl_rc_${curl_rc}" >/dev/null 2>&1 || true
        if [ -f "$raw_cache" ]; then
            log_warning "$(tf filters_sync_cached_fallback "$label" "curl_rc_${curl_rc}")"
        else
            log_warning "$(tf filters_sync_failed_nocache "$label" "curl_rc_${curl_rc}")"
        fi
        return 1
    fi

    cnt=$(_filters_py install-list "$id" "$tmp") || inst_rc=$?
    rm -f "$tmp" 2>/dev/null || true

    if [ "$inst_rc" -ne 0 ]; then
        reason="invalid_list"
        if [ "$inst_rc" -eq 4 ]; then reason="html_response"; fi
        if [ -f "$raw_cache" ]; then
            log_warning "$(tf filters_sync_cached_fallback "$label" "$reason")"
        else
            log_warning "$(tf filters_sync_failed_nocache "$label" "$reason")"
        fi
        return 1
    fi

    log_success "$(tf filters_sync_ok "$label" "${cnt:-0}")"
    return 0
}

filters_sync_all() {
    local target_id="${1:-}" prev_sha="" new_sha="" targets="" id="" name="" had_err=0 flt_active="yes"
    local prev_fp="" was_drifted="no" new_fp=""
    filters_ensure_init || return 1
    prev_sha=$(config_get filters_sha256 "") || prev_sha=""
    prev_fp=$(config_get applied_fingerprint "") || prev_fp=""
    if declare -F godns_config_drifted >/dev/null 2>&1 && godns_config_drifted; then
        was_drifted="yes"
    fi

    if [ -n "$target_id" ]; then
        targets=$(_filters_py list-tsv --sync-targets --id "$target_id") || {
            log_error "$(tf filters_source_unknown "$target_id")"
            return 1
        }
    else
        targets=$(_filters_py list-tsv --sync-targets --enabled-only) || targets=""
    fi

    if [ -n "$targets" ]; then
        while IFS=$'\t' read -r id name; do
            [ -n "$id" ] || continue
            if ! _filters_fetch_one "$id" "${name:-$id}"; then
                had_err=1
            fi
        done <<EOF
$targets
EOF
    fi

    # Always compile: surviving cached lists + custom.rules stay active even
    # if one remote upstream had a transient outage or returned HTML.
    filters_compile || return 1
    new_sha=$(config_get filters_sha256 "") || new_sha=""

    if [ -n "$new_sha" ] && [ "$new_sha" != "$prev_sha" ]; then
        if declare -F dnsdist_filters_active >/dev/null 2>&1; then
            dnsdist_filters_active || flt_active="no"
        fi
        if [ "$flt_active" = "yes" ] \
           && declare -F engine_apply >/dev/null 2>&1 \
           && declare -F engine_is_running >/dev/null 2>&1 \
           && engine_is_running; then
            if engine_apply; then
                if declare -F godns_mark_applied >/dev/null 2>&1; then
                    godns_mark_applied || true
                fi
            else
                log_warning "$(t filters_apply_failed)"
                return 1
            fi
        elif [ "$flt_active" = "no" ] \
             && [ -n "$prev_fp" ] && [ "$was_drifted" = "no" ] \
             && declare -F engine_is_running >/dev/null 2>&1 && engine_is_running \
             && declare -F engine_config_is_current >/dev/null 2>&1 && engine_config_is_current \
             && declare -F godns_config_fingerprint >/dev/null 2>&1; then
            # Filters are inactive so dnsdist.conf is unchanged; refresh applied_fingerprint
            # when no prior drift existed so updated list hashes do not raise phantom drift.
            new_fp=$(godns_config_fingerprint) || new_fp=""
            if [ -n "$new_fp" ]; then
                config_set applied_fingerprint "$new_fp" || true
            fi
        fi
    fi

    if [ "$had_err" -ne 0 ]; then
        return 1
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# DOMAIN TESTER
# ═══════════════════════════════════════════════════════════════════════

filters_test_domain() {
    local fmt="--json" dom="" arg=""
    for arg in "$@"; do
        case "$arg" in
            --json) fmt="--json" ;;
            --tsv)  fmt="--tsv" ;;
            *)
                if [ -z "$dom" ]; then
                    dom="$arg"
                else
                    log_error "$(tf filters_domain_bad "$arg")"
                    return 1
                fi
                ;;
        esac
    done
    if [ -z "$dom" ]; then
        log_error "$(tf filters_domain_bad "")"
        return 1
    fi
    filters_ensure_init || return 1
    if ! _filters_py test-domain "$fmt" "$dom"; then
        log_error "$(tf filters_domain_bad "$dom")"
        return 1
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# SYSTEMD AUTO-UPDATE TIMER (godns-filters-update.{service,timer})
# ═══════════════════════════════════════════════════════════════════════

_filters_schedule_calendar() {
    case "${1:-off}" in
        off) printf '' ;;
        6h)  printf '*-*-* 00,06,12,18:15:00' ;;
        12h) printf '*-*-* 00,12:15:00' ;;
        24h) printf '*-*-* 03:15:00' ;;
        *)   return 1 ;;
    esac
    return 0
}

_filters_render_units() {
    local svc="$1" tmr="$2" freq="$3" calendar="$4"
    local inst="${GODNS_INSTALLER_DIR:-/opt/godns-installer}"

    mkdir -p "$(dirname "$svc")" 2>/dev/null || true

    cat > "$svc" <<SVC
[Unit]
Description=goDNS pro: scheduled DNS filter lists update
After=network-online.target
Wants=network-online.target
ConditionPathExists=${inst}/lib/filters.sh

[Service]
Type=oneshot
Nice=10
IOSchedulingClass=idle
ExecStart=/bin/bash -c 'set -u; . ${inst}/lib/common.sh; . ${inst}/lib/i18n.sh; load_language "\$(detect_language)" >/dev/null 2>&1 || true; . ${inst}/lib/certs.sh; . ${inst}/lib/providers.sh; . ${inst}/lib/engine.sh; . ${inst}/lib/logs.sh; . ${inst}/lib/users.sh; . ${inst}/lib/filters.sh; engine_select "\$(config_get engine dnsdist)" >/dev/null 2>&1 || true; filters_sync_all'
SVC

    cat > "$tmr" <<TMR
[Unit]
Description=goDNS pro: scheduled DNS filter lists update (${freq})

[Timer]
OnCalendar=${calendar}
Persistent=true
RandomizedDelaySec=10m
Unit=${GODNS_FILTERS_UNIT}.service

[Install]
WantedBy=timers.target
TMR

    chmod 0644 "$svc" "$tmr" 2>/dev/null || true
    if [ ! -s "$svc" ] || [ ! -s "$tmr" ]; then
        rm -f "$svc" "$tmr" 2>/dev/null || true
        return 1
    fi
    return 0
}

filters_schedule_set() {
    local freq="${1:-off}" calendar="" svc="" tmr=""
    calendar=$(_filters_schedule_calendar "$freq") || {
        log_error "$(tf filters_sched_bad "$freq")"
        return 1
    }

    if ! command -v systemctl >/dev/null 2>&1; then
        log_warning "$(t filters_sched_no_systemd)"
        return 1
    fi

    svc="${GODNS_FILTERS_UNIT_DIR}/${GODNS_FILTERS_UNIT}.service"
    tmr="${GODNS_FILTERS_UNIT_DIR}/${GODNS_FILTERS_UNIT}.timer"

    if [ "$freq" = "off" ]; then
        systemctl disable --now "${GODNS_FILTERS_UNIT}.timer" >/dev/null 2>&1 || true
        systemctl stop "${GODNS_FILTERS_UNIT}.service" >/dev/null 2>&1 || true
        rm -f "$tmr" "$svc" 2>/dev/null || true
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl reset-failed "${GODNS_FILTERS_UNIT}.timer" \
            "${GODNS_FILTERS_UNIT}.service" >/dev/null 2>&1 || true
        config_set filters_schedule "off" || return 1
        log_success "$(t filters_sched_off)"
        return 0
    fi

    filters_ensure_init || return 1
    if ! _filters_render_units "$svc" "$tmr" "$freq" "$calendar"; then
        log_error "$(t filters_sched_write_failed)"
        return 1
    fi

    systemctl daemon-reload >/dev/null 2>&1 || true
    if ! systemctl enable --now "${GODNS_FILTERS_UNIT}.timer" >/dev/null 2>&1; then
        log_error "$(tf filters_sched_enable_failed "${GODNS_FILTERS_UNIT}.timer")"
        return 1
    fi
    config_set filters_schedule "$freq" || return 1
    log_success "$(tf filters_sched_on "$freq" "$calendar")"
    return 0
}

filters_remove_units() {
    local f=""
    if command -v systemctl >/dev/null 2>&1; then
        systemctl disable --now "${GODNS_FILTERS_UNIT}.timer" >/dev/null 2>&1 || true
        systemctl stop "${GODNS_FILTERS_UNIT}.service" >/dev/null 2>&1 || true
    fi
    for f in "${GODNS_FILTERS_UNIT_DIR}/${GODNS_FILTERS_UNIT}.timer" \
             "${GODNS_FILTERS_UNIT_DIR}/${GODNS_FILTERS_UNIT}.service"; do
        if [ -e "$f" ]; then
            rm -f "$f" 2>/dev/null || true
        fi
    done
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl reset-failed "${GODNS_FILTERS_UNIT}.timer" \
            "${GODNS_FILTERS_UNIT}.service" >/dev/null 2>&1 || true
    fi
    return 0
}
