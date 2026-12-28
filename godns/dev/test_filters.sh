#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — offline regression & security test suite for lib/filters.py and lib/filters.sh.
#
# Runs anywhere (bash 3.2+ on macOS and bash 5+ on Ubuntu), no root, no network.
# System commands (systemctl, curl, userdel, useradd) are stubbed BEFORE
# sourcing any library, logging every invocation to STUB_LOG and enforcing
# that curl argv NEVER carries an http:// or https:// URL.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TEST_DIR=$(mktemp -d "${TMPDIR:-/tmp}/godns-filters-test.XXXXXX") || {
    echo "cannot create scratch directory" >&2
    exit 1
}
trap 'rm -rf "$TEST_DIR"' EXIT

export GODNS_DIR="${TEST_DIR}/opt-godns"
export GODNS_ETC="${TEST_DIR}/etc-godns"
export GODNS_CONFIG="${GODNS_DIR}/config.json"
export GODNS_STATS_DIR="${TEST_DIR}/var-lib-godns"
export GODNS_FILTERS_ETC="${GODNS_ETC}/filters"
export GODNS_FILTERS_SOURCES="${GODNS_FILTERS_ETC}/sources.json"
export GODNS_FILTERS_LISTS_DIR="${GODNS_FILTERS_ETC}/lists"
export GODNS_FILTERS_CUSTOM="${GODNS_FILTERS_ETC}/custom.rules"
export GODNS_FILTERS_VAR="${TEST_DIR}/var-lib-godns/filters"
export DNSDIST_ETC="${TEST_DIR}/etc-dnsdist"
export DNSDIST_CONF="${DNSDIST_ETC}/dnsdist.conf"
export DNSDIST_DROPIN_DIR="${TEST_DIR}/systemd/dnsdist.service.d"
export DNSDIST_DROPIN="${DNSDIST_DROPIN_DIR}/10-godns.conf"
export GODNS_FILTERS_UNIT="godns-filters-update"
export GODNS_FILTERS_UNIT_DIR="${TEST_DIR}/systemd"
export GODNS_INSTALLER_DIR="${TEST_DIR}/opt-installer"

STUB_LOG="${TEST_DIR}/stubs.log"
CURL_ARGV_LEAK_LOG="${TEST_DIR}/curl-argv-leaks.log"
FIXTURES_DIR="${TEST_DIR}/remote-fixtures"
mkdir -p "$GODNS_DIR" "$GODNS_ETC" "$GODNS_FILTERS_UNIT_DIR" "$FIXTURES_DIR"
: > "$STUB_LOG"
: > "$CURL_ARGV_LEAK_LOG"

# Mock state flags controlled by individual test sections.
MOCK_TIMER_ACTIVE="no"
MOCK_CURL_MODE="fixture"

# ── Stub system commands BEFORE sourcing libraries ──────────────────────
systemctl() {
    printf 'systemctl %s\n' "$*" >> "$STUB_LOG"
    case "${1:-}" in
        is-active)
            [ "$MOCK_TIMER_ACTIVE" = "yes" ] && return 0
            return 3
            ;;
        enable)
            MOCK_TIMER_ACTIVE="yes"
            return 0
            ;;
        disable)
            MOCK_TIMER_ACTIVE="no"
            return 0
            ;;
    esac
    return 0
}

userdel() {
    printf 'userdel %s\n' "$*" >> "$STUB_LOG"
    return 0
}

useradd() {
    printf 'useradd %s\n' "$*" >> "$STUB_LOG"
    return 0
}

curl() {
    local arg=""
    printf 'curl %s\n' "$*" >> "$STUB_LOG"
    for arg in "$@"; do
        case "$arg" in
            *http://*|*https://*)
                printf 'LEAK: %s\n' "$*" >> "$CURL_ARGV_LEAK_LOG"
                return 99
                ;;
        esac
    done

    local cfg_stdin=""
    cfg_stdin=$(cat)

    if [ "$MOCK_CURL_MODE" = "fail" ]; then
        return 22
    fi

    MOCK_CFG_STDIN="$cfg_stdin" python3 - "$FIXTURES_DIR" "$MOCK_CURL_MODE" <<'PY'
import hashlib, os, re, sys

fix_dir, mode = sys.argv[1], sys.argv[2]
cfg = os.environ.get("MOCK_CFG_STDIN", "")

m_url = re.search(r'^url\s*=\s*"((?:\\.|[^"\\])*)"', cfg, re.M)
m_out = re.search(r'^output\s*=\s*"((?:\\.|[^"\\])*)"', cfg, re.M)
m_proto = re.search(r'^proto\s*=\s*"=https"', cfg, re.M)
m_maxfs = re.search(r'^max-filesize\s*=\s*26214400', cfg, re.M)

if not (m_url and m_out and m_proto and m_maxfs):
    sys.exit(2)

url = m_url.group(1).replace('\\"', '"').replace('\\\\', '\\')
out_path = m_out.group(1).replace('\\"', '"').replace('\\\\', '\\')

if not url.startswith("https://"):
    sys.exit(1)

if mode == "html":
    payload = b"<!DOCTYPE html>\n<html><head><title>404 Not Found</title></head><body>Captive Portal</body></html>\n"
elif mode == "empty":
    payload = b""
else:
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    fpath = os.path.join(fix_dir, key + ".txt")
    if not os.path.isfile(fpath):
        sys.exit(22)
    with open(fpath, "rb") as fh:
        payload = fh.read()

with open(out_path, "wb") as fh:
    fh.write(payload)
PY
}

# Register a mock HTTPS payload by URL hash so tests drive `curl -K -` end-to-end.
register_fixture_url() {
    local url="$1" key=""
    key=$(python3 -c 'import hashlib,sys; sys.stdout.write(hashlib.sha256(sys.argv[1].encode()).hexdigest()[:16])' "$url")
    cat > "${FIXTURES_DIR}/${key}.txt"
}

# ── Now source project libraries ────────────────────────────────────────
# shellcheck source=lib/common.sh
. "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=lib/filters.sh
. "${SCRIPT_DIR}/lib/filters.sh"

PASS=0
FAIL=0

ok() {
    PASS=$((PASS + 1))
    printf "  \033[0;32m✓\033[0m %s\n" "$1"
}
bad() {
    FAIL=$((FAIL + 1))
    printf "  \033[0;31m✗\033[0m %s\n       expected: %s\n       got:      %s\n" \
        "$1" "${2:-}" "${3:-}"
}
section() {
    printf "\n\033[1m── %s\033[0m\n" "$1"
}
eq() {
    if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "$2" "$3"; fi
}
neq() {
    if [ "$2" != "$3" ]; then ok "$1"; else bad "$1" "not '$2'" "'$3'"; fi
}
succeeds() {
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then ok "$label"; else bad "$label" "rc 0" "non-zero"; fi
}
fails() {
    local label="$1" got=0; shift
    "$@" >/dev/null 2>&1 || got=$?
    if [ "$got" -ne 0 ] && [ "$got" -ne 127 ]; then
        ok "$label"
    else
        bad "$label" "non-zero rc (!=127)" "rc $got"
    fi
}
with_filter_url() {
    local u="$1"; shift
    ( export GODNS_FILTER_URL="$u"; "$@" )
}
with_rules_file() {
    local f="$1"; shift
    ( export GODNS_FILTER_RULES_FILE="$f"; "$@" )
}
file_mode() {
    stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null
}

printf "\n\033[1mgoDNS — filter engine tests\033[0m (bash %s)\n" "${BASH_VERSION%%(*}"

# ═══════════════════════════════════════════════════════════════════════
section "1. Initialization & built-in presets (all disabled by default)"
# ═══════════════════════════════════════════════════════════════════════
succeeds "filters_ensure_init succeeds on clean sandbox" filters_ensure_init
eq "sources.json created with mode 600" "600" "$(file_mode "$GODNS_FILTERS_SOURCES")"
eq "custom.rules created with mode 600" "600" "$(file_mode "$GODNS_FILTERS_CUSTOM")"
eq "block_suffix.txt created with mode 640" "640" "$(file_mode "${GODNS_FILTERS_VAR}/block_suffix.txt")"
eq "meta.json created with mode 640" "640" "$(file_mode "${GODNS_FILTERS_VAR}/meta.json")"

PRESETS_CHECK=$(python3 - "$GODNS_FILTERS_SOURCES" <<'PY'
import json, sys
with open(sys.argv[1], "r", encoding="utf-8") as fh:
    doc = json.load(fh)
ids = [s["id"] for s in doc["sources"]]
any_enabled = any(s["enabled"] for s in doc["sources"])
all_preset = all(s["preset"] for s in doc["sources"])
print("%s|%s|%s" % (",".join(ids), any_enabled, all_preset))
PY
)
eq "all 5 curated presets exist and ALL are disabled by default" \
   "adguard-dns,oisd-small,oisd-big,stevenblack,hagezi-pro|False|True" \
   "$PRESETS_CHECK"

# ═══════════════════════════════════════════════════════════════════════
section "2. Security boundaries: URL never in argv, rules never in argv"
# ═══════════════════════════════════════════════════════════════════════
fails "filters_source_add rejects URL passed as 2nd positional arg" \
    filters_source_add "Bad Call" "https://example.com/list.txt"
fails "filters_source_add rejects URL passed as 1st positional arg" \
    filters_source_add "https://example.com/list.txt"
fails "filters_source_add rejects extra 3rd argument" \
    filters_source_add "Bad Call" "yes" "https://example.com/list.txt"
fails "filters_source_add rejects missing GODNS_FILTER_URL" \
    filters_source_add "No URL"
fails "filters_source_add rejects plain http:// URL" \
    with_filter_url "http://example.com/list.txt" filters_source_add "Plain HTTP"
fails "filters_source_add rejects credentials in URL" \
    with_filter_url "https://user:secret@example.com/list.txt" filters_source_add "Auth URL"
fails "filters_custom_set rejects rules passed on argv" \
    filters_custom_set "||evil.example.com^"

CUSTOM_URL="https://filters.example.org/my-blocklist.txt"
ADDED_ID=$(GODNS_FILTER_URL="$CUSTOM_URL" filters_source_add "My Custom List" yes)
eq "filters_source_add creates slugged custom-* ID" "custom-my-custom-list" "$ADDED_ID"
fails "filters_source_add rejects duplicate URL" \
    with_filter_url "$CUSTOM_URL" filters_source_add "Duplicate" yes
fails "filters_source_remove refuses to delete built-in preset" \
    filters_source_remove "adguard-dns"

# ═══════════════════════════════════════════════════════════════════════
section "3. Rule syntax, IDN punycode, deduplication & precedence"
# ═══════════════════════════════════════════════════════════════════════
register_fixture_url "https://adguardteam.github.io/HostlistsRegistry/assets/filter_1.txt" <<'EOF'
[Adblock Plus 2.0]
! Official AdGuard DNS test fixture (note about <html> in comment is safe)
||ads.example.com^
||sub.ads.example.com^
||redundant.parent.org^
||child.redundant.parent.org^
||deep.child.redundant.parent.org^
|exact.bad.org^
@@||allowed-by-list.example.net^
! Unsupported modifiers & cosmetic rules must be counted & skipped safely:
||cond.example.com^$client=192.168.1.10
||type.example.com^$dnstype=AAAA
||rw.example.com^$dnsrewrite=1.2.3.4
||bf.example.com^$badfilter
||tag.example.com^$ctag=device_pc
/^regex-ads-[0-9]+\.example\.com$/
example.com##.banner-ad
example.com#@#.sponsored
example.com#?#.native-ad
##.generic-cosmetic
EOF

register_fixture_url "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts" <<'EOF'
# StevenBlack Unified Hosts fixture
127.0.0.1 localhost
127.0.0.1 localhost.localdomain
127.0.0.1 local
255.255.255.255 broadcasthost
::1 localhost ip6-localhost ip6-loopback
0.0.0.0 0.0.0.0
0.0.0.0 host1.malware.test host2.malware.test # trailing comment with ## double hash
127.0.0.1 tracker.local.test
::1 v6bad.malware.test
:: v6zero.malware.test
# Literal IPs and garbage tokens must never reach compiled output:
0.0.0.0 192.168.1.55 -badlabel.com bad;lua("inject")
EOF

register_fixture_url "$CUSTOM_URL" <<'EOF'
# Wildcard, dot-prefix, bare domains, and Cyrillic IDN (.рф)
*.wild.tracker.net
.dotprefix.tracker.net
bare.tracker.net
||реклама.пример.рф^
@@*.safe.wild.tracker.net
EOF

succeeds "enable adguard-dns preset" filters_preset_toggle "adguard-dns" yes
succeeds "enable stevenblack preset" filters_preset_toggle "stevenblack" yes

SHA_BEFORE=$(config_get filters_sha256 "")
succeeds "filters_sync_all downloads all enabled lists via curl -K -" filters_sync_all
SHA_AFTER=$(config_get filters_sha256 "")
neq "filters_sha256 updated in config.json after sync" "$SHA_BEFORE" "$SHA_AFTER"
eq "zero URL leaks in curl argv" "" "$(cat "$CURL_ARGV_LEAK_LOG")"

# Add operator custom rules overriding remote lists (both @@ allow and $important block)
filters_custom_set <<'EOF'
# Operator custom rules
@@||safe.ads.example.com^
@@|host2.malware.test^
||allowed-by-list.example.net^$important
|custom-exact.test^
||трекер.тест.рф^
EOF

SHA_CUSTOM=$(config_get filters_sha256 "")
neq "filters_custom_set recompiles and updates filters_sha256" "$SHA_AFTER" "$SHA_CUSTOM"

# Verify parent/child suffix deduplication in block_suffix.txt
 grep -qx 'ads.example.com' "${GODNS_FILTERS_VAR}/block_suffix.txt" \
    && ok "parent suffix ads.example.com present in block_suffix.txt" \
    || bad "parent suffix ads.example.com missing" "present" "absent"

if grep -qx 'sub.ads.example.com' "${GODNS_FILTERS_VAR}/block_suffix.txt"; then
    bad "child suffix sub.ads.example.com should be deduplicated" "absent" "present"
else
    ok "child suffix sub.ads.example.com deduplicated under ads.example.com"
fi

if grep -qx 'child.redundant.parent.org' "${GODNS_FILTERS_VAR}/block_suffix.txt" \
   || grep -qx 'deep.child.redundant.parent.org' "${GODNS_FILTERS_VAR}/block_suffix.txt"; then
    bad "multi-level redundant children should be deduplicated" "absent" "present"
else
    ok "multi-level children deduplicated under redundant.parent.org"
fi

# Verify IDN punycode conversion (.рф -> xn--p1ai)
PUNY_1=$(python3 -c 'import sys; sys.stdout.write("реклама.пример.рф".encode("idna").decode("ascii"))')
grep -qx "$PUNY_1" "${GODNS_FILTERS_VAR}/block_suffix.txt" \
    && ok "IDN реклама.пример.рф normalized to punycode (${PUNY_1})" \
    || bad "IDN punycode missing from block_suffix.txt" "$PUNY_1" "absent"

# Verify unsupported rules & injection tokens never reached compiled files
for forbidden in "cond.example.com" "type.example.com" "rw.example.com" \
                 "bf.example.com" "tag.example.com" "localhost" \
                 "localhost.localdomain" "192.168.1.55" "inject"; do
    if grep -q "$forbidden" "${GODNS_FILTERS_VAR}"/*.txt 2>/dev/null; then
        bad "forbidden/unsupported token leaked into compiled output: $forbidden" "absent" "present"
    else
        ok "excluded unsupported/unsafe token: $forbidden"
    fi
done

SKIPPED_CNT=$(json_get "${GODNS_FILTERS_VAR}/meta.json" "sources.adguard-dns.skipped_unsupported" "0")
eq "adguard-dns skipped_unsupported counted all 10 unsupported rules" "10" "$SKIPPED_CNT"

# ═══════════════════════════════════════════════════════════════════════
section "4. Domain verdict & source attribution (filters_test_domain)"
# ═══════════════════════════════════════════════════════════════════════
assert_verdict() {
    local dom="$1" want_verdict="$2" want_reason="$3" want_match="$4" want_src="$5"
    local js="" got=""
    js=$(filters_test_domain "$dom" --json) || {
        bad "filters_test_domain $dom failed" "$want_verdict" "error"
        return 1
    }
    got=$(python3 -c '
import json, sys
d = json.loads(sys.argv[1])
srcs = ",".join(s["id"] for s in d.get("sources", []))
print("%s|%s|%s|%s" % (d["verdict"], d["reason"], d["matched_domain"], srcs))
' "$js")
    eq "verdict for ${dom}" "${want_verdict}|${want_reason}|${want_match}|${want_src}" "$got"
}

assert_verdict "banner.ads.example.com" "blocked" "block_suffix" "ads.example.com" "adguard-dns"
assert_verdict "safe.ads.example.com" "allowed" "allow_suffix" "safe.ads.example.com" "custom"
assert_verdict "cdn.safe.ads.example.com" "allowed" "allow_suffix" "safe.ads.example.com" "custom"
assert_verdict "exact.bad.org" "blocked" "block_exact" "exact.bad.org" "adguard-dns"
assert_verdict "sub.exact.bad.org" "pass" "none" "" ""
assert_verdict "host1.malware.test" "blocked" "block_exact" "host1.malware.test" "stevenblack"
assert_verdict "host2.malware.test" "allowed" "allow_exact" "host2.malware.test" "custom"
assert_verdict "v6bad.malware.test" "blocked" "block_exact" "v6bad.malware.test" "stevenblack"
assert_verdict "a.wild.tracker.net" "blocked" "block_suffix" "wild.tracker.net" "custom-my-custom-list"
assert_verdict "a.safe.wild.tracker.net" "allowed" "allow_suffix" "safe.wild.tracker.net" "custom-my-custom-list"
assert_verdict "allowed-by-list.example.net" "blocked" "block_suffix" "allowed-by-list.example.net" "custom"
assert_verdict "баннер.реклама.пример.рф" "blocked" "block_suffix" "$PUNY_1" "custom-my-custom-list"
assert_verdict "clean.wikipedia.org" "pass" "none" "" ""

TSV_OUT=$(filters_test_domain --tsv "exact.bad.org")
eq "filters_test_domain --tsv format" \
   "$(printf 'exact.bad.org\tblocked\tblock_exact\texact.bad.org\tadguard-dns\t|exact.bad.org^')" \
   "$TSV_OUT"

fails "filters_test_domain rejects invalid hostname" filters_test_domain "not_a_valid..domain"

# ═══════════════════════════════════════════════════════════════════════
section "5. HTML error page rejection & cached .raw preservation + engine_apply hook"
# ═══════════════════════════════════════════════════════════════════════
CACHED_SHA=$(config_get filters_sha256 "")
APPLY_CALLS=0
engine_is_running() { return 0; }
engine_apply() { APPLY_CALLS=$((APPLY_CALLS + 1)); return 0; }

# Simulate captive portal returning 200 OK with <!DOCTYPE html>...
MOCK_CURL_MODE="html"
fails "filters_sync_all returns non-zero when remote returns HTML page" filters_sync_all
eq "HTML response preserved previous filters_sha256 intact" "$CACHED_SHA" "$(config_get filters_sha256 "")"
eq "engine_apply NOT triggered when sha256 did not change" "0" "$APPLY_CALLS"

HTML_ERR=$(python3 - "$GODNS_FILTERS_SOURCES" <<'PY'
import json, sys
with open(sys.argv[1], "r", encoding="utf-8") as fh:
    doc = json.load(fh)
by_id = {s["id"]: s for s in doc["sources"]}
s = by_id["adguard-dns"]
print("%s|%s" % (s["last_status"], s["last_error"]))
PY
)
eq "sources.json recorded last_status=error and last_error=html_response" \
   "error|html_response" "$HTML_ERR"
assert_verdict "banner.ads.example.com" "blocked" "block_suffix" "ads.example.com" "adguard-dns"

# Simulate network failure (curl exit 22) — cached .raw must still remain intact.
MOCK_CURL_MODE="fail"
fails "filters_sync_all returns non-zero on curl download failure" filters_sync_all
eq "download failure preserved cached filters_sha256" "$CACHED_SHA" "$(config_get filters_sha256 "")"
eq "engine_apply still NOT triggered on unchanged sha256" "0" "$APPLY_CALLS"

# Restore valid upstream and update list content -> engine_apply MUST fire once!
MOCK_CURL_MODE="fixture"
register_fixture_url "$CUSTOM_URL" <<'EOF'
*.wild.tracker.net
new-fresh-domain.tracker.net
EOF
succeeds "filters_sync_all succeeds when upstream recovers" filters_sync_all
neq "filters_sha256 changed on updated remote content" "$CACHED_SHA" "$(config_get filters_sha256 "")"
eq "engine_apply triggered once when filters_sha256 changed and service active" "1" "$APPLY_CALLS"

# Re-sync with identical content -> engine_apply must NOT fire again.
succeeds "filters_sync_all with unchanged lists succeeds" filters_sync_all
eq "engine_apply not re-triggered when remote lists are unchanged" "1" "$APPLY_CALLS"

# ═══════════════════════════════════════════════════════════════════════
section "6. Enable/disable, action modes, TSV listing, custom rules file & standalone bootstrap"
# ═══════════════════════════════════════════════════════════════════════
succeeds "filters_set_enabled yes" filters_set_enabled yes
eq "config filters_enabled=yes" "yes" "$(config_get filters_enabled "")"
succeeds "filters_set_action zero" filters_set_action zero
eq "config filters_action=zero" "zero" "$(config_get filters_action "")"
succeeds "filters_set_action refused" filters_set_action refused
eq "config filters_action=refused" "refused" "$(config_get filters_action "")"
succeeds "filters_set_action nxdomain" filters_set_action nxdomain
fails "filters_set_action rejects invalid action" filters_set_action drop_silently

TSV_COLS=$(filters_list_tsv | awk -F'\t' '$1 == "adguard-dns" { print NF "|" $1 "|" $3 "|" $4 }')
eq "filters_list_tsv emits 9 TSV columns with preset/enabled flags" \
   "9|adguard-dns|yes|yes" "$TSV_COLS"

# Test GODNS_FILTER_RULES_FILE input + HTML rejection on custom.rules + filters_custom_get
RULES_TMP="${TEST_DIR}/new-custom.rules"
cat > "$RULES_TMP" <<'EOF'
# Custom file import test
||file-imported.bad.test^
@@|safe.file-imported.bad.test^
EOF
succeeds "filters_custom_set via GODNS_FILTER_RULES_FILE" \
    with_rules_file "$RULES_TMP" filters_custom_set
grep -q 'file-imported.bad.test' <<< "$(filters_custom_get)" \
    && ok "filters_custom_get returns saved custom rules" \
    || bad "filters_custom_get missing saved rule" "file-imported.bad.test" "$(filters_custom_get)"

HTML_CUSTOM="${TEST_DIR}/bad-html.rules"
printf '<!DOCTYPE html><html><body>Error</body></html>\n' > "$HTML_CUSTOM"
fails "filters_custom_set rejects HTML error document" \
    with_rules_file "$HTML_CUSTOM" filters_custom_set
assert_verdict "sub.file-imported.bad.test" "blocked" "block_suffix" "file-imported.bad.test" "custom"
assert_verdict "safe.file-imported.bad.test" "allowed" "allow_exact" "safe.file-imported.bad.test" "custom"

# Standalone bootstrap under `set -euo pipefail` (as run by systemd timer without pre-sourcing common.sh)
STANDALONE_VERDICT=$(/bin/bash -c '
    set -euo pipefail
    . "'"${SCRIPT_DIR}"'/lib/filters.sh"
    filters_test_domain "sub.file-imported.bad.test" --tsv
' | cut -f2)
eq "standalone self-bootstrap under set -euo pipefail works" "blocked" "$STANDALONE_VERDICT"

succeeds "filters_source_toggle disables custom list" filters_source_toggle "$ADDED_ID" no
assert_verdict "new-fresh-domain.tracker.net" "pass" "none" "" ""
succeeds "filters_source_remove deletes custom list and .raw cache" filters_source_remove "$ADDED_ID"
if [ -e "${GODNS_FILTERS_LISTS_DIR}/${ADDED_ID}.raw" ]; then
    bad "removed source .raw file should be deleted" "absent" "present"
else
    ok "removed source .raw file cleaned up"
fi

# ═══════════════════════════════════════════════════════════════════════
section "7. Systemd timer generation & teardown (godns-filters-update)"
# ═══════════════════════════════════════════════════════════════════════
fails "filters_schedule_set rejects unsupported interval" filters_schedule_set "5m"
succeeds "filters_schedule_set 6h writes service and timer" filters_schedule_set "6h"
eq "config filters_schedule=6h" "6h" "$(config_get filters_schedule "")"

SVC_FILE="${GODNS_FILTERS_UNIT_DIR}/godns-filters-update.service"
TMR_FILE="${GODNS_FILTERS_UNIT_DIR}/godns-filters-update.timer"
[ -s "$SVC_FILE" ] && ok "godns-filters-update.service written" || bad "service file missing" "present" "absent"
[ -s "$TMR_FILE" ] && ok "godns-filters-update.timer written" || bad "timer file missing" "present" "absent"
grep -q 'OnCalendar=\*-\*-\* 00,06,12,18:15:00' "$TMR_FILE" \
    && ok "6h timer has OnCalendar 00,06,12,18:15:00" \
    || bad "6h timer OnCalendar mismatch" "00,06,12,18:15:00" "$(cat "$TMR_FILE")"
grep -q 'filters_sync_all' "$SVC_FILE" \
    && ok "service ExecStart invokes filters_sync_all" \
    || bad "service ExecStart missing filters_sync_all" "filters_sync_all" "$(cat "$SVC_FILE")"
# MINOR-1 regression: godns-filters-update.service must source lib/i18n.sh and call
# load_language "$(detect_language)" BEFORE lib/engine.sh so systemd journal logs are
# localized instead of printing raw i18n keys via engine.sh's stub t().
_exec_line=$(grep '^ExecStart=' "$SVC_FILE" || true)
case "$_exec_line" in
    *"lib/i18n.sh"*"load_language "'"$(detect_language)"'*"lib/engine.sh"*"lib/filters.sh"*)
        ok "service ExecStart loads lib/i18n.sh + detect_language before lib/engine.sh"
        ;;
    *)
        bad "service ExecStart i18n load order" "i18n.sh + load_language before engine.sh" "$_exec_line"
        ;;
esac
grep -q 'systemctl enable --now godns-filters-update.timer' "$STUB_LOG" \
    && ok "systemctl enable --now logged in stub log" \
    || bad "systemctl enable --now not logged" "logged" "missing"

# SERIOUS-2 regression: filters_ensure_init upgrades parent GODNS_STATS_DIR from 0750 to 0751
# so unprivileged _dnsdist retains traversal to filters/*.txt.
_flt_st_dir="${TEST_DIR}/var-lib-godns"
mkdir -p "$_flt_st_dir"
chmod 0750 "$_flt_st_dir"
(
    export GODNS_STATS_DIR="$_flt_st_dir"
    export GODNS_FILTERS_VAR="${_flt_st_dir}/filters"
    filters_ensure_init >/dev/null 2>&1
)
eq "filters_ensure_init sets parent GODNS_STATS_DIR mode to 0751" "751" "$(file_mode "$_flt_st_dir")"

STATUS_SUMMARY=$(filters_status_json | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("%s|%s|%s|%s|%s" % (d["enabled"], d["action"], d["schedule"], d["timer_installed"], d["timer_active"]))
')
eq "filters_status_json reflects live state" "True|nxdomain|6h|True|True" "$STATUS_SUMMARY"

succeeds "filters_schedule_set 12h updates timer" filters_schedule_set "12h"
succeeds "filters_schedule_set 24h updates timer" filters_schedule_set "24h"
succeeds "filters_schedule_set off removes units" filters_schedule_set "off"
if [ -e "$TMR_FILE" ] || [ -e "$SVC_FILE" ]; then
    bad "filters_schedule_set off must delete unit files" "absent" "present"
else
    ok "filters_schedule_set off removed service and timer files"
fi

succeeds "filters_schedule_set 24h re-creates units for uninstall check" filters_schedule_set "24h"
succeeds "filters_remove_units cleans up systemd units" filters_remove_units
if [ -e "$TMR_FILE" ] || [ -e "$SVC_FILE" ]; then
    bad "filters_remove_units must delete unit files" "absent" "present"
else
    ok "filters_remove_units removed all filter systemd units"
fi

# ═══════════════════════════════════════════════════════════════════════
section "8. Throughput benchmark: 300,000 rules compilation"
# ═══════════════════════════════════════════════════════════════════════
BENCH_OUT=$(python3 - "${SCRIPT_DIR}/lib/filters.py" <<'PY'
import importlib.util, time, sys

spec = importlib.util.spec_from_file_location("filters", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

lines = ["! 300k synthetic benchmark"]
for i in range(250000):
    lines.append("||ad-%d.shard-%d.example.com^" % (i, i % 500))
for i in range(40000):
    lines.append("0.0.0.0 host-%d.mal-%d.org" % (i, i % 200))
for i in range(5000):
    lines.append("@@||safe-%d.shard-%d.example.com^" % (i, i % 500))
for i in range(5000):
    lines.append("||skip-%d.example.com^$dnstype=AAAA" % i)
blob = "\n".join(lines)

t0 = time.monotonic()
rules, stats = mod.parse_list_text(blob)
a_suf, a_ext, b_suf, b_ext = mod.compile_rule_sets(rules)
elapsed = time.monotonic() - t0
print("%.3f|%d|%d|%d|%d" % (elapsed, stats["rules_count"], len(b_suf), len(b_ext), stats["skipped_unsupported"]))
PY
)
BENCH_SEC="${BENCH_OUT%%|*}"
BENCH_REST="${BENCH_OUT#*|}"
eq "300k parse+compile counts exact (295000 valid, 250000 suf, 40000 ext, 5000 skipped)" \
   "295000|250000|40000|5000" "$BENCH_REST"
printf "        \033[2m300,000 lines parsed & compiled in %ss\033[0m\n" "$BENCH_SEC"

# NIT-1 regression: >253-char non-ASCII domain line short-circuits in O(1) before IDNA encode.
IDNA_GUARD_OUT=$(python3 - "${SCRIPT_DIR}/lib/filters.py" <<'PY'
import importlib.util, time, sys
spec = importlib.util.spec_from_file_location("filters", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
huge_idn = ("рф." * 40000) + "пример.рф"
t0 = time.monotonic()
res = mod.normalize_domain(huge_idn)
dt = time.monotonic() - t0
print("%s|%s" % (res, "fast" if dt < 0.2 else ("slow:%.3f" % dt)))
PY
)
eq "normalize_domain O(1) length guard rejects huge non-ASCII token before IDNA" \
   "None|fast" "$IDNA_GUARD_OUT"

# N-06 regression: _chown_dnsdist_group safely preserves _dnsdist group ownership when euid==0
CHOWN_OUT=$(python3 - "${SCRIPT_DIR}/lib/filters.py" "${TEST_DIR}/chown_probe.txt" <<'PY'
import grp, importlib.util, os, sys
spec = importlib.util.spec_from_file_location("filters", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
probe = sys.argv[2]
open(probe, "w").write("ok\n")
calls = []
orig_euid = mod.os.geteuid
orig_chown = mod.os.chown
orig_grnam = grp.getgrnam
class FakeGrp:
    gr_gid = 4242
try:
    mod.os.geteuid = lambda: 0
    grp.getgrnam = lambda name: FakeGrp() if name == "_dnsdist" else (_ for _ in ()).throw(KeyError(name))
    mod.os.chown = lambda p, u, g: calls.append((p, u, g))
    mod._chown_dnsdist_group(probe)
finally:
    mod.os.geteuid = orig_euid
    mod.os.chown = orig_chown
    grp.getgrnam = orig_grnam
print("OK" if calls == [(probe, 0, 4242)] else f"BAD:{calls}")
PY
)
eq "filters.py _chown_dnsdist_group sets root:_dnsdist when run as root" "OK" "$CHOWN_OUT"

# ═══════════════════════════════════════════════════════════════════════
section "9. Wave 2: 4-tier \$important precedence, 0-rule rejection, compression & inactive sync"
# ═══════════════════════════════════════════════════════════════════════
# 9.1 $important child block MUST override non-important parent @@|| allow,
#     and @@...$important MUST override $important block!
filters_custom_set <<'EOF'
@@||example.org^
||ads.example.org^$important
@@||ok.ads.example.org^$important
||tracker.example.org^
EOF
assert_verdict "www.example.org" "allowed" "allow_suffix" "example.org" "custom"
assert_verdict "tracker.example.org" "allowed" "allow_suffix" "example.org" "custom"
assert_verdict "ads.example.org" "blocked" "block_suffix" "ads.example.org" "custom"
assert_verdict "sub.ads.example.org" "blocked" "block_suffix" "ads.example.org" "custom"
assert_verdict "ok.ads.example.org" "allowed" "allow_suffix" "ok.ads.example.org" "custom"
assert_verdict "cdn.ok.ads.example.org" "allowed" "allow_suffix" "ok.ads.example.org" "custom"
eq "imp_block_suffix.txt created with mode 640" "640" "$(file_mode "${GODNS_FILTERS_VAR}/imp_block_suffix.txt")"
eq "imp_allow_suffix.txt created with mode 640" "640" "$(file_mode "${GODNS_FILTERS_VAR}/imp_allow_suffix.txt")"

# 9.2 Non-empty remote response containing 0 valid rules (e.g. plain-text rate-limit error)
#     must be rejected (no_valid_rules) without wiping previously cached .raw!
ZERO_URL="https://filters.example.org/zero-test.txt"
ZERO_ID=$(GODNS_FILTER_URL="$ZERO_URL" filters_source_add "Zero Guard List" yes)
register_fixture_url "$ZERO_URL" <<'EOF'
||kept-valid.example.test^
EOF
succeeds "initial valid sync populates cache for $ZERO_ID" filters_sync_all "$ZERO_ID"
assert_verdict "sub.kept-valid.example.test" "blocked" "block_suffix" "kept-valid.example.test" "$ZERO_ID"
register_fixture_url "$ZERO_URL" <<'EOF'
Rate limit exceeded — please retry later
EOF
fails "0-rule non-empty remote text rejected by install-list" filters_sync_all "$ZERO_ID"
assert_verdict "sub.kept-valid.example.test" "blocked" "block_suffix" "kept-valid.example.test" "$ZERO_ID"

# 9.3 curl-config requests HTTP compression (gzip/deflate/br)
_ccfg=$(_filters_py curl-config "$ZERO_ID" "${TEST_DIR}/dummy.out")
grep -qx 'compressed' <<< "$_ccfg" \
    && ok "curl-config includes compressed for 4-6x smaller remote list downloads" \
    || bad "curl-config missing compressed" "compressed" "$_ccfg"

# 9.4 filters_sync_all skips engine_apply when dnsdist_filters_active returns 1
#     AND refreshes applied_fingerprint when no prior drift existed (zero phantom drift),
#     while preserving pre-existing drift when operator had pending unapplied edits!
register_fixture_url "$ZERO_URL" <<'EOF'
||kept-valid.example.test^
||fresh-while-inactive.example.test^
EOF
(
    godns_mark_applied >/dev/null 2>&1
    dnsdist_filters_active() { return 1; }
    engine_is_running() { return 0; }
    engine_config_is_current() { return 0; }
    engine_apply() { echo "CALLED" > "${TEST_DIR}/inactive_apply.flag"; return 0; }
    filters_sync_all "$ZERO_ID" >/dev/null 2>&1
)
if [ -e "${TEST_DIR}/inactive_apply.flag" ]; then
    bad "filters_sync_all invoked engine_apply while filters are inactive" "not called" "called"
else
    ok "filters_sync_all skips engine_apply when filters are inactive (preserves packet cache)"
fi
if godns_config_drifted; then
    bad "Wave 3: inactive filter sync caused phantom config drift!" "not drifted" "drifted"
else
    ok "Wave 3: inactive filter sync refreshes applied_fingerprint (zero phantom drift)"
fi

# Verify pre-existing real drift is NOT masked by inactive filter sync
register_fixture_url "$ZERO_URL" <<'EOF'
||kept-valid.example.test^
||fresh-while-inactive-2.example.test^
EOF
(
    config_set applied_fingerprint "stale-old-fp-1234" >/dev/null 2>&1
    dnsdist_filters_active() { return 1; }
    engine_is_running() { return 0; }
    engine_config_is_current() { return 0; }
    engine_apply() { echo "CALLED" > "${TEST_DIR}/inactive_apply2.flag"; return 0; }
    filters_sync_all "$ZERO_ID" >/dev/null 2>&1
)
if [ ! -e "${TEST_DIR}/inactive_apply2.flag" ] && godns_config_drifted; then
    ok "Wave 3: inactive filter sync preserves pre-existing real config drift"
else
    bad "Wave 3: inactive filter sync masked pre-existing drift or called engine_apply"
fi
succeeds "cleanup temporary zero-test source" filters_source_remove "$ZERO_ID"

# 9.5 Systemd update unit sets Nice=10 and IOSchedulingClass=idle
succeeds "filters_schedule_set 24h for unit priority check" filters_schedule_set "24h"
if grep -q '^Nice=10$' "$SVC_FILE" && grep -q '^IOSchedulingClass=idle$' "$SVC_FILE"; then
    ok "godns-filters-update.service sets Nice=10 and IOSchedulingClass=idle"
else
    bad "godns-filters-update.service missing Nice=10 / IOSchedulingClass=idle" "present" "$(cat "$SVC_FILE")"
fi
succeeds "cleanup schedule units" filters_remove_units

# 9.6 Wave 4: forgiving input normalization & `important` boolean in cmd_test_domain
assert_test_norm() {
    local raw="$1" want_dom="$2" want_v="$3" want_imp="$4"
    local js="" got=""
    js=$(filters_test_domain "$raw" --json) || {
        bad "Wave 4 test-domain failed on [$raw]" "${want_dom}|${want_v}|${want_imp}" "error"
        return 1
    }
    got=$(python3 -c '
import json, sys
d = json.loads(sys.argv[1])
print("%s|%s|%s" % (d["domain"], d["verdict"], "true" if d.get("important") is True else "false"))
' "$js")
    eq "Wave 4 test-domain [$raw]" "${want_dom}|${want_v}|${want_imp}" "$got"
}
assert_test_norm "https://ads.example.org:8443/path?a=1#frag" "ads.example.org" "blocked" "true"
assert_test_norm "0.0.0.0 tracker.example.org # inline comment" "tracker.example.org" "allowed" "false"
assert_test_norm "$(printf '127.0.0.1\tok.ads.example.org')" "ok.ads.example.org" "allowed" "true"
assert_test_norm "@@||ok.ads.example.org^\$important" "ok.ads.example.org" "allowed" "true"
assert_test_norm "||sub.ads.example.org^" "sub.ads.example.org" "blocked" "true"
assert_test_norm "|tracker.example.org^" "tracker.example.org" "allowed" "false"
assert_test_norm "tracker.example.org:443" "tracker.example.org" "allowed" "false"
assert_test_norm "TRACKER.EXAMPLE.ORG." "tracker.example.org" "allowed" "false"
assert_test_norm "*.ads.example.org" "ads.example.org" "blocked" "true"
assert_test_norm "http://баннер.реклама.пример.рф/promo" "xn--80abn5aat.${PUNY_1}" "pass" "false"
fails "Wave 4 test-domain rejects IPv4 literal" filters_test_domain "1.2.3.4"
fails "Wave 4 test-domain rejects IPv6 literal" filters_test_domain "2001:db8::1"
fails "Wave 4 test-domain rejects multi-word non-hosts input" filters_test_domain "bad host name"
fails "Wave 4 test-domain rejects out-of-range port" filters_test_domain "tracker.example.org:99999"
fails "Wave 4 test-domain rejects localhost" filters_test_domain "127.0.0.1 localhost"

eq "zero URL leaks across entire test run" "" "$(cat "$CURL_ARGV_LEAK_LOG")"

# ═══════════════════════════════════════════════════════════════════════
printf "\n────────────────────────────────────────────────────────────\n"
if [ "$FAIL" -eq 0 ]; then
    printf "  \033[0;32m✓ all %d checks passed\033[0m\n\n" "$PASS"
    exit 0
fi
printf "  \033[0;31m✗ %d check(s) failed\033[0m, %d passed\n\n" "$FAIL" "$PASS"
exit 1
