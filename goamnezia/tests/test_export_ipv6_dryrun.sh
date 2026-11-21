#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════════
# goAmnezia pro — разовый адрес IPv6 в ga_export_key_host_check (выходы К9.1).
#
# Запуск: bash tests/test_export_ipv6_dryrun.sh
# Ничего вне $TMP не пишем: исходим только lib/export.sh с подставными ga_err/tf,
# ga_export_key_hosts и ga_site_own_ips6. Docker, сеть и конфигурацию продукта не трогаем.
#
# Установка выхода ноды с IPv6 (users_of → family=6) передаёт в export_conf адрес
# «[2a10:…]». Без _ga_export_key_host6 ga_valid_host отклоняет скобки/двоеточия,
# export_conf падает, _gk_keys даёт E_INSTALL_FAILED.step=keys — хотя продукт
# уже встал. Оригинал (goamnezia_pro --test) эту проверку имеет; в порту её не было.
# ══════════════════════════════════════════════════════════════════════════════
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=/dev/null
source "$ROOT/lib/export.sh"

pass=0; fail=0
ok()  { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
bad() { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; [ -n "${2:-}" ] && printf '      %s\n' "$2"; }
check_out() {
    local name="$1" want="$2" trusted="$3" arg="$4" got code
    GA_EXPORT_TRUSTED_HOSTS="$trusted"
    got=$(ga_export_key_host_check "$arg" 2>/dev/null); code=$?
    if [ "$code" -eq 0 ] && [ "$got" = "$want" ]; then ok "$name"; else bad "$name" "rc=$code out=<$got> want=<$want>"; fi
}
check_fail() {
    local name="$1" trusted="$2" arg="$3" got code
    GA_EXPORT_TRUSTED_HOSTS="$trusted"
    got=$(ga_export_key_host_check "$arg" 2>/dev/null); code=$?
    if [ "$code" -eq 2 ]; then ok "$name"; else bad "$name" "rc=$code out=<$got> want refusal"; fi
}

# Заглушки зависимостей: из lib/common.sh (_valid_ip, ga_valid_host) и адреса машины/конфигурации.
ga_err() { :; }
tf() { printf '%s' "${1:-}"; }
_valid_ip() {
    local ip="${1:-}" IFS='.' a x
    [[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
    read -ra a <<<"$ip"
    for x in "${a[@]}"; do [ "$x" -le 255 ] || return 1; done
}
ga_valid_host() {
    local h="${1:-}"
    [ -n "$h" ] || return 1
    [[ "$h" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)+$ ]]
}
ga_export_key_hosts() { printf '%s\n' '203.0.113.10' 'example.org'; }
ga_site_own_ips6() { printf '%s\n' '2001:db8:1::5/64'; }

printf '\n── Разовый IPv6 из задания (доверенный адрес ноды)\n'
check_out 'IPv6 в скобках → канонический адрес' '2a10:ab80:100:49::2' \
          '2a10:ab80:100:49::2' '[2a10:ab80:100:49::2]'
check_out 'IPv6 без скобок' '2a10:ab80:100:49::2' \
          '2a10:ab80:100:49::2' '2a10:ab80:100:49::2'
check_out 'верхний регистр → нижний' '2a10:ab80:100:49::2' \
          '2a10:ab80:100:49::2' '[2A10:AB80:100:49::2]'
printf '\n── Свой IPv6 машины без доверенного адреса\n'
check_out 'свой IPv6 из ga_site_own_ips6' '2001:db8:1::5' '' '[2001:db8:1::5]'
printf '\n── Отказы\n'
check_fail 'чужой IPv6 не проходит' '2a10:ab80:100:49::2' '[2a10:ab80:9999::1]'
check_fail 'link-local не годится' 'fe80::1' '[fe80::1]'
check_fail 'мусор вместо адреса' '' '[not-an-ip]'
printf '\n── IPv4 из задания по-прежнему работает\n'
check_out 'доверенный IPv4' '198.51.100.7' '198.51.100.7' '198.51.100.7'
check_out 'IPv4 из config' '203.0.113.10' '' '203.0.113.10'

printf '\nИтого: %d OK, %d FAIL\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
