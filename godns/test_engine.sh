#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# test_engine.sh — контракт диспетчера движков и рендера конфига dnsdist.
#
# Работает БЕЗ root, без сети, без Ubuntu и без установленного dnsdist:
# проверяется чистая логика. Всё, что требует живого сервера
# (--check-config, systemd, apt), намеренно не трогается.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

export GODNS_DIR="$WORK"
export GODNS_ETC="$WORK/etc"
export GODNS_CONFIG="$WORK/config.json"
export GODNS_CERT_DIR="$WORK/etc/cert"
export GODNS_STATS_DIR="$WORK/var-lib-godns"
export GODNS_FILTERS_VAR="$WORK/var-lib-godns/filters"
export DNSDIST_ETC="$WORK/etc/dnsdist"
export DNSDIST_CONF="$WORK/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="$WORK/etc/systemd/system/dnsdist.service.d"
export DNSDIST_DROPIN="$DNSDIST_DROPIN_DIR/10-godns.conf"
export GODNS_LIB_DIR="$REPO/lib"
mkdir -p "$GODNS_STATS_DIR" "$GODNS_FILTERS_VAR" "$DNSDIST_ETC" "$DNSDIST_DROPIN_DIR"

# Stub system-mutating commands BEFORE sourcing any library so running this
# suite on a live Ubuntu server never touches systemd units or system users.
SYS_CALLS="$WORK/syscalls.log"
: > "$SYS_CALLS"
systemctl() {
  printf 'systemctl %s\n' "$*" >> "$SYS_CALLS"
  case "${1:-}" in is-active|is-enabled) return 3 ;; esac
  return 0
}
userdel() { printf 'userdel %s\n' "$*" >> "$SYS_CALLS"; return 0; }
useradd() { printf 'useradd %s\n' "$*" >> "$SYS_CALLS"; return 0; }

. "$REPO/lib/common.sh"
. "$REPO/lib/engine.sh"

fail=0
ok()   { printf '  [ OK ] %s\n' "$1"; }
bad()  { printf '  [FAIL] %s\n' "$1"; fail=$((fail+1)); }

echo "== 0. загрузка движка =="
engine_load dnsdist || { bad "engine_load"; exit 1; }
ok "engine_load dnsdist  → $(engine_name 2>/dev/null || true)"

echo
echo "== 1. возможности =="
engine_cap_list | sed 's/^/     /'
[ "$(engine_cap can_enforce_doh_path)" = "yes" ] && ok "can_enforce_doh_path=yes" || bad "can_enforce_doh_path"
[ "$(engine_cap can_true_roundrobin)"  = "yes" ] && ok "can_true_roundrobin=yes"  || bad "can_true_roundrobin"
[ "$(engine_cap needs_third_party_repo)" = "yes" ] && ok "needs_third_party_repo=yes" || bad "needs_third_party_repo"
# DoQ listener rendering (addDOQLocal) is not wired yet: can_doq stays "no"
# while DNSDIST_HAS_DOQ faithfully reflects the binary's compiled feature flag.
_doq_bin=no
if command -v dnsdist >/dev/null 2>&1 && dnsdist --version 2>&1 | grep -q 'dns-over-quic'; then
    _doq_bin=yes
fi
_doq_cap=$(engine_cap can_doq 2>/dev/null) || _doq_cap=no
if [ "$_doq_cap" = "no" ]; then
    ok "can_doq=no (DoQ listener not wired yet)"
else
    bad "can_doq=$_doq_cap, expected no until addDOQLocal is wired"
fi
if [ "${DNSDIST_HAS_DOQ:-no}" = "$_doq_bin" ]; then
    ok "DNSDIST_HAS_DOQ=${DNSDIST_HAS_DOQ:-no} matches installed binary ($_doq_bin)"
else
    bad "DNSDIST_HAS_DOQ=${DNSDIST_HAS_DOQ:-no}, binary reports $_doq_bin"
fi
v=$(engine_cap nosuchcap 2>/dev/null) || true
[ "$v" = "no" ] && ok "неизвестная возможность → no + предупреждение" || bad "неизвестная возможность"

echo
echo "== 2. диспетчер =="
GODNS_ENGINE_SAVE="$GODNS_ENGINE"
GODNS_ENGINE="nosuch"
rc=0; engine_status >/dev/null 2>&1 || rc=$?
[ "$rc" = "127" ] && ok "диспетчер: нет реализации → rc 127" || bad "диспетчер rc=$rc"
GODNS_ENGINE="$GODNS_ENGINE_SAVE"

echo
echo "== 3. lua-экранирование =="
[ "$(dnsdist_lua_q "abc")" = "'abc'" ] && ok "простая строка" || bad "простая строка"
[ "$(dnsdist_lua_q "a'b")" = "'a\\'b'" ] && ok "кавычка экранирована" || bad "кавычка: $(dnsdist_lua_q "a'b")"
[ "$(dnsdist_lua_q 'a\b')" = "'a\\\\b'" ] && ok "слэш экранирован" || bad "слэш: $(dnsdist_lua_q 'a\b')"
[ "$(dnsdist_lua_q "$(printf 'a\nb')")" = "'ab'" ] && ok "перевод строки выброшен" || bad "перевод строки"

echo
echo "== 4. адреса =="
[ "$(dnsdist_addr 1.1.1.1 853)" = "1.1.1.1:853" ] && ok "v4" || bad "v4"
[ "$(dnsdist_addr 2606:4700:4700::1111 853)" = "[2606:4700:4700::1111]:853" ] && ok "v6 в скобках" || bad "v6"
[ "$(dnsdist_addr '[2606:4700:4700::1111]' 853)" = "[2606:4700:4700::1111]:853" ] && ok "v6 уже в скобках — без двойных скобок" || bad "v6 double bracket"
[ "$(dnsdist_addr 2a09:: 853)" = "[2a09::]:853" ] && ok "v6 короткий" || bad "v6 короткий"

echo
echo "== 5. разбор апстримов =="
export GODNS_UPSTREAMS="cloudflare|dot|1.1.1.1|853|one.one.one.one|;quad9|dot|9.9.9.9||dns.quad9.net;google|doh|8.8.8.8|443|dns.google|/dns-query;cf6|dot|2606:4700:4700::1111||one.one.one.one;controld|doh|76.76.2.0||freedns.controld.com|/p0"
got=$(dnsdist_upstreams_parse 2>/dev/null)
echo "$got" | sed 's/^/     /'
[ "$(printf '%s\n' "$got" | wc -l | tr -d ' ')" = "5" ] && ok "5 записей" || bad "число записей"
printf '%s\n' "$got" | grep -q $'quad9\tdot\t9.9.9.9:853\tdns.quad9.net\t' && ok "порт dot по умолчанию 853" || bad "порт dot"
printf '%s\n' "$got" | grep -q $'cf6\tdot\t\[2606:4700:4700::1111\]:853' && ok "v6 апстрим" || bad "v6 апстрим"
printf '%s\n' "$got" | grep -q $'controld\tdoh\t76.76.2.0:443\tfreedns.controld.com\t/p0' && ok "doh: порт 443 + свой путь" || bad "doh controld"

echo
echo "-- мусор отбрасывается, а не ломает конфиг --"
export GODNS_UPSTREAMS="bad|quic|1.1.1.1|53|x;evil|dot|1.1.1.1'); os.execute('rm -rf /|853|x;noport|dot|1.1.1.1|99999|x;named|dot|dns.google|853|dns.google;good|dot|9.9.9.9|853|dns.quad9.net"
got=$(dnsdist_upstreams_parse 2>/dev/null)
[ "$(printf '%s\n' "$got" | wc -l | tr -d ' ')" = "1" ] && ok "остался только валидный" || bad "фильтрация: [$got]"
printf '%s\n' "$got" | grep -q '^good' && ok "good уцелел" || bad "good"
# Контракт «host — литеральный IP» раньше держался только на каталоге:
# регэксп пропускал имя, и dnsdist получил бы address='dns.google:853'.
printf '%s\n' "$got" | grep -q '^named' && bad "имя вместо IP прошло в записи" || ok "имя вместо IP-литерала отвергнуто"

echo
echo "-- свой обычный апстрим (plain) --"
export GODNS_UPSTREAMS="own|plain|10.0.0.53|||;own6|plain|fd00::53|5353||;ownx|udp|192.168.1.1|53||"
got=$(dnsdist_upstreams_parse 2>/dev/null)
echo "$got" | sed 's/^/     /'
[ "$(printf '%s\n' "$got" | wc -l | tr -d ' ')" = "3" ] && ok "три plain-записи разобраны" || bad "plain: число записей"
printf '%s\n' "$got" | grep -q $'own\tplain\t10.0.0.53:53\t\t' && ok "plain: порт 53 по умолчанию, ни SNI, ни пути" || bad "plain own"
printf '%s\n' "$got" | grep -q $'own6\tplain\t\[fd00::53\]:5353\t\t' && ok "plain: v6 в скобках, свой порт" || bad "plain own6"
printf '%s\n' "$got" | grep -q $'ownx\tplain\t' && ok "udp — синоним plain" || bad "plain ownx"
export GODNS_UPSTREAMS=""

echo
echo "-- рендер: plain без TLS, DoH с путём, DoT как прежде --"
_saved_ups=$(config_get upstreams "")
config_set upstreams "own|plain|10.0.0.53|53||;mine|doh|203.0.113.7|8443|dns.mine.test|/q;cf|dot|1.1.1.1|853|one.one.one.one"
dnsdist_render_config "$WORK/mixed.conf" >/dev/null 2>&1 || bad "рендер смешанного набора"
grep -q "newServer({address='10.0.0.53:53', " "$WORK/mixed.conf" && ok "plain: newServer с адресом" || bad "plain newServer"
if grep "address='10.0.0.53:53'" "$WORK/mixed.conf" | grep -qE "tls=|subjectName|dohPath"; then
    bad "plain: в newServer прокрались TLS-параметры"
else
    ok "plain: ни tls, ни subjectName, ни dohPath"
fi
grep -q "operator-added: NOT encrypted" "$WORK/mixed.conf" && ok "plain помечен в конфиге как незашифрованный" || bad "plain: нет пометки"
grep -q "address='203.0.113.7:8443', tls='openssl', subjectName='dns.mine.test', dohPath='/q', validateCertificates=true" "$WORK/mixed.conf" \
    && ok "doh: порт, SNI, путь, валидация" || bad "doh render"
grep -q "address='1.1.1.1:853', tls='openssl', subjectName='one.one.one.one', validateCertificates=true" "$WORK/mixed.conf" \
    && ok "dot: как прежде" || bad "dot render"
config_set upstreams "$_saved_ups"

echo
echo "-- --check-config: «Unknown key … ignored» — это провал, а не OK --"
# dnsdist 2.0.2 на неизвестный параметр newServer печатает предупреждение и
# ВСЁ РАВНО «Configuration OK!» с кодом 0. Опечатка в validateCertificates
# проходила ворота и молча выключала проверку сертификата. Ворота обязаны
# читать вывод, а не только код.
cat > "$WORK/fake-unk" <<'EOF'
#!/usr/bin/env bash
printf "newServer: Unknown key 'validateCertificate' given - ignored\nConfiguration '%s' OK!\n" "$2"
exit 0
EOF
cat > "$WORK/fake-clean" <<'EOF'
#!/usr/bin/env bash
printf "Configuration '%s' OK!\n" "$2"
exit 0
EOF
chmod 0755 "$WORK/fake-unk" "$WORK/fake-clean"
rc=0; DNSDIST_BIN="$WORK/fake-unk" dnsdist_check_config /dev/null || rc=$?
[ "$rc" -ne 0 ] && ok "Unknown key в выводе → проверка провалена" || bad "Unknown key прошёл как OK"
rc=0; DNSDIST_BIN="$WORK/fake-clean" dnsdist_check_config /dev/null || rc=$?
[ "$rc" -eq 0 ] && ok "чистый вывод → проверка пройдена" || bad "чистый вывод провален"
DNSDIST_BIN=dnsdist

echo
echo "-- пустой список = отказ, а не пустой конфиг --"
export GODNS_UPSTREAMS=""
rc=0; dnsdist_upstreams_parse >/dev/null 2>&1 || rc=$?
[ "$rc" != "0" ] && ok "пустой список → rc!=0" || bad "пустой список"
rc=0; dnsdist_render_config "$WORK/empty.conf" >/dev/null 2>&1 || rc=$?
[ "$rc" != "0" ] && ok "render отказался без апстримов" || bad "render без апстримов"

echo
echo "== 6. валидация путей DoH =="
for p in "/Xk3n2p8Qv7" "/dns-query" "/p0"; do
  dnsdist_valid_doh_path "$p" && ok "путь $p валиден" || bad "путь $p"
done
for p in "no-slash" "/пробел тут" "/a'b" '/a$(id)' "/a\`b\`"; do
  dnsdist_valid_doh_path "$p" && bad "путь [$p] пропущен!" || ok "путь [$p] отвергнут"
done

echo
echo "== 7. рендер: политика «быстрее» =="
mkdir -p "$GODNS_CERT_DIR"
: > "$GODNS_CERT_DIR/fullchain.pem"; : > "$GODNS_CERT_DIR/privkey.pem"
echo '{}' > "$GODNS_CONFIG"
config_set domain "dns.example.ru"
config_set doh_port "8443"
config_set dot_port "8853"
config_set doh_path "/Xk3n2p8Qv7"
config_set policy "fastest"
config_set console "no"
export GODNS_UPSTREAMS=""
config_set upstreams "cloudflare|dot|1.1.1.1|853|one.one.one.one;quad9|dot|9.9.9.9|853|dns.quad9.net;google|doh|8.8.8.8|443|dns.google|/dns-query;dns4eu|dot|86.54.11.100|853|unfiltered.joindns4.eu"

dnsdist_render_config "$WORK/a.conf" || bad "render fastest"
grep -q "setServerPolicy(leastOutstanding)" "$WORK/a.conf" && ok "leastOutstanding" || bad "leastOutstanding"
grep -q "setACL({'0.0.0.0/0', '::/0'})" "$WORK/a.conf" && ok "setACL открыт" || bad "setACL"
grep -q "addDOHLocal('0.0.0.0:8443', '$GODNS_CERT_DIR/fullchain.pem', '$GODNS_CERT_DIR/privkey.pem', { '/Xk3n2p8Qv7' }, { reusePort=true, minTLSVersion='tls1.2', idleTimeout=30, numberOfTicketsKeys=5, maxConcurrentTCPConnections=2000, sendCacheControlHeaders=true, trustForwardedForHeader=false })" "$WORK/a.conf" && ok "addDOHLocal с секретным путём и TLS/HTTP2 тюнингом" || bad "addDOHLocal"
grep -q "setStaleCacheEntriesTTL(3600)" "$WORK/a.conf" && ok "serve-stale: setStaleCacheEntriesTTL(3600)" || bad "setStaleCacheEntriesTTL"
grep -q "keepStaleData=true, parseECS=false, numberOfShards=20, deferrableInsertLock=true" "$WORK/a.conf" && ok "packet cache tuned (keepStaleData, 20 shards, maxNegativeTTL=300)" || bad "packet cache tuning"
grep -q "maxInFlight=64, tcpConnectTimeout=3, tcpRecvTimeout=5, tcpSendTimeout=5, reconnectOnUp=true" "$WORK/a.conf" && ok "upstream DoT/DoH concurrency & timeouts tuned" || bad "upstream tuning"
grep -q "setTCPRecvTimeout(15)" "$WORK/a.conf" && grep -q "setMaxTCPConnectionsPerClient(100)" "$WORK/a.conf" && ok "TCP client concurrency & idle timeouts tuned" || bad "TCP extras tuning"
# DoT по умолчанию ВЫКЛЮЧЕН: у него нет секретного пути, и включённый он
# открыт любому, кто знает домен. Проверяем оба состояния — «выключен, и
# слушателя нет» ценнее, чем «включён и работает»: молча поднятый DoT это
# и есть та самая дыра.
if grep -q "addTLSLocal" "$WORK/a.conf"; then
    bad "DoT выключен по умолчанию" "addTLSLocal в конфиге при dot_enabled=no"
else
    ok "DoT выключен по умолчанию — слушателя нет"
fi
config_set dot_enabled "yes"
dnsdist_render_config "$WORK/a_dot.conf" >/dev/null 2>&1
grep -q "addTLSLocal('0.0.0.0:8853'" "$WORK/a_dot.conf" \
    && ok "DoT включён — addTLSLocal появился" || bad "DoT включён — addTLSLocal"
# Лимит запросов — поштучный (MaxQPSIPRule), а не бан dynBlockRulesGroup:
# бан выключал на минуту целые квартиры за роутером (0.32.0).
if grep -q "dynBlockRulesGroup\|setQueryRate" "$WORK/a_dot.conf"; then
    bad "бан по частоте (dynBlockRulesGroup) вернулся в конфиг"
else
    ok "бана по частоте нет"
fi
grep -q "MaxQPSIPRule(200, 32, 64, 400)" "$WORK/a_dot.conf" \
    && ok "поштучный лимит: 200 зап/с, ведро 400" || bad "MaxQPSIPRule с умолчаниями"
grep -q "AndRule({NotRule(NetmaskGroupRule(godns_own)), MaxQPSIPRule" "$WORK/a_dot.conf" \
    && ok "исключение своих адресов стоит ПЕРВЫМ в AndRule" || bad "порядок в AndRule"
if grep -q "godns_own:addMask('127.0.0.0/8')" "$WORK/a_dot.conf" \
   && grep -q "godns_own:addMask('::1/128')" "$WORK/a_dot.conf"; then
    ok "loopback исключён из лимита"
else
    bad "loopback в исключениях лимита"
fi
grep -q "DropAction(), {name='godns-ratelimit'}" "$WORK/a_dot.conf" \
    && ok "правило лимита именовано" || bad "имя правила лимита"
config_set ratelimit_qps "0"
dnsdist_render_config "$WORK/a_rl0.conf" >/dev/null 2>&1
if grep -q "MaxQPSIPRule" "$WORK/a_rl0.conf"; then
    bad "ratelimit_qps=0 — лимит всё равно в конфиге"
else
    ok "ratelimit_qps=0 — лимита нет"
fi
config_set ratelimit_qps "abc"
dnsdist_render_config "$WORK/a_rlx.conf" >/dev/null 2>&1
grep -q "MaxQPSIPRule(200, 32, 64, 400)" "$WORK/a_rlx.conf" \
    && ok "мусор в ratelimit_qps → умолчание" || bad "мусор в ratelimit_qps"
config_set ratelimit_qps "500"
dnsdist_render_config "$WORK/a_rl5.conf" >/dev/null 2>&1
grep -q "MaxQPSIPRule(500, 32, 64, 1000)" "$WORK/a_rl5.conf" \
    && ok "ratelimit_qps=500 → ведро 1000" || bad "ratelimit_qps=500"
# Нормализация значения (ревью 0.32.0): ведущие нули и переполнение. «08»
# валил $((08 * 2)) в рендере на каждом применении, «0200» давало ведро от
# восьмеричного 128, двадцать знаков ломали -gt и молча снимали лимит.
config_set ratelimit_qps "08"
if dnsdist_render_config "$WORK/a_rl08.conf" >/dev/null 2>&1 \
   && grep -q "MaxQPSIPRule(8, 32, 64, 16)" "$WORK/a_rl08.conf"; then
    ok "ratelimit_qps=08 → 8, рендер не падает"
else
    bad "ratelimit_qps=08 (восьмеричная мина)"
fi
config_set ratelimit_qps "0200"
dnsdist_render_config "$WORK/a_rl0200.conf" >/dev/null 2>&1
grep -q "MaxQPSIPRule(200, 32, 64, 400)" "$WORK/a_rl0200.conf" \
    && ok "ratelimit_qps=0200 → 200, ведро 400" || bad "ratelimit_qps=0200"
config_set ratelimit_qps "99999999999999999999"
dnsdist_render_config "$WORK/a_rlbig.conf" >/dev/null 2>&1
grep -q "MaxQPSIPRule(100000, 32, 64, 200000)" "$WORK/a_rlbig.conf" \
    && ok "двадцать знаков → потолок 100000, лимит на месте" || bad "переполнение ratelimit_qps"
config_set ratelimit_qps "100001"
[ "$(dnsdist_ratelimit_qps)" = "100000" ] && ok "100001 прижато к 100000" || bad "прижатие к потолку"
# Подпись в «Состоянии»: значение и «-» без консоли; «выключен» при 0.
config_set ratelimit_qps "200"
_lbl=$( t() { printf '%s' "$1"; }; tf() { printf '%s|%s|%s' "$@"; }; dnsdist_stat_value() { return 1; }
        dnsdist_ratelimit_label )
case "$_lbl" in *"eng_ratelimit_val|200|-"*) ok "подпись лимита: 200 и «-» без консоли" ;; *) bad "подпись лимита: [$_lbl]" ;; esac
config_set ratelimit_qps "0"
_lbl=$( t() { printf '%s' "$1"; }; tf() { printf '%s|%s|%s' "$@"; }; dnsdist_ratelimit_label )
case "$_lbl" in *eng_ratelimit_off*) ok "подпись лимита при 0 — «выключен»" ;; *) bad "подпись при 0: [$_lbl]" ;; esac
config_set ratelimit_qps ""
# Строка лимита в «Состоянии» — структурно: экран не исполняется в тестах,
# а снять строку (мутация ревью) значит снова спрятать лимит от оператора.
grep -q 'kv_row "$(t eng_status_ratelimit)" "$(dnsdist_ratelimit_label)"' "$REPO/lib/engines/dnsdist.sh" \
    && ok "«Состояние» показывает лимит" || bad "строки лимита в «Состоянии» нет"
# Контракт диспетчера: у каждой обёртки engine_X есть dnsdist_X. Опечатка в
# engine_dispatch проезжала bash -n, граф вызовов и все наборы (мутация
# ревью): в проде пункт меню показывал «[?]», а stderr — «нет реализации».
_miss=""
while read -r _fn; do
    [ -n "$_fn" ] || continue
    declare -F "dnsdist_${_fn}" >/dev/null 2>&1 || _miss="${_miss} ${_fn}"
done < <(grep -o 'engine_dispatch [a-z_]*' "$REPO/lib/engine.sh" | awk '{print $2}' | sort -u)
[ -z "$_miss" ] && ok "у каждой обёртки engine_* есть реализация dnsdist_*" || bad "нет реализации dnsdist_ для:${_miss}"
# «Конфиг актуален»: совпадает с рендером — не перезапускать; сменили
# настройку — отличается. Заголовок с датой сравнению не мешает.
DNSDIST_CONF_SAVE="$DNSDIST_CONF"; DNSDIST_CONF="$WORK/live.conf"
dnsdist_render_config "$DNSDIST_CONF" >/dev/null 2>&1
sleep 1
if dnsdist_config_is_current; then ok "живой конфиг совпадает с рендером — перезапуск не нужен"; else bad "config_is_current на равном конфиге"; fi
config_set ratelimit_qps "0"
if dnsdist_config_is_current; then bad "config_is_current не видит смену лимита"; else ok "смена настройки — конфиг устарел"; fi
config_set ratelimit_qps ""
DNSDIST_CONF="$WORK/nosuch.conf"
if dnsdist_config_is_current; then bad "нет живого конфига, а «актуален»"; else ok "нет живого конфига — не актуален"; fi
DNSDIST_CONF="$DNSDIST_CONF_SAVE"
config_set dot_enabled "no"
grep -q "setLocal('127.0.0.1:53')" "$WORK/a.conf" && ok "Do53 прибит к loopback" || bad "setLocal"
grep -q "getPool(''):setCache(godns_pc)" "$WORK/a.conf" && ok "пакетный кэш" || bad "кэш"
grep -q "dohPath='/dns-query'" "$WORK/a.conf" && ok "DoH-апстрим с dohPath" || bad "dohPath"
grep -c "validateCertificates=true" "$WORK/a.conf" | grep -q '^4$' && ok "4 апстрима, все с проверкой сертификата" || bad "validateCertificates"
grep -q ":53'" "$WORK/a.conf" && ok "(ожидаемо) только loopback :53" || true
if grep -qE "newServer\(\{address='[0-9a-fA-F:.\[\]]+:53'" "$WORK/a.conf"; then bad "нашёлся plaintext-апстрим :53"; else ok "ни одного plaintext-апстрима"; fi
grep -q "setRoundRobinFailOnNoServer" "$WORK/a.conf" && bad "rr-строка в fastest-конфиге" || ok "rr-строка отсутствует"

echo
echo "== 8. рендер: политика «по кругу» + без кэша + консоль =="
config_set policy "roundrobin"
config_set cache "no"
config_set console "yes"
dnsdist_render_config "$WORK/b.conf" || bad "render roundrobin"
grep -q "setServerPolicy(roundrobin)" "$WORK/b.conf" && ok "roundrobin" || bad "roundrobin"
grep -q "setRoundRobinFailOnNoServer(true)" "$WORK/b.conf" && ok "FailOnNoServer" || bad "FailOnNoServer"
grep -q "newPacketCache" "$WORK/b.conf" && bad "кэш не выключился" || ok "кэш выключен"
grep -q "^setKey(" "$WORK/b.conf" && ok "setKey" || bad "setKey"
grep -q "^controlSocket('127.0.0.1:5199')" "$WORK/b.conf" && ok "controlSocket" || bad "controlSocket"
grep -q "setConsoleACL({'127.0.0.1', '::1'})" "$WORK/b.conf" && ok "console ACL loopback" || bad "console ACL"
[ -n "$(config_get console_key)" ] && ok "ключ консоли сохранён в config.json" || bad "console_key"
# ГРАБЛИ: порядок важен. На Linux `stat -f` — это «сведения о файловой
# системе», и он УСПЕШНО печатает `File: "…"`, поэтому запасной `stat -c`
# не срабатывает вовсе и проверка прав сравнивает мусор. Ошибка невидима
# на macOS, где `stat -f` и правда про режим файла, — она вылезает только
# на цели. GNU первым, BSD запасным.
p=$(stat -c '%a' "$WORK/b.conf" 2>/dev/null || stat -f '%Lp' "$WORK/b.conf" 2>/dev/null)
[ "$p" = "640" ] && ok "права конфига 0640" || bad "права конфига = $p"

echo
echo "== 9. отказ на кривых портах =="
config_set doh_port "99999"
rc=0; dnsdist_render_config "$WORK/c.conf" >/dev/null 2>&1 || rc=$?
[ "$rc" != "0" ] && ok "кривой порт → отказ" || bad "кривой порт"
# Совпадение портов — отказ ТОЛЬКО когда DoT реально поднимается: при
# выключенном DoT его порт ни на что не влияет, и падать из-за него значит
# мешать оператору на ровном месте.
config_set doh_port "8443"; config_set dot_port "8443"; config_set dot_enabled "yes"
rc=0; dnsdist_render_config "$WORK/c.conf" >/dev/null 2>&1 || rc=$?
[ "$rc" != "0" ] && ok "совпадающие порты при включённом DoT → отказ" || bad "совпадающие порты"
config_set dot_enabled "no"
rc=0; dnsdist_render_config "$WORK/c.conf" >/dev/null 2>&1 || rc=$?
[ "$rc" = "0" ] && ok "при выключенном DoT совпадение портов не мешает" \
                || bad "выключенный DoT всё равно требует свободный порт"
config_set doh_port "8443"; config_set dot_port "8853"
config_set dot_port "8853"

echo
echo "== 10. автогенерация секретного пути =="
echo '{}' > "$GODNS_CONFIG"
config_set upstreams "quad9|dot|9.9.9.9|853|dns.quad9.net"
config_set console "no"
config_set cert_fullchain "$GODNS_CERT_DIR/fullchain.pem"
config_set cert_key "$GODNS_CERT_DIR/privkey.pem"
gen=$(dnsdist_cfg_doh_path 2>/dev/null)
case "$gen" in /?*) ok "сгенерирован путь $gen" ;; *) bad "путь [$gen]" ;; esac
# Соглашение: в config.json путь хранится БЕЗ ведущего слэша, слэш живёт
# только в отрендеренном Lua и в собранном URL. Иначе панель склеивала
# «…:порт/» + «/путь» и выдавала «//путь».
[ "$(config_get doh_path)" = "${gen#/}" ] && ok "путь сохранён без слэша" || bad "путь сохранён как [$(config_get doh_path)], ждали [${gen#/}]"
[ "${#gen}" -ge 10 ] && ok "путь достаточно длинный (${#gen})" || bad "путь короткий"

echo
echo "== 11. probe --version (разбор на подставном бинарнике) =="
cat > "$WORK/fake-dnsdist" <<'EOF'
#!/bin/sh
case "$1" in
--version) echo "dnsdist 2.0.8 (Lua 5.4.6 [LuaJIT ...])"
           echo "Enabled features: cdb dns-over-https(nghttp2) dns-over-quic dns-over-tls(gnutls openssl) dnscrypt ebpf fstrm ipcipher libedit libsodium lmdb protobuf re2 recvmmsg/sendmmsg snmp systemd yaml";;
esac
EOF
chmod +x "$WORK/fake-dnsdist"
DNSDIST_BIN="$WORK/fake-dnsdist" dnsdist_probe_capabilities && ok "2.0.8 принят" || bad "2.0.8 отвергнут"
DNSDIST_BIN="$WORK/fake-dnsdist"; dnsdist_probe_capabilities >/dev/null 2>&1 || true
[ "$DNSDIST_VERSION" = "2.0.8" ] && ok "версия 2.0.8" || bad "версия [$DNSDIST_VERSION]"
[ "$DNSDIST_HAS_DOH$DNSDIST_HAS_DOT$DNSDIST_HAS_DOQ$DNSDIST_HAS_CONSOLE" = "yesyesyesyes" ] && ok "фичи разобраны" || bad "фичи: doh=$DNSDIST_HAS_DOH dot=$DNSDIST_HAS_DOT doq=$DNSDIST_HAS_DOQ con=$DNSDIST_HAS_CONSOLE"
dnsdist_refresh_caps
[ "$(engine_cap can_doq)" = "no" ] && [ "$DNSDIST_HAS_DOQ" = "yes" ] && ok "DNSDIST_HAS_DOQ=yes recorded while can_doq=no until DoQ listener exists" || bad "can_doq/DNSDIST_HAS_DOQ"

cat > "$WORK/fake-old" <<'EOF'
#!/bin/sh
case "$1" in
--version) echo "dnsdist 1.6.1 (Lua 5.3)"
           echo "Enabled features: dns-over-https(DOH) dns-over-tls(gnutls openssl) libsodium";;
esac
EOF
chmod +x "$WORK/fake-old"
rc=0; DNSDIST_BIN="$WORK/fake-old" dnsdist_probe_capabilities || rc=$?
[ "$rc" != "0" ] && ok "1.6.1 (jammy) отвергнут — нет исходящего DoT/DoH" || bad "1.6.1 принят!"

cat > "$WORK/fake-noble" <<'EOF'
#!/bin/sh
case "$1" in
--version) echo "dnsdist 1.8.3 (Lua 5.4)"
           echo "Enabled features: dns-over-tls(gnutls openssl) libsodium";;
esac
EOF
chmod +x "$WORK/fake-noble"
rc=0; DNSDIST_BIN="$WORK/fake-noble" dnsdist_probe_capabilities || rc=$?
[ "$rc" != "0" ] && ok "1.8.3 (noble, без DoH) отвергнут" || bad "1.8.3 принят!"

DNSDIST_BIN=dnsdist

echo
echo "== 12. кодовые имена репозитория =="
OS_VERSION_ID="22.04" OS_CODENAME="jammy"; [ "$(dnsdist_repo_suites | head -1)" = "jammy" ] && ok "22.04 → jammy" || bad "22.04"
OS_VERSION_ID="24.04" OS_CODENAME="noble";  [ "$(dnsdist_repo_suites | head -1)" = "noble" ] && ok "24.04 → noble" || bad "24.04"
OS_VERSION_ID="26.04" OS_CODENAME="resolute"
out=$(dnsdist_repo_suites | tr '\n' ' ')
[ "$out" = "resolute noble jammy " ] && ok "26.04 → resolute, затем деградация: $out" || bad "26.04: $out"
[ "$(dnsdist_repo_line)" = "20" ] && ok "линия репозитория 20 (dnsdist 2.0.x)" || bad "линия: $(dnsdist_repo_line)"


echo
echo "== 13. инъекция в Lua: враждебные значения не рвут строку =="
cat > "$WORK/luacheck.py" <<'LUACHECK'
# -*- coding: utf-8 -*-
"""Грубая проверка Lua-синтаксиса без интерпретатора Lua:
   строки в одинарных кавычках с учётом \\-экранирования + баланс скобок.
   Ловит ровно тот класс ошибок, ради которого существует dnsdist_lua_q."""
import sys

def check(path):
    src = open(path, encoding="utf-8").read()
    out = []
    i, n = 0, len(src)
    depth = {"(": 0, "{": 0}
    line = 1
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1; i += 1; continue
        if c == "-" and src[i:i+2] == "--":
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if c in "'\"":
            q = c
            i += 1
            closed = False
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == "\n":
                    break
                if src[i] == q:
                    closed = True
                    i += 1
                    break
                i += 1
            if not closed:
                out.append("строка %d: незакрытый строковый литерал %s" % (line, q))
            continue
        if c in "({":
            depth[c] += 1
        elif c == ")":
            depth["("] -= 1
            if depth["("] < 0:
                out.append("строка %d: лишняя )" % line)
        elif c == "}":
            depth["{"] -= 1
            if depth["{"] < 0:
                out.append("строка %d: лишняя }" % line)
        i += 1
    if depth["("] != 0:
        out.append("несбалансированные (): %+d" % depth["("])
    if depth["{"] != 0:
        out.append("несбалансированные {}: %+d" % depth["{"])
    return out

rc = 0
for p in sys.argv[1:]:
    errs = check(p)
    if errs:
        rc = 1
        print("  [FAIL] %s" % p)
        for e in errs:
            print("         " + e)
    else:
        print("  [ OK ] %s — литералы закрыты, скобки сбалансированы" % p)
sys.exit(rc)
LUACHECK

Q="'"; BS='\'
echo '{}' > "$GODNS_CONFIG"
config_set domain "dns.example.ru"
config_set doh_path "/Xk3n2p8Qv7"
config_set console "yes"
config_set upstreams "cloudflare|dot|1.1.1.1|853|one.one.one.one;google|doh|8.8.8.8|443|dns.google|/dns-query"
config_set cert_fullchain "/etc/godns/cert/it${Q}s${BS}odd/fullchain.pem"
config_set cert_key "/etc/godns/cert/a${BS}${Q}b/privkey.pem"
config_set acl "0.0.0.0/0,::/0,10.0.0.0/8"
dnsdist_render_config "$WORK/hostile.conf" >/dev/null
grep -n "addDOHLocal" "$WORK/hostile.conf" | sed 's/^/     /'
if python3 "$WORK/luacheck.py" "$WORK/hostile.conf"; then
  ok "враждебные пути экранированы, Lua цел"
else
  bad "враждебные пути порвали Lua"
fi

# Тот же контроль на трёх штатных конфигурациях.
config_set cert_fullchain "$GODNS_CERT_DIR/fullchain.pem"
config_set cert_key "$GODNS_CERT_DIR/privkey.pem"
for combo in "fastest yes" "roundrobin no" "roundrobin yes"; do
  set -- $combo
  config_set policy "$1"; config_set cache "$2"
  dnsdist_render_config "$WORK/c_$1_$2.conf" >/dev/null
  if python3 "$WORK/luacheck.py" "$WORK/c_$1_$2.conf" >/dev/null; then
    ok "конфиг policy=$1 cache=$2 синтаксически цел"
  else
    bad "конфиг policy=$1 cache=$2"
  fi
done


echo
echo "== 14. мост «каталог провайдеров → запись апстрима» =="
# На bash 4 (Ubuntu) поднимаем НАСТОЯЩИЙ lib/providers.sh. На bash 3.2 (macOS)
# он не стартует, поэтому три его точки доступа подменяются заглушками,
# читающими те же самые строки каталога прямо из файла: проверяется наш
# разбор, а данные при этом живые.
if [ "${BASH_VERSINFO[0]:-0}" -ge 4 ] && [ -r "$REPO/lib/providers.sh" ]; then
  # shellcheck source=/dev/null
  . "$REPO/lib/providers.sh"
  echo "     каталог: настоящий lib/providers.sh"

  echo
  echo "== свои апстримы (bash 4, настоящий каталог) =="
  # Свои записи живут в config.json и вливаются в ТУ ЖЕ таблицу. Каждая
  # проверка ниже — граница, которую панель или тест обойдут мимо меню.
  _cu_saved=$(config_get custom_upstreams "" 2>/dev/null) || _cu_saved=""
  _ids_saved=$(config_get upstream_ids "" 2>/dev/null) || _ids_saved=""
  _ups_saved=$(config_get upstreams "" 2>/dev/null) || _ups_saved=""
  config_set custom_upstreams "" >/dev/null 2>&1; prov_reload
  _n0=$(prov_count)
  cu_add() { prov_custom_add "$@" >/dev/null 2>&1 && printf '%s' "$PROV_CUSTOM_LAST_ID"; }
  a=$(cu_add dot 1.1.1.1 853 one.one.one.one "" "Свой DoT") ; prov_reload
  b=$(cu_add doh 8.8.8.8 "" dns.google "" "Свой DoH");     prov_reload
  c=$(cu_add plain 10.0.0.53 "" "" "" "Свой обычный");     prov_reload
  [ "$a" = "custom-one-one-one-one" ] && ok "dot добавлен, id из имени" || bad "dot add: [$a]"
  [ "$b" = "custom-dns-google" ] && ok "doh добавлен, порт 443 по умолчанию" || bad "doh add: [$b]"
  [ "$c" = "custom-10-0-0-53" ] && ok "plain добавлен, id из адреса" || bad "plain add: [$c]"
  [ "$(prov_custom_count)" = "3" ] && ok "в таблице три своих" || bad "custom_count: $(prov_custom_count)"
  [ "$(prov_count)" = "$((_n0 + 3))" ] && ok "каталог вырос ровно на три" || bad "prov_count"
  [ "$(prov_field "$b" doh_url)" = "https://dns.google/dns-query" ] && ok "doh: URL собран из имени и пути" || bad "doh_url: $(prov_field "$b" doh_url)"
  [ "$(prov_field "$c" proto)" = "plain" ] && ok "plain: протокол в поле записи" || bad "plain proto"
  # отказы — каждый обязан отказать И ничего не записать
  _before=$(config_get custom_upstreams "")
  cu_add dot dns.google 853 dns.google "" x >/dev/null   && bad "имя вместо IP принято"      || ok "имя вместо IP отвергнуто"
  cu_add quic 1.1.1.1 853 x "" x >/dev/null              && bad "чужой протокол принят"      || ok "чужой протокол отвергнут"
  cu_add dot 1.1.1.1 853 one.one.one.one "" again >/dev/null && bad "дубль принят"          || ok "дубль по диску отвергнут"
  # Живой сервер: то же имя, другой адрес (round-robin у резолвера) —
  # это тот же апстрим, а не новый.
  cu_add doh 8.8.4.4 443 dns.google "" again2 >/dev/null && bad "дубль по имени принят (другой IP)" || ok "дубль по имени отвергнут при другом IP"
  # А другой порт у того же имени — уже другой апстрим (нестандартный DoT).
  cu_add dot 1.1.1.1 8853 one.one.one.one "" other >/dev/null && ok "то же имя, другой порт — отдельная запись" || bad "другой порт отвергнут как дубль"
  prov_reload; prov_custom_remove "custom-one-one-one-one-2" >/dev/null 2>&1; prov_reload
  cu_add doh 9.9.9.9 443 dns.quad9.net '/{id}' x >/dev/null && bad "шаблон в пути принят"  || ok "шаблон {id} отвергнут"
  cu_add doh 9.9.9.9 443 9.9.9.9 /dns-query x >/dev/null && bad "IP вместо имени в SNI принят" || ok "IP вместо имени в SNI отвергнут"
  cu_add dot 1.0.0.1 99999 one.one.one.one "" x >/dev/null && bad "порт 99999 принят"     || ok "порт вне диапазона отвергнут"
  [ "$(config_get custom_upstreams "")" = "$_before" ] && ok "ни один отказ ничего не записал" || bad "отказ оставил след в config"
  # предел
  _k=0; while [ "$(prov_custom_count)" -lt 8 ]; do _k=$((_k + 1)); cu_add plain "10.9.9.${_k}" "" "" "" "n${_k}" >/dev/null; prov_reload; done
  cu_add plain 10.9.9.99 "" "" "" over >/dev/null && bad "девятый свой принят" || ok "предел в 8 своих держится"
  # группы: свои — последними, split_custom = число записей каталога
  _tail=$(prov_menu_ids | tail -n "$(prov_custom_count)" | grep -vc '^custom-' || true)
  [ "${_tail:-1}" = "0" ] && ok "свои стоят последней группой" || bad "в хвосте меню не только свои"
  [ "$(prov_menu_split_custom)" = "$_n0" ] && ok "граница группы своих = размер каталога" || bad "split_custom: $(prov_menu_split_custom) vs $_n0"
  [ "$(prov_menu_ids | wc -l | tr -d ' ')" = "$(prov_count)" ] && ok "меню показывает все записи" || bad "меню теряет записи"
  # записи движка — протокол у КАЖДОЙ свой
  engine_upstreams_store "cloudflare,$a,$b,$c" >/dev/null 2>&1 || bad "store смешанного набора"
  _recs=$(config_get upstreams "")
  printf '%s' "$_recs" | grep -q "${a}|dot|1.1.1.1|853|one.one.one.one" && ok "запись dot" || bad "запись dot: $_recs"
  printf '%s' "$_recs" | grep -q "${b}|doh|8.8.8.8|443|dns.google|/dns-query" && ok "запись doh с путём" || bad "запись doh: $_recs"
  printf '%s' "$_recs" | grep -q "${c}|plain|10.0.0.53|53||" && ok "запись plain без SNI и пути" || bad "запись plain: $_recs"
  # каталог со своими внутри проходит собственную самопроверку
  prov_selftest >/dev/null 2>&1 && ok "prov_selftest молчит при своих записях" || bad "prov_selftest ругается на свои"
  # удаление
  prov_custom_remove "$c" && ok "plain удалён" || bad "remove"
  prov_reload
  prov_exists "$c" && bad "удалённый всё ещё в таблице" || ok "удалённого нет в таблице"
  printf '%s' "$(config_get custom_upstreams "")" | grep -q "^${c}|\|;${c}|" && bad "удалённый остался в config" || ok "удалённого нет в config"
  prov_custom_remove "custom-nope" >/dev/null 2>&1 && bad "удаление несуществующего = успех" || ok "удаление несуществующего отказывает"
  # восстановить состояние
  config_set custom_upstreams "$_cu_saved" >/dev/null 2>&1
  config_set upstream_ids "$_ids_saved" >/dev/null 2>&1
  config_set upstreams "$_ups_saved" >/dev/null 2>&1
  prov_reload
  unset -f cu_add
else
  CAT="$WORK/catalog.txt"
  grep -E '^[a-z0-9][a-z0-9-]*\|[^|]*\|[^|]*\|[^|]*\|[0-9]*\|(https://|-)' \
      "$REPO/lib/providers.sh" > "$CAT" || true
  echo "     каталог: строки из lib/providers.sh через заглушки ($(grep -c . "$CAT" | tr -d ' ') шт.)"
  _row() { grep -m1 "^${1}|" "$CAT" 2>/dev/null || true; }
  prov_field() {
    local row idx
    row=$(_row "$1"); [ -n "$row" ] || { printf ''; return 0; }
    case "$2" in
      id) idx=1;; name_ru) idx=2;; name_en) idx=3;; dot_host) idx=4;;
      dot_port) idx=5;; doh_url) idx=6;; ipv4) idx=7;; ipv6) idx=8;;
      filter) idx=9;; privacy) idx=10;; account) idx=11;; region) idx=12;;
      *) printf ''; return 0;;
    esac
    printf '%s' "$(printf '%s' "$row" | cut -d'|' -f"$idx")"
    return 0
  }
  prov_dot_hostname() { prov_field "$1" dot_host; }
  prov_upstream_doh() {
    local u; u=$(prov_field "$1" doh_url)
    case "$u" in -|'') printf '' ;; *) printf '%s' "$u" ;; esac
    return 0
  }
fi

r=$(engine_upstream_record cloudflare dot 2>/dev/null) || r=""
[ "$r" = "cloudflare|dot|1.1.1.1|853|one.one.one.one|" ] && ok "cloudflare/dot" || bad "cloudflare/dot = $r"
r=$(engine_upstream_record cloudflare doh 2>/dev/null) || r=""
[ "$r" = "cloudflare|doh|1.1.1.1|443|cloudflare-dns.com|/dns-query" ] && ok "cloudflare/doh" || bad "cloudflare/doh = $r"
r=$(engine_upstream_record cloudflare dot 6 2>/dev/null) || r=""
[ "$r" = "cloudflare|dot|2606:4700:4700::1111|853|one.one.one.one|" ] && ok "IPv6-вариант" || bad "v6 = $r"
r=$(engine_upstream_record controld-p0 doh 2>/dev/null) || r=""
case "$r" in *"|/p0") ok "Control D: нештатный путь /p0 сохранён" ;; *) bad "controld = $r" ;; esac
r=$(engine_upstream_record libredns-noads doh 2>/dev/null) || r=""
case "$r" in *"|/noads") ok "LibreDNS NoAds: путь /noads сохранён" ;; *) bad "libredns-noads doh = $r" ;; esac
r=$(engine_upstream_record libredns-noads dot 2>/dev/null) || r=""
case "$r" in *"|854|"*|*"noads.libredns.gr"*) ok "LibreDNS NoAds dot: нештатный порт/хост учтён" ;; *) bad "libredns-noads dot = $r" ;; esac

# Шаблон в адресе (опечатка в записи каталога) обязан быть отбит ДО того,
# как доедет до конфига: dnsdist уронит службу «недопустимым именем
# сертификата», и разбираться оператор будет долго. Проверяем на
# синтетической записи, а не на настоящем провайдере: раньше здесь стоял
# nextdns, а когда его убрали из каталога, тест начал проходить просто
# потому, что такого id больше нет.
# Заглушки каталога — в подоболочке, чтобы не пережить проверку.
#
# ТРОЕ ГРАБЛЕЙ подряд, и все про молчание. (1) Заглушки ставились в
# текущей оболочке, а модуль возвращался через `source`, который под
# `set -euo pipefail` отдавал ненулевой код — файл умирал здесь, не
# напечатав ни строки. (2) Синтаксическая ошибка ВНУТРИ `$( )` убивала
# только подстановку, а внешний `|| r=""` её проглатывал. (3) Заглушки
# отвечали не на те вопросы: engine_upstream_record спрашивает `ipv4` и
# зовёт prov_dot_hostname, а не `dot_host`, — запись не собиралась по
# отсутствию адреса, и «шаблон отбит» доказывало ровно ничего.
#
# Отсюда положительный контроль: без него «пусто» неотличимо от «не
# запускалось». Именно он и поймал третьи грабли.
_ctl=$( (
          prov_exists() { return 0; }
          prov_dot_hostname() { printf 'ok.example.invalid'; }
          prov_field() {
              if   [ "$2" = ipv4 ];     then printf '10.0.0.1'
              elif [ "$2" = dot_port ]; then printf '853'
              fi
              return 0
          }
          engine_upstream_record probe dot 2>/dev/null
        ) ) || _ctl=""
if [ -n "$_ctl" ]; then
    ok "заглушки каталога работают (контроль дал запись)"
else
    bad "заглушки каталога НЕ работают — проверка шаблона ничего не доказывает"
fi
_bad=$( (
          prov_exists() { return 0; }
          prov_dot_hostname() { printf '{id}.example.invalid'; }
          prov_field() {
              if   [ "$2" = ipv4 ];     then printf '10.0.0.1'
              elif [ "$2" = dot_port ]; then printf '853'
              fi
              return 0
          }
          engine_upstream_record probe dot 2>/dev/null
        ) ) || _bad=""
[ -z "$_bad" ] && ok "шаблон в адресе: запись не собрана" || bad "шаблон собрался: $_bad"

# Весь каталог целиком → конфиг → Lua цел.
recs=""
while IFS='|' read -r pid _rest; do
  [ -n "$pid" ] || continue
  case "$pid" in '#'*) continue ;; esac
  r=$(engine_upstream_record "$pid" dot 2>/dev/null) || r=""
  if [ -n "$r" ]; then recs="${recs:+$recs;}$r"; fi
done < <(if declare -F prov_list_ids >/dev/null 2>&1; then prov_list_ids; else cut -d'|' -f1 "$WORK/catalog.txt"; fi)

want=$(printf '%s' "$recs" | tr ';' '\n' | grep -c . | tr -d ' ')
config_set policy roundrobin
config_set cache yes
config_set console no
config_set upstreams "$recs"
dnsdist_render_config "$WORK/catalog.conf" >/dev/null
got=$(grep -c '^newServer' "$WORK/catalog.conf" | tr -d ' ')
if [ "$got" = "$want" ] && [ "$want" -ge 15 ]; then
  ok "весь каталог ($want провайдеров) доехал до конфига"
else
  bad "доехало $got из $want"
fi
if python3 "$WORK/luacheck.py" "$WORK/catalog.conf" >/dev/null; then
  ok "конфиг из всего каталога синтаксически цел"
else
  bad "конфиг из всего каталога"
fi

echo
echo "== 14. живое наблюдение: разбор вывода консоли dnsdist =="
#
# Фикстуры — НАСТОЯЩИЙ вывод dnsdist 2.1.1, снятый с работающего демона
# с тремя DoT/DoH-апстримами. Это не выдумка «как оно примерно выглядит»:
# три вещи здесь контринтуитивны и без живого прогона были бы угаданы неверно.
#   1. Колонка Lat у showServers пуста («-»), а число лежит в колонке TCP —
#      потому что Lat считает ТОЛЬКО UDP-ответы, а у goDNS все апстримы
#      DoT/DoH, то есть TCP. Наивный разбор показал бы «задержки нет».
#   2. Длинное имя ПЕРЕПОЛНЯЕТ свою колонку и сдвигает вправо всё
#      остальное: у `nonexistent-zzz-qqq.example.` (28 символов при
#      ширине 25) Type уезжает со 114-й позиции на 117-ю.
#   3. У строк-запросов колонка Server ПУСТАЯ, поэтому разбор по пробелам
#      съезжает на колонку и приписывает запросу чужой апстрим.
#
cat > "$WORK/fx_servers.txt" <<'FXSRV'
#   Name                 Address                                      State     Qps    Qlim        Ord         Wt    Queries   Drops Drate   Lat   TCP Outstanding Pools
0   cloudflare           1.1.1.1:853                                     up     2.0       0          1          1          6       0   0.0     -  11.3           0 
1   quad9                9.9.9.9:853                                     up     1.0       0          1          1          6       0   0.0     -  12.9           2 
2   google               8.8.8.8:443                                    down     1.0       0          1          1          5       0   0.0     -   5.6           0 
All                                                                             4.0                                       17       0
FXSRV

cat > "$WORK/fx_stats.txt" <<'FXST'
acl-drops                          	          0    latency-tcp-avg100                 	          0.0
cache-hits                         	        812    latency-tcp-avg1000                	          0.0
cache-misses                       	        418    latency0-1                         	          1
downstream-timeouts                	          3    queries                            	       1230
frontend-nxdomain                  	          9    responses                          	       1230
servfail-responses                 	          2    rule-drop                          	          0
FXST

# Лента: переполненное имя, ответ из кэша, запрос БЕЗ ответа (давний —
# значит настоящая потеря, а не «ещё в полёте»), NXDOMAIN и NODATA.
cat > "$WORK/fx_feed.txt" <<'FXFD'
Time    Client                                          Protocol     Server       ID    Name                      Type  Lat.   TC RD AA Rcode
-219.2  127.0.0.1:63954                                 DoUDP                     7309  nonexistent-zzz-qqq.example. A               RD    Question
-219.0  127.0.0.1:63954                                 DoT          9.9.9.9:853  7309  nonexistent-zzz-qqq.example. A     191.9     RD    Non-Existent domain
-160.0  203.0.113.77:41000                              DoH                       4242  lost.example.com.         A               RD    Question
-136.9  198.51.100.9:5300                               DoT                       54199 u1-13800.example.com.     A               RD    Question
-136.7  198.51.100.9:5300                               DoT          1.1.1.1:853  54199 u1-13800.example.com.     A     199.7     RD    No Error. 0 answers
-12.4   127.0.0.1:64972                                 DoUDP                     37948 example.com.              A               RD    Question
-12.4   127.0.0.1:64972                                 -            Cache        37948 example.com.              A     0.0       RD    No Error. 2 answers
FXFD

# Заглушка t() из lib/engine.sh печатает САМ КЛЮЧ, а ключ длиннее колонки
# и обрезается многоточием — тест проверял бы обрезку, а не разбор. Даём
# короткие подписи, как в настоящей локали.
t() {
  case "$1" in
    mon_cache_word) printf 'кэш' ;;
    mon_noanswer)   printf 'нет отв.' ;;
    mon_inflight)   printf '…' ;;
    mon_q_up)       printf 'апстрим' ;;
    *)              printf '%s' "$1" ;;
  esac
  return 0
}

mon_render() {   # <ширина> <строк>
  {
    printf '@@GODNS labels\n'
    dnsdist_mon_labels 2
    printf '@@GODNS servers\n'; cat "$WORK/fx_servers.txt"
    printf '@@GODNS stats\n';   cat "$WORK/fx_stats.txt"
    printf '@@GODNS feed\n';    cat "$WORK/fx_feed.txt"
  } | python3 "$REPO/lib/monitor.py" --width "$1" --rows "$2"
}

# Голый текст без управляющих последовательностей — по нему и проверяем.
mon_plain() { mon_render "$1" "$2" | python3 -c "
import re,sys
a=re.compile('\033\\\\[[0-9;]*[A-Za-z]')
sys.stdout.write('\n'.join(a.sub('',l).rstrip() for l in sys.stdin.read().splitlines()))
"; }

scr=$(mon_plain 78 12)

# ── ширина: требование заказчика — влезать в 80 колонок ────────────────
overflow=$(printf '%s\n' "$scr" | python3 -c "
import sys
print(sum(1 for l in sys.stdin.read().splitlines() if len(l) > 78))
")
[ "$overflow" = "0" ] && ok "экран влезает в 78 колонок (ни одной длинной строки)" \
                      || bad "строк шире 78: $overflow"

# ── апстримы ───────────────────────────────────────────────────────────
printf '%s\n' "$scr" | grep -qE '^  cloudflare +1\.1\.1\.1:853 +up' \
  && ok "апстрим: имя, адрес и состояние на месте" || bad "строка апстрима"
printf '%s\n' "$scr" | grep -q '11.3' \
  && ok "задержка взята из колонки TCP (Lat у DoT-апстрима всегда «-»)" \
  || bad "задержка апстрима не найдена — разбор упал на колонке Lat"
printf '%s\n' "$scr" | grep -qE '^  google .*down' \
  && ok "лежащий апстрим показан как down" || bad "состояние down"
printf '%s\n' "$scr" | grep -qE '^  All' \
  && bad "итоговая строка «All» уехала в таблицу апстримов" \
  || ok "итоговая строка «All» отброшена"

# ── лента ──────────────────────────────────────────────────────────────
# Главная регрессия: переполненное имя не должно ломать разбор соседей.
printf '%s\n' "$scr" | grep -q 'NXDOMAIN' \
  && ok "«Non-Existent domain» → NXDOMAIN" || bad "NXDOMAIN"
printf '%s\n' "$scr" | grep -q 'NODATA' \
  && ok "«No Error. 0 answers» → NODATA (это не то же самое, что NOERROR)" || bad "NODATA"
printf '%s\n' "$scr" | grep -qE 'nonexistent-zzz.*quad9 +191\.9' \
  && ok "переполненное имя: апстрим и задержка разобраны верно" \
  || bad "разбор поехал на длинном имени"
printf '%s\n' "$scr" | grep -qE 'example\.com.*кэш +0\.0' \
  && ok "ответ из кэша помечен как кэш, апстрим не назван" || bad "строка кэша"
printf '%s\n' "$scr" | grep -q 'нет отв.' \
  && ok "давний запрос без ответа показан как потерянный" || bad "запрос без ответа"
printf '%s\n' "$scr" | grep -qE '198\.51\.100\.9 +u1-13800' \
  && ok "клиент показан без порта, запрос и ответ склеены в одну строку" \
  || bad "склейка запрос+ответ"
n=$(printf '%s\n' "$scr" | grep -cE '^  [0-9][0-9]:[0-9][0-9]:[0-9][0-9] ') || n=0
[ "$n" = "4" ] && ok "четыре обмена из семи строк колец — по одной строке на обмен" \
              || bad "обменов в ленте: $n (ожидалось 4)"

# ── счётчики ───────────────────────────────────────────────────────────
printf '%s\n' "$scr" | grep -q '812' && ok "попадания в кэш из dumpStats" || bad "cache-hits"
printf '%s\n' "$scr" | grep -q '66%' && ok "доля попаданий посчитана (812/1230)" || bad "доля кэша"
printf '%s\n' "$scr" | grep -q '1 230' && ok "большие числа разделены на разряды" || bad "разряды"

# ── широкий терминал ───────────────────────────────────────────────────
scr2=$(mon_plain 110 6)
printf '%s\n' "$scr2" | grep -q 'DoUDP' \
  && ok "на широком экране добавляется колонка протокола клиента" || bad "колонка протокола"
overflow=$(printf '%s\n' "$scr2" | python3 -c "
import sys
print(sum(1 for l in sys.stdin.read().splitlines() if len(l) > 110))
")
[ "$overflow" = "0" ] && ok "широкий экран тоже не выходит за свою ширину" || bad "переполнение на 110"

# ── пустые данные не должны валить экран ───────────────────────────────
empty=$({ printf '@@GODNS labels\n'; dnsdist_mon_labels 2;
          printf '@@GODNS servers\n@@GODNS stats\n@@GODNS feed\n'; } \
        | python3 "$REPO/lib/monitor.py" --width 78 --rows 8) || empty=""
[ -n "$empty" ] && ok "консоль молчит → экран рисуется, а не падает" || bad "пустой ввод уронил экран"

echo
echo "== 15. живое наблюдение: помощники движка =="
w=$(dnsdist_mon_width);  case "$w" in ''|*[!0-9]*) bad "ширина: [$w]" ;; *) ok "ширина терминала: $w" ;; esac
r=$(dnsdist_mon_rows 3); [ "$r" -ge 4 ] && ok "строк ленты: $r (не меньше четырёх)" || bad "строк ленты: $r"
n=$(dnsdist_mon_upstream_count); [ "$n" -ge 1 ] && ok "апстримов в конфиге: $n" || bad "счёт апстримов: $n"
# ГРАБЛИ: `dnsdist_mon_labels | grep -q` рвёт трубу — grep выходит на первой
# строке, printf получает SIGPIPE и печатает «write error». Берём вывод целиком.
labels=$(dnsdist_mon_labels 2)
printf '%s\n' "$labels" | grep -q '^title=' && ok "подписи экрана уходят секцией labels" || bad "labels"
# Цвет обязан приехать НАСТОЯЩИМ управляющим байтом, а не текстом «\033[2m»:
# в lib/common.sh это литеральная строка, и без %b вёрстка рассыпается.
printf '%s\n' "$labels" | grep -q "^c_dim=$(printf '\033')" \
  && ok "цвета развёрнуты в управляющие байты (%b, не %s)" || bad "цвета приехали текстом"
case "$(dnsdist_query_log_where)" in
  *journalctl*|*tail*) ok "подсказка «куда смотреть»: $(dnsdist_query_log_where)" ;;
  *) bad "подсказка про лог пуста" ;;
esac
# Без консоли состояние обязано быть «неизвестно», а не выдуманное «выкл».
DNSDIST_CONF_SAVE="$DNSDIST_CONF"; DNSDIST_CONF="$WORK/nosuch.conf"
s=$(dnsdist_query_log_state 2>/dev/null) || true
[ "$s" = "unknown" ] && ok "без консоли состояние лога — «неизвестно», а не выдумка" || bad "состояние без консоли: [$s]"
DNSDIST_CONF="$DNSDIST_CONF_SAVE"

# ── Смена набора обязана менять КАНОНИЧЕСКИЕ записи ────────────────────
# ГРАБЛИ, стоившие дороже всех: движок рендерит только из строки
# `id|proto|host|port|sni|path`. Веб-панель меняла один upstream_ids,
# рапортовала «апстримы применены» — и резолвер продолжал ходить в СТАРЫЙ
# набор. Поймано живым прогоном: панель показывала три апстрима, dnsdist
# держал четыре, включая убранный. Ни один инструмент статической проверки
# такое не видит: обе величины существуют, обе строки, формат разный.
echo
echo "── общая сборка канонических записей ──"
UPS_CFG="$WORK/ups.json"
GODNS_CONFIG_SAVE="${GODNS_CONFIG:-}"
export GODNS_CONFIG="$UPS_CFG"
printf '{"lang":"ru"}\n' > "$UPS_CFG"

skipped=$(engine_upstreams_store "cloudflare,google,quad9-unfiltered") && rc=0 || rc=1
[ "$rc" -eq 0 ] && ok "сборка записей прошла" || bad "сборка записей не прошла"
n=$(config_get upstreams "" | tr ';' '\n' | grep -c . || true); n="${n:-0}"
[ "$n" -eq 3 ] && ok "записей ровно три" || bad "записей: $n (ждали 3)"

# Главное: убираем один — обязаны измениться ОБЕ величины.
engine_upstreams_store "cloudflare,google" >/dev/null || bad "повторная сборка не прошла"
ids=$(config_get upstream_ids "")
n=$(config_get upstreams "" | tr ';' '\n' | grep -c . || true); n="${n:-0}"
[ "$ids" = "cloudflare,google" ] && ok "список идентификаторов обновился" || bad "ids: [$ids]"
[ "$n" -eq 2 ] && ok "канонические записи обновились вслед за списком" \
    || bad "записей: $n (ждали 2) — набор в конфиге разъехался со списком"
if config_get upstreams "" | grep -q 'quad9'; then bad "убранный апстрим остался в записях"; else ok "убранный апстрим исчез из записей"; fi

# ГРАБЛИ: в upstream_ids писался СЫРОЙ список, включая отброшенных. Панель
# показывала апстрим выбранным, а dnsdist его не знал, и расхождение само
# себя поддерживало: сохранённый список уходил в следующее «Применить».
engine_upstream_record() {
    case "$1" in
        cloudflare) printf 'cloudflare|dot|1.1.1.1|853|one.one.one.one|' ;;
        google)     printf 'google|dot|8.8.8.8|853|dns.google|' ;;
        *) return 1 ;;
    esac
}
config_set upstream_ids "" >/dev/null; config_set upstreams "" >/dev/null
skipped=$(engine_upstreams_store "cloudflare,нетакого,google") && rc=0 || rc=1
[ "$rc" -eq 0 ] && ok "набор с одним негодным принят" || bad "набор с негодным отвергнут целиком"
[ "$skipped" = "нетакого" ] && ok "негодный назван в пропущенных" \
    || bad "пропущенные: [$skipped] (ждали «нетакого»)"
ids=$(config_get upstream_ids "")
[ "$ids" = "cloudflare,google" ] && ok "в список идентификаторов негодный НЕ попал" \
    || bad "upstream_ids: [$ids] — в конфиг попал неприменённый апстрим"
n=$(config_get upstreams "" | tr ';' '\n' | grep -c . || true); n="${n:-0}"
[ "$n" -eq 2 ] && ok "записей ровно две" || bad "записей: $n (ждали 2)"

# Ни одного годного — состояние не трогаем.
before=$(config_get upstreams "")
engine_upstreams_store "нетакогоid" >/dev/null 2>&1 && bad "мусорный набор принят" \
    || ok "набор без единого годного отвергнут"
[ "$(config_get upstreams "")" = "$before" ] \
    && ok "при отказе прежние записи не тронуты" || bad "записи затёрты при отказе"

export GODNS_CONFIG="$GODNS_CONFIG_SAVE"

# ── Проверка живости апстримов настроена ───────────────────────────────
# ГРАБЛИ, найденные по журналу живого сервера: настроек не было вовсе, и
# действовали умолчания dnsdist — проверка каждую секунду и «down» после
# ОДНОЙ неудачи. Для DoT это TLS-рукопожатие к каждому апстриму ежесекундно;
# в логе накопилось 10 721 строка «Marking downstream …», по 12 метаний в
# минуту, и все четыре апстрима падали ОДНОВРЕМЕННО. Когда внизу все —
# запросам некуда идти, и клиент получает SERVFAIL на исправных апстримах.
echo
echo "── проверка живости апстримов ──"
grep -q 'maxCheckFailures=' "$WORK/b.conf" \
    && ok "терпимость к неудачам задана явно" \
    || bad "maxCheckFailures не задан — умолчание 1, апстрим падает от одной потери"
if grep -oE 'maxCheckFailures=[0-9]+' "$WORK/b.conf" | head -1 | grep -qE '=([2-9]|[1-9][0-9])'; then
    ok "порог больше единицы"
else
    bad "maxCheckFailures=1 — ровно то умолчание, из-за которого апстримы метались"
fi
grep -q 'checkInterval=' "$WORK/b.conf" \
    && ok "интервал проверки задан явно" \
    || bad "checkInterval не задан — умолчание 1 с, TLS-рукопожатие каждую секунду"
grep -q 'rise=' "$WORK/b.conf" \
    && ok "подъём требует не одной удачи" || bad "rise не задан"
grep -q 'checkTimeout=' "$WORK/b.conf" \
    && ok "таймаут проверки задан" || bad "checkTimeout не задан — умолчание 1 с мало для DoT"

# ── плоский Do53-слушатель уступает чужому резолверу ────────────────────
# ГРАБЛИ (отчёт пользователя): на сервере уже жил Unbound на 127.0.0.1:53.
# `--check-config` сокеты не открывает — проверка проходила, а служба
# падала на старте «Address already in use», и автоустановка не
# завершалась при полностью исправных DoH/DoT. Каждый случай — в
# подоболочке: заглушки не должны пережить свою проверку.
echo
echo "== плоский Do53: конфликт с чужим резолвером =="

_do53_case() {  # <имя-кейса> печатает итоговый plain_listen
    local mode="$1"
    (
        case "$mode" in
            foreign)
                _dnsdist_do53_owner() {
                    case "$1" in 127.0.0.1) printf 'unbound (pid=111)' ;; esac
                    return 0
                }
                ss() { :; } ;;
            ours)
                _dnsdist_do53_owner() {
                    case "$1" in 127.0.0.1) printf 'dnsdist (pid=100)' ;; esac
                    return 0
                }
                systemctl() { printf '100\n'; }
                ss() { :; } ;;
            wildcard)
                _dnsdist_do53_owner() { printf 'dnsmasq (pid=222)'; return 0; }
                ss() {
                    printf 'udp UNCONN 0 0 0.0.0.0:53 0.0.0.0:* users:(("dnsmasq",pid=222,fd=4))\n'
                } ;;
            free)
                _dnsdist_do53_owner() { :; }
                ss() { :; } ;;
            allbusy)
                _dnsdist_do53_owner() { printf 'unbound (pid=111)'; return 0; }
                ss() { :; } ;;
        esac
        if [ -n "${_DO53_SHOW:-}" ]; then
            # Причина отказа — это ВЫВОД функции, и в обычном режиме он
            # намеренно гасится. Для проверки «названа ли причина» его
            # надо пропустить наружу.
            dnsdist_resolve_plain_listen 2>&1
        else
            dnsdist_resolve_plain_listen >/dev/null 2>&1
            config_get plain_listen "по-умолчанию"
        fi
    )
}

# То же, но отдаёт САМ ВЫВОД: нужен там, где итоги разных веток совпадают
# (wildcard и «весь loopback занят» оба дают none) и различить их можно
# только по названной причине.
_do53_case_verbose() {
    _DO53_SHOW=1 _do53_case "$1" || true
}

# «Ключа нет» и «ключ пуст» — разные состояния: config_set с пустым
# значением создаёт ключ, и config_get отдаёт пустоту вместо умолчания.
# Чистая установка — это именно ОТСУТСТВИЕ ключа.
_do53_reset() {
    python3 - "$GODNS_CONFIG" <<'DELPY'
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    d = {}
d.pop("plain_listen", None)
json.dump(d, open(sys.argv[1], "w"))
DELPY
}

_do53_reset
r=$(_do53_case free)
[ "$r" = "по-умолчанию" ] && ok "свободно: конфиг не трогается" || bad "free: $r"

_do53_reset
r=$(_do53_case foreign)
[ "$r" = "127.0.0.2:53" ] && ok "занято Unbound: переезд на 127.0.0.2 сохранён" || bad "foreign: $r"

_do53_reset
r=$(_do53_case ours)
[ "$r" = "по-умолчанию" ] && ok "занято нашим dnsdist: не трогаем (переустановка)" || bad "ours: $r"

_do53_reset
r=$(_do53_case wildcard)
[ "$r" = "none" ] && ok "чужой wildcard 0.0.0.0:53: слушатель выключен" || bad "wildcard: $r"
# Исход у wildcard и «весь loopback занят» ОДИНАКОВ (none), поэтому одна
# проверка итога не отличает их вовсе: мутация, снёсшая ветку wildcard
# целиком, оставалась зелёной. Проект требует называть причину своим
# именем — её и сверяем.
# Сброс обязателен: предыдущий кейс оставил plain_listen=none, а это уже
# «явный выбор оператора» — функция вышла бы молча, и проверка сравнивала
# бы пустоту, вечно краснея (или, будь условие обратным, вечно зеленея).
_do53_reset
_w_out=$(_do53_case_verbose wildcard)
if printf '%s' "$_w_out" | grep -qE 'do53_wildcard|0\.0\.0\.0'; then
    ok "wildcard назван своим именем, а не «весь loopback занят»"
else
    bad "wildcard: причина не названа" "$(printf '%s' "$_w_out" | tail -2)"
fi

_do53_reset
r=$(_do53_case allbusy)
[ "$r" = "none" ] && ok "весь loopback занят: слушатель выключен, не падаем" || bad "allbusy: $r"

config_set plain_listen "127.0.0.5:53" >/dev/null 2>&1 || true
r=$(_do53_case foreign)
[ "$r" = "127.0.0.5:53" ] && ok "явный выбор оператора уважается" || bad "explicit: $r"
_do53_reset

# Резолвер обязан зваться ИЗ dnsdist_apply до рендера: тесты выше зовут его
# напрямую, поэтому выпадение вызова из apply они не заметят — проверяем
# структурно, по телу функции.
# Комментарии выкидываем: закомментированный вызов — это ОТКЛЮЧЁННЫЙ
# вызов, а страж засчитывал его наравне с настоящим, и мутация `#` перед
# строкой проходила зелёной.
_apply_body=$(sed -n '/^dnsdist_apply()/,/^}/p' "$REPO/lib/engines/dnsdist.sh" \
    | grep -vE '^[[:space:]]*#')
if printf '%s' "$_apply_body" | grep -q 'dnsdist_resolve_plain_listen'; then
    ok "dnsdist_apply зовёт резолвер Do53-конфликта"
else
    bad "dnsdist_apply НЕ зовёт dnsdist_resolve_plain_listen — конфликт с Unbound вернётся"
fi

# ── причины отказа установки названы своими именами ─────────────────────
# ГРАБЛИ: dnsdist_install_fallback печатал «repo.powerdns.com недоступен»
# на ЛЮБОМ провале — в том числе когда репозиторий прекрасно открывался, а
# пакет не встал по несовместимым зависимостям (Ubuntu 26.04: ветки
# resolute нет, деградировали до noble, пакет не подошёл). Оператор шёл
# проверять сеть вместо настоящей причины.
#
# Ключи причин передаются голым словом, поэтому check-str-usage видит лишь
# динамический вызов и проверить их не может. Проверяем здесь.
REASONS=$(grep -oE 'dnsdist_install_fallback[[:space:]]+[a-z0-9_]+' "$REPO/lib/engines/dnsdist.sh" \
          | awk '{print $2}' | sort -u)
n_reasons=$(printf '%s\n' "$REASONS" | grep -c . || true)
if [ "${n_reasons:-0}" -lt 2 ]; then
    bad "причин отказа меньше двух — значит опять одна на все случаи"
else
    miss=""
    while IFS= read -r k; do
        [ -n "$k" ] || continue
        grep -qE "^${k}\b" "$REPO/.i18n-keys/engine.tsv" || miss="${miss} ${k}"
    done <<< "$REASONS"
    if [ -n "$miss" ]; then
        bad "причина отказа без строки перевода:${miss}"
    else
        ok "все ${n_reasons} причины отказа установки переведены"
    fi
fi

echo
echo "== 16. v1.1.0: Bind IPv4/IPv6, multi-user DoH/DoT, filter lists & showRules parser =="
export GODNS_USERS_FILE="$WORK/etc/users.json"
export GODNS_FILTERS_ETC="$WORK/etc/filters"
export GODNS_FILTERS_SOURCES="$GODNS_FILTERS_ETC/sources.json"
export GODNS_FILTERS_LISTS_DIR="$GODNS_FILTERS_ETC/lists"
export GODNS_FILTERS_CUSTOM="$GODNS_FILTERS_ETC/custom.rules"
export GODNS_FILTERS_VAR="$WORK/var/filters"
export GODNS_STATS_DIR="$WORK/var/stats"
export GODNS_STATS_FILE="$GODNS_STATS_DIR/stats.tsv"
export GODNS_USER_STATS_FILE="$GODNS_STATS_DIR/user_stats.tsv"

. "$REPO/lib/certs.sh"
. "$REPO/lib/filters.sh"
. "$REPO/lib/users.sh"
. "$REPO/lib/stats.sh"

# Generate real self-signed wildcard & single-host certificates for --check-config & SNIRule tests.
mkdir -p "$WORK/certs_wc" "$WORK/certs_single"
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$WORK/certs_wc/privkey.pem" -out "$WORK/certs_wc/fullchain.pem" \
    -subj "/CN=dns.example.ru" \
    -addext "subjectAltName=DNS:dns.example.ru,DNS:*.dns.example.ru" \
    -days 2 >/dev/null 2>&1 || true
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$WORK/certs_single/privkey.pem" -out "$WORK/certs_single/fullchain.pem" \
    -subj "/CN=dns.example.ru" \
    -addext "subjectAltName=DNS:dns.example.ru" \
    -days 2 >/dev/null 2>&1 || true

echo '{}' > "$GODNS_CONFIG"
config_set domain "dns.example.ru"
config_set doh_port "443"
config_set dot_port "853"
config_set dot_enabled "yes"
config_set doh_path "AdminRootSecret123"
config_set policy "fastest"
config_set console "no"
config_set cert_path "$WORK/certs_wc/fullchain.pem"
config_set key_path "$WORK/certs_wc/privkey.pem"
config_set upstreams "cloudflare|dot|1.1.1.1|853|one.one.one.one"

# 16.1 Bind IP listeners (IPv4, IPv4+IPv6, IPv6-only, wildcard 0.0.0.0/:: safety)
config_set bind_ip "203.0.113.20"
config_set bind_ip6 ""
dnsdist_render_config "$WORK/bind_v4.conf" >/dev/null
grep -q "addDOHLocal('203.0.113.20:443'" "$WORK/bind_v4.conf" && ok "Bind IPv4: addDOHLocal on 203.0.113.20:443" || bad "Bind IPv4 addDOHLocal"
grep -q "addTLSLocal('203.0.113.20:853'" "$WORK/bind_v4.conf" && ok "Bind IPv4: addTLSLocal on 203.0.113.20:853" || bad "Bind IPv4 addTLSLocal"
if grep -q "addDOHLocal('0.0.0.0:" "$WORK/bind_v4.conf"; then bad "Bind IPv4 still emitted 0.0.0.0"; else ok "Bind IPv4 omits wildcard 0.0.0.0"; fi

config_set bind_ip "203.0.113.20"
config_set bind_ip6 "2001:db8::20"
dnsdist_render_config "$WORK/bind_dual.conf" >/dev/null
if grep -q "addDOHLocal('203.0.113.20:443'" "$WORK/bind_dual.conf" \
   && grep -q "addDOHLocal('\[2001:db8::20\]:443'" "$WORK/bind_dual.conf" \
   && grep -q "addTLSLocal('203.0.113.20:853'" "$WORK/bind_dual.conf" \
   && grep -q "addTLSLocal('\[2001:db8::20\]:853'" "$WORK/bind_dual.conf"; then
    ok "Dual Bind IPv4+IPv6: renders both v4 and bracketed [v6] listeners"
else
    bad "Dual Bind IPv4+IPv6 listeners"
fi

config_set bind_ip "0.0.0.0"
config_set bind_ip6 "::"
dnsdist_render_config "$WORK/bind_wild.conf" >/dev/null
if grep -q "addDOHLocal('0.0.0.0:443'" "$WORK/bind_wild.conf" \
   && grep -q "addDOHLocal('\[::\]:443'" "$WORK/bind_wild.conf" \
   && grep -q "addTLSLocal('0.0.0.0:853'" "$WORK/bind_wild.conf" \
   && grep -q "addTLSLocal('\[::\]:853'" "$WORK/bind_wild.conf"; then
    ok "Wildcard 0.0.0.0 + :: emits both IPv4 0.0.0.0 and IPv6 [::] (dnsdist IPV6_V6ONLY=1)"
else
    bad "Wildcard 0.0.0.0 + :: dual-stack handling"
fi

config_set bind_ip "none"
config_set bind_ip6 "2001:db8::99"
dnsdist_render_config "$WORK/bind_v6only.conf" >/dev/null
if grep -q "addDOHLocal('\[2001:db8::99\]:443'" "$WORK/bind_v6only.conf" \
   && ! grep -q "addDOHLocal('0.0.0.0:" "$WORK/bind_v6only.conf"; then
    ok "Concrete IPv6-only (bind_ip=none) renders [2001:db8::99] without 0.0.0.0"
else
    bad "Concrete IPv6-only bind"
fi
config_set bind_ip "203.0.113.20"
config_set bind_ip6 ""

# 16.2 Multi-user DoH paths, pause, filter_mode overrides & wildcard DoT SNIRule
rm -f "$GODNS_USERS_FILE"
u_alice=$(GODNS_USER_TOKEN="AliceFakeToken111" users_add "Alice" "global" "phone")
u_bob=$(GODNS_USER_TOKEN="BobFakeToken2222"   users_add "Bob"   "off"    "bypass")
u_carol=$(GODNS_USER_TOKEN="CarolFakeTok3333" users_add "Carol" "on"     "strict")
u_dan=$(GODNS_USER_TOKEN="DanFakeToken4444"   users_add "Dan"   "global" "paused")
users_set_enabled "$u_dan" "no"

config_set filters_enabled "no"
filters_ensure_init >/dev/null 2>&1
printf '||ads.example.test^\n@@||ok.ads.example.test^\n' | filters_custom_set >/dev/null 2>&1

dnsdist_render_config "$WORK/users_f_peruser.conf" >/dev/null
grep -q "{ '/AdminRootSecret123', '/dns/AliceFakeToken111', '/dns/BobFakeToken2222', '/dns/CarolFakeTok3333', '/dns/DanFakeToken4444' }" "$WORK/users_f_peruser.conf" \
    && ok "addDOHLocal urls table includes admin root + all user /dns/<token> paths" \
    || bad "addDOHLocal multi-user urls table"

grep -q "addAction(HTTPPathRule('/AdminRootSecret123'), SetTagAction('godns_user', '_admin'), {name='godns-u-q-_admin'})" "$WORK/users_f_peruser.conf" \
    && ok "Admin DoH path tagged _admin" || bad "Admin DoH tag rule"
grep -q "addAction(HTTPPathRule('/dns/AliceFakeToken111'), SetTagAction('godns_user', '${u_alice}'), {name='godns-u-q-${u_alice}'})" "$WORK/users_f_peruser.conf" \
    && ok "User DoH path tagged ${u_alice}" || bad "Alice DoH tag rule"
grep -q "addAction(TagRule('godns_user', '${u_dan}'), RCodeAction(DNSRCode.REFUSED), {name='godns-u-pause-${u_dan}'})" "$WORK/users_f_peruser.conf" \
    && ok "Paused user gets DNSRCode.REFUSED rule" || bad "Paused user rule"
if grep -q "godns-u-pause-${u_alice}" "$WORK/users_f_peruser.conf"; then
    bad "Active user unexpectedly received pause rule"
else
    ok "Active users have no pause rule"
fi
grep -q "addAction(TagRule('godns_user', '${u_bob}'), SetTagAction('godns_fmode', 'off'), {name='godns-u-foff-${u_bob}'})" "$WORK/users_f_peruser.conf" \
    && ok "User filter_mode=off sets godns_fmode=off" || bad "User filter_mode=off rule"
grep -q "addAction(TagRule('godns_user', '${u_carol}'), SetTagAction('godns_fmode', 'on'), {name='godns-u-fon-${u_carol}'})" "$WORK/users_f_peruser.conf" \
    && ok "User filter_mode=on sets godns_fmode=on" || bad "User filter_mode=on rule"
grep -q "addAction(NotRule(TagRule('godns_user')), SetTagAction('godns_user', '_dot'), {name='godns-u-q-_dot'})" "$WORK/users_f_peruser.conf" \
    && ok "Unattributed traffic tagged _dot" || bad "Fallback _dot tag rule"

# Wildcard cert covers <slug>.dns.example.ru -> guarded SNIRule emitted after all HTTPPathRules; single-host cert -> no SNIRule.
if [ -s "$WORK/certs_wc/fullchain.pem" ] && certs_covers_name "$WORK/certs_wc/fullchain.pem" "alice.dns.example.ru" >/dev/null 2>&1; then
    grep -q "addAction(AndRule({NotRule(TagRule('godns_user')), SNIRule('alice.dns.example.ru')}), SetTagAction('godns_user', '${u_alice}'), {name='godns-u-sni-${u_alice}'})" "$WORK/users_f_peruser.conf" \
        && ok "Wildcard cert + dot_enabled=yes emits NotRule(TagRule('godns_user'))-guarded SNIRule" || bad "Wildcard guarded SNIRule missing"
    if grep -q "addAction(SNIRule(" "$WORK/users_f_peruser.conf"; then
        bad "Bare unguarded SNIRule emitted (would double-count or overwrite DoH HTTPPathRule tags)"
    else
        ok "Zero bare unguarded SNIRule lines"
    fi
    _last_http_q=$(grep -n "HTTPPathRule(" "$WORK/users_f_peruser.conf" | tail -1 | cut -d: -f1)
    _first_sni=$(grep -n "SNIRule(" "$WORK/users_f_peruser.conf" | head -1 | cut -d: -f1)
    _last_sni=$(grep -n "SNIRule(" "$WORK/users_f_peruser.conf" | tail -1 | cut -d: -f1)
    _first_pol=$(grep -nE "godns-u-(pause|foff|fon)-" "$WORK/users_f_peruser.conf" | head -1 | cut -d: -f1)
    _dot_fb=$(grep -n "godns-u-q-_dot" "$WORK/users_f_peruser.conf" | head -1 | cut -d: -f1)
    if [ "$_last_http_q" -lt "$_first_sni" ] && [ "$_last_sni" -lt "$_first_pol" ] && [ "$_first_pol" -lt "$_dot_fb" ]; then
        ok "User rule order: all HTTPPathRules -> guarded SNIRules -> pause/filter_mode -> _dot fallback"
    else
        bad "User rule order broken: http=$_last_http_q sni=$_first_sni..$_last_sni pol=$_first_pol dot=$_dot_fb"
    fi
    config_set cert_path "$WORK/certs_single/fullchain.pem"
    config_set key_path "$WORK/certs_single/privkey.pem"
    dnsdist_render_config "$WORK/users_single_cert.conf" >/dev/null
    if grep -q "SNIRule(" "$WORK/users_single_cert.conf"; then
        bad "Single-host non-wildcard cert emitted SNIRule"
    else
        ok "Single-host cert omits SNIRule"
    fi
    config_set cert_path "$WORK/certs_wc/fullchain.pem"
    config_set key_path "$WORK/certs_wc/privkey.pem"
fi

# 16.3 Per-user filter_mode=on activates filter block with TagRule('godns_fmode', 'on') even when global filters_enabled=no
grep -q "addAction(AndRule({TagRule('godns_fmode', 'on'), NotRule(TagRule('godns_allowed'))" "$WORK/users_f_peruser.conf" \
    && ok "filters_enabled=no + user filter_mode=on -> TagRule('godns_fmode', 'on') selector" \
    || bad "Per-user-only filter selector"

# When Carol is paused and filters_enabled=no, filter block must turn OFF completely.
users_set_enabled "$u_carol" "no"
dnsdist_render_config "$WORK/users_nofilter.conf" >/dev/null
if grep -q "godns-filter-block" "$WORK/users_nofilter.conf"; then
    bad "Filter block active when filters_enabled=no and all filter_mode=on users are paused"
else
    ok "Filter block omitted when filters_enabled=no and no active user has filter_mode=on"
fi
users_set_enabled "$u_carol" "yes"

# Global filters_enabled=yes + nxdomain / zero / refused block actions & rule ordering
config_set filters_enabled "yes"
config_set filters_action "nxdomain"
dnsdist_render_config "$WORK/flt_nx.conf" >/dev/null
grep -q "addAction(AndRule({NotRule(TagRule('godns_fmode', 'off')), NotRule(TagRule('godns_allowed'))" "$WORK/flt_nx.conf" \
    && ok "filters_enabled=yes -> NotRule(TagRule('godns_fmode', 'off')) selector" || bad "Global filter selector"
grep -q "addAction(OrRule({SuffixMatchNodeRule(godns_imp_allow_smn, true), QNameSetRule(godns_imp_allow_set)}), SetTagAction('godns_allowed', '1'), {name='godns-filter-allow-imp'})" "$WORK/flt_nx.conf" \
    && grep -q "addAction(AndRule({NotRule(OrRule({SuffixMatchNodeRule(godns_imp_block_smn, true), QNameSetRule(godns_imp_block_set)})), OrRule({SuffixMatchNodeRule(godns_allow_smn, true), QNameSetRule(godns_allow_set)})}), SetTagAction('godns_allowed', '1'), {name='godns-filter-allow'})" "$WORK/flt_nx.conf" \
    && ok "4-tier \$important + standard allowlist rules rendered before blocklist" || bad "Allowlist rule"
for _bk in "_admin" "$u_alice" "$u_bob" "$u_carol" "$u_dan" "_dot"; do
    grep -q "{name='godns-u-b-${_bk}'}" "$WORK/flt_nx.conf" || bad "Missing block counter rule for ${_bk}"
done
ok "Per-user block counter rules emitted for _admin, every user, and _dot"
grep -q "addAction(TagRule('godns_blocked', '1'), RCodeAction(DNSRCode.NXDOMAIN), {name='godns-filter-respond'})" "$WORK/flt_nx.conf" \
    && ok "filters_action=nxdomain -> DNSRCode.NXDOMAIN" || bad "nxdomain action"
if [ "$(grep -c "warnlog('goDNS filter load failed: '" "$WORK/flt_nx.conf" | tr -d ' ')" = "2" ]; then
    ok "Filter Lua loaders emit warnlog on permission/read errors while keeping ENOENT quiet"
else
    bad "Filter Lua warnlog missing from godns_load_smn/godns_load_set"
fi

# Rule evaluation order: ratelimit < ANY < user tagging < filter allow < filter block < block response
_ln_rl=$(grep -n "godns-ratelimit" "$WORK/flt_nx.conf" | head -1 | cut -d: -f1)
_ln_any=$(grep -n "QTypeRule(DNSQType.ANY)" "$WORK/flt_nx.conf" | head -1 | cut -d: -f1)
_ln_uq=$(grep -n "godns-u-q-_admin" "$WORK/flt_nx.conf" | head -1 | cut -d: -f1)
_ln_fa=$(grep -n "godns-filter-allow" "$WORK/flt_nx.conf" | head -1 | cut -d: -f1)
_ln_fb=$(grep -n "godns-filter-block" "$WORK/flt_nx.conf" | head -1 | cut -d: -f1)
_ln_fr=$(grep -n "godns-filter-respond" "$WORK/flt_nx.conf" | head -1 | cut -d: -f1)
if [ "$_ln_rl" -lt "$_ln_any" ] && [ "$_ln_any" -lt "$_ln_uq" ] \
   && [ "$_ln_uq" -lt "$_ln_fa" ] && [ "$_ln_fa" -lt "$_ln_fb" ] && [ "$_ln_fb" -lt "$_ln_fr" ]; then
    ok "Pipeline rule order: ratelimit -> ANY -> user tags -> allow -> block -> respond"
else
    bad "Pipeline rule order broken: rl=$_ln_rl any=$_ln_any uq=$_ln_uq fa=$_ln_fa fb=$_ln_fb fr=$_ln_fr"
fi

config_set filters_action "zero"
dnsdist_render_config "$WORK/flt_zero.conf" >/dev/null
if grep -q "addAction(TagRule('godns_blocked', '1'), SpoofAction({'0.0.0.0', '::'}), {name='godns-filter-spoof'})" "$WORK/flt_zero.conf" \
   && grep -q "addAction(TagRule('godns_blocked', '1'), RCodeAction(DNSRCode.NOERROR), {name='godns-filter-nodata'})" "$WORK/flt_zero.conf"; then
    ok "filters_action=zero -> SpoofAction({'0.0.0.0', '::'}) + NOERROR NODATA catch-all"
else
    bad "filters_action=zero rules"
fi

config_set filters_action "refused"
dnsdist_render_config "$WORK/flt_refused.conf" >/dev/null
grep -q "addAction(TagRule('godns_blocked', '1'), RCodeAction(DNSRCode.REFUSED), {name='godns-filter-respond'})" "$WORK/flt_refused.conf" \
    && ok "filters_action=refused -> DNSRCode.REFUSED" || bad "filters_action=refused"

# Validate syntax with luacheck.py (and real dnsdist --check-config when installed on host!)
for _cf in "$WORK/bind_dual.conf" "$WORK/users_f_peruser.conf" "$WORK/flt_nx.conf" "$WORK/flt_zero.conf" "$WORK/flt_refused.conf"; do
    python3 "$WORK/luacheck.py" "$_cf" >/dev/null && ok "luacheck OK: $(basename "$_cf")" || bad "luacheck failed: $_cf"
done
if dnsdist_probe_capabilities >/dev/null 2>&1 && [ -s "$WORK/certs_wc/fullchain.pem" ]; then
    # Also verify missing filter .txt files never break dnsdist --check-config!
    GODNS_FILTERS_VAR="$WORK/nonexistent_filters_dir" dnsdist_render_config "$WORK/flt_missing_files.conf" >/dev/null
    for _cf in "$WORK/flt_nx.conf" "$WORK/flt_zero.conf" "$WORK/flt_refused.conf" "$WORK/flt_missing_files.conf"; do
        if dnsdist_check_config "$_cf"; then
            ok "real dnsdist --check-config OK: $(basename "$_cf")"
        else
            bad "real dnsdist --check-config FAILED on $(basename "$_cf"): $DNSDIST_CHECK_OUTPUT"
        fi
    done
fi

# 16.4 Lua injection resistance on corrupted users.json & hostile GODNS_FILTERS_VAR path
cat > "$GODNS_USERS_FILE" <<'BADJSON'
{
  "version": 1,
  "users": [
    {"id": "u_deadbeef'); os.execute('id", "name": "EvilID", "slug": "evil1", "token": "Tok12345678", "path": "dns/Tok12345678", "enabled": true, "filter_mode": "global"},
    {"id": "u_12345678", "name": "EvilPath", "slug": "evil2", "token": "bad", "path": "dns/bad'); os.execute('id", "enabled": true, "filter_mode": "on"},
    {"id": "u_87654321", "name": "", "slug": "evil');os.execute('id", "token": "GoodSafeTok99", "path": "dns/GoodSafeTok99", "enabled": true, "filter_mode": "on"}
  ]
}
BADJSON
GODNS_FILTERS_VAR="$WORK/dir'with\\quote" dnsdist_render_config "$WORK/hostile_users.conf" 2>/dev/null || bad "render on corrupted users.json"
if grep -q "os.execute" "$WORK/hostile_users.conf"; then
    bad "Lua injection leaked os.execute into dnsdist.conf!"
else
    ok "Corrupted users.json & hostile filter dir escaped/rejected — zero Lua injection"
fi
grep -q "godns-u-q-u_87654321" "$WORK/hostile_users.conf" \
    && ok "Valid user with empty name survived TSV parsing without column shift" \
    || bad "Empty TSV field shifted columns"
python3 "$WORK/luacheck.py" "$WORK/hostile_users.conf" >/dev/null \
    && ok "hostile_users.conf passes luacheck" || bad "hostile_users.conf broke Lua syntax"

# 16.5 Offline showRules() parser & engine_user_stats_snapshot -> stats.sh pipeline
cat > "$WORK/fx_showrules.txt" <<'FXRULES'
#   Name                             Matches Rule                                                     Action
0   godns-ratelimit                       14 (!(Src: )) && (IP (/32, /64) match for QPS over 200 burst 400) drop
1                                          3 qtype==ANY                                               set rcode 5
2   godns-u-q-_admin                     120 url path == /AdminRootSecret123                          set tag 'godns_user' to value '_admin'
3   godns-u-q-u_11223344                  85 url path == /dns/AliceFakeToken111                       set tag 'godns_user' to value 'u_11223344'
4   godns-u-sni-u_11223344                15 SNI == alice.dns.example.ru                              set tag 'godns_user' to value 'u_11223344'
5   godns-u-q-u_99887766                  40 url path == /dns/CarolFakeTok3333                        set tag 'godns_user' to value 'u_99887766'
6   godns-u-q-_dot                        30 !(tag 'godns_user' is set)                               set tag 'godns_user' to value '_dot'
7   godns-filter-allow                     9 (qname==in-set) || (qname in DNSNameSet(1 FQDNs))        set tag 'godns_allowed' to value '1'
8   godns-filter-block                    27 (!(tag 'godns_fmode' is set to 'off')) && ...            set tag 'godns_blocked' to value '1'
9   godns-u-b-_admin                       5 (tag 'godns_blocked' is set to '1') && ...               set tag 'godns_bcounted' to value '1'
10  godns-u-b-u_11223344                  12 (tag 'godns_blocked' is set to '1') && ...               set tag 'godns_bcounted' to value '1'
11  godns-u-b-u_99887766                   8 (tag 'godns_blocked' is set to '1') && ...               set tag 'godns_bcounted' to value '1'
12  godns-u-b-_dot                         2 (tag 'godns_blocked' is set to '1') && ...               set tag 'godns_bcounted' to value '1'
13  godns-filter-respond                  27 tag 'godns_blocked' is set to '1'                        set rcode 3
FXRULES

_ustats=$(dnsdist_parse_user_stats_rules < "$WORK/fx_showrules.txt")
printf '%s\n' "$_ustats" | grep -q '^_global 290 27$' \
    && ok "showRules parser: _global queries=290 (120+85+15+40+30), blocked=27" \
    || bad "showRules _global: [$_ustats]"
printf '%s\n' "$_ustats" | grep -q '^_admin 120 5$' \
    && ok "showRules parser: _admin 120 queries, 5 blocked" || bad "showRules _admin"
printf '%s\n' "$_ustats" | grep -q '^u_11223344 100 12$' \
    && ok "showRules parser: u_11223344 sums DoH (85) + DoT SNI (15) = 100 queries, 12 blocked" \
    || bad "showRules u_11223344"
printf '%s\n' "$_ustats" | grep -q '^u_99887766 40 8$' \
    && ok "showRules parser: u_99887766 40 queries, 8 blocked" || bad "showRules u_99887766"
printf '%s\n' "$_ustats" | grep -q '^_dot 30 2$' \
    && ok "showRules parser: _dot 30 queries, 2 blocked" || bad "showRules _dot"

# End-to-end sample via engine_user_stats_snapshot -> godns_stats_sample -> godns_user_stats_json
rm -f "$GODNS_STATS_FILE" "$GODNS_USER_STATS_FILE"
(
    dnsdist_is_running() { return 0; }
    dnsdist_console() {
        case "$1" in
            'dumpStats()')
                DNSDIST_CONSOLE_OUTPUT="queries 100 cache-hits 20 servfail-responses 0"
                ;;
            'showRules()')
                DNSDIST_CONSOLE_OUTPUT=$(cat "$WORK/fx_showrules.txt")
                ;;
        esac
        return 0
    }
    systemctl() { printf '555000\n'; }
    GODNS_STATS_NOW=1700000000 godns_stats_sample
    # Second sample 60s later with +25 queries and +4 blocked for u_11223344
    dnsdist_console() {
        case "$1" in
            'dumpStats()')
                DNSDIST_CONSOLE_OUTPUT="queries 125 cache-hits 25 servfail-responses 0"
                ;;
            'showRules()')
                DNSDIST_CONSOLE_OUTPUT=$(sed \
                    -e 's/u_11223344                  85/u_11223344                 105/' \
                    -e 's/u_11223344                15/u_11223344                20/' \
                    -e 's/godns-filter-block                    27/godns-filter-block                    31/' \
                    -e 's/godns-u-b-u_11223344                  12/godns-u-b-u_11223344                  16/' \
                    "$WORK/fx_showrules.txt")
                ;;
        esac
        return 0
    }
    GODNS_STATS_NOW=1700000060 godns_stats_sample
)
_ujson=$(GODNS_STATS_NOW=1700000060 godns_user_stats_json)
if python3 -c '
import json, sys
d = json.loads(sys.argv[1])
assert d["u_11223344"]["queries_1h"] == 25, d["u_11223344"]
assert d["u_11223344"]["blocked_1h"] == 4, d["u_11223344"]
assert d["_global"]["blocked_1h"] == 4, d["_global"]
' "$_ujson" 2>/dev/null; then
    ok "engine_user_stats_snapshot -> godns_stats_sample -> godns_user_stats_json end-to-end delta verified"
else
    bad "end-to-end user stats pipeline: [$_ujson]"
fi

# 16.6 Atomic dnsdist_apply rollback on restart/is_running failure, network-online drop-in, & uninstall cleanup
RB_ETC="$WORK/rb_etc"
mkdir -p "$RB_ETC/dropin"
printf -- '-- PREVIOUS WORKING CONFIG MARKER\n' > "$RB_ETC/dnsdist.conf"
RB_CALLS="$WORK/rb_systemctl.log"
mkdir -p "$RB_ETC/dropin"
printf '# PREVIOUS WORKING DROPIN MARKER\n' > "$RB_ETC/dropin/godns.conf"
: > "$RB_CALLS"
(
    DNSDIST_ETC="$RB_ETC"
    DNSDIST_CONF="$RB_ETC/dnsdist.conf"
    DNSDIST_DROPIN_DIR="$RB_ETC/dropin"
    DNSDIST_DROPIN="$RB_ETC/dropin/godns.conf"
    DNSDIST_LOG="$WORK/rb_log/dnsdist.log"
    require_root() { return 0; }
    dnsdist_grant_cert_access() { return 0; }
    dnsdist_resolve_plain_listen() { return 0; }
    dnsdist_check_config() { return 0; }
    port_in_use_on_ip() { return 1; }
    getent() { return 1; }
    chown() { return 0; }
    sleep() { return 0; }
    _restart_n=0
    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$RB_CALLS"
        if [ "${1:-}" = "restart" ]; then
            _restart_n=$((_restart_n + 1))
            # First restart (new config) fails; second restart (rollback) succeeds!
            [ "$_restart_n" -ge 2 ]
            return $?
        fi
        if [ "${1:-}" = "--version" ]; then
            printf 'systemd 255\n'
            return 0
        fi
        return 0
    }
    dnsdist_is_running() { return 1; }
    if dnsdist_apply >/dev/null 2>&1; then
        exit 1
    fi
)
if grep -q 'PREVIOUS WORKING CONFIG MARKER' "$RB_ETC/dnsdist.conf" \
   && grep -q 'PREVIOUS WORKING DROPIN MARKER' "$RB_ETC/dropin/godns.conf" \
   && [ "$(grep -c '^systemctl restart ' "$RB_CALLS" | tr -d ' ')" = "2" ]; then
    ok "dnsdist_apply restores BOTH dnsdist.conf and systemd drop-in backups on restart failure"
else
    bad "dnsdist_apply atomic rollback failed: conf=[$(head -n2 "$RB_ETC/dnsdist.conf" 2>/dev/null)] dropin=[$(head -n2 "$RB_ETC/dropin/godns.conf" 2>/dev/null)] calls=[$(cat "$RB_CALLS")]"
fi
(
    DNSDIST_DROPIN_DIR="$RB_ETC/dropin"
    DNSDIST_DROPIN="$RB_ETC/dropin/godns.conf"
    DNSDIST_LOG="$WORK/rb_log/dnsdist.log"
    systemctl() { [ "${1:-}" = "--version" ] && printf 'systemd 255\n'; return 0; }
    dnsdist_write_dropin >/dev/null 2>&1
)
if grep -q 'After=network-online.target' "$RB_ETC/dropin/godns.conf" 2>/dev/null \
   && grep -q 'Wants=network-online.target' "$RB_ETC/dropin/godns.conf" 2>/dev/null; then
    ok "dnsdist systemd drop-in orders After/Wants=network-online.target"
else
    bad "dnsdist systemd drop-in missing network-online.target"
fi

echo
echo "== 17. Wave 2 core regressions: read-only drift check, surgical cache flush, IPv6-only, bench & selftest =="
# 17.1 dnsdist_config_is_current must NOT mutate config.json when doh_path/console_key are absent
RO_CFG="$WORK/ro_cfg.json"
printf '{"domain":"ro.example.com","upstreams":"cloudflare|dot|1.1.1.1|853|one.one.one.one","console":"yes"}\n' > "$RO_CFG"
printf -- '-- dummy live conf\n' > "$WORK/ro_live.conf"
(
    GODNS_CONFIG="$RO_CFG"
    DNSDIST_CONF="$WORK/ro_live.conf"
    dnsdist_config_is_current >/dev/null 2>&1 || true
)
if grep -qE '"(doh_path|console_key)"' "$RO_CFG"; then
    bad "dnsdist_config_is_current mutated config.json in read-only mode: $(cat "$RO_CFG")"
else
    ok "dnsdist_config_is_current is strictly read-only (never mutates doh_path/console_key)"
fi

# 17.2 Surgical cache flush vs full cache flush
_cf_log="$WORK/cf_console.log"
: > "$_cf_log"
(
    dnsdist_console_configured() { return 0; }
    dnsdist_console() { printf '%s\n' "$1" >> "$_cf_log"; return 0; }
    dnsdist_cache_flush
    dnsdist_cache_flush "www.dnssec-failed.org" A
    dnsdist_cache_flush "bad;os.execute()" A && exit 1 || true
)
if grep -qxF 'getPool(""):getCache():expunge(0)' "$_cf_log" \
   && grep -qxF "getPool(''):getCache():expungeByName(newDNSName('www.dnssec-failed.org.'), DNSQType.A)" "$_cf_log" \
   && ! grep -q 'os.execute' "$_cf_log"; then
    ok "dnsdist_cache_flush supports surgical expungeByName + full expunge(0) + input validation"
else
    bad "dnsdist_cache_flush unexpected console commands: $(cat "$_cf_log")"
fi

# 17.3 Dynamic column lookup in dnsdist_upstream_report
_rep_out=$(
    dnsdist_console() {
        DNSDIST_CONSOLE_OUTPUT=$'#   Name       Address      State  Qps  Extra  Queries  Lat   TCP\n0   cloudflare 1.1.1.1:853  up     1.0  foo    42       -     9.8\nAll                                1.0         42'
        return 0
    }
    dnsdist_upstream_report 2>/dev/null
)
if printf '%s\n' "$_rep_out" | grep -qE 'cloudflare +1\.1\.1\.1:853 +up +42 +9\.8'; then
    ok "dnsdist_upstream_report resolves Name/Address/State/Queries/Lat/TCP columns dynamically"
else
    bad "dnsdist_upstream_report dynamic columns failed: $_rep_out"
fi

# 17.4 IPv6-only host prefers IPv6 upstream record when ipver omitted
# Re-source lib/engine.sh in subshell because section 15 stubbed engine_upstream_record.
_v6rec=$(
    . "$REPO/lib/engine.sh"
    GODNS_PREFER_IPV6=1 engine_upstream_record cloudflare dot 2>/dev/null
) || _v6rec=""
if [ "$_v6rec" = "cloudflare|dot|2606:4700:4700::1111|853|one.one.one.one|" ]; then
    ok "engine_upstream_record prefers IPv6 on IPv6-only hosts"
else
    bad "engine_upstream_record IPv6-only: [$_v6rec]"
fi

# 17.5 Locale-safe UTF-8 truncation in providers.sh under LC_ALL=C (bash 4+ only)
if [ "${BASH_VERSINFO[0]:-0}" -ge 4 ] && declare -F _prov_pad >/dev/null 2>&1; then
    _pad_hex=$(LC_ALL=C _prov_pad "Яндекс DNS — безопасный и длинный" 14 | python3 -c '
import sys
raw = sys.stdin.buffer.read()
txt = raw.decode("utf-8")  # raises UnicodeDecodeError if UTF-8 split mid-codepoint
print(f"OK:{len(txt)}")
' 2>&1) || _pad_hex="ERR"
    if [ "$_pad_hex" = "OK:14" ]; then
        ok "providers.sh _prov_pad truncates UTF-8 safely to exact char width under LC_ALL=C"
    else
        bad "providers.sh _prov_pad under LC_ALL=C: $_pad_hex"
    fi
fi

# 17.6 bench.py IPv6 bracketing & handshake_ms cold-estimation fix
_bench_chk=$(python3 - "$REPO/lib/bench.py" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("bench", sys.argv[1])
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
assert b._fmt_endpoint("2606:4700:4700::1111", 853) == "[2606:4700:4700::1111]:853"
assert b._fmt_endpoint("[2606:4700:4700::1111]", 853) == "[2606:4700:4700::1111]:853"
assert b._fmt_endpoint("1.1.1.1", 853) == "1.1.1.1:853"
# Verify probe_plain executes cleanly (no NameError in finally)
b.TIMEOUT = 0.05
b.CAND_BUDGET = 0.1
rp = b.probe_plain({"ip": "127.0.0.1", "port": 1})
assert rp["proto"] == "plain" and rp["endpoint"] == "127.0.0.1:1"
# Verify estimated_from_cold uses handshake_ms (TCP+TLS total) over tls_ms alone
orig_probe = b._safe_probe
try:
    b._safe_probe = lambda c: {
        "proto": "doh", "cold_ms": 120.0, "warm_ms": None,
        "connect_ms": 30.0, "tls_ms": 40.0, "handshake_ms": 70.0,
        "probes_ok": 1, "probes": 5, "degraded": False, "degraded_reason": None,
    }
    res = b.run([{"id": "t1", "proto": "doh", "url": "https://dns.example/dns-query"}])
    assert res["t1"]["warm_ms"] == 50.0, f"got {res['t1']['warm_ms']}"
    assert res["t1"]["degraded_reason"] == "estimated_from_cold"
finally:
    b._safe_probe = orig_probe
print("OK")
PY
)
[ "$_bench_chk" = "OK" ] && ok "bench.py brackets IPv6 endpoints and estimates cold-only DoH without double-counting TCP RTT" \
    || bad "bench.py checks failed: $_bench_chk"

# 17.7 selftest.sh st_curl_probe hides secret DoH path from curl argv + st_s_client brackets IPv6
_st_chk=$(
    . "$REPO/lib/selftest.sh"
    ST_DOMAIN="dns.example.ru"
    ST_DOH_PORT="443"
    ST_DOH_PATH="SecretPath999XYZ"
    ST_PUBIP="2001:db8::20"
    ST_CONNECT_HOST="2001:db8::20"
    ST_R_BIN="$WORK/st_r.bin"
    ST_TLS_OUT="$WORK/st_tls.out"
    ST_RESOLVE_ARGS=()
    st_timeout() { shift; "$@"; }
    curl() {
        printf 'ARGV:%s\n' "$*" > "$WORK/st_curl_argv.txt"
        cat > "$WORK/st_curl_stdin.txt"
        printf 'code=200\nver=2\nct=application/dns-message\ntls=0\n'
        return 0
    }
    openssl() {
        printf '%s\n' "$*" > "$WORK/st_sclient_argv.txt"
        return 0
    }
    st_curl_probe "$(st_doh_url "$ST_DOH_PATH")?dns=AAAA" -H 'accept: application/dns-message' >/dev/null 2>&1
    st_s_client 853 -brief >/dev/null 2>&1
    if grep -q 'SecretPath999XYZ' "$WORK/st_curl_argv.txt"; then
        echo "LEAK_IN_ARGV"
    elif ! grep -q 'SecretPath999XYZ' "$WORK/st_curl_stdin.txt"; then
        echo "MISSING_IN_STDIN"
    elif ! grep -q -- '-connect \[2001:db8::20\]:853' "$WORK/st_sclient_argv.txt"; then
        echo "BAD_V6_CONNECT:$(cat "$WORK/st_sclient_argv.txt")"
    else
        echo "OK"
    fi
)
[ "$_st_chk" = "OK" ] && ok "selftest.sh st_curl_probe passes URL via stdin (-K -) and st_s_client brackets IPv6" \
    || bad "selftest.sh checks failed: $_st_chk"

echo
echo "== 18. Wave 3: capability probe fallbacks (DNSDIST_HAS_TUNED_LISTEN / DNSDIST_HAS_TUNED_TCP) & selftest summary =="
# 18.1 Older dnsdist rejecting listener tuning keys -> ONLY DNSDIST_HAS_TUNED_LISTEN falls back to no
cat > "$WORK/fake-no-listen-tune" <<'EOF'
#!/bin/sh
if [ "$1" = "--version" ]; then
    echo "dnsdist 1.9.10 (Lua 5.4)"
    echo "Enabled features: dns-over-https(nghttp2) dns-over-tls(openssl) libsodium"
    exit 0
fi
if [ "$1" = "--check-config" ] && [ "$2" = "-C" ] && [ -r "$3" ]; then
    if grep -q 'sendCacheControlHeaders' "$3"; then
        echo "addDOHLocal: Unknown key 'sendCacheControlHeaders' given - ignored"
        echo "Configuration OK!"
        exit 0
    fi
    echo "Configuration OK!"
    exit 0
fi
exit 0
EOF
chmod +x "$WORK/fake-no-listen-tune"
_w3_listen=$(
    DNSDIST_BIN="$WORK/fake-no-listen-tune"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    dnsdist_render_config "$WORK/w3_no_listen.conf" >/dev/null 2>&1 || exit 1
    printf '%s|%s|%s|%s|%s' \
        "$DNSDIST_HAS_LAZY_HC" "$DNSDIST_HAS_TUNED_SRV" "$DNSDIST_HAS_TUNED_CACHE" \
        "$DNSDIST_HAS_TUNED_LISTEN" "$DNSDIST_HAS_TUNED_TCP"
) || _w3_listen="ERR"
if [ "$_w3_listen" = "yes|yes|yes|no|yes" ] \
   && grep -q "{ reusePort=true }" "$WORK/w3_no_listen.conf" \
   && ! grep -q "sendCacheControlHeaders" "$WORK/w3_no_listen.conf" \
   && grep -q "maxInFlight=64" "$WORK/w3_no_listen.conf" \
   && grep -q "setStaleCacheEntriesTTL(3600)" "$WORK/w3_no_listen.conf" \
   && grep -q "setTCPRecvTimeout(15)" "$WORK/w3_no_listen.conf"; then
    ok "Wave 3: probe isolates DNSDIST_HAS_TUNED_LISTEN=no while keeping server/cache/TCP tuning"
else
    bad "Wave 3: DNSDIST_HAS_TUNED_LISTEN fallback failed: flags=[$_w3_listen]"
fi

# 18.2 Older dnsdist rejecting TCP extra global -> ONLY DNSDIST_HAS_TUNED_TCP falls back to no
cat > "$WORK/fake-no-tcp-tune" <<'EOF'
#!/bin/sh
if [ "$1" = "--version" ]; then
    echo "dnsdist 1.9.10 (Lua 5.4)"
    echo "Enabled features: dns-over-https(nghttp2) dns-over-tls(openssl) libsodium"
    exit 0
fi
if [ "$1" = "--check-config" ] && [ "$2" = "-C" ] && [ -r "$3" ]; then
    if grep -q 'setTCPDownstreamCleanupInterval' "$3"; then
        echo "attempt to call global 'setTCPDownstreamCleanupInterval' (a nil value)"
        exit 1
    fi
    echo "Configuration OK!"
    exit 0
fi
exit 0
EOF
chmod +x "$WORK/fake-no-tcp-tune"
_w3_tcp=$(
    DNSDIST_BIN="$WORK/fake-no-tcp-tune"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    dnsdist_render_config "$WORK/w3_no_tcp.conf" >/dev/null 2>&1 || exit 1
    printf '%s|%s|%s|%s|%s' \
        "$DNSDIST_HAS_LAZY_HC" "$DNSDIST_HAS_TUNED_SRV" "$DNSDIST_HAS_TUNED_CACHE" \
        "$DNSDIST_HAS_TUNED_LISTEN" "$DNSDIST_HAS_TUNED_TCP"
) || _w3_tcp="ERR"
if [ "$_w3_tcp" = "yes|yes|yes|yes|no" ] \
   && ! grep -q "setTCPDownstreamCleanupInterval" "$WORK/w3_no_tcp.conf" \
   && ! grep -q "setTCPRecvTimeout" "$WORK/w3_no_tcp.conf" \
   && grep -q "setMaxTCPConnectionsPerClient(100)" "$WORK/w3_no_tcp.conf" \
   && grep -q "sendCacheControlHeaders=true" "$WORK/w3_no_tcp.conf"; then
    ok "Wave 3: probe isolates DNSDIST_HAS_TUNED_TCP=no while keeping listener/server/cache tuning"
else
    bad "Wave 3: DNSDIST_HAS_TUNED_TCP fallback failed: flags=[$_w3_tcp]"
fi

# 18.3 selftest.sh st_engine_tuning_summary accurately reports tuned vs fallback configs
_st_sum_ok=$(
    . "$REPO/lib/selftest.sh"
    s1=$(st_engine_tuning_summary "$WORK/a.conf")
    s2=$(st_engine_tuning_summary "$WORK/w3_no_tcp.conf")
    printf '%s\n%s' "$s1" "$s2"
)
if printf '%s\n' "$_st_sum_ok" | head -n1 | grep -qx 'engine: maxInFlight=64 | serve-stale=3600s | tcpRecvTimeout=15s | minTLS=tls1.2' \
   && printf '%s\n' "$_st_sum_ok" | tail -n1 | grep -qx 'engine: maxInFlight=64 | serve-stale=3600s | tcpRecvTimeout=default | minTLS=tls1.2'; then
    ok "Wave 3: selftest st_engine_tuning_summary reports live concurrency/serve-stale/TCP/TLS tuning"
else
    bad "Wave 3: st_engine_tuning_summary mismatch: [$_st_sum_ok]"
fi

# 19. Wave 4: minimal console client config, -console.conf ExecReload/uninstall, capability cache & selftest console
echo
echo "== 19. Wave 4: minimal console client config, -console.conf drop-in & uninstall, capability cache =="
# 19.1 dnsdist_console extracts ONLY controlSocket + setKey into a 0600 temp file and deletes it on rc=0 and rc!=0
W4_ETC="$WORK/w4_etc"
mkdir -p "$W4_ETC/dropin"
cat > "$W4_ETC/dnsdist.conf" <<'EOF'
-- Synthetic full config with heavy filter loader
controlSocket('127.0.0.1:5199')
setKey('fake-console-key-placeholder-000000000000000=')
local heavy_filter_loader = 'MUST_NOT_APPEAR_IN_CONSOLE_TMP'
newServer({address='1.1.1.1:853', name='cf'})
EOF
W4_CON_LOG="$WORK/w4_con.log"
cat > "$WORK/fake-console-bin" <<'EOF'
#!/bin/sh
# Usage: fake-console-bin -c -C <conf> -e <lua>
conf=""
lua=""
while [ $# -gt 0 ]; do
    case "$1" in
        -C) conf="$2"; shift 2 ;;
        -e) lua="$2"; shift 2 ;;
        *) shift ;;
    esac
done
mode=$(stat -c '%a' "$conf" 2>/dev/null || stat -f '%Lp' "$conf" 2>/dev/null || echo "?")
has_cs=$(grep -c '^controlSocket(' "$conf" 2>/dev/null || true)
has_sk=$(grep -c '^setKey(' "$conf" 2>/dev/null || true)
has_heavy=$(grep -c 'MUST_NOT_APPEAR_IN_CONSOLE_TMP' "$conf" 2>/dev/null || true)
printf '%s|%s|%s|%s|%s|%s\n' "$conf" "$mode" "$has_cs" "$has_sk" "$has_heavy" "$lua" >> "$W4_CON_LOG"
if [ "$lua" = "FAIL_ME" ]; then
    echo "simulated error"
    exit 1
fi
echo "OK:$lua"
exit 0
EOF
chmod +x "$WORK/fake-console-bin"
: > "$W4_CON_LOG"
_w4_rc_ok=0
_w4_rc_fail=0
(
    export W4_CON_LOG
    DNSDIST_BIN="$WORK/fake-console-bin"
    DNSDIST_CONF="$W4_ETC/dnsdist.conf"
    dnsdist_console "showServers()" || exit 11
    [ "$DNSDIST_CONSOLE_OUTPUT" = "OK:showServers()" ] || exit 12
    rc2=0
    dnsdist_console "FAIL_ME" || rc2=$?
    [ "$rc2" -ne 0 ] || exit 13
) || _w4_rc_ok=$?
_w4_l1=$(sed -n '1p' "$W4_CON_LOG")
_w4_l2=$(sed -n '2p' "$W4_CON_LOG")
_w4_tmp1="${_w4_l1%%|*}"
_w4_tmp2="${_w4_l2%%|*}"
if [ "$_w4_rc_ok" -eq 0 ] \
   && [ "$_w4_tmp1" != "$W4_ETC/dnsdist.conf" ] \
   && [ "$_w4_tmp2" != "$W4_ETC/dnsdist.conf" ] \
   && [ ! -e "$_w4_tmp1" ] && [ ! -e "$_w4_tmp2" ] \
   && printf '%s\n' "$_w4_l1" | grep -q '|600|1|1|0|showServers()$' \
   && printf '%s\n' "$_w4_l2" | grep -q '|600|1|1|0|FAIL_ME$'; then
    ok "Wave 4: dnsdist_console uses 0600 minimal controlSocket+setKey temp config and cleans up on rc=0 & rc!=0"
else
    bad "Wave 4: dnsdist_console minimal config check failed: rc=$_w4_rc_ok l1=[$_w4_l1] l2=[$_w4_l2] exists1=$([ -e "$_w4_tmp1" ] && echo y || echo n) exists2=$([ -e "$_w4_tmp2" ] && echo y || echo n)"
fi

# 19.2 -console.conf (0640) generated for ExecReload, pointed to by dnsdist_write_dropin, and cleaned by dnsdist_uninstall
(
    DNSDIST_BIN="$WORK/fake-console-bin"
    DNSDIST_ETC="$W4_ETC"
    DNSDIST_CONF="$W4_ETC/dnsdist.conf"
    DNSDIST_DROPIN_DIR="$W4_ETC/dropin"
    DNSDIST_DROPIN="$W4_ETC/dropin/10-godns.conf"
    DNSDIST_LOG="$WORK/w4_log/dnsdist.log"
    systemctl() { [ "${1:-}" = "--version" ] && printf 'systemd 255\n'; return 0; }
    getent() { return 1; }
    dnsdist_write_dropin >/dev/null 2>&1
)
_w4_cconf="$W4_ETC/dnsdist-console.conf"
_w4_cconf_mode=$(stat -c '%a' "$_w4_cconf" 2>/dev/null || stat -f '%Lp' "$_w4_cconf" 2>/dev/null || echo "?")
if [ -f "$_w4_cconf" ] && [ "$_w4_cconf_mode" = "640" ] \
   && grep -q '^controlSocket(' "$_w4_cconf" \
   && grep -q '^setKey(' "$_w4_cconf" \
   && ! grep -q 'MUST_NOT_APPEAR_IN_CONSOLE_TMP' "$_w4_cconf" \
   && grep -q "ExecReload=.* -c -C ${_w4_cconf} -e reloadAllCertificates()" "$W4_ETC/dropin/10-godns.conf"; then
    ok "Wave 4: dnsdist-console.conf (0640, minimal) created and wired into systemd ExecReload"
else
    bad "Wave 4: -console.conf / ExecReload failed: mode=$_w4_cconf_mode dropin=$(grep ExecReload "$W4_ETC/dropin/10-godns.conf" 2>/dev/null || true)"
fi

# 19.3 dnsdist_probe_capabilities caches results by binary stat and invalidates on binary change
W4_CACHE_DIR="$WORK/w4_caps_dir"
mkdir -p "$W4_CACHE_DIR"
W4_PROBE_CNT="$WORK/w4_probe_calls.log"
: > "$W4_PROBE_CNT"
cat > "$WORK/fake-cached-dnsdist" <<EOF
#!/bin/sh
if [ "\$1" = "--version" ]; then
    echo "called" >> "$W4_PROBE_CNT"
    echo "dnsdist 2.0.12 (Lua 5.4)"
    echo "Enabled features: dns-over-https(nghttp2) dns-over-tls(openssl) libsodium"
    exit 0
fi
echo "Configuration OK!"
exit 0
EOF
chmod +x "$WORK/fake-cached-dnsdist"
_w4_c1=$(
    GODNS_STATS_DIR="$W4_CACHE_DIR"
    DNSDIST_BIN="$WORK/fake-cached-dnsdist"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s|%s|%s|%s' "$DNSDIST_VERSION" "$DNSDIST_HAS_DOH" "$DNSDIST_HAS_TUNED_LISTEN" "$DNSDIST_HAS_TUNED_TCP"
) || _w4_c1="ERR"
_w4_calls_after_1=$(wc -l < "$W4_PROBE_CNT" | tr -d ' ')
_w4_c2=$(
    GODNS_STATS_DIR="$W4_CACHE_DIR"
    DNSDIST_BIN="$WORK/fake-cached-dnsdist"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s|%s|%s|%s' "$DNSDIST_VERSION" "$DNSDIST_HAS_DOH" "$DNSDIST_HAS_TUNED_LISTEN" "$DNSDIST_HAS_TUNED_TCP"
) || _w4_c2="ERR"
_w4_calls_after_2=$(wc -l < "$W4_PROBE_CNT" | tr -d ' ')
# Mutate binary (new size + version) -> cache MUST invalidate
cat > "$WORK/fake-cached-dnsdist" <<EOF
#!/bin/sh
# extra padding comment to guarantee size delta even within the same second
if [ "\$1" = "--version" ]; then
    echo "called" >> "$W4_PROBE_CNT"
    echo "dnsdist 2.0.99 (Lua 5.4)"
    echo "Enabled features: dns-over-https(nghttp2) dns-over-tls(openssl) libsodium"
    exit 0
fi
echo "Configuration OK!"
exit 0
EOF
chmod +x "$WORK/fake-cached-dnsdist"
_w4_c3=$(
    GODNS_STATS_DIR="$W4_CACHE_DIR"
    DNSDIST_BIN="$WORK/fake-cached-dnsdist"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s|%s|%s|%s' "$DNSDIST_VERSION" "$DNSDIST_HAS_DOH" "$DNSDIST_HAS_TUNED_LISTEN" "$DNSDIST_HAS_TUNED_TCP"
) || _w4_c3="ERR"
_w4_calls_after_3=$(wc -l < "$W4_PROBE_CNT" | tr -d ' ')
_w4_caps_mode=$(stat -c '%a' "$W4_CACHE_DIR/.dnsdist-caps" 2>/dev/null || stat -f '%Lp' "$W4_CACHE_DIR/.dnsdist-caps" 2>/dev/null || echo "?")
# Non-writable / missing cache dir must degrade gracefully without failing probe
_w4_c4=$(
    GODNS_STATS_DIR="$WORK/no-such-cache-dir"
    DNSDIST_BIN="$WORK/fake-cached-dnsdist"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s' "$DNSDIST_VERSION"
) || _w4_c4="ERR"
if [ "$_w4_c1" = "2.0.12|yes|yes|yes" ] \
   && [ "$_w4_calls_after_1" = "1" ] \
   && [ "$_w4_c2" = "2.0.12|yes|yes|yes" ] \
   && [ "$_w4_calls_after_2" = "1" ] \
   && [ "$_w4_c3" = "2.0.99|yes|yes|yes" ] \
   && [ "$_w4_calls_after_3" = "2" ] \
   && [ "$_w4_caps_mode" = "644" ] \
   && [ "$_w4_c4" = "2.0.99" ]; then
    ok "Wave 4: dnsdist_probe_capabilities caches (0644), skips re-probe on hit, invalidates on binary change, and ignores missing dir"
else
    bad "Wave 4: capability cache failed: c1=[$_w4_c1] n1=$_w4_calls_after_1 c2=[$_w4_c2] n2=$_w4_calls_after_2 c3=[$_w4_c3] n3=$_w4_calls_after_3 mode=$_w4_caps_mode c4=[$_w4_c4]"
fi

# 19.4 selftest st_dnsdist_console also extracts 0600 minimal client config and cleans up
_w4_st_log="$WORK/w4_st_con.log"
: > "$_w4_st_log"
_w4_st_out=$(
    . "$REPO/lib/selftest.sh"
    ST_DNSDIST_CONF="$W4_ETC/dnsdist.conf"
    st_have() { return 0; }
    id() { printf '0\n'; }
    st_timeout() { shift; "$@"; }
    dnsdist() {
        W4_CON_LOG="$_w4_st_log" "$WORK/fake-console-bin" "$@"
    }
    st_dnsdist_console "showServers()"
) || _w4_st_out="ERR"
_w4_stl=$(sed -n '1p' "$_w4_st_log")
_w4_sttmp="${_w4_stl%%|*}"
if [ "$_w4_st_out" = "OK:showServers()" ] \
   && [ "$_w4_sttmp" != "$W4_ETC/dnsdist.conf" ] \
   && [ ! -e "$_w4_sttmp" ] \
   && printf '%s\n' "$_w4_stl" | grep -q '|600|1|1|0|showServers()$'; then
    ok "Wave 4: selftest st_dnsdist_console uses 0600 minimal temp config and cleans up"
else
    bad "Wave 4: st_dnsdist_console failed: out=[$_w4_st_out] log=[$_w4_stl]"
fi

touch "$RB_ETC/dnsdist.conf.godns-removed" "$RB_ETC/dnsdist.conf.godns.bak" "$RB_ETC/dnsdist.conf.from-backup"
touch "$RB_ETC/dnsdist-console.conf" "$W4_CACHE_DIR/.dnsdist-caps"
(
    DNSDIST_CONF="$RB_ETC/dnsdist.conf"
    DNSDIST_DROPIN_DIR="$RB_ETC/dropin"
    DNSDIST_DROPIN="$RB_ETC/dropin/godns.conf"
    DNSDIST_APT_LIST="$RB_ETC/no.list"
    DNSDIST_APT_PIN="$RB_ETC/no.pin"
    DNSDIST_APT_KEYRING="$RB_ETC/no.gpg"
    GODNS_STATS_DIR="$W4_CACHE_DIR"
    systemctl() { return 0; }
    dnsdist_uninstall >/dev/null 2>&1
)
if [ ! -e "$RB_ETC/dnsdist.conf" ] && [ ! -e "$RB_ETC/dnsdist.conf.godns-removed" ] \
   && [ ! -e "$RB_ETC/dnsdist.conf.godns.bak" ] && [ ! -e "$RB_ETC/dnsdist.conf.from-backup" ] \
   && [ ! -e "$RB_ETC/dnsdist-console.conf" ] && [ ! -e "$W4_CACHE_DIR/.dnsdist-caps" ]; then
    ok "dnsdist_uninstall removes dnsdist.conf, dnsdist-console.conf, .dnsdist-caps, and .godns-* secrets"
else
    bad "dnsdist_uninstall left secret config or cache files behind"
fi

echo
echo "== 20. Wave 5: zero-downtime engine_sync_aux / dnsdist_sync_aux =="
W5_ETC="$WORK/w5_etc"
mkdir -p "$W5_ETC/dropin" "$WORK/w5_log"
W5_CALLS="$WORK/w5_systemctl.log"
: > "$W5_CALLS"

# 20.1 No-op when DNSDIST_CONF does not exist
(
    DNSDIST_BIN="$WORK/fake-console-bin"
    DNSDIST_CONF="$W5_ETC/absent.conf"
    DNSDIST_DROPIN_DIR="$W5_ETC/dropin"
    DNSDIST_DROPIN="$W5_ETC/dropin/10-godns.conf"
    DNSDIST_LOG="$WORK/w5_log/dnsdist.log"
    systemctl() { printf 'systemctl %s\n' "$*" >> "$W5_CALLS"; return 0; }
    engine_sync_aux >/dev/null 2>&1
)
if [ ! -s "$W5_CALLS" ] && [ ! -e "$W5_ETC/dropin/10-godns.conf" ]; then
    ok "Wave 5: engine_sync_aux is a safe no-op when dnsdist.conf does not exist"
else
    bad "Wave 5: engine_sync_aux touched systemd when dnsdist.conf absent: calls=[$(cat "$W5_CALLS")]"
fi

# 20.2 Repairs missing -console.conf + stale ExecReload drop-in with 0 restarts,
#      and second call is idempotent with 0 daemon-reload calls
cat > "$W5_ETC/dnsdist.conf" <<'EOF'
controlSocket('127.0.0.1:5199')
setKey('fake-w5-key-placeholder-111111111111111111=')
newServer({address='1.1.1.1:853', name='cf'})
EOF
cat > "$W5_ETC/dropin/10-godns.conf" <<'EOF'
# stale Wave 3 dropin pointing ExecReload at full dnsdist.conf
[Service]
ExecReload=/usr/bin/dnsdist -c -C /etc/dnsdist/dnsdist.conf -e reloadAllCertificates()
EOF
: > "$W5_CALLS"
(
    DNSDIST_BIN="$WORK/fake-console-bin"
    DNSDIST_ETC="$W5_ETC"
    DNSDIST_CONF="$W5_ETC/dnsdist.conf"
    DNSDIST_DROPIN_DIR="$W5_ETC/dropin"
    DNSDIST_DROPIN="$W5_ETC/dropin/10-godns.conf"
    DNSDIST_LOG="$WORK/w5_log/dnsdist.log"
    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$W5_CALLS"
        [ "${1:-}" = "--version" ] && printf 'systemd 255\n'
        return 0
    }
    getent() { return 1; }
    engine_sync_aux >/dev/null 2>&1
)
_w5_cconf="$W5_ETC/dnsdist-console.conf"
_w5_cconf_mode=$(stat -c '%a' "$_w5_cconf" 2>/dev/null || stat -f '%Lp' "$_w5_cconf" 2>/dev/null || echo "?")
_w5_restarts=$(grep -c '^systemctl restart ' "$W5_CALLS" 2>/dev/null || true)
_w5_reloads=$(grep -c '^systemctl daemon-reload' "$W5_CALLS" 2>/dev/null || true)
if [ -f "$_w5_cconf" ] && [ "$_w5_cconf_mode" = "640" ] \
   && grep -q "fake-w5-key-placeholder-111111111111111111=" "$_w5_cconf" \
   && grep -q "ExecReload=.* -c -C ${_w5_cconf} -e reloadAllCertificates()" "$W5_ETC/dropin/10-godns.conf" \
   && [ "$_w5_restarts" = "0" ] && [ "$_w5_reloads" = "1" ]; then
    ok "Wave 5: engine_sync_aux repairs missing -console.conf (0640) & stale drop-in with 1 daemon-reload and 0 restarts"
else
    bad "Wave 5: engine_sync_aux first sync failed: mode=$_w5_cconf_mode restarts=$_w5_restarts reloads=$_w5_reloads calls=[$(cat "$W5_CALLS")]"
fi

# 20.3 Second call when already in sync performs 0 daemon-reload and 0 restart calls
: > "$W5_CALLS"
(
    DNSDIST_BIN="$WORK/fake-console-bin"
    DNSDIST_ETC="$W5_ETC"
    DNSDIST_CONF="$W5_ETC/dnsdist.conf"
    DNSDIST_DROPIN_DIR="$W5_ETC/dropin"
    DNSDIST_DROPIN="$W5_ETC/dropin/10-godns.conf"
    DNSDIST_LOG="$WORK/w5_log/dnsdist.log"
    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$W5_CALLS"
        [ "${1:-}" = "--version" ] && printf 'systemd 255\n'
        return 0
    }
    getent() { return 1; }
    engine_sync_aux >/dev/null 2>&1
)
_w5_restarts2=$(grep -c '^systemctl restart ' "$W5_CALLS" 2>/dev/null || true)
_w5_reloads2=$(grep -c '^systemctl daemon-reload' "$W5_CALLS" 2>/dev/null || true)
if [ "$_w5_restarts2" = "0" ] && [ "$_w5_reloads2" = "0" ]; then
    ok "Wave 5: engine_sync_aux second call is a zero-reload idempotent no-op"
else
    bad "Wave 5: engine_sync_aux second call was not idempotent: restarts=$_w5_restarts2 reloads=$_w5_reloads2"
fi

# 20.4 Rotated console key in dnsdist.conf refreshes -console.conf with 0 daemon-reload & 0 restarts
cat > "$W5_ETC/dnsdist.conf" <<'EOF'
controlSocket('127.0.0.1:5199')
setKey('fake-w5-key-placeholder-222222222222222222=')
newServer({address='1.1.1.1:853', name='cf'})
EOF
: > "$W5_CALLS"
(
    DNSDIST_BIN="$WORK/fake-console-bin"
    DNSDIST_ETC="$W5_ETC"
    DNSDIST_CONF="$W5_ETC/dnsdist.conf"
    DNSDIST_DROPIN_DIR="$W5_ETC/dropin"
    DNSDIST_DROPIN="$W5_ETC/dropin/10-godns.conf"
    DNSDIST_LOG="$WORK/w5_log/dnsdist.log"
    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$W5_CALLS"
        [ "${1:-}" = "--version" ] && printf 'systemd 255\n'
        return 0
    }
    getent() { return 1; }
    engine_sync_aux >/dev/null 2>&1
)
_w5_reloads3=$(grep -c '^systemctl daemon-reload' "$W5_CALLS" 2>/dev/null || true)
if grep -q "fake-w5-key-placeholder-222222222222222222=" "$_w5_cconf" && [ "$_w5_reloads3" = "0" ]; then
    ok "Wave 5: engine_sync_aux refreshes rotated setKey in -console.conf without unnecessary daemon-reload"
else
    bad "Wave 5: engine_sync_aux key rotation sync failed: reloads=$_w5_reloads3 cconf=[$(cat "$_w5_cconf" 2>/dev/null)]"
fi

echo
echo "== 21. Wave 2A: DNSDIST_HAS_GNUTLS probe, v2 cache, and provider='gnutls' in cert_mode=ip =="
W2A_DIR="$WORK/w2a"
mkdir -p "$W2A_DIR/caps_gnu" "$W2A_DIR/caps_ossl" "$W2A_DIR/caps_v1" "$W2A_DIR/tls/ip/current"
: > "$W2A_DIR/tls/ip/current/fullchain.pem"
: > "$W2A_DIR/tls/ip/current/privkey.pem"
W2A_GNU_CNT="$W2A_DIR/gnu_calls.log"
W2A_OSSL_CNT="$W2A_DIR/ossl_calls.log"
: > "$W2A_GNU_CNT"
: > "$W2A_OSSL_CNT"

cat > "$W2A_DIR/fake-dnsdist-gnutls" <<EOF
#!/bin/sh
if [ "\$1" = "--version" ]; then
    echo "called" >> "$W2A_GNU_CNT"
    echo "dnsdist 2.0.12 (Lua 5.4)"
    echo "Enabled features: cdb dns-over-https(nghttp2) dns-over-tls(gnutls openssl) libsodium"
    exit 0
fi
echo "Configuration OK!"
exit 0
EOF
cat > "$W2A_DIR/fake-dnsdist-openssl-only" <<EOF
#!/bin/sh
if [ "\$1" = "--version" ]; then
    echo "called" >> "$W2A_OSSL_CNT"
    echo "dnsdist 2.1.1 (Lua 5.4)"
    echo "Enabled features: cdb dns-over-https(nghttp2) dns-over-tls(openssl) libsodium"
    exit 0
fi
echo "Configuration OK!"
exit 0
EOF
chmod +x "$W2A_DIR/fake-dnsdist-gnutls" "$W2A_DIR/fake-dnsdist-openssl-only"

# 21.1 Detect DNSDIST_HAS_GNUTLS=yes, persist HAS_GNUTLS=yes in v2 cache, and restore from cache
_w2a_g1=$(
    GODNS_STATS_DIR="$W2A_DIR/caps_gnu"
    DNSDIST_BIN="$W2A_DIR/fake-dnsdist-gnutls"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s' "$DNSDIST_HAS_GNUTLS"
) || _w2a_g1="ERR"
_w2a_g2=$(
    GODNS_STATS_DIR="$W2A_DIR/caps_gnu"
    DNSDIST_BIN="$W2A_DIR/fake-dnsdist-gnutls"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s' "$DNSDIST_HAS_GNUTLS"
) || _w2a_g2="ERR"
_w2a_g_calls=$(wc -l < "$W2A_GNU_CNT" | tr -d ' ')
if [ "$_w2a_g1" = "yes" ] && [ "$_w2a_g2" = "yes" ] && [ "$_w2a_g_calls" = "1" ] \
   && grep -q '^KEY=v2|' "$W2A_DIR/caps_gnu/.dnsdist-caps" \
   && grep -q '^HAS_GNUTLS=yes$' "$W2A_DIR/caps_gnu/.dnsdist-caps"; then
    ok "Wave 2A: DNSDIST_HAS_GNUTLS=yes detected from gnutls feature and cached in v2 .dnsdist-caps"
else
    bad "Wave 2A: gnutls probe/cache failed: g1=[$_w2a_g1] g2=[$_w2a_g2] calls=$_w2a_g_calls"
fi

# 21.2 Stale v1 .dnsdist-caps cache (missing HAS_GNUTLS) is invalidated and upgraded to v2
_w2a_stat=$(stat -L -c '%i:%Y:%s' "$W2A_DIR/fake-dnsdist-gnutls" 2>/dev/null \
            || stat -L -f '%i:%m:%z' "$W2A_DIR/fake-dnsdist-gnutls" 2>/dev/null || echo "")
cat > "$W2A_DIR/caps_v1/.dnsdist-caps" <<EOF
KEY=v1|${W2A_DIR}/fake-dnsdist-gnutls|${_w2a_stat}
VERSION=2.0.12
VER_MAJOR=2
VER_MINOR=0
FEATURES=dns-over-https(nghttp2) dns-over-tls(gnutls openssl) libsodium
HAS_DOH=yes
HAS_DOT=yes
HAS_DOQ=no
HAS_CONSOLE=yes
HAS_LAZY_HC=yes
HAS_LAZY_BACKOFF=yes
HAS_TUNED_CACHE=yes
HAS_TUNED_SRV=yes
HAS_TUNED_LISTEN=yes
HAS_TUNED_TCP=yes
EOF
_w2a_v1_res=$(
    GODNS_STATS_DIR="$W2A_DIR/caps_v1"
    DNSDIST_BIN="$W2A_DIR/fake-dnsdist-gnutls"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s' "$DNSDIST_HAS_GNUTLS"
) || _w2a_v1_res="ERR"
_w2a_g_calls2=$(wc -l < "$W2A_GNU_CNT" | tr -d ' ')
if [ "$_w2a_v1_res" = "yes" ] && [ "$_w2a_g_calls2" = "2" ] \
   && grep -q '^KEY=v2|' "$W2A_DIR/caps_v1/.dnsdist-caps" \
   && grep -q '^HAS_GNUTLS=yes$' "$W2A_DIR/caps_v1/.dnsdist-caps"; then
    ok "Wave 2A: stale v1 .dnsdist-caps cache invalidates and upgrades cleanly to v2 with HAS_GNUTLS"
else
    bad "Wave 2A: v1 cache upgrade failed: res=[$_w2a_v1_res] calls=$_w2a_g_calls2"
fi

# 21.3 Detect DNSDIST_HAS_GNUTLS=no on openssl-only binary and restore from cache
_w2a_o1=$(
    GODNS_STATS_DIR="$W2A_DIR/caps_ossl"
    DNSDIST_BIN="$W2A_DIR/fake-dnsdist-openssl-only"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s' "$DNSDIST_HAS_GNUTLS"
) || _w2a_o1="ERR"
_w2a_o2=$(
    GODNS_STATS_DIR="$W2A_DIR/caps_ossl"
    DNSDIST_BIN="$W2A_DIR/fake-dnsdist-openssl-only"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s' "$DNSDIST_HAS_GNUTLS"
) || _w2a_o2="ERR"
_w2a_o_calls=$(wc -l < "$W2A_OSSL_CNT" | tr -d ' ')
if [ "$_w2a_o1" = "no" ] && [ "$_w2a_o2" = "no" ] && [ "$_w2a_o_calls" = "1" ] \
   && grep -q '^HAS_GNUTLS=no$' "$W2A_DIR/caps_ossl/.dnsdist-caps"; then
    ok "Wave 2A: DNSDIST_HAS_GNUTLS=no detected on openssl-only build and persisted in cache"
else
    bad "Wave 2A: openssl-only probe failed: o1=[$_w2a_o1] o2=[$_w2a_o2] calls=$_w2a_o_calls"
fi

# 21.4 Missing binary preserves default DNSDIST_HAS_GNUTLS=yes
_w2a_miss=$(
    DNSDIST_BIN="$W2A_DIR/no-such-dnsdist-bin"
    DNSDIST_HAS_GNUTLS="no"
    dnsdist_probe_capabilities >/dev/null 2>&1 || true
    printf '%s' "$DNSDIST_HAS_GNUTLS"
)
if [ "$_w2a_miss" = "yes" ]; then
    ok "Wave 2A: DNSDIST_HAS_GNUTLS defaults to yes when dnsdist binary is unavailable"
else
    bad "Wave 2A: missing binary default failed: got=[$_w2a_miss]"
fi

# 21.5 Render config assertions: cert_mode=ip vs cert_mode=domain vs DNSDIST_HAS_GNUTLS=no
(
    GODNS_ETC="$W2A_DIR"
    GODNS_CONFIG="$W2A_DIR/config_ip.json"
    GODNS_USERS_FILE="$W2A_DIR/no_users.json"
    cat > "$GODNS_CONFIG" <<EOF
{
  "cert_mode": "ip",
  "cert_host": "203.0.113.10",
  "domain": "",
  "doh_port": "8443",
  "dot_port": "8853",
  "dot_enabled": "yes",
  "doh_path": "/secret-ip-probe",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "console": "no"
}
EOF
    DNSDIST_HAS_GNUTLS="yes"
    dnsdist_render_config "$W2A_DIR/ip_gnutls.conf" >/dev/null
    dnsdist_render_config "$W2A_DIR/ip_gnutls_noextras.conf" "no" "no" >/dev/null
    DNSDIST_HAS_GNUTLS="no"
    dnsdist_render_config "$W2A_DIR/ip_nognutls.conf" >/dev/null

    GODNS_CONFIG="$W2A_DIR/config_domain.json"
    cat > "$GODNS_CONFIG" <<EOF
{
  "cert_mode": "domain",
  "domain": "dns.example.invalid",
  "cert_file": "${W2A_DIR}/tls/ip/current/fullchain.pem",
  "key_file": "${W2A_DIR}/tls/ip/current/privkey.pem",
  "doh_port": "8443",
  "dot_port": "8853",
  "dot_enabled": "yes",
  "doh_path": "/secret-dom-probe",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "console": "no"
}
EOF
    DNSDIST_HAS_GNUTLS="yes"
    dnsdist_render_config "$W2A_DIR/domain_gnutls.conf" >/dev/null
)

if grep -q "^addDOHLocal(.*provider='gnutls'" "$W2A_DIR/ip_gnutls.conf" \
   && grep -q "^addTLSLocal(.*provider='gnutls'" "$W2A_DIR/ip_gnutls.conf" \
   && grep -q "^addDOHLocal(.*provider='gnutls'" "$W2A_DIR/ip_gnutls_noextras.conf" \
   && grep -q "^addTLSLocal(.*provider='gnutls'" "$W2A_DIR/ip_gnutls_noextras.conf" \
   && python3 "$WORK/luacheck.py" "$W2A_DIR/ip_gnutls.conf" >/dev/null \
   && python3 "$WORK/luacheck.py" "$W2A_DIR/ip_gnutls_noextras.conf" >/dev/null; then
    ok "Wave 2A: cert_mode=ip + DNSDIST_HAS_GNUTLS=yes emits provider='gnutls' on addDOHLocal and addTLSLocal (including no-extras fallback)"
else
    bad "Wave 2A: provider='gnutls' missing or invalid Lua in cert_mode=ip config"
fi

if ! grep -q "provider=" "$W2A_DIR/ip_nognutls.conf" \
   && python3 "$WORK/luacheck.py" "$W2A_DIR/ip_nognutls.conf" >/dev/null; then
    ok "Wave 2A: cert_mode=ip + DNSDIST_HAS_GNUTLS=no omits provider='gnutls'"
else
    bad "Wave 2A: provider='gnutls' should be omitted when DNSDIST_HAS_GNUTLS=no"
fi

if ! grep -q "provider=" "$W2A_DIR/domain_gnutls.conf" \
   && python3 "$WORK/luacheck.py" "$W2A_DIR/domain_gnutls.conf" >/dev/null; then
    ok "Wave 2A: cert_mode=domain leaves addDOHLocal/addTLSLocal untouched without provider='gnutls'"
else
    bad "Wave 2A: cert_mode=domain unexpectedly emitted provider= option"
fi

echo
echo "== 22. Wave 3: bench.py fast parallel execution, inline retry, budget cap & bench.sh =="
W3_DIR="$WORK/w3_bench"
mkdir -p "$W3_DIR"

# 22.1 bench.py defaults, shared SSLContext singleton, overlapped inline retry,
#      retry budget cutoff, DoT tarpit deadline cap, and DoH --fail-early + stdin URL
_w3_py=$(python3 - "$REPO/lib/bench.py" "$W3_DIR" <<'PY'
import importlib.util, os, socket, stat, sys, threading, time

spec = importlib.util.spec_from_file_location("bench_w3", sys.argv[1])
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
w3 = sys.argv[2]

# (a) Tuned defaults
assert b.PROBES == 4, f"expected PROBES=4, got {b.PROBES}"
assert b.TIMEOUT == 2.0, f"expected TIMEOUT=2.0, got {b.TIMEOUT}"
assert b.PARALLEL == 32, f"expected PARALLEL=32, got {b.PARALLEL}"
assert b.CAND_BUDGET == 3.0, f"expected CAND_BUDGET=3.0, got {b.CAND_BUDGET}"

# (b) Shared SSLContext singleton across threads
ctxs = []
def _grab():
    ctxs.append(id(b._dot_ssl_context()))
threads = [threading.Thread(target=_grab) for _ in range(8)]
for t in threads: t.start()
for t in threads: t.join()
assert len(set(ctxs)) == 1, f"expected 1 shared SSLContext, got {len(set(ctxs))}"

# (c) Inline retry overlaps slow peer (no global Wave-2 barrier)
orig_probe = b._safe_probe
orig_budget = b.CAND_BUDGET
orig_timeout = b.TIMEOUT
try:
    b.CAND_BUDGET = 1.5
    calls = {"flaky": 0, "slow": 0}
    def fake_overlap(cand):
        cid = cand["id"]
        calls[cid] += 1
        if cid == "slow":
            time.sleep(0.32)
            return {"proto": "dot", "cold_ms": None, "warm_ms": None,
                    "probes_ok": 0, "probes": 4, "degraded": False,
                    "degraded_reason": None, "error": "timed out", "error_class": "timeout"}
        time.sleep(0.04)
        if calls["flaky"] == 1:
            return {"proto": "dot", "cold_ms": 40.0, "warm_ms": None, "handshake_ms": 25.0,
                    "probes_ok": 1, "probes": 4, "degraded": False,
                    "degraded_reason": None, "error": None, "error_class": None}
        return {"proto": "dot", "cold_ms": 40.0, "warm_ms": 11.5, "handshake_ms": 25.0,
                "probes_ok": 4, "probes": 4, "degraded": False,
                "degraded_reason": None, "error": None, "error_class": None}
    b._safe_probe = fake_overlap
    t0 = time.monotonic()
    res = b.run([{"id": "slow", "proto": "dot"}, {"id": "flaky", "proto": "dot"}])
    dt = time.monotonic() - t0
    assert res["flaky"]["warm_ms"] == 11.5 and res["flaky"].get("retried") is True
    assert res["slow"]["error_class"] == "timeout"
    assert calls["flaky"] == 2 and calls["slow"] == 1
    assert dt < 0.42, f"inline retry serialized behind slow peer: elapsed={dt:.3f}s"

    # (d) Tight budget skips retry and falls back cleanly to estimated_from_cold
    b.CAND_BUDGET = 0.24
    tight_calls = [0]
    def fake_tight(cand):
        tight_calls[0] += 1
        time.sleep(0.18)
        return {"proto": "dot", "cold_ms": 180.0, "warm_ms": None, "handshake_ms": 120.0,
                "probes_ok": 1, "probes": 4, "degraded": False,
                "degraded_reason": None, "error": None, "error_class": None}
    b._safe_probe = fake_tight
    res2 = b.run([{"id": "tight", "proto": "dot"}])
    assert tight_calls[0] == 1, f"expected retry skipped under tight budget, got {tight_calls[0]}"
    assert res2["tight"]["warm_ms"] == 60.0 and res2["tight"]["degraded_reason"] == "estimated_from_cold"
finally:
    b._safe_probe = orig_probe
    b.CAND_BUDGET = orig_budget
    b.TIMEOUT = orig_timeout

# (e) DoT TCP+TLS tarpit is strictly bounded by CAND_BUDGET even when TIMEOUT > CAND_BUDGET
srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", 0))
tarpit_port = srv.getsockname()[1]
srv.listen(4)
accepted = []
stop_ev = threading.Event()
def _tarpit():
    srv.settimeout(0.1)
    while not stop_ev.is_set():
        try:
            c, _ = srv.accept()
            accepted.append(c)
        except socket.timeout:
            pass
        except OSError:
            break
th = threading.Thread(target=_tarpit, daemon=True)
th.start()
try:
    b.TIMEOUT = 2.0
    b.CAND_BUDGET = 0.30
    t0 = time.monotonic()
    rt = b.probe_dot({"id": "tarpit", "proto": "dot", "host": "tarpit.invalid", "ip": "127.0.0.1", "port": tarpit_port})
    dt = time.monotonic() - t0
    assert rt["error_class"] == "timeout", f"expected timeout on tarpit, got {rt}"
    assert dt < 0.70, f"tarpit exceeded CAND_BUDGET cap: {dt:.2f}s"
finally:
    stop_ev.set()
    srv.close()
    for c in accepted:
        try: c.close()
        except OSError: pass
    th.join(timeout=1.0)
    b.TIMEOUT = orig_timeout
    b.CAND_BUDGET = orig_budget

# (f) DoH passes --fail-early + -K - and NEVER passes URL in curl argv
fk_curl = os.path.join(w3, "fakecurl")
fk_argv = os.path.join(w3, "curl.argv")
fk_cfg = os.path.join(w3, "curl.cfg")
with open(fk_curl, "w", encoding="utf-8") as fh:
    fh.write(f"""#!/bin/sh
case " $* " in *" -V "*) echo "curl 8.5.0"; echo "Features: HTTP2 SSL"; exit 0 ;; esac
printf '%s\\n' "$@" > "{fk_argv}"
cat > "{fk_cfg}"
exit 28
""")
os.chmod(fk_curl, os.stat(fk_curl).st_mode | stat.S_IXUSR)
b.CURL = fk_curl
b._CURL_STATE.update({"checked": False, "path": None, "http2": False, "fail_early": False, "reason": None})
rd = b.probe_doh({"id": "doh-sec", "proto": "doh", "url": "https://dns.example/top-secret-w3", "ip": "192.0.2.1"})
assert rd["error_class"] == "timeout"
argv_txt = open(fk_argv, encoding="utf-8").read()
cfg_txt = open(fk_cfg, encoding="utf-8").read()
assert "--fail-early" in argv_txt.splitlines(), f"missing --fail-early in argv: {argv_txt}"
assert "-K" in argv_txt.splitlines(), f"missing -K in argv: {argv_txt}"
assert "top-secret-w3" not in argv_txt and "https://" not in argv_txt, f"URL leaked in argv: {argv_txt}"
assert cfg_txt.count('url = "https://dns.example/top-secret-w3') == 4, f"expected 4 URLs in stdin cfg: {cfg_txt}"
print("OK")
PY
) || _w3_py="ERR:$?"
if [ "$_w3_py" = "OK" ]; then
    ok "Wave 3: bench.py defaults (4/2s/32/3s), shared SSLContext, overlapped inline retry, tarpit cap, and DoH --fail-early verified"
else
    bad "Wave 3: bench.py checks failed: $_w3_py"
fi

# 22.2 bench.sh fast-path single-line JSON check, corrupt JSON rejection, and 1x _engine_prefer_ipv6 caching
_w3_sh=$(
    . "$REPO/lib/bench.sh"
    # Fast-path valid single-line JSON + fallback corrupt JSON rejection
    cat > "$W3_DIR/fake_bench_ok.py" <<'PY'
import sys
sys.stderr.write("bench: diagnostic line\n")
print('{"elapsed_s": 0.12, "config": {"probes": 4}, "results": {"cf": {"id": "cf", "warm_ms": 5.0}}}')
PY
    cat > "$W3_DIR/fake_bench_bad.py" <<'PY'
print('{"elapsed_s": 0.12, "results": {TRUNCATED')
PY
    printf '[{"id":"cf","proto":"dot","host":"one.one.one.one","ip":"1.1.1.1"}]\n' > "$W3_DIR/cand.json"
    out_ok=$(GODNS_BENCH_PY="$W3_DIR/fake_bench_ok.py" GODNS_LOG="$W3_DIR/no_such_dir/godns.log" bench_run "$W3_DIR/cand.json" 2>"$W3_DIR/ok.err") || exit 11
    [ -s "$out_ok" ] && [ ! -s "$W3_DIR/ok.err" ] || exit 12
    rm -f "$out_ok"
    if GODNS_BENCH_PY="$W3_DIR/fake_bench_bad.py" bench_run "$W3_DIR/cand.json" >/dev/null 2>&1; then
        exit 13
    fi
    # bench_run_all calls _engine_prefer_ipv6 at most ONCE across multiple providers
    : > "$W3_DIR/v6_calls.log"
    _engine_prefer_ipv6() { echo "called" >> "$W3_DIR/v6_calls.log"; return 1; }
    prov_list_ids() { printf 'p1 p2 p3 p4 p5\n'; }
    prov_field() {
        if [ "$2" = "proto" ]; then echo "dot"
        elif [ "$2" = "dot_host" ]; then echo "${1}.example.invalid"
        elif [ "$2" = "dot_port" ]; then echo "853"
        fi
    }
    prov_bootstrap_ips() { echo "192.0.2.1"; }
    out_all=$(unset GODNS_PREFER_IPV6; GODNS_BENCH_PY="$W3_DIR/fake_bench_ok.py" bench_run_all 2>/dev/null) || exit 14
    rm -f "$out_all"
    v6n=$(wc -l < "$W3_DIR/v6_calls.log" | tr -d ' ')
    [ "$v6n" = "1" ] || exit 15
    echo "OK"
) || _w3_sh="ERR:$?"
if [ "$_w3_sh" = "OK" ]; then
    ok "Wave 3: bench.sh validates fast-path JSON, rejects corrupt JSON, silences missing log dir, and checks _engine_prefer_ipv6 once"
else
    bad "Wave 3: bench.sh checks failed: $_w3_sh"
fi

echo
echo "== 23. Wave 2 (v1.4.0): LuaJIT FFI UNIX datagram query tap & godns_frule tags =="
W2_QLOG_DIR="$WORK/w2_qlog"
mkdir -p "$W2_QLOG_DIR/certs"
cp "$WORK/certs_wc/fullchain.pem" "$W2_QLOG_DIR/certs/fullchain.pem" 2>/dev/null || : > "$W2_QLOG_DIR/certs/fullchain.pem"
cp "$WORK/certs_wc/privkey.pem" "$W2_QLOG_DIR/certs/privkey.pem" 2>/dev/null || : > "$W2_QLOG_DIR/certs/privkey.pem"

cat > "$W2_QLOG_DIR/users.json" <<'EOF'
{
  "version": 1,
  "users": [
    {"id": "u_aabbccdd", "name": "Paused", "slug": "paused", "token": "PausedTok1234", "path": "dns/PausedTok1234", "enabled": false, "filter_mode": "global"}
  ]
}
EOF
cat > "$W2_QLOG_DIR/config.json" <<EOF
{
  "domain": "qlog.example.invalid",
  "cert_path": "${W2_QLOG_DIR}/certs/fullchain.pem",
  "key_path": "${W2_QLOG_DIR}/certs/privkey.pem",
  "doh_port": "8443",
  "dot_port": "8853",
  "dot_enabled": "no",
  "doh_path": "/secret-qlog-path",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "filters_enabled": "yes",
  "filters_action": "nxdomain",
  "console": "no"
}
EOF

# 23.1 Default (want_extras=yes, qlog_enabled unset -> yes) emits FFI query tap,
#      escapes hostile GODNS_QLOG_SOCK safely, sets all godns_frule tags,
#      and places godns-qlog-t0 AFTER filter-respond and BEFORE newServer.
(
    GODNS_CONFIG="$W2_QLOG_DIR/config.json"
    GODNS_USERS_FILE="$W2_QLOG_DIR/users.json"
    GODNS_FILTERS_VAR="$W2_QLOG_DIR/filters"
    GODNS_QLOG_SOCK="/run/godns/it's\\qlog.sock"
    dnsdist_render_config "$W2_QLOG_DIR/qlog_on.conf" >/dev/null
    dnsdist_render_config "$W2_QLOG_DIR/qlog_noextras.conf" "no" "no" >/dev/null
)
_ql_f="$W2_QLOG_DIR/qlog_on.conf"
_ln_q_fr=$(grep -n "godns-filter-respond" "$_ql_f" | head -1 | cut -d: -f1)
_ln_q_t0=$(grep -n "godns-qlog-t0" "$_ql_f" | head -1 | cut -d: -f1)
_ln_q_ns=$(grep -n "^newServer(" "$_ql_f" | head -1 | cut -d: -f1)
if grep -q "local ok_ffi, ffi = pcall(require, 'ffi')" "$_ql_f" \
   && grep -q "ffi.os ~= 'Linux'" "$_ql_f" \
   && grep -q "ffi.C.socket(1, 526338, 0)" "$_ql_f" \
   && grep -qF "local sock_path = '/run/godns/it\\'s\\\\qlog.sock'" "$_ql_f" \
   && grep -q "addAction(AllRule(), LuaAction(godns_qlog_stamp_t0), {name='godns-qlog-t0'})" "$_ql_f" \
   && grep -q "addResponseAction(AllRule(), LuaResponseAction(godns_qlog_make_cb('ups')), {name='godns-qlog-ups'})" "$_ql_f" \
   && grep -q "addCacheHitResponseAction(AllRule(), LuaResponseAction(godns_qlog_make_cb('cache')), {name='godns-qlog-cache'})" "$_ql_f" \
   && grep -q "addSelfAnsweredResponseAction(AllRule(), LuaResponseAction(godns_qlog_make_cb('self')), {name='godns-qlog-self'})" "$_ql_f" \
   && grep -q "SetTagAction('godns_frule', 'any')" "$_ql_f" \
   && grep -q "SetTagAction('godns_frule', 'paused')" "$_ql_f" \
   && grep -qF "AndRule({NotRule(TagRule('godns_fmode', 'off')), TagRule('godns_allowed', '1')}), SetTagAction('godns_frule', 'allow_imp')" "$_ql_f" \
   && grep -qF "AndRule({NotRule(TagRule('godns_fmode', 'off')), TagRule('godns_allowed', '1'), NotRule(TagRule('godns_frule'))}), SetTagAction('godns_frule', 'allow')" "$_ql_f" \
   && grep -q "SetTagAction('godns_frule', 'block')" "$_ql_f" \
   && grep -qF "local alw = (fr == 'allow' or fr == 'allow_imp') and '1' or '0'" "$_ql_f" \
   && [ -n "$_ln_q_fr" ] && [ -n "$_ln_q_t0" ] && [ -n "$_ln_q_ns" ] \
   && [ "$_ln_q_fr" -lt "$_ln_q_t0" ] && [ "$_ln_q_t0" -lt "$_ln_q_ns" ] \
   && python3 "$WORK/luacheck.py" "$_ql_f" >/dev/null; then
    ok "Wave 2: FFI query tap emitted with SOCK_CLOEXEC, escaped GODNS_QLOG_SOCK, subject-gated godns_frule tags, and post-filter/pre-upstream order"
else
    bad "Wave 2: FFI query tap assertions failed (fr=$_ln_q_fr t0=$_ln_q_t0 ns=$_ln_q_ns)"
fi

# Real dnsdist --check-config validation on qlog_on.conf when dnsdist is installed locally
if dnsdist_probe_capabilities >/dev/null 2>&1 && [ -s "$W2_QLOG_DIR/certs/fullchain.pem" ]; then
    if dnsdist_check_config "$_ql_f"; then
        ok "Wave 2: real dnsdist --check-config OK on FFI query tap config"
    else
        bad "Wave 2: real dnsdist --check-config failed on qlog_on.conf: $DNSDIST_CHECK_OUTPUT"
    fi
fi

# 23.2 want_extras=no omits query tap; qlog_enabled=no omits query tap; config qlog_sock works when env unset
cat > "$W2_QLOG_DIR/config_off.json" <<EOF
{
  "domain": "qlog.example.invalid",
  "cert_path": "${W2_QLOG_DIR}/certs/fullchain.pem",
  "key_path": "${W2_QLOG_DIR}/certs/privkey.pem",
  "doh_port": "8443",
  "dot_port": "8853",
  "dot_enabled": "no",
  "doh_path": "/secret-qlog-path",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "qlog_enabled": "no",
  "console": "no"
}
EOF
cat > "$W2_QLOG_DIR/config_cfg_sock.json" <<EOF
{
  "domain": "qlog.example.invalid",
  "cert_path": "${W2_QLOG_DIR}/certs/fullchain.pem",
  "key_path": "${W2_QLOG_DIR}/certs/privkey.pem",
  "doh_port": "8443",
  "dot_port": "8853",
  "dot_enabled": "no",
  "doh_path": "/secret-qlog-path",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "qlog_sock": "/var/run/custom-qlog.sock",
  "console": "no"
}
EOF
(
    GODNS_CONFIG="$W2_QLOG_DIR/config_off.json"
    GODNS_USERS_FILE="$W2_QLOG_DIR/no_users.json"
    unset GODNS_QLOG_SOCK
    dnsdist_render_config "$W2_QLOG_DIR/qlog_off.conf" >/dev/null
    GODNS_CONFIG="$W2_QLOG_DIR/config_cfg_sock.json"
    dnsdist_render_config "$W2_QLOG_DIR/qlog_cfg_sock.conf" >/dev/null
)
if ! grep -q "godns-qlog-" "$W2_QLOG_DIR/qlog_noextras.conf" \
   && ! grep -q "godns-qlog-" "$W2_QLOG_DIR/qlog_off.conf" \
   && grep -q "local sock_path = '/var/run/custom-qlog.sock'" "$W2_QLOG_DIR/qlog_cfg_sock.conf" \
   && python3 "$WORK/luacheck.py" "$W2_QLOG_DIR/qlog_off.conf" >/dev/null \
   && python3 "$WORK/luacheck.py" "$W2_QLOG_DIR/qlog_cfg_sock.conf" >/dev/null; then
    ok "Wave 2: query tap omitted on want_extras=no and qlog_enabled=no; qlog_sock config key honored"
else
    bad "Wave 2: query tap toggle or qlog_sock config key check failed"
fi

echo
echo "== 24. Wave 4 (v1.3.3): upstream sockets=4, lazyHealthCheck gating & bench.py CONNECT_TIMEOUT =="
W4_DIR="$WORK/w4_opt"
mkdir -p "$W4_DIR/certs" "$W4_DIR/caps"
cp "$WORK/certs_wc/fullchain.pem" "$W4_DIR/certs/fullchain.pem" 2>/dev/null || : > "$W4_DIR/certs/fullchain.pem"
cp "$WORK/certs_wc/privkey.pem" "$W4_DIR/certs/privkey.pem" 2>/dev/null || : > "$W4_DIR/certs/privkey.pem"

cat > "$W4_DIR/config.json" <<EOF
{
  "domain": "w4.example.invalid",
  "cert_path": "${W4_DIR}/certs/fullchain.pem",
  "key_path": "${W4_DIR}/certs/privkey.pem",
  "doh_port": "8443",
  "dot_port": "8853",
  "dot_enabled": "no",
  "doh_path": "/secret-w4-path",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|;google|doh|8.8.8.8|443|dns.google|/dns-query",
  "policy": "fastest",
  "console": "no"
}
EOF

# 24.1 sockets=4 + maxInFlight=64 emitted on BOTH DoT and DoH when tuned+extras=yes,
#      and omitted on both when want_extras=no or DNSDIST_HAS_TUNED_SRV=no.
#      lazyHealthCheck gated by both DNSDIST_HAS_LAZY_HC and want_extras.
(
    GODNS_CONFIG="$W4_DIR/config.json"
    GODNS_USERS_FILE="$W4_DIR/no_users.json"
    DNSDIST_HAS_TUNED_SRV="yes"
    DNSDIST_HAS_LAZY_HC="yes"
    DNSDIST_HAS_LAZY_BACKOFF="yes"
    dnsdist_render_config "$W4_DIR/tuned_lazy.conf" "yes" "yes" >/dev/null
    dnsdist_render_config "$W4_DIR/no_extras.conf" "no" "no" >/dev/null
    DNSDIST_HAS_TUNED_SRV="no"
    dnsdist_render_config "$W4_DIR/no_tuned_srv.conf" "yes" "yes" >/dev/null
    DNSDIST_HAS_TUNED_SRV="yes"
    DNSDIST_HAS_LAZY_HC="no"
    dnsdist_render_config "$W4_DIR/no_lazy_hc.conf" "yes" "yes" >/dev/null
)
_w4_dot_line=$(grep "name='cloudflare'" "$W4_DIR/tuned_lazy.conf" | head -n1)
_w4_doh_line=$(grep "name='google'" "$W4_DIR/tuned_lazy.conf" | head -n1)
if printf '%s\n' "$_w4_dot_line" | grep -q "sockets=4, maxInFlight=64," \
   && printf '%s\n' "$_w4_doh_line" | grep -q "sockets=4, maxInFlight=64," \
   && printf '%s\n' "$_w4_dot_line" | grep -q "healthCheckMode='lazy'" \
   && printf '%s\n' "$_w4_doh_line" | grep -q "healthCheckMode='lazy'" \
   && ! grep -q "sockets=4" "$W4_DIR/no_extras.conf" \
   && ! grep -q "healthCheckMode='lazy'" "$W4_DIR/no_extras.conf" \
   && grep -q "checkInterval=15, checkTimeout=2000" "$W4_DIR/no_extras.conf" \
   && ! grep -q "sockets=4" "$W4_DIR/no_tuned_srv.conf" \
   && grep -q "healthCheckMode='lazy'" "$W4_DIR/no_tuned_srv.conf" \
   && grep -q "sockets=4, maxInFlight=64," "$W4_DIR/no_lazy_hc.conf" \
   && ! grep -q "healthCheckMode='lazy'" "$W4_DIR/no_lazy_hc.conf" \
   && grep -q "checkInterval=15, checkTimeout=2000" "$W4_DIR/no_lazy_hc.conf" \
   && python3 "$WORK/luacheck.py" "$W4_DIR/tuned_lazy.conf" >/dev/null \
   && python3 "$WORK/luacheck.py" "$W4_DIR/no_extras.conf" >/dev/null \
   && python3 "$WORK/luacheck.py" "$W4_DIR/no_tuned_srv.conf" >/dev/null \
   && python3 "$WORK/luacheck.py" "$W4_DIR/no_lazy_hc.conf" >/dev/null; then
    ok "Wave 4: DoT+DoH emit sockets=4 + maxInFlight=64 and gate lazyHealthCheck cleanly on caps and want_extras"
else
    bad "Wave 4: sockets=4 / lazyHealthCheck rendering check failed"
fi

# 24.2 Capability probe rejects sockets=4 cleanly -> DNSDIST_HAS_TUNED_SRV=no while keeping lazy HC
cat > "$W4_DIR/fake-no-sockets" <<'EOF'
#!/bin/sh
if [ "$1" = "--version" ]; then
    echo "dnsdist 1.9.10 (Lua 5.4)"
    echo "Enabled features: dns-over-https(nghttp2) dns-over-tls(openssl) libsodium"
    exit 0
fi
if [ "$1" = "--check-config" ] && [ "$2" = "-C" ] && [ -r "$3" ]; then
    if grep -q 'sockets=4' "$3"; then
        echo "newServer: Unknown key 'sockets' given - ignored"
        echo "Configuration OK!"
        exit 0
    fi
    echo "Configuration OK!"
    exit 0
fi
exit 0
EOF
chmod +x "$W4_DIR/fake-no-sockets"
_w4_probe=$(
    GODNS_STATS_DIR="$W4_DIR/caps"
    DNSDIST_BIN="$W4_DIR/fake-no-sockets"
    dnsdist_probe_capabilities >/dev/null 2>&1 || exit 1
    printf '%s|%s' "$DNSDIST_HAS_TUNED_SRV" "$DNSDIST_HAS_LAZY_HC"
) || _w4_probe="ERR"
if [ "$_w4_probe" = "no|yes" ]; then
    ok "Wave 4: capability probe detects sockets=4 rejection and falls back DNSDIST_HAS_TUNED_SRV=no"
else
    bad "Wave 4: sockets=4 capability probe isolation failed: [$_w4_probe]"
fi

# Real dnsdist --check-config validation on DoT+DoH sockets=4 + lazyHealthCheck config
if dnsdist_probe_capabilities >/dev/null 2>&1 && [ -s "$W4_DIR/certs/fullchain.pem" ]; then
    if dnsdist_check_config "$W4_DIR/tuned_lazy.conf" \
       && ! printf '%s' "$DNSDIST_CHECK_OUTPUT" | grep -q 'Unknown key'; then
        ok "Wave 4: real dnsdist --check-config OK (zero Unknown key) on DoT+DoH sockets=4 + lazyHealthCheck"
    else
        bad "Wave 4: real dnsdist --check-config failed on tuned_lazy.conf: $DNSDIST_CHECK_OUTPUT"
    fi
fi

# 24.3 bench.py Wave 4: CONNECT_TIMEOUT default (1.0s), env override, DoT connect bound,
#      DoH --connect-timeout=1.00 + single curl HTTP/2 + zero URL in argv, JSON config field
_w4_py=$(python3 - "$REPO/lib/bench.py" "$W4_DIR" <<'PY'
import importlib.util, json, os, stat, subprocess, sys

bench_path = sys.argv[1]
w4 = sys.argv[2]

spec = importlib.util.spec_from_file_location("bench_w4", bench_path)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

# (a) Default CONNECT_TIMEOUT is 1.0 (min(1.0, TIMEOUT * 0.5))
assert b.CONNECT_TIMEOUT == 1.0, f"expected CONNECT_TIMEOUT=1.0, got {b.CONNECT_TIMEOUT}"

# (b) GODNS_CONNECT_TIMEOUT env override + clamping
env_ov = dict(os.environ)
env_ov["GODNS_CONNECT_TIMEOUT"] = "0.65"
p_ov = subprocess.run(
    [sys.executable, bench_path, "-"],
    input="[]\n", text=True, capture_output=True, env=env_ov, check=True,
)
cfg_ov = json.loads(p_ov.stdout)["config"]
assert cfg_ov["connect_timeout_s"] == 0.65, f"expected connect_timeout_s=0.65, got {cfg_ov}"

# (c) probe_dot passes min(CONNECT_TIMEOUT, TIMEOUT, rem) to _connect_tcp
seen_to = []
orig_conn = b._connect_tcp
orig_to = b.TIMEOUT
orig_ct = b.CONNECT_TIMEOUT
try:
    def _rec_conn(ip_clean, port, timeout):
        seen_to.append(round(timeout, 3))
        raise TimeoutError("simulated connect timeout")
    b._connect_tcp = _rec_conn
    b.TIMEOUT = 2.0
    b.CONNECT_TIMEOUT = 1.0
    r1 = b.probe_dot({"id": "bh1", "proto": "dot", "host": "bh.invalid", "ip": "192.0.2.1", "port": 853})
    assert r1["error_class"] == "timeout"
    assert seen_to[-1] <= 1.001 and seen_to[-1] >= 0.99, f"expected ~1.0s connect timeout, got {seen_to[-1]}"

    # Monkey-patched small TIMEOUT still takes precedence over CONNECT_TIMEOUT
    b.TIMEOUT = 0.4
    r2 = b.probe_dot({"id": "bh2", "proto": "dot", "host": "bh.invalid", "ip": "192.0.2.1", "port": 853})
    assert r2["error_class"] == "timeout"
    assert seen_to[-1] <= 0.401 and seen_to[-1] >= 0.39, f"expected ~0.4s connect timeout, got {seen_to[-1]}"
finally:
    b._connect_tcp = orig_conn
    b.TIMEOUT = orig_to
    b.CONNECT_TIMEOUT = orig_ct

# (d) probe_doh passes --connect-timeout 1.00, runs 1 curl --http2 invocation for all 4 probes,
#     and NEVER puts the URL in argv
fk_curl = os.path.join(w4, "fakecurl_w4")
fk_argv = os.path.join(w4, "curl_w4.argv")
fk_cfg = os.path.join(w4, "curl_w4.cfg")
fk_cnt = os.path.join(w4, "curl_w4.cnt")
with open(fk_curl, "w", encoding="utf-8") as fh:
    fh.write(f"""#!/bin/sh
case " $* " in *" -V "*) echo "curl 8.5.0"; echo "Features: HTTP2 SSL"; exit 0 ;; esac
echo x >> "{fk_cnt}"
printf '%s\\n' "$@" > "{fk_argv}"
cat > "{fk_cfg}"
exit 28
""")
os.chmod(fk_curl, os.stat(fk_curl).st_mode | stat.S_IXUSR)
b.CURL = fk_curl
b._CURL_STATE.update({"checked": False, "path": None, "http2": False, "fail_early": False, "reason": None})
rd = b.probe_doh({"id": "doh-w4", "proto": "doh", "url": "https://dns.example/secret-w4-tok", "ip": "192.0.2.1"})
assert rd["error_class"] == "timeout"
argv_lines = open(fk_argv, encoding="utf-8").read().splitlines()
cfg_txt = open(fk_cfg, encoding="utf-8").read()
cnt_lines = open(fk_cnt, encoding="utf-8").read().splitlines()
assert len(cnt_lines) == 1, f"expected single curl invocation, got {len(cnt_lines)}"
assert "--http2" in argv_lines, f"missing --http2: {argv_lines}"
idx_ct = argv_lines.index("--connect-timeout")
assert argv_lines[idx_ct + 1] == "1.00", f"expected --connect-timeout 1.00, got {argv_lines[idx_ct + 1]}"
assert "secret-w4-tok" not in "\n".join(argv_lines) and "https://" not in "\n".join(argv_lines)
assert cfg_txt.count('url = "https://dns.example/secret-w4-tok') == 4
print("OK")
PY
) || _w4_py="ERR:$?"
if [ "$_w4_py" = "OK" ]; then
    ok "Wave 4: bench.py CONNECT_TIMEOUT=1.0, env override, DoT connect cap, and DoH single-curl --connect-timeout 1.00 verified"
else
    bad "Wave 4: bench.py Wave 4 checks failed: $_w4_py"
fi

echo
echo "== 25. v1.3.5 Wave 1B: per-user/admin/dot SNI DNS gating & blocked_devices bypass =="
_w135_res=$(
    W135="$WORK/v135_sni_gate"
    mkdir -p "$W135/etc" "$W135/certs"
    touch "$W135/certs/fullchain.pem" "$W135/certs/privkey.pem"
    export GODNS_ETC="$W135/etc"
    export GODNS_CONFIG="$W135/etc/config.json"
    export GODNS_USERS_FILE="$W135/etc/users.json"
    export GODNS_SNI_CONFIG="$W135/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$W135/etc/sni-domains.list"
    export GODNS_UPSTREAMS="cloudflare|dot|1.1.1.1|853|one.one.one.one|"
    printf 'openai.com\n' > "$GODNS_SNI_DOMAINS"
    cat > "$GODNS_SNI_CONFIG" <<'JSON'
{
  "presets": ["openai"],
  "blocked_devices": [
    "203.0.113.55",
    "198.51.100.0/24",
    "2001:db8:abcd::42",
    "2001:db8:ef01::5/128",
    "::ffff:192.0.2.1/96",
    "::ffff:192.0.2.9/128",
    "0.0.0.0/0",
    "::/0",
    "not-an-ip",
    "203.0.113.99\n'); os.execute('bad')--"
  ]
}
JSON
    . "$REPO/lib/users.sh"
    config_set domain "dns.example.com"
    config_set doh_port "443"
    config_set dot_port "853"
    config_set dot_enabled "yes"
    config_set doh_path "/secretroot1234"
    config_set cert_file "$W135/certs/fullchain.pem"
    config_set key_file "$W135/certs/privkey.pem"
    config_set console_key "ZmFrZWtleWZha2VrZXlmYWtla2V5ZmFrZWtleTEyMzQ="

    _u_on=$(users_add "Phone On" "global" "") || exit 1
    _u_off=$(GODNS_USER_SNI_ENABLED="no" users_add "Tablet Off" "global" "") || exit 2

    DNSDIST_HAS_PROXY_PROTO="yes"
    # Baseline: sni_proxy_enabled=no -> zero SNI rules or bypass masks
    config_set sni_proxy_enabled "no"
    config_set sni_admin_enabled "no"
    config_set sni_dot_enabled "no"
    dnsdist_render_config "$W135/off.conf" >/dev/null 2>&1 || exit 3
    ! grep -q "godns_sni_off" "$W135/off.conf" || exit 4
    ! grep -q "godns-u-snioff-" "$W135/off.conf" || exit 5
    ! grep -q "203.0.113.55" "$W135/off.conf" || exit 6
    ! grep -q "proxyProtocolOutsideTLS" "$W135/off.conf" || exit 7

    # Active: sni_proxy_enabled=yes with _admin=no, _dot=no, _u_off=false, _u_on=true + blocked_devices
    config_set sni_proxy_enabled "yes"
    config_set sni_internal_doh_port "10443"
    config_set sni_spoof_ipv4 "203.0.113.10"
    config_set sni_spoof_ipv6 ""
    dnsdist_render_config "$W135/on.conf" >/dev/null 2>&1 || exit 8

    grep -qF "setProxyProtocolACL({'127.83.78.73/32'})" "$W135/on.conf" || exit 9
    grep -qE "addDOHLocal\('127\.0\.0\.1:10443'.*proxyProtocolOutsideTLS=true" "$W135/on.conf" || exit 10
    grep -qF "addAction(TagRule('godns_user', '_admin'), SetTagAction('godns_sni_off', '1'), {name='godns-u-snioff-_admin'})" "$W135/on.conf" || exit 11
    grep -qF "addAction(TagRule('godns_user', '_dot'), SetTagAction('godns_sni_off', '1'), {name='godns-u-snioff-_dot'})" "$W135/on.conf" || exit 12
    grep -qF "addAction(TagRule('godns_user', '${_u_off}'), SetTagAction('godns_sni_off', '1'), {name='godns-u-snioff-${_u_off}'})" "$W135/on.conf" || exit 13
    ! grep -qF "godns-u-snioff-${_u_on}" "$W135/on.conf" || exit 14
    grep -qF "NotRule(TagRule('godns_sni_off', '1'))" "$W135/on.conf" || exit 15
    grep -qF "godns_sni_bypass:addMask('127.83.78.74/32')" "$W135/on.conf" || exit 16
    grep -qF "godns_sni_bypass:addMask('203.0.113.55/32')" "$W135/on.conf" || exit 17
    grep -qF "godns_sni_bypass:addMask('198.51.100.0/24')" "$W135/on.conf" || exit 18
    grep -qF "godns_sni_bypass:addMask('2001:db8:abcd::/64')" "$W135/on.conf" || exit 19
    grep -qF "godns_sni_bypass:addMask('2001:db8:ef01::/64')" "$W135/on.conf" || exit 25
    ! grep -qF "2001:db8:ef01::5/128" "$W135/on.conf" || exit 26
    grep -qF "godns_sni_bypass:addMask('192.0.2.9/32')" "$W135/on.conf" || exit 27
    ! grep -qF "192.0.2.1" "$W135/on.conf" || exit 28
    ! grep -qF "godns_sni_bypass:addMask('::ffff:" "$W135/on.conf" || exit 29
    ! grep -qF "::ffff:192.0.2." "$W135/on.conf" || exit 29
    ! grep -qF "0.0.0.0/0" "$W135/on.conf" || grep -q "setACL" "$W135/on.conf" || exit 20
    ! grep -q "godns_sni_bypass:addMask('0.0.0.0/0')" "$W135/on.conf" || exit 21
    ! grep -q "godns_sni_bypass:addMask('::/0')" "$W135/on.conf" || exit 22
    ! grep -q "os.execute" "$W135/on.conf" || exit 23
    # Verify godns-u-snioff-_dot runs strictly AFTER godns-u-q-_dot
    _l_dot=$(grep -n "godns-u-q-_dot" "$W135/on.conf" | head -1 | cut -d: -f1)
    _l_off=$(grep -n "godns-u-snioff-_dot" "$W135/on.conf" | head -1 | cut -d: -f1)
    [ "$_l_dot" -lt "$_l_off" ] || exit 24
    echo "OK"
) || _w135_res="ERR:$?"
if [ "$_w135_res" = "OK" ]; then
    ok "v1.3.5 Wave 1B: per-user/admin/dot godns-u-snioff-*, godns_sni_off rule, blocked_devices bypass validation & proxyProtocolOutsideTLS=true verified"
else
    bad "v1.3.5 Wave 1B dnsdist SNI gating checks failed: $_w135_res"
fi

echo
echo "== 26. v1.3.6 Wave 2B: Ubuntu 26.04 resolute, epoch strip, repo cleanup fallback & non-FFI pure-Lua query tap =="
# 26.1 dnsdist_repo_suites emits resolute -> noble -> jammy on Ubuntu 26.04
_r26=$(OS_VERSION_ID="26.04" OS_CODENAME="" dnsdist_repo_suites | tr '\n' ',')
if [ "$_r26" = "resolute,noble,jammy," ]; then
    ok "v1.3.6: dnsdist_repo_suites returns resolute,noble,jammy for Ubuntu 26.04"
else
    bad "v1.3.6: dnsdist_repo_suites 26.04 mismatch: [$_r26]"
fi

# 26.2 dnsdist_try_distro_package strips Debian epoch (1:2.0.2-1ubuntu1 accepted; 1:1.8.3-1 rejected)
_ep_ok=$(
    dnsdist_distro_candidate() { printf '1:2.0.2-1ubuntu1'; }
    run_with_progress() { shift; "$@"; }
    apt_q() { return 0; }
    dnsdist_probe_capabilities() { DNSDIST_VERSION="2.0.2"; DNSDIST_FEATURES="dns-over-https dns-over-tls"; return 0; }
    dnsdist_refresh_caps() { return 0; }
    dnsdist_try_distro_package >/dev/null 2>&1 && echo "OK" || echo "FAIL"
)
_ep_old=$(
    dnsdist_distro_candidate() { printf '1:1.8.3-1ubuntu1'; }
    run_with_progress() { echo "SHOULD_NOT_INSTALL"; return 0; }
    dnsdist_try_distro_package >/dev/null 2>&1 && echo "BAD_ACCEPTED" || echo "REJECTED"
)
if [ "$_ep_ok" = "OK" ] && [ "$_ep_old" = "REJECTED" ]; then
    ok "v1.3.6: dnsdist_try_distro_package strips Debian epoch (accepts 1:2.0.2, rejects 1:1.8.3)"
else
    bad "v1.3.6: epoch parsing failed (ok=$_ep_ok old=$_ep_old)"
fi

# 26.3 dnsdist_install on 26.04: (a) empty apt cache triggers apt_q update before distro check,
#      (b) failed downgraded PowerDNS noble install cleans repo + retries distro package
_inst26_res=$(
    W26="$WORK/v136_inst26"
    mkdir -p "$W26"
    _c_log="$W26/calls.log"
    _apt_refreshed="$W26/refreshed"
    _repo_list="$W26/pdns.list"
    _repo_pin="$W26/pdns.pin"
    export DNSDIST_APT_LIST="$_repo_list" DNSDIST_APT_PIN="$_repo_pin" DNSDIST_APT_KEYRING="$W26/pdns.asc"
    OS_VERSION_ID="26.04"
    OS_CODENAME="resolute"
    require_root() { return 0; }
    wait_for_cloud_init() { return 0; }
    apt_wait_ready() { return 0; }
    ensure_packages() { return 0; }
    run_with_progress() { shift; "$@"; }

    # (a) Empty cache -> apt_q update runs -> distro 2.0.2 installs without touching PowerDNS repo
    : > "$_c_log"; rm -f "$_apt_refreshed"
    _probe_ready="no"
    dnsdist_probe_capabilities() { [ "$_probe_ready" = "yes" ]; }
    dnsdist_refresh_caps() { return 0; }
    dnsdist_distro_candidate() {
        if [ -f "$_apt_refreshed" ]; then printf '2.0.2-1ubuntu1'; return 0; fi
        return 1
    }
    apt_q() {
        printf 'apt:%s\n' "$*" >> "$_c_log"
        if [ "${1:-}" = "update" ]; then touch "$_apt_refreshed"; return 0; fi
        if [ "${1:-}" = "install" ]; then _probe_ready="yes"; DNSDIST_VERSION="2.0.2"; return 0; fi
        return 0
    }
    curl() { printf 'curl_called\n' >> "$_c_log"; return 1; }
    dnsdist_install >/dev/null 2>&1 || exit 11
    grep -q '^apt:update$' "$_c_log" || exit 12
    ! grep -q '^curl_called$' "$_c_log" || exit 13

    # (b) PowerDNS lacks resolute -> chooses noble -> apt install fails -> repo_cleanup + apt update + distro retry succeeds
    : > "$_c_log"; rm -f "$_apt_refreshed" "$_repo_list" "$_repo_pin"
    _probe_ready="no"
    _phase="before_cleanup"
    dnsdist_distro_candidate() {
        if [ "$_phase" = "after_cleanup" ]; then printf '1:2.0.2-1ubuntu1'; return 0; fi
        printf '1.8.3-1'
        return 0
    }
    curl() { return 0; }
    dnsdist_fetch_repo_key() { : > "$1"; return 0; }
    dnsdist_apt_update_own() {
        if grep -q 'noble-dnsdist-' "$DNSDIST_APT_LIST" 2>/dev/null; then return 0; fi
        return 1
    }
    dnsdist_repo_cleanup() {
        printf 'repo_cleanup\n' >> "$_c_log"
        rm -f "$DNSDIST_APT_LIST" "$DNSDIST_APT_PIN"
        _phase="after_cleanup"
        return 0
    }
    apt_q() {
        printf 'apt:%s:%s\n' "$_phase" "$*" >> "$_c_log"
        if [ "${1:-}" = "install" ]; then
            if [ "$_phase" = "after_cleanup" ]; then
                _probe_ready="yes"; DNSDIST_VERSION="2.0.2"; return 0
            fi
            return 1
        fi
        return 0
    }
    dnsdist_install >/dev/null 2>&1 || exit 21
    grep -q '^repo_cleanup$' "$_c_log" || exit 22
    grep -q '^apt:after_cleanup:update$' "$_c_log" || exit 23
    grep -q '^apt:after_cleanup:install' "$_c_log" || exit 24
    echo "OK"
) || _inst26_res="ERR:$?"
if [ "$_inst26_res" = "OK" ]; then
    ok "v1.3.6: dnsdist_install handles fresh 26.04 empty cache & cleans failed noble PowerDNS repo before distro retry"
else
    bad "v1.3.6: dnsdist_install 26.04 fallback failed: $_inst26_res"
fi

# 26.4 Non-FFI pure-Lua query tap fallback in rendered dnsdist.conf (sibling godns-qlog.tsv + 2 MB cap)
W26Q="$WORK/v136_qlog_lua"
mkdir -p "$W26Q/certs"
cp "$WORK/certs_wc/fullchain.pem" "$W26Q/certs/fullchain.pem" 2>/dev/null || : > "$W26Q/certs/fullchain.pem"
cp "$WORK/certs_wc/privkey.pem" "$W26Q/certs/privkey.pem" 2>/dev/null || : > "$W26Q/certs/privkey.pem"
cat > "$W26Q/config.json" <<EOF
{
  "domain": "lua54.example.invalid",
  "cert_path": "${W26Q}/certs/fullchain.pem",
  "key_path": "${W26Q}/certs/privkey.pem",
  "doh_port": "8443",
  "dot_port": "8853",
  "dot_enabled": "no",
  "doh_path": "/secret-lua54-path",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "console": "no"
}
EOF
(
    GODNS_CONFIG="$W26Q/config.json"
    GODNS_USERS_FILE="$W26Q/no_users.json"
    unset GODNS_QLOG_SOCK GODNS_QLOG_TSV
    dnsdist_render_config "$W26Q/default.conf" >/dev/null
    GODNS_QLOG_SOCK="/var/run/custom/qlog.sock" dnsdist_render_config "$W26Q/custom.conf" >/dev/null
)
if grep -q "local sock_path = '/run/godns/qlog.sock'" "$W26Q/default.conf" \
   && grep -q "local tsv_path = '/run/godns/godns-qlog.tsv'" "$W26Q/default.conf" \
   && grep -q "local tsv_path = '/var/run/custom/godns-qlog.tsv'" "$W26Q/custom.conf" \
   && grep -q "io.open(tsv_path, 'a')" "$W26Q/default.conf" \
   && grep -q "local tsv_max = 2097152" "$W26Q/default.conf" \
   && grep -q "emit_line(line)" "$W26Q/default.conf" \
   && python3 "$WORK/luacheck.py" "$W26Q/default.conf" >/dev/null \
   && python3 "$WORK/luacheck.py" "$W26Q/custom.conf" >/dev/null; then
    ok "v1.3.6: query tap emits both LuaJIT FFI socket and pure-Lua 2MB-capped sibling TSV fallback (luacheck OK)"
else
    bad "v1.3.6: pure-Lua query tap fallback rendering or luacheck failed"
fi

# 26.5 Wave 9 [B2]: _dnsdist_ensure_qlog_perms creates 0750 dir + 0660 TSV (refusing symlinks)
#      and _dnsdist_render_dropin_body emits RuntimeDirectory + ReadWritePaths for ProtectSystem=strict
_b2_res=$(
    B2="$WORK/v136_b2_qlog"
    mkdir -p "$B2"
    export GODNS_CONFIG="$W26Q/config.json"
    export GODNS_QLOG_TSV="$B2/run-godns/godns-qlog.tsv"
    _dnsdist_ensure_qlog_perms "_dnsdist" || exit 11
    [ -d "$B2/run-godns" ] && [ -f "$B2/run-godns/godns-qlog.tsv" ] || exit 12
    python3 - "$B2/run-godns" "$B2/run-godns/godns-qlog.tsv" <<'PYB2' || exit 13
import os, sys
assert oct(os.stat(sys.argv[1]).st_mode & 0o777) == "0o750"
assert oct(os.stat(sys.argv[2]).st_mode & 0o777) == "0o660"
PYB2
    # Symlink refusal
    ln -s /tmp/nonexistent "$B2/sym.tsv"
    if GODNS_QLOG_TSV="$B2/sym.tsv" _dnsdist_ensure_qlog_perms "_dnsdist" 2>/dev/null; then
        exit 14
    fi
    # Drop-in body emits RuntimeDirectory + ReadWritePaths=-/run/godns by default
    unset GODNS_QLOG_TSV GODNS_QLOG_SOCK
    _di=$(_dnsdist_render_dropin_body)
    printf '%s\n' "$_di" | grep -qx 'RuntimeDirectory=godns' || exit 15
    printf '%s\n' "$_di" | grep -qx 'RuntimeDirectoryMode=0750' || exit 16
    printf '%s\n' "$_di" | grep -qx 'RuntimeDirectoryPreserve=yes' || exit 17
    printf '%s\n' "$_di" | grep -qx 'ReadWritePaths=-/run/godns' || exit 18
    # Custom qlog dir emits ReadWritePaths=-<dir> without hijacking RuntimeDirectory=godns
    _di_c=$(GODNS_QLOG_TSV="$B2/custom-q/godns-qlog.tsv" _dnsdist_render_dropin_body)
    printf '%s\n' "$_di_c" | grep -qx "ReadWritePaths=-${B2}/custom-q" || exit 19
    echo "OK"
) || _b2_res="ERR:$?"
if [ "$_b2_res" = "OK" ]; then
    ok "v1.3.6 Wave 9 [B2]: _dnsdist_ensure_qlog_perms (0750/0660 + symlink guard) & drop-in RuntimeDirectory/ReadWritePaths passed"
else
    bad "v1.3.6 Wave 9 [B2]: qlog perms / drop-in directives failed: $_b2_res"
fi

# 26.6 v1.3.7 Wave 2B: SNI client-family-aware AAAA NODATA for IPv4 clients & # isolate: short-TTL A rule
_w2b_res=$(
    W2B="$WORK/v137_w2b"
    mkdir -p "$W2B/certs"
    cp "$WORK/certs_wc/fullchain.pem" "$W2B/certs/fullchain.pem" 2>/dev/null || : > "$W2B/certs/fullchain.pem"
    cp "$WORK/certs_wc/privkey.pem" "$W2B/certs/privkey.pem" 2>/dev/null || : > "$W2B/certs/privkey.pem"
    cat > "$W2B/sni-domains.list" <<'EOF'
# compiled test list
openai.com
# isolate: full:developers.openai.com
# isolate: status.openai.com
EOF
    cat > "$W2B/config.json" <<EOF
{
  "domain": "sni137.example.invalid",
  "cert_path": "${W2B}/certs/fullchain.pem",
  "key_path": "${W2B}/certs/privkey.pem",
  "doh_port": "443",
  "dot_port": "853",
  "dot_enabled": "no",
  "doh_path": "/secret-sni137-path",
  "bind_ip": "203.0.113.55",
  "bind_ip6": "2001:db8::55",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "console": "no",
  "sni_proxy_enabled": "yes",
  "sni_internal_doh_port": "10443",
  "sni_spoof_ipv4": "203.0.113.55",
  "sni_spoof_ipv6": "2001:db8::55"
}
EOF
    export GODNS_CONFIG="$W2B/config.json"
    export GODNS_USERS_FILE="$W2B/no_users.json"
    export GODNS_SNI_DOMAINS="$W2B/sni-domains.list"
    export GODNS_SNI_CONF="$W2B/no_sni_conf.json"
    dnsdist_render_config "$W2B/sni.conf" >/dev/null || exit 11
    grep -qF "local godns_sni_iso_smn = newSuffixMatchNode()" "$W2B/sni.conf" || exit 12
    grep -qF "local godns_sni_iso_set = newDNSNameSet()" "$W2B/sni.conf" || exit 13
    grep -qF "raw:match('^%s*#%s*isolate:%s*(.-)%s*\$')" "$W2B/sni.conf" || exit 14
    grep -qF "SpoofAction({'203.0.113.55'}, {ttl=15}), {name='godns-sni-spoof-a-iso'}" "$W2B/sni.conf" || exit 15
    grep -qF "godns_sni_v4cli:addMask('0.0.0.0/0')" "$W2B/sni.conf" || exit 16
    grep -qF "godns_sni_v4cli:addMask('::ffff:0:0/96')" "$W2B/sni.conf" || exit 17
    grep -qF "RCodeAction(DNSRCode.NOERROR), {name='godns-sni-nodata-aaaa-v4'}" "$W2B/sni.conf" || exit 18
    # Verify ordering: spoof-a-iso < spoof-a < nodata-aaaa-v4 < spoof-aaaa
    l_iso=$(grep -n "name='godns-sni-spoof-a-iso'" "$W2B/sni.conf" | head -1 | cut -d: -f1)
    l_a=$(grep -n "name='godns-sni-spoof-a'" "$W2B/sni.conf" | head -1 | cut -d: -f1)
    l_v4=$(grep -n "name='godns-sni-nodata-aaaa-v4'" "$W2B/sni.conf" | head -1 | cut -d: -f1)
    l_v6=$(grep -n "name='godns-sni-spoof-aaaa'" "$W2B/sni.conf" | head -1 | cut -d: -f1)
    [ "$l_iso" -lt "$l_a" ] && [ "$l_a" -lt "$l_v4" ] && [ "$l_v4" -lt "$l_v6" ] || exit 19
    python3 "$WORK/luacheck.py" "$W2B/sni.conf" >/dev/null || exit 20
    if dnsdist_probe_capabilities >/dev/null 2>&1 && [ -s "$WORK/certs_wc/fullchain.pem" ]; then
        dnsdist_check_config "$W2B/sni.conf" || exit 21
    fi
    echo "OK"
) || _w2b_res="ERR:$?"
if [ "$_w2b_res" = "OK" ]; then
    ok "v1.3.7 Wave 2B: SNI # isolate: (ttl=15) & IPv4-client AAAA NODATA rule rendered & validated (luacheck/dnsdist OK)"
else
    bad "v1.3.7 Wave 2B: SNI isolate / IPv4 AAAA NODATA rule failed: $_w2b_res"
fi

# 26.7 v1.3.9 Wave A: dnsdist_install IPv4 fallback, APT tail / universe retry, DNSDIST_INSTALL_ERR_REASON & webui_setup_deploy step err
_w139_res=$(
    W139="$WORK/v139_inst"
    mkdir -p "$W139"
    export DNSDIST_APT_LIST="$W139/pdns.list" DNSDIST_APT_PIN="$W139/pdns.pin" DNSDIST_APT_KEYRING="$W139/pdns.asc"
    OS_ID="ubuntu"
    OS_VERSION_ID="24.04"
    OS_CODENAME="noble"
    require_root() { return 0; }
    wait_for_cloud_init() { return 0; }
    apt_wait_ready() { return 0; }
    ensure_packages() { return 0; }
    dnsdist_distro_candidate() { printf '1.8.3-1'; return 0; }
    dnsdist_refresh_caps() { return 0; }

    # (a) Default curl fails (broken IPv6), curl -4 succeeds -> DNSDIST_FORCE_IPV4=yes & Acquire::ForceIPv4=true passed to apt_q
    _c139_log="$W139/calls_v4.log"
    : > "$_c139_log"
    _probe_ready="no"
    dnsdist_probe_capabilities() { [ "$_probe_ready" = "yes" ]; }
    run_with_progress() {
        shift
        if [ -n "${GODNS_PROGRESS_LOG:-}" ]; then
            "$@" > "$GODNS_PROGRESS_LOG" 2>&1
        else
            "$@"
        fi
    }
    curl() {
        local _a="" _v4="no" _out=""
        while [ $# -gt 0 ]; do
            if [ "${1#-4}" != "$1" ]; then
                _v4="yes"
            elif [ "$1" = "-o" ]; then
                _out="$2"; shift
            fi
            shift
        done
        printf 'curl:v4=%s\n' "$_v4" >> "$_c139_log"
        [ "$_v4" = "yes" ] || return 28
        if [ -n "$_out" ] && [ "$_out" != "/dev/null" ]; then
            printf -- '-----BEGIN PGP PUBLIC KEY BLOCK-----\nfake\n' > "$_out"
        fi
        return 0
    }
    apt_q() {
        printf 'apt:%s\n' "$*" >> "$_c139_log"
        if [ "${1:-}" = "install" ]; then
            _probe_ready="yes"; DNSDIST_VERSION="2.0.2"; DNSDIST_FEATURES="dns-over-https dns-over-tls"
        fi
        return 0
    }
    dnsdist_install >/dev/null 2>&1 || exit 11
    [ "$DNSDIST_FORCE_IPV4" = "yes" ] || exit 12
    [ -z "$DNSDIST_INSTALL_ERR_REASON" ] || exit 13
    grep -q 'Acquire::ForceIPv4=true' "$_c139_log" || exit 14

    # (b) Both default curl and curl -4 fail -> DNSDIST_INSTALL_ERR_REASON="repo.powerdns.com unreachable"
    _probe_ready="no"
    curl() { return 28; }
    if dnsdist_install >/dev/null 2>&1; then exit 15; fi
    [ "$DNSDIST_INSTALL_ERR_REASON" = "repo.powerdns.com unreachable" ] || exit 16

    # (c) Unmet deps on Ubuntu triggers add-apt-repository -y universe retry + logs apt tail + sets actionable reason on failure
    _uni_log="$W139/uni.log"
    _apt_err_out="$W139/apt_err.log"
    : > "$_uni_log"
    curl() {
        local _out=""
        while [ $# -gt 0 ]; do
            if [ "$1" = "-o" ]; then _out="$2"; shift; fi
            shift
        done
        if [ -n "$_out" ] && [ "$_out" != "/dev/null" ]; then
            printf -- '-----BEGIN PGP PUBLIC KEY BLOCK-----\nfake\n' > "$_out"
        fi
        return 0
    }
    add-apt-repository() { printf 'add_repo:%s\n' "$*" >> "$_uni_log"; return 0; }
    apt_q() {
        if [ "${1:-}" = "install" ]; then
            printf 'E: Unable to correct problems, you have held broken packages.\nDepends: libluajit-5.1-2 but it is not installable\n'
            return 100
        fi
        return 0
    }
    if dnsdist_install > "$_apt_err_out" 2>&1; then exit 17; fi
    [ "$DNSDIST_INSTALL_ERR_REASON" = "APT dependency or dpkg error installing dnsdist" ] || exit 18
    grep -q 'add_repo:-y universe' "$_uni_log" || exit 19
    grep -q 'apt: Depends: libluajit-5.1-2' "$_apt_err_out" || exit 20

    # (d) webui_setup_deploy surfaces DNSDIST_INSTALL_ERR_REASON in @STEP:engine:err:<reason>
    . "$REPO/lib/webui.sh"
    engine_is_installed() { return 1; }
    engine_install() { DNSDIST_INSTALL_ERR_REASON="repo.powerdns.com unreachable"; return 1; }
    _dep_out=$(webui_setup_deploy 2>&1 || true)
    printf '%s\n' "$_dep_out" | grep -qF '@STEP:engine:err:repo.powerdns.com unreachable' || exit 21
    echo "OK"
) || _w139_res="ERR:$?"
if [ "$_w139_res" = "OK" ]; then
    ok "v1.3.9 Wave A: dnsdist_install IPv4 fallback, universe auto-heal, apt tail & DNSDIST_INSTALL_ERR_REASON passed"
else
    bad "v1.3.9 Wave A: dnsdist_install hardening failed: $_w139_res"
fi

# 26.8 v1.3.10 Wave 1B: dnsdist_config_is_current returns 1 when sni_proxy_enabled=yes and sni-domains.list is missing/empty
_w1310_res=$(
    W1310="$WORK/v1310_cur"
    mkdir -p "$W1310/certs"
    cp "$WORK/certs_wc/fullchain.pem" "$W1310/certs/fullchain.pem" 2>/dev/null || : > "$W1310/certs/fullchain.pem"
    cp "$WORK/certs_wc/privkey.pem" "$W1310/certs/privkey.pem" 2>/dev/null || : > "$W1310/certs/privkey.pem"
    cat > "$W1310/config.json" <<EOF
{
  "domain": "sni1310.example.invalid",
  "cert_path": "${W1310}/certs/fullchain.pem",
  "key_path": "${W1310}/certs/privkey.pem",
  "doh_port": "443",
  "dot_port": "853",
  "dot_enabled": "no",
  "doh_path": "/secret-sni1310-path",
  "bind_ip": "203.0.113.55",
  "bind_ip6": "none",
  "upstreams": "cloudflare|dot|1.1.1.1|853|one.one.one.one|",
  "policy": "fastest",
  "console": "no",
  "sni_proxy_enabled": "yes",
  "sni_internal_doh_port": "10443",
  "sni_spoof_ipv4": "203.0.113.55",
  "sni_spoof_ipv6": ""
}
EOF
    export GODNS_CONFIG="$W1310/config.json"
    export GODNS_USERS_FILE="$W1310/no_users.json"
    export GODNS_SNI_CONF="$W1310/no_sni_conf.json"
    export GODNS_SNI_DOMAINS="$W1310/sni-domains.list"
    export DNSDIST_CONF="$W1310/dnsdist.conf"
    printf 'gemini.google.com\n' > "$GODNS_SNI_DOMAINS"
    dnsdist_render_config "$DNSDIST_CONF" >/dev/null || exit 11
    dnsdist_config_is_current || exit 12
    # Empty sni-domains.list -> must return 1 (not current)
    : > "$GODNS_SNI_DOMAINS"
    if dnsdist_config_is_current; then exit 13; fi
    # Missing sni-domains.list -> must return 1 (not current)
    rm -f "$GODNS_SNI_DOMAINS"
    if dnsdist_config_is_current; then exit 14; fi
    echo "OK"
) || _w1310_res="ERR:$?"
if [ "$_w1310_res" = "OK" ]; then
    ok "v1.3.10 Wave 1B: dnsdist_config_is_current rejects missing/empty sni-domains.list when sni_proxy_enabled=yes"
else
    bad "v1.3.10 Wave 1B: dnsdist_config_is_current SNI domains check failed: $_w1310_res"
fi

echo
echo "================= ИТОГОВЫЙ КОНФИГ (политика «по кругу») ================="
cat "$WORK/b.conf"
echo "======================================================================="

echo
if [ "$fail" -eq 0 ]; then echo "ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ"; else echo "ПРОВАЛОВ: $fail"; exit 1; fi
