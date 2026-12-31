#!/usr/bin/env bash
# Selftest for goKaskad pro 2.13.3 surgical hotfix (B-GK-02, B-GK-03, B-GK-04, B-GK-05).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
S="$ROOT/install.sh"
PASS=0
FAIL=0

ok() { PASS=$((PASS + 1)); printf '  PASS %s\n' "$1"; }
no() { FAIL=$((FAIL + 1)); printf '  FAIL %s%s\n' "$1" "${2:+ — $2}" >&2; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/kaskad2133.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

echo "── 1. static checks (2.13.3, pipefail, zero BOT_TOKEN argv, zero ANSI read -p, docs) ──"
bash -n "$S" && ok "bash -n install.sh" || no "bash -n install.sh"
grep -qxE 'KASKAD_VERSION="2\.13\.([3-9]|[1-9][0-9])"' "$S" && ok "KASKAD_VERSION>=2.13.3" || no "KASKAD_VERSION<2.13.3"
! grep -Ev '^[[:space:]]*#' "$S" | grep -qE 'head[[:space:]].*\|[[:space:]]*grep' \
    && ok "zero head | grep pipelines in install.sh" || no "head | grep still present"
! grep -Ev '^[[:space:]]*#' "$S" | grep -qF 'bot${BOT_TOKEN' \
    && ok "zero BOT_TOKEN in curl argv" || no "BOT_TOKEN in curl argv"
! grep -Ev '^[[:space:]]*#' "$S" | grep -qE 'read [^;#]*-p [^;#]*(\\033|\$\{(RED|GREEN|YELLOW|CYAN|MAGENTA|WHITE|BLUE|NC)\})' \
    && ok "zero ANSI escapes in read -p" || no "ANSI escapes in read -p"
! grep -Ev '^[[:space:]]*#' "$S" | grep -qE '(^|[[:space:];])(\.|source)[[:space:]]+.*os-release' \
    && ok "never sources /etc/os-release" || no "/etc/os-release sourced"
[ -f "$ROOT/NEIGHBOURS.md" ] && grep -q 'must' "$ROOT/NEIGHBOURS.md" && grep -q 'soft' "$ROOT/NEIGHBOURS.md" && grep -q 'info' "$ROOT/NEIGHBOURS.md" \
    && ! grep -qE 'Kaskad PRO|goAmnezia Pro|goVLESS Pro' "$ROOT/NEIGHBOURS.md" \
    && ok "NEIGHBOURS.md has 3-level port table and lowercase pro" || no "NEIGHBOURS.md check failed"
head -n 1 "$ROOT/README.md" | grep -qxE '# goKaskad pro v2\.13\.([3-9]|[1-9][0-9])' \
    && grep -q '\*\*2\.13\.3 —' "$ROOT/README.md" && grep -q 'EN (`2.13.3`):' "$ROOT/README.md" \
    && ! grep -qE 'Kaskad PRO|goAmnezia Pro|goVLESS Pro' "$ROOT/README.md" \
    && ok "README.md header, 2.13.3 RU/EN changelog, and lowercase pro" || no "README.md check failed"

# Source library mode
KASKAD_DIR="$TMP/etc/kaskad"
KASKAD_CONF="$KASKAD_DIR/config"
KASKAD_LOG="$TMP/kaskad.log"
MONITOR_DIR="$KASKAD_DIR/monitors"
ALIASES_FILE="$KASKAD_DIR/aliases"
BOT_STATE_DIR="$KASKAD_DIR/bot_state"
# shellcheck disable=SC1090
source "$S" --lib
KASKAD_DIR="$TMP/etc/kaskad"
KASKAD_CONF="$KASKAD_DIR/config"
KASKAD_LOG="$TMP/kaskad.log"
MONITOR_DIR="$KASKAD_DIR/monitors"
ALIASES_FILE="$KASKAD_DIR/aliases"
BOT_STATE_DIR="$KASKAD_DIR/bot_state"
init_config

echo "── 2. _is_bash_shebang (pipe-free under set -o pipefail) ──"
printf '#!/bin/bash\necho hi\n' > "$TMP/good.sh"
printf '<html>404</html>\n' > "$TMP/bad.sh"
_is_bash_shebang "$TMP/good.sh" && ok "_is_bash_shebang accepts #!/bin/bash" || no "_is_bash_shebang good.sh"
! _is_bash_shebang "$TMP/bad.sh" && ok "_is_bash_shebang rejects non-bash file" || no "_is_bash_shebang bad.sh"

echo "── 3. check_os_arch (safe line-by-line /etc/os-release parser) ──"
PWN="$TMP/pwned"
cat > "$TMP/os_u2204" <<EOF
ID=ubuntu
VERSION_ID="22.04"
PRETTY_NAME="\$(touch $PWN)"
EOF
KASKAD_OS_RELEASE="$TMP/os_u2204" KASKAD_UNAME_M="x86_64" check_os_arch 2>/dev/null \
    && [ ! -e "$PWN" ] && ok "Ubuntu 22.04 x86_64 accepted without executing metacharacters" || no "Ubuntu 22.04 check"
printf 'ID=debian\nVERSION_ID="12"\n' > "$TMP/os_d12"
KASKAD_OS_RELEASE="$TMP/os_d12" KASKAD_UNAME_M="aarch64" check_os_arch 2>/dev/null \
    && ok "Debian 12 aarch64 accepted" || no "Debian 12 aarch64"
printf 'ID=ubuntu\nVERSION_ID="20.04"\n' > "$TMP/os_u2004"
! KASKAD_OS_RELEASE="$TMP/os_u2004" KASKAD_UNAME_M="x86_64" check_os_arch 2>/dev/null \
    && ok "Ubuntu 20.04 rejected" || no "Ubuntu 20.04 should fail"
printf 'ID=debian\nVERSION_ID="11"\n' > "$TMP/os_d11"
! KASKAD_OS_RELEASE="$TMP/os_d11" KASKAD_UNAME_M="x86_64" check_os_arch 2>/dev/null \
    && ok "Debian 11 rejected" || no "Debian 11 should fail"
! KASKAD_OS_RELEASE="$TMP/os_u2204" KASKAD_UNAME_M="armv7l" check_os_arch 2>/dev/null \
    && ok "armv7l rejected" || no "armv7l should fail"

echo "── 4. _tg_curl & kaskad_resolve_sha (zero secrets in argv, SHA resolution & fallback) ──"
mkdir -p "$TMP/bin"
ARGV_LOG="$TMP/curl_argv.log"
CFG_LOG="$TMP/curl_cfg.log"
URL_LOG="$TMP/curl_url.log"
SHA40="0123456789abcdef0123456789abcdef01234567"
cat > "$TMP/bin/curl" <<MOCK
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "$ARGV_LOG"
cfg="" url="" out=""
while [ \$# -gt 0 ]; do
  case "\$1" in
    --config|-K) cfg="\$2"; shift 2 ;;
    -o) out="\$2"; shift 2 ;;
    -w|-H|-X|-d|--max-time|--connect-timeout|--proto-redir) shift 2 ;;
    http://*|https://*) url="\$1"; shift ;;
    *) shift ;;
  esac
done
if [ -n "\$cfg" ] && [ -f "\$cfg" ]; then
  cat "\$cfg" >> "$CFG_LOG"
  u=\$(sed -n 's/^url = "\(.*\)"$/\1/p' "\$cfg" | head -1)
  [ -n "\$u" ] && url="\$u"
fi
printf '%s\n' "\$url" >> "$URL_LOG"
case "\$url" in
  https://api.github.com/repos/*/commits/*)
    [ -f "$TMP/api_fail" ] && exit 22
    printf '%s' "$SHA40"; exit 0 ;;
  https://api.telegram.org/*)
    printf '{"ok":true}'; exit 0 ;;
  *)
    [ -n "\$out" ] && printf '#!/bin/bash\nKASKAD_VERSION="2.13.3"\nesac\n' > "\$out"
    exit 0 ;;
esac
MOCK
chmod +x "$TMP/bin/curl"
ORIG_PATH="$PATH"
export PATH="$TMP/bin:$ORIG_PATH"

BOT_TOKEN="999888777:AAH_SUPER_SECRET_BOT_TOKEN"
BOT_PROXY="socks5h://user:pass@127.0.0.1:10808"
resp=$(tg_api "sendMessage" '{"chat_id":1,"text":"hi"}')
[ "$resp" = '{"ok":true}' ] && ok "tg_api succeeded via --config" || no "tg_api response" "$resp"
! grep -q "AAH_SUPER_SECRET_BOT_TOKEN" "$ARGV_LOG" && ! grep -q "user:pass" "$ARGV_LOG" \
    && ok "BOT_TOKEN and BOT_PROXY never appear in curl argv" || no "secret leaked in curl argv"
grep -q 'url = "https://api.telegram.org/bot999888777:AAH_SUPER_SECRET_BOT_TOKEN/sendMessage"' "$CFG_LOG" \
    && ok "curl --config received escaped Telegram URL" || no "curl --config URL missing"

got_sha=$(GH_TOKEN="ghp_TOPSECRETGHKEY123" kaskad_resolve_sha "potap1978/go-all" "main")
[ "$got_sha" = "$SHA40" ] && ok "kaskad_resolve_sha resolved 40-hex SHA" || no "kaskad_resolve_sha" "$got_sha"
! grep -q "ghp_TOPSECRETGHKEY123" "$ARGV_LOG" && ok "GH_TOKEN never in curl argv" || no "GH_TOKEN in argv"

touch "$TMP/api_fail"
! kaskad_resolve_sha "potap1978/go-all" "main" "" && ok "kaskad_resolve_sha returns 1 on API failure for branch fallback" || no "API failure should return 1"

echo "── 5. write_install_source & kaskad_port_busy (TCP vs UDP separation) ──"
write_install_source "main" "$SHA40"
grep -qx "branch=main" "$KASKAD_DIR/.install-source" \
    && grep -qx "sha=$SHA40" "$KASKAD_DIR/.install-source" \
    && grep -qx "repo=potap1978/go-all" "$KASKAD_DIR/.install-source" \
    && grep -q "KASKAD_COMMIT=\"$SHA40\"" "$KASKAD_CONF" \
    && ok "write_install_source writes .install-source and KASKAD_COMMIT" || no "write_install_source failed"

cat > "$TMP/bin/iptables" <<'MOCK'
#!/usr/bin/env bash
if [ "$*" = "-t nat -S PREROUTING" ]; then
  echo "-A PREROUTING -p tcp -m tcp --dport 8443 -m comment --comment kaskad:8443:tcp -j DNAT --to-destination 198.51.100.2:8443"
fi
exit 0
MOCK
cat > "$TMP/bin/ss" <<'MOCK'
#!/usr/bin/env bash
case "$*" in
  *-lnt*)
    echo 'LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=100,fd=6))'
    echo 'LISTEN 0 128 127.0.0.1:10808 0.0.0.0:* users:(("xray",pid=101,fd=7))'
    echo 'LISTEN 0 128 0.0.0.0:8443 0.0.0.0:* users:(("old",pid=102,fd=8))' ;;
  *-lnu*)
    echo 'UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=50,fd=13))' ;;
esac
exit 0
MOCK
cat > "$TMP/bin/docker" <<'MOCK'
#!/usr/bin/env bash
echo -e "amnezia-awg1\t0.0.0.0:443->443/udp, [::]:443->443/udp"
exit 0
MOCK
chmod +x "$TMP/bin/iptables" "$TMP/bin/ss" "$TMP/bin/docker"

kaskad_port_busy tcp 443 && ok "busy tcp/443 detected (nginx)" || no "tcp/443 should be busy"
! kaskad_port_busy tcp 10808 && ok "loopback 127.0.0.1:10808 ignored for external DNAT" || no "loopback 10808 false positive"
kaskad_port_busy udp 443 && ok "Docker container amnezia-awg1 on udp/443 detected" || no "Docker udp/443 should be busy"
! kaskad_port_busy udp 51820 && ok "free udp/51820 allowed (busy tcp/443 does not block UDP)" || no "udp/51820 false positive"
! kaskad_port_busy tcp 8443 && ok "existing kaskad:8443:tcp rule allowed to update itself" || no "own kaskad rule blocked"

echo "────────────────────────────"
printf '  PASS=%d  FAIL=%d\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
