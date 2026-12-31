#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# Тест обнаружения сертификатов на фикстурах.
#
# Работает без root, без сети и без Ubuntu: строит своё дерево
# /etc/letsencrypt, поднимает мини-CA и выпускает настоящие сертификаты.
# lib/certs.sh намеренно не использует ассоциативные массивы, поэтому тест
# идёт и на bash 3.2 (штатный в macOS), и на bash 5.
#
# Почему это важно проверять именно так: первый экран мастера — выбор
# сертификата. Если обнаружение молча ничего не находит или помечает годный
# сертификат негодным, оператор упирается в тупик на первом же шаге.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PASS=0; FAIL=0
G='\033[0;32m'; R='\033[0;31m'; D='\033[2m'; B='\033[1m'; N='\033[0m'

ok()   { PASS=$((PASS+1)); printf "  ${G}✓${N} %s\n" "$1"; }
bad()  { FAIL=$((FAIL+1)); printf "  ${R}✗${N} %s\n" "$1"; [ $# -gt 1 ] && printf "      ${D}%s${N}\n" "$2"; }
is()   { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "ждал [$3], получил [$2]"; fi; }
head_() { printf "\n${B}── %s${N}\n" "$1"; }

command -v openssl >/dev/null 2>&1 || { echo "нужен openssl"; exit 1; }

FIX=$(mktemp -d "${TMPDIR:-/tmp}/godns-certtest.XXXXXX") || exit 1
trap 'rm -rf "$FIX"' EXIT

LE="$FIX/etc/letsencrypt"
CA="$FIX/ca"
mkdir -p "$LE/live" "$CA" "$FIX/opt/govless" "$FIX/opt/gotelegram" "$FIX/root/cert/ip" "$FIX/etc"

# ── мини-CA: без него любой выпущенный серт самоподписан, и путь
#    «годен=yes» в тесте недостижим — то есть тест ничего не доказывает.
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -keyout "$CA/ca.key" -out "$CA/ca.crt" -subj "/CN=goDNS Fixture CA" >/dev/null 2>&1

issue() {  # issue <домен> <дней> [san]
    local d="$1" days="$2" san="${3:-DNS:$1}" dir="$LE/live/$1"
    mkdir -p "$dir"
    openssl req -newkey rsa:2048 -nodes -keyout "$dir/privkey.pem" \
        -out "$CA/$d.csr" -subj "/CN=$d" >/dev/null 2>&1
    openssl x509 -req -in "$CA/$d.csr" -CA "$CA/ca.crt" -CAkey "$CA/ca.key" \
        -CAcreateserial -days "$days" -out "$CA/$d.leaf" \
        -extfile <(printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\n' "$san") >/dev/null 2>&1
    cat "$CA/$d.leaf" "$CA/ca.crt" > "$dir/fullchain.pem"
}

selfsign() {  # selfsign <домен> <дней> [san]
    local d="$1" days="$2" san="${3:-DNS:$1}" dir="$LE/live/$1"
    mkdir -p "$dir"
    openssl req -x509 -newkey rsa:2048 -nodes -days "$days" \
        -keyout "$dir/privkey.pem" -out "$dir/fullchain.pem" \
        -subj "/CN=$d" -addext "subjectAltName=$san" >/dev/null 2>&1
}

issue    vpn.example.com   60
issue    tg.example.com    45
issue    wild.example.com  50 "DNS:*.wild.example.com"
selfsign self.example.com  30
issue    soon.example.com   1

# CA-подписанный сертификат с ЧУЖИМ ключом: самый коварный случай —
# выглядит годным, но dnsdist на нём не поднимется.
mkdir -p "$LE/live/mismatch.example.com"
cp "$LE/live/vpn.example.com/fullchain.pem" "$LE/live/mismatch.example.com/fullchain.pem"
cp "$LE/live/tg.example.com/privkey.pem"    "$LE/live/mismatch.example.com/privkey.pem"

# IP-сертификат goVLESS: SAN = IP, для клиента по имени бесполезен.
openssl req -x509 -newkey rsa:2048 -nodes -days 6 \
    -keyout "$FIX/root/cert/ip/203.0.113.9.key" -out "$FIX/root/cert/ip/203.0.113.9.crt" \
    -subj "/CN=goVLESS-panel" -addext "subjectAltName=IP:203.0.113.9" >/dev/null 2>&1

printf '{"domain":"vpn.example.com","mode":"pro","language":"ru"}\n' > "$FIX/opt/govless/config.json"
printf '{"domain":"","mode":"lite","mask_host":"google.com"}\n'      > "$FIX/opt/gotelegram/config.json"
printf '[censorship]\ntls_domain = "tg.example.com"\n[server]\nport = 443\n' > "$FIX/etc/telemt.toml"

export LE_ROOT="$LE"
export GODNS_DIR="$FIX/opt/godns"
export GODNS_ETC="$FIX/etc/godns"
export GODNS_CONFIG="$FIX/opt/godns/config.json"
export GODNS_STATS_DIR="$FIX/var/lib/godns"
export GODNS_FILTERS_VAR="$FIX/var/lib/godns/filters"
export DNSDIST_ETC="$FIX/etc/dnsdist"
export DNSDIST_CONF="$FIX/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="$FIX/etc/systemd/system/dnsdist.service.d"
export DNSDIST_DROPIN="$DNSDIST_DROPIN_DIR/10-godns.conf"
export GOVLESS_CONFIG_PATH="$FIX/opt/govless/config.json"
export GOTELEGRAM_CONFIG_PATH="$FIX/opt/gotelegram/config.json"
export GOAMNEZIA_CONFIG_PATH="$FIX/opt/goamnezia/config.json"
export GODNS_KASKAD_TLS_DIR="$FIX/absent_k3_tls"
export GODNS_GOAMNEZIA_TLS_DIR="$FIX/absent_ga_tls"
export TELEMT_CONFIG_PATH="$FIX/etc/telemt.toml"
export GOVLESS_IP_CERT_DIR="$FIX/root/cert/ip"
export XUI_DB_PATH="$FIX/absent.db"

# Stub system-mutating commands BEFORE sourcing libraries.
SYS_CALLS="$FIX/sys.calls"
: > "$SYS_CALLS"
systemctl() { printf 'systemctl %s\n' "$*" >> "$SYS_CALLS"; return 0; }
useradd()   { printf 'useradd %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
userdel()   { printf 'userdel %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
ufw()       { printf 'ufw %s\n'       "$*" >> "$SYS_CALLS"; return 0; }
certbot()   { printf 'certbot %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
crontab()   { printf 'crontab %s\n'   "$*" >> "$SYS_CALLS"; return 0; }

# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/common.sh"
# lib/i18n.sh здесь НЕ подключаем: его bash-4 guard делает exit 1, а внутри
# `source` это убивает всю оболочку, а не только загрузку. Ставим заглушки.
t()  { printf '%s' "$1"; }
tf() { local k="$1"; shift; printf '%s(%s)' "$k" "$*"; }
# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/certs.sh"
# shellcheck source=/dev/null
. "$SCRIPT_DIR/lib/certs_issue.sh"

printf "\n${B}goDNS — обнаружение сертификатов${N} ${D}(bash %s)${N}\n" "${BASH_VERSION%%(*}"

head_ "certs_days_left"
d=$(certs_days_left "$LE/live/vpn.example.com/fullchain.pem")
if [ "$d" -ge 58 ] 2>/dev/null && [ "$d" -le 60 ]; then ok "60-дневный → $d"; else bad "60-дневный" "получил [$d]"; fi
d=$(certs_days_left "$LE/live/soon.example.com/fullchain.pem")
if [ "$d" -le 1 ] 2>/dev/null; then ok "истекающий → $d"; else bad "истекающий" "получил [$d]"; fi
is "нечитаемый файл → ?" "$(certs_days_left "$FIX/nope.pem")" "?"

head_ "certs_san_list"
is "обычный SAN"   "$(certs_san_list "$LE/live/vpn.example.com/fullchain.pem")" "DNS:vpn.example.com"
is "wildcard SAN"  "$(certs_san_list "$LE/live/wild.example.com/fullchain.pem")" "DNS:*.wild.example.com"
is "IP SAN"        "$(certs_san_list "$FIX/root/cert/ip/203.0.113.9.crt")" "IP:203.0.113.9"

head_ "certs_covers_name"
C="$LE/live/vpn.example.com/fullchain.pem"
if certs_covers_name "$C" "vpn.example.com";   then ok "своё имя"; else bad "своё имя"; fi
if certs_covers_name "$C" "VPN.Example.COM";   then ok "регистр не важен"; else bad "регистр не важен"; fi
if certs_covers_name "$C" "other.example.com"; then bad "чужое имя приняло"; else ok "чужое имя отклонено"; fi
W="$LE/live/wild.example.com/fullchain.pem"
if certs_covers_name "$W" "dns.wild.example.com";   then ok "wildcard: одна метка"; else bad "wildcard: одна метка"; fi
if certs_covers_name "$W" "wild.example.com";       then bad "wildcard принял голый домен"; else ok "wildcard: голый домен отклонён"; fi
if certs_covers_name "$W" "a.b.wild.example.com";   then bad "wildcard принял две метки"; else ok "wildcard: две метки отклонены"; fi

head_ "certs_validate"
if certs_validate "$C" "$LE/live/vpn.example.com/privkey.pem"; then ok "пара cert+key принята"; else bad "пара cert+key принята"; fi
if certs_validate "$LE/live/mismatch.example.com/fullchain.pem" "$LE/live/mismatch.example.com/privkey.pem"; then
    bad "ЧУЖОЙ ключ принят"; else ok "чужой ключ отклонён"; fi
if certs_validate "$FIX/nope.pem" "$FIX/nope.key"; then bad "несуществующий принят"; else ok "несуществующий отклонён"; fi

head_ "certs_discover"
certs_discover >/dev/null 2>&1
n="${#CERT_CANDIDATES[@]}"
if [ "$n" -ge 6 ]; then ok "найдено записей: $n"; else bad "найдено записей" "получил $n, ждал ≥6"; fi

find_rec() {  # find_rec <подстрока источника> <номер поля>
    local want="$1" fld="$2" rec src
    for rec in "${CERT_CANDIDATES[@]}"; do
        src=$(printf '%s' "$rec" | cut -f4)
        case "$src" in *"$want"*) printf '%s' "$(printf '%s' "$rec" | cut -f"$fld")"; return 0 ;; esac
    done
    printf ''
}

is "goVLESS pro: домен"        "$(find_rec certs_src_govless 1)" "vpn.example.com"
is "goVLESS pro: годен"        "$(find_rec certs_src_govless 7)" "yes"
is "чужой ключ: не годен"      "$(find_rec mismatch 7)" "no"
is "чужой ключ: причина"       "$(find_rec mismatch 8)" "certs_why_key_mismatch"
is "самоподписанный: не годен" "$(find_rec self.example.com 7)" "no"
is "самоподписанный: причина"  "$(find_rec self.example.com 8)" "certs_why_self_signed"
is "IP-серт: не годен"         "$(find_rec certs_src_acme_ip 7)" "no"

# goTelegram в Lite сертификата не имеет, а mask_host — ЧУЖОЙ домен
# (google.com). Принять его за свой означало бы предложить оператору
# выпустить сертификат на чужое имя.
gt="$(find_rec certs_src_gotelegram 1)"
is "goTelegram Lite не даёт сертификата" "$gt" ""
gm=0
for rec in "${CERT_CANDIDATES[@]}"; do
    case "$(printf '%s' "$rec" | cut -f1)" in google.com) gm=1 ;; esac
done
is "mask_host не принят за свой домен" "$gm" "0"

# Каждая запись — ровно 8 полей, иначе cut в godns.sh молча съедет.
badf=0
for rec in "${CERT_CANDIDATES[@]}"; do
    f=$(printf '%s' "$rec" | awk -F'\t' '{print NF}')
    [ "$f" = "8" ] || badf=$((badf+1))
done
is "у всех записей по 8 полей" "$badf" "0"

head_ "инвариант: чужое не трогаем"
before=$(find "$LE" -type f -newer "$CA/ca.crt" 2>/dev/null | wc -l | tr -d ' ')
certs_discover >/dev/null 2>&1
after=$(find "$LE" -type f -newer "$CA/ca.crt" 2>/dev/null | wc -l | tr -d ' ')
is "обнаружение ничего не пишет в letsencrypt" "$after" "$before"
# Комментарии не в счёт: в certs.sh намеренно оставлено объяснение, почему
# этой команды там нет, и оно содержит саму команду. Ищем в КОДЕ.
if grep -vE '^[[:space:]]*#' "$SCRIPT_DIR/lib/certs.sh" \
     | grep -qE 'install-cert|--reloadcmd|--key-file|--fullchain-file'; then
    bad "в certs.sh есть запись в конфиг acme.sh"
else
    ok "в certs.sh нет ни одной записи в конфиг acme.sh"
fi

head_ "certs_issue.sh — Bind IP в ACME HTTP-01 и выборе испытания"
export GODNS_ACME_WEBROOT="$FIX/var/lib/godns/acme"
export GODNS_NGINX_CONF_D="$FIX/etc/nginx/conf.d"
export GODNS_NGINX_ACME_CONF="$GODNS_NGINX_CONF_D/godns-acme.conf"
export LE_PRE_HOOK_DIR="$FIX/etc/letsencrypt/renewal-hooks/pre"
export LE_POST_HOOK_DIR="$FIX/etc/letsencrypt/renewal-hooks/post"
export LE_PRE_HOOK_FILE="$LE_PRE_HOOK_DIR/50-godns-fw.sh"
export LE_POST_HOOK_FILE="$LE_POST_HOOK_DIR/50-godns-fw.sh"
export GODNS_ACME_UFW_STATE="$FIX/run/godns-acme-ufw.state"
mkdir -p "$FIX/run"

is "certs_suggest_domain от соседа goVLESS" "$(certs_suggest_domain)" "dns.vpn.example.com"
mkdir -p "$FIX/opt/goamnezia"
printf '{"domain":"awg.example.com"}\n' > "$GOAMNEZIA_CONFIG_PATH"
is "certs_suggest_domain от соседа goAmnezia" \
   "$(GOVLESS_CONFIG_PATH="$FIX/nope.json" GOTELEGRAM_CONFIG_PATH="$FIX/nope.json" certs_suggest_domain)" \
   "dns.awg.example.com"

# Multi-IP :80 challenge selection: nginx holds 203.0.113.10:80, 203.0.113.20 is free.
SS_P80_IP1='tcp LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=901,fd=6))'
SS_P80_WILD='tcp LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=901,fd=6))'

config_set bind_ip "203.0.113.20"
is "godns_effective_server_ip берёт concrete IPv4 bind_ip" "$(godns_effective_server_ip)" "203.0.113.20"

GODNS_IPMAP_SS_OUT="$SS_P80_IP1" certs_pick_challenge "dns.vpn.example.com" >/dev/null 2>&1
is "IP2 свободен от чужого IP1:80 → standalone" "$ISSUE_METHOD" "standalone"

ISSUE_METHOD="standalone"
_certs_certbot_args "dns.vpn.example.com" "admin@example.com"
_cb_joined=" ${CERTBOT_ARGS[*]} "
case "$_cb_joined" in
    *" --standalone --http-01-address 203.0.113.20 -m admin@example.com "*)
        ok "standalone + bind_ip передаёт --http-01-address 203.0.113.20" ;;
    *)
        bad "standalone + bind_ip аргументы certbot" "получил [${_cb_joined}]" ;;
esac

ISSUE_METHOD="webroot"; ISSUE_WEBROOT="$FIX/webroot"
_certs_certbot_args "dns.vpn.example.com" ""
_cb_web=" ${CERTBOT_ARGS[*]} "
case "$_cb_web" in
    *"--http-01-address"*) bad "webroot не должен передавать --http-01-address" "получил [${_cb_web}]" ;;
    *" --webroot -w ${FIX}/webroot --register-unsafely-without-email "*)
        ok "webroot собирает --webroot без --http-01-address" ;;
    *) bad "webroot аргументы certbot" "получил [${_cb_web}]" ;;
esac

config_set bind_ip ""
ISSUE_METHOD="standalone"
_certs_certbot_args "dns.vpn.example.com" ""
case " ${CERTBOT_ARGS[*]} " in
    *"--http-01-address"*) bad "без bind_ip не передаёт --http-01-address" "получил [${CERTBOT_ARGS[*]}]" ;;
    *" --standalone "*)    ok "без bind_ip передаёт чистый --standalone" ;;
    *)                     bad "без bind_ip аргументы certbot" "получил [${CERTBOT_ARGS[*]}]" ;;
esac

# When wildcard 0.0.0.0:80 is held by nginx (and no webroot probes succeed, stdin closed -> decline stop),
# certs_pick_challenge detects nginx as owner on IP2 rather than falsely choosing standalone!
config_set bind_ip "203.0.113.20"
certs_nginx_roots() { return 0; }
certs_probe_webroot() { return 1; }
_ch_rc=0
GODNS_NGINX_ACME_CONF="$FIX/readonly_blocked/godns-acme.conf" \
    GODNS_IPMAP_SS_OUT="$SS_P80_WILD" certs_pick_challenge "dns.vpn.example.com" </dev/null >/dev/null 2>&1 || _ch_rc=$?
is "wildcard 0.0.0.0:80 блокирует standalone и на IP2" "$_ch_rc" "1"
is "владелец :80 на IP2 определён (nginx)" "$ISSUE_PORT80_OWNER" "nginx (pid=901)"
config_set bind_ip ""

head_ "certs.sh & certs_issue.sh — goAmnezia/goKaskad источники, DNS A/AAAA, additive nginx ACME & UFW :80 хуки"
# 1) goAmnezia & goKaskad cert attribution
export GOKASKAD_STATE_PATH="$FIX/etc/kaskad/state.json"
mkdir -p "$FIX/etc/kaskad" "$LE_ROOT/live/awg.example.com" "$LE_ROOT/live/kaskad.example.com"
cp -f "$LE_ROOT/live/vpn.example.com/fullchain.pem" "$LE_ROOT/live/awg.example.com/fullchain.pem"
cp -f "$LE_ROOT/live/vpn.example.com/privkey.pem"   "$LE_ROOT/live/awg.example.com/privkey.pem"
cp -f "$LE_ROOT/live/vpn.example.com/fullchain.pem" "$LE_ROOT/live/kaskad.example.com/fullchain.pem"
cp -f "$LE_ROOT/live/vpn.example.com/privkey.pem"   "$LE_ROOT/live/kaskad.example.com/privkey.pem"
printf '{"site":{"domain":"awg.example.com","cert":"letsencrypt"}}\n' > "$GOAMNEZIA_CONFIG_PATH"
printf '{"site":{"domain":"kaskad.example.com","mode":"pro"}}\n' > "$GOKASKAD_STATE_PATH"
certs_discover >/dev/null 2>&1
if printf '%s\n' "${CERT_CANDIDATES[@]}" | grep -q 'certs_src_goamnezia|awg.example.com' \
   && printf '%s\n' "${CERT_CANDIDATES[@]}" | grep -q 'certs_src_gokaskad|kaskad.example.com'; then
    ok "certs_discover атрибутирует сертификаты goAmnezia pro и goKaskad pro"
else
    bad "certs_discover не нашёл метки goAmnezia/goKaskad" "$(printf '%s\n' "${CERT_CANDIDATES[@]}")"
fi
is "_certs_render_label для goAmnezia без сырого ключа" \
   "$(_certs_render_label 'certs_src_goamnezia|awg.example.com')" "goAmnezia pro (awg.example.com)"
is "_certs_render_label для goKaskad без сырого ключа" \
   "$(_certs_render_label 'certs_src_gokaskad|kaskad.example.com')" "goKaskad pro (kaskad.example.com)"

# 2) certs_dns_points_here: secondary local IP2 accepted when bind_ip="", and unbound AAAA rejected when bind_ip=IP2
ADDR_DUAL_FX=$(printf '%s\n' \
    '2: eth0 inet 203.0.113.10/24 scope global eth0' \
    '2: eth0 inet 203.0.113.20/24 scope global secondary eth0' \
    '2: eth0 inet6 2001:db8::20/64 scope global')
(
    config_set bind_ip ""
    config_set bind_ip6 ""
    dig() {
        case " $* " in
            *" A "*)    printf '203.0.113.20\n' ;;
            *" AAAA "*) printf '' ;;
        esac
    }
    GODNS_IPMAP_ADDR_OUT="$ADDR_DUAL_FX" certs_dns_points_here "dns.example.com" "203.0.113.10"
) && ok "certs_dns_points_here принимает вторичный локальный IP2 при bind_ip=''" \
  || bad "certs_dns_points_here отверг вторичный локальный IP2 при bind_ip=''"

(
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 ""
    dig() {
        case " $* " in
            *" A "*)    printf '203.0.113.20\n' ;;
            *" AAAA "*) printf '2001:db8::20\n' ;;
        esac
    }
    GODNS_IPMAP_SS_OUT="" GODNS_IPMAP_ADDR_OUT="$ADDR_DUAL_FX" \
        certs_dns_points_here "dns.example.com" "203.0.113.20"
) && bad "certs_dns_points_here пропустил непривязанный AAAA при IPv4-only standalone" \
  || ok "certs_dns_points_here отвергает непривязанный AAAA при IPv4-only standalone"

# 3) Additive /etc/nginx/conf.d/godns-acme.conf when nginx holds :80 and existing webroots fail
(
    config_set bind_ip "203.0.113.20"
    nginx() { return 0; }
    systemctl() { return 0; }
    certs_nginx_roots() { return 0; }
    certs_probe_webroot() { [ "$2" = "$GODNS_ACME_WEBROOT" ]; }
    GODNS_IPMAP_SS_OUT="$SS_P80_WILD" certs_pick_challenge "dns.vpn.example.com" >/dev/null 2>&1 || exit 1
    [ "$ISSUE_METHOD" = "webroot" ] && [ "$ISSUE_WEBROOT" = "$GODNS_ACME_WEBROOT" ] && [ -f "$GODNS_NGINX_ACME_CONF" ]
) && ok "additive godns-acme.conf включает webroot без остановки чужого nginx" \
  || bad "additive godns-acme.conf не переключил испытание в webroot"

# 4) UFW :80 temporary open + 50-godns-fw.sh pre/post hooks using godns-acme-ufw.state
UFW_CERT_LOG="$FIX/ufw_cert.log"
UFW_CERT_CONF="$FIX/ufw_cert.conf"
printf 'ENABLED=yes\n' > "$UFW_CERT_CONF"
: > "$UFW_CERT_LOG"
(
    config_set bind_ip "203.0.113.20"
    ISSUE_METHOD="standalone"
    ufw() {
        if [ "${1:-}" = "status" ]; then
            printf 'Status: active\nTo Action From\n-- ------ ----\n22/tcp ALLOW Anywhere\n'
            return 0
        fi
        printf 'ufw %s\n' "$*" >> "$UFW_CERT_LOG"
        return 0
    }
    GODNS_UFW_CONF="$UFW_CERT_CONF" _certs_with_port80_free true
    GODNS_UFW_CONF="$UFW_CERT_CONF" _certs_install_ufw_renewal_hooks "awg.example.com"
)
if grep -q '^ufw allow to 203.0.113.20 port 80 proto tcp comment goDNS ACME$' "$UFW_CERT_LOG" \
   && grep -q '^ufw delete allow to 203.0.113.20 port 80 proto tcp$' "$UFW_CERT_LOG" \
   && [ -x "$LE_PRE_HOOK_FILE" ] && [ -x "$LE_POST_HOOK_FILE" ]; then
    ok "standalone за активным UFW временно открывает/закрывает IP2:80 и ставит pre/post 50-godns-fw.sh"
else
    bad "UFW :80 standalone/hooks" "$(cat "$UFW_CERT_LOG")"
fi
certs_remove_renewal_hook >/dev/null 2>&1 || true
if [ ! -e "$LE_PRE_HOOK_FILE" ] && [ ! -e "$LE_POST_HOOK_FILE" ] && [ ! -e "$GODNS_NGINX_ACME_CONF" ]; then
    ok "certs_remove_renewal_hook убирает 50-godns-fw.sh и godns-acme.conf"
else
    bad "certs_remove_renewal_hook оставил аддитивные файлы"
fi

# 5) R2-02 & R2-07: LC_ALL=C under LANG=ru_RU.UTF-8 + IPv6 (v6) in 50-godns-fw.sh + valid_domain guard in _certs_setup_nginx_acme_dropin
UFW_RU_BIN="$FIX/bin_ru"
UFW_RU_LOG="$FIX/ufw_ru.log"
mkdir -p "$UFW_RU_BIN"
: > "$UFW_RU_LOG"
cat > "$UFW_RU_BIN/ufw" <<'EOF'
#!/bin/sh
if [ "${1:-}" = "status" ]; then
    if [ "${LC_ALL:-}" = "C" ] || [ "${LC_ALL:-}" = "POSIX" ]; then
        printf '%s\n' "${MOCK_UFW_EN:-Status: active
To                         Action      From
--                         ------      ----
80/tcp                     ALLOW       Anywhere}"
    else
        printf 'Состояние: активен\nКуда                       Действие    Откуда\n----                       --------    ------\n80/tcp                     РАЗРЕШЕНО   Везде\n'
    fi
    exit 0
fi
printf 'ufw %s\n' "$*" >> "$UFW_RU_LOG_PATH"
exit 0
EOF
chmod +x "$UFW_RU_BIN/ufw"
rm -f "$GODNS_ACME_UFW_STATE"
(
    export PATH="$UFW_RU_BIN:$PATH"
    export UFW_RU_LOG_PATH="$UFW_RU_LOG"
    export LANG="ru_RU.UTF-8"
    unset LC_ALL
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 ""
    ISSUE_METHOD="standalone"
    GODNS_UFW_CONF="$UFW_CERT_CONF" _certs_with_port80_free true
    GODNS_UFW_CONF="$UFW_CERT_CONF" _certs_install_ufw_renewal_hooks "awg.example.com"
    sh "$LE_PRE_HOOK_FILE"
    sh "$LE_POST_HOOK_FILE"
)
if [ ! -s "$UFW_RU_LOG" ] && [ ! -e "$GODNS_ACME_UFW_STATE" ]; then
    ok "R2-02: LANG=ru_RU.UTF-8 не затирает существующее правило UFW 80/tcp (LC_ALL=C)"
else
    bad "R2-02: UFW вызвал лишние команды на ru_RU.UTF-8" "$(cat "$UFW_RU_LOG")"
fi

: > "$UFW_RU_LOG"
rm -f "$GODNS_ACME_UFW_STATE"
(
    export PATH="$UFW_RU_BIN:$PATH"
    export UFW_RU_LOG_PATH="$UFW_RU_LOG"
    export MOCK_UFW_EN="Status: active
To                         Action      From
--                         ------      ----
80/tcp                     ALLOW       Anywhere"
    config_set bind_ip "none"
    config_set bind_ip6 "2001:db8::20"
    GODNS_UFW_CONF="$UFW_CERT_CONF" _certs_install_ufw_renewal_hooks "awg.example.com"
    sh "$LE_PRE_HOOK_FILE"
    sh "$LE_POST_HOOK_FILE"
)
if grep -q '^ufw allow to 2001:db8::20 port 80 proto tcp comment goDNS ACME$' "$UFW_RU_LOG" \
   && grep -q '^ufw delete allow to 2001:db8::20 port 80 proto tcp$' "$UFW_RU_LOG"; then
    ok "R2-02: IPv4-only 80/tcp не блокирует открытие IPv6 [2001:db8::20]:80 в 50-godns-fw.sh"
else
    bad "R2-02: IPv6 50-godns-fw.sh не открыл 2001:db8::20:80" "$(cat "$UFW_RU_LOG")"
fi
certs_remove_renewal_hook >/dev/null 2>&1 || true
config_set bind_ip ""
config_set bind_ip6 ""

if _certs_setup_nginx_acme_dropin 'bad.example.com; return 200;' 2>/dev/null; then
    bad "R2-07: _certs_setup_nginx_acme_dropin пропустил инъекцию в server_name"
else
    ok "R2-07: _certs_setup_nginx_acme_dropin отвергает невалидный домен"
fi

head_ "Wave 2: renewal cleanup, dual-stack ACME, domain.sh literal cache & ipmap.py self/IPv6 DNAT"
# 1) certs_setup_renewal_reaction cleans stale alternate reaction artifacts
export SYSTEMD_UNIT_DIR="$FIX/etc/systemd/system"
export LE_HOOK_DIR="$FIX/etc/letsencrypt/renewal-hooks/deploy"
export LE_HOOK_FILE="$LE_HOOK_DIR/50-godns.sh"
mkdir -p "$SYSTEMD_UNIT_DIR" "$LE_HOOK_DIR"
certs_setup_renewal_reaction "custom.example.com" "$FIX/custom/cert.pem" >/dev/null 2>&1 || true
if [ -f "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.path" ] && [ ! -e "$LE_HOOK_FILE" ]; then
    ok "certs_setup_renewal_reaction installs .path unit for non-LE cert"
else
    bad "certs_setup_renewal_reaction non-LE path unit"
fi
certs_setup_renewal_reaction "vpn.example.com" "$LE_ROOT/live/vpn.example.com/fullchain.pem" >/dev/null 2>&1 || true
if [ -x "$LE_HOOK_FILE" ] && [ ! -e "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.path" ] && [ ! -e "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.service" ]; then
    ok "switching to LE cert removes stale .path/.service units"
else
    bad "stale .path/.service left behind after switching to LE cert"
fi
certs_setup_renewal_reaction "custom.example.com" "$FIX/custom/cert.pem" >/dev/null 2>&1 || true
if [ -f "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.path" ] && [ ! -e "$LE_HOOK_FILE" ]; then
    ok "switching back to non-LE cert removes stale 50-godns.sh deploy hook"
else
    bad "stale 50-godns.sh left behind after switching to non-LE cert"
fi
certs_remove_renewal_hook >/dev/null 2>&1 || true

# 2) Dual-stack concrete bind_ip + bind_ip6 with AAAA omits IPv4-only --http-01-address when :80 is free
(
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 "2001:db8::20"
    ISSUE_METHOD="standalone"
    _certs_query_dns_aaaa() { printf '2001:db8::20\n'; }
    GODNS_IPMAP_SS_OUT="" _certs_certbot_args "dual.example.com" ""
    case " ${CERTBOT_ARGS[*]} " in
        *"--http-01-address"*) exit 1 ;;
        *" --standalone "*) exit 0 ;;
        *) exit 1 ;;
    esac
) && ok "dual-stack standalone with AAAA omits IPv4-only --http-01-address when :80 is globally free" \
  || bad "dual-stack standalone with AAAA still forced IPv4-only --http-01-address"

# Dual-stack with neighbour on IPv4 IP1:80 binds IPv6 --http-01-address for AAAA
(
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 "2001:db8::20"
    ISSUE_METHOD="standalone"
    _certs_query_dns_aaaa() { printf '2001:db8::20\n'; }
    GODNS_IPMAP_SS_OUT="$SS_P80_IP1" _certs_certbot_args "dual.example.com" ""
    case " ${CERTBOT_ARGS[*]} " in
        *" --http-01-address 2001:db8::20 "*) exit 0 ;;
        *) exit 1 ;;
    esac
) && ok "dual-stack standalone with AAAA + neighbour IP1:80 binds --http-01-address IPv6" \
  || bad "dual-stack standalone with AAAA + IP1:80 failed to bind IPv6"

# 3) lib/domain.sh literal dot match (no regex wildcard) + non-numeric ts safety
. "$SCRIPT_DIR/lib/domain.sh"
export DOMAIN_CACHE="$FIX/domain-expiry.tsv"
_now_ts=$(date +%s)
printf 'axb.com\t2028-01-01\t%s\tok\n' "$_now_ts" > "$DOMAIN_CACHE"
_dom_res=$(
    _domain_refresh_bg() { :; }
    domain_expiry_cached "a.b.com"
)
is "domain.sh literal match does not confuse axb.com with a.b.com" "$_dom_res" "$(printf 'pending\t')"
printf 'badts.example\t2028-05-05\tcorrupted\tok\n' >> "$DOMAIN_CACHE"
_dom_bad=$(
    _domain_refresh_bg() { :; }
    domain_expiry_cached "badts.example"
)
is "domain.sh survives corrupted non-numeric timestamp" "$_dom_bad" "$(printf 'ok\t2028-05-05')"

# 4) ipmap.py self-port protection against neighbour port heuristics + IPv6 nft/ip6tables DNAT
_ipm_chk=$(GODNS_IPMAP_ROOT="$FIX" \
    GODNS_CONFIG="$FIX/ipm_godns.json" \
    GODNS_IPMAP_ADDR_OUT=$'2: eth0 inet 203.0.113.20/24 scope global eth0\n2: eth0 inet6 2001:db8::20/64 scope global' \
    GODNS_IPMAP_SS_OUT=$'tcp LISTEN 0 511 203.0.113.20:8443 0.0.0.0:* users:(("dnsdist",pid=555,fd=9))\ntcp LISTEN 0 511 127.0.0.1:5199 0.0.0.0:* users:(("dnsdist",pid=555,fd=10))\ntcp LISTEN 0 511 127.0.0.1:53 0.0.0.0:* users:(("dnsdist",pid=555,fd=11))' \
    GODNS_IPMAP_NFT_OUT=$'table ip6 kaskad {\n  chain pre {\n    tcp dport 443 dnat to [2001:db8::99]:443\n  }\n}\n' \
    GODNS_IPMAP_IP6T_OUT=$'-A PREROUTING -p tcp --dport 853 -j DNAT --to-destination [2001:db8::99]:853\n' \
    python3 "$SCRIPT_DIR/lib/ipmap.py" json | python3 -c '
import json, sys
d = json.load(sys.stdin)
comps = {c["id"]: c for c in d["components"]}
ips = {i["ip"]: i for i in d["ips"]}
assert "godns" in comps, "missing godns component"
gd_sum = comps["godns"]["summary"]
assert "8443" in gd_sum, "missing 8443 in summary: %s" % gd_sum
assert "127.0.0.1" not in gd_sum, "loopback leaked into summary: %s" % gd_sum
gt = comps.get("gotelegram", {})
assert all(p["process"] != "dnsdist" for p in gt.get("ports", [])), f"dnsdist hijacked by gotelegram: {gt}"
assert ips["2001:db8::20"]["ports"]["443"]["state"] == "wildcard_busy", ips["2001:db8::20"]["ports"]["443"]
assert ips["2001:db8::20"]["ports"]["853"]["state"] == "wildcard_busy", ips["2001:db8::20"]["ports"]["853"]
assert ips["203.0.113.20"]["ports"]["443"]["state"] == "free", ips["203.0.113.20"]["ports"]["443"]
print("OK")
')
is "ipmap.py shields self ports from neighbour heuristics, hides loopback in summary & detects IPv6 DNAT" "$_ipm_chk" "OK"

head_ "Wave 1 Fix #3: switching cert_mode=ip -> domain cert resets cert_mode & cert_host"
mkdir -p "$(dirname "$GODNS_CONFIG")"
printf '{"cert_mode":"ip","cert_host":"203.0.113.10","domain":""}\n' > "$GODNS_CONFIG"
certs_discover >/dev/null 2>&1 || true
_sel_idx=$(printf '1\n' | certs_select 2>/dev/null | tail -n1) || _sel_idx=""
is "certs_select returns chosen index 1" "$_sel_idx" "1"
is "certs_select resets cert_mode to domain" "$(config_get cert_mode "")" "domain"
is "certs_select clears cert_host" "$(config_get cert_host "stale")" ""

# Also verify _certs_issue_execute resets cert_mode=domain & cert_host=""
printf '{"cert_mode":"ip","cert_host":"203.0.113.10","domain":""}\n' > "$GODNS_CONFIG"
(
    ISSUE_METHOD="standalone"
    certs_install_certbot() { return 0; }
    _certs_pick_method() { ISSUE_METHOD="standalone"; return 0; }
    _certs_with_port80_free() { "$@"; }
    certbot() {
        # Create dummy cert files in LE_ROOT/live/newdom.example.com
        mkdir -p "${LE_ROOT}/live/newdom.example.com"
        cp "${LE_ROOT}/live/vpn.example.com/fullchain.pem" "${LE_ROOT}/live/newdom.example.com/fullchain.pem"
        cp "${LE_ROOT}/live/vpn.example.com/privkey.pem"   "${LE_ROOT}/live/newdom.example.com/privkey.pem"
        return 0
    }
    certs_enable_autorenew() { return 0; }
    _certs_issue_execute "newdom.example.com" "" >/dev/null 2>&1
)
is "_certs_issue_execute saves domain cert with cert_mode=domain" "$(config_get cert_mode "")" "domain"
is "_certs_issue_execute clears cert_host" "$(config_get cert_host "stale")" ""

head_ "v1.3.1: Kaskad K-3 panel/state, multi_ip_hint, K-3/goAmnezia read-only cert discovery & per-IP :80 isolation"

# 1) ipmap.py Kaskad K-3 panel/config.json + state.json + 2-IP multi_ip_hint
V131="$FIX/v131"
mkdir -p "$V131/etc/kaskad/panel" "$V131/etc/kaskad/site/tls/20261228" "$V131/opt/goamnezia/tls"
cat > "$V131/etc/kaskad/panel/config.json" <<'EOF'
{
  "public": {
    "on": true,
    "port": 44221,
    "bind": "203.0.113.10",
    "host": "panel.k3.example.com"
  }
}
EOF
cat > "$V131/etc/kaskad/state.json" <<'EOF'
{
  "gateway": {
    "bind": "203.0.113.10",
    "host": "203.0.113.10",
    "inbounds": {
      "vless": {"enabled": true, "port": 443, "bind": "203.0.113.10"}
    }
  },
  "site": {
    "domain": "k3main.example.com",
    "secondary_domain": "k3alt.example.com",
    "mode": "pro"
  },
  "forwards": [
    {"port": 443, "proto": "tcp"}
  ]
}
EOF

_v131_ipm=$(
    GODNS_IPMAP_ROOT="$V131" \
    GODNS_KASKAD_DIR="$V131/etc/kaskad" \
    GOKASKAD_STATE_PATH="" \
    GOVLESS_CONFIG_PATH="" \
    GOTELEGRAM_CONFIG_PATH="" \
    TELEMT_CONFIG_PATH="" \
    GOAMNEZIA_CONFIG_PATH="" \
    GODNS_CONFIG="$V131/no_godns_cfg.json" \
    GODNS_IPMAP_ADDR_OUT=$'2: eth0 inet 203.0.113.10/24 scope global eth0\n2: eth0 inet 203.0.113.20/24 scope global secondary eth0' \
    GODNS_IPMAP_ROUTE_OUT='1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10 uid 0' \
    GODNS_IPMAP_SS_OUT=$'tcp LISTEN 0 511 203.0.113.10:443 0.0.0.0:* users:(("nginx",pid=1001,fd=6))\ntcp LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=1001,fd=7))\ntcp LISTEN 0 511 203.0.113.10:44221 0.0.0.0:* users:(("python3",pid=1002,fd=8))' \
    python3 "$SCRIPT_DIR/lib/ipmap.py" json | python3 -c '
import json, sys
d = json.load(sys.stdin)
comps = {c["id"]: c for c in d["components"]}
ips = {i["ip"]: i for i in d["ips"]}
gk = comps["gokaskad"]
assert gk["domain"] == "k3main.example.com", gk
assert gk["secondary_domain"] == "k3alt.example.com", gk
assert gk["panel_port"] == 44221, gk
assert 44221 in gk["reserved_ports"], gk["reserved_ports"]
assert any(p["port"] == 44221 for p in gk["ports"]), gk["ports"]
assert "203.0.113.10" in gk["bound_ips"], gk["bound_ips"]
assert ips["203.0.113.10"]["verdict_443"] == "ip_busy", ips["203.0.113.10"]
assert ips["203.0.113.20"]["verdict_443"] == "free", ips["203.0.113.20"]
assert ips["203.0.113.20"]["recommended_doh_port"] == 443, ips["203.0.113.20"]
hint = d["multi_ip_hint"]
assert hint["has_multiple_public_v4"] is True, hint
assert hint["free_dedicated_ips"] == ["203.0.113.20"], hint
assert hint["primary_443_busy"] is True, hint
assert "goKaskad" in hint["primary_443_owner"], hint
assert hint["recommended_dedicated_ip"] == "203.0.113.20", hint
print("OK")
'
) || _v131_ipm="ERR:$?"
is "ipmap.py K-3 panel/state + 2-IP multi_ip_hint (IP1 busy goKaskad, IP2 free)" "$_v131_ipm" "OK"

# Also verify offline K-3 panel port (not listening in ss) still surfaces in ports & reserved_ports,
# and wildcard 0.0.0.0:443 clears free_dedicated_ips & recommended_dedicated_ip,
# and reserved ALT_DOH_PORTS (4443) is skipped by recommended_doh_port.
_v131_ipm2=$(
    GODNS_IPMAP_ROOT="$V131" \
    GODNS_KASKAD_PANEL_CONF="$V131/etc/kaskad/panel/alt_panel.json" \
    GOKASKAD_STATE_PATH="$V131/etc/kaskad/state.json" \
    GOVLESS_CONFIG_PATH="" \
    GOTELEGRAM_CONFIG_PATH="" \
    TELEMT_CONFIG_PATH="" \
    GOAMNEZIA_CONFIG_PATH="" \
    GODNS_CONFIG="$V131/no_godns_cfg.json" \
    GODNS_IPMAP_ADDR_OUT=$'2: eth0 inet 203.0.113.10/24 scope global eth0\n2: eth0 inet 203.0.113.20/24 scope global secondary eth0' \
    GODNS_IPMAP_ROUTE_OUT='1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10 uid 0' \
    GODNS_IPMAP_SS_OUT=$'tcp LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=1001,fd=6))' \
    python3 - "$SCRIPT_DIR/lib/ipmap.py" "$V131/etc/kaskad/panel/alt_panel.json" <<'PY'
import json, subprocess, sys
with open(sys.argv[2], "w", encoding="utf-8") as fh:
    json.dump({"public": {"on": True, "port": 4443, "bind": "203.0.113.10"}}, fh)
out = subprocess.check_output([sys.executable, sys.argv[1], "json"], text=True)
d = json.loads(out)
gk = {c["id"]: c for c in d["components"]}["gokaskad"]
assert 4443 in gk["reserved_ports"], gk["reserved_ports"]
assert any(p["port"] == 4443 and p["process"] == "kaskad-panel" for p in gk["ports"]), gk["ports"]
hint = d["multi_ip_hint"]
assert hint["has_multiple_public_v4"] is True and hint["primary_443_busy"] is True, hint
assert hint["free_dedicated_ips"] == [] and hint["recommended_dedicated_ip"] == "", hint
assert d["all_interfaces"]["recommended_doh_port"] == 8453, d["all_interfaces"]
print("OK")
PY
) || _v131_ipm2="ERR:$?"
is "ipmap.py surfaces offline K-3 panel port, skips reserved ALT_DOH_PORTS & handles 0.0.0.0:443" "$_v131_ipm2" "OK"

# [F5] K-3 listener attribution: state.json without explicit inbounds (only gateway.host + site.domain)
# attributes IP1 :443/:80/:41234 (python3/nginx) to goKaskad, while unrelated daemon on IP2:80 stays separate.
mkdir -p "$V131/k3_f5/panel"
cat > "$V131/k3_f5/panel/config.json" <<'EOF'
{"public": {"on": true, "port": 41234, "bind": "203.0.113.10"}}
EOF
cat > "$V131/k3_f5/state.json" <<'EOF'
{"gateway": {"host": "203.0.113.10"}, "site": {"domain": "k3only.example.com", "mode": "pro"}}
EOF
_v131_f5=$(
    GODNS_IPMAP_ROOT="$V131/f5_root" \
    GODNS_KASKAD_DIR="$V131/k3_f5" \
    GOKASKAD_STATE_PATH="" \
    GODNS_KASKAD_PANEL_CONF="" \
    GOVLESS_CONFIG_PATH="" \
    GOTELEGRAM_CONFIG_PATH="" \
    TELEMT_CONFIG_PATH="" \
    GOAMNEZIA_CONFIG_PATH="" \
    GODNS_CONFIG="$V131/no_godns_cfg.json" \
    GODNS_IPMAP_ADDR_OUT=$'2: eth0 inet 203.0.113.10/24 scope global eth0\n2: eth0 inet 203.0.113.20/24 scope global secondary eth0' \
    GODNS_IPMAP_ROUTE_OUT='1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10 uid 0' \
    GODNS_IPMAP_SS_OUT=$'tcp LISTEN 0 511 203.0.113.10:443 0.0.0.0:* users:(("python3",pid=2001,fd=6))\ntcp LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=2002,fd=7))\ntcp LISTEN 0 511 203.0.113.10:41234 0.0.0.0:* users:(("python3",pid=2003,fd=8))\ntcp LISTEN 0 511 203.0.113.20:80 0.0.0.0:* users:(("caddy",pid=2004,fd=9))' \
    python3 "$SCRIPT_DIR/lib/ipmap.py" json | python3 -c '
import json, sys
d = json.load(sys.stdin)
comps = {c["id"]: c for c in d["components"]}
ips = {i["ip"]: i for i in d["ips"]}
gk = comps["gokaskad"]
gk_port_nums = sorted({p["port"] for p in gk["ports"]})
assert gk_port_nums == [80, 443, 41234], gk["ports"]
assert all(p["ip"] == "203.0.113.10" for p in gk["ports"]), gk["ports"]
ip1 = ips["203.0.113.10"]
ip2 = ips["203.0.113.20"]
assert ip1["ports"]["443"]["component_id"] == "gokaskad" and "goKaskad" in ip1["ports"]["443"]["owner"], ip1["ports"]["443"]
assert ip1["ports"]["80"]["component_id"] == "gokaskad" and "goKaskad" in ip1["ports"]["80"]["owner"], ip1["ports"]["80"]
assert ip2["ports"]["443"]["state"] == "free", ip2["ports"]["443"]
assert ip2["ports"]["80"]["component_id"] != "gokaskad" and "goKaskad" not in ip2["ports"]["80"]["owner"], ip2["ports"]["80"]
assert "Caddy" in ip2["ports"]["80"]["owner"], ip2["ports"]["80"]
hint = d["multi_ip_hint"]
assert hint["primary_443_busy"] is True and "goKaskad" in hint["primary_443_owner"], hint
assert hint["recommended_dedicated_ip"] == "203.0.113.20", hint
print("OK")
'
) || _v131_f5="ERR:$?"
is "[F5] ipmap.py attributes K-3 IP1 :443/:80/:41234 to goKaskad without claiming unrelated IP2:80" "$_v131_f5" "OK"

# v1.3.2: 15-char Linux comm xray-linux-amd6 attribution, clean human owner labels
# (no redundant (xray-linux-amd6)/(nginx) suffix), and deduplicated dual-stack summary
mkdir -p "$V131/v132_root/opt/govless"
cat > "$V131/v132_root/opt/govless/config.json" <<'EOF'
{"domain": "vless132.example.com", "mode": "pro"}
EOF
_v132_ipm=$(
    GODNS_IPMAP_ROOT="$V131/v132_root" \
    GODNS_KASKAD_DIR="$V131/v132_root/etc/kaskad" \
    GOKASKAD_STATE_PATH="" \
    GODNS_KASKAD_PANEL_CONF="" \
    GOVLESS_CONFIG_PATH="$V131/v132_root/opt/govless/config.json" \
    XUI_DB_PATH="$V131/v132_root/absent.db" \
    GOTELEGRAM_CONFIG_PATH="" \
    TELEMT_CONFIG_PATH="" \
    GOAMNEZIA_CONFIG_PATH="" \
    GODNS_CONFIG="$V131/no_godns_cfg.json" \
    GODNS_IPMAP_ADDR_OUT=$'2: eth0 inet 203.0.113.10/24 scope global eth0\n2: eth0 inet 203.0.113.20/24 scope global secondary eth0' \
    GODNS_IPMAP_ROUTE_OUT='1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10 uid 0' \
    GODNS_IPMAP_SS_OUT=$'tcp LISTEN 0 4096 203.0.113.10:443 0.0.0.0:* users:(("xray-linux-amd6",pid=1783012,fd=7))\ntcp LISTEN 0 4096 *:46148 *:* users:(("x-ui",pid=1783001,fd=8))\ntcp LISTEN 0 4096 *:39547 *:* users:(("x-ui",pid=1783001,fd=9))\ntcp LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=1783020,fd=6))\ntcp LISTEN 0 511 [::]:80 [::]:* users:(("nginx",pid=1783020,fd=7))\ntcp LISTEN 0 128 127.0.0.1:10085 0.0.0.0:* users:(("xray-linux-amd6",pid=1783012,fd=11))\ntcp LISTEN 0 128 203.0.113.20:853 0.0.0.0:* users:(("custom-daemon",pid=9999,fd=4))' \
    python3 "$SCRIPT_DIR/lib/ipmap.py" json | python3 -c '
import json, sys
d = json.load(sys.stdin)
comps = {c["id"]: c for c in d["components"]}
ips = {i["ip"]: i for i in d["ips"]}
gv = comps["govless"]
ip1 = ips["203.0.113.10"]
ip2 = ips["203.0.113.20"]
# 1) xray-linux-amd6 attributed cleanly to govless ("goVLESS pro") without (xray-linux-amd6) suffix
assert ip1["ports"]["443"]["component_id"] == "govless", ip1["ports"]["443"]
assert ip1["ports"]["443"]["owner"] == "goVLESS pro", ip1["ports"]["443"]
assert "(" not in ip1["ports"]["443"]["owner"], ip1["ports"]["443"]
assert d["multi_ip_hint"]["primary_443_owner"] == "goVLESS pro", d["multi_ip_hint"]
assert ip1["ports"]["80"]["owner"] == "goVLESS pro", ip1["ports"]["80"]
# 2) Unattributed foreign process keeps proc (pid=...)
assert ip2["ports"]["853"]["component_id"] == "" and ip2["ports"]["853"]["owner"] == "custom-daemon (pid=9999)", ip2["ports"]["853"]
# 3) Clean deduplicated summary: single :80 (collapsed 0.0.0.0 + [::]), no loopback, no raw proc/wildcard clutter
s = gv["summary"]
assert s.count(":80") == 1, f"duplicate :80 in summary: {s}"
assert ":443" in s and ":46148" in s and ":39547" in s, f"missing ports in summary: {s}"
assert "127.0.0.1" not in s and "10085" not in s, f"loopback leaked in summary: {s}"
assert "0.0.0.0" not in s and "[::]" not in s and "x-ui" not in s and "xray" not in s, f"raw noise in summary: {s}"
print("OK")
'
) || _v132_ipm="ERR:$?"
is "v1.3.2: ipmap.py maps xray-linux-amd6 -> goVLESS pro, clean owner labels & deduplicated dual-stack summary" "$_v132_ipm" "OK"

# 2) certs.sh read-only discovery: K-3 site/tls/current + secondary_domain + goAmnezia site.crt
#    (CA-signed accepted, self-signed rejected, SHA-256 deduplicated against LE live, .path watcher)
issue_to_dir() {  # issue_to_dir <domain> <cert_file> <key_file>
    local d="$1" cfile="$2" kfile="$3"
    mkdir -p "$(dirname "$cfile")" "$(dirname "$kfile")"
    openssl req -newkey rsa:2048 -nodes -keyout "$kfile" \
        -out "$CA/${d}.csr" -subj "/CN=${d}" >/dev/null 2>&1
    openssl x509 -req -in "$CA/${d}.csr" -CA "$CA/ca.crt" -CAkey "$CA/ca.key" \
        -CAcreateserial -days 45 -out "$CA/${d}.leaf" \
        -extfile <(printf 'subjectAltName=DNS:%s\nbasicConstraints=CA:FALSE\n' "$d") >/dev/null 2>&1
    cat "$CA/${d}.leaf" "$CA/ca.crt" > "$cfile"
}

# K-3 secondary_domain in LE live
issue k3alt.example.com 45
# K-3 verified domain cert copy in symlinked site/tls/current (NOT in LE live)
issue_to_dir k3copy.example.com \
    "$V131/etc/kaskad/site/tls/20261228/fullchain.pem" \
    "$V131/etc/kaskad/site/tls/20261228/privkey.pem"
ln -sfn "$V131/etc/kaskad/site/tls/20261228" "$V131/etc/kaskad/site/tls/current"

# goAmnezia self-signed site.crt -> MUST be rejected!
openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
    -keyout "$V131/opt/goamnezia/tls/site.key" -out "$V131/opt/goamnezia/tls/site.crt" \
    -subj "/CN=selfamz.example.com" -addext "subjectAltName=DNS:selfamz.example.com" >/dev/null 2>&1

_v131_disc1=$(
    GOKASKAD_STATE_PATH="$V131/etc/kaskad/state.json" \
    GODNS_KASKAD_TLS_DIR="$V131/etc/kaskad/site/tls/current" \
    GODNS_GOAMNEZIA_TLS_DIR="$V131/opt/goamnezia/tls" \
    bash -c '
        set -euo pipefail
        . "'"$SCRIPT_DIR"'/lib/common.sh"
        t() { printf "%s" "$1"; }
        tf() { local k="$1"; shift; printf "%s(%s)" "$k" "$*"; }
        . "'"$SCRIPT_DIR"'/lib/certs.sh"
        certs_discover >/dev/null 2>&1
        printf "%s\n" "${CERT_CANDIDATES[@]}"
    '
) || _v131_disc1=""

if printf '%s\n' "$_v131_disc1" | grep -q "k3alt.example.com.*certs_src_gokaskad|k3alt.example.com.*yes" \
   && printf '%s\n' "$_v131_disc1" | grep -q "k3copy.example.com.*site/tls/current/fullchain.pem.*certs_src_gokaskad|k3copy.example.com.*yes" \
   && ! printf '%s\n' "$_v131_disc1" | grep -q "selfamz.example.com"; then
    ok "certs_discover finds K-3 secondary_domain + site/tls/current CA cert and rejects self-signed goAmnezia site.crt"
else
    bad "certs_discover K-3/goAmnezia fallback failed" "$_v131_disc1"
fi

# Now replace goAmnezia site.crt with a valid CA-signed cert AND place a byte-copy of k3copy in LE live
# -> goAmnezia CA-signed site.crt MUST be accepted; k3copy MUST deduplicate to 1 entry (LE live wins)!
issue_to_dir amzcopy.example.com \
    "$V131/opt/goamnezia/tls/site.crt" \
    "$V131/opt/goamnezia/tls/site.key"
mkdir -p "$LE/live/k3copy.example.com"
cp "$V131/etc/kaskad/site/tls/20261228/fullchain.pem" "$LE/live/k3copy.example.com/fullchain.pem"
cp "$V131/etc/kaskad/site/tls/20261228/privkey.pem"   "$LE/live/k3copy.example.com/privkey.pem"

_v131_disc2=$(
    GOKASKAD_STATE_PATH="$V131/etc/kaskad/state.json" \
    GODNS_KASKAD_TLS_DIR="$V131/etc/kaskad/site/tls/current" \
    GODNS_GOAMNEZIA_TLS_DIR="$V131/opt/goamnezia/tls" \
    bash -c '
        set -euo pipefail
        . "'"$SCRIPT_DIR"'/lib/common.sh"
        t() { printf "%s" "$1"; }
        tf() { local k="$1"; shift; printf "%s(%s)" "$k" "$*"; }
        . "'"$SCRIPT_DIR"'/lib/certs.sh"
        certs_discover >/dev/null 2>&1
        printf "%s\n" "${CERT_CANDIDATES[@]}"
    '
) || _v131_disc2=""
_k3_cnt=$(printf '%s\n' "$_v131_disc2" | grep -c '^k3copy\.example\.com' || true)
if printf '%s\n' "$_v131_disc2" | grep -q "amzcopy.example.com.*opt/goamnezia/tls/site.crt.*certs_src_goamnezia|amzcopy.example.com.*yes" \
   && [ "$_k3_cnt" = "1" ] \
   && printf '%s\n' "$_v131_disc2" | grep -q "^k3copy\.example\.com.*${LE}/live/k3copy.example.com/fullchain.pem"; then
    ok "certs_discover accepts CA-signed goAmnezia site.crt and deduplicates K-3 byte-copy against LE live"
else
    bad "certs_discover goAmnezia CA / K-3 dedup failed (k3_cnt=$_k3_cnt)" "$_v131_disc2"
fi

# Verify renewal watcher for symlinked K-3 current/fullchain.pem installs .path watching both cert & symlink parent
certs_setup_renewal_reaction "k3copy.example.com" "$V131/etc/kaskad/site/tls/current/fullchain.pem" >/dev/null 2>&1 || true
if [ -f "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.path" ] \
   && ! [ -e "$LE_HOOK_FILE" ] \
   && grep -q "PathChanged=$V131/etc/kaskad/site/tls/current/fullchain.pem" "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.path" \
   && grep -q "PathChanged=$V131/etc/kaskad/site/tls$" "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.path"; then
    ok "certs_setup_renewal_reaction installs zero-touch .path watcher for K-3 symlinked cert (no LE hook)"
else
    bad "certs_setup_renewal_reaction K-3 symlink watcher failed" "$(cat "$SYSTEMD_UNIT_DIR/${CERT_WATCH_UNIT}.path" 2>/dev/null || true)"
fi
certs_remove_renewal_hook >/dev/null 2>&1 || true

# 3) certs_issue.sh per-IP :80 isolation: IP1:80 + [::]:80 busy does NOT block IPv4-only IP2:80 standalone,
#    and concrete bind_ip scopes temporary UFW :80 open/close rules to bind_ip.
SS_P80_IP1_AND_V6=$'tcp LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=901,fd=6))\ntcp LISTEN 0 511 [::]:80 [::]:* users:(("nginx",pid=901,fd=7))'
UFW_V131_LOG="$V131/ufw.log"
: > "$UFW_V131_LOG"
_v131_p80=$(
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 ""
    _certs_query_dns_aaaa() { return 0; }
    GODNS_IPMAP_SS_OUT="$SS_P80_IP1_AND_V6" certs_pick_challenge "ip2only.example.com" >/dev/null 2>&1 || exit 11
    [ "$ISSUE_METHOD" = "standalone" ] || exit 12
    _certs_certbot_args "ip2only.example.com" "" || exit 13
    printf '%s' " ${CERTBOT_ARGS[*]} " | grep -qF " --standalone --http-01-address 203.0.113.20 " || exit 14
    # Scope temporary UFW rule to 203.0.113.20 during _certs_with_port80_free
    _ufw_conf="$V131/ufw.conf"
    printf 'ENABLED=yes\n' > "$_ufw_conf"
    ufw() {
        if [ "${1:-}" = "status" ]; then
            printf 'Status: active\n'
            return 0
        fi
        printf 'ufw %s\n' "$*" >> "$UFW_V131_LOG"
        return 0
    }
    certbot() { return 0; }
    GODNS_UFW_CONF="$_ufw_conf" _certs_with_port80_free certbot "${CERTBOT_ARGS[@]}" >/dev/null 2>&1 || exit 15
    # Concrete IPv6 bind_ip also emits --http-01-address
    config_set bind_ip "2001:db8::20"
    _certs_certbot_args "v6only.example.com" "" || exit 16
    printf '%s' " ${CERTBOT_ARGS[*]} " | grep -qF " --standalone --http-01-address 2001:db8::20 " || exit 17
    echo "OK"
) || _v131_p80="ERR:$?"
config_set bind_ip ""
config_set bind_ip6 ""
if [ "$_v131_p80" = "OK" ] \
   && grep -q '^ufw allow to 203.0.113.20 port 80 proto tcp comment goDNS ACME$' "$UFW_V131_LOG" \
   && grep -q '^ufw delete allow to 203.0.113.20 port 80 proto tcp$' "$UFW_V131_LOG"; then
    ok "certs_issue.sh isolates IP2:80 from IP1:80+[::]:80, passes --http-01-address, and scopes UFW to bind_ip"
else
    bad "certs_issue.sh per-IP :80 isolation failed: rc=$_v131_p80" "$(cat "$UFW_V131_LOG" 2>/dev/null || true)"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "v1.3.6 Wave 2B: all 6 go-series neighbours cert discovery & 2-IP 0.0.0.0:80 additive godns-acme.conf webroot"
V136="$FIX/v136"
mkdir -p "$V136/opt/govless" "$V136/opt/gotelegram" "$V136/opt/goamnezia" \
         "$V136/etc/kaskad" "$V136/opt/gocdn" "$V136/nginx/conf.d" \
         "$V136/nginx/sites-available" "$V136/webroot"

printf '{"domain":"gv136.example.com","mode":"pro"}\n' > "$V136/opt/govless/config.json"
printf '{"domain":"gt136.example.com","mode":"pro"}\n' > "$V136/opt/gotelegram/config.json"
printf '{"domain":"ga136.example.com"}\n' > "$V136/opt/goamnezia/config.json"
printf '{"site":{"domain":"gk1-136.example.com","secondary_domain":"gk2-136.example.com"}}\n' > "$V136/etc/kaskad/state.json"
printf '{"domain":"gc136.example.com"}\n' > "$V136/opt/gocdn/config.json"

for _d136 in gv136.example.com gt136.example.com ga136.example.com gk1-136.example.com gk2-136.example.com gc136.example.com; do
    issue "$_d136" 60
done

_v136_disc=$(
    GOVLESS_CONFIG_PATH="$V136/opt/govless/config.json" \
    GOTELEGRAM_CONFIG_PATH="$V136/opt/gotelegram/config.json" \
    GOAMNEZIA_CONFIG_PATH="$V136/opt/goamnezia/config.json" \
    GOKASKAD_STATE_PATH="$V136/etc/kaskad/state.json" \
    GOCDN_CONFIG_PATH="$V136/opt/gocdn/config.json" \
    bash -c '
        set -euo pipefail
        . "'"$SCRIPT_DIR"'/lib/common.sh"
        t() { printf "%s" "$1"; }
        tf() { local k="$1"; shift; printf "%s(%s)" "$k" "$*"; }
        . "'"$SCRIPT_DIR"'/lib/certs.sh"
        certs_discover >/dev/null 2>&1
        printf "%s\n" "${CERT_CANDIDATES[@]}"
    '
) || _v136_disc=""

if printf '%s\n' "$_v136_disc" | grep -q "gv136.example.com.*certs_src_govless|pro.*yes" \
   && printf '%s\n' "$_v136_disc" | grep -q "gt136.example.com.*certs_src_gotelegram|gt136.example.com.*yes" \
   && printf '%s\n' "$_v136_disc" | grep -q "ga136.example.com.*certs_src_goamnezia|ga136.example.com.*yes" \
   && printf '%s\n' "$_v136_disc" | grep -q "gk1-136.example.com.*certs_src_gokaskad|gk1-136.example.com.*yes" \
   && printf '%s\n' "$_v136_disc" | grep -q "gk2-136.example.com.*certs_src_gokaskad|gk2-136.example.com.*yes" \
   && printf '%s\n' "$_v136_disc" | grep -q "gc136.example.com.*certs_src_gocdn|gc136.example.com.*yes"; then
    ok "v1.3.6: certs_discover finds all go-series certs (goVLESS, goTelegram, goAmnezia, goKaskad primary+secondary, goCDN)"
else
    bad "v1.3.6: certs_discover missed one or more go-series neighbours" "$_v136_disc"
fi

# 2-IP coexistence: bind_ip=IP2 while neighbour nginx holds 0.0.0.0:80 -> additive godns-acme.conf
# (never touches neighbour sites-available/* or gocdn-ws.conf; rolls back godns-acme.conf on nginx -t failure)
printf 'server { listen 80 default_server; return 404; }\n' > "$V136/nginx/conf.d/gocdn-ws.conf"
printf 'server { listen 80; server_name neighbour.example.com; }\n' > "$V136/nginx/sites-available/neighbour"
_nb_c_sum=$(cksum "$V136/nginx/conf.d/gocdn-ws.conf")
_nb_s_sum=$(cksum "$V136/nginx/sites-available/neighbour")
SS_WILDCARD_NGX='tcp LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=902,fd=6))'

_v136_ngx=$(
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 "none"
    export GODNS_ACME_WEBROOT="$V136/webroot"
    export GODNS_NGINX_CONF_D="$V136/nginx/conf.d"
    export GODNS_NGINX_ACME_CONF="$V136/nginx/conf.d/godns-acme.conf"
    export GODNS_IPMAP_SS_OUT="$SS_WILDCARD_NGX"
    _ngx_reloaded="no"
    certs_nginx_roots() { return 0; }
    nginx() { return 0; }
    systemctl() {
        if [ "${1:-}" = "reload" ] && [ "${2:-}" = "nginx" ]; then _ngx_reloaded="yes"; fi
        return 0
    }
    certs_probe_webroot() { [ "$2" = "$GODNS_ACME_WEBROOT" ]; }
    certs_pick_challenge "dns-ip2.example.com" >/dev/null 2>&1 || exit 11
    [ "$ISSUE_METHOD" = "webroot" ] || exit 12
    [ "$ISSUE_WEBROOT" = "$GODNS_ACME_WEBROOT" ] || exit 13
    [ "$_ngx_reloaded" = "yes" ] || exit 14
    [ -f "$GODNS_NGINX_ACME_CONF" ] || exit 15
    grep -q "server_name dns-ip2.example.com;" "$GODNS_NGINX_ACME_CONF" || exit 16
    grep -q "listen 80;" "$GODNS_NGINX_ACME_CONF" || exit 17
    ! grep -q "listen \[::\]:80;" "$GODNS_NGINX_ACME_CONF" || exit 18

    # Rollback check: when nginx -t fails, godns-acme.conf is removed immediately
    rm -f "$GODNS_NGINX_ACME_CONF"
    nginx() { return 1; }
    if _certs_setup_nginx_acme_dropin "bad-ngx.example.com" >/dev/null 2>&1; then exit 19; fi
    [ ! -e "$GODNS_NGINX_ACME_CONF" ] || exit 20
    echo "OK"
) || _v136_ngx="ERR:$?"
config_set bind_ip ""
config_set bind_ip6 ""
if [ "$_v136_ngx" = "OK" ] \
   && [ "$(cksum "$V136/nginx/conf.d/gocdn-ws.conf")" = "$_nb_c_sum" ] \
   && [ "$(cksum "$V136/nginx/sites-available/neighbour")" = "$_nb_s_sum" ]; then
    ok "v1.3.6: 2-IP with 0.0.0.0:80 neighbour nginx uses additive godns-acme.conf webroot, rolls back on nginx -t failure & leaves neighbour configs untouched"
else
    bad "v1.3.6: 2-IP additive nginx webroot check failed: $_v136_ngx"
fi

# v1.3.14: certbot.timer presence is NOT judged by `systemctl list-unit-files`
# exit code (0 even for "0 unit files listed"). An absent timer must report
# issue_timer_absent and never try `enable --now certbot.timer`; a present one
# is enabled and reported as issue_timer_ok.
_v1314_timer=$(
    _calls="$FIX/v1314-systemctl.calls"; : > "$_calls"
    _log="$FIX/v1314-log.txt"; : > "$_log"
    export GODNS_SKIP_RENEW_DRYRUN=1
    _timer_present=0
    systemctl() {
        printf '%s\n' "$*" >> "$_calls"
        if [ "${1:-}" = "list-unit-files" ]; then return 0; fi
        if [ "${1:-}" = "cat" ] && [ "${2:-}" = "certbot.timer" ]; then
            [ "$_timer_present" = "1" ]; return
        fi
        return 0
    }
    crontab() { return 1; }
    certs_install_renewal_hook() { return 0; }
    _certs_install_ufw_renewal_hooks() { return 0; }
    certs_enable_autorenew "absent.example.com" >/dev/null 2>>"$_log" || exit 21
    grep -qx "cat certbot.timer" "$_calls" || exit 22
    ! grep -q "enable --now certbot.timer" "$_calls" || exit 23
    grep -qF "$(t issue_timer_absent)" "$_log" || exit 24
    ! grep -qF "$(t issue_timer_failed)" "$_log" || exit 25
    : > "$_calls"; : > "$_log"
    _timer_present=1
    certs_enable_autorenew "present.example.com" >/dev/null 2>>"$_log" || exit 26
    grep -q "enable --now certbot.timer" "$_calls" || exit 27
    grep -qF "$(t issue_timer_ok)" "$_log" || exit 28
    echo "OK"
) || _v1314_timer="ERR:$?"
if [ "$_v1314_timer" = "OK" ]; then
    ok "v1.3.14: certs_enable_autorenew detects a missing certbot.timer via systemctl cat (issue_timer_absent, no enable) and enables a present one"
else
    bad "v1.3.14: certbot.timer presence check failed: $_v1314_timer"
fi

printf "\n${D}%s${N}\n" "────────────────────────────────────────────────────────────"
if [ "$FAIL" -eq 0 ]; then
    printf "  ${G}✓ все %d проверок пройдены${N}\n\n" "$PASS"; exit 0
fi
printf "  ${R}✗ провалено %d из %d${N}\n\n" "$FAIL" "$((PASS+FAIL))"; exit 1
