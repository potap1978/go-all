#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — regression tests for the PURE logic in lib/common.sh and lib/i18n.sh.
#
# Runs anywhere: no root, no network, no Linux, no container. Everything under
# test is string/JSON/arithmetic manipulation, or is driven by a stub (ss(),
# python3()) injected in a subshell.
#
# Deliberately bash 3.2 compatible so it can be run on the macOS dev box —
# the associative-array parts of the i18n engine are skipped there, because on
# bash 3.2 they CANNOT work (that is exactly what the guard in lib/i18n.sh is
# for, and the guard itself IS tested here).
#
# NB: this file must NOT `set -e`. Half the assertions are "this returns 1".
#
# Usage: ./test_common.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Point every writable path at a scratch dir BEFORE sourcing, so no test can
# ever touch a real /opt/godns or /etc/godns.
TEST_DIR=$(mktemp -d "${TMPDIR:-/tmp}/godns-test.XXXXXX") || {
    echo "cannot create a temp dir" >&2; exit 1; }
export GODNS_DIR="$TEST_DIR"
export GODNS_ETC="${TEST_DIR}/etc"
export GODNS_CONFIG="${TEST_DIR}/config.json"
export GODNS_STATS_DIR="${TEST_DIR}/varlib"
export GODNS_STATS_FILE="${GODNS_STATS_DIR}/stats.tsv"
export GODNS_USER_STATS_FILE="${GODNS_STATS_DIR}/user_stats.tsv"
export GODNS_FILTERS_VAR="${GODNS_STATS_DIR}/filters"
export DNSDIST_CONF="${TEST_DIR}/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="${TEST_DIR}/etc/systemd/system/dnsdist.service.d"
trap 'rm -rf "$TEST_DIR"' EXIT

# Stub system-mutating commands BEFORE sourcing libraries so running this suite
# on a live VPS can never touch systemd units, firewall rules, or users.
SYS_CALLS="${TEST_DIR}/sys.calls"
: > "$SYS_CALLS"
systemctl() { printf 'systemctl %s\n' "$*" >> "$SYS_CALLS"; return 0; }
useradd()   { printf 'useradd %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
userdel()   { printf 'userdel %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
ufw()       { printf 'ufw %s\n'       "$*" >> "$SYS_CALLS"; return 0; }
certbot()   { printf 'certbot %s\n'   "$*" >> "$SYS_CALLS"; return 0; }
crontab()   { printf 'crontab %s\n'   "$*" >> "$SYS_CALLS"; return 0; }

# shellcheck source=lib/common.sh
. "${SCRIPT_DIR}/lib/common.sh"

PASS=0
FAIL=0

ok()  { PASS=$((PASS+1)); printf "  \033[0;32m✓\033[0m %s\n" "$1"; }
bad() {
    FAIL=$((FAIL+1))
    printf "  \033[0;31m✗\033[0m %s\n       expected: %s\n       got:      %s\n" \
        "$1" "$2" "$3"
}
skip() { printf "  \033[2m⊘ %s\033[0m\n" "$1"; }
section() { printf "\n\033[1m── %s\033[0m\n" "$1"; }

# eq <label> <expected> <actual>
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "$2" "$3"; fi; }

# rc <label> <expected-rc> <cmd…>   — stdout and stderr are swallowed
rc() {
    local label="$1" want="$2" got=0
    shift 2
    "$@" >/dev/null 2>&1
    got=$?
    if [ "$got" = "$want" ]; then ok "$label"; else bad "$label" "rc $want" "rc $got"; fi
}

succeeds() { local l="$1"; shift; rc "$l" 0 "$@"; }
fails()    {
    local label="$1" got=0
    shift
    "$@" >/dev/null 2>&1
    got=$?
    if [ "$got" -ne 0 ]; then ok "$label"; else bad "$label" "non-zero rc" "rc 0"; fi
}

# Octal permissions, portably.
#
# GNU spells it `stat -c '%a'`, BSD/macOS spells it `stat -f '%Lp'`. Order
# matters: on Linux `stat -f` means "filesystem status" and SUCCEEDS with
# unrelated output, so a `stat -f … || stat -c …` fallback never fires and the
# test then compares permissions against a filesystem dump.
file_mode() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null; }

# ═══════════════════════════════════════════════════════════════════════
section "logging goes to stderr (never poison \$( ))"
# ═══════════════════════════════════════════════════════════════════════
eq "log_info    writes nothing to stdout" "" "$(log_info    'x' 2>/dev/null)"
eq "log_success writes nothing to stdout" "" "$(log_success 'x' 2>/dev/null)"
eq "log_warning writes nothing to stdout" "" "$(log_warning 'x' 2>/dev/null)"
eq "log_error   writes nothing to stdout" "" "$(log_error   'x' 2>/dev/null)"
eq "log_dim     writes nothing to stdout" "" "$(log_dim     'x' 2>/dev/null)"
eq "log_step    writes nothing to stdout" "" "$(log_step    'x' 2>/dev/null)"

# ═══════════════════════════════════════════════════════════════════════
section "run_action defuses a failing action"
# ═══════════════════════════════════════════════════════════════════════
_boom()      { return 7; }
_boom_deep() { _boom; echo "unreachable-if-errexit-bites"; return 3; }

rc "run_action false            → rc 0" 0 run_action false
rc "run_action on rc-7 function → rc 0" 0 run_action _boom
rc "run_action passes arguments" 0 run_action printf '%s' ''
# The point of run_action: errexit is disabled for the WHOLE call tree.
eq "errexit disabled several levels deep" "0" \
   "$(set -e; run_action _boom_deep >/dev/null 2>&1; echo $?)"

# ═══════════════════════════════════════════════════════════════════════
section "os_release_get"
# ═══════════════════════════════════════════════════════════════════════
OSREL_DIR="${TEST_DIR}/osrel"
mkdir -p "$OSREL_DIR"

write_osrel() { # write_osrel <name> <<'EOF' … EOF
    cat > "${OSREL_DIR}/$1"
}

write_osrel jammy <<'EOF'
PRETTY_NAME="Ubuntu 22.04.5 LTS"
NAME="Ubuntu"
VERSION_ID="22.04"
VERSION="22.04.5 LTS (Jammy Jellyfish)"
VERSION_CODENAME=jammy
ID=ubuntu
ID_LIKE=debian
UBUNTU_CODENAME=jammy
EOF

write_osrel noble <<'EOF'
PRETTY_NAME="Ubuntu 24.04.2 LTS"
NAME="Ubuntu"
VERSION_ID="24.04"
VERSION_CODENAME=noble
ID=ubuntu
ID_LIKE=debian
UBUNTU_CODENAME=noble
EOF

write_osrel lts2604 <<'EOF'
PRETTY_NAME="Ubuntu 26.04 LTS"
NAME="Ubuntu"
VERSION_ID="26.04"
VERSION_CODENAME=resolute
ID=ubuntu
ID_LIKE=debian
UBUNTU_CODENAME=resolute
EOF

write_osrel focal <<'EOF'
PRETTY_NAME="Ubuntu 20.04.6 LTS"
NAME="Ubuntu"
VERSION_ID="20.04"
VERSION_CODENAME=focal
ID=ubuntu
UBUNTU_CODENAME=focal
EOF

write_osrel bionic <<'EOF'
PRETTY_NAME="Ubuntu 18.04.6 LTS"
NAME="Ubuntu"
VERSION_ID="18.04"
VERSION_CODENAME=bionic
ID=ubuntu
UBUNTU_CODENAME=bionic
EOF

write_osrel interim2510 <<'EOF'
PRETTY_NAME="Ubuntu 25.10"
NAME="Ubuntu"
VERSION_ID="25.10"
VERSION_CODENAME=questing
ID=ubuntu
UBUNTU_CODENAME=questing
EOF

write_osrel futurelts <<'EOF'
PRETTY_NAME="Ubuntu 28.04 LTS"
NAME="Ubuntu"
VERSION_ID="28.04"
VERSION_CODENAME=xenophon
ID=ubuntu
UBUNTU_CODENAME=xenophon
EOF

write_osrel mint <<'EOF'
NAME="Linux Mint"
VERSION="21.3 (Virginia)"
ID=linuxmint
ID_LIKE="ubuntu debian"
PRETTY_NAME="Linux Mint 21.3"
VERSION_ID="21.3"
UBUNTU_CODENAME=jammy
EOF

write_osrel debian <<'EOF'
PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"
NAME="Debian GNU/Linux"
VERSION_ID="12"
VERSION_CODENAME=bookworm
ID=debian
EOF

# No ID= line at all, plus junk — the shape a truncated/overwritten
# os-release actually has in the wild.
write_osrel malformed <<'EOF'
# this file was clobbered by a broken image build
????
NAME=
VERSION_ID
EOF

write_osrel nonnumeric <<'EOF'
ID=ubuntu
VERSION_ID="jammy"
PRETTY_NAME="Ubuntu (unknown)"
EOF

write_osrel noversion <<'EOF'
ID=ubuntu
NAME="Ubuntu"
PRETTY_NAME="Ubuntu"
EOF

OS_RELEASE_FILE="${OSREL_DIR}/jammy"
eq "reads an unquoted value"  "ubuntu"              "$(os_release_get ID)"
eq "strips double quotes"     "22.04"               "$(os_release_get VERSION_ID)"
eq "keeps inner spaces"       "Ubuntu 22.04.5 LTS"  "$(os_release_get PRETTY_NAME)"
eq "absent key → empty"       ""                    "$(os_release_get NO_SUCH_KEY)"
OS_RELEASE_FILE="${OSREL_DIR}/does-not-exist"
eq "unreadable file → empty"  ""                    "$(os_release_get ID)"

# ═══════════════════════════════════════════════════════════════════════
section "os_gate — 13 fixtures (0 = supported, 1 = refuse, 2 = warn+ask)"
# ═══════════════════════════════════════════════════════════════════════
gate() { # gate <fixture> — leaves the rc for the caller
    OS_RELEASE_FILE="${OSREL_DIR}/$1"
    os_gate
}

rc "22.04 jammy      → 0" 0 gate jammy
rc "24.04 noble      → 0" 0 gate noble
rc "26.04 resolute   → 0" 0 gate lts2604
rc "20.04 focal      → 1" 1 gate focal
rc "18.04 bionic     → 1" 1 gate bionic
rc "25.10 interim    → 2" 2 gate interim2510
rc "28.04 future LTS → 2" 2 gate futurelts
rc "linuxmint        → 1" 1 gate mint
rc "debian           → 1" 1 gate debian
rc "malformed        → 1" 1 gate malformed
rc "VERSION_ID=jammy → 1" 1 gate nonnumeric
rc "no VERSION_ID    → 1" 1 gate noversion
rc "file missing     → 1" 1 gate nowhere-at-all

# The gate must also PUBLISH what it found — callers print it.
OS_RELEASE_FILE="${OSREL_DIR}/noble"
os_gate >/dev/null 2>&1
eq "sets OS_ID"         "ubuntu"              "$OS_ID"
eq "sets OS_VERSION_ID" "24.04"               "$OS_VERSION_ID"
eq "sets OS_CODENAME"   "noble"               "$OS_CODENAME"
eq "sets OS_PRETTY"     "Ubuntu 24.04.2 LTS"  "$OS_PRETTY"

# A derivative must be named in the refusal, not silently lumped in with
# "unsupported" — the operator needs to know WHY.
OS_RELEASE_FILE="${OSREL_DIR}/mint"
eq "mint refusal names the ID" "yes" \
   "$(os_gate 2>&1 >/dev/null | grep -q 'linuxmint' && echo yes || echo no)"

# os_gate never writes to stdout — a caller may capture it.
OS_RELEASE_FILE="${OSREL_DIR}/focal"
eq "os_gate stdout is empty on refusal" "" "$(os_gate 2>/dev/null)"

OS_RELEASE_FILE="${OSREL_DIR}/jammy"

# ═══════════════════════════════════════════════════════════════════════
section "json_get"
# ═══════════════════════════════════════════════════════════════════════
J="${TEST_DIR}/sample.json"
cat > "$J" <<'EOF'
{
  "language": "ru",
  "listen": { "doh": { "port": 8443, "path": "/dns-query" } },
  "empty_string": "",
  "nothing": null,
  "yes": true,
  "no": false,
  "count": 7,
  "ratio": 0.5,
  "list": [1, 2, 3],
  "obj": { "a": 1 },
  "unicode": "Российский"
}
EOF

eq "top-level string"        "ru"          "$(json_get "$J" language)"
eq "nested two deep"         "8443"        "$(json_get "$J" listen.doh.port)"
eq "nested string"           "/dns-query"  "$(json_get "$J" listen.doh.path)"
eq "unicode survives"        "Российский"  "$(json_get "$J" unicode)"
eq "number"                  "7"           "$(json_get "$J" count)"
eq "float"                   "0.5"         "$(json_get "$J" ratio)"
eq "bool true → 'true'"      "true"        "$(json_get "$J" yes)"
eq "bool false → 'false'"    "false"       "$(json_get "$J" no)"
eq "null → default"          "DEF"         "$(json_get "$J" nothing DEF)"
eq "null → empty default"    ""            "$(json_get "$J" nothing)"
eq "empty string stays empty" ""           "$(json_get "$J" empty_string DEF)"
eq "array → default"         "DEF"         "$(json_get "$J" list DEF)"
eq "object → default"        "DEF"         "$(json_get "$J" obj DEF)"
eq "missing key → default"   "DEF"         "$(json_get "$J" nope DEF)"
eq "missing nested → default" "DEF"        "$(json_get "$J" listen.dot.port DEF)"
eq "descend into a scalar → default" "DEF" "$(json_get "$J" count.deeper DEF)"
eq "missing FILE → default"  "DEF"         "$(json_get "${TEST_DIR}/no-such.json" a DEF)"

printf '%s' '{"broken": ' > "${TEST_DIR}/bad.json"
eq "malformed JSON → default" "DEF" "$(json_get "${TEST_DIR}/bad.json" broken DEF)"
printf '%s' 'not json at all' > "${TEST_DIR}/plain.txt"
eq "not JSON at all → default" "DEF" "$(json_get "${TEST_DIR}/plain.txt" a DEF)"
printf '%s' '[1,2,3]' > "${TEST_DIR}/toplist.json"
eq "top-level array → default" "DEF" "$(json_get "${TEST_DIR}/toplist.json" a DEF)"

# json_get must never fail — it is assigned under `set -e` everywhere.
rc "json_get on garbage still returns 0" 0 json_get "${TEST_DIR}/bad.json" a DEF
rc "json_get on missing file returns 0"  0 json_get "${TEST_DIR}/no-such.json" a DEF

# ═══════════════════════════════════════════════════════════════════════
section "config_get / config_set"
# ═══════════════════════════════════════════════════════════════════════
rm -f "$GODNS_CONFIG"
eq "config_get before any config → default" "ru" "$(config_get language ru)"
succeeds "config_set creates the file" config_set language en
eq "config_get reads it back"     "en"   "$(config_get language)"
succeeds "config_set overwrites"  config_set language ru
eq "value replaced, not appended" "ru"   "$(config_get language)"
succeeds "config_set second key"  config_set doh_path /q7Xz
eq "first key survives"           "ru"   "$(config_get language)"
eq "second key readable"          "/q7Xz" "$(config_get doh_path)"
eq "config.json is 0600"          "600"  "$(file_mode "$GODNS_CONFIG")"
eq "value with spaces round-trips" "Ubuntu 24.04 LTS" \
   "$(config_set note 'Ubuntu 24.04 LTS' && config_get note)"

# Лимит запросов входит в отпечаток: иначе смена значения не применялась бы
# (тот же урок, что dot_enabled).
config_set ratelimit_qps 200
fp_a=$(godns_config_fingerprint)
config_set ratelimit_qps 0
fp_b=$(godns_config_fingerprint)
if [ "$fp_a" != "$fp_b" ]; then
    ok "ratelimit_qps входит в отпечаток"
else
    bad "ratelimit_qps не в отпечатке" "разные" "$fp_a = $fp_b"
fi

# A clobbered config must not stop the installer — config_set rebuilds it.
printf '%s' 'garbage' > "$GODNS_CONFIG"
succeeds "config_set repairs a clobbered config" config_set language ru
eq "…and the value is there"      "ru"   "$(config_get language)"

# ═══════════════════════════════════════════════════════════════════════
section "valid_port"
# ═══════════════════════════════════════════════════════════════════════
succeeds "accepts 1"      valid_port 1
succeeds "accepts 53"     valid_port 53
succeeds "accepts 853"    valid_port 853
succeeds "accepts 65535"  valid_port 65535
fails    "rejects 0"      valid_port 0
fails    "rejects 65536"  valid_port 65536
fails    "rejects 99999"  valid_port 99999
fails    "rejects empty"  valid_port ""
fails    "rejects 'abc'"  valid_port abc
fails    "rejects '80a'"  valid_port 80a
fails    "rejects '-1'"   valid_port -- -1
fails    "rejects ' 80'"  valid_port " 80"
fails    "rejects '8 0'"  valid_port "8 0"
fails    "rejects '5.3'"  valid_port 5.3
# Leading zeros must be read as decimal, not octal — 080 is not an error.
succeeds "accepts '080' as decimal 80" valid_port 080

# ═══════════════════════════════════════════════════════════════════════
section "valid_domain"
# ═══════════════════════════════════════════════════════════════════════
succeeds "example.com"                valid_domain example.com
succeeds "dns.example.com"            valid_domain dns.example.com
succeeds "a.b.c.example.co.uk"        valid_domain a.b.c.example.co.uk
succeeds "hyphens inside a label"     valid_domain my-dns.example.com
succeeds "digits in a label"          valid_domain dns1.example.com
succeeds "all-digit label"            valid_domain 1.example.com
succeeds "punycode (IDN)"             valid_domain xn--d1acufc.xn--p1ai
succeeds "uppercase"                  valid_domain DNS.Example.COM
succeeds "63-char label" \
    valid_domain "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.com"
fails    "rejects empty"              valid_domain ""
fails    "rejects a bare label"       valid_domain localhost
fails    "rejects a trailing dot"     valid_domain example.com.
fails    "rejects a leading dot"      valid_domain .example.com
fails    "rejects a double dot"       valid_domain example..com
fails    "rejects a leading hyphen"   valid_domain -bad.example.com
fails    "rejects a trailing hyphen"  valid_domain bad-.example.com
fails    "rejects a space"            valid_domain "ex ample.com"
fails    "rejects an underscore"      valid_domain "bad_label.example.com"
fails    "rejects a scheme"           valid_domain "https://example.com"
fails    "rejects a port"             valid_domain "example.com:443"
fails    "rejects a path"             valid_domain "example.com/dns-query"
fails    "rejects a 64-char label" \
    valid_domain "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.com"

# ═══════════════════════════════════════════════════════════════════════
section "random_path"
# ═══════════════════════════════════════════════════════════════════════
_rp=$(random_path);   eq "default length is 12" "12" "${#_rp}"
_rp=$(random_path 24); eq "honours length 24"   "24" "${#_rp}"
_rp=$(random_path 1);  eq "honours length 1"    "1"  "${#_rp}"
_rp=$(random_path 64); eq "honours length 64"   "64" "${#_rp}"

_rp=$(random_path 32)
eq "alphanumeric only" "" "$(printf '%s' "$_rp" | tr -d 'A-Za-z0-9')"

# Uniqueness: 100 draws of 16 chars must all differ.
_uniq=$(for _i in $(seq 1 100); do random_path 16; echo; done | sort -u | wc -l | tr -d ' ')
eq "100 draws are 100 distinct values" "100" "$_uniq"

# ── REGRESSION: the SIGPIPE trap ─────────────────────────────────────────
# `head -c 512 /dev/urandom | tr -dc … | head -c N` looks obvious and is
# wrong: the second head closes the pipe, tr dies on SIGPIPE, and under
# `set -o pipefail` the whole substitution returns non-zero. The symptom is
# not a crash but a SILENT fall-through to the python3 branch — and on a box
# where python3 is somehow unavailable, an EMPTY path.
#
# We prove the primary path is the one that runs by shadowing python3 with a
# stub that emits a marker. If the marker ever shows up, the pipeline broke.
_stub_out=$( python3() { printf 'PYTHON-FALLBACK-USED'; }; random_path 24 )
eq "primary pipeline used, python3 fallback NOT hit" "24" "${#_stub_out}"
case "$_stub_out" in
    *PYTHON-FALLBACK-USED*) bad "no SIGPIPE fallback" "random chars" "$_stub_out" ;;
    *)                      ok  "no SIGPIPE fallback (marker absent)" ;;
esac

# Same, but with the exact shell options godns.sh runs under.
_strict=$( set -euo pipefail; python3() { printf 'PYTHON-FALLBACK-USED'; }; random_path 24 )
eq "survives set -euo pipefail" "24" "${#_strict}"
case "$_strict" in
    *PYTHON-FALLBACK-USED*) bad "no fallback under pipefail" "random chars" "$_strict" ;;
    *)                      ok  "no fallback under pipefail" ;;
esac
eq "rc 0 under set -euo pipefail" "0" \
   "$(set -euo pipefail; random_path 12 >/dev/null; echo $?)"

# ── Секретный путь DoH: длина — это защита, а не вкус ──────────────
# ГРАБЛИ, пойманные случайным вводом на живом сервере: проверялся
# только СОСТАВ символов, и путь из одной буквы принимался молча —
# получался адрес https://домен:4443/n. Точная сверка пути в dnsdist
# есть ЕДИНСТВЕННОЕ, что отличает наш резолвер от открытого: короткий
# путь подбирается за секунды, и резолвером начинают пользоваться
# посторонние. Генератор даёт 12 символов.
succeeds "path: 12 chars accepted"        godns_doh_path_ok "myOwnSecret12"
succeeds "path: exactly the minimum"      godns_doh_path_ok "12345678"
succeeds "path: underscores and dashes"   godns_doh_path_ok "a_b-c/d-e12"
succeeds "path: leading slash tolerated"  godns_doh_path_ok "/myOwnSecret12"
fails    "path: one character refused"    godns_doh_path_ok "n"
fails    "path: one below the minimum"    godns_doh_path_ok "1234567"
fails    "path: empty refused"            godns_doh_path_ok ""
fails    "path: cyrillic refused"         godns_doh_path_ok "путькириллицей"
fails    "path: space refused"            godns_doh_path_ok "my secret 12"
fails    "path: absurdly long refused"    godns_doh_path_ok "$(head -c 100 /dev/zero | tr '\0' 'a')"
eq "path: reason for a short one"  "short" "$(godns_doh_path_ok n || true)"
eq "path: reason for a long one"   "long"  "$(godns_doh_path_ok "$(head -c 100 /dev/zero | tr '\0' 'a')" || true)"
eq "path: reason for bad symbols"  "chars" "$(godns_doh_path_ok 'плохой путь' || true)"


# ═══════════════════════════════════════════════════════════════════════
section "port_in_use / first_free_port (ss stubbed)"
# ═══════════════════════════════════════════════════════════════════════
# Real `ss -Hlnt` output: State Recv-Q Send-Q Local:Address:Port Peer
# (the %lo scope suffix and the [::] form are exactly what a real box prints).
_ss_busy() {
    printf '%s\n' \
      'LISTEN 0 4096 127.0.0.53%lo:53 0.0.0.0:*' \
      'LISTEN 0 511  *:443 *:*' \
      'LISTEN 0 4096 [::]:853 [::]:*' \
      'LISTEN 0 128  10.0.0.7:5353 0.0.0.0:*'
}
# An ADDRESS ending in .53 — the trap a naive `grep :53` falls into.
_ss_lookalike() { printf '%s\n' 'LISTEN 0 128 10.0.0.53:5353 0.0.0.0:*'; }
# `ss` absent (macOS, minimal images): 127 + no output.
_ss_absent() { return 127; }

port_probe() { # port_probe <stub-fn> <port>
    # NB: the stub name must be captured in a variable. Writing
    # `ss() { "$1"; }` would resolve $1 to ss's OWN argument (-Hlnt) at call
    # time, not to the stub we meant. Bash scoping is dynamic, so the local
    # `_stub` is visible from inside ss() when port_in_use calls it.
    local _stub="$1" _port="$2"
    ( ss() { "$_stub"; }; port_in_use "$_port" ) >/dev/null 2>&1
}

rc "53 is busy (IPv4 with %lo scope)" 0 port_probe _ss_busy 53
rc "443 is busy (wildcard *:443)"     0 port_probe _ss_busy 443
rc "853 is busy (IPv6 [::]:853)"      0 port_probe _ss_busy 853
rc "5353 is busy"                     0 port_probe _ss_busy 5353
rc "8443 is free"                     1 port_probe _ss_busy 8443
rc "80 is free"                       1 port_probe _ss_busy 80
rc "address 10.0.0.53 ≠ port 53"      1 port_probe _ss_lookalike 53
rc "10.0.0.53:5353 → 5353 IS busy"    0 port_probe _ss_lookalike 5353
rc "no ss binary → port reads free"   1 port_probe _ss_absent 53

# first_free_port with port_in_use stubbed directly.
_busy_ports() { case "$1" in 53|443|853) return 0 ;; *) return 1 ;; esac; }
ffp() { ( port_in_use() { _busy_ports "$1"; }; first_free_port "$@" ); }

eq "picks the first free candidate" "8443" "$(ffp 53 443 8443 9443 2>/dev/null)"
eq "picks the only free candidate"  "5353" "$(ffp 853 5353 2>/dev/null)"
eq "first candidate already free"   "9999" "$(ffp 9999 53 2>/dev/null)"
eq "all busy → prints nothing"      ""     "$(ffp 53 443 853 2>/dev/null)"

rc "all busy → rc 1"     1 ffp 53 443 853
rc "no candidates → rc 1" 1 ffp

# ═══════════════════════════════════════════════════════════════════════
section "confirm / typed_confirm"
# ═══════════════════════════════════════════════════════════════════════
ask() { # ask <default> <input> — rc of confirm
    confirm "proceed?" "$1" >/dev/null 2>&1 <<< "$2"
}
rc "y            → yes"        0 ask n "y"
rc "Y            → yes"        0 ask n "Y"
rc "yes          → yes"        0 ask n "yes"
rc "YES          → yes"        0 ask n "YES"
rc "д (russian)  → yes"        0 ask n "д"
rc "да (russian) → yes"        0 ask n "да"
rc "ДА (russian) → yes"        0 ask n "ДА"
rc "n            → no"         1 ask y "n"
rc "no           → no"         1 ask y "no"
rc "nonsense     → no"         1 ask y "wat"

# Замер DoH: URL (а в нём — возможно чужой секретный путь) НЕ попадает в argv
# curl. QA поймал на живом сервере: /proc/<pid>/cmdline читает любой, и на
# секунду пробы путь был виден. Поддельный curl пишет argv и stdin в файлы.
_fk="$TEST_DIR/fakecurl"; _fkargv="$TEST_DIR/curl.argv"; _fkcfg="$TEST_DIR/curl.cfg"
cat > "$_fk" <<EOF
#!/usr/bin/env bash
case " \$* " in *" -V "*) echo "curl 8.0.0"; echo "Features: HTTP2 SSL"; exit 0 ;; esac
printf '%s\n' "\$@" > "$_fkargv"
cat > "$_fkcfg"
exit 7
EOF
chmod +x "$_fk"
printf '[{"id":"x","proto":"doh","url":"https://dns.example/qa-secret-9f1","ip":"192.0.2.1"}]' > "$TEST_DIR/cand.json"
GODNS_CURL="$_fk" GODNS_PROBES=2 GODNS_TIMEOUT=1 python3 "$SCRIPT_DIR/lib/bench.py" "$TEST_DIR/cand.json" >/dev/null 2>&1 || true
if [ -s "$_fkargv" ]; then
    if grep -q 'qa-secret-9f1\|https://' "$_fkargv"; then
        bad "bench: URL с путём попал в argv curl" "$(grep -m1 'https://' "$_fkargv")"
    else
        ok "bench: в argv curl нет ни URL, ни пути"
    fi
    grep -qx -- '-K' "$_fkargv" && ok "bench: curl читает конфиг (-K -)" || bad "bench: нет -K"
    [ "$(grep -c '^url = "https://dns.example/qa-secret-9f1' "$_fkcfg")" = "2" ] \
        && ok "bench: оба URL пришли конфигом на stdin" || bad "bench: URL в конфиге" "$(head -3 "$_fkcfg")"
    grep -q '^output = "' "$_fkcfg" && ok "bench: файлы вывода — тоже в конфиге" || bad "bench: output не в конфиге"
else
    bad "bench: поддельный curl не был вызван" "$(ls -l "$TEST_DIR" | head -5)"
fi

# Разрешение имени: адреса отсортированы, первый одинаков от вызова к вызову.
_r1=$(godns_resolve_host localhost | head -1); _r2=$(godns_resolve_host localhost | head -1)
eq "resolve: localhost → 127.0.0.1 первым"     "127.0.0.1" "$_r1"
eq "resolve: порядок стабилен между вызовами"  "$_r1" "$_r2"
_rc=0; godns_resolve_host "" >/dev/null 2>&1 || _rc=$?
eq "resolve: пустое имя — отказ" "1" "$_rc"

# Enter (пустая СТРОКА) берёт умолчание…
rc "Enter, default y → yes"  0 ask y ""
rc "Enter, default n → no"   1 ask n ""

# …а Ctrl-D — это отмена, а не Enter. Раньше эти два жеста были
# неразличимы, и на экране «Изменить порты» выход из мастера проходил все
# вопросы на умолчаниях и перезапускал службу. Отмена значит отмена — при
# ЛЮБОМ умолчании, включая «да».
_c=0; confirm "p" y >/dev/null 2>&1 </dev/null || _c=$?
eq "Ctrl-D при умолчании «да» → отмена" "1" "$_c"
_c=0; confirm "p" n >/dev/null 2>&1 </dev/null || _c=$?
eq "Ctrl-D при умолчании «нет» → отмена" "1" "$_c"
_c=0; confirm "p"   >/dev/null 2>&1 </dev/null || _c=$?
eq "Ctrl-D без умолчания → отмена" "1" "$_c"

# Строка БЕЗ завершающего перевода — это ответ, а не конец ввода: read
# отдаёт код 1, но значение в переменной есть. Приняв её за Ctrl-D, мы
# отвергали бы честное «yes» из `printf yes | godns`.
_c=0; printf 'yes' | confirm "p" n >/dev/null 2>&1 || _c=$?
eq "ответ без перевода строки — это ответ" "0" "$_c"

# …and the prompt is on stderr, so `confirm` is safe next to a $( ).
eq "confirm prompt goes to stderr" "" "$(confirm 'p' y 2>/dev/null <<< 'y')"

_c=0; typed_confirm "DELETE" "type" >/dev/null 2>&1 <<< "DELETE" || _c=$?
eq "typed_confirm exact match → 0"      "0" "$_c"
_c=0; typed_confirm "DELETE" "type" >/dev/null 2>&1 <<< "delete" || _c=$?
eq "typed_confirm wrong case → 1"       "1" "$_c"
_c=0; typed_confirm "DELETE" "type" >/dev/null 2>&1 </dev/null || _c=$?
eq "typed_confirm empty input → 1"      "1" "$_c"
# `read` strips leading/trailing IFS whitespace, so a stray space in front of
# the word is forgiven. That is the desired behaviour — an operator who typed
# the word correctly should not be told he did not.
_c=0; typed_confirm "DELETE" "type" >/dev/null 2>&1 <<< " DELETE " || _c=$?
eq "typed_confirm forgives surrounding spaces" "0" "$_c"
_c=0; typed_confirm "DELETE" "type" >/dev/null 2>&1 <<< "DEL ETE" || _c=$?
eq "typed_confirm rejects an inner space"      "1" "$_c"

# ═══════════════════════════════════════════════════════════════════════
section "temp files"
# ═══════════════════════════════════════════════════════════════════════
_tmp=$(godns_mktemp)
if [ -n "$_tmp" ] && [ -f "$_tmp" ]; then ok "godns_mktemp creates a file"; \
   else bad "godns_mktemp creates a file" "an existing path" "$_tmp"; fi
eq "temp file is 0600 (umask 077)" "600" "$(file_mode "$_tmp")"
rm -f "$_tmp"

# cleanup_temp_files works off the array in the CURRENT shell. NB: calling
# godns_mktemp inside $( ) registers the path in a SUBSHELL, so the parent
# never learns about it — capture-then-rm yourself, as above.
_t1="${TEST_DIR}/tmp-a"; _t2="${TEST_DIR}/tmp-b"
: > "$_t1"; : > "$_t2"
GODNS_TMP_FILES=("$_t1" "$_t2")
succeeds "cleanup_temp_files returns 0" cleanup_temp_files
if [ ! -e "$_t1" ] && [ ! -e "$_t2" ]; then ok "cleanup removed both files"; \
   else bad "cleanup removed both files" "gone" "still there"; fi
GODNS_TMP_FILES=()
rc "cleanup on an empty list still returns 0" 0 cleanup_temp_files

# ═══════════════════════════════════════════════════════════════════════
section "lib/logs.sh — арифметика бюджета"
# ═══════════════════════════════════════════════════════════════════════
# Заказчик просил ГАРАНТИЮ 200 МБ, а не «примерно». Гарантия состоит из двух
# половин, и обе проверяются здесь без root, без сети и без systemd:
#   • арифметика — размер ротации выводится из несжатого слоя, а число
#     поколений из остатка бюджета;
#   • сторож — считает реальные байты и сносит самое старое.
# Комментарию в шапке lib/logs.sh верить нельзя, поэтому он продублирован
# исполняемой проверкой.
#
# NB: logs.sh грузится ПОСЛЕ common.sh и ДО i18n.sh, поэтому здесь работают
# его собственные заглушки t()/tf() — они печатают сам ключ. Все сравнения
# ниже смотрят на число, а не на единицу измерения.
# shellcheck source=lib/logs.sh
. "${SCRIPT_DIR}/lib/logs.sh"

GODNS_LOG_CAP_MB=200; GODNS_LOG_LIVE_MB=150; GODNS_LOG_FILE_MB=35
GODNS_LOG_STREAMS=2;  GODNS_LOG_RATIO=10

eq "размер ротации при умолчаниях"  "35" "$(godns_logs_file_mb)"
eq "поколений при умолчаниях"        "7" "$(godns_logs_rotate_count)"
succeeds "объявленные константы укладываются в потолок" godns_logs_budget_ok

# Несжатый слой = потоки × 2 файла (живой + «.1» под delaycompress) × размер.
_plain=$(( GODNS_LOG_STREAMS * 2 * $(godns_logs_file_mb) ))
if [ "$_plain" -le "$GODNS_LOG_LIVE_MB" ]; then
    ok "несжатое ${_plain} МБ ≤ обещанных ${GODNS_LOG_LIVE_MB} МБ"
else
    bad "несжатый слой" "≤ ${GODNS_LOG_LIVE_MB}" "$_plain"
fi
_arch=$(( GODNS_LOG_STREAMS * ($(godns_logs_rotate_count) - 1) * $(godns_logs_file_mb) / GODNS_LOG_RATIO ))
if [ "$(( _plain + _arch ))" -le "$GODNS_LOG_CAP_MB" ]; then
    ok "всего ожидаемо $(( _plain + _arch )) МБ ≤ потолка ${GODNS_LOG_CAP_MB} МБ"
else
    bad "суммарный бюджет" "≤ ${GODNS_LOG_CAP_MB}" "$(( _plain + _arch ))"
fi

# Оператор поднял размер файла выше того, что вмещает несжатый слой.
# Константа обязана быть УРЕЗАНА, иначе «150 МБ несжатых» ломается молча.
GODNS_LOG_FILE_MB=500
eq "завышенный размер файла урезан по несжатому слою" "37" "$(godns_logs_file_mb)"
succeeds "после урезания бюджет всё ещё сходится" godns_logs_budget_ok
GODNS_LOG_FILE_MB=0
eq "нулевой размер файла не проходит"  "37" "$(godns_logs_file_mb)"
GODNS_LOG_FILE_MB=abc
# Мусор — это не «поднять до потолка», а «взять проектное умолчание».
eq "мусор вместо размера → умолчание 35"  "35" "$(godns_logs_file_mb)"
GODNS_LOG_FILE_MB=35

# Вырожденные настройки: потолок не больше несжатого слоя — архиву места нет.
GODNS_LOG_CAP_MB=150
eq "нет места под архив → минимум поколений" "3" "$(godns_logs_rotate_count)"
GODNS_LOG_CAP_MB=200

# ═══════════════════════════════════════════════════════════════════════
section "lib/logs.sh — измерение и форматирование"
# ═══════════════════════════════════════════════════════════════════════
LOGDIR="${TEST_DIR}/varlog"
mkdir -p "$LOGDIR"
GODNS_LOG_DIR="$LOGDIR"
GODNS_LOG_STATE="${TEST_DIR}/logbudget.state"

eq "пустой каталог — ноль байт"   "0" "$(godns_logs_bytes "$LOGDIR")"
eq "пустой каталог — ноль файлов" "0" "$(godns_logs_count "$LOGDIR")"
eq "несуществующий каталог не падает" "0" "$(godns_logs_bytes "${TEST_DIR}/nope")"

# 1000 + 2000 + 3000 байт: два .log и один .gz.
_mk() { dd if=/dev/zero of="$1" bs=1 count="$2" >/dev/null 2>&1; }
_mk "${LOGDIR}/dnsdist.log" 1000
_mk "${LOGDIR}/godns.log"   2000
_mk "${LOGDIR}/dnsdist.log.2.gz" 3000
eq "сумма по всему каталогу"      "6000" "$(godns_logs_bytes "$LOGDIR")"
eq "сумма по маске *.gz"          "3000" "$(godns_logs_bytes "$LOGDIR" '*.gz')"
eq "сумма по маске *.log"         "3000" "$(godns_logs_bytes "$LOGDIR" '*.log')"
eq "файлов всего"                    "3" "$(godns_logs_count "$LOGDIR")"
eq "файлов сжатых"                   "1" "$(godns_logs_count "$LOGDIR" '*.gz')"

# Человекочитаемый размер: смотрим на число, единица подставится i18n.
eq "0 байт"        "0"     "$(godns_logs_human 0 | awk '{print $1}')"
eq "1023 байта"    "1023"  "$(godns_logs_human 1023 | awk '{print $1}')"
eq "1.5 КБ"        "1.5"   "$(godns_logs_human 1536 | awk '{print $1}')"
eq "12.5 МБ"       "12.5"  "$(godns_logs_human 13107200 | awk '{print $1}')"
eq "2.0 ГБ"        "2.0"   "$(godns_logs_human 2147483648 | awk '{print $1}')"
eq "мусор вместо числа → 0" "0" "$(godns_logs_human "abc" | awk '{print $1}')"

# df может не ответить — тогда ПУСТО, а не «0 МБ свободно». Иначе аварийный
# режим включался бы на здоровой машине при каждом сбое df.
_free=$(godns_logs_free_mb)
case "$_free" in
    ''|*[!0-9]*) bad "свободное место — число или пусто" "цифры или пусто" "$_free" ;;
    *)           ok  "свободное место прочиталось: ${_free} МБ" ;;
esac

# ═══════════════════════════════════════════════════════════════════════
section "lib/logs.sh — конфиг ротации"
# ═══════════════════════════════════════════════════════════════════════
LR=$(godns_logs_render_logrotate)
_has() { if printf '%s\n' "$LR" | grep -q -- "$1"; then ok "конфиг: $2"; else bad "конфиг: $2" "$1" "нет"; fi; }
_hasnt() { if printf '%s\n' "$LR" | grep -q -- "$1"; then bad "конфиг: $2" "нет $1" "есть"; else ok "конфиг: $2"; fi; }

_has "^${LOGDIR}/\*\.log {"  "блок покрывает только наш каталог"
_has "size 35M"              "ротация по размеру"
_has "rotate 7"              "семь поколений"
_has "compress"              "сжатие включено"
_has "delaycompress"         "свежее поколение остаётся несжатым"
_has "copytruncate"          "copytruncate — дескриптор держит systemd"
_has "notifempty"            "notifempty"
_has "missingok"             "missingok"
_has "nocreate"              "nocreate (файл создаёт systemd)"
_has "su root"               "su задан"
_has "lastaction"            "сторож вызывается сразу после ротации"
# maxsize под `size` бессмыслен, а вместе с daily возвращает состояние и
# двойную ротацию (наш часовой таймер + штатный суточный logrotate).
_hasnt "compressoptions"     "gzip зовём с умолчаниями (лишняя директива = разбор всего файла падает)"
_hasnt "maxsize"             "maxsize не задан (решение по размеру — без состояния)"
_hasnt "daily"               "нет временного интервала — только размер"
_hasnt "/var/log/nginx"      "чужих путей в нашем конфиге нет"
_hasnt "/var/log/journal"    "журнала systemd в нашем конфиге нет"

# Скобки должны сойтись, иначе logrotate молча пропустит весь файл.
_open=$(printf '%s\n' "$LR" | grep -c '{')
_close=$(printf '%s\n' "$LR" | grep -c '}')
eq "скобки блока сошлись" "$(printf '%s' "$_open" | tr -d ' ')" "$(printf '%s' "$_close" | tr -d ' ')"

# ═══════════════════════════════════════════════════════════════════════
section "lib/logs.sh — сторож (слой 3)"
# ═══════════════════════════════════════════════════════════════════════
# Порядок сноса — не деталь реализации, а обещание:
#   живой *.log не трогаем НИКОГДА (обрезать под открытым дескриптором —
#   это дыра в логе), «.1» не жмём (он и есть несжатый слой), архивы
#   сносим от самых старых.
rm -f "${LOGDIR}"/* 2>/dev/null
_mk "${LOGDIR}/dnsdist.log"   4000    # живой
_mk "${LOGDIR}/dnsdist.log.1" 4000    # несжатый слой (delaycompress)
_mk "${LOGDIR}/dnsdist.log.3" 4000    # ротированное, но не дожатое
for _i in 2 4 5; do
    _mk "${LOGDIR}/dnsdist.log.${_i}.gz" 4000
done
# Возраст: .5.gz самый старый, .2.gz самый свежий.
touch -t 202001010000 "${LOGDIR}/dnsdist.log.5.gz"
touch -t 202002010000 "${LOGDIR}/dnsdist.log.4.gz"
touch -t 202003010000 "${LOGDIR}/dnsdist.log.2.gz"

_before=$(godns_logs_bytes "$LOGDIR")
_res=$(godns_logs_trim 9000 "$LOGDIR")
_after=$(godns_logs_bytes "$LOGDIR")

if [ "$_after" -le 9000 ]; then
    ok "сторож уложился в бюджет: ${_before} → ${_after} байт"
else
    bad "сторож уложился в бюджет" "≤ 9000" "$_after"
fi
if [ -f "${LOGDIR}/dnsdist.log" ]; then ok "живой файл не тронут"; \
   else bad "живой файл не тронут" "существует" "удалён"; fi
eq "живой файл не обрезан" "4000" "$(godns_logs_bytes "$LOGDIR" 'dnsdist.log')"
if [ -f "${LOGDIR}/dnsdist.log.1" ]; then ok "«.1» остался несжатым"; \
   else bad "«.1» остался несжатым" "есть .1" "сжат или удалён"; fi
if [ -f "${LOGDIR}/dnsdist.log.3.gz" ] || [ ! -f "${LOGDIR}/dnsdist.log.3" ]; then
    ok "недожатое поколение дожато"
else
    bad "недожатое поколение дожато" ".3.gz" ".3"
fi
if [ ! -f "${LOGDIR}/dnsdist.log.5.gz" ]; then ok "самый старый архив снесён первым"; \
   else bad "самый старый архив снесён первым" "нет .5.gz" "есть"; fi
eq "сторож отчитался «дожато удалено»" "2" "$(printf '%s' "$_res" | wc -w | tr -d ' ')"

# В бюджете — не трогаем ничего.
_res=$(godns_logs_trim 999999999 "$LOGDIR")
eq "в бюджете — ноль действий" "0 0" "$_res"

# Полный прогон: превышение → уборка. Аварийный порог свободного места
# отключаем, иначе на маленьком диске разработчика тест стал бы плавающим.
GODNS_LOG_KEEP_FREE_MB=0
GODNS_LOG_CAP_MB=1
rm -f "${LOGDIR}"/* 2>/dev/null
_mk "${LOGDIR}/dnsdist.log" 2000
for _i in 2 3 4; do _mk "${LOGDIR}/dnsdist.log.${_i}.gz" 700000; done
succeeds "godns_logs_enforce возвращает 0" godns_logs_enforce
if [ "$GODNS_LOGS_AFTER" -le $(( 1 * 1024 * 1024 )) ]; then
    ok "после уборки уложились в потолок: ${GODNS_LOGS_BEFORE} → ${GODNS_LOGS_AFTER}"
else
    bad "после уборки уложились в потолок" "≤ 1 МБ" "$GODNS_LOGS_AFTER"
fi
if [ -f "${LOGDIR}/dnsdist.log" ]; then ok "живой файл пережил enforce"; \
   else bad "живой файл пережил enforce" "существует" "удалён"; fi
if [ -s "$GODNS_LOG_STATE" ]; then ok "сторож записал отчёт о прогоне"; \
   else bad "сторож записал отчёт" "непустой файл" "пусто"; fi
GODNS_LOG_CAP_MB=200
GODNS_LOG_KEEP_FREE_MB=1024

# Ротация посреди замера обнуляет счётчик строк. Отдать отрицательное число
# нельзя: оценка «на сколько хватит» уехала бы в бесконечность.
printf 'a\nb\nc\n' > "${TEST_DIR}/rate.log"
( sleep 1; printf 'x\n' > "${TEST_DIR}/rate.log" ) &
eq "ротация во время замера → 0, а не минус" "0" \
   "$(godns_logs_measure_rate 2 "${TEST_DIR}/rate.log")"
wait 2>/dev/null
fails "замер несуществующего файла отказывает" godns_logs_measure_rate 1 "${TEST_DIR}/no-such.log"

rm -rf "$LOGDIR"
GODNS_LOG_DIR="/var/log/godns"

# ═══════════════════════════════════════════════════════════════════════
section "lib/stats.sh — окна статистики: три ловушки и размер файла"
# ═══════════════════════════════════════════════════════════════════════
# Арифметика окон живёт в lib/stats.py; здесь она гоняется через bash-API
# без root, systemd и dnsdist: срезы подаются руками (godns_stats_ingest),
# а «сейчас» подменяется крюком GODNS_STATS_NOW. Наивное вычитание срезов
# врёт трижды — перезапуск службы обнуляет счётчики, перезагрузка сервера
# оставляет дыру, файл растёт, — и каждая ловушка проверяется отдельно.
# shellcheck source=lib/stats.sh
. "${SCRIPT_DIR}/lib/stats.sh"

GODNS_STATS_DIR="${TEST_DIR}/varlib"
GODNS_STATS_FILE="${GODNS_STATS_DIR}/stats.tsv"

# Отметка окна из отчёта: full / approx / none.
_st_mark() { python3 "$GODNS_STATS_PY" report "$GODNS_STATS_FILE" --now "$1" 2>/dev/null \
    | awk -F'\t' -v w="$2" '$1 == "w" && $2 == w { print $5 }'; }

if ! command -v python3 >/dev/null 2>&1; then
    skip "python3 недоступен — статистика не проверяется"
else
    T0=1700000000

    # «Нет данных» и «ноль» — разные ответы: прочерк, а не 0.
    fails "окно без файла отказывает (rc≠0)" godns_stats_window 1h
    eq "окно без файла молчит, а не печатает 0" "" "$(godns_stats_window 1h 2>/dev/null)"
    fails "неизвестное окно отвергается" godns_stats_window 3h
    fails "мусор вместо среза отвергается" godns_stats_ingest abc AAA 100 0 0

    succeeds "первый срез принят (точка отсчёта)" godns_stats_ingest "$T0" AAA 100 10 0
    GODNS_STATS_NOW=$((T0 + 5))
    fails "после одного среза окно всё ещё «нет данных»" godns_stats_window 1m
    eq "файл срезов создан с правами 0640" "640" "$(file_mode "$GODNS_STATS_FILE")"

    succeeds "второй срез" godns_stats_ingest $((T0 + 60)) AAA 160 20 1
    GODNS_STATS_NOW=$((T0 + 65))
    eq "1m = дельта последнего среза" "60" "$(godns_stats_window 1m)"
    eq "15m = сумма дельт"            "60" "$(godns_stats_window 15m)"

    # Ловушка 1: перезапуск службы обнуляет счётчики. 160 → 40 при СМЕНЕ
    # метки старта — это 40 запросов с нуля, а не «−120».
    succeeds "срез после перезапуска службы" godns_stats_ingest $((T0 + 120)) BBB 40 5 0
    GODNS_STATS_NOW=$((T0 + 125))
    eq "перезапуск: дельта = текущее значение, не минус" "40" "$(godns_stats_window 1m)"
    eq "15m сложило обе стороны перезапуска" "100" "$(godns_stats_window 15m)"

    # Счётчик упал БЕЗ смены метки — это не объяснить перезапуском:
    # значение берётся, но срез помечается разрывом.
    succeeds "аномальный откат счётчика принят" godns_stats_ingest $((T0 + 180)) BBB 10 0 0
    _ts=$((T0 + 180))
    eq "аномалия помечена разрывом" "1" \
       "$(awk -F'\t' -v ts=$((_ts - _ts % 60)) '$1 == "M" && $2 == ts { print $7 }' "$GODNS_STATS_FILE")"
    GODNS_STATS_NOW=$((T0 + 185))
    eq "окно с аномалией внутри — приблизительное" "approx" "$(_st_mark $((T0 + 185)) 15m)"

    # Ловушка 2: перезагрузка сервера — дыра в срезах. Четыре часа тишины
    # не превращаются ни в «ноль запросов», ни в разность через дыру:
    # срез после дыры несёт флаг разрыва, окно с дырой — «≈».
    _hole=$((T0 + 180 + 4 * 3600))
    succeeds "срез после четырёхчасовой дыры" godns_stats_ingest "$_hole" CCC 90 0 0
    eq "срез после дыры помечен разрывом" "1" \
       "$(awk -F'\t' -v ts=$((_hole - _hole % 60)) '$1 == "M" && $2 == ts { print $7 }' "$GODNS_STATS_FILE")"
    GODNS_STATS_NOW=$((_hole + 5))
    eq "свежий срез после дыры виден в 1m" "90" "$(godns_stats_window 1m)"
    eq "1d с дырой внутри — приблизительное, но считает" "approx" "$(_st_mark $((_hole + 5)) 1d)"
    eq "1d = только настоящие дельты, без выдуманных нулей" "200" "$(godns_stats_window 1d)"

    # Спарклайн: дыра рисуется точкой, а не нулевым столбиком.
    _spark=$(GODNS_STATS_NOW=$((_hole + 5)) godns_stats_sparkline 30 16)
    case "$_spark" in
        *·*) ok "спарклайн показывает дыру точкой" ;;
        *)   bad "спарклайн показывает дыру точкой" "символ ·" "$_spark" ;;
    esac
    case "$_spark" in
        *█*) ok "спарклайн масштабирует максимум в полный столбик" ;;
        *)   bad "спарклайн масштабирует максимум" "символ █" "$_spark" ;;
    esac

    # Ловушка 3: файл не растёт. Неделя поминутных срезов (10080) — и
    # поминутный слой обязан свернуться в часовые корзины: ≤1441 M-строк
    # за сутки + ≤169 H-строк за неделю. Свёртка не теряет ни запроса:
    # сумма дельт в файле равна разности крайних значений счётчика.
    rm -f "$GODNS_STATS_FILE"
    python3 -c "
t0 = $T0
q = h = f = 0
for i in range(10080):
    q += (i * 37) % 120
    h += (i * 11) % 30
    f += i % 2
    print(t0 + i * 60, 'AAA', q, h, f)
" | python3 "$GODNS_STATS_PY" ingest "$GODNS_STATS_FILE"
    _m=$(awk -F'\t' '$1 == "M" { n++ } END { print n + 0 }' "$GODNS_STATS_FILE")
    _h=$(awk -F'\t' '$1 == "H" { n++ } END { print n + 0 }' "$GODNS_STATS_FILE")
    if [ "$_m" -le 1441 ]; then ok "поминутный слой ограничен сутками (${_m} строк)"; \
       else bad "поминутный слой ограничен сутками" "≤ 1441" "$_m"; fi
    if [ "$_h" -ge 24 ] && [ "$_h" -le 169 ]; then ok "часовые корзины за неделю (${_h} строк)"; \
       else bad "часовые корзины за неделю" "24…169" "$_h"; fi
    _sum=$(awk -F'\t' '$1 == "M" || $1 == "H" { s += $4 } END { print s + 0 }' "$GODNS_STATS_FILE")
    _expect=$(python3 -c "
q = 0; first = None
for i in range(10080):
    q += (i * 37) % 120
    if first is None: first = q
print(q - first)
")
    eq "свёртка не потеряла ни одного запроса" "$_expect" "$_sum"
    _lines=$(wc -l < "$GODNS_STATS_FILE" | tr -d ' ')
    if [ "$_lines" -le 1700 ]; then ok "после недели срезов в файле ${_lines} строк"; \
       else bad "размер файла фиксирован" "≤ 1700 строк" "$_lines"; fi

    # Ещё сутки поверх — размер обязан остаться тем же, а не подрасти.
    # База счётчика ВЫШЕ конца первой партии (≈599 760): иначе это было бы
    # «падение счётчика», срез пометился бы разрывом, и проверка полного
    # окна ниже мерила бы уже не непрерывную неделю.
    python3 -c "
t0 = $T0 + 10080 * 60
q, h, f = 700000, 150000, 5100
for i in range(1440):
    q += (i * 37) % 120
    h += (i * 11) % 30
    f += i % 2
    print(t0 + i * 60, 'AAA', q, h, f)
" | python3 "$GODNS_STATS_PY" ingest "$GODNS_STATS_FILE"
    eq "ещё сутки срезов не изменили размер файла" "$_lines" \
       "$(wc -l < "$GODNS_STATS_FILE" | tr -d ' ')"

    # Полные окна на непрерывной истории — без «≈».
    _now=$((T0 + 10080 * 60 + 1439 * 60 + 5))
    eq "непрерывная неделя даёт полное окно 7d" "full" "$(_st_mark "$_now" 7d)"

    # Повтор того же среза не плодит строк (идемпотентность по минуте).
    _before=$(wc -l < "$GODNS_STATS_FILE" | tr -d ' ')
    succeeds "повторный срез той же секунды принят" \
        godns_stats_ingest $((T0 + 10080 * 60 + 1439 * 60)) AAA 700000 200000 6000
    eq "повтор не изменил число строк" "$_before" \
       "$(wc -l < "$GODNS_STATS_FILE" | tr -d ' ')"

    # systemd-юниты сборщика: рендер чистый, проверяем содержимое.
    _svc=$(_stats_render_service)
    case "$_svc" in
        *"godns_stats_sample"*) ok "юнит службы зовёт godns_stats_sample" ;;
        *) bad "юнит службы зовёт godns_stats_sample" "вызов в ExecStart" "$_svc" ;;
    esac
    case "$_svc" in
        *"ConditionPathExists="*) ok "юнит службы защищён ConditionPathExists" ;;
        *) bad "юнит службы защищён ConditionPathExists" "условие" "$_svc" ;;
    esac
    _tmr=$(_stats_render_timer)
    case "$_tmr" in
        *"OnCalendar="*) ok "таймер идёт по календарной минуте" ;;
        *) bad "таймер идёт по календарной минуте" "OnCalendar" "$_tmr" ;;
    esac

    unset GODNS_STATS_NOW
fi

# ═══════════════════════════════════════════════════════════════════════
section "lib/i18n.sh — bash 4.0+ guard"
# ═══════════════════════════════════════════════════════════════════════
# This one is testable on ANY bash: on 3.2 the guard must fire, on 5.x it
# must not. Getting this wrong is not a crash — on 3.2 every I18N[key]
# collapses into index 0 and the whole UI shows one repeated phrase.
if [ "${BASH_VERSINFO[0]}" -lt 4 ]; then
    # Именно $BASH (тот, что исполняет тест, /bin/bash 3.2), а не `bash` из
    # PATH: с Homebrew там bash 5, страж честно не срабатывает, и тест
    # краснел на исправном коде.
    _guard_out=$("$BASH" -c ". ${SCRIPT_DIR}/lib/i18n.sh" 2>&1)
    _guard_rc=$?
    eq "guard exits non-zero on bash 3.2" "1" "$_guard_rc"
    case "$_guard_out" in
        *"bash 4.0"*) ok "guard message names the required version" ;;
        *) bad "guard message names the required version" "mentions bash 4.0" "$_guard_out" ;;
    esac
    case "$_guard_out" in
        *"нужен"*) ok "guard message is bilingual (ru half present)" ;;
        *) bad "guard message is bilingual (ru half present)" "russian text" "$_guard_out" ;;
    esac
    case "$_guard_out" in
        *"required"*) ok "guard message is bilingual (en half present)" ;;
        *) bad "guard message is bilingual (en half present)" "english text" "$_guard_out" ;;
    esac
else
    ok "running on bash ${BASH_VERSION} — guard must stay quiet"
fi

# ═══════════════════════════════════════════════════════════════════════
section "lib/i18n.sh — engine"
# ═══════════════════════════════════════════════════════════════════════
if [ "${BASH_VERSINFO[0]}" -lt 4 ]; then
    skip "skipped — associative arrays need bash 4.0+, this is ${BASH_VERSION}"
    skip "  run on the Ubuntu target, or: brew install bash && /opt/homebrew/bin/bash $0"
else
    # A private locale dir so the test does not depend on the real strings,
    # which other agents are still writing.
    LANGDIR="${TEST_DIR}/lang"
    mkdir -p "$LANGDIR"
    cat > "${LANGDIR}/ru.sh" <<'EOF'
I18N[back]="Назад"
I18N[cert_found]="Сертификат найден: %s"
I18N[bench_two]="%s → %s мс"
I18N[spacer]=""
EOF
    cat > "${LANGDIR}/en.sh" <<'EOF'
I18N[back]="Back"
I18N[cert_found]="Certificate found: %s"
I18N[bench_two]="%s → %s ms"
I18N[spacer]=""
EOF
    export GODNS_LANG_DIR="$LANGDIR"

    # shellcheck source=lib/i18n.sh
    . "${SCRIPT_DIR}/lib/i18n.sh"

    succeeds "load_language ru"          load_language ru
    eq "t returns the russian string"    "Назад"  "$(t back)"
    eq "get_language reports ru"         "ru"     "$(get_language)"
    succeeds "load_language en"          load_language en
    eq "t returns the english string"    "Back"   "$(t back)"
    eq "get_language reports en"         "en"     "$(get_language)"

    # THE contract: a missing key prints itself, never a blank line.
    eq "missing key prints the key"      "certs_no_such_key" "$(t certs_no_such_key)"
    eq "a key defined as empty stays empty" "" "$(t spacer)"
    eq "t with no argument → empty line" ""   "$(t)"

    eq "tf substitutes one arg"  "Certificate found: dns.example.com" \
       "$(tf cert_found dns.example.com)"
    eq "tf substitutes two args" "1.1.1.1 → 12 ms" "$(tf bench_two 1.1.1.1 12)"
    eq "tf on a missing key shows key + args" "eng_nope a b" "$(tf eng_nope a b)"
    eq "tf on a missing key with no args"     "eng_nope"     "$(tf eng_nope)"

    # Unknown language must fall back to RUSSIAN, not English.
    succeeds "load_language xx falls back" load_language xx
    eq "unknown language → ru (project default)" "Назад" "$(t back)"
    eq "…and reports ru"                         "ru"    "$(get_language)"
    load_language "" >/dev/null 2>&1
    # ГРАБЛИ: здесь сравнивался `t back` со строкой «ru» — то есть перевод
    # с кодом языка. На macOS вся секция пропускается (нужен bash 4), и
    # ошибка жила незамеченной: на цели тест валился, хотя код работает
    # правильно. Проверяем обе величины по отдельности.
    eq "empty language → ru (строка)"            "Назад" "$(t back)"
    eq "empty language → ru (код)"               "ru"    "$(get_language)"

    # No locale files at all: the engine must degrade, not die.
    _empty="${TEST_DIR}/lang-empty"; mkdir -p "$_empty"
    _out=$( GODNS_LANG_DIR="$_empty" bash -c \
        ". ${SCRIPT_DIR}/lib/i18n.sh; load_language ru; t back; echo rc=\$?" 2>/dev/null )
    case "$_out" in
        back*) ok "no locale files → t prints the key, engine survives" ;;
        *)     bad "no locale files → t prints the key" "back…" "$_out" ;;
    esac

    # detect_language: config.json first, then $GODNS_DIR/.language, then the
    # neighbours. Point the neighbour markers at scratch paths — otherwise
    # running this suite ON a server that already has goVLESS installed would
    # pick up its language and the assertions would flap.
    export GOINSTALLER_LANG_MARKER="${TEST_DIR}/neighbour-goinstaller"
    export GOVLESS_LANG_MARKER="${TEST_DIR}/neighbour-govless"
    export GOTELEGRAM_LANG_MARKER="${TEST_DIR}/neighbour-gotelegram"
    export GOAMNEZIA_LANG_MARKER="${TEST_DIR}/neighbour-goamnezia"
    export GOKASKAD_LANG_MARKER="${TEST_DIR}/neighbour-gokaskad"
    rm -f "$GOINSTALLER_LANG_MARKER" "$GOVLESS_LANG_MARKER" "$GOTELEGRAM_LANG_MARKER" \
          "$GOAMNEZIA_LANG_MARKER" "$GOKASKAD_LANG_MARKER"

    rm -f "$GODNS_CONFIG" "${GODNS_DIR}/.language"
    eq "nothing saved anywhere → ru" "ru" "$(detect_language)"
    printf 'en\n' > "${GODNS_DIR}/.language"
    eq "reads the .language marker"  "en" "$(detect_language)"
    printf '  en \n' > "${GODNS_DIR}/.language"
    eq "marker is whitespace-tolerant" "en" "$(detect_language)"
    printf 'EN\n' > "${GODNS_DIR}/.language"
    eq "uppercase code is not accepted → ru" "ru" "$(detect_language)"
    printf 'english\n' > "${GODNS_DIR}/.language"
    eq "long word truncated to 'en'" "en" "$(detect_language)"

    printf 'en\n' > "${GODNS_DIR}/.language"
    config_set language ru >/dev/null 2>&1
    eq "config.json wins over the marker" "ru" "$(detect_language)"
    # A bad value in config.json is still an ANSWER — the marker is not
    # consulted — so it lands on the project default rather than on en.
    config_set language zz >/dev/null 2>&1
    eq "unknown code in config → ru (project default)" "ru" "$(detect_language)"
    rm -f "$GODNS_CONFIG"
    eq "marker used again once config is gone" "en" "$(detect_language)"

    # Neighbour inheritance — do not ask the operator twice.
    rm -f "${GODNS_DIR}/.language"
    printf 'en\n' > "$GOINSTALLER_LANG_MARKER"
    eq "inherits goInstaller (/opt/go-installer/.language) choice" "en" "$(detect_language)"
    printf 'ru\n' > "$GOVLESS_LANG_MARKER"
    eq "goInstaller language takes priority over goVLESS" "en" "$(detect_language)"
    printf 'zz\n' > "$GOINSTALLER_LANG_MARKER"
    printf 'en\n' > "$GOVLESS_LANG_MARKER"
    eq "corrupt goInstaller marker falls through to next neighbour" "en" "$(detect_language)"
    rm -f "$GOINSTALLER_LANG_MARKER"
    eq "inherits goVLESS choice"      "en" "$(detect_language)"
    rm -f "$GOVLESS_LANG_MARKER"
    printf 'en\n' > "$GOTELEGRAM_LANG_MARKER"
    eq "inherits goTelegram choice"   "en" "$(detect_language)"
    rm -f "$GOTELEGRAM_LANG_MARKER"
    printf 'en\n' > "$GOAMNEZIA_LANG_MARKER"
    eq "inherits goAmnezia choice"    "en" "$(detect_language)"
    rm -f "$GOAMNEZIA_LANG_MARKER"
    printf 'en\n' > "$GOKASKAD_LANG_MARKER"
    eq "inherits goKaskad choice"     "en" "$(detect_language)"
    rm -f "$GOKASKAD_LANG_MARKER"

    # save_language writes both places and refuses nonsense.
    rm -f "$GODNS_CONFIG" "${GODNS_DIR}/.language"
    succeeds "save_language ru" save_language ru
    eq "marker written"        "ru" "$(cat "${GODNS_DIR}/.language" 2>/dev/null)"
    eq "config written"        "ru" "$(config_get language)"
    fails    "save_language rejects 'de'" save_language de
    fails    "save_language rejects empty" save_language ""
    eq "rejected value did not overwrite" "ru" "$(config_get language)"
    # ГРАБЛИ: маркер наследовал 0600 root, а бот и панель работают под
    # своими пользователями. В журнале бота стояло «cannot read
    # .language: Permission denied», и выбранный язык до него не доходил:
    # бот молча говорил на языке по умолчанию. Отказ немой — закрепляем.
    _lang_mode=$(file_mode "${GODNS_DIR}/.language") || _lang_mode=""
    eq "language marker is world-readable (bot runs as its own user)" "644" "$_lang_mode"

    # pick_language_interactive: prompt on stderr, code on stdout, ru default on Enter, non-zero cancel on EOF (B3-06).
    eq "picker: 1 → ru" "ru" "$(pick_language_interactive 2>/dev/null <<< '1')"
    eq "picker: 2 → en" "en" "$(pick_language_interactive 2>/dev/null <<< '2')"
    eq "picker: 'ru' → ru" "ru" "$(pick_language_interactive 2>/dev/null <<< 'ru')"
    eq "picker: garbage → ru (project default)" "ru" \
       "$(pick_language_interactive 2>/dev/null <<< 'zzz')"
    eq "picker: empty Enter → ru" "ru" "$(pick_language_interactive 2>/dev/null <<< '')"
    _pick_eof_rc=0
    _pick_eof_out=$(pick_language_interactive 2>/dev/null </dev/null) || _pick_eof_rc=$?
    eq "picker: EOF returns non-zero cancel" "1" "$_pick_eof_rc"
    eq "picker: EOF prints no language on stdout" "" "$_pick_eof_out"
    _pick_nofn_rc=0
    _pick_nofn_out=$(
        unset -f godns_read_line
        pick_language_interactive 2>/dev/null </dev/null
    ) || _pick_nofn_rc=$?
    eq "picker: fallback EOF returns non-zero cancel" "1" "$_pick_nofn_rc"
    eq "picker: fallback EOF prints nothing" "" "$_pick_nofn_out"
    _lm_eof_rc=0
    language_menu >/dev/null 2>&1 </dev/null || _lm_eof_rc=$?
    eq "language_menu: EOF returns non-zero cancel" "1" "$_lm_eof_rc"

    load_language ru >/dev/null 2>&1
fi

section "config_set: параллельные писатели не теряют ключей"
# ГРАБЛИ по построению: писателей три — SSH-меню, демон бота (root) и
# панель (root), все через один config_set. Атомарный os.replace защищал
# файл от порчи, но не от потерянного обновления: двое читают один снимок,
# каждый пишет свой ключ, второй replace затирает первый. Оператор менял
# апстримы в панели, пока бот крутил путь DoH, — и пропадал либо новый
# путь, либо половина пары upstream_ids/upstreams. Теперь запись под
# fcntl.flock на файле-соседе (сам config.json заменяется, и замок на нём
# держал бы старый inode).
rm -f "$GODNS_CONFIG" "${GODNS_CONFIG}.lock"
printf '{}' > "$GODNS_CONFIG"
_cw_n=24
for _i in $(seq 1 "$_cw_n"); do
    config_set "cw_key_${_i}" "v${_i}" &
done
wait
_cw_have=$(python3 -c "
import json,sys
d=json.load(open('$GODNS_CONFIG'))
print(sum(1 for k in d if k.startswith('cw_key_')))")
eq "все ${_cw_n} параллельных ключа выжили" "$_cw_n" "$_cw_have"
_cw_valid=$(python3 -c "
import json
try:
    json.load(open('$GODNS_CONFIG')); print('да')
except Exception: print('нет')")
eq "конфиг после гонки — валидный JSON" "да" "$_cw_valid"
rm -f "$GODNS_CONFIG" "${GODNS_CONFIG}.lock"

section "сосед на диске меняет выбор порта"
# ГРАБЛИ: «порт свободен» и «порт останется свободным» — разные
# утверждения. goTelegram занимает :443 только после настройки прокси, а
# до того порт пуст. Мастер это видел, брал 443 и обещал, что «DoH не
# отличить от HTTPS»; предупреждал при этом только про goVLESS. Через день
# соседа настраивали — и либо он не поднимался, либо резолвер отваливался
# у всех клиентов разом.
_nb_root="${TEST_DIR}/nb"
mkdir -p "$_nb_root"
GOVLESS_DIR="${_nb_root}/govless"
GOVLESS_XUI_BIN="${_nb_root}/x-ui"
GOTELEGRAM_DIR="${_nb_root}/gotelegram"
GOTELEGRAM_TELEMT_BIN="${_nb_root}/telemt"
GOAMNEZIA_DIR="${_nb_root}/goamnezia"
GOKASKAD_DIR="${_nb_root}/kaskad"
GOKASKAD_V2_DIR="${_nb_root}/gokaskad"
GOKASKAD_ETC_DIR="${_nb_root}/etc_kaskad"
GOKASKAD_BIN="${_nb_root}/bin_gokaskad"
GODNS_WARP_MANAGER_CONF="${_nb_root}/warp_manager_config"
GODNS_SYSTEMD_DIR="${_nb_root}/systemd"
GOCDN_DIR="${_nb_root}/gocdn"
GOCDN_HOME_DIR="${_nb_root}/root_gocdn"
GODNS_NGINX_CONF_D="${_nb_root}/nginx_conf_d"

rm -rf "$GOVLESS_DIR" "$GOVLESS_XUI_BIN" "$GOTELEGRAM_DIR" "$GOTELEGRAM_TELEMT_BIN" \
       "$GOAMNEZIA_DIR" "$GOKASKAD_DIR" "$GOKASKAD_V2_DIR" "$GOKASKAD_ETC_DIR" \
       "$GOKASKAD_BIN" "$GODNS_WARP_MANAGER_CONF" "$GODNS_SYSTEMD_DIR" \
       "$GOCDN_DIR" "$GOCDN_HOME_DIR" "$GODNS_NGINX_CONF_D"
if godns_neighbour_present >/dev/null 2>&1; then
    eq "чистая машина: соседей нет" "нет" "нашёл: $(godns_neighbour_present)"
else
    eq "чистая машина: соседей нет" "нет" "нет"
fi

# B3-05: bare leftover directories and incomplete markers must be ignored
mkdir -p "$GOVLESS_DIR" "$GOTELEGRAM_DIR" "$GOAMNEZIA_DIR" "$GOKASKAD_DIR" \
         "$GOKASKAD_V2_DIR" "$GOKASKAD_ETC_DIR" "$GOCDN_DIR" "$GOCDN_HOME_DIR" "$GODNS_SYSTEMD_DIR"
printf '{"mode":"pro"}\n' > "${GOVLESS_DIR}/config.json"
printf '{"mode":"pro"}\n' > "${GOTELEGRAM_DIR}/config.json"
printf '#!/bin/sh\n' > "$GOTELEGRAM_TELEMT_BIN"
chmod 0644 "$GOTELEGRAM_TELEMT_BIN"
printf '{"installed": false}\n' > "${GOAMNEZIA_DIR}/config.json"
if godns_neighbour_present >/dev/null 2>&1; then
    eq "B3-05: пустые каталоги и неполные маркеры игнорируются" "нет" "нашёл: $(godns_neighbour_present)"
else
    eq "B3-05: пустые каталоги и неполные маркеры игнорируются" "нет" "нет"
fi

# Real installed markers (matching goInstaller)
chmod 0755 "$GOTELEGRAM_TELEMT_BIN"
eq "goTelegram pro виден по telemt+config.json" "goTelegram pro" "$(godns_neighbour_present)"
: > "$GOVLESS_XUI_BIN"
eq "видны оба, goVLESS pro первым" "goVLESS pro, goTelegram pro" "$(godns_neighbour_present)"
printf '{"installed": true}\n' > "${GOAMNEZIA_DIR}/config.json"
: > "${GOKASKAD_ETC_DIR}/config"
: > "${GODNS_SYSTEMD_DIR}/gowarp-health.service"
: > "${GOCDN_DIR}/config.json"
eq "видны все 6 соседей" \
   "goVLESS pro, goTelegram pro, goAmnezia pro, goKaskad pro, goWARP pro, goCDN" \
   "$(godns_neighbour_present)"
rm -f "${GODNS_SYSTEMD_DIR}/gowarp-health.service"
: > "$GODNS_WARP_MANAGER_CONF"
eq "goWARP pro виден по /etc/warp-manager/config" \
   "goVLESS pro, goTelegram pro, goAmnezia pro, goKaskad pro, goWARP pro, goCDN" \
   "$(godns_neighbour_present)"
rm -f "$GOTELEGRAM_TELEMT_BIN" "${GOAMNEZIA_DIR}/config.json" "${GOKASKAD_ETC_DIR}/config" \
      "$GODNS_WARP_MANAGER_CONF" "${GOCDN_DIR}/config.json"
eq "остался один goVLESS pro" "goVLESS pro" "$(godns_neighbour_present)"
rm -rf "$_nb_root"
unset GOVLESS_DIR GOVLESS_XUI_BIN GOTELEGRAM_DIR GOTELEGRAM_TELEMT_BIN \
      GOAMNEZIA_DIR GOKASKAD_DIR GOKASKAD_V2_DIR GOKASKAD_ETC_DIR GOKASKAD_BIN \
      GODNS_WARP_MANAGER_CONF GODNS_SYSTEMD_DIR GOCDN_DIR GOCDN_HOME_DIR \
      GODNS_NGINX_CONF_D

section "порты соседа не предлагаются, даже когда свободны"
port_in_use() { return 1; }   # ничего не занято ПРЯМО СЕЙЧАС
for _p in 443 853 1980 1984 1985 1986 1987 7443 8443 8444 8445 9090 9091 9443 10808 10851 18080 18181 40000 80; do
    if godns_port_reserved "$_p"; then :; else
        eq "порт $_p числится за соседом" "да" "нет"
    fi
done
eq "порты соседей отбиты (20 шт.)" "ok" "ok"
eq "4443 свободен для нас"        ""   "$(godns_port_reserved 4443 && echo занят)"
eq "8453 свободен для нас"        ""   "$(godns_port_reserved 8453 && echo занят)"
eq "выбор при соседе — не порт соседа" "4443" \
   "$(godns_first_free_port 4443 8453 9444 5443 7444)"
eq "8443 и 8444 пропускаются, берётся 8453" "8453" \
   "$(godns_first_free_port 8443 8444 8453)"
unset -f port_in_use

section "lib/selftest.sh — выбор транспорта"
# ГРАБЛИ: st_pick_transport выбирал DoT по условию «ST_DOT_PORT непуст», а
# он непуст ВСЕГДА — selftest_load_ctx подставляет 853 по умолчанию, ведь
# порт хранится в конфиге и при выключенном DoT. На установке по умолчанию
# (DoT выключен — это дефолт мастера) обе проверки DNSSEC били в :853, где
# никто не слушает, и печатали приговор «резолвер просто мёртв» при
# исправном резолвере: DoH в том же прогоне отвечал.
#
# Это ещё и первый тест, который вообще ИСПОЛНЯЕТ lib/selftest.sh: модуль
# на 1900 строк, который сам судит о живой системе, не был подключён ни
# одним набором.
if source "${SCRIPT_DIR}/lib/selftest.sh" >/dev/null 2>&1; then
    st_have() { [ "$1" = kdig ]; }
    ST_DOT_PORT=853; ST_DOH_PORT=443; ST_DOH_PATH=abcdefghij

    GODNS_DOT_ENABLED=no
    st_pick_transport
    eq "DoT выключен — идём по DoH"      "doh" "$ST_QTRANSPORT"

    GODNS_DOT_ENABLED=yes
    st_pick_transport
    eq "DoT включён — идём по DoT"       "dot" "$ST_QTRANSPORT"

    # Без DoH-пути и с выключенным DoT транспорта нет вовсе — это отказ,
    # а не молчаливый выбор наугад.
    GODNS_DOT_ENABLED=no; ST_DOH_PATH=""
    if st_pick_transport; then
        eq "без пути DoH транспорта нет" "отказ" "выбрал ${ST_QTRANSPORT}"
    else
        eq "без пути DoH транспорта нет" "отказ" "отказ"
    fi
    unset -f st_have
    unset GODNS_DOT_ENABLED
else
    eq "lib/selftest.sh подключается"    "да" "нет"
fi

# ═══════════════════════════════════════════════════════════════════════
section "Bind IP, effective server IP, and godns_doh_url (:443 vs :4443 + user path)"
# ═══════════════════════════════════════════════════════════════════════
rm -f "$GODNS_CONFIG"
eq "bind_ip unset → empty"             ""             "$(godns_bind_ip)"
config_set bind_ip "all"
eq "bind_ip='all' → empty"             ""             "$(godns_bind_ip)"
config_set bind_ip "0.0.0.0"
eq "bind_ip='0.0.0.0' → empty"         ""             "$(godns_bind_ip)"
config_set bind_ip "not-an-ip"
eq "bind_ip invalid → empty"           ""             "$(godns_bind_ip)"
config_set bind_ip "203.0.113.20"
eq "bind_ip valid IPv4 preserved"      "203.0.113.20" "$(godns_bind_ip)"
config_set bind_ip "none"
eq "bind_ip='none' → 'none' (no IPv4)" "none"         "$(godns_bind_ip)"
config_set bind_ip "[2001:db8::20]"
config_set bind_ip6 ""
eq "legacy IPv6 in bind_ip → bind_ip='none'" "none"   "$(godns_bind_ip)"
eq "legacy IPv6 in bind_ip migrates to godns_bind_ip6" "2001:db8::20" "$(godns_bind_ip6)"

config_set bind_ip ""
config_set bind_ip6 "all"
eq "bind_ip6='all' → 'all'"            "all"          "$(godns_bind_ip6)"
config_set bind_ip6 "none"
eq "bind_ip6='none' → 'none'"          "none"         "$(godns_bind_ip6)"
config_set bind_ip6 "203.0.113.20"
eq "bind_ip6 rejects IPv4 → empty"     ""             "$(godns_bind_ip6)"
config_set bind_ip6 "[2001:db8::20]"
eq "bind_ip6 valid IPv6 unwrapped"     "2001:db8::20" "$(godns_bind_ip6)"

config_set bind_ip "203.0.113.20"
config_set bind_ip6 ""
eq "effective IP uses concrete IPv4 bind_ip" "203.0.113.20" \
   "$(get_server_ip() { printf '203.0.113.10'; }; godns_effective_server_ip)"
config_set bind_ip "all"
eq "effective IP falls back to get_server_ip when bind_ip=all" "203.0.113.10" \
   "$(get_server_ip() { printf '203.0.113.10'; }; godns_effective_server_ip)"
config_set bind_ip "2001:db8::20"
config_set bind_ip6 ""
eq "effective IP returns IPv6 on IPv6-only legacy bind_ip" "2001:db8::20" \
   "$(get_server_ip() { printf '203.0.113.10'; }; godns_effective_server_ip)"
config_set bind_ip "none"
config_set bind_ip6 "2001:db8::99"
eq "effective IP returns bind_ip6 on IPv6-only bind_ip=none" "2001:db8::99" \
   "$(get_server_ip() { printf '203.0.113.10'; }; godns_effective_server_ip)"
config_set bind_ip ""
config_set bind_ip6 ""

# godns_doh_url: omit :443, include non-443 ports, support custom user subpaths.
rm -f "$GODNS_CONFIG"
fails "godns_doh_url fails when domain/port missing" godns_doh_url
config_set domain "dns.example.com"
config_set doh_path "adminSecret12"
config_set doh_port "443"
eq "DoH URL on :443 omits port" \
   "https://dns.example.com/adminSecret12" "$(godns_doh_url)"
eq "DoH URL custom user path on :443 omits port" \
   "https://dns.example.com/dns/uTok12345678" "$(godns_doh_url 'dns/uTok12345678')"
eq "DoH URL custom user path strips leading slash" \
   "https://dns.example.com/dns/uTok12345678" "$(godns_doh_url '/dns/uTok12345678')"

config_set doh_port "4443"
eq "DoH URL on :4443 includes port" \
   "https://dns.example.com:4443/adminSecret12" "$(godns_doh_url)"
eq "DoH URL custom user path on :4443 includes port" \
   "https://dns.example.com:4443/dns/uTok12345678" "$(godns_doh_url 'dns/uTok12345678')"

# ═══════════════════════════════════════════════════════════════════════
section "Fingerprint drift on bind_ip, bind_ip6, filters, and users"
# ═══════════════════════════════════════════════════════════════════════
godns_mark_applied
fails "freshly marked config is not drifted" godns_config_drifted

for _drift_pair in \
    "bind_ip:203.0.113.20" \
    "bind_ip6:2001:db8::20" \
    "filters_enabled:yes" \
    "filters_action:zero" \
    "filters_sha256:aaaa1111bbbb2222" \
    "users_sha256:cccc3333dddd4444"; do
    _dk="${_drift_pair%%:*}"
    _dv="${_drift_pair#*:}"
    godns_mark_applied
    config_set "$_dk" "$_dv"
    if godns_config_drifted; then
        ok "fingerprint detects drift on ${_dk}"
    else
        bad "fingerprint detects drift on ${_dk}" "drifted (rc 0)" "unchanged"
    fi
done
config_set bind_ip ""
config_set bind_ip6 ""

# ═══════════════════════════════════════════════════════════════════════
section "Firewall helpers (godns_fw_open / godns_fw_close with bind_ip)"
# ═══════════════════════════════════════════════════════════════════════
UFW_FAKE="${TEST_DIR}/ufw.conf"
printf 'ENABLED=yes\n' > "$UFW_FAKE"
: > "$SYS_CALLS"
GODNS_UFW_CONF="$UFW_FAKE" godns_fw_open 4443
GODNS_UFW_CONF="$UFW_FAKE" godns_fw_close 4443
GODNS_UFW_CONF="$UFW_FAKE" godns_fw_open 443 "203.0.113.20"
GODNS_UFW_CONF="$UFW_FAKE" godns_fw_close 443 "203.0.113.20"
grep -q '^ufw allow 4443/tcp comment goDNS pro$' "$SYS_CALLS" \
    && ok "fw_open without bind_ip opens global port" \
    || bad "fw_open without bind_ip" "ufw allow 4443/tcp..." "$(cat "$SYS_CALLS")"
grep -q '^ufw delete allow 4443/tcp$' "$SYS_CALLS" \
    && ok "fw_close without bind_ip closes global port" \
    || bad "fw_close without bind_ip" "ufw delete allow 4443/tcp" "$(cat "$SYS_CALLS")"
grep -q '^ufw allow to 203.0.113.20 port 443 proto tcp comment goDNS pro$' "$SYS_CALLS" \
    && ok "fw_open with bind_ip scopes rule to destination IP" \
    || bad "fw_open with bind_ip" "ufw allow to 203.0.113.20..." "$(cat "$SYS_CALLS")"
grep -q '^ufw delete allow to 203.0.113.20 port 443 proto tcp$' "$SYS_CALLS" \
    && ok "fw_close with bind_ip deletes IP-scoped rule" \
    || bad "fw_close with bind_ip" "ufw delete allow to 203.0.113.20..." "$(cat "$SYS_CALLS")"

# SERIOUS-1 regressions for godns_fw_apply_ports:
# 1) Unchanged bind_ip="all" + bind_ip_prev="all" (or "0.0.0.0") must NEVER close active ports.
rm -f "$GODNS_CONFIG"
config_set doh_port "4443"
config_set dot_port "853"
config_set dot_enabled "yes"
config_set bind_ip "all"
config_set bind_ip_prev "all"
: > "$SYS_CALLS"
_real_port_owner_on_ip=$(declare -f port_owner_on_ip)
port_owner_on_ip() { printf ''; }
GODNS_UFW_CONF="$UFW_FAKE" godns_fw_apply_ports
grep -q '^ufw allow 4443/tcp comment goDNS pro$' "$SYS_CALLS" \
    && grep -q '^ufw allow 853/tcp comment goDNS pro$' "$SYS_CALLS" \
    && ok "fw_apply_ports opens 4443 and 853 when bind_ip=all" \
    || bad "fw_apply_ports open on bind_ip=all" "ufw allow 4443 & 853" "$(cat "$SYS_CALLS")"
if grep -q '^ufw delete ' "$SYS_CALLS"; then
    bad "fw_apply_ports self-lockout: deleted active UFW rule when bind_ip=all unchanged" "zero ufw delete" "$(cat "$SYS_CALLS")"
else
    ok "fw_apply_ports emits zero ufw delete calls when bind_ip=all is unchanged"
fi

config_set bind_ip "0.0.0.0"
config_set bind_ip_prev "0.0.0.0"
: > "$SYS_CALLS"
GODNS_UFW_CONF="$UFW_FAKE" godns_fw_apply_ports
if grep -q '^ufw delete ' "$SYS_CALLS"; then
    bad "fw_apply_ports deleted active UFW rule when bind_ip=0.0.0.0 unchanged" "zero ufw delete" "$(cat "$SYS_CALLS")"
else
    ok "fw_apply_ports emits zero ufw delete calls when bind_ip=0.0.0.0 is unchanged"
fi

# 2) Migrating all:4443 -> 203.0.113.20:443 must open IP2:443, delete old global 4443/tcp,
#    and NEVER delete global 443/tcp (neighbour's port!).
rm -f "$GODNS_CONFIG"
config_set doh_port "443"
config_set doh_port_prev "4443"
config_set dot_port "853"
config_set dot_enabled "no"
config_set bind_ip "203.0.113.20"
config_set bind_ip_prev "all"
: > "$SYS_CALLS"
GODNS_UFW_CONF="$UFW_FAKE" godns_fw_apply_ports
grep -q '^ufw allow to 203.0.113.20 port 443 proto tcp comment goDNS pro$' "$SYS_CALLS" \
    && ok "fw_apply_ports opens new 203.0.113.20:443 rule" \
    || bad "fw_apply_ports open 203.0.113.20:443" "ufw allow to 203.0.113.20 port 443" "$(cat "$SYS_CALLS")"
grep -q '^ufw delete allow 4443/tcp$' "$SYS_CALLS" \
    && ok "fw_apply_ports deletes stale global 4443/tcp rule" \
    || bad "fw_apply_ports leaked old global 4443/tcp" "ufw delete allow 4443/tcp" "$(cat "$SYS_CALLS")"
if grep -q '^ufw delete allow 443/tcp$' "$SYS_CALLS"; then
    bad "fw_apply_ports sabotaged global 443/tcp during all:4443 -> IP2:443 migration" "no delete 443/tcp" "$(cat "$SYS_CALLS")"
else
    ok "fw_apply_ports never deletes global 443/tcp during all:4443 -> IP2:443 migration"
fi

# 3) Migrating all:443 -> 203.0.113.20:443 with a neighbour present protects global 443/tcp.
mkdir -p "${TEST_DIR}/fw_govless"
printf '{"mode":"pro"}\n' > "${TEST_DIR}/fw_govless/config.json"
: > "${TEST_DIR}/fw_xui"
config_set doh_port "443"
config_set doh_port_prev "443"
config_set bind_ip "203.0.113.20"
config_set bind_ip_prev "all"
: > "$SYS_CALLS"
GOVLESS_DIR="${TEST_DIR}/fw_govless" GOVLESS_XUI_BIN="${TEST_DIR}/fw_xui" \
    GOTELEGRAM_DIR="${TEST_DIR}/fw_absent" GOTELEGRAM_TELEMT_BIN="${TEST_DIR}/fw_absent" \
    GOAMNEZIA_DIR="${TEST_DIR}/fw_absent" GOKASKAD_BIN="${TEST_DIR}/fw_absent" \
    GOKASKAD_ETC_DIR="${TEST_DIR}/fw_absent" GODNS_WARP_MANAGER_CONF="${TEST_DIR}/fw_absent" \
    GODNS_SYSTEMD_DIR="${TEST_DIR}/fw_absent" GOCDN_DIR="${TEST_DIR}/fw_absent" \
    GOCDN_HOME_DIR="${TEST_DIR}/fw_absent" GODNS_NGINX_CONF_D="${TEST_DIR}/fw_absent" \
    GODNS_UFW_CONF="$UFW_FAKE" godns_fw_apply_ports
if grep -q '^ufw delete allow 443/tcp$' "$SYS_CALLS"; then
    bad "fw_apply_ports deleted neighbour global 443/tcp on all:443 -> IP2:443" "protected" "$(cat "$SYS_CALLS")"
else
    ok "fw_apply_ports preserves global 443/tcp when neighbour (goVLESS/goTelegram) is installed"
fi
eval "$_real_port_owner_on_ip"
unset _real_port_owner_on_ip
rm -f "$GODNS_CONFIG"

# SERIOUS-2 regression: filters_ensure_init followed by godns_stats_install keeps
# /var/lib/godns at 0751 (and writes 0751 to tmpfiles.d) so _dnsdist retains traversal.
_s2_dir="${TEST_DIR}/s2_var_lib_godns"
(
    export GODNS_STATS_DIR="$_s2_dir"
    export GODNS_STATS_FILE="${_s2_dir}/stats.tsv"
    export GODNS_USER_STATS_FILE="${_s2_dir}/user_stats.tsv"
    export GODNS_FILTERS_VAR="${_s2_dir}/filters"
    export GODNS_FILTERS_ETC="${TEST_DIR}/s2_etc_filters"
    export GODNS_FILTERS_SOURCES="${GODNS_FILTERS_ETC}/sources.json"
    export GODNS_FILTERS_LISTS_DIR="${GODNS_FILTERS_ETC}/lists"
    export GODNS_FILTERS_CUSTOM="${GODNS_FILTERS_ETC}/custom.rules"
    export GODNS_STATS_TMPFILES="${TEST_DIR}/s2_tmpfiles.conf"
    export GODNS_STATS_UNIT_DIR="${TEST_DIR}/s2_units"
    mkdir -p "$GODNS_STATS_UNIT_DIR"
    systemd-tmpfiles() { printf 'systemd-tmpfiles %s\n' "$*" >> "$SYS_CALLS"; return 0; }
    . "${SCRIPT_DIR}/lib/filters.sh"
    . "${SCRIPT_DIR}/lib/stats.sh"
    filters_ensure_init >/dev/null 2>&1
    godns_stats_install >/dev/null 2>&1
)
eq "stats_install after filters_ensure_init keeps GODNS_STATS_DIR 0751" "751" "$(file_mode "$_s2_dir")"
grep -q "0751 root root" "${TEST_DIR}/s2_tmpfiles.conf" \
    && ok "godns-stats tmpfiles.d writes 0751 root root" \
    || bad "godns-stats tmpfiles.d mode" "0751 root root" "$(cat "${TEST_DIR}/s2_tmpfiles.conf" 2>/dev/null)"

# ═══════════════════════════════════════════════════════════════════════
section "lib/ipmap.py & port_in_use_on_ip — multi-IP, wildcard, and neighbours"
# ═══════════════════════════════════════════════════════════════════════
IPM_ROOT="${TEST_DIR}/ipm_root"
mkdir -p \
    "${IPM_ROOT}/opt/govless" \
    "${IPM_ROOT}/etc/x-ui" \
    "${IPM_ROOT}/opt/gotelegram" \
    "${IPM_ROOT}/etc/telemt" \
    "${IPM_ROOT}/opt/goamnezia" \
    "${IPM_ROOT}/opt/gowarp" \
    "${IPM_ROOT}/opt/gokaskad" \
    "${IPM_ROOT}/opt/gocdn"

printf '{"domain":"vless.example.com","mode":"pro","mask_domain":"google.com"}\n' \
    > "${IPM_ROOT}/opt/govless/config.json"
python3 - "${IPM_ROOT}/etc/x-ui/x-ui.db" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY, key TEXT, value TEXT)")
con.execute("INSERT INTO settings (key, value) VALUES ('webPort', '2053'), ('subPort', '2096')")
con.commit()
con.close()
PY
printf '{"domain":"","mode":"pro","mask_host":"microsoft.com"}\n' \
    > "${IPM_ROOT}/opt/gotelegram/config.json"
printf '[censorship]\ntls_domain = "tg.example.com"\ntls_emulation = false\n[server]\nport = 7443\n' \
    > "${IPM_ROOT}/etc/telemt/config.toml"
printf '{"domain":"awg.example.com","port":51820}\n' \
    > "${IPM_ROOT}/opt/goamnezia/config.json"
printf '{"mode":"socks"}\n' > "${IPM_ROOT}/opt/gowarp/config.json"
printf '{"domain":"kaskad.example.com"}\n' > "${IPM_ROOT}/opt/gokaskad/config.json"
printf '{"domain":"cdn.example.com"}\n' > "${IPM_ROOT}/opt/gocdn/config.json"

IPM_ADDR=$(printf '%s\n' \
    '2: eth0    inet 203.0.113.10/24 brd 203.0.113.255 scope global eth0\       valid_lft forever' \
    '2: eth0    inet 203.0.113.20/32 scope global eth0\       valid_lft forever' \
    '2: eth0    inet6 2001:db8::20/64 scope global \       valid_lft forever' \
    '5: awg0    inet 10.8.1.1/24 scope global awg0\       valid_lft forever')
IPM_ROUTE='1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10 uid 0'

# Case A: goVLESS bound specifically to IP1 (203.0.113.10:443), IP2 (203.0.113.20) free.
IPM_SS_DEDICATED=$(printf '%s\n' \
    'tcp   LISTEN 0 4096 203.0.113.10:443 0.0.0.0:* users:(("xray",pid=1010,fd=7))' \
    'tcp   LISTEN 0 511  203.0.113.10:80  0.0.0.0:* users:(("nginx",pid=1011,fd=6))' \
    'tcp   LISTEN 0 4096 0.0.0.0:2053     0.0.0.0:* users:(("x-ui",pid=1012,fd=8))' \
    'tcp   LISTEN 0 4096 203.0.113.10:7443 0.0.0.0:* users:(("telemt",pid=1020,fd=5))' \
    'udp   UNCONN 0 0    203.0.113.10:51820 0.0.0.0:* users:(("amneziawg-go",pid=1030,fd=4))' \
    'tcp   LISTEN 0 128  127.0.0.1:40000  0.0.0.0:* users:(("wireproxy",pid=1040,fd=3))' \
    'tcp   LISTEN 0 128  127.0.0.1:9090   0.0.0.0:* users:(("gocdn-agent",pid=1050,fd=4))' \
    'udp   UNCONN 0 0    127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=512,fd=13))')

_map_a=$(
    GODNS_IPMAP_ROOT="$IPM_ROOT" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/opt/govless/config.json" \
    XUI_DB_PATH="${IPM_ROOT}/etc/x-ui/x-ui.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/opt/gotelegram/config.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/etc/telemt/config.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/opt/goamnezia/config.json" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE" \
    GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" \
    GODNS_IPMAP_UNITS_OUT="x-ui.service gokaskad.service" \
    godns_ip_map_json
)

printf '%s\n' "$_map_a" > "${TEST_DIR}/map_a.json"
_ipm_q() {
    python3 - "${TEST_DIR}/map_a.json" "$1" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], "r", encoding="utf-8"))
expr = sys.argv[2]
ips = {x["ip"]: x for x in d["ips"]}
comps = {c["id"]: c for c in d["components"]}
print(eval(expr, {"d": d, "ips": ips, "comps": comps}))
PY
}

eq "ipmap: discovers 3 host IPs (excludes awg0 tunnel)" "3" "$(_ipm_q 'len(d["ips"])')"
eq "ipmap: IP1 is_primary=True"        "True"    "$(_ipm_q 'ips["203.0.113.10"]["is_primary"]')"
eq "ipmap: IP1 verdict_443=ip_busy"    "ip_busy" "$(_ipm_q 'ips["203.0.113.10"]["verdict_443"]')"
eq "ipmap: IP1 rec_doh_port=4443"      "4443"    "$(_ipm_q 'ips["203.0.113.10"]["recommended_doh_port"]')"
eq "ipmap: IP1 :443 attributed to goVLESS" "govless" "$(_ipm_q 'ips["203.0.113.10"]["ports"]["443"]["component_id"]')"
eq "ipmap: IP2 is_primary=False"       "False"   "$(_ipm_q 'ips["203.0.113.20"]["is_primary"]')"
eq "ipmap: IP2 verdict_443=free"       "free"    "$(_ipm_q 'ips["203.0.113.20"]["verdict_443"]')"
eq "ipmap: IP2 rec_doh_port=443"       "443"     "$(_ipm_q 'ips["203.0.113.20"]["recommended_doh_port"]')"
eq "ipmap: IPv6 verdict_443=free"      "free"    "$(_ipm_q 'ips["2001:db8::20"]["verdict_443"]')"
eq "ipmap: all_interfaces verdict=ip_busy" "ip_busy" "$(_ipm_q 'd["all_interfaces"]["verdict_443"]')"
eq "ipmap: detects goVLESS domain"     "vless.example.com" "$(_ipm_q 'comps["govless"]["domain"]')"
eq "ipmap: reads x-ui.db webPort 2053" "True"    "$(_ipm_q '2053 in comps["govless"]["reserved_ports"]')"
eq "ipmap: detects goTelegram domain (ignores mask_host)" "tg.example.com" "$(_ipm_q 'comps["gotelegram"]["domain"]')"
eq "ipmap: detects goAmnezia pro"      "awg.example.com" "$(_ipm_q 'comps["goamnezia"]["domain"]')"
eq "ipmap: detects goWARP active"      "True"    "$(_ipm_q 'comps["gowarp"]["active"]')"
eq "ipmap: detects goKaskad active"    "True"    "$(_ipm_q 'comps["gokaskad"]["active"]')"
eq "ipmap: detects gocdn active"       "True"    "$(_ipm_q 'comps["gocdn"]["active"]')"
eq "ipmap: loopback-only systemd-resolved excluded from neighbour components" "True" "$(_ipm_q '"systemd-resolved" not in comps')"
eq "ipmap: loopback-only systemd-resolved omitted from wildcard :53 conflict pill" "free" "$(_ipm_q 'd["all_interfaces"]["ports"]["53"]["state"]')"
if [ ! -e "${IPM_ROOT}/etc/x-ui/x-ui.db-wal" ] && [ ! -e "${IPM_ROOT}/etc/x-ui/x-ui.db-shm" ]; then
    ok "ipmap: read-only SQLite created no -wal/-shm in /etc/x-ui"
else
    bad "ipmap: read-only SQLite created -wal/-shm" "absent" "present"
fi

# TSV output check: non-empty cells so bash IFS=$'\t' read never shifts columns.
_tsv_a=$(
    GODNS_IPMAP_ROOT="$IPM_ROOT" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/opt/govless/config.json" \
    XUI_DB_PATH="${IPM_ROOT}/etc/x-ui/x-ui.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/opt/gotelegram/config.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/etc/telemt/config.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/opt/goamnezia/config.json" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE" \
    GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" \
    godns_ip_map_tsv
)
eq "ipmap tsv: IP2 row has 9 non-empty fields and verdict free" \
   "203.0.113.20|4|no|free|-|-|-|443" \
   "$(printf '%s\n' "$_tsv_a" | awk -F'\t' '$1=="I" && $2=="203.0.113.20" {print $2"|"$3"|"$4"|"$5"|"$6"|"$7"|"$8"|"$9}')"

# Case B: Wildcard 0.0.0.0:443 blocks IP2 (203.0.113.20) with wildcard_busy!
IPM_SS_WILDCARD=$(printf '%s\n' \
    'tcp   LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("xray",pid=1010,fd=7))')
_map_w=$(
    GODNS_IPMAP_ROOT="$IPM_ROOT" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/opt/govless/config.json" \
    XUI_DB_PATH="${IPM_ROOT}/absent.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/absent.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE" \
    GODNS_IPMAP_SS_OUT="$IPM_SS_WILDCARD" \
    godns_ip_map_json
)
eq "ipmap: wildcard 0.0.0.0:443 → IP2 verdict_443=wildcard_busy" "wildcard_busy" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["verdict_443"])' <<< "$_map_w")"
eq "ipmap: wildcard 0.0.0.0:443 → IP2 rec_doh_port=4443" "4443" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["recommended_doh_port"])' <<< "$_map_w")"
eq "ipmap: wildcard 0.0.0.0:443 leaves IPv6 free" "free" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["2001:db8::20"]["verdict_443"])' <<< "$_map_w")"

# Case C: Dual-stack [::]:443 blocks BOTH IPv4 and IPv6; our own dnsdist marks verdict_443=ours.
IPM_SS_V6WILD='tcp LISTEN 0 4096 [::]:443 [::]:* users:(("caddy",pid=2200,fd=7))'
_map_v6w=$(
    GODNS_IPMAP_ROOT="${TEST_DIR}/empty_root" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    XUI_DB_PATH="${IPM_ROOT}/absent.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/absent.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE" \
    GODNS_IPMAP_SS_OUT="$IPM_SS_V6WILD" \
    godns_ip_map_json
)
eq "ipmap: [::]:443 → IP2 IPv4 verdict_443=wildcard_busy" "wildcard_busy" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["verdict_443"])' <<< "$_map_v6w")"
eq "ipmap: [::]:443 → IPv6 verdict_443=wildcard_busy" "wildcard_busy" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["2001:db8::20"]["verdict_443"])' <<< "$_map_v6w")"

# MINOR-3 regression: When an AF_INET listener (e.g. nginx 203.0.113.10:443) coexists
# with [::]:443 on the same (proto, port), [::]:443 has IPV6_V6ONLY=1 on Linux and does
# NOT block unbound secondary IPv4 203.0.113.20:443 (while IPv6 remains wildcard_busy).
IPM_SS_V6ONLY=$(printf '%s\n' \
    'tcp LISTEN 0 511 203.0.113.10:443 0.0.0.0:* users:(("nginx",pid=3100,fd=6))' \
    'tcp LISTEN 0 511 [::]:443         [::]:*    users:(("nginx",pid=3100,fd=7))')
_map_v6only=$(
    GODNS_IPMAP_ROOT="${TEST_DIR}/empty_root" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    XUI_DB_PATH="${IPM_ROOT}/absent.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/absent.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE" \
    GODNS_IPMAP_SS_OUT="$IPM_SS_V6ONLY" \
    godns_ip_map_json
)
eq "ipmap IPV6_V6ONLY=1: IP1 203.0.113.10 verdict_443=ip_busy" "ip_busy" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.10"]["verdict_443"])' <<< "$_map_v6only")"
eq "ipmap IPV6_V6ONLY=1: secondary IPv4 203.0.113.20 verdict_443=free" "free" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["verdict_443"])' <<< "$_map_v6only")"
eq "ipmap IPV6_V6ONLY=1: secondary IPv4 203.0.113.20 rec_doh_port=443" "443" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["recommended_doh_port"])' <<< "$_map_v6only")"
eq "ipmap IPV6_V6ONLY=1: IPv6 2001:db8::20 still verdict_443=wildcard_busy" "wildcard_busy" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["2001:db8::20"]["verdict_443"])' <<< "$_map_v6only")"
rc "check-port IPV6_V6ONLY=1: 203.0.113.20:443 is free (rc 1)" 1 \
   env GODNS_IPMAP_SS_OUT="$IPM_SS_V6ONLY" python3 "$GODNS_IPMAP_PY" check-port 443 203.0.113.20
rc "check-port IPV6_V6ONLY=1: 2001:db8::20:443 is busy (rc 0)" 0 \
   env GODNS_IPMAP_SS_OUT="$IPM_SS_V6ONLY" python3 "$GODNS_IPMAP_PY" check-port 443 2001:db8::20

IPM_SS_OURS='tcp LISTEN 0 4096 203.0.113.20:443 0.0.0.0:* users:(("dnsdist",pid=5555,fd=9))'
_map_ours=$(
    GODNS_IPMAP_ROOT="${TEST_DIR}/empty_root" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    XUI_DB_PATH="${IPM_ROOT}/absent.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/absent.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE" \
    GODNS_IPMAP_SS_OUT="$IPM_SS_OURS" \
    godns_ip_map_json
)
eq "ipmap: our dnsdist on IP2:443 → verdict_443=ours" "ours" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["verdict_443"])' <<< "$_map_ours")"
eq "ipmap: our dnsdist on IP2:443 → rec_doh_port=443" "443" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["recommended_doh_port"])' <<< "$_map_ours")"

# check-port --ignore-pid & port_in_use_on_ip / port_owner_on_ip / first_free_port_on_ip
rc "check-port without --ignore-pid sees dnsdist as busy (rc 0)" 0 \
   env GODNS_IPMAP_SS_OUT="$IPM_SS_OURS" python3 "$GODNS_IPMAP_PY" check-port 443 203.0.113.20
rc "check-port with --ignore-pid 5555 treats our PID as free (rc 1)" 1 \
   env GODNS_IPMAP_SS_OUT="$IPM_SS_OURS" python3 "$GODNS_IPMAP_PY" check-port 443 203.0.113.20 --ignore-pid 5555

rc "port_in_use_on_ip: 443 busy on IP1" 0 \
   env GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" bash -c ". '${SCRIPT_DIR}/lib/common.sh'; port_in_use_on_ip 443 203.0.113.10"
rc "port_in_use_on_ip: 443 free on IP2" 1 \
   env GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" bash -c ". '${SCRIPT_DIR}/lib/common.sh'; port_in_use_on_ip 443 203.0.113.20"
rc "port_in_use_on_ip: 443 busy on IP2 under wildcard 0.0.0.0:443" 0 \
   env GODNS_IPMAP_SS_OUT="$IPM_SS_WILDCARD" bash -c ". '${SCRIPT_DIR}/lib/common.sh'; port_in_use_on_ip 443 203.0.113.20"

eq "port_owner_on_ip: reports xray (pid=1010) on IP1:443" "xray (pid=1010)" \
   "$(GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" port_owner_on_ip 443 203.0.113.10)"
eq "port_owner_on_ip: empty on free IP2:443" "" \
   "$(GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" port_owner_on_ip 443 203.0.113.20)"
eq "first_free_port_on_ip: picks 443 on IP2" "443" \
   "$(GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" first_free_port_on_ip 203.0.113.20 443 4443)"
eq "first_free_port_on_ip: skips 443 and picks 4443 on IP1" "4443" \
   "$(GODNS_IPMAP_SS_OUT="$IPM_SS_DEDICATED" first_free_port_on_ip 203.0.113.10 443 4443)"

# Default port_in_use honours configured bind_ip!
config_set bind_ip "203.0.113.20"
rc "port_in_use defaults to configured bind_ip (free on IP2)" 1 \
   bash -c "export GODNS_CONFIG='${GODNS_CONFIG}' GODNS_IPMAP_SS_OUT=\"\$1\"; . '${SCRIPT_DIR}/lib/common.sh'; port_in_use 443" _ "$IPM_SS_DEDICATED"
config_set bind_ip "203.0.113.10"
rc "port_in_use defaults to configured bind_ip (busy on IP1)" 0 \
   bash -c "export GODNS_CONFIG='${GODNS_CONFIG}' GODNS_IPMAP_SS_OUT=\"\$1\"; . '${SCRIPT_DIR}/lib/common.sh'; port_in_use 443" _ "$IPM_SS_DEDICATED"
config_set bind_ip ""

# ═══════════════════════════════════════════════════════════════════════
section "st_apple_profile_write — admin, per-user (/dns/<token>), and DoT ServerAddresses"
# ═══════════════════════════════════════════════════════════════════════
config_set domain "dns.example.com"
config_set doh_port "443"
config_set doh_path "adminSecret12"
config_set dot_enabled "no"
config_set bind_ip "203.0.113.20"
config_set bind_ip6 "2001:db8::20"

_mc_admin=$(st_apple_profile_write)
eq "admin mobileconfig path printed" "${GODNS_DIR}/godns-doh.mobileconfig" "$_mc_admin"
eq "admin mobileconfig mode is 0600" "600" "$(file_mode "$_mc_admin")"

_mc_user_path="${TEST_DIR}/u1.mobileconfig"
_mc_user=$(st_apple_profile_write "$_mc_user_path" "dns/userTok987654" "iPhone Vitaliy")
eq "per-user mobileconfig custom path printed" "$_mc_user_path" "$_mc_user"
eq "per-user mobileconfig mode is 0600" "600" "$(file_mode "$_mc_user")"

_mc_check=$(python3 - "$_mc_admin" "$_mc_user" <<'PY'
import plistlib, sys
adm = plistlib.load(open(sys.argv[1], "rb"))
usr = plistlib.load(open(sys.argv[2], "rb"))
adns = adm["PayloadContent"][0]["DNSSettings"]
udns = usr["PayloadContent"][0]["DNSSettings"]
checks = [
    adns.get("DNSProtocol") == "HTTPS",
    adns.get("ServerURL") == "https://dns.example.com/adminSecret12",
    adns.get("ServerAddresses") == ["203.0.113.20", "2001:db8::20"],
    udns.get("DNSProtocol") == "HTTPS",
    udns.get("ServerURL") == "https://dns.example.com/dns/userTok987654",
    udns.get("ServerAddresses") == ["203.0.113.20", "2001:db8::20"],
    "iPhone Vitaliy" in usr["PayloadDisplayName"],
    adm["PayloadUUID"] != usr["PayloadUUID"],
    adm["PayloadIdentifier"] != usr["PayloadIdentifier"],
]
print("OK" if all(checks) else f"BAD:{checks}:{adns}:{udns}")
PY
)
eq "HTTPS profiles: clean URLs, user label, distinct UUIDs, pinned ServerAddresses" "OK" "$_mc_check"

# Re-running per-user profile yields identical deterministic UUID.
_uuid1=$(python3 -c "import plistlib,sys; print(plistlib.load(open(sys.argv[1],'rb'))['PayloadUUID'])" "$_mc_user")
st_apple_profile_write "$_mc_user_path" "dns/userTok987654" "iPhone Vitaliy" >/dev/null
_uuid2=$(python3 -c "import plistlib,sys; print(plistlib.load(open(sys.argv[1],'rb'))['PayloadUUID'])" "$_mc_user")
eq "per-user mobileconfig UUIDv5 is deterministic" "$_uuid1" "$_uuid2"

# DoT fallback (doh_port=4443, dot_enabled=yes, dot_port=853) includes ServerAddresses!
config_set doh_port "4443"
config_set dot_enabled "yes"
config_set dot_port "853"
_mc_dot_path="${TEST_DIR}/dot.mobileconfig"
_mc_dot=$(st_apple_profile_write "$_mc_dot_path")
_dot_check=$(python3 - "$_mc_dot" <<'PY'
import plistlib, sys
p = plistlib.load(open(sys.argv[1], "rb"))
dns = p["PayloadContent"][0]["DNSSettings"]
ok = (
    dns.get("DNSProtocol") == "TLS"
    and dns.get("ServerName") == "dns.example.com"
    and dns.get("ServerAddresses") == ["203.0.113.20", "2001:db8::20"]
)
print("OK" if ok else f"BAD:{dns}")
PY
)
eq "DoT mobileconfig includes bind_ip & bind_ip6 in ServerAddresses" "OK" "$_dot_check"

config_set dot_enabled "no"
rc "neither DoH :443 nor DoT :853 → rc 2 (impossible)" 2 st_apple_profile_write "${TEST_DIR}/imp.mobileconfig"

# DoT fallback when bind_ip="" still populates ServerAddresses from ST_PUBIP!
config_set bind_ip ""
config_set bind_ip6 ""
config_set doh_port "4443"
config_set dot_enabled "yes"
config_set dot_port "853"
# selftest_load_ctx RECOMPUTES ST_PUBIP from godns_public_ip, so a bare
# assignment here is overwritten by the host's real address (curl/ip scan) —
# the check then compared against the dev machine's public IP. Stub the
# detector inside the subshell: hermetic, offline, and it still proves the
# ST_PUBIP → ServerAddresses fallback.
_mc_dot_wild=$(godns_public_ip() { printf '203.0.113.10'; }
               GODNS_OFFLINE_TESTS=1 st_apple_profile_write "${TEST_DIR}/dot_wild.mobileconfig")
eq "DoT mobileconfig with empty bind_ip populates ServerAddresses from ST_PUBIP" \
   "['203.0.113.10']" \
   "$(python3 -c 'import plistlib,sys; print(plistlib.load(open(sys.argv[1],"rb"))["PayloadContent"][0]["DNSSettings"].get("ServerAddresses"))' "$_mc_dot_wild")"
config_set dot_enabled "no"

# ═══════════════════════════════════════════════════════════════════════
section "Phase 2 Core Regressions: UFW teardown, dual-family port_in_use, WARP/tunnel & DNAT ipmap, selftest multi-IP"
# ═══════════════════════════════════════════════════════════════════════

# 1) godns_fw_remove_all preserves neighbour global :443 while closing IP-scoped IP2:443 & IP2:853
rm -f "$GODNS_CONFIG"
config_set doh_port "443"
config_set dot_port "853"
config_set dot_enabled "yes"
config_set bind_ip "203.0.113.20"
config_set bind_ip6 ""
: > "$SYS_CALLS"
SS_DUAL_NB=$(printf '%s\n' \
    'tcp LISTEN 0 4096 203.0.113.10:443 0.0.0.0:* users:(("xray",pid=1010,fd=7))' \
    'tcp LISTEN 0 4096 203.0.113.20:443 0.0.0.0:* users:(("dnsdist",pid=5555,fd=9))')
GODNS_MAIN_PID=5555 GODNS_IPMAP_SS_OUT="$SS_DUAL_NB" GODNS_UFW_CONF="$UFW_FAKE" godns_fw_remove_all
grep -q '^ufw delete allow to 203.0.113.20 port 443 proto tcp$' "$SYS_CALLS" \
    && grep -q '^ufw delete allow to 203.0.113.20 port 853 proto tcp$' "$SYS_CALLS" \
    && ok "godns_fw_remove_all deletes IP-scoped 203.0.113.20:443 & :853 rules" \
    || bad "godns_fw_remove_all IP-scoped delete" "delete to 203.0.113.20:443/853" "$(cat "$SYS_CALLS")"
if grep -qE '^ufw delete allow (443|853)/tcp$' "$SYS_CALLS"; then
    bad "godns_fw_remove_all deleted global 443/tcp or 853/tcp!" "preserved" "$(cat "$SYS_CALLS")"
else
    ok "godns_fw_remove_all preserves neighbour global 443/tcp & 853/tcp"
fi

# Even without any go* directory, a foreign listener (e.g. standalone caddy on IP1:443)
# protects global 443/tcp during godns_fw_apply_ports & godns_fw_remove_all!
rm -f "$GODNS_CONFIG"
config_set doh_port "443"
config_set doh_port_prev "443"
config_set dot_port "853"
config_set dot_enabled "no"
config_set bind_ip "203.0.113.20"
config_set bind_ip_prev "all"
: > "$SYS_CALLS"
SS_FOREIGN_AND_OURS=$(printf '%s\n' \
    'tcp LISTEN 0 4096 203.0.113.20:443 0.0.0.0:* users:(("dnsdist",pid=5555,fd=9))' \
    'tcp LISTEN 0 4096 203.0.113.10:443 0.0.0.0:* users:(("caddy",pid=7777,fd=7))')
GOVLESS_DIR="${TEST_DIR}/none1" GOTELEGRAM_DIR="${TEST_DIR}/none2" GOAMNEZIA_DIR="${TEST_DIR}/none3" \
GOKASKAD_DIR="${TEST_DIR}/none4" GOKASKAD_V2_DIR="${TEST_DIR}/none5" GOKASKAD_ETC_DIR="${TEST_DIR}/none6" \
GOKASKAD_BIN="${TEST_DIR}/none7" GOCDN_DIR="${TEST_DIR}/none8" GOCDN_HOME_DIR="${TEST_DIR}/none9" \
GODNS_MAIN_PID=5555 GODNS_IPMAP_SS_OUT="$SS_FOREIGN_AND_OURS" GODNS_UFW_CONF="$UFW_FAKE" godns_fw_apply_ports
if grep -q '^ufw delete allow 443/tcp$' "$SYS_CALLS"; then
    bad "fw_apply_ports deleted global 443/tcp despite foreign caddy on IP1:443" "protected" "$(cat "$SYS_CALLS")"
else
    ok "fw_apply_ports protects global 443/tcp for any foreign listener (even non-go*)"
fi
eq "check-port sorts foreign caddy ahead of dnsdist without --ignore-pid" \
   "caddy (pid=7777)" \
   "$(GODNS_IPMAP_SS_OUT="$SS_FOREIGN_AND_OURS" port_owner_on_ip 443 "")"

# 2) Dual-family port_in_use / port_owner catches [IP6]:443 busy when IP2:443 is free!
config_set bind_ip "203.0.113.20"
config_set bind_ip6 "2001:db8::20"
SS_V6_BUSY_ONLY='tcp LISTEN 0 4096 [2001:db8::20]:443 [::]:* users:(("nginx",pid=8811,fd=6))'
rc "dual-family port_in_use catches [2001:db8::20]:443 busy when 203.0.113.20:443 is free" 0 \
   bash -c "export GODNS_CONFIG='${GODNS_CONFIG}' GODNS_IPMAP_SS_OUT=\"\$1\"; . '${SCRIPT_DIR}/lib/common.sh'; port_in_use 443" _ "$SS_V6_BUSY_ONLY"
eq "dual-family port_owner reports nginx on [2001:db8::20]:443" "nginx (pid=8811)" \
   "$(GODNS_IPMAP_SS_OUT="$SS_V6_BUSY_ONLY" port_owner 443)"
config_set bind_ip6 "none"
rc "port_in_use ignores [2001:db8::20]:443 when bind_ip6=none" 1 \
   bash -c "export GODNS_CONFIG='${GODNS_CONFIG}' GODNS_IPMAP_SS_OUT=\"\$1\"; . '${SCRIPT_DIR}/lib/common.sh'; port_in_use 443" _ "$SS_V6_BUSY_ONLY"
config_set bind_ip ""
config_set bind_ip6 ""

# 3) Virtual/tunnel interfaces (CloudflareWARP, gtwarp, kawg0, kgw0, podman0, lxcbr0),
#    tentative/temporary/ULA IPv6 filtering, public-first ranking, & godns_public_ip skipping WARP
IPM_ADDR_TUN=$(printf '%s\n' \
    '2: eth0    inet 10.10.10.5/24 brd 10.10.10.255 scope global eth0' \
    '2: eth0    inet 203.0.113.20/24 brd 203.0.113.255 scope global secondary eth0' \
    '2: eth0    inet6 fd12:3456:789a::1/64 scope global' \
    '2: eth0    inet6 2001:db8::99/64 scope global temporary dynamic' \
    '2: eth0    inet6 2001:db8::88/64 scope global tentative' \
    '2: eth0    inet6 2001:db8::20/64 scope global' \
    '3: CloudflareWARP inet 172.16.0.2/32 scope global CloudflareWARP' \
    '4: gtwarp  inet 172.16.0.3/32 scope global gtwarp' \
    '5: kawg0   inet 10.77.2.1/24 scope global kawg0' \
    '6: kgw0    inet 10.77.0.1/24 scope global kgw0' \
    '7: podman0 inet 10.88.0.1/16 scope global podman0' \
    '8: lxcbr0  inet 10.0.3.1/24 scope global lxcbr0')
IPM_ROUTE_WARP='1.1.1.1 dev CloudflareWARP src 172.16.0.2 uid 0'

_tun_map=$(
    GODNS_IPMAP_ROOT="${TEST_DIR}/empty_root" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    XUI_DB_PATH="${IPM_ROOT}/absent.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/absent.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR_TUN" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE_WARP" \
    GODNS_IPMAP_SS_OUT="" \
    godns_ip_map_json
)
_tun_summary=$(python3 -c '
import json, sys
d = json.load(sys.stdin)
ips = [(x["ip"], x["is_public"], x["is_primary"]) for x in d["ips"]]
print(ips)
' <<< "$_tun_map")
eq "ipmap filters WARP/kawg/kgw/podman/lxcbr + ULA/temp/tentative IPv6 & ranks public IPv4 first" \
   "[('203.0.113.20', True, True), ('10.10.10.5', False, False), ('2001:db8::20', True, False)]" \
   "$_tun_summary"

eq "godns_public_ip skips CloudflareWARP 172.16.0.2 route and picks eth0 public IP" \
   "203.0.113.20" \
   "$(GODNS_OFFLINE_TESTS=1 GODNS_IPMAP_ADDR_OUT="$IPM_ADDR_TUN" GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE_WARP" godns_public_ip)"

# 4) Docker & goKaskad DNAT detection + _v6_wildcard_is_v6only on IP1:80 + [::]:80 + nginx merge
KASKAD_ST="${TEST_DIR}/kaskad_state.json"
cat > "$KASKAD_ST" <<'JSON'
{"site":{"domain":"kaskad.example.com","mode":"pro"},"forwards":[{"port":8453,"proto":"tcp"}]}
JSON
DOCKER_FX=$'amnezia-awg2\t0.0.0.0:32810->32810/udp\nmtproto-proxy\t203.0.113.10:443->443/tcp'
SS_NGX_MERGE=$(printf '%s\n' \
    'tcp LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=4100,fd=6))' \
    'tcp LISTEN 0 511 [::]:80         [::]:*    users:(("nginx",pid=4100,fd=7))')
_dnat_map=$(
    GODNS_IPMAP_ROOT="$IPM_ROOT" \
    GOVLESS_CONFIG_PATH="${IPM_ROOT}/opt/govless/config.json" \
    XUI_DB_PATH="${IPM_ROOT}/absent.db" \
    GOTELEGRAM_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    TELEMT_CONFIG_PATH="${IPM_ROOT}/absent.toml" \
    GOAMNEZIA_CONFIG_PATH="${IPM_ROOT}/absent.json" \
    GOKASKAD_STATE_PATH="$KASKAD_ST" \
    GODNS_IPMAP_DOCKER_OUT="$DOCKER_FX" \
    GODNS_IPMAP_ADDR_OUT="$IPM_ADDR" \
    GODNS_IPMAP_ROUTE_OUT="$IPM_ROUTE" \
    GODNS_IPMAP_SS_OUT="$SS_NGX_MERGE" \
    godns_ip_map_json
)
eq "Docker mtproto-proxy marks IP1:443 busy and attributes to gotelegram" "ip_busy|gotelegram" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; p=ips["203.0.113.10"]["ports"]["443"]; print(p["state"]+"|"+p["component_id"])' <<< "$_dnat_map")"
eq "_v6_wildcard_is_v6only on IP1:80 + [::]:80 leaves IP2:80 free" "free" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); ips={x["ip"]:x for x in d["ips"]}; print(ips["203.0.113.20"]["ports"]["80"]["state"])' <<< "$_dnat_map")"
eq "Kaskad DNAT forward on 8453 causes rec_doh_port to skip 4443? (IP1 443 busy -> 4443 free; 8453 busy in check-port)" \
   "kaskad-dnat" \
   "$(GOKASKAD_STATE_PATH="$KASKAD_ST" GODNS_IPMAP_SS_OUT="" port_owner_on_ip 8453 203.0.113.20)"
eq "product-attributed nginx :80 merged into go* card (no duplicate generic nginx card)" "False" \
   "$(python3 -c 'import json,sys; d=json.load(sys.stdin); print(any(c["id"]=="nginx" for c in d["components"]))' <<< "$_dnat_map")"

# 5) selftest st_chk_firewall_local (rejects 443/udp & IP1-only rule when bind_ip=IP2) & st_chk_not_loopback
config_set bind_ip "203.0.113.20"
config_set bind_ip6 ""
ST_DOH_PORT=443; ST_DOT_PORT=853; GODNS_DOT_ENABLED=no
UFW_BAD_UDP=$(printf '%s\n' \
    'Status: active' \
    'To                         Action      From' \
    '--                         ------      ----' \
    '443/udp                    ALLOW       Anywhere' \
    '203.0.113.10 443/tcp       ALLOW       Anywhere')
UFW_GOOD_IP2=$(printf '%s\n' \
    'Status: active' \
    '203.0.113.20 443/tcp       ALLOW       Anywhere')
fails "st_chk_firewall_local rejects 443/udp and neighbour IP1:443/tcp when bind_ip=IP2" \
    _st_ufw_allows_port "$UFW_BAD_UDP" 443 "203.0.113.20" ""
if _st_ufw_allows_port "$UFW_GOOD_IP2" 443 "203.0.113.20" ""; then
    ok "st_chk_firewall_local accepts matching IP2:443/tcp rule"
else
    bad "st_chk_firewall_local rejected valid IP2:443/tcp rule" "rc 0" "rc 1"
fi
(
    st_have() { command -v "$1" >/dev/null 2>&1 || [ "$1" = "ss" ]; }
    st_skip() { return 0; }
    ss() { printf 'tcp LISTEN 0 4096 203.0.113.10:443 0.0.0.0:* users:(("xray",pid=1010,fd=7))\n'; }
    ST_NOTES=()
    _rc=0
    st_chk_not_loopback || _rc=$?
    [ "$_rc" -eq 1 ]
) && ok "st_chk_not_loopback fails (rc=1) when only foreign xray on IP1:443 is listening" \
  || bad "st_chk_not_loopback false-passed or errored on foreign xray IP1:443" "rc 1" "other"
unset GODNS_DOT_ENABLED
config_set bind_ip ""
config_set bind_ip6 ""

# 7) Wave 2: pad_label truncation, fmt_thousands, typed_confirm EOF, extended config fingerprint, logs 3-stream & <1% report
eq "fmt_thousands formats 267847" "267 847" "$(fmt_thousands 267847)"
eq "fmt_thousands keeps 999" "999" "$(fmt_thousands 999)"
(
    . "${SCRIPT_DIR}/lib/stats.sh"
    _sf="${TEST_DIR}/peak_fmt_stats.tsv"
    : > "$_sf"
    GODNS_STATS_FILE="$_sf"
    _stats_report() { printf 'w\t1m\t10\t10\tok\t0\t0\t0\nspark\t▁▂▃▄\t1271\n'; }
    _sl=$(godns_stats_line)
    printf '%s' "$_sl" | grep -qF '1 271'
) && ok "Wave 3: godns_stats_line formats sparkline peak with thousands separator (1 271)" \
  || bad "Wave 3: godns_stats_line did not format peak 1271 as 1 271" "contains 1 271" "missing"
eq "pad_label default width 14 pads Cyrillic" "14" "$(str_width "$(pad_label "Пользователи:")")"
eq "pad_label trunc cuts UTF-8 by chars" "8" "$(str_width "$(pad_label "оченьдлинноеимя" 8 trunc)")"
case "$(pad_label "оченьдлинноеимя" 8 trunc)" in
    *"…") ok "pad_label trunc appends ellipsis" ;;
    *)    bad "pad_label trunc appends ellipsis" "ends with …" "$(pad_label "оченьдлинноеимя" 8 trunc)" ;;
esac
if typed_confirm "DELETE" "Type" </dev/null 2>/dev/null; then
    bad "typed_confirm rejects EOF / Ctrl-D" "rc 1" "rc 0"
else
    ok "typed_confirm rejects EOF / Ctrl-D"
fi

_fp_base=$(godns_config_fingerprint)
config_set cache_size "50000" >/dev/null 2>&1
_fp_cs=$(godns_config_fingerprint)
if [ "$_fp_base" != "$_fp_cs" ]; then ok "godns_config_fingerprint tracks cache_size"; else bad "godns_config_fingerprint missed cache_size" "different" "same"; fi
config_set cache_ttl_max "7200" >/dev/null 2>&1
_fp_tm=$(godns_config_fingerprint)
if [ "$_fp_cs" != "$_fp_tm" ]; then ok "godns_config_fingerprint tracks cache_ttl_max"; else bad "godns_config_fingerprint missed cache_ttl_max" "different" "same"; fi
config_set console_addr "127.0.0.1:5198" >/dev/null 2>&1
_fp_ca=$(godns_config_fingerprint)
if [ "$_fp_tm" != "$_fp_ca" ]; then ok "godns_config_fingerprint tracks console_addr"; else bad "godns_config_fingerprint missed console_addr" "different" "same"; fi
config_set webserver "yes" >/dev/null 2>&1
_fp_ws=$(godns_config_fingerprint)
if [ "$_fp_ca" != "$_fp_ws" ]; then ok "godns_config_fingerprint tracks webserver"; else bad "godns_config_fingerprint missed webserver" "different" "same"; fi

# Default 3-stream log budget (dnsdist.log, godns.log, bot-audit.log) and sub-1% report formatting
(
    unset GODNS_LOG_STREAMS GODNS_LOG_CAP_MB GODNS_LOG_LIVE_MB GODNS_LOG_FILE_MB
    . "${SCRIPT_DIR}/lib/logs.sh"
    [ "$GODNS_LOG_STREAMS" = "3" ] || exit 1
    [ "$(godns_logs_file_mb)" = "25" ] || exit 2
    godns_logs_budget_ok || exit 3
    _sub_dir="${TEST_DIR}/sub1pct_logs"
    mkdir -p "$_sub_dir"
    dd if=/dev/zero of="${_sub_dir}/dnsdist.log" bs=1024 count=512 >/dev/null 2>&1
    _rep=$(GODNS_LOG_DIR="$_sub_dir" godns_logs_report 2>&1)
    printf '%s' "$_rep" | grep -qF '<1%' || exit 4
) && ok "lib/logs.sh defaults to 3 streams (25 MB, budget ok) and reports <1% instead of 0% for 512 KB" \
  || bad "lib/logs.sh 3-stream budget / <1% report check failed" "pass" "fail"

# 6) R2-01 & R2-03: _is_fixture_mode honors explicit GODNS_IPMAP_FIXTURE="" / "0", and all_interfaces exposes ports_v4 / ports_v6
_fix_chk=$(python3 - "${SCRIPT_DIR}/lib" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
import ipmap

os.environ["GODNS_IPMAP_SS_OUT"] = ""
os.environ["GODNS_IPMAP_ADDR_OUT"] = ""
os.environ["GODNS_IPMAP_FIXTURE"] = ""
live_empty = ipmap._is_fixture_mode()
os.environ["GODNS_IPMAP_FIXTURE"] = "0"
live_zero = ipmap._is_fixture_mode()
os.environ["GODNS_IPMAP_FIXTURE"] = "1"
fix_one = ipmap._is_fixture_mode()
del os.environ["GODNS_IPMAP_FIXTURE"]
auto_fix = ipmap._is_fixture_mode()
print("OK" if (not live_empty and not live_zero and fix_one and auto_fix) else f"BAD:{live_empty}:{live_zero}:{fix_one}:{auto_fix}")
PY
)
eq "R2-01: ipmap._is_fixture_mode honors GODNS_IPMAP_FIXTURE=''/'0' even when GODNS_IPMAP_SS_OUT is passed" "OK" "$_fix_chk"

_v4only_map=$(
    GODNS_IPMAP_ROOT="${TEST_DIR}/empty_root" \
    GODNS_IPMAP_ADDR_OUT="$(printf '2: eth0 inet 203.0.113.10/24 scope global eth0\n2: eth0 inet6 2001:db8::20/64 scope global\n')" \
    GODNS_IPMAP_SS_OUT="$(printf 'tcp LISTEN 0 511 [2001:db8::20]:443 [::]:* users:(("nginx",pid=777,fd=6))\n')" \
    godns_ip_map_json
)
eq "R2-03: all_interfaces.ports_v4 keeps :443 free when only [2001:db8::20]:443 is busy" "free|ip_busy" \
   "$(python3 -c 'import json,sys; a=json.load(sys.stdin)["all_interfaces"]; print(a["ports_v4"]["443"]["state"]+"|"+a["ports_v6"]["443"]["state"])' <<< "$_v4only_map")"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.0: godns_doh_url() IP-cert mode & IPv6 bracketing"
# ═══════════════════════════════════════════════════════════════════════
(
    export GODNS_CONFIG="${TEST_DIR}/doh_ip_config.json"
    printf '{}\n' > "$GODNS_CONFIG"
    config_set cert_mode "ip"
    config_set domain ""
    config_set cert_host "203.0.113.42"
    config_set doh_port "443"
    config_set doh_path "SecPath123"
    [ "$(godns_doh_url)" = "https://203.0.113.42/SecPath123" ] || exit 1
    [ "$(godns_doh_url "dns/uTok99")" = "https://203.0.113.42/dns/uTok99" ] || exit 2
    config_set doh_port "8443"
    [ "$(godns_doh_url)" = "https://203.0.113.42:8443/SecPath123" ] || exit 3
    config_set cert_host "2001:db8::42"
    config_set doh_port "443"
    [ "$(godns_doh_url)" = "https://[2001:db8::42]/SecPath123" ] || exit 4
    config_set doh_port "8443"
    [ "$(godns_doh_url)" = "https://[2001:db8::42]:8443/SecPath123" ] || exit 5
    config_set cert_host "[2001:db8::42]"
    config_set doh_port "443"
    [ "$(godns_doh_url)" = "https://[2001:db8::42]/SecPath123" ] || exit 6
    config_set cert_mode ""
    config_set cert_host "198.51.100.7"
    [ "$(godns_doh_url)" = "https://198.51.100.7/SecPath123" ] || exit 7
    fp0=$(godns_config_fingerprint)
    config_set cert_mode "ip"
    fp1=$(godns_config_fingerprint)
    config_set cert_host "203.0.113.99"
    fp2=$(godns_config_fingerprint)
    [ "$fp0" != "$fp1" ] && [ "$fp1" != "$fp2" ] || exit 8
) && ok "godns_doh_url supports cert_mode=ip, IPv6 bracketing, port 443 omission, cert_host fallback & fingerprint tracks cert_mode/cert_host" \
  || bad "godns_doh_url IP-cert / fingerprint tracking failed" "pass" "fail"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.1: godns_multi_ip_free_443() hint & defensive fallback"
# ═══════════════════════════════════════════════════════════════════════
(
    export GODNS_CONFIG="${TEST_DIR}/multi_ip_hint_cfg.json"
    printf '{}\n' > "$GODNS_CONFIG"
    config_set doh_port "4443"
    config_set bind_ip ""
    # 1) Explicit multi_ip_hint object from ipmap.py
    godns_ip_map_json() {
        printf '%s\n' '{"multi_ip_hint":{"has_multiple_public_v4":true,"free_dedicated_ips":["203.0.113.20"],"primary_443_busy":true,"primary_443_owner":"goKaskad pro","recommended_dedicated_ip":"203.0.113.20"},"ips":[]}'
    }
    [ "$(godns_multi_ip_free_443)" = "203.0.113.20" ] || exit 1

    # 2) Defensive fallback when multi_ip_hint is absent (scans ips[])
    godns_ip_map_json() {
        printf '%s\n' '{"ips":[{"ip":"203.0.113.10","family":4,"is_primary":true,"is_public":true,"verdict_443":"ip_busy"},{"ip":"203.0.113.22","family":4,"is_primary":false,"is_public":true,"verdict_443":"free"}]}'
    }
    [ "$(godns_multi_ip_free_443)" = "203.0.113.22" ] || exit 2

    # 3) Single public IPv4 -> no opportunity tip
    godns_ip_map_json() {
        printf '%s\n' '{"ips":[{"ip":"203.0.113.10","family":4,"is_primary":true,"is_public":true,"verdict_443":"free"}]}'
    }
    if godns_multi_ip_free_443 >/dev/null 2>&1; then exit 3; fi

    # 4) Already bound to dedicated IP on :443 -> fast exit without calling ipmap
    config_set doh_port "443"
    config_set bind_ip "203.0.113.22"
    godns_ip_map_json() { exit 99; }
    if godns_multi_ip_free_443 >/dev/null 2>&1; then exit 4; fi

    # 5) Wildcard bind_ip="" on :443 with free secondary IP -> still suggests dedicated IP
    config_set bind_ip ""
    godns_ip_map_json() {
        printf '%s\n' '{"multi_ip_hint":{"has_multiple_public_v4":true,"free_dedicated_ips":["203.0.113.25"],"recommended_dedicated_ip":"203.0.113.25"}}'
    }
    [ "$(godns_multi_ip_free_443)" = "203.0.113.25" ] || exit 5
) && ok "godns_multi_ip_free_443 supports multi_ip_hint, ips[] fallback, single-IP silence & fast-path skip on dedicated :443" \
  || bad "godns_multi_ip_free_443 check failed" "pass" "fail"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.3: querylog.db quota reporting & sweep preservation in lib/logs.sh"
# ═══════════════════════════════════════════════════════════════════════
(
    _qdb_dir="${TEST_DIR}/v133_qdb"
    _qlog_dir="${TEST_DIR}/v133_logs"
    _qcfg="${TEST_DIR}/v133_qdb_cfg.json"
    mkdir -p "$_qdb_dir" "$_qlog_dir"
    printf '{}\n' > "$_qcfg"
    export GODNS_CONFIG="$_qcfg"
    export GODNS_LOG_DIR="$_qlog_dir"
    export GODNS_QUERYLOG_DB="${_qdb_dir}/querylog.db"
    export GODNS_LOG_CAP_MB="1"

    # Seed querylog.db (+ -wal / -shm) and over-budget .gz text logs
    dd if=/dev/zero of="${GODNS_QUERYLOG_DB}" bs=1024 count=512 >/dev/null 2>&1
    dd if=/dev/zero of="${GODNS_QUERYLOG_DB}-wal" bs=1024 count=256 >/dev/null 2>&1
    printf 'shm-marker' > "${GODNS_QUERYLOG_DB}-shm"
    dd if=/dev/zero of="${_qlog_dir}/dnsdist.log" bs=1024 count=64 >/dev/null 2>&1
    dd if=/dev/zero of="${_qlog_dir}/dnsdist.log.2.gz" bs=1024 count=1200 >/dev/null 2>&1
    # Even a stray querylog.db placed inside GODNS_LOG_DIR must survive godns_logs_trim
    printf 'keep-me' > "${_qlog_dir}/querylog.db"

    godns_logs_enforce >/dev/null 2>&1
    [ ! -e "${_qlog_dir}/dnsdist.log.2.gz" ] || exit 1
    [ "$(wc -c < "${GODNS_QUERYLOG_DB}" | tr -d ' ')" = "524288" ] || exit 2
    [ "$(wc -c < "${GODNS_QUERYLOG_DB}-wal" | tr -d ' ')" = "262144" ] || exit 3
    [ "$(cat "${GODNS_QUERYLOG_DB}-shm")" = "shm-marker" ] || exit 4
    [ "$(cat "${_qlog_dir}/querylog.db")" = "keep-me" ] || exit 5

    # Explicit 5120 MB quota report
    config_set querylog_max_mb "5120" >/dev/null 2>&1
    _rep5g=$(godns_logs_report 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$_rep5g" | grep -qF "${GODNS_QUERYLOG_DB}" || exit 6
    printf '%s' "$_rep5g" | grep -qF "5120" || exit 7
    printf '%s' "$_rep5g" | grep -qF "768.0" || exit 8
    printf '%s' "$_rep5g" | grep -qF "256.0" || exit 9

    # RAM-only (0 MB) report
    config_set querylog_max_mb "0" >/dev/null 2>&1
    _repram=$(godns_logs_report 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$_repram" | grep -qiE 'RAM|logs_qdb_ram_only' || exit 10

    # Auto quota (unset) report even when text log dir is empty
    rm -f "${_qlog_dir}"/*
    config_set querylog_max_mb "" >/dev/null 2>&1
    _repauto=$(godns_logs_report 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$_repauto" | grep -qF "${GODNS_QUERYLOG_DB}" || exit 11
    printf '%s' "$_repauto" | grep -qE '1024|256' || exit 12
) && ok "v1.3.3: godns_logs_enforce preserves querylog.db/-wal/-shm and godns_logs_report displays DB+WAL usage & quota/RAM-only/auto" \
  || bad "v1.3.3: querylog.db quota report / sweep preservation check failed" "pass" "fail"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.5: lib/users.sh per-user sni_enabled default & users_set_sni"
# ═══════════════════════════════════════════════════════════════════════
(
    _u135_dir="${TEST_DIR}/v135_users"
    mkdir -p "$_u135_dir"
    export GODNS_ETC="$_u135_dir"
    export GODNS_USERS_FILE="${_u135_dir}/users.json"
    export GODNS_CONFIG="${_u135_dir}/config.json"
    printf '{"domain":"dns.example.com","doh_port":"443"}\n' > "$GODNS_CONFIG"

    # Legacy users.json without sni_enabled key -> normalized to true
    cat > "$GODNS_USERS_FILE" <<'JSON'
{
  "version": 1,
  "users": [
    {
      "id": "u_aabbccdd",
      "name": "Legacy Phone",
      "slug": "legacy-phone",
      "token": "LegTok1234567890",
      "path": "dns/LegTok1234567890",
      "enabled": true,
      "filter_mode": "global",
      "note": "",
      "created_at": "2026-01-01T00:00:00Z"
    }
  ]
}
JSON

    # shellcheck source=lib/users.sh
    . "${SCRIPT_DIR}/lib/users.sh"

    _j_leg=$(users_get_json "u_aabbccdd") || exit 1
    python3 -c 'import json, sys; u = json.loads(sys.argv[1]); assert u["sni_enabled"] is True, u' "$_j_leg" || exit 2
    [ -z "$(users_sni_disabled_ids)" ] || exit 3

    # Toggle sni_enabled off via users_set_sni -> reflected in JSON, disabled IDs, and users_sha256
    _sha_before=$(users_sha256) || exit 4
    users_set_sni "u_aabbccdd" "no" || exit 5
    _sha_off=$(users_sha256) || exit 6
    [ "$_sha_off" != "$_sha_before" ] || exit 7
    _j_off=$(users_get_json "u_aabbccdd") || exit 8
    python3 -c 'import json, sys; u = json.loads(sys.argv[1]); assert u["sni_enabled"] is False, u' "$_j_off" || exit 9
    [ "$(users_sni_disabled_ids)" = "u_aabbccdd" ] || exit 10

    # Toggle back on
    users_set_sni "u_aabbccdd" "yes" || exit 11
    [ "$(users_sha256)" = "$_sha_before" ] || exit 12
    [ -z "$(users_sni_disabled_ids)" ] || exit 13

    # Reject invalid flag
    if users_set_sni "u_aabbccdd" "maybe" 2>/dev/null; then exit 14; fi

    # Create with GODNS_USER_SNI_ENABLED=no and update with GODNS_USER_SNI_ENABLED=yes
    _u_new=$(GODNS_USER_SNI_ENABLED="no" users_add "Work Laptop" "global" "") || exit 15
    [ "$(users_sni_disabled_ids)" = "$_u_new" ] || exit 16
    GODNS_USER_SNI_ENABLED="yes" users_update "$_u_new" "Work Laptop" "global" "updated" || exit 17
    [ -z "$(users_sni_disabled_ids)" ] || exit 18
) && ok "v1.3.5: lib/users.sh defaults legacy sni_enabled=true, supports GODNS_USER_SNI_ENABLED & atomic users_set_sni" \
  || bad "v1.3.5: lib/users.sh sni_enabled check failed" "pass" "fail"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.6 Wave 2B: 6 go-series neighbours ports & Ubuntu 26.04 bot venv / requirements"
# ═══════════════════════════════════════════════════════════════════════
# Verify all 6 go-series neighbour reserved ports (goVLESS, goTelegram, goAmnezia, goKaskad, goWARP :40000, goCDN :9090/:9091)
(
    port_in_use() { return 1; }
    for _gp in 443 80 853 7443 8443 8444 9090 9091 10808 40000; do
        godns_port_reserved "$_gp" || exit 1
    done
    ! godns_port_reserved 4443 || exit 2
) && ok "v1.3.6: all 6 go-series neighbour ports (incl. goWARP :40000, goCDN :9090/:9091, goKaskad :7443/:10808) stay reserved" \
  || bad "v1.3.6: go-series reserved ports check failed" "pass" "fail"

# Verify godns-bot/requirements.txt supports Python 3.10–3.14 (python-telegram-bot>=21.6,<23.0)
if grep -qx 'python-telegram-bot>=21\.6,<23\.0' "${SCRIPT_DIR}/godns-bot/requirements.txt"; then
    ok "v1.3.6: godns-bot/requirements.txt pins python-telegram-bot>=21.6,<23.0 (Python 3.10–3.14)"
else
    bad "v1.3.6: godns-bot/requirements.txt version constraint mismatch" "python-telegram-bot>=21.6,<23.0" "$(cat "${SCRIPT_DIR}/godns-bot/requirements.txt")"
fi

# Verify godns_bot_setup_venv cleans partial ensurepip-less venv and falls back to versioned python3.X-venv
(
    _bv_dir="${TEST_DIR}/v136_bot_venv"
    mkdir -p "$_bv_dir/venv/bin"
    # Pre-seed a broken partial venv (bin/python exists, bin/pip missing)
    printf '#!/bin/sh\nexit 0\n' > "$_bv_dir/venv/bin/python"
    chmod 0755 "$_bv_dir/venv/bin/python"
    export GODNS_BOT_VENV="$_bv_dir/venv"
    _bv_log="$_bv_dir/apt.log"
    : > "$_bv_log"
    . "${SCRIPT_DIR}/lib/bot.sh"
    apt_wait_ready() { return 0; }
    run_with_progress() { shift; "$@"; }
    _has_ver_venv="no"
    apt_q() {
        printf 'apt:%s\n' "$*" >> "$_bv_log"
        if [ "${1:-}" = "install" ]; then
            case "$*" in
                *python3-venv*) return 1 ;;
                *python3.*-venv*) _has_ver_venv="yes"; return 0 ;;
            esac
        fi
        return 0
    }
    python3() {
        if [ "${1:-}" = "-c" ]; then printf '3.14\n'; return 0; fi
        if [ "${1:-}" = "-m" ] && [ "${2:-}" = "venv" ]; then
            if [ "$_has_ver_venv" = "yes" ]; then
                mkdir -p "$3/bin"
                printf '#!/bin/sh\nexit 0\n' > "$3/bin/python"
                printf '#!/bin/sh\nexit 0\n' > "$3/bin/pip"
                chmod 0755 "$3/bin/python" "$3/bin/pip"
                return 0
            fi
            return 1
        fi
        return 1
    }
    godns_bot_setup_venv >/dev/null 2>&1 || exit 1
    [ -x "${GODNS_BOT_VENV}/bin/pip" ] || exit 2
    grep -q 'python3.14-venv' "$_bv_log" || exit 3
) && ok "v1.3.6: godns_bot_setup_venv cleans partial venv and falls back to versioned python3.14-venv on Ubuntu 26.04" \
  || bad "v1.3.6: godns_bot_setup_venv versioned fallback failed" "pass" "fail"

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.14 Wave 1: in-process config.json cache (bash 4+ & bash 3.2 fallback)"
# ═══════════════════════════════════════════════════════════════════════
# 1) Pure behaviour under the current shell (works identically on bash 3.2 and 4/5)
_cc_dir="${TEST_DIR}/cfgcache"
mkdir -p "$_cc_dir"
_cc_saved="$GODNS_CONFIG"
GODNS_CONFIG="${_cc_dir}/c1.json"
cat > "$GODNS_CONFIG" <<'EOF'
{
  "domain": "dns.example.test",
  "doh_port": "443",
  "empty_str": "",
  "flag_on": true,
  "flag_off": false,
  "null_val": null,
  "list_val": [1, 2],
  "nested": { "port": 8443 },
  "pipe_val": "custom-1|dot|1.1.1.1|853|one.one.one.one||My DNS",
  "cyrillic": "Привет мир"
}
EOF
eq "cfgcache: reads domain"           "dns.example.test" "$(config_get domain "")"
eq "cfgcache: empty string stays ''"  ""                 "$(config_get empty_str DEF)"
eq "cfgcache: bool true"              "true"             "$(config_get flag_on DEF)"
eq "cfgcache: bool false"             "false"            "$(config_get flag_off DEF)"
eq "cfgcache: null → default"         "DEF"              "$(config_get null_val DEF)"
eq "cfgcache: array → default"        "DEF"              "$(config_get list_val DEF)"
eq "cfgcache: object → default"       "DEF"              "$(config_get nested DEF)"
eq "cfgcache: dotted key falls back"  "8443"             "$(json_get "$GODNS_CONFIG" nested.port DEF)"
eq "cfgcache: pipes/spaces intact"    "custom-1|dot|1.1.1.1|853|one.one.one.one||My DNS" "$(config_get pipe_val "")"
eq "cfgcache: cyrillic intact"        "Привет мир"       "$(config_get cyrillic "")"

# External overwrite with SAME size and SAME inode (in-place redirect `>`)
printf '{"k":"AAAA"}' > "$GODNS_CONFIG"
eq "cfgcache: initial external value" "AAAA" "$(config_get k "")"
printf '{"k":"BBBB"}' > "$GODNS_CONFIG"
eq "cfgcache: detects same-size/same-inode overwrite" "BBBB" "$(config_get k "")"

# Atomic mv replacement
printf '{"k":"CCCC"}' > "${_cc_dir}/c1.tmp"
mv -f "${_cc_dir}/c1.tmp" "$GODNS_CONFIG"
eq "cfgcache: detects atomic mv replacement" "CCCC" "$(config_get k "")"

# Switching GODNS_CONFIG path
printf '{"k":"OTHER"}' > "${_cc_dir}/c2.json"
GODNS_CONFIG="${_cc_dir}/c2.json"
eq "cfgcache: detects GODNS_CONFIG path change" "OTHER" "$(config_get k "")"

# Deleting GODNS_CONFIG never serves stale cache
rm -f "$GODNS_CONFIG"
eq "cfgcache: deleted file returns default" "GONE" "$(config_get k GONE)"
GODNS_CONFIG="$_cc_saved"

# 2) Bash 4+ zero-python3-on-hit + config_set + fingerprint parity verification
_cc_bash4=""
for _b in /opt/homebrew/bin/bash /usr/local/bin/bash "$BASH" bash; do
    if command -v "$_b" >/dev/null 2>&1 \
       && "$_b" -c '[ "${BASH_VERSINFO[0]:-0}" -ge 4 ]' 2>/dev/null; then
        _cc_bash4="$_b"
        break
    fi
done
if [ -n "$_cc_bash4" ]; then
    _cc_out=$("$_cc_bash4" -euo pipefail -c '
        ROOT="$1"; SB="$2/b4cache"
        mkdir -p "$SB"
        export GODNS_CONFIG="$SB/config.json"
        . "$ROOT/lib/common.sh"
        [ "$_GODNS_CFG_CACHE_OK" -eq 1 ] || { echo "CACHE_DISABLED"; exit 1; }

        cat > "$GODNS_CONFIG" <<JSON
{"domain":"cache.example.test","doh_port":"443","dot_port":"853","doh_path":"SecPath99999","dot_enabled":"yes","empty":"","flag":true,"nullv":null,"arr":[1],"nested":{"sub":"ok"},"uni":"Тест пробел"}
JSON
        # First read populates cache in 1 python3 pass
        v1=$(config_get domain "")
        # Direct call populates parent shell cache
        config_get domain "" >/dev/null
        [ -n "$_GODNS_CFG_CACHE_SIG" ] || { echo "NO_SIG"; exit 1; }

        # Shadow python3 to prove ZERO python3 spawns on cache hits!
        py_hits="$SB/py.hits"
        : > "$py_hits"
        python3() { echo "PY" >> "$py_hits"; command python3 "$@"; }

        for _i in 1 2 3 4 5; do
            [ "$(config_get domain "")" = "cache.example.test" ] || { echo "BAD_DOM"; exit 1; }
            [ "$(config_get doh_port "")" = "443" ] || { echo "BAD_PORT"; exit 1; }
            [ "$(config_get empty DEF)" = "" ] || { echo "BAD_EMPTY"; exit 1; }
            [ "$(config_get flag DEF)" = "true" ] || { echo "BAD_BOOL"; exit 1; }
            [ "$(config_get nullv DEF)" = "DEF" ] || { echo "BAD_NULL"; exit 1; }
            [ "$(config_get arr DEF)" = "DEF" ] || { echo "BAD_ARR"; exit 1; }
            [ "$(config_get missing DEF)" = "DEF" ] || { echo "BAD_MISS"; exit 1; }
            [ "$(config_get uni "")" = "Тест пробел" ] || { echo "BAD_UNI"; exit 1; }
        done
        [ ! -s "$py_hits" ] || { echo "PY_CALLED_ON_HIT:$(wc -l < "$py_hits")"; exit 1; }

        # Dotted key falls back to python3 cleanly
        [ "$(json_get "$GODNS_CONFIG" nested.sub DEF)" = "ok" ] || { echo "BAD_NESTED"; exit 1; }
        [ "$(wc -l < "$py_hits" | tr -d " ")" = "1" ] || { echo "NESTED_NO_FALLBACK"; exit 1; }

        # config_set updates disk + refreshes cache in 1 python3 call, then reads hit cache with 0 python3 calls
        : > "$py_hits"
        config_set doh_port "8443"
        [ "$(wc -l < "$py_hits" | tr -d " ")" = "1" ] || { echo "SET_PY_COUNT"; exit 1; }
        [ "$(config_get doh_port "")" = "8443" ] || { echo "BAD_AFTER_SET"; exit 1; }
        [ "$(wc -l < "$py_hits" | tr -d " ")" = "1" ] || { echo "POST_SET_PY_CALLED"; exit 1; }

        # External modification invalidates automatically
        printf "{\"doh_port\":\"9443\"}" > "$GODNS_CONFIG"
        [ "$(config_get doh_port "")" = "9443" ] || { echo "BAD_AFTER_EXT"; exit 1; }

        # Fingerprint parity: cached vs uncached (disabled cache) must match byte-for-byte
        unset -f python3
        config_set domain "fp.example.test"
        config_set doh_port "443"
        config_set ratelimit_qps "200"
        fp_cached=$(godns_config_fingerprint)
        _GODNS_CFG_CACHE_OK=0
        fp_uncached=$(godns_config_fingerprint)
        [ "$fp_cached" = "$fp_uncached" ] || { echo "FP_MISMATCH:$fp_cached!=$fp_uncached"; exit 1; }
        echo "OK"
    ' _ "$SCRIPT_DIR" "$TEST_DIR" 2>&1) || _cc_out="FAIL:$_cc_out"
    eq "v1.3.14: bash 4+ config cache has 0 python3 calls on hits, invalidates on config_set/external writes & matches fingerprint" "OK" "$_cc_out"
else
    skip "bash 4+ not found for associative-array cache test"
fi

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.14 Wave 2: stats.py O(M) buckets/user-report, ipmap.py port-index & pad_label"
# ═══════════════════════════════════════════════════════════════════════
_w2_py_out=$(python3 - "$SCRIPT_DIR" <<'PYW2'
import argparse, contextlib, io, json, os, sys, tempfile
sys.path.insert(0, os.path.join(sys.argv[1], "lib"))
import stats, ipmap

now = 1760000000
base_m = now - (now % 60)
base_h = now - (now % 3600) - 86400

with tempfile.TemporaryDirectory() as td:
    # 1) stats.py: buckets/cmd_report with gaps + peaks + size line
    st_p = os.path.join(td, "st.tsv")
    st = stats.State()
    st.raw = (now, "m1", 1000, 400, 5)
    st.mins[base_m] = [1, 50, 20, 0, 0]
    st.mins[base_m - 60] = [1, 30, 10, 0, 0]
    st.mins[base_m - 300] = [1, 90, 40, 1, 0]
    stats.save(st_p, st)
    end, vals, peak = stats.buckets(st, 6, 2, now)
    assert end == base_m + 60 and peak == 90, (end, peak)
    assert vals[-1] == 80 and vals[-2] is None and vals[-3] == 90, vals
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        stats.cmd_report(st_p, now)
    out = buf.getvalue()
    assert "\nsize\t" in out and "\nseries\t1h\t" in out and "\nseries\t24h\t" in out

    # 2) stats.py: user-ingest batch rollup + user-report queries_24h == sum(series_24h)
    up = os.path.join(td, "ust.tsv")
    lines = [
        f"{base_m - 7200}\tm1\tu_aaaa0001\t100\t10\n",
        f"{base_m - 7140}\tm1\tu_aaaa0001\t140\t15\n",
        f"{base_m - 60}\tm1\tu_aaaa0001\t200\t25\n",
        f"{base_m}\tm1\tu_aaaa0001\t230\t30\n",
    ]
    old_in = sys.stdin
    sys.stdin = io.StringIO("".join(lines))
    try:
        stats.cmd_user_ingest(up)
    finally:
        sys.stdin = old_in
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        stats.cmd_user_report(up, "json", now)
    rep = json.loads(buf2.getvalue())["u_aaaa0001"]
    assert rep["queries_24h"] == sum(rep["series_24h"]) == 130, rep
    assert rep["queries_1h"] == 90 and rep["blocked_24h"] == 20, rep

    # 3) ipmap.py: port-indexed build_ip_map + cmd_check_port with IPv6 v6only coexistence
    env_p = {
        "GODNS_IPMAP_ADDR_OUT": "\n".join([
            "2: eth0    inet 203.0.113.10/24 scope global eth0",
            "2: eth0    inet 203.0.113.11/24 scope global eth0",
            "2: eth0    inet6 2001:db8::10/64 scope global eth0",
        ]),
        "GODNS_IPMAP_ROUTE_OUT": "1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10",
        "GODNS_IPMAP_ROUTE6_OUT": "2606:4700:4700::1111 via fe80::1 dev eth0 src 2001:db8::10",
        "GODNS_IPMAP_LINK_JSON": "[]",
        "GODNS_IPMAP_SS_OUT": "\n".join([
            'LISTEN 0 4096 203.0.113.10:443 0.0.0.0:* users:(("nginx",pid=10,fd=6))',
            'LISTEN 0 4096 [::]:443 [::]:* users:(("nginx",pid=10,fd=7))',
            'LISTEN 0 4096 [::]:853 [::]:* users:(("caddy",pid=20,fd=8))',
        ]),
        "GODNS_IPMAP_SYSTEMCTL_OUT": "nginx.service loaded active running",
        "GODNS_IPMAP_ROOT": td,
        "GODNS_CONFIG": os.path.join(td, "config.json"),
    }
    old_e = {k: os.environ.get(k) for k in env_p}
    os.environ.update(env_p)
    try:
        m = ipmap.build_ip_map()
        by_ip = {e["ip"]: e for e in m["ips"]}
        assert by_ip["203.0.113.10"]["verdict_443"] == "ip_busy"
        assert by_ip["203.0.113.11"]["verdict_443"] == "free"
        # [::]:853 without IPv4 socket is dual-stack -> blocks IPv4 target
        assert by_ip["203.0.113.11"]["ports"]["853"]["state"] == "wildcard_busy"
        # cmd_check_port agrees on both
        ns_free = argparse.Namespace(port="443", bind_ip="203.0.113.11", ignore_pid=[], proto="tcp")
        ns_busy = argparse.Namespace(port="853", bind_ip="203.0.113.11", ignore_pid=[], proto="tcp")
        with contextlib.redirect_stdout(io.StringIO()):
            assert ipmap.cmd_check_port(ns_free) == 1
            assert ipmap.cmd_check_port(ns_busy) == 0
    finally:
        for k, v in old_e.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

print("OK")
PYW2
) || _w2_py_out="FAIL"
eq "v1.3.14 Wave 2: stats.py O(M) buckets/user-report & ipmap.py port-index parity" "OK" "$_w2_py_out"

_pl_ru=$(pad_label "Сертификат" 16)
_pl_en=$(pad_label "Certificate" 16)
eq "v1.3.14 Wave 2: pad_label Cyrillic width == 16" "16" "$(str_width "$_pl_ru")"
eq "v1.3.14 Wave 2: pad_label ASCII width == 16"    "16" "$(str_width "$_pl_en")"

# ═══════════════════════════════════════════════════════════════════════
printf "\n────────────────────────────────────────────────────────────\n"
if [ "$FAIL" -eq 0 ]; then
    printf "  \033[0;32m✓ all %d checks passed\033[0m\n\n" "$PASS"
    exit 0
fi
printf "  \033[0;31m✗ %d failed\033[0m, %d passed\n\n" "$FAIL" "$PASS"
exit 1
