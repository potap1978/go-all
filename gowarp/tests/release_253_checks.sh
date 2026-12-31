#!/usr/bin/env bash
# Regression checks for goWARP pro 2.5.3 (B-GW-01..B-GW-05).
# Works on both macOS (Bash 4+) and Linux without touching host system paths.
set -euo pipefail

script="${1:-warp.sh}"
repo_dir=$(cd "$(dirname "$script")" && pwd)
script_abs="$repo_dir/$(basename "$script")"

case_root=$(mktemp -d)
trap 'rm -rf "$case_root"' EXIT

failures=0
fail() {
    printf 'FAIL: %s\n' "$1" >&2
    failures=$((failures + 1))
}

assert_eq() {
    local got="$1" want="$2" msg="$3"
    if [ "$got" != "$want" ]; then
        fail "$msg (got='$got', want='$want')"
        return 1
    fi
}

# Portable octal mode helper (macOS stat -f vs GNU stat -c)
file_mode() {
    stat -f '%Lp' "$1" 2>/dev/null || stat -c '%a' "$1" 2>/dev/null
}

# Load functions up to ENTRY POINT into the current test shell.
# shellcheck disable=SC1090
source <(awk '/^#  ENTRY POINT/{exit} {print}' "$script_abs")

# ── 1. B-GW-01: GOWARP_KEY env-first + unset + $1 fallback ────
test_license_key_env_and_fallback() {
    local d="$case_root/lic"
    mkdir -p "$d"
    (
        WARP_DIR="$d/env"; WARP_CONF="$WARP_DIR/config"; WARP_KEYS="$WARP_DIR/keys.list"
        GOWARP_BIN="$d/nonexistent-bin"
        mkdir -p "$WARP_DIR"
        save_config_val() { printf '%s=%s\n' "$1" "$2" > "$WARP_DIR/saved"; }

        export GOWARP_KEY="WARP-PRO-2026-ALPHA"
        check_license ""
        [ "$LICENSE_KEY" = "WARP-PRO-2026-ALPHA" ] || exit 11
        [ -z "${GOWARP_KEY+x}" ] || exit 12
        # Child process must not inherit GOWARP_KEY.
        child_val=$(bash -c 'printf "%s" "${GOWARP_KEY:-}"')
        [ -z "$child_val" ] || exit 13
        grep -qx 'LICENSE_KEY=WARP-PRO-2026-ALPHA' "$WARP_DIR/saved" || exit 14
    ) || fail "B-GW-01: GOWARP_KEY env consumption/unset failed (rc=$?)"

    (
        WARP_DIR="$d/arg"; WARP_CONF="$WARP_DIR/config"; WARP_KEYS="$WARP_DIR/keys.list"
        GOWARP_BIN="$d/nonexistent-bin"
        mkdir -p "$WARP_DIR"
        save_config_val() { printf '%s=%s\n' "$1" "$2" > "$WARP_DIR/saved"; }
        unset GOWARP_KEY || true
        check_license "WARP-PRO-2026-BETA"
        [ "$LICENSE_KEY" = "WARP-PRO-2026-BETA" ] || exit 21
        grep -qx 'LICENSE_KEY=WARP-PRO-2026-BETA' "$WARP_DIR/saved" || exit 22
    ) || fail "B-GW-01: \$1 fallback license key failed (rc=$?)"

    (
        WARP_DIR="$d/bad"; WARP_CONF="$WARP_DIR/config"; WARP_KEYS="$WARP_DIR/keys.list"
        GOWARP_BIN="$d/nonexistent-bin"
        unset GOWARP_KEY || true
        if ( GOWARP_KEY="INVALID-KEY" check_license "" 2>/dev/null ); then
            exit 31
        fi
    ) || fail "B-GW-01: invalid GOWARP_KEY was accepted"
}

# ── 2. B-GW-01: Zero BOT_TOKEN in curl argv + 0600 config + cleanup ──
test_tg_curl_no_argv_secret() {
    local d="$case_root/tg"
    mkdir -p "$d"
    (
        BOT_TOKEN="999999:SUPER_SECRET_BOT_TOKEN_XYZ"
        TMPDIR="$d/tmp"
        mkdir -p "$TMPDIR"
        curl() {
            local arg cfg=""
            printf '%s\n' "$@" > "$d/argv"
            for arg in "$@"; do
                if [[ "$arg" == *"$BOT_TOKEN"* ]] || [[ "$arg" == *"api.telegram.org"* ]]; then
                    echo "SECRET_IN_ARGV" > "$d/leak"
                    return 99
                fi
            done
            while [ "$#" -gt 0 ]; do
                if [ "$1" = "--config" ]; then
                    cfg="$2"
                    shift 2
                    continue
                fi
                shift
            done
            [ -n "$cfg" ] && [ -f "$cfg" ] || return 98
            printf '%s\n' "$cfg" > "$d/cfg_path"
            file_mode "$cfg" > "$d/cfg_mode"
            cat "$cfg" > "$d/cfg_body"
            printf '{"ok":true,"result":[]}\n'
        }
        out=$(tg_api "sendMessage" '{"chat_id":"1","text":"hi"}')
        [ "$out" = '{"ok":true,"result":[]}' ] || exit 11
        [ ! -e "$d/leak" ] || exit 12
        [ "$(cat "$d/cfg_mode")" = "600" ] || exit 13
        grep -qxF 'url = "https://api.telegram.org/bot999999:SUPER_SECRET_BOT_TOKEN_XYZ/sendMessage"' "$d/cfg_body" || exit 14
        # Temp config must be cleaned up after _tg_curl returns.
        cfg_used=$(cat "$d/cfg_path")
        [ ! -e "$cfg_used" ] || exit 15
    ) || fail "B-GW-01: _tg_curl leaked BOT_TOKEN or failed 0600/cleanup check (rc=$?)"
}

# ── 3. B-GW-02: Safe line-by-line /etc/os-release parser ──────
test_safe_os_release() {
    local d="$case_root/osr"
    mkdir -p "$d"
    cat > "$d/ubuntu" <<'EOF'
# comment line
NAME="Ubuntu"
ID=ubuntu
VERSION_ID="24.04"
VERSION_CODENAME=noble
EOF
    GOWARP_OS_RELEASE="$d/ubuntu" detect_os
    assert_eq "$OS_ID" "ubuntu" "B-GW-02: OS_ID ubuntu"
    assert_eq "$OS_VERSION" "24.04" "B-GW-02: OS_VERSION 24.04"
    assert_eq "$OS_CODENAME" "noble" "B-GW-02: OS_CODENAME noble"

    cat > "$d/hostile" <<EOF
PATH="/evil/bin"
ID=\$(touch "$d/pwn1")
VERSION_ID=\`touch "$d/pwn2"\`
VERSION_CODENAME='bookworm'; touch "$d/pwn3"
EOF
    local saved_path="$PATH"
    GOWARP_OS_RELEASE="$d/hostile" detect_os
    [ ! -e "$d/pwn1" ] && [ ! -e "$d/pwn2" ] && [ ! -e "$d/pwn3" ] \
        || fail "B-GW-02: hostile /etc/os-release executed commands"
    assert_eq "$PATH" "$saved_path" "B-GW-02: hostile /etc/os-release clobbered PATH"

    GOWARP_OS_RELEASE="$d/missing" detect_os
    assert_eq "$OS_ID" "unknown" "B-GW-02: missing os-release defaults to unknown"
}

# ── 4. B-GW-03: TCP SOCKS5 port check (TCP vs UDP, ignore warp-svc) ──
test_tcp_port_check() {
    local d="$case_root/ports"
    mkdir -p "$d"
    (
        # 4a: free port
        ss() { printf 'LISTEN 0 128 127.0.0.1:40001 0.0.0.0:* users:(("xray",pid=10,fd=3))\n'; }
        check_socks_port_free 40000 || exit 11

        # 4b: owned by warp-svc itself -> allowed
        ss() { printf 'LISTEN 0 128 127.0.0.1:40000 0.0.0.0:* users:(("warp-svc",pid=42,fd=9))\n'; }
        check_socks_port_free 40000 || exit 12

        # 4c: UDP socket on same port (even if mixed in mock) -> TCP is still free
        ss() { printf 'UNCONN 0 0 127.0.0.1:40000 0.0.0.0:* users:(("amnezia",pid=55,fd=4))\n'; }
        check_socks_port_free 40000 || exit 13

        # 4d: TCP occupied by another process -> refused with holder name
        ss() { printf 'LISTEN 0 128 127.0.0.1:40000 0.0.0.0:* users:(("xray",pid=99,fd=5))\n'; }
        if check_socks_port_free 40000; then exit 14; fi
        [ "$SOCKS_PORT_HOLDER" = "xray" ] || exit 15

        # 4e: Wildcard IPv6 [::]:40000 occupied -> refused
        ss() { printf 'LISTEN 0 128 [::]:40000 [::]:* users:(("python3",pid=77,fd=6))\n'; }
        if check_socks_port_free 40000; then exit 16; fi
        [ "$SOCKS_PORT_HOLDER" = "python3" ] || exit 17

        # 4f: _start_3xui_locked refuses before calling warp-cli proxy port
        WARP_LOG="$d/warp.log"
        SOCKS_PORT=40000
        is_warp_running_3xui() { return 1; }
        warp-cli() { echo "CALLED_WARP_CLI $*" > "$d/warp_cli_called"; return 0; }
        if _start_3xui_locked 2>/dev/null; then exit 18; fi
        [ ! -e "$d/warp_cli_called" ] || exit 19

        # 4g: change_port_3xui rejects busy 40000, accepts free 41234
        ss() { printf 'LISTEN 0 128 127.0.0.1:40000 0.0.0.0:* users:(("xray",pid=99,fd=5))\n'; }
        is_warp_installed_3xui() { return 0; }
        save_config_val() { printf '%s=%s\n' "$1" "$2" > "$d/saved_port"; }
        warp-cli() { printf '%s\n' "$*" > "$d/warp_cli_port"; return 0; }
        printf '40000\n41234\n\n' | change_port_3xui >/dev/null 2>&1 || exit 20
        grep -qx 'SOCKS_PORT=41234' "$d/saved_port" || exit 21
        grep -q 'proxy port 41234' "$d/warp_cli_port" || exit 22
    ) || fail "B-GW-03: TCP SOCKS5 port occupancy check failed (rc=$?)"
}

# ── 5. B-GW-04: EOF loop termination + non-TTY fail-fast ──────
test_eof_and_nontty() {
    local d="$case_root/eof"
    mkdir -p "$d"

    # Interactive CLI entry without TTY must fail fast with rc=1
    local rc=0 err_out=""
    err_out=$("$BASH" "$script_abs" </dev/null 2>&1) || rc=$?
    [ "$rc" -eq 1 ] || fail "B-GW-04: non-TTY interactive entry expected rc=1, got $rc"
    grep -qi 'TTY' <<< "$err_out" || fail "B-GW-04: non-TTY error should mention TTY (got: $err_out)"

    # Every interactive while-true / read function must exit immediately on EOF
    (
        WARP_DIR="$d"; WARP_CONF="$d/config"; WARP_KEYS="$d/keys.list"; WARP_LOG="$d/log"
        printf 'CONFIG_VERSION="5"\nMODE=""\nSOCKS_PORT="40000"\nBOT_TOKEN="123:abcdef"\nBOT_CHAT_ID="1"\nWARP_KEY_MODE_3XUI="free"\nWARP_KEY_MODE_AWG="free"\nACTIVE_KEY_NAME_3XUI=""\nACTIVE_KEY_NAME_AWG=""\n' > "$WARP_CONF"
        printf 'key-1|AAAA-BBBB-CCCC-DDDD|0\n' > "$WARP_KEYS"
        clear() { :; }
        command() {
            if [ "${1:-}" = "-v" ] && { [ "${2:-}" = "docker" ] || [ "${2:-}" = "x-ui" ]; }; then
                return 1
            fi
            builtin command "$@"
        }
        systemctl() { return 1; }
        is_warp_installed_3xui() { return 0; }
        is_warp_running_3xui() { return 1; }
        get_warp_status_3xui() { echo "Отключён"; }
        save_config_val() { :; }

        if detect_mode </dev/null >/dev/null 2>&1; then exit 11; fi
        if plus_enter_key </dev/null >/dev/null 2>&1; then exit 12; fi
        if plus_choose_key </dev/null >/dev/null 2>&1; then exit 13; fi
        MODE=both
        if plus_pick_subsystems </dev/null >/dev/null 2>&1; then exit 14; fi
        if change_port_3xui </dev/null >/dev/null 2>&1; then exit 15; fi

        awg_discover_containers() { AWG_ALL_CONTAINERS=(amnezia-awg amnezia-awg2); return 0; }
        docker() { return 1; }
        if awg_select_container </dev/null >/dev/null 2>&1; then exit 16; fi

        awg_select_container() { CONTAINER=amnezia-awg; return 0; }
        awg_parse_clients_table() { :; }
        awg_load_clients() {
            AWG_CLIENT_IPS=(10.8.0.2/32)
            AWG_CLIENT_KEYS=(AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=)
            AWG_SELECTED_KEYS=()
            return 0
        }
        if awg_toggle_clients_ssh </dev/null >/dev/null 2>&1; then exit 17; fi

        bot_menu </dev/null >/dev/null 2>&1 || exit 18
        plus_menu </dev/null >/dev/null 2>&1 || exit 19
        show_3xui_menu </dev/null >/dev/null 2>&1 || exit 20
        ( show_menu </dev/null >/dev/null 2>&1 ) || exit 21
    ) || fail "B-GW-04: EOF handling failed on interactive loop (rc=$?)"
}

# ── 6. B-GW-05: Fresh init_config schema v5 (no spurious .bak) & v4->v5 migration ──
test_config_schema_version() {
    local d="$case_root/cfg"
    mkdir -p "$d/fresh" "$d/v4"
    (
        WARP_DIR="$d/fresh"; WARP_CONF="$WARP_DIR/config"; WARP_KEYS="$WARP_DIR/keys.list"; WARP_LOG="$d/fresh.log"
        normalize_key_labels() { return 0; }
        init_config >/dev/null 2>&1
        grep -qx 'CONFIG_VERSION="5"' "$WARP_CONF" || exit 11
        local baks
        baks=$(ls "$WARP_DIR"/config.v*.bak 2>/dev/null || true)
        [ -z "$baks" ] || exit 12
    ) || fail "B-GW-05: fresh init_config wrote wrong CONFIG_VERSION or created spurious .bak (rc=$?)"

    (
        WARP_DIR="$d/v4"; WARP_CONF="$WARP_DIR/config"; WARP_KEYS="$WARP_DIR/keys.list"; WARP_LOG="$d/v4.log"
        printf 'CONFIG_VERSION="4"\nSOCKS_PORT="41111"\nMODE="3xui"\nWARP_KEY_MODE_AWG="free"\n' > "$WARP_CONF"
        normalize_key_labels() { return 0; }
        GOWARP_HEADLESS=1 init_config >/dev/null 2>&1
        grep -qx 'CONFIG_VERSION="5"' "$WARP_CONF" || exit 21
        grep -qx 'WARP_WANTED_3XUI="on"' "$WARP_CONF" || exit 22
        grep -qx 'SOCKS_PORT="41111"' "$WARP_CONF" || exit 23
        local baks
        baks=$(ls "$WARP_DIR"/config.v*.bak 2>/dev/null || true)
        [ -n "$baks" ] || exit 24
    ) || fail "B-GW-05: v4->v5 migration failed (rc=$?)"
}

# ── 7. B-GW-05: gowarp-bot.service migration (active+enabled & inactive) ──
test_legacy_bot_unit_migration() {
    local d="$case_root/botmig"
    mkdir -p "$d/active" "$d/inactive"

    # Active + enabled legacy unit
    (
        WARP_LOG="$d/active/log"
        GOWARP_BIN="/usr/local/bin/gowarp"
        BOT_SERVICE="$d/active/gowarp-bot.service"
        BOT_LEGACY_SERVICE="$d/active/warp-bot.service"
        printf '[Unit]\nDescription=Old\n' > "$BOT_LEGACY_SERVICE"
        : > "$d/active/events"
        systemctl() {
            printf '%s\n' "$*" >> "$d/active/events"
            case "${1:-}:${2:-}" in
                is-active:warp-bot.service) return 0 ;;
                is-enabled:warp-bot.service) return 0 ;;
            esac
            return 0
        }
        _migrate_legacy_warp_bot_unit
        [ ! -e "$BOT_LEGACY_SERVICE" ] || exit 11
        [ -f "$BOT_SERVICE" ] || exit 12
        grep -qxF 'ExecStart=/usr/local/bin/gowarp --bot-daemon' "$BOT_SERVICE" || exit 13
        grep -qx 'disable warp-bot.service' "$d/active/events" || exit 14
        grep -qx 'stop warp-bot.service' "$d/active/events" || exit 15
        grep -qx 'daemon-reload' "$d/active/events" || exit 16
        grep -qx 'enable gowarp-bot.service' "$d/active/events" || exit 17
        grep -qx 'start gowarp-bot.service' "$d/active/events" || exit 18
    ) || fail "B-GW-05: active legacy warp-bot.service migration failed (rc=$?)"

    # Inactive + disabled legacy unit -> migrated but NOT started/enabled
    (
        WARP_LOG="$d/inactive/log"
        GOWARP_BIN="/usr/local/bin/gowarp"
        BOT_SERVICE="$d/inactive/gowarp-bot.service"
        BOT_LEGACY_SERVICE="$d/inactive/warp-bot.service"
        printf '[Unit]\nDescription=Old\n' > "$BOT_LEGACY_SERVICE"
        : > "$d/inactive/events"
        systemctl() {
            printf '%s\n' "$*" >> "$d/inactive/events"
            case "${1:-}:${2:-}" in
                is-active:warp-bot.service) return 3 ;;
                is-enabled:warp-bot.service) return 1 ;;
            esac
            return 0
        }
        _migrate_legacy_warp_bot_unit
        [ ! -e "$BOT_LEGACY_SERVICE" ] || exit 21
        [ -f "$BOT_SERVICE" ] || exit 22
        grep -qx 'daemon-reload' "$d/inactive/events" || exit 23
        ! grep -qx 'start gowarp-bot.service' "$d/inactive/events" || exit 24
        ! grep -qx 'enable gowarp-bot.service' "$d/inactive/events" || exit 25
    ) || fail "B-GW-05: inactive legacy warp-bot.service migration failed (rc=$?)"
}

# ── 8. B-GW-05: .install-source written atomically on self_install_gowarp ──
test_install_source_writer() {
    local d="$case_root/instsrc"
    mkdir -p "$d"
    (
        WARP_DIR="$d/etc"
        GOWARP_BIN="$d/gowarp"
        local test_sha="0123456789abcdef0123456789abcdef01234567"
        local res
        res=$(GOWARP_BRANCH=main GOWARP_SHA="$test_sha" self_install_gowarp "$script_abs")
        [ "$res" = "installed" ] || exit 11
        [ -x "$GOWARP_BIN" ] || exit 12
        [ -f "$WARP_DIR/.install-source" ] || exit 13
        grep -qx 'branch=main' "$WARP_DIR/.install-source" || exit 14
        grep -qx 'repo=potap1978/go-all' "$WARP_DIR/.install-source" || exit 15
        grep -qx "sha=${test_sha}" "$WARP_DIR/.install-source" || exit 16
    ) || fail "B-GW-05: self_install_gowarp .install-source check failed (rc=$?)"
}

# ── 9. B-GW-05: NEIGHBOURS.md exists and documents required items ──
test_neighbours_doc() {
    local doc="$repo_dir/NEIGHBOURS.md"
    [ -f "$doc" ] || { fail "B-GW-05: NEIGHBOURS.md missing"; return; }
    grep -q '40000/tcp' "$doc" || fail "B-GW-05: NEIGHBOURS.md missing 40000/tcp"
    grep -q 'soft' "$doc" || fail "B-GW-05: NEIGHBOURS.md missing soft level"
    grep -q 'amnezia-awg' "$doc" || fail "B-GW-05: NEIGHBOURS.md missing amnezia-awg coexistence"
    grep -q 'goDNS pro' "$doc" || fail "B-GW-05: NEIGHBOURS.md missing goDNS pro shared warp-svc"
    grep -q 'warp-svc' "$doc" || fail "B-GW-05: NEIGHBOURS.md missing warp-svc"
    grep -q '.install-source' "$doc" || fail "B-GW-05: NEIGHBOURS.md missing .install-source"
    if grep -qE 'go(WARP|Amnezia|VLESS|DNS|Telegram|Kaskad)[[:space:]]+(PRO|Pro)\b' "$doc"; then
        fail "B-GW-05: NEIGHBOURS.md contains uppercase Pro/PRO"
    fi
}

# ── 10. B-GW-05: Headless --action=upgrade (match, mismatch, invalid branch, remote curl config) ──
test_headless_upgrade() {
    local d="$case_root/upg"
    mkdir -p "$d/bin" "$d/etc" "$d/sys" "$d/fakebin"

    # Candidate release file (2.5.4)
    cat > "$d/cand-2.5.4.sh" <<'EOF'
#!/bin/bash
WARP_VERSION="2.5.4"
echo "upgraded-ok"
EOF
    # Existing binary (2.5.2)
    cat > "$d/bin/gowarp" <<'EOF'
#!/bin/bash
WARP_VERSION="2.5.2"
echo "old-bin"
EOF
    chmod 755 "$d/bin/gowarp"

    # Mock systemctl in fakebin: warp-bot.service is active+enabled, gowarp-health.service is active, gowarp-awg-watch.service is inactive
    cat > "$d/fakebin/systemctl" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "$d/sys/events"
case "\$1:\$2" in
    is-active:warp-bot.service) exit 0 ;;
    is-enabled:warp-bot.service) exit 0 ;;
    is-active:gowarp-health.service) exit 0 ;;
    is-active:gowarp-awg-watch.service) exit 3 ;;
esac
exit 0
EOF
    chmod 755 "$d/fakebin/systemctl"

    # 10a: Version mismatch MUST reject BEFORE touching GOWARP_BIN
    local mismatch_out="" mrc=0
    mismatch_out=$(
        PATH="$d/fakebin:$PATH" \
        GOWARP_BIN="$d/bin/gowarp" \
        WARP_DIR="$d/etc" \
        WARP_LOG="$d/log" \
        BOT_SERVICE="$d/sys/gowarp-bot.service" \
        BOT_LEGACY_SERVICE="$d/sys/warp-bot.service" \
        HEALTH_SERVICE="$d/sys/gowarp-health.service" \
        AWG_WATCH_SERVICE="$d/sys/gowarp-awg-watch.service" \
        GOWARP_UPGRADE_LOCAL_FILE="$d/cand-2.5.4.sh" \
        "$BASH" "$script_abs" --action=upgrade --expect-version=2.5.9 --branch=main --json 2>/dev/null
    ) || mrc=$?
    [ "$mrc" -ne 0 ] || fail "B-GW-05: version mismatch returned rc=0"
    [ "$(printf '%s\n' "$mismatch_out" | wc -l | tr -d ' ')" = "1" ] || fail "B-GW-05: mismatch output not single-line JSON"
    assert_eq "$(printf '%s' "$mismatch_out" | jq -r '.status')" "error" "B-GW-05: mismatch status"
    assert_eq "$(printf '%s' "$mismatch_out" | jq -r '.code')" "version_mismatch" "B-GW-05: mismatch code"
    grep -q 'WARP_VERSION="2.5.2"' "$d/bin/gowarp" || fail "B-GW-05: version mismatch modified GOWARP_BIN!"

    # 10b: Invalid branch rejected
    local brc=0 badbr_out=""
    badbr_out=$(
        GOWARP_BIN="$d/bin/gowarp" \
        WARP_DIR="$d/etc" \
        WARP_LOG="$d/log" \
        GOWARP_UPGRADE_LOCAL_FILE="$d/cand-2.5.4.sh" \
        "$BASH" "$script_abs" --action=upgrade --branch="../evil" --json 2>/dev/null
    ) || brc=$?
    [ "$brc" -ne 0 ] || fail "B-GW-05: invalid branch returned rc=0"
    assert_eq "$(printf '%s' "$badbr_out" | jq -r '.code')" "invalid_branch" "B-GW-05: invalid branch code"

    # 10c: Missing #!/bin/bash shebang rejected
    printf 'WARP_VERSION="2.5.4"\n' > "$d/bad-shebang.sh"
    local src=0 badsh_out=""
    badsh_out=$(
        GOWARP_BIN="$d/bin/gowarp" \
        WARP_DIR="$d/etc" \
        WARP_LOG="$d/log" \
        GOWARP_UPGRADE_LOCAL_FILE="$d/bad-shebang.sh" \
        "$BASH" "$script_abs" --action=upgrade --expect-version=2.5.4 --branch=main --json 2>/dev/null
    ) || src=$?
    [ "$src" -ne 0 ] || fail "B-GW-05: missing shebang returned rc=0"
    assert_eq "$(printf '%s' "$badsh_out" | jq -r '.code')" "invalid_artifact" "B-GW-05: missing shebang code"

    # 10d: Matching upgrade succeeds atomically, migrates v4 config & legacy warp-bot.service, restarts active health unit
    printf 'CONFIG_VERSION="4"\nSOCKS_PORT="40000"\nMODE="3xui"\nWARP_KEY_MODE_AWG="free"\n' > "$d/etc/config"
    printf '[Unit]\nDescription=Legacy\n' > "$d/sys/warp-bot.service"
    : > "$d/sys/events"
    local ok_out="" orc=0
    local test_sha="abcdef0123456789abcdef0123456789abcdef01"
    ok_out=$(
        PATH="$d/fakebin:$PATH" \
        GOWARP_BIN="$d/bin/gowarp" \
        WARP_DIR="$d/etc" \
        WARP_LOG="$d/log" \
        BOT_SERVICE="$d/sys/gowarp-bot.service" \
        BOT_LEGACY_SERVICE="$d/sys/warp-bot.service" \
        HEALTH_SERVICE="$d/sys/gowarp-health.service" \
        AWG_WATCH_SERVICE="$d/sys/gowarp-awg-watch.service" \
        GOWARP_SHA="$test_sha" \
        GOWARP_UPGRADE_LOCAL_FILE="$d/cand-2.5.4.sh" \
        "$BASH" "$script_abs" --action=upgrade --expect-version=2.5.4 --branch=main --json 2>/dev/null
    ) || orc=$?
    [ "$orc" -eq 0 ] || fail "B-GW-05: matching upgrade failed (rc=$orc, out=$ok_out)"
    [ "$(printf '%s\n' "$ok_out" | wc -l | tr -d ' ')" = "1" ] || fail "B-GW-05: success output not single-line JSON"
    assert_eq "$(printf '%s' "$ok_out" | jq -r '.status')" "success" "B-GW-05: upgrade status"
    assert_eq "$(printf '%s' "$ok_out" | jq -r '.contract')" "1" "B-GW-05: upgrade contract"
    assert_eq "$(printf '%s' "$ok_out" | jq -r '.product')" "gowarp" "B-GW-05: upgrade product"
    assert_eq "$(printf '%s' "$ok_out" | jq -r '.branch')" "main" "B-GW-05: upgrade branch"
    assert_eq "$(printf '%s' "$ok_out" | jq -r '.installed_version')" "2.5.4" "B-GW-05: upgrade installed_version"
    grep -q 'WARP_VERSION="2.5.4"' "$d/bin/gowarp" || fail "B-GW-05: GOWARP_BIN not updated"
    [ "$(file_mode "$d/bin/gowarp")" = "755" ] || fail "B-GW-05: GOWARP_BIN mode not 0755"
    grep -qx 'branch=main' "$d/etc/.install-source" || fail "B-GW-05: .install-source missing branch"
    grep -qx 'repo=potap1978/go-all' "$d/etc/.install-source" || fail "B-GW-05: .install-source missing repo"
    grep -qx "sha=${test_sha}" "$d/etc/.install-source" || fail "B-GW-05: .install-source missing sha"
    grep -qx 'CONFIG_VERSION="5"' "$d/etc/config" || fail "B-GW-05: upgrade did not migrate config v4->v5"
    [ ! -e "$d/sys/warp-bot.service" ] && [ -f "$d/sys/gowarp-bot.service" ] || fail "B-GW-05: upgrade did not migrate legacy warp-bot.service"
    grep -qx 'restart gowarp-health.service' "$d/sys/events" || fail "B-GW-05: upgrade did not restart active gowarp-health"
    ! grep -qx 'restart gowarp-awg-watch.service' "$d/sys/events" || fail "B-GW-05: upgrade restarted inactive gowarp-awg-watch"

    # 10e: Remote GitHub API SHA resolution + 0600 curl --config (zero GH_TOKEN in argv)
    local rdir="$d/remote"
    mkdir -p "$rdir/bin" "$rdir/etc" "$rdir/fakebin"
    printf 'ghp_SECRET_UPGRADE_TOKEN_999\n' > "$rdir/token"
    chmod 600 "$rdir/token"
    cat > "$rdir/fakebin/curl" <<EOF
#!/usr/bin/env bash
cfg="" out=""
for a in "\$@"; do
    case "\$a" in *ghp_SECRET_UPGRADE_TOKEN_999*) echo "TOKEN_LEAK" > "$rdir/leak"; exit 99 ;; esac
done
while [ "\$#" -gt 0 ]; do
    case "\$1" in
        --config) cfg="\$2"; shift 2 ;;
        -o) out="\$2"; shift 2 ;;
        *) shift ;;
    esac
done
[ -n "\$cfg" ] && [ -f "\$cfg" ] || exit 98
mode=\$(stat -f '%Lp' "\$cfg" 2>/dev/null || stat -c '%a' "\$cfg" 2>/dev/null)
[ "\$mode" = "600" ] || { echo "BAD_MODE=\$mode" > "$rdir/leak"; exit 97; }
grep -q 'Authorization: Bearer ghp_SECRET_UPGRADE_TOKEN_999' "\$cfg" || { echo "NO_AUTH" > "$rdir/leak"; exit 96; }
url=\$(sed -nE 's/^url = "([^"]+)"/\1/p' "\$cfg")
printf '%s\n' "\$url" >> "$rdir/urls"
case "\$url" in
    https://api.github.com/repos/potap1978/go-all/commits/main)
        printf '1111222233334444555566667777888899990000\n' ;;
    https://raw.githubusercontent.com/potap1978/go-all/1111222233334444555566667777888899990000/warp.sh)
        cp -f "$d/cand-2.5.4.sh" "\$out" ;;
    *) exit 95 ;;
esac
EOF
    chmod 755 "$rdir/fakebin/curl"
    local rem_out="" rrc=0
    rem_out=$(
        PATH="$rdir/fakebin:$PATH" \
        GOWARP_TEST=1 \
        GOWARP_TOKEN_FILE="$rdir/token" \
        GOWARP_BIN="$rdir/bin/gowarp" \
        WARP_DIR="$rdir/etc" \
        WARP_LOG="$rdir/log" \
        BOT_SERVICE="$rdir/gowarp-bot.service" \
        BOT_LEGACY_SERVICE="$rdir/warp-bot.service" \
        HEALTH_SERVICE="$rdir/gowarp-health.service" \
        AWG_WATCH_SERVICE="$rdir/gowarp-awg-watch.service" \
        "$BASH" "$script_abs" --action=upgrade --expect-version=2.5.4 --json 2>/dev/null
    ) || rrc=$?
    [ "$rrc" -eq 0 ] || fail "B-GW-05: remote SHA upgrade failed (rc=$rrc, out=$rem_out)"
    [ ! -e "$rdir/leak" ] || fail "B-GW-05: remote curl leaked token or used wrong config mode ($(cat "$rdir/leak"))"
    grep -qx 'https://api.github.com/repos/potap1978/go-all/commits/main' "$rdir/urls" || fail "B-GW-05: did not resolve SHA via GitHub API"
    grep -qx 'https://raw.githubusercontent.com/potap1978/go-all/1111222233334444555566667777888899990000/warp.sh' "$rdir/urls" || fail "B-GW-05: did not fetch raw warp.sh by resolved SHA"
    grep -qx 'sha=1111222233334444555566667777888899990000' "$rdir/etc/.install-source" || fail "B-GW-05: remote upgrade did not persist resolved SHA in .install-source"
}

test_license_key_env_and_fallback
test_tg_curl_no_argv_secret
test_safe_os_release
test_tcp_port_check
test_eof_and_nontty
test_config_schema_version
test_legacy_bot_unit_migration
test_install_source_writer
test_neighbours_doc
test_headless_upgrade

if [ "$failures" -ne 0 ]; then
    exit 1
fi

printf 'release_253_checks: OK (B-GW-01..B-GW-05)\n'
