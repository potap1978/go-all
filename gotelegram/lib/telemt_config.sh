#!/bin/bash
# GoTelegram v2.5.0 — Генерация TOML конфигурации для telemt

# ── Популярные домены (не заблокированные в РФ) ──────────────────────────────
QUICK_DOMAINS=(
    "google.com"
    "microsoft.com"
    "cloudflare.com"
    "apple.com"
    "amazon.com"
    "github.com"
    "stackoverflow.com"
    "medium.com"
    "wikipedia.org"
    "coursera.org"
    "udemy.com"
    "habr.com"
    "stepik.org"
    "duolingo.com"
    "khanacademy.org"
    "bbc.com"
    "reuters.com"
    "nytimes.com"
    "ted.com"
    "zoom.us"
)

# ── Генерация TOML конфига (telemt v3 формат) ───────────────────────────────
# v2.6.0: добавлены параметры маскировки, отлаженные на тестовом VPS 9 июня 2026 года.
# Стабильно работает с telemt 3.4.15 как через VPN, так и под жёсткий DPI:
#   * client_mss = "92" в [server] — узкий MSS-клэмп (MSS=92, segment_multiplier=16)
#   * mask_shape_hardening + buckets — padding для unknown SNI mask path
#   * mask_timing_normalization 180-320ms — timing envelope для masking
#   * server_hello_delay_min_ms = 20 (только min, без max — иначе Telegram-клиент дропает)
#   * mask_host = "127.0.0.1" явно (без него работает через dns_overrides, но явно надёжнее)
#   * [censorship.tls_fetch] profiles только (доп. параметры grease_enabled/strict_route ломали handshake)
#   * use_middle_proxy = true (use_middle_proxy=false ломал Telegram-клиент)
#   * NO mask_shape_above_cap_blur=true (флаг ломал MTProto reply-flight)
#   * NO tls_new_session_tickets (клиент не ждёт дополнительных tickets)
# ── WEB-прокси (Telegram Desktop 7.1+) ───────────────────────────────────────
# MTProxy-потоки внутри обычного HTTPS с нашим доменом. TLS терминирует nginx на
# 127.0.0.1:8443 и передаёт HTTP/1.1 на приватный listener telemt; обычные
# запросы telemt отправляет в decoy — тот же сайт-маскировка на 127.0.0.1:8444.
# Ядро умеет это с 3.5.5; ниже — только Pro с настоящим сертификатом.
WEB_LISTEN_PORT="${WEB_LISTEN_PORT:-18080}"
WEB_DECOY_PORT="${WEB_DECOY_PORT:-8444}"
# Предел WEB-профилей в ядре: по умолчанию у ядра 32 — меньше, чем ключей у многих установок.
WEB_MAX_PROFILES="${WEB_MAX_PROFILES:-4096}"
WEB_MIN_TELEMT="3.5.5"

telemt_web_supported() {
    local v
    v=$("${TELEMT_BIN:-/usr/local/bin/telemt}" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
    [ -n "$v" ] || return 1
    [ "$(printf '%s\n%s\n' "$WEB_MIN_TELEMT" "$v" | sort -V | head -1)" = "$WEB_MIN_TELEMT" ]
}

# «Включён» — только флаг И Pro с доменом: после перехода в Lite флаг остаётся в
# config.json, а конфиг ядра уже без [web]; экраны врали бы «включён».
telemt_web_enabled() {
    [ "$(config_get web_enabled 2>/dev/null || echo "")" = "true" ] || return 1
    [ "$(config_get mode 2>/dev/null || echo lite)" = "pro" ] || return 1
    [ -n "$(config_get domain 2>/dev/null || echo "")" ]
}

# WEB фактически активен: включён владельцем И ядро умеет И есть публичный адрес.
# Именно по нему решают ОБА генератора — telemt и nginx. Раньше nginx смотрел
# только на флаг, telemt — ещё и на ядро/адрес: при даунгрейде ядра nginx ждал
# PROXY-заголовок, которого telemt не слал, и сайт с WEB лежали молча.
telemt_web_active() {
    telemt_web_enabled 2>/dev/null || return 1
    telemt_web_supported 2>/dev/null || return 1
    telemt_web_public_addr >/dev/null 2>&1
}

telemt_web_carrier() {
    local c; c=$(config_get web_carrier 2>/dev/null || echo "")
    case "$c" in https|https-lanes|websocket|websocket-lanes) echo "$c" ;; *) echo "https" ;; esac
}

# ── Отдельное имя для WEB (2.10.50) ──────────────────────────────────────────
# WEB на основном домене идёт через главный FakeTLS-listener ядра: каждое
# WEB-соединение ядро считает неудачной авторизацией адреса, и с 4-го сбоя
# подряд закрывает этот адрес на окно до 1 с — в окне даже верная ee-ссылка
# уходит в mask (auth_probe, tls_handshake.rs). Дома за одним NAT Desktop на WEB
# так душил телефон на обычной ссылке. Пороги зашиты в ядро, конфигом не
# отключаются. Поэтому WEB живёт на отдельном имени: nginx stream на 443
# разводит соединения по SNI — имя WEB уходит в nginx мимо ядра, всё остальное
# в ядро с PROXY-заголовком (ядро видит настоящий адрес клиента).
WEB_FRONT_TELEMT_PORT="${WEB_FRONT_TELEMT_PORT:-7443}"   # главный listener ядра за nginx stream
WEB_FRONT_TLS_PORT="${WEB_FRONT_TLS_PORT:-8445}"         # nginx: TLS отдельного имени WEB

# Отдельное имя WEB из config.json; пусто — не задано.
telemt_web_host() {
    local h; h=$(config_get web_host 2>/dev/null || echo "")
    [ "$h" = "null" ] && h=""
    printf '%s' "$h"
}

# Генератор собирает разводку по имени: WEB активен и имя задано (и не домен).
telemt_web_front_wanted() {
    telemt_web_active 2>/dev/null || return 1
    local h d
    h=$(telemt_web_host); d=$(config_get domain 2>/dev/null || echo "")
    [ -n "$h" ] && [ "$h" != "$d" ]
}

# По факту конфига ядра: WEB собран и главный listener ждёт PROXY-заголовок
# от nginx stream. Так решают nginx, статистика и ожидание старта ядра.
web_front_in_core() {
    local c="${1:-${TELEMT_CONFIG:-/etc/telemt/config.toml}}"
    grep -q '^transport = "web"' "$c" 2>/dev/null && grep -q '^proxy_protocol = true' "$c" 2>/dev/null
}

# Имя WEB-vhost из конфига ядра — источник правды для ссылок: capability
# считается от него, и ссылка с другим именем мертва.
web_vhost_host() {
    awk '/^\[\[web\.vhosts\]\]/ { v=1; next } /^\[/ { v=0 }
         v && /^host[[:space:]]*=/ { sub(/^[^=]*=[[:space:]]*"/, ""); sub(/".*/, ""); print; exit }' \
        "${1:-${TELEMT_CONFIG:-/etc/telemt/config.toml}}" 2>/dev/null
}

# Проверка, что строка — публичный IPv4 (не приватный/CGNAT/loopback/link-local)
_telemt_is_public_ipv4() {
    local ip="${1:-}"
    if type _ip_is_public4 >/dev/null 2>&1; then
        _ip_is_public4 "$ip"
        return $?
    fi
    local o='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])' a b c
    [[ "$ip" =~ ^${o}\.${o}\.${o}\.${o}$ ]] || return 1
    a="${BASH_REMATCH[1]}"; b="${BASH_REMATCH[2]}"; c="${BASH_REMATCH[3]}"
    case "$a" in 0|10|127) return 1 ;; esac
    [ "$a" -ge 224 ] && return 1
    [ "$a" = 100 ] && [ "$b" -ge 64 ] && [ "$b" -le 127 ] && return 1
    [ "$a" = 169 ] && [ "$b" = 254 ] && return 1
    [ "$a" = 172 ] && [ "$b" -ge 16 ] && [ "$b" -le 31 ] && return 1
    [ "$a" = 192 ] && [ "$b" = 0 ] && [ "$c" = 0 ] && return 1
    [ "$a" = 192 ] && [ "$b" = 168 ] && return 1
    [ "$a" = 198 ] && { [ "$b" = 18 ] || [ "$b" = 19 ]; } && return 1
    return 0
}

# Для VPS за 1:1 NAT (AWS/Oracle/VK/Yandex): если исходящий локальный адрес
# серый/CGNAT, а публичный IPv4 известен, задаём general.middle_proxy_nat_ip,
# чтобы ME handshake не падал с "ME NAT source observation is unavailable or expired"
# при блокировке STUN. На серверах с белым IP на интерфейсе возвращает 1 (не нужно).
_telemt_detect_nat_ip() {
    if [ -n "${TELEMT_NAT_IP:-}" ]; then
        _telemt_is_public_ipv4 "$TELEMT_NAT_IP" && { printf '%s\n' "$TELEMT_NAT_IP"; return 0; }
        return 1
    fi
    local local_src="" pub_ip=""
    local_src=$(ip -4 route get 1.1.1.1 2>/dev/null | grep -oE 'src [0-9.]+' | awk '{print $2}' | head -1)
    [ -n "$local_src" ] || return 1
    _telemt_is_public_ipv4 "$local_src" && return 1
    case "$local_src" in
        10.*|192.168.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*|100.6[4-9].*|100.[7-9][0-9].*|100.1[01][0-9].*|100.12[0-7].*) ;;
        *) return 1 ;;
    esac
    type get_server_ip >/dev/null 2>&1 || return 1
    pub_ip=$(get_server_ip 2>/dev/null || echo "")
    _telemt_is_public_ipv4 "$pub_ip" || return 1
    [ "$pub_ip" != "$local_src" ] || return 1
    printf '%s\n' "$pub_ip"
}

# Публичный адрес vhost: ядро использует его как ключ внутреннего tuple relay и
# требует конкретный IP с портом 443. Берём адрес, с которого машина ходит
# наружу, — без обращения к внешним сервисам.
telemt_web_public_addr() {
    local ip
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | grep -oE 'src [0-9.]+' | awk '{print $2}' | head -1)
    if ! _telemt_is_public_ipv4 "$ip"; then
        ip=$(get_server_ip 2>/dev/null || echo "")
    fi
    _telemt_is_public_ipv4 "$ip" || return 1
    printf '%s:443\n' "$ip"
}

# Профили WEB — по одному на каждый ключ из [access.users], тем же секретом.
# WEB-рукопожатие привязано к пользователю и режиму секрета профиля, поэтому
# один секрет служит и обычной ссылке (ee…), и WEB-ссылке (dd…).
telemt_web_render_profiles() {
    local users_block="${1:-}"
    [ -n "$users_block" ] || return 0
    awk '
        /^[[:space:]]*(#|$)/ { next }
        {
            line = $0
            sub(/^[[:space:]]+/, "", line)
            name = ""
            if (substr(line, 1, 1) == "\"") {
                if (match(line, /^"([^"\\]|\\.)+"[[:space:]]*=/)) {
                    m = substr(line, 1, RLENGTH)
                    sub(/[[:space:]]*=$/, "", m)
                    name = substr(m, 2, length(m) - 2)
                }
            } else if (substr(line, 1, 1) == "\047") {
                if (match(line, /^\047[^\047]+\047[[:space:]]*=/)) {
                    m = substr(line, 1, RLENGTH)
                    sub(/[[:space:]]*=$/, "", m)
                    raw = substr(m, 2, length(m) - 2)
                    for (i = 1; i <= length(raw); i++) {
                        c = substr(raw, i, 1)
                        if (c == "\\" || c == "\"") name = name "\\" c
                        else name = name c
                    }
                }
            } else if (match(line, /^[A-Za-z0-9_.-]+[[:space:]]*=/)) {
                m = substr(line, 1, RLENGTH)
                sub(/[[:space:]]*=$/, "", m)
                name = m
            }
            if (name != "") {
                printf "\n[[web.vhosts.profiles]]\nuser = \"%s\"\nsecret_mode = \"dd\"\n", name
            }
        }
    ' <<< "$users_block"
}

# Пересобрать профили из [access.users]. Вызывается из КАЖДОГО писателя секции
# ключей: профиль, ссылающийся на удалённого пользователя, делает конфиг
# невалидным, и следующий перезапуск telemt оставил бы прокси лежать. Когда WEB
# выключен (нет [[web.vhosts]]), просто убирает старые блоки профилей.
telemt_web_sync_profiles() {
    local config="${1:-$TELEMT_CONFIG}" tmp users profiles=""
    [ -f "$config" ] || return 1
    users=$(get_telemt_users_block "$config" 2>/dev/null || true)
    if grep -q '^\[\[web\.vhosts\]\]' "$config"; then
        profiles=$(telemt_web_render_profiles "$users")
        # WEB включён, а ключей нет — ядро такой конфиг не примет
        [ -n "$profiles" ] || return 1
    fi
    tmp=$(mktemp "${config}.XXXXXX") || return 1
    chmod 600 "$tmp" 2>/dev/null
    awk '
        /^\[\[web\.vhosts\.profiles\]\]/ { skip=1; next }
        /^\[/ && skip { skip=0 }
        skip { next }
        /^[[:space:]]*$/ { blank = blank $0 "\n"; next }
        { if (blank != "") { printf "%s", blank; blank="" } print }
    ' "$config" > "$tmp" || { rm -f "$tmp"; return 1; }
    [ -n "$profiles" ] && printf '%s\n' "$profiles" >> "$tmp"
    # Конфиг, собранный до 2.10.46, без [web.limits]: с 33-м профилем ядро не
    # стартует. Дописываем лимит перед первым [[web.vhosts]] — так безопасно и
    # при добавлении ключа из бота/панели, не дожидаясь перегенерации.
    if grep -q '^\[\[web\.vhosts\]\]' "$tmp" && ! grep -q '^\[web\.limits\]' "$tmp"; then
        local tmp_lim
        tmp_lim=$(mktemp "${tmp}.lim.XXXXXX") || { rm -f "$tmp" 2>/dev/null; return 1; }
        chmod 600 "$tmp_lim" 2>/dev/null || true
        if awk -v n="${WEB_MAX_PROFILES:-4096}" '!done && /^\[\[web\.vhosts\]\]/ { print "[web.limits]"; print "max_profiles = " n; print ""; done=1 } { print }' "$tmp" > "$tmp_lim"; then
            mv -f "$tmp_lim" "$tmp" || { rm -f "$tmp_lim" "$tmp" 2>/dev/null; return 1; }
            chmod 600 "$tmp" 2>/dev/null || true
        else
            rm -f "$tmp_lim" "$tmp" 2>/dev/null
            return 1
        fi
    fi
    if [ ! -s "$tmp" ] || ! grep -q '^\[access\.users\]' "$tmp"; then rm -f "$tmp" 2>/dev/null; return 1; fi
    if cmp -s "$tmp" "$config" 2>/dev/null; then rm -f "$tmp" 2>/dev/null; return 0; fi
    sync "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$config" || { rm -f "$tmp" 2>/dev/null; return 1; }
    chmod 600 "$config"
    return 0
}

generate_web_link() {
    local domain="$1" secret="$2"
    [ -n "$domain" ] && [ -n "$secret" ] || return 1
    echo "tg://webproxy?server=${domain}&secret=dd${secret}"
}

# WEB-ссылка для секрета, если WEB-прокси включён; иначе пусто.
# Ссылку даём только когда WEB реально собран в конфиге ядра: флаг мог
# остаться от ядра, которое WEB не умеет, и ссылка была бы мёртвой.
web_configured_in_core() {
    grep -q '^transport = "web"' "${TELEMT_CONFIG:-/etc/telemt/config.toml}" 2>/dev/null
}

web_link_for_secret() {
    local secret="$1" host
    telemt_web_enabled 2>/dev/null || return 1
    web_configured_in_core || return 1
    host=$(web_vhost_host)
    [ -n "$host" ] || host=$(config_get domain 2>/dev/null || echo "")
    generate_web_link "$host" "$secret"
}

# Печать WEB-ссылки под обычной: заголовок, ссылка, QR (если есть) и подсказка
# про предупреждение клиента. Молчит, пока WEB выключен.
show_web_link() {
    local secret="$1" with_qr="${2:-1}" link
    link=$(web_link_for_secret "$secret" 2>/dev/null) || return 0
    [ -n "$link" ] || return 0
    echo ""
    echo -e "  ${BOLD}${WHITE}$(t web_link_title)${NC}"
    echo -e "  ${GREEN}${link}${NC}"
    if [ "$with_qr" = "1" ] && command -v qrencode >/dev/null 2>&1; then
        echo ""; qrencode -t UTF8 -m 2 "$link" 2>/dev/null
    fi
    echo -e "  ${DIM}$(t web_hint)${NC}"
}

generate_telemt_toml() {
    local secret="$1"
    local port="${2:-443}"
    local mask_mode="${3:-lite}"   # lite | pro
    local mask_domain="${4:-google.com}"
    local mask_port="${5:-443}"
    local output="${6:-$TELEMT_CONFIG}"

    mkdir -p "$(dirname "$output")"

    # Пер-юзерные лимиты уникальных IP ([access.user_max_unique_ips]) и ключи
    # [access.users] пишут бот и вебка. Готовим их ДО записи, чтобы целевой
    # config.toml обновлялся одним атомарным mv — без промежуточных состояний
    # (например, WEB без профилей, который telemt 3.5.17 откатывает по inotify).
    local preserved_ip_limits="" users_toml=""
    if [ -f "$output" ]; then
        users_toml=$(get_telemt_users_block "$output" 2>/dev/null || true)
    fi
    if [ -z "$users_toml" ]; then
        users_toml=$(printf 'main = "%s"' "$secret")
    else
        local other_users
        other_users=$(printf '%s\n' "$users_toml" | awk -F= '
            /^[[:space:]]*#/ || ! /=/ { next }
            {
                k=$1; gsub(/^[[:space:]]+|[[:space:]]+$/, "", k)
                if (k == "main" || k == "\"main\"" || k == "\047main\047") next
                print
            }
        ')
        users_toml=$(printf 'main = "%s"' "$secret")
        [ -n "$other_users" ] && users_toml=$(printf '%s\n%s' "$users_toml" "$other_users")
    fi

    if [ -f "$output" ]; then
        preserved_ip_limits=$(get_telemt_ip_limits_block "$output" 2>/dev/null || true)
    fi
    local ip_limits_block=""
    if [ -n "$preserved_ip_limits" ]; then
        ip_limits_block=$(printf '\n[access.user_max_unique_ips]\n%s\n' "$preserved_ip_limits")
    fi

    local nat_ip="" nat_ip_line=""
    nat_ip=$(_telemt_detect_nat_ip 2>/dev/null || true)
    [ -n "$nat_ip" ] && nat_ip_line=$(printf '\nmiddle_proxy_nat_ip = "%s"' "$nat_ip")

    # DNS override для pro: домен резолвится в 127.0.0.1
    # чтобы mask-трафик шёл на локальный nginx, а не в интернет
    local dns_line=""
    if [ "$mask_mode" = "pro" ]; then
        dns_line="dns_overrides = [\"${mask_domain}:${mask_port}:127.0.0.1\"]"
    fi

    # ── Fixed mask values (no per-installation jitter) ─────────────────────
    # We tried random per-installation jitter on bucket_floor/timing earlier,
    # but found a fail mode on 2026-06-09: random bucket_floor=1024 +
    # timing_normalization 225..350ms broke real Telegram clients while
    # mtproto-tunnel handshake still passed. With fixed 512/4096 + 180..320ms
    # the issue does not reproduce. Same values as the reference working
    # config on the reference server.
    local bucket_floor=512
    local bucket_cap=4096
    local timing_floor=180
    local timing_ceiling=320

    # tls_emulation: true для lite (нет реального mask_host), false для pro (есть nginx)
    local tls_emul
    if [ "$mask_mode" = "pro" ]; then
        tls_emul="false"
    else
        tls_emul="true"
    fi

    # public_host: в pro mode — реальный домен, в lite — IP сервера (потом пересоберём ссылки)
    local public_host_line=""
    if [ "$mask_mode" = "pro" ]; then
        public_host_line="public_host = \"${mask_domain}\""
    fi

    # ── Preset overrides («режим подбора», lib/diagnose.sh) ───────────────
    # По умолчанию — проверенный рабочий профиль .42 (client_mss=92=MSS92/x16, sh_delay=20).
    # Если в config.json задан preset_id и движок diagnose.sh загружен — берём
    # client_mss / timing / buckets / sh_delay / (опц.) tls_emulation из пресета.
    # Единый источник правды: и свежий install, и миграция зовут эту функцию.
    local client_mss="92"
    local sh_delay=20
    local tls_profiles='["modern_firefox_like", "compat_tls12"]'
    local reanim_synlimit_block="" reanim_timeouts_block="" reanim_tg_connect=""
    local _pid
    _pid=$(config_get preset_id 2>/dev/null || echo "")
    [ -z "$_pid" ] && _pid="${TELEMT_PRESET_PREF:-}"   # чистая установка: дефолтный пресет (MEKO), апгрейд его не трогает
    # Внешний SYN-фикс (mekofix V2/V3/V4) активен → встроенные synlimit и MSS ОТКЛЮЧАЕМ:
    # двойной лимит режет скорость медиа (см. README MEKO). Источник правды — config.mekofix.
    local _extfix; _extfix=$(config_get mekofix 2>/dev/null || echo "")
    if [ -n "$_pid" ] && type preset_params >/dev/null 2>&1; then
        local _pp _mss _cc _tf _tc _bf _bc _shd _tlsov _profile _synlimit _timeouts
        _pp=$(preset_params "$_pid" 2>/dev/null) || _pp=""
        if [ -n "$_pp" ]; then
            read -r _mss _cc _tf _tc _bf _bc _shd _tlsov _profile _synlimit _timeouts <<< "$_pp"
            [ "$_mss" = "off" ] && _mss=""
            client_mss="$_mss"
            timing_floor="$_tf"; timing_ceiling="$_tc"
            bucket_floor="$_bf"; bucket_cap="$_bc"; sh_delay="$_shd"
            [ "$_tlsov" = "true" ] && tls_emul="true"
            [ "$_tlsov" = "false" ] && tls_emul="false"
            case "$_profile" in
                chrome)        tls_profiles='["modern_chrome_like", "compat_tls12"]' ;;
                firefox-only)  tls_profiles='["modern_firefox_like"]' ;;
                chrome-only)   tls_profiles='["modern_chrome_like"]' ;;
                legacy)        tls_profiles='["legacy_minimal", "compat_tls12"]' ;;
            esac
            # ── Реаниматор (стабильность под DPI). Идея и параметры:
            #    MTproxy-reanimation (c) @LiafanX — github.com/Liafanx/MTproxy-reanimation
            #    У нас сделано НАТИВНО в ядре telemt: synlimit (= тот же per-IP nft SYN-лимит)
            #    + [timeouts]. Без внешних nft-скриптов и watchdog.
            [ -n "${_extfix:-}" ] && { _synlimit="off"; client_mss=""; }
            if [ "$_synlimit" = "on" ]; then
                local _slh=1 _slb=1   # жёсткий = рекомендация автора (rate 1/s, burst 1)
                case "$(config_get reanim_synlimit 2>/dev/null || echo hard)" in
                    mid)  _slh=1; _slb=3 ;;
                    soft) _slh=2; _slb=5 ;;
                esac
                reanim_synlimit_block=$(printf '\n# SYN-лимит на IP (нативно в telemt). (c) MTproxy-reanimation @LiafanX\n[[server.listeners]]\nip = "0.0.0.0"\nport = %s\nsynlimit = "nftables"\nsynlimit_seconds = 1\nsynlimit_hitcount = %s\nsynlimit_burst = %s\n' "$port" "$_slh" "$_slb")
            fi
            if [ "$_timeouts" = "on" ]; then
                reanim_tg_connect=$'\ntg_connect = 30'
                reanim_timeouts_block=$(printf '\n# Таймауты по рекомендации MTproxy-reanimation (c) @LiafanX\n[timeouts]\nclient_handshake = 90\nclient_keepalive = 120\n')
            fi
            log_dim "Preset #${_pid}: mss='${client_mss}' cc=${_cc} timing=${_tf}..${_tc} buckets=${_bf}/${_bc} shd=${_shd} tls=${_profile:-firefox} synlimit=${_synlimit:-off} timeouts=${_timeouts:-off}"
        fi
    fi
    if [ -n "${_extfix:-}" ]; then
        client_mss=""
        reanim_synlimit_block=""
        log_dim "Внешний SYN-фикс (${_extfix}) активен → встроенные synlimit/MSS отключены"
    fi
    local client_mss_toml="\"${client_mss}\""


    # telemt требует bucket_floor>0 при mask_shape_hardening=true (иначе
    # "censorship.mask_shape_bucket_floor_bytes must be > 0" и telemt НЕ стартует).
    # Пресеты «без шейпинга» (mss-off: bucket=0, timing=0) -> отключаем shaping
    # и нормализацию таймингов флагами, а значения держим валидными.
    local mask_hardening="true" timing_enabled="true"
    if [ "${bucket_floor:-0}" -le 0 ] 2>/dev/null; then mask_hardening="false"; bucket_floor=512; bucket_cap=4096; fi
    if [ "${timing_ceiling:-0}" -le 0 ] 2>/dev/null; then timing_enabled="false"; timing_floor=0; timing_ceiling=0; fi

    # ── Listener'ы: прокси работает только по IPv4 ─────────────────────────
    # Главный listener пишем явно ВСЕГДА. При пустом [[server.listeners]] ядро
    # само добавляет к listen_addr_ipv4 ещё и [::] (listen_addr_ipv6 по
    # умолчанию "::"): 3.4.x его действительно слушает, 3.5.x пропускает лишь
    # потому, что network.ipv6 по умолчанию false. Поэтому раскладка порта
    # зависела от версии ядра и от WEB: явным listener был только при WEB.
    # IPv6 закрыт на обоих уровнях — явный listener 0.0.0.0 здесь и
    # `ipv6 = false` в [network]. AAAA у домена при этом вредна —
    # см. domain_aaaa_records.
    #
    # WEB: front=1 — WEB на отдельном имени (см. «Отдельное имя для WEB»
    # выше): главный listener уходит за nginx stream на loopback и принимает
    # PROXY-заголовок, WEB-vhost получает своё имя.
    local web_on=0 front=0 web_pub="" web_block="" web_censorship_line="" vhost_host="$mask_domain"
    local server_pp_line="" listeners_block
    if [ "$mask_mode" = "pro" ] && telemt_web_active; then
        web_pub=$(telemt_web_public_addr 2>/dev/null) && web_on=1
    fi
    if [ "$web_on" = "1" ] && telemt_web_front_wanted; then
        front=1
        vhost_host=$(telemt_web_host)
    fi

    if [ "$front" = "1" ]; then
        # За nginx stream клиента ядро видит только из PROXY-заголовка — без
        # него весь сервер был бы одним адресом 127.0.0.1, и счётчик неудачных
        # рукопожатий наказывал бы всех клиентов разом.
        # SYN-лимит и MSS ядра на loopback-listener'е бессмысленны и вредны:
        # лимит пришёлся бы на одно соединение nginx, MSS резал бы трафик между
        # nginx и ядром. Внешний SYN-фикс (MEKO) работает на порту 443 и так.
        [ -n "$reanim_synlimit_block" ] && log_warning "WEB на отдельном имени: встроенный SYN-лимит ядра за nginx не работает — для устойчивости подключения включите SYN-фикс MEKO V3"
        [ -n "$client_mss" ] && log_warning "WEB на отдельном имени: MSS ядра (${client_mss}) за nginx не действует — для фрагментации рукопожатия включите SYN-фикс MEKO"
        reanim_synlimit_block=""
        client_mss_toml='""'
        server_pp_line='proxy_protocol_trusted_cidrs = ["127.0.0.1/32"]'
        listeners_block=$(printf '\n# Главный listener — за nginx stream (разводка 443 по имени), наружу не смотрит\n[[server.listeners]]\nip = "127.0.0.1"\nport = %s\nproxy_protocol = true\n' "$WEB_FRONT_TELEMT_PORT")
    elif [ -n "$reanim_synlimit_block" ]; then
        # SYN-лимит реаниматора уже описывает главный listener — не дублируем
        listeners_block="$reanim_synlimit_block"
    else
        listeners_block=$(printf '\n[[server.listeners]]\nip = "0.0.0.0"\nport = %s\n' "$port")
    fi

    if [ "$web_on" = "1" ]; then
        listeners_block="${listeners_block}$(printf '\n# WEB-listener: только с nginx на этой же машине, наружу не смотрит\n[[server.listeners]]\nip = "127.0.0.1"\nport = %s\ntransport = "web"\nproxy_protocol = false\nreuse_allow = false\nweb_client_ip_source = "x_forwarded_for"\nweb_trusted_proxy_cidrs = ["127.0.0.1/32"]\n' "$WEB_LISTEN_PORT")"
        # nginx за mask-пробросом видел бы 127.0.0.1 вместо клиента, и все
        # WEB-сессии для per-client лимитов слились бы в одну.
        # Mask-проброс ядра режет чужие соединения: 5 с простоя, минута жизни,
        # 5 МиБ. Для WEB на основном домене (старые ссылки) long poll на 25 с
        # рвался на пятой секунде — простой поднят с запасом, жизнь — сутки.
        # Объём — без лимита (0): лимит считается на направление, и по его
        # исчерпании ядро соединение НЕ закрывает, а замолкает — клиент висел
        # до своего таймаута (masking/copy.rs). Сайт-маскировка по объёму
        # ничем не отличается от любого другого сайта.
        web_censorship_line=$(printf 'mask_proxy_protocol = 2\nmask_relay_idle_timeout_ms = 70000\nmask_relay_timeout_ms = 86400000\nmask_relay_max_bytes = 0')
        # Carrier один, без auto-negotiation: со списком кандидатов ядро пробовало
        # бы websocket первым, а выбранный владельцем carrier был бы лишь последним
        # запасным — переключатель в меню ничего бы не значил.
        # [web.limits].max_profiles: у ядра по умолчанию 32 профиля, а профиль
        # создаётся на КАЖДЫЙ ключ — с 33-м ключом ядро отказывалось стартовать
        # («WEB profiles exceed web.limits.max_profiles»), и включение WEB
        # откатывалось, а добавление ключа из бота роняло прокси. Ядро принимает
        # до 65536; ставим запас, которого хватит любой установке.
        local web_profiles_block=""
        web_profiles_block=$(telemt_web_render_profiles "$users_toml")
        if [ -z "$web_profiles_block" ]; then
            log_error "Не удалось сформировать профили WEB (пустой [access.users])"
            return 1
        fi
        web_block=$(printf '\n# ── WEB-прокси (Telegram Desktop 7.1+): MTProxy внутри обычного HTTPS ──\n[web]\nenabled = true\ncarrier = "%s"\n\n[web.limits]\nmax_profiles = %s\n\n[[web.vhosts]]\nhost = "%s"\npublic_addr = "%s"\n\n[web.vhosts.decoy]\nmode = "http_upstream"\nupstream = "http://127.0.0.1:%s"\n%s\n' \
            "$(telemt_web_carrier)" "$WEB_MAX_PROFILES" "$vhost_host" "$web_pub" "$WEB_DECOY_PORT" "$web_profiles_block")
    fi

    # Пишем ВСЕ секции ([access.users], [access.user_max_unique_ips], [[web.vhosts.profiles]])
    # во временный файл рядом и подменяем одним mv (атомарно в пределах ФС).
    local _tmp_out
    _tmp_out=$(mktemp "${output}.XXXXXX") || { log_error "Не удалось создать временный файл рядом с $output"; return 1; }
    chmod 600 "$_tmp_out" 2>/dev/null

    cat > "$_tmp_out" << EOTOML
# goTelegram Pro v${GOTELEGRAM_VERSION} — telemt v3 configuration
# Сгенерировано: $(date -Iseconds 2>/dev/null || date '+%Y-%m-%dT%H:%M:%S')
# Режим: ${mask_mode}

[general]
use_middle_proxy = true
log_level = "normal"${nat_ip_line}

# Реаниматор (ME-recovery): авто-восстановление аплинка к Telegram.
# Встроено в ядро telemt (single-endpoint outage mode + async refill). Пишем явно,
# чтобы функция была активна и пережила перегенерацию конфига при обновлении.
# Значения = дефолты ядра (тюнибельно). На 3.4.18+ активны; старое ядро ключи игнорит.
me_single_endpoint_outage_mode_enabled = true
me_single_endpoint_outage_disable_quarantine = true
me_single_endpoint_outage_backoff_min_ms = 250
me_single_endpoint_outage_backoff_max_ms = 3000
me_route_no_writer_mode = "hybrid_async_persistent"
me_route_inline_recovery_attempts = 3
me_route_inline_recovery_wait_ms = 3000
me_adaptive_floor_recover_grace_secs = 180${reanim_tg_connect}

[general.modes]
classic = false
secure = false
tls = true

[general.links]
show = "*"
${public_host_line}
public_port = ${port}

[server]
port = ${port}
${server_pp_line}
max_connections = 5000
metrics_listen = "127.0.0.1:9090"
metrics_whitelist = ["127.0.0.1/32", "::1/128"]
client_mss = ${client_mss_toml}

[server.api]
enabled = true
listen = "127.0.0.1:9091"
whitelist = ["127.0.0.1/32", "::1/128"]
minimal_runtime_enabled = false
minimal_runtime_cache_ttl_ms = 1000

[censorship]
tls_domain = "${mask_domain}"
tls_emulation = ${tls_emul}
mask = true
mask_host = "127.0.0.1"
mask_port = ${mask_port}
unknown_sni_action = "mask"
mask_shape_hardening = ${mask_hardening}
mask_shape_bucket_floor_bytes = ${bucket_floor}
mask_shape_bucket_cap_bytes = ${bucket_cap}
mask_shape_above_cap_blur_max_bytes = 64
mask_timing_normalization_enabled = ${timing_enabled}
mask_timing_normalization_floor_ms = ${timing_floor}
mask_timing_normalization_ceiling_ms = ${timing_ceiling}
server_hello_delay_min_ms = ${sh_delay}
${web_censorship_line}

[censorship.tls_fetch]
profiles = ${tls_profiles}
${listeners_block}${reanim_timeouts_block}
[access]
user_max_unique_ips_global_each = 13

[access.users]
${users_toml}
${ip_limits_block}
[network]
# Только IPv4: и приём клиентов, и соединения с Telegram (см. «Listener'ы»)
ipv4 = true
ipv6 = false
prefer = 4
${dns_line}
${web_block}
EOTOML

    # Проверяем, что успели дописать до конца и WEB-конфиг консистентен до подмены боевого файла.
    if [ ! -s "$_tmp_out" ] || ! grep -q '^\[access\.users\]' "$_tmp_out"; then
        log_error "Конфиг записался не полностью (нет места на диске?) — прежний файл НЕ тронут."
        rm -f "$_tmp_out" 2>/dev/null
        return 1
    fi
    if [ "$web_on" = "1" ] && { ! grep -q '^\[\[web\.vhosts\.profiles\]\]' "$_tmp_out" || ! grep -q '^transport = "web"' "$_tmp_out"; }; then
        log_error "WEB-конфиг неконсистентен (нет профилей или transport=web) — прежний файл НЕ тронут."
        rm -f "$_tmp_out" 2>/dev/null
        return 1
    fi
    sync "$_tmp_out" 2>/dev/null || true
    mv -f "$_tmp_out" "$output" || { log_error "Не удалось заменить $output"; rm -f "$_tmp_out"; return 1; }
    chmod 600 "$output"

    [ -n "$preserved_ip_limits" ] && log_dim "Пер-юзерные лимиты IP сохранены: $(printf '%s\n' "$preserved_ip_limits" | grep -c '=') шт."
    [ "$web_on" = "1" ] && log_dim "WEB-прокси: listener 127.0.0.1:${WEB_LISTEN_PORT}, decoy 127.0.0.1:${WEB_DECOY_PORT}, carrier $(telemt_web_carrier)"

    log_success "Конфиг telemt записан: $output"
    log_dim "Режим: $mask_mode, домен: $mask_domain, порт mask: $mask_port"
    log_dim "Masking params: bucket=${bucket_floor}..${bucket_cap}, timing=${timing_floor}..${timing_ceiling}ms"
}

# ── Добавление дополнительного секрета ───────────────────────────────────────
add_secret_to_config() { gt_with_config_lock _add_secret_to_config_locked "$@"; }
_add_secret_to_config_locked() {
    local name="$1"
    local secret="$2"
    local config="${3:-$TELEMT_CONFIG}"

    if [ ! -f "$config" ]; then
        log_error "Конфиг не найден: $config"
        return 1
    fi

    # Валидация: раньше name/secret уходили в `sed -i` без экранирования — любой
    # символ вроде / или перевода строки позволял переписать произвольную часть
    # конфига. Теперь строгий charset + запись через общий awk-переписчик блока.
    if ! [[ "$name" =~ ^[A-Za-z0-9_.-]{1,64}$ ]]; then
        log_error "Недопустимое имя ключа: '${name}' (разрешено [A-Za-z0-9_.-], до 64 символов)"
        return 1
    fi
    if ! [[ "$secret" =~ ^[A-Za-z0-9+/=_.:-]{8,128}$ ]]; then
        log_error "Недопустимый секрет для '${name}' (разрешено [A-Za-z0-9+/=_.:-], 8-128 символов)"
        return 1
    fi

    # telemt v3: ключ живёт в секции [access.users], формат: "name" = "secret"
    local users_block
    users_block=$(get_telemt_users_block "$config" 2>/dev/null || true)
    # без дублей: старую строку с тем же именем выкидываем точным сравнением (точка в имени — литерал, не regex)
    users_block=$(_GT_KEY="$name" awk -F= '
        BEGIN { n = ENVIRON["_GT_KEY"] }
        /^[[:space:]]*$/ { next }
        {
            key = $1
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", key)
            if (length(key) >= 2 && ((substr(key, 1, 1) == "\"" && substr(key, length(key), 1) == "\"") || (substr(key, 1, 1) == "\047" && substr(key, length(key), 1) == "\047"))) {
                key = substr(key, 2, length(key) - 2)
            }
            if (key != n) print
        }
    ' <<< "$users_block")
    if [ -n "$users_block" ]; then
        users_block=$(printf '%s\n"%s" = "%s"\n' "$users_block" "$name" "$secret")
    else
        users_block=$(printf '"%s" = "%s"\n' "$name" "$secret")
    fi

    replace_telemt_users_block "$users_block" "$config" || {
        log_error "Не удалось записать ключ $name в $config"
        return 1
    }

    log_success "Добавлен секрет: $name"
}

# ── Чтение текущего конфига (telemt v3 формат) ──────────────────────────────
get_config_value() {
    local key="$1"
    local config="${2:-$TELEMT_CONFIG}"

    if [ ! -f "$config" ]; then return 1; fi

    case "$key" in
        secret)
            # [access.users] main = "..."
            awk '
                /^\[access\.users\]/ { in_users=1; next }
                /^\[/ && in_users { exit }
                in_users && /^[[:space:]]*[^#[:space:]][^=]*=/ {
                    user_key=$1
                    gsub(/"/, "", user_key)
                    if (user_key != "main") next

                    value=$0
                    sub(/^[^=]*=[[:space:]]*/, "", value)
                    sub(/^"/, "", value)
                    sub(/".*$/, "", value)
                    gsub(/[[:space:]]/, "", value)
                    if (value != "") {
                        print value
                        found=1
                    }
                    exit
                }
                END { exit found ? 0 : 1 }
            ' "$config"
            ;;
        port)
            # [server] port = 443
            awk '
                /^\[server\]/ { in_server=1; next }
                /^\[/ && in_server { exit }
                in_server && $1 == "port" {
                    sub(/^[^=]*=[[:space:]]*/, "")
                    gsub(/[[:space:]]/, "")
                    print
                    exit
                }
            ' "$config"
            ;;
        mask_host|tls_domain)
            # [censorship] tls_domain = "..."
            awk '
                /^\[censorship\]/ { in_cens=1; next }
                /^\[/ && in_cens { exit }
                in_cens && $1 == "tls_domain" {
                    sub(/^[^=]*=[[:space:]]*"/, "")
                    sub(/".*$/, "")
                    print
                    exit
                }
            ' "$config"
            ;;
        mask_port)
            awk '
                /^\[censorship\]/ { in_cens=1; next }
                /^\[/ && in_cens { exit }
                in_cens && $1 == "mask_port" {
                    sub(/^[^=]*=[[:space:]]*/, "")
                    gsub(/[[:space:]]/, "")
                    print
                    exit
                }
            ' "$config"
            ;;
        *)
            grep "$key" "$config" | head -1 | sed 's/^[^=]*=[[:space:]]*//; s/^"//; s/"$//' | tr -d ' '
            ;;
    esac
}

# Разбор пар ключ/значение TOML с поддержкой экранированных ключей ("a=b", "a\"b", 'a=b').
# Печатает строки вида "<key>\t<value>" (для строковых значений снимает внешние кавычки).
telemt_toml_extract_kv() {
    awk '
        function parse_kv(line, out,   m, k, rest) {
            sub(/^[[:space:]]+/, "", line)
            if (line == "" || substr(line, 1, 1) == "#") return 0
            k = ""; rest = ""
            if (substr(line, 1, 1) == "\"") {
                if (match(line, /^"([^"\\]|\\.)+"[[:space:]]*=/)) {
                    m = substr(line, 1, RLENGTH)
                    rest = substr(line, RLENGTH + 1)
                    sub(/[[:space:]]*=$/, "", m)
                    k = substr(m, 2, length(m) - 2)
                }
            } else if (substr(line, 1, 1) == "\047") {
                if (match(line, /^\047[^\047]+\047[[:space:]]*=/)) {
                    m = substr(line, 1, RLENGTH)
                    rest = substr(line, RLENGTH + 1)
                    sub(/[[:space:]]*=$/, "", m)
                    k = substr(m, 2, length(m) - 2)
                }
            } else if (match(line, /^[A-Za-z0-9_.-]+[[:space:]]*=/)) {
                m = substr(line, 1, RLENGTH)
                rest = substr(line, RLENGTH + 1)
                sub(/[[:space:]]*=$/, "", m)
                k = m
            }
            if (k == "") return 0
            sub(/^[[:space:]]+/, "", rest)
            if (substr(rest, 1, 1) == "\"") {
                if (match(rest, /^"([^"\\]|\\.)*"/)) {
                    rest = substr(rest, 2, RLENGTH - 2)
                }
            } else if (substr(rest, 1, 1) == "\047") {
                if (match(rest, /^\047[^\047]*\047/)) {
                    rest = substr(rest, 2, RLENGTH - 2)
                }
            } else {
                sub(/[[:space:]]*(#.*)?$/, "", rest)
            }
            out["key"] = k
            out["val"] = rest
            return 1
        }
        {
            if (parse_kv($0, kv)) {
                printf "%s\t%s\n", kv["key"], kv["val"]
            }
        }
    '
}

# Отфильтровать из блока TOML ровно строки с ключом == $1 (чужие ключи с "=" или "\"" не трогаем).
telemt_toml_filter_out_key() {
    local target_key="$1"
    _GT_FILTER_KEY="$target_key" awk '
        BEGIN { target = ENVIRON["_GT_FILTER_KEY"] }
        function parse_key(line,   m) {
            sub(/^[[:space:]]+/, "", line)
            if (line == "" || substr(line, 1, 1) == "#") return ""
            if (substr(line, 1, 1) == "\"") {
                if (match(line, /^"([^"\\]|\\.)+"[[:space:]]*=/)) {
                    m = substr(line, 1, RLENGTH)
                    sub(/[[:space:]]*=$/, "", m)
                    return substr(m, 2, length(m) - 2)
                }
                return ""
            }
            if (substr(line, 1, 1) == "\047") {
                if (match(line, /^\047[^\047]+\047[[:space:]]*=/)) {
                    m = substr(line, 1, RLENGTH)
                    sub(/[[:space:]]*=$/, "", m)
                    return substr(m, 2, length(m) - 2)
                }
                return ""
            }
            if (match(line, /^[A-Za-z0-9_.-]+[[:space:]]*=/)) {
                m = substr(line, 1, RLENGTH)
                sub(/[[:space:]]*=$/, "", m)
                return m
            }
            return ""
        }
        {
            k = parse_key($0)
            if (k == "" || k != target) print
        }
    '
}

get_telemt_users_block() {
    local config="${1:-$TELEMT_CONFIG}"
    [ -f "$config" ] || return 1
    # Пропускаем строки, не похожие на корректную запись ключа. Если config.toml
    # пострадал (обрыв записи, сбой ФС), обрезанная строка с незакрытой кавычкой
    # раньше переносилась в новый конфиг дословно и ломала парсинг ВСЕЙ секции —
    # вместе с ней терялись и здоровые ключи.
    awk '
        /^\[access\.users\]/ { in_users=1; next }
        /^\[/ && in_users { exit }
        in_users && /^[[:space:]]*("([^"\\]|\\.)+"|\047[^\047]+\047|[A-Za-z0-9_.-]+)[[:space:]]*=[[:space:]]*"[^"]*"[[:space:]]*(#.*)?$/ { print; next }
        in_users && /^[[:space:]]*[^#[:space:]]/ {
            printf("goTelegram: пропущена повреждённая строка ключа: %s\n", $0) > "/dev/stderr"
        }
    ' "$config"
}

first_telemt_user_secret() {
    local config="${1:-$TELEMT_CONFIG}"
    get_telemt_users_block "$config" | head -1 | sed 's/^[^=]*=[[:space:]]*//; s/^"//; s/".*$//' | tr -d ' '
}

telemt_users_block_has_main() {
    local users_block="$1"
    printf '%s\n' "$users_block" | awk -F= '
        /^[[:space:]]*#/ || ! /=/ { next }
        {
            key=$1
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", key)
            if (key ~ /^".*"$/ || key ~ /^\047.*\047$/) {
                key=substr(key, 2, length(key) - 2)
            }
            if (key == "main") {
                found=1
                exit
            }
        }
        END { exit found ? 0 : 1 }
    '
}

replace_telemt_users_block() {
    local users_block="$1"
    local config="${2:-$TELEMT_CONFIG}"
    [ -f "$config" ] || return 1
    [ -n "$users_block" ] || return 1

    local tmp
    # mktemp рядом с целью: mv из $TMPDIR через границу ФС — это копирование, обрыв на нём оставляет битый конфиг
    tmp=$(mktemp "${config}.XXXXXX") || return 1
    chmod 600 "$tmp" 2>/dev/null
    _GT_USERS="$users_block" awk '
        BEGIN { split(ENVIRON["_GT_USERS"], lines, "\n") }
        /^\[access\.users\]/ {
            found=1
            print
            for (i = 1; i in lines; i++) {
                if (lines[i] != "") print lines[i]
            }
            in_users=1
            next
        }
        /^\[/ && in_users { in_users=0 }
        in_users { next }
        { print }
        END {
            if (!found) {
                print ""
                print "[access.users]"
                for (i = 1; i in lines; i++) {
                    if (lines[i] != "") print lines[i]
                }
            }
        }
    ' "$config" > "$tmp" || { rm -f "$tmp" 2>/dev/null; return 1; }
    # обрезанный вывод (ENOSPC) боевым не делаем: в целом файле секция обязана присутствовать
    if [ ! -s "$tmp" ] || ! grep -q '^\[access\.users\]' "$tmp"; then rm -f "$tmp" 2>/dev/null; return 1; fi
    # Пересобираем профили WEB и [web.limits] ДО подмены боевого файла — иначе
    # telemt 3.5.17 по inotify успевает увидеть старые профили с новым списком
    # пользователей и откатывает конфиг.
    if grep -q '^\[\[web\.vhosts\]\]' "$tmp" || grep -q '^\[\[web\.vhosts\.profiles\]\]' "$tmp"; then
        if ! telemt_web_sync_profiles "$tmp" >/dev/null 2>&1; then
            rm -f "$tmp" "${tmp}".* 2>/dev/null
            return 1
        fi
    fi
    if cmp -s "$tmp" "$config" 2>/dev/null; then
        rm -f "$tmp" 2>/dev/null
        return 0
    fi
    sync "$tmp" 2>/dev/null || true
    # раньше кодом возврата функции был код chmod (под root всегда 0) — провал записи глотался, `|| return 1` вызывающих были мертвы
    mv -f "$tmp" "$config" || { rm -f "$tmp" 2>/dev/null; return 1; }
    chmod 600 "$config"
    return 0
}

# ── [access.user_max_unique_ips] — пер-юзерные лимиты уникальных IP ──────────
# Секцию пишут бот и вебка; при перегенерации конфига её нужно сохранять
# ровно так же, как [access.users].
get_telemt_ip_limits_block() {
    local config="${1:-$TELEMT_CONFIG}"
    [ -f "$config" ] || return 1
    awk '
        /^\[access\.user_max_unique_ips\]/ { in_lim=1; next }
        /^\[/ && in_lim { exit }
        in_lim && /^[[:space:]]*("([^"\\]|\\.)+"|\047[^\047]+\047|[^#[:space:]=]+)[[:space:]]*=/ { print }
    ' "$config"
}

replace_telemt_ip_limits_block() {
    local limits_block="$1"
    local config="${2:-$TELEMT_CONFIG}"
    [ -f "$config" ] || return 1
    [ -n "$limits_block" ] || return 0

    local tmp
    # mktemp рядом с целью: mv из $TMPDIR через границу ФС — это копирование, обрыв на нём оставляет битый конфиг
    tmp=$(mktemp "${config}.XXXXXX") || return 1
    chmod 600 "$tmp" 2>/dev/null
    _GT_LIMITS="$limits_block" awk '
        BEGIN { split(ENVIRON["_GT_LIMITS"], lines, "\n") }
        /^\[access\.user_max_unique_ips\]/ {
            found=1
            print
            for (i = 1; i in lines; i++) {
                if (lines[i] != "") print lines[i]
            }
            in_lim=1
            next
        }
        /^\[/ && in_lim { in_lim=0 }
        in_lim { next }
        { print }
        END {
            if (!found) {
                print ""
                print "[access.user_max_unique_ips]"
                for (i = 1; i in lines; i++) {
                    if (lines[i] != "") print lines[i]
                }
            }
        }
    ' "$config" > "$tmp" || { rm -f "$tmp" 2>/dev/null; return 1; }
    # обрезанный вывод (ENOSPC) боевым не делаем: в целом файле секция обязана присутствовать
    if [ ! -s "$tmp" ] || ! grep -q '^\[access\.user_max_unique_ips\]' "$tmp"; then rm -f "$tmp" 2>/dev/null; return 1; fi
    sync "$tmp" 2>/dev/null || true
    # раньше кодом возврата функции был код chmod (под root всегда 0) — провал записи глотался, `|| return 1` вызывающих были мертвы
    mv -f "$tmp" "$config" || { rm -f "$tmp" 2>/dev/null; return 1; }
    chmod 600 "$config"
    return 0
}

toml_bool_value() {
    local table="$1"
    local key="$2"
    local config="${3:-$TELEMT_CONFIG}"
    awk -v table="$table" -v key="$key" '
        {
            raw = $0; sub(/[[:space:]]*#.*/, "", raw)
            trimmed = raw; gsub(/^[[:space:]]+|[[:space:]]+$/, "", trimmed)
            if (trimmed ~ /^\[/ && trimmed ~ /\]$/) {
                inner = trimmed; gsub(/^\[+[[:space:]]*|[[:space:]]*\]+$/, "", inner)
                if (inner == table) { in_table=1; next }
                if (in_table) exit
                next
            }
            if (in_table && trimmed ~ "^" key "[[:space:]]*=") {
                sub(/^[^=]*=[[:space:]]*/, "", trimmed)
                gsub(/[[:space:]]/, "", trimmed)
                print trimmed
                exit
            }
        }
    ' "$config"
}

# ── Валидация конфига ────────────────────────────────────────────────────────
_validate_telemt_web_rules() {
    local config="$1" web_enabled
    web_enabled=$(toml_bool_value "web" "enabled" "$config" 2>/dev/null || echo "")

    if command -v python3 >/dev/null 2>&1 && python3 -c 'import tomllib' >/dev/null 2>&1; then
        local _py_err
        _py_err=$(python3 - "$config" <<'PYEOF' 2>&1
import sys
import tomllib

try:
    with open(sys.argv[1], "rb") as f:
        cfg = tomllib.load(f)
except Exception as e:
    sys.exit(f"TOML syntax error: {e}")

web = cfg.get("web") or {}
if web.get("enabled"):
    listeners = (cfg.get("server") or {}).get("listeners") or []
    web_listeners = [
        l for l in listeners
        if isinstance(l, dict) and l.get("transport") == "web"
    ]
    if not web_listeners:
        sys.exit('web.enabled requires at least one server.listeners entry with transport = "web"')
    if not any(l.get("ip") and int(l.get("port") or 0) > 0 for l in web_listeners):
        sys.exit('web transport listener must specify ip and port > 0')
    if not any(l.get("web_trusted_proxy_cidrs") for l in web_listeners):
        sys.exit('web listener requires non-empty web_trusted_proxy_cidrs')
    vhosts = web.get("vhosts") or []
    if not vhosts:
        sys.exit('web.enabled requires at least one [[web.vhosts]]')
    users = set(((cfg.get("access") or {}).get("users") or {}).keys())
    total_profiles = 0
    for idx, vh in enumerate(vhosts):
        profs = vh.get("profiles") or []
        if not profs:
            sys.exit(f"web.vhosts[{idx}].profiles must be non-empty")
        for prof in profs:
            u = prof.get("user")
            if not u or u not in users:
                sys.exit(f"web.vhosts[{idx}] profile references missing user: {u!r}")
        total_profiles += len(profs)
    max_profiles = (web.get("limits") or {}).get("max_profiles")
    if max_profiles is None:
        max_profiles = 32
    if total_profiles > int(max_profiles):
        sys.exit(f"WEB profiles ({total_profiles}) exceed web.limits.max_profiles ({max_profiles})")
PYEOF
        ) || {
            log_error "$_py_err"
            return 1
        }
        return 0
    fi

    # Fallback для окружений без Python 3.11+ (Debian 11 / Ubuntu 22.04)
    [ "$web_enabled" = "true" ] || return 0
    local _p_err
    _p_err=$(awk '
        {
            line = $0
            sub(/[[:space:]]*#.*/, "", line)
            st = line; gsub(/^[[:space:]]+|[[:space:]]+$/, "", st)
            if (st == "") next
        }
        st ~ /^\[\[web\.vhosts\.profiles\]\]$/ {
            sec = "prof"
            if (vhost_cnt > 0) vhost_profs[vhost_cnt]++
            next
        }
        st ~ /^\[\[web\.vhosts\]\]$/ {
            sec = "vhost"
            vhost_cnt++
            vhost_profs[vhost_cnt] = 0
            next
        }
        st ~ /^\[\[server\.listeners\]\]$/ {
            sec = "listener"
            lst_idx++
            lst_web[lst_idx] = 0; lst_ip[lst_idx] = ""; lst_port[lst_idx] = 0; lst_cidrs[lst_idx] = 0
            next
        }
        st ~ /^\[access\.users\]$/ { sec = "users"; next }
        st ~ /^\[web\.limits\]$/ { sec = "limits"; next }
        st ~ /^\[/ { sec = ""; next }
        sec == "listener" && st ~ /^transport[[:space:]]*=[[:space:]]*"web"/ { lst_web[lst_idx] = 1; next }
        sec == "listener" && st ~ /^ip[[:space:]]*=[[:space:]]*"[^"]+"/ {
            v = st; sub(/^[^=]*=[[:space:]]*"/, "", v); sub(/".*$/, "", v)
            lst_ip[lst_idx] = v; next
        }
        sec == "listener" && st ~ /^port[[:space:]]*=/ {
            v = st; sub(/^[^=]*=[[:space:]]*/, "", v); gsub(/[^0-9]/, "", v)
            if (v != "") lst_port[lst_idx] = v + 0
            next
        }
        sec == "listener" && st ~ /^web_trusted_proxy_cidrs[[:space:]]*=[[:space:]]*\[.*"[^"]+".*\]/ {
            lst_cidrs[lst_idx] = 1; next
        }
        sec == "users" && st ~ /^"?[A-Za-z0-9_.-]+"?[[:space:]]*=/ {
            k = st; sub(/[[:space:]]*=.*$/, "", k); gsub(/^"?|"?$/, "", k)
            users[k] = 1; next
        }
        sec == "limits" && st ~ /^max_profiles[[:space:]]*=/ {
            v = st; sub(/^[^=]*=[[:space:]]*/, "", v); gsub(/[[:space:]]/, "", v)
            if (v ~ /^[0-9]+$/) { has_maxp = 1; maxp = v + 0 }
            next
        }
        sec == "prof" && st ~ /^user[[:space:]]*=/ {
            u = st; sub(/^[^=]*=[[:space:]]*"/, "", u); sub(/".*$/, "", u)
            prof[++n] = u; next
        }
        END {
            web_l = 0; web_ip_port = 0; web_cidrs = 0
            for (i = 1; i <= lst_idx; i++) {
                if (lst_web[i]) {
                    web_l++
                    if (lst_ip[i] != "" && lst_port[i] > 0) web_ip_port = 1
                    if (lst_cidrs[i]) web_cidrs = 1
                }
            }
            if (web_l < 1) { print "web.enabled requires at least one server.listeners entry with transport = \"web\""; exit 1 }
            if (!web_ip_port) { print "web transport listener must specify ip and port > 0"; exit 1 }
            if (!web_cidrs) { print "web listener requires non-empty web_trusted_proxy_cidrs"; exit 1 }
            if (vhost_cnt < 1) { print "web.enabled requires at least one [[web.vhosts]]"; exit 1 }
            for (v = 1; v <= vhost_cnt; v++) {
                if (vhost_profs[v] < 1) { printf("web.vhosts[%d].profiles must be non-empty\n", v - 1); exit 1 }
            }
            if (!has_maxp) maxp = 32
            if (n > maxp) { printf("WEB profiles (%d) exceed max_profiles (%d)\n", n, maxp); exit 1 }
            for (i = 1; i <= n; i++) {
                if (!(prof[i] in users)) {
                    printf("web.vhosts profile user %s missing from [access.users]\n", prof[i])
                    exit 1
                }
            }
        }
    ' "$config") || {
        log_error "$_p_err"
        return 1
    }
    return 0
}

validate_telemt_config() {
    local config="${1:-$TELEMT_CONFIG}"

    if [ ! -f "$config" ]; then
        log_error "Конфиг не найден: $config"
        return 1
    fi

    # Проверяем обязательные поля
    local secret port host
    secret=$(get_config_value secret "$config")
    port=$(get_config_value port "$config")
    host=$(get_config_value mask_host "$config")

    local errors=0

    if [ -z "$secret" ]; then
        log_error "Не задан secret"
        ((errors++))
    elif [ ${#secret} -lt 32 ]; then
        log_warning "Secret слишком короткий (${#secret} символов, рекомендуется 32+)"
    fi

    if [ -z "$port" ]; then
        log_error "Не задан порт (bind_to)"
        ((errors++))
    elif ! [[ "$port" =~ ^[1-9][0-9]*$ ]] || [ "${#port}" -gt 5 ] || [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
        log_error "Порт вне диапазона: $port"
        ((errors++))
    fi

    if [ -z "$host" ]; then
        log_error "Не задан маскировочный хост (censorship.tls_domain)"
        ((errors++))
    fi

    if ! _validate_telemt_web_rules "$config"; then
        ((errors++))
    fi

    if [ $errors -gt 0 ]; then
        log_error "Найдено ошибок: $errors"
        return 1
    fi

    log_success "Конфиг валиден"
    return 0
}

# ── Выбор домена (интерактивный) ─────────────────────────────────────────────
select_quick_domain() {
    echo "" >&2
    echo -e "  ${BOLD}${WHITE}🌐 Выберите домен для маскировки (Fake TLS):${NC}" >&2
    echo -e "  ${DIM}$(printf '─%.0s' {1..50})${NC}" >&2

    local i=1
    local row=""
    for d in "${QUICK_DOMAINS[@]}"; do
        printf "  ${CYAN}%2d)${NC} %-25s" "$i" "$d" >&2
        if (( i % 2 == 0 )); then
            echo "" >&2
        fi
        ((i++))
    done
    if (( (i-1) % 2 != 0 )); then echo "" >&2; fi

    echo -e "  ${DIM}$(printf '─%.0s' {1..50})${NC}" >&2
    echo -ne "  ${WHITE}Выбор (1-${#QUICK_DOMAINS[@]}):${NC} " >&2
    read -r choice

    if [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le ${#QUICK_DOMAINS[@]} ]; then
        echo "${QUICK_DOMAINS[$((choice-1))]}"
        return 0
    fi

    log_error "Неверный выбор"
    return 1
}

# ── Выбор порта (интерактивный) ──────────────────────────────────────────────
select_port() {
    echo "" >&2
    echo -e "  ${BOLD}${WHITE}🔌 Выберите порт:${NC}" >&2

    # Проверяем стандартные порты
    local busy_443 busy_8443
    busy_443=$(check_port 443)
    busy_8443=$(check_port 8443)

    local label_443="443 (рекомендуется)"
    local label_8443="8443"
    [ -n "$busy_443" ] && label_443="443 ⚠️  занят"
    [ -n "$busy_8443" ] && label_8443="8443 ⚠️  занят"

    echo -e "  ${CYAN}1)${NC} $label_443" >&2
    echo -e "  ${CYAN}2)${NC} $label_8443" >&2
    echo -e "  ${CYAN}3)${NC} Свой порт" >&2

    if [ -n "$busy_443" ]; then
        echo -e "  ${DIM}  ⚠ Порт 443 занят: $(echo "$busy_443" | head -c 60)${NC}" >&2
    fi

    echo -ne "  ${WHITE}Выбор:${NC} " >&2
    read -r choice

    case "$choice" in
        1) echo "443" ;;
        2) echo "8443" ;;
        3)
            echo -ne "  Введите порт (1-65535): " >&2
            read -r custom_port
            if [[ "$custom_port" =~ ^[0-9]+$ ]] && [ "$custom_port" -ge 1 ] && [ "$custom_port" -le 65535 ]; then
                echo "$custom_port"
            else
                log_error "Неверный порт"
                return 1
            fi
            ;;
        *) echo "443" ;;
    esac
}

# ── Генерация ссылки tg://proxy ──────────────────────────────────────────────
generate_proxy_link() {
    local server="${1:-$(get_server_ip)}"
    local port="${2:-443}"
    local secret="$3"
    local mask_host="${4:-}"

    # Если указан mask_host (fake-TLS), формируем ee-секрет
    if [ -n "$mask_host" ]; then
        local domain_hex
        domain_hex=$(printf '%s' "$mask_host" | xxd -p | tr -d '\n')
        secret="ee${secret}${domain_hex}"
    fi

    echo "tg://proxy?server=${server}&port=${port}&secret=${secret}"
}

_telemt_public_port() {
    local cfg="${1:-${TELEMT_CONFIG:-/etc/telemt/config.toml}}" p=""
    if type _gt_public_proxy_port >/dev/null 2>&1 && [ "$cfg" = "${TELEMT_CONFIG:-/etc/telemt/config.toml}" ]; then
        p=$(_gt_public_proxy_port 2>/dev/null || echo "")
        [[ "$p" =~ ^[0-9]+$ ]] && { printf '%s\n' "$p"; return 0; }
    fi
    local s443_cfg=""
    type _shared443_cfg_path >/dev/null 2>&1 && s443_cfg=$(_shared443_cfg_path 2>/dev/null || echo "")
    if { type shared443_is_active >/dev/null 2>&1 && shared443_is_active; } \
       || [ -n "$s443_cfg" -a -f "$s443_cfg" ]; then
        if [ -n "$s443_cfg" ] && [ -f "$s443_cfg" ] && command -v jq >/dev/null 2>&1; then
            p=$(jq -r '.public_port // empty' "$s443_cfg" 2>/dev/null || echo "")
        fi
        if ! [[ "$p" =~ ^[0-9]+$ ]] && [ -f "$cfg" ]; then
            p=$(awk '/^\[general\.links\]/{s=1;next} /^\[/{s=0} s && /^[[:space:]]*public_port[[:space:]]*=/{sub(/^[^=]*=[[:space:]]*/,""); sub(/#.*/,""); gsub(/[^0-9]/,""); print; exit}' "$cfg" 2>/dev/null || echo "")
        fi
        [[ "$p" =~ ^[0-9]+$ ]] || p="${SHARED443_PUBLIC_PORT:-443}"
        printf '%s\n' "$p"
        return 0
    fi
    p=$(config_get port 2>/dev/null || echo "")
    [[ "$p" =~ ^[0-9]+$ ]] || p=$(get_config_value port "$cfg" 2>/dev/null || echo "")
    [[ "$p" =~ ^[0-9]+$ ]] || p=443
    printf '%s\n' "$p"
}

# ── Вывод информации о прокси ────────────────────────────────────────────────
show_proxy_info() {
    local config="${1:-$TELEMT_CONFIG}"
    local secret port mask_host ip link status

    secret=$(get_config_value secret "$config")
    port=$(_telemt_public_port "$config")
    mask_host=$(get_config_value mask_host "$config")
    ip=$(get_server_ip)
    status=$(telemt_status)

    local mode domain
    mode=$(config_get mode 2>/dev/null || echo "lite")
    domain=$(config_get domain 2>/dev/null || echo "")

    # Генерация ссылки: оба режима используют ee-секрет с mask_host
    if [ "$mode" = "pro" ] && [ -n "$domain" ]; then
        link=$(generate_proxy_link "$domain" "$port" "$secret" "$domain")
    else
        link=$(generate_proxy_link "$ip" "$port" "$secret" "$mask_host")
    fi

    local status_icon status_text
    case "$status" in
        running) status_icon="✅"; status_text="Работает" ;;
        stopped) status_icon="⏸️";  status_text="Остановлен" ;;
        *)       status_icon="❌"; status_text="Не установлен" ;;
    esac

    echo ""
    echo -e "  ${BOLD}${WHITE}${status_icon} Статус прокси: ${status_text}${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..50})${NC}"
    echo -e "  ${WHITE}Ядро:${NC}       telemt (Rust)"
    if [ "$mode" = "pro" ] && [ -n "$domain" ]; then
        echo -e "  ${WHITE}Домен:${NC}      ${CYAN}${domain}${NC}"
    else
        echo -e "  ${WHITE}IP:${NC}         ${CYAN}${ip}${NC}"
    fi
    echo -e "  ${WHITE}Порт:${NC}       ${CYAN}${port}${NC}"
    echo -e "  ${WHITE}Режим:${NC}      ${CYAN}${mode}${NC}"
    echo -e "  ${WHITE}Маскировка:${NC} ${CYAN}${mask_host}${NC}"
    echo -e "  ${WHITE}Secret:${NC}     ${CYAN}${secret:0:16}...${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..50})${NC}"
    echo -e "  ${WHITE}Ссылка:${NC}"
    echo -e "  ${GREEN}${link}${NC}"
    echo ""

    # QR если доступен
    if command -v qrencode &>/dev/null; then
        qrencode -t UTF8 -m 2 "$link" 2>/dev/null
    fi
}

# ── Вывод информации о прокси (Pro-режим) ──────────────────────────────────
# В pro-режиме ссылка содержит домен (не IP) и fake-TLS секрет (ee...)
show_proxy_info_pro() {
    local domain="$1"
    local faketls_secret="$2"

    local link="tg://proxy?server=${domain}&port=443&secret=${faketls_secret}"

    echo ""
    echo -e "  ${BOLD}${WHITE}✅ Pro-прокси настроен${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"
    echo -e "  ${WHITE}Ядро:${NC}       telemt (Rust)"
    echo -e "  ${WHITE}Домен:${NC}      ${CYAN}${domain}${NC}"
    echo -e "  ${WHITE}Порт:${NC}       ${CYAN}443${NC} (внешний, telemt)"
    echo -e "  ${WHITE}Режим:${NC}      ${MAGENTA}Pro (fake-TLS)${NC}"
    echo -e "  ${WHITE}nginx:${NC}      ${CYAN}127.0.0.1:8443${NC} (внутренний)"
    echo -e "  ${WHITE}Secret:${NC}     ${CYAN}${faketls_secret:0:20}...${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"
    echo -e "  ${WHITE}Ссылка для Telegram:${NC}"
    echo -e "  ${GREEN}${link}${NC}"
    echo ""
    echo -e "  ${DIM}Провайдер видит: HTTPS-трафик к ${domain}:443${NC}"
    echo -e "  ${DIM}Telegram-клиент маскирует соединение под TLS${NC}"
    echo ""

    # QR если доступен
    if command -v qrencode &>/dev/null; then
        qrencode -t UTF8 -m 2 "$link" 2>/dev/null
    fi
    # Сюда приходит ee-форма (ee + секрет + hex домена); WEB-ссылке нужен сырой
    # 32-символьный секрет.
    local _raw="${faketls_secret#ee}"
    show_web_link "${_raw:0:32}" 1
}
