#!/usr/bin/env bash
# Selftest for goKaskad pro 2.13.4: systemd teardown order in full_uninstall and
# egress_probe_remove (timer before its oneshot, egress units before the binary,
# unconditional disable --now, reset-failed after daemon-reload).
# Runs fully offline: systemctl, ip, pkill, iptables, ufw and rm are mocked; nothing
# outside a temporary directory is touched.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
S="$ROOT/install.sh"
PASS=0
FAIL=0

ok() { PASS=$((PASS + 1)); printf '  PASS %s\n' "$1"; }
no() { FAIL=$((FAIL + 1)); printf '  FAIL %s%s\n' "$1" "${2:+ — $2}" >&2; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/kaskad2134.XXXXXX")"
trap 'command rm -rf "$TMP"' EXIT

echo "── 1. static checks (2.13.4, docs) ──"
bash -n "$S" && ok "bash -n install.sh" || no "bash -n install.sh"
grep -qx 'KASKAD_VERSION="2.13.4"' "$S" && ok "KASKAD_VERSION=2.13.4" || no "KASKAD_VERSION!=2.13.4"
head -n 1 "$ROOT/README.md" | grep -qx '# goKaskad pro v2.13.4' \
    && grep -q '\*\*2\.13\.4 —' "$ROOT/README.md" && grep -q 'EN (`2.13.4`):' "$ROOT/README.md" \
    && ok "README.md header and 2.13.4 RU/EN changelog" || no "README.md check failed"
grep -q 'KASKAD_VERSION="2.13.4"' "$ROOT/NEIGHBOURS.md" && grep -q 'kaskad-egress-probe.service' "$ROOT/NEIGHBOURS.md" \
    && ok "NEIGHBOURS.md version and egress probe units" || no "NEIGHBOURS.md check failed"
# The guard on is-active before disable must be gone from full_uninstall.
fu_body=$(awk '/^full_uninstall\(\) \{/{f=1} f{print} f&&/^\}/{exit}' "$S")
! grep -qE 'is-active[[:space:]]+kaskad-(bot|monitor)' <<<"$fu_body" \
    && ok "full_uninstall does not gate disable behind is-active" || no "is-active gate still in full_uninstall"

# Source library mode
KASKAD_DIR="$TMP/etc/kaskad"
KASKAD_CONF="$KASKAD_DIR/config"
KASKAD_LOG="$TMP/kaskad.log"
MONITOR_DIR="$KASKAD_DIR/monitors"
ALIASES_FILE="$KASKAD_DIR/aliases"
BOT_STATE_DIR="$KASKAD_DIR/bot_state"
# shellcheck disable=SC1090
source "$S" --lib
set +e   # the sourced script may reset shell options; drive checks explicitly below
KASKAD_DIR="$TMP/etc/kaskad"
KASKAD_CONF="$KASKAD_DIR/config"
KASKAD_LOG="$TMP/kaskad.log"
MONITOR_DIR="$KASKAD_DIR/monitors"
ALIASES_FILE="$KASKAD_DIR/aliases"
BOT_STATE_DIR="$KASKAD_DIR/bot_state"
EGRESS_DIR="$KASKAD_DIR/egress"
EGRESS_LOSS="$EGRESS_DIR/loss.log"
BOT_PID_FILE="$TMP/bot.pid"
MONITOR_PID_FILE="$TMP/monitor.pid"
init_config

EV="$TMP/events.log"
mkdir -p "$TMP/bin"
# systemctl: every unit is "inactive" (rc 3) — the case where the old code skipped disable.
cat > "$TMP/bin/systemctl" <<MOCK
#!/usr/bin/env bash
printf 'systemctl %s\n' "\$*" >> "$EV"
case "\$1" in is-active|is-enabled) exit 3 ;; esac
exit 0
MOCK
cat > "$TMP/bin/ip" <<MOCK
#!/usr/bin/env bash
case "\$*" in
  "-o link show") echo '7: kawg0: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420 qdisc noqueue state UNKNOWN' ;;
  "link del "*) printf 'ip %s\n' "\$*" >> "$EV" ;;
  "rule del "*) exit 1 ;;
esac
exit 0
MOCK
cat > "$TMP/bin/pkill" <<MOCK
#!/usr/bin/env bash
printf 'pkill %s\n' "\$*" >> "$EV"
exit 0
MOCK
for b in iptables ufw clear; do printf '#!/usr/bin/env bash\nexit 0\n' > "$TMP/bin/$b"; done
chmod +x "$TMP/bin/"*
ORIG_PATH="$PATH"
export PATH="$TMP/bin:$ORIG_PATH"

# rm: log every call; only paths inside $TMP are really deleted.
rm() {
    local a; printf 'rm %s\n' "$*" >> "$EV"
    for a in "$@"; do
        case "$a" in -*) ;; "$TMP"/*) command rm -rf -- "$a" ;; esac
    done
    return 0
}
flush_all_kaskad_rules() { :; }
save_iptables() { :; }

line_of() { grep -nF -- "$1" "$EV" | head -1 | cut -d: -f1; }
before() {  # before <first> <second> — both present and in this order
    local a b; a=$(line_of "$1"); b=$(line_of "$2")
    [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]
}

echo "── 2. egress_probe_remove: timer → service → rm → daemon-reload → reset-failed ──"
: > "$EV"
mkdir -p "$EGRESS_DIR"; : > "$EGRESS_LOSS"
egress_probe_remove
before "systemctl disable --now kaskad-egress-probe.timer" "systemctl stop kaskad-egress-probe.service" \
    && ok "probe timer disabled before its oneshot is stopped" || no "probe timer/service order" "$(cat "$EV")"
before "systemctl stop kaskad-egress-probe.service" "rm -f /etc/systemd/system/kaskad-egress-probe.service" \
    && ok "in-flight probe stopped before unit files are removed" || no "probe stop before rm"
before "systemctl daemon-reload" "systemctl reset-failed kaskad-egress-probe.service kaskad-egress-probe.timer" \
    && ok "reset-failed on probe .service and .timer after daemon-reload" || no "probe reset-failed"
[ ! -e "$EGRESS_LOSS" ] && ok "loss log removed" || no "loss log still present"

echo "── 3. full_uninstall: egress first, unconditional disable --now, reset-failed ──"
: > "$EV"
mkdir -p "$KASKAD_DIR"
WORDS=("УДАЛИТЬ" "СТЕРЕТЬ" "СНЕСТИ" "УНИЧТОЖИТЬ" "ПРОЩАЙ")
(
    RANDOM=2134; idx=$((RANDOM % ${#WORDS[@]})); RANDOM=2134
    # No pipe: a pipeline runs the function in a forked subshell, which reseeds RANDOM.
    full_uninstall >"$TMP/fu.out" 2>&1 <<<"$(printf 'y\n%s\n' "${WORDS[$idx]}")"
)
rc=$?
[ "$rc" -eq 0 ] && grep -qF "rm -f /usr/local/bin/gokaskad" "$EV" \
    && ok "full_uninstall ran to the end (confirmation accepted)" || no "full_uninstall did not complete" "rc=$rc"
for u in "kaskad-egress-probe.timer" ; do
    before "systemctl disable --now $u" "rm -rf $KASKAD_DIR" && before "systemctl disable --now $u" "rm -f /usr/local/bin/gokaskad" \
        && ok "$u disabled before \$KASKAD_DIR and gokaskad are deleted" || no "$u order" "$(cat "$EV")"
done
before "systemctl disable --now kaskad-egress-probe.timer" "systemctl stop kaskad-egress-probe.service" \
    && before "systemctl stop kaskad-egress-probe.service" "rm -f /usr/local/bin/gokaskad" \
    && ok "probe timer → probe oneshot → binary removal" || no "probe service order"
before "systemctl disable --now kaskad-egress.service" "rm -f /usr/local/bin/gokaskad" \
    && ok "kaskad-egress.service disabled before binary removal" || no "kaskad-egress order"
before "ip link del kawg0" "rm -rf $KASKAD_DIR" \
    && ok "AmneziaWG leg kawg0 torn down before \$KASKAD_DIR removal" || no "kawg teardown"
grep -qF "rm -f /etc/systemd/system/kaskad-egress-probe.timer /etc/systemd/system/kaskad-egress-probe.service /etc/systemd/system/kaskad-egress.service" "$EV" \
    && ok "egress unit files removed" || no "egress unit files not removed"
grep -qF "systemctl disable --now kaskad-bot.service" "$EV" && grep -qF "systemctl disable --now kaskad-monitor.service" "$EV" \
    && ok "bot and monitor disabled even when is-active reports inactive" || no "bot/monitor disable skipped"
! grep -qE '^systemctl is-active kaskad-(bot|monitor)' "$EV" \
    && ok "no is-active gate on bot/monitor" || no "is-active still queried"
last_reload=$(grep -nF "systemctl daemon-reload" "$EV" | tail -1 | cut -d: -f1)
rf=$(grep -nF "systemctl reset-failed kaskad-bot.service kaskad-monitor.service kaskad-egress.service kaskad-egress-probe.service kaskad-egress-probe.timer" "$EV" | tail -1 | cut -d: -f1)
[ -n "$rf" ] && [ -n "$last_reload" ] && [ "$last_reload" -lt "$rf" ] \
    && ok "reset-failed on all five kaskad units after daemon-reload" || no "reset-failed missing or before daemon-reload"
before "systemctl reset-failed kaskad-bot.service" "rm -rf $KASKAD_DIR" \
    && ok "units are fully gone before configuration removal" || no "reset-failed after config removal"

export PATH="$ORIG_PATH"
echo "────────────────────────────"
printf '  PASS=%d  FAIL=%d\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
