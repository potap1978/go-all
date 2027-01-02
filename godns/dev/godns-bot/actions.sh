#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS bot — неинтерактивный фасад над библиотекой goDNS.
#
# Единственный вызывающий — привилегированный демон godns-botd (root).
# Каждое действие — ровно одна функция bot_act_*, дальше — только функции
# lib/*.sh. Никакого чтения с клавиатуры: всё, что в SSH-меню спрашивает
# confirm/typed_confirm, здесь уже подтверждено ботом (typed-подтверждение
# в Telegram), и фасад исполняет без вопросов.
#
# Почему фасад, а не «бот дёргает godns.sh»: godns.sh — интерактивное меню
# и завершается безусловным main "$@". Сорсить его нельзя, кормить меню
# через пайп — хрупко. Библиотека же чистая, и фасад собирает из неё те же
# шаги, что и пункты меню. Там, где пункт меню живёт в godns.sh и в lib
# его нет (service_restart, rotate_path, toggle_dot), шаги повторены здесь
# с пометкой «зеркало godns.sh:<функция>» — при правке оригинала править
# оба места.
#
# stdout+stderr уходят демону как есть (цвета снимает демон), коды возврата
# честные: 0 — успех, не 0 — отказ с объяснением в тексте.
#
# В argv — только идентификаторы (/proc/<pid>/cmdline читает любой локальный
# пользователь). Путь DoH своего апстрима может быть чужим секретом, поэтому
# он приходит переменной окружения GODNS_CUSTOM_PATH — ровно как в мосте
# панели (godns-web/bridge.sh) — и передаётся lib позиционным параметром.

set -euo pipefail

# Библиотека goDNS. Переопределяется тестами.
GODNS_BOT_LIB="${GODNS_BOT_LIB:-/opt/godns-installer/lib}"

if [ ! -f "${GODNS_BOT_LIB}/common.sh" ]; then
    echo "goDNS pro library not found at ${GODNS_BOT_LIB}" >&2
    exit 3
fi

# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/common.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/i18n.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/certs.sh"
# shellcheck source=lib/domain.sh
source "${GODNS_BOT_LIB}/domain.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/certs_issue.sh"
if [ -r "${GODNS_BOT_LIB}/ipcert.sh" ]; then
    # shellcheck source=/dev/null
    source "${GODNS_BOT_LIB}/ipcert.sh"
fi
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/providers.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/bench.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/engine.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/logs.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/stats.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/filters.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/users.sh"
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/qr.sh"
source "${GODNS_BOT_LIB}/selftest.sh"
# shellcheck source=lib/webui.sh
source "${GODNS_BOT_LIB}/webui.sh"
if [ -r "${GODNS_BOT_LIB}/sni.sh" ]; then
    # shellcheck source=/dev/null
    source "${GODNS_BOT_LIB}/sni.sh"
fi
if [ -r "${GODNS_BOT_LIB}/warp.sh" ]; then
    # shellcheck source=/dev/null
    source "${GODNS_BOT_LIB}/warp.sh"
fi
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/backup.sh"
# update.sh — ради godns_config_migrate: восстановление копии
# зовёт её через `declare -F`, и без этой строки миграция схемы
# молча не выполнялась именно здесь, а в SSH выполнялась.
source "${GODNS_BOT_LIB}/update.sh"
# lib/bot.sh нужен ровно одному действию — uninstall: он умеет снять бота.
# shellcheck source=/dev/null
source "${GODNS_BOT_LIB}/bot.sh"

trap cleanup_temp_files EXIT

# Pre-warm in-process config.json cache once so subsequent $(config_get ...)
# subshells across every bot_act_* handler hit memory with zero python3 forks.
_godns_cfg_cache_ensure "$GODNS_CONFIG" || true

# Язык — тот, что выбран в SSH-меню goDNS: у бота свой i18n для СВОИХ фраз,
# а отчёты библиотеки должны говорить на языке, который оператор уже выбрал.
load_language "$(detect_language)" >/dev/null 2>&1 || true
engine_load "$(config_get engine dnsdist)" >/dev/null 2>&1 || true

# ── panel: машиночитаемая сводка (ключ<TAB>значение) ────────────────────
# Бот рисует главный экран сам, поэтому здесь НЕ перевод, а факты.
# ISO → человеческая дата: 2026-11-25 → 25.11.2026.
_bot_human_date() {
    local iso="${1:-}"
    case "$iso" in
        [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9])
            printf '%s.%s.%s' "${iso:8:2}" "${iso:5:2}" "${iso:0:4}" ;;
        *) printf '%s' "${iso:-—}" ;;
    esac
}

_bot_live_metrics_json() {
    local mode="${1:-json}"
    local db_path="${GODNS_QUERYLOG_DB:-${GODNS_STATS_DIR:-/var/lib/godns}/querylog.db}"
    local sni_rt="${GODNS_SNI_STATS_FILE:-${GODNS_SNI_RUN_DIR:-/run/godns-sni}/stats.json}"
    local sni_ps="${GODNS_SNI_STATS_PERSIST:-${GODNS_STATS_DIR:-/var/lib/godns}/sni-stats.json}"
    local legacy_tsv="${GODNS_STATS_FILE:-${GODNS_STATS_DIR:-/var/lib/godns}/stats.tsv}"
    local fallback='{}'
    [ "$mode" = "--tsv" ] && fallback=$'no\t0\t0\t0\t0\t0'
    python3 - "$db_path" "$sni_rt" "$sni_ps" "$legacy_tsv" "$mode" <<'LMPY' 2>/dev/null || printf '%s' "$fallback"
import json, os, sqlite3, sys, time

db_path, sni_rt, sni_ps, legacy_tsv, mode = sys.argv[1:6]
now_s = int(time.time())
now_ms = now_s * 1000
cut_1h_ms = now_ms - 3600 * 1000
cut_24h_ms = now_ms - 86400 * 1000
cut_24h_s = now_s - 86400
cut_7d_s = now_s - 7 * 86400

res = {
    "qdb_present": False,
    "q24": 0,
    "b24": 0,
    "users": {},
    "sni_active_conns": 0,
    "sni_24h_down": 0,
    "sni_24h_up": 0,
    "sni_7d_down": 0,
    "sni_7d_up": 0,
    "sni_by_user": {},
}

if db_path and os.path.isfile(db_path) and not os.path.islink(db_path):
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            res["qdb_present"] = True
            cur = conn.execute(
                "SELECT c.user_id, "
                "  SUM(CASE WHEN q.ts_ms >= ? AND q.outcome != 5 THEN 1 ELSE 0 END), "
                "  SUM(CASE WHEN q.ts_ms >= ? AND q.outcome != 5 THEN 1 ELSE 0 END), "
                "  SUM(CASE WHEN q.outcome != 5 THEN 1 ELSE 0 END), "
                "  SUM(CASE WHEN q.ts_ms >= ? AND q.outcome IN (2, 3) THEN 1 ELSE 0 END) "
                "FROM queries q JOIN q_clients c ON c.id = q.client_id "
                "GROUP BY c.user_id",
                (cut_1h_ms, cut_24h_ms, cut_24h_ms),
            )
            tot_q24 = 0
            tot_b24 = 0
            for uid, q1h, q24, qtot, b24 in cur.fetchall():
                u_s = str(uid or "_admin")
                v1 = int(q1h or 0)
                v24 = int(q24 or 0)
                vt = int(qtot or 0)
                vb = int(b24 or 0)
                res["users"][u_s] = {"q1h": v1, "q24": v24, "qtot": vt, "b24": vb}
                tot_q24 += v24
                tot_b24 += vb
            res["q24"] = tot_q24
            res["b24"] = tot_b24
        finally:
            conn.close()
    except Exception:
        pass
elif legacy_tsv and os.path.isfile(legacy_tsv) and not os.path.islink(legacy_tsv):
    try:
        with open(legacy_tsv, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                parts = line.rstrip("\r\n").split("\t")
                if len(parts) >= 2 and parts[0].isdigit() and int(parts[0]) >= cut_24h_s:
                    if parts[1].isdigit():
                        res["q24"] += int(parts[1])
    except Exception:
        pass

sni_doc = {}
for cand in (sni_rt, sni_ps):
    if cand and os.path.isfile(cand) and not os.path.islink(cand):
        try:
            with open(cand, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict) and loaded:
                sni_doc = loaded
                break
        except Exception:
            continue

if sni_doc:
    upd_s = int(sni_doc.get("updated_at") or 0)
    if upd_s <= 0 and sni_doc.get("updated_at_ms"):
        upd_s = int(sni_doc.get("updated_at_ms") or 0) // 1000
    if upd_s > 0 and (now_s - upd_s) <= 120:
        res["sni_active_conns"] = int(sni_doc.get("active_conns") or 0)

    dim_1h = sni_doc.get("dim_1h") if isinstance(sni_doc.get("dim_1h"), dict) else {}
    if dim_1h:
        d24 = u24 = d7 = u7 = 0
        by_u = {}
        for ts_k, bucket in dim_1h.items():
            try:
                ts_i = int(ts_k)
            except (TypeError, ValueError):
                continue
            if ts_i < cut_7d_s or not isinstance(bucket, dict):
                continue
            for pair_k, vals in bucket.items():
                if not isinstance(vals, (list, tuple)) or len(vals) < 3:
                    continue
                uid_p = str(pair_k).split("\t", 1)[0] or "_admin"
                bu = int(vals[1] or 0)
                bd = int(vals[2] or 0)
                d7 += bd
                u7 += bu
                if ts_i >= cut_24h_s:
                    d24 += bd
                    u24 += bu
                    rec = by_u.setdefault(uid_p, {"down": 0, "up": 0})
                    rec["down"] += bd
                    rec["up"] += bu
        res["sni_24h_down"] = d24
        res["sni_24h_up"] = u24
        res["sni_7d_down"] = d7
        res["sni_7d_up"] = u7
        res["sni_by_user"] = by_u
    else:
        bkts = sni_doc.get("buckets_1h") if isinstance(sni_doc.get("buckets_1h"), list) else []
        if bkts:
            for b in bkts:
                if not isinstance(b, dict):
                    continue
                ts_i = int(b.get("ts") or 0)
                bd = int(b.get("bytes_down") or 0)
                bu = int(b.get("bytes_up") or 0)
                if ts_i >= cut_7d_s:
                    res["sni_7d_down"] += bd
                    res["sni_7d_up"] += bu
                if ts_i >= cut_24h_s:
                    res["sni_24h_down"] += bd
                    res["sni_24h_up"] += bu
        else:
            res["sni_24h_down"] = int(sni_doc.get("bytes_down") or 0)
            res["sni_24h_up"] = int(sni_doc.get("bytes_up") or 0)
            res["sni_7d_down"] = res["sni_24h_down"]
            res["sni_7d_up"] = res["sni_24h_up"]
        by_c = sni_doc.get("by_client") if isinstance(sni_doc.get("by_client"), list) else []
        for c in by_c:
            if isinstance(c, dict) and c.get("user_id"):
                res["sni_by_user"][str(c["user_id"])] = {
                    "down": int(c.get("bytes_down") or 0),
                    "up": int(c.get("bytes_up") or 0),
                }

if mode == "--tsv":
    sys.stdout.write("\t".join([
        "yes" if res.get("qdb_present") else "no",
        str(int(res.get("q24") or 0)),
        str(int(res.get("b24") or 0)),
        str(int(res.get("sni_active_conns") or 0)),
        str(int(res.get("sni_24h_down") or 0)),
        str(int(res.get("sni_24h_up") or 0)),
    ]))
else:
    sys.stdout.write(json.dumps(res, ensure_ascii=False))
LMPY
}

_bot_cert_hours_left() {
    local cert_p="${1:-}"
    [ -n "$cert_p" ] && [ -f "$cert_p" ] || return 0
    python3 - "$cert_p" <<'CHPY' 2>/dev/null || true
import subprocess, sys, time
from email.utils import parsedate_to_datetime
try:
    p = subprocess.run(["openssl", "x509", "-in", sys.argv[1], "-noout", "-enddate"],
                       capture_output=True, text=True, timeout=5, check=False)
    if p.returncode == 0 and "=" in p.stdout:
        dt = parsedate_to_datetime(p.stdout.split("=", 1)[1].strip())
        hrs = max(0, int((dt.timestamp() - time.time()) // 3600))
        sys.stdout.write(str(hrs))
except Exception:
    pass
CHPY
}

bot_act_panel() {
    local state="not_installed" drift="no"
    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
    if engine_is_running; then state="running"
    elif engine_is_installed; then state="stopped"; fi

    if godns_config_drifted; then drift="yes"; fi

    # Домен и сертификат — РАЗНЫЕ сроки. Раньше бот печатал одно
    # «(сертификат: осталось 89 дн.)» рядом с именем домена, без даты, и
    # читалось это как срок домена. То же исправлено в SSH-панели и в
    # веб-панели; бот обязан говорить о том же теми же словами.
    local domain cert_mode="" cert_host="" cert_path="" days="" hours="" cert_until="" reg_st="" reg_iso="" doh_url="" ups="" n=0
    local raw_bip="" raw_bip6="" bip="" bip6="" u_tot="0" u_act="0" f_en="no" f_cnt="0"
    local sni_en="no" lm_json="{}" q24="0" b24="0" sni_act="0" sni_d24="0" sni_u24="0" qdb_live="no"
    domain=$(config_get domain "") || domain=""
    cert_mode=$(config_get cert_mode "") || cert_mode=""
    cert_host=$(config_get cert_host "") || cert_host=""
    cert_path=$(config_get cert_path "") || cert_path=""
    if [ -n "$domain" ]; then
        days=$(certs_days_left "$cert_path" 2>/dev/null) || days=""
        cert_until=$(certs_expiry_iso "$cert_path" 2>/dev/null) || cert_until=""
        IFS=$'\t' read -r reg_st reg_iso <<<"$(domain_expiry_cached "$domain" 2>/dev/null)"
    elif [ "$cert_mode" = "ip" ] || [ -n "$cert_host" ]; then
        days=$(certs_days_left "$cert_path" 2>/dev/null) || days=""
        hours=$(_bot_cert_hours_left "$cert_path") || hours=""
        cert_until=$(certs_expiry_iso "$cert_path" 2>/dev/null) || cert_until=""
    fi
    doh_url=$(godns_doh_url) || doh_url=""
    ups=$(config_get upstream_ids "") || ups=""
    if [ -n "$ups" ]; then
        n=$(printf '%s' "$ups" | tr ',' '\n' | grep -c .) || n=0
    fi
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    bip=$(godns_bind_ip) || bip=""
    bip6=$(godns_bind_ip6) || bip6=""
    [ "$raw_bip" = "none" ] && bip="none"
    [ "$raw_bip6" = "none" ] && bip6="none"
    u_tot=$(users_count 2>/dev/null) || u_tot="0"
    u_act=$(users_active_count 2>/dev/null) || u_act="0"
    f_en=$(config_get filters_enabled "no") || f_en="no"
    f_cnt=$(json_get "${GODNS_FILTERS_VAR:-${GODNS_STATS_DIR:-/var/lib/godns}/filters}/meta.json" "total_effective" "0" 2>/dev/null) || f_cnt="0"
    sni_en=$(config_get sni_proxy_enabled "no") || sni_en="no"
    lm_json=$(_bot_live_metrics_json --tsv) || lm_json=$'no\t0\t0\t0\t0\t0'
    IFS=$'\t' read -r qdb_live q24 b24 sni_act sni_d24 sni_u24 <<<"$lm_json"

    printf 'version\t%s\n'      "$GODNS_VERSION"
    printf 'state\t%s\n'        "$state"
    printf 'drift\t%s\n'        "$drift"
    printf 'bind_ip\t%s\n'      "$bip"
    printf 'bind_ip6\t%s\n'     "$bip6"
    printf 'domain\t%s\n'       "$domain"
    printf 'cert_mode\t%s\n'    "$cert_mode"
    printf 'cert_host\t%s\n'    "$cert_host"
    printf 'cert_days\t%s\n'    "$days"
    printf 'cert_until\t%s\n'   "$cert_until"
    printf 'ipcert_days_left\t%s\n'  "$days"
    printf 'ipcert_hours_left\t%s\n' "$hours"
    printf 'reg_status\t%s\n'   "${reg_st:-pending}"
    printf 'reg_until\t%s\n'    "${reg_iso:-}"
    printf 'doh_url\t%s\n'      "$doh_url"
    printf 'doh_port\t%s\n'     "$(config_get doh_port "")"
    printf 'dot_enabled\t%s\n'  "$(config_get dot_enabled "no")"
    printf 'dot_port\t%s\n'     "$(config_get dot_port "853")"
    printf 'policy\t%s\n'       "$(config_get policy "")"
    printf 'upstreams\t%s\n'    "$ups"
    printf 'upstream_count\t%s\n' "$n"
    printf 'users_total\t%s\n'  "${u_tot:-0}"
    printf 'users_active\t%s\n' "${u_act:-0}"
    printf 'filters_enabled\t%s\n' "$f_en"
    printf 'filters_rules\t%s\n' "${f_cnt:-0}"
    printf 'filters_action\t%s\n' "$(config_get filters_action "nxdomain")"
    printf 'filters_schedule\t%s\n' "$(config_get filters_schedule "off")"
    printf 'ratelimit_qps\t%s\n' "$(engine_ratelimit_qps 2>/dev/null || config_get ratelimit_qps "200")"
    printf 'qdb_live\t%s\n'     "${qdb_live:-no}"
    printf 'q24\t%s\n'          "${q24:-0}"
    printf 'b24\t%s\n'          "${b24:-0}"
    printf 'sni_enabled\t%s\n'  "${sni_en:-no}"
    printf 'sni_active_conns\t%s\n' "${sni_act:-0}"
    printf 'sni_24h_down\t%s\n' "${sni_d24:-0}"
    printf 'sni_24h_up\t%s\n'   "${sni_u24:-0}"

    # Адрес мини-приложения — ТОЛЬКО через webui_url из lib/webui.sh и
    # ТОЛЬКО когда панель реально установлена, включена и публичный HTTPS
    # не отключён (иначе кнопка «Веб-панель» вела бы в никуда).
    local wu="" w_inst="no" w_run="no" w_pub=""
    w_pub=$(config_get webui_public_enabled "yes") || w_pub="yes"
    if webui_installed 2>/dev/null; then
        w_inst="yes"
        if webui_running 2>/dev/null; then w_run="yes"; fi
        if [ "$(config_get webui_enabled "yes")" != "no" ] && [ "$w_pub" != "no" ]; then
            wu=$(webui_url) || wu=""
        fi
    fi
    printf 'webui_installed\t%s\n' "$w_inst"
    printf 'webui_running\t%s\n' "$w_run"
    printf 'webui_public_enabled\t%s\n' "$w_pub"
    printf 'webui_url\t%s\n' "$wu"
    return 0
}

# ── Статистика запросов ─────────────────────────────────────────────────
bot_act_stats() {
    # Полный экран — только когда файл срезов есть. Ветку «файла нет»
    # обрабатываем сами: в godns_stats_screen там живёт confirm с
    # умолчанием «да», который в неинтерактивном запуске молча ставил бы
    # таймер — побочный эффект от кнопки «показать».
    if [ ! -f "$GODNS_STATS_FILE" ]; then
        log_info "$(t stats_no_data_yet)"
        if ! godns_stats_timer_active; then
            log_warning "$(tf stats_timer_off "${GODNS_STATS_UNIT}.timer")"
        else
            log_dim "$(t stats_first_slice_hint)"
        fi
        return 0
    fi
    godns_stats_screen
}

# ── Сертификат ──────────────────────────────────────────────────────────
# Зеркало godns.sh:cert_show_current — та же карточка, тот же порядок.
bot_act_cert_info() {
    local c; c=$(config_get cert_path "") || c=""
    if [ -z "$c" ] || [ ! -f "$c" ]; then
        log_warning "$(t cert_none_configured)"
        return 0
    fi
    kv_row "$(t plan_domain)" "$(config_get domain "")"          14
    kv_row "$(t cert_file)"   "$c"                               14
    # Дата, а не только «сколько осталось»: числом нельзя свериться с
    # письмом от Let's Encrypt.
    kv_row "$(t cert_until)"  "$(_bot_human_date "$(certs_expiry_iso "$c" 2>/dev/null)")" 14
    kv_row "$(t cert_days)"   "$(certs_days_left "$c")"          14
    kv_row "$(t cert_san)"    "$(certs_san_list "$c")"           14
    return 0
}

# Зеркало godns.sh:cert_reinstall_hook.
bot_act_cert_hook() {
    local d; d=$(config_get domain "") || d=""
    if [ -z "$d" ]; then log_warning "$(t cert_none_configured)"; return 1; fi
    if certs_setup_renewal_reaction "$d" "$(config_get cert_path "")"; then
        log_success "$(t cert_hook_ok)"
        return 0
    fi
    return 1
}

# ── Апстримы ────────────────────────────────────────────────────────────
bot_act_upstream_report() { engine_upstream_report; }

# Зеркало godns.sh:measure_only.
bot_act_measure() {
    local results
    log_info "$(t prov_measuring)"
    results=$(bench_run_all) || results=""
    if [ -z "$results" ]; then log_warning "$(t prov_measure_failed)"; return 1; fi
    local n=0 id
    while IFS= read -r id; do
        [ -n "$id" ] || continue
        n=$((n + 1))
        prov_render_row "$id" "$n" "no" "$(bench_fmt_latency "$results" "$id")"
    done < <(prov_menu_ids)
    return 0
}

# Смена политики. Значения — те же, что пишет wizard_policy.
bot_act_policy_set() {
    local p="${1:-}"
    case "$p" in
        fastest|roundrobin) ;;
        *) log_error "policy: fastest|roundrobin"; return 1 ;;
    esac
    config_set policy "$p" || return 1
    bot_apply_if_installed
}

# ── Порты и путь ────────────────────────────────────────────────────────
bot_act_ports_info() {
    local raw_bip="" raw_bip6="" bip="" bip6=""
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    bip=$(godns_bind_ip) || bip=""
    bip6=$(godns_bind_ip6) || bip6=""
    case "$bip" in none|NONE|off|OFF) bip=""; raw_bip="none" ;; esac
    case "$bip6" in none|NONE|off|OFF) bip6=""; raw_bip6="none" ;; all|ALL|'*'|'::') bip6="" ;; esac
    if [ "$raw_bip" = "none" ]; then
        kv_row "$(t dash_bind_ip)" "$(tf dash_bind_v6_only "${bip6:-::}")" 16
    elif [ -n "$bip" ] && [ -n "$bip6" ]; then
        kv_row "$(t dash_bind_ip)" "${bip} + ${bip6}" 16
    elif [ -n "$bip" ]; then
        kv_row "$(t dash_bind_ip)" "$bip" 16
    elif [ -n "$bip6" ]; then
        kv_row "$(t dash_bind_ip)" "$bip6" 16
    elif [ "$raw_bip6" = "none" ]; then
        kv_row "$(t dash_bind_ip)" "$(t dash_bind_v4_only)" 16
    else
        kv_row "$(t dash_bind_ip)" "$(t dash_bind_all)" 16
    fi
    kv_row "$(t bot_ports_doh)" "$(config_get doh_port "")"  16
    if [ "$(config_get dot_enabled no)" = "yes" ]; then
        kv_row "$(t bot_ports_dot)" "$(config_get dot_port 853)" 16
    else
        kv_row "$(t bot_ports_dot)" "$(t dash_dot_off)" 16
    fi
    kv_row "$(t bot_ports_path)" "/$(config_get doh_path "")" 16
    return 0
}

# Зеркало godns.sh:rotate_path, без интерактивного показа сниппетов.
bot_act_rotate_path() {
    local p old
    old=$(config_get doh_path "") || old=""
    # Тот же порядок проверок, что в godns.sh:rotate_path. Без него пустой
    # путь от сорвавшегося генератора уезжал в конфиг, а «новый адрес» в
    # ответе бота указывал в никуда.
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
            config_set doh_path "$old" || true
            log_error "$(t reconf_apply_failed)"
            log_warning "$(t ports_newpath_rolled_back)"
            return 1
        fi
        godns_mark_applied || true
    fi
    log_success "$(tf ports_newpath_ok "$p")"
    printf 'new_url\t%s\n' "$(godns_doh_url)"
    return 0
}

# Зеркало godns.sh:toggle_dot — обе ветки, без confirm (подтвердил бот).
bot_act_dot_on() {
    local port="" raw_bip="" raw_bip6="" bip="" bip6="" chk_ip="" own=""
    if [ "$(config_get dot_enabled "no")" = "yes" ]; then
        log_info "$(tf ports_dot_now_on "$(config_get dot_port 853)")"
        return 0
    fi
    port=$(config_get dot_port "853")
    if [ "$port" != "853" ]; then
        log_warning "$(tf ports_dot_nonstd "$port")"
    fi
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    bip=$(godns_bind_ip) || bip=""
    bip6=$(godns_bind_ip6) || bip6=""
    case "$bip" in none|NONE|off|OFF) bip=""; raw_bip="none" ;; esac
    case "$bip6" in none|NONE|off|OFF) bip6=""; raw_bip6="none" ;; all|ALL|'*'|'::') bip6="" ;; esac
    if [ "$raw_bip" != "none" ]; then
        if port_in_use_on_ip "$port" "$bip"; then
            own=$(port_owner_on_ip "$port" "$bip") || own=""
            if ! bot_port_is_ours "$own"; then
                log_error "$(tf ports_busy "$port" "${own:-?}")"
                return 1
            fi
        fi
    fi
    if [ "$raw_bip6" != "none" ]; then
        chk_ip="${bip6:-::}"
        if port_in_use_on_ip "$port" "$chk_ip"; then
            own=$(port_owner_on_ip "$port" "$chk_ip") || own=""
            if ! bot_port_is_ours "$own"; then
                log_error "$(tf ports_busy "$port" "${own:-?}")"
                return 1
            fi
        fi
    fi
    config_set dot_enabled "yes" || return 1
    config_set dot_port "$port" || return 1
    log_success "$(tf ports_dot_on "$port")"
    bot_apply_if_installed
}

bot_act_dot_off() {
    if [ "$(config_get dot_enabled "no")" != "yes" ]; then
        log_info "$(t dash_dot_off)"
        return 0
    fi
    config_set dot_enabled "no" || return 1
    log_success "$(t ports_dot_off)"
    log_dim "$(t ports_dot_android_lost)"
    bot_apply_if_installed
}

# Зеркало godns.sh:_port_is_ours (проверяет имя службы и MainPID юнита).
bot_port_is_ours() {
    local owner="${1:-}" svc="" main_pid=""
    [ -n "$owner" ] || return 1
    svc=$(engine_name 2>/dev/null) || svc=""
    if command -v systemctl >/dev/null 2>&1; then
        main_pid=$(systemctl show -p MainPID --value "${GODNS_SERVICE:-dnsdist}" 2>/dev/null) || main_pid=""
        case "$main_pid" in
            ''|0|*[!0-9]*) main_pid="" ;;
        esac
        if [ -n "$main_pid" ]; then
            case "$owner" in
                *"pid=${main_pid}"*|*"(${main_pid})"*) return 0 ;;
            esac
        fi
    fi
    case "$owner" in
        *dnsdist*) return 0 ;;
        *"${svc}"*) [ -n "$svc" ] && return 0 ;;
    esac
    return 1
}

# Read-only IP map & neighbours summary.
bot_act_ip_map_info() {
    local mjson=""
    mjson=$(webui_ip_map_json 2>/dev/null) || mjson=""
    if [ -z "$mjson" ]; then
        log_warning "$(t ipmap_comp_none)"
        return 0
    fi
    GODNS_IPMAP_JSON="$mjson" \
    GODNS_H_IPS="$(t ipmap_ips_hdr)" \
    GODNS_H_COMP="$(t ipmap_comp_hdr)" \
    GODNS_H_NONE="$(t ipmap_comp_none)" \
    GODNS_S_FREE="$(t ipmap_port_free)" \
    python3 - <<'IPY'
import json, os, sys
doc = json.loads(os.environ.get("GODNS_IPMAP_JSON") or "{}")
ips = doc.get("ips") or []
comps = doc.get("competitors") or []
free_w = os.environ["GODNS_S_FREE"]
sys.stdout.write(os.environ["GODNS_H_IPS"] + "\n")
for it in ips:
    ip = it.get("ip") or "?"
    v443 = it.get("verdict_443") or "?"
    p443 = it.get("owner_443") or free_w
    p853 = it.get("owner_853") or free_w
    p80 = it.get("owner_80") or free_w
    sys.stdout.write(f"• {ip} [{v443}] — :443 {p443} · :853 {p853} · :80 {p80}\n")
sys.stdout.write("\n" + os.environ["GODNS_H_COMP"] + "\n")
if not comps:
    sys.stdout.write(os.environ["GODNS_H_NONE"] + "\n")
else:
    for c in comps:
        st = "on" if c.get("active") else "off"
        dom = f" ({c['domain']})" if c.get("domain") else ""
        sys.stdout.write(f"• {c.get('name') or c.get('id')} [{st}]{dom}\n")
IPY
    return 0
}

bot_act_ratelimit_set() {
    local qps="${1:-200}"
    case "$qps" in
        0|100|200|500|1000) ;;
        *) log_error "ratelimit: 0|100|200|500|1000"; return 1 ;;
    esac
    config_set ratelimit_qps "$qps" || return 1
    if [ "$qps" = "0" ]; then
        log_success "$(t rl_set_off)"
    else
        log_success "$(tf rl_set "$qps")"
    fi
    bot_apply_if_installed
}

# Зеркало хвоста godns.sh:reconfigure: применить, если развёрнуто.
bot_apply_if_installed() {
    if ! engine_is_installed; then
        log_dim "$(t reconf_not_installed)"
        return 0
    fi
    if engine_apply; then
        godns_mark_applied || true
        # ГРАБЛИ: здесь не было открытия портов, хотя это зеркало хвоста
        # `reconfigure` из godns.sh. Админ жал в боте «Включить DoT», бот
        # рапортовал «Конфигурация применена», dnsdist слушал :853, а ufw
        # его резал — клиенты получали таймаут при зелёном ответе бота.
        # SSH-путь и панель порт открывают, бот не открывал.
        godns_fw_apply_ports || true
        log_success "$(t reconf_applied)"
        return 0
    fi
    log_error "$(t reconf_apply_failed)"
    log_warning "$(t reconf_saved_not_applied)"
    return 1
}

# ── Проверка ────────────────────────────────────────────────────────────
bot_act_test_quick() { selftest_quick; }
bot_act_test_full()  { selftest_full; }
bot_act_test_leak()  { selftest_leak_audit; }

# Проверка снаружи раскрывает host:port третьей стороне — согласие уже
# дано кнопкой в боте, поэтому её confirm кормим готовым «y».
bot_act_test_external() {
    printf 'y\n' | selftest_external_check
}

# ── Как подключаться ────────────────────────────────────────────────────
bot_act_snippets() {
    local section="${1:-all}"
    selftest_load_ctx
    if [ -z "${ST_DOMAIN:-}" ]; then
        log_error "$(t test_no_domain)"
        return 1
    fi
    echo -e "  $(t test_snip_url)  $(st_doh_url "$ST_DOH_PATH")"
    if selftest_dot_on; then
        echo -e "  $(t test_snip_dot)  ${ST_DOMAIN}:${ST_DOT_PORT}"
    else
        echo -e "  $(t test_snip_dot)  $(t test_snip_dot_off)"
    fi
    echo ""
    case "$section" in
        routers)  selftest_snip_routers ;;
        os)       selftest_snip_os ;;
        browsers) selftest_snip_browsers ;;
        profile)  selftest_snip_apple_profile ;;
        all)      selftest_snip_all ;;
        *) log_error "snippets: routers|os|browsers|profile|all"; return 1 ;;
    esac
}

# QR и профиль для телефонов. Файлы кладутся в каталог состояния бота:
# он принадлежит пользователю бота (бот их читает и отправляет), а пишет
# сюда root — демон. Строки TGPHOTO:/TGFILE: — контракт с bot.py: он
# вынимает их из вывода и шлёт содержимое фотографией/документом, а весь
# остальной текст уходит сообщением как обычно.
bot_act_phone_qr() {
    local kind="${1:-android}"
    selftest_load_ctx
    if [ -z "${ST_DOMAIN:-}" ]; then
        log_error "$(t test_no_domain)"
        return 1
    fi
    local share="${GODNS_BOT_STATE:-/opt/godns/bot/state}/share"
    mkdir -p "$share" 2>/dev/null || true
    # Пишем от root, а ЧИТАЕТ бот — непривилегированный godns-bot.
    # Без chown файлы выходили root:root 0600, бот получал EACCES, и
    # отправка фото/документа молча не работала. Поймано аудитом; мой
    # живой тест это пропустил, потому что гонял чтение от root же.
    chown "${GODNS_BOT_USER:-godns-bot}:${GODNS_BOT_USER:-godns-bot}" "$share" 2>/dev/null || true
    chmod 700 "$share" 2>/dev/null || true

    case "$kind" in
        android)
            local tp=""
            tp=$(config_get dot_port "853") || tp="853"
            if ! selftest_dot_on; then
                echo -e "  $(t test_snip_android_nodot)"
                echo -e "  $(t test_snip_android_nodot2)"
                echo -e "  $(t qr_android_enable_hint)"
                return 0
            fi
            if [ "$tp" != "853" ]; then
                echo -e "  $(tf test_snip_android_port "$tp")"
                echo -e "  $(t qr_android_fix_port)"
                return 0
            fi
            echo -e "  $(t test_snip_android)"
            echo -e "  ${ST_DOMAIN}"
            echo -e "  $(t test_snip_android_warn)"
            if godns_qr_ensure; then
                local png="${share}/qr-android.png"
                if godns_qr_png "$ST_DOMAIN" "$png"; then
                    chown "${GODNS_BOT_USER:-godns-bot}:${GODNS_BOT_USER:-godns-bot}" "$png" 2>/dev/null || true
                    chmod 600 "$png" 2>/dev/null || true
                    printf 'TGPHOTO:%s\n' "$png"
                fi
            fi
            return 0
            ;;
        ios)
            local profile=""
            local prc=0
            profile=$(st_apple_profile_write) || prc=$?
            if [ "$prc" -eq 2 ]; then
                echo -e "  $(t test_snip_prof_impossible)"
                echo -e "  $(t test_snip_prof_impossible_why)"
                return 0
            fi
            if [ -z "$profile" ]; then
                log_error "$(t test_snip_prof_fail)"
                return 1
            fi
            # Профиль копируем в каталог бота: оригинал в /opt/godns
            # бот-пользователю не читается, и это правильно.
            local copy="${share}/godns-doh.mobileconfig"
            cp -f "$profile" "$copy" 2>/dev/null || return 1
            chown "${GODNS_BOT_USER:-godns-bot}:${GODNS_BOT_USER:-godns-bot}" "$copy" 2>/dev/null || true
            chmod 600 "$copy" 2>/dev/null || true
            echo -e "  $(t qr_ios_bot_what)"
            echo -e "  $(t test_snip_ios2)"
            echo -e "  $(t test_snip_ios3)"
            echo -e "  $(t test_snip_unsigned)"
            printf 'TGFILE:%s\n' "$copy"
            return 0
            ;;
        *) log_error "phone_qr: android|ios"; return 1 ;;
    esac
}

# ── Служба ──────────────────────────────────────────────────────────────
bot_act_svc_status() { engine_status; }

bot_act_svc_start() {
    if ! engine_is_installed; then
        log_warning "$(t reconf_not_installed)"
        return 1
    fi
    if systemctl start "$GODNS_SERVICE" 2>&1; then
        log_success "$(t bot_svc_started)"
        return 0
    fi
    log_error "$(t bot_svc_start_failed)"
    return 1
}

bot_act_svc_stop() {
    if systemctl stop "$GODNS_SERVICE" 2>&1; then
        log_success "$(t bot_svc_stopped)"
        return 0
    fi
    log_error "$(t bot_svc_stop_failed)"
    return 1
}

# Зеркало godns.sh:service_restart: у dnsdist «перезапустить» = «применить
# текущий config.json», и после успеха отпечаток обязан обновиться.
bot_act_svc_apply() {
    engine_apply || return 1
    godns_mark_applied || true
    return 0
}

bot_act_svc_logs() {
    local n="${1:-60}"
    case "$n" in ''|*[!0-9]*) n=60 ;; esac
    [ "$n" -gt 200 ] && n=200
    engine_logs "$n"
}

bot_act_svc_showconf()  { engine_show_config; }
bot_act_reload_certs()  { engine_reload_certs; }

# ── Наблюдение ──────────────────────────────────────────────────────────
bot_act_qlog_state() {
    local s
    s=$(engine_query_log_state 2>/dev/null) || s="unknown"
    printf 'qlog\t%s\n' "$s"
    return 0
}
bot_act_qlog_on()  { engine_query_log_enable; }
bot_act_qlog_off() { engine_query_log_disable; }
bot_act_logs_report() { godns_logs_report; }

# ── Копии ───────────────────────────────────────────────────────────────
bot_act_backup_create() {
    local out=""
    out=$(godns_backup_create "tg-bot") || return 1
    printf 'archive\t%s\n' "$out"
    return 0
}

bot_act_backup_list() { godns_backup_list; }

bot_act_backup_schedule_status() { godns_backup_schedule_status; }

bot_act_backup_schedule_set() {
    local freq="${1:-}"
    case "$freq" in
        daily|weekly|monthly|off) ;;
        *) log_error "schedule: daily|weekly|monthly|off"; return 1 ;;
    esac
    godns_backup_schedule_set "$freq"
}

# ── Свои апстримы ───────────────────────────────────────────────────────
# Тонкая обёртка над lib/webui.sh — ровно те же функции зовёт мост панели
# (bridge.sh), второго пути «своих» нет. Порядок argv закреплён демоном
# (botd.py ACTIONS): probe — proto host port ack; add — proto host port
# name enable ack; remove — id. Путь DoH приходит окружением
# GODNS_CUSTOM_PATH, не argv (см. заголовок), и встаёт четвёртым
# параметром lib-функции.
#
# custom_list печатает первой строкой предел своих записей: бот прячет
# кнопку «Добавить», когда предел достигнут, а число он не сочиняет —
# источник один, PROV_CUSTOM_MAX в lib/providers.sh. Остальное — TSV
# webui_custom_list_tsv (set_count, затем строки id/name/proto/addr/sni/
# in_set); бот различает строки по числу полей.
#
# Тела — в несколько строк, не `f() { g; }`: check-callgraph узнаёт вызов по
# первому токену фрагмента, а в однострочнике это `f()`, и опечатка в имени
# lib-функции проезжала бы страж насквозь.
bot_act_custom_list() {
    printf 'max\t%s\n' "${PROV_CUSTOM_MAX:-8}"
    webui_custom_list_tsv
}
bot_act_custom_probe() {
    webui_custom_probe "${1:-}" "${2:-}" "${3:-}" "${GODNS_CUSTOM_PATH:-}" "${4:-no}"
}
bot_act_custom_add() {
    webui_custom_add "${1:-}" "${2:-}" "${3:-}" "${GODNS_CUSTOM_PATH:-}" "${4:-}" "${5:-no}" "${6:-no}"
}
bot_act_custom_remove() {
    webui_custom_remove "${1:-}"
}

# ── Personal DNS users (/dns/<token>) ───────────────────────────────────
bot_act_users_list() {
    local ujson="" lm_json="{}"
    ujson=$(users_list_json) || ujson="[]"
    lm_json=$(_bot_live_metrics_json) || lm_json="{}"
    GODNS_USERS_JSON="$ujson" GODNS_LM="$lm_json" python3 - <<'UPY'
import json, os, sys
arr = json.loads(os.environ.get("GODNS_USERS_JSON", "[]") or "[]")
lm = json.loads(os.environ.get("GODNS_LM", "{}") or "{}")
lm_u = lm.get("users") or {}
lm_sni = lm.get("sni_by_user") or {}
for u in arr:
    uid = str(u.get("id") or "")
    st = u.get("stats") or {}
    lu = lm_u.get(uid) or {}
    ls = lm_sni.get(uid) or {}
    q24 = max(int(st.get("queries_24h", 0) or 0), int(lu.get("q24", 0) or 0))
    b24 = max(int(st.get("blocked_24h", 0) or 0), int(lu.get("b24", 0) or 0))
    en = "yes" if u.get("enabled", True) else "no"
    sni_en = "yes" if u.get("sni_enabled", True) else "no"
    row = [
        "user",
        uid,
        str(u.get("name") or "").replace("\t", " ").replace("\n", " "),
        en,
        str(u.get("filter_mode") or "global"),
        str(q24),
        str(b24),
        str(u.get("doh_url") or ""),
        str(u.get("dot_host") or ""),
        sni_en,
        str(int(ls.get("down", 0) or 0)),
        str(int(ls.get("up", 0) or 0)),
    ]
    sys.stdout.write("\t".join(row) + "\n")
UPY
    return 0
}

bot_act_users_add() {
    local name="${1:-}" fmode="${2:-global}" uid="" udoh="" udot=""
    USERS_LAST_ID=""
    GODNS_USER_TOKEN="${GODNS_USER_TOKEN:-}" users_add "$name" "$fmode" >/dev/null || return 1
    uid="$USERS_LAST_ID"
    [ -n "$uid" ] || return 1
    bot_apply_if_installed || return 1
    udoh=$(users_doh_url "$uid" 2>/dev/null) || udoh=""
    udot=$(users_dot_host "$uid" 2>/dev/null) || udot=""
    users_get_json "$uid" >/dev/null 2>&1 || true
    printf 'uid\t%s\nname\t%s\ndoh_url\t%s\ndot_host\t%s\n' "$uid" "$name" "$udoh" "$udot"
    return 0
}

bot_act_users_toggle() {
    local uid="${1:-}" want="${2:-}"
    users_set_enabled "$uid" "$want" || return 1
    bot_apply_if_installed
}

bot_act_users_card() {
    local uid="${1:-}" ujson="" udoh="" udot="" lm_json="{}" sni_glob="no"
    ujson=$(users_get_json "$uid") || return 1
    udoh=$(users_doh_url "$uid" 2>/dev/null) || udoh=""
    if [ "$(config_get dot_enabled "no")" = "yes" ]; then
        udot=$(users_dot_host "$uid" 2>/dev/null) || udot=""
    fi
    sni_glob=$(config_get sni_proxy_enabled "no") || sni_glob="no"
    lm_json=$(_bot_live_metrics_json) || lm_json="{}"
    GODNS_UJSON="$ujson" GODNS_UDOH="$udoh" GODNS_UDOT="$udot" GODNS_LM="$lm_json" GODNS_SNI_GLOB="$sni_glob" python3 - <<'UCPY'
import json, os, sys
d = json.loads(os.environ.get("GODNS_UJSON") or "{}")
lm = json.loads(os.environ.get("GODNS_LM") or "{}")
uid = str(d.get("id") or "")
st = d.get("stats") or {}
lu = (lm.get("users") or {}).get(uid) or {}
ls = (lm.get("sni_by_user") or {}).get(uid) or {}
q1h = max(int(st.get("queries_1h", 0) or 0), int(lu.get("q1h", 0) or 0))
q24 = max(int(st.get("queries_24h", 0) or 0), int(lu.get("q24", 0) or 0))
qtot = max(int(st.get("queries_total", 0) or 0), int(lu.get("qtot", 0) or 0))
b24 = max(int(st.get("blocked_24h", 0) or 0), int(lu.get("b24", 0) or 0))
rows = [
    ("uid", uid),
    ("name", str(d.get("name") or "").replace("\t", " ").replace("\n", " ")),
    ("enabled", "yes" if d.get("enabled", True) else "no"),
    ("sni_enabled", "yes" if d.get("sni_enabled", True) else "no"),
    ("sni_proxy_enabled", "yes" if os.environ.get("GODNS_SNI_GLOB") == "yes" else "no"),
    ("sni_24h_down", str(int(ls.get("down", 0) or 0))),
    ("sni_24h_up", str(int(ls.get("up", 0) or 0))),
    ("filter_mode", str(d.get("filter_mode") or "global")),
    ("q1h", str(q1h)),
    ("q24", str(q24)),
    ("qtot", str(qtot)),
    ("b24", str(b24)),
    ("doh_url", os.environ.get("GODNS_UDOH") or ""),
    ("dot_host", os.environ.get("GODNS_UDOT") or ""),
]
for k, v in rows:
    sys.stdout.write(f"{k}\t{v}\n")
UCPY
    return 0
}

bot_act_users_sni_toggle() {
    local uid="${1:-}" cur="yes" want="no" ujson=""
    case "$uid" in
        _admin)
            cur=$(config_get sni_admin_enabled "yes") || cur="yes"
            [ "$cur" = "yes" ] && want="no" || want="yes"
            config_set sni_admin_enabled "$want" || return 1
            ;;
        _dot)
            cur=$(config_get sni_dot_enabled "yes") || cur="yes"
            [ "$cur" = "yes" ] && want="no" || want="yes"
            config_set sni_dot_enabled "$want" || return 1
            ;;
        u_[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f])
            users_ensure_init || return 1
            ujson=$(users_get_json "$uid") || return 1
            cur=$(GODNS_UJSON="$ujson" python3 - <<'USTPY'
import json, os, sys
d = json.loads(os.environ.get("GODNS_UJSON") or "{}")
sys.stdout.write("yes" if d.get("sni_enabled", True) else "no")
USTPY
            ) || cur="yes"
            [ "$cur" = "yes" ] && want="no" || want="yes"
            users_set_sni "$uid" "$want" || return 1
            ;;
        *)
            log_error "invalid user id: ${uid}"
            return 1
            ;;
    esac
    bot_apply_if_installed || return 1
    printf 'uid\t%s\nsni_enabled\t%s\n' "$uid" "$want"
    return 0
}

# ── SNI Proxy & Cloudflare WARP egress ──────────────────────────────────
bot_act_sni_status() {
    local enabled="no" eligible="no" inelig_reason="" svc_st="disabled" spoof_v4="" presets_csv=""
    local sni_conf="${GODNS_SNI_CONF:-${GODNS_ETC:-/etc/godns}/sni-config.json}"
    local auth_file="${GODNS_SNI_AUTH_FILE:-${GODNS_SNI_RUN_DIR:-/run/godns-sni}/authorized_clients.json}"
    local lm_json="{}" warp_json="{}" gh_avail="no"

    enabled=$(config_get sni_proxy_enabled "no") || enabled="no"
    spoof_v4=$(config_get sni_spoof_ipv4 "") || spoof_v4=""
    if declare -F sni_check_eligible >/dev/null 2>&1; then
        if inelig_reason=$(sni_check_eligible 2>/dev/null); then
            eligible="yes"
            inelig_reason=""
        else
            eligible="no"
        fi
    else
        inelig_reason="sni_module_missing"
    fi
    if declare -F sni_status >/dev/null 2>&1; then
        svc_st=$(sni_status 2>/dev/null) || svc_st="disabled"
    fi
    if [ -z "$spoof_v4" ] && declare -F sni_spoof_ips >/dev/null 2>&1; then
        local _ips="" _v6=""
        _ips=$(sni_spoof_ips 2>/dev/null) || _ips="|"
        IFS='|' read -r spoof_v4 _v6 <<<"$_ips"
    fi
    if declare -F sni_presets_get >/dev/null 2>&1; then
        presets_csv=$(sni_presets_get 2>/dev/null) || presets_csv="gemini,openai,claude,dev_ai"
    else
        presets_csv="gemini,openai,claude,dev_ai"
    fi
    lm_json=$(_bot_live_metrics_json) || lm_json="{}"
    if declare -F warp_status_json >/dev/null 2>&1; then
        warp_json=$(warp_status_json 2>/dev/null) || warp_json="{}"
    fi
    if declare -F godns_gh_token_read >/dev/null 2>&1; then
        local _gt=""
        _gt=$(godns_gh_token_read 2>/dev/null) || _gt=""
        [ -n "$_gt" ] && gh_avail="yes"
        _gt=""
    fi

    GODNS_SNI_EN="$enabled" \
    GODNS_SNI_EL="$eligible" \
    GODNS_SNI_ER="$inelig_reason" \
    GODNS_SNI_SVC="$svc_st" \
    GODNS_SNI_IPV4="$spoof_v4" \
    GODNS_SNI_PRESETS="$presets_csv" \
    GODNS_SNI_CONF_P="$sni_conf" \
    GODNS_SNI_AUTH_P="$auth_file" \
    GODNS_LM="$lm_json" \
    GODNS_WARP_JSON="$warp_json" \
    GODNS_GH_AVAIL="$gh_avail" \
    python3 - <<'SSPY'
import json, os, sys

sni_conf = {}
cp = os.environ.get("GODNS_SNI_CONF_P") or ""
if cp and os.path.isfile(cp) and not os.path.islink(cp):
    try:
        loaded = json.loads(open(cp, encoding="utf-8").read())
        if isinstance(loaded, dict):
            sni_conf = loaded
    except Exception:
        pass

dev_cnt = 0
ap = os.environ.get("GODNS_SNI_AUTH_P") or ""
if ap and os.path.isfile(ap) and not os.path.islink(ap):
    try:
        adoc = json.loads(open(ap, encoding="utf-8").read())
        if isinstance(adoc, dict):
            clients = adoc.get("clients")
            if isinstance(clients, dict):
                dev_cnt = len(clients)
            elif isinstance(clients, list):
                dev_cnt = len(clients)
    except Exception:
        pass

try:
    lm = json.loads(os.environ.get("GODNS_LM") or "{}")
    if not isinstance(lm, dict):
        lm = {}
except Exception:
    lm = {}

try:
    wp = json.loads(os.environ.get("GODNS_WARP_JSON") or "{}")
    if not isinstance(wp, dict):
        wp = {}
except Exception:
    wp = {}

raw_exit = str(sni_conf.get("exit_mode") or "direct").strip().lower()
exit_mode = raw_exit if raw_exit in ("direct", "warp", "socks5") else "direct"
presets_csv = str(os.environ.get("GODNS_SNI_PRESETS") or "").strip()
presets_list = [p for p in presets_csv.split(",") if p]

out = {
    "ok": True,
    "enabled": os.environ.get("GODNS_SNI_EN") == "yes",
    "eligible": os.environ.get("GODNS_SNI_EL") == "yes",
    "ineligible_reason": str(os.environ.get("GODNS_SNI_ER") or ""),
    "service_active": os.environ.get("GODNS_SNI_SVC") == "running",
    "status": str(os.environ.get("GODNS_SNI_SVC") or "disabled"),
    "spoof_ipv4": str(os.environ.get("GODNS_SNI_IPV4") or ""),
    "presets": presets_csv,
    "presets_list": presets_list,
    "exit_mode": exit_mode,
    "active_conns": int(lm.get("sni_active_conns") or 0),
    "bytes_24h_down": int(lm.get("sni_24h_down") or 0),
    "bytes_24h_up": int(lm.get("sni_24h_up") or 0),
    "bytes_7d_down": int(lm.get("sni_7d_down") or 0),
    "bytes_7d_up": int(lm.get("sni_7d_up") or 0),
    "devices_count": dev_cnt,
    "warp_installed": bool(wp.get("installed", False)),
    "warp_connected": bool(wp.get("connected", False)),
    "warp_tier": str(wp.get("tier") or "off"),
    "warp_port": int(wp.get("socks_port") or 40000),
    "warp_egress_ip": str(wp.get("egress_ip") or ""),
    "warp_rtt_ms": wp.get("rtt_ms"),
    "gh_token_available": bool(wp.get("gh_token_available")) or (os.environ.get("GODNS_GH_AVAIL") == "yes"),
}
sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
SSPY
    return 0
}

bot_act_sni_toggle() {
    local want="${1:-}"
    if ! declare -F sni_enable >/dev/null 2>&1 || ! declare -F sni_disable >/dev/null 2>&1; then
        log_error "SNI module unavailable"
        return 1
    fi
    case "$want" in
        on|yes|1)
            sni_enable || return 1
            ;;
        off|no|0)
            sni_disable || return 1
            ;;
        *)
            log_error "sni_toggle: expected on|off"
            return 1
            ;;
    esac
    return 0
}

bot_act_sni_preset_toggle() {
    local pid="${1:-}" cur_csv="" next_csv=""
    case "$pid" in
        gemini|openai|claude|dev_ai|dev_vendors|media_work|games|streaming) ;;
        *)
            log_error "unknown SNI preset: ${pid}"
            return 1
            ;;
    esac
    if ! declare -F sni_presets_get >/dev/null 2>&1 || ! declare -F sni_presets_set >/dev/null 2>&1; then
        log_error "SNI module unavailable"
        return 1
    fi
    cur_csv=$(sni_presets_get 2>/dev/null) || cur_csv="gemini,openai,claude,dev_ai"
    next_csv=$(python3 - "$cur_csv" "$pid" <<'SPTPY'
import sys
order = ("gemini", "openai", "claude", "dev_ai", "dev_vendors", "media_work", "games", "streaming")
cur = {x.strip() for x in sys.argv[1].split(",") if x.strip() in order}
pid = sys.argv[2].strip()
if pid in cur:
    cur.discard(pid)
else:
    cur.add(pid)
sys.stdout.write(",".join([p for p in order if p in cur]))
SPTPY
    ) || return 1
    sni_presets_set "$next_csv" || return 1
    if [ "$(config_get sni_proxy_enabled "no")" = "yes" ] && declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
        sni_sync_after_reconfigure || return 1
    fi
    printf 'presets\t%s\n' "$next_csv"
    return 0
}

bot_act_sni_preset_domains() {
    local pid="${1:-}" cat_py="" cand=""
    case "$pid" in
        gemini|openai|claude|dev_ai|dev_vendors|media_work|games|streaming) ;;
        *)
            log_error "unknown SNI preset: ${pid}"
            return 1
            ;;
    esac
    for cand in \
        "${GODNS_SNI_APP_DIR:-/opt/godns/sni}/sni_catalog.py" \
        "${GODNS_WEBUI_DIR:-/opt/godns/web}/sni_catalog.py" \
        "${GODNS_SNI_SRC_DIR:-}/sni_catalog.py" \
        "${GODNS_BOT_LIB:-/opt/godns-installer/lib}/../godns-web/sni_catalog.py"
    do
        if [ -n "$cand" ] && [ -r "$cand" ] && [ ! -L "$cand" ]; then
            cat_py="$cand"
            break
        fi
    done
    if [ -z "$cat_py" ]; then
        log_error "sni_catalog.py not found"
        return 1
    fi
    python3 - "$cat_py" "$pid" <<'SPDPY'
import importlib.util
import sys

cat_path, pid = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("_godns_bot_sni_cat", cat_path)
if spec is None or spec.loader is None:
    sys.exit(1)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
preset = getattr(mod, "PRESETS", {}).get(pid)
if not isinstance(preset, dict):
    sys.exit(1)
for dom in preset.get("domains") or ():
    sys.stdout.write(f"{dom}\n")
SPDPY
}

bot_act_sni_exit_set() {
    local mode="${1:-}" sni_conf="${GODNS_SNI_CONF:-${GODNS_ETC:-/etc/godns}/sni-config.json}"
    local conf_dir="" wport="40000"
    case "$mode" in
        direct|warp) ;;
        *)
            log_error "sni_exit_set: expected direct|warp"
            return 1
            ;;
    esac
    conf_dir=$(dirname "$sni_conf")
    if [ -L "$conf_dir" ] || [ -L "$sni_conf" ]; then
        log_error "refusing symlinked sni-config.json"
        return 1
    fi
    mkdir -p "$conf_dir" 2>/dev/null || return 1
    if declare -F _warp_socks_port >/dev/null 2>&1; then
        wport=$(_warp_socks_port 2>/dev/null) || wport="40000"
    fi
    python3 - "$sni_conf" "$mode" "$wport" <<'SEXPY' || return 1
import json, os, sys, tempfile
cfg_p, mode, wport = sys.argv[1:4]
cfg_d = os.path.dirname(cfg_p) or "."
if os.path.islink(cfg_p) or os.path.islink(cfg_d):
    sys.exit(1)
doc = {}
if os.path.isfile(cfg_p):
    try:
        loaded = json.loads(open(cfg_p, encoding="utf-8").read())
        if isinstance(loaded, dict):
            doc = loaded
    except Exception:
        doc = {}
doc["exit_mode"] = mode
if not doc.get("warp_socks5"):
    doc["warp_socks5"] = f"127.0.0.1:{wport}"
fd, tmp = tempfile.mkstemp(dir=cfg_d, prefix=".sni-exit.")
try:
    os.chmod(tmp, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o640)
    os.replace(tmp, cfg_p)
except Exception:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
SEXPY
    if [ "$(config_get sni_proxy_enabled "no")" = "yes" ] && declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
        sni_sync_after_reconfigure || return 1
    fi
    printf 'exit_mode\t%s\n' "$mode"
    return 0
}

bot_act_warp_setup() {
    if ! declare -F warp_oneclick_setup >/dev/null 2>&1; then
        printf '{"ok":false,"tier":"off","last_reason":"warp-lib-missing","sni_activated":false}\n'
        return 1
    fi
    # Optional WARP+ key is read strictly from GODNS_WARP_KEY_FILE inside warp_oneclick_setup.
    warp_oneclick_setup "" "yes"
}

bot_act_warp_apply_key() {
    local rc=0 reason="" st_json="{}" tmp_kf=""
    if ! declare -F warp_apply_key >/dev/null 2>&1; then
        printf '{"ok":false,"tier":"off","last_reason":"warp-lib-missing","masked_key":"","egress_ip":""}\n'
        return 1
    fi
    if [ -z "${GODNS_WARP_KEY_FILE:-}" ] && [ ! -t 0 ]; then
        local _stdin_key=""
        IFS= read -r _stdin_key || _stdin_key=""
        if [ -n "$_stdin_key" ]; then
            tmp_kf=$(mktemp "${TMPDIR:-/tmp}/.godns-bot-wk.XXXXXX") || tmp_kf=""
            if [ -n "$tmp_kf" ]; then
                chmod 0600 "$tmp_kf" 2>/dev/null || true
                printf '%s' "$_stdin_key" > "$tmp_kf"
                GODNS_WARP_KEY_FILE="$tmp_kf"
                export GODNS_WARP_KEY_FILE
            fi
        fi
        _stdin_key=""
    fi
    if [ -z "${GODNS_WARP_KEY_FILE:-}" ] || [ ! -f "${GODNS_WARP_KEY_FILE}" ] || [ -L "${GODNS_WARP_KEY_FILE}" ]; then
        [ -n "$tmp_kf" ] && rm -f "$tmp_kf" 2>/dev/null || true
        printf '{"ok":false,"tier":"off","last_reason":"missing-key","masked_key":"","egress_ip":""}\n'
        return 1
    fi
    warp_apply_key "" >/dev/null || rc=$?
    [ -n "$tmp_kf" ] && rm -f "$tmp_kf" 2>/dev/null || true
    reason="${GODNS_WARP_LAST_REASON:-ok}"
    if declare -F warp_status_json >/dev/null 2>&1; then
        st_json=$(warp_status_json --probe 2>/dev/null) || st_json="{}"
    fi
    python3 - "$rc" "$reason" "$st_json" <<'WAKPY'
import json, sys
rc = int(sys.argv[1])
rsn = sys.argv[2]
try:
    st = json.loads(sys.argv[3])
    if not isinstance(st, dict):
        st = {}
except Exception:
    st = {}
out = {
    "ok": (rc == 0),
    "tier": str(st.get("tier") or "off"),
    "last_reason": "ok" if rc == 0 else rsn,
    "reason": "ok" if rc == 0 else rsn,
    "masked_key": str(st.get("masked_key") or ""),
    "egress_ip": str(st.get("egress_ip") or ""),
}
sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
WAKPY
    return "$rc"
}

bot_act_users_qr() {
    local uid="${1:-}" udoh="" share="" png=""
    udoh=$(users_doh_url "$uid" 2>/dev/null) || udoh=""
    if [ -z "$udoh" ]; then
        log_error "$(t test_no_domain)"
        return 1
    fi
    share="${GODNS_BOT_STATE:-/opt/godns/bot/state}/share"
    mkdir -p "$share" 2>/dev/null || true
    chown "${GODNS_BOT_USER:-godns-bot}:${GODNS_BOT_USER:-godns-bot}" "$share" 2>/dev/null || true
    chmod 700 "$share" 2>/dev/null || true
    if ! godns_qr_ensure; then
        log_warning "$(t qr_no_pkg)"
        return 1
    fi
    png="${share}/qr-${uid}.png"
    if ! godns_qr_png "$udoh" "$png"; then
        return 1
    fi
    chown "${GODNS_BOT_USER:-godns-bot}:${GODNS_BOT_USER:-godns-bot}" "$png" 2>/dev/null || true
    chmod 600 "$png" 2>/dev/null || true
    printf '%s\n' "$udoh"
    printf 'TGPHOTO:%s\n' "$png"
    return 0
}

bot_act_users_profile() {
    local uid="${1:-}" ujson="" parsed="" uname="" uslug="" upath=""
    local share="" dest="" prc=0 out=""
    selftest_load_ctx
    if [ -z "${ST_DOMAIN:-}" ]; then
        log_error "$(t test_no_domain)"
        return 1
    fi
    ujson=$(users_get_json "$uid") || return 1
    parsed=$(GODNS_UJSON="$ujson" python3 - <<'UPPY'
import json, os, sys
d = json.loads(os.environ.get("GODNS_UJSON") or "{}")
sys.stdout.write("\t".join([
    str(d.get("name") or "").replace("\t", " "),
    str(d.get("slug") or ""),
    str(d.get("path") or ""),
]))
UPPY
    ) || return 1
    uname="${parsed%%$'\t'*}"; parsed="${parsed#*$'\t'}"
    uslug="${parsed%%$'\t'*}"; upath="${parsed#*$'\t'}"
    [ -n "$upath" ] || return 1
    share="${GODNS_BOT_STATE:-/opt/godns/bot/state}/share"
    mkdir -p "$share" 2>/dev/null || true
    chown "${GODNS_BOT_USER:-godns-bot}:${GODNS_BOT_USER:-godns-bot}" "$share" 2>/dev/null || true
    chmod 700 "$share" 2>/dev/null || true
    dest="${share}/godns-${uslug:-$uid}.mobileconfig"
    out=$(st_apple_profile_write "$dest" "$upath" "$uname") || prc=$?
    if [ "$prc" -eq 2 ]; then
        echo -e "  $(t test_snip_prof_impossible)"
        echo -e "  $(t test_snip_prof_impossible_why)"
        return 0
    fi
    if [ -z "$out" ] || [ ! -f "$dest" ]; then
        log_error "$(t test_snip_prof_fail)"
        return 1
    fi
    chown "${GODNS_BOT_USER:-godns-bot}:${GODNS_BOT_USER:-godns-bot}" "$dest" 2>/dev/null || true
    chmod 600 "$dest" 2>/dev/null || true
    echo -e "  $(t qr_ios_bot_what)"
    echo -e "  $(t test_snip_unsigned)"
    printf 'TGFILE:%s\n' "$dest"
    return 0
}

bot_act_users_fmode() {
    local uid="${1:-}" fmode="${2:-global}"
    users_set_filter_mode "$uid" "$fmode" || return 1
    bot_apply_if_installed
}

bot_act_users_rotate() {
    local uid="${1:-}" udoh="" udot=""
    users_rotate_token "$uid" || return 1
    bot_apply_if_installed || return 1
    udoh=$(users_doh_url "$uid" 2>/dev/null) || udoh=""
    if [ "$(config_get dot_enabled "no")" = "yes" ]; then
        udot=$(users_dot_host "$uid" 2>/dev/null) || udot=""
    fi
    printf 'doh_url\t%s\ndot_host\t%s\n' "$udoh" "$udot"
    return 0
}

bot_act_users_remove() {
    local uid="${1:-}"
    users_remove "$uid" || return 1
    bot_apply_if_installed
}

# ── DNS Filter lists & domain tester ────────────────────────────────────
bot_act_filters_status() {
    local sjson="" h_state="" s_on="" s_off="" h_act="" h_sched="" h_rules=""
    local k_preset="" k_custom="" u_rules="" r_fmt=""
    sjson=$(filters_status_json) || return 1
    h_state="$(t filters_bot_hdr_state)"
    s_on="$(t filters_bot_state_on)"
    s_off="$(t filters_bot_state_off)"
    h_act="$(t filters_bot_hdr_action)"
    h_sched="$(t filters_bot_hdr_sched)"
    h_rules="$(t filters_bot_hdr_rules)"
    k_preset="$(t filters_bot_kind_preset)"
    k_custom="$(t filters_bot_kind_custom)"
    u_rules="$(t filters_bot_rules_unit)"
    r_fmt="$(tf filters_bot_rules_fmt '__BLK__' '__ALW__' '__CUST__')"
    GODNS_FSJSON="$sjson" \
    GODNS_FH_STATE="$h_state" \
    GODNS_FS_ON="$s_on" \
    GODNS_FS_OFF="$s_off" \
    GODNS_FH_ACT="$h_act" \
    GODNS_FH_SCHED="$h_sched" \
    GODNS_FH_RULES="$h_rules" \
    GODNS_FR_FMT="$r_fmt" \
    GODNS_FK_PRESET="$k_preset" \
    GODNS_FK_CUSTOM="$k_custom" \
    GODNS_FU_RULES="$u_rules" \
    python3 - <<'FPY'
import json, os, sys
st = json.loads(os.environ.get("GODNS_FSJSON", "{}") or "{}")
en = os.environ["GODNS_FS_ON"] if st.get("enabled") else os.environ["GODNS_FS_OFF"]
comp = st.get("compiled") or {}
cust = st.get("custom") or {}
total_blk = comp.get("total_block", 0)
total_alw = comp.get("total_allow", 0)
cust_cnt = cust.get("rules_count", 0)
r_fmt = os.environ["GODNS_FR_FMT"]
r_line = (
    r_fmt.replace("__BLK__", str(total_blk))
    .replace("__ALW__", str(total_alw))
    .replace("__CUST__", str(cust_cnt))
)
sys.stdout.write("%s: %s\n" % (os.environ["GODNS_FH_STATE"], en))
sys.stdout.write("%s: %s\n" % (os.environ["GODNS_FH_ACT"], st.get("action") or "nxdomain"))
sys.stdout.write("%s: %s\n" % (os.environ["GODNS_FH_SCHED"], st.get("schedule") or "off"))
sys.stdout.write("%s: %s\n\n" % (os.environ["GODNS_FH_RULES"], r_line))
for src in st.get("sources") or []:
    mark = "[x]" if src.get("enabled") else "[ ]"
    kind = os.environ["GODNS_FK_PRESET"] if src.get("preset") else os.environ["GODNS_FK_CUSTOM"]
    sys.stdout.write("%s %s (%s) — %s %s [%s]\n" % (
        mark,
        src.get("name") or src.get("id"),
        kind,
        src.get("rules_count", 0),
        os.environ["GODNS_FU_RULES"],
        src.get("last_status") or "never",
    ))
FPY
    return 0
}

bot_act_filters_list() {
    local sjson=""
    sjson=$(filters_status_json) || return 1
    GODNS_FSJSON="$sjson" python3 - <<'FLPY'
import json, os, sys
st = json.loads(os.environ.get("GODNS_FSJSON", "{}") or "{}")
for src in st.get("sources") or []:
    sid = str(src.get("id") or "").strip()
    if not sid:
        continue
    name = str(src.get("name") or sid).replace("\t", " ").replace("\n", " ").strip()
    en = "yes" if src.get("enabled") else "no"
    preset = "yes" if src.get("preset") else "no"
    cnt = str(src.get("rules_count") or 0)
    status = str(src.get("last_status") or "never").replace("\t", " ").strip()
    sys.stdout.write(f"source\t{sid}\t{name}\t{en}\t{preset}\t{cnt}\t{status}\n")
FLPY
    return 0
}

bot_act_filters_on() {
    filters_set_enabled "yes" || return 1
    bot_apply_if_installed
}

bot_act_filters_off() {
    filters_set_enabled "no" || return 1
    bot_apply_if_installed
}

bot_act_filters_sync() {
    filters_sync_all || return 1
    if godns_config_drifted; then
        bot_apply_if_installed || return 1
    fi
    return 0
}

bot_act_filters_test() {
    local dom="${1:-}" out=""
    out=$(filters_test_domain --tsv "$dom") || return 1
    printf 'result\t%s\n' "$out"
    return 0
}

bot_act_filters_source_add() {
    local name="${1:-}" en="${2:-yes}" sid=""
    FILTERS_LAST_SOURCE_ID=""
    GODNS_FILTER_URL="${GODNS_FILTER_URL:-}" filters_source_add "$name" "$en" >/dev/null || return 1
    sid="$FILTERS_LAST_SOURCE_ID"
    if [ -n "$sid" ] && [ "$en" = "yes" ]; then
        filters_sync_all "$sid" || true
        if godns_config_drifted; then
            bot_apply_if_installed || return 1
        fi
        return 0
    fi
    bot_apply_if_installed
}

bot_act_filters_source_toggle() {
    local sid="${1:-}" flag="${2:-}" is_preset="no" raw_cache="" sjson=""
    filters_ensure_init || return 1
    sjson=$(filters_status_json 2>/dev/null) || sjson="{}"
    is_preset=$(GODNS_FSJSON="$sjson" GODNS_SID="$sid" python3 - <<'FPY'
import json, os, sys
st = json.loads(os.environ.get("GODNS_FSJSON", "{}") or "{}")
sid = os.environ.get("GODNS_SID", "")
for src in st.get("sources") or []:
    if str(src.get("id") or "") == sid and src.get("preset"):
        sys.stdout.write("yes")
        raise SystemExit(0)
sys.stdout.write("no")
FPY
    ) || is_preset="no"
    if [ "$is_preset" = "yes" ]; then
        filters_preset_toggle "$sid" "$flag" || return 1
    else
        filters_source_toggle "$sid" "$flag" || return 1
    fi
    raw_cache="${GODNS_FILTERS_LISTS_DIR:-${GODNS_ETC:-/etc/godns}/filters/lists}/${sid}.raw"
    if [ "$flag" = "yes" ] && [ ! -f "$raw_cache" ]; then
        filters_sync_all "$sid" || true
        if godns_config_drifted; then
            bot_apply_if_installed || return 1
        fi
        return 0
    fi
    bot_apply_if_installed
}

bot_act_filters_action_set() {
    local act="${1:-nxdomain}"
    filters_set_action "$act" || return 1
    bot_apply_if_installed
}

bot_act_filters_schedule_set() {
    local sched="${1:-off}"
    filters_schedule_set "$sched"
}

bot_act_filters_custom_list() {
    local raw=""
    filters_ensure_init || return 1
    raw=$(filters_custom_get 2>/dev/null) || raw=""
    GODNS_RAW="$raw" python3 - <<'FCPY'
import os, sys
lines = [l.strip() for l in (os.environ.get("GODNS_RAW") or "").splitlines()
         if l.strip() and not l.strip().startswith(("#", "!"))]
for l in lines:
    sys.stdout.write(f"rule\t{l}\n")
FCPY
    return 0
}

bot_act_filters_custom_add() {
    local mode="${1:-block}" dom="${2:-}" rule="" cur="" tmp=""
    filters_ensure_init || return 1
    if [ "$mode" = "allow" ]; then
        rule="@@||${dom}^"
    else
        rule="||${dom}^"
    fi
    cur=$(filters_custom_get 2>/dev/null) || cur=""
    tmp=$(godns_mktemp) || return 1
    GODNS_CUR="$cur" GODNS_RULE="$rule" python3 - "$tmp" <<'FAPY'
import os, sys
lines = [l.rstrip("\r") for l in (os.environ.get("GODNS_CUR") or "").splitlines()]
rule = os.environ["GODNS_RULE"].strip()
if rule not in [l.strip() for l in lines]:
    lines.append(rule)
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines).rstrip("\n") + "\n")
FAPY
    GODNS_FILTER_RULES_FILE="$tmp" filters_custom_set || { rm -f "$tmp"; return 1; }
    rm -f "$tmp" 2>/dev/null || true
    bot_apply_if_installed
}

bot_act_filters_custom_remove() {
    local dom="${1:-}" cur="" tmp=""
    filters_ensure_init || return 1
    cur=$(filters_custom_get 2>/dev/null) || cur=""
    tmp=$(godns_mktemp) || return 1
    GODNS_CUR="$cur" GODNS_DOM="$dom" python3 - "$tmp" <<'FRPY'
import os, sys
dom = os.environ["GODNS_DOM"].strip().lower()
targets = {dom, f"||{dom}^", f"@@||{dom}^", f"0.0.0.0 {dom}", f"127.0.0.1 {dom}"}
kept = []
for l in (os.environ.get("GODNS_CUR") or "").splitlines():
    s = l.strip().lower()
    if s in targets:
        continue
    kept.append(l.rstrip("\r"))
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    fh.write(("\n".join(kept).rstrip("\n") + "\n") if kept else "")
FRPY
    GODNS_FILTER_RULES_FILE="$tmp" filters_custom_set || { rm -f "$tmp"; return 1; }
    rm -f "$tmp" 2>/dev/null || true
    bot_apply_if_installed
}

bot_act_filters_source_remove() {
    local sid="${1:-}"
    filters_source_remove "$sid" || return 1
    bot_apply_if_installed
}

# ── Web panel status & access controls ──────────────────────────────────
bot_act_webui_status() {
    local inst="no" run="no" pub="" port="" lport="" url="" pw_set="no" login="admin"
    pub=$(config_get webui_public_enabled "yes") || pub="yes"
    port=$(config_get webui_port "9445") || port="9445"
    lport=$(config_get webui_local_port "8642") || lport="8642"
    login=$(config_get webui_login "admin") || login="admin"
    if webui_installed 2>/dev/null; then
        inst="yes"
        if webui_running 2>/dev/null; then run="yes"; fi
        if [ "$(config_get webui_enabled "yes")" != "no" ] && [ "$pub" != "no" ]; then
            url=$(webui_url) || url=""
        fi
    fi
    if [ -s "${GODNS_WEB_PASSWORD_FILE:-${GODNS_ETC:-/etc/godns}/webui/password.json}" ]; then
        pw_set="yes"
    fi
    printf 'installed\t%s\nrunning\t%s\npublic_enabled\t%s\nport\t%s\nlocal_port\t%s\nurl\t%s\npassword_set\t%s\nlogin\t%s\n' \
        "$inst" "$run" "$pub" "$port" "$lport" "$url" "$pw_set" "$login"
    return 0
}

bot_act_webui_public_set() {
    local want="${1:-yes}"
    case "$want" in
        yes|no) ;;
        *) log_error "webui_public_set: yes|no"; return 1 ;;
    esac
    webui_toggle_public "$want"
}

bot_act_webui_reset_pw() {
    webui_reset_password
}

# ── Полное удаление goDNS ───────────────────────────────────────────────
# Зеркало godns.sh:uninstall_godns в неинтерактивных решениях:
#   • копия настроек — ВСЕГДА (в SSH это вопрос с умолчанием «да»);
#   • журналы и статистика — ОСТАВИТЬ (в SSH умолчание «нет» на удаление);
#   • права группы ssl-cert — не трогать (в SSH это вопрос; безопасный
#     неинтерактивный ответ — оставить как есть и сказать об этом);
#   • чужие сертификаты не трогаются никогда.
# Плюс наше: снять самого бота (отложенно, чтобы ответ успел дойти).
# Non-interactive cert-group cleanup for bot uninstall: removes _dnsdist from
# ssl-cert while staying strictly read-only on neighbour certificates and dirs.
_bot_uninstall_cert_group() {
    command -v getent >/dev/null 2>&1 || return 0
    getent group ssl-cert >/dev/null 2>&1 || return 0
    if id -nG _dnsdist 2>/dev/null | tr ' ' '\n' | grep -qx 'ssl-cert'; then
        if command -v gpasswd >/dev/null 2>&1; then
            gpasswd -d _dnsdist ssl-cert >/dev/null 2>&1 || true
        fi
    fi
    return 0
}

bot_act_uninstall() {
    local _fw_fn="" p="" raw_bip="" raw_bip6="" bip="" bip6="" cleanup=""
    local _sd_dir="${GODNS_SYSTEMD_DIR:-/etc/systemd/system}"
    local _upd_stat="${GODNS_UPDATE_STATUS_FILE:-/run/godns-self-update.json}"
    local _bot_upd="${GODNS_BOT_UPDATED_FILE:-${GODNS_BOT_STATE:-/opt/godns/bot/state}/updated.json}"
    local _bot_legacy_upd="${GODNS_BOT_LEGACY_UPDATED_FILE:-/run/godns-bot-updated.json}"
    local _bin_link="${GODNS_BIN_LINK:-/usr/local/bin/godns}"
    local _nginx_acme="${GODNS_NGINX_ACME_CONF:-/etc/nginx/conf.d/godns-acme.conf}"
    local _acme_root="${GODNS_ACME_WEBROOT:-/var/lib/godns/acme-webroot}"
    local _warp_rsyslog="${GODNS_WARP_RSYSLOG_CONF:-/etc/rsyslog.d/99-godns-warp-silence.conf}"
    local _warp_lock="${GODNS_WARP_LOCK:-/run/godns-warp.lock}"
    local _warp_apt_list="${GODNS_WARP_APT_LIST:-/etc/apt/sources.list.d/godns-cloudflare-warp.list}"
    local _warp_apt_key="${GODNS_WARP_APT_KEYRING:-/etc/apt/keyrings/godns-cloudflare-warp.gpg}"
    local _gowarp_bin="${GODNS_GOWARP_BIN:-/usr/local/bin/gowarp}"
    local _warp_mgr_conf="${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}"
    local _gowarp_managed="no"
    # Сообщать «копия лежит там-то» можно только СНЯВ её. Раньше провал
    # (нет места, нет tar) проглатывался, а строка печаталась безусловно:
    # оператор соглашался «сохранить настройки», читал, что копия есть, и
    # подтверждал снос. Для системы копий это худший вид лжи.
    if godns_backup_create pre-uninstall >/dev/null; then
        log_dim "$(tf bk_kept_after_uninstall "$GODNS_BACKUP_DIR")"
    else
        log_warning "$(t bk_pre_uninstall_failed)"
    fi

    engine_uninstall || true

    # ГРАБЛИ: снятие из бота не трогало ПАНЕЛЬ — юнит godns-web оставался
    # включённым, а следующий `rm -rf /opt/godns` сносил его ExecStart.
    # Получался вечно падающий юнит, и порт панели оставался открытым в
    # межсетевом экране. Оператор при этом видел «удалено».
    webui_remove || true
    if declare -F sni_remove >/dev/null 2>&1; then
        sni_remove || true
    else
        systemctl disable --now godns-sni >/dev/null 2>&1 || true
        rm -f "${_sd_dir}/godns-sni.service" 2>/dev/null || true
    fi

    # ГРАБЛИ, ломавшие снятие целиком: здесь стоял `godns_bot_remove`, а он
    # делает `systemctl disable --now godns-botd`. Но actions.sh исполняется
    # ДОЧЕРНИМ процессом этого самого демона: start_new_session меняет
    # сессию, а не cgroup, KillMode в юните не задан (умолчание
    # control-group), поэтому SIGTERM прилетал и сюда. Всё, что ниже, не
    # выполнялось НИКОГДА — ни снятие хука certbot, ни таймеры копий, ни
    # закрытие портов, ни `rm -rf /etc/godns /opt/godns`, ни даже создание
    # отложенного скрипта, написанного ровно чтобы этого избежать. Оператор
    # видел: бот замолчал, а система наполовину жива.
    #
    # Поэтому бот и его демон снимаются ТОЛЬКО отложенным скриптом ниже,
    # чужими руками и уже после того, как ответ уехал в Telegram.

    rm -f "$LE_HOOK_FILE" \
          "${LE_ROOT}/renewal-hooks/pre/50-godns-fw.sh" \
          "${LE_ROOT}/renewal-hooks/post/50-godns-fw.sh" 2>/dev/null || true
    if [ -f "$_nginx_acme" ] || [ -L "$_nginx_acme" ]; then
        rm -f "$_nginx_acme" 2>/dev/null || true
        if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then
            systemctl reload nginx >/dev/null 2>&1 || true
        fi
    fi
    if [ -n "$_acme_root" ] && [ -d "$_acme_root" ] && [ ! -L "$_acme_root" ]; then
        rm -rf "$_acme_root" 2>/dev/null || true
    fi
    if [ -f "$_warp_rsyslog" ] || [ -L "$_warp_rsyslog" ]; then
        rm -f "$_warp_rsyslog" 2>/dev/null || true
        if command -v systemctl >/dev/null 2>&1; then
            systemctl reload-or-restart rsyslog >/dev/null 2>&1 || true
        fi
    fi
    rm -rf "$_warp_lock" 2>/dev/null || true
    if declare -F _warp_is_gowarp_managed >/dev/null 2>&1; then
        _warp_is_gowarp_managed && _gowarp_managed="yes"
    elif [ -x "$_gowarp_bin" ] || [ -f "$_warp_mgr_conf" ]; then
        _gowarp_managed="yes"
    fi
    if [ "$_gowarp_managed" != "yes" ]; then
        rm -f "$_warp_apt_list" "$_warp_apt_key" 2>/dev/null || true
    fi
    # Unconditional: `list-unit-files` exits 0 even with zero matches.
    systemctl disable --now godns-cert-reload.path >/dev/null 2>&1 || true
    systemctl stop godns-cert-reload.service >/dev/null 2>&1 || true
    rm -f "${_sd_dir}/godns-cert-reload.path" \
          "${_sd_dir}/godns-cert-reload.service" 2>/dev/null || true

    systemctl disable --now "${GODNS_BACKUP_TIMER}.timer" >/dev/null 2>&1 || true
    systemctl stop "${GODNS_BACKUP_TIMER}.service" >/dev/null 2>&1 || true
    rm -f "${_sd_dir}/${GODNS_BACKUP_TIMER}.timer" \
          "${_sd_dir}/${GODNS_BACKUP_TIMER}.service" 2>/dev/null || true

    if declare -F ipcert_remove >/dev/null 2>&1; then
        IPCERT_UNIT_DIR="${IPCERT_UNIT_DIR:-$_sd_dir}" ipcert_remove || true
    else
        systemctl disable --now godns-ipcert.timer >/dev/null 2>&1 || true
        systemctl stop godns-ipcert.service >/dev/null 2>&1 || true
        rm -f "${_sd_dir}/godns-ipcert.timer" \
              "${_sd_dir}/godns-ipcert.service" 2>/dev/null || true
    fi
    rm -f "${_sd_dir}/godns-ipcert.timer" \
          "${_sd_dir}/godns-ipcert.service" 2>/dev/null || true
    systemctl daemon-reload >/dev/null 2>&1 || true
    systemctl reset-failed godns-cert-reload.path godns-cert-reload.service \
        "${GODNS_BACKUP_TIMER}.timer" "${GODNS_BACKUP_TIMER}.service" \
        godns-ipcert.timer godns-ipcert.service >/dev/null 2>&1 || true

    godns_logs_remove || true
    godns_stats_remove || true
    filters_remove_units || true

    # Файрвол: закрыть только наши порты (зеркало _uninstall_firewall).
    if declare -F godns_fw_remove_all >/dev/null 2>&1; then
        _fw_fn="godns_fw_remove_all"
        "$_fw_fn" || true
    else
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
    fi

    # Крон продления — только строка с НАШИМ маркером (зеркало
    # _uninstall_cron; фильтр по чужой подстроке уже однажды снёс чужое
    # автопродление — поэтому только точный маркер «# goDNS»).
    if command -v crontab >/dev/null 2>&1 \
        && [ "$(config_get cert_owned_by_godns "no")" = "yes" ] \
        && crontab -l 2>/dev/null | grep -qF "certbot renew --quiet # goDNS"; then
        crontab -l 2>/dev/null | grep -vF "certbot renew --quiet # goDNS" | crontab - 2>/dev/null || true
    fi

    _bot_uninstall_cert_group || true

    log_dim "$(t bot_uninstall_kept_logs)"

    rm -f "${GODNS_ETC}/github.env" \
          "${GODNS_ETC}/setup.json" \
          "${GODNS_ETC}/setup.lock" \
          "$_upd_stat" \
          "$_bot_upd" \
          "$_bot_legacy_upd" 2>/dev/null || true
    rm -rf "$GODNS_ETC" "$GODNS_DIR" 2>/dev/null || true
    rm -f /tmp/godns.* /tmp/godns-progress.* 2>/dev/null || true

    # Программа, обёртка, бот и его демон — отложенно и чужими руками:
    # мы сами исполняемся дочерним процессом godns-botd, и снести его
    # из-под себя синхронно значит оборвать и себя, и ответ в Telegram.
    #
    # Пути берём из переменных, а не строкой: прежний вариант чистил
    # /opt/godns-bot, тогда как бот живёт в ${GODNS_DIR}/bot — след
    # разъехавшегося зеркала. Ошибка была невидима, потому что до этого
    # места выполнение и так не доходило.
    cleanup=$(mktemp /tmp/godns-cleanup.XXXXXX) || cleanup=""
    if [ -n "$cleanup" ]; then
        {
            printf '%s\n' '#!/bin/sh'
            printf 'sleep 5\n'
            printf 'systemctl disable --now %s.service %s.service >/dev/null 2>&1\n' \
                   "$GODNS_BOT_UNIT" "$GODNS_BOTD_UNIT"
            printf 'rm -f %s/%s.service %s/%s.service\n' \
                   "$GODNS_BOT_UNIT_DIR" "$GODNS_BOT_UNIT" \
                   "$GODNS_BOT_UNIT_DIR" "$GODNS_BOTD_UNIT"
            printf 'systemctl daemon-reload >/dev/null 2>&1\n'
            printf 'systemctl reset-failed %s %s >/dev/null 2>&1\n' \
                   "$GODNS_BOT_UNIT" "$GODNS_BOTD_UNIT"
            printf 'userdel %s >/dev/null 2>&1\n' "$GODNS_BOT_USER"
            printf 'rm -rf %s %s %s %s\n' \
                   "$GODNS_BOT_HOME" "$GODNS_DIR" "$GODNS_INSTALLER_DIR" "$_bin_link"
            printf 'rm -f %s %s %s %s %s\n' \
                   "$GODNS_BOTD_SOCK" "$GODNS_BOT_ENV_FILE" "$_upd_stat" "$_bot_upd" "$_bot_legacy_upd"
            printf 'rm -rf %s\n' "$GODNS_ETC"
            printf 'rm -f "$0"\n'
        } > "$cleanup"
        chmod +x "$cleanup"
        setsid "$cleanup" >/dev/null 2>&1 &
    fi
    log_success "$(t uninstall_done)"
    return 0
}

# ── Диспетчер ───────────────────────────────────────────────────────────
bot_act_update_check() {
    local out=""
    out=$(godns_update_check --json 2>/dev/null) || true
    if [ -n "$out" ]; then
        printf '%s\n' "$out"
        return 0
    fi
    printf '{"ok":false,"reason":"network"}\n'
    return 0
}

bot_act_update_run() {
    local chat_id="${1:-}" lang="${2:-ru}"
    local notify_f="${GODNS_BOT_UPDATED_FILE:-${GODNS_BOT_STATE:-/opt/godns/bot/state}/updated.json}"
    local bot_user="${GODNS_BOT_USER:-godns-bot}"
    local updater="${GODNS_SELF_UPDATE_CMD:-${GODNS_BIN_LINK:-/usr/local/bin/godns}}"
    local unit="godns-self-update-$(date +%s)"
    local dir=""
    case "$chat_id" in ''|*[!0-9]*) echo "bad chat_id" >&2; return 1 ;; esac
    case "$lang" in ru|en) ;; *) lang="ru" ;; esac

    dir=$(dirname "$notify_f")
    if [ ! -d "$dir" ]; then
        mkdir -p "$dir" 2>/dev/null || true
        if id "$bot_user" >/dev/null 2>&1; then
            chown "${bot_user}:${bot_user}" "$dir" 2>/dev/null || chown "$bot_user" "$dir" 2>/dev/null || true
        fi
        chmod 0700 "$dir" 2>/dev/null || true
    fi
    if [ -d "$dir" ] && [ -w "$dir" ]; then
        python3 - "$notify_f" "$chat_id" "$lang" "${GODNS_VERSION:-0.0.0}" <<'PY' 2>/dev/null || true
import json, os, sys, tempfile, time
p, cid, lang, fv = sys.argv[1:5]
doc = {"chat_id": int(cid), "lang": lang, "from": fv, "started_at": int(time.time()), "consumed": False}
d = os.path.dirname(p) or "."
fd, tmp = tempfile.mkstemp(prefix=".godns-botupd-", dir=d)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    json.dump(doc, fh, ensure_ascii=False)
os.chmod(tmp, 0o600)
os.replace(tmp, p)
PY
        if id "$bot_user" >/dev/null 2>&1; then
            chown "${bot_user}:${bot_user}" "$notify_f" 2>/dev/null || chown "$bot_user" "$notify_f" 2>/dev/null || true
        fi
        chmod 0600 "$notify_f" 2>/dev/null || true
    fi

    if [ "${GODNS_BOT_TEST_DETACH:-0}" != "1" ] \
       && command -v systemd-run >/dev/null 2>&1 \
       && systemctl is-system-running >/dev/null 2>&1; then
        systemd-run --unit="$unit" --collect --property=Type=oneshot \
            -- "$updater" --self-update --yes >/dev/null 2>&1 || return 1
    else
        python3 - "$updater" <<'PY' || return 1
import subprocess, sys
subprocess.Popen(
    [sys.argv[1], "--self-update", "--yes"],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    start_new_session=True,
)
PY
    fi
    printf 'launched\tyes\nfrom\t%s\n' "${GODNS_VERSION:-0.0.0}"
    return 0
}

bot_actions_main() {
    local action="${1:-}" rc=0
    shift || true
    case "$action" in
        panel)                  bot_act_panel "$@" || rc=$? ;;
        stats)                  bot_act_stats "$@" || rc=$? ;;
        cert_info)              bot_act_cert_info "$@" || rc=$? ;;
        cert_hook)              bot_act_cert_hook "$@" || rc=$? ;;
        upstream_report)        bot_act_upstream_report "$@" || rc=$? ;;
        measure)                bot_act_measure "$@" || rc=$? ;;
        policy_set)             bot_act_policy_set "$@" || rc=$? ;;
        ports_info)             bot_act_ports_info "$@" || rc=$? ;;
        ip_map_info)            bot_act_ip_map_info "$@" || rc=$? ;;
        ratelimit_set)          bot_act_ratelimit_set "$@" || rc=$? ;;
        rotate_path)            bot_act_rotate_path "$@" || rc=$? ;;
        dot_on)                 bot_act_dot_on "$@" || rc=$? ;;
        dot_off)                bot_act_dot_off "$@" || rc=$? ;;
        test_quick)             bot_act_test_quick "$@" || rc=$? ;;
        test_full)              bot_act_test_full "$@" || rc=$? ;;
        test_external)          bot_act_test_external "$@" || rc=$? ;;
        test_leak)              bot_act_test_leak "$@" || rc=$? ;;
        snippets)               bot_act_snippets "$@" || rc=$? ;;
        svc_status)             bot_act_svc_status "$@" || rc=$? ;;
        svc_start)              bot_act_svc_start "$@" || rc=$? ;;
        svc_stop)               bot_act_svc_stop "$@" || rc=$? ;;
        svc_apply)              bot_act_svc_apply "$@" || rc=$? ;;
        svc_logs)               bot_act_svc_logs "$@" || rc=$? ;;
        svc_showconf)           bot_act_svc_showconf "$@" || rc=$? ;;
        reload_certs)           bot_act_reload_certs "$@" || rc=$? ;;
        qlog_state)             bot_act_qlog_state "$@" || rc=$? ;;
        qlog_on)                bot_act_qlog_on "$@" || rc=$? ;;
        qlog_off)               bot_act_qlog_off "$@" || rc=$? ;;
        logs_report)            bot_act_logs_report "$@" || rc=$? ;;
        phone_qr)               bot_act_phone_qr "$@" || rc=$? ;;
        backup_create)          bot_act_backup_create "$@" || rc=$? ;;
        backup_list)            bot_act_backup_list "$@" || rc=$? ;;
        backup_schedule_status) bot_act_backup_schedule_status "$@" || rc=$? ;;
        backup_schedule_set)    bot_act_backup_schedule_set "$@" || rc=$? ;;
        custom_list)            bot_act_custom_list "$@" || rc=$? ;;
        custom_probe)           bot_act_custom_probe "$@" || rc=$? ;;
        custom_add)             bot_act_custom_add "$@" || rc=$? ;;
        custom_remove)          bot_act_custom_remove "$@" || rc=$? ;;
        users_list)             bot_act_users_list "$@" || rc=$? ;;
        users_card)             bot_act_users_card "$@" || rc=$? ;;
        users_qr)               bot_act_users_qr "$@" || rc=$? ;;
        users_profile)          bot_act_users_profile "$@" || rc=$? ;;
        users_add)              bot_act_users_add "$@" || rc=$? ;;
        users_toggle)           bot_act_users_toggle "$@" || rc=$? ;;
        users_fmode)            bot_act_users_fmode "$@" || rc=$? ;;
        users_rotate)           bot_act_users_rotate "$@" || rc=$? ;;
        users_remove)           bot_act_users_remove "$@" || rc=$? ;;
        users_sni_toggle)       bot_act_users_sni_toggle "$@" || rc=$? ;;
        sni_status)             bot_act_sni_status "$@" || rc=$? ;;
        sni_toggle)             bot_act_sni_toggle "$@" || rc=$? ;;
        sni_preset_toggle)      bot_act_sni_preset_toggle "$@" || rc=$? ;;
        sni_preset_domains)     bot_act_sni_preset_domains "$@" || rc=$? ;;
        sni_exit_set)           bot_act_sni_exit_set "$@" || rc=$? ;;
        warp_setup)             bot_act_warp_setup "$@" || rc=$? ;;
        warp_apply_key)         bot_act_warp_apply_key "$@" || rc=$? ;;
        filters_status)         bot_act_filters_status "$@" || rc=$? ;;
        filters_list)           bot_act_filters_list "$@" || rc=$? ;;
        filters_on)             bot_act_filters_on "$@" || rc=$? ;;
        filters_off)            bot_act_filters_off "$@" || rc=$? ;;
        filters_action_set)     bot_act_filters_action_set "$@" || rc=$? ;;
        filters_schedule_set)   bot_act_filters_schedule_set "$@" || rc=$? ;;
        filters_custom_list)    bot_act_filters_custom_list "$@" || rc=$? ;;
        filters_custom_add)     bot_act_filters_custom_add "$@" || rc=$? ;;
        filters_custom_remove)  bot_act_filters_custom_remove "$@" || rc=$? ;;
        filters_sync)           bot_act_filters_sync "$@" || rc=$? ;;
        filters_test)           bot_act_filters_test "$@" || rc=$? ;;
        filters_source_add)     bot_act_filters_source_add "$@" || rc=$? ;;
        filters_source_toggle)  bot_act_filters_source_toggle "$@" || rc=$? ;;
        filters_source_remove)  bot_act_filters_source_remove "$@" || rc=$? ;;
        webui_status)           bot_act_webui_status "$@" || rc=$? ;;
        webui_public_set)       bot_act_webui_public_set "$@" || rc=$? ;;
        webui_reset_pw)         bot_act_webui_reset_pw "$@" || rc=$? ;;
        update_check)           bot_act_update_check "$@" || rc=$? ;;
        update_run)             bot_act_update_run "$@" || rc=$? ;;
        uninstall)              bot_act_uninstall "$@" || rc=$? ;;
        *)
            echo "unknown action: ${action}" >&2
            rc=2
            ;;
    esac
    return "$rc"
}

bot_actions_main "$@"
