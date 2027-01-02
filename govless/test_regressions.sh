#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# Lightweight source-level regressions for bugs caught during AI-duo review.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

pass() { printf '[PASS] %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1" >&2; exit 1; }

for script in bootstrap.sh install.sh govless.sh lib/common.sh lib/i18n.sh \
    lib/xui.sh lib/xui_api.sh lib/website.sh lib/mode_switch.sh \
    lib/reality_domains.sh lib/templates_catalog.sh lib/keyinstall.sh; do
    bash -n "$script" || fail "syntax: $script"
done
pass "bash syntax for critical shell files"

# Bug #1 from 045 audit: backup_no_files + restore_pick keys must exist
for key in backup_no_files restore_pick; do
    grep -q "I18N\[$key\]" lib/lang/ru.sh && \
    grep -q "I18N\[$key\]" lib/lang/en.sh || \
        fail "$key i18n key missing — restore menu would render blank"
done
pass "backup_no_files + restore_pick i18n keys present"

# bridge 050: Lite Mini App must be fully functional via UNIX-socket RPC proxy
# Previous gate (Codex 049 P1) was reverted: Lite now has its own
# /opt/govless/webapp/server.py that serves static AND proxies /api/rpc
# into govlessctl.sock. So MenuButtonWebApp is enabled for any tunnel URL,
# not just Pro. Regression below pins the proxy in place so a careless
# revert can't silently break Lite Mini App again.

# 1. server.py exists with the right defaults (stdlib only, no aiohttp dep).
grep -q "DEFAULT_SOCK = \"/run/govlessctl.sock\"" phase-a/webapp/server.py || \
    fail "phase-a/webapp/server.py missing — Lite Mini App needs the RPC proxy"
grep -q "class UnixHTTPConnection" phase-a/webapp/server.py || \
    fail "phase-a/webapp/server.py must implement UNIX-socket HTTP client"
grep -qE '(self\.path|urlsplit\(self\.path\)\.path) == "/api/rpc"' phase-a/webapp/server.py || \
    fail "phase-a/webapp/server.py must route POST /api/rpc into the daemon"
grep -qE '(self\.path|urlsplit\(self\.path\)\.path) == "/api/healthz"' phase-a/webapp/server.py || \
    fail "phase-a/webapp/server.py must route GET /api/healthz into the daemon"
pass "phase-a/webapp/server.py implements static + /api/rpc + /api/healthz"

grep -F 'GOVLESS_BACKEND_HEALTH_URL:-http://127.0.0.1:8443/api/healthz' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null || \
    fail "Lite tunnel health-check must probe RPC-aware backend /api/healthz, not static /healthz"
grep -F '${TUNNEL_URL%/}/api/healthz' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null || \
    fail "Lite tunnel health-check must probe public /api/healthz through the tunnel"
pass "Lite tunnel health-check verifies daemon-backed /api/healthz"

# 2. systemd unit launches server.py, NOT plain `python3 -m http.server`.
grep -q "python3 /opt/govless/webapp/server.py" phase-a/systemd/webapp-frontend.service || \
    fail "webapp-frontend.service must launch server.py (Lite RPC proxy)"
! grep -q "python3 -m http.server" phase-a/systemd/webapp-frontend.service || \
    fail "webapp-frontend.service still references plain http.server (RPC will 404 in Lite)"
pass "webapp-frontend.service launches the RPC-aware server.py"

# 3. tunnel.url_get still returns source — informational, used by logging
# and the watcher's "Tunnel URL updated (quick)" admin notification.
grep -qE '"source":\s*"(pro|named|quick|none)"' phase-a/govlessctl/methods.py || \
    fail "tunnel_url_get must return source so logs can distinguish quick/named/pro"
pass "tunnel_url_get returns source discriminator"

# 4. webapp.py must NOT gate the menu button on source==pro (post-050 revert).
! grep -qE 'url_info\[1\][[:space:]]*==[[:space:]]*"pro"' phase-a/bot/handlers/webapp.py || \
    fail "webapp.py still gates MenuButtonWebApp on source==pro — revert per bridge 050"
pass "WebApp menu button no longer gated on Pro (Lite serves /api/rpc via server.py)"

# 067 P1: govlessctl must not cache an empty /etc/govless/bot.env forever.
# Fresh install starts govlessctl before BOT_TOKEN is filled; WebApp auth must
# see the token once the operator edits bot.env, without requiring a hidden
# govlessctl restart.
PYTHONPATH=phase-a python3 - <<'PY' || fail "govlessctl bot.env cache must reload after token edits"
import os
import sys
import tempfile
import time
import types

from govlessctl.auth import BotEnvCache

# test_regressions.sh must run on a clean dev box without Phase-A pip deps.
# Methods only needs its bot_env loader here, so stub aiohttp before import.
sys.modules.setdefault("aiohttp", types.ModuleType("aiohttp"))
from govlessctl.methods import Methods

with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "bot.env")
    with open(path, "w", encoding="utf-8") as f:
        f.write("BOT_TOKEN=\nADMIN_CLAIM_TOKEN=first\nADMIN_IDS=111\n")

    cache = BotEnvCache(path)
    methods = Methods(state=object(), xui=object(), bot_env_loader=cache.get)

    assert cache.get().get("BOT_TOKEN", "") == ""
    assert methods.bot_env.get("ADMIN_CLAIM_TOKEN") == "first"

    # Some filesystems have coarse mtime; sleep so the write is observable.
    time.sleep(0.02)
    with open(path, "w", encoding="utf-8") as f:
        f.write("BOT_TOKEN=second-token\nADMIN_CLAIM_TOKEN=second\nADMIN_IDS=222\n")

    assert cache.get().get("BOT_TOKEN") == "second-token"
    assert methods.bot_env.get("ADMIN_CLAIM_TOKEN") == "second"
    assert methods.bot_env.get("ADMIN_IDS") == "222"
PY
grep -A18 'NEXT STEP: edit /etc/govless/bot.env' phase-a/systemd/install/install_phase_a.sh | \
    grep -q 'systemctl restart govlessctl' || \
    fail "Phase-A install reminder must restart govlessctl after BOT_TOKEN is set"
pass "govlessctl bot.env cache reloads after token edits"

# bridge 050 follow-up: cloudflared-quick must run ExecStartPre as root.
# Without `+` prefix the chown govless:govless inside ExecStartPre fails on
# fresh Lite installs, preventing the tunnel from ever starting (caught on
# VPS-A 138.124.90.14 during 050 live smoke).
grep -qE "^ExecStartPre=\+/bin/sh" phase-a/systemd/cloudflared-quick.service || \
    fail "cloudflared-quick ExecStartPre must run as root (+ prefix) so chown succeeds"
pass "cloudflared-quick ExecStartPre runs as root"

# bridge 050 follow-up #3: cloudflared.log perms — cloudflared prints the
# quick-tunnel URL into /var/log/cloudflared.log on startup. World-readable
# perms would leak the URL to any user on the box (including a future-
# compromised x-ui). Enforce 0640 root:govless in ExecStartPre.
grep -qF 'chmod 0640 /var/log/cloudflared.log' phase-a/systemd/cloudflared-quick.service || \
    fail "cloudflared.log must be chmod 0640 in ExecStartPre (URL leak risk)"
grep -qF 'chown root:govless /var/log/cloudflared.log' phase-a/systemd/cloudflared-quick.service || \
    fail "cloudflared.log must be chowned root:govless in ExecStartPre"
grep -qF ': > /var/log/cloudflared.log' phase-a/systemd/cloudflared-quick.service && \
    grep -qF 'rm -f /run/govless/tunnel.url' phase-a/systemd/cloudflared-quick.service || \
    fail "cloudflared-quick restart must clear stale quick-tunnel log and URL file"
pass "cloudflared.log is 0640 root:govless (URL not world-readable)"


# bridge 050 follow-up #2: tunnel URL is a public address for the admin
# Mini App. If it leaks, attacker has a free pointer to probe the
# daemon. Two hardenings caught during 050 live smoke:
#   1. /run/govless/tunnel.url must be 0640 root:govless (not 0644).
#   2. journal log line must NOT contain the URL — only its sha256.
grep -qF 'chmod 0640 "$TMP"' phase-a/systemd/bin/govless-tunnel-url-extract || \
    fail "tunnel.url must be written as 0640, not world-readable"
grep -qF 'chown root:govless "$TMP"' phase-a/systemd/bin/govless-tunnel-url-extract || \
    fail "tunnel.url must be chowned root:govless so x-ui/other users can't read it"
! grep -qF 'log "tunnel URL changed: ' phase-a/systemd/bin/govless-tunnel-url-extract || \
    fail "tunnel URL must not be logged verbatim — use sha256 fingerprint"
grep -qF 'sha256sum | cut -c1-12' phase-a/systemd/bin/govless-tunnel-url-extract || \
    fail "tunnel URL extractor must log only sha256 fingerprint"
grep -qF 'WAIT_SEC="${GOVLESS_TUNNEL_EXTRACT_WAIT_SEC:-20}"' phase-a/systemd/bin/govless-tunnel-url-extract && \
    grep -qF 'sleep 1' phase-a/systemd/bin/govless-tunnel-url-extract || \
    fail "tunnel URL extractor must wait briefly for cloudflared to print a fresh URL"
pass "tunnel.url file is 0640 root:govless and not logged verbatim"





# Disclaimer: i18n keys exist in BOTH ru and en (RU/EN parity).
# New 23-key sectioned version: intro + 5 lawful uses + 5 legality bullets +
# 4 prohibited bullets + anonymity note + accept_prompt/declined/marker_hint.
for key in disclaimer_title disclaimer_intro \
           disclaimer_uses_header disclaimer_uses_1 disclaimer_uses_2 disclaimer_uses_3 disclaimer_uses_4 disclaimer_uses_5 \
           disclaimer_legal_header disclaimer_legal_1 disclaimer_legal_2 disclaimer_legal_3 disclaimer_legal_4 disclaimer_legal_5 \
           disclaimer_prohibited_header disclaimer_prohibited_1 disclaimer_prohibited_2 disclaimer_prohibited_3 disclaimer_prohibited_4 \
           disclaimer_anonymity_note \
           disclaimer_accept_prompt disclaimer_declined disclaimer_accepted_marker_hint; do
    grep -q "I18N\[$key\]" lib/lang/ru.sh && grep -q "I18N\[$key\]" lib/lang/en.sh || \
        fail "disclaimer i18n key missing in ru or en: $key"
done
pass "disclaimer i18n keys present in RU+EN (23 keys)"

# Disclaimer: gate function exists + select_and_install uses it
grep -q "show_disclaimer --gate" govless.sh || \
    fail "select_and_install must call show_disclaimer --gate before mode pick"
grep -q "^show_disclaimer()" lib/common.sh || \
    fail "show_disclaimer() function missing from lib/common.sh"
pass "disclaimer gate wired into select_and_install"

# Disclaimer: About menu shows it info-only
grep -A20 "^submenu_about\(\)" govless.sh | grep -q "show_disclaimer$" || \
    fail "submenu_about must show disclaimer (info-only, no --gate)"
pass "About menu shows disclaimer info-only"

# Disclaimer: accept marker uses GOVLESS_DIR
grep -q '"\${GOVLESS_DIR}/\.disclaimer-accepted"' lib/common.sh || \
    fail "disclaimer accept marker must live in \$GOVLESS_DIR"
pass "disclaimer accept marker persisted in GOVLESS_DIR"


awk '
    /^configure_panel_tls\(\)/ { in_fn=1; seen=0; returned=0 }
    in_fn && /configure_sub_server 2>\/dev\/null/ {
        if (returned) exit 3
        seen=1
    }
    in_fn && /^[[:space:]]*return 0/ {
        returned=1
        if (!seen) exit 2
    }
    in_fn && /^}/ { exit seen ? 0 : 1 }
' lib/xui.sh || fail "configure_panel_tls must call configure_sub_server before success return"
pass "configure_panel_tls reaches configure_sub_server before success return"

awk '
    /^configure_panel_tls\(\)/ { in_fn=1 }
    in_fn && /^}/ { in_fn=0 }
    in_fn && /subListen.*127\.0\.0\.1/ { exit 1 }
' lib/xui.sh || fail "configure_panel_tls must not force subscription server to localhost"
pass "configure_panel_tls does not override subscription bind to localhost"

grep -F "local sub_cert=\"\"" lib/xui.sh >/dev/null && \
    grep -F "sub_cert=\"/etc/letsencrypt/live/\${domain}/fullchain.pem\"" lib/xui.sh >/dev/null && \
    grep -F "('subCertFile', '\${_sql_cert}')," lib/xui.sh >/dev/null && \
    grep -F "('subKeyFile',  '\${_sql_key}')," lib/xui.sh >/dev/null && \
    grep -F "DELETE FROM settings WHERE key IN ('subEnable','subPort','subPath','subListen','subCertFile','subKeyFile','subUpdates');" lib/xui.sh >/dev/null || \
    fail "configure_sub_server must enable HTTPS subscription certs in Pro mode"
grep -F 'configure_sub_server "pro" "$domain"' govless.sh >/dev/null || \
    fail "Pro install must re-run configure_sub_server with the domain after config is known"
grep -F 'configure_sub_server "$mode" "$domain"' lib/mode_switch.sh >/dev/null && \
    grep -F 'mode_switch_ensure_sub_server "$target_mode" "$target_domain"' lib/mode_switch.sh >/dev/null || \
    fail "mode switch must configure subscription TLS using the target mode/domain"
pass "Pro subscription server is configured for HTTPS"

if grep -F "d.get('\$name" govless.sh >/dev/null; then
    fail "Users QR subscription lookup interpolates client name into Python"
fi
if grep -F "n='\$first_name'" govless.sh >/dev/null; then
    fail "Post-install subscription lookup interpolates client name into Python"
fi
pass "subscription lookups pass client names as Python argv"

if grep -F '"subId": ""' lib/xui_api.sh >/dev/null; then
    fail "generated clients must not have empty subId"
fi
if ! awk '
    /for name in names:/ { in_loop=1 }
    in_loop && /client_id = str\(uuid\.uuid4\(\)\)/ { has_client_id=1 }
    in_loop && /"id": client_id/ { has_id=1 }
    in_loop && /"subId": client_id/ { has_sub_id=1 }
    in_loop && /clients.append\(client\)/ {
        exit (has_client_id && has_id && has_sub_id) ? 0 : 1
    }
' lib/xui_api.sh; then
    fail "generate_clients must set subId to the served client id"
fi
pass "generated clients have stable subscription ids"

if grep -F "Enter — пропустить" govless.sh >/dev/null; then
    fail "connection-test wait loop still hardcodes Russian skip hint"
fi
pass "connection-test skip hint is localized"

tmp_json="$(mktemp /tmp/govless_subs_test.XXXXXX)"
tmp_db="$(mktemp /tmp/govless_subid_test.XXXXXX)"
trap 'rm -f "$tmp_json" "$tmp_db"' EXIT
python3 - "$tmp_json" <<'PY'
import json, sys
with open(sys.argv[1], "w") as f:
    json.dump({"alice'o": "https://example.test/sub"}, f)
PY

got="$(python3 -c 'import json, sys; d=json.load(open(sys.argv[1])); print(d.get(sys.argv[2],""))' "$tmp_json" "alice'o")"
[ "$got" = "https://example.test/sub" ] || fail "Python argv subscription lookup handles apostrophes"
pass "Python argv subscription lookup handles apostrophes"

python3 - "$tmp_db" <<'PY'
import json, sqlite3, sys

db = sys.argv[1]
client_id = "11111111-1111-1111-1111-111111111111"
settings = {
    "clients": [{
        "id": client_id,
        "email": "alice",
        "subId": "",
        "flow": "xtls-rprx-vision",
    }]
}
conn = sqlite3.connect(db)
conn.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, settings TEXT)")
conn.execute(
    "CREATE TABLE clients(id INTEGER PRIMARY KEY, email TEXT, sub_id TEXT, uuid TEXT, flow TEXT, updated_at INTEGER)"
)
conn.execute("INSERT INTO inbounds(id, settings) VALUES(1, ?)", (json.dumps(settings),))
conn.execute("INSERT INTO clients(id, email, sub_id, uuid, flow) VALUES(1, 'alice', '', '', '')")
conn.commit()
PY
(
    source lib/common.sh
    source lib/xui.sh
    XUI_DB="$tmp_db"
    ensure_client_subids >/dev/null
) 2>/dev/null || fail "ensure_client_subids failed on v3 fixture"
python3 - "$tmp_db" <<'PY' || fail "ensure_client_subids must backfill missing subId without mutating clients.uuid/flow"
import json, sqlite3, sys

db = sys.argv[1]
client_id = "11111111-1111-1111-1111-111111111111"
conn = sqlite3.connect(db)
settings = json.loads(conn.execute("SELECT settings FROM inbounds WHERE id=1").fetchone()[0])
client = settings["clients"][0]
row = conn.execute("SELECT sub_id, uuid, flow FROM clients WHERE email='alice'").fetchone()
assert isinstance(client["subId"], str) and len(client["subId"]) >= 8
assert row[0] == client["subId"]
# GC-02 / S-2: never overwrite clients.uuid or clients.flow across multi-inbound rows
assert row[1] == "" and row[2] == ""
PY
pass "ensure_client_subids backfills empty subId without overwriting clients.uuid/flow"

subid_custom_db="$(mktemp /tmp/govless_subid_custom.XXXXXX)"
python3 - "$subid_custom_db" <<'PY'
import json, sqlite3, sys

db = sys.argv[1]
new_id = "22222222-2222-4222-8222-222222222222"
old_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
custom_id = "33333333-3333-4333-8333-333333333333"
custom_sub = "rotated-token-not-a-uuid"
settings = {
    "clients": [
        {"id": new_id, "email": "stale", "subId": old_id, "flow": "xtls-rprx-vision"},
        {"id": custom_id, "email": "custom", "subId": custom_sub, "flow": "xtls-rprx-vision"},
    ]
}
conn = sqlite3.connect(db)
conn.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, settings TEXT)")
conn.execute(
    "CREATE TABLE clients(id INTEGER PRIMARY KEY, email TEXT, sub_id TEXT, uuid TEXT, flow TEXT, updated_at INTEGER)"
)
conn.execute("INSERT INTO inbounds(id, settings) VALUES(1, ?)", (json.dumps(settings),))
conn.execute("INSERT INTO clients(id, email, sub_id, uuid, flow) VALUES(1, 'stale', ?, ?, '')", (old_id, new_id))
conn.execute("INSERT INTO clients(id, email, sub_id, uuid, flow) VALUES(2, 'custom', ?, ?, '')", (custom_sub, custom_id))
conn.commit()
PY
(
    source lib/common.sh
    source lib/xui.sh
    XUI_DB="$subid_custom_db"
    ensure_client_subids >/dev/null
) 2>/dev/null || fail "ensure_client_subids failed on custom subId fixture"
python3 - "$subid_custom_db" <<'PY' || fail "ensure_client_subids must preserve existing UUID and non-UUID subIds (GC-02/S-2)"
import json, sqlite3, sys

db = sys.argv[1]
old_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
custom_id = "33333333-3333-4333-8333-333333333333"
custom_sub = "rotated-token-not-a-uuid"
conn = sqlite3.connect(db)
settings = json.loads(conn.execute("SELECT settings FROM inbounds WHERE id=1").fetchone()[0])
by_email = {c["email"]: c for c in settings["clients"]}
rows = dict(conn.execute("SELECT email, sub_id FROM clients").fetchall())
# GC-02 / S-2: never overwrite a non-empty UUID-shaped subId (would break active client subscriptions)
assert by_email["stale"]["subId"] == old_id
assert rows["stale"] == old_id
assert by_email["custom"]["subId"] == custom_sub
assert rows["custom"] == custom_sub
assert by_email["custom"]["subId"] != custom_id
PY
rm -f "$subid_custom_db"
pass "ensure_client_subids preserves existing UUID and non-UUID subscription tokens (GC-02/S-2)"

row="$(python3 - <<'PY'
import base64
enc = lambda value: base64.b64encode(value.encode()).decode()
print(f"1\t{enc('pipe|name')}\t{enc('vless://uuid@example:443?x=1|2')}")
PY
)"
IFS=$'\t' read -r num name_b64 link_b64 <<< "$row"
name="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).decode())' "$name_b64")"
link="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).decode())' "$link_b64")"
expected=$'1\tpipe|name\tvless://uuid@example:443?x=1|2'
parsed="${num}"$'\t'"${name}"$'\t'"${link}"
[ "$parsed" = "$expected" ] || fail "base64 user rows preserve pipe characters"
pass "base64 user rows preserve pipe characters"

if grep -F "SELECT id || '||'" lib/mode_switch.sh >/dev/null; then
    fail "mode_switch_extract_clients still uses delimiter-concatenated sqlite rows"
fi
if grep -F "split('||'" lib/mode_switch.sh >/dev/null; then
    fail "mode_switch_extract_clients still splits sqlite rows on ||"
fi
pass "mode switch extracts sqlite columns without delimiter splitting"

grep -F "mode_switch_snapshot_inbound" lib/mode_switch.sh >/dev/null && \
    grep -F "mode_switch_restore_inbound_snapshot" lib/mode_switch.sh >/dev/null || \
    fail "mode switch must have an inbound rollback path"
if ! awk '
    /^switch_mode\(\)/ { in_fn=1; saw_snapshot=0; saw_delete=0; saw_restore=0 }
    in_fn && /mode_switch_snapshot_inbound/ { saw_snapshot=1 }
    in_fn && /api_delete_inbound/ {
        if (!saw_snapshot) exit 1
        saw_delete=1
    }
    in_fn && /mode_switch_restore_inbound_snapshot/ {
        if (!saw_delete) exit 1
        saw_restore=1
    }
    in_fn && /^}/ { exit (saw_snapshot && saw_delete && saw_restore) ? 0 : 1 }
' lib/mode_switch.sh; then
    fail "mode switch must snapshot before delete and restore on create failure"
fi
pass "mode switch rolls back old inbound when new inbound creation fails"

grep -F 'local target_transport="${GOVLESS_SWITCH_TRANSPORT:-$current_transport}"' lib/mode_switch.sh >/dev/null && \
    grep -F 'config_set "transport" "$XUI_TRANSPORT"' lib/mode_switch.sh >/dev/null || \
    fail "mode switch must preserve and persist current transport unless explicitly overridden"
! grep -F 'xray-linux-amd6' govless.sh >/dev/null && \
    grep -F 'xray|xray-linux-*)' govless.sh >/dev/null || \
    fail "Pro install port-443 guard must not kill active xray-linux-amd64/arm64"
grep -F 'e.code in (401, 403)' phase-a/govlessctl/xui_client.py >/dev/null && \
    grep -F '"3X-UI auth:" in e.message' phase-a/govlessctl/xui_client.py >/dev/null || \
    fail "XuiClient must retry once after expired-cookie 401/403 responses"

if grep -R "https://{cfg\\['domain'\\]}/sub" phase-a/govlessctl >/dev/null; then
    fail "Phase-A still hardcodes nginx-style Pro subscription URLs"
fi
if [ -f phase-a/CONTRACT.md ] && grep -R "Pro only" phase-a/CONTRACT.md >/dev/null; then
    fail "Phase-A contract still documents subscriptions as Pro-only"
fi
pass "Phase-A subscription contract no longer uses stale Pro-only /sub URLs"

PYTHONPATH=phase-a python3 - <<'PY' || fail "Phase-A subscriptions must be Pro-only; Lite should prefer direct VLESS keys"
import sys
import types

sys.modules.setdefault("aiohttp", types.ModuleType("aiohttp"))
from govlessctl.methods import _subscription_url_for_client

import tempfile
client = {"id": "uuid-1", "subId": "sub-1"}
lite = {"mode": "lite", "server_ip": "203.0.113.10"}
pro = {"mode": "pro", "domain": "vpn.example.test"}

with tempfile.TemporaryDirectory() as td:
    crt, key = f"{td}/sub.crt", f"{td}/sub.key"
    open(crt, "w").write("CERT")
    open(key, "w").write("KEY")
    settings_tls = {"subPort": "2096", "subPath": "sub", "subCertFile": crt, "subKeyFile": key}
    settings_plain = {"subPort": "2096", "subPath": "sub"}
    assert _subscription_url_for_client(client, cfg=lite, settings=settings_tls) is None
    assert _subscription_url_for_client(client, cfg=pro, settings=settings_tls) == "https://vpn.example.test:2096/sub/sub-1"
    assert _subscription_url_for_client(client, cfg=pro, settings=settings_plain) == "http://vpn.example.test:2096/sub/sub-1"
PY
grep -F 'sub_host = sub_domain or (domain if mode == "pro" else "")' lib/xui_api.sh >/dev/null || \
    fail "SSH link regeneration must default bare-IP Lite subscriptions off unless subDomain/subURI is set"
grep -F "Lite does not" lib/xui_api.sh >/dev/null || \
    fail "SSH link-choice helper must document Lite direct-key behavior"
pass "Phase-A Lite disables subscriptions; Pro keeps subscription URLs"

if ! awk '
    /show_user_link_choice\(\)/ { in_fn=1; has_loop=0; has_default=0; has_invalid=0; has_return=0 }
    in_fn && /while true/ { has_loop=1 }
    in_fn && /^[[:space:]]*\*\)/ { has_default=1 }
    in_fn && /log_warning.*invalid_choice/ { has_invalid=1 }
    in_fn && /return 0/ { has_return=1 }
    in_fn && /^}/ { exit (has_loop && has_default && has_invalid && has_return) ? 0 : 1 }
' lib/xui_api.sh; then
    fail "QR link choice should retry on invalid input instead of defaulting once"
fi
pass "QR link choice retries invalid input"

if awk '
    /sub_id = cli\.get\("subId"\) or ""/ { after_subid=1; next }
    after_subid && /continue/ { exit 1 }
    after_subid && /# Backward-compat top-level shape/ { exit 0 }
' lib/xui_api.sh; then
    pass "missing subId does not suppress direct VLESS links"
else
    fail "missing subId must only omit subscription URL, not direct VLESS link"
fi

grep -F "clear 2>/dev/null || true" govless.sh >/dev/null || \
    fail "dashboard clear must not exit the menu when TERM is missing"
pass "dashboard clear is non-fatal"

state_tmp_dir="$(mktemp -d /tmp/govless_state_test.XXXXXX)"
state_stdout="$(
    GOVLESS_DIR="$state_tmp_dir" bash -lc '
        source lib/common.sh
        source lib/xui_api.sh
        init_state_db
    '
)"
rm -rf "$state_tmp_dir"
[ -z "$state_stdout" ] || fail "init_state_db should not print PRAGMA output"
pass "init_state_db is quiet"

if ! grep -F "confirm_token=ctx.get(\"confirm_token\")" phase-a/bot/handlers/confirm.py >/dev/null; then
    fail "bot confirm flow does not forward govlessctl confirm_token"
fi
grep -F "context[\"confirm_token\"] = exc.data.get(\"confirm_token\")" phase-a/bot/handlers/clients.py >/dev/null || \
    fail "bot client destructive callbacks must fetch govlessctl-issued confirm_token"
grep -F "not self._check_confirm(params, \"RESET-TRAFFIC\", uid)" phase-a/govlessctl/methods.py >/dev/null || \
    fail "client.reset_traffic must require a server-issued confirm_token"
grep -F "not self._check_confirm(params, \"DELETE-CLIENT\", uid)" phase-a/govlessctl/methods.py >/dev/null || \
    fail "client.delete must require a server-issued confirm_token"
grep -F "not self._check_confirm(params, \"ROTATE-SUB\", uid)" phase-a/govlessctl/methods.py >/dev/null || \
    fail "subscription.rotate must require a server-issued confirm_token"
if ! grep -F "confirm_token:e.detail.confirm_token" phase-a/webapp/dist/app.jsx >/dev/null; then
    fail "webapp destructive client retry does not forward govlessctl confirm_token"
fi
grep -F "const runIssuedConfirm = async" phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "webapp needs a shared helper for govlessctl-issued confirm_token retries"
# Production Mini App is prebuilt with locally vendored React/ReactDOM (no runtime Babel, no cdnjs)
# -> both Pro nginx and Lite server.py CSP must enforce script-src 'self' https://telegram.org;
# with neither cdnjs.cloudflare.com nor unsafe-eval (BW-N10/BW-S14).
grep -F "script-src 'self' https://telegram.org;" phase-a/systemd/nginx/govless-webapp.conf >/dev/null && \
    grep -F "script-src 'self' https://telegram.org;" phase-a/webapp/server.py >/dev/null && \
    ! grep -q "cdnjs.cloudflare.com" phase-a/systemd/nginx/govless-webapp.conf && \
    ! grep -q "cdnjs.cloudflare.com" phase-a/webapp/server.py && \
    ! grep -q "unsafe-eval" phase-a/systemd/nginx/govless-webapp.conf && \
    ! grep -q "unsafe-eval" phase-a/webapp/server.py || \
    fail "production WebApp CSP (nginx prod + server.py WEBAPP_CSP) must enforce script-src 'self' https://telegram.org; without cdnjs.cloudflare.com or unsafe-eval"
grep -F 'type="text/babel"' phase-a/webapp/dist/index.html >/dev/null && \
    fail "production index.html must not use runtime Babel (text/babel)" || true
grep -F "babel-standalone" phase-a/webapp/dist/index.html >/dev/null && \
    fail "production index.html must not load babel-standalone" || true
grep -F 'src="app.js' phase-a/webapp/dist/index.html >/dev/null || \
    fail "production index.html must load the prebuilt app.js bundle"
grep -F 'rpc("inbound.toggle", {inbound_id:ib.id, enable:false, confirm:e.detail.confirm, confirm_token:e.detail.confirm_token})' phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "webapp inbound disable must retry with govlessctl confirm_token"
# Panel public/ssh-only switching is a BOT feature (not the Mini App); the
# ssh-only lockout must forward the govlessctl-issued confirm_token.
grep -F 'rpc_method="panel.access_set"' phase-a/bot/handlers/confirm.py >/dev/null && \
    grep -F 'confirm_token=ctx.get("confirm_token")' phase-a/bot/handlers/confirm.py >/dev/null && \
    grep -F '"confirm_token": exc.data.get("confirm_token")' phase-a/bot/handlers/menu.py >/dev/null || \
    fail "bot SSH-only panel switch must forward govlessctl confirm_token"
grep -F 'await rpc("client.update", {uuid: client.uuid, fields:' phase-a/webapp/dist/app.jsx >/dev/null && \
    grep -F 'confirm_token: e.detail.confirm_token});' phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "webapp expiry extension must retry with govlessctl confirm_token"
if ! grep -F "error[\"data\"] = data" phase-a/govlessctl/daemon.py >/dev/null; then
    fail "govlessctl daemon does not include structured confirm data in JSON-RPC errors"
fi
pass "Phase-A typed-confirm token is carried through RPC clients"

# Codex 029 P2 — template picker retries invalid input rather than silently
# falling through to a stub site. Verify the function has a retry loop and
# uses `continue` after warning on invalid input.
if ! awk '
    /^select_category\(\)/ { in_fn=1; has_loop=0; has_warn=0; has_continue=0 }
    in_fn && /while true/ { has_loop=1 }
    in_fn && /log_warning.*invalid_choice/ { has_warn=1 }
    in_fn && /continue/ { has_continue=1 }
    in_fn && /^}/ { exit (has_loop && has_warn && has_continue) ? 0 : 1 }
' lib/templates_catalog.sh; then
    fail "select_category must retry-in-place on invalid input (loop + log_warning + continue)"
fi
if ! grep -F '__skip__' lib/templates_catalog.sh >/dev/null; then
    fail "select_category must offer an explicit __skip__ option"
fi
if ! grep -F '"__skip__"' govless.sh >/dev/null; then
    fail "install_pro must distinguish explicit skip (__skip__) from selection failure"
fi
pass "template picker retries invalid input and exposes explicit skip"

# Codex 029 P3 — every template category in templates_catalog.json must have
# matching tplcat_<id> i18n keys in BOTH ru.sh and en.sh. Otherwise EN users
# see Russian category names.
missing_keys=""
if command -v jq &>/dev/null && [ -f templates_catalog.json ]; then
    while IFS= read -r cat_id; do
        [ -z "$cat_id" ] && continue
        key="tplcat_${cat_id}"
        grep -qF "I18N[${key}]" lib/lang/ru.sh || missing_keys+="ru:${key} "
        grep -qF "I18N[${key}]" lib/lang/en.sh || missing_keys+="en:${key} "
    done < <(jq -r '.categories[].id' templates_catalog.json)
fi
[ -z "$missing_keys" ] || fail "missing tplcat_* i18n keys: $missing_keys"
pass "template categories have RU+EN i18n translations"

legacy_phasea_db="$(mktemp /tmp/govless_phasea_legacy_state.XXXXXX)"
python3 - "$legacy_phasea_db" <<'PY' || fail "Phase-A state DB must migrate legacy audit schema"
import json
import sqlite3
import sys

sys.path.insert(0, "phase-a")
from govlessctl.state_db import StateDB

db = sys.argv[1]
conn = sqlite3.connect(db)
conn.execute(
    """CREATE TABLE govless_audit (
        ts INTEGER NOT NULL DEFAULT (strftime('%s','now')),
        admin_tg TEXT NOT NULL,
        action TEXT NOT NULL,
        target TEXT,
        before TEXT,
        after TEXT
    )"""
)
conn.execute("CREATE INDEX idx_audit_ts ON govless_audit(ts DESC)")
conn.close()

state = StateDB(db)
cols = {r["name"] for r in state.conn.execute("PRAGMA table_info(govless_audit)")}
assert "before_json" in cols
assert "after_json" in cols
state.audit(None, "client.enable", "u1", {"enable": False}, {"enable": True})
row = state.conn.execute(
    "SELECT admin_tg, before_json, after_json FROM govless_audit WHERE action='client.enable'"
).fetchone()
assert row["admin_tg"] == "local"
assert json.loads(row["before_json"]) == {"enable": False}
assert json.loads(row["after_json"]) == {"enable": True}
state.close()
PY
rm -f "$legacy_phasea_db"
pass "Phase-A state DB migrates legacy audit schema"

grep -F "str(uid) in {str(admin_id) for admin_id in admins}" phase-a/bot/handlers/start.py >/dev/null || \
    fail "bot /start must honor persisted state.db admins"
grep -F "async def _load_persisted_admins" phase-a/bot/bot.py >/dev/null || \
    fail "bot startup must preload persisted state.db admins"
grep -F "CONFIG.reload_admins(loaded)" phase-a/bot/bot.py >/dev/null || \
    fail "bot startup must merge persisted admins into CONFIG"
awk '
    /if is_admin\(uid\):/ { in_admin=1; seen_apply=0 }
    in_admin && /await h_webapp\.apply_menu_buttons_once\(bot(,|\))/ { seen_apply=1 }
    in_admin && /await render_main_menu\(message\)/ { exit seen_apply ? 0 : 1 }
' phase-a/bot/handlers/start.py || \
    fail "bot /start must re-apply Mini App menu button for already-known admins"
pass "Phase-A bot reloads persisted admins"

! grep -F 'admin.claim_first' phase-a/bot/handlers/start.py >/dev/null || \
    fail "bot /start must not claim first admin without ADMIN_CLAIM_TOKEN"
grep -F '/admin &lt;ADMIN_CLAIM_TOKEN&gt;' phase-a/bot/handlers/start.py >/dev/null || \
    fail "bot /start should instruct first admin to use the installer claim token"
grep -E "await h_webapp\.apply_menu_buttons_once\(bot(,|\))" phase-a/bot/handlers/start.py >/dev/null && \
    grep -F "await h_webapp.apply_menu_buttons_once(bot)" phase-a/bot/handlers/admin.py >/dev/null || \
    fail "bot must apply Telegram Mini App menu button after admin claim/invite"
grep -F "set_current_tg_id(uid)" phase-a/bot/common.py >/dev/null && \
    grep -F 'body["tg_id"] = str(actor_tg_id)' phase-a/bot/rpc.py >/dev/null && \
    grep -F '"tg_id": tg_id' phase-a/govlessctl/auth.py >/dev/null || \
    fail "bot local RPC calls must preserve Telegram admin id for audit rows"
grep -F 'ADMIN_CLAIM_TOKEN=${CLAIM_TOKEN}' phase-a/systemd/install/install_govless_user.sh >/dev/null && \
    ! grep -F 'ADMIN_CLAIM_TOKEN=${CLAIM_TOKEN})' phase-a/systemd/install/install_govless_user.sh >/dev/null || \
    fail "installer must store but not print full ADMIN_CLAIM_TOKEN"
pass "Phase-A bot first-admin claim is token-gated and refreshes Mini App button"

grep -F "PHASE_A_SRC=" phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A installer must resolve the phase-a source root"
grep -qE 'cp -R "\$\{PHASE_A_SRC\}/(bot|\$\{_pkg\})"' phase-a/systemd/install/install_phase_a.sh && \
    grep -qE 'for _pkg in govlessctl bot webapp|cp -R "\$\{PHASE_A_SRC\}/bot" /opt/govless/bot' phase-a/systemd/install/install_phase_a.sh || \
    fail "Phase-A installer must deploy bot, govlessctl, and webapp packages"
grep -F "/opt/govless/venv/bin/python -m pip install" phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A installer must install Python dependencies into venv"
grep -F "govlessctl-daemon" phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A installer must create govlessctl daemon wrapper"
grep -F "PY=/opt/govless/venv/bin/python" phase-a/systemd/bin/govless-bot >/dev/null || \
    fail "govless-bot shim must use Phase-A venv"
pass "Phase-A installer deploys runnable bot/govlessctl/WebApp"

grep -F "OnUnitActiveSec=300" phase-a/systemd/tunnel-health.timer >/dev/null || \
    fail "Phase-A Lite tunnel health-check must run every 5 minutes, not every minute"
grep -F 'FAIL_THRESHOLD="${GOVLESS_TUNNEL_FAIL_THRESHOLD:-2}"' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null || \
    fail "Phase-A Lite tunnel health-check must restart after 2 failed 5-minute probes"
grep -F 'sha256:$(tunnel_fp "$TUNNEL_URL")' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null || \
    fail "Phase-A Lite tunnel health-check must log only tunnel URL fingerprints"
grep -F '/usr/local/bin/govless-tunnel-url-extract >/dev/null 2>&1 || true' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null && \
    grep -F 'tunnel URL recovered from cloudflared log' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null || \
    fail "Phase-A Lite tunnel health-check must recover missing tunnel.url from cloudflared.log"
grep -F 'if systemctl restart "$SERVICE" >/dev/null 2>&1; then' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null && \
    grep -F '/usr/local/bin/govless-tunnel-url-extract >/dev/null 2>&1 || true' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null || \
    fail "Phase-A Lite tunnel health-check must extract a new URL after restarting cloudflared"
! grep -F 'probe FAILED for $TUNNEL_URL' phase-a/systemd/bin/govless-tunnel-health-check >/dev/null || \
    fail "Phase-A Lite tunnel health-check must not log raw tunnel URL"
grep -F 'systemctl restart cloudflared-quick.service >/dev/null 2>&1 || \' phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A Lite installer must restart quick tunnel to avoid stale trycloudflare URLs"
grep -F 'systemctl start cloudflared-url.service >/dev/null 2>&1 || true' phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A Lite installer must run cloudflared-url.service once after quick tunnel startup"
grep -F 'TUNNEL_URL_PATHS = ("/run/govless/tunnel.url", "/run/govless/tunnel.url.named")' phase-a/bot/handlers/webapp.py >/dev/null || \
    fail "Telegram WebApp watcher must monitor quick and named tunnel URL files"
grep -F 'URL fp: <code>sha256:{url_fp}</code>' phase-a/bot/handlers/webapp.py >/dev/null && \
    ! grep -F '<code>{url}</code>' phase-a/bot/handlers/webapp.py >/dev/null || \
    fail "Telegram WebApp watcher notifications must not send raw tunnel URLs"
pass "Phase-A Lite tunnel health-check uses low-frequency 10-minute recovery window"

grep -F "/etc/nginx/sites-enabled/govless" phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A Pro WebApp installer must target the real goVLESS nginx site"
grep -F "webapp_insert_mode" phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A Pro WebApp installer must fall back from TLS server to first server block"
pass "Phase-A Pro WebApp installer wires snippet into real nginx site"

grep -F "location ^~ /app/" phase-a/systemd/nginx/govless-webapp.conf >/dev/null || \
    fail "Phase-A Pro WebApp /app/ location must outrank site static regex locations"
grep -F "alias /opt/govless/webapp/dist/;" phase-a/systemd/nginx/govless-webapp.conf >/dev/null || \
    fail "Phase-A Pro WebApp must serve /app/* from dist via alias"
if awk '/location \^~ \/app\//,/^}/ { if ($0 ~ /try_files/) found=1 } END { exit found ? 0 : 1 }' \
    phase-a/systemd/nginx/govless-webapp.conf; then
    fail "Phase-A Pro WebApp /app/ alias must not use try_files that falls through to the main site"
fi
grep -F 'add_header Cache-Control "no-store" always;' phase-a/systemd/nginx/govless-webapp.conf >/dev/null || \
    fail "Phase-A Pro WebApp assets must disable browser cache during active development"
# BW-S14 / S-1 / LIVE-2: dev-only /app/design* is blocked (404), /app uses relative redirect, unsafe-eval/DESIGN_CSP removed
grep -F 'location ^~ /app/design/' phase-a/systemd/nginx/govless-webapp.conf >/dev/null && \
    grep -F 'location = /app/design' phase-a/systemd/nginx/govless-webapp.conf >/dev/null && \
    grep -F 'absolute_redirect off;' phase-a/systemd/nginx/govless-webapp.conf >/dev/null && \
    ! grep -F 'unsafe-eval' phase-a/systemd/nginx/govless-webapp.conf >/dev/null || \
    fail "Phase-A Pro WebApp must block /app/design/*, use relative /app redirect, and drop unsafe-eval (BW-S14/S-1/LIVE-2)"
grep -F 'https://fonts.googleapis.com' phase-a/systemd/nginx/govless-webapp.conf >/dev/null && \
    grep -F 'https://fonts.gstatic.com' phase-a/systemd/nginx/govless-webapp.conf >/dev/null || \
    fail "Phase-A Pro WebApp CSP must allow Google Fonts"
! grep -F 'DESIGN_CSP' phase-a/webapp/server.py >/dev/null && \
    grep -F '_is_blocked_static_path' phase-a/webapp/server.py >/dev/null || \
    fail "Phase-A Lite server.py must remove DESIGN_CSP and block /design/ (BW-S14)"
grep -E 'app\.(js|jsx)\?v=' phase-a/webapp/dist/index.html >/dev/null || \
    fail "Phase-A WebApp index must cache-bust its app script"
grep -F 'style.css?v=' phase-a/webapp/dist/index.html >/dev/null || \
    fail "Phase-A WebApp index must cache-bust style.css"
pass "Phase-A Pro WebApp static assets outrank site regex locations"

grep -F "HomeScreen" phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp main screen must use operator dashboard layout"
grep -F 'gridTemplateColumns:"1fr 2fr"' phase-a/webapp/dist/app.jsx >/dev/null && \
    grep -F "L.keys_tile" phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp main screen must expose large quick actions"
grep -F "cs.slice(0,5)" phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp main screen must preview clients"
pass "Phase-A WebApp uses operator-dashboard UI shell"

awk '
    /^        \{\/\* QA tiles \*\// { in_grid=1; saw_key=0 }
    in_grid && /L\.keys_tile/ { saw_key=1 }
    in_grid && /L\.subscr|copy_sub|Подписка/ {
        exit 1
    }
    in_grid && /^        \{\/\* Clients section \*\// { exit saw_key ? 0 : 1 }
' phase-a/webapp/dist/app.jsx || \
    fail "Phase-A WebApp home must use a single keys tile and not advertise Lite subscriptions"
pass "Phase-A WebApp home hides subscription tile in Lite"

grep -F "onShowQR(true)" phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp subscription card must expose subscription QR"
grep -F "onShowQR(false)" phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp VLESS card must request direct VLESS QR explicitly"
grep -F 'qr.kind==="subscription"?L.copy_sub:L.copy_key' phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp QR modal must label subscription copy as subscription, not key"
awk '
    /function ClientCardScreen/ { in_route=1; saw_sub=0; saw_vless=0 }
    in_route && /\{cl\.sub_url && card/ { saw_sub=1 }
    in_route && /\{cl\.link && card/ {
        saw_vless=1
        if (!saw_sub) exit 1
    }
    in_route && /button onClick=\{onToggle\}/ { exit (saw_sub && saw_vless) ? 0 : 1 }
' phase-a/webapp/dist/app.jsx || \
    fail "Phase-A WebApp Pro client card must show subscription before direct VLESS key"
grep -F "prefer_subscription:preferSub" phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp QR helper must pass subscription preference to RPC"
grep -F 'qr.kind==="subscription"' phase-a/webapp/dist/app.jsx >/dev/null || \
    fail "Phase-A WebApp QR modal must label subscription vs VLESS QR"
pass "Phase-A WebApp exposes Pro-first subscription and separate VLESS QR actions"

grep -F '"www-data", "nginx"' phase-a/govlessctl/auth.py >/dev/null || \
    fail "Phase-A WebApp auth must allow nginx UNIX-socket peer before Telegram initData check"
grep -F 'usermod -a -G "$SOCK_GROUP" "$web_user"' phase-a/systemd/install/install_govless_user.sh >/dev/null && \
    grep -F 'gpasswd -d "$web_user" "$GROUP_NAME"' phase-a/systemd/install/install_govless_user.sh >/dev/null || \
    fail "Phase-A installer must add nginx worker users to dedicated govless-sock group and remove from govless (U26-SEC-01)"
grep -F "systemctl restart nginx" phase-a/systemd/install/install_phase_a.sh >/dev/null || \
    fail "Phase-A Pro installer must restart nginx so new group membership applies"
pass "Phase-A WebApp RPC socket allows nginx peer with Telegram auth"

phasea_xui_db="$(mktemp /tmp/govless_phasea_xui_settings.XXXXXX)"
python3 - "$phasea_xui_db" <<'PY' || fail "Phase-A XuiClient must honor goVLESS credentials and DB panel URL"
import sqlite3
import sys
import types

sys.path.insert(0, "phase-a")
sys.modules.setdefault(
    "aiohttp",
    types.SimpleNamespace(
        ClientSession=object,
        CookieJar=lambda unsafe=False: object(),
        ClientTimeout=lambda total=None: object(),
        ClientConnectionError=Exception,
    ),
)
from govlessctl.xui_client import XuiClient, _local_panel_url_from_db

db = sys.argv[1]
import tempfile
with tempfile.TemporaryDirectory() as _cert_td:
    _crt = f"{_cert_td}/ip.crt"
    _key = f"{_cert_td}/ip.key"
    open(_crt, "w").write("CERT")
    open(_key, "w").write("KEY")
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO settings(key, value) VALUES('webPort', '25716')")
    conn.execute("INSERT INTO settings(key, value) VALUES('webBasePath', '/panel-path/')")
    conn.execute("INSERT INTO settings(key, value) VALUES('webCertFile', ?)", (_crt,))
    conn.execute("INSERT INTO settings(key, value) VALUES('webKeyFile', ?)", (_key,))
    conn.commit()
    conn.close()

    assert _local_panel_url_from_db(db) == "https://127.0.0.1:25716/panel-path"
client = XuiClient({"URL": "https://127.0.0.1:45038/random/", "USERNAME": "admin", "PASSWORD": "pw"})
assert client.url == "https://127.0.0.1:45038/random"
assert client.username == "admin"
assert client.password == "pw"
PY
rm -f "$phasea_xui_db"
pass "Phase-A XuiClient supports goVLESS credentials and DB panel URL"

python3 - <<'PY' || fail "Phase-A XuiClient login must fetch CSRF before POST /login"
import inspect
import sys
import types

sys.path.insert(0, "phase-a")
sys.modules.setdefault(
    "aiohttp",
    types.SimpleNamespace(
        ClientSession=object,
        CookieJar=lambda unsafe=False: object(),
        ClientTimeout=lambda total=None: object(),
        ClientConnectionError=Exception,
    ),
)
from govlessctl.xui_client import XuiClient, _extract_csrf_token, _normalize_client_payload

assert _extract_csrf_token('<meta name="csrf-token" content="abc123">') == "abc123"
assert _normalize_client_payload({"email": "alice", "tgId": "", "totalGB": "1073741824"})["tgId"] == 0
assert _normalize_client_payload({"email": "alice", "tgId": "", "totalGB": "1073741824"})["totalGB"] == 1073741824
login_src = inspect.getsource(XuiClient._login)
request_src = inspect.getsource(XuiClient._request)
add_src = inspect.getsource(XuiClient.add_client)
update_src = inspect.getsource(XuiClient.update_client)
delete_src = inspect.getsource(XuiClient.delete_client)
reset_src = inspect.getsource(XuiClient.reset_client_traffic)
onlines_src = inspect.getsource(XuiClient.get_onlines)
assert 'session.get(f"{self.url}/"' in login_src
assert 'headers["X-CSRF-Token"] = self._csrf' in login_src
assert 'headers["X-CSRF-Token"] = self._csrf' in request_src
assert 'payload.get("success") is False' in request_src
assert 'session.post(f"{self.url}/login", data=data, headers=headers)' in login_src
assert '"/panel/api/clients/add"' in add_src
assert '"/panel/api/inbounds/addClient"' in add_src
assert '"/panel/api/clients/update/' in update_src
assert '"/panel/api/inbounds/updateClient/' in update_src
assert '"/panel/api/clients/del/' in delete_src
assert '"/panel/api/inbounds/{int(inbound_id)}/delClient/' in delete_src
assert '"/panel/api/clients/resetTraffic/' in reset_src
assert '"/panel/api/inbounds/{int(inbound_id)}/resetClientTraffic/' in reset_src
assert '"/panel/api/clients/onlines"' in onlines_src
assert '"/panel/api/inbounds/onlines"' in onlines_src
assert 'data=body' in add_src
assert 'data=body' in update_src
assert 'except XuiError as exc' in add_src
assert 'except XuiError as exc' in update_src
PY
pass "Phase-A XuiClient supports CSRF plus 3X-UI v3/v2 client endpoints"

python3 - <<'PY' || fail "Phase-A bot traffic limits must use 3X-UI byte units"
import inspect
import sys
import types

sys.path.insert(0, "phase-a")
sys.modules.setdefault(
    "aiohttp",
    types.SimpleNamespace(
        ClientSession=object,
        CookieJar=lambda unsafe=False: object(),
        ClientTimeout=lambda total=None: object(),
        ClientConnectionError=Exception,
    ),
)
from govlessctl import methods

assert methods._traffic_limit_to_bytes(0) == 0
# Legacy callers (bot before the traffic_unit parameter) send GiB with no unit.
assert methods._traffic_limit_to_bytes(50) == 50 * 1024**3
assert methods._traffic_limit_to_bytes(10737418240) == 10737418240
# Explicit units win over the magnitude heuristic (QA BUG-40: a 500 KB cap
# used to be stored as 500 GiB).
assert methods._traffic_limit_to_bytes(50, unit="gib") == 50 * 1024**3
assert methods._traffic_limit_to_bytes(512000, unit="bytes") == 512000
assert methods._traffic_limit_to_bytes(10737418240, unit="bytes") == 10737418240
client_list_src = inspect.getsource(methods.Methods.client_list)
client_add_src = inspect.getsource(methods.Methods.client_add)
client_update_src = inspect.getsource(methods.Methods.client_update)
assert '"traffic_limit": int(cli.get("totalGB", 0))' in client_list_src
assert '"totalGB": traffic_bytes' in client_add_src
assert 'new_tl = _traffic_limit_to_bytes(fields["traffic_limit"]' in client_update_src
assert 'active_network == "tcp"' in client_add_src
PY
pass "Phase-A bot traffic limits use 3X-UI byte units"

python3 - <<'PY' || fail "Phase-A system.status must report installed goVLESS version"
import asyncio
import sys
import types

sys.path.insert(0, "phase-a")
sys.modules.setdefault(
    "aiohttp",
    types.SimpleNamespace(
        ClientSession=object,
        CookieJar=lambda unsafe=False: object(),
        ClientTimeout=lambda total=None: object(),
        ClientConnectionError=Exception,
    ),
)
from govlessctl import methods


class DummyXui:
    url = "https://127.0.0.1:14978/panel"


methods._read_config_json = lambda: {"mode": "pro", "transport": "tcp", "version": "3.0.6"}
methods._systemctl_active = lambda unit: False
methods._proc_running = lambda name: False
m = methods.Methods(state=object(), xui=DummyXui(), bot_env={})
m._read_panel_url_from_creds = lambda *_a, **_kw: None
status = asyncio.run(m.system_status({}, {}))
assert status["version"] == "3.0.6", status
PY
pass "Phase-A system.status reports installed goVLESS version"

python3 - <<'PY' || fail "Phase-A Pro WebApp URL must be exposed to Telegram menu button"
import asyncio
import sys
import types

sys.path.insert(0, "phase-a")
sys.modules.setdefault(
    "aiohttp",
    types.SimpleNamespace(
        ClientSession=object,
        CookieJar=lambda unsafe=False: object(),
        ClientTimeout=lambda total=None: object(),
        ClientConnectionError=Exception,
    ),
)
from govlessctl import methods


class DummyXui:
    url = "https://127.0.0.1:14978/panel"


methods.TUNNEL_URL_NAMED_FILE = "/tmp/govless-test-no-named-tunnel-url"
methods.TUNNEL_URL_FILE = "/tmp/govless-test-no-quick-tunnel-url"
methods._read_config_json = lambda: {"mode": "pro", "domain": "lol123.uk"}
m = methods.Methods(state=object(), xui=DummyXui(), bot_env={})
res = asyncio.run(m.tunnel_url_get({}, {}))
assert res == {"url": f"https://lol123.uk/app/?v={methods.WEBAPP_CACHE_BUST}", "source": "pro"}, res
PY
pass "Phase-A Pro WebApp URL is exposed to Telegram menu button"

python3 - <<'PY' || fail "Phase-A bot link builder must mirror SSH flow/ALPN rules"
import sys
import types

sys.path.insert(0, "phase-a")
sys.modules.setdefault(
    "aiohttp",
    types.SimpleNamespace(
        ClientSession=object,
        CookieJar=lambda unsafe=False: object(),
        ClientTimeout=lambda total=None: object(),
        ClientConnectionError=Exception,
    ),
)
from govlessctl.xui_client import build_vless_links

inbounds = [{
    "id": 7,
    "port": 443,
    "protocol": "vless",
    "enable": True,
    "settings_obj": {"clients": [{
        "id": "11111111-1111-4111-8111-111111111111",
        "email": "alice",
        "flow": "",
    }]},
    "stream_obj": {
        "network": "grpc",
        "security": "tls",
        "tlsSettings": {"serverName": "example.test", "alpn": ["h2"]},
        "grpcSettings": {"serviceName": "govless svc", "multiMode": True},
    },
}]
link = build_vless_links("example.test", inbounds)[0]["link"]
assert "encryption=none" in link
assert "alpn=h2" in link
assert "serviceName=govless%20svc" in link
assert "flow=xtls-rprx-vision" not in link
PY
pass "Phase-A bot link builder mirrors SSH flow/ALPN rules"

grep -F 'params = f"encryption=none&type={transport}&security=reality"' lib/xui_api.sh >/dev/null && \
    grep -F 'params = f"encryption=none&type={transport}&security=tls&sni={server}&fp={fp}"' lib/xui_api.sh >/dev/null && \
    grep -F 'params = f"encryption=none&type={network}&{common}"' lib/xui_api.sh >/dev/null || \
    fail "SSH regenerated VLESS links must include encryption=none"
grep -F 'params = f"encryption=none&type={quote(transport)}&security=reality' lib/xui_api.sh >/dev/null && \
    grep -F 'params = f"encryption=none&type={quote(transport)}&security=tls' lib/xui_api.sh >/dev/null || \
    fail "Initial SSH VLESS link helpers must include encryption=none"
pass "VLESS link generators include encryption=none"

# Codex 025 P3 #2 — build_sub_url dead code removed (was always emitting http://
# but nothing called it; sub URLs now built inside regenerate_links_from_db).
grep -q "^build_sub_url\(\)" lib/xui.sh && \
    fail "build_sub_url is still present — should be removed (dead code per Codex 025 P3 #2)"
pass "build_sub_url dead code removed"

# Agent finding §4.5 — certbot deploy_hook restarts services after auto-renewal
grep -qE 'renewal-hooks/deploy/govless-restart\.sh' lib/website.sh && \
    grep -qE 'systemctl reload nginx' lib/website.sh || \
    fail "certbot deploy_hook not installed by setup_ssl_auto_renewal"
if ! awk '
    /^setup_ssl_auto_renewal\(\)/ { in_fn=1; saw_hook=0 }
    in_fn && /_install_certbot_deploy_hook/ { saw_hook=1 }
    in_fn && /return 0/ && !saw_hook { exit 1 }
    in_fn && /^}/ { exit saw_hook ? 0 : 1 }
' lib/website.sh; then
    fail "setup_ssl_auto_renewal must install deploy_hook before any success return"
fi
pass "certbot deploy_hook installed by setup_ssl_auto_renewal"

# Agent finding §6.4 — regen Python handles malformed inbound rows without raw traceback
grep -q "regen: inbound id=" lib/xui_api.sh || \
    fail "regen Python missing graceful malformed-row handling"
pass "regen Python logs malformed rows instead of raw traceback"

# Agent finding §13.1 — Pro nginx site has security headers
grep -q "Strict-Transport-Security" lib/website.sh && \
    grep -q "X-Frame-Options" lib/website.sh || \
    fail "Pro nginx config missing security headers (HSTS / Frame-Options)"
pass "Pro nginx config emits security headers"

# Codex 022 P2 #4 — remove_try used in remove_everything (not just defined)
grep -qE 'remove_try.*systemctl stop' lib/xui.sh || \
    fail "remove_try is defined but not wired through remove_everything"
pass "remove_try wired into remove_everything (no more silent cleanup failures)"


for label in "Proxy / VPN" "Users / Clients" "Manage" "About"; do
    grep -F "$label" phase-a/bot/handlers/menu.py >/dev/null || \
        fail "Telegram main menu missing label: $label"
done
grep -F "m:ssh:repair" phase-a/bot/handlers/menu.py >/dev/null || \
    fail "Telegram menu must keep repair as SSH-only until safe RPC exists"
grep -F "m:ssh:remove" phase-a/bot/handlers/menu.py >/dev/null || \
    fail "Telegram menu must keep remove as SSH-only until safe RPC exists"
pass "Telegram main menu mirrors SSH sections with SSH-only guardrails"

if grep -F 'url=client["link"]' phase-a/bot/handlers/clients.py >/dev/null; then
    fail "Telegram client card must not use vless:// links as inline URL buttons"
fi
grep -F "cl:link:" phase-a/bot/handlers/clients.py >/dev/null || \
    fail "Telegram client card must expose copyable VLESS link callback"
grep -F "_code(link)" phase-a/bot/handlers/clients.py >/dev/null || \
    fail "Telegram VLESS links must be HTML-escaped copyable text"
grep -F "_alert_text(" phase-a/bot/handlers/clients.py >/dev/null || \
    fail "Telegram callback alerts must cap long RPC errors"
grep -F "/addclient name [traffic_gb] [days]" phase-a/bot/handlers/clients.py >/dev/null || \
    fail "Telegram clients menu must expose add-client command help"
grep -F "cl:qrv:" phase-a/bot/handlers/clients.py >/dev/null || \
    fail "Telegram client card must expose an explicit VLESS QR callback"
grep -F "has_subscription = any(c.get(\"sub_url\") for c in clients)" phase-a/bot/handlers/clients.py >/dev/null && \
    grep -F "VLESS links, QR, traffic and status" phase-a/bot/handlers/clients.py >/dev/null || \
    fail "Telegram clients menu must not advertise subscriptions when Lite hides them"
awk '
    /def _card_kb\(client/ { in_fn=1; saw_sub=0; saw_link=0 }
    in_fn && /if sub_url:/ { saw_sub=1 }
    in_fn && /if client\.get\("link"\):/ {
        saw_link=1
        if (!saw_sub) exit 1
    }
    in_fn && /^def / && !/def _card_kb/ { exit (saw_sub && saw_link) ? 0 : 1 }
' phase-a/bot/handlers/clients.py || \
    fail "Telegram Pro client card must put subscription actions before VLESS key actions"
grep -F "prefer_subscription=True" phase-a/bot/handlers/clients.py >/dev/null && \
    grep -F "prefer_subscription=False" phase-a/bot/handlers/clients.py >/dev/null && \
    grep -F '"kind": "subscription"' phase-a/govlessctl/methods.py >/dev/null || \
    fail "Telegram QR must prefer subscription QR in Pro while keeping explicit VLESS QR"
grep -F '"update_traffic": ConfirmSpec' phase-a/bot/handlers/confirm.py >/dev/null && \
    grep -F '"update_expiry": ConfirmSpec' phase-a/bot/handlers/confirm.py >/dev/null || \
    fail "Telegram /setlimit and /setexpiry must start typed-confirm flows"
grep -F "target: CallbackQuery | Message" phase-a/bot/handlers/confirm.py >/dev/null || \
    fail "Telegram confirm flow must work from command messages and callback buttons"
grep -F "PENDING.clear(user.id)" phase-a/bot/handlers/confirm.py >/dev/null || \
    fail "Telegram confirm flow must clear pending only after exact match"
if awk '
    /if message\.text != expected:/ { in_mismatch=1 }
    in_mismatch && /^        PENDING\.clear\(user\.id\)/ { exit 1 }
    in_mismatch && /^    PENDING\.clear\(user\.id\)/ { exit 0 }
' phase-a/bot/handlers/confirm.py; then
    :
else
    fail "Telegram confirm mismatch must not cancel immediately"
fi
pass "Telegram client cards use safe links, escaped text, and retry-friendly confirms"

python3 -m unittest test_bot_regressions.py || \
    fail "Telegram bot helper unit regressions failed"
pass "Telegram bot helper unit regressions"

# ── 052/053: bot must NOT log full WebApp URL ──────────────────────────────
# Background: govless-tunnel-url-extract logs fingerprints; bot handler
# previously reintroduced the leak via LOG.info("... url=%s", url). Codex 052
# flagged this as P1. The fix logs a sha256 fingerprint instead.
if grep -F 'url=%s' phase-a/bot/handlers/webapp.py >/dev/null; then
    fail "phase-a/bot/handlers/webapp.py must NOT log full WebApp URL (use url_fp=%s sha256 fingerprint)"
fi
grep -F 'url_fp=%s' phase-a/bot/handlers/webapp.py >/dev/null || \
    fail "phase-a/bot/handlers/webapp.py must log a sha256 url_fp instead of the raw URL"
grep -F 'hashlib.sha256(url.encode' phase-a/bot/handlers/webapp.py >/dev/null || \
    fail "phase-a/bot/handlers/webapp.py must derive url_fp via hashlib.sha256"
pass "Bot WebApp menu handler logs only a URL fingerprint, never the raw tunnel URL"

# ── 052/053: Lite Mini App must mirror Pro Cache-Control: no-store ────────
grep -F 'Cache-Control' phase-a/webapp/server.py >/dev/null && \
    grep -F '"no-store"' phase-a/webapp/server.py >/dev/null || \
    fail "phase-a/webapp/server.py must emit Cache-Control: no-store to mirror Pro nginx"
pass "Lite Mini App server.py mirrors Pro nginx Cache-Control: no-store"

# ── 052/053: no tracked __pycache__/*.pyc artifacts ────────────────────────
if git ls-tree -r --name-only HEAD 2>/dev/null | grep -E '__pycache__|\.pyc$' >/dev/null; then
    fail "Tracked __pycache__/*.pyc artifacts present — run git rm --cached on them"
fi
pass "No tracked __pycache__/*.pyc artifacts"

# ── 2026-05-29 Opus QA-2000: regression pins for this session's P0s ────────
# (1) inbound.toggle must be read-modify-write, never a bare {enable} full-replace
#     (that blanked the inbound + all clients — took Pro offline).
grep -qF 'cur = await self.get_inbound(int(inbound_id))' phase-a/govlessctl/xui_client.py || \
    fail "toggle_inbound must GET the full inbound (read-modify-write); bare update wipes it"
if grep -qF 'body = {"enable": bool(enable)}' phase-a/govlessctl/xui_client.py; then
    fail "toggle_inbound still sends a bare {enable} body — DATA-LOSS regression (3X-UI update = full replace)"
fi
pass "inbound.toggle is read-modify-write (no bare {enable} full-object replace)"

# (2) caller=local must allow the bot service user (govless), not root-only.
#     Root-only (W-REG-4) returned 403 'caller uid=999 (govless)' on every bot RPC.
grep -qF 'else ("root", "govless")' phase-a/govlessctl/auth.py || \
    fail "caller=local allowed_users must include 'govless' (the bot service acct) or the bot 403s on every RPC"
pass "caller=local allows root + govless (bot not locked out)"

# (3) bot common.py imports must resolve against rpc.py (drifted deploy crash-looped the bot).
for fn in set_current_tg_id reset_current_tg_id; do
    grep -q "def ${fn}" phase-a/bot/rpc.py || \
        fail "phase-a/bot/rpc.py must define ${fn} (common.py imports it; missing -> bot ImportError crash-loop)"
done
pass "bot rpc.py provides the contextvar helpers common.py imports"

# (4) 2026-05-29: Mini App STR table must NOT self-reference L (L=STR[TG_LANG] is
#     defined ~line 1850). c830b56 wrote keys like clients_count:L.clients_count
#     -> ReferenceError 'L is not defined' at module load -> TG.ready() never fires
#     -> eternal Telegram loading placeholder (blank Mini App on Pro AND Lite).
if grep -qE '(clients_count|vpn_off|time_locale|tunnel_changed|qr_unavail|daemons_restarted):L\.' phase-a/webapp/dist/app.jsx; then
    fail "app.jsx STR table has self-ref L.<key> (clients_count:L.clients_count etc.) — blanks the Mini App (ReferenceError before TG.ready)"
fi
pass "Mini App STR table uses literals, not undefined-L self-references"

# BBR speed-up: installer must SELF-enable BBR (fq+bbr via sysctl), NOT depend on
# 3x-ui's interactive menu (BBR is menu item #24 / bbr_menu, no `x-ui bbr` CLI) —
# menu-driving breaks if items get renumbered across 3x-ui versions.
grep -F "enable_bbr() {" lib/common.sh >/dev/null && \
    [ "$(grep -cF 'enable_bbr' lib/common.sh)" -ge 2 ] && \
    grep -F "net.ipv4.tcp_congestion_control = bbr" lib/common.sh >/dev/null && \
    grep -F "net.core.default_qdisc = fq" lib/common.sh >/dev/null || \
    fail "installer must self-enable BBR (enable_bbr defined+called + fq/bbr sysctl drop-in)"
pass "installer self-enables BBR (fq+bbr) independent of x-ui menu numbering"

# Telegram-bot settings/admin menu must be wired into the SSH menu (token/admins/
# status/restart), with menu_bot i18n in BOTH languages and a bot.env writer.
grep -F "submenu_bot() {" govless.sh >/dev/null && \
    grep -F "4) submenu_bot ;;" govless.sh >/dev/null && \
    grep -F "menu_bot)" govless.sh >/dev/null && \
    grep -F "_bot_env_set BOT_TOKEN" govless.sh >/dev/null && \
    grep -F "I18N[menu_bot]=" lib/lang/ru.sh >/dev/null && \
    grep -F "I18N[menu_bot]=" lib/lang/en.sh >/dev/null || \
    fail "Telegram-bot settings menu must be wired (submenu_bot + menu_bot RU/EN + bot.env writer)"
pass "Telegram-bot settings/admin menu wired (token/admins/status/restart, RU+EN)"

# Post-install step-by-step bot wizard: offered after install (post_install_flow),
# auto-detects the admin by messaging the bot (getUpdates), offers more admins.
grep -F "bot_setup_wizard() {" govless.sh >/dev/null && \
    grep -F "_bot_detect_admin() {" govless.sh >/dev/null && \
    grep -F "getUpdates" govless.sh >/dev/null && \
    [ "$(grep -cF 'offer_bot_setup' govless.sh)" -ge 2 ] && \
    grep -F "I18N[bot_wiz_step2]=" lib/lang/ru.sh >/dev/null && \
    grep -F "I18N[bot_wiz_step2]=" lib/lang/en.sh >/dev/null || \
    fail "post-install bot wizard must be wired (offer_bot_setup called + auto-detect admin via getUpdates + RU/EN)"
pass "post-install step-by-step bot wizard wired (token -> auto-detect admin -> more admins -> web menu)"

# show_user_link_choice is called inside `while ... done < <(show_all_users)`
# (submenu_users QR) — its choice read MUST come from /dev/tty or it steals a
# user-list row and loops "invalid choice" instead of issuing the QR.
grep -F "pick < /dev/tty" lib/xui_api.sh >/dev/null || \
    fail "show_user_link_choice must read the QR/link choice from /dev/tty"
pass "QR/link-choice reads from /dev/tty (works inside the show_all_users loop)"

# SSH "Show QR" must let the operator PICK which user (numbered list), not dump
# all users / only the last one. Picker uses users_pick_qr + a /dev/tty read.
grep -F "I18N[users_pick_qr]" lib/lang/ru.sh >/dev/null && \
    grep -F "I18N[users_pick_qr]" lib/lang/en.sh >/dev/null && \
    grep -F 'read -rp "  ▸ " _qp </dev/tty' govless.sh >/dev/null || \
    fail "SSH Show-QR must offer a per-user picker (users_pick_qr), not loop all users"
pass "SSH Show-QR has a per-user picker (RU+EN)"

# Pro mode: the x-ui PANEL must be served on the DOMAIN with the domain LE cert,
# not an IP self-signed cert. configure_panel_tls must prefer the LE cert when a
# domain + /etc/letsencrypt/live/<domain> exists, save_credentials must put the
# domain in URL= for pro, and install_pro must reconfigure panel TLS AFTER the
# domain is in config.
grep -q 'live/${domain}/fullchain.pem' lib/xui.sh || \
    fail "configure_panel_tls must use the domain LE cert in pro"
grep -q 'xui_paneltls_domain' lib/xui.sh || \
    fail "configure_panel_tls missing domain-cert branch"
grep -q 'using domain certificate for' lib/lang/en.sh || \
    fail "xui_paneltls_domain text missing from en.sh"
grep -q 'URL=https://${host}:' lib/xui.sh || \
    fail "save_credentials must use domain host for pro panel URL"
grep -q 'configure_panel_tls "${LANG_CODE:-en}" "$server_ip" "$domain"' govless.sh || \
    fail "install_pro must reconfigure panel TLS with the domain after config_set domain"
pass "Pro panel uses domain + domain LE cert (not IP)"

# Pro: the FINAL on-screen credentials display (show_credentials) must also show
# the domain URL, not the IP — consistent with save_credentials + the cert.
grep -q 'Pro mode: show the panel URL on the domain (matches the domain LE cert' lib/xui_api.sh || \
    fail "show_credentials must show domain URL for pro"
grep -q 'local url="https://${host}:' lib/xui_api.sh || \
    fail "show_credentials must build URL from host (domain for pro)"
pass "show_credentials shows domain URL for pro (final screen)"

# 3X-UI download must NOT validate the tarball with the `file` command — it is
# absent on minimal images (Ubuntu 24.04), which made the gzip check fail even
# when the download succeeded ("download failed after 3 attempts"). Must use a
# dependency-free check (gzip -t / magic bytes via _is_gzip).
grep -q '_is_gzip "$tarball"' lib/xui.sh || \
    fail "3X-UI download must validate via _is_gzip, not the file command"
grep -q 'file "$tarball" 2>/dev/null | grep -qi "gzip"' lib/xui.sh && \
    fail "3X-UI download still depends on the file command for gzip check"
grep -q '^_is_gzip()' lib/xui.sh || fail "_is_gzip helper missing"
pass "3X-UI tarball gzip check is dependency-free (works without file cmd)"

# apt_update / apt_install must NOT abort the whole install when a THIRD-PARTY
# repo is broken (e.g. goVLESS's own pkg.cloudflare.com with an expired GPG key
# left over from a Lite install). Our deps come from the Ubuntu mirrors, so a
# broken extra repo must be tolerated, not fatal ("apt-get update failed").
awk '/^apt_update\(\)/,/^}/' lib/common.sh | grep -c 'apt-cache policy' >/dev/null && \
    awk '/^apt_update\(\)/,/^}/' lib/common.sh | grep -c 'apt_thirdparty_repo_warn' >/dev/null || \
    fail "apt_update must tolerate a broken third-party repo"
grep -q 'AllowInsecureRepositories=true' lib/common.sh || \
    fail "apt_install must retry past an unsigned/broken third-party repo"
grep -q 'apt_thirdparty_repo_warn' lib/lang/en.sh || fail "missing apt third-party warn key (en)"
pass "apt update/install tolerate a broken third-party repo (cloudflared GPG)"

# Fingerprint (fp=) must be selectable, not hardcoded chrome. There must be a
# select_fingerprint picker, a global XUI_FP, the config persists it, and no
# lib file still hardcodes fp=chrome in a key string.
grep -q 'select_fingerprint()' lib/xui.sh || fail "select_fingerprint picker missing"
grep -q 'XUI_FP=' lib/xui.sh || fail "XUI_FP global missing"
grep -q 'config_set "fingerprint"' govless.sh || fail "fingerprint not persisted to config"
grep -q 'fp=chrome' lib/xui_api.sh && fail "lib/xui_api.sh still hardcodes fp=chrome"
grep -q 'fp=chrome' phase-a/govlessctl/xui_client.py && fail "daemon still hardcodes fp=chrome"
grep -q 'fp_randomized' lib/lang/en.sh || fail "fingerprint i18n (en) missing"
pass "TLS fingerprint is selectable (safari default), no hardcoded fp=chrome"

# Reordered picker: recommendation top->bottom, safari is #1 (bold/default), and
# the post-install fp-change flow exists + is wired into the update path.
grep -qF '${BOLD}safari${NC}' lib/xui.sh || fail "picker option 1 must be safari (bold/recommended)"
grep -qF 'GOVLESS_FP:-safari' govless.sh || fail "lazy mode default fingerprint must be safari"
grep -q 'apply_fingerprint_to_inbounds()' lib/xui.sh || fail "apply_fingerprint_to_inbounds missing"
grep -q 'maybe_offer_fingerprint_change()' govless.sh || fail "maybe_offer_fingerprint_change missing"
grep -qE '^[[:space:]]+maybe_offer_fingerprint_change$' govless.sh || fail "fp-change offer not wired into main()"
grep -q 'fp_safari' lib/lang/ru.sh || fail "fp_safari i18n (ru) missing"
grep -q 'fp_safari' lib/lang/en.sh || fail "fp_safari i18n (en) missing"
grep -q 'fp_offer_prompt' lib/lang/ru.sh || fail "fp_offer i18n (ru) missing"
grep -q 'fp_offer_prompt' lib/lang/en.sh || fail "fp_offer i18n (en) missing"
pass "fp picker reordered (safari #1), post-update fp-change offer wired + i18n present"

# Mode switch (Lite<->Pro) must PRESERVE the fingerprint, not reset it to chrome.
# Otherwise the recreated inbound gets fp=chrome while config.json keeps the old
# value -> SSH-menu keys and bot/MiniApp keys disagree for the same client.
grep -q 'export XUI_FP=' lib/mode_switch.sh || \
    fail "switch_mode must preserve the fingerprint (export XUI_FP)"
grep -q 'config_set "fingerprint"' lib/mode_switch.sh || \
    fail "switch_mode must persist the fingerprint to config"
grep -q 'current_fp' lib/mode_switch.sh || \
    fail "switch_mode must read the existing fingerprint from the inbound snapshot"
pass "mode switch preserves the TLS fingerprint (SSH/bot keys stay consistent)"

# Lazy Pro mode: menu option 3 runs install_pro with GOVLESS_LAZY=1, auto-picking
# random template / 5 keys / TCP / safari fp, only asking for the domain.
grep -qF '""|1) GOVLESS_LAZY=1 install_pro' govless.sh || \
    fail "menu must offer lazy Pro as option 1 (default on empty Enter)"
grep -q 'GOVLESS_LAZY:-0.*=.*1' govless.sh || fail "install_pro must honour GOVLESS_LAZY"
grep -q 'pick_random_template_id' lib/templates_catalog.sh || fail "pick_random_template_id helper missing"
grep -q 'local users_count=5' govless.sh || fail "lazy mode must default to 5 keys"
grep -q 'install_lazy_title' lib/lang/en.sh || fail "lazy i18n (en) missing"
# default fingerprint must be safari (recommended)
grep -q 'GOVLESS_FP:-safari' lib/xui.sh || fail "default fingerprint must be safari"
grep -q 'if \[ "${GOVLESS_LAZY:-0}" != "1" \]; then' govless.sh || fail "lazy must guard the email prompt"
grep -q 'lazy_dns_warn' lib/lang/en.sh || fail "lazy must not block on the DNS menu"
grep -q 'install_mode_choice]="Choice (1/2/3, default 1)' lib/lang/en.sh || \
    fail "mode-select prompt (en) must show default 1 (lazy preferred)"
grep -q 'install_mode_choice]="Выбор (1/2/3, по умолчанию 1)' lib/lang/ru.sh || \
    fail "mode-select prompt (ru) must show default 1 (lazy preferred)"
# Client app links must point to INCY on both stores, and the hints must agree.
# This pin still demanded Happ long after ed8d0fe moved the product to INCY in
# govless.sh and in both language files, so the suite aborted right here and
# EVERY check below it silently stopped running. Keep it on whatever ships.
grep -q 'id6756943388' govless.sh || fail "iOS app link must be INCY (id6756943388)"
grep -q 'llc.itdev.incy' govless.sh || fail "Android app link must be INCY (llc.itdev.incy)"
grep -qiE 'hiddify|happproxy' govless.sh && fail "superseded client app (Hiddify/Happ) still referenced in govless.sh"
grep -q 'INCY' lib/lang/en.sh || fail "en app hint must mention INCY"
grep -q 'INCY' lib/lang/ru.sh || fail "ru app hint must mention INCY"
# Menu reorder: lazy=1 (default/recommended), pro=2, lite=3
grep -q '3) install_lite ;;' govless.sh || fail "lite must be menu option 3"
grep -q '2) install_pro ;;' govless.sh || fail "pro must be menu option 2"
grep install_lazy_title lib/lang/ru.sh | grep -qi 'рекоменд' || fail "ru lazy title must say рекомендуется"
grep install_lazy_title lib/lang/en.sh | grep -qi 'recommended' || fail "en lazy title must say recommended"
pass "Lazy Pro mode (auto template/5 keys/TCP/randomized, domain only) + randomized default"

# Interactive main_menu must run with errexit OFF: handlers like restart/logs/
# backup/repair and the empty user list legitimately return non-zero, and under
# `set -e` that ejected the user from the SSH menu to the shell.
# Checked by walking the errexit state down to the main_menu call rather than a
# fixed grep window: the old `grep -A2 "set +e"` broke the moment another call
# was inserted between the two, even though the guard was still there.
awk '
    /^[[:space:]]*set \+e[[:space:]]*$/ { errexit_off = 1 }
    /^[[:space:]]*set -e[[:space:]]*$/   { errexit_off = 0 }
    /^[[:space:]]*main_menu[[:space:]]*$/ && !seen { seen = 1; guarded = errexit_off }
    END { exit (guarded ? 0 : 1) }
' govless.sh || \
    fail "main_menu must run with 'set +e' (a fallible handler must not exit the installer)"
pass "main_menu runs with set +e (menu survives fallible handlers / read EOF)"

# Typed-confirm strings must use the SAME name fallback as client.list
# (email or user-<8hex>), or blank-email clients 412-loop on reset/delete/rotate.
grep -F "cli.get('email') or f'user-{uid[:8]}'" phase-a/govlessctl/methods.py >/dev/null || \
    fail "confirm strings must match client_list name fallback for blank-email clients"
pass "confirm strings match client_list name fallback (no 412-loop on blank-email clients)"

# Mini App STR.ru and STR.en must have identical key sets — an EN-missing key
# renders `undefined` (or white-screens via L.<key>.replace on the search/confirm
# screens) for English users.
python3 tools/check-str-parity.py phase-a/webapp/dist/app.jsx >/dev/null 2>&1 || \
    fail "Mini App STR.ru/STR.en key parity broken (EN-missing key -> undefined / white-screen)"
pass "Mini App STR ru/en key parity (no EN-missing keys)"

# ── goVLESS 1.4.0: cover-site template switch (SSH menu + bot + Mini App) ──
# The template picker used to exist only inside install_pro: after install the
# masquerade site could not be changed ("Сменить режим / шаблон" only switched
# the mode and Lite→Pro deployed the stub). Pin every layer of the feature.
# 1. SSH: VPN submenu item 5 → submenu_site; the lib is sourced at startup.
grep -q '5) submenu_site' govless.sh || fail "VPN submenu must expose 5) submenu_site (cover-site template switch)"
grep -q '^submenu_site()' govless.sh || fail "submenu_site() missing in govless.sh"
grep -q 'source "${SCRIPT_DIR}/lib/templates_catalog.sh"' govless.sh || \
    fail "govless.sh must source lib/templates_catalog.sh at startup (menu + --site-template-* need it)"
grep -q -- '--site-template-\*)' govless.sh && grep -q 'site_template_cli "\$@"; exit' govless.sh || \
    fail "govless.sh must route --site-template-* to site_template_cli (govlessctl entry point)"
for fn in site_template_apply site_template_apply_custom site_template_apply_random site_template_apply_stub \
          site_restore_backup site_template_cli sync_templates_catalog _tpl_page_ok; do
    grep -qE "^${fn}\(\)" lib/templates_catalog.sh || fail "$fn() missing in lib/templates_catalog.sh"
done
grep -qE '^strip_template_service_files\(\)' lib/website.sh || fail "strip_template_service_files() missing in lib/website.sh"
# Lite→Pro switch offers the picker (the stub used to be the only outcome).
grep -q 'site_offer_template_after_switch' lib/mode_switch.sh || fail "switch_mode_interactive must offer a template after Lite→Pro"
# 2. i18n: new keys in BOTH languages; the menu label must not promise a template switch it cannot do.
for key in proxy_site_template site_opt_catalog site_apply_done site_offer_after_switch site_busy \
           templates_nav_hint templates_app_shell templates_broken_assets templates_download_failed website_only_pro; do
    grep -q "I18N\[$key\]" lib/lang/ru.sh && grep -q "I18N\[$key\]" lib/lang/en.sh || fail "$key i18n key missing in ru/en"
done
grep -q 'I18N\[proxy_change_mode\]="Сменить режим (Lite ↔ Pro)"' lib/lang/ru.sh || \
    fail "proxy_change_mode must not claim to switch templates (RU)"
grep -q 'I18N\[proxy_change_mode\]="Switch mode (Lite ↔ Pro)"' lib/lang/en.sh || \
    fail "proxy_change_mode must not claim to switch templates (EN)"
# 3. deploy keeps the ownership marker (remove_site_only refused to clean the web root without it)
#    and strips service files (README/LICENSE/package.json give the template and author away).
awk '/^deploy_template_to_nginx\(\)/{f=1} f&&/govless-owned/{m=1} f&&/strip_template_service_files "\$WEBSITE_ROOT"/{s=1} f&&/^}/{exit} END{exit !(m&&s)}' lib/website.sh || \
    fail "deploy_template_to_nginx must re-create .govless-owned and call strip_template_service_files"
grep -q '__stub__' lib/website.sh || fail "deploy_stub_site must write the __stub__ template marker"
# 4. catalog: the verified library (33 000+), valid, every category still localized (checked above).
if command -v jq &>/dev/null; then
    [ "$(jq '[.categories[].templates[]] | length' templates_catalog.json)" -ge 30000 ] || \
        fail "templates_catalog.json must be the verified 33k library (site-templates-library skill)"
fi
python3 phase-a/govlessctl/catalog_tool.py validate templates_catalog.json >/dev/null 2>&1 || \
    fail "templates_catalog.json fails catalog_tool.py validate (dup id / repo, bad url)"
# 5. daemon: RPC methods for the bot / Mini App; apply runs as a background job (clones exceed the 30 s RPC timeout).
for m in site.template_status site.template_categories site.template_list site.template_get \
         site.template_random site.template_apply site.template_job; do
    grep -qF "\"$m\": self." phase-a/govlessctl/methods.py || fail "govlessctl dispatch table lacks $m"
done
grep -q 'create_task(self._site_job_run' phase-a/govlessctl/methods.py || \
    fail "site.template_apply must run the installer as a background job (not inline)"
grep -q '^from .catalog_tool import Catalog' phase-a/govlessctl/methods.py || \
    fail "methods.py must read the catalog through catalog_tool.Catalog (mtime cache, 14 MB file)"
grep -q 'def get_by_key' phase-a/govlessctl/catalog_tool.py || fail "catalog_tool.Catalog.get_by_key missing (bot callback keys)"
# 6. bot: handler registered BEFORE the confirm catch-all router, commands + menu buttons present.
grep -q 'from handlers import site as h_site' phase-a/bot/bot.py && grep -q 'dp.include_router(h_site.router)' phase-a/bot/bot.py || \
    fail "bot.py must register handlers/site.py"
awk '/include_router\(h_site.router\)/{s=NR} /include_router\(h_confirm.router\)/{c=NR} END{exit !(s && c && s < c)}' phase-a/bot/bot.py || \
    fail "site router must be included BEFORE the confirm catch-all router (else /site is swallowed)"
grep -q 'callback_data="m:site"' phase-a/bot/handlers/menu.py || fail "bot menu must link to the cover-site screen (m:site)"
grep -q 'command="site"' phase-a/bot/bot.py || fail "/site command must be registered in set_my_commands"
grep -q '/site \[word\]' phase-a/bot/handlers/start.py || fail "/help must document /site"
# 7. Mini App: route + screen + home tile, and app.js rebuilt from app.jsx (STR parity is checked above).
grep -q 'hash.startsWith("#/site")' phase-a/webapp/dist/app.jsx || fail "Mini App must route #/site"
grep -q 'function SiteTemplateScreen' phase-a/webapp/dist/app.jsx || fail "Mini App SiteTemplateScreen missing in app.jsx"
grep -q 'function SiteTemplateScreen' phase-a/webapp/dist/app.js || \
    fail "app.js not rebuilt after app.jsx change (NODE_PATH=<babel> node tools/build-webapp.js)"
grep -q '\[L.site_template, "#/site"\]' phase-a/webapp/dist/app.jsx || fail "Mini App home must show the cover-site tile"
# 8. phase-a installer syncs the catalog for the daemon (the bot may run before the SSH menu ever does).
grep -q 'templates_catalog.json' phase-a/systemd/install/install_phase_a.sh || \
    fail "install_phase_a.sh must sync templates_catalog.json to /opt/govless"
pass "cover-site template switch: SSH menu + bot + Mini App on one backend (33k verified catalog)"

# QA 1.4.0 BUG-02: an update (maybe_sync_version -> install_phase_a.sh) redeploys the
# Python code but `systemctl start` is a no-op on a running unit, so the daemon and
# the bot kept running the OLD code (no site.template_* RPC, no «Cover site» button)
# until a manual restart. The installer must restart units that are already running.
{ grep -q 'systemctl try-restart govlessctl\.service' phase-a/systemd/install/install_phase_a.sh && \
  grep -q 'systemctl try-restart govless-bot\.service' phase-a/systemd/install/install_phase_a.sh; } || \
    fail "install_phase_a.sh must try-restart running govlessctl/govless-bot after redeploying code (update path)"
grep -q '_apt_lock_wait()' phase-a/systemd/install/install_phase_a.sh || \
    fail "install_phase_a.sh must wait for the apt lock (fresh-server unattended-upgrades, BUG-01)"
pass "phase-a installer restarts running services after redeploy and waits for the apt lock"

# QA 1.4.0 follow-ups from the live run (journal BUG-03..07 + P3s).
grep -q 'TEMPLATES_ZERO_IS_BACK=1 interactive_template_selection' lib/templates_catalog.sh || \
    fail "post-install catalog picker must treat 0 as Back, not silently deploy the stub (QA BUG-04)"
grep -q 'template_dir/.govless_template_source' lib/website.sh || \
    fail "deploy_template_to_nginx must keep the custom-git source when restoring a backup (QA BUG-05)"
grep -q 'TEMPLATES_CACHE/.git_err' lib/templates_catalog.sh || \
    fail "git error file must live inside the download cache (QA BUG-03: /tmp/govless_git_err leak)"
grep -q 'TEMPLATE_DL_ERROR="timeout"' lib/templates_catalog.sh && grep -q 'I18N\[custom_git_timeout\]' lib/lang/ru.sh && grep -q 'I18N\[custom_git_timeout\]' lib/lang/en.sh || \
    fail "custom git clone timeout must be reported as a timeout, not download_failed (QA BUG-07)"
grep -q '"GOVLESS_LANG": job.get("lang")' phase-a/govlessctl/methods.py && grep -q 'GOVLESS_LANG' lib/templates_catalog.sh || \
    fail "daemon must pass the client language to the installer (QA BUG-06 mixed RU/EN)"
! grep -q 'chmod -R 755 "\$WEBSITE_ROOT"' lib/website.sh || fail "web root files must not be chmod 755 (QA B13)"
pass "QA follow-ups: catalog Back, restore keeps source, git-err in cache, clone timeout, client language, file perms"

# QA 1.4.0 second wave (report 098).
# BUG-13 [P1]: a third-party template with `passwd.html -> /etc/passwd` served
# system files and nginx logs over HTTPS. Strip symlinks on download AND deploy,
# and make nginx refuse to follow any that slip through.
grep -q 'find "$root" -type l -delete' lib/website.sh || \
    fail "strip_template_service_files must delete symlinks from the web root (QA BUG-13)"
grep -c 'type l -delete' lib/templates_catalog.sh | grep -qE '^[2-9]' || \
    fail "download_template/custom git must drop symlinks before verification (QA BUG-13)"
[ "$(grep -c 'disable_symlinks on from=\$document_root' lib/website.sh)" -ge 2 ] || \
    fail "both nginx configs (pro+lite) must set disable_symlinks (QA BUG-13)"
# BUG-14 [P2]: the Pro vhost is rewritten on every install/mode switch and used
# to drop the Mini App include, leaving /app/ and /api/rpc at 404.
grep -q 'WEBAPP_INCLUDE_PLACEHOLDER' lib/website.sh && \
    grep -q 'snippets/govless-webapp.conf' lib/website.sh || \
    fail "generate_nginx_pro_config must re-add the govless-webapp.conf include (QA BUG-14)"
# BUG-11 [P2]: Pro->Lite changes the Mini App URL without touching tunnel.url*,
# so an mtime-only watcher kept a dead Pro URL on the menu button.
grep -qE 'url_now (==|!=) (last_url|prev_url|_applied_url)' phase-a/bot/handlers/webapp.py || \
    fail "tunnel_watcher must compare the effective URL, not only file mtimes (QA BUG-11)"
pass "QA wave 2: symlink hardening, webapp include survives rewrite, menu button follows mode switch"

# i18n 2026-09-09: lib/egress.sh («Прокси для API Telegram») printed 100%
# hardcoded Russian — an English user got a fully Russian screen (menu, statuses,
# errors, the htop-style dashboard). Every user-facing string now comes from
# I18N. Pin both halves: no Russian may creep back into the module, and the
# egr_* key set must stay symmetric across ru/en (a one-sided key renders as its
# own name in the other language).
# NOTE: the Cyrillic scan runs in python3 on purpose — `grep '[А-Яа-я]'` under
# LC_ALL=C matches the bytes of —, ↑, ✓, · too and reports phantom hits.
_egr_ru_hits=$(python3 - <<'PY'
import io, re
n = 0
for line in io.open("lib/egress.sh", encoding="utf-8"):
    if line.lstrip().startswith("#"):
        continue
    if re.search(r'(echo|printf|log_[a-z]+)', line) and re.search(r'[А-Яа-яЁё]{4,}', line):
        n += 1
print(n)
PY
)
[ "${_egr_ru_hits:-1}" -eq 0 ] || \
    fail "lib/egress.sh has ${_egr_ru_hits} hardcoded Russian user string(s) — route them through \$(t …)/\$(tf …)"
_egr_ru_keys=$(grep -cE '^I18N\[egr_' lib/lang/ru.sh || true)
_egr_en_keys=$(grep -cE '^I18N\[egr_' lib/lang/en.sh || true)
[ "${_egr_ru_keys:-0}" -eq "${_egr_en_keys:-0}" ] && [ "${_egr_ru_keys:-0}" -ge 85 ] || \
    fail "egr_* keys out of sync (ru=${_egr_ru_keys} en=${_egr_en_keys}) — every egress key must exist in BOTH languages"
grep -qF '$(t egr_title)' lib/egress.sh && grep -qF '$(t egr_add)' lib/egress.sh || \
    fail "egress dashboard title / F-key bar must render from I18N, not literals"
pass "lib/egress.sh fully i18n (no hardcoded Russian) + egr_* keys symmetric in ru/en"
# QA 1.4.0 migration run (report 099).
# BUG-19 [P0]: config_get ALWAYS exits 0, so `$(config_get mask_domain || echo ...)`
# never fell back; Pro->Lite built dest ":443" and xray OOM-killed the box.
grep -q 'config_get mask_domain ""' lib/mode_switch.sh || \
    fail "mode switch must pass a default to config_get, not rely on || (QA BUG-19)"
grep -q 'REALITY_FALLBACK_DOMAIN' lib/reality_domains.sh && grep -q 'REALITY_FALLBACK_DOMAIN' lib/mode_switch.sh || \
    fail "a fallback masking domain must exist and be used (QA BUG-19)"
grep -q 'api_bad_mask_domain' lib/xui_api.sh || \
    fail "api_create_reality_inbound must refuse an empty/invalid masking domain (QA BUG-19)"
grep -q 'mask_domain.startswith("www.")' lib/xui_api.sh || \
    fail "serverNames must not produce www.www.<domain> (QA BUG-23)"
# BUG-15 [P1]: the live state.db lives in /var/lib/govless since Rule 3a.
grep -q 'rm -rf /var/lib/govless' lib/xui.sh || \
    fail "remove_everything must delete /var/lib/govless (admin_claimed survived a full wipe — QA BUG-15)"
grep -q '/var/lib/govless/state.db' lib/xui.sh || \
    fail "backup must archive the live state.db, not only the legacy one (QA BUG-15)"
# BUG-16 [P2] + B1-04 (v1.5.7): git-free SHA-pinned tarball loader writes .install-source
# and verifies the installed branch before reporting success.
grep -q 'Accept: application/vnd.github.sha' bootstrap.sh || \
    fail "bootstrap.sh must resolve commit SHA via application/vnd.github.sha (B1-04)"
grep -qE 'Could not switch (to \$BRANCH|\$INSTALL_DIR to branch)' bootstrap.sh || \
    fail "bootstrap must not print success when the branch did not change (QA BUG-16)"
# BUG-17 [P2]: updates never regenerated the Pro vhost, so later hardening
# (disable_symlinks, Mini App include) never reached updated servers.
grep -q 'version_update_nginx' govless.sh || \
    fail "maybe_sync_version must regenerate the Pro nginx config on update (QA BUG-17)"
# BUG-18 [P1]: mode switch rewrote nginx before creating the inbound and rolled
# back only the inbound.
grep -q 'nginx_snapshot' lib/mode_switch.sh || \
    fail "switch_mode must roll the nginx vhost back when the new inbound fails (QA BUG-18)"
# BUG-20 [P2]: deleting "only the site" removed the certificate while leaving a
# foreign web root in place, and still reported success.
grep -q 'remove_site_cert_kept' lib/xui.sh && grep -q 'remove_site_partial' lib/xui.sh || \
    fail "remove_site_only must keep the cert and report honestly when the web root is not ours (QA BUG-20)"
pass "QA migration wave: reality fallback domain, state.db wipe, branch switching, vhost refresh, atomic mode switch"

# Panel-access screen (Mini App / bot): the password field used to print the
# bcrypt hash straight from x-ui.db, the port fell back to a hardcoded 2053
# while the URL line showed the real random port, and an absent panel.access
# marker was read as "127.0.0.1" so a world-open panel was badged SSH-only.
grep -q 'def _panel_credentials' phase-a/govlessctl/methods.py || \
    fail "panel.access_get must read the plaintext password from credentials, not x-ui.db"
grep -q 'BCRYPT_RE' phase-a/govlessctl/methods.py || \
    fail "panel.access_get must never return a bcrypt hash as the password"
grep -q '_xui_web_settings' phase-a/govlessctl/methods.py || \
    fail "panel.access_get must take listen/port from x-ui.db (real values, not 2053)"
grep -q 'password_available' phase-a/govlessctl/methods.py || \
    fail "panel.access_get must tell clients whether a usable password exists"
grep -q 'pw_unavailable' phase-a/webapp/dist/app.jsx && grep -q 'pw_unavailable' phase-a/webapp/dist/app.js || \
    fail "Mini App must explain where to get the password instead of showing nothing (rebuild app.js)"
pass "panel access screen: real password or an honest hint, real port, real listen mode"

# QA truthfulness audit (report 100) — P1 batch.
# BUG-26/27: five notification switches were wired to nothing — the prefs file
# had no reader and the notify queue had no consumer, yet notify-admins replied
# {"sent": true}. BUG-28: "Rotate credentials" called a method that did not exist.
grep -q 'async def notify_watcher' phase-a/bot/handlers/webapp.py || \
    fail "bot must drain /run/govless/notify.queue and deliver notifications (QA BUG-27)"
grep -q 'notify_watcher(bot)' phase-a/bot/bot.py || \
    fail "notify_watcher must be started alongside tunnel_watcher (QA BUG-27)"
grep -q '_wants_event' phase-a/bot/handlers/webapp.py || \
    fail "delivery must honour each admin's notification switches (QA BUG-26)"
grep -q 'NOTIFY_EVENTS' phase-a/govlessctl/methods.py || \
    fail "daemon must publish the list of events it can actually raise (QA BUG-26)"
! grep -q 'traffic_limit_reached' phase-a/govlessctl/methods.py || \
    fail "traffic_limit_reached has no producer — it must not be offered as a switch"
grep -q '"panel.creds_rotate": self.panel_creds_rotate' phase-a/govlessctl/methods.py || \
    fail "panel.creds_rotate must exist — the Mini App button calls it (QA BUG-28)"
grep -q 'ROTATE PANEL' phase-a/govlessctl/methods.py || \
    fail "credential rotation must require a typed confirmation"
# BUG-32: an RPC hiccup was reported to admins as "tunnel cleared" and stripped
# the Open app button on a healthy box.
grep -q 'UNKNOWN_URL' phase-a/bot/handlers/webapp.py || \
    fail "the bot must tell 'daemon unreachable' apart from 'no tunnel' (QA BUG-32)"
pass "notifications actually deliver, credential rotation exists, RPC errors are not 'tunnel gone'"

# QA truthfulness audit (report 100) — P2 batch.
grep -q 'const online = cs.filter(c=>c.enabled && c.online).length' phase-a/webapp/dist/app.jsx || \
    fail "Home must count clients that are ONLINE under the 'clients online' label (QA BUG-24)"
grep -q '"x-ui", "-v"' phase-a/govlessctl/methods.py || \
    fail "panel version must come from x-ui itself, not the first vN.N string in the binary (QA BUG-25)"
! grep -q 'cfg.get("transport", "reality")' phase-a/govlessctl/methods.py || \
    fail "'reality' is not a transport — do not invent it as a default (QA BUG-34)"
grep -q '\[ "$mode" = "lite" \] && echo -e "  $(t config_mask)' govless.sh || \
    fail "the dashboard must not show a Reality masking domain in Pro (QA BUG-29)"
grep -q 'https://\${domain}/' lib/templates_catalog.sh || \
    fail "site check must hit the real public HTTPS, not a loopback with a fake Host (QA BUG-30)"
! grep -q '"GPL-3.0"' phase-a/webapp/dist/app.jsx || \
    fail "About must not claim GPL-3.0 — goVLESS is Source-Available (QA BUG-31)"
pass "truthful counters, versions, transport, masking line, site check and licence"

# QA truthfulness audit (report 100) — P3 batch.
grep -q '"B","KiB","MiB","GiB","TiB"' phase-a/webapp/dist/app.jsx || \
    fail "1024-based sizes must be labelled KiB/MiB/GiB (QA BUG-35)"
grep -q 'kind={info.mode==="ssh-only"?"ok":"warn"}' phase-a/webapp/dist/app.jsx || \
    fail "a publicly reachable panel must not get a green OK badge (QA BUG-36)"
grep -q '"realitySettings": reality_public or None' phase-a/govlessctl/methods.py || \
    fail "inbound.list must return the stream so the Reality block can render (QA BUG-37)"
! grep -q 'privateKey' phase-a/webapp/dist/app.jsx || \
    fail "the Reality private key must never be shipped to the Mini App"
grep -q 'unit == "gib"' phase-a/govlessctl/methods.py || \
    fail "traffic limits must take an explicit unit, not guess by magnitude (QA BUG-40)"
grep -q 'dashboard_xui_ver\]="Версия 3X-UI:"' lib/lang/ru.sh || \
    fail "the dashboard version line must say which product it belongs to (QA BUG-39)"
pass "units, badges, Reality block and traffic limits say what they mean"

# ── Loader must be 100% git-free, SHA-pinned via 0600 curl --config, and write .install-source (B1-04) ──
for _ldr in bootstrap.sh install.sh; do
    if grep -vE '^[[:space:]]*#' "$_ldr" | grep -qE 'git[[:space:]]+(clone|fetch|checkout|pull|reset|ls-remote)|apt-get.*install.*\bgit\b'; then
        fail "$_ldr must not use git clone/fetch/checkout or install git via apt-get (B1-04)"
    fi
    grep -qF 'Accept: application/vnd.github.sha' "$_ldr" || \
        fail "$_ldr must resolve 40-hex commit SHA via application/vnd.github.sha (B1-04)"
    grep -qF -- '--config' "$_ldr" || \
        fail "$_ldr must pass Authorization header only via 0600 curl --config (B1-04)"
    grep -qF '.install-source' "$_ldr" || \
        fail "$_ldr must write .install-source with branch= and sha= (B1-04)"
    grep -qF '.gopack-ref' "$_ldr" || \
        fail "$_ldr must write .gopack-ref alongside .install-source (B1-04)"
    grep -qF '.prev.$$' "$_ldr" || \
        fail "$_ldr must atomically swap INSTALL_DIR via .prev.\$\$ backup (B1-04)"
done
_guard_ln="$(grep -n 'if \[ "\$NOW_BRANCH" != "\$BRANCH" \]' bootstrap.sh | head -1 | cut -d: -f1)"
_claim_ln="$(grep -nF 'Updated to latest $BRANCH' bootstrap.sh | head -1 | cut -d: -f1)"
[ -n "$_guard_ln" ] && [ -n "$_claim_ln" ] && [ "$_guard_ln" -lt "$_claim_ln" ] || \
    fail "bootstrap.sh must verify NOW_BRANCH == BRANCH BEFORE printing 'Updated to latest'"
grep -qF "Asked for branch '\$BRANCH', but the repo is unreachable." bootstrap.sh || \
    fail "bootstrap.sh must refuse to run when the repo is unreachable AND a different branch was requested"
grep -qF 'NO update was applied' bootstrap.sh || \
    fail "bootstrap.sh must say plainly that no update happened when it falls back to the local copy"
pass "bootstrap.sh and install.sh are git-free SHA-pinned curl --config loaders and verify branch switches"

# ── A foreign tree (e.g. free goVLESS Lite) is replaced atomically, never "updated" ──
grep -q '^repo_id()' bootstrap.sh || fail "bootstrap.sh must compare the existing tree's origin with \$REPO before updating it (Lite takeover)"
grep -qF 'NEW_DIR="${INSTALL_DIR}.new.$$"' bootstrap.sh || \
    fail "bootstrap.sh must stage next to the install dir and swap only on success"
grep -qF 'PREV_DIR="${INSTALL_DIR}.prev.$$"' bootstrap.sh || \
    fail "bootstrap.sh must swap via .prev.\$\$ backup"
pass "bootstrap.sh replaces a foreign (Lite) tree atomically and preserves the old tree on failure"

# `test -r /dev/tty` succeeds on a device node the process cannot open: with no
# controlling terminal (systemd, cron, ssh without -t) the exec died with
# "/dev/tty: No such device or address" right after printing "✓ Ready".
# Comment lines stripped first: the comment explaining the fix names the old
# expression, and a naive grep would match its own explanation.
if grep -vE '^[[:space:]]*#' bootstrap.sh | grep -qF '[ -r /dev/tty ]'; then
    fail "bootstrap.sh must OPEN /dev/tty to test it, not use 'test -r' (ENXIO kills the exec with no controlling terminal)"
fi
grep -qF '(exec 3</dev/tty) 2>/dev/null' bootstrap.sh || \
    fail "bootstrap.sh must probe /dev/tty by opening it"
pass "bootstrap.sh survives having no controlling terminal"

# Sync-only mode: goInstaller (and anyone verifying a branch move on a live
# server) must be able to bring the checkout to a branch and read .install-source +
# GOVLESS_VERSION without an install starting underneath them.
grep -qF 'GOVLESS_BOOTSTRAP_ONLY:-0' bootstrap.sh || \
    fail "bootstrap.sh must support GOVLESS_BOOTSTRAP_ONLY=1 (sync the checkout, verify, exit without installing)"
pass "bootstrap.sh has a sync-only mode (no install kicked off when only the branch is wanted)"

# End-to-end: drive the real bootstrap.sh & install.sh through SHA-pinned tarball
# install, main<->test switch, 404 missing branch, legacy .git migration, foreign
# Lite replacement, and offline same-branch vs cross-branch against a local HTTP mock.
bash tools/bootstrap_branch_switch_test.sh >/dev/null 2>&1 || \
    fail "bootstrap branch switching is broken — run 'bash tools/bootstrap_branch_switch_test.sh' for detail"
pass "bootstrap & install SHA-pinned tarball loader works end-to-end"

# ── Ядро AmneziaWG должно браться с диска, а не из приватного репозитория ───
# egress_ensure_awg ходил за amneziawg-go/awg на raw.githubusercontent в
# ПРИВАТНЫЙ potap1978/go-all. Без GH_TOKEN в окружении это 404, а в окружении
# его нет ни у кого, кто открыл меню ярлыком govless: токен живёт только внутри
# запуска bootstrap.sh. При этом оба бинарника всё время лежали в bin/ того же
# клона. Пользователи упирались в «Задайте GitHub PAT (меню 8 → 6)» — пункта с
# таким номером не существует, и ни одна строка кода не читает сохранённый PAT.
grep -qF 'egress_awg_copy_from_checkout()' lib/egress.sh || \
    fail "lib/egress.sh must have egress_awg_copy_from_checkout (ядро берётся из bin/ локального клона)"
_copy_ln="$(grep -n 'egress_awg_copy_from_checkout "\$arch"' lib/egress.sh | head -1 | cut -d: -f1)"
_curl_ln="$(grep -n 'raw.githubusercontent.com/\${AWG_REPO}' lib/egress.sh | head -1 | cut -d: -f1)"
[ -n "$_copy_ln" ] && [ -n "$_curl_ln" ] && [ "$_copy_ln" -lt "$_curl_ln" ] || \
    fail "egress_ensure_awg must try the local checkout BEFORE the network (приватный репозиторий = 404 без токена)"
if grep -rh --include='*.sh' -v '^[[:space:]]*#' lib/ | grep -qF 'меню 8 → 6'; then
    fail "подсказка зовёт в «меню 8 → 6» — такого пункта нет, и сохранённый PAT никто не читает"
fi
for _b in bin/amneziawg-go-linux-amd64 bin/awg-linux-amd64; do
    [ -s "$_b" ] || fail "$_b отсутствует — ядро AmneziaWG неоткуда взять локально"
done
pass "ядро AmneziaWG берётся из локального клона, подсказка не врёт"

bash tools/awg_core_selftest.sh >/dev/null 2>&1 || \
    fail "ядро AmneziaWG не готовится с диска — запусти 'bash tools/awg_core_selftest.sh'"
pass "awg_core_selftest: ядро готовится без сети и без токена"

# ── «Удалить ВСЁ» must also take down the Telegram-API egress ─────────────
# remove_everything stopped only the units in its own list; govless-egress,
# govless-awg@kawgN, govless-awg-reconcile.timer and govless-egress-probe.timer
# survived the wipe (xray kept listening on 10808, kawg1 kept the tunnel) and
# failed at the next boot on binaries that were already deleted.
awk '/^remove_everything\(\)/,/^}/' lib/xui.sh | grep -c 'egress_disable' >/dev/null || \
    fail "remove_everything must call egress_disable (govless-egress + kawg legs + probe survive «Удалить ВСЁ»)"
awk '/^remove_everything\(\)/,/^}/' lib/xui.sh | grep -c 'govless-awg-reconcile.timer' >/dev/null || \
    fail "remove_everything must disable govless-awg-reconcile.timer and drop the govless-awg@ unit files"
pass "«Удалить ВСЁ» tears down the Telegram-API egress (xray, kawg legs, timers)"

# ── First-admin claim must work when bot.env already existed ───────────────
# bot.env is created before the bot by the Telegram-API proxy (BOT_PROXY) and by
# the token prompt (BOT_TOKEN). install_govless_user.sh generated
# ADMIN_CLAIM_TOKEN only for a brand-new file, so «/admin <ADMIN_CLAIM_TOKEN>»
# — the path printed by the installer and by the bot itself — failed with
# "ADMIN_CLAIM_TOKEN not configured" on exactly those installs.
grep -q 'added missing' phase-a/systemd/install/install_govless_user.sh || \
    fail "install_govless_user.sh must add ADMIN_CLAIM_TOKEN & co to a pre-existing bot.env (first-admin claim was a dead end)"
_tmpenv="$(mktemp)"; printf 'BOT_PROXY=socks5://127.0.0.1:10808\n' > "$_tmpenv"
_out="$(BOT_ENV="$_tmpenv" GROUP_NAME="$(id -gn)" bash -c '
    _added=""; _has_key() { grep -qE "^$1=." "$BOT_ENV"; }
    if ! _has_key ADMIN_CLAIM_TOKEN; then printf "ADMIN_CLAIM_TOKEN=%s\n" "$(openssl rand -hex 16)" >>"$BOT_ENV"; _added="$_added ADMIN_CLAIM_TOKEN"; fi
    echo "$_added"' 2>/dev/null)"
grep -qE '^ADMIN_CLAIM_TOKEN=[0-9a-f]{32}$' "$_tmpenv" && grep -q '^BOT_PROXY=socks5' "$_tmpenv" || \
    fail "ensure-keys logic must append ADMIN_CLAIM_TOKEN without touching existing lines"
rm -f "$_tmpenv"
pass "pre-existing bot.env gets ADMIN_CLAIM_TOKEN (first-admin claim path alive)"

# ── Pro + XHTTP/gRPC silently loses the cover site ──────────────────────────
# The VLESS inbound serves the site through `fallbacks: [{dest: 80}]`, and Xray
# honours fallbacks only on the TCP transport. Picking XHTTP/gRPC in Pro gave a
# working panel and VPN with an https://domain that never opens — the exact
# «panel works, site does not» complaint. Pro now warns and asks before non-TCP.
grep -q 'select_transport pro' govless.sh || fail "install_pro must call select_transport with the pro hint"
awk '/^select_transport\(\)/,/^}/' lib/xui.sh | grep -c 'transport_pro_confirm' >/dev/null || \
    fail "select_transport must ask for confirmation before XHTTP/gRPC in Pro (cover site needs TCP fallback)"
for _l in ru en; do grep -q 'I18N\[transport_pro_warn\]' "lib/lang/${_l}.sh" && grep -q 'I18N\[transport_pro_confirm\]' "lib/lang/${_l}.sh" || \
    fail "transport_pro_warn/confirm missing in lib/lang/${_l}.sh"; done
pass "Pro warns that XHTTP/gRPC kill the https cover site and asks before continuing"

# ── «Установить / Обновить» on an installed server must not switch modes ────
# select_and_install showed the Lite/Pro picker regardless of config.mode, so
# «1 → 1 → 3» on a Pro server overwrote the cover site with the stub, rewrote
# the Pro vhost (ACME location + Mini App include gone) and set mode=lite while
# the 443 inbound stayed TLS (QA U-01). Now an installed mode is reinstalled
# only as itself; switching is VPN → 4, code updates are goinstall.
awk '/^select_and_install\(\)/,/^}/' govless.sh | grep -c 'reinstall_confirm' >/dev/null || \
    fail "select_and_install must refuse to change the installed mode (reinstall only as the current mode)"
for _l in ru en; do for _k in reinstall_title reinstall_current reinstall_hint_switch reinstall_hint_update reinstall_confirm; do
    grep -q "I18N\[${_k}\]" "lib/lang/${_l}.sh" || fail "${_k} missing in lib/lang/${_l}.sh"; done; done
pass "reinstall keeps the installed mode; mode switch and code update are pointed to their real menus"

# ── Bot wizard: never claim success without an admin; show the claim command ─
# The wizard printed «Бот настроен ✓» with an empty admin list, and the bot then
# demanded «/admin <ADMIN_CLAIM_TOKEN>» — a secret nobody had displayed (QA U-06).
# «Установить бота» must continue into the wizard instead of an English NEXT
# STEP block that tells people to edit bot.env by hand (QA U-14).
awk '/^bot_setup_wizard\(\)/,/^}/' govless.sh | grep -c 'bot_wiz_no_admin' >/dev/null || \
    fail "bot_setup_wizard must print the /admin <token> command when no admin was bound"
grep -q 'bot_install_phasea; _bot_installed && bot_setup_wizard' govless.sh || \
    fail "submenu_bot item 1 must run the wizard right after installing phase-a"
for _l in ru en; do grep -q 'I18N\[bot_wiz_no_admin\]' "lib/lang/${_l}.sh" || fail "bot_wiz_no_admin missing in ${_l}"; done
pass "bot wizard is honest about a missing admin and installs → wizard in one go"

# ── Bot wizard must reach api.telegram.org through the Telegram-API proxy ─────
# On RU hosting api.telegram.org is unreachable directly; the bot itself uses
# BOT_PROXY, but the wizard's getMe/getUpdates went direct and looped on
# «Telegram не подтвердил токен» (QA U-05).
grep -q '^_tg_curl_args()' govless.sh || fail "govless.sh must derive curl proxy args from BOT_PROXY (_tg_curl_args)"
awk '/^_bot_getme\(\)/,/^}/' govless.sh | grep -c '_tg_curl_args' >/dev/null || fail "_bot_getme must honour BOT_PROXY"
awk '/^_bot_detect_admin\(\)/,/^}/' govless.sh | grep -c '_tg_curl_args' >/dev/null || fail "_bot_detect_admin must honour BOT_PROXY"
if awk '/^_bot_detect_admin\(\)/,/^}/' govless.sh | grep -c 'urllib.request.urlopen' >/dev/null; then
    fail "_bot_detect_admin still uses urllib (cannot use the SOCKS5 egress)"; fi
pass "bot wizard talks to Telegram through BOT_PROXY when the egress is configured"

# ── Sysadmin-critic P0/P1 fixes (2026-09-22) ─────────────────────────────────
grep -q 'payload\["caller"\] = "webapp"' phase-a/webapp/server.py || \
    fail "Lite relay must force caller=webapp (client-chosen caller:local gave full RPC through the tunnel — S-01)"
grep -q '_RL_BUCKETS_LOCAL' phase-a/govlessctl/daemon.py || \
    fail "rate limit must keep local callers apart from internet traffic (one bucket = DoS of the bot — S-02)"
grep -q -- '--egress-probe)    trap _gv_cleanup_ephemeral_runtime_dir EXIT' govless.sh || \
    fail "systemd entry modes must replace EXIT cleanup_temp_files with ephemeral-only trap (probe timer killed panel sessions — S-03, R6-REV-02)"
grep -q "INSERT INTO settings (key, value) VALUES ('webListen'" phase-a/govlessctl/methods.py || \
    fail "panel.access_set must INSERT webListen (UPDATE on a fresh install matched nothing — S-07)"
grep -qE 'self\.xui\.username(, self\.xui\.password)? = new_user' phase-a/govlessctl/methods.py || \
    fail "panel.creds_rotate must refresh the live XuiClient (write RPCs died until restart — S-05)"
grep -qE '_local_panel_url_from_db\([^)]*\)' phase-a/govlessctl/xui_client.py || \
    fail "XuiClient must prefer the loopback panel URL (public URL breaks SSH-only/NAT/self-signed — S-06)"
grep -q 'listen \\\[::\\\]:80\\b/d' lib/website.sh || \
    fail "nginx configs must drop [::]:80 when the kernel has no IPv6 (S-16)"
grep -q 'if \[ "\$_phasea_ok" = 1 \]; then config_set "version"' govless.sh || \
    fail "maybe_sync_version must record the version only after phase-a redeploy succeeded (S-15)"
pass "sysadmin-critic P0/P1: relay caller, rate-limit scoping, trap-free probes, webListen insert, live creds, loopback panel URL, IPv6 listen, version-after-redeploy"

# ── User-critic P2 follow-ups (2026-09-22) ──────────────────────────────────
awk '/^install_pro\(\)/,/^}/' govless.sh | grep -c 'pro_domain_retry' >/dev/null || fail "install_pro must re-ask a bad domain instead of aborting the installer (U-03)"
awk '/^install_pro\(\)/,/^}/' govless.sh | grep -c 'pro_bad_email' >/dev/null || fail "install_pro must validate the LE email (U-04)"
grep -q 'govless_certbot.log' lib/website.sh || fail "certbot output must be kept and shown on failure (U-04)"
awk '/^submenu_manage\(\)/,/^}/' govless.sh | grep -c 'show_credentials' >/dev/null || fail "Manage menu must be able to show the panel credentials again (U-09)"
grep -q 'I18N\[dns_menu_exit\]="Отменить установку' lib/lang/ru.sh || fail "DNS menu must not promise a main menu on a first install (U-10)"
for _l in ru en; do for _k in pro_domain_retry pro_bad_email manage_show_creds; do grep -q "I18N\[${_k}\]" "lib/lang/${_l}.sh" || fail "${_k} missing in ${_l}"; done; done
pass "domain/email prompts recover, certbot errors visible, panel creds re-viewable, DNS menu honest"

grep -q 'forced renewal refused' phase-a/govlessctl/methods.py || \
    fail "cert.force_renew must refuse while the certificate is fresh (LE duplicate limit — S-24)"
awk '/awg-cfg.sh" <<CFG/,/^CFG$/' lib/egress.sh | grep -c 'rp_filter=2' >/dev/null || fail "awg-cfg.sh must relax rp_filter on the kawg leg (S-21)"
grep -qF -- '--config "$CURL_CFG"' bootstrap.sh || fail "bootstrap must pass the token via 0600 curl --config, not argv (S-22 / B1-04)"
pass "forced renewal guarded, rp_filter relaxed on kawg, token out of argv"

# ── panel.creds_rotate must use the real 3X-UI binary and prove the new pair ──
# shutil.which("x-ui") is /usr/bin/x-ui — the management shell script, which
# ignores «setting -username -password» and exits 0. The daemon then showed new
# credentials that never reached the panel (operator locked out, write RPCs
# «login failed»). Found live on ilovelife.site, 2026-09-22.
if grep -q 'xui_bin = shutil.which("x-ui")' phase-a/govlessctl/methods.py; then
    fail "panel.creds_rotate must not resolve x-ui via shutil.which (that is the shell wrapper)"; fi
grep -q '_xui_real_binary()' phase-a/govlessctl/methods.py || fail "panel.creds_rotate must call the real 3X-UI binary"
grep -q 'the previous ones were restored' phase-a/govlessctl/methods.py || \
    fail "panel.creds_rotate must verify the new login and roll back on failure"
pass "credential rotation talks to the real 3X-UI binary and verifies before persisting"

# ── apt fallback must keep signatures; wizard must confirm the auto-detected admin ──
if grep -q 'APT::Get::AllowUnauthenticated=true' lib/common.sh; then
    fail "apt_install fallback must not disable signature checks for every repository (S-08)"; fi
awk '/^bot_setup_wizard\(\)/,/^}/' govless.sh | grep -c 'bot_wiz_confirm_admin' >/dev/null || \
    fail "bot wizard must confirm the auto-detected admin before granting access (S-17)"
for _l in ru en; do grep -q 'I18N\[bot_wiz_confirm_admin\]' "lib/lang/${_l}.sh" || fail "bot_wiz_confirm_admin missing in ${_l}"; done
pass "apt keeps signatures in the fallback; wizard confirms who becomes admin"

# ── «Удалить ВСЁ» не оставляет живых юнитов (стенд, 23.09.2026) ──────────────
# egress_disable перезапускал бота, а бот через Requires= поднимал govlessctl.
# Шаг шёл ПОСЛЕ остановки сервисов — бот и демон работали дальше от root из
# удалённых файлов («not-found active running»).
_re_body=$(awk '/^remove_everything\(\)/,/^}/' lib/xui.sh)
_re_egress=$(printf '%s\n' "$_re_body" | grep -n 'remove_try "disable Telegram-API egress"' | head -1 | cut -d: -f1)
_re_stop=$(printf '%s\n' "$_re_body" | grep -n 'remove_try "stop \$svc"' | head -1 | cut -d: -f1)
{ [ -n "$_re_egress" ] && [ -n "$_re_stop" ] && [ "$_re_egress" -lt "$_re_stop" ]; } || \
    fail "remove_everything must tear the Telegram-API egress down BEFORE stopping the services"
printf '%s\n' "$_re_body" | grep -c 'stop leftover' >/dev/null || \
    fail "remove_everything must stop units that are still running after their files are gone"
awk '/^egress_disable\(\)/,/^}/' lib/egress.sh | grep -c 'is-enabled --quiet govless-bot' >/dev/null || \
    fail "egress_disable must not start a bot that is not enabled"
pass "«Удалить ВСЁ» leaves no goVLESS unit running"

# ── settings.secret — ключ подписи сессий 3X-UI, а не «токен входа» ─────────
# 2.9.4 и 3.x: cookie.NewStore(secret). Экран данных панели печатал его как
# «Токен … вход по токену / API»: войти с ним нельзя, подделать сессию можно, и
# смена пароля такую сессию не отзывала.
if awk '/^show_credentials\(\)/,/^}/' lib/xui_api.sh | grep -c "key='secret'" >/dev/null; then
    fail "show_credentials must not print settings.secret (the panel's session-signing key)"; fi
awk '/async def panel_creds_rotate/,/async def cert_force_renew/' phase-a/govlessctl/methods.py | \
    grep -c '_rotate_panel_session_key()' >/dev/null || \
    fail "panel.creds_rotate must rotate the session key (open sessions outlived the new password)"
pass "panel session key is never shown and is rotated together with the credentials"

# ── backup / restore / repair из бота и Mini App — с переводами ──────────────
# Демон подключал lib/ без lib/i18n.sh: вместо сообщений — «t: command not found».
grep -q 'source lib/i18n.sh && load_language' phase-a/govlessctl/methods.py || \
    fail "daemon shell calls must load lib/i18n.sh (backup/restore/repair lost every message)"
if grep -q 'source lib/common.sh 2>/dev/null || true; source lib/xui_api.sh' phase-a/govlessctl/methods.py; then
    fail "backup/restore/repair must go through _lib_bash (i18n-less copy left behind)"; fi
pass "daemon backup/restore/repair run lib/ with translations"

# ── Версия с GitHub — разбором JSON, а не построчно (04.10.2026) ────────────
# GitHub API бывает отдаёт JSON одной строкой (Aeza, Debian 12): построчный
# grep '"tag_name"' | cut -d'"' -f4 печатал тогда значение первого ключа ("url").
# Отдельный xray для «Прокси для API Telegram» не скачивался (egress тихо уходил
# на xray панели), а «Pro — авто» обрывалась на скачивании 3X-UI (404).
if grep -rn --include='*.sh' 'tag_name' govless.sh lib/ | grep -vE '^[^:]+:[0-9]+:[[:space:]]*#' | \
    grep -qE "cut -d|grep (-m1 )?'\"tag_name\"'"; then
    fail "tag_name is parsed line-wise again (grep | cut): on one-line JSON that yields the \"url\" value"; fi
bash tools/github_tag_selftest.sh >/dev/null 2>&1 || \
    fail "GitHub version parsing is broken — run 'bash tools/github_tag_selftest.sh'"
pass "версия с GitHub — разбором JSON: xray для egress, 3X-UI в «Pro — авто»"

# ── «Pro — авто»: версия 3X-UI сохраняется в config.json (24.10.2026) ────────
# install_3xui находил версию сам и держал её в локальной переменной, а в конфиг
# писался пустой XUI_INSTALL_VERSION: статус без строки «3X-UI», повторный запуск
# — «new ?». Теперь install_3xui отдаёт версию наружу, а пустое поле у прежних
# установок дописывается из «x-ui -v».
# порядок: xui_resolve_version → XUI_INSTALL_VERSION="$version" → ссылка на архив
awk '/^install_3xui\(\)/,/^}/' lib/xui.sh | awk '
    /xui_resolve_version/                       { r = NR }
    r && !a && /XUI_INSTALL_VERSION="\$version"/ { a = NR }
    /tarball_url=/                              { u = NR }
    END { exit !(r && a && u && r < a && a < u) }' || \
    fail "install_3xui must hand the version it resolved back in XUI_INSTALL_VERSION"
_xv_dir=$(mktemp -d)
_xv_probe() {  # $1 = config.json body, $2 = what `x-ui -v` prints ("" = no binary) → «branch|version|config xui_version»
    rm -f "$_xv_dir/x-ui"
    [ -z "$2" ] || { printf '#!/bin/sh\necho "%s"\n' "$2" > "$_xv_dir/x-ui"; chmod +x "$_xv_dir/x-ui"; }
    printf '%s\n' "$1" > "$_xv_dir/config.json"
    bash -c 'source lib/common.sh >/dev/null 2>&1; source lib/xui.sh >/dev/null 2>&1
        GOVLESS_CONFIG="$1/config.json"; XUI_BIN="$1/x-ui"
        load_xui_version_from_config; printf "%s|%s|" "$XUI_BRANCH" "$XUI_INSTALL_VERSION"
        jq -r ".xui_version // \"\"" "$GOVLESS_CONFIG"' _ "$_xv_dir" 2>/dev/null
}
_xv_out=$(_xv_probe '{"mode":"pro","xui_branch":"new"}' "3.10.2")
[ "$_xv_out" = "new|v3.10.2|v3.10.2" ] || \
    fail "empty xui_version must be filled from the panel binary (got '$_xv_out')"
_xv_out=$(_xv_probe '{"mode":"pro","xui_branch":"new","xui_version":"v3.10.2"}' "3.11.0")
[ "$_xv_out" = "new|v3.11.0|v3.11.0" ] || \
    fail "a stale xui_version (panel updated via its own menu) must give way to the binary (got '$_xv_out')"
_xv_out=$(_xv_probe '{"mode":"pro"}' "2.6.0")
[ "$_xv_out" = "legacy|v2.6.0|v2.6.0" ] || \
    fail "no xui_branch in config + 2.x binary must read as legacy (got '$_xv_out')"
_xv_out=$(_xv_probe '{"mode":"pro","xui_branch":"legacy","xui_version":"v2.9.4"}' "")
[ "$_xv_out" = "legacy|v2.9.4|v2.9.4" ] || \
    fail "no panel binary — xui_version from config must stay (got '$_xv_out')"
rm -rf "$_xv_dir"
grep -q 'xui_ver=$(xui_saved_version)' govless.sh || \
    fail "the status screen must read the 3X-UI version through xui_saved_version"
pass "«Pro — авто»: версия 3X-UI сохраняется; статус берёт её у панели"

# ── 3X-UI v3.12.0 CSRF rotation + sqlite3 .sqliterc + Python 3.14 venv + AAAA DNS (03.12.2026) ──
_v312_dir=$(mktemp -d)
python3 - "$_v312_dir" <<'PY' || fail "3X-UI v3.12.0 post-login s.Clear() CSRF rotation failed"
import http.cookies
import http.server
import json
import os
import secrets
import subprocess
import sys
import threading
import types

work = sys.argv[1]
BASE = "/secPath9"
SESSIONS = {}  # sid -> {"authed": bool, "csrf": str}


class V312Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _sid(self):
        c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        m = c.get("3x-ui")
        return m.value if m and m.value in SESSIONS else None

    def _send_json(self, code, obj, new_sid=None):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if new_sid is not None:
            self.send_header("Set-Cookie", f"3x-ui={new_sid}; Path={BASE}/; HttpOnly")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        sid = self._sid()
        if self.path == f"{BASE}/":
            if sid and SESSIONS[sid]["authed"]:
                # Exact v3.12.0 IndexController.index: 307 redirect, NO EnsureCSRFToken!
                self.send_response(307)
                self.send_header("Location", f"{BASE}/panel/")
                self.end_headers()
                return
            raw = b"<html><head></head><body>login</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path == f"{BASE}/csrf-token":
            set_sid = None
            if not sid:
                sid = secrets.token_hex(8)
                SESSIONS[sid] = {"authed": False, "csrf": ""}
                set_sid = sid
            if not SESSIONS[sid]["csrf"]:
                SESSIONS[sid]["csrf"] = "csrf_" + secrets.token_hex(8)
                set_sid = sid
            self._send_json(200, {"success": True, "obj": SESSIONS[sid]["csrf"]}, new_sid=set_sid)
            return
        if self.path == f"{BASE}/panel/":
            raw = b"<html><body>spa</body></html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        sid = self._sid()
        ln = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(ln) if ln else b""
        got_csrf = self.headers.get("X-CSRF-Token", "")
        exp_csrf = SESSIONS[sid]["csrf"] if sid else ""
        if not exp_csrf or got_csrf != exp_csrf:
            self._send_json(403, {"success": False, "msg": "CSRF validation failed"})
            return
        if self.path == f"{BASE}/login":
            # Exact v3.12.0 SetLoginUser: s.Clear() wipes CSRF_TOKEN into a fresh session cookie!
            auth_sid = secrets.token_hex(8)
            SESSIONS[auth_sid] = {"authed": True, "csrf": ""}
            self._send_json(200, {"success": True, "msg": "ok"}, new_sid=auth_sid)
            return
        if not (sid and SESSIONS[sid]["authed"]):
            self._send_json(401, {"success": False, "msg": "unauthed"})
            return
        if self.path == f"{BASE}/panel/api/inbounds/add":
            self._send_json(200, {"success": True, "obj": {"id": 1}})
            return
        self.send_response(404)
        self.end_headers()


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), V312Handler)
port = srv.server_address[1]
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()

try:
    clients_path = os.path.join(work, "govless_clients.json")
    with open(clients_path, "w") as f:
        json.dump([{"id": "11111111-2222-4333-8444-555555555555", "email": "u1", "flow": "xtls-rprx-vision", "enable": True}], f)
    cmd = f"""
        set -euo pipefail
        export GOVLESS_RUNTIME_DIR={work!r}
        source lib/common.sh; source lib/i18n.sh; load_language ru
        source lib/xui.sh; source lib/xui_api.sh
        API_BASE="http://127.0.0.1:{port}{BASE}"
        XUI_USER="adm"; XUI_PASS="pw"
        REALITY_PRIVATE_KEY="privKey1"; REALITY_PUBLIC_KEY="pubKey1"; XUI_TRANSPORT="tcp"; XUI_FP="safari"
        api_login "{work}/cookie.txt"
        api_create_reality_inbound "www.microsoft.com" "{work}/cookie.txt"
    """
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
    assert r.returncode == 0, f"bash v3.12 flow failed (rc={r.returncode}): {r.stdout}\n{r.stderr}"
finally:
    srv.shutdown()

# Also verify Phase-A XuiClient._login rotates CSRF after POST /login and update_client uses old_email
sys.path.insert(0, os.path.abspath("phase-a"))
import asyncio

class _Resp:
    def __init__(self, status, body):
        self.status = status
        self._body = body
    async def text(self):
        return self._body
    async def __aenter__(self):
        return self
    async def __aexit__(self, *a):
        return False

class _Sess:
    def __init__(self):
        self.authed = False
        self.csrf = ""
        self.closed = False
        self.seen_post_csrf = None
        self.seen_urls = []
    def get(self, url):
        if url.endswith("/csrf-token"):
            self.csrf = "post_tok" if self.authed else "pre_tok"
            return _Resp(200, json.dumps({"success": True, "obj": self.csrf}))
        return _Resp(307 if self.authed else 200, "")
    def post(self, url, data=None, headers=None):
        assert (headers or {}).get("X-CSRF-Token") == "pre_tok"
        self.authed = True
        self.csrf = ""  # s.Clear()
        return _Resp(200, json.dumps({"success": True}))
    def request(self, method, url, json=None, data=None, headers=None, **kw):
        assert (headers or {}).get("X-Requested-With") == "XMLHttpRequest"
        assert kw.get("allow_redirects") is False
        self.seen_urls.append(url)
        self.seen_post_csrf = (headers or {}).get("X-CSRF-Token")
        if self.seen_post_csrf != "post_tok":
            return _Resp(403, '{"success":false}')
        return _Resp(200, '{"success":true,"obj":[]}')

sys.modules["aiohttp"] = types.SimpleNamespace(
    ClientSession=_Sess, CookieJar=lambda **kw: [], TCPConnector=lambda **kw: None,
    ClientTimeout=lambda **kw: None, ClientConnectionError=Exception,
)
from govlessctl.xui_client import XuiClient
xc = XuiClient({"PANEL_URL": "http://127.0.0.1:2053/p", "PANEL_USER": "u", "PANEL_PASS": "p"})
sess = _Sess()
xc._session = sess
asyncio.run(xc._request("POST", "/panel/api/clients/add", data={"id": 1}))
assert sess.seen_post_csrf == "post_tok", f"expected post_tok, got {sess.seen_post_csrf}"
asyncio.run(xc.update_client(1, "11111111-2222-4333-8444-555555555555", {"email": "bob", "enable": True}, old_email="alice"))
assert sess.seen_urls[-1].endswith("/panel/api/clients/update/alice"), f"rename must address old_email, got {sess.seen_urls[-1]}"
PY
rm -rf "$_v312_dir"
pass "3X-UI v3.12.0: post-login CSRF rotation + client rename old_email work in bash and Phase-A"

# Hostile /root/.sqliterc (.headers on / .mode column) must never poison creds or stdout
if { grep -rn --include='*.sh' -E '(^|[[:space:]$\(])sqlite3[[:space:]]+[^,;)]' lib/ self_signed_cert.sh; \
     grep -Hn -E '(^|[[:space:]$\(])sqlite3[[:space:]]+[^,;)]' phase-a/systemd/bin/govless-audit-prune; } | \
   grep -vE '^[^:]+:[0-9]+:[[:space:]]*#' | \
   grep -vE 'CRITICAL_DEPS|KI_PKG_WATCH|I18N\[|for cmd2 in|command -v sqlite3|sqlite3 not installed|sqlite3 -init /dev/null' | grep -q .; then
    fail "every sqlite3 CLI call in lib/*.sh, self_signed_cert.sh, and govless-audit-prune must pass -init /dev/null"
fi
_sq_dir=$(mktemp -d)
mkdir -p "$_sq_dir/bin"
REAL_SQ_BIN="$(command -v sqlite3)"
cat > "$_sq_dir/bin/sqlite3" <<EOF
#!/bin/bash
has_init=0
for a in "\$@"; do [ "\$a" = "-init" ] && has_init=1; done
if [ "\$has_init" = 0 ]; then
    exec "$REAL_SQ_BIN" -cmd ".headers on" -cmd ".mode column" "\$@"
fi
exec "$REAL_SQ_BIN" "\$@"
EOF
chmod +x "$_sq_dir/bin/sqlite3"
"$REAL_SQ_BIN" "$_sq_dir/x-ui.db" "CREATE TABLE users(username TEXT, password TEXT); INSERT INTO users VALUES('admin1','\$2a\$10\$hashvalue'); CREATE TABLE settings(key TEXT, value TEXT); INSERT INTO settings VALUES('webPort','24567'),('webBasePath','/cleanPath/');"
_sq_out=$(PATH="$_sq_dir/bin:$PATH" bash -c '
    set -euo pipefail
    source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
    XUI_DB="$1/x-ui.db"; CREDENTIALS_FILE="$1/creds"; GOVLESS_CONFIG="$1/cfg.json"
    printf "USERNAME=admin1\nPASSWORD=plainPass\n" > "$CREDENTIALS_FILE"
    extract_credentials /dev/null
    configure_sub_server lite "" >/dev/null 2>&1 || true
    printf "%s|%s|%s|%s" "$XUI_USER" "$XUI_PASS" "$XUI_PORT" "$XUI_WEB_PATH"
' _ "$_sq_dir")
[ "$_sq_out" = "admin1|plainPass|24567|/cleanPath/" ] || \
    fail "sqlite3 with .headers on/.mode column corrupted credentials: '$_sq_out'"
rm -rf "$_sq_dir"
pass "sqlite3 CLI immune to /root/.sqliterc (.headers on / .mode column)"

# Foreign IPv6 AAAA pre-flight check + temporary ACME nginx cleanup
_dns_out=$(bash -c '
    source lib/common.sh
    resolve_domain_a() { echo "64.188.63.242"; }
    resolve_domain_aaaa() { return 1; }
    check_dns "umbrella.org.ru" "64.188.63.242" && r1=ok || r1=fail
    resolve_domain_aaaa() { echo "2001:0db8:0000:0000::1"; }
    GOVLESS_LOCAL_IPV6="2001:db8::1" check_dns "umbrella.org.ru" "64.188.63.242" && r2=ok || r2=fail
    resolve_domain_aaaa() { echo "2a03:6f00:1::5c35:6091"; }
    GOVLESS_LOCAL_IPV6="" check_dns "umbrella.org.ru" "64.188.63.242" && r3=ok || r3="fail:$DNS_BAD_AAAA"
    printf "%s|%s|%s" "$r1" "$r2" "$r3"
')
[ "$_dns_out" = "ok|ok|fail:2a03:6f00:1::5c35:6091" ] || \
    fail "check_dns AAAA validation unexpected result: '$_dns_out'"
grep -q 'temporary config for SSL certificate' lib/website.sh && \
    awk '/^obtain_ssl_certificate\(\)/,/^}/' lib/website.sh | grep -c 'rm -f "\$NGINX_SITE_CONF" "\$NGINX_SITE_LINK"' >/dev/null || \
    fail "obtain_ssl_certificate must clean up temporary ACME nginx config on failure"
pass "Pro DNS pre-flight catches foreign IPv6 AAAA records and cleans up temp ACME nginx"

# Ubuntu 26.04 / Python 3.14 broken venv detection + restore_govless bot.env 0640 + Xray 26.11 x25519 Password:
grep -q 'python3\.14' phase-a/systemd/install/install_phase_a.sh || \
    fail "install_phase_a.sh must include python3.14 in interpreter search"
grep -q 'rebuilding /opt/govless/venv' phase-a/systemd/install/install_phase_a.sh || \
    fail "install_phase_a.sh must rebuild mismatched/broken /opt/govless/venv across OS upgrades"
grep -q 'reset-failed.*govless-bot\.service' phase-a/systemd/install/install_phase_a.sh || \
    fail "install_phase_a.sh must reset-failed and start govless-bot.service when BOT_TOKEN is set"
grep -q '^_bot_venv_healthy()' govless.sh && grep -q '! _bot_venv_healthy' govless.sh || \
    fail "govless.sh must detect and auto-heal broken bot Python venvs"
awk '/^restore_govless\(\)/,/^}/' lib/xui.sh | grep -c '/var/lib/govless/state.db-wal' >/dev/null || \
    fail "restore_govless must clean /var/lib/govless/state.db-wal before unpacking"
awk '/^restore_govless\(\)/,/^}/' lib/xui.sh | grep -c 'chmod 640 /etc/govless/bot.env' >/dev/null || \
    fail "restore_govless must preserve 0640 on /etc/govless/bot.env when group govless exists"
_x25519_dir=$(mktemp -d)
mkdir -p "$_x25519_dir/xui"
cat > "$_x25519_dir/xui/xray" <<'EOF'
#!/bin/bash
if [ "${GOVLESS_TEST_XRAY_OLD:-0}" = "1" ]; then
    printf "Private key: oldPrivKey123\nPublic key: oldPubKey456\n"
else
    printf "PrivateKey: newPrivKey789\nPassword: newPubKey012\nHash32: deadbeef\n"
fi
EOF
chmod +x "$_x25519_dir/xui/xray"
_x25519_out=$(bash -c '
    set -euo pipefail
    XUI_DIR="/nonexistent"
    source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
    XRAY_BIN="/nonexistent/xray"
    if generate_reality_keypair >/dev/null 2>&1; then exit 1; fi
    XRAY_BIN="$1/xui/xray"
    GOVLESS_TEST_XRAY_OLD=1 generate_reality_keypair
    r1="${REALITY_PRIVATE_KEY}:${REALITY_PUBLIC_KEY}"
    GOVLESS_TEST_XRAY_OLD=0 generate_reality_keypair
    r2="${REALITY_PRIVATE_KEY}:${REALITY_PUBLIC_KEY}"
    printf "%s|%s" "$r1" "$r2"
' _ "$_x25519_dir")
rm -rf "$_x25519_dir"
[ "$_x25519_out" = "oldPrivKey123:oldPubKey456|newPrivKey789:newPubKey012" ] || \
    fail "generate_reality_keypair failed on legacy or Xray 26.11 Password: output ('$_x25519_out')"
awk '/^configure_panel_tls\(\)/,/^}/' lib/xui.sh | grep -c 'domain="\${3-' >/dev/null || \
    fail "configure_panel_tls must use unset-only default \${3-...} so Pro->Lite clears domain"
awk '/^configure_panel_tls\(\)/,/^}/' lib/xui.sh | grep -c 'reset-failed x-ui' >/dev/null && \
    awk '/^switch_mode\(\)/,/^}/' lib/mode_switch.sh | grep -c 'reset-failed x-ui' >/dev/null || \
    fail "configure_panel_tls and switch_mode must reset-failed x-ui before restart to avoid StartLimitBurst HTTP 000"
grep -q '^RuntimeDirectoryPreserve=yes$' phase-a/systemd/govlessctl.service || \
    fail "govlessctl.service must set RuntimeDirectoryPreserve=yes"
grep -q 'CREATE TABLE IF NOT EXISTS govless_meta' phase-a/govlessctl/state_db.py || \
    fail "state_db.py must create govless_meta table"
grep -q 'notify-admins --arg severity=critical' phase-a/systemd/bin/govless-tunnel-escalation-check || \
    fail "govless-tunnel-escalation-check must pass --arg key=val to govlessctl"
awk '/location = \/api\/healthz/,/^}/' phase-a/systemd/nginx/govless-webapp.conf | grep -c 'proxy_set_header X-Govless-Relay webapp;' >/dev/null || \
    fail "govless-webapp.conf /api/healthz must set X-Govless-Relay webapp so healthz floods cannot starve local RPCs"
awk '/^restore_govless\(\)/,/^}/' lib/xui.sh | grep -c 'GOVLESS_FROM_DAEMON' >/dev/null && \
    grep -q 'GOVLESS_FROM_DAEMON=1 restore_govless' phase-a/govlessctl/methods.py && \
    grep -q 'def reopen(' phase-a/govlessctl/state_db.py || \
    fail "backup.restore must pass GOVLESS_FROM_DAEMON=1 and reopen state.db instead of self-stopping govlessctl"
python3 - <<'PY' || fail "rate_limit_mw external /healthz or spoofed caller=local flood starved real local callers"
import asyncio, os, sys, tempfile, types
sys.path.insert(0, os.path.abspath("phase-a"))

# Minimal aiohttp.web test of rate_limit_mw isolation
class _FakeResp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status = status
        self.payload = payload
        self.headers = headers or {}

fake_web = types.SimpleNamespace(
    middleware=lambda fn: fn,
    json_response=lambda payload, status=200, headers=None: _FakeResp(status=status, payload=payload, headers=headers),
    Response=lambda **kw: _FakeResp(status=200),
    Application=object,
    Request=object,
)
sys.modules["aiohttp"] = types.SimpleNamespace(
    web=fake_web, ClientSession=object, CookieJar=object, TCPConnector=object,
    ClientTimeout=object, ClientConnectionError=Exception,
)
from govlessctl import daemon as d

d._RL_BUCKETS.clear()
d._RL_BUCKETS_LOCAL.clear()

class _Req:
    def __init__(self, method, headers, body=b""):
        self.method = method
        self.headers = headers
        self._body = body
    async def read(self):
        return self._body

async def _ok_handler(_req):
    return _FakeResp(status=200)

async def _run():
    # 1) 650 external GET /healthz with X-Govless-Relay: webapp -> throttled at 60, local untouched
    for i in range(650):
        r = await d.rate_limit_mw(_Req("GET", {"X-Govless-Relay": "webapp", "X-Real-IP": "203.0.113.10"}), _ok_handler)
        if i >= 60:
            assert r.status == 429, f"expected 429 at i={i}, got {r.status}"
    # 2) Spoofed caller="local" behind nginx X-Real-IP -> still routed to webapp bucket (429), NOT local!
    r_spoof = await d.rate_limit_mw(
        _Req("POST", {"X-Real-IP": "203.0.113.10"}, b'{"caller":"local","method":"system.status"}'),
        _ok_handler,
    )
    assert r_spoof.status == 429, f"spoofed caller=local behind proxy must hit webapp bucket, got {r_spoof.status}"
    # 3) Real local bot/CLI (no proxy headers) -> 200 OK!
    r_local = await d.rate_limit_mw(
        _Req("POST", {}, b'{"caller":"local","method":"system.status"}'),
        _ok_handler,
    )
    assert r_local.status == 200, f"local caller was starved: {r_local.status}"

asyncio.run(_run())
PY
pass "Ubuntu 26.04 venv auto-heal + Xray 26.11 x25519 Password: + control-plane hardening"

# ── Pro TLS mode (1.2-1.3 default / 1.2 anti-drop / 1.3) ───────────────
grep -Fq 'function TlsModeScreen' phase-a/webapp/dist/app.jsx && \
    grep -Fq 'function TlsModeScreen' phase-a/webapp/dist/app.js && \
    grep -Fq '"#/tls"' phase-a/webapp/dist/app.jsx && \
    grep -Fq '"#/tls"' phase-a/webapp/dist/app.js || \
    fail "WebApp must expose TlsModeScreen and #/tls route in both app.jsx and app.js"

(
    source lib/common.sh
    source lib/i18n.sh
    LANG_CODE="en"
    source lib/lang/en.sh
    source lib/xui.sh
    source lib/xui_api.sh
    tmp_cfg="$(mktemp /tmp/govless_tls_cfg.XXXXXX)"
    tmp_rt="$(mktemp -d /tmp/govless_tls_rt.XXXXXX)"
    trap 'rm -f "$tmp_cfg"; rm -rf "$tmp_rt"' EXIT
    export GOVLESS_RUNTIME_DIR="$tmp_rt"
    printf '{"mode":"pro","domain":"example.test"}\n' > "$tmp_cfg"
    GOVLESS_CONFIG="$tmp_cfg"
    XUI_TRANSPORT="tcp"

    # 1) Default Pro TLS mode is 1.2-1.3 + Vision
    [ "$(_pro_tls_mode)" = "1.2-1.3" ] || exit 1
    generate_clients 2 "pro"
    python3 -c 'import json,sys; cs=json.load(open(sys.argv[1])); assert all(c["flow"]=="xtls-rprx-vision" for c in cs)' "$tmp_rt/govless_clients.json"
    l_def="$(generate_vless_link_tls "11111111-1111-1111-1111-111111111111" "alice" "example.test" "tcp")"
    case "$l_def" in *"&flow=xtls-rprx-vision#"*) ;; *) exit 2 ;; esac

    # 2) Switching to TLS 1.2 removes Vision flow on TCP
    XUI_TLS_MODE="1.2"
    generate_clients 2 "pro"
    python3 -c 'import json,sys; cs=json.load(open(sys.argv[1])); assert all(c["flow"]=="" for c in cs)' "$tmp_rt/govless_clients.json"
    l_12="$(generate_vless_link_tls "11111111-1111-1111-1111-111111111111" "alice" "example.test" "tcp")"
    case "$l_12" in *"flow="*) exit 3 ;; esac
    generate_all_vless_links "pro" "example.test" >/dev/null 2>&1
    python3 -c 'import json,sys; ls=json.load(open(sys.argv[1])); assert all("flow=" not in v for v in ls.values())' "$tmp_rt/govless_links.json"

    # 3) Switching to TLS 1.3 keeps Vision flow on TCP
    XUI_TLS_MODE="1.3"
    generate_clients 1 "pro"
    python3 -c 'import json,sys; cs=json.load(open(sys.argv[1])); assert cs[0]["flow"]=="xtls-rprx-vision"' "$tmp_rt/govless_clients.json"
    l_13="$(generate_vless_link_tls "11111111-1111-1111-1111-111111111111" "alice" "example.test" "tcp")"
    case "$l_13" in *"&flow=xtls-rprx-vision#"*) ;; *) exit 4 ;; esac
) || fail "Bash Pro TLS mode helpers must default to 1.2-1.3+Vision and strip Vision on 1.2"

python3 - <<'PY' || fail "govlessctl tls.get/tls.set and client.add must sync min/max TLS and Vision flow"
import asyncio, json, os, sqlite3, sys, tempfile, types
sys.path.insert(0, os.path.abspath("phase-a"))

sys.modules.setdefault("aiohttp", types.SimpleNamespace(
    web=types.SimpleNamespace(middleware=lambda f: f, json_response=object, Response=object, Application=object, Request=object),
    ClientSession=object, CookieJar=object, TCPConnector=object, ClientTimeout=object, ClientConnectionError=Exception,
))

from govlessctl import methods as m, state_db, xui_client as xc

with tempfile.TemporaryDirectory() as td:
    db_path = os.path.join(td, "x-ui.db")
    cfg_path = os.path.join(td, "config.json")
    st_path = os.path.join(td, "state.db")
    with open(cfg_path, "w") as f:
        json.dump({"mode": "pro", "domain": "vpn.example.test", "server_ip": "93.184.216.34", "transport": "tcp"}, f)

    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE inbounds (id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, enable INTEGER, settings TEXT, stream_settings TEXT, sniffing TEXT, listen TEXT)")
    conn.execute("CREATE TABLE client_traffics (email TEXT, up INTEGER, down INTEGER, total INTEGER, enable INTEGER, expiry_time INTEGER)")
    conn.execute("CREATE TABLE settings (key TEXT, value TEXT)")
    init_settings = {"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "alice", "flow": "xtls-rprx-vision", "enable": True, "subId": "sub1", "tgId": 0}]}
    init_stream = {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.test", "minVersion": "1.2", "maxVersion": "1.3", "alpn": ["http/1.1"], "settings": {"fingerprint": "safari"}}}
    conn.execute("INSERT INTO inbounds VALUES (1, 443, 'vless', 'pro', 1, ?, ?, '{}', '')", (json.dumps(init_settings), json.dumps(init_stream)))
    conn.commit()
    conn.close()

    orig_db_m, orig_db_xc, orig_cfg = m.XUI_DB_PATH, xc.XUI_DB_PATH, m.GOVLESS_CONFIG
    orig_read_inb = m.read_inbounds_from_db
    m.XUI_DB_PATH = xc.XUI_DB_PATH = db_path
    m.GOVLESS_CONFIG = cfg_path
    m.read_inbounds_from_db = lambda *_a, **_k: xc.read_inbounds_from_db(db_path)

    class _FakeXui(xc.XuiClient):
        def __init__(self):
            self.url = "https://127.0.0.1:12345/panel"
            self.updated_clients = []
            self.added_clients = []
            self.restarted = 0
        async def get_inbound(self, inbound_id: int):
            c = sqlite3.connect(db_path)
            s, ss = c.execute("SELECT settings, stream_settings FROM inbounds WHERE id=?", (inbound_id,)).fetchone()
            c.close()
            # Return dicts like 3X-UI v3.12.0 does!
            return {"id": inbound_id, "port": 443, "enable": True, "settings": json.loads(s), "streamSettings": json.loads(ss), "sniffing": {}}
        async def update_client(self, inbound_id: int, uuid: str, client_obj: dict, *, old_email=None):
            self.updated_clients.append((inbound_id, uuid, dict(client_obj)))
            return {"success": True}
        async def add_client(self, inbound_id: int, client_obj: dict):
            self.added_clients.append(dict(client_obj))
            c = sqlite3.connect(db_path)
            s = json.loads(c.execute("SELECT settings FROM inbounds WHERE id=?", (inbound_id,)).fetchone()[0])
            s["clients"].append(dict(client_obj))
            c.execute("UPDATE inbounds SET settings=? WHERE id=?", (json.dumps(s), inbound_id))
            c.commit()
            c.close()
            return {"success": True}
        async def _request(self, method: str, path: str, *, json_body=None, data=None):
            if path.startswith("/panel/api/inbounds/update/"):
                assert isinstance(json_body["settings"], str)
                assert isinstance(json_body["streamSettings"], str)
                c = sqlite3.connect(db_path)
                c.execute("UPDATE inbounds SET settings=?, stream_settings=? WHERE id=1", (json_body["settings"], json_body["streamSettings"]))
                c.commit()
                c.close()
                return {"success": True}
            if path.startswith("/panel/api/inbounds/setEnable/"):
                raise xc.XuiError(404, "fallback")
            if path == "/panel/api/server/restartXrayService":
                self.restarted += 1
                return {"success": True}
            raise AssertionError(f"unexpected {method} {path}")

    try:
        fx = _FakeXui()
        svc = m.Methods(state=state_db.StateDB(st_path), xui=fx, bot_env={})
        ctx = {"tg_id": 1001, "caller": "local"}

        async def _test():
            g0 = await svc.tls_get({}, ctx)
            assert g0["tls_version"] == "1.2-1.3" and g0["vision"] is True

            # Switch to 1.2 -> removes Vision on existing client AND new client.add gets flow=""
            s12 = await svc.tls_set({"tls_version": "1.2"}, ctx)
            assert s12["tls_version"] == "1.2" and s12["vision"] is False
            assert fx.updated_clients[-1][2]["flow"] == ""
            assert fx.restarted == 1
            added12 = await svc.client_add({"name": "bob12"}, ctx)
            assert fx.added_clients[-1]["flow"] == ""
            assert "flow=" not in added12["link"]

            # Switch back to 1.2-1.3 -> restores Vision on BOTH alice and bob12!
            s_back = await svc.tls_set({"tls_version": "1.2-1.3"}, ctx)
            assert s_back["tls_version"] == "1.2-1.3" and s_back["vision"] is True
            added13 = await svc.client_add({"name": "carol13"}, ctx)
            assert fx.added_clients[-1]["flow"] == "xtls-rprx-vision"
            assert "flow=xtls-rprx-vision" in added13["link"]

            # Drift in v3 `clients` table (clients.flow="" while inbounds.settings has vision):
            # switching 1.2-1.3 -> 1.3 must still call update_client!
            c = sqlite3.connect(db_path)
            c.execute("CREATE TABLE clients (email TEXT, flow TEXT)")
            c.execute("INSERT INTO clients VALUES ('alice', '')")
            c.commit()
            c.close()
            fx.updated_clients.clear()
            await svc.tls_set({"tls_version": "1.3"}, ctx)
            assert any(u[2]["email"] == "alice" and u[2]["flow"] == "xtls-rprx-vision" for u in fx.updated_clients)

            # Rollback on partial failure: set to 1.2 first, then fail inbounds/update on 1.2 -> 1.2-1.3!
            await svc.tls_set({"tls_version": "1.2"}, ctx)
            orig_req = fx._request
            async def _fail_inb_update(method, path, *, json_body=None, data=None):
                if path.startswith("/panel/api/inbounds/update/"):
                    raise xc.XuiError(500, "simulated DB lock")
                return await orig_req(method, path, json_body=json_body, data=data)
            fx._request = _fail_inb_update
            fx.updated_clients.clear()
            try:
                await svc.tls_set({"tls_version": "1.2-1.3"}, ctx)
                raise AssertionError("expected MethodError(502)")
            except m.MethodError as me:
                assert me.code == 502
            # Verify rollback restored flow="" for updated clients and kept config tls_version == "1.2"
            alice_calls = [u[2]["flow"] for u in fx.updated_clients if u[2]["email"] == "alice"]
            assert alice_calls and alice_calls[-1] == "", f"expected rollback to '', got {alice_calls}"
            assert json.load(open(cfg_path)).get("tls_version") == "1.2"
            fx._request = orig_req

            # Concurrent tls.set calls + 0600 temp file creation under umask 0022
            old_umask = os.umask(0o022)
            created_modes = []
            orig_ntf = m.tempfile.NamedTemporaryFile
            def _spy_ntf(*a, **kw):
                fh = orig_ntf(*a, **kw)
                created_modes.append(os.stat(fh.name).st_mode & 0o777)
                return fh
            m.tempfile.NamedTemporaryFile = _spy_ntf
            try:
                os.chmod(cfg_path, 0o600)
                await asyncio.gather(
                    svc.tls_set({"tls_version": "1.3"}, ctx),
                    svc.tls_set({"tls_version": "1.2-1.3"}, ctx),
                )
                assert created_modes and all(md == 0o600 for md in created_modes), created_modes
                assert (os.stat(cfg_path).st_mode & 0o777) == 0o600
            finally:
                m.tempfile.NamedTemporaryFile = orig_ntf
                os.umask(old_umask)

            # toggle_inbound handles v3.12 dict settings/streamSettings
            await fx.toggle_inbound(1, True)

            # Non-TCP transport (xhttp) keeps flow="" even on 1.2-1.3
            c = sqlite3.connect(db_path)
            ss_x = json.loads(c.execute("SELECT stream_settings FROM inbounds WHERE id=1").fetchone()[0])
            ss_x["network"] = "xhttp"
            c.execute("UPDATE inbounds SET stream_settings=? WHERE id=1", (json.dumps(ss_x),))
            c.commit()
            c.close()
            sx = await svc.tls_set({"tls_version": "1.2-1.3"}, ctx)
            assert sx["vision"] is False

            # Lite mode rejects tls.set with 409 and system.status returns tls_version=None
            with open(cfg_path, "w") as f:
                json.dump({"mode": "lite", "server_ip": "93.184.216.34", "transport": "tcp"}, f)
            try:
                await svc.tls_set({"tls_version": "1.2"}, ctx)
                raise AssertionError("expected 409 in lite mode")
            except m.MethodError as me:
                assert me.code == 409
            st_lite = await svc.system_status({}, ctx)
            assert st_lite["tls_version"] is None

        asyncio.run(_test())
    finally:
        m.XUI_DB_PATH, xc.XUI_DB_PATH, m.GOVLESS_CONFIG = orig_db_m, orig_db_xc, orig_cfg
        m.read_inbounds_from_db = orig_read_inb
PY

# Mocked HTTP server test for Bash apply_pro_tls_version, _sync_v3_clients_flow,
# credential reload without recover_panel_login, loose client normalization,
# rollback on inbound update failure, and KI_ACTIVE=1 precedence.
python3 - <<'PY' || fail "Bash apply_pro_tls_version normalization, cred reload, and rollback failed"
import http.server, json, os, sqlite3, subprocess, tempfile, threading, urllib.parse

with tempfile.TemporaryDirectory() as td:
    db_path = os.path.join(td, "x-ui.db")
    cfg_path = os.path.join(td, "config.json")
    creds_path = os.path.join(td, "creds")
    with open(cfg_path, "w") as f:
        json.dump({"mode": "pro", "domain": "vpn.example.test", "server_ip": "93.184.216.34", "tls_version": "1.2"}, f)

    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE inbounds (id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, enable INTEGER, settings TEXT, stream_settings TEXT)")
    conn.execute("CREATE TABLE clients (email TEXT, flow TEXT)")
    loose_cli = {"id": "11111111-1111-4111-8111-111111111111", "email": "alice", "flow": "", "tgId": "@alice", "totalGB": "1073741824", "limitIp": "", "expiryTime": None, "reset": "0", "enable": 1, "subId": "sub1"}
    st_init = {"clients": [loose_cli]}
    ss_init = {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.test", "minVersion": "1.2", "maxVersion": "1.2", "alpn": ["http/1.1"]}}
    conn.execute("INSERT INTO inbounds VALUES (1, 443, 'vless', 'pro', 1, ?, ?)", (json.dumps(st_init), json.dumps(ss_init)))
    conn.execute("INSERT INTO clients VALUES ('alice', '')")
    conn.commit()
    conn.close()

    state = {"fail_inbound": False, "client_updates": [], "logins": []}

    class _H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a): pass
        def do_GET(self):
            if self.path.endswith("/csrf-token"):
                self.send_response(200); self.send_header("Set-Cookie", "3x-ui=sess; Path=/"); self.end_headers()
                self.wfile.write(b'{"success":true,"obj":"tok123"}')
            elif self.path.endswith("/panel/api/inbounds/get/1"):
                c = sqlite3.connect(db_path)
                s, ss = c.execute("SELECT settings, stream_settings FROM inbounds WHERE id=1").fetchone()
                c.close()
                self.send_response(200); self.end_headers()
                self.wfile.write(json.dumps({"success": True, "obj": {"id": 1, "port": 443, "enable": True, "settings": json.loads(s), "streamSettings": json.loads(ss), "sniffing": {}}}).encode())
            else:
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(ln).decode()
            if self.path.endswith("/login"):
                qs = urllib.parse.parse_qs(raw)
                u, p = qs.get("username", [""])[0], qs.get("password", [""])[0]
                state["logins"].append((u, p))
                ok = (u == "fresh_admin" and p == "fresh_pass")
                self.send_response(200); self.end_headers()
                self.wfile.write(json.dumps({"success": ok}).encode())
            elif "/panel/api/clients/update/" in self.path:
                body = json.loads(raw)
                state["client_updates"].append(body)
                c = sqlite3.connect(db_path)
                c.execute("UPDATE clients SET flow=? WHERE email=?", (body.get("flow", ""), body.get("email", "")))
                c.commit(); c.close()
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true}')
            elif self.path.endswith("/panel/api/inbounds/update/1"):
                if state["fail_inbound"]:
                    self.send_response(500); self.end_headers(); self.wfile.write(b'{"success":false}')
                    return
                body = json.loads(raw)
                c = sqlite3.connect(db_path)
                c.execute("UPDATE inbounds SET settings=?, stream_settings=? WHERE id=1", (body["settings"], body["streamSettings"]))
                c.commit(); c.close()
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true}')
            elif self.path.endswith("/panel/api/server/restartXrayService"):
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true}')
            else:
                self.send_response(404); self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with open(creds_path, "w") as f:
            f.write(f"USERNAME=fresh_admin\nPASSWORD=fresh_pass\nPORT={port}\nWEB_PATH=/panel/\n")

        # 1) KI_ACTIVE=1 overrides XUI_TLS_MODE=1.2
        r_ki = subprocess.run(["bash", "-c", "source lib/common.sh && source lib/xui_api.sh && KI_ACTIVE=1 XUI_TLS_MODE=1.2 _pro_tls_mode"], capture_output=True, text=True, check=True)
        assert r_ki.stdout.strip() == "1.2-1.3", r_ki.stdout

        # 2) Simulated inbound failure rolls back client flow to "" and never calls recover_panel_login
        state["fail_inbound"] = True
        cmd_fail = f"""
            source lib/common.sh; source lib/i18n.sh; LANG_CODE=en; source lib/lang/en.sh
            source lib/xui.sh; source lib/xui_api.sh
            GOVLESS_CONFIG={cfg_path!r}; XUI_DB={db_path!r}; CREDENTIALS_FILE={creds_path!r}
            XUI_USER=stale_user; XUI_PASS=stale_pass
            load_credentials() {{ XUI_USER=fresh_admin; XUI_PASS=fresh_pass; XUI_PORT={port}; XUI_WEB_PATH=/panel/; }}
            recover_panel_login() {{ echo "RECOVER_CALLED"; return 1; }}
            apply_pro_tls_version 1.2-1.3
        """
        r_fail = subprocess.run(["bash", "-c", cmd_fail], capture_output=True, text=True)
        assert r_fail.returncode != 0
        assert "RECOVER_CALLED" not in (r_fail.stdout + r_fail.stderr)
        assert len(state["client_updates"]) == 2
        assert state["client_updates"][0]["flow"] == "xtls-rprx-vision"
        assert state["client_updates"][0]["tgId"] == 0 and state["client_updates"][0]["totalGB"] == 1073741824 and state["client_updates"][0]["limitIp"] == 0 and state["client_updates"][0]["enable"] is True
        assert state["client_updates"][1]["flow"] == ""  # rolled back!
        assert json.load(open(cfg_path))["tls_version"] == "1.2"

        # 3) Successful switch 1.2 -> 1.2-1.3 updates DB + config + normalizes loose client fields
        state["fail_inbound"] = False
        state["client_updates"].clear()
        r_ok = subprocess.run(["bash", "-c", cmd_fail], capture_output=True, text=True)
        assert r_ok.returncode == 0, r_ok.stderr
        assert json.load(open(cfg_path))["tls_version"] == "1.2-1.3"
        c = sqlite3.connect(db_path)
        assert c.execute("SELECT flow FROM clients WHERE email='alice'").fetchone()[0] == "xtls-rprx-vision"
        # Force drift in clients table and test _sync_v3_clients_flow
        c.execute("UPDATE clients SET flow='' WHERE email='alice'")
        c.commit(); c.close()
        state["client_updates"].clear()
        cmd_sync = f"""
            export GOVLESS_RUNTIME_DIR={td!r}
            source lib/common.sh; source lib/xui_api.sh
            XUI_DB={db_path!r}; API_BASE="http://127.0.0.1:{port}/panel"; API_CSRF_TOKEN="tok123"
            _sync_v3_clients_flow "xtls-rprx-vision" {os.path.join(td, 'cookie.txt')!r}
        """
        subprocess.run(["bash", "-c", cmd_sync], check=True)
        assert state["client_updates"] and state["client_updates"][-1]["tgId"] == 0 and state["client_updates"][-1]["flow"] == "xtls-rprx-vision"
    finally:
        srv.shutdown()
PY
pass "Pro TLS mode switcher (1.2-1.3 default / 1.2 anti-drop / 1.3) + Vision sync"

# ── v1.5.3: Lite port-80 freedom, cron no-MTA, self-signed panel cert healing,
#    live creds port/path resync, GV-2 fe80:: AAAA filter, v3.12 onlines & TLS 1.2 AEAD ──
python3 - <<'PY' || fail "v1.5.3 regression suite failed"
import http.server
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading

AEAD_SUITES = (
    "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256:"
    "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256"
)

# 1. Static contract checks: install_lite drops setup_lite_nginx, keyinstall keeps it
govless_sh = open("govless.sh", encoding="utf-8").read()
in_lite = govless_sh.split("install_lite()", 1)[1].split("\ninstall_pro()", 1)[0]
assert "setup_lite_nginx" not in in_lite, "install_lite must NOT call setup_lite_nginx"
assert "teardown_lite_nginx" in in_lite, "install_lite must call teardown_lite_nginx"
ki_sh = open("lib/keyinstall.sh", encoding="utf-8").read()
assert "setup_lite_nginx || ki_fail site" in ki_sh, "keyinstall.sh must preserve setup_lite_nginx"

# 2. ensure_cron_installed uses --no-install-recommends on apt (never pulls exim4)
with tempfile.TemporaryDirectory() as td:
    apt_log = os.path.join(td, "apt.log")
    bin_dir = os.path.join(td, "bin")
    os.makedirs(bin_dir)
    with open(os.path.join(bin_dir, "apt-get"), "w") as f:
        f.write(f"""#!/bin/sh
echo "$@" >> {apt_log!r}
case " $* " in
    *" install "*)
        printf '#!/bin/sh\\nexit 0\\n' > {os.path.join(bin_dir, 'crontab')!r}
        chmod +x {os.path.join(bin_dir, 'crontab')!r}
        ;;
esac
exit 0
""")
    for stub in ("fuser", "systemctl"):
        with open(os.path.join(bin_dir, stub), "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
    for fn in os.listdir(bin_dir):
        os.chmod(os.path.join(bin_dir, fn), 0o755)
    # Build minimal PATH without host crontab so ensure_cron_installed executes apt path
    for cmd in ("bash", "sh", "uname", "tr", "sed", "awk", "grep", "head", "tail", "cut", "cat", "rm", "mkdir", "chmod", "mktemp", "sleep", "date"):
        real = shutil.which(cmd)
        if real and not os.path.exists(os.path.join(bin_dir, cmd)):
            os.symlink(real, os.path.join(bin_dir, cmd))
    r = subprocess.run(
        [os.path.join(bin_dir, "bash"), "-c", "source lib/common.sh && ensure_cron_installed"],
        env={"PATH": bin_dir, "HOME": td},
        capture_output=True, text=True,
    )
    assert r.returncode == 0, f"ensure_cron_installed failed: {r.stderr}"
    logged = open(apt_log).read()
    assert "--no-install-recommends" in logged and "cron" in logged, f"missing --no-install-recommends: {logged}"

# 3. Panel IP cert validation: self-signed vs CA-signed vs IP-mismatch vs symlinks
with tempfile.TemporaryDirectory() as td:
    ss_crt = os.path.join(td, "45.15.162.157.crt")
    ss_key = os.path.join(td, "45.15.162.157.key")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "825",
         "-keyout", ss_key, "-out", ss_crt, "-subj", "/CN=goVLESS-panel",
         "-addext", "subjectAltName=IP:45.15.162.157,IP:127.0.0.1,DNS:localhost"],
        check=True, capture_output=True,
    )
    # Build a distinct CA + BOTH an RFC 5280 empty-Subject IP leaf cert (-subj "/",
    # critical SAN — real Let's Encrypt 6-day shortlived IP profile!) AND a CN leaf cert
    ca_key = os.path.join(td, "ca.key")
    ca_crt = os.path.join(td, "ca.crt")
    leaf_key = os.path.join(td, "leaf.key")
    leaf_csr = os.path.join(td, "leaf.csr")
    leaf_crt = os.path.join(td, "leaf.crt")
    empty_csr = os.path.join(td, "empty.csr")
    empty_crt = os.path.join(td, "empty.crt")
    ext_f = os.path.join(td, "ext.cnf")
    ext_crit_f = os.path.join(td, "ext_crit.cnf")
    with open(ext_f, "w") as f:
        f.write("subjectAltName=IP:45.15.162.157\n")
    with open(ext_crit_f, "w") as f:
        f.write("subjectAltName=critical,IP:45.15.162.157\n")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
                    "-keyout", ca_key, "-out", ca_crt, "-subj", "/C=US/O=LetsEncryptTest/CN=YE1"],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", leaf_key, "-out", leaf_csr, "-subj", "/CN=45.15.162.157"],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "x509", "-req", "-in", leaf_csr, "-CA", ca_crt, "-CAkey", ca_key,
                    "-CAcreateserial", "-out", leaf_crt, "-days", "6", "-extfile", ext_f],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-new", "-key", leaf_key, "-out", empty_csr, "-subj", "/"],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "x509", "-req", "-in", empty_csr, "-CA", ca_crt, "-CAkey", ca_key,
                    "-CAcreateserial", "-out", empty_crt, "-days", "6", "-extfile", ext_crit_f],
                   check=True, capture_output=True)
    subj_chk = subprocess.run(["openssl", "x509", "-in", empty_crt, "-noout", "-subject", "-nameopt", "RFC2253"],
                              check=True, capture_output=True, text=True).stdout.strip()
    assert subj_chk == "subject=", f"expected empty RFC2253 subject, got: {subj_chk!r}"

    probe = f"""
        source lib/common.sh; source lib/xui.sh
        _govless_panel_ip_cert_valid {ss_crt!r} {ss_key!r} "45.15.162.157" 1 && a=1 || a=0
        _govless_panel_ip_cert_valid {ss_crt!r} {ss_key!r} "45.15.162.157" 0 && b=1 || b=0
        _govless_panel_ip_cert_valid {leaf_crt!r} {leaf_key!r} "45.15.162.157" 1 && c=1 || c=0
        _govless_panel_ip_cert_valid {leaf_crt!r} {leaf_key!r} "83.141.86.225" 1 && d=1 || d=0
        _govless_panel_ip_cert_valid {empty_crt!r} {leaf_key!r} "45.15.162.157" 1 && e=1 || e=0
        _govless_panel_ip_cert_valid {empty_crt!r} {leaf_key!r} "83.141.86.225" 1 && g=1 || g=0
        printf "%s|%s|%s|%s|%s|%s" "$a" "$b" "$c" "$d" "$e" "$g"
    """
    r = subprocess.run(["bash", "-c", probe], capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "0|1|1|0|1|0", f"unexpected cert validation matrix: {r.stdout}"

# 4. GV-2 fe80:: link-local AAAA false-positive filter + REFUSED/SERVFAIL fallback + public fe80:: detection
with tempfile.TemporaryDirectory() as td:
    bdir = os.path.join(td, "bin")
    os.makedirs(bdir)
    dig_calls = os.path.join(td, "dig.calls")
    with open(os.path.join(bdir, "dig"), "w") as f:
        f.write(f"""#!/bin/sh
echo "$*" >> {dig_calls!r}
case "$*" in
    *"@1.1.1.1"*"refused.example.com"*)
        printf ';; Got answer:\\n;; ->>HEADER<<- opcode: QUERY, status: REFUSED, id: 101\\n\\n'
        exit 0
        ;;
    *"@8.8.8.8"*"refused.example.com"*)
        printf ';; Got answer:\\n;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 102\\n\\n;; ANSWER SECTION:\\nrefused.example.com.\\t300\\tIN\\tAAAA\\t2001:db8::99\\n\\n'
        exit 0
        ;;
    *"@1.1.1.1"*"localonly.example.com"*|*"@8.8.8.8"*"localonly.example.com"*)
        exit 9
        ;;
    *"localonly.example.com"*)
        printf ';; Got answer:\\n;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 103\\n\\n;; ANSWER SECTION:\\nlocalonly.example.com.\\t0\\tIN\\tAAAA\\tfe80::f816:3eff:fe8e:b3f\\nlocalonly.example.com.\\t0\\tIN\\tAAAA\\t::1\\nlocalonly.example.com.\\t0\\tIN\\tAAAA\\t::ffff:192.0.2.1\\n\\n'
        exit 0
        ;;
    *"@1.1.1.1"*"pubbad.example.com"*)
        printf ';; Got answer:\\n;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 104\\n\\n;; ANSWER SECTION:\\npubbad.example.com.\\t300\\tIN\\tAAAA\\tfe80::1\\n\\n'
        exit 0
        ;;
esac
exit 0
""")
    os.chmod(os.path.join(bdir, "dig"), 0o755)
    env = dict(os.environ, PATH=f"{bdir}:{os.environ['PATH']}")
    r = subprocess.run(["bash", "-c", """
        source lib/common.sh
        a=$(resolve_domain_aaaa "refused.example.com" || echo "NONE")
        GOVLESS_LOCAL_IPV6="" check_dns_aaaa_ok "localonly.example.com" && b=ok || b="bad:$DNS_BAD_AAAA"
        GOVLESS_LOCAL_IPV6="" check_dns_aaaa_ok "pubbad.example.com" && c=ok || c="bad:$DNS_BAD_AAAA"
        printf "%s|%s|%s" "$a" "$b" "$c"
    """], env=env, capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "2001:db8::99|ok|bad:fe80::1", f"AAAA REFUSED/fe80 matrix failed: {r.stdout}"
    calls = open(dig_calls).read()
    assert "@1.1.1.1" in calls and "@8.8.8.8" in calls, f"expected @1.1.1.1 -> @8.8.8.8 fallback on REFUSED: {calls}"

# 5. Live username/webPort/webBasePath resync in load_credentials (incl. IPv6 URL) + xui_saved_version legacy->latest
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cr_p = os.path.join(td, "creds")
    cr6_p = os.path.join(td, "creds6")
    cfg_p = os.path.join(td, "config.json")
    cfg6_p = os.path.join(td, "config6.json")
    xbin_p = os.path.join(td, "x-ui")
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE users(username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES('newadmin', '$2a$10$hash')")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [("webPort", "17043"), ("webBasePath", "/admin/")])
    con.commit()
    con.close()
    with open(cr_p, "w") as f:
        f.write("USERNAME=myuser\nPASSWORD=my$2a$pass\nPORT=49280\nWEB_PATH=/old/\nURL=https://83.141.86.225:49280/old/\nMODE=lite\n")
    os.chmod(cr_p, 0o600)
    with open(cr6_p, "w") as f:
        f.write("USERNAME=myuser\nPASSWORD=my$2a$pass\nPORT=49280\nWEB_PATH=/old/\nURL=https://[2001:db8::1]:49280/old/\nMODE=lite\n")
    os.chmod(cr6_p, 0o600)
    with open(cfg_p, "w") as f:
        json.dump({"mode": "lite", "server_ip": "83.141.86.225", "domain": "stale.example.com",
                   "xui_branch": "legacy", "xui_version": "v2.8.11"}, f)
    with open(cfg6_p, "w") as f:
        json.dump({"mode": "lite"}, f)
    with open(xbin_p, "w") as f:
        f.write("#!/bin/sh\necho '3.12.0'\n")
    os.chmod(xbin_p, 0o755)

    r = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language ru; source lib/xui.sh
        XUI_DB={db_p!r}; CREDENTIALS_FILE={cr_p!r}; GOVLESS_CONFIG={cfg_p!r}; XUI_BIN={xbin_p!r}
        load_credentials
        ver=$(xui_saved_version)
        br=$(config_get xui_branch "")
        printf "%s|%s|%s|%s|%s|%s" "$XUI_USER" "$XUI_PASS" "$XUI_PORT" "$XUI_WEB_PATH" "$ver" "$br"
        CREDENTIALS_FILE={cr6_p!r}; GOVLESS_CONFIG={cfg6_p!r}
        load_credentials
    """], capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "newadmin|my$2a$pass|17043|/admin/|v3.12.0|latest", r.stdout
    rewritten = open(cr_p).read()
    assert "USERNAME=newadmin" in rewritten and "PORT=17043" in rewritten and "WEB_PATH=/admin/" in rewritten and "https://83.141.86.225:17043/admin/" in rewritten, rewritten
    assert (os.stat(cr_p).st_mode & 0o777) == 0o600
    rewritten6 = open(cr6_p).read()
    assert "USERNAME=newadmin" in rewritten6 and "URL=https://[2001:db8::1]:17043/admin/" in rewritten6, rewritten6

# 6. 3X-UI v3.12.0 check_client_online (/clients/onlines -> /inbounds/onlines fallback)
#    + apply_pro_tls_version AEAD cipherSuites on 1.2 & no /tmp/govless_cookie.txt leak
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    cr_p = os.path.join(td, "creds")
    with open(cfg_p, "w") as f:
        json.dump({"mode": "pro", "domain": "vpn.example.com", "tls_version": "1.2-1.3"}, f)
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, enable INTEGER, settings TEXT, stream_settings TEXT)")
    con.execute("CREATE TABLE clients(id TEXT, inbound_id INTEGER, email TEXT, flow TEXT)")
    init_ss = {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com", "minVersion": "1.2", "maxVersion": "1.3", "cipherSuites": ""}}
    init_st = {"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "bob@test", "flow": "xtls-rprx-vision", "enable": True}]}
    con.execute("INSERT INTO inbounds VALUES(1, 443, 1, ?, ?)", (json.dumps(init_st), json.dumps(init_ss)))
    con.execute("INSERT INTO clients VALUES('11111111-1111-4111-8111-111111111111', 1, 'bob@test', 'xtls-rprx-vision')")
    con.commit()
    con.close()

    st = {"v3_mode": True, "paths": [], "last_ss": None}

    class _V153Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.endswith("/csrf-token"):
                self.send_response(200)
                self.send_header("Set-Cookie", "3x-ui=sess1; Path=/")
                self.end_headers()
                self.wfile.write(b'{"success":true,"obj":"csrf153"}')
            elif self.path.endswith("/panel/api/inbounds/get/1"):
                c = sqlite3.connect(db_p)
                r0 = c.execute("SELECT settings, stream_settings FROM inbounds WHERE id=1").fetchone()
                c.close()
                self.send_response(200); self.end_headers()
                self.wfile.write(json.dumps({"success": True, "obj": {"id": 1, "port": 443, "protocol": "vless", "enable": True, "settings": r0[0], "streamSettings": r0[1]}}).encode())
            else:
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")

        def do_POST(self):
            st["paths"].append(self.path)
            ln = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(ln).decode("utf-8", "replace")
            if self.path.endswith("/login"):
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true}')
            elif self.path.endswith("/panel/api/clients/onlines"):
                if st["v3_mode"]:
                    self.send_response(200); self.end_headers()
                    self.wfile.write(b'{"success":true,"obj":["bob@test"]}')
                else:
                    self.send_response(404); self.end_headers()
            elif self.path.endswith("/panel/api/inbounds/onlines"):
                if st["v3_mode"]:
                    self.send_response(404); self.end_headers()
                else:
                    self.send_response(200); self.end_headers()
                    self.wfile.write(b'{"success":true,"obj":["v2user@test"]}')
            elif "/panel/api/clients/update/" in self.path:
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true}')
            elif self.path.endswith("/panel/api/inbounds/update/1"):
                body = json.loads(raw)
                st["last_ss"] = json.loads(body["streamSettings"])
                c = sqlite3.connect(db_p)
                c.execute("UPDATE inbounds SET settings=?, stream_settings=? WHERE id=1", (body["settings"], body["streamSettings"]))
                c.commit(); c.close()
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true}')
            elif self.path.endswith("/panel/api/server/restartXrayService"):
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true}')
            else:
                self.send_response(404); self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _V153Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with open(cr_p, "w") as f:
            f.write(f"USERNAME=admin\nPASSWORD=pass\nPORT={port}\nWEB_PATH=/p/\n")
        # v3.12.0 online check (where /inbounds/onlines returns 404)
        cf = os.path.join(td, "c.txt")
        r_v3 = subprocess.run(["bash", "-c", f"""
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
            API_BASE="http://127.0.0.1:{port}/p"; API_CSRF_TOKEN="csrf153"
            check_client_online "bob@test" {cf!r}
        """], capture_output=True, text=True)
        assert r_v3.returncode == 0, "v3 /panel/api/clients/onlines should succeed"
        assert "/p/panel/api/inbounds/onlines" not in st["paths"], st["paths"]

        # v2.x fallback (where /clients/onlines returns 404)
        st["v3_mode"] = False
        st["paths"].clear()
        r_v2 = subprocess.run(["bash", "-c", f"""
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
            API_BASE="http://127.0.0.1:{port}/p"; API_CSRF_TOKEN="csrf153"
            check_client_online "v2user@test" {cf!r}
        """], capture_output=True, text=True)
        assert r_v2.returncode == 0, "v2 fallback /panel/api/inbounds/onlines should succeed"
        assert "/p/panel/api/clients/onlines" in st["paths"] and "/p/panel/api/inbounds/onlines" in st["paths"]

        # apply_pro_tls_version: sets AEAD cipherSuites on 1.2, clears on 1.2-1.3, leaves no cookie/login_resp leak
        rt_t = os.path.join(td, "rt_tls")
        os.makedirs(rt_t, exist_ok=True)
        for stale in ("/tmp/govless_cookie.txt", "/tmp/govless_login_resp.json"):
            if os.path.exists(stale):
                os.remove(stale)
        r_t12 = subprocess.run(["bash", "-c", f"""
            export GOVLESS_RUNTIME_DIR={rt_t!r}
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            GOVLESS_CONFIG={cfg_p!r}; XUI_DB={db_p!r}; CREDENTIALS_FILE={cr_p!r}
            apply_pro_tls_version 1.2
        """], capture_output=True, text=True)
        assert r_t12.returncode == 0, r_t12.stderr
        assert st["last_ss"]["tlsSettings"]["cipherSuites"] == AEAD_SUITES, st["last_ss"]
        assert not os.path.exists("/tmp/govless_cookie.txt"), "apply_pro_tls_version leaked /tmp/govless_cookie.txt"
        assert not os.path.exists("/tmp/govless_login_resp.json"), "apply_pro_tls_version leaked /tmp/govless_login_resp.json"
        assert not os.path.exists(os.path.join(rt_t, "govless_cookie.txt")), "apply_pro_tls_version leaked runtime govless_cookie.txt"
        assert not os.path.exists(os.path.join(rt_t, "govless_login_resp.json")), "apply_pro_tls_version leaked runtime govless_login_resp.json"

        r_t13 = subprocess.run(["bash", "-c", f"""
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            GOVLESS_CONFIG={cfg_p!r}; XUI_DB={db_p!r}; CREDENTIALS_FILE={cr_p!r}
            apply_pro_tls_version 1.2-1.3
        """], capture_output=True, text=True)
        assert r_t13.returncode == 0, r_t13.stderr
        assert st["last_ss"]["tlsSettings"]["cipherSuites"] == "", st["last_ss"]
    finally:
        srv.shutdown()

# 7. keyinstall.py cmd_clients & _vless_exit TLS 1.2 flow handling + lang/UX checks
import importlib.util
spec = importlib.util.spec_from_file_location("ki_mod", "lib/keyinstall.py")
ki_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ki_mod)

stream_12 = {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com", "maxVersion": "1.2", "settings": {"fingerprint": "safari"}}}
stream_13 = {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com", "maxVersion": "1.3", "settings": {"fingerprint": "safari"}}}
e12 = ki_mod._vless_exit("u1", 4, "198.51.100.5", "11111111-1111-4111-8111-111111111111", stream_12, {}, "safari", "vpn.example.com")
e13 = ki_mod._vless_exit("u1", 4, "198.51.100.5", "11111111-1111-4111-8111-111111111111", stream_13, {}, "safari", "vpn.example.com")
assert "flow=" not in e12["key"] and "alpn=http%2F1.1" in e12["key"], e12
assert "flow=xtls-rprx-vision" in e13["key"], e13

ru_sh = open("lib/lang/ru.sh", encoding="utf-8").read()
en_sh = open("lib/lang/en.sh", encoding="utf-8").read()
assert 'I18N[ms_view_links]="Посмотреть ссылки: govless → 2 → 2"' in ru_sh
assert 'I18N[ms_view_links]="View links: govless → 2 → 2"' in en_sh
assert "govless → 3 → 3" in ru_sh and "govless → 3 → 3" in en_sh
assert 'x-ui.service.d' in open("lib/xui.sh", encoding="utf-8").read()
assert '[ -n "$domain" ] && [ "$mode" = "pro" ]' in govless_sh

# 8. teardown_lite_nginx, _retire_acme_ip_cert, and switch_mode pre-flight auth truthfulness
with tempfile.TemporaryDirectory() as td:
    sa = os.path.join(td, "sites-available")
    se = os.path.join(td, "sites-enabled")
    os.makedirs(sa); os.makedirs(se)
    conf_p = os.path.join(sa, "govless")
    link_p = os.path.join(se, "govless")
    with open(conf_p, "w") as f:
        f.write("server {}")
    os.symlink(conf_p, link_p)
    ki_state = os.path.join(td, "ki_state.json")
    with open(ki_state, "w") as f:
        f.write('{"state":"ok"}')

    # With KI_STATE present -> teardown_lite_nginx skips and preserves govless vhost
    r_ki = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/website.sh
        NGINX_SITE_CONF={conf_p!r}; NGINX_SITE_LINK={link_p!r}; KI_STATE={ki_state!r}
        teardown_lite_nginx
    """], capture_output=True, text=True, check=True)
    assert os.path.exists(conf_p) and os.path.islink(link_p), "keyinstall guard must preserve Lite nginx"

    # Without KI_STATE -> removes govless vhost & symlink
    os.remove(ki_state)
    r_rm = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/website.sh
        NGINX_SITE_CONF={conf_p!r}; NGINX_SITE_LINK={link_p!r}; KI_STATE={ki_state!r}
        systemctl() {{ return 0; }}
        teardown_lite_nginx
    """], capture_output=True, text=True, check=True)
    assert not os.path.exists(conf_p) and not os.path.lexists(link_p), "teardown_lite_nginx must remove govless vhost"

    # _retire_acme_ip_cert removes <ip>_ecc and invokes acme.sh --remove
    acme_home = os.path.join(td, "root_home")
    acme_dir = os.path.join(acme_home, ".acme.sh")
    ip_ecc = os.path.join(acme_dir, "45.15.162.157_ecc")
    os.makedirs(ip_ecc)
    acme_log = os.path.join(td, "acme_rm.log")
    acme_bin = os.path.join(acme_dir, "acme.sh")
    with open(acme_bin, "w") as f:
        f.write(f"#!/bin/sh\necho \"$*\" >> {acme_log!r}\nexit 0\n")
    os.chmod(acme_bin, 0o755)
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/xui.sh
        HOME={acme_home!r} _retire_acme_ip_cert "45.15.162.157"
    """], check=True)
    assert not os.path.exists(ip_ecc), "_retire_acme_ip_cert must delete <ip>_ecc dir"
    assert "--remove -d 45.15.162.157 --ecc" in open(acme_log).read()

    # switch_mode pre-flight login failure sets MODE_SWITCH_MUTATED=0 (never false partial-state claim)
    cfg_p = os.path.join(td, "ms_cfg.json")
    with open(cfg_p, "w") as f:
        json.dump({"mode": "lite"}, f)
    r_ms = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language ru
        source lib/xui.sh; source lib/xui_api.sh; source lib/website.sh; source lib/mode_switch.sh
        GOVLESS_CONFIG={cfg_p!r}
        load_credentials() {{ XUI_USER=a; XUI_PASS=b; XUI_PORT=1; XUI_WEB_PATH=/; return 0; }}
        setup_api_base() {{ API_BASE="http://127.0.0.1:1"; }}
        wait_for_api() {{ return 1; }}
        api_login_with_retry() {{ return 1; }}
        recover_panel_login() {{ return 1; }}
        confirm() {{ return 0; }}
        switch_mode_interactive || true
        printf "MUTATED=%s" "$MODE_SWITCH_MUTATED"
    """], capture_output=True, text=True)
    combined = r_ms.stdout + r_ms.stderr
    assert "MUTATED=0" in combined, combined
    assert "состояние могло частично измениться" not in combined, combined
    assert "текущий режим не затронут" in combined, combined

    # Lite -> Pro failure during obtain_ssl_certificate AND during api_create_tls_inbound
    # (when no pre-existing NGINX_SITE_CONF existed on Lite) tears down Lite nginx & sets MUTATED=1
    for fail_stage in ("cert", "create"):
        td_calls = os.path.join(td, f"teardown_{fail_stage}.log")
        ms_conf = os.path.join(sa, f"govless_{fail_stage}")
        ms_link = os.path.join(se, f"govless_{fail_stage}")
        r_abort = subprocess.run(["bash", "-c", f"""
            source lib/common.sh; source lib/i18n.sh; load_language ru
            source lib/xui.sh; source lib/xui_api.sh; source lib/website.sh; source lib/mode_switch.sh
            GOVLESS_CONFIG={cfg_p!r}; NGINX_SITE_CONF={ms_conf!r}; NGINX_SITE_LINK={ms_link!r}
            WEBSITE_ROOT={os.path.join(td, 'www_' + fail_stage)!r}
            load_credentials() {{ XUI_USER=a; XUI_PASS=b; XUI_PORT=1; XUI_WEB_PATH=/; return 0; }}
            setup_api_base() {{ API_BASE="http://127.0.0.1:1"; }}
            wait_for_api() {{ return 0; }}
            api_login_with_retry() {{ return 0; }}
            mode_switch_extract_clients() {{
                printf '{{"inbound_id":1,"current_transport":"tcp","current_fp":"safari","client_count":2}}' > "$(_gv_runtime_dir)/govless_mode_switch_meta.json"
                return 0
            }}
            mode_switch_snapshot_inbound() {{ return 0; }}
            mode_switch_restore_inbound_snapshot() {{ return 0; }}
            get_server_ip() {{ echo "45.15.162.157"; }}
            check_dns() {{ return 0; }}
            install_nginx() {{ return 0; }}
            install_certbot() {{ return 0; }}
            deploy_stub_site() {{ mkdir -p "$WEBSITE_ROOT" && : > "$WEBSITE_ROOT/index.html"; }}
            setup_ssl_auto_renewal() {{ return 0; }}
            systemctl() {{ return 0; }}
            teardown_lite_nginx() {{
                echo "TEARDOWN" >> {td_calls!r}
                rm -f "$NGINX_SITE_LINK" "$NGINX_SITE_CONF"
                return 0
            }}
            obtain_ssl_certificate() {{
                echo "temp" > "$NGINX_SITE_CONF"
                ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"
                [ {fail_stage!r} = "cert" ] && return 1
                return 0
            }}
            generate_nginx_pro_config() {{
                echo "pro" > "$NGINX_SITE_CONF"
                ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"
                return 0
            }}
            api_delete_inbound() {{ return 0; }}
            api_create_tls_inbound() {{ return 1; }}
            switch_mode "pro" "vpn.example.com" "admin@example.com" || true
            printf "MUTATED=%s" "$MODE_SWITCH_MUTATED"
        """], capture_output=True, text=True)
        out_abort = r_abort.stdout + r_abort.stderr
        assert "MUTATED=1" in out_abort, f"{fail_stage}: {out_abort}"
        assert os.path.exists(td_calls) and "TEARDOWN" in open(td_calls).read(), f"{fail_stage}: teardown_lite_nginx did not run"
        assert not os.path.exists(ms_conf) and not os.path.lexists(ms_link), f"{fail_stage}: nginx vhost left behind on :80"

    assert "_need_pro_repoint" in open("lib/xui.sh", encoding="utf-8").read()
    assert "service cron start" in open("lib/common.sh", encoding="utf-8").read()
PY
pass "v1.5.3: Lite :80 freedom, cron no-MTA, panel cert healing, live creds sync, fe80:: AAAA filter, v3.12 onlines & TLS 1.2 AEAD"

# ── 3X-UI 3.x-only new installs (Legacy 2.x new-install removal) ─────────────
python3 - <<'PY' || fail "3X-UI 3.x-only new-install regression suite failed"
import json
import os
import re
import subprocess
import tempfile

# 1. Static audit: no 2.x picker/resolver or dead i18n keys, full ru/en parity
for path in ("govless.sh", "lib/xui.sh", "lib/keyinstall.sh"):
    src = open(path, encoding="utf-8").read()
    for banned in ("select_xui_version", "select_xui_branch", "get_latest_2x_version", "XUI_LEGACY_FALLBACK", "XUI_LEGACY_TAG"):
        assert banned not in src, f"{banned} must be removed from {path}"

def i18n_keys(p):
    return set(re.findall(r"^I18N\[([^\]]+)\]=", open(p, encoding="utf-8").read(), re.M))

ru_keys = i18n_keys("lib/lang/ru.sh")
en_keys = i18n_keys("lib/lang/en.sh")
assert ru_keys == en_keys, f"i18n parity broken: ru-en={sorted(ru_keys - en_keys)}, en-ru={sorted(en_keys - ru_keys)}"
for dead_key in (
    "xui_version_title", "xui_version_detecting", "xui_version_new_gen",
    "xui_version_new_desc", "xui_version_legacy", "xui_version_legacy_desc",
    "xui_version_choice", "xui_version_selected",
):
    assert dead_key not in ru_keys and dead_key not in en_keys, f"dead 2.x picker key still present: {dead_key}"
assert "xui_installing_version" in ru_keys, "xui_installing_version must remain in i18n"

# 2. Extract install_lite and install_pro from govless.sh and run Lite, Pro, and Lazy Pro E2E
govless_src = open("govless.sh", encoding="utf-8").read()
m_lite = re.search(r"(^install_lite\(\) \{.*?^\})", govless_src, re.M | re.S)
m_pro = re.search(r"(^install_pro\(\) \{.*?^\})", govless_src, re.M | re.S)
assert m_lite and m_pro, "could not extract install_lite / install_pro from govless.sh"

xui_src = open("lib/xui.sh", encoding="utf-8").read()
m_step2 = re.search(r"(# ── 2\. Resolve version.*?)(?=# ── 3\. Download and extract)", xui_src, re.S)
assert m_step2, "could not extract Step 2. Resolve version from install_3xui in lib/xui.sh"
real_step2 = m_step2.group(1)

with tempfile.TemporaryDirectory() as td:
    funcs_file = os.path.join(td, "install_flows.sh")
    with open(funcs_file, "w", encoding="utf-8") as f:
        f.write(m_lite.group(1) + "\n\n" + m_pro.group(1) + "\n")

    # Mock GitHub API releases list containing a 3.x pre-release, stable 3.12.0, and stable 2.9.4
    rel_json = os.path.join(td, "releases.json")
    with open(rel_json, "w", encoding="utf-8") as f:
        json.dump([
            {"tag_name": "v3.13.0-rc1", "prerelease": True},
            {"tag_name": "v2.9.5", "prerelease": False},
            {"tag_name": "v3.12.0", "prerelease": False},
            {"tag_name": "v2.9.4", "prerelease": False},
        ], f)

    mock_bin = os.path.join(td, "bin")
    os.makedirs(mock_bin)
    curl_shim = os.path.join(mock_bin, "curl")
    with open(curl_shim, "w", encoding="utf-8") as f:
        f.write(f"""#!/bin/sh
for a in "$@"; do
    case "$a" in
        *api.github.com/repos/MHSanaei/3x-ui/releases*)
            cat {rel_json!r}; exit 0 ;;
    esac
done
exit 22
""")
    os.chmod(curl_shim, 0o755)

    def run_flow(mode, stdin_text, pre_cfg=None, pre_installed=False, pre_bin_ver="2.9.4"):
        case_dir = tempfile.mkdtemp(dir=td)
        cfg_p = os.path.join(case_dir, "config.json")
        if pre_cfg is not None:
            with open(cfg_p, "w", encoding="utf-8") as cf:
                json.dump(pre_cfg, cf)
        xbin_p = os.path.join(case_dir, "x-ui")
        if pre_installed:
            with open(xbin_p, "w", encoding="utf-8") as bf:
                bf.write(f"#!/bin/sh\necho '{pre_bin_ver}'\n")
            os.chmod(xbin_p, 0o755)
        dl_marker = os.path.join(case_dir, "downloaded_ver.txt")
        env = os.environ.copy()
        env["PATH"] = mock_bin + ":" + env.get("PATH", "")
        call_cmd = {
            "lite": "install_lite",
            "pro": "install_pro",
            "lazy": "GOVLESS_LAZY=1 install_pro",
        }[mode]
        script = f"""
            set -euo pipefail
            source lib/common.sh
            source lib/i18n.sh
            load_language ru
            source lib/xui.sh
            source lib/xui_api.sh
            source lib/reality_domains.sh
            source lib/website.sh
            source lib/templates_catalog.sh
            source {funcs_file!r}

            GOVLESS_DIR={case_dir!r}
            GOVLESS_CONFIG={cfg_p!r}
            XUI_BIN={xbin_p!r}
            XUI_DB={os.path.join(case_dir, 'x-ui.db')!r}
            CREDENTIALS_FILE={os.path.join(case_dir, 'creds')!r}
            NGINX_SITE_CONF={os.path.join(case_dir, 'nginx.conf')!r}
            NGINX_SITE_LINK={os.path.join(case_dir, 'nginx.link')!r}
            WEBSITE_ROOT={os.path.join(case_dir, 'www')!r}

            # Poison globals before flow starts to prove stale 2.x state is wiped on fresh install
            XUI_BRANCH="legacy"
            XUI_INSTALL_VERSION="v2.9.4"

            xui_already_installed() {{ [ "{1 if pre_installed else 0}" = "1" ]; }}
            get_server_ip() {{ echo "203.0.113.10"; }}
            select_reality_domain() {{ echo "www.microsoft.com"; }}
            check_dns() {{ return 0; }}
            sync_templates_catalog() {{ return 0; }}
            interactive_template_selection() {{ echo "__skip__"; }}
            pick_random_template_id() {{ echo ""; }}
            install_dependencies() {{ return 0; }}
            init_state_db() {{ return 0; }}
            teardown_lite_nginx() {{ return 0; }}
            install_nginx() {{ return 0; }}
            install_certbot() {{ return 0; }}
            deploy_stub_site() {{ return 0; }}
            obtain_ssl_certificate() {{ return 0; }}
            generate_nginx_pro_config() {{ return 0; }}
            setup_ssl_auto_renewal() {{ return 0; }}
            configure_panel_tls() {{ return 0; }}
            configure_sub_server() {{ return 0; }}
            extract_credentials() {{ XUI_USER=u; XUI_PASS=p; XUI_PORT=20530; XUI_WEB_PATH=/w/; }}
            save_credentials() {{ return 0; }}
            setup_api_base() {{ API_BASE="https://127.0.0.1:20530/w"; }}
            run_with_spinner() {{ shift; "$@"; }}
            wait_for_api() {{ return 0; }}
            api_login_with_retry() {{ return 0; }}
            generate_reality_keypair() {{ REALITY_PRIVATE_KEY=priv1; REALITY_PUBLIC_KEY=pub1; return 0; }}
            generate_clients() {{ return 0; }}
            api_create_reality_inbound() {{ return 0; }}
            api_create_tls_inbound() {{ return 0; }}
            reality_inbound_serving() {{ return 0; }}
            tls_inbound_serving() {{ return 0; }}
            get_active_pro_tls_mode() {{ echo "1.2-1.3"; }}
            generate_all_vless_links() {{ return 0; }}
            show_credentials() {{ return 0; }}
            post_install_flow() {{ return 0; }}
            sleep() {{ return 0; }}
            ss() {{ return 0; }}
            systemctl() {{
                if [ "${{1:-}}" = "is-enabled" ]; then
                    [ "{1 if pre_installed else 0}" = "1" ] && return 0 || return 1
                fi
                return 0
            }}

            # Execute real install_3xui short-circuit + real Step 2 version resolution from lib/xui.sh
            install_3xui() {{
                local version="${{1:-$XUI_INSTALL_VERSION}}"
                if [ -f "$XUI_BIN" ] && systemctl is-enabled "$XUI_SERVICE" &>/dev/null; then
                    return 0
                fi
                {real_step2}
                printf '%s' "$version" > {dl_marker!r}
                return 0
            }}

            {call_cmd}
        """
        r = subprocess.run(["bash", "-c", script], input=stdin_text, env=env, capture_output=True, text=True)
        assert r.returncode == 0, f"{mode} failed (rc={r.returncode}):\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}"
        out = r.stdout + r.stderr
        cfg = json.load(open(cfg_p, encoding="utf-8"))
        dl = open(dl_marker, encoding="utf-8").read() if os.path.exists(dl_marker) else None
        return out, cfg, dl

    # Lite fresh install: stdin is ONLY transport (1=TCP), fp (1=safari), users_count (4), confirm (1=yes)
    # If select_xui_version were still reading from stdin, confirm would hit EOF after users_count and abort!
    out_l, cfg_l, dl_l = run_flow("lite", "1\n1\n4\n1\n")
    assert "Legacy" not in out_l and "Выберите версию панели" not in out_l and "v2.9" not in out_l, out_l
    assert dl_l == "v3.12.0", f"Lite expected v3.12.0 download, got {dl_l}"
    assert cfg_l["mode"] == "lite" and cfg_l["users_count"] == 4, cfg_l
    assert cfg_l["xui_branch"] == "new" and cfg_l["xui_version"] == "v3.12.0", cfg_l

    # Pro fresh install: stdin is domain, email, users_count (7), transport (1=TCP), fp (1=safari), confirm (1=yes)
    out_p, cfg_p_res, dl_p = run_flow("pro", "vpn.example.com\nadmin@example.com\n7\n1\n1\n1\n")
    assert "Legacy" not in out_p and "Выберите версию панели" not in out_p and "v2.9" not in out_p, out_p
    assert dl_p == "v3.12.0", f"Pro expected v3.12.0 download, got {dl_p}"
    assert cfg_p_res["mode"] == "pro" and cfg_p_res["users_count"] == 7, cfg_p_res
    assert cfg_p_res["xui_branch"] == "new" and cfg_p_res["xui_version"] == "v3.12.0", cfg_p_res

    # Lazy Pro fresh install: stdin is ONLY domain!
    out_z, cfg_z, dl_z = run_flow("lazy", "lazy.example.com\n")
    assert "Legacy" not in out_z and "Выберите версию панели" not in out_z and "v2.9" not in out_z, out_z
    assert dl_z == "v3.12.0", f"Lazy Pro expected v3.12.0 download, got {dl_z}"
    assert cfg_z["mode"] == "pro" and cfg_z["users_count"] == 5, cfg_z
    assert cfg_z["xui_branch"] == "new" and cfg_z["xui_version"] == "v3.12.0", cfg_z

    # Reinstall on top of an ALREADY-installed 2.x server: keeps existing binary without downloading
    out_keep, cfg_keep, dl_keep = run_flow(
        "lite", "1\n1\n3\n1\n",
        pre_cfg={"mode": "lite", "xui_branch": "legacy", "xui_version": "v2.9.4"},
        pre_installed=True, pre_bin_ver="2.9.4",
    )
    assert dl_keep is None, f"already-installed 2.x panel must not trigger fresh download, got {dl_keep}"
    assert cfg_keep["xui_branch"] == "legacy" and cfg_keep["xui_version"] == "v2.9.4", cfg_keep

    # Reinstall after remove_panel_only (stale legacy 2.9.4 in config.json, no binary): installs 3.12.0, never 2.x!
    out_re, cfg_re, dl_re = run_flow(
        "lite", "1\n1\n3\n1\n",
        pre_cfg={"mode": "lite", "xui_branch": "legacy", "xui_version": "v2.9.4"},
        pre_installed=False,
    )
    assert dl_re == "v3.12.0", f"reinstall after panel removal must resolve v3.12.0, got {dl_re}"
    assert cfg_re["xui_branch"] == "new" and cfg_re["xui_version"] == "v3.12.0", cfg_re
PY
pass "3X-UI 3.x-only new installs (Lite, Pro, Lazy Pro, reinstall) + pre-existing 2.x runtime safety"

# ── Core Bash & Live Stand QA Regressions (HC-01..HC-14, QA-LIVE-02/03/05/06/07) ──
python3 - <<'PY' || fail "Core Bash & Live Stand QA regression suite failed"
import http.server
import json
import os
import re
import sqlite3
import subprocess
import tarfile
import tempfile
import threading
import urllib.parse

# 1. Static checks for HC-02/QA-LIVE-03/07, HC-03, HC-12, HC-14
xui_sh = open("lib/xui.sh", encoding="utf-8").read()
rm_body = xui_sh.split("remove_everything() {", 1)[1].split("\n}\n", 1)[0]
assert "cloudflared-url.path" in rm_body, "remove_everything must stop/disable/delete cloudflared-url.path"
assert "--no-cron" not in rm_body, "remove_everything must NOT pass --no-cron to acme.sh --uninstall"
assert "egress_uninstall_all" in rm_body and "egress_disable" in rm_body
for req_path in (
    "/etc/tmpfiles.d/govless.conf",
    "/etc/nginx/snippets/govless-webapp.conf",
    "/etc/letsencrypt/renewal-hooks/deploy/govless-restart.sh",
    "/usr/local/bin/govless-bot",
    "/usr/local/bin/govless-tunnel-url-extract",
    "/usr/local/bin/govless-tunnel-health-check",
    "/usr/local/bin/govless-tunnel-escalation-check",
    "/usr/local/bin/govless-audit-prune",
    "/run/govless",
):
    assert req_path in rm_body, f"remove_everything missing cleanup of {req_path}"

for lang_f in ("lib/lang/ru.sh", "lib/lang/en.sh"):
    lsrc = open(lang_f, encoding="utf-8").read()
    assert "govlessctl-fix-ip" not in lsrc, f"nonexistent govlessctl-fix-ip still in {lang_f}"
    assert "govless_acme_install.log" not in lsrc, f"wrong acme log filename still in {lang_f}"
    for k in ("remove_site_done", "remove_panel_done", "remove_all_done"):
        m = re.search(rf'^I18N\[{k}\]="([^"]*)"', lsrc, re.M)
        assert m and not m.group(1).startswith("✓"), f"duplicate checkmark in {lang_f}:{k}"

b_sh = open("bootstrap.sh", encoding="utf-8").read()
assert "base64 -w0" not in b_sh, "bootstrap.sh must not use non-portable base64 -w0"
assert '--config "$CURL_CFG"' in b_sh and "chmod 600" in b_sh, "bootstrap.sh must pass auth via 0600 curl --config"

tpl_sh = open("lib/templates_catalog.sh", encoding="utf-8").read()
assert "_site_unlock()" in tpl_sh and "http.lowSpeedLimit=1024" in tpl_sh and "cleanup_templates_cache" in tpl_sh

# 2. HC-01: Lite & Pro in-place reinstall preserves existing clients + Reality keypair while applying new domain/mask/transport/fp
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    con = sqlite3.connect(db_p)
    con.execute("""CREATE TABLE inbounds(
        id INTEGER PRIMARY KEY, up INTEGER, down INTEGER, total INTEGER, remark TEXT,
        enable INTEGER, expiry_time INTEGER, listen TEXT, port INTEGER, protocol TEXT,
        settings TEXT, stream_settings TEXT, sniffing TEXT, allocate TEXT
    )""")
    con.execute("CREATE TABLE clients(id TEXT, inbound_id INTEGER, email TEXT, flow TEXT)")
    orig_clients = [
        {"id": "11111111-1111-4111-8111-111111111111", "email": "alice", "subId": "sub-alice-16char", "flow": "xtls-rprx-vision", "enable": True},
        {"id": "22222222-2222-4222-8222-222222222222", "email": "bob", "subId": "sub-bob-16char00", "flow": "xtls-rprx-vision", "enable": True},
    ]
    orig_rs = {
        "network": "tcp",
        "security": "reality",
        "realitySettings": {
            "show": False, "xver": 0, "dest": "www.google.com:443", "serverNames": ["www.google.com"],
            "privateKey": "ORIG_PRIV_KEY_KEEP", "shortIds": ["deadbeef01020304"],
            "settings": {"publicKey": "ORIG_PUB_KEY_KEEP", "fingerprint": "safari", "serverName": "", "spiderX": "/"},
        },
    }
    con.execute(
        "INSERT INTO inbounds VALUES(1,0,0,0,'govless-vless-reality-tcp',1,0,'',443,'vless',?,?,?,?)",
        (json.dumps({"clients": orig_clients, "decryption": "none", "fallbacks": []}), json.dumps(orig_rs), "{}", "{}"),
    )
    for c in orig_clients:
        con.execute("INSERT INTO clients VALUES(?,1,?,?)", (c["id"], c["email"], c["flow"]))
    con.commit()
    con.close()

    updates = []

    class _ReconfHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if "/panel/api/inbounds/get/" in self.path:
                iid = int(self.path.rsplit("/", 1)[-1])
                c0 = sqlite3.connect(db_p)
                r0 = c0.execute("SELECT port, protocol, settings, stream_settings FROM inbounds WHERE id=?", (iid,)).fetchone()
                c0.close()
                self.send_response(200); self.end_headers()
                self.wfile.write(json.dumps({"success": True, "obj": {"id": iid, "port": r0[0], "protocol": r0[1], "enable": True, "settings": r0[2], "streamSettings": r0[3]}}).encode())
            else:
                self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8") or "{}")
            updates.append((self.path, body))
            c0 = sqlite3.connect(db_p)
            if "/panel/api/clients/update/" in self.path:
                em = urllib.parse.unquote(self.path.rsplit("/", 1)[-1])
                c0.execute("UPDATE clients SET flow=? WHERE email=?", (body.get("flow", ""), em))
                c0.commit()
            elif "/panel/api/inbounds/update/" in self.path:
                iid = int(self.path.rsplit("/", 1)[-1])
                c0.execute("UPDATE inbounds SET remark=?, settings=?, stream_settings=? WHERE id=?",
                           (body.get("remark", ""), body["settings"], body["streamSettings"], iid))
                c0.commit()
            c0.close()
            self.send_response(200); self.end_headers()
            self.wfile.write(b'{"success":true}')

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ReconfHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; API_BASE="http://127.0.0.1:{port}"; API_CSRF_TOKEN="tok"
            XUI_TRANSPORT="xhttp"; XUI_FP="firefox"
            api_reconfigure_existing_reality_inbound "yahoo.com" "{td}/c.txt"
            printf "%s|%s|%s" "$REUSED_USERS_COUNT" "$REALITY_PRIVATE_KEY" "$REALITY_PUBLIC_KEY"
        """], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "2|ORIG_PRIV_KEY_KEEP|ORIG_PUB_KEY_KEEP", r.stdout
        c0 = sqlite3.connect(db_p)
        st_after, ss_after = [json.loads(x) for x in c0.execute("SELECT settings, stream_settings FROM inbounds WHERE id=1").fetchone()]
        db_fl = dict(c0.execute("SELECT email, flow FROM clients").fetchall())
        c0.close()
        assert [c["id"] for c in st_after["clients"]] == [c["id"] for c in orig_clients], st_after
        assert all(c["flow"] == "" for c in st_after["clients"]) and db_fl == {"alice": "", "bob": ""}, (st_after, db_fl)
        assert ss_after["network"] == "xhttp", ss_after
        assert ss_after["realitySettings"]["dest"] == "yahoo.com:443"
        assert ss_after["realitySettings"]["serverNames"] == ["yahoo.com", "www.yahoo.com"]
        assert ss_after["realitySettings"]["privateKey"] == "ORIG_PRIV_KEY_KEEP"
        assert ss_after["realitySettings"]["shortIds"] == ["deadbeef01020304"]
        assert ss_after["realitySettings"]["settings"]["fingerprint"] == "firefox"

        # Now flip inbound 1 to Pro TLS on old.example.com and test Pro reinstall to new.example.com + chrome fp
        c0 = sqlite3.connect(db_p)
        old_tls = {
            "network": "tcp", "security": "tls",
            "tlsSettings": {"serverName": "old.example.com", "minVersion": "1.2", "maxVersion": "1.3",
                            "certificates": [{"certificateFile": "/old/full.pem", "keyFile": "/old/key.pem"}],
                            "settings": {"fingerprint": "safari"}},
        }
        c0.execute("UPDATE inbounds SET stream_settings=? WHERE id=1", (json.dumps(old_tls),))
        c0.commit(); c0.close()
        r_pro = subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; API_BASE="http://127.0.0.1:{port}"; API_CSRF_TOKEN="tok"
            XUI_TRANSPORT="tcp"; XUI_FP="chrome"
            api_reconfigure_existing_tls_inbound "new.example.com" "/new/full.pem" "/new/key.pem" "{td}/c.txt"
            printf "%s" "$REUSED_USERS_COUNT"
        """], capture_output=True, text=True, check=True)
        assert r_pro.stdout.strip() == "2", r_pro.stdout
        c0 = sqlite3.connect(db_p)
        st_p, ss_p = [json.loads(x) for x in c0.execute("SELECT settings, stream_settings FROM inbounds WHERE id=1").fetchone()]
        db_fl_p = dict(c0.execute("SELECT email, flow FROM clients").fetchall())
        c0.close()
        assert ss_p["tlsSettings"]["serverName"] == "new.example.com", ss_p
        assert ss_p["tlsSettings"]["certificates"][0]["certificateFile"] == "/new/full.pem"
        assert ss_p["tlsSettings"]["settings"]["fingerprint"] == "chrome"
        assert all(c["flow"] == "xtls-rprx-vision" for c in st_p["clients"]) and db_fl_p == {"alice": "xtls-rprx-vision", "bob": "xtls-rprx-vision"}
    finally:
        srv.shutdown()

# 3. QA-LIVE-02: repair_user_facing skips self-SIGTERMing govlessctl when GOVLESS_FROM_DAEMON=1
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    svc_log = os.path.join(td, "svc.log")
    with open(cfg_p, "w") as f:
        json.dump({"mode": "pro", "domain": "vpn.example.com", "server_ip": "203.0.113.10", "sub_port": "29999", "sub_path": "/subp/"}, f)
    c0 = sqlite3.connect(db_p)
    c0.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    cert_f, key_f = os.path.join(td, "c.pem"), os.path.join(td, "k.pem")
    open(cert_f, "w").write("CERT"); open(key_f, "w").write("KEY")
    c0.executemany("INSERT INTO settings VALUES(?,?)", [("webCertFile", cert_f), ("webKeyFile", key_f), ("subPort", "29999"), ("subPath", "/subp/")])
    c0.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, settings TEXT, stream_settings TEXT, port INTEGER, enable INTEGER, protocol TEXT)")
    c0.execute("INSERT INTO inbounds VALUES(1, ?, ?, 443, 1, 'vless')",
               (json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "u1", "subId": "s1", "enable": True}]}),
                json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com"}})))
    c0.commit(); c0.close()

    for from_daemon in ("1", "0"):
        if os.path.exists(svc_log):
            os.remove(svc_log)
        subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; CREDENTIALS_FILE={os.path.join(td, 'creds')!r}
            get_server_ip() {{ echo "203.0.113.10"; }}
            configure_panel_tls() {{ return 0; }}
            configure_sub_server() {{ return 0; }}
            sleep() {{ return 0; }}
            systemctl() {{
                echo "$*" >> {svc_log!r}
                [ "${{1:-}}" = "is-active" ] && return 0
                return 0
            }}
            GOVLESS_FROM_DAEMON={from_daemon} repair_user_facing >/dev/null 2>&1
        """], check=True)
        calls = open(svc_log).read() if os.path.exists(svc_log) else ""
        if from_daemon == "1":
            assert "restart govlessctl" not in calls, f"GOVLESS_FROM_DAEMON=1 must NOT restart govlessctl: {calls}"
            assert "restart govless-bot" in calls, calls
        else:
            assert "restart govlessctl.service" in calls, f"interactive repair must restart govlessctl: {calls}"

# 4. HC-03: _site_lock unlocks FD 9 after site_template_apply_stub, and site_template_cli cleans TEMPLATES_CACHE
with tempfile.TemporaryDirectory() as td:
    cfg_p = os.path.join(td, "config.json")
    www_p = os.path.join(td, "www")
    bak_p = os.path.join(td, "bak")
    lck_p = os.path.join(td, "site.lock")
    os.makedirs(www_p)
    with open(cfg_p, "w") as f:
        json.dump({"mode": "pro", "domain": "vpn.example.com"}, f)
    r_lck = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/templates_catalog.sh
        GOVLESS_CONFIG={cfg_p!r}; WEBSITE_ROOT={www_p!r}; SITE_BACKUP_DIR={bak_p!r}; SITE_LOCK_FILE={lck_p!r}
        _site_reload_nginx() {{ return 0; }}
        site_http_code() {{ printf '200'; }}
        site_template_apply_stub >/dev/null 2>&1
        # In the SAME bash process (simulating an open SSH menu), a child process (simulating govlessctl) MUST acquire the lock!
        if command -v flock >/dev/null 2>&1; then
            bash -c 'exec 8>>"$1" && flock -n 8' _ "$SITE_LOCK_FILE"
        fi
        cdir=$(_templates_cache_dir)
        [ -d "$cdir" ]
        TEMPLATES_CACHE="$cdir"
        site_template_cli --site-template-status --json >/dev/null
        [ ! -d "$cdir" ]
        echo "LOCK_AND_CACHE_OK"
    """], capture_output=True, text=True)
    assert r_lck.returncode == 0 and "LOCK_AND_CACHE_OK" in r_lck.stdout, f"{r_lck.stdout}\n{r_lck.stderr}"

# 5. HC-04 + QA-LIVE-05: mode_switch_extract_clients skips disabled :443 inbound; rollback never deletes active inbound; Pro->Lite clears domain/site_template/tls_version
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    c0 = sqlite3.connect(db_p)
    c0.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, enable INTEGER, settings TEXT, stream_settings TEXT)")
    c0.execute("INSERT INTO inbounds VALUES(1, 443, 0, ?, ?)",
               (json.dumps({"clients": [{"id": "dead-1", "email": "disabled_inb_user"}]}), json.dumps({"network": "tcp", "security": "reality"})))
    c0.execute("INSERT INTO inbounds VALUES(2, 443, 1, ?, ?)",
               (json.dumps({"clients": [{"id": "live-2", "email": "live_inb_user"}]}), json.dumps({"network": "xhttp", "security": "tls", "tlsSettings": {"settings": {"fingerprint": "firefox"}}})))
    c0.commit(); c0.close()

    r_ms = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        export GOVLESS_RUNTIME_DIR={os.path.join(td, 'rt_ms')!r}
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh; source lib/website.sh; source lib/mode_switch.sh
        XUI_DB={db_p!r}
        systemctl() {{ return 0; }}
        mode_switch_extract_clients 2>/dev/null
        rt="$(_gv_runtime_dir)"
        iid=$(jq -r .inbound_id "$rt/govless_mode_switch_meta.json")
        mode_switch_snapshot_inbound 1
        API_BASE="" mode_switch_restore_inbound_snapshot
        printf "IID=%s|SNAP_EXISTS=%s" "$iid" "$([ -e "$rt/govless_mode_switch_inbound_snapshot.json" ] && echo 1 || echo 0)"
    """], capture_output=True, text=True, check=True)
    assert r_ms.stdout.strip() == "IID=2|SNAP_EXISTS=0", r_ms.stdout
    c0 = sqlite3.connect(db_p)
    remaining_ids = [r[0] for r in c0.execute("SELECT id FROM inbounds ORDER BY id").fetchall()]
    c0.close()
    assert remaining_ids == [1, 2], f"rollback must not delete live inbound 2: {remaining_ids}"

    with open(cfg_p, "w") as f:
        json.dump({"mode": "pro", "domain": "old.example.com", "site_template": "__stub__", "tls_version": "1.2"}, f)
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh
        GOVLESS_CONFIG={cfg_p!r}
        config_set "mode" "lite"
        config_del "domain"; config_del "site_template"; config_del "tls_version"
    """], check=True)
    cleaned_cfg = json.load(open(cfg_p))
    assert cleaned_cfg == {"mode": "lite"}, cleaned_cfg

# 6. HC-05 + HC-08 + HC-10 + QA-LIVE-06: SQLITE_BUSY resilience, /tmp symlink attack defense, _bot_getme argv secrecy, and regenerate_links_from_db protocol/enable/fp/subPort sync
with tempfile.TemporaryDirectory() as td:
    # SQLITE_BUSY (exit 5) in extract_credentials under set -euo pipefail must NOT crash
    busy_bin = os.path.join(td, "bin")
    os.makedirs(busy_bin)
    sq_fail = os.path.join(busy_bin, "sqlite3")
    with open(sq_fail, "w") as f:
        f.write("#!/bin/sh\nexit 5\n")
    os.chmod(sq_fail, 0o755)
    fake_db = os.path.join(td, "busy.db")
    open(fake_db, "w").write("x")
    env_b = os.environ.copy()
    env_b["PATH"] = busy_bin + ":" + env_b.get("PATH", "")
    r_busy = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={fake_db!r}; CREDENTIALS_FILE={os.path.join(td, 'no_creds')!r}
        extract_credentials /dev/null
        printf "%s|%s" "$XUI_USER" "$XUI_PORT"
    """], env=env_b, capture_output=True, text=True)
    assert r_busy.returncode == 0 and r_busy.stdout.strip() == "admin|2053", f"extract_credentials crashed on SQLITE_BUSY: {r_busy.stderr}"

    # _bot_getme keeps token off curl argv
    curl_argv_log = os.path.join(td, "curl_argv.log")
    curl_stdin_log = os.path.join(td, "curl_stdin.log")
    curl_spy = os.path.join(busy_bin, "curl")
    with open(curl_spy, "w") as f:
        f.write(f"""#!/bin/sh
printf '%s\\n' "$*" > {curl_argv_log!r}
cat > {curl_stdin_log!r}
printf '{{"ok":true,"result":{{"username":"safe_test_bot"}}}}'
""")
    os.chmod(curl_spy, 0o755)
    gov_src = open("govless.sh", encoding="utf-8").read()
    tg_funcs = re.search(r"(^_bot_env_get\(\).*?^_bot_getme\(\) \{.*?^\})", gov_src, re.M | re.S).group(1)
    fn_p = os.path.join(td, "tg.sh")
    open(fn_p, "w").write('BOT_ENV_FILE="/nonexistent"\n' + tg_funcs + "\n")
    secret_tok = "123456789:AAH_SECRET_TOKEN_NEVER_IN_PS_999999"
    r_tg = subprocess.run(["bash", "-c", f"source {fn_p!r}; _bot_getme {secret_tok!r}"], env=env_b, capture_output=True, text=True, check=True)
    assert r_tg.stdout.strip() == "safe_test_bot"
    assert secret_tok not in open(curl_argv_log).read(), "BOT_TOKEN leaked onto curl argv!"
    assert secret_tok in open(curl_stdin_log).read()

    # Runtime-dir symlink defense + regenerate_links_from_db protocol='vless', disabled client skip, inbound fp, and DB subPort sync
    rt_regen = os.path.join(td, "rt_regen")
    os.makedirs(rt_regen, mode=0o700, exist_ok=True)
    canary = os.path.join(td, "canary.txt")
    open(canary, "w").write("DO_NOT_OVERWRITE")
    for fn in ("govless_clients.json", "govless_links.json", "govless_subs.json"):
        p = os.path.join(rt_regen, fn)
        try:
            os.unlink(p)
        except OSError:
            pass
        os.symlink(canary, p)

    regen_db = os.path.join(td, "regen.db")
    regen_cfg = os.path.join(td, "regen_cfg.json")
    with open(regen_cfg, "w") as f:
        json.dump({"mode": "pro", "domain": "pro.example.com", "server_ip": "203.0.113.10", "fingerprint": "safari", "sub_port": "21111", "sub_path": "/oldsub/"}, f)
    c0 = sqlite3.connect(regen_db)
    c0.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    c0.executemany("INSERT INTO settings VALUES(?,?)", [("subPort", "38888"), ("subPath", "/livesub/")])
    c0.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, settings TEXT, stream_settings TEXT, port INTEGER, enable INTEGER, protocol TEXT)")
    # Inbound 1: non-VLESS Trojan inbound (must be ignored!)
    c0.execute("INSERT INTO inbounds VALUES(1, ?, ?, 8443, 1, 'trojan')",
               (json.dumps({"clients": [{"id": "trojan-id", "email": "trojan_user", "enable": True}]}), json.dumps({"network": "tcp", "security": "tls"})))
    # Inbound 2: active VLESS inbound with fp=firefox, 1 active user and 1 disabled user
    c0.execute("INSERT INTO inbounds VALUES(2, ?, ?, 443, 1, 'vless')",
               (json.dumps({"clients": [
                   {"id": "aaaaaaaa-1111-4111-8111-111111111111", "email": "active_user", "subId": "sub_act", "flow": "xtls-rprx-vision", "enable": True},
                   {"id": "bbbbbbbb-2222-4222-8222-222222222222", "email": "disabled_user", "subId": "sub_dis", "flow": "xtls-rprx-vision", "enable": False},
               ]}),
                json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "pro.example.com", "alpn": ["http/1.1"], "settings": {"fingerprint": "firefox"}}})))
    c0.commit(); c0.close()

    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        export GOVLESS_RUNTIME_DIR={rt_regen!r}
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
        XUI_DB={regen_db!r}; GOVLESS_CONFIG={regen_cfg!r}
        generate_clients 1 "lite"
        regenerate_links_from_db
    """], check=True)
    assert open(canary).read() == "DO_NOT_OVERWRITE", "symlink target was overwritten!"
    assert not os.path.islink(os.path.join(rt_regen, "govless_clients.json")) and not os.path.islink(os.path.join(rt_regen, "govless_links.json"))
    links_d = json.load(open(os.path.join(rt_regen, "govless_links.json")))
    subs_d = json.load(open(os.path.join(rt_regen, "govless_subs.json")))
    assert list(links_d.keys()) == ["active_user"], f"expected only active_user, got {list(links_d.keys())}"
    assert "fp=firefox" in links_d["active_user"], links_d["active_user"]
    assert subs_d == {"active_user": "https://pro.example.com:38888/livesub/sub_act"}, subs_d

# 7. HC-07 + HC-11 + HC-13: main_menu exits cleanly on EOF (/dev/null), language cancel keeps ru, get_xray_bin supports armv7l/s390x
gov_src = open("govless.sh", encoding="utf-8").read()
mm_fn = re.search(r"(^main_menu\(\) \{.*?^\})", gov_src, re.M | re.S).group(1)
with tempfile.TemporaryDirectory() as td:
    mm_p = os.path.join(td, "mm.sh")
    open(mm_p, "w").write(mm_fn + "\n")
    r_mm = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language ru; source {mm_p!r}
        calls=0
        show_dashboard() {{ calls=$((calls+1)); [ "$calls" -le 2 ] || exit 99; }}
        main_menu </dev/null
        printf "CALLS=%s" "$calls"
    """], capture_output=True, text=True, timeout=5, check=True)
    assert "CALLS=1" in r_mm.stdout, f"main_menu looped on EOF: {r_mm.stdout}"

    r_arch = subprocess.run(["bash", "-c", """
        XUI_DIR="/nonexistent"
        uname() { echo "armv7l"; }
        source lib/common.sh
        printf "%s" "$XRAY_BIN"
    """], capture_output=True, text=True, check=True)
    assert r_arch.stdout.strip().endswith("/xray-linux-armv7"), r_arch.stdout

    # 8. REV-CORE-01 & REV-CORE-02: recover_panel_login (KI_ACTIVE=0, KI_WORK unset) keeps secrets off x-ui argv and writes bcrypt hash; configure_sub_server returns 1 cleanly on SQLite error under set -euo pipefail
    rec_db = os.path.join(td, "recover_v3.db")
    rec_cfg = os.path.join(td, "recover_cfg.json")
    rec_creds = os.path.join(td, "recover_creds")
    spy_xui = os.path.join(td, "spy_xui")
    spy_log = os.path.join(td, "spy_xui.log")
    open(rec_cfg, "w").write('{"mode":"lite","server_ip":"192.0.2.10"}\n')
    open(spy_xui, "w").write(f"#!/bin/bash\nprintf '%s ' \"$@\" >> {spy_log!r}; echo >> {spy_log!r}\nexit 0\n")
    os.chmod(spy_xui, 0o755)
    c_rec = sqlite3.connect(rec_db)
    c_rec.execute("CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, password TEXT, login_epoch INTEGER DEFAULT 0)")
    c_rec.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, value TEXT)")
    c_rec.execute("INSERT INTO users(username, password, login_epoch) VALUES ('admin', '$2a$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy', 0)")
    c_rec.execute("INSERT INTO settings(key, value) VALUES ('webPort', '2053'), ('webBasePath', '/oldp/')")
    c_rec.commit(); c_rec.close()
    r_rec = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        unset KI_WORK
        KI_ACTIVE=0
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/keyinstall.sh; source lib/xui.sh
        systemctl() {{ return 0; }}
        wait_for_api() {{ return 0; }}
        XUI_BIN={spy_xui!r}; XUI_DB={rec_db!r}; GOVLESS_CONFIG={rec_cfg!r}; CREDENTIALS_FILE={rec_creds!r}
        recover_panel_login >/dev/null
        printf "%s|%s" "$XUI_USER" "$XUI_PASS"
    """], capture_output=True, text=True, check=True)
    new_u, new_p = r_rec.stdout.strip().split("|", 1)
    spy_txt = open(spy_log).read() if os.path.exists(spy_log) else ""
    assert "-password" not in spy_txt and new_p not in spy_txt, f"password leaked to x-ui argv: {spy_txt}"
    c_rec = sqlite3.connect(rec_db)
    db_u, db_pw, db_ep = c_rec.execute("SELECT username, password, login_epoch FROM users WHERE id=1").fetchone()
    c_rec.close()
    assert db_u == new_u and db_ep == 1, (db_u, new_u, db_ep)
    assert re.match(r"^\$2[aby]\$10\$[./A-Za-z0-9]{53}$", db_pw) and db_pw != new_p, f"expected bcrypt hash in x-ui.db, got {db_pw!r}"

    bad_db = os.path.join(td, "bad_sub.db")
    c_bad = sqlite3.connect(bad_db)
    c_bad.execute("CREATE TABLE unrelated(x INT)")
    c_bad.commit(); c_bad.close()
    r_sub_err = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={bad_db!r}; GOVLESS_CONFIG={rec_cfg!r}
        rc=0
        configure_sub_server "lite" "" || rc=$?
        printf "RC=%s" "$rc"
    """], capture_output=True, text=True, check=True)
    assert "RC=1" in r_sub_err.stdout, f"configure_sub_server aborted under set -e instead of returning 1: {r_sub_err.stdout} {r_sub_err.stderr}"
PY
pass "Core Bash & Live Stand QA fixes: HC-01..HC-14 + QA-LIVE-02/03/05/06/07"

# ── Round-2 Bash Slice A1 + Slice A2 Regression Suite (R2-01..05,07..09,13,15,18,19) ──
python3 - <<'PY'
import fcntl
import glob
import http.server
import json
import os
import pty
import re
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import termios
import threading
import urllib.parse

# 1. R2-01: Realistic 3X-UI v3.12.0 keepStoredClients + clientWithInboundFlow + client_inbounds.flow_override + extra panel columns
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui-v312.db")
    cfg_p = os.path.join(td, "config.json")
    with open(cfg_p, "w") as f:
        json.dump({"mode": "lite", "mask_domain": "www.icloud.com", "fingerprint": "safari", "tls_version": "1.2-1.3"}, f)

    orig_clients = [
        {"id": "11111111-1111-4111-8111-111111111111", "email": "alice", "flow": "xtls-rprx-vision",
         "totalGB": 5368709120, "expiryTime": 1893456000000, "enable": True, "subId": "sub_a"},
        {"id": "22222222-2222-4222-8222-222222222222", "email": "bob", "flow": "xtls-rprx-vision",
         "totalGB": 0, "expiryTime": 0, "enable": True, "subId": "sub_b"},
    ]
    orig_rs = {
        "network": "tcp",
        "security": "reality",
        "realitySettings": {
            "show": False, "xver": 0, "dest": "www.icloud.com:443",
            "serverNames": ["www.icloud.com"],
            "privateKey": "PRIV_R2_01",
            "shortIds": ["0102030405060708"],
            "settings": {"publicKey": "PUB_R2_01", "fingerprint": "safari", "spiderX": "/"},
        },
    }
    con = sqlite3.connect(db_p)
    con.execute("""
        CREATE TABLE inbounds(
            id INTEGER PRIMARY KEY, up INTEGER, down INTEGER, total INTEGER,
            remark TEXT, enable INTEGER, expiry_time INTEGER, listen TEXT,
            port INTEGER, protocol TEXT, settings TEXT, stream_settings TEXT,
            sniffing TEXT, allocate TEXT, traffic_reset TEXT, traffic_reset_day INTEGER,
            sub_sort_index INTEGER, exclude_from_sub INTEGER
        )
    """)
    con.execute("CREATE TABLE clients(id INTEGER PRIMARY KEY AUTOINCREMENT, uuid TEXT, email TEXT, flow TEXT)")
    con.execute("CREATE TABLE client_inbounds(id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER, inbound_id INTEGER, flow_override TEXT)")
    con.execute(
        "INSERT INTO inbounds VALUES(1, 0, 0, 0, 'govless-vless-reality-tcp', 1, 0, '', 443, 'vless', ?, ?, '{}', '{}', 'weekly', 3, 7, 1)",
        (json.dumps({"clients": orig_clients, "decryption": "none", "fallbacks": []}), json.dumps(orig_rs)),
    )
    for idx, c in enumerate(orig_clients, start=1):
        con.execute("INSERT INTO clients(id, uuid, email, flow) VALUES(?,?,?,?)", (idx, c["id"], c["email"], c["flow"]))
        con.execute("INSERT INTO client_inbounds(client_id, inbound_id, flow_override) VALUES(?,1,?)", (idx, c["flow"]))
    con.commit()
    con.close()

    def _can_enable_vision(ss_raw):
        ss = json.loads(ss_raw or "{}")
        if ss.get("network") != "tcp":
            return False
        sec = ss.get("security")
        if sec == "reality":
            return True
        if sec == "tls":
            return (ss.get("tlsSettings") or {}).get("maxVersion", "1.3") == "1.3"
        return False

    class _V312Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if "/panel/api/inbounds/get/" in self.path:
                iid = int(self.path.rsplit("/", 1)[-1])
                c0 = sqlite3.connect(db_p)
                r0 = c0.execute(
                    "SELECT port, protocol, settings, stream_settings, traffic_reset, traffic_reset_day, sub_sort_index, exclude_from_sub FROM inbounds WHERE id=?",
                    (iid,),
                ).fetchone()
                c0.close()
                obj = {
                    "id": iid, "port": r0[0], "protocol": r0[1], "enable": True,
                    "settings": r0[2], "streamSettings": r0[3],
                    "trafficReset": r0[4], "trafficResetDay": r0[5],
                    "subSortIndex": r0[6], "excludeFromSub": bool(r0[7]),
                    "clientStats": [{"email": "alice", "up": 100}],
                }
                self.send_response(200); self.end_headers()
                self.wfile.write(json.dumps({"success": True, "obj": obj}).encode())
            else:
                self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8") or "{}")
            c0 = sqlite3.connect(db_p)
            if "/panel/api/clients/update/" in self.path:
                em = urllib.parse.unquote(self.path.rsplit("/", 1)[-1])
                ib_row = c0.execute("SELECT id, settings, stream_settings FROM inbounds WHERE id=1").fetchone()
                req_flow = body.get("flow", "")
                # 3X-UI v3.12.0 clientWithInboundFlow: strips flow if stored inbound is not Vision-capable!
                eff_flow = req_flow if _can_enable_vision(ib_row[2]) else ""
                cid_row = c0.execute("SELECT id FROM clients WHERE email=?", (em,)).fetchone()
                if cid_row:
                    c0.execute("UPDATE clients SET flow=? WHERE id=?", (eff_flow, cid_row[0]))
                    c0.execute("UPDATE client_inbounds SET flow_override=? WHERE client_id=? AND inbound_id=1", (eff_flow, cid_row[0]))
                st = json.loads(ib_row[1])
                for cl in st.get("clients") or []:
                    if cl.get("email") == em:
                        cl["flow"] = eff_flow
                c0.execute("UPDATE inbounds SET settings=? WHERE id=1", (json.dumps(st),))
                c0.commit()
            elif "/panel/api/inbounds/update/" in self.path:
                assert "clientStats" not in body, f"clientStats must be stripped: {body}"
                iid = int(self.path.rsplit("/", 1)[-1])
                stored_st = json.loads(c0.execute("SELECT settings FROM inbounds WHERE id=?", (iid,)).fetchone()[0])
                new_st = json.loads(body["settings"])
                # 3X-UI v3.12.0 keepStoredClients + restoreVisionFlow:
                new_st["clients"] = stored_st.get("clients") or []
                can_v = _can_enable_vision(body["streamSettings"])
                for cl in new_st["clients"]:
                    if not can_v:
                        cl["flow"] = ""
                    else:
                        row_f = c0.execute(
                            "SELECT COALESCE(NULLIF(ci.flow_override,''), c.flow, '') "
                            "FROM clients c LEFT JOIN client_inbounds ci ON ci.client_id=c.id AND ci.inbound_id=? "
                            "WHERE c.email=?",
                            (iid, cl["email"]),
                        ).fetchone()
                        cl["flow"] = row_f[0] if row_f else ""
                c0.execute(
                    "UPDATE inbounds SET remark=?, settings=?, stream_settings=?, traffic_reset=?, traffic_reset_day=?, sub_sort_index=?, exclude_from_sub=? WHERE id=?",
                    (
                        body.get("remark", ""),
                        json.dumps(new_st),
                        body["streamSettings"],
                        body.get("trafficReset", "never"),
                        int(body.get("trafficResetDay", 0)),
                        int(body.get("subSortIndex", 0)),
                        1 if body.get("excludeFromSub") else 0,
                        iid,
                    ),
                )
                c0.commit()
            c0.close()
            self.send_response(200); self.end_headers()
            self.wfile.write(b'{"success":true}')

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _V312Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # Lite TCP -> XHTTP -> TCP round-trip
        for tr, expected_fl in (("xhttp", ""), ("tcp", "xtls-rprx-vision")):
            subprocess.run(["bash", "-c", f"""
                set -euo pipefail
                source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
                XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; API_BASE="http://127.0.0.1:{port}"; API_CSRF_TOKEN="tok"
                XUI_TRANSPORT={tr!r}; XUI_FP="safari"
                api_reconfigure_existing_reality_inbound "www.icloud.com" "{td}/c.txt"
            """], check=True)
            c0 = sqlite3.connect(db_p)
            st_raw, tr_rst, tr_day, sub_idx, excl_sub = c0.execute(
                "SELECT settings, traffic_reset, traffic_reset_day, sub_sort_index, exclude_from_sub FROM inbounds WHERE id=1"
            ).fetchone()
            inb_fls = {c["email"]: c.get("flow", "") for c in json.loads(st_raw)["clients"]}
            cli_fls = dict(c0.execute("SELECT email, flow FROM clients").fetchall())
            ci_fls = dict(c0.execute("SELECT c.email, ci.flow_override FROM client_inbounds ci JOIN clients c ON c.id=ci.client_id").fetchall())
            c0.close()
            assert inb_fls == {"alice": expected_fl, "bob": expected_fl}, (tr, inb_fls)
            assert cli_fls == {"alice": expected_fl, "bob": expected_fl}, (tr, cli_fls)
            assert ci_fls == {"alice": expected_fl, "bob": expected_fl}, (tr, ci_fls)
            assert (tr_rst, tr_day, sub_idx, excl_sub) == ("weekly", 3, 7, 1), (tr_rst, tr_day, sub_idx, excl_sub)

        # Standalone client_inbounds.flow_override drift (clients.flow == "" while flow_override == "xtls-rprx-vision" on xhttp)
        c0 = sqlite3.connect(db_p)
        c0.execute("UPDATE inbounds SET stream_settings=?, settings=? WHERE id=1", (
            json.dumps({"network": "xhttp", "security": "reality", "realitySettings": orig_rs["realitySettings"]}),
            json.dumps({"clients": [{**c, "flow": ""} for c in orig_clients], "decryption": "none"}),
        ))
        c0.execute("UPDATE clients SET flow=''")
        c0.execute("UPDATE client_inbounds SET flow_override='xtls-rprx-vision'")
        c0.commit(); c0.close()
        subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; API_BASE="http://127.0.0.1:{port}"; API_CSRF_TOKEN="tok"
            _sync_v3_clients_flow "" "{td}/c.txt"
        """], check=True)
        c0 = sqlite3.connect(db_p)
        ci_fls_after = dict(c0.execute("SELECT c.email, ci.flow_override FROM client_inbounds ci JOIN clients c ON c.id=ci.client_id").fetchall())
        c0.close()
        assert ci_fls_after == {"alice": "", "bob": ""}, f"flow_override drift was not cleared: {ci_fls_after}"

        # Pro TLS gRPC -> TCP round-trip
        c0 = sqlite3.connect(db_p)
        c0.execute("UPDATE inbounds SET stream_settings=? WHERE id=1", (json.dumps({
            "network": "grpc", "security": "tls",
            "tlsSettings": {"serverName": "pro.example.com", "minVersion": "1.2", "maxVersion": "1.3",
                            "certificates": [{"certificateFile": "/c.pem", "keyFile": "/k.pem"}],
                            "settings": {"fingerprint": "safari"}},
        }),))
        c0.commit(); c0.close()
        subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; API_BASE="http://127.0.0.1:{port}"; API_CSRF_TOKEN="tok"
            XUI_TRANSPORT="tcp"; XUI_FP="safari"
            api_reconfigure_existing_tls_inbound "pro.example.com" "/c.pem" "/k.pem" "{td}/c.txt"
        """], check=True)
        c0 = sqlite3.connect(db_p)
        st_pro, tr_rst_p = c0.execute("SELECT settings, traffic_reset FROM inbounds WHERE id=1").fetchone()
        ci_pro = dict(c0.execute("SELECT c.email, ci.flow_override FROM client_inbounds ci JOIN clients c ON c.id=ci.client_id").fetchall())
        c0.close()
        assert all(c["flow"] == "xtls-rprx-vision" for c in json.loads(st_pro)["clients"])
        assert ci_pro == {"alice": "xtls-rprx-vision", "bob": "xtls-rprx-vision"}
        assert tr_rst_p == "weekly", tr_rst_p
    finally:
        srv.shutdown()

# 2. R2-02 + R2-03 + R2-04: backup_govless concurrency/locking & restore_govless validation, staging, rollback, perms & cross-mode sync
with tempfile.TemporaryDirectory() as td:
    rroot = os.path.join(td, "root")
    bak_dir = os.path.join(td, "backups")
    lock_p = os.path.join(td, "backup.lock")
    xui_db = os.path.join(rroot, "etc/x-ui/x-ui.db")
    state_db = os.path.join(rroot, "var/lib/govless/state.db")
    cfg_p = os.path.join(rroot, "opt/govless/config.json")
    bot_env = os.path.join(rroot, "etc/govless/bot.env")
    creds_p = os.path.join(rroot, "root/.govless_credentials")
    www_p = os.path.join(rroot, "var/www/html")
    ng_avail = os.path.join(rroot, "etc/nginx/sites-available/govless")
    ng_en = os.path.join(rroot, "etc/nginx/sites-enabled/govless")
    for p in (xui_db, state_db, cfg_p, bot_env, creds_p, os.path.join(www_p, "x"), ng_avail, ng_en):
        os.makedirs(os.path.dirname(p), exist_ok=True)

    def _init_xui_db(path, marker):
        if os.path.exists(path):
            os.remove(path)
        cx = sqlite3.connect(path)
        cx.execute("CREATE TABLE settings(key TEXT, value TEXT)")
        cx.execute("INSERT INTO settings VALUES('marker', ?)", (marker,))
        cx.commit(); cx.close()

    def _init_state_db(path, marker):
        if os.path.exists(path):
            os.remove(path)
        cs = sqlite3.connect(path)
        cs.execute("CREATE TABLE govless_meta(key TEXT PRIMARY KEY, value TEXT)")
        cs.execute("INSERT INTO govless_meta VALUES('marker', ?)", (marker,))
        cs.commit(); cs.close()

    _init_xui_db(xui_db, "LIVE_ORIG")
    _init_state_db(state_db, "STATE_ORIG")
    open(xui_db + "-wal", "wb").write(b"LIVE_WAL_SENTINEL")
    open(state_db + "-wal", "wb").write(b"LIVE_STATE_WAL_SENTINEL")
    open(cfg_p, "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.10"}))
    open(bot_env, "w").write("BOT_TOKEN=orig_tok\n")
    open(creds_p, "w").write("USERNAME=orig_admin\n")

    # R2-04: 4 concurrent backup_govless calls in the same second produce 4 distinct 0600 archives
    procs = [
        subprocess.Popen(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
            XUI_DB={xui_db!r}; GOVLESS_STATE_DB={state_db!r}; GOVLESS_CONFIG={cfg_p!r}; CREDENTIALS_FILE={creds_p!r}
            GOVLESS_BACKUP_LOCK={lock_p!r}
            backup_govless {bak_dir!r}
        """], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(4)
    ]
    outs = [p.communicate(timeout=20) for p in procs]
    assert all(p.returncode == 0 for p in procs), outs
    tgzs = sorted(glob.glob(os.path.join(bak_dir, "govless-*.tgz")))
    assert len(tgzs) == 4, f"expected 4 distinct .tgz files, got {tgzs}"
    assert not glob.glob(os.path.join(bak_dir, "*.tmp")), "leftover .tmp files found"
    for f_tgz in tgzs:
        assert (os.stat(f_tgz).st_mode & 0o777) == 0o600, oct(os.stat(f_tgz).st_mode)
    reported = [re.search(r"^BACKUP_FILE=(.+)$", o[0], re.M).group(1) for o in outs]
    assert sorted(reported) == tgzs, (reported, tgzs)

    # Restore sentinel WALs (backup_govless checkpointed/truncated WAL) before testing bad-archive rejection
    open(xui_db + "-wal", "wb").write(b"LIVE_WAL_SENTINEL")
    open(state_db + "-wal", "wb").write(b"LIVE_STATE_WAL_SENTINEL")

    # R2-02: Bad archives rejected BEFORE stopping services or wiping live WALs
    bad_cases = []
    # (a) symlink entry
    sym_tgz = os.path.join(td, "bad_sym.tgz")
    with tarfile.open(sym_tgz, "w:gz") as tf:
        ti = tarfile.TarInfo("etc/x-ui/x-ui.db")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "/etc/passwd"
        tf.addfile(ti)
    bad_cases.append(sym_tgz)
    # (b) '..' traversal
    trav_tgz = os.path.join(td, "bad_trav.tgz")
    with tarfile.open(trav_tgz, "w:gz") as tf:
        ti = tarfile.TarInfo("etc/x-ui/../../evil.txt")
        ti.size = 4
        import io
        tf.addfile(ti, io.BytesIO(b"evil"))
    bad_cases.append(trav_tgz)
    # (c) non-allowlisted member
    unrel_tgz = os.path.join(td, "bad_unrelated.tgz")
    with tarfile.open(unrel_tgz, "w:gz") as tf:
        ti = tarfile.TarInfo("var/www/html/index.html")
        ti.size = 5
        import io
        tf.addfile(ti, io.BytesIO(b"hello"))
    bad_cases.append(unrel_tgz)
    # (d) corrupt x-ui.db bytes
    corrupt_tgz = os.path.join(td, "bad_corrupt_db.tgz")
    with tarfile.open(corrupt_tgz, "w:gz") as tf:
        data = b"NOT A SQLITE DATABASE AT ALL" * 20
        ti = tarfile.TarInfo("etc/x-ui/x-ui.db")
        ti.size = len(data)
        import io
        tf.addfile(ti, io.BytesIO(data))
    bad_cases.append(corrupt_tgz)
    # (e) malformed config.json
    badjson_tgz = os.path.join(td, "bad_json.tgz")
    with tarfile.open(badjson_tgz, "w:gz") as tf:
        data = b"{not-valid-json"
        ti = tarfile.TarInfo("opt/govless/config.json")
        ti.size = len(data)
        import io
        tf.addfile(ti, io.BytesIO(data))
    bad_cases.append(badjson_tgz)

    svc_log = os.path.join(td, "bad_svc.log")
    for b_tgz in bad_cases:
        r_bad = subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
            GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
            XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
            systemctl() {{ echo "$*" >> {svc_log!r}; return 0; }}
            restore_govless {b_tgz!r}
        """], capture_output=True, text=True)
        assert r_bad.returncode != 0, f"bad archive {b_tgz} should have failed!"
    assert not os.path.exists(svc_log), f"services stopped before archive validation: {open(svc_log).read()}"
    assert open(xui_db + "-wal", "rb").read() == b"LIVE_WAL_SENTINEL", "live x-ui.db-wal wiped on invalid archive!"
    assert open(state_db + "-wal", "rb").read() == b"LIVE_STATE_WAL_SENTINEL", "live state.db-wal wiped on invalid archive!"

    # Remove synthetic non-SQLite sentinel WAL bytes before valid SQLite queries
    os.remove(xui_db + "-wal")
    os.remove(state_db + "-wal")

    # Build a valid Pro backup archive (new.example.com) to test both post-boot rollback AND Pro-over-Lite restore
    stage_src = os.path.join(td, "pro_src")
    os.makedirs(os.path.join(stage_src, "etc/x-ui"), exist_ok=True)
    os.makedirs(os.path.join(stage_src, "var/lib/govless"), exist_ok=True)
    os.makedirs(os.path.join(stage_src, "opt/govless"), exist_ok=True)
    os.makedirs(os.path.join(stage_src, "etc/govless"), exist_ok=True)
    os.makedirs(os.path.join(stage_src, "root"), exist_ok=True)
    _init_xui_db(os.path.join(stage_src, "etc/x-ui/x-ui.db"), "RESTORED_PRO")
    _init_state_db(os.path.join(stage_src, "var/lib/govless/state.db"), "STATE_PRO")
    open(os.path.join(stage_src, "opt/govless/config.json"), "w").write(
        json.dumps({"mode": "pro", "domain": "new.example.com", "server_ip": "198.51.100.10"})
    )
    open(os.path.join(stage_src, "etc/govless/bot.env"), "w").write("BOT_TOKEN=pro_tok\n")
    open(os.path.join(stage_src, "root/.govless_credentials"), "w").write("USERNAME=pro_admin\n")
    pro_tgz = os.path.join(td, "valid_pro.tgz")
    with tarfile.open(pro_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "var/lib/govless/state.db", "opt/govless/config.json", "etc/govless/bot.env", "root/.govless_credentials"):
            tf.add(os.path.join(stage_src, rel), arcname=rel)

    # R2-02: If x-ui fails to boot active after restore, restore_govless rolls back ALL files and returns 1
    r_boot_fail = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_p!r}; NGINX_SITE_CONF={ng_avail!r}; NGINX_SITE_LINK={ng_en!r}
        sleep() {{ return 0; }}
        nginx() {{ return 0; }}
        systemctl() {{
            if [ "${{1:-}}" = "is-active" ] && [ "${{3:-}}" = "x-ui" ]; then
                return 1
            fi
            return 0
        }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True)
    assert r_boot_fail.returncode == 1, f"expected rc=1 when x-ui fails to boot: {r_boot_fail.stdout} {r_boot_fail.stderr}"
    cx = sqlite3.connect(xui_db)
    assert cx.execute("SELECT value FROM settings WHERE key='marker'").fetchone()[0] == "LIVE_ORIG"
    cx.close()
    assert json.load(open(cfg_p))["mode"] == "lite", "config.json was not rolled back!"
    assert "orig_tok" in open(bot_env).read(), "bot.env was not rolled back!"
    assert "orig_admin" in open(creds_p).read(), ".govless_credentials was not rolled back!"

    # R2-03 + U26-SEC-01: Pro restore over stale nginx config regenerates vhost for new.example.com, sets 0750/0660, retires IP cert, enables nginx
    open(ng_avail, "w").write("server { server_name stale.example.com; }\n")
    pro_svc_log = os.path.join(td, "pro_restore_svc.log")
    r_pro_ok = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_p!r}; NGINX_SITE_CONF={ng_avail!r}; NGINX_SITE_LINK={ng_en!r}
        sleep() {{ return 0; }}
        nginx() {{ return 0; }}
        _retire_acme_ip_cert() {{ echo "RETIRE_IP:$1" >> {pro_svc_log!r}; return 0; }}
        generate_nginx_pro_config() {{ printf 'server {{ server_name %s; }}\\n' "$1" > "$NGINX_SITE_CONF"; ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"; }}
        systemctl() {{ echo "$*" >> {pro_svc_log!r}; return 0; }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True, check=True)
    assert "new.example.com" in open(ng_avail).read(), open(ng_avail).read()
    pro_calls = open(pro_svc_log).read()
    assert "RETIRE_IP:198.51.100.10" in pro_calls, pro_calls
    assert "enable --now nginx" in pro_calls, pro_calls
    assert (os.stat(os.path.dirname(state_db)).st_mode & 0o777) == 0o750, oct(os.stat(os.path.dirname(state_db)).st_mode)
    assert (os.stat(state_db).st_mode & 0o777) == 0o660, oct(os.stat(state_db).st_mode)

    # R2-03: Lite restore over Pro tears down Lite nginx and re-enables webapp-frontend + cloudflared units
    lite_src = os.path.join(td, "lite_src")
    os.makedirs(os.path.join(lite_src, "opt/govless"), exist_ok=True)
    open(os.path.join(lite_src, "opt/govless/config.json"), "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.10"}))
    lite_tgz = os.path.join(td, "valid_lite.tgz")
    with tarfile.open(lite_tgz, "w:gz") as tf:
        tf.add(os.path.join(lite_src, "opt/govless/config.json"), arcname="opt/govless/config.json")
    fake_cf = os.path.join(td, "cloudflared")
    open(fake_cf, "w").write("#!/bin/sh\nexit 0\n"); os.chmod(fake_cf, 0o755)
    os.makedirs(os.path.join(rroot, "etc/systemd/system"), exist_ok=True)
    open(os.path.join(rroot, "etc/systemd/system/webapp-frontend.service"), "w").write("[Unit]\n")
    lite_svc_log = os.path.join(td, "lite_restore_svc.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_CLOUDFLARED_BIN={fake_cf!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_p!r}; NGINX_SITE_CONF={ng_avail!r}; NGINX_SITE_LINK={ng_en!r}
        sleep() {{ return 0; }}
        teardown_lite_nginx() {{ echo "TEARDOWN_LITE_NGINX" >> {lite_svc_log!r}; return 0; }}
        systemctl() {{ echo "$*" >> {lite_svc_log!r}; return 0; }}
        restore_govless {lite_tgz!r}
    """], capture_output=True, text=True, check=True)
    lite_calls = open(lite_svc_log).read()
    assert "TEARDOWN_LITE_NGINX" in lite_calls, lite_calls
    assert "webapp-frontend.service" in lite_calls and "cloudflared-quick.service" in lite_calls and "tunnel-health.timer" in lite_calls, lite_calls

# 3. R2-05: Symlink-to-regular-file laundering blocked in _tpl_pick_index_dir & download_custom_git_template
with tempfile.TemporaryDirectory() as td:
    secret_file = os.path.join(td, "secret_config.json")
    open(secret_file, "w").write("<html><body>" + ("TOP_SECRET_CONFIG_TOKEN " * 30) + "</body></html>")
    secret_dir = os.path.join(td, "secret_dir")
    os.makedirs(secret_dir)
    open(os.path.join(secret_dir, "index.html"), "w").write("<html><body>" + ("SECRET_DIR_INDEX " * 30) + "</body></html>")

    probe_dir = os.path.join(td, "probe")
    os.makedirs(probe_dir)
    os.symlink(secret_file, os.path.join(probe_dir, "home.html"))
    r_pick = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/templates_catalog.sh
        _tpl_pick_index_dir {probe_dir!r}
    """], capture_output=True, text=True)
    assert r_pick.returncode != 0 and not os.path.exists(os.path.join(probe_dir, "index.html")), "symlink home.html was dereferenced!"

    for mode_case in ("home_link", "dist_link"):
        out_cache = os.path.join(td, f"cache_{mode_case}")
        os.makedirs(out_cache)
        fake_bin = os.path.join(td, f"bin_{mode_case}")
        os.makedirs(fake_bin)
        git_mock = os.path.join(fake_bin, "git")
        with open(git_mock, "w") as gf:
            gf.write(f"""#!/bin/bash
dest="${{@: -1}}"
mkdir -p "$dest/.git"
if [ {mode_case!r} = "home_link" ]; then
    ln -s {secret_file!r} "$dest/home.html"
else
    ln -s {secret_dir!r} "$dest/dist"
fi
exit 0
""")
        os.chmod(git_mock, 0o755)
        r_dl = subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            PATH="{fake_bin}:$PATH"
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/templates_catalog.sh
            download_custom_git_template "https://example.com/evil/repo.git" {out_cache!r}
        """], capture_output=True, text=True)
        assert r_dl.returncode != 0, f"{mode_case} should have failed!"
        for root_d, _, files in os.walk(out_cache):
            for fn in files:
                content = open(os.path.join(root_d, fn), errors="ignore").read()
                assert "TOP_SECRET_CONFIG_TOKEN" not in content and "SECRET_DIR_INDEX" not in content

# 4. R2-07: remove_everything guards WEBSITE_ROOT on .govless-owned, checks conf.d/*.conf, and uses --plain for govless-awg@*
with tempfile.TemporaryDirectory() as td:
    foreign_www = os.path.join(td, "foreign_www")
    os.makedirs(foreign_www)
    open(os.path.join(foreign_www, "index.html"), "w").write("NEIGHBOR_WEBSITE")
    owned_www = os.path.join(td, "owned_www")
    os.makedirs(owned_www)
    open(os.path.join(owned_www, "index.html"), "w").write("GOVLESS_STUB")
    open(os.path.join(owned_www, ".govless-owned"), "w").write("")
    ng_dir = os.path.join(td, "nginx")
    os.makedirs(os.path.join(ng_dir, "sites-enabled"))
    os.makedirs(os.path.join(ng_dir, "conf.d"))
    open(os.path.join(ng_dir, "conf.d/default.conf"), "w").write("# default")

    r_vhost = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        GOVLESS_NGINX_DIR={ng_dir!r}
        _nginx_has_other_vhosts && echo "HAS_DEFAULT_FALSE_POS" || echo "DEFAULT_IGNORED"
        echo "server {{}}" > "{ng_dir}/conf.d/kaskad-neighbor.conf"
        _nginx_has_other_vhosts && echo "CONF_D_DETECTED" || echo "CONF_D_MISSED"
    """], capture_output=True, text=True, check=True)
    assert "DEFAULT_IGNORED" in r_vhost.stdout and "CONF_D_DETECTED" in r_vhost.stdout, r_vhost.stdout

    xui_src = open("lib/xui.sh", encoding="utf-8").read()
    rm_everything_body = xui_src.split("remove_everything() {", 1)[1].split("\n}\n", 1)[0]
    assert 'if [ -f "${WEBSITE_ROOT}/.govless-owned" ]; then' in rm_everything_body, "remove_everything must check .govless-owned"
    assert "list-units --all --plain --no-legend 'govless-awg@*.service'" in rm_everything_body, "remove_everything must pass --plain"
    assert "_nginx_has_other_vhosts" in rm_everything_body

# 5. R2-08: obtain_ssl_certificate & setup_pro_website preserve live domainA cover site & nginx vhost on ACME failure
with tempfile.TemporaryDirectory() as td:
    www_p = os.path.join(td, "www")
    os.makedirs(www_p)
    open(os.path.join(www_p, "index.html"), "w").write("LIVE_DOMAIN_A_COVER")
    ng_avail_dir = os.path.join(td, "sites-available")
    ng_en_dir = os.path.join(td, "sites-enabled")
    os.makedirs(ng_avail_dir); os.makedirs(ng_en_dir)
    ng_conf = os.path.join(ng_avail_dir, "govless")
    ng_link = os.path.join(ng_en_dir, "govless")
    open(ng_conf, "w").write("# goVLESS Pro\nserver { server_name domainA.example.com; }\n")
    os.symlink(ng_conf, ng_link)
    new_tpl = os.path.join(td, "new_tpl")
    os.makedirs(new_tpl)
    open(os.path.join(new_tpl, "index.html"), "w").write("NEW_DOMAIN_B_TEMPLATE")
    acme_log = os.path.join(td, "acme_svc.log")

    r_acme_fail = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        WEBSITE_ROOT={www_p!r}; NGINX_SITE_CONF={ng_conf!r}; NGINX_SITE_LINK={ng_link!r}
        GOVLESS_NGINX_DIR={td!r}
        run_with_spinner() {{ shift; "$@"; }}
        install_nginx() {{ return 0; }}
        install_certbot() {{ return 0; }}
        generate_nginx_temp_config() {{ printf '# goVLESS — temporary config for SSL certificate\\nserver {{ server_name %s; }}\\n' "$1" > "$NGINX_SITE_CONF"; ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"; }}
        sleep() {{ return 0; }}
        certbot() {{ return 1; }}
        systemctl() {{
            echo "$*" >> {acme_log!r}
            [ "${{1:-}}" = "is-active" ] && return 0
            return 0
        }}
        setup_pro_website "domainB.example.com" {new_tpl!r} "admin@example.com"
    """], capture_output=True, text=True)
    assert r_acme_fail.returncode != 0
    assert open(os.path.join(www_p, "index.html")).read() == "LIVE_DOMAIN_A_COVER", "cover site overwritten before ACME!"
    assert "domainA.example.com" in open(ng_conf).read(), f"live domainA nginx config lost: {open(ng_conf).read()}"
    assert os.path.islink(ng_link), "domainA sites-enabled symlink lost!"
    acme_calls = open(acme_log).read()
    assert "stop nginx" not in acme_calls and "reload nginx" in acme_calls, acme_calls

# 6. R2-09: show_user_link_choice non-TTY stdin preservation + PTY EOF clean exit under set -u
r_notty = subprocess.run(
    ["bash", "-c", """
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        qr_print() { return 0; }
        show_user_link_choice "alice" "vless://u@example.com:443#alice" "https://example.com:2096/sub/alice" >/dev/null
        IFS= read -r next_line
        printf "NEXT=%s" "$next_line"
    """],
    input="CALLER_PIPED_CMD\n",
    capture_output=True,
    text=True,
    start_new_session=True,
    timeout=5,
    check=True,
)
assert r_notty.stdout == "NEXT=CALLER_PIPED_CMD", f"non-TTY show_user_link_choice failed or stole stdin: {r_notty.stdout} {r_notty.stderr}"

import select
import time

master_fd, slave_fd = pty.openpty()
try:
    def _ctty_setup():
        os.setsid()
        fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

    proc_pty = subprocess.Popen(
        ["bash", "-c", """
            trap "" HUP
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
            qr_print() { return 0; }
            show_user_link_choice "alice" "vless://u@example.com:443#alice" "https://example.com:2096/sub/alice"
            printf "PTY_EOF_CLEAN"
        """],
        stdin=slave_fd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=_ctty_setup,
        close_fds=True,
    )
    os.close(slave_fd)
    slave_fd = -1

    err_fd = proc_pty.stderr.fileno()
    out_fd = proc_pty.stdout.fileno()
    err_buf = bytearray()
    out_buf = bytearray()
    prompt_tok = "▸ ".encode("utf-8")

    def _pump_until(pred, timeout_s=5.0):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if pred():
                return True
            rlist, _, _ = select.select([master_fd, err_fd, out_fd], [], [], 0.05)
            for rfd in rlist:
                try:
                    chunk = os.read(rfd, 4096)
                except OSError:
                    chunk = b""
                if rfd == err_fd and chunk:
                    err_buf.extend(chunk)
                elif rfd == out_fd and chunk:
                    out_buf.extend(chunk)
        return pred()

    assert _pump_until(lambda: prompt_tok in err_buf), f"initial PTY prompt not seen: {bytes(err_buf)!r}"
    os.write(master_fd, b"9\n")
    assert _pump_until(
        lambda: b"Invalid choice" in err_buf and err_buf.count(prompt_tok) >= 2
    ), f"retry prompt after invalid choice not seen: {bytes(err_buf)!r}"
    # Close master_fd after trap "" HUP is active and second read prompt is waiting so /dev/tty delivers deterministic EOF
    os.close(master_fd)
    master_fd = -1
    proc_pty.wait(timeout=5)
    out_b = bytes(out_buf) + proc_pty.stdout.read()
    err_b = bytes(err_buf) + proc_pty.stderr.read()
    assert proc_pty.returncode == 0 and b"PTY_EOF_CLEAN" in out_b, (proc_pty.returncode, out_b, err_b)
finally:
    if slave_fd >= 0:
        os.close(slave_fd)
    if master_fd >= 0:
        os.close(master_fd)

# 7. R2-13: mode_switch_restore_inbound_snapshot purges newly-committed port-443 rows under 3X-UI v3.12 UNIQUE port index
with tempfile.TemporaryDirectory() as td:
    db_ms = os.path.join(td, "ms_unique.db")
    c0 = sqlite3.connect(db_ms)
    c0.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, enable INTEGER, settings TEXT, stream_settings TEXT)")
    c0.execute("CREATE UNIQUE INDEX idx_inbounds_port ON inbounds(port)")
    c0.execute("CREATE TABLE client_inbounds(id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER, inbound_id INTEGER)")
    c0.execute("INSERT INTO inbounds VALUES(1, 443, 1, '{\"clients\":[{\"id\":\"u1\",\"email\":\"a\"}]}', '{\"network\":\"tcp\",\"security\":\"reality\"}')")
    c0.execute("INSERT INTO client_inbounds VALUES(1, 1, 1)")
    c0.commit(); c0.close()

    rt_ms_u = os.path.join(td, "rt_ms_unique")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        export GOVLESS_RUNTIME_DIR={rt_ms_u!r}
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh; source lib/website.sh; source lib/mode_switch.sh
        XUI_DB={db_ms!r}
        mode_switch_snapshot_inbound 1
    """], check=True)
    c0 = sqlite3.connect(db_ms)
    c0.execute("DELETE FROM inbounds WHERE id=1")
    c0.execute("INSERT INTO inbounds VALUES(2, 443, 1, '{}', '{}')")
    c0.execute("INSERT INTO client_inbounds VALUES(2, 1, 2)")
    c0.commit(); c0.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        export GOVLESS_RUNTIME_DIR={rt_ms_u!r}
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh; source lib/website.sh; source lib/mode_switch.sh
        XUI_DB={db_ms!r}
        systemctl() {{ return 0; }}
        API_BASE="" mode_switch_restore_inbound_snapshot
    """], check=True)
    c0 = sqlite3.connect(db_ms)
    rows_ms = c0.execute("SELECT id, port FROM inbounds").fetchall()
    ci_ms = c0.execute("SELECT inbound_id FROM client_inbounds").fetchall()
    c0.close()
    assert rows_ms == [(1, 443)], f"expected only restored inbound 1 on port 443, got {rows_ms}"
    assert (2,) not in ci_ms, f"stale client_inbounds for failed inbound 2 remained: {ci_ms}"

# 8. R2-15, R2-18 (Bash), and R2-19: config_set before regenerate_links_from_db, IPv6 + URL-encoding + xhttp host, and quiet install_phase_a
gov_src = open("govless.sh", encoding="utf-8").read()
for fn_name in ("install_lite", "install_pro"):
    fn_body = gov_src.split(f"{fn_name}() {{", 1)[1].split("\n}\n", 1)[0]
    code_lines = "\n".join(ln for ln in fn_body.splitlines() if not ln.lstrip().startswith("#"))
    pos_cfg = code_lines.index('config_set "fingerprint" "$XUI_FP"')
    pos_reg = code_lines.index("regenerate_links_from_db")
    assert pos_cfg < pos_reg, f"{fn_name} must persist config_set before regenerate_links_from_db (R2-15)"
assert "GOVLESS_QUIET=1 bot_install_phasea --quiet" in gov_src, "maybe_sync_version must run install_phase_a.sh quietly (R2-19)"
ipa_src = open("phase-a/systemd/install/install_phase_a.sh", encoding="utf-8").read()
assert '[ "$QUIET" != "1" ]' in ipa_src and "--quiet|-q) QUIET=1" in ipa_src, "install_phase_a.sh missing --quiet / GOVLESS_QUIET guard (R2-19)"
icf_src = open("phase-a/systemd/install/install_cloudflared.sh", encoding="utf-8").read()
assert "https://pkg.cloudflare.com/cloudflared any main" in icf_src and "_cleanup_cloudflared_apt_repo" in icf_src, "install_cloudflared.sh must use suite 'any' and clean up broken cloudflared.list on failure (U26-01)"
assert "/etc/apt/sources.list.d/cloudflared.list" in rm_everything_body, "remove_everything must clean up cloudflared.list (U26-01)"

with tempfile.TemporaryDirectory() as td:
    db_v6 = os.path.join(td, "v6.db")
    cfg_v6 = os.path.join(td, "cfg_v6.json")
    out_l = os.path.join(td, "links.json")
    out_u = os.path.join(td, "users.json")
    out_s = os.path.join(td, "subs.json")
    open(cfg_v6, "w").write(json.dumps({"mode": "lite", "server_ip": "2606:4700:4700::1111", "fingerprint": "safari"}))
    c0 = sqlite3.connect(db_v6)
    c0.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, settings TEXT, stream_settings TEXT, port INTEGER, enable INTEGER, protocol TEXT)")
    c0.execute(
        "INSERT INTO inbounds VALUES(1, ?, ?, 443, 1, 'vless')",
        (
            json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "ipv6_xhttp", "enable": True}]}),
            json.dumps({
                "network": "xhttp",
                "security": "reality",
                "realitySettings": {
                    "serverNames": ["www.icloud.com"],
                    "shortIds": ["01ab"],
                    "settings": {"publicKey": "Ab+Cd/Ef=", "fingerprint": "safari"},
                },
                "xhttpSettings": {"path": "/my path", "mode": "packet-up", "host": "cdn.example.com"},
            }),
        ),
    )
    c0.execute(
        "INSERT INTO inbounds VALUES(2, ?, ?, 8443, 1, 'vless')",
        (
            json.dumps({"clients": [{"id": "22222222-2222-4222-8222-222222222222", "email": "ipv6_grpc", "enable": True}]}),
            json.dumps({
                "network": "grpc",
                "security": "tls",
                "tlsSettings": {"serverName": "sni.example.com", "alpn": ["h2"], "settings": {"fingerprint": "chrome"}},
                "grpcSettings": {"serviceName": "svc/v1+2", "multiMode": True},
            }),
        ),
    )
    c0.commit(); c0.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
        XUI_DB={db_v6!r}; GOVLESS_CONFIG={cfg_v6!r}
        regenerate_links_from_db {out_l!r} {out_u!r} {out_s!r}
    """], check=True)
    gen_links = json.load(open(out_l))
    lx = gen_links["ipv6_xhttp"]
    lg = gen_links["ipv6_grpc"]
    assert "@[2606:4700:4700::1111]:443?" in lx, lx
    assert "pbk=Ab%2BCd%2FEf%3D" in lx, lx
    assert "path=%2Fmy%20path" in lx and "&host=cdn.example.com" in lx, lx
    assert "@[2606:4700:4700::1111]:8443?" in lg and "serviceName=svc%2Fv1%2B2" in lg, lg
PY
pass "Round-2 Bash Slice A1 + Slice A2 fixes: R2-01..05, R2-07..09, R2-13, R2-15, R2-18, R2-19"

# ── v1.5.4: /usr/bin/x-ui credential sync hook + x-ui.db bcrypt verification ──
python3 - <<'PY' || fail "v1.5.4 x-ui credential sync & bcrypt verification suite failed"
import http.server
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.parse

sys.path.insert(0, "lib")
import keyinstall as ki
import xui_cred_sync as xcs

# 1. Version parity (1.5.10) & i18n check
common_sh = open("lib/common.sh", encoding="utf-8").read()
gopack = json.load(open("gopack.json", encoding="utf-8"))
methods_py = open("phase-a/govlessctl/methods.py", encoding="utf-8").read()
assert 'GOVLESS_VERSION="1.5.10"' in common_sh
assert gopack["version"] == "1.5.10"
assert 'VERSION = "1.5.10"' in methods_py
for lang in ("ru", "en"):
    lang_txt = open(f"lib/lang/{lang}.sh", encoding="utf-8").read()
    assert "I18N[creds_pass_changed_in_xui]=" in lang_txt
    assert "I18N[creds_pass_sync_hint]=" in lang_txt

def _make_bcrypt_2a(pw: str) -> str:
    try:
        h = ki.bcrypt_hash(pw)
        return "$2a$" + h[4:]
    except Exception:
        pass
    try:
        import bcrypt as _bc
        h = _bc.hashpw(pw.encode("utf-8"), _bc.gensalt(10)).decode("ascii")
        return "$2a$" + h[4:]
    except Exception:
        pass
    ht = shutil.which("htpasswd") or "/usr/sbin/htpasswd"
    r = subprocess.run([ht, "-nbBi", "-C", "10", "u"], input=pw.encode("utf-8"), capture_output=True, check=True)
    h = r.stdout.decode("ascii").strip().split(":", 1)[1]
    return "$2a$" + h[4:]

with tempfile.TemporaryDirectory() as td:
    xui_dir = os.path.join(td, "x-ui-dir")
    bin_dir = os.path.join(td, "bin")
    os.makedirs(xui_dir); os.makedirs(bin_dir)
    db_p = os.path.join(td, "x-ui.db")
    creds_p = os.path.join(td, "govless_credentials")
    cfg_p = os.path.join(td, "config.json")
    sync_bin = os.path.join(bin_dir, "govless-xui-sync")
    menu_sh = os.path.join(bin_dir, "x-ui")
    alt_sh = os.path.join(xui_dir, "x-ui.sh")
    real_xui_bin = os.path.join(xui_dir, "x-ui")

    with open(cfg_p, "w", encoding="utf-8") as f:
        json.dump({"mode": "pro", "domain": "vpn.example.com", "server_ip": "83.141.86.225"}, f)

    init_pw = "InitPass#154"
    init_hash = _make_bcrypt_2a(init_pw)
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'initadmin', ?)", (init_hash,))
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    cert_mock_p = os.path.join(td, "fullchain.pem")
    key_mock_p = os.path.join(td, "privkey.pem")
    open(cert_mock_p, "w", encoding="utf-8").write("CERT")
    open(key_mock_p, "w", encoding="utf-8").write("KEY")
    con.executemany(
        "INSERT INTO settings VALUES(?, ?)",
        [
            ("webPort", "24218"),
            ("webBasePath", "/initpath/"),
            ("webCertFile", cert_mock_p),
            ("webKeyFile", key_mock_p),
        ],
    )
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, settings TEXT, stream_settings TEXT, enable INTEGER)")
    con.commit()
    con.close()

    with open(creds_p, "w", encoding="utf-8") as f:
        f.write(
            f"USERNAME=initadmin\nPASSWORD={init_pw}\nPORT=24218\nWEB_PATH=/initpath/\n"
            "URL=https://vpn.example.com:24218/initpath/\nMODE=pro\n"
        )
    os.chmod(creds_p, 0o600)

    # Mock /usr/local/x-ui/x-ui binary implementing 3X-UI v3.12 `setting` & `cert`
    helper_hash_py = os.path.join(td, "hash_helper.py")
    with open(helper_hash_py, "w", encoding="utf-8") as f:
        f.write(f"""import os, shutil, sqlite3, subprocess, sys
sys.path.insert(0, {os.path.abspath('lib')!r})
import keyinstall as ki
def mk_hash(pw):
    try:
        h = ki.bcrypt_hash(pw)
        return "$2a$" + h[4:]
    except Exception:
        ht = shutil.which("htpasswd") or "/usr/sbin/htpasswd"
        r = subprocess.run([ht, "-nbBi", "-C", "10", "u"], input=pw.encode("utf-8"), capture_output=True, check=True)
        return "$2a$" + r.stdout.decode("ascii").strip().split(":", 1)[1][4:]

db = os.environ["MOCK_XUI_DB"]
args = sys.argv[1:]
con = sqlite3.connect(db)
if args and args[0] == "setting":
    i = 1
    u = p = port = wb = None
    do_reset = do_show = False
    while i < len(args):
        a = args[i]
        if a == "-username": u = args[i+1]; i += 2
        elif a == "-password": p = args[i+1]; i += 2
        elif a == "-port": port = args[i+1]; i += 2
        elif a == "-webBasePath": wb = args[i+1]; i += 2
        elif a == "-reset": do_reset = True; i += 1
        elif a == "-show": do_show = True; i += 1
        else: i += 1
    if do_show:
        rows = dict(con.execute("SELECT key, value FROM settings").fetchall())
        print(f"port: {{rows.get('webPort', '2053')}}")
        print(f"webBasePath: {{rows.get('webBasePath', '/')}}")
    if do_reset:
        con.execute("DELETE FROM settings")
        con.commit()
        print("Settings successfully reset.")
    if u is not None and p is not None:
        con.execute("UPDATE users SET username=?, password=? WHERE id=1", (u, mk_hash(p)))
        con.commit()
        print("Username and password updated successfully")
    if port is not None:
        con.execute("DELETE FROM settings WHERE key='webPort'")
        con.execute("INSERT INTO settings VALUES('webPort', ?)", (port,))
        con.commit()
        print(f"Port set successfully: {{port}}")
    if wb is not None:
        con.execute("DELETE FROM settings WHERE key='webBasePath'")
        con.execute("INSERT INTO settings VALUES('webBasePath', ?)", (wb,))
        con.commit()
        print("Base URI path set successfully")
con.close()
""")

    with open(real_xui_bin, "w", encoding="utf-8") as f:
        f.write(f"#!/bin/sh\nexec python3 {helper_hash_py!r} \"$@\"\n")
    os.chmod(real_xui_bin, 0o755)

    # Simulated 3X-UI v3.12 /usr/bin/x-ui script (reset_user, reset_webbasepath, set_port, reset_config, update_menu)
    raw_menu_template = f"""#!/bin/bash
xui_folder="${{XUI_MAIN_FOLDER:-{xui_dir}}}"
reset_user() {{
    ${{xui_folder}}/x-ui setting -username "$1" -password "$2" > /dev/null 2>&1
}}
reset_webbasepath() {{
    local settings_output
    settings_output=$("${{xui_folder}}/x-ui" setting -webBasePath "$1" 2>&1)
    grep -Fxq 'Base URI path set successfully' <<< "$settings_output"
}}
set_port() {{
    local output
    output=$(${{xui_folder}}/x-ui setting -port "$1" 2>&1)
    grep -Fxq "Port set successfully: $1" <<< "$output"
}}
reset_config() {{
    ${{xui_folder}}/x-ui setting -reset > /dev/null 2>&1
}}
simulate_self_update() {{
    local tmpf="{menu_sh}.upd.$$"
    cat "$1" > "$tmpf"
    chmod 0755 "$tmpf"
    mv -f "$tmpf" {menu_sh!r}
    exit 0
}}
case "${{1:-}}" in
    sim-reset-user) reset_user "$2" "$3" ;;
    sim-webpath)    reset_webbasepath "$2" ;;
    sim-port)       set_port "$2" ;;
    sim-reset-cfg)  reset_config ;;
    sim-update)     simulate_self_update "$2" ;;
esac
"""
    unhooked_src = os.path.join(td, "upstream_x-ui.sh")
    for dst in (menu_sh, alt_sh, unhooked_src):
        with open(dst, "w", encoding="utf-8") as f:
            f.write(raw_menu_template)
        os.chmod(dst, 0o755)

    env = dict(
        os.environ,
        GOVLESS_XUI_HOOK_TEST="1",
        GOVLESS_XUI_SYNC_BIN=sync_bin,
        GOVLESS_XUI_MENU_SCRIPT=menu_sh,
        XUI_DIR=xui_dir,
        XUI_MAIN_FOLDER=xui_dir,
        XUI_DB=db_p,
        MOCK_XUI_DB=db_p,
        CREDENTIALS_FILE=creds_p,
        GOVLESS_CONFIG=cfg_p,
    )

    # Install hook via lib/xui.sh install_xui_cred_sync_hook
    subprocess.run(
        ["bash", "-c", f"source lib/common.sh; source lib/xui.sh; export XUI_DIR={xui_dir!r}; install_xui_cred_sync_hook"],
        env=env,
        check=True,
    )
    assert os.path.isfile(sync_bin) and os.access(sync_bin, os.X_OK)
    assert xcs.HOOK_BEGIN in open(menu_sh, encoding="utf-8").read()
    assert xcs.HOOK_BEGIN in open(alt_sh, encoding="utf-8").read()

    # 2. Simulate x-ui menu option 7 (reset_user) with $2a$-like tricky password + option 10 (set_port) + option 8 (reset_webbasepath)
    new_pw = "Menu$2a$Chosen!99"
    subprocess.run([menu_sh, "sim-reset-user", "menu_boss", new_pw], env=env, check=True)
    subprocess.run([menu_sh, "sim-port", "31999"], env=env, check=True)
    subprocess.run([menu_sh, "sim-webpath", "/freshbase/"], env=env, check=True)

    parsed_creds = xcs.parse_creds_file(creds_p)
    assert parsed_creds["USERNAME"] == "menu_boss", parsed_creds
    assert parsed_creds["PASSWORD"] == new_pw, parsed_creds
    assert parsed_creds["PORT"] == "31999", parsed_creds
    assert parsed_creds["WEB_PATH"] == "/freshbase/", parsed_creds
    assert parsed_creds["URL"] == "https://vpn.example.com:31999/freshbase/", parsed_creds
    assert (os.stat(creds_p).st_mode & 0o777) == 0o600

    # Verify load_credentials & show_credentials print the new username + new password + updated URL
    r_show = subprocess.run(
        [
            "bash",
            "-c",
            "source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh; "
            f"XUI_DB={db_p!r}; CREDENTIALS_FILE={creds_p!r}; GOVLESS_CONFIG={cfg_p!r}; "
            "load_credentials; printf 'VALID=%s\\n' \"$XUI_PASS_VALID\"; show_credentials",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "VALID=true" in r_show.stdout, r_show.stdout
    assert "menu_boss" in r_show.stdout and new_pw in r_show.stdout, r_show.stdout
    assert "https://vpn.example.com:31999/freshbase/" in r_show.stdout, r_show.stdout

    # 3. Simulate CLI `x-ui setting -username cli_op -password ...` AND self-overwrite (`x-ui -> 4` update_menu)
    cli_pw = "CliDirectPass_77"
    subprocess.run([menu_sh, "setting", "-username", "cli_op", "-password", cli_pw], env=env, check=True)
    assert xcs.parse_creds_file(creds_p)["USERNAME"] == "cli_op"
    assert xcs.parse_creds_file(creds_p)["PASSWORD"] == cli_pw

    subprocess.run([menu_sh, "sim-update", unhooked_src], env=env, check=True)
    assert xcs.HOOK_BEGIN in open(menu_sh, encoding="utf-8").read(), "EXIT trap must re-hook /usr/bin/x-ui after update_menu overwrite"

    # 4. Simulate `x-ui -> 9` (reset_config -> `x-ui setting -reset`): preserves username & password, resets port=2053, path=/, scheme=http
    subprocess.run([menu_sh, "sim-reset-cfg"], env=env, check=True)
    post_reset = xcs.parse_creds_file(creds_p)
    assert post_reset["USERNAME"] == "cli_op" and post_reset["PASSWORD"] == cli_pw, post_reset
    assert post_reset["PORT"] == "2053" and post_reset["WEB_PATH"] == "/", post_reset
    assert post_reset["URL"] == "http://vpn.example.com:2053/", post_reset

    # 5. Simulate live api_login in an already-open govless shell after x-ui rotates credentials on disk
    login_state = {"user": "cli_op", "pass": cli_pw}
    class _LoginHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a): pass
        def do_GET(self):
            if self.path.endswith("/csrf-token"):
                self.send_response(200)
                self.send_header("Set-Cookie", "3x-ui=sess1; Path=/")
                self.end_headers()
                self.wfile.write(b'{"success":true,"obj":"tok154"}')
            else:
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            form = urllib.parse.parse_qs(self.rfile.read(ln).decode("utf-8"))
            ok = (form.get("username", [""])[0] == login_state["user"] and form.get("password", [""])[0] == login_state["pass"])
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({"success": ok}).encode("utf-8"))

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _LoginHandler)
    srv_port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        subprocess.run([menu_sh, "sim-port", str(srv_port)], env=env, check=True)
        rot_pw = "RotatedIn2ndTerm!"
        r_live_login = subprocess.run(
            [
                "bash",
                "-c",
                f"""
                set -euo pipefail
                source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
                XUI_DB={db_p!r}; CREDENTIALS_FILE={creds_p!r}; GOVLESS_CONFIG={cfg_p!r}
                load_credentials
                setup_api_base
                # Now another terminal runs `x-ui` to rotate login+password while this shell is open:
                {menu_sh!r} sim-reset-user live_term2 {rot_pw!r}
                api_login {os.path.join(td, 'c.jar')!r}
                printf 'AFTER_LOGIN=%s|%s\\n' "$XUI_USER" "$XUI_PASS"
                """,
            ],
            env=dict(env),
            capture_output=True,
            text=True,
        )
        # Update server expectation right before testing: run synchronously in two steps for determinism
    finally:
        pass

    # Deterministic 2-step shell test with server expecting rotated pair:
    login_state["user"] = "live_term2"
    login_state["pass"] = "RotatedSync!2"
    # Reset back to cli_op first so shell loads old creds, then external x-ui rotates to live_term2
    subprocess.run([menu_sh, "sim-reset-user", "cli_op", cli_pw], env=env, check=True)
    r_live_det = subprocess.run(
        [
            "bash",
            "-c",
            f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            XUI_DB={db_p!r}; CREDENTIALS_FILE={creds_p!r}; GOVLESS_CONFIG={cfg_p!r}
            load_credentials
            setup_api_base
            {menu_sh!r} sim-reset-user live_term2 'RotatedSync!2'
            api_login {os.path.join(td, 'c2.jar')!r}
            printf 'RELOADED=%s|%s\\n' "$XUI_USER" "$XUI_PASS"
            """,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    srv.shutdown()
    assert "RELOADED=live_term2|RotatedSync!2" in r_live_det.stdout, r_live_det.stdout + r_live_det.stderr

    # 6. Simulate direct browser Web UI password change in x-ui.db (bypassing /usr/bin/x-ui)
    webui_pw = "BrowserOnlySecret#88"
    con = sqlite3.connect(db_p)
    con.execute("UPDATE users SET username=?, password=? WHERE id=1", ("webui_admin", _make_bcrypt_2a(webui_pw)))
    con.commit()
    con.close()

    for lang_code, expected_fragment in (
        ("en", 'changed in 3X-UI — set again via x-ui → 7 "Reset Username & Password"'),
        ("ru", "изменён в 3X-UI — задайте заново через x-ui → 7 «Reset Username & Password»"),
    ):
        r_stale = subprocess.run(
            [
                "bash",
                "-c",
                f"source lib/common.sh; source lib/i18n.sh; load_language {lang_code}; source lib/xui.sh; source lib/xui_api.sh; "
                f"XUI_DB={db_p!r}; CREDENTIALS_FILE={creds_p!r}; GOVLESS_CONFIG={cfg_p!r}; "
                "load_credentials; printf 'VALID=%s\\n' \"$XUI_PASS_VALID\"; show_credentials",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "VALID=false" in r_stale.stdout, r_stale.stdout
        assert "webui_admin" in r_stale.stdout, r_stale.stdout
        assert expected_fragment in r_stale.stdout, r_stale.stdout
        assert "RotatedSync!2" not in r_stale.stdout, "must NEVER print dead old password after Web UI change"

    # 7. Uninstall hook cleans up helper binary and unhooks scripts
    subprocess.run(
        ["bash", "-c", f"source lib/common.sh; source lib/xui.sh; export XUI_DIR={xui_dir!r}; uninstall_xui_cred_sync_hook"],
        env=env,
        check=True,
    )
    assert not os.path.exists(sync_bin)
    assert xcs.HOOK_BEGIN not in open(menu_sh, encoding="utf-8").read()
PY
pass "v1.5.4: /usr/bin/x-ui automatic credential sync hook + honest x-ui.db bcrypt verification"

# ═══════════════════════════════════════════════════════════════════════
# Round-3 Core Bash / Python Regressions (B-1..3, S-1..5, KD-*, TLS-1..2,
# G-1..4, K-1..3, GC-*, BW-B1/S4/S13/N13/N14/Nit1/2/5, N-1..4, U26-1, LEG-1)
# ═══════════════════════════════════════════════════════════════════════
python3 - <<'PY' || fail "Round-3 core bash/python regressions failed"
import importlib.util, json, os, re, sqlite3, subprocess, tarfile, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = os.getcwd()

# 1. RU/EN 1:1 key parity + RU_DOMAINS free of VK-ASN domains and duplicates (G-1)
ru_keys = set(re.findall(r'^I18N\[([^\]]+)\]=', open("lib/lang/ru.sh", encoding="utf-8").read(), re.M))
en_keys = set(re.findall(r'^I18N\[([^\]]+)\]=', open("lib/lang/en.sh", encoding="utf-8").read(), re.M))
assert ru_keys == en_keys, f"RU/EN mismatch: {ru_keys - en_keys} / {en_keys - ru_keys}"

r_dom = subprocess.run(
    ["bash", "-c", 'source lib/common.sh; source lib/reality_domains.sh; printf "%s\\n" "${RU_DOMAINS[@]}"'],
    capture_output=True, text=True, check=True,
)
ru_doms = [d.strip() for d in r_dom.stdout.splitlines() if d.strip()]
for forbidden in ("ok.ru", "uchi.ru", "vk.com", "dzen.ru"):
    assert forbidden not in ru_doms, f"VK-ASN domain {forbidden} still in RU_DOMAINS"
assert len(ru_doms) == len(set(ru_doms)), "duplicate domain in RU_DOMAINS"

# 2. Panel bind host, webDomain Host header, and non-destructive login recovery (B-1, B-2, GC-03, S-4)
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    creds_p = os.path.join(td, ".creds")
    open(cfg_p, "w").write('{"mode":"lite","server_ip":"198.51.100.10"}\n')
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, enable INTEGER, protocol TEXT, remark TEXT, settings TEXT, stream_settings TEXT)")
    con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO users(username, password) VALUES ('adm', 'pw1')")
    con.commit()

    for wl_val, expect_host in (("", "127.0.0.1"), ("0.0.0.0", "127.0.0.1"), ("::", "127.0.0.1"), ("::1", "[::1]"), ("2001:db8::5", "[2001:db8::5]"), ("10.0.0.9", "10.0.0.9")):
        con.execute("DELETE FROM settings WHERE key='webListen'")
        if wl_val:
            con.execute("INSERT INTO settings(key, value) VALUES ('webListen', ?)", (wl_val,))
        con.commit()
        r = subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui_api.sh; XUI_DB={db_p!r}; _xui_api_listen_host"], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == expect_host, f"webListen={wl_val!r} -> {r.stdout!r} != {expect_host!r}"

    # webDomain emits Host header in _api_cfg
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('webDomain', 'panel.example.com')")
    con.commit()
    r_cfg = subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui_api.sh; XUI_DB={db_p!r}; _api_cfg 'https://127.0.0.1:2053/p/login'"], capture_output=True, text=True, check=True)
    assert 'header = "Host: panel.example.com"' in r_cfg.stdout, r_cfg.stdout

    # api_login_or_recover_safe refuses recover_panel_login on HTTP 000, on 2FA=true, and on XUI_PASS_VALID=false
    r_unreach = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_p!r}; GOVLESS_NONINTERACTIVE=1
        api_login_with_retry() {{ LAST_API_LOGIN_HTTP_CODE=000; return 1; }}
        recover_panel_login() {{ echo "RECOVER_MUST_NOT_RUN"; return 0; }}
        api_login_or_recover_safe {os.path.join(td, 'c.txt')!r} 1
    """], capture_output=True, text=True)
    assert r_unreach.returncode != 0 and "RECOVER_MUST_NOT_RUN" not in (r_unreach.stdout + r_unreach.stderr)

    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('twoFactorEnable', 'true')")
    con.commit()
    r_2fa = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_p!r}; GOVLESS_NONINTERACTIVE=1
        api_login_with_retry() {{ LAST_API_LOGIN_HTTP_CODE=200; return 1; }}
        recover_panel_login() {{ echo "RECOVER_MUST_NOT_RUN"; return 0; }}
        api_login_or_recover_safe {os.path.join(td, 'c.txt')!r} 1
    """], capture_output=True, text=True)
    assert r_2fa.returncode != 0 and "RECOVER_MUST_NOT_RUN" not in (r_2fa.stdout + r_2fa.stderr)

    con.execute("DELETE FROM settings WHERE key='twoFactorEnable'")
    con.commit()
    r_stale_pw = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_p!r}; GOVLESS_NONINTERACTIVE=1; XUI_PASS_VALID=false
        api_login_with_retry() {{ LAST_API_LOGIN_HTTP_CODE=200; return 1; }}
        recover_panel_login() {{ echo "RECOVER_MUST_NOT_RUN"; return 0; }}
        api_login_or_recover_safe {os.path.join(td, 'c.txt')!r} 1
    """], capture_output=True, text=True)
    assert r_stale_pw.returncode != 0 and "RECOVER_MUST_NOT_RUN" not in (r_stale_pw.stdout + r_stale_pw.stderr)

    # S-4: full x-ui.db with empty webCertFile saves http:// and show_credentials prints HTTP warning + ssh -L for loopback webListen
    con.execute("DELETE FROM settings")
    con.execute("INSERT INTO settings(key, value) VALUES ('webListen', '127.0.0.1')")
    con.commit()
    con.close()
    r_http = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
        XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; CREDENTIALS_FILE={creds_p!r}
        get_server_ip() {{ echo "198.51.100.10"; }}
        XUI_USER=adm; XUI_PASS=pw1; XUI_PORT=2053; XUI_WEB_PATH=/
        save_credentials
        cat {creds_p!r}
        show_credentials
    """], capture_output=True, text=True, check=True)
    assert "URL=http://" in r_http.stdout, r_http.stdout
    assert "ssh -L 2053:127.0.0.1:2053 root@198.51.100.10" in r_http.stdout, r_http.stdout
    assert "plain HTTP" in r_http.stdout, r_http.stdout

# 3. UFW reconciliation (B-3/XUI-1) — never enables UFW, skips loopback & disabled subPort
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    ufw_log = os.path.join(td, "ufw.log")
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    open(cfg_p, "w").write('{"mode":"pro"}\n')
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO settings(key,value) VALUES(?,?)", [
        ("webPort", "24444"), ("webListen", ""), ("subEnable", "true"), ("subPort", "35555"), ("subListen", "127.0.0.1"),
    ])
    con.commit(); con.close()
    ufw_sh = os.path.join(fake_bin, "ufw")
    open(ufw_sh, "w").write(f'#!/bin/bash\nif [ "$1" = "status" ]; then echo "Status: active"; exit 0; fi\necho "$*" >> {ufw_log!r}\n')
    os.chmod(ufw_sh, 0o755)
    env = dict(os.environ, PATH=fake_bin + ":" + os.environ["PATH"])
    subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui.sh; XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; reconcile_ufw_ports"], env=env, check=True)
    lines = open(ufw_log).read().splitlines()
    assert "allow 443/tcp" in lines and "allow 80/tcp" in lines and "allow 24444/tcp" in lines, lines
    assert "allow 35555/tcp" not in lines, f"loopback subListen must not be opened in UFW: {lines}"
    assert not any("enable" in ln for ln in lines), f"reconcile_ufw_ports must never enable ufw: {lines}"

# 4. configure_sub_server (KD-B2, S-1, GC-06) + regenerate_links_from_db (KD-S2, KD-S11, N-3)
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    open(cfg_p, "w").write('{"mode":"lite","server_ip":"198.51.100.10","fingerprint":"safari"}\n')
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, enable INTEGER, protocol TEXT, remark TEXT, settings TEXT, stream_settings TEXT)")
    con.execute("INSERT INTO settings(key,value) VALUES('subEnable','true'),('subPort','41111'),('subPath','/mysub/')")
    con.commit(); con.close()

    # Lite without cert -> disables plain-HTTP sub server, preserves live subPort/subPath and syncs config.json
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}
        configure_sub_server lite "" >/dev/null
    """], check=True)
    con = sqlite3.connect(db_p)
    smap = dict(con.execute("SELECT key,value FROM settings").fetchall())
    assert smap["subEnable"] == "false", smap
    assert smap["subPort"] == "41111" and smap["subPath"] == "/mysub/", smap
    cfg_after = json.load(open(cfg_p))
    assert str(cfg_after["sub_port"]) == "41111" and cfg_after["sub_path"] == "/mysub/", cfg_after

    # regenerate_links_from_db: Reality spiderX + serverName, gRPC mode=gun + authority, subEnable=false omits subs, subURI/subPath='/' works
    stream_r = {
        "network": "grpc", "security": "reality",
        "realitySettings": {"serverNames": ["a.example.com"], "shortIds": ["abcd"],
                            "settings": {"publicKey": "pbk123", "fingerprint": "firefox", "serverName": "override.example.com", "spiderX": "/custom"}},
        "grpcSettings": {"serviceName": "svc1", "multiMode": False, "authority": "auth.example.com"},
    }
    clients_r = [{"id": "11111111-1111-4111-8111-111111111111", "email": "bob", "subId": "sub_bob", "enable": True}]
    con.execute("INSERT INTO inbounds(id,port,enable,protocol,remark,settings,stream_settings) VALUES(1,8443,1,'vless','govless',?,?)",
                (json.dumps({"clients": clients_r}), json.dumps(stream_r)))
    con.commit()
    out_l, out_u, out_s = os.path.join(td, "l.json"), os.path.join(td, "u.json"), os.path.join(td, "s.json")
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}
        regenerate_links_from_db {out_l!r} {out_u!r} {out_s!r}
    """], check=True)
    lnk = json.load(open(out_l))["bob"]
    assert ":8443?" in lnk and "sni=override.example.com" in lnk and "spx=%2Fcustom" in lnk, lnk
    assert "mode=gun" in lnk and "mode=single" not in lnk and "authority=auth.example.com" in lnk, lnk
    assert not os.path.exists(out_s), "subEnable=false must omit subs.json"

    # subEnable=true + subPort=443 + subPath='/' + existing cert/key -> omits :443 and avoids '//'
    open(cfg_p, "w").write('{"mode":"pro","domain":"pro.example.com","server_ip":"198.51.100.10"}\n')
    sub_crt = os.path.join(td, "sub_fullchain.pem")
    sub_key = os.path.join(td, "sub_privkey.pem")
    open(sub_crt, "w").write("CERT\n")
    open(sub_key, "w").write("KEY\n")
    con.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", [
        ("subEnable", "true"), ("subPort", "443"), ("subPath", "/"),
        ("subCertFile", sub_crt), ("subKeyFile", sub_key),
    ])
    con.commit()
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}
        regenerate_links_from_db {out_l!r} {out_u!r} {out_s!r}
    """], check=True)
    assert json.load(open(out_s))["bob"] == "https://pro.example.com/sub_bob", json.load(open(out_s))

    # All clients disabled -> regenerate_links_from_db fails cleanly (N-3/KD-N2)
    con.execute("UPDATE inbounds SET settings=? WHERE id=1", (json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "bob", "enable": False}]}),))
    con.commit(); con.close()
    r_empty = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}
        regenerate_links_from_db {out_l!r} {out_u!r} {out_s!r}
    """], capture_output=True, text=True)
    assert r_empty.returncode != 0 and not os.path.exists(out_l)

# 5. Pro XHTTP/gRPC omits fallbacks (GC-01/KD-B1) + _sync_v3_clients_flow dict response (S-3)
with tempfile.TemporaryDirectory() as td:
    open(os.path.join(td, "govless_clients.json"), "w").write('[{"id":"u1","email":"a","flow":""}]')
    r_xhttp = subprocess.run(["bash", "-c", f"""
        export GOVLESS_RUNTIME_DIR={td!r}
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        API_BASE="http://127.0.0.1:1"
        XUI_TRANSPORT=xhttp
        api_create_tls_inbound "pro.example.com" "/c.pem" "/k.pem" {os.path.join(td, 'c.txt')!r} >/dev/null 2>&1 || true
        cat {os.path.join(td, 'govless_payload.json')!r}
    """], capture_output=True, text=True, check=True)
    pay = json.loads(r_xhttp.stdout)
    assert json.loads(pay["settings"])["fallbacks"] == [], pay["settings"]

# 6. TLS-2 + B1-07 _heal_certbot_webroot_renewal migrates standalone -> webroot + backs up .govless.bak + guards foreign/neighbor domains
with tempfile.TemporaryDirectory() as td:
    le_dir = os.path.join(td, "le")
    webroot = os.path.join(td, "certbot")
    ng_dir = os.path.join(td, "nginx")
    cfg_p = os.path.join(td, "config.json")
    os.makedirs(os.path.join(le_dir, "renewal"))
    os.makedirs(os.path.join(ng_dir, "sites-enabled"))
    open(cfg_p, "w").write('{"mode":"pro","domain":"vpn.example.com"}\n')
    rconf = os.path.join(le_dir, "renewal", "vpn.example.com.conf")
    orig_rconf = "[renewalparams]\nauthenticator = standalone\naccount = 123\n"
    open(rconf, "w").write(orig_rconf)

    # 6a. Mismatched domain (foreign.example.com != vpn.example.com) -> untouched
    foreign_rconf = os.path.join(le_dir, "renewal", "foreign.example.com.conf")
    open(foreign_rconf, "w").write(orig_rconf)
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        GOVLESS_CONFIG={cfg_p!r}; GOVLESS_NGINX_DIR={ng_dir!r}
        GOVLESS_LE_DIR={le_dir!r}; GOVLESS_CERTBOT_WEBROOT={webroot!r}
        systemctl() {{ return 0; }}; crontab() {{ echo "0 3 * * * certbot renew"; }}
        _heal_certbot_webroot_renewal "foreign.example.com"
    """], check=True)
    assert open(foreign_rconf).read() == orig_rconf and not os.path.exists(foreign_rconf + ".govless.bak")

    # 6b. Neighbor vhost (gotelegram) owns vpn.example.com -> untouched
    neigh_vhost = os.path.join(ng_dir, "sites-enabled", "gotelegram")
    open(neigh_vhost, "w").write("server { server_name vpn.example.com; }\n")
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        GOVLESS_CONFIG={cfg_p!r}; GOVLESS_NGINX_DIR={ng_dir!r}
        GOVLESS_LE_DIR={le_dir!r}; GOVLESS_CERTBOT_WEBROOT={webroot!r}
        systemctl() {{ return 0; }}; crontab() {{ echo "0 3 * * * certbot renew"; }}
        _heal_certbot_webroot_renewal "vpn.example.com"
    """], check=True)
    assert open(rconf).read() == orig_rconf and not os.path.exists(rconf + ".govless.bak")
    os.unlink(neigh_vhost)

    # 6c. Owned domain with no neighbor conflict -> backs up .govless.bak and migrates to webroot
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        GOVLESS_CONFIG={cfg_p!r}; GOVLESS_NGINX_DIR={ng_dir!r}
        GOVLESS_LE_DIR={le_dir!r}; GOVLESS_CERTBOT_WEBROOT={webroot!r}
        systemctl() {{ return 0; }}; crontab() {{ echo "0 3 * * * certbot renew"; }}
        _heal_certbot_webroot_renewal "vpn.example.com"
    """], check=True)
    txt = open(rconf).read()
    assert "authenticator = webroot" in txt and f"webroot_path = {webroot}," in txt and f"vpn.example.com = {webroot}" in txt, txt
    assert os.path.isfile(rconf + ".govless.bak") and open(rconf + ".govless.bak").read() == orig_rconf
    assert os.path.isfile(os.path.join(le_dir, "renewal-hooks", "deploy", "govless-restart.sh"))
    assert os.path.isdir(os.path.join(webroot, ".well-known", "acme-challenge"))

# 7. GC-09 backup & restore validation includes egress, panel.access, notify prefs + BW-B1 defer restart
with tempfile.TemporaryDirectory() as td:
    tgz = os.path.join(td, "b.tgz")
    stage = os.path.join(td, "stage")
    os.makedirs(stage)
    src = os.path.join(td, "src")
    os.makedirs(os.path.join(src, "etc/x-ui"))
    os.makedirs(os.path.join(src, "etc/govless/egress"))
    os.makedirs(os.path.join(src, "opt/govless"))
    _con = sqlite3.connect(os.path.join(src, "etc/x-ui/x-ui.db"))
    _con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    _con.commit(); _con.close()
    open(os.path.join(src, "opt/govless/config.json"), "w").write('{"mode":"lite"}\n')
    open(os.path.join(src, "etc/govless/egress/upstream.txt"), "w").write("vless://test\n")
    open(os.path.join(src, "etc/govless/panel.access"), "w").write("loopback\n")
    open(os.path.join(src, "etc/govless/notify.prefs.json"), "w").write('{"mode_switched":true}\n')
    with tarfile.open(tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json", "etc/govless/egress/upstream.txt", "etc/govless/panel.access", "etc/govless/notify.prefs.json"):
            tf.add(os.path.join(src, rel), arcname=rel)
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        _validate_and_stage_backup_tgz {tgz!r} {stage!r}
    """], check=True)
    assert os.path.isfile(os.path.join(stage, "etc/govless/egress/upstream.txt"))
    assert os.path.isfile(os.path.join(stage, "etc/govless/panel.access"))
    assert os.path.isfile(os.path.join(stage, "etc/govless/notify.prefs.json"))

# 8. K-1 teardown_lite_nginx replaces Pro vhost on key-install node, preserves non-Pro vhost
with tempfile.TemporaryDirectory() as td:
    ki_st = os.path.join(td, "state.json")
    open(ki_st, "w").write('{"state":"ok"}\n')
    conf_p = os.path.join(td, "govless.conf")
    link_p = os.path.join(td, "govless.link")
    web_p = os.path.join(td, "html")
    open(conf_p, "w").write("server {\n  include /etc/nginx/snippets/govless-webapp.conf;\n}\n")
    os.symlink(conf_p, link_p)
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        KI_STATE={ki_st!r}; NGINX_SITE_CONF={conf_p!r}; NGINX_SITE_LINK={link_p!r}; WEBSITE_ROOT={web_p!r}
        nginx() {{ return 0; }}; systemctl() {{ return 0; }}
        teardown_lite_nginx
    """], check=True)
    new_conf = open(conf_p).read()
    assert "govless-webapp.conf" not in new_conf and "goVLESS Lite mode" in new_conf, new_conf
    assert os.path.isfile(os.path.join(web_p, "index.html"))

# 9. K-3 / KD-S11 / KD-Nit1: keyinstall.py replay skips deleted clients, live mode/domain, mode=gun, default fp safari
spec = importlib.util.spec_from_file_location("ki_mod_r3", "lib/keyinstall.py")
ki = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ki)
s_grpc = {"network": "grpc", "security": "tls", "tlsSettings": {"serverName": "", "settings": {}},
          "grpcSettings": {"serviceName": "s", "multiMode": False, "authority": "a.test"}}
e_g = ki._vless_exit("k-1", 4, "198.51.100.5", "11111111-1111-4111-8111-111111111111", s_grpc, {"domain": "cfg.test"}, "safari", None, port=8443, cli_flow="")
assert ":8443?" in e_g["key"] and "sni=cfg.test" in e_g["key"] and "sni=None" not in e_g["key"], e_g
assert "mode=gun" in e_g["key"] and "mode=single" not in e_g["key"] and "authority=a.test" in e_g["key"], e_g
assert e_g["port"] == 8443

with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, enable INTEGER, settings TEXT, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 8443, 'vless', 'govless-vless-tls', 1, ?, ?)", (
        json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "u1", "flow": ""}]}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.test", "maxVersion": "1.3"}}),
    ))
    con.commit(); con.close()
    task = {"node": {"addr4": "198.51.100.5", "addr6": None},
            "product": {"fp": "safari", "domain": "vpn.test", "users": [{"name": "u1", "family": 4}, {"name": "deleted_u2", "family": 4}]}}
    ex_replay = ki.build_exits(task, db_p, {"domain": "vpn.test"}, replay=True)
    assert len(ex_replay) == 1 and ex_replay[0]["name"] == "u1" and "flow=" not in ex_replay[0]["key"], ex_replay

# 10. Common/i18n/templates/govless fixes: config_get false/0, valid_domain punycode, detect_language seed, BW-S4 admin ids, KD-N3 local-200, KD-S9 env unset
with tempfile.TemporaryDirectory() as td:
    cfg_p = os.path.join(td, "cfg.json")
    open(cfg_p, "w").write('{"flag":false,"zero":0}\n')
    seed_p = os.path.join(td, "seed.lang")
    open(seed_p, "w").write("ru\n")
    r_misc = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en
        GOVLESS_CONFIG={cfg_p!r}; GOVLESS_DIR={td!r}; GOVLESS_LANG_SEED_FILES={seed_p!r}
        printf 'FLAG=%s|ZERO=%s\\n' "$(config_get flag fallback)" "$(config_get zero fallback)"
        valid_domain "sub.xn--p1ai" && echo "PUNY=OK"
        printf 'SEED=%s\\n' "$(detect_language)"
        source lib/templates_catalog.sh
        site_domain() {{ echo "down.example.com"; }}
        curl() {{
            if [[ "$*" == *"https://down.example.com/"* ]]; then printf '000'; else printf '200'; fi
        }}
        printf 'HTTP=%s\\n' "$(site_http_code)"
    """], capture_output=True, text=True, check=True)
    assert "FLAG=false|ZERO=0" in r_misc.stdout, r_misc.stdout
    assert "PUNY=OK" in r_misc.stdout, r_misc.stdout
    assert "SEED=ru" in r_misc.stdout, r_misc.stdout
    assert "HTTP=local-200" in r_misc.stdout, r_misc.stdout

# BW-S4 admin normalization + KD-S9 bootstrap/install secret scrub + BW-Nit1/Nit2/BW-N13/N-2 static contracts
r_norm = subprocess.run(["bash", "-c", """
    eval "$(awk '/^_bot_normalize_admin_ids\\(\\)/,/^}/' govless.sh)"
    _bot_normalize_admin_ids " 111 222; 333,444 "
"""], capture_output=True, text=True, check=True)
assert r_norm.stdout.strip() == "111,222,333,444", r_norm.stdout

for p in ("bootstrap.sh", "install.sh"):
    src = open(p, encoding="utf-8").read()
    assert "unset GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 AUTH_B64" in src, p
    assert "--preserve-env=GH_TOKEN,GOVLESS_BRANCH,GOVLESS_REPO,GOVLESS_LANG,GOVLESS_INSTALL_DIR" in src, p
    assert "base64 -w0" not in src, p
assert "http.extraheader=" not in open("install.sh", encoding="utf-8").read() or "GIT_CONFIG_KEY_0" in open("install.sh", encoding="utf-8").read()
assert "tls_hint_switch_pro" in open("govless.sh", encoding="utf-8").read()
assert "GOVLESS_DEFER_XUI_RESTART" in open("lib/xui.sh", encoding="utf-8").read()
assert "listen \\[::\\]:80\\b" in open("lib/website.sh", encoding="utf-8").read()
assert "df -Pm" in open("lib/common.sh", encoding="utf-8").read() and "df -Pm" in open("govless.sh", encoding="utf-8").read()
assert "safe_read_credentials" not in open("lib/common.sh", encoding="utf-8").read()
PY
pass "Round-3 core bash/python regressions (auth/2FA/UFW/sub/VLESS/TLS/backup/Kaskad/TUI)"

# --- Round-3 post-review closures (S-2..S-4, LIVE-1, N-1, N-4..N-6, Nit-1..Nit-3) ---
python3 - <<'PY' || fail "Round-3 post-review bash/python closure checks failed"
import io, json, os, pty, re, select, sqlite3, subprocess, tarfile, tempfile, time

# 1. [LIVE-1]: GOVLESS_TGZ_BACKUP_DIR never collides with lib/migrate.sh GOVLESS_BACKUP_DIR
with tempfile.TemporaryDirectory() as td:
    tgz_dir = os.path.join(td, "tgz_baks")
    os.makedirs(tgz_dir)
    open(os.path.join(tgz_dir, "govless-20261218T120000Z.tgz"), "wb").write(b"stub")
    r_l1 = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/migrate.sh
        printf 'MIG=%s|DEF=%s\\n' "$GOVLESS_BACKUP_DIR" "${{GOVLESS_TGZ_BACKUP_DIR:-/root/govless-backups}}"
        eval "$(awk '/^submenu_manage\\(\\)/,/^}}/ ' govless.sh)"
        print_header() {{ :; }}
        GOVLESS_TGZ_BACKUP_DIR={tgz_dir!r}
        printf '5\\n0\\n0\\n' | submenu_manage
    """], capture_output=True, text=True, check=True)
    assert "MIG=/opt/govless/backups|DEF=/root/govless-backups" in r_l1.stdout, r_l1.stdout
    assert "govless-20261218T120000Z.tgz" in r_l1.stdout, r_l1.stdout
    assert "No backups in /root/govless-backups" not in r_l1.stdout, r_l1.stdout

# 2. [S-2] + [N-1]: restore_govless preserves .override + BOT_PROXY via egress_rebuild, clears BOT_PROXY on rebuild fail/absent upstream, creates temps 0600 under umask 022
with tempfile.TemporaryDirectory() as td:
    rroot = os.path.join(td, "root")
    os.makedirs(os.path.join(rroot, "etc/x-ui"), exist_ok=True)
    os.makedirs(os.path.join(rroot, "etc/govless/egress"), exist_ok=True)
    os.makedirs(os.path.join(rroot, "opt/govless"), exist_ok=True)
    os.makedirs(os.path.join(rroot, "etc/systemd/system"), exist_ok=True)
    lock_p = os.path.join(td, "bak.lock")

    # Build backup with egress upstream.txt + .override=2 + BOT_PROXY=socks5://127.0.0.1:10808
    src = os.path.join(td, "src")
    os.makedirs(os.path.join(src, "etc/x-ui"), exist_ok=True)
    os.makedirs(os.path.join(src, "etc/govless/egress"), exist_ok=True)
    os.makedirs(os.path.join(src, "opt/govless"), exist_ok=True)
    con = sqlite3.connect(os.path.join(src, "etc/x-ui/x-ui.db"))
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, '{\"network\":\"xhttp\",\"security\":\"tls\"}')")
    con.commit(); con.close()
    open(os.path.join(src, "opt/govless/config.json"), "w").write(json.dumps({"mode": "pro", "domain": "xhttp.example.com", "server_ip": "198.51.100.7", "transport": "xhttp"}))
    open(os.path.join(src, "etc/govless/bot.env"), "w").write("BOT_TOKEN=secret_tok\nBOT_PROXY=socks5://127.0.0.1:10808\n")
    open(os.path.join(src, "etc/govless/egress/upstream.txt"), "w").write(
        "vless://11111111-1111-4111-8111-111111111111@198.51.100.1:443?security=tls&type=tcp#k1\n"
        "vless://22222222-2222-4222-8222-222222222222@198.51.100.2:443?security=tls&type=tcp#k2\n"
    )
    open(os.path.join(src, "etc/govless/egress/.override"), "w").write("2\n")
    egr_tgz = os.path.join(td, "egr.tgz")
    with tarfile.open(egr_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json", "etc/govless/bot.env", "etc/govless/egress/upstream.txt", "etc/govless/egress/.override"):
            ti = tf.gettarinfo(os.path.join(src, rel), arcname=rel)
            ti.mode = 0o644  # force 0644 in archive to prove [N-1] umask 077 protects staging copy
            with open(os.path.join(src, rel), "rb") as fh:
                tf.addfile(ti, fh)

    fake_xray = os.path.join(td, "fake_xray")
    open(fake_xray, "w").write("#!/bin/sh\nexit 0\n"); os.chmod(fake_xray, 0o755)
    fake_cf = os.path.join(td, "fake_cf")
    open(fake_cf, "w").write("#!/bin/sh\nexit 0\n"); os.chmod(fake_cf, 0o755)
    open(os.path.join(rroot, "etc/systemd/system/webapp-frontend.service"), "w").write("[Unit]\n")

    svc_log = os.path.join(td, "svc_s2_s3.log")
    mode_log = os.path.join(td, "tmp_modes.log")
    spy_py_dir = os.path.join(td, "py_spy")
    os.makedirs(spy_py_dir, exist_ok=True)
    open(os.path.join(spy_py_dir, "sitecustomize.py"), "w").write(
        "import os\n"
        "_orig_replace = os.replace\n"
        "def _spy_replace(src, dst):\n"
        "    if '.restore.' in os.path.basename(str(src)) and os.environ.get('R3_MODE_LOG'):\n"
        "        with open(os.environ['R3_MODE_LOG'], 'a') as fh:\n"
        "            fh.write(f'{os.path.basename(str(src))} {os.stat(src).st_mode & 0o777:o}\\n')\n"
        "    return _orig_replace(src, dst)\n"
        "os.replace = _spy_replace\n"
    )
    r_s2 = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        umask 022
        export PYTHONPATH={spy_py_dir!r} R3_MODE_LOG={mode_log!r}
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/egress.sh; source lib/xui.sh
        umask 022
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_RESTORE_TEST_EGRESS=1
        GOVLESS_CLOUDFLARED_BIN={fake_cf!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={os.path.join(td, 'www')!r}; NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        EGRESS_DIR={os.path.join(rroot, 'etc/govless/egress')!r}
        EGRESS_UP="$EGRESS_DIR/upstream.txt"; EGRESS_CFG="$EGRESS_DIR/config.json"
        EGRESS_PARSE_PY="$EGRESS_DIR/egress_parse.py"; EGRESS_SYSTEMD_DIR={os.path.join(rroot, 'etc/systemd/system')!r}
        EGRESS_PROBE_BIN={os.path.join(rroot, 'usr/local/bin/govless-egress-probe')!r}
        BOT_ENV={os.path.join(rroot, 'etc/govless/bot.env')!r}
        egress_ensure_xray() {{ return 0; }}
        egress_xray_bin() {{ echo {fake_xray!r}; }}
        sleep() {{ return 0; }}
        nginx() {{ return 0; }}
        mv() {{
            if [[ "${{1:-}}" == "-f" || "${{1:-}}" == "-Tf" ]] && [[ "${{2:-}}" == *.restore.* ]]; then
                printf '%s %s\\n' "$(basename "$2")" "$(stat -c '%a' "$2" 2>/dev/null || stat -f '%Lp' "$2")" >> {mode_log!r}
            fi
            command mv "$@"
        }}
        systemctl() {{
            echo "$*" >> {svc_log!r}
            if [ "${{1:-}}" = "is-active" ] && [ "${{3:-}}" = "govless-egress" ]; then return 1; fi
            return 0
        }}
        restore_govless {egr_tgz!r}
    """], capture_output=True, text=True, check=True)
    # [S-2] + R5-D-07: egress_rebuild ran, probe written inside isolated rroot, BOT_PROXY & .override preserved
    assert os.path.isfile(os.path.join(rroot, "etc/govless/egress/config.json")), "egress_rebuild did not write config.json"
    assert os.path.isfile(os.path.join(rroot, "usr/local/bin/govless-egress-probe")), "R5-D-07: probe must be isolated inside rroot"
    assert "BOT_PROXY=socks5://127.0.0.1:10808" in open(os.path.join(rroot, "etc/govless/bot.env")).read()
    assert open(os.path.join(rroot, "etc/govless/egress/.override")).read().strip() == "2"
    # [N-1]: every staged .restore.$$ temp file created with 600 under umask 022
    modes_txt = open(mode_log).read()
    assert "bot.env.restore." in modes_txt and all(line.split()[-1] == "600" for line in modes_txt.strip().splitlines()), modes_txt
    # [S-3]: Pro xhttp restore enabled webapp-frontend + cloudflared-quick (did NOT disable them)
    s3_calls = open(svc_log).read()
    assert "enable --now webapp-frontend.service" in s3_calls, s3_calls
    assert "enable cloudflared-quick.service" in s3_calls, s3_calls
    assert "disable --now webapp-frontend.service" not in s3_calls, s3_calls

    # [S-2] negative case: egress_rebuild fails + govless-egress inactive -> clears BOT_PROXY= (temp created 600)
    mode_log2 = os.path.join(td, "tmp_modes2.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/egress.sh; source lib/xui.sh
        umask 022
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_RESTORE_TEST_EGRESS=1
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={os.path.join(td, 'www')!r}; NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        egress_rebuild() {{ return 1; }}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        mv() {{
            if [[ "${{1:-}}" == "-f" ]] && [[ "${{2:-}}" == *.bot.env.restore.* ]]; then
                printf '%s\\n' "$(stat -c '%a' "$2" 2>/dev/null || stat -f '%Lp' "$2")" >> {mode_log2!r}
            fi
            command mv "$@"
        }}
        systemctl() {{
            if [ "${{1:-}}" = "is-active" ] && [ "${{3:-}}" = "govless-egress" ]; then return 1; fi
            return 0
        }}
        restore_govless {egr_tgz!r}
    """], capture_output=True, text=True, check=True)
    benv_after = open(os.path.join(rroot, "etc/govless/bot.env")).read()
    assert "BOT_PROXY=\n" in benv_after and "10808" not in benv_after, benv_after
    assert open(mode_log2).read().strip() in ("600", "640"), open(mode_log2).read()

    # [S-3]: Pro tcp restore STILL disables webapp-frontend + cloudflared-quick; mode_switch.sh gates pre-disable on tcp
    con = sqlite3.connect(os.path.join(src, "etc/x-ui/x-ui.db"))
    con.execute("UPDATE inbounds SET stream_settings='{\"network\":\"tcp\",\"security\":\"tls\"}'")
    con.commit(); con.close()
    open(os.path.join(src, "opt/govless/config.json"), "w").write(json.dumps({"mode": "pro", "domain": "tcp.example.com", "server_ip": "198.51.100.7", "transport": "tcp"}))
    tcp_tgz = os.path.join(td, "tcp.tgz")
    with tarfile.open(tcp_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json"):
            tf.add(os.path.join(src, rel), arcname=rel)
    svc_tcp = os.path.join(td, "svc_tcp.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={os.path.join(td, 'www')!r}; NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{ echo "$*" >> {svc_tcp!r}; return 0; }}
        restore_govless {tcp_tgz!r}
    """], capture_output=True, text=True, check=True)
    tcp_calls = open(svc_tcp).read()
    assert "disable --now webapp-frontend.service" in tcp_calls and "disable --now cloudflared-quick.service" in tcp_calls, tcp_calls
    assert '[ "${_target_transport:-tcp}" = "tcp" ]' in open("lib/mode_switch.sh", encoding="utf-8").read()

# 3. [S-4]: Full static .sh i18n key & tf argument-count scan + runtime site_check_local_only render
def _load_lang(p):
    d = {}
    txt = open(p, encoding="utf-8").read()
    for m in re.finditer(r'^I18N\[([A-Za-z0-9_]+)\]="((?:[^"\\]|\\.)*)"', txt, re.M):
        d[m.group(1)] = m.group(2)
    for m in re.finditer(r"^I18N\[([A-Za-z0-9_]+)\]='([^']*)'", txt, re.M):
        d[m.group(1)] = m.group(2)
    return d

en_map = _load_lang("lib/lang/en.sh")
fmt_re = re.compile(r'%(?:%|[-+ #0]*\d*(?:\.\d+)?[sdfxXo])')
def _count_specs(val):
    return sum(1 for m in fmt_re.finditer(val) if m.group(0) != "%%")

def _extract_cs(s, idx):
    depth, i, sq, dq, n = 1, idx + 1, False, False, len(s)
    while i < n and depth > 0:
        c = s[i]
        if c == "\\" and not sq: i += 2; continue
        if c == "'" and not dq: sq = not sq
        elif c == '"' and not sq: dq = not dq
        elif not sq and not dq:
            if c == "$" and i + 1 < n and s[i+1] == "(": depth += 1; i += 1
            elif c == "(": depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0: return s[idx+1:i]
        elif dq and c == "$" and i + 1 < n and s[i+1] == "(":
            sub = _extract_cs(s, i + 1)
            if sub is not None: i += 2 + len(sub) + 1; continue
        i += 1
    return None

def _split_words(expr):
    words, cur, i, n, sq, dq = [], [], 0, len(expr), False, False
    while i < n:
        c = expr[i]
        if c == "\\" and not sq and i + 1 < n: cur.extend((c, expr[i+1])); i += 2; continue
        if c == "'" and not dq: sq = not sq; cur.append(c); i += 1; continue
        if c == '"' and not sq: dq = not dq; cur.append(c); i += 1; continue
        if not sq and c == "$" and i + 1 < n and expr[i+1] == "(":
            sub = _extract_cs(expr, i + 1)
            if sub is not None: cur.append("$(" + sub + ")"); i += 2 + len(sub) + 1; continue
        if not sq and not dq and c in " \t":
            if cur: words.append("".join(cur)); cur = []
            i += 1; continue
        cur.append(c); i += 1
    if cur: words.append("".join(cur))
    return words

skip_sh = {"./lib/lang/en.sh", "./lib/lang/ru.sh", "./lib/i18n.sh", "./test_regressions.sh", "./test_keyinstall.sh", "./test_auto.sh"}
i18n_errs = []
for root, _dirs, files in os.walk("."):
    if any(x in root for x in (".git", "ai-bridge", "docs", "tools")): continue
    for fn in sorted(files):
        if not fn.endswith(".sh"): continue
        p = os.path.join(root, fn)
        if p in skip_sh: continue
        for lineno, line in enumerate(open(p, encoding="utf-8", errors="replace"), 1):
            if line.lstrip().startswith("#"): continue
            for m in re.finditer(r'\$\(\s*(t|tf)\s+([A-Za-z0-9_]+)', line):
                fn_name, key = m.group(1), m.group(2)
                if key not in en_map:
                    i18n_errs.append(f"{p}:{lineno} missing key {fn_name} {key}")
                else:
                    ns = _count_specs(en_map[key])
                    if fn_name == "t" and ns > 0:
                        i18n_errs.append(f"{p}:{lineno} t() on format key {key}")
                    elif fn_name == "tf" and ns == 0:
                        i18n_errs.append(f"{p}:{lineno} tf() on non-format key {key}")
            pos = 0
            while True:
                idx = line.find("$(tf ", pos)
                if idx == -1: break
                pos = idx + 5
                body = _extract_cs(line, idx + 1)
                if not body: continue
                ws = _split_words(body.strip())
                if len(ws) >= 2 and ws[0] == "tf" and not ws[1].startswith("$") and ws[1] in en_map:
                    if len(ws) - 2 != _count_specs(en_map[ws[1]]):
                        i18n_errs.append(f"{p}:{lineno} tf {ws[1]} args={len(ws)-2} != specs={_count_specs(en_map[ws[1]])}")
assert not i18n_errs, "i18n errors: " + "; ".join(i18n_errs)

r_s4 = subprocess.run(["bash", "-c", 'source lib/common.sh; source lib/i18n.sh; load_language en; tf site_check_local_only "example.com" "200"'], capture_output=True, text=True, check=True)
assert r_s4.stdout == "Public https://example.com did not answer (HTTP 000), although local nginx :80 returned 200. Check Xray :443 / TLS / firewall.", repr(r_s4.stdout)

# 4. [N-4] + [S-4]: PTY test of api_login_or_recover_safe (no double 2FA prompt; clean i18n recovery menu)
def _run_pty_bash(script: str, inputs: bytes) -> tuple[int, str]:
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp("bash", ["bash", "-c", script])
    out = bytearray()
    sent = False
    deadline = time.time() + 10.0
    while time.time() < deadline:
        r, _, _ = select.select([fd], [], [], 0.15)
        if r:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            out.extend(chunk)
            if not sent and (b"0)" in out or b"\xe2\x96\xb8" in out):
                os.write(fd, inputs)
                sent = True
        wp, st = os.waitpid(pid, os.WNOHANG)
        if wp == pid:
            while True:
                try:
                    chunk = os.read(fd, 4096)
                    if not chunk: break
                    out.extend(chunk)
                except OSError:
                    break
            os.close(fd)
            return (os.waitstatus_to_exitcode(st), out.decode("utf-8", "replace"))
    os.close(fd)
    _, st = os.waitpid(pid, 0)
    return (os.waitstatus_to_exitcode(st), out.decode("utf-8", "replace"))

with tempfile.TemporaryDirectory() as td:
    log_a = os.path.join(td, "n4a.log")
    rc_a, out_a = _run_pty_bash(f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_USER="testu"; XUI_PASS="stale"; XUI_PASS_VALID="false"; CREDENTIALS_FILE="/tmp/c.test"
        _xui_2fa_enabled() {{ return 0; }}
        api_login() {{ echo "LOGIN_CALL" >> {log_a!r}; LAST_API_LOGIN_HTTP_CODE="200"; return 1; }}
        api_login_or_recover_safe {os.path.join(td, 'ck1')!r} 2 || true
    """, b"0\n")
    assert not os.path.exists(log_a), f"api_login should not be called when XUI_PASS_VALID=false on TTY: {open(log_a).read()}"
    assert "« Back" in out_a and "menu_back" not in out_a, out_a

    log_b = os.path.join(td, "n4b.log")
    rc_b, out_b = _run_pty_bash(f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_USER="testu"; XUI_PASS="ok"; XUI_PASS_VALID="true"; CREDENTIALS_FILE="/tmp/c.test"
        sleep() {{ return 0; }}
        _xui_2fa_enabled() {{ return 0; }}
        api_login() {{ echo "LOGIN_CALL" >> {log_b!r}; LAST_API_LOGIN_HTTP_CODE="200"; return 1; }}
        api_login_or_recover_safe {os.path.join(td, 'ck2')!r} 2 || true
    """, b"0\n")
    assert open(log_b).read().splitlines() == ["LOGIN_CALL"], f"2FA login retried >1 time: {open(log_b).read()}"

# 5. [N-5]: configure_sub_server escapes single quotes in sub_cert and sub_key
with tempfile.TemporaryDirectory() as td:
    db_n5 = os.path.join(td, "n5.db")
    cfg_n5 = os.path.join(td, "cfg.json")
    qdir = os.path.join(td, "o'brien")
    os.makedirs(qdir)
    qcert = os.path.join(qdir, "cert.pem")
    qkey = os.path.join(qdir, "key.pem")
    open(qcert, "w").write("CERT"); open(qkey, "w").write("KEY")
    open(cfg_n5, "w").write(json.dumps({"mode": "lite", "sub_port": 25555, "sub_path": "/sub/"}))
    con = sqlite3.connect(db_n5)
    con.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings(key, value) VALUES(?, ?)", [("subCertFile", qcert), ("subKeyFile", qkey)])
    con.commit(); con.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_n5!r}; GOVLESS_CONFIG={cfg_n5!r}
        ensure_client_subids() {{ return 0; }}; reconcile_ufw_ports() {{ return 0; }}; refresh_go_ports_registry() {{ return 0; }}
        configure_sub_server 25555 /sub/ lite ""
    """], capture_output=True, text=True, check=True)
    con = sqlite3.connect(db_n5)
    smap = dict(con.execute("SELECT key, value FROM settings WHERE key IN ('subCertFile','subKeyFile','subEnable')").fetchall())
    con.close()
    assert smap == {"subCertFile": qcert, "subKeyFile": qkey, "subEnable": "true"}, smap

# 6. [N-6]: refresh_go_ports_registry emits 8443 on Pro with active webapp-frontend; bot_show_status reads live xhttp from x-ui.db
with tempfile.TemporaryDirectory() as td:
    pdir = os.path.join(td, "ports.d")
    cfg_n6 = os.path.join(td, "cfg.json")
    db_n6 = os.path.join(td, "x-ui.db")
    open(cfg_n6, "w").write(json.dumps({"mode": "pro", "domain": "p.test", "transport": "tcp"}))
    con = sqlite3.connect(db_n6)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, '{\"network\":\"xhttp\",\"security\":\"tls\"}')")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.commit(); con.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        KI_PORTS_DIR={pdir!r}; GOVLESS_CONFIG={cfg_n6!r}; XUI_DB={db_n6!r}
        systemctl() {{ [ "${{1:-}}" = "is-active" ] && [ "${{3:-}}" = "webapp-frontend" ]; }}
        refresh_go_ports_registry
    """], capture_output=True, text=True, check=True)
    ports_json = json.load(open(os.path.join(pdir, "govless.json")))
    assert any(p["port"] == 8443 and p["role"] == "webapp" for p in ports_json["ports"]), ports_json

    benv_n6 = os.path.join(td, "bot.env")
    open(benv_n6, "w").write("BOT_TOKEN=\n")
    r_bs = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        eval "$(awk '/^BOT_ENV_FILE=/,/^_bot_getme\\(\\)/' govless.sh | sed '$d')"
        eval "$(awk '/^bot_show_status\\(\\)/,/^}}/' govless.sh)"
        BOT_ENV_FILE={benv_n6!r}; GOVLESS_CONFIG={cfg_n6!r}; XUI_DB={db_n6!r}
        _bot_all_admins() {{ echo "101"; }}; _bot_venv_healthy() {{ return 0; }}
        systemctl() {{ return 0; }}
        bot_show_status
    """], capture_output=True, text=True, check=True)
    assert "webapp-frontend:" in r_bs.stdout and "cloudflared-quick:" in r_bs.stdout, r_bs.stdout

# 7. [Nit-1]: unified _xui_uses_postgres detects /etc/default/x-ui and systemd drop-in, ignores comments
with tempfile.TemporaryDirectory() as td:
    os.makedirs(os.path.join(td, "etc/default"), exist_ok=True)
    os.makedirs(os.path.join(td, "etc/systemd/system/x-ui.service.d"), exist_ok=True)
    open(os.path.join(td, "etc/default/x-ui"), "w").write("# XUI_DB_TYPE=postgres\n")
    r_pg0 = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/xui.sh
        GOVLESS_XUI_PG_ROOT={td!r}
        systemctl() {{ return 1; }}
        _xui_uses_postgres && echo YES || echo NO
    """], capture_output=True, text=True, check=True)
    assert r_pg0.stdout.strip() == "NO", r_pg0.stdout

    open(os.path.join(td, "etc/systemd/system/x-ui.service.d/override.conf"), "w").write('[Service]\nEnvironment="XUI_DB_TYPE=postgres"\n')
    r_pg1 = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/xui.sh
        GOVLESS_XUI_PG_ROOT={td!r}
        systemctl() {{ return 1; }}
        _xui_uses_postgres && echo YES || echo NO
    """], capture_output=True, text=True, check=True)
    assert r_pg1.stdout.strip() == "YES", r_pg1.stdout

    os.remove(os.path.join(td, "etc/systemd/system/x-ui.service.d/override.conf"))
    open(os.path.join(td, "etc/default/x-ui"), "w").write("XUI_DB_TYPE=postgres\n")
    r_pg2 = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/xui.sh
        GOVLESS_XUI_PG_ROOT={td!r}
        systemctl() {{ return 1; }}
        _xui_uses_postgres && echo YES || echo NO
    """], capture_output=True, text=True, check=True)
    assert r_pg2.stdout.strip() == "YES", r_pg2.stdout
    assert "_xui_uses_postgres" in open("govless.sh", encoding="utf-8").read()
    assert "_xui_uses_postgres" in open("lib/xui.sh", encoding="utf-8").read()

# 8. [Nit-2] + [Nit-3]: bash save_credentials / load_credentials quoted password roundtrip & webCertFile+webKeyFile check
with tempfile.TemporaryDirectory() as td:
    db_q = os.path.join(td, "q.db")
    cfg_q = os.path.join(td, "cfg.json")
    creds_q = os.path.join(td, "creds")
    open(cfg_q, "w").write(json.dumps({"mode": "pro", "domain": "q.example.com", "server_ip": "198.51.100.8"}))
    c_pem = os.path.join(td, "c.pem")
    k_pem = os.path.join(td, "k.pem")
    open(c_pem, "w").write("CERT")
    open(k_pem, "w").write("KEY")
    con = sqlite3.connect(db_q)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', '\"quoted\"')")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY)")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?, ?)", [
        ("webPort", "24000"), ("webBasePath", "/p/"), ("webCertFile", c_pem), ("webKeyFile", ""),
    ])
    con.commit(); con.close()
    r_q = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_q!r}; GOVLESS_CONFIG={cfg_q!r}; CREDENTIALS_FILE={creds_q!r}
        XUI_USER="adm"; XUI_PASS='"quoted"'; XUI_PORT="24000"; XUI_WEB_PATH="/p/"
        save_credentials
        XUI_PASS=""; XUI_URL_SCHEME=""
        load_credentials
        printf 'PASS=<%s>|SCHEME=<%s>|VALID=<%s>\\n' "$XUI_PASS" "$XUI_URL_SCHEME" "$XUI_PASS_VALID"
    """], capture_output=True, text=True, check=True)
    assert 'PASS=<"quoted">|SCHEME=<http>|VALID=<true>' in r_q.stdout, r_q.stdout
    assert "URL=http://q.example.com:24000/p/" in open(creds_q).read()

    con = sqlite3.connect(db_q)
    con.execute("UPDATE settings SET value=? WHERE key='webKeyFile'", (k_pem,))
    con.execute("UPDATE users SET password=? WHERE id=1", ("'single'",))
    con.commit(); con.close()
    r_q2 = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_q!r}; GOVLESS_CONFIG={cfg_q!r}; CREDENTIALS_FILE={creds_q!r}
        XUI_USER="adm"; XUI_PASS="'single'"; XUI_PORT="24000"; XUI_WEB_PATH="/p/"
        save_credentials
        XUI_PASS=""; XUI_URL_SCHEME=""
        load_credentials
        printf 'PASS=<%s>|SCHEME=<%s>\\n' "$XUI_PASS" "$XUI_URL_SCHEME"
    """], capture_output=True, text=True, check=True)
    assert "PASS=<'single'>|SCHEME=<https>" in r_q2.stdout, r_q2.stdout
    assert "URL=https://q.example.com:24000/p/" in open(creds_q).read()
PY
pass "Round-3 post-review closures (S-2..S-4, LIVE-1, N-1, N-4..N-6, Nit-1..Nit-3)"

# --- Wave-4 Bash/Lifecycle/3X-UI/Kaskad regression checks ---
python3 - <<'PY' || fail "Wave-4 Bash/Lifecycle/3X-UI/Kaskad regression checks failed"
import fcntl, importlib.util, io, json, os, pty, re, select, sqlite3, subprocess, sys, tarfile, tempfile, time

# 1. R4-L01: _apt_lock_held detects real POSIX fcntl(F_SETLK) locks AND BSD flock locks
with tempfile.TemporaryDirectory() as td:
    lf = os.path.join(td, "dpkg.lock")
    open(lf, "wb").write(b"")
    for lock_kind in ("posix", "bsd"):
        holder = subprocess.Popen(
            [
                sys.executable,
                "-c",
                (
                    "import fcntl, sys, time; f = open(sys.argv[1], 'r+b'); "
                    "fcntl.lockf(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB) "
                    "if sys.argv[2] == 'posix' else fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); "
                    "print('LOCKED', flush=True); time.sleep(10)"
                ),
                lf,
                lock_kind,
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert holder.stdout.readline().strip() == "LOCKED"
            r_held = subprocess.run(
                ["bash", "-c", f"source lib/common.sh; _apt_lock_held {lf!r} && echo HELD || echo FREE"],
                capture_output=True,
                text=True,
                check=True,
            )
            assert r_held.stdout.strip() == "HELD", f"lock_kind={lock_kind}: {r_held.stdout}"
        finally:
            holder.terminate()
            holder.wait(timeout=5)
        r_free = subprocess.run(
            ["bash", "-c", f"source lib/common.sh; _apt_lock_held {lf!r} && echo HELD || echo FREE"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert r_free.stdout.strip() == "FREE", f"after release lock_kind={lock_kind}: {r_free.stdout}"

# 2. R4-L02 + R4-L03 + R4-BW-11 + R4-BW-13 + R4-L07 + R4-L13 (govless.sh & lib/i18n.sh)
gov_src = open("govless.sh", encoding="utf-8").read()
assert "systemctl try-restart govless-bot" not in gov_src, "R4-L02: dead try-restart govless-bot must be gone"
assert "systemctl is-active --quiet govless-bot" in gov_src
pro_fn = re.search(r"(?ms)^install_pro\(\).*?^\}", gov_src).group(0)
assert pro_fn.index("bot_install_phasea --quiet") < pro_fn.index("refresh_go_ports_registry"), "R4-L03: Phase-A reconcile before port registry"
assert 'read -rp "  ▸ " _qp </dev/tty ||' in gov_src and 'read -rp "  ▸ " _qp </dev/tty 2>/dev/null' not in gov_src, "R4-BW-11"
assert "bot_wiz_done_bot_no_name" in gov_src, "R4-BW-13"
assert 'read -t "$poll_interval" -r </dev/tty 2>/dev/null' not in gov_src, "R4-L13 govless.sh"
i18n_src = open("lib/i18n.sh", encoding="utf-8").read()
assert "read -r ch </dev/tty 2>/dev/null" not in i18n_src, "R4-L13 lib/i18n.sh"

# R4-L07: bot_show_status handles {"url": null} without printing "None"
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    ctl_sh = os.path.join(fake_bin, "govlessctl")
    open(ctl_sh, "w").write('#!/bin/sh\nprintf \'{"url": null, "source": "quick"}\\n\'\n')
    os.chmod(ctl_sh, 0o755)
    benv = os.path.join(td, "bot.env")
    open(benv, "w").write("BOT_TOKEN=\n")
    cfg_p = os.path.join(td, "cfg.json")
    open(cfg_p, "w").write(json.dumps({"mode": "pro", "transport": "xhttp"}))
    db_p = os.path.join(td, "x-ui.db")
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, '{\"network\":\"xhttp\",\"security\":\"tls\"}')")
    con.commit(); con.close()
    r_l07 = subprocess.run(
        ["bash", "-c", f"""
            set -euo pipefail
            PATH={fake_bin!r}:"$PATH"
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
            eval "$(awk '/^BOT_ENV_FILE=/,/^_bot_getme\\(\\)/' govless.sh | sed '$d')"
            eval "$(awk '/^bot_show_status\\(\\)/,/^}}/' govless.sh)"
            BOT_ENV_FILE={benv!r}; GOVLESS_CONFIG={cfg_p!r}; XUI_DB={db_p!r}
            _bot_all_admins() {{ echo "101"; }}; _bot_venv_healthy() {{ return 0; }}
            systemctl() {{ return 0; }}
            # Also verify Python expression directly on {{"url": null}}
            _u=$(govlessctl tunnel.url_get --format json | python3 -c "import json,sys; d=json.load(sys.stdin); print((d.get('url') or '') if isinstance(d,dict) else '')")
            printf 'PARSED=<%s>\\n' "$_u"
            bot_show_status
        """],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "PARSED=<>" in r_l07.stdout, r_l07.stdout
    assert "Quick Tunnel URL None" not in r_l07.stdout, r_l07.stdout

# 3. R4-L04: api_reconfigure_existing_reality_inbound updates stale realitySettings.settings.serverName
with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "cfg.json")
    open(cfg_p, "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.10", "mask_domain": "www.apple.com"}))
    con = sqlite3.connect(db_p)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, up INTEGER, down INTEGER, total INTEGER, remark TEXT, enable INTEGER, expiry_time INTEGER, listen TEXT, port INTEGER, protocol TEXT, settings TEXT, stream_settings TEXT, sniffing TEXT, allocate TEXT)")
    con.execute(
        "INSERT INTO inbounds VALUES(1,0,0,0,'govless-vless-reality-tcp',1,0,'',443,'vless',?,?,?,?)",
        (
            json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "u1", "flow": "xtls-rprx-vision"}]}),
            json.dumps({
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "dest": "www.apple.com:443",
                    "serverNames": ["www.apple.com"],
                    "privateKey": "PRIV1",
                    "shortIds": ["abcd1234"],
                    "settings": {"publicKey": "PUB1", "fingerprint": "safari", "serverName": "www.apple.com", "spiderX": "/"},
                },
            }),
            "{}",
            "{}",
        ),
    )
    con.commit(); con.close()
    cap_p = os.path.join(td, "captured.json")
    r_l04 = subprocess.run(
        ["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; API_BASE="https://127.0.0.1:2053"
            XUI_TRANSPORT="tcp"; XUI_FP="safari"
            curl() {{
                local out_f="" data_f="" a
                while [ $# -gt 0 ]; do
                    case "$1" in
                        -o) out_f="$2"; shift 2 ;;
                        -d|--data|--data-binary) data_f="$2"; shift 2 ;;
                        *) shift ;;
                    esac
                done
                if [[ "$data_f" == @* ]]; then cp "${{data_f#@}}" {cap_p!r}; fi
                [ -n "$out_f" ] && printf '{{"success":true}}' > "$out_f"
                printf '200'
            }}
            api_reconfigure_existing_reality_inbound "www.microsoft.com"
        """],
        capture_output=True,
        text=True,
        check=True,
    )
    cap = json.load(open(cap_p))
    ss_new = json.loads(cap["streamSettings"])
    assert ss_new["realitySettings"]["serverNames"] == ["www.microsoft.com"], ss_new
    assert ss_new["realitySettings"]["settings"]["serverName"] == "www.microsoft.com", ss_new

# 4. R4-L05 + R4-L14: bootstrap.sh scrubs GH_TOKEN before exec & install.sh honors GOVLESS_INSTALL_DIR
with tempfile.TemporaryDirectory() as td:
    fake_tree = os.path.join(td, "tree")
    os.makedirs(fake_tree)
    open(os.path.join(fake_tree, "gopack.json"), "w").write("{}\n")
    open(os.path.join(fake_tree, "govless.sh"), "w").write('#!/bin/bash\nprintf "GH=%s|GC=%s\\n" "${GH_TOKEN:-<UNSET>}" "${GIT_CONFIG_COUNT:-<UNSET>}"\n')
    env_l05 = dict(os.environ, GH_TOKEN="dummy_r4_secret_pat", GOVLESS_LOCAL_TREE=fake_tree)
    r_l05 = subprocess.run(["bash", "bootstrap.sh", "--action=key-status"], env=env_l05, capture_output=True, text=True, check=True)
    assert r_l05.stdout.strip() == "GH=<UNSET>|GC=<UNSET>", r_l05.stdout
    assert "unset GH_TOKEN" in open("bootstrap.sh", encoding="utf-8").read()
    assert 'INSTALL_DIR="${GOVLESS_INSTALL_DIR:-${GOVLESS_INSTALLER_DIR:-/opt/govless-installer}}"' in open("install.sh", encoding="utf-8").read()

# 5. R4-L06 + R4-L10 + R4-L11 + U26-SEC-01/02 + U26-RACE-01 (restore_govless)
with tempfile.TemporaryDirectory() as td:
    rroot = os.path.join(td, "rroot")
    src = os.path.join(td, "src")
    for d in (
        os.path.join(rroot, "etc/x-ui"),
        os.path.join(rroot, "opt/govless/webapp"),
        os.path.join(rroot, "var/lib/govless"),
        os.path.join(rroot, "etc/govless"),
        os.path.join(src, "etc/x-ui"),
        os.path.join(src, "opt/govless"),
        os.path.join(src, "var/lib/govless"),
        os.path.join(src, "etc/govless"),
    ):
        os.makedirs(d, exist_ok=True)
    con = sqlite3.connect(os.path.join(src, "etc/x-ui/x-ui.db"))
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', 'pw')")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [("webPort", "25123"), ("subEnable", "true"), ("subPort", "35123")])
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, '{\"network\":\"tcp\",\"security\":\"tls\"}')")
    con.commit(); con.close()
    open(os.path.join(src, "opt/govless/config.json"), "w").write(json.dumps({"mode": "pro", "domain": "rest.example.com", "server_ip": "198.51.100.9", "transport": "tcp"}))
    con_s = sqlite3.connect(os.path.join(src, "var/lib/govless/state.db"))
    con_s.execute("CREATE TABLE t(x TEXT)")
    con_s.commit(); con_s.close()
    open(os.path.join(src, "etc/govless/bot.env"), "w").write("BOT_TOKEN=tok\n")
    pro_tgz = os.path.join(td, "pro.tgz")
    with tarfile.open(pro_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json", "var/lib/govless/state.db", "etc/govless/bot.env"):
            tf.add(os.path.join(src, rel), arcname=rel)

    lock_p = os.path.join(td, "bak.lock")
    # R4-L11: missing x-ui.service reports panel-missing instead of corrupt archive
    r_l11 = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        systemctl() {{ [ "${{1:-}}" = "cat" ] && return 1; return 0; }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True)
    assert r_l11.returncode == 1
    out_l11 = r_l11.stdout + r_l11.stderr
    assert "3X-UI panel is not installed" in out_l11 and "corrupt/unreadable" not in out_l11, out_l11

    # R4-L06 + R4-L10 + U26-RACE-01: restores missing govless-webapp.conf, updates go-ports.d & ufw, restarts x-ui
    snip_dst = os.path.join(td, "snippets", "govless-webapp.conf")
    ng_conf = os.path.join(td, "ng.conf")
    ng_link = os.path.join(td, "ng.link")
    www_d = os.path.join(td, "www")
    ports_d = os.path.join(td, "ports.d")
    svc_log = os.path.join(td, "svc.log")
    ufw_log = os.path.join(td, "ufw.log")
    fake_bin = os.path.join(td, "fbin")
    os.makedirs(fake_bin)
    ufw_sh = os.path.join(fake_bin, "ufw")
    open(ufw_sh, "w").write(f'#!/bin/bash\nif [ "$1" = "status" ]; then echo "Status: active"; exit 0; fi\necho "$*" >> {ufw_log!r}\n')
    os.chmod(ufw_sh, 0o755)
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        PATH={fake_bin!r}:"$PATH"
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_dst!r}
        KI_PORTS_DIR={ports_d!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_d!r}; NGINX_SITE_CONF={ng_conf!r}; NGINX_SITE_LINK={ng_link!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{ echo "$*" >> {svc_log!r}; return 0; }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True, check=True)
    assert os.path.isfile(snip_dst), "R4-L06: govless-webapp.conf snippet was not installed"
    assert f"include {snip_dst};" in open(ng_conf).read(), open(ng_conf).read()
    assert "restart x-ui" in open(svc_log).read(), "U26-RACE-01: _restore_restart_services must restart x-ui"
    pj = json.load(open(os.path.join(ports_d, "govless.json")))
    assert any(p["port"] == 25123 and p["role"] == "panel" for p in pj["ports"]), pj
    assert "allow 25123/tcp" in open(ufw_log).read().splitlines(), open(ufw_log).read()

    # U26-SEC-02: _restore_apply_perms O_NOFOLLOW never chmods symlink targets
    victim = os.path.join(td, "victim_root_secret")
    open(victim, "w").write("SECRET")
    os.chmod(victim, 0o600)
    sym_db = os.path.join(rroot, "var/lib/govless/state.db")
    os.remove(sym_db)
    os.symlink(victim, sym_db)
    # Build backup WITHOUT state.db so restore_govless does not replace sym_db before _restore_apply_perms
    nosdb_tgz = os.path.join(td, "nosdb.tgz")
    with tarfile.open(nosdb_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json"):
            tf.add(os.path.join(src, rel), arcname=rel)
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_dst!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_d!r}; NGINX_SITE_CONF={ng_conf!r}; NGINX_SITE_LINK={ng_link!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}; systemctl() {{ return 0; }}
        restore_govless {nosdb_tgz!r}
    """], capture_output=True, text=True, check=True)
    assert (os.stat(victim).st_mode & 0o777) == 0o600, f"U26-SEC-02: symlink target mode changed to {oct(os.stat(victim).st_mode)}"
    assert (os.stat(os.path.join(rroot, "var/lib/govless")).st_mode & 0o777) == 0o750

# 6. R4-L08 + R4-L09 + R4-L10 (mode_switch) + R4-L12 (clean stub deploy)
xui_sh_src = open("lib/xui.sh", encoding="utf-8").read()
assert "/etc/logrotate.d/govless" in xui_sh_src and "/var/www/certbot" in xui_sh_src and "govless-sock" in xui_sh_src and "_remove_ki_lock_file" in xui_sh_src
ms_src = open("lib/mode_switch.sh", encoding="utf-8").read()
assert ms_src.rindex("refresh_go_ports_registry") > ms_src.index("bot_install_phasea"), "R4-L10: mode_switch port refresh must run after Phase-A reconcile"
assert "govless-restart.sh" in ms_src, "R4-L09: mode_switch Pro->Lite removes certbot hook"

with tempfile.TemporaryDirectory() as td:
    le_d = os.path.join(td, "le")
    hook = os.path.join(le_d, "renewal-hooks/deploy/govless-restart.sh")
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    sc_log = os.path.join(td, "sc.log")
    open(os.path.join(fake_bin, "systemctl"), "w").write(
        f'#!/bin/bash\necho "$*" >> {sc_log!r}\n'
        'if [ "$1" = "is-active" ] && [ "$3" = "nginx" ]; then exit "${FAKE_NGINX_INACTIVE:-0}"; fi\nexit 0\n'
    )
    os.chmod(os.path.join(fake_bin, "systemctl"), 0o755)
    subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; GOVLESS_LE_DIR={le_d!r}; _install_certbot_deploy_hook"], check=True)
    # With nginx inactive, deploy hook must NOT reload or restart nginx
    subprocess.run(["bash", hook], env=dict(os.environ, PATH=fake_bin + ":" + os.environ["PATH"], FAKE_NGINX_INACTIVE="3"), check=True)
    sc_txt = open(sc_log).read()
    assert "reload nginx" not in sc_txt and "restart nginx" not in sc_txt, sc_txt
    # teardown_lite_nginx removes govless-restart.sh
    subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/website.sh; GOVLESS_LE_DIR={le_d!r}; NGINX_SITE_CONF={td}/a; NGINX_SITE_LINK={td}/b; systemctl() {{ return 1; }}; teardown_lite_nginx"], check=True)
    assert not os.path.exists(hook), "R4-L09: teardown_lite_nginx must remove govless-restart.sh"

    # R4-L12: deploy_stub_site_clean backs up old template, deletes orphan assets, preserves .well-known
    web_d = os.path.join(td, "www")
    bak_d = os.path.join(td, "site-baks")
    os.makedirs(os.path.join(web_d, ".well-known/acme-challenge"), exist_ok=True)
    open(os.path.join(web_d, "index.html"), "w").write("<html>old</html>")
    open(os.path.join(web_d, "orphan.js"), "w").write("console.log(1);")
    open(os.path.join(web_d, ".well-known/acme-challenge/tok1"), "w").write("KEEP_ME")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        WEBSITE_ROOT={web_d!r}; SITE_BACKUP_DIR={bak_d!r}
        deploy_stub_site_clean
    """], check=True)
    assert not os.path.exists(os.path.join(web_d, "orphan.js")), "R4-L12: orphan template file remained"
    assert open(os.path.join(web_d, ".well-known/acme-challenge/tok1")).read() == "KEEP_ME"
    assert open(os.path.join(web_d, ".govless_template_id")).read().strip() == "__stub__"
    assert any(f.startswith("site_") and f.endswith(".tgz") for f in os.listdir(bak_d)), "R4-L12: no site backup created"

# 7. R4-XE-03, R4-XE-07, R4-XE-08, R4-XE-09, R4-XE-14 (lib/keyinstall.py + lib/xui_api.sh)
spec_ki = importlib.util.spec_from_file_location("ki_r4", "lib/keyinstall.py")
ki = importlib.util.module_from_spec(spec_ki)
spec_ki.loader.exec_module(ki)

with tempfile.TemporaryDirectory() as td:
    # R4-XE-03: _read_kv preserves outer quotes verbatim
    cf = os.path.join(td, "creds")
    open(cf, "w").write('USERNAME=u\nPASSWORD="pass"\n')
    assert ki._read_kv(cf)["PASSWORD"] == '"pass"'
    open(cf, "w").write("USERNAME=u\nPASSWORD='pass'\n")
    assert ki._read_kv(cf)["PASSWORD"] == "'pass'"

    # R4-XE-07: multi-inbound non-443 picks govless-* cleanly
    db_m = os.path.join(td, "multi.db")
    con = sqlite3.connect(db_m)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, enable INTEGER, settings TEXT, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 8440, 'vless', 'govless-pro-tls', 1, ?, ?)", (
        json.dumps({"clients": []}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "g.test", "maxVersion": "1.2"}}),
    ))
    con.execute("INSERT INTO inbounds VALUES(2, 9440, 'vless', 'other-vless', 1, ?, ?)", (
        json.dumps({"clients": []}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "o.test", "maxVersion": "1.3"}}),
    ))
    con.commit(); con.close()
    ib_id, ib_port, _, _ = ki._vless_inbound_full(db_m)
    assert (ib_id, ib_port) == (1, 8440), (ib_id, ib_port)
    r_tls_m = subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui_api.sh; XUI_DB={db_m!r}; get_active_pro_tls_mode"], capture_output=True, text=True, check=True)
    assert r_tls_m.stdout.strip() == "1.2", r_tls_m.stdout

    # R4-XE-08: omitted grpcSettings -> serviceName=&mode=gun; explicit alpn=[] -> no alpn=
    eg = ki._vless_exit("u1", 4, "198.51.100.5", "11111111-1111-4111-8111-111111111111",
                        {"network": "grpc", "security": "tls", "tlsSettings": {"serverName": "a.test", "alpn": ["h2"]}, "grpcSettings": {}},
                        {}, "safari", "a.test")
    assert "serviceName=&mode=gun" in eg["key"] and "serviceName=govless" not in eg["key"], eg
    ea = ki._vless_exit("u1", 4, "198.51.100.5", "11111111-1111-4111-8111-111111111111",
                        {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "a.test", "alpn": [], "maxVersion": "1.2"}},
                        {}, "safari", "a.test")
    assert "alpn=" not in ea["key"], ea

    # R4-XE-09: replay ports[] honors webListen=127.0.0.1, subEnable=false, and default 2053 on missing webPort
    db_r = os.path.join(td, "rep.db")
    con = sqlite3.connect(db_r)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'u1', 'p1')")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [("webPort", "25555"), ("webListen", "127.0.0.1"), ("subEnable", "false"), ("subPort", "35555")])
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, enable INTEGER, settings TEXT, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 8443, 'vless', 'govless-tls', 1, ?, ?)", (
        json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "k-2b9e4d7a-vless-v4"}]}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com", "alpn": ["http/1.1"]}}),
    ))
    con.commit(); con.close()
    cfg_r = os.path.join(td, "cfg.json")
    open(cfg_r, "w").write(json.dumps({"mode": "pro", "domain": "vpn.example.com"}))
    creds_r = os.path.join(td, "creds")
    open(creds_r, "w").write("USERNAME=u1\nPASSWORD=p1\nPORT=25555\nWEB_PATH=/\nURL=https://vpn.example.com:25555/\nMODE=pro\n")
    st_r = os.path.join(td, "st.json")
    open(st_r, "w").write(json.dumps({"with_exits": True, "db": db_r, "config": cfg_r, "creds": creds_r, "version": "1.5.4"}))
    out_r3 = subprocess.run([sys.executable, "-I", "lib/keyinstall.py", "result", "tests/keyinstall/v2_task.json", "ok", "OK", "-", "0", "1", st_r], capture_output=True, text=True, check=True)
    res_r3 = json.loads(out_r3.stdout)
    panel_p = [p for p in res_r3["ports"] if p["role"] == "panel"][0]
    assert panel_p["port"] == 25555 and panel_p["bind"] == "loopback", res_r3["ports"]
    assert not any(p["role"] == "sub" for p in res_r3["ports"]), res_r3["ports"]
    # Delete webPort row (simulate `x-ui setting -reset`) -> panel port defaults to 2053
    con = sqlite3.connect(db_r)
    con.execute("DELETE FROM settings")
    con.commit(); con.close()
    out_r4 = subprocess.run([sys.executable, "-I", "lib/keyinstall.py", "result", "tests/keyinstall/v2_task.json", "ok", "OK", "-", "0", "1", st_r], capture_output=True, text=True, check=True)
    res_r4 = json.loads(out_r4.stdout)
    panel_p4 = [p for p in res_r4["ports"] if p["role"] == "panel"][0]
    assert panel_p4["port"] == 2053 and panel_p4["bind"] == "public", res_r4["ports"]

    # R4-XE-14: set_panel_login accepts spaces & UTF-8 and rejects control chars
    db_xl = os.path.join(td, "xl.db")
    con = sqlite3.connect(db_xl)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'admin', 'old')")
    con.commit(); con.close()
    ki.set_panel_login(db_xl, "adm 1", " lead привет 🔑 ")
    for bad_pw in ("", "a\nb", "a\n", "a\rb", "a\x00b", "a\tb"):
        try:
            ki.set_panel_login(db_xl, "adm", bad_pw)
            raise AssertionError(f"bad password {bad_pw!r} should have failed")
        except ValueError:
            pass
    assert ki.RE_LOGIN.match("admin\n") is None, "Nit-1: RE_LOGIN must reject trailing newline"

# 8. R4-XE-04 + R4-XE-05 + R4-XE-06 + R4-XE-12 + R4-XE-15 (xui_cred_sync.py, xui.sh, xui_api.sh)
spec_xs = importlib.util.spec_from_file_location("xcs_r4", "lib/xui_cred_sync.py")
xcs = importlib.util.module_from_spec(spec_xs)
spec_xs.loader.exec_module(xcs)

with tempfile.TemporaryDirectory() as td:
    db_x = os.path.join(td, "x-ui.db")
    cfg_x = os.path.join(td, "cfg.json")
    creds_x = os.path.join(td, "creds")
    open(cfg_x, "w").write(json.dumps({"mode": "pro", "domain": "pro.example.com", "server_ip": "198.51.100.12"}))
    con = sqlite3.connect(db_x)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', 'pw1')")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, listen TEXT, enable INTEGER)")
    con.executemany("INSERT INTO inbounds VALUES(?,?,?,?,?)", [
        (1, 8443, "vless", "", 1),
        (2, 9443, "vless", "", 0),
        (3, 7443, "vless", "127.0.0.1", 1),
    ])
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [
        ("webPort", "24218"),
        ("webBasePath", "/p/"),
        ("webDomain", "panel-custom.example.com"),
        ("webCertFile", os.path.join(td, "missing.crt")),
        ("webKeyFile", os.path.join(td, "missing.key")),
    ])
    con.commit(); con.close()

    # R4-XE-04 + R4-XE-12: missing cert files -> http:// AND webDomain preferred as host
    assert xcs.sync_credentials_file(db_path=db_x, creds_path=creds_x, cfg_path=cfg_x) == 0
    assert xcs.parse_creds_file(creds_x)["URL"] == "http://panel-custom.example.com:24218/p/"
    # Create cert & key on disk -> https://
    open(os.path.join(td, "missing.crt"), "w").write("CERT")
    open(os.path.join(td, "missing.key"), "w").write("KEY")
    assert xcs.sync_credentials_file(db_path=db_x, creds_path=creds_x, cfg_path=cfg_x) == 0
    assert xcs.parse_creds_file(creds_x)["URL"] == "https://panel-custom.example.com:24218/p/"

    # R4-XE-05 + R4-XE-12 in Bash save_credentials / show_credentials (backslashes literal + webDomain)
    r_sh = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
        XUI_DB={db_x!r}; GOVLESS_CONFIG={cfg_x!r}; CREDENTIALS_FILE={creds_x!r}
        XUI_USER='u\\t1\\\\x'; XUI_PASS='a\\nb\\tc\\\\d\\cX'; XUI_PORT=24218; XUI_WEB_PATH=/p/
        save_credentials
        show_credentials
    """], capture_output=True, text=True, check=True)
    assert "URL=https://panel-custom.example.com:24218/p/" in open(creds_x).read()
    assert "https://panel-custom.example.com:24218/p/" in r_sh.stdout, r_sh.stdout
    assert r"a\nb\tc\\d\cX" in r_sh.stdout and r"u\t1\\x" in r_sh.stdout, r_sh.stdout

    # R4-XE-06: both reconcile_ufw_ports and _reconcile_ufw_ports allow custom VLESS 8443/tcp (skip disabled/loopback)
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    ufw_log_sh = os.path.join(td, "ufw_sh.log")
    ufw_log_py = os.path.join(td, "ufw_py.log")
    open(os.path.join(fake_bin, "ufw"), "w").write(
        '#!/bin/bash\nif [ "$1" = "status" ]; then echo "Status: active"; exit 0; fi\necho "$*" >> "$UFW_TEST_LOG"\n'
    )
    os.chmod(os.path.join(fake_bin, "ufw"), 0o755)
    subprocess.run(
        ["bash", "-c", f"source lib/common.sh; source lib/xui.sh; XUI_DB={db_x!r}; GOVLESS_CONFIG={cfg_x!r}; reconcile_ufw_ports"],
        env=dict(os.environ, PATH=fake_bin + ":" + os.environ["PATH"], UFW_TEST_LOG=ufw_log_sh),
        check=True,
    )
    sh_rules = open(ufw_log_sh).read().splitlines()
    assert "allow 8443/tcp" in sh_rules and "allow 9443/tcp" not in sh_rules and "allow 7443/tcp" not in sh_rules, sh_rules

    old_path, old_log = os.environ.get("PATH", ""), os.environ.get("UFW_TEST_LOG")
    try:
        os.environ["PATH"] = fake_bin + ":" + old_path
        os.environ["UFW_TEST_LOG"] = ufw_log_py
        xcs._reconcile_ufw_ports(db_x, cfg_x)
    finally:
        os.environ["PATH"] = old_path
        if old_log is None: os.environ.pop("UFW_TEST_LOG", None)
        else: os.environ["UFW_TEST_LOG"] = old_log
    py_rules = open(ufw_log_py).read().splitlines()
    assert "allow 8443/tcp" in py_rules and "allow 9443/tcp" not in py_rules and "allow 7443/tcp" not in py_rules, py_rules

    # R4-XE-15: _xui_uses_postgres detects unquoted Environment=XUI_DB_TYPE=postgres and single-quoted 'postgres'
    pg_root = os.path.join(td, "pgroot")
    os.makedirs(os.path.join(pg_root, "etc/systemd/system/x-ui.service.d"), exist_ok=True)
    os.makedirs(os.path.join(pg_root, "etc/default"), exist_ok=True)
    open(os.path.join(pg_root, "etc/systemd/system/x-ui.service.d/override.conf"), "w").write("[Service]\nEnvironment=XUI_DB_TYPE=postgres\n")
    r_p1 = subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui.sh; GOVLESS_XUI_PG_ROOT={pg_root!r}; systemctl() {{ return 1; }}; _xui_uses_postgres && echo YES || echo NO"], capture_output=True, text=True, check=True)
    assert r_p1.stdout.strip() == "YES", r_p1.stdout
    os.remove(os.path.join(pg_root, "etc/systemd/system/x-ui.service.d/override.conf"))
    open(os.path.join(pg_root, "etc/default/x-ui"), "w").write("XUI_DB_TYPE='postgres'\n")
    r_p2 = subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui.sh; GOVLESS_XUI_PG_ROOT={pg_root!r}; systemctl() {{ return 1; }}; _xui_uses_postgres && echo YES || echo NO"], capture_output=True, text=True, check=True)
    assert r_p2.stdout.strip() == "YES", r_p2.stdout
PY
pass "Wave-4 Bash/Lifecycle/3X-UI/Kaskad regressions (R4-L01..L14, R4-BW-11/13, U26-SEC-01/02, R4-XE-03..09/12/14/15)"

# --- Wave-4 post-review closures (S-1, N-1, Nit-3) ---
python3 - <<'PY' || fail "Wave-4 post-review regressions (S-1, N-1, Nit-3) failed"
import json, os, sqlite3, stat, subprocess, tarfile, tempfile, time

with tempfile.TemporaryDirectory() as td:
    # 1. [S-1] U26-SEC-02: restore_govless with FIFO at state.db completes in <1s without blocking or modifying FIFO
    rroot = os.path.join(td, "rroot")
    src = os.path.join(td, "src")
    for d in (
        os.path.join(rroot, "etc/x-ui"),
        os.path.join(rroot, "opt/govless/webapp"),
        os.path.join(rroot, "var/lib/govless"),
        os.path.join(rroot, "etc/govless"),
        os.path.join(src, "etc/x-ui"),
        os.path.join(src, "opt/govless"),
    ):
        os.makedirs(d, exist_ok=True)
    con = sqlite3.connect(os.path.join(src, "etc/x-ui/x-ui.db"))
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', 'pw')")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [("webPort", "25123")])
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, '{\"network\":\"tcp\",\"security\":\"tls\"}')")
    con.commit(); con.close()
    open(os.path.join(src, "opt/govless/config.json"), "w").write(json.dumps({"mode": "pro", "domain": "fifo.example.com", "server_ip": "198.51.100.9", "transport": "tcp"}))
    nosdb_tgz = os.path.join(td, "nosdb.tgz")
    with tarfile.open(nosdb_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json"):
            tf.add(os.path.join(src, rel), arcname=rel)

    fifo_db = os.path.join(rroot, "var/lib/govless/state.db")
    os.mkfifo(fifo_db, 0o600)
    os.chmod(fifo_db, 0o600)
    lock_p = os.path.join(td, "bak.lock")
    snip_dst = os.path.join(td, "snippets", "govless-webapp.conf")
    ng_conf = os.path.join(td, "ng.conf")
    ng_link = os.path.join(td, "ng.link")
    www_d = os.path.join(td, "www")
    t0 = time.monotonic()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_dst!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_d!r}; NGINX_SITE_CONF={ng_conf!r}; NGINX_SITE_LINK={ng_link!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}; systemctl() {{ return 0; }}
        restore_govless {nosdb_tgz!r}
    """], capture_output=True, text=True, timeout=5, check=True)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"S-1: restore_govless hung on FIFO ({elapsed:.2f}s)"
    st_f = os.lstat(fifo_db)
    assert stat.S_ISFIFO(st_f.st_mode) and not stat.S_ISREG(st_f.st_mode)
    assert (st_f.st_mode & 0o777) == 0o600, f"S-1: FIFO mode altered to {oct(st_f.st_mode)}"

    # 2. [N-1] U26-SEC-01/R4-L06: _restore_reconcile_mode_services reconciles govless-sock after install_nginx & restarts nginx
    ord_log = os.path.join(td, "n1_order.log")
    fake_bin = os.path.join(td, "n1_bin")
    os.makedirs(fake_bin)
    n1_snip = os.path.join(td, "n1_snip", "govless-webapp.conf")
    n1_ng_conf = os.path.join(td, "n1_ng.conf")
    n1_www = os.path.join(td, "n1_www")
    n1_opt = os.path.join(td, "n1_opt")
    os.makedirs(os.path.join(n1_opt, "webapp"), exist_ok=True)
    os.makedirs(n1_www, exist_ok=True)
    open(os.path.join(n1_www, "index.html"), "w").write("ok")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        eval "$(awk '/^    _restore_reconcile_mode_services\\(\\)/,/^    \\}}$/' lib/xui.sh)"
        PATH={fake_bin!r}:/usr/bin:/bin
        _rroot="/"
        _cfg_p={os.path.join(src, "opt/govless/config.json")!r}
        _xui_db_p={os.path.join(src, "etc/x-ui/x-ui.db")!r}
        _opt_dir={n1_opt!r}
        GOVLESS_NGINX_SNIPPET={n1_snip!r}
        NGINX_SITE_CONF={n1_ng_conf!r}
        WEBSITE_ROOT={n1_www!r}
        _rpath() {{ printf '%s' "$1"; }}
        install_nginx() {{
            echo "install_nginx" >> {ord_log!r}
            printf '#!/bin/sh\\nexit 0\\n' > {fake_bin!r}/nginx
            chmod +x {fake_bin!r}/nginx
        }}
        getent() {{ [ "${{1:-}}" = "group" ] && [ "${{2:-}}" = "govless-sock" ]; }}
        id() {{ [ "${{1:-}}" = "-u" ] && {{ [ "${{2:-}}" = "www-data" ] || [ "${{2:-}}" = "nginx" ]; }}; }}
        usermod() {{ echo "usermod $*" >> {ord_log!r}; }}
        gpasswd() {{ echo "gpasswd $*" >> {ord_log!r}; }}
        _retire_acme_ip_cert() {{ return 0; }}
        _heal_certbot_webroot_renewal() {{ return 0; }}
        generate_nginx_pro_config() {{ echo "server {{}}" > "$NGINX_SITE_CONF"; }}
        systemctl() {{ echo "systemctl $*" >> {ord_log!r}; return 0; }}
        _restore_reconcile_mode_services
    """], capture_output=True, text=True, check=True)
    events = open(ord_log).read().splitlines()
    assert "install_nginx" in events, events
    assert "usermod -a -G govless-sock www-data" in events, events
    assert "gpasswd -d www-data govless" in events, events
    assert "usermod -a -G govless-sock nginx" in events, events
    assert "gpasswd -d nginx govless" in events, events
    assert "systemctl restart nginx" in events, events
    assert "systemctl reload nginx" not in events, events
    idx_inst = events.index("install_nginx")
    idx_um_w = events.index("usermod -a -G govless-sock www-data")
    idx_gp_w = events.index("gpasswd -d www-data govless")
    idx_um_n = events.index("usermod -a -G govless-sock nginx")
    idx_gp_n = events.index("gpasswd -d nginx govless")
    idx_ng_en = events.index("systemctl enable --now nginx")
    idx_ng_rs = events.index("systemctl restart nginx")
    assert idx_inst < idx_um_w < idx_gp_w < idx_um_n < idx_gp_n < idx_ng_en < idx_ng_rs, events

    # 3. [Nit-3] R4-XE-12: load_credentials rewrites CREDENTIALS_FILE when ONLY webDomain drifts
    db_wd = os.path.join(td, "wd.db")
    cfg_wd = os.path.join(td, "wd.cfg.json")
    creds_wd = os.path.join(td, "wd.creds")
    cert_wd = os.path.join(td, "wd.crt")
    key_wd = os.path.join(td, "wd.key")
    open(cert_wd, "w").write("CERT")
    open(key_wd, "w").write("KEY")
    open(cfg_wd, "w").write(json.dumps({"mode": "pro", "domain": "pro.example.com", "server_ip": "198.51.100.12"}))
    con = sqlite3.connect(db_wd)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', 'pw1')")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY)")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [
        ("webPort", "24218"),
        ("webBasePath", "/p/"),
        ("webCertFile", cert_wd),
        ("webKeyFile", key_wd),
        ("webDomain", "drifted-panel.example.com"),
    ])
    con.commit(); con.close()
    open(creds_wd, "w").write(
        "USERNAME=adm\nPASSWORD=pw1\nPORT=24218\nWEB_PATH=/p/\nURL=https://198.51.100.12:24218/p/\nMODE=pro\n"
    )
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_wd!r}; GOVLESS_CONFIG={cfg_wd!r}; CREDENTIALS_FILE={creds_wd!r}
        load_credentials
    """], capture_output=True, text=True, check=True)
    txt1 = open(creds_wd).read()
    assert "URL=https://drifted-panel.example.com:24218/p/" in txt1, txt1

    # Idempotency check: second load_credentials with matching webDomain must NOT rewrite inode
    ino1 = os.stat(creds_wd).st_ino
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_wd!r}; GOVLESS_CONFIG={cfg_wd!r}; CREDENTIALS_FILE={creds_wd!r}
        load_credentials
    """], capture_output=True, text=True, check=True)
    assert os.stat(creds_wd).st_ino == ino1, "Nit-3: unchanged webDomain should not rewrite CREDENTIALS_FILE"

    # IPv6 webDomain drift -> bracketed host in URL, and idempotent on repeat
    con = sqlite3.connect(db_wd)
    con.execute("UPDATE settings SET value='2001:db8::9' WHERE key='webDomain'")
    con.commit(); con.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_wd!r}; GOVLESS_CONFIG={cfg_wd!r}; CREDENTIALS_FILE={creds_wd!r}
        load_credentials
    """], capture_output=True, text=True, check=True)
    txt2 = open(creds_wd).read()
    assert "URL=https://[2001:db8::9]:24218/p/" in txt2, txt2
    ino2 = os.stat(creds_wd).st_ino
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_wd!r}; GOVLESS_CONFIG={cfg_wd!r}; CREDENTIALS_FILE={creds_wd!r}
        load_credentials
    """], capture_output=True, text=True, check=True)
    assert os.stat(creds_wd).st_ino == ino2, "Nit-3: bracketed IPv6 webDomain should be idempotent"
PY
pass "Wave-4 post-review closures (S-1 FIFO DoS, N-1 nginx govless-sock reconcile, Nit-1 RE_LOGIN \\Z, Nit-3 load_credentials webDomain drift)"

# --- Wave-5 Slice A regression checks (S-1..S-3, N-1..N-3, Nit-1, R5-D-01/06/07, R5-XU-01..05, R5-UI-02/08) ---
python3 - <<'PY' || fail "Wave-5 Slice A regression checks failed"
import glob, http.server, json, os, re, socketserver, sqlite3, stat, subprocess, sys, tarfile, tempfile, threading

# 1. S-1 (static): every non-comment curl invocation in non-phase-a production files passes -q first
prod_files = [
    "bootstrap.sh", "install.sh", "govless.sh", "self_signed_cert.sh", "deploy_pro.sh",
] + sorted(glob.glob("lib/*.sh")) + sorted(glob.glob("lib/*.py"))
missing_q = []
for f in prod_files:
    for lineno, line in enumerate(open(f, encoding="utf-8"), 1):
        s = line.lstrip()
        if s.startswith("#"):
            continue
        code = re.sub(r'(?<!\$)#.*$', '', line) if '"' not in line and "'" not in line else line
        for m in re.finditer(r'(?:^|[|;&(`"\s])curl\s+([^\s#]+)', code):
            prefix = code[:m.start()]
            if re.search(r'(apt-get\b|install\b|CRITICAL_DEPS=|KI_PKG_WATCH=|for\s+cmd2\s+in|\[curl\]=|command\s+-v\s*$)', prefix):
                continue
            if m.group(1) != "-q":
                missing_q.append((f, lineno, line.rstrip()))
        for m in re.finditer(r'\[\s*["\']curl["\']\s*,\s*["\']([^"\']+)["\']', line):
            if m.group(1) != "-q":
                missing_q.append((f, lineno, line.rstrip()))
assert not missing_q, f"S-1: curl invocations without -q first: {missing_q}"

# 1b. S-1 (live): hostile $HOME/.curlrc containing -i and --fail does not corrupt gv_fetch or api_login
class _HostileCurlHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass
    def do_GET(self):
        if self.path == "/ok":
            body = b'{"success":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/csrf-token":
            body = b'{"token":"tok123"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    def do_POST(self):
        ln = int(self.headers.get("Content-Length") or 0)
        if ln > 0:
            self.rfile.read(ln)
        body = b'{"success":true,"msg":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Set-Cookie", "3x-ui=sess1; Path=/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

with tempfile.TemporaryDirectory() as td:
    hostile_home = os.path.join(td, "home")
    os.makedirs(hostile_home)
    open(os.path.join(hostile_home, ".curlrc"), "w").write("-i\n--fail\n")
    srv = socketserver.TCPServer(("127.0.0.1", 0), _HostileCurlHandler)
    port = srv.server_address[1]
    t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
    t_srv.start()
    try:
        out_f = os.path.join(td, "fetched.json")
        cookie_f = os.path.join(td, "cookie.txt")
        env_h = dict(os.environ, HOME=hostile_home)
        # Sanity check: raw curl WITHOUT -q is indeed poisoned by hostile .curlrc
        raw_r = subprocess.run(
            ["curl", "-s", f"http://127.0.0.1:{port}/ok"],
            env=env_h, capture_output=True, text=True, check=True,
        )
        assert "HTTP/1." in raw_r.stdout, f"Hostile .curlrc was not loaded by curl: {raw_r.stdout!r}"
        # gv_fetch & api_login MUST remain immune under hostile $HOME/.curlrc
        r_s1 = subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
            gv_fetch "http://127.0.0.1:{port}/ok" {out_f!r} 10
            API_BASE="http://127.0.0.1:{port}"
            XUI_USER="adm"; XUI_PASS="pw"
            api_login {cookie_f!r}
            code404=$(curl -q -s -o /dev/null -w '%{{http_code}}' "http://127.0.0.1:{port}/404")
            printf 'CODE404=%s\\n' "$code404"
        """], env=env_h, capture_output=True, text=True, check=True)
        fetched = open(out_f).read()
        assert fetched == '{"success":true}', f"S-1: gv_fetch polluted by .curlrc: {fetched!r}"
        assert "CODE404=404" in r_s1.stdout, r_s1.stdout
    finally:
        srv.shutdown()
        srv.server_close()

# 2. S-2: obtain_ssl_certificate & _govless_issue_panel_cert allow 80/tcp ONLY when ufw is already active
with tempfile.TemporaryDirectory() as td:
    fbin = os.path.join(td, "bin")
    os.makedirs(fbin)
    ev_log = os.path.join(td, "ev.log")
    open(os.path.join(fbin, "ufw"), "w").write(f"""#!/bin/bash
if [ "$1" = "status" ]; then
    echo "Status: ${{FAKE_UFW_STATE:-active}}"
    exit 0
fi
echo "ufw $*" >> {ev_log!r}
exit 0
""")
    os.chmod(os.path.join(fbin, "ufw"), 0o755)
    open(os.path.join(fbin, "certbot"), "w").write(f"""#!/bin/bash
echo "certbot $*" >> {ev_log!r}
exit 0
""")
    os.chmod(os.path.join(fbin, "certbot"), 0o755)
    env_u = dict(os.environ, PATH=fbin + ":" + os.environ["PATH"])
    # Active UFW -> allows 80/tcp before certbot, never enables ufw
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        export FAKE_UFW_STATE=active
        NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        generate_nginx_temp_config() {{ : > "$NGINX_SITE_CONF"; }}
        systemctl() {{ echo "systemctl $*" >> {ev_log!r}; return 0; }}
        sleep() {{ return 0; }}
        obtain_ssl_certificate "s2-active.invalid" ""
    """], env=env_u, capture_output=True, text=True, check=True)
    evs = open(ev_log).read().splitlines()
    assert "ufw allow 80/tcp" in evs, evs
    assert not any("ufw enable" in e for e in evs), evs
    assert evs.index("ufw allow 80/tcp") < next(i for i, e in enumerate(evs) if e.startswith("certbot ")), evs

    # Inactive UFW -> never touches ufw
    open(ev_log, "w").write("")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        export FAKE_UFW_STATE=inactive
        NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        generate_nginx_temp_config() {{ : > "$NGINX_SITE_CONF"; }}
        systemctl() {{ return 0; }}; sleep() {{ return 0; }}
        obtain_ssl_certificate "s2-inactive.invalid" ""
    """], env=env_u, capture_output=True, text=True, check=True)
    evs_inact = open(ev_log).read().splitlines()
    assert not any(e.startswith("ufw ") for e in evs_inact), evs_inact

    # _govless_issue_panel_cert with pre-active UFW -> allows 80/tcp before acme.sh --issue
    open(ev_log, "w").write("")
    fake_home = os.path.join(td, "acme_home")
    os.makedirs(os.path.join(fake_home, ".acme.sh"))
    open(os.path.join(fake_home, ".acme.sh/acme.sh"), "w").write(f"""#!/bin/bash
echo "acme $*" >> {ev_log!r}
exit 1
""")
    os.chmod(os.path.join(fake_home, ".acme.sh/acme.sh"), 0o755)
    open(os.path.join(fbin, "socat"), "w").write("#!/bin/sh\nexit 0\n")
    os.chmod(os.path.join(fbin, "socat"), 0o755)
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        export HOME={fake_home!r} FAKE_UFW_STATE=active
        systemctl() {{ return 1; }}; check_port() {{ return 0; }}; ensure_cron_installed() {{ return 0; }}
        _govless_issue_panel_cert "198.51.100.55" {os.path.join(td, 'c.pem')!r} {os.path.join(td, 'k.pem')!r} || true
    """], env=env_u, capture_output=True, text=True, check=True)
    evs_p = open(ev_log).read().splitlines()
    assert "ufw allow 80/tcp" in evs_p, evs_p
    assert evs_p.index("ufw allow 80/tcp") < next(i for i, e in enumerate(evs_p) if e.startswith("acme --issue")), evs_p

# 3. S-3: IPv6-only VPS passes check_dns on normalized AAAA, rejects foreign AAAA, prints AAAA hint
r_s3 = subprocess.run(["bash", "-c", """
    set -euo pipefail
    source lib/common.sh; source lib/i18n.sh; load_language en
    export GOVLESS_LOCAL_IPV6="2a01:e5c0:33d4::2"
    resolve_domain_a() { return 1; }
    resolve_domain_aaaa() { printf '2a01:e5c0:33d4:0:0:0:0:2\\n'; }
    check_dns "ipv6only.example.com" "2a01:e5c0:33d4::2" && echo "V6_OK=1"

    # Conflicting foreign AAAA must still fail
    resolve_domain_aaaa() { printf '2a01:e5c0:33d4::2\\n2001:db8::99\\n'; }
    if check_dns "ipv6only.example.com" "2a01:e5c0:33d4::2"; then
        echo "V6_CONFLICT=UNEXPECTED_PASS"
    else
        echo "V6_CONFLICT=REJECTED:$DNS_BAD_AAAA"
    fi

    # Missing AAAA -> dns_wait_or_choose prints AAAA hint (EN & RU)
    resolve_domain_aaaa() { return 1; }
    out_en=$(printf '2\\n' | dns_wait_or_choose "ipv6only.example.com" "2a01:e5c0:33d4::2" 2>&1 || true)
    printf 'EN_OUT<<%s>>\\n' "$out_en"
    load_language ru
    out_ru=$(printf '2\\n' | dns_wait_or_choose "ipv6only.example.com" "2a01:e5c0:33d4::2" 2>&1 || true)
    printf 'RU_OUT<<%s>>\\n' "$out_ru"
"""], capture_output=True, text=True, check=True)
assert "V6_OK=1" in r_s3.stdout, r_s3.stdout
assert "V6_CONFLICT=REJECTED:2001:db8::99" in r_s3.stdout, r_s3.stdout
assert "Set this AAAA record:" in r_s3.stdout and "AAAA  ipv6only.example.com  →  2a01:e5c0:33d4::2" in r_s3.stdout, r_s3.stdout
assert "A  ipv6only.example.com" not in r_s3.stdout.replace("AAAA  ipv6only.example.com", ""), r_s3.stdout
assert "Поставь AAAA-запись:" in r_s3.stdout, r_s3.stdout

# 4. N-1 + R5-UI-02 + R5-D-06: restore_govless KI/CTL-only guard, deferred nginx reload, mktemp staging, 02750 var_dir, backup skips symlink/FIFO
with tempfile.TemporaryDirectory() as td:
    src = os.path.join(td, "src")
    rroot = os.path.join(td, "rroot")
    for p in (
        os.path.join(src, "etc/x-ui"), os.path.join(src, "opt/govless"), os.path.join(src, "var/lib/govless"),
        os.path.join(rroot, "etc/x-ui"), os.path.join(rroot, "opt/govless/webapp"), os.path.join(rroot, "var/lib/govless"),
        os.path.join(rroot, "etc/systemd/system"), os.path.join(rroot, "var/lib/govless-keyinstall"),
    ):
        os.makedirs(p, exist_ok=True)
    con = sqlite3.connect(os.path.join(src, "etc/x-ui/x-ui.db"))
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', 'pw')")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.execute("INSERT INTO settings VALUES('webPort', '25123')")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, '{\"network\":\"tcp\",\"security\":\"tls\"}')")
    con.commit(); con.close()
    open(os.path.join(src, "opt/govless/config.json"), "w").write(json.dumps({"mode": "pro", "domain": "ki.example.com", "server_ip": "198.51.100.20", "transport": "tcp"}))
    con_s = sqlite3.connect(os.path.join(src, "var/lib/govless/state.db"))
    con_s.execute("CREATE TABLE t(x TEXT)")
    con_s.commit(); con_s.close()
    # R5-D-06: plant symlink state.db-wal and FIFO state.db-shm next to real state.db, run backup_govless
    victim_s = os.path.join(td, "secret_root_file")
    open(victim_s, "w").write("TOP_SECRET")
    os.symlink(victim_s, os.path.join(src, "var/lib/govless/state.db-wal"))
    os.mkfifo(os.path.join(src, "var/lib/govless/state.db-shm"))
    bak_dir = os.path.join(td, "backups")
    lock_p = os.path.join(td, "bak.lock")
    r_bk = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        export COPYFILE_DISABLE=1
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        GOVLESS_BACKUP_LOCK={lock_p!r}
        XUI_DB={os.path.join(src, 'etc/x-ui/x-ui.db')!r}
        GOVLESS_CONFIG={os.path.join(src, 'opt/govless/config.json')!r}
        GOVLESS_STATE_DB={os.path.join(src, 'var/lib/govless/state.db')!r}
        CREDENTIALS_FILE={os.path.join(td, 'nonexistent_creds')!r}
        backup_govless {bak_dir!r}
    """], capture_output=True, text=True, check=True, timeout=15)
    bk_line = [ln for ln in r_bk.stdout.splitlines() if ln.startswith("BACKUP_FILE=")][0]
    bk_tgz = bk_line.split("=", 1)[1]
    src_pref = src.lstrip("/") + "/"
    with tarfile.open(bk_tgz, "r:gz") as tf:
        members = tf.getmembers()
        src_members = [m for m in members if m.name.startswith(src_pref)]
        assert all(m.isfile() for m in members), [(m.name, m.type) for m in members]
        assert not any(m.name.endswith(("state.db-wal", "state.db-shm")) for m in src_members), [m.name for m in src_members]
        assert any(m.name.endswith("state.db") for m in src_members), [m.name for m in src_members]
    # Validate archive is accepted by _validate_and_stage_backup_tgz
    st_bk = os.path.join(td, "stage_bk")
    os.makedirs(st_bk)
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={os.path.join(src, 'etc/x-ui/x-ui.db')!r}
        GOVLESS_CONFIG={os.path.join(src, 'opt/govless/config.json')!r}
        GOVLESS_STATE_DB={os.path.join(src, 'var/lib/govless/state.db')!r}
        CREDENTIALS_FILE={os.path.join(td, 'nonexistent_creds')!r}
        _validate_and_stage_backup_tgz {bk_tgz!r} {st_bk!r}
    """], capture_output=True, text=True, check=True)

    # Build clean Pro backup for N-1 & R5-UI-02 restore checks
    pro_tgz = os.path.join(td, "pro_n1.tgz")
    with tarfile.open(pro_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json", "var/lib/govless/state.db"):
            tf.add(os.path.join(src, rel), arcname=rel)

    # N-1: CTL_ONLY=1 key-install node (KI_ACTIVE=1 + state.json + govlessctl.service + webapp/) must NOT get govless-webapp.conf
    open(os.path.join(rroot, "etc/systemd/system/govlessctl.service"), "w").write("[Unit]\n")
    open(os.path.join(rroot, "var/lib/govless-keyinstall/state.json"), "w").write("{}\n")
    snip_ki = os.path.join(td, "snip_ki/govless-webapp.conf")
    ng_ki = os.path.join(td, "ng_ki.conf")
    ng_ki_lnk = os.path.join(td, "ng_ki.link")
    www_ki = os.path.join(td, "www_ki")
    svc_ki = os.path.join(td, "svc_ki.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        KI_ACTIVE=1; KI_STATE={os.path.join(rroot, 'var/lib/govless-keyinstall/state.json')!r}
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_ki!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_ki!r}; NGINX_SITE_CONF={ng_ki!r}; NGINX_SITE_LINK={ng_ki_lnk!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{
            echo "$*" >> {svc_ki!r}
            [ "${{1:-}}" = "cat" ] && [ "${{2:-}}" = "govless-bot.service" ] && return 1
            return 0
        }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True, check=True)
    assert not os.path.exists(snip_ki), "N-1: govless-webapp.conf leaked onto CTL_ONLY key-install node"
    assert "govless-webapp.conf" not in open(ng_ki).read() or "not installed" in open(ng_ki).read(), open(ng_ki).read()
    # R5-D-06: /var/lib/govless has setgid 02750 after restore
    assert (os.stat(os.path.join(rroot, "var/lib/govless")).st_mode & 0o7777) == 0o2750, oct(os.stat(os.path.join(rroot, "var/lib/govless")).st_mode)
    assert ".restore.$$" not in open("lib/xui.sh", encoding="utf-8").read(), "R5-D-06: predictable .restore.$$ must be replaced with mktemp"

    # R5-UI-02: GOVLESS_DEFER_XUI_RESTART=1 + nginx already active -> graceful reload, NEVER synchronous restart nginx
    svc_def = os.path.join(td, "svc_def.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_DEFER_XUI_RESTART=1
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_ki!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_ki!r}; NGINX_SITE_CONF={ng_ki!r}; NGINX_SITE_LINK={ng_ki_lnk!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{
            echo "$*" >> {svc_def!r}
            [ "${{1:-}}" = "cat" ] && [ "${{2:-}}" = "govless-bot.service" ] && return 1
            return 0
        }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True, check=True)
    def_lines = open(svc_def).read().splitlines()
    assert "reload nginx" in def_lines, def_lines
    assert "restart nginx" not in def_lines, f"R5-UI-02: synchronous restart nginx severed RPC: {def_lines}"

    # R5-UI-02 negative: GOVLESS_DEFER_XUI_RESTART=1 + nginx INACTIVE -> still starts/restarts nginx
    svc_inact = os.path.join(td, "svc_inact.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_DEFER_XUI_RESTART=1
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_ki!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_ki!r}; NGINX_SITE_CONF={ng_ki!r}; NGINX_SITE_LINK={ng_ki_lnk!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{
            echo "$*" >> {svc_inact!r}
            [ "${{1:-}}" = "is-active" ] && [ "${{3:-}}" = "nginx" ] && return 3
            [ "${{1:-}}" = "cat" ] && [ "${{2:-}}" = "govless-bot.service" ] && return 1
            return 0
        }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True, check=True)
    inact_lines = open(svc_inact).read().splitlines()
    assert "restart nginx" in inact_lines, inact_lines

    # R5-REV-02: planted FIFO at state.db-journal is unlinked during restore_govless
    # and StateDB opens and writes the restored DB cleanly without ELOOP.
    journal_fifo = os.path.join(rroot, "var/lib/govless/state.db-journal")
    if os.path.lexists(journal_fifo):
        os.unlink(journal_fifo)
    os.mkfifo(journal_fifo)
    assert os.path.lexists(journal_fifo)
    restored_sdb = os.path.join(rroot, "var/lib/govless/state.db")
    old_ino = os.stat(restored_sdb).st_ino if os.path.exists(restored_sdb) else None
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_ki!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_ki!r}; NGINX_SITE_CONF={ng_ki!r}; NGINX_SITE_LINK={ng_ki_lnk!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{
            [ "${{1:-}}" = "cat" ] && [ "${{2:-}}" = "govless-bot.service" ] && return 1
            return 0
        }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True, check=True)
    assert not os.path.lexists(journal_fifo), "R5-REV-02: state.db-journal FIFO survived restore_govless"
    st_after = os.stat(restored_sdb)
    if old_ino is not None:
        assert st_after.st_ino != old_ino, "R5-REV-05: restore_govless must replace state.db inode atomically"
    assert (st_after.st_mode & 0o777) == 0o660, oct(st_after.st_mode)
    import sys as _sys
    _pa_dir = os.path.abspath("phase-a")
    if _pa_dir not in _sys.path:
        _sys.path.insert(0, _pa_dir)
    from govlessctl.state_db import StateDB as _StateDB
    _sdb_check = _StateDB(restored_sdb)
    try:
        _sdb_check.audit("1", "r5.rev02.check", "ok", None, {"ok": True})
    finally:
        _sdb_check.close()

    # R5-REV-04: Pro -> Lite restore with GOVLESS_DEFER_XUI_RESTART=1 disables nginx
    # without synchronous `stop nginx` or `restart nginx` (and non-deferred still stops nginx).
    lite_src = os.path.join(td, "lite_src")
    for p in (os.path.join(lite_src, "etc/x-ui"), os.path.join(lite_src, "opt/govless"), os.path.join(lite_src, "var/lib/govless")):
        os.makedirs(p, exist_ok=True)
    open(os.path.join(lite_src, "opt/govless/config.json"), "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.20"}))
    import shutil as _shutil
    _shutil.copyfile(os.path.join(src, "etc/x-ui/x-ui.db"), os.path.join(lite_src, "etc/x-ui/x-ui.db"))
    _shutil.copyfile(os.path.join(src, "var/lib/govless/state.db"), os.path.join(lite_src, "var/lib/govless/state.db"))
    lite_tgz = os.path.join(td, "lite_rev04.tgz")
    with tarfile.open(lite_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "opt/govless/config.json", "var/lib/govless/state.db"):
            tf.add(os.path.join(lite_src, rel), arcname=rel)
    rroot_lite = os.path.join(td, "rroot_lite")
    for p in (os.path.join(rroot_lite, "etc/x-ui"), os.path.join(rroot_lite, "opt/govless"), os.path.join(rroot_lite, "var/lib/govless")):
        os.makedirs(p, exist_ok=True)
    empty_sites = os.path.join(td, "empty_sites_enabled")
    empty_confd = os.path.join(td, "empty_conf_d")
    empty_le = os.path.join(td, "empty_le")
    os.makedirs(empty_sites, exist_ok=True)
    os.makedirs(empty_confd, exist_ok=True)
    os.makedirs(empty_le, exist_ok=True)
    svc_lite_def = os.path.join(td, "svc_lite_def.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        KI_ACTIVE=0; KI_STATE={os.path.join(td, 'no_ki_state.json')!r}
        GOVLESS_DEFER_XUI_RESTART=1
        GOVLESS_RESTORE_ROOT={rroot_lite!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        GOVLESS_NGINX_SITES_ENABLED={empty_sites!r}; GOVLESS_NGINX_CONF_D={empty_confd!r}; GOVLESS_LE_DIR={empty_le!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_ki!r}; NGINX_SITE_CONF={ng_ki!r}; NGINX_SITE_LINK={ng_ki_lnk!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{
            echo "$*" >> {svc_lite_def!r}
            [ "${{1:-}}" = "cat" ] && [ "${{2:-}}" != "x-ui" ] && return 1
            return 0
        }}
        restore_govless {lite_tgz!r}
    """], capture_output=True, text=True, check=True)
    lite_def_lines = open(svc_lite_def).read().splitlines()
    assert "disable nginx" in lite_def_lines, lite_def_lines
    assert "stop nginx" not in lite_def_lines, f"R5-REV-04: sync stop nginx severed Pro->Lite RPC: {lite_def_lines}"
    assert "restart nginx" not in lite_def_lines, f"R5-REV-04: unexpected sync restart nginx: {lite_def_lines}"

    svc_lite_sync = os.path.join(td, "svc_lite_sync.log")
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        KI_ACTIVE=0; KI_STATE={os.path.join(td, 'no_ki_state.json')!r}
        GOVLESS_DEFER_XUI_RESTART=0
        GOVLESS_RESTORE_ROOT={rroot_lite!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        GOVLESS_NGINX_SITES_ENABLED={empty_sites!r}; GOVLESS_NGINX_CONF_D={empty_confd!r}; GOVLESS_LE_DIR={empty_le!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_ki!r}; NGINX_SITE_CONF={ng_ki!r}; NGINX_SITE_LINK={ng_ki_lnk!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{
            echo "$*" >> {svc_lite_sync!r}
            [ "${{1:-}}" = "cat" ] && [ "${{2:-}}" != "x-ui" ] && return 1
            return 0
        }}
        restore_govless {lite_tgz!r}
    """], capture_output=True, text=True, check=True)
    lite_sync_lines = open(svc_lite_sync).read().splitlines()
    assert "stop nginx" in lite_sync_lines and "disable nginx" in lite_sync_lines, lite_sync_lines

    # R5-REV-05: pre-creating <rroot>/var/lib/govless/state.db as a directory causes
    # restore_govless to fail non-zero and roll back instead of nesting temp files inside it.
    rroot_dir = os.path.join(td, "rroot_dir_trap")
    for p in (os.path.join(rroot_dir, "etc/x-ui"), os.path.join(rroot_dir, "opt/govless"), os.path.join(rroot_dir, "var/lib/govless/state.db")):
        os.makedirs(p, exist_ok=True)
    pre_cfg_path = os.path.join(rroot_dir, "opt/govless/config.json")
    pre_cfg_json = json.dumps({"mode": "lite", "marker": "pre-rollback"})
    open(pre_cfg_path, "w").write(pre_cfg_json)
    r_dir_trap = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        SCRIPT_DIR="$PWD"
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/xui.sh
        KI_ACTIVE=0; KI_STATE={os.path.join(td, 'no_ki_state.json')!r}
        GOVLESS_RESTORE_ROOT={rroot_dir!r}; GOVLESS_BACKUP_LOCK={lock_p!r}; GOVLESS_NGINX_SNIPPET={snip_ki!r}
        GOVLESS_NGINX_SITES_ENABLED={empty_sites!r}; GOVLESS_NGINX_CONF_D={empty_confd!r}; GOVLESS_LE_DIR={empty_le!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        WEBSITE_ROOT={www_ki!r}; NGINX_SITE_CONF={ng_ki!r}; NGINX_SITE_LINK={ng_ki_lnk!r}
        sleep() {{ return 0; }}; nginx() {{ return 0; }}
        systemctl() {{
            [ "${{1:-}}" = "cat" ] && [ "${{2:-}}" != "x-ui" ] && return 1
            return 0
        }}
        restore_govless {pro_tgz!r}
    """], capture_output=True, text=True)
    assert r_dir_trap.returncode != 0, f"R5-REV-05: restore_govless unexpectedly succeeded over directory state.db: {r_dir_trap.stdout} {r_dir_trap.stderr}"
    assert "not installed" not in (r_dir_trap.stdout + r_dir_trap.stderr), f"R5-REV-05: failed before copy step: {r_dir_trap.stderr}"
    state_db_dir = os.path.join(rroot_dir, "var/lib/govless/state.db")
    assert os.path.isdir(state_db_dir), "R5-REV-05: pre-existing directory should remain untouched"
    assert os.listdir(state_db_dir) == [], f"R5-REV-05: nested temp file inside state.db directory: {os.listdir(state_db_dir)}"
    assert json.loads(open(pre_cfg_path).read()).get("marker") == "pre-rollback", "R5-REV-05: config.json was not rolled back on copy failure"

# 5. N-2 + Nit-1: mode_switch pro preserves $WEBSITE_ROOT on ACME fail, cleans orphans on success, and honors empty $3 / existing cert
with tempfile.TemporaryDirectory() as td:
    www_n2 = os.path.join(td, "www")
    os.makedirs(os.path.join(www_n2, ".well-known/acme-challenge"))
    open(os.path.join(www_n2, "index.html"), "w").write("CUSTOM_SITE_ORIG")
    open(os.path.join(www_n2, "orphan.css"), "w").write("body{}")
    open(os.path.join(www_n2, ".well-known/acme-challenge/tok1"), "w").write("ok")
    bak_site = os.path.join(td, "site-backups")
    le_n2 = os.path.join(td, "le")
    cfg_n2 = os.path.join(td, "cfg.json")
    open(cfg_n2, "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.30"}))

    # 5a. ACME failure must NOT clobber index.html or orphan.css
    subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/mode_switch.sh
        GOVLESS_CONFIG={cfg_n2!r}; GOVLESS_LE_DIR={le_n2!r}
        WEBSITE_ROOT={www_n2!r}; SITE_BACKUP_DIR={bak_site!r}
        NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        load_credentials() {{ return 0; }}; setup_api_base() {{ return 0; }}; wait_for_api() {{ return 0; }}
        api_login_or_recover_safe() {{ return 0; }}
        mode_switch_extract_clients() {{ printf '{{"inbound_id":1,"current_transport":"tcp","current_fp":"safari","client_count":1}}' > "$(_gv_runtime_dir)/govless_mode_switch_meta.json"; return 0; }}
        mode_switch_snapshot_inbound() {{ return 0; }}; get_server_ip() {{ echo "198.51.100.30"; }}
        check_dns() {{ return 0; }}; install_nginx() {{ return 0; }}; install_certbot() {{ return 0; }}
        obtain_ssl_certificate() {{ return 1; }}; teardown_lite_nginx() {{ return 0; }}
        switch_mode pro "n2.example.com" "" || true
    """], input="bad-stdin\nbad-stdin\n", capture_output=True, text=True, check=True)
    assert open(os.path.join(www_n2, "index.html")).read() == "CUSTOM_SITE_ORIG", "N-2: ACME fail clobbered index.html"
    assert os.path.isfile(os.path.join(www_n2, "orphan.css")), "N-2: ACME fail deleted orphan.css"

    # 5b. ACME success uses deploy_stub_site_clean (archives old site, removes orphan.css, preserves .well-known)
    #     AND Nit-1: empty $3 does NOT prompt for email
    r_n2_ok = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/mode_switch.sh
        GOVLESS_CONFIG={cfg_n2!r}; GOVLESS_LE_DIR={le_n2!r}
        WEBSITE_ROOT={www_n2!r}; SITE_BACKUP_DIR={bak_site!r}
        NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        load_credentials() {{ return 0; }}; setup_api_base() {{ return 0; }}; wait_for_api() {{ return 0; }}
        api_login_or_recover_safe() {{ return 0; }}
        mode_switch_extract_clients() {{ printf '{{"inbound_id":1,"current_transport":"tcp","current_fp":"safari","client_count":1}}' > "$(_gv_runtime_dir)/govless_mode_switch_meta.json"; return 0; }}
        mode_switch_snapshot_inbound() {{ return 0; }}; mode_switch_restore_inbound_snapshot() {{ return 0; }}
        get_server_ip() {{ echo "198.51.100.30"; }}; check_dns() {{ return 0; }}
        install_nginx() {{ return 0; }}; install_certbot() {{ return 0; }}; setup_ssl_auto_renewal() {{ return 0; }}
        obtain_ssl_certificate() {{ return 0; }}; generate_nginx_pro_config() {{ : > "$NGINX_SITE_CONF"; }}
        systemctl() {{ return 0; }}; teardown_lite_nginx() {{ return 0; }}
        api_delete_inbound() {{ return 1; }}
        switch_mode pro "n2.example.com" "" || true
    """], input="not-an-email\nnot-an-email\n", capture_output=True, text=True, check=True)
    out_n2 = r_n2_ok.stdout + r_n2_ok.stderr
    assert "does not look like an email" not in out_n2, f"Nit-1: explicit empty $3 still prompted: {out_n2}"
    assert "Server is running" in open(os.path.join(www_n2, "index.html")).read()
    assert not os.path.exists(os.path.join(www_n2, "orphan.css")), "N-2: orphan.css not removed"
    assert os.path.isfile(os.path.join(www_n2, ".well-known/acme-challenge/tok1")), "N-2: .well-known lost"
    assert len(glob.glob(os.path.join(bak_site, "site_*.tgz"))) == 1, "N-2: old site not backed up"

    # 5c. Nit-1: 2-arg switch_mode pro <domain> skips email prompt when cert already exists
    os.makedirs(os.path.join(le_n2, "live/reuse.example.com"))
    open(os.path.join(le_n2, "live/reuse.example.com/fullchain.pem"), "w").write("CERT\n")
    open(os.path.join(le_n2, "live/reuse.example.com/privkey.pem"), "w").write("KEY\n")
    r_nit1 = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh; source lib/mode_switch.sh
        GOVLESS_CONFIG={cfg_n2!r}; GOVLESS_LE_DIR={le_n2!r}
        WEBSITE_ROOT={www_n2!r}
        NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        load_credentials() {{ return 0; }}; setup_api_base() {{ return 0; }}; wait_for_api() {{ return 0; }}
        api_login_or_recover_safe() {{ return 0; }}
        mode_switch_extract_clients() {{ printf '{{"inbound_id":1,"current_transport":"tcp","current_fp":"safari","client_count":1}}' > "$(_gv_runtime_dir)/govless_mode_switch_meta.json"; return 0; }}
        mode_switch_snapshot_inbound() {{ return 0; }}; mode_switch_restore_inbound_snapshot() {{ return 0; }}
        get_server_ip() {{ echo "198.51.100.30"; }}; check_dns() {{ return 0; }}
        install_nginx() {{ return 0; }}; generate_nginx_pro_config() {{ : > "$NGINX_SITE_CONF"; }}
        systemctl() {{ return 0; }}; teardown_lite_nginx() {{ return 0; }}; _heal_certbot_webroot_renewal() {{ return 0; }}
        api_delete_inbound() {{ return 1; }}
        switch_mode pro "reuse.example.com" || true
    """], input="not-an-email\nnot-an-email\n", capture_output=True, text=True, check=True)
    out_nit1 = r_nit1.stdout + r_nit1.stderr
    assert "does not look like an email" not in out_nit1 and "Email for Let" not in out_nit1, f"Nit-1: existing cert prompted for email: {out_nit1}"

# 6. N-3: self_signed_cert.sh uses tolerant noninteractive apt-get update || true + Lock Timeout
ssc_src = open("self_signed_cert.sh", encoding="utf-8").read()
assert "apt-get update && apt-get install" not in ssc_src, "N-3: unguarded apt-get update && install remains"
assert "DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 update -qq || true" in ssc_src, "N-3: missing tolerant apt-get update"
assert "DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y expect qrencode curl sqlite3" in ssc_src, "N-3: missing locked apt-get install"

# 7. R5-D-01: root:www-data ownership + deploy_stub_site rejects symlink webroot & atomically replaces symlink/FIFO
ws_src = open("lib/website.sh", encoding="utf-8").read()
assert "chown -R www-data:www-data" not in ws_src and "chown -Rh www-data:www-data" not in ws_src, "R5-D-01: www-data:www-data ownership remains in lib/website.sh"
assert "root:www-data" in ws_src, "R5-D-01: missing root:www-data ownership"
with tempfile.TemporaryDirectory() as td:
    victim = os.path.join(td, "root_secret")
    open(victim, "w").write("DO_NOT_OVERWRITE")
    real_dir = os.path.join(td, "real_dir")
    os.makedirs(real_dir)
    sym_root = os.path.join(td, "sym_www")
    os.symlink(real_dir, sym_root)
    r_sym = subprocess.run(["bash", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        WEBSITE_ROOT={sym_root!r}
        deploy_stub_site
    """], capture_output=True, text=True)
    assert r_sym.returncode != 0, "R5-D-01: deploy_stub_site must reject symlink WEBSITE_ROOT"
    assert not os.path.exists(os.path.join(real_dir, "index.html")), "R5-D-01: wrote through symlink WEBSITE_ROOT"

    www_d1 = os.path.join(td, "www_d1")
    os.makedirs(www_d1)
    os.symlink(victim, os.path.join(www_d1, "index.html"))
    os.mkfifo(os.path.join(www_d1, ".govless_template_id"))
    os.symlink(victim, os.path.join(www_d1, ".govless-owned"))
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/website.sh
        WEBSITE_ROOT={www_d1!r}
        deploy_stub_site
    """], capture_output=True, text=True, check=True, timeout=10)
    assert open(victim).read() == "DO_NOT_OVERWRITE", "R5-D-01: deploy_stub_site clobbered symlink target!"
    for fn in ("index.html", ".govless_template_id", ".govless-owned"):
        fp = os.path.join(www_d1, fn)
        assert not os.path.islink(fp) and os.path.isfile(fp), f"R5-D-01: {fn} not replaced with regular file"
    assert open(os.path.join(www_d1, ".govless_template_id")).read().strip() == "__stub__"

    # site_template_current also refuses symlinks & FIFOs
    os.remove(os.path.join(www_d1, ".govless_template_id"))
    os.symlink(victim, os.path.join(www_d1, ".govless_template_id"))
    os.mkfifo(os.path.join(www_d1, ".govless_template_source"))
    r_stc = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/templates_catalog.sh
        WEBSITE_ROOT={www_d1!r}
        site_template_current
    """], capture_output=True, text=True, check=True, timeout=10)
    assert "DO_NOT_OVERWRITE" not in r_stc.stdout, r_stc.stdout

# 8. R5-XU-01: load_credentials heals cleared webDomain="" & repair_user_facing heals stale URL when XUI_PASS_VALID=false
with tempfile.TemporaryDirectory() as td:
    db_x1 = os.path.join(td, "x1.db")
    cfg_x1 = os.path.join(td, "cfg.json")
    creds_x1 = os.path.join(td, "creds")
    crt_x1 = os.path.join(td, "c.pem"); key_x1 = os.path.join(td, "k.pem")
    open(crt_x1, "w").write("C"); open(key_x1, "w").write("K")
    open(cfg_x1, "w").write(json.dumps({"mode": "pro", "domain": "pro.example.com", "server_ip": "198.51.100.40"}))
    con = sqlite3.connect(db_x1)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    # Valid bcrypt hash that does NOT match old_pw (XUI_PASS_VALID=false)
    con.execute("INSERT INTO users VALUES(1, 'adm', '$2a$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy')")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, settings TEXT, stream_settings TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, ?, ?)", (
        json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "alice", "enable": True}]}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "pro.example.com"}}),
    ))
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [
        ("webPort", "24218"), ("webBasePath", "/p/"), ("webCertFile", crt_x1), ("webKeyFile", key_x1), ("webDomain", ""),
    ])
    con.commit(); con.close()
    # Deleted webDomain still pinned in CREDENTIALS_FILE + mismatched password
    open(creds_x1, "w").write("USERNAME=adm\nPASSWORD=old_pw\nPORT=24218\nWEB_PATH=/p/\nURL=https://deleted-wd.example.com:24218/p/\nMODE=pro\n")
    r_x1 = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_x1!r}; GOVLESS_CONFIG={cfg_x1!r}; CREDENTIALS_FILE={creds_x1!r}
        load_credentials
        printf 'VALID=%s\\n' "$XUI_PASS_VALID"
    """], capture_output=True, text=True, check=True)
    txt_x1 = open(creds_x1).read()
    assert "URL=https://pro.example.com:24218/p/" in txt_x1, txt_x1
    assert "PASSWORD=old_pw" in txt_x1, f"R5-XU-01: password wiped: {txt_x1}"

    # repair_user_facing with XUI_PASS_VALID=false (bcrypt mismatch) still heals stale URL/port/path without wiping PASSWORD
    con = sqlite3.connect(db_x1)
    # Use a valid-format bcrypt hash that does NOT match old_pw
    con.execute("UPDATE users SET password=? WHERE id=1", ("$2a$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy",))
    con.commit(); con.close()
    open(creds_x1, "w").write("USERNAME=adm\nPASSWORD=old_pw\nPORT=2053\nWEB_PATH=/old/\nURL=https://stale.example.com:2053/old/\nMODE=pro\n")
    r_rep = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
        XUI_DB={db_x1!r}; GOVLESS_CONFIG={cfg_x1!r}; CREDENTIALS_FILE={creds_x1!r}
        get_server_ip() {{ echo "198.51.100.40"; }}
        configure_panel_tls() {{ return 0; }}; configure_sub_server() {{ return 1; }}
        reconcile_ufw_ports() {{ return 0; }}; refresh_go_ports_registry() {{ return 0; }}
        install_xui_cred_sync_hook() {{ return 0; }}; _heal_certbot_webroot_renewal() {{ return 0; }}
        systemctl() {{ return 1; }}; sleep() {{ return 0; }}
        repair_user_facing >/dev/null 2>&1
        printf 'VALID=%s\\n' "$XUI_PASS_VALID"
    """], capture_output=True, text=True, check=True)
    txt_rep = open(creds_x1).read()
    assert "URL=https://pro.example.com:24218/p/" in txt_rep, txt_rep
    assert "PORT=24218" in txt_rep and "WEB_PATH=/p/" in txt_rep, txt_rep
    assert "PASSWORD=old_pw" in txt_rep, f"R5-XU-01: repair wiped PASSWORD: {txt_rep}"
    assert "VALID=false" in r_rep.stdout, r_rep.stdout

# 9. R5-XU-02 + R5-XU-04: regenerate_links_from_db subCertFile isfile check & inbounds.share_addr
with tempfile.TemporaryDirectory() as td:
    db_x2 = os.path.join(td, "x2.db")
    cfg_x2 = os.path.join(td, "cfg.json")
    out_l = os.path.join(td, "links.json"); out_u = os.path.join(td, "users.json"); out_s = os.path.join(td, "subs.json")
    open(cfg_x2, "w").write(json.dumps({"mode": "pro", "domain": "origin.example.com", "server_ip": "198.51.100.41"}))
    con = sqlite3.connect(db_x2)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', 'pw')")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [
        ("subEnable", "true"), ("subPort", "37763"), ("subPath", "/sub/"),
        ("subCertFile", "/nonexistent/sub.crt"), ("subKeyFile", "/nonexistent/sub.key"),
    ])
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, settings TEXT, stream_settings TEXT, share_addr TEXT, share_addr_strategy TEXT)")
    con.execute("INSERT INTO inbounds VALUES(1, 443, 'vless', 1, ?, ?, 'cdn-edge.example.com', 'custom')", (
        json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "u1", "enable": True, "subId": "sub1"}]}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "origin.example.com"}}),
    ))
    con.execute("INSERT INTO inbounds VALUES(2, 8443, 'vless', 1, ?, ?, '2001:db8::55', '')", (
        json.dumps({"clients": [{"id": "22222222-2222-4222-8222-222222222222", "email": "u2", "enable": True}]}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {}}),
    ))
    con.execute("INSERT INTO inbounds VALUES(3, 9443, 'vless', 1, ?, ?, 'ignored.example.com', 'auto')", (
        json.dumps({"clients": [{"id": "33333333-3333-4333-8333-333333333333", "email": "u3", "enable": True}]}),
        json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "origin.example.com"}}),
    ))
    con.commit(); con.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_x2!r}; GOVLESS_CONFIG={cfg_x2!r}
        regenerate_links_from_db {out_l!r} {out_u!r} {out_s!r}
    """], check=True)
    subs_j = json.load(open(out_s))
    links_j = json.load(open(out_l))
    assert subs_j["u1"].startswith("http://origin.example.com:37763/sub/sub1"), f"R5-XU-02: missing cert emitted https: {subs_j}"
    assert "@cdn-edge.example.com:443?" in links_j["u1"], f"R5-XU-04: custom share_addr ignored: {links_j['u1']}"
    assert "@[2001:db8::55]:8443?" in links_j["u2"] and "sni=2001%3Adb8%3A%3A55" in links_j["u2"], f"R5-XU-04: IPv6 share_addr failed: {links_j['u2']}"
    assert "@origin.example.com:9443?" in links_j["u3"], f"R5-XU-04: strategy=auto should not apply share_addr: {links_j['u3']}"

# 10. R5-XU-03: refresh_go_ports_registry (subEnable=false, [::1] loopback, govless-* remark priority + multi VLESS)
with tempfile.TemporaryDirectory() as td:
    db_x3 = os.path.join(td, "x3.db")
    cfg_x3 = os.path.join(td, "cfg.json")
    pdir = os.path.join(td, "ports.d")
    open(cfg_x3, "w").write(json.dumps({"mode": "pro", "domain": "p.example.com", "sub_port": 37763}))
    con = sqlite3.connect(db_x3)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, remark TEXT, port INTEGER, protocol TEXT, enable INTEGER, listen TEXT)")
    con.executemany("INSERT INTO inbounds VALUES(?,?,?,?,?,?)", [
        (1, "govless-vless-tls", 8443, "vless", 1, ""),
        (2, "custom-extra-vless", 9443, "vless", 1, ""),
        (3, "local-vless", 10443, "vless", 1, "[::1]"),
        (4, "disabled-vless", 11443, "vless", 0, ""),
    ])
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [
        ("webPort", "24218"), ("webListen", "[::1]"),
        ("subEnable", "false"), ("subPort", "37763"), ("subListen", "[::1]"),
    ])
    con.commit(); con.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_x3!r}; GOVLESS_CONFIG={cfg_x3!r}; KI_PORTS_DIR={pdir!r}
        systemctl() {{ return 1; }}
        refresh_go_ports_registry
    """], check=True)
    pj = json.load(open(os.path.join(pdir, "govless.json")))["ports"]
    vless_ps = [(p["port"], p["bind"]) for p in pj if p["role"] == "vless"]
    assert vless_ps[0] == (8443, "public"), f"R5-XU-03: govless-* inbound must be first: {vless_ps}"
    assert set(vless_ps) == {(8443, "public"), (9443, "public"), (10443, "loopback")}, f"R5-XU-03: {vless_ps}"
    assert not any(p["role"] == "sub" for p in pj), f"R5-XU-03: disabled subPort leaked: {pj}"
    panel_p = [p for p in pj if p["role"] == "panel"][0]
    assert panel_p["bind"] == "loopback", f"R5-XU-03: [::1] panel marked public: {panel_p}"

    # When subEnable=true with subListen=[::1], sub port is loopback
    con = sqlite3.connect(db_x3)
    con.execute("UPDATE settings SET value='true' WHERE key='subEnable'")
    con.commit(); con.close()
    subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={db_x3!r}; GOVLESS_CONFIG={cfg_x3!r}; KI_PORTS_DIR={pdir!r}
        systemctl() {{ return 1; }}
        refresh_go_ports_registry
    """], check=True)
    pj2 = json.load(open(os.path.join(pdir, "govless.json")))["ports"]
    sub_p = [p for p in pj2 if p["role"] == "sub"][0]
    assert sub_p["port"] == 37763 and sub_p["bind"] == "loopback", f"R5-XU-03: [::1] sub marked public: {sub_p}"

# 11. R5-XU-05: show_credentials with webListen=127.0.0.1 + webDomain uses webDomain and prints hosts note
with tempfile.TemporaryDirectory() as td:
    db_x5 = os.path.join(td, "x5.db")
    cfg_x5 = os.path.join(td, "cfg.json")
    open(cfg_x5, "w").write(json.dumps({"mode": "pro", "domain": "p.example.com"}))
    con = sqlite3.connect(db_x5)
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [("webListen", "127.0.0.1"), ("webDomain", "panel.custom.test")])
    con.commit(); con.close()
    r_x5 = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui_api.sh
        XUI_DB={db_x5!r}; GOVLESS_CONFIG={cfg_x5!r}
        XUI_USER="adm"; XUI_PASS="pw"; XUI_PORT="24218"; XUI_WEB_PATH="/sec/"; XUI_URL_SCHEME="https"
        get_server_ip() {{ echo "83.141.86.225"; }}
        show_credentials
    """], capture_output=True, text=True, check=True)
    assert "https://panel.custom.test:24218/sec/" in r_x5.stdout, r_x5.stdout
    assert "https://localhost:24218" not in r_x5.stdout, r_x5.stdout
    assert "ssh -L 24218:127.0.0.1:24218 root@83.141.86.225" in r_x5.stdout, r_x5.stdout
    assert "panel.custom.test" in r_x5.stdout and "127.0.0.1" in r_x5.stdout, r_x5.stdout

# 12. R5-UI-08: bot_setup_wizard uses _bot_all_admins so state.db admins are recognized when ADMIN_IDS=""
with tempfile.TemporaryDirectory() as td:
    benv = os.path.join(td, "bot.env")
    open(benv, "w").write("BOT_TOKEN=\nADMIN_IDS=\n")
    r_u8 = subprocess.run(["bash", "-c", f"""
        set -uo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en
        eval "$(awk '/^_bot_env_get\\(\\)/,/^offer_bot_setup\\(\\)/' govless.sh | sed '$d')"
        BOT_ENV_FILE={benv!r}
        _bot_getme() {{ return 1; }}
        _bot_installed() {{ return 0; }}
        _bot_venv_healthy() {{ return 0; }}
        _bot_all_admins() {{ echo "100001,100002"; }}
        confirm() {{ return 0; }}
        systemctl() {{ return 0; }}
        bot_setup_wizard
    """], input="12345678:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345678\n\n", capture_output=True, text=True, check=True)
    out_u8 = r_u8.stdout + r_u8.stderr
    assert "100001,100002" in out_u8, out_u8
    assert "no administrator is bound yet" not in out_u8 and "/admin " not in out_u8, f"R5-UI-08: false no-admin prompt: {out_u8}"
PY
pass "Wave-5 Slice A closures (S-1..S-3, N-1..N-3, Nit-1, R5-D-01/06/07, R5-XU-01..05, R5-UI-02/08)"

# ── Wave-6 Slice A regressions (R6-LC-01..03, R6-D-03, R6-XE-03/04, _restore_install_file O_NONBLOCK) ──
python3 - <<'PY' || fail "Wave-6 Slice A regressions failed"
import glob
import http.server
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

# 1. R6-LC-01: Private 0700 _gv_runtime_dir fallback, _gv_atomic_replace dir/symlink defense,
#    direct $resp_tmp API parsing (no shared govless_api_resp.json), and switch_mode post-delete rollback
with tempfile.TemporaryDirectory() as td:
    rt_ok = os.path.join(td, "rt_good")
    r_rt = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        export GOVLESS_RUNTIME_DIR={rt_ok!r}
        source lib/common.sh
        d1="$(_gv_runtime_dir)"
        d2="$(_gv_runtime_dir)"
        printf '%s|%s\n' "$d1" "$d2"
        touch "$d1/govless_cookie.txt" "$d1/govless_links.json"
        cleanup_temp_files
        printf 'DIR=%s|COOKIE=%s|LINKS=%s\n' "$([ -d "$d1" ] && echo 1 || echo 0)" \
            "$([ -e "$d1/govless_cookie.txt" ] && echo 1 || echo 0)" \
            "$([ -e "$d1/govless_links.json" ] && echo 1 || echo 0)"
    """], capture_output=True, text=True, check=True)
    lines = r_rt.stdout.strip().splitlines()
    assert lines[0] == f"{rt_ok}|{rt_ok}", lines
    assert lines[1] == "DIR=1|COOKIE=0|LINKS=0", lines
    assert (os.stat(rt_ok).st_mode & 0o777) == 0o700, oct(os.stat(rt_ok).st_mode)

    # Symlinked GOVLESS_RUNTIME_DIR must be refused and fall back to a private 0700 mktemp -d
    real_target = os.path.join(td, "sym_target")
    os.makedirs(real_target)
    sym_rt = os.path.join(td, "rt_symlink")
    os.symlink(real_target, sym_rt)
    r_fb = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        export GOVLESS_RUNTIME_DIR={sym_rt!r}
        source lib/common.sh
        d1="$(_gv_runtime_dir)"
        d2="$(_gv_runtime_dir)"
        printf '%s|%s\n' "$d1" "$d2"
        cleanup_temp_files
    """], capture_output=True, text=True, check=True)
    fb1, fb2 = r_fb.stdout.strip().split("|")
    assert fb1 == fb2 and fb1 != sym_rt and fb1 != real_target and os.path.basename(fb1).startswith("govless-cli."), (fb1, fb2)

    # _gv_atomic_replace rejects pre-existing directory without nesting, and atomically replaces symlink
    squat_dir = os.path.join(td, "squat_dir")
    os.makedirs(squat_dir)
    src_f = os.path.join(td, "src.txt")
    open(src_f, "w").write("DATA1")
    r_sq = subprocess.run(["bash", "-c", f"""
        source lib/common.sh
        _gv_atomic_replace {src_f!r} {squat_dir!r}
    """], capture_output=True, text=True)
    assert r_sq.returncode != 0, "R6-LC-01: _gv_atomic_replace must reject directory destination"
    assert os.listdir(squat_dir) == [], f"R6-LC-01: file nested inside directory: {os.listdir(squat_dir)}"

    canary = os.path.join(td, "canary.txt")
    open(canary, "w").write("KEEP_ME")
    sym_dst = os.path.join(td, "sym_dst")
    os.symlink(canary, sym_dst)
    r_sym = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh
        _gv_atomic_replace {src_f!r} {sym_dst!r}
    """], capture_output=True, text=True, check=True)
    assert open(canary).read() == "KEEP_ME"
    assert not os.path.islink(sym_dst) and open(sym_dst).read() == "DATA1"

    # switch_mode rollback when api_delete_inbound fails AFTER deleting the live inbound row in x-ui.db
    ms_db = os.path.join(td, "ms_del_rb.db")
    ms_cfg = os.path.join(td, "ms_del_rb.json")
    ms_rt = os.path.join(td, "ms_del_rt")
    os.makedirs(ms_rt, mode=0o700)
    open(ms_cfg, "w").write(json.dumps({"mode": "pro", "domain": "p.example.com", "server_ip": "198.51.100.40"}))
    c = sqlite3.connect(ms_db)
    c.execute(
        "CREATE TABLE inbounds(id INTEGER PRIMARY KEY, up INTEGER, down INTEGER, total INTEGER, remark TEXT, "
        "enable INTEGER, expiry_time INTEGER, listen TEXT, port INTEGER, protocol TEXT, settings TEXT, "
        "stream_settings TEXT, sniffing TEXT, allocate TEXT)"
    )
    c.execute(
        "INSERT INTO inbounds VALUES(1,0,0,0,'govless-vless-tls',1,0,'',443,'vless',?,?,?,?)",
        (
            json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "alice", "flow": "xtls-rprx-vision"}]}),
            json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"settings": {"fingerprint": "safari"}}}),
            "{}",
            "{}",
        ),
    )
    c.commit(); c.close()
    r_del_rb = subprocess.run(["bash", "-c", f"""
        export GOVLESS_RUNTIME_DIR={ms_rt!r}
        source lib/common.sh; source lib/i18n.sh; load_language en
        source lib/xui.sh; source lib/xui_api.sh; source lib/website.sh; source lib/mode_switch.sh
        XUI_DB={ms_db!r}; GOVLESS_CONFIG={ms_cfg!r}
        NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
        load_credentials() {{ return 0; }}; setup_api_base() {{ API_BASE=""; }}; wait_for_api() {{ return 0; }}
        api_login_or_recover_safe() {{ return 0; }}; get_server_ip() {{ echo "198.51.100.40"; }}
        REALITY_PRIVATE_KEY="priv1"; REALITY_PUBLIC_KEY="pub1"
        systemctl() {{ return 0; }}; sleep() {{ return 0; }}
        api_delete_inbound() {{
            python3 -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("DELETE FROM inbounds WHERE id=?", (int(sys.argv[2]),)); c.commit(); c.close()' "$XUI_DB" "$1"
            return 1
        }}
        switch_mode lite
    """], capture_output=True, text=True)
    assert r_del_rb.returncode == 1, f"expected rc=1, got {r_del_rb.returncode}"
    c = sqlite3.connect(ms_db)
    restored = c.execute("SELECT id, port, remark FROM inbounds").fetchall()
    c.close()
    assert restored == [(1, 443, "govless-vless-tls")], f"R6-LC-01: deleted inbound was not rolled back: {restored}"

# 2. R6-LC-02: Custom VLESS port (2443) and listen preserved across mode_switch & reinstall
with tempfile.TemporaryDirectory() as td:
    captured = {"adds": [], "updates": []}

    class _PortHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            if "/inbounds/get/" in self.path:
                body = json.dumps({"success": True, "obj": {"id": 7, "port": 2443, "listen": "198.51.100.7"}}).encode()
            else:
                body = b'{"success":true}'
            self.send_response(200); self.end_headers(); self.wfile.write(body)
        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(ln).decode("utf-8", "replace")
            if self.path.endswith("/inbounds/add"):
                captured["adds"].append(json.loads(raw))
            elif "/inbounds/update/" in self.path:
                captured["updates"].append(json.loads(raw))
            self.send_response(200); self.end_headers(); self.wfile.write(b'{"success":true,"msg":""}')

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PortHandler)
    srv_port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        rt_p = os.path.join(td, "rt_port")
        os.makedirs(rt_p, mode=0o700)
        db_p = os.path.join(td, "custom_port.db")
        cfg_p = os.path.join(td, "cfg.json")
        open(cfg_p, "w").write(json.dumps({"mode": "pro", "domain": "p.example.com", "server_ip": "198.51.100.7", "port": 2443}))
        c = sqlite3.connect(db_p)
        c.execute(
            "CREATE TABLE inbounds(id INTEGER PRIMARY KEY, up INTEGER, down INTEGER, total INTEGER, remark TEXT, "
            "enable INTEGER, expiry_time INTEGER, listen TEXT, port INTEGER, protocol TEXT, settings TEXT, "
            "stream_settings TEXT, sniffing TEXT, allocate TEXT)"
        )
        c.execute(
            "INSERT INTO inbounds VALUES(7,0,0,0,'govless-vless-tls',1,0,'198.51.100.7',2443,'vless',?,?,?,?)",
            (
                json.dumps({"clients": [{"id": "22222222-2222-4222-8222-222222222222", "email": "bob", "flow": "xtls-rprx-vision"}]}),
                json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "p.example.com", "settings": {"fingerprint": "safari"}}}),
                "{}",
                "{}",
            ),
        )
        c.commit(); c.close()

        # Verify mode_switch_extract_clients records port=2443 & listen, and switch_mode preserves both
        r_sw = subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            export GOVLESS_RUNTIME_DIR={rt_p!r}
            source lib/common.sh; source lib/i18n.sh; load_language en
            source lib/xui.sh; source lib/xui_api.sh; source lib/website.sh; source lib/mode_switch.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}
            NGINX_SITE_CONF={os.path.join(td, 'ng.conf')!r}; NGINX_SITE_LINK={os.path.join(td, 'ng.link')!r}
            GOVLESS_LE_DIR={os.path.join(td, 'le')!r}
            API_BASE="http://127.0.0.1:{srv_port}/p"; API_CSRF_TOKEN="tok"
            REALITY_PRIVATE_KEY="priv1"; REALITY_PUBLIC_KEY="pub1"
            load_credentials() {{ return 0; }}; setup_api_base() {{ API_BASE="http://127.0.0.1:{srv_port}/p"; }}
            wait_for_api() {{ return 0; }}; api_login_or_recover_safe() {{ return 0; }}
            get_server_ip() {{ echo "198.51.100.7"; }}; teardown_lite_nginx() {{ return 0; }}
            mode_switch_ensure_sub_server() {{ return 0; }}; configure_panel_tls() {{ return 0; }}
            reconcile_ufw_ports() {{ return 0; }}; save_credentials() {{ return 0; }}
            _bot_installed() {{ return 1; }}; refresh_go_ports_registry() {{ return 0; }}
            regenerate_links_from_db() {{ return 0; }}; systemctl() {{ return 0; }}; sleep() {{ return 0; }}
            switch_mode lite
            # Verify no govless_api_resp* temp file left behind
            ls {rt_p!r}/govless_api_resp* 2>/dev/null && exit 9 || true
        """], capture_output=True, text=True, check=True)
        assert len(captured["adds"]) == 1, captured
        assert captured["adds"][0]["port"] == 2443, captured["adds"][0]
        assert captured["adds"][0]["listen"] == "198.51.100.7", captured["adds"][0]
        assert json.load(open(cfg_p))["port"] == 2443, json.load(open(cfg_p))
        assert "(port 2443)" in r_sw.stderr and "(port 443)" not in r_sw.stderr, \
            f"R7-LC-02: custom port not printed in api_inbound_created: {r_sw.stderr!r}"

        # Verify api_reconfigure_existing_tls_inbound exports REUSED_INBOUND_PORT=2443
        r_re = subprocess.run(["bash", "-c", f"""
            set -euo pipefail
            export GOVLESS_RUNTIME_DIR={rt_p!r}
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh
            XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}
            API_BASE="http://127.0.0.1:{srv_port}/p"; API_CSRF_TOKEN="tok"
            REUSED_INBOUND_PORT=""
            api_reconfigure_existing_tls_inbound "p.example.com" "/c.pem" "/k.pem"
            printf 'REUSED_PORT=%s' "$REUSED_INBOUND_PORT"
        """], capture_output=True, text=True, check=True)
        assert r_re.stdout.strip() == "REUSED_PORT=2443", r_re.stdout
        gov_txt = open("govless.sh", encoding="utf-8").read()
        assert 'config_set_int "port" 443' not in gov_txt, "R6-LC-02: hardcoded port 443 remains in govless.sh"
        assert 'REUSED_INBOUND_PORT' in gov_txt
    finally:
        srv.shutdown()

# 3. R6-LC-03: Append-only PATH normalization in lib/common.sh, bootstrap.sh, install.sh
r_p1 = subprocess.run(
    ["/bin/bash", "-c", "source lib/common.sh; printf '%s' \"$PATH\""],
    env={"PATH": "/custom/mock:/usr/local/bin:/usr/bin:/bin"},
    capture_output=True, text=True, check=True,
)
p1_parts = r_p1.stdout.split(":")
assert p1_parts[0] == "/custom/mock", f"R6-LC-03: custom PATH prefix clobbered: {p1_parts}"
for req_dir in ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"):
    assert req_dir in p1_parts, f"R6-LC-03: {req_dir} missing from PATH: {p1_parts}"

r_p2 = subprocess.run(
    ["/bin/bash", "-c", "source lib/common.sh; printf '%s' \"$PATH\""],
    env={"PATH": ""},
    capture_output=True, text=True, check=True,
)
for req_dir in ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"):
    assert req_dir in r_p2.stdout.split(":"), f"R6-LC-03: empty PATH missing {req_dir}: {r_p2.stdout}"

for fpath in ("bootstrap.sh", "install.sh", "lib/common.sh"):
    ftxt = open(fpath, encoding="utf-8").read()
    assert "/usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin" in ftxt, f"R6-LC-03 missing in {fpath}"

# 4. R6-D-03 (Bash half): backup_govless concurrent-writer stress test + self-contained SQLite backup
with tempfile.TemporaryDirectory() as td:
    xui_db = os.path.join(td, "etc/x-ui/x-ui.db")
    state_db = os.path.join(td, "var/lib/govless/state.db")
    cfg_p = os.path.join(td, "opt/govless/config.json")
    creds_p = os.path.join(td, "root/.govless_credentials")
    bak_dir = os.path.join(td, "backups")
    rt_b = os.path.join(td, "rt_bak")
    lock_p = os.path.join(td, "bak.lock")
    for d in (os.path.dirname(xui_db), os.path.dirname(state_db), os.path.dirname(cfg_p), os.path.dirname(creds_p), rt_b):
        os.makedirs(d, exist_ok=True)
    open(cfg_p, "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.55"}))
    open(creds_p, "w").write("USERNAME=adm\nPASSWORD=pw\n")

    cx = sqlite3.connect(xui_db)
    cx.execute("PRAGMA journal_mode=WAL")
    cx.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    cx.execute("INSERT INTO users VALUES(1, 'adm', 'pw')")
    cx.commit(); cx.close()

    cs = sqlite3.connect(state_db)
    cs.execute("PRAGMA journal_mode=WAL")
    cs.execute("CREATE TABLE govless_audit(id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT)")
    cs.execute("INSERT INTO govless_audit(action) VALUES('seed')")
    cs.commit(); cs.close()

    stop_wr = threading.Event()
    wr_count = [0]
    wr_err = []
    def _writer():
        try:
            wc = sqlite3.connect(state_db, timeout=5.0)
            wc.execute("PRAGMA busy_timeout=5000")
            i = 0
            while not stop_wr.is_set():
                i += 1
                wc.execute("INSERT INTO govless_audit(action) VALUES(?)", (f"evt-{i}",))
                wc.commit()
                wr_count[0] = i
                time.sleep(0.002)
            wc.close()
        except Exception as e:
            wr_err.append(e)

    wt = threading.Thread(target=_writer, daemon=True)
    wt.start()
    try:
        # Wait until writer has committed some WAL frames
        deadline = time.monotonic() + 3.0
        while wr_count[0] < 10 and time.monotonic() < deadline:
            time.sleep(0.02)
        prev_cnt = 0
        for idx in range(5):
            r_bk = subprocess.run(["bash", "-c", f"""
                set -euo pipefail
                export GOVLESS_RUNTIME_DIR={rt_b!r}
                source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
                GOVLESS_BACKUP_LOCK={lock_p!r}
                XUI_DB={xui_db!r}; GOVLESS_STATE_DB={state_db!r}
                GOVLESS_CONFIG={cfg_p!r}; CREDENTIALS_FILE={creds_p!r}
                backup_govless {bak_dir!r}
            """], capture_output=True, text=True, timeout=20)
            assert r_bk.returncode == 0, f"R6-D-03: backup #{idx} failed under concurrent writes: {r_bk.stderr}"
            bk_file = [ln.split("=", 1)[1] for ln in r_bk.stdout.splitlines() if ln.startswith("BACKUP_FILE=")][0]
            with tarfile.open(bk_file, "r:gz") as tf:
                names = [m.name for m in tf.getmembers()]
                assert all(m.isfile() for m in tf.getmembers()), names
                assert not any(n.endswith(("-wal", "-shm", "-journal")) for n in names), f"R6-D-03: live sidecar tarred: {names}"
                assert xui_db.lstrip("/") in names and state_db.lstrip("/") in names, names
            st_dir = os.path.join(td, f"stage_{idx}")
            os.makedirs(st_dir)
            subprocess.run(["bash", "-c", f"""
                set -euo pipefail
                export GOVLESS_RUNTIME_DIR={rt_b!r}
                source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
                XUI_DB={xui_db!r}; GOVLESS_STATE_DB={state_db!r}
                GOVLESS_CONFIG={cfg_p!r}; CREDENTIALS_FILE={creds_p!r}
                _validate_and_stage_backup_tgz {bk_file!r} {st_dir!r}
            """], capture_output=True, text=True, check=True)
            vcon = sqlite3.connect(os.path.join(st_dir, state_db.lstrip("/")))
            assert vcon.execute("PRAGMA quick_check").fetchall() == [("ok",)]
            cnt = vcon.execute("SELECT COUNT(*) FROM govless_audit").fetchone()[0]
            vcon.close()
            assert cnt >= prev_cnt and cnt >= 2, (cnt, prev_cnt)
            prev_cnt = cnt
        assert not glob.glob(os.path.join(rt_b, "govless_backup_stage.*")), "R6-D-03: leaked backup stage dir"
    finally:
        stop_wr.set()
        wt.join(timeout=5)
    assert not wr_err, f"writer thread error: {wr_err}"
    assert wr_count[0] > 10, wr_count

# 5 & 6. R6-XE-03 + R6-XE-04: xui_cred_sync.py Lite custom CA DNS SAN + wildcard skip in both bash and Python
with tempfile.TemporaryDirectory() as td:
    ca_key = os.path.join(td, "ca.key")
    ca_crt = os.path.join(td, "ca.crt")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
         "-keyout", ca_key, "-out", ca_crt, "-subj", "/CN=R6-Test-CA"],
        check=True, capture_output=True,
    )
    def _issue_leaf(name, san_val):
        lk = os.path.join(td, f"{name}.key")
        lcsr = os.path.join(td, f"{name}.csr")
        lcrt = os.path.join(td, f"{name}.crt")
        ext = os.path.join(td, f"{name}.ext")
        open(ext, "w").write(f"subjectAltName={san_val}\n")
        subprocess.run(
            ["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", lk, "-out", lcsr, "-subj", f"/CN={name}"],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["openssl", "x509", "-req", "-in", lcsr, "-CA", ca_crt, "-CAkey", ca_key, "-CAcreateserial",
             "-out", lcrt, "-days", "30", "-extfile", ext],
            check=True, capture_output=True,
        )
        return lcrt, lk

    c_norm, k_norm = _issue_leaf("norm", "DNS:custom-lite-panel.example.org")
    c_wild, k_wild = _issue_leaf("wild", "DNS:*.wild-only.example.org")
    c_dual, k_dual = _issue_leaf("dual", "DNS:*.dual.example.org,DNS:dual.example.org")

    # Bash _govless_panel_domain_cert_valid (R6-XE-04)
    r_b_wild = subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui.sh; _govless_panel_domain_cert_valid {c_wild!r} {k_wild!r}"], capture_output=True, text=True)
    assert r_b_wild.returncode != 0, f"R6-XE-04: wildcard-only cert must fail: {r_b_wild.stdout}"
    r_b_dual = subprocess.run(["bash", "-c", f"source lib/common.sh; source lib/xui.sh; _govless_panel_domain_cert_valid {c_dual!r} {k_dual!r}"], capture_output=True, text=True, check=True)
    assert r_b_dual.stdout.strip() == "dual.example.org", f"R6-XE-04: dual-SAN must pick non-wildcard apex: {r_b_dual.stdout!r}"

    # Python lib/xui_cred_sync.py (R6-XE-03 + R6-XE-04)
    db_cs = os.path.join(td, "cs.db")
    cfg_cs = os.path.join(td, "cfg.json")
    creds_cs = os.path.join(td, "creds")
    open(cfg_cs, "w").write(json.dumps({"mode": "lite", "server_ip": "83.141.86.225"}))
    open(creds_cs, "w").write("USERNAME=adm\nPASSWORD=pw\nPORT=24218\nWEB_PATH=/sec/\nURL=https://custom-lite-panel.example.org:24218/sec/\nMODE=lite\n")
    con = sqlite3.connect(db_cs)
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.execute("INSERT INTO users VALUES(1, 'adm', 'pw')")
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY)")
    con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    con.executemany("INSERT INTO settings VALUES(?,?)", [
        ("webPort", "24218"), ("webBasePath", "/sec/"), ("webDomain", ""),
        ("webCertFile", c_norm), ("webKeyFile", k_norm),
    ])
    con.commit(); con.close()

    cs_env = dict(os.environ, XUI_DB=db_cs, CREDENTIALS_FILE=creds_cs, GOVLESS_CONFIG=cfg_cs)
    for args in (["--sync"], ["--sync", "setting", "-show"]):
        subprocess.run(
            ["python3", "lib/xui_cred_sync.py"] + args,
            env=cs_env,
            check=True,
        )
        txt = open(creds_cs).read()
        assert "URL=https://custom-lite-panel.example.org:24218/sec/" in txt, f"R6-XE-03 clobbered URL ({args}): {txt}"

    # Dual-SAN cert -> picks apex dual.example.org; wildcard-only -> falls back to bare IP
    con = sqlite3.connect(db_cs)
    con.execute("UPDATE settings SET value=? WHERE key='webCertFile'", (c_dual,))
    con.execute("UPDATE settings SET value=? WHERE key='webKeyFile'", (k_dual,))
    con.commit(); con.close()
    subprocess.run(["python3", "lib/xui_cred_sync.py", "--sync"], env=cs_env, check=True)
    assert "URL=https://dual.example.org:24218/sec/" in open(creds_cs).read(), open(creds_cs).read()

    con = sqlite3.connect(db_cs)
    con.execute("UPDATE settings SET value=? WHERE key='webCertFile'", (c_wild,))
    con.execute("UPDATE settings SET value=? WHERE key='webKeyFile'", (k_wild,))
    con.commit(); con.close()
    subprocess.run(["python3", "lib/xui_cred_sync.py", "--sync"], env=cs_env, check=True)
    assert "URL=https://83.141.86.225:24218/sec/" in open(creds_cs).read(), open(creds_cs).read()

# 7. Defense-in-depth: _restore_install_file includes O_NONBLOCK on src_flags (never blocks on FIFO src)
xui_sh_txt = open("lib/xui.sh", encoding="utf-8").read()
assert 'src_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)' in xui_sh_txt, \
    "_restore_install_file missing O_NONBLOCK on src_flags"
PY
pass "Wave-6 Slice A closures (R6-LC-01..03, R6-D-03, R6-XE-03/04, _restore_install_file O_NONBLOCK)"

# ── Wave-6 Post-Review closures (R6-REV-01..05) ──
python3 - <<'PY' || fail "Wave-6 Post-Review closures (R6-REV-01..05) failed"
import glob
import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

# 1. R6-REV-01: backup_govless bounded SQLite timeout under BEGIN EXCLUSIVE + INT/TERM cleanup & trap restore
with tempfile.TemporaryDirectory() as td:
    state_db = os.path.join(td, "var/lib/govless/state.db")
    cfg_p = os.path.join(td, "opt/govless/config.json")
    bak_dir = os.path.join(td, "backups")
    rt_b = os.path.join(td, "rt_bak")
    lock_p = os.path.join(td, "bak.lock")
    for d in (os.path.dirname(state_db), os.path.dirname(cfg_p), rt_b):
        os.makedirs(d, exist_ok=True)
    open(cfg_p, "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.55"}))
    c = sqlite3.connect(state_db)
    c.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
    c.execute("INSERT INTO t VALUES(1, 'ok')")
    c.commit()
    c.close()

    # Hold BEGIN EXCLUSIVE in a background python process
    holder = subprocess.Popen(
        [sys.executable, "-c", (
            "import sqlite3, sys, time\n"
            "c = sqlite3.connect(sys.argv[1])\n"
            "c.execute('BEGIN EXCLUSIVE')\n"
            "c.execute('INSERT INTO t VALUES(2, \"locked\")')\n"
            "print('LOCKED', flush=True)\n"
            "time.sleep(20)\n"
        ), state_db],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "LOCKED", "failed to acquire BEGIN EXCLUSIVE"
        t0 = time.monotonic()
        r_to = subprocess.run(["bash", "-c", f"""
            export GOVLESS_RUNTIME_DIR={rt_b!r}
            export GOVLESS_SQLITE_BACKUP_TIMEOUT=2
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
            GOVLESS_BACKUP_LOCK={lock_p!r}
            XUI_DB={os.path.join(td, 'missing_xui.db')!r}
            GOVLESS_STATE_DB={state_db!r}
            GOVLESS_CONFIG={cfg_p!r}
            CREDENTIALS_FILE={os.path.join(td, 'missing_creds')!r}
            trap 'echo PREV_INT_KEPT' INT
            trap 'echo PREV_TERM_KEPT' TERM
            backup_govless {bak_dir!r}
            rc=$?
            printf 'INT_TRAP=%s\\nTERM_TRAP=%s\\n' "$(trap -p INT)" "$(trap -p TERM)"
            exit $rc
        """], capture_output=True, text=True, timeout=10)
        elapsed = time.monotonic() - t0
        assert r_to.returncode != 0, f"R6-REV-01: expected non-zero rc on held BEGIN EXCLUSIVE, got 0"
        assert elapsed < 5.0, f"R6-REV-01: backup took too long ({elapsed:.2f}s >= 5s)"
        assert "PREV_INT_KEPT" in r_to.stdout and "PREV_TERM_KEPT" in r_to.stdout, \
            f"R6-REV-01: prior INT/TERM traps were not restored: {r_to.stdout!r}"
        assert not glob.glob(os.path.join(rt_b, "govless_backup_stage.*")), \
            f"R6-REV-01: leftover backup stage dirs: {os.listdir(rt_b)}"
        tgzs = glob.glob(os.path.join(bak_dir, "*.tgz"))
        assert not tgzs, f"R6-REV-01: leftover/empty .tgz files: {tgzs}"

        # Also verify SIGTERM interruption cleans stage_dir, tmp archive, empty .tgz, and child
        # deterministically across repeated tight-poll runs (R6-REV-01 / R7-D-01 / R7-XE-02).
        for _sig_trial in range(5):
            p_sig = subprocess.Popen(["bash", "-c", f"""
                export GOVLESS_RUNTIME_DIR={rt_b!r}
                export GOVLESS_SQLITE_BACKUP_TIMEOUT=15
                source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
                GOVLESS_BACKUP_LOCK={lock_p!r}
                XUI_DB={os.path.join(td, 'missing_xui.db')!r}
                GOVLESS_STATE_DB={state_db!r}
                GOVLESS_CONFIG={cfg_p!r}
                CREDENTIALS_FILE={os.path.join(td, 'missing_creds')!r}
                backup_govless {bak_dir!r}
            """], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline_stage = time.monotonic() + 3.0
            while time.monotonic() < deadline_stage:
                if glob.glob(os.path.join(rt_b, "govless_backup_stage.*")):
                    break
                time.sleep(0.001)
            if _sig_trial == 4:
                time.sleep(0.15)
            p_sig.send_signal(signal.SIGTERM)
            p_sig.communicate(timeout=5)
            assert p_sig.returncode != 0, f"R6-REV-01/R7-D-01: expected non-zero rc on SIGTERM (trial {_sig_trial})"
            assert not glob.glob(os.path.join(rt_b, "govless_backup_stage.*")), \
                f"R6-REV-01/R7-D-01: SIGTERM leaked stage dir (trial {_sig_trial}): {os.listdir(rt_b)}"
            assert not glob.glob(os.path.join(bak_dir, "*.tgz")), \
                f"R6-REV-01/R7-D-01: SIGTERM leaked empty .tgz (trial {_sig_trial}): {os.listdir(bak_dir)}"
            assert not glob.glob(os.path.join(bak_dir, ".*tgz.tmp*")), \
                f"R6-REV-01/R7-D-01: SIGTERM leaked tmp archive (trial {_sig_trial}): {os.listdir(bak_dir)}"
    finally:
        holder.terminate()
        holder.wait(timeout=5)

# 2. R6-REV-02: deterministic per-UID runtime dir (0 ephemeral leaks across 10x source),
#    squatted govless-cli-<uid> falls back to 0700 mktemp -d and cleans up on exit,
#    and _gv_cleanup_ephemeral_runtime_dir preserves shared session files.
with tempfile.TemporaryDirectory() as td:
    tmp_with_slash = td + "/"
    uid = os.getuid()
    clean_env = {k: v for k, v in os.environ.items()
                 if k not in ("GOVLESS_RUNTIME_DIR", "_GV_RUNTIME_DIR", "_GV_RUNTIME_DIR_EPHEMERAL",
                              "_GV_RUNTIME_DIR_OWNER_PID", "XDG_RUNTIME_DIR")}
    clean_env["TMPDIR"] = tmp_with_slash

    # 10x bare `source lib/common.sh; _gv_runtime_dir >/dev/null` leaks 0 ephemeral dirs
    for _ in range(10):
        subprocess.run(
            ["bash", "-c", "set -euo pipefail; source lib/common.sh; _gv_runtime_dir >/dev/null"],
            env=clean_env, capture_output=True, text=True, check=True,
        )
    ephem_leaks = glob.glob(os.path.join(td, "govless-cli.*"))
    assert ephem_leaks == [], f"R6-REV-02: leaked ephemeral dirs on real host: {ephem_leaks}"

    # Deterministic per-UID fallback (portable check even when running as root on Linux)
    per_uid_dirs = set()
    for _ in range(10):
        r_uid = subprocess.run(
            ["bash", "-c", "set -euo pipefail; uname() { echo TestOS; }; source lib/common.sh; _gv_runtime_dir"],
            env=clean_env, capture_output=True, text=True, check=True,
        )
        per_uid_dirs.add(r_uid.stdout.strip())
    expected_uid_dir = os.path.join(td, f"govless-cli-{uid}")
    assert per_uid_dirs == {expected_uid_dir}, f"R6-REV-02: expected single per-UID dir {expected_uid_dir}, got {per_uid_dirs}"
    assert "//" not in expected_uid_dir and "//" not in next(iter(per_uid_dirs)), per_uid_dirs
    assert (os.stat(expected_uid_dir).st_mode & 0o777) == 0o700
    assert glob.glob(os.path.join(td, "govless-cli.*")) == [], "R6-REV-02: per-UID path leaked ephemeral dirs"

    # Shared session file inside govless-cli-<uid> must NOT be deleted by _gv_cleanup_ephemeral_runtime_dir
    canary_cookie = os.path.join(expected_uid_dir, "govless_cookie.txt")
    open(canary_cookie, "w").write("SESSION_OK")
    subprocess.run(
        ["bash", "-c", "set -euo pipefail; uname() { echo TestOS; }; source lib/common.sh; _gv_cleanup_ephemeral_runtime_dir"],
        env=clean_env, capture_output=True, text=True, check=True,
    )
    assert os.path.isfile(canary_cookie) and open(canary_cookie).read() == "SESSION_OK", \
        "R6-REV-02: _gv_cleanup_ephemeral_runtime_dir deleted shared session cookie"

    # Squatted govless-cli-<uid> (symlink) falls back to 0700 mktemp -d and cleans up on EXIT
    os.unlink(canary_cookie)
    os.rmdir(expected_uid_dir)
    decoy = os.path.join(td, "decoy_target")
    os.makedirs(decoy)
    os.symlink(decoy, expected_uid_dir)
    r_sq_uid = subprocess.run(
        ["bash", "-c", """
            set -euo pipefail
            uname() { echo TestOS; }
            source lib/common.sh
            trap _gv_cleanup_ephemeral_runtime_dir EXIT
            d1="$(_gv_runtime_dir)"
            d2="$(_gv_runtime_dir)"
            mode="$(stat -c '%a' "$d1" 2>/dev/null || stat -f '%Lp' "$d1")"
            printf '%s|%s|%s|%s\n' "$d1" "$d2" "$mode" "${_GV_RUNTIME_DIR_EPHEMERAL:-0}"
        """],
        env=clean_env, capture_output=True, text=True, check=True,
    )
    d1, d2, dmode, ephem_flag = r_sq_uid.stdout.strip().split("|")
    assert d1 == d2 and d1 != expected_uid_dir and d1 != decoy, (d1, d2)
    assert os.path.basename(d1).startswith("govless-cli."), d1
    assert dmode == "700" and ephem_flag == "1", (dmode, ephem_flag)
    assert not os.path.exists(d1), f"R6-REV-02: ephemeral fallback dir not cleaned up on exit: {d1}"
    assert glob.glob(os.path.join(td, "govless-cli.*")) == [], "R6-REV-02: leftover ephemeral dirs after squatted fallback"

    # Verify govless.sh uses _gv_cleanup_ephemeral_runtime_dir (not bare `trap - EXIT`) on daemon/timer modes
    gov_txt = open("govless.sh", encoding="utf-8").read()
    for flag in ("--egress-awg-up)", "--egress-awg-down)", "--egress-probe)", "--site-template-*)"):
        matches = [ln for ln in gov_txt.splitlines() if ln.lstrip().startswith(flag)]
        assert matches, f"R6-REV-02 missing case branch for {flag}"
        assert "trap _gv_cleanup_ephemeral_runtime_dir EXIT" in matches[0], f"R6-REV-02 missing ephemeral trap on {flag}: {matches[0]}"

# 3. R6-REV-03: _gv_runtime_dir_is_safe rejects system roots & group/world-writable dirs (1777/0770)
#    WITHOUT mutating their permissions, while still accepting 0750 (/run/govless).
with tempfile.TemporaryDirectory() as td:
    clean_env = {k: v for k, v in os.environ.items()
                 if k not in ("GOVLESS_RUNTIME_DIR", "_GV_RUNTIME_DIR", "_GV_RUNTIME_DIR_EPHEMERAL",
                              "_GV_RUNTIME_DIR_OWNER_PID", "XDG_RUNTIME_DIR")}
    clean_env["TMPDIR"] = td

    for label, mode_val in (("1777", 0o1777), ("0770", 0o0770)):
        shared = os.path.join(td, f"shared_{label}")
        os.makedirs(shared)
        os.chmod(shared, mode_val)
        before_mode = os.stat(shared).st_mode & 0o7777
        assert before_mode == mode_val, (label, oct(before_mode), oct(mode_val))
        env_s = dict(clean_env, GOVLESS_RUNTIME_DIR=shared)
        r_s = subprocess.run(
            ["bash", "-c", """
                set -euo pipefail
                source lib/common.sh
                trap cleanup_temp_files EXIT
                d="$(_gv_runtime_dir)"
                m="$(stat -c '%a' "$d" 2>/dev/null || stat -f '%Lp' "$d")"
                printf '%s|%s\n' "$d" "$m"
            """],
            env=env_s, capture_output=True, text=True, check=True,
        )
        got_d, got_m = r_s.stdout.strip().split("|")
        after_mode = os.stat(shared).st_mode & 0o7777
        assert got_d != shared, f"R6-REV-03: accepted unsafe {label} dir {shared}"
        assert got_m == "700", f"R6-REV-03: fallback dir mode not 700: {got_m}"
        assert after_mode == mode_val, f"R6-REV-03: mutated {label} dir mode {oct(mode_val)} -> {oct(after_mode)}"

    # System roots must be rejected, while owned 0750 (/run/govless-like) must pass
    d_0750 = os.path.join(td, "govless_0750")
    os.makedirs(d_0750)
    os.chmod(d_0750, 0o750)
    r_chk = subprocess.run(["bash", "-c", f"""
        source lib/common.sh
        for bad in / /tmp /var/tmp /run /var/run; do
            if _gv_runtime_dir_is_safe "$bad"; then
                echo "BAD_ACCEPTED:$bad"
                exit 1
            fi
        done
        _gv_runtime_dir_is_safe {d_0750!r} || {{ echo "0750_REJECTED"; exit 1; }}
        echo "OK"
    """], env=clean_env, capture_output=True, text=True, check=True)
    assert r_chk.stdout.strip() == "OK", r_chk.stdout

# 4. R6-REV-04: I18N[xui_acme_install_fail] formats actual $acme_log path in both EN and RU
for lf in ("lib/lang/en.sh", "lib/lang/ru.sh"):
    assert "/tmp/govless_acme_issue.log" not in open(lf, encoding="utf-8").read(), \
        f"R6-REV-04: hardcoded /tmp/govless_acme_issue.log remains in {lf}"
assert 'tf xui_acme_install_fail "$_arc" "$acme_log"' in open("lib/xui.sh", encoding="utf-8").read(), \
    "R6-REV-04: lib/xui.sh must pass $acme_log to tf xui_acme_install_fail"
for lang in ("en", "ru"):
    r_i18n = subprocess.run(
        ["bash", "-c", f"source lib/common.sh; source lib/i18n.sh; load_language {lang}; tf xui_acme_install_fail 124 /run/govless/cli/govless_acme_issue.log"],
        capture_output=True, text=True, check=True,
    )
    assert "124" in r_i18n.stdout and "/run/govless/cli/govless_acme_issue.log" in r_i18n.stdout, \
        f"R6-REV-04 ({lang}): unexpected formatted message: {r_i18n.stdout!r}"

# 5. R6-REV-05: deploy_pro.sh uses $(_gv_runtime_dir)/govless_links.json via sys.argv[1];
#    lib/keyinstall.sh guards [ -n "$_krt" ] before rm -f
dp_txt = open("deploy_pro.sh", encoding="utf-8").read()
assert "/tmp/govless_links.json" not in dp_txt, "R6-REV-05: hardcoded /tmp/govless_links.json remains in deploy_pro.sh"
assert "sys.argv[1]" in dp_txt and "_gv_runtime_dir" in dp_txt, "R6-REV-05: deploy_pro.sh must pass runtime links path via sys.argv[1]"
ki_txt = open("lib/keyinstall.sh", encoding="utf-8").read()
assert '[ -n "$_krt" ] && rm -f "${_krt}/govless_xui_install.log"' in ki_txt, \
    "R6-REV-05: lib/keyinstall.sh missing [ -n \"$_krt\" ] guard"
PY
pass "Wave-6 Post-Review closures (R6-REV-01..05)"

# ── Wave-7 Final Polish closures (R7-LC-01, R7-D-01/R7-XE-02, R7-LC-02) ──
python3 - <<'PY' || fail "Wave-7 Final Polish closures (R7-LC-01, R7-D-01, R7-LC-02) failed"
import glob
import os
import re
import stat
import subprocess
import tempfile

xui_src = open("lib/xui.sh", encoding="utf-8").read()
rm_body = xui_src.split("remove_everything() {", 1)[1].split("\n}\n", 1)[0]

# 1. R7-LC-01: remove_everything() allocates _flog in private 0700 govless-remove.XXXXXX
#    outside /run/govless, preserves logged failures across rm -rf /run/govless,
#    cleans temp dir when 0 failures occur, and NEVER calls _gv_runtime_dir (no orphan /run/govless/cli).
rm_code_lines = "\n".join(ln for ln in rm_body.splitlines() if not ln.lstrip().startswith("#"))
assert not re.search(r"\b_gv_runtime_dir\b", rm_code_lines), "R7-LC-01: remove_everything() must not call _gv_runtime_dir"
assert 'mktemp -d "${_tmp_base}/govless-remove.XXXXXX"' in rm_body, \
    "R7-LC-01: remove_everything() must allocate private govless-remove.XXXXXX dir"

step0 = rm_body.split("# 1a.", 1)[0]
step11 = "# 11." + rm_body.split("# 11.", 1)[1].split('log_success "$(t remove_all_done)"', 1)[0]

with tempfile.TemporaryDirectory() as td:
    fake_tmp = os.path.join(td, "tmp")
    os.makedirs(fake_tmp, mode=0o700)
    # Sandbox /tmp globs inside extracted Step 11 so this test never touches host /tmp
    step11_safe = step11.replace("/tmp/govless_*", f"{fake_tmp}/govless_*").replace("/tmp/x-ui-linux-*", f"{fake_tmp}/x-ui-linux-*")

    def _run_remove_harness(fail_cmd: str, run_parent_name: str):
        fake_run_root = os.path.join(td, run_parent_name, "govless")
        fake_run_cli = os.path.join(fake_run_root, "cli")
        os.makedirs(fake_run_cli, mode=0o700, exist_ok=True)
        scratch_tmp = os.path.join(fake_tmp, "govless_old_scratch")
        open(scratch_tmp, "w").write("stale")
        script = f"""
            set -euo pipefail
            export TMPDIR={fake_tmp!r}
            export GOVLESS_RUNTIME_DIR={fake_run_cli!r}
            source lib/common.sh
            source lib/i18n.sh
            load_language en
            source lib/xui.sh
            _run_sim() {{
{step0}
                printf 'FLOG=%s\\nREMTMP=%s\\n' "$_flog" "$_rem_tmp"
                remove_try "stop fake-svc" {fail_cmd}
                # Simulate Step 5: rm -rf /etc/govless /run/govless
                rm -rf {fake_run_root!r}
                [ ! -e {fake_run_root!r} ] || {{ echo "FAKE_RUN_NOT_DELETED" >&2; exit 2; }}
                [ -e "$_flog" ] || {{ echo "FLOG_WIPED_BY_STEP5" >&2; exit 3; }}
{step11_safe}
            }}
            _run_sim
            cleanup_temp_files
        """
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
        kv = dict(ln.split("=", 1) for ln in r.stdout.splitlines() if "=" in ln)
        return r, kv, fake_run_root, scratch_tmp

    # Case A: failure recorded -> survives Step 5, reported with real path, preserved on disk, /run/govless NOT recreated
    r_fail, kv_fail, run_a, scratch_a = _run_remove_harness("false", "case_a_run")
    flog_a = kv_fail["FLOG"]
    rem_a = kv_fail["REMTMP"]
    assert run_a not in flog_a and "/run/govless" not in flog_a, f"R7-LC-01: _flog inside run/govless: {flog_a}"
    assert os.path.isdir(rem_a) and (os.stat(rem_a).st_mode & 0o777) == 0o700, f"R7-LC-01: bad _rem_tmp perms: {rem_a}"
    assert os.path.isfile(flog_a) and (os.stat(flog_a).st_mode & 0o777) == 0o600, f"R7-LC-01: bad _flog perms: {flog_a}"
    assert "FAIL: stop fake-svc" in open(flog_a).read(), open(flog_a).read()
    assert flog_a in (r_fail.stdout + r_fail.stderr), f"R7-LC-01: report missing real _flog path: {r_fail.stderr!r}"
    assert "FAIL: stop fake-svc" in (r_fail.stdout + r_fail.stderr), r_fail.stdout + r_fail.stderr
    assert not os.path.exists(run_a), f"R7-LC-01: Step 11 recreated {run_a}"
    assert not os.path.exists(scratch_a), "R7-LC-01: Step 11 failed to clean legacy /tmp/govless_*"

    # Case B: zero failures -> _rem_tmp cleanly removed, no failure warning, /run/govless NOT recreated
    r_ok, kv_ok, run_b, scratch_b = _run_remove_harness("true", "case_b_run")
    rem_b = kv_ok["REMTMP"]
    assert not os.path.exists(rem_b), f"R7-LC-01: clean uninstall leaked _rem_tmp: {rem_b}"
    assert "FAIL:" not in (r_ok.stdout + r_ok.stderr), r_ok.stdout + r_ok.stderr
    assert not os.path.exists(run_b), f"R7-LC-01: Step 11 recreated {run_b} on clean uninstall"
    assert not os.path.exists(scratch_b), "R7-LC-01: Step 11 failed to clean legacy /tmp/govless_*"

# 2. R7-D-01 / R7-XE-02: backup_govless() assigns _GV_BACKUP_* directly with zero pre-registration chmod window
bak_body = xui_src.split("backup_govless() {", 1)[1].split("\n}\n", 1)[0]
assert '_GV_BACKUP_OUT_FILE="$cand"' in bak_body
assert '_GV_BACKUP_STAGE_DIR=$(umask 077 && mktemp -d "${_stage_parent}/govless_backup_stage.XXXXXX" 2>/dev/null)' in bak_body
assert '_GV_BACKUP_TMP_FILE=$(umask 077 && mktemp "${out_dir}/.govless-${ts}.tgz.tmp.XXXXXX" 2>/dev/null)' in bak_body
assert 'chmod 700 "$stage_dir"' not in bak_body, "R7-D-01: racy chmod 700 before _GV_BACKUP_STAGE_DIR still present"
assert 'chmod 600 "$tmp_file"' not in bak_body, "R7-D-01: racy chmod 600 before _GV_BACKUP_TMP_FILE still present"

# 3. R7-LC-02: I18N[api_inbound_created] parameterized in EN/RU and all callers use tf with $inb_port
en_sh = open("lib/lang/en.sh", encoding="utf-8").read()
ru_sh = open("lib/lang/ru.sh", encoding="utf-8").read()
api_sh = open("lib/xui_api.sh", encoding="utf-8").read()
assert 'I18N[api_inbound_created]="VPN connection created (port %s)"' in en_sh
assert 'I18N[api_inbound_created]="VPN-подключение создано (порт %s)"' in ru_sh
assert "$(t api_inbound_created)" not in api_sh, "R7-LC-02: unparameterized $(t api_inbound_created) remains"
assert api_sh.count('$(tf api_inbound_created "$inb_port")') == 2, \
    "R7-LC-02: expected exactly 2 tf api_inbound_created callers in lib/xui_api.sh"
for lang, expected in (("en", "VPN connection created (port 20443)"), ("ru", "VPN-подключение создано (порт 20443)")):
    r_msg = subprocess.run(
        ["bash", "-c", f"source lib/common.sh; source lib/i18n.sh; load_language {lang}; tf api_inbound_created 20443"],
        capture_output=True, text=True, check=True,
    )
    assert r_msg.stdout.strip() == expected, f"R7-LC-02 ({lang}): got {r_msg.stdout!r}, expected {expected!r}"
PY
pass "Wave-7 Final Polish closures (R7-LC-01, R7-D-01/R7-XE-02, R7-LC-02)"

# ── v1.5.5: APT lock mitigation + Pro install UX fixes ────────────────────
python3 - <<'PY' || fail "v1.5.5 APT lock mitigation + Pro install UX suite failed"
import fcntl
import json
import os
import pty
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

IS_ROOT = (os.geteuid() == 0)

def _write_exec(path: str, content: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path, 0o755)

def _extract_fn(src: str, name: str) -> str:
    m = re.search(rf"(?ms)^{re.escape(name)}\(\)\s*\{{.*?^\}}", src)
    assert m is not None, f"Function {name}() not found"
    return m.group(0)

common_src = open("lib/common.sh", encoding="utf-8").read()
phasea_src = open("phase-a/systemd/install/install_phase_a.sh", encoding="utf-8").read()
govless_src = open("govless.sh", encoding="utf-8").read()
website_src = open("lib/website.sh", encoding="utf-8").read()
bootstrap_src = open("bootstrap.sh", encoding="utf-8").read()
install_src = open("install.sh", encoding="utf-8").read()
modesw_src = open("lib/mode_switch.sh", encoding="utf-8").read()
xui_src = open("lib/xui.sh", encoding="utf-8").read()
ki_src = open("lib/keyinstall.sh", encoding="utf-8").read()
tpl_src = open("lib/templates_catalog.sh", encoding="utf-8").read()

# 0. Version parity across all 3 canonical locations (bumped to 1.5.10)
gopack = json.load(open("gopack.json", encoding="utf-8"))
methods_src = open("phase-a/govlessctl/methods.py", encoding="utf-8").read()
assert 'GOVLESS_VERSION="1.5.10"' in common_src
assert gopack["version"] == "1.5.10"
assert 'VERSION = "1.5.10"' in methods_src

# 1. (a) fuser -v multiline & single-line holder parsing in lib/common.sh AND install_phase_a.sh
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    lf = os.path.join(td, "lock-frontend")
    open(lf, "wb").close()

    # Mock fuser returning Ubuntu's multiline output (filename on line 2, process on line 3)
    _write_exec(
        os.path.join(fake_bin, "fuser"),
        """#!/bin/bash
for _fa in "$@"; do [ "$_fa" = "--" ] && { echo "No process specification given" >&2; exit 1; }; done
cat <<'EOF' >&2
                     USER        PID ACCESS COMMAND
/var/lib/dpkg/lock-frontend:
                     root       4123 F.... unattended-upgr
EOF
exit 0
""",
    )
    # Mock sleep to 0.05s so lock-wait test finishes fast
    _write_exec(os.path.join(fake_bin, "sleep"), "#!/bin/bash\n/bin/sleep 0.05\n")

    # Test lib/common.sh apt_lock_wait with real POSIX fcntl lock held briefly
    holder = subprocess.Popen(
        [
            sys.executable, "-c",
            "import fcntl, sys, time; f=open(sys.argv[1],'r+b'); "
            "fcntl.lockf(f.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB); "
            "print('LOCKED', flush=True); time.sleep(0.35)",
            lf,
        ],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout and holder.stdout.readline().strip() == "LOCKED"
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env['PATH']}"
        env["GOVLESS_APT_LOCK_FILES"] = lf
        env["GOVLESS_NO_STOP_UNATTENDED"] = "1"
        env["GOVLESS_NO_PAUSE_APT"] = "1"
        r = subprocess.run(
            ["bash", "-euo", "pipefail", "-c",
             "source lib/common.sh; source lib/i18n.sh; load_language en; apt_lock_wait 60"],
            env=env, capture_output=True, text=True, check=True,
        )
        assert "(unattended-upgr)" in r.stderr, f"common.sh fuser parse failed: {r.stderr!r}"
        assert "/var/lib/dpkg/lock-frontend:" not in r.stderr, f"common.sh leaked lock path: {r.stderr!r}"
    finally:
        holder.wait(timeout=5)

    # Test install_phase_a.sh _apt_lock_wait using real GOVLESS_APT_LOCK_FILES (N-4: no .replace hack)
    if not IS_ROOT:
        fn_held = _extract_fn(phasea_src, "_apt_lock_held")
        fn_wait = _extract_fn(phasea_src, "_apt_lock_wait")
        holder2 = subprocess.Popen(
            [
                sys.executable, "-c",
                "import fcntl, sys, time; f=open(sys.argv[1],'r+b'); "
                "fcntl.lockf(f.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB); "
                "print('LOCKED', flush=True); time.sleep(0.35)",
                lf,
            ],
            stdout=subprocess.PIPE, text=True,
        )
        try:
            assert holder2.stdout and holder2.stdout.readline().strip() == "LOCKED"
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            env["GOVLESS_APT_LOCK_FILES"] = lf
            script = f"""
_stop_calls=0
_gv_request_unattended_upgrade_stop() {{ _stop_calls=$((_stop_calls + 1)); }}
{fn_held}
{fn_wait}
_apt_lock_wait 60
printf 'STOP_CALLS=%s\\n' "$_stop_calls"
"""
            r2 = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", script],
                env=env, capture_output=True, text=True, check=True,
            )
            out2 = r2.stdout + r2.stderr
            assert "held by unattended-upgr," in out2, f"install_phase_a.sh fuser parse failed: {out2!r}"
            assert "/var/lib/dpkg/lock-frontend:" not in out2, f"install_phase_a.sh leaked lock path: {out2!r}"
            assert "STOP_CALLS=2" in r2.stdout, f"expected unattended-upgrade stop at elapsed 0 and 10: {r2.stdout!r}"
        finally:
            holder2.wait(timeout=5)
    else:
        print("[SKIP] install_phase_a.sh non-root GOVLESS_APT_LOCK_FILES test (running as root)", file=sys.stderr)

    # Nit-1: 200+ line (>128KB) mock fuser under set -euo pipefail must not lose holder to SIGPIPE
    _write_exec(
        os.path.join(fake_bin, "fuser"),
        """#!/bin/bash
for _fa in "$@"; do [ "$_fa" = "--" ] && { echo "No process specification given" >&2; exit 1; }; done
printf '                     USER        PID ACCESS COMMAND\\n' >&2
printf '/var/lib/dpkg/lock-frontend:\\n' >&2
printf '                     root       4123 F.... unattended-upgr\\n' >&2
for _i in $(seq 1 2500); do
    printf '                     root      %5d F.... filler-process-padding-line-0123456789abcdef\\n' "$_i" >&2
done
exit 0
""",
    )
    holder_big = subprocess.Popen(
        [
            sys.executable, "-c",
            "import fcntl, sys, time; f=open(sys.argv[1],'r+b'); "
            "fcntl.lockf(f.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB); "
            "print('LOCKED', flush=True); time.sleep(0.35)",
            lf,
        ],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder_big.stdout and holder_big.stdout.readline().strip() == "LOCKED"
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env['PATH']}"
        env["GOVLESS_APT_LOCK_FILES"] = lf
        env["GOVLESS_NO_STOP_UNATTENDED"] = "1"
        env["GOVLESS_NO_PAUSE_APT"] = "1"
        r_big = subprocess.run(
            ["bash", "-euo", "pipefail", "-c",
             "source lib/common.sh; source lib/i18n.sh; load_language en; apt_lock_wait 60"],
            env=env, capture_output=True, text=True, check=True,
        )
        assert "(unattended-upgr)" in r_big.stderr, f"Nit-1 SIGPIPE wiped holder in common.sh: {r_big.stderr!r}"
    finally:
        holder_big.wait(timeout=5)
    if not IS_ROOT:
        holder_big2 = subprocess.Popen(
            [
                sys.executable, "-c",
                "import fcntl, sys, time; f=open(sys.argv[1],'r+b'); "
                "fcntl.lockf(f.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB); "
                "print('LOCKED', flush=True); time.sleep(0.35)",
                lf,
            ],
            stdout=subprocess.PIPE, text=True,
        )
        try:
            assert holder_big2.stdout and holder_big2.stdout.readline().strip() == "LOCKED"
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            env["GOVLESS_APT_LOCK_FILES"] = lf
            fn_h = _extract_fn(phasea_src, "_apt_lock_held")
            fn_w = _extract_fn(phasea_src, "_apt_lock_wait")
            r_big2 = subprocess.run(
                ["bash", "-euo", "pipefail", "-c",
                 f"_gv_request_unattended_upgrade_stop() {{ :; }}\n{fn_h}\n{fn_w}\n_apt_lock_wait 60"],
                env=env, capture_output=True, text=True, check=True,
            )
            assert "held by unattended-upgr," in (r_big2.stdout + r_big2.stderr), \
                f"Nit-1 SIGPIPE wiped holder in install_phase_a.sh: {r_big2.stdout!r} {r_big2.stderr!r}"
        finally:
            holder_big2.wait(timeout=5)

    # Also check single-line fuser output (short path + process on line 2)
    _write_exec(
        os.path.join(fake_bin, "fuser"),
        """#!/bin/bash
for _fa in "$@"; do [ "$_fa" = "--" ] && { echo "No process specification given" >&2; exit 1; }; done
cat <<'EOF' >&2
                     USER        PID ACCESS COMMAND
/tmp/lk:             root       9912 F.... apt-get
EOF
exit 0
""",
    )
    holder3 = subprocess.Popen(
        [
            sys.executable, "-c",
            "import fcntl, sys, time; f=open(sys.argv[1],'r+b'); "
            "fcntl.lockf(f.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB); "
            "print('LOCKED', flush=True); time.sleep(0.35)",
            lf,
        ],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder3.stdout and holder3.stdout.readline().strip() == "LOCKED"
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env['PATH']}"
        env["GOVLESS_APT_LOCK_FILES"] = lf
        env["GOVLESS_NO_STOP_UNATTENDED"] = "1"
        env["GOVLESS_NO_PAUSE_APT"] = "1"
        r3 = subprocess.run(
            ["bash", "-euo", "pipefail", "-c",
             "source lib/common.sh; source lib/i18n.sh; load_language en; apt_lock_wait 60"],
            env=env, capture_output=True, text=True, check=True,
        )
        assert "(apt-get)" in r3.stderr, f"single-line fuser parse failed: {r3.stderr!r}"
    finally:
        holder3.wait(timeout=5)

# 2. (b) / S-1: _gv_request_unattended_upgrade_stop exact matching (Python + shell fallback)
def _test_unattended_stop(shell_preamble: str, label: str, shell_fallback_only: bool = False) -> None:
    with tempfile.TemporaryDirectory() as td:
        proc_root = os.path.join(td, "proc")
        os.makedirs(proc_root)
        sig_code = """
import signal, sys, time
out = sys.argv[1]
def on_term(signum, _frame):
    with open(out, "w") as f:
        f.write(f"SIG:{signum}\\n")
    sys.exit(0)
signal.signal(signal.SIGTERM, on_term)
print("READY", flush=True)
time.sleep(30)
"""
        specs = [
            # Positive cases (MUST receive SIGTERM)
            ("uu_py3", b"/usr/bin/python3\x00/usr/bin/unattended-upgrade\x00", True),
            ("uu_py312_s", b"/usr/bin/python3.12\x00-s\x00/usr/bin/unattended-upgrade\x00", True),
            ("uu_py3_Es", b"/usr/bin/python3\x00-Es\x00/usr/bin/unattended-upgrade\x00", True),
            ("uu_direct", b"/usr/bin/unattended-upgrade\x00", True),
            # Negative cases (MUST stay alive, 0 signals)
            ("uu_shutdown", b"/usr/bin/python3\x00/usr/share/unattended-upgrades/unattended-upgrade-shutdown\x00--wait-for-signal\x00", False),
            ("dpkg", b"/usr/bin/dpkg\x00--configure\x00-a\x00", False),
            ("apt_get", b"/usr/bin/apt-get\x00install\x00-y\x00nginx\x00", False),
            ("apt_bin", b"/usr/bin/apt\x00upgrade\x00", False),
            ("py_monitor_arg", b"/usr/bin/python3\x00/opt/monitor.py\x00--file\x00/usr/bin/unattended-upgrade\x00", False),
            ("home_spoof", b"/home/user/bin/unattended-upgrade\x00", False),
            ("py_dash_c_nl", b"/usr/bin/python3\x00-c\x00import time\n/usr/bin/unattended-upgrade\x00", False),
        ]
        bash_bin = shutil.which("bash") or "/bin/bash"
        run_path = os.environ["PATH"]
        if shell_fallback_only:
            # Hermetic PATH without python3 so the pure-shell NUL-safe fallback executes
            herm_bin = os.path.join(td, "herm_bin")
            os.makedirs(herm_bin)
            for tool in ("id", "uname", "tr", "stat", "mktemp", "mkdir", "chmod", "rm", "sed", "grep", "awk", "head", "find"):
                p_tool = shutil.which(tool)
                if p_tool and not os.path.exists(os.path.join(herm_bin, tool)):
                    os.symlink(p_tool, os.path.join(herm_bin, tool))
            run_path = herm_bin

        procs = {}
        markers = {}
        try:
            for key, cmdline, _should_term in specs:
                marker = os.path.join(td, f"{key}.sig")
                p = subprocess.Popen([sys.executable, "-c", sig_code, marker], stdout=subprocess.PIPE, text=True)
                assert p.stdout and p.stdout.readline().strip() == "READY"
                procs[key] = p
                markers[key] = marker
                pdir = os.path.join(proc_root, str(p.pid))
                os.makedirs(pdir)
                with open(os.path.join(pdir, "cmdline"), "wb") as f:
                    f.write(cmdline)

            # First verify GOVLESS_NO_STOP_UNATTENDED=1 signals nobody
            env_off = os.environ.copy()
            env_off["PATH"] = run_path
            env_off["GOVLESS_UNATTENDED_PROC_ROOT"] = proc_root
            env_off["GOVLESS_NO_STOP_UNATTENDED"] = "1"
            env_off["GOVLESS_NO_PAUSE_APT"] = "1"
            subprocess.run(
                [bash_bin, "-euo", "pipefail", "-c", f"{shell_preamble}\n_gv_request_unattended_upgrade_stop"],
                env=env_off, check=True, capture_output=True, text=True,
            )
            time.sleep(0.15)
            for key, p in procs.items():
                assert p.poll() is None, f"{label}: GOVLESS_NO_STOP_UNATTENDED=1 still signaled {key}"

            # Now run for real: ONLY the 4 positive targets get SIGTERM; all 7 negative stay alive
            env_on = os.environ.copy()
            env_on["PATH"] = run_path
            env_on["GOVLESS_UNATTENDED_PROC_ROOT"] = proc_root
            env_on["GOVLESS_NO_STOP_UNATTENDED"] = "0"
            env_on["GOVLESS_NO_PAUSE_APT"] = "1"
            subprocess.run(
                [bash_bin, "-euo", "pipefail", "-c", f"{shell_preamble}\n_gv_request_unattended_upgrade_stop"],
                env=env_on, check=True, capture_output=True, text=True,
            )
            for key, _cmdline, should_term in specs:
                if should_term:
                    rc = procs[key].wait(timeout=5)
                    assert rc == 0, f"{label}: {key} did not exit cleanly via SIGTERM handler (rc={rc})"
                    assert os.path.isfile(markers[key]) and open(markers[key]).read().strip() == f"SIG:{int(signal.SIGTERM)}", \
                        f"{label}: expected SIGTERM marker for {key}"
            time.sleep(0.2)
            for key, _cmdline, should_term in specs:
                if not should_term:
                    assert procs[key].poll() is None, f"{label}: negative case {key} was wrongly signaled!"
                    assert not os.path.exists(markers[key]), f"{label}: negative case {key} received SIGTERM!"
        finally:
            for p in procs.values():
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)

if not IS_ROOT:
    _test_unattended_stop("source lib/common.sh", "lib/common.sh [python]", shell_fallback_only=False)
    _test_unattended_stop("source lib/common.sh", "lib/common.sh [shell]", shell_fallback_only=True)
    phasea_stop = "_gv_pause_apt_background() { :; }\n" + _extract_fn(phasea_src, "_gv_request_unattended_upgrade_stop")
    _test_unattended_stop(phasea_stop, "install_phase_a.sh [python]", shell_fallback_only=False)
    _test_unattended_stop(phasea_stop, "install_phase_a.sh [shell]", shell_fallback_only=True)
else:
    print("[SKIP] _test_unattended_stop non-root proc override tests (running as root)", file=sys.stderr)

# Static verification of S-1 UID=0 & BASHPID ancestor walk across all 4 scripts
for label, src in (("bootstrap.sh", bootstrap_src), ("install.sh", install_src), ("lib/common.sh", common_src), ("install_phase_a.sh", phasea_src)):
    assert "def is_root_proc(proc_dir):" in src, f"{label}: missing UID=0 check"
    assert 'EXACT_TARGETS = ("/usr/bin/unattended-upgrade", "/bin/unattended-upgrade")' in src, f"{label}: missing exact path targets"
for label, src in (("lib/common.sh", common_src), ("install_phase_a.sh", phasea_src)):
    fn_u = _extract_fn(src, "_gv_request_unattended_upgrade_stop")
    assert '_cur="${BASHPID:-$$}"' in fn_u, f"{label}: shell fallback must start ancestor walk at BASHPID"
    assert "read -r -d ''" in fn_u and "tr '\\0' '\\n'" not in fn_u, f"{label}: shell fallback must use NUL-safe read -d ''"

# 3. (c) Spinner pause/resume during apt_lock_wait + localized spinner calls in lib/website.sh
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    lf = os.path.join(td, "lock-spin")
    open(lf, "wb").close()
    _write_exec(
        os.path.join(fake_bin, "fuser"),
        "#!/bin/bash\nfor _fa in \"$@\"; do [ \"$_fa\" = \"--\" ] && { echo 'No process specification given' >&2; exit 1; }; done\nprintf '  USER PID ACCESS COMMAND\\n/var/lib/dpkg/lock-frontend:\\n  root 777 F.... unattended-upgr\\n' >&2\n",
    )
    _write_exec(os.path.join(fake_bin, "sleep"), "#!/bin/bash\n/bin/sleep 0.05\n")
    holder = subprocess.Popen(
        [
            sys.executable, "-c",
            "import fcntl, sys, time; f=open(sys.argv[1],'r+b'); "
            "fcntl.lockf(f.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB); "
            "print('LOCKED', flush=True); time.sleep(0.35)",
            lf,
        ],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout and holder.stdout.readline().strip() == "LOCKED"
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env['PATH']}"
        env["GOVLESS_APT_LOCK_FILES"] = lf
        env["GOVLESS_NO_STOP_UNATTENDED"] = "1"
        env["GOVLESS_NO_PAUSE_APT"] = "1"
        script = """
source lib/common.sh
source lib/i18n.sh
load_language ru
start_spinner "$(t site_nginx_installing)"
apt_lock_wait 60
printf 'RESUMED_PID=%s\\nRESUMED_MSG=%s\\n' "${SPINNER_PID:-}" "${SPINNER_MSG:-}"
stop_spinner
printf 'STOPPED_PID=%s\\nSTOPPED_MSG=%s\\n' "${SPINNER_PID:-}" "${SPINNER_MSG:-}"
"""
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env, capture_output=True, text=True, check=True)
        kv = dict(ln.split("=", 1) for ln in r.stdout.splitlines() if "=" in ln)
        assert kv["RESUMED_PID"].isdigit(), f"spinner not resumed after apt_lock_wait: {kv}"
        assert kv["RESUMED_MSG"] == "Устанавливаю nginx…", f"spinner msg lost: {kv}"
        assert kv["STOPPED_PID"] == "" and kv["STOPPED_MSG"] == "", f"stop_spinner did not clear state: {kv}"
        # Ensure apt_lock_waiting never shares a line with un-cleared spinner text
        wait_lines = [ln for ln in r.stderr.splitlines() if "unattended-upgr" in ln]
        assert wait_lines, f"apt_lock_waiting missing in stderr: {r.stderr!r}"
        for ln in wait_lines:
            tail = ln.rsplit("\r\x1b[K", 1)[-1]
            assert "Устанавливаю nginx" not in tail, f"spinner collided with apt_lock_waiting: {ln!r}"
        assert "apt освободился" in r.stderr, f"apt_lock_free missing: {r.stderr!r}"
    finally:
        holder.wait(timeout=5)

assert 'run_with_spinner "Installing nginx"' not in website_src, "hardcoded English nginx spinner remains in lib/website.sh"
assert 'run_with_spinner "Installing certbot"' not in website_src, "hardcoded English certbot spinner remains in lib/website.sh"
assert website_src.count('run_with_spinner "$(t site_nginx_installing)" install_nginx') == 2
assert website_src.count('run_with_spinner "$(t site_certbot_installing)" install_certbot') == 1
# Verify install_nginx suppresses duplicate log_info when SPINNER_PID is active, prints when empty
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    _write_exec(os.path.join(fake_bin, "systemctl"), "#!/bin/bash\nexit 0\n")
    _write_exec(os.path.join(fake_bin, "apt-get"), "#!/bin/bash\nexit 0\n")
    r_spin = subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         f"export PATH={shlex.quote(fake_bin)}:/usr/bin:/bin; source lib/common.sh; source lib/i18n.sh; load_language ru; source lib/website.sh; "
         "get_pkg_manager() { echo apt; }; apt_update() { return 0; }; apt_install() { return 0; }; "
         "SPINNER_PID=99999; install_nginx; echo '---'; SPINNER_PID=''; install_nginx"],
        capture_output=True, text=True, check=True,
    )
    # Without nginx installed, first call (SPINNER_PID set) prints no log_info; second prints it once
    assert r_spin.stderr.count("Устанавливаю nginx") <= 1, f"duplicate nginx log with spinner: {r_spin.stderr!r}"

# 4. (d) GOVLESS_APT_UPDATED=1 single-update caching + --force retry on apt_install failure + batching
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    log_f = os.path.join(td, "apt.log")
    fail_once = os.path.join(td, "fail_install_once")
    open(fail_once, "w").close()
    _write_exec(
        os.path.join(fake_bin, "apt-get"),
        f"""#!/bin/bash
printf '%s\\n' "$*" >> {shlex.quote(log_f)}
for a in "$@"; do
    if [ "$a" = "install" ]; then
        if [ -f {shlex.quote(fail_once)} ]; then
            rm -f {shlex.quote(fail_once)}
            exit 100
        fi
        exit 0
    fi
done
exit 0
""",
    )
    _write_exec(os.path.join(fake_bin, "dpkg"), "#!/bin/bash\nexit 1\n")
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    env["GOVLESS_APT_LOCK_FILES"] = ""
    env["GOVLESS_APT_UPDATED"] = "0"
    script = """
source lib/common.sh
source lib/i18n.sh
load_language en
apt_update
printf 'AFTER1=%s\\n' "${GOVLESS_APT_UPDATED:-0}"
apt_update
apt_update --force
apt_install nginx
"""
    r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env, capture_output=True, text=True, check=True)
    assert "AFTER1=1" in r.stdout, r.stdout
    lines = [ln.strip() for ln in open(log_f, encoding="utf-8").read().splitlines() if ln.strip()]
    upd_lines = [ln for ln in lines if " update " in f" {ln} "]
    inst_lines = [ln for ln in lines if " install " in f" {ln} "]
    # Expected updates: (1) first apt_update, (2) apt_update --force, (3) forced refresh on apt_install retry
    assert len(upd_lines) == 3, f"Expected exactly 3 apt-get update calls (cache hit skipped #2), got {upd_lines}"
    # Expected installs: (1) failed attempt, (2) succeeded after forced refresh — NO AllowInsecureRepositories fallback!
    assert len(inst_lines) == 2, f"Expected 2 apt-get install calls, got {inst_lines}"
    assert not any("AllowInsecureRepositories=true" in ln for ln in inst_lines), f"Should have retried cleanly before insecure fallback: {inst_lines}"

    # Verify install_dependencies batches Pro extra packages in ONE transaction & keeps python3-venv/pip non-fatal
    log_b = os.path.join(td, "batch.log")
    _write_exec(
        os.path.join(fake_bin, "apt-get"),
        f"""#!/bin/bash
printf '%s\\n' "$*" >> {shlex.quote(log_b)}
for a in "$@"; do
    [ "$a" = "python3-pip" ] && exit 100
done
exit 0
""",
    )
    _write_exec(
        os.path.join(fake_bin, "dpkg"),
        """#!/bin/bash
if [ "$1" = "-s" ] && [ "$2" = "certbot" ]; then
    echo "Status: install ok installed"
    exit 0
fi
exit 1
""",
    )
    script_b = """
source lib/common.sh
source lib/i18n.sh
load_language en
GOVLESS_APT_UPDATED=1
CRITICAL_DEPS=(bash)
enable_bbr() { :; }
ensure_cron_installed() { return 0; }
install_dependencies nginx certbot python3-certbot-nginx python3-venv python3-pip
"""
    subprocess.run(["bash", "-euo", "pipefail", "-c", script_b], env=env, capture_output=True, text=True, check=True)
    blines = [ln for ln in open(log_b, encoding="utf-8").read().splitlines() if " install " in f" {ln} "]
    # First batched call includes nginx, python3-certbot-nginx, python3-venv, python3-pip (certbot skipped as installed)
    assert "nginx" in blines[0] and "python3-certbot-nginx" in blines[0] and "python3-venv" in blines[0] and "python3-pip" in blines[0], blines
    assert " certbot " not in f" {blines[0]} ", f"already-installed certbot should be skipped: {blines[0]}"
    # Because python3-pip failed, required-only retry ran nginx + python3-certbot-nginx and succeeded; python3-pip stayed non-fatal!
    assert any("nginx python3-certbot-nginx" in ln for ln in blines), f"missing required-only fallback batch: {blines}"

    # Verify install_phase_a.sh checks installed packages before calling apt-get update/install
    assert "_phasea_pkg_installed python3-aiohttp" in phasea_src
    assert "_phasea_pkg_installed python3-venv python3-pip" in phasea_src
    assert 'GOVLESS_APT_UPDATED:-0' in phasea_src

# 5. (e) govless.sh uses `read -r domain` (no `read -e`) + install.sh skips apt-get when curl & tar exist (git-free B1-04)
assert "read -e" not in govless_src, "govless.sh must not use read -e (GNU Readline wrap bug)"
assert 'read -r domain || domain=""' in govless_src
assert "install_dependencies nginx certbot python3-certbot-nginx python3-venv python3-pip" in govless_src
assert "install_dependencies python3-venv python3-pip" in govless_src
assert "if ! command -v curl >/dev/null 2>&1 || ! command -v tar >/dev/null 2>&1; then" in install_src
# Verify entry-point timer pause hooks exist in all 5 flows + bootstrap/install
for fname, fsrc in [
    ("govless.sh (install_lite)", _extract_fn(govless_src, "install_lite")),
    ("govless.sh (install_pro)", _extract_fn(govless_src, "install_pro")),
    ("lib/mode_switch.sh (switch_mode)", _extract_fn(modesw_src, "switch_mode")),
    ("lib/xui.sh (repair_user_facing)", _extract_fn(xui_src, "repair_user_facing")),
    ("lib/keyinstall.sh (ki_install)", _extract_fn(ki_src, "ki_install")),
]:
    assert "_gv_pause_apt_background" in fsrc, f"Missing _gv_pause_apt_background in {fname}"
for fname, fsrc in [("bootstrap.sh", bootstrap_src), ("install.sh", install_src)]:
    assert "_GV_PAUSED_APT_TIMERS" in fsrc and "unset _GV_APT_PAUSE_OWNER_PID" in fsrc, f"Missing timer pause handoff in {fname}"

# Dynamic test: install.sh skips apt-get completely when curl and tar are present (even with NO git!)
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    apt_called = os.path.join(td, "apt_called")
    _write_exec(os.path.join(fake_bin, "apt-get"), f"#!/bin/bash\n: > {shlex.quote(apt_called)}\nexit 99\n")
    _write_exec(os.path.join(fake_bin, "curl"), "#!/bin/bash\nexit 1\n")
    _write_exec(os.path.join(fake_bin, "tar"), "#!/bin/bash\nexit 0\n")
    _write_exec(os.path.join(fake_bin, "timeout"), '#!/bin/bash\nshift\nexec "$@"\n')
    inst_copy = os.path.join(td, "install_test.sh")
    patched = install_src.replace('if [ "$EUID" -ne 0 ]; then', 'if false; then', 1)
    open(inst_copy, "w", encoding="utf-8").write(patched)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    env["GOVLESS_INSTALL_DIR"] = os.path.join(td, "dst")
    env["GOVLESS_NO_PAUSE_APT"] = "1"
    # curl download will fail (mock curl exits 1) AFTER the deps step; apt-get MUST NOT have been called!
    subprocess.run(["bash", inst_copy], env=env, capture_output=True, text=True)
    assert not os.path.exists(apt_called), "install.sh invoked apt-get even though curl & tar exist!"

    # Now remove curl from a hermetic PATH without system curl -> apt-get MUST be invoked
    os.remove(os.path.join(fake_bin, "curl"))
    for tool in ("tr", "rm", "mkdir", "basename", "dirname", "chmod", "cat", "grep", "sed", "head", "mktemp", "id", "awk"):
        for pdir in ("/usr/bin", "/bin"):
            src_tool = os.path.join(pdir, tool)
            if os.path.exists(src_tool) and not os.path.exists(os.path.join(fake_bin, tool)):
                os.symlink(src_tool, os.path.join(fake_bin, tool))
                break
    env2 = os.environ.copy()
    env2["PATH"] = fake_bin
    env2["GOVLESS_INSTALL_DIR"] = os.path.join(td, "dst2")
    env2["GOVLESS_NO_PAUSE_APT"] = "1"
    env2["GOVLESS_NO_STOP_UNATTENDED"] = "1"
    bash_bin = shutil.which("bash") or "/bin/bash"
    subprocess.run([bash_bin, inst_copy], env=env2, capture_output=True, text=True)
    assert os.path.exists(apt_called), "install.sh did NOT invoke apt-get when curl was missing!"

# 6. (f) + S-2 + N-1: _gv_pause_apt_background / _gv_resume_apt_background timer stop/restore lifecycle
if not IS_ROOT:
    with tempfile.TemporaryDirectory() as td:
        fake_bin = os.path.join(td, "bin")
        fake_sysd = os.path.join(td, "systemd")
        os.makedirs(fake_bin)
        os.makedirs(fake_sysd)
        sc_log = os.path.join(td, "systemctl.log")
        active_f = os.path.join(td, "active_units")
        open(active_f, "w", encoding="utf-8").write("apt-daily.timer\napt-daily-upgrade.timer\n")
        dpkg_flag = os.path.join(td, "dpkg_running")

        _write_exec(
            os.path.join(fake_bin, "systemctl"),
            f"""#!/bin/bash
printf '%s\\n' "$*" >> {shlex.quote(sc_log)}
if [ "$1" = "is-active" ]; then
    unit="${{@: -1}}"
    grep -qxF "$unit" {shlex.quote(active_f)}
    exit $?
fi
if [ "$1" = "stop" ]; then
    unit="${{@: -1}}"
    grep -vxF "$unit" {shlex.quote(active_f)} > {shlex.quote(active_f)}.tmp || true
    mv {shlex.quote(active_f)}.tmp {shlex.quote(active_f)}
    exit 0
fi
if [ "$1" = "start" ]; then
    unit="${{@: -1}}"
    grep -qxF "$unit" {shlex.quote(active_f)} || printf '%s\\n' "$unit" >> {shlex.quote(active_f)}
    exit 0
fi
exit 0
""",
        )
        _write_exec(
            os.path.join(fake_bin, "pgrep"),
            f"""#!/bin/bash
[ -f {shlex.quote(dpkg_flag)} ] && exit 0
exit 1
""",
        )
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env['PATH']}"
        env["GOVLESS_SYSTEMD_RUN_DIR"] = fake_sysd
        env["GOVLESS_APT_PAUSE_TEST"] = "1"

        # Case 1: dpkg NOT running -> stops both timers + stops apt-daily.service/packagekit.service;
        #         subshell + child bash do NOT resume; owner cleanup_temp_files resumes BOTH and clears var.
        script_c1 = """
source lib/common.sh
_gv_pause_apt_background
printf 'PAUSED=%s\\n' "${_GV_PAUSED_APT_TIMERS:-}"
printf 'OWNER_MATCH=%s\\n' "$( [ "${_GV_APT_PAUSE_OWNER_PID:-}" = "$$" ] && echo yes || echo no )"
# Verify _GV_APT_PAUSE_OWNER_PID is NOT exported
printf 'OWNER_EXPORTED=%s\\n' "$(env | grep -q '^_GV_APT_PAUSE_OWNER_PID=' && echo yes || echo no)"
# Subshell must NOT resume parent timers
( _gv_resume_apt_background )
# Child bash process must NOT resume parent timers
bash -c 'source lib/common.sh; _gv_resume_apt_background'
printf 'STILL_PAUSED=%s\\n' "${_GV_PAUSED_APT_TIMERS:-}"
# N-1: inject glob metacharacters & bogus unit name -> zero globbing, allowlist rejects them
_GV_PAUSED_APT_TIMERS="${_GV_PAUSED_APT_TIMERS} * /* evil.service"
cleanup_temp_files
printf 'AFTER_RESUME=%s\\n' "${_GV_PAUSED_APT_TIMERS:-}"
# Second cleanup_temp_files must be a no-op
cleanup_temp_files
"""
        r_c1 = subprocess.run(["bash", "-euo", "pipefail", "-c", script_c1], env=env, capture_output=True, text=True, check=True)
        kv1 = dict(ln.split("=", 1) for ln in r_c1.stdout.splitlines() if "=" in ln)
        assert kv1["PAUSED"] == "apt-daily.timer apt-daily-upgrade.timer", kv1
        assert kv1["OWNER_MATCH"] == "yes", kv1
        assert kv1["OWNER_EXPORTED"] == "no", kv1
        assert kv1["STILL_PAUSED"] == "apt-daily.timer apt-daily-upgrade.timer", kv1
        assert kv1["AFTER_RESUME"] == "", kv1
        sc_lines = open(sc_log, encoding="utf-8").read().splitlines()
        assert "stop apt-daily.timer" in sc_lines
        assert "stop apt-daily-upgrade.timer" in sc_lines
        assert "stop --no-block apt-daily.service" in sc_lines
        assert "stop --no-block packagekit.service" in sc_lines
        assert sc_lines.count("start --no-block apt-daily.timer") == 1, sc_lines
        assert sc_lines.count("start --no-block apt-daily-upgrade.timer") == 1, sc_lines
        assert not any("evil.service" in ln or "govless.sh" in ln for ln in sc_lines), f"allowlist/glob bypassed: {sc_lines}"

        # Case 2: dpkg IS running -> pauses timers ONLY, does NOT stop apt-daily.service or packagekit.service
        open(sc_log, "w").close()
        open(active_f, "w", encoding="utf-8").write("apt-daily.timer\n")
        open(dpkg_flag, "w").close()
        subprocess.run(
            ["bash", "-euo", "pipefail", "-c", "source lib/common.sh; _gv_pause_apt_background; cleanup_temp_files"],
            env=env, capture_output=True, text=True, check=True,
        )
        sc_lines2 = open(sc_log, encoding="utf-8").read().splitlines()
        assert "stop apt-daily.timer" in sc_lines2
        assert "start --no-block apt-daily.timer" in sc_lines2
        assert not any("apt-daily.service" in ln or "packagekit.service" in ln for ln in sc_lines2), \
            f"must NOT stop services while dpkg is running: {sc_lines2}"
        os.remove(dpkg_flag)

        # Case 3 (S-2a): subshell $(_gv_pause_apt_background) MUST NOT stop timers (prevents permanent timer leak)
        open(sc_log, "w").close()
        open(active_f, "w", encoding="utf-8").write("apt-daily.timer\napt-daily-upgrade.timer\n")
        subprocess.run(
            ["bash", "-euo", "pipefail", "-c",
             "source lib/common.sh; trap cleanup_temp_files EXIT; _x=$(_gv_pause_apt_background)"],
            env=env, capture_output=True, text=True, check=True,
        )
        active_after = set(open(active_f, encoding="utf-8").read().splitlines())
        assert {"apt-daily.timer", "apt-daily-upgrade.timer"} <= active_after, \
            f"S-2: subshell leaked stopped timers: active={active_after}, log={open(sc_log).read()!r}"

        # Case 4 (S-2b): _gv_cleanup_ephemeral_runtime_dir EXIT trap resumes paused timers
        open(sc_log, "w").close()
        open(active_f, "w", encoding="utf-8").write("")
        subprocess.run(
            ["bash", "-euo", "pipefail", "-c",
             'source lib/common.sh; _GV_PAUSED_APT_TIMERS="apt-daily.timer"; _GV_APT_PAUSE_OWNER_PID="$$"; '
             'trap _gv_cleanup_ephemeral_runtime_dir EXIT'],
            env=env, capture_output=True, text=True, check=True,
        )
        sc_lines4 = open(sc_log, encoding="utf-8").read().splitlines()
        assert "start --no-block apt-daily.timer" in sc_lines4, f"S-2: ephemeral trap did not resume timer: {sc_lines4}"
else:
    print("[SKIP] non-root systemd pause/resume lifecycle tests (running as root)", file=sys.stderr)

# 7. B-1: dpkg --configure -a conffile-hang + lock-race guard
for label, src, lock_guard in (
    ("lib/common.sh", common_src, "! _apt_any_locked"),
    ("install_phase_a.sh", phasea_src, "! _apt_lock_held"),
):
    assert lock_guard in src, f"B-1: {label} missing {lock_guard} guard before dpkg --audit"
    assert "UCF_FORCE_CONFFOLD=1" in src, f"B-1: {label} missing UCF_FORCE_CONFFOLD=1"
    assert "dpkg --force-confdef --force-confold --configure -a </dev/null" in src, f"B-1: {label} missing non-interactive dpkg flags/stdin redirect"

with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    dpkg_log = os.path.join(td, "dpkg.log")
    _write_exec(
        os.path.join(fake_bin, "dpkg"),
        f"""#!/bin/bash
if [ "$1" = "--audit" ]; then
    echo "broken-pkg"
    exit 0
fi
tty_in="tty"
[ ! -t 0 ] && tty_in="notty"
printf 'STDIN=%s|DEBIAN_FRONTEND=%s|UCF_FORCE_CONFFOLD=%s|ARGS=%s\\n' "$tty_in" "${{DEBIAN_FRONTEND:-}}" "${{UCF_FORCE_CONFFOLD:-}}" "$*" >> {shlex.quote(dpkg_log)}
exit 0
""",
    )
    fn_wait_c = _extract_fn(common_src, "apt_lock_wait").replace('[ "${EUID:-$(id -u)}" -eq 0 ]', "true")
    # Run under a real PTY stdin to verify </dev/null detaches dpkg from the terminal!
    master_fd, slave_fd = pty.openpty()
    try:
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env['PATH']}"
        script_b1 = f"""
source lib/common.sh
source lib/i18n.sh
load_language en
_c=0
_apt_any_locked() {{ _c=$((_c + 1)); [ "$_c" -eq 1 ]; }}
_gv_request_unattended_upgrade_stop() {{ :; }}
sleep() {{ :; }}
{fn_wait_c}
apt_lock_wait 60
"""
        subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script_b1],
            env=env, stdin=slave_fd, capture_output=True, text=True, check=True,
        )
    finally:
        os.close(master_fd)
        os.close(slave_fd)
    dlog = open(dpkg_log, encoding="utf-8").read().strip()
    assert "STDIN=notty|" in dlog, f"B-1: dpkg received a TTY stdin: {dlog!r}"
    assert "DEBIAN_FRONTEND=noninteractive|" in dlog, dlog
    assert "UCF_FORCE_CONFFOLD=1|" in dlog, dlog
    assert "ARGS=--force-confdef --force-confold --configure -a" in dlog, dlog
    # Lock re-acquisition race: _apt_any_locked returns 0 on call 1 (wait), 1 on call 2 (exit loop), 0 on call 3 (race!) -> dpkg skipped
    open(dpkg_log, "w").close()
    script_b1_race = f"""
source lib/common.sh
source lib/i18n.sh
load_language en
_c=0
_apt_any_locked() {{ _c=$((_c + 1)); [ "$_c" -ne 2 ]; }}
_gv_request_unattended_upgrade_stop() {{ :; }}
sleep() {{ :; }}
{fn_wait_c}
apt_lock_wait 60
"""
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script_b1_race],
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
        capture_output=True, text=True, check=True,
    )
    assert open(dpkg_log, encoding="utf-8").read().strip() == "", "B-1: dpkg --configure -a ran despite re-acquired apt lock!"

# 8. S-2 static check: parent shell pauses timers before subshell template downloads
for fn_name in ("site_template_apply", "site_template_apply_custom", "site_template_apply_random", "site_change_from_catalog", "site_change_custom_git"):
    assert "_gv_pause_apt_background" in _extract_fn(tpl_src, fn_name), f"S-2: missing parent pause in {fn_name}"

# 9. S-3: install_phase_a.sh _phasea_apt_install runs apt-get update before/on retry for versioned pythonX.Y-venv
assert phasea_src.count("_phasea_apt_install ") >= 4, "S-3: _phasea_apt_install must cover all 4 apt-get install sites"
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    log_s3 = os.path.join(td, "s3.log")
    fail_once = os.path.join(td, "fail_once")
    _write_exec(
        os.path.join(fake_bin, "apt-get"),
        f"""#!/bin/bash
printf '%s\\n' "$*" >> {shlex.quote(log_s3)}
for a in "$@"; do
    if [ "$a" = "install" ] && [ -f {shlex.quote(fail_once)} ]; then
        rm -f {shlex.quote(fail_once)}
        exit 100
    fi
done
exit 0
""",
    )
    fn_pai = _extract_fn(phasea_src, "_phasea_apt_install")
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    # Case A: GOVLESS_APT_UPDATED=0 (python3-venv/pip were pre-installed, now requesting python3.13-venv) -> update then install
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         f"_apt_lock_wait() {{ return 0; }}\n{fn_pai}\nGOVLESS_APT_UPDATED=0\n_phasea_apt_install python3.13-venv\n"
         'printf "UPDATED=%s\\n" "${GOVLESS_APT_UPDATED:-0}"'],
        env=env, capture_output=True, text=True, check=True,
    )
    s3_a = open(log_s3, encoding="utf-8").read().splitlines()
    assert len(s3_a) == 2 and " update " in f" {s3_a[0]} " and " install " in f" {s3_a[1]} " and "python3.13-venv" in s3_a[1], s3_a
    # Case B: GOVLESS_APT_UPDATED=1 (stale cache) -> first install fails -> update -> retry install succeeds
    open(log_s3, "w").close()
    open(fail_once, "w").close()
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         f"_apt_lock_wait() {{ return 0; }}\n{fn_pai}\nGOVLESS_APT_UPDATED=1\n_phasea_apt_install python3.13-venv"],
        env=env, capture_output=True, text=True, check=True,
    )
    s3_b = open(log_s3, encoding="utf-8").read().splitlines()
    assert len(s3_b) == 3 and " install " in f" {s3_b[0]} " and " update " in f" {s3_b[1]} " and " install " in f" {s3_b[2]} ", s3_b

# 10. N-1 & N-2: pre-set env reset, no trap - EXIT before exec, offline fallback to pre-v1.5.5 govless.sh
for label, src in (("bootstrap.sh", bootstrap_src), ("install.sh", install_src)):
    assert '_GV_PAUSED_APT_TIMERS=""' in src, f"N-1: {label} must reset _GV_PAUSED_APT_TIMERS at startup"
    assert "trap - EXIT" not in src, f"N-2: {label} must not disarm EXIT trap before exec"
    assert "grep -q '_GV_PAUSED_APT_TIMERS' govless.sh" in src, f"N-2: {label} missing pre-v1.5.5 govless.sh fallback check"
    assert "for _t in $_GV_PAUSED_APT_TIMERS" not in src, f"N-1: unquoted word-split loop in {label}"
assert "for _t in $_GV_PAUSED_APT_TIMERS" not in common_src, "N-1: unquoted word-split loop in lib/common.sh"
assert "for _t in $_GV_PHASEA_PAUSED_TIMERS" not in phasea_src, "N-1: unquoted word-split loop in install_phase_a.sh"

# Test govless.sh startup filter strips globs & non-allowlisted tokens from inherited _GV_PAUSED_APT_TIMERS
filter_block = govless_src.split("trap cleanup_temp_files EXIT\n", 1)[1].split("# ── Install by install key", 1)[0]
r_flt = subprocess.run(
    ["bash", "-euo", "pipefail", "-c",
     f'{filter_block}\nprintf "CLEAN=%s|OWNER=%s\\n" "${{_GV_PAUSED_APT_TIMERS:-}}" "${{_GV_APT_PAUSE_OWNER_PID:-}}"'],
    env={**os.environ, "_GV_PAUSED_APT_TIMERS": "apt-daily.timer * /* evil.service apt-daily.timer"},
    capture_output=True, text=True, check=True,
)
assert r_flt.stdout.strip().startswith("CLEAN=apt-daily.timer|OWNER="), f"N-1 govless.sh filter failed: {r_flt.stdout!r}"

# Test N-1 (pre-set _GV_PAUSED_APT_TIMERS on inactive timer) + N-2 (offline fallback to pre-v1.5.5 govless.sh)
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    fake_sysd = os.path.join(td, "systemd")
    repo_dst = os.path.join(td, "repo_old")
    os.makedirs(fake_bin)
    os.makedirs(fake_sysd)
    os.makedirs(os.path.join(repo_dst, ".git"))
    # Pre-v1.5.5 stub govless.sh (does NOT mention _GV_PAUSED_APT_TIMERS)
    _write_exec(os.path.join(repo_dst, "govless.sh"), "#!/bin/bash\necho OLD_GOVLESS_RAN\nexit 0\n")
    sc_log = os.path.join(td, "sc_boot.log")
    active_f = os.path.join(td, "active_boot")
    _write_exec(
        os.path.join(fake_bin, "systemctl"),
        f"""#!/bin/bash
printf '%s\\n' "$*" >> {shlex.quote(sc_log)}
if [ "$1" = "is-active" ]; then
    grep -qxF "${{@: -1}}" {shlex.quote(active_f)}
    exit $?
fi
exit 0
""",
    )
    _write_exec(os.path.join(fake_bin, "pgrep"), "#!/bin/bash\nexit 1\n")
    _write_exec(os.path.join(fake_bin, "curl"), "#!/bin/bash\nexit 0\n")
    _write_exec(os.path.join(fake_bin, "timeout"), '#!/bin/bash\nshift\nexec "$@"\n')
    _write_exec(
        os.path.join(fake_bin, "git"),
        """#!/bin/bash
case "$*" in
    *"rev-parse --abbrev-ref HEAD"*) echo "main"; exit 0 ;;
    *"config --get remote.origin.url"*) echo "https://github.com/potap1978/go-all.git"; exit 0 ;;
    *"fetch"*|*"clone"*|*"ls-remote"*) exit 1 ;;
    *) exit 0 ;;
esac
""",
    )
    # Test N-2 on bootstrap.sh: apt-daily.timer is active -> paused -> offline fallback to old govless.sh -> resumed BEFORE exec!
    boot_test = os.path.join(td, "boot_test.sh")
    boot_patched = (
        bootstrap_src
        .replace('if [ "$(id -u)" -ne 0 ]; then', 'if false; then', 1)
        .replace('/run/systemd/system', fake_sysd)
    )
    open(boot_test, "w", encoding="utf-8").write(boot_patched)
    open(active_f, "w", encoding="utf-8").write("apt-daily.timer\n")
    env_b = os.environ.copy()
    env_b["PATH"] = f"{fake_bin}:{env_b['PATH']}"
    env_b["GOVLESS_INSTALL_DIR"] = repo_dst
    env_b["GOVLESS_BRANCH"] = "main"
    r_n2 = subprocess.run(["bash", boot_test], env=env_b, capture_output=True, text=True, check=True)
    assert "OLD_GOVLESS_RAN" in r_n2.stdout, r_n2.stdout + r_n2.stderr
    b_lines = open(sc_log, encoding="utf-8").read().splitlines()
    assert "stop apt-daily.timer" in b_lines and "start --no-block apt-daily.timer" in b_lines, \
        f"N-2: bootstrap offline fallback failed to resume timer before exec: {b_lines}"

    # Test N-1 on install.sh: pre-set _GV_PAUSED_APT_TIMERS="apt-daily.timer" when timer is INACTIVE -> MUST NOT start it!
    inst_test = os.path.join(td, "inst_test.sh")
    inst_patched = (
        install_src
        .replace('if [ "$EUID" -ne 0 ]; then', 'if false; then', 1)
        .replace('/run/systemd/system', fake_sysd)
    )
    open(inst_test, "w", encoding="utf-8").write(inst_patched)
    open(sc_log, "w").close()
    open(active_f, "w", encoding="utf-8").write("")  # NO timers active
    env_i = env_b.copy()
    env_i["_GV_PAUSED_APT_TIMERS"] = "apt-daily.timer"
    r_n1 = subprocess.run(["bash", inst_test], env=env_i, capture_output=True, text=True, errors="replace", check=True)
    assert "OLD_GOVLESS_RAN" in r_n1.stdout, r_n1.stdout + r_n1.stderr
    i_lines = open(sc_log, encoding="utf-8").read().splitlines()
    assert not any(ln.startswith("start ") for ln in i_lines), \
        f"N-1: install.sh started an inactive timer from pre-set env var: {i_lines}"

# 11. N-3: _gv_dpkg_installed & _phasea_pkg_installed reject empty stdout even when dpkg exits 0
with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    _write_exec(os.path.join(fake_bin, "dpkg"), "#!/bin/bash\nexit 0\n")
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    r_d1 = subprocess.run(["bash", "-c", "source lib/common.sh; _gv_dpkg_installed foo"], env=env)
    assert r_d1.returncode != 0, "N-3: _gv_dpkg_installed must fail on empty dpkg -s stdout"
    fn_pp = _extract_fn(phasea_src, "_phasea_pkg_installed")
    r_d2 = subprocess.run(["bash", "-c", f"{fn_pp}\n_phasea_pkg_installed foo"], env=env)
    assert r_d2.returncode != 0, "N-3: _phasea_pkg_installed must fail on empty dpkg -s stdout"
    _write_exec(os.path.join(fake_bin, "dpkg"), "#!/bin/bash\necho 'Status: deinstall ok config-files'\nexit 0\n")
    assert subprocess.run(["bash", "-c", "source lib/common.sh; _gv_dpkg_installed foo"], env=env).returncode != 0
    assert subprocess.run(["bash", "-c", f"{fn_pp}\n_phasea_pkg_installed foo"], env=env).returncode != 0
    _write_exec(os.path.join(fake_bin, "dpkg"), "#!/bin/bash\necho 'Status: install ok installed'\nexit 0\n")
    assert subprocess.run(["bash", "-c", "source lib/common.sh; _gv_dpkg_installed foo"], env=env).returncode == 0
    assert subprocess.run(["bash", "-c", f"{fn_pp}\n_phasea_pkg_installed foo"], env=env).returncode == 0

# 12. Security guard: test-only /proc & systemd overrides are never honored as root
assert "GOVLESS_UNATTENDED_PROC_ROOT" not in bootstrap_src and "GOVLESS_UNATTENDED_PROC_ROOT" not in install_src
assert "GOVLESS_SYSTEMD_RUN_DIR" not in bootstrap_src and "GOVLESS_SYSTEMD_RUN_DIR" not in install_src
for label, src in (("lib/common.sh", common_src), ("install_phase_a.sh", phasea_src)):
    fn_u = _extract_fn(src, "_gv_request_unattended_upgrade_stop")
    assert 'if [ "${EUID:-$(id -u)}" -ne 0 ]; then' in fn_u, f"{label}: _gv_request_unattended_upgrade_stop must gate proc override on non-root"
PY
pass "v1.5.5: APT lock mitigation, polite unattended-upgrade SIGTERM, spinner/fuser/apt-cache & Pro UX fixes"

# ── Cascade hardening: active WhiteVPN warning + safari fp default / randomized guard ──
python3 - <<'PY'
import importlib.util
import json
import os
import sqlite3
import stat
import subprocess
import tempfile

def _write_exec(path, body):
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

# 1. i18n parity & exact owner RU text
ru_sh = open("lib/lang/ru.sh", encoding="utf-8").read()
en_sh = open("lib/lang/en.sh", encoding="utf-8").read()
govless_sh = open("govless.sh", encoding="utf-8").read()
xui_sh = open("lib/xui.sh", encoding="utf-8").read()
xui_api_sh = open("lib/xui_api.sh", encoding="utf-8").read()
egress_sh = open("lib/egress.sh", encoding="utf-8").read()
egress_py = open("lib/egress_parse.py", encoding="utf-8").read()

expected_ru_wv = 'I18N[dashboard_whitevpn_warn]="⚠ На сервере активен WhiteVPN (режим белого списка): запрещённые в РФ сайты через этот сервер блокируются (управление: blockme)"'
assert expected_ru_wv in ru_sh, "missing exact RU dashboard_whitevpn_warn"
assert 'I18N[dashboard_whitevpn_warn]="' in en_sh, "missing EN dashboard_whitevpn_warn"
assert 'I18N[dashboard_fp_unsafe_warn]="' in ru_sh and 'I18N[dashboard_fp_unsafe_warn]="' in en_sh, "missing dashboard_fp_unsafe_warn"
assert "CurvePreferences" in ru_sh and "CurvePreferences" in en_sh, "missing CurvePreferences note in lang files"

# Wiring checks (status dashboard, post-install summary, repair health check)
assert "_whitevpn_active" in govless_sh and "_xui_unsafe_fp" in govless_sh
assert govless_sh.count("_whitevpn_active") >= 2, "expected _whitevpn_active in show_dashboard and post_install_flow"
assert govless_sh.count("_xui_unsafe_fp") >= 2, "expected _xui_unsafe_fp in show_dashboard and post_install_flow"
assert "_whitevpn_active" in xui_sh.split("repair_user_facing()", 1)[1], "missing _whitevpn_active in repair_user_facing"
assert "_xui_unsafe_fp" in xui_sh.split("repair_user_facing()", 1)[1], "missing _xui_unsafe_fp in repair_user_facing"

# Ensure no legacy "chrome" fallback remains in egress_parse.py / egress.sh
assert '"chrome"' not in egress_py and "'chrome'" not in egress_py, "legacy chrome default in lib/egress_parse.py"
assert '_q1(qs,"fp","chrome")' not in egress_sh and 'or "chrome"' not in egress_sh, "legacy chrome default in lib/egress.sh"
assert '_q1(qs,"fp","safari")' in egress_py and '_q1(qs,"fp","safari")' in egress_sh

# 2. _whitevpn_active() unit tests (active vs inactive, never invokes blockme)
def run_wv(root, fake_bin):
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:/usr/bin:/bin"
    env["GOVLESS_WHITEVPN_ROOT"] = root
    r = subprocess.run(
        ["bash", "-c", "source lib/common.sh; source lib/xui.sh; _whitevpn_active && echo ACTIVE || echo INACTIVE"],
        env=env, capture_output=True, text=True, check=True,
    )
    return r.stdout.strip()

with tempfile.TemporaryDirectory() as td:
    fake_bin = os.path.join(td, "bin")
    wv_root = os.path.join(td, "root")
    os.makedirs(fake_bin)
    os.makedirs(os.path.join(wv_root, "etc", "unbound", "unbound.conf.d"))
    os.makedirs(os.path.join(wv_root, "opt", "block-traffic"))
    os.makedirs(os.path.join(wv_root, "usr", "local", "bin"))
    blockme_log = os.path.join(td, "blockme.called")
    _write_exec(os.path.join(wv_root, "usr", "local", "bin", "blockme"), f"#!/bin/bash\ntouch {blockme_log!r}\nexit 0\n")
    _write_exec(os.path.join(fake_bin, "blockme"), f"#!/bin/bash\ntouch {blockme_log!r}\nexit 0\n")

    def reset_mocks():
        for name in ("iptables", "ip6tables", "iptables-legacy", "ip6tables-legacy", "nft", "ipset", "systemctl"):
            p = os.path.join(fake_bin, name)
            if os.path.exists(p):
                os.unlink(p)
        _write_exec(os.path.join(fake_bin, "iptables"), "#!/bin/bash\necho '-P OUTPUT ACCEPT'\nexit 0\n")
        _write_exec(os.path.join(fake_bin, "ip6tables"), "#!/bin/bash\necho '-P OUTPUT ACCEPT'\nexit 0\n")
        _write_exec(os.path.join(fake_bin, "iptables-legacy"), "#!/bin/bash\necho '-P OUTPUT ACCEPT'\nexit 0\n")
        _write_exec(os.path.join(fake_bin, "ip6tables-legacy"), "#!/bin/bash\necho '-P OUTPUT ACCEPT'\nexit 0\n")
        _write_exec(os.path.join(fake_bin, "nft"), "#!/bin/bash\necho 'table inet filter {}'\nexit 0\n")
        _write_exec(os.path.join(fake_bin, "ipset"), "#!/bin/bash\nexit 1\n")
        _write_exec(os.path.join(fake_bin, "systemctl"), "#!/bin/bash\nexit 1\n")

    # (a) Installed artifacts only, nothing active -> INACTIVE
    reset_mocks()
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (b) Unreferenced ipset blocked_ips (even with entries) -> INACTIVE
    reset_mocks()
    _write_exec(os.path.join(fake_bin, "ipset"), "#!/bin/bash\necho 'Name: blocked_ips'\necho 'References: 0'\necho 'Number of entries: 120'\n")
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (c) Unbound stopped with blocked-domains.conf included -> INACTIVE
    reset_mocks()
    open(os.path.join(wv_root, "etc", "unbound", "blocked-domains.conf"), "w").write('local-zone: "instagram.com." always_nxdomain\n')
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('include: "/etc/unbound/blocked-domains.conf"\n')
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (d) Unbound active, but blocked-domains.conf NOT included (only conf.d wildcard) -> INACTIVE
    _write_exec(os.path.join(fake_bin, "systemctl"), "#!/bin/bash\nexit 0\n")
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('include-toplevel: "/etc/unbound/unbound.conf.d/*.conf"\n')
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (d2) S-2: unbound.conf.d/whitevpn.conf NOT included by unbound.conf -> INACTIVE
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('server:\n  interface: 127.0.0.1\n')
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf.d", "whitevpn.conf"), "w").write('include: "/etc/unbound/blocked-domains.conf"\n')
    assert run_wv(wv_root, fake_bin) == "INACTIVE"
    # (d3) Explicit include of unbound.conf.d/whitevpn.conf in unbound.conf -> ACTIVE
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('include: "/etc/unbound/unbound.conf.d/whitevpn.conf"\n')
    assert run_wv(wv_root, fake_bin) == "ACTIVE"
    os.unlink(os.path.join(wv_root, "etc", "unbound", "unbound.conf.d", "whitevpn.conf"))

    # (d4) Nit-3: disabled subdir blocked-domains.conf -> INACTIVE
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('include: "/etc/unbound/disabled/blocked-domains.conf"\n')
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (e) Unbound active, commented include -> INACTIVE
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('# include: "/etc/unbound/blocked-domains.conf"\n')
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (f) Unbound active, comments-only or directive-less (S-2) blocked-domains.conf even if included -> INACTIVE
    open(os.path.join(wv_root, "etc", "unbound", "blocked-domains.conf"), "w").write('# disabled\n  \n')
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('include: "/etc/unbound/blocked-domains.conf"\n')
    assert run_wv(wv_root, fake_bin) == "INACTIVE"
    open(os.path.join(wv_root, "etc", "unbound", "blocked-domains.conf"), "w").write('server:\n')
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (g) Unbound active + non-comment blocked-domains.conf + included in unbound.conf -> ACTIVE
    open(os.path.join(wv_root, "etc", "unbound", "blocked-domains.conf"), "w").write('local-zone: "instagram.com." always_nxdomain\n')
    assert run_wv(wv_root, fake_bin) == "ACTIVE"

    # (h) Included via unbound.conf.d/whitevpn.conf when wildcard included -> ACTIVE
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf"), "w").write('include-toplevel: "/etc/unbound/unbound.conf.d/*.conf"\n')
    open(os.path.join(wv_root, "etc", "unbound", "unbound.conf.d", "whitevpn.conf"), "w").write('include: "/etc/unbound/blocked-domains.conf"\n')
    assert run_wv(wv_root, fake_bin) == "ACTIVE"
    os.unlink(os.path.join(wv_root, "etc", "unbound", "unbound.conf.d", "whitevpn.conf"))

    # (i) iptables OUTPUT -j WHITEVPN_BLOCK / suffixed comment (N-4) / unrelated chain name -> ACTIVE / INACTIVE
    reset_mocks()
    _write_exec(os.path.join(fake_bin, "iptables"), "#!/bin/bash\necho '-P OUTPUT ACCEPT'\necho '-A OUTPUT -j WHITEVPN_BLOCK'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"
    _write_exec(os.path.join(fake_bin, "iptables"), "#!/bin/bash\necho '-A OUTPUT -m comment --comment \"WHITEVPN_BLOCK: drop\" -j DROP'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"
    _write_exec(os.path.join(fake_bin, "iptables"), "#!/bin/bash\necho '-A OUTPUT -j WHITEVPN_BLOCK_OTHER'\n")
    assert run_wv(wv_root, fake_bin) == "INACTIVE"

    # (j) ip6tables / iptables-legacy / ip6tables-legacy (N-3, N-4) -> ACTIVE
    reset_mocks()
    _write_exec(os.path.join(fake_bin, "ip6tables"), "#!/bin/bash\necho '-A OUTPUT -m set --match-set blocked_ips dst -j DROP'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"
    reset_mocks()
    _write_exec(os.path.join(fake_bin, "iptables-legacy"), "#!/bin/bash\necho '-A OUTPUT -j WHITEVPN_BLOCK'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"
    reset_mocks()
    _write_exec(os.path.join(fake_bin, "ip6tables-legacy"), "#!/bin/bash\necho '-A OUTPUT -j WHITEVPN_BLOCK'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"

    # (k) N-1: nft unreferenced set or unhooked chain -> INACTIVE; output-hooked @blocked_ips or jump WHITEVPN_BLOCK -> ACTIVE
    reset_mocks()
    _write_exec(os.path.join(fake_bin, "nft"), "#!/bin/bash\necho 'table inet wv { set blocked_ips { type ipv4_addr; } }'\n")
    assert run_wv(wv_root, fake_bin) == "INACTIVE"
    _write_exec(os.path.join(fake_bin, "nft"), "#!/bin/bash\necho 'table inet filter { set blocked_ips { type ipv4_addr; } chain WHITEVPN_BLOCK { ip daddr @blocked_ips drop; } }'\n")
    assert run_wv(wv_root, fake_bin) == "INACTIVE"
    _write_exec(os.path.join(fake_bin, "nft"), "#!/bin/bash\necho 'table inet wv { chain out { type filter hook output priority 0; ip daddr @blocked_ips drop; } }'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"
    _write_exec(os.path.join(fake_bin, "nft"), "#!/bin/bash\necho 'table inet wv { chain out { type filter hook output priority 0; jump WHITEVPN_BLOCK; } }'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"

    # (l) ipset blocked_ips with References: 1 -> ACTIVE
    reset_mocks()
    _write_exec(os.path.join(fake_bin, "ipset"), "#!/bin/bash\necho 'Name: blocked_ips'\necho 'References: 1'\necho 'Number of entries: 10'\n")
    assert run_wv(wv_root, fake_bin) == "ACTIVE"

    # Must NEVER execute blockme
    assert not os.path.exists(blockme_log), "SECURITY: _whitevpn_active executed blockme!"

# 3. _xui_unsafe_fp(), select_fingerprint, apply_fingerprint_to_inbounds, keyinstall.py, xui_client.py, regenerate_links_from_db
def make_db(path, rows):
    if os.path.exists(path):
        os.unlink(path)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE inbounds (id INTEGER PRIMARY KEY, enable INTEGER, protocol TEXT, port INTEGER, remark TEXT, settings TEXT, stream_settings TEXT)")
    for r in rows:
        con.execute("INSERT INTO inbounds VALUES (?,?,?,?,?,?,?)", r)
    con.commit()
    con.close()

def run_unsafe_fp(db_path, cfg_path):
    r = subprocess.run(
        ["bash", "-c", "source lib/common.sh; source lib/xui.sh; XUI_DB=$1; GOVLESS_CONFIG=$2; out=$(_xui_unsafe_fp) && echo HIT:$out || echo SAFE", "_", db_path, cfg_path],
        capture_output=True, text=True, check=True,
    )
    return r.stdout.strip()

with tempfile.TemporaryDirectory() as td:
    db_p = os.path.join(td, "x-ui.db")
    cfg_p = os.path.join(td, "config.json")
    open(cfg_p, "w").write(json.dumps({"fingerprint": "safari"}))

    # Safe safari inbound
    make_db(db_p, [(1, 1, "vless", 443, "govless-lite", "{}", json.dumps({"security": "reality", "realitySettings": {"settings": {"fingerprint": "safari"}}}))])
    assert run_unsafe_fp(db_p, cfg_p) == "SAFE"

    # Stale randomized config.json does NOT false-positive when enabled inbound uses safari
    open(cfg_p, "w").write(json.dumps({"fingerprint": "randomized"}))
    assert run_unsafe_fp(db_p, cfg_p) == "SAFE"

    # Empty inbound fp falls back to config.json randomized -> HIT:randomized
    make_db(db_p, [(1, 1, "vless", 443, "govless-lite", "{}", json.dumps({"security": "reality", "realitySettings": {"settings": {"fingerprint": " "}}}))])
    assert run_unsafe_fp(db_p, cfg_p) == "HIT:randomized"

    # Disabled randomized inbound is ignored; missing DB falls back to config.json
    open(cfg_p, "w").write(json.dumps({"fingerprint": "safari"}))
    make_db(db_p, [(1, 0, "vless", 443, "govless-lite", "{}", json.dumps({"security": "reality", "realitySettings": {"settings": {"fingerprint": "randomized"}}}))])
    assert run_unsafe_fp(db_p, cfg_p) == "SAFE"
    open(cfg_p, "w").write(json.dumps({"fingerprint": "random"}))
    assert run_unsafe_fp(os.path.join(td, "no.db"), cfg_p) == "HIT:random"

    # S-1: non-dict JSON / corrupt rows must not abort scan or suppress fallback
    open(cfg_p, "w").write(json.dumps({"fingerprint": "safari"}))
    make_db(db_p, [
        (1, 1, "vless", 443, "bad-null", "{}", "null"),
        (2, 1, "vless", 8443, "good-rndz", "{}", json.dumps({"security": "reality", "realitySettings": {"settings": {"fingerprint": "randomized"}}})),
    ])
    assert run_unsafe_fp(db_p, cfg_p) == "HIT:randomized"
    make_db(db_p, [
        (1, 1, "vless", 443, "bad-rset", "{}", json.dumps({"security": "reality", "realitySettings": {"settings": "bad"}})),
        (2, 1, "vless", 8443, "good-rnd", "{}", json.dumps({"security": "tls", "tlsSettings": {"settings": {"fingerprint": "random"}}})),
    ])
    assert run_unsafe_fp(db_p, cfg_p) == "HIT:random"
    open(cfg_p, "w").write(json.dumps({"fingerprint": "randomized"}))
    make_db(db_p, [(1, 1, "vless", 443, "corrupt", "{}", "{not json")])
    assert run_unsafe_fp(db_p, cfg_p) == "HIT:randomized"
    open(cfg_p, "w").write("null")
    assert run_unsafe_fp(os.path.join(td, "no.db"), cfg_p) == "SAFE"

    # N-5: read-only 0444 DB with '#' and '%' in filename works via mode=ro URI
    ro_db = os.path.join(td, "x#1%2.db")
    open(cfg_p, "w").write(json.dumps({"fingerprint": "safari"}))
    make_db(ro_db, [(1, 1, "vless", 443, "ro-inb", "{}", json.dumps({"security": "reality", "realitySettings": {"settings": {"fingerprint": "randomized"}}}))])
    os.chmod(ro_db, 0o444)
    assert run_unsafe_fp(ro_db, cfg_p) == "HIT:randomized"
    os.chmod(ro_db, 0o644)

    # Both random and randomized across enabled Reality + TLS inbounds
    open(cfg_p, "w").write(json.dumps({"fingerprint": "safari"}))
    make_db(db_p, [
        (1, 1, "vless", 443, "govless-lite", "{}", json.dumps({"security": "reality", "realitySettings": {"settings": {"fingerprint": "randomized"}}})),
        (2, 1, "vless", 8443, "govless-pro", "{}", json.dumps({"security": "tls", "tlsSettings": {"settings": {"fingerprint": "random"}}})),
    ])
    assert run_unsafe_fp(db_p, cfg_p) == "HIT:random,randomized"

    # select_fingerprint with GOVLESS_FP=randomized warns with safari + CurvePreferences
    r_sel = subprocess.run(
        ["bash", "-c", "source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; GOVLESS_FP=randomized select_fingerprint; echo FP=$XUI_FP"],
        capture_output=True, text=True, check=True,
    )
    assert "FP=randomized" in r_sel.stdout and "CurvePreferences" in r_sel.stderr and "safari" in r_sel.stderr, r_sel.stdout + r_sel.stderr

    # regenerate_links_from_db defaults blank/whitespace fp to safari and warns on randomized
    make_db(db_p, [
        (1, 1, "vless", 443, "govless-lite", json.dumps({"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "blank_fp"}]}),
         json.dumps({"network": "tcp", "security": "reality", "realitySettings": {"serverNames": ["example.com"], "shortIds": ["ab12"], "settings": {"publicKey": "pbk1", "fingerprint": "  "}}})),
        (2, 1, "vless", 8443, "govless-pro", json.dumps({"clients": [{"id": "22222222-2222-4222-8222-222222222222", "email": "rndz_fp"}]}),
         json.dumps({"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com", "settings": {"fingerprint": "randomized"}}})),
    ])
    open(cfg_p, "w").write(json.dumps({"mode": "lite", "server_ip": "198.51.100.1", "fingerprint": "  "}))
    out_l = os.path.join(td, "links.json")
    out_u = os.path.join(td, "users.json")
    out_s = os.path.join(td, "subs.json")
    r_reg = subprocess.run(
        ["bash", "-c", f"export GOVLESS_RUNTIME_DIR={td!r}; source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; source lib/xui_api.sh; XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; regenerate_links_from_db {out_l!r} {out_u!r} {out_s!r}"],
        capture_output=True, text=True, check=True,
    )
    links = json.load(open(out_l))
    assert "fp=safari" in links["blank_fp"] and "fp=chrome" not in links["blank_fp"], links["blank_fp"]
    assert "CurvePreferences" in r_reg.stderr and "safari" in r_reg.stderr, r_reg.stderr

    # lib/keyinstall.py _vless_exit defaults blank/whitespace fp to safari (never chrome)
    ki_spec = importlib.util.spec_from_file_location("ki_fp", "lib/keyinstall.py")
    ki_mod = importlib.util.module_from_spec(ki_spec)
    ki_spec.loader.exec_module(ki_mod)
    ex_r = ki_mod._vless_exit("u1", 4, "198.51.100.1", "11111111-1111-4111-8111-111111111111",
                              {"network": "tcp", "security": "reality", "realitySettings": {"serverNames": ["example.com"], "shortIds": ["ab"], "settings": {"publicKey": "pb", "fingerprint": " "}}},
                              {"fingerprint": "  "}, "", "")
    ex_t = ki_mod._vless_exit("u2", 4, "vpn.example.com", "11111111-1111-4111-8111-111111111111",
                              {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com", "settings": {"fingerprint": " "}}},
                              {"fingerprint": ""}, " ", "vpn.example.com")
    assert "fp=safari" in ex_r["key"] and "fp=chrome" not in ex_r["key"], ex_r["key"]
    assert "fp=safari" in ex_t["key"] and "fp=chrome" not in ex_t["key"], ex_t["key"]

    # apply_fingerprint_to_inbounds randomized emits warning recommending safari AND persists db + config (Nit-2)
    r_app = subprocess.run(
        ["bash", "-c", f"source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh; XUI_DB={db_p!r}; GOVLESS_CONFIG={cfg_p!r}; systemctl() {{ return 0; }}; apply_fingerprint_to_inbounds randomized"],
        capture_output=True, text=True, check=True,
    )
    assert "CurvePreferences" in r_app.stderr and "safari" in r_app.stderr, r_app.stderr
    assert json.load(open(cfg_p)).get("fingerprint") == "randomized"
    _con = sqlite3.connect(db_p)
    _ss_rows = [json.loads(r[0]) for r in _con.execute("SELECT stream_settings FROM inbounds").fetchall()]
    _con.close()
    assert all((s.get("realitySettings") or s.get("tlsSettings") or {}).get("settings", {}).get("fingerprint") == "randomized" for s in _ss_rows), _ss_rows

    # Nit-2 / Nit-4: runtime rendering check for show_dashboard & post_install_flow (single ⚠ glyph, clean spacing)
    r_dash = subprocess.run(
        ["bash", "-c", f"""
            source lib/common.sh; source lib/i18n.sh; load_language ru; source lib/xui.sh
            clear() {{ :; }}; print_banner() {{ :; }}; xui_status() {{ echo running; }}; nginx_status() {{ echo running; }}
            xui_saved_version() {{ echo v3.12.0; }}; get_active_pro_tls_mode() {{ echo 1.2-1.3; }}
            _xui_uses_postgres() {{ return 1; }}; _whitevpn_active() {{ return 0; }}; _xui_unsafe_fp() {{ echo randomized; return 0; }}
            config_get() {{ echo lite; }}; XUI_DB={os.path.join(td, 'no.db')!r}
            eval "$(awk '/^show_dashboard\\(\\)/,/^\\}}$/' govless.sh)"
            show_dashboard
        """],
        capture_output=True, text=True, check=True,
    )
    assert "На сервере активен WhiteVPN (режим белого списка): запрещённые в РФ сайты через этот сервер блокируются (управление: blockme)" in r_dash.stdout, r_dash.stdout
    assert "CurvePreferences" in r_dash.stdout and "safari" in r_dash.stdout, r_dash.stdout
    assert "⚠  ⚠" not in r_dash.stdout and "⚠ ⚠" not in r_dash.stdout, r_dash.stdout

    # N-2: egress_rebuild surfaces warn: vless fp=randomized on stderr even when xray -test exits 0
    egr_dir = os.path.join(td, "egr")
    os.makedirs(egr_dir, exist_ok=True)
    fake_xray = os.path.join(egr_dir, "xray")
    _write_exec(fake_xray, "#!/bin/bash\nexit 0\n")
    egr_up = os.path.join(egr_dir, "upstream.txt")
    open(egr_up, "w").write("vless://11111111-1111-4111-8111-111111111111@198.51.100.14:443?type=tcp&security=reality&pbk=PUBKEY123&sni=example.com&fp=randomized#rndz\n")
    r_er = subprocess.run(
        ["bash", "-c", f"""
            source lib/common.sh; source lib/i18n.sh; load_language en; source lib/egress.sh
            EGRESS_DIR={egr_dir!r}; EGRESS_UP={egr_up!r}; EGRESS_CFG={os.path.join(egr_dir, 'config.json')!r}
            EGRESS_PARSE_PY={os.path.join(egr_dir, 'egress_parse.py')!r}; EGRESS_XRAY={fake_xray!r}
            EGRESS_SYSTEMD_DIR={os.path.join(egr_dir, 'sd')!r}
            mkdir -p "$EGRESS_SYSTEMD_DIR"
            egress_ensure_parser; systemctl() {{ return 0; }}; egress_write_unit() {{ return 0; }}
            egress_write_override_unit() {{ return 0; }}; egress_ensure_probe_timer() {{ return 0; }}
            egress_wait_socks() {{ return 0; }}; egress_sync_bot_proxy() {{ return 0; }}; egress_pool_has_awg() {{ return 1; }}
            egress_rebuild
        """],
        capture_output=True, text=True, check=True,
    )
    assert "fp=randomized" in r_er.stderr and "CurvePreferences" in r_er.stderr and "safari" in r_er.stderr, r_er.stderr

    # phase-a/govlessctl/xui_client.py build_vless_links defaults blank/whitespace fp to safari (never chrome)
    import sys, types
    _aio_added = False
    if "aiohttp" not in sys.modules:
        sys.modules["aiohttp"] = types.SimpleNamespace(ClientTimeout=object, ClientSession=object, ClientError=Exception)
        _aio_added = True
    try:
        xc_spec = importlib.util.spec_from_file_location("xc_fp", "phase-a/govlessctl/xui_client.py")
        xc_mod = importlib.util.module_from_spec(xc_spec)
        xc_spec.loader.exec_module(xc_mod)
    finally:
        if _aio_added:
            sys.modules.pop("aiohttp", None)
    built = xc_mod.build_vless_links(
        "vpn.example.com",
        [
            {"id": 1, "enable": True, "protocol": "vless", "port": 443,
             "settings_obj": {"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "u1"}]},
             "stream_obj": {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com", "settings": {"fingerprint": "  "}}}},
            {"id": 2, "enable": True, "protocol": "vless", "port": 8443,
             "settings_obj": {"clients": [{"id": "22222222-2222-4222-8222-222222222222", "email": "u2"}]},
             "stream_obj": {"network": "tcp", "security": "reality", "realitySettings": {"serverNames": ["example.com"], "shortIds": ["ab"], "settings": {"publicKey": "pb", "fingerprint": ""}}}},
        ],
        cfg_path=os.path.join(td, "missing.json"),
    )
    assert len(built) == 2 and all("fp=safari" in b["link"] and "fp=chrome" not in b["link"] for b in built), built
PY
pass "Cascade hardening: active WhiteVPN warning + safari fp default & randomized/random guard"

# ── v1.5.7 Wave 1 audit fixes (B1-01..B1-09) ────────────────────────────
python3 - <<'PY'
import os
import stat
import subprocess
import tempfile

def _write_exec(path, body):
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

# 1. B1-01: random_hex / random_string / apt_update succeed under set -euo pipefail with large output
r_rand = subprocess.run(
    ["bash", "-euo", "pipefail", "-c",
     "source lib/common.sh; h=$(random_hex 32); s=$(random_string 64); printf '%d|%d\\n' \"${#h}\" \"${#s}\""],
    capture_output=True, text=True, check=True,
)
assert r_rand.stdout.strip() == "32|64", r_rand.stdout

with tempfile.TemporaryDirectory() as td:
    fbin = os.path.join(td, "bin")
    os.makedirs(fbin)
    _write_exec(os.path.join(fbin, "apt-get"), "#!/bin/bash\nexit 100\n")
    # Emit >256 KiB after matching line 1 so upstream would catch SIGPIPE if piped directly to grep -q
    _write_exec(os.path.join(fbin, "apt-cache"), "#!/bin/bash\necho ' 500 http://archive.ubuntu.com/ubuntu noble/main amd64 Packages'\nyes '     release v=24.04,o=Ubuntu,a=noble' | head -n 8000\n")
    env = os.environ.copy()
    env["PATH"] = f"{fbin}:{env['PATH']}"
    env.pop("GOVLESS_APT_UPDATED", None)
    r_apt = subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         "source lib/common.sh; source lib/i18n.sh; load_language en; apt_lock_wait() { return 0; }; apt_update"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert r_apt.returncode == 0

# 2. B1-02: zero `. /etc/os-release` or `source /etc/os-release` anywhere, and malicious os-release is never executed
for fname in ("bootstrap.sh", "install.sh", "govless.sh"):
    txt = open(fname, encoding="utf-8").read()
    assert ". /etc/os-release" not in txt and "source /etc/os-release" not in txt, fname
for fn in sorted(os.listdir("lib")):
    if fn.endswith(".sh"):
        txt = open(os.path.join("lib", fn), encoding="utf-8").read()
        assert ". /etc/os-release" not in txt and "source /etc/os-release" not in txt, fn

with tempfile.TemporaryDirectory() as td:
    pwn = os.path.join(td, "pwned")
    osr = os.path.join(td, "os-release")
    open(osr, "w", encoding="utf-8").write(
        f'ID="ubuntu"\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu $(touch {pwn}) `touch {pwn}`"\n; touch {pwn}\n'
    )
    env = dict(os.environ, GOVLESS_OS_RELEASE=osr)
    r_os = subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         "source lib/common.sh; source lib/i18n.sh; load_language en; printf 'OS=%s\\n' \"$(get_os)\"; require_fresh_os"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert r_os.stdout.strip() == "OS=ubuntu", r_os.stdout
    assert not os.path.exists(pwn), "SECURITY: /etc/os-release command substitution was executed!"

# 3. B1-03: kill_port lsof fallback strictly passes TCP:<port> and -sTCP:LISTEN (never touches UDP/443)
with tempfile.TemporaryDirectory() as td:
    fbin = os.path.join(td, "bin")
    os.makedirs(fbin)
    lsof_args_f = os.path.join(td, "lsof.args")
    _write_exec(os.path.join(fbin, "lsof"), f"#!/bin/bash\nprintf '%s\\n' \"$*\" > {lsof_args_f!r}\nexit 0\n")
    r_kp = subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         f"source lib/common.sh; command() {{ if [ \"${{2:-}}\" = \"fuser\" ]; then return 1; fi; builtin command \"$@\"; }}; PATH={fbin!r}:\"$PATH\"; kill_port 443"],
        capture_output=True, text=True, check=True,
    )
    got_args = open(lsof_args_f, encoding="utf-8").read().strip()
    assert got_args == "-ti TCP:443 -sTCP:LISTEN", f"unexpected lsof args: {got_args!r}"

# 4. B1-05, B1-06, B1-08, B1-09: NEIGHBOURS.md exists with 3-level table & K11.1 note, README curl -K has zero argv token, read_choice EOF returns non-zero
assert os.path.isfile("NEIGHBOURS.md"), "NEIGHBOURS.md missing"
nb = open("NEIGHBOURS.md", encoding="utf-8").read()
for token in ("goVLESS pro", "443", "80", "8443", "10808", "10851", "18181", "62789", "К11.1", "key-install"):
    assert token in nb, f"NEIGHBOURS.md missing {token}"
rd = open("README.md", encoding="utf-8").read()
assert "# goVLESS pro" in rd and "curl -fsSL -K" in rd and "### 1.5.7" in rd
assert "-H \"Authorization" not in rd and "-H 'Authorization" not in rd, "README.md leaks Authorization header in curl argv!"

# EOF on read_choice (including unterminated partial digit without newline) must return non-zero
r_eof1 = subprocess.run(
    ["bash", "-euo", "pipefail", "-c", "source lib/common.sh; if out=$(read_choice 'Pick:' 1 3 </dev/null); then exit 1; fi"],
    capture_output=True, text=True,
)
assert r_eof1.returncode == 0
r_eof2 = subprocess.run(
    ["bash", "-euo", "pipefail", "-c", "source lib/common.sh; if out=$(printf '1' | read_choice 'Pick:' 1 3); then exit 1; fi"],
    capture_output=True, text=True,
)
assert r_eof2.returncode == 0
r_ok = subprocess.run(
    ["bash", "-euo", "pipefail", "-c", "source lib/common.sh; out=$(printf '2\\n' | read_choice 'Pick:' 1 3); [ \"$out\" = '2' ]"],
    capture_output=True, text=True,
)
assert r_ok.returncode == 0
PY
pass "v1.5.7: git-free SHA-pinned loader, os-release parser, pipefail safety, TCP-only lsof, NEIGHBOURS.md & EOF guards"

# ── v1.5.8 timer/oneshot teardown & bot status audit fixes ───────────────
python3 - <<'PY'
import json
import os
import sqlite3
import subprocess
import tempfile

# 1. [MED] bot_show_status must skip units that do not exist. list-unit-files
#    exits 0 with zero matches, so absent webapp-frontend / cloudflared-quick
#    were printed as "stopped"; `systemctl cat` fails for a missing unit.
with tempfile.TemporaryDirectory() as td:
    cfg = os.path.join(td, "cfg.json")
    open(cfg, "w").write(json.dumps({"mode": "lite"}))
    db = os.path.join(td, "x-ui.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.commit(); con.close()
    benv = os.path.join(td, "bot.env")
    open(benv, "w").write("BOT_TOKEN=\n")
    r = subprocess.run(["bash", "-c", f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        eval "$(awk '/^BOT_ENV_FILE=/,/^_bot_getme\\(\\)/' govless.sh | sed '$d')"
        eval "$(awk '/^bot_show_status\\(\\)/,/^}}/' govless.sh)"
        BOT_ENV_FILE={benv!r}; GOVLESS_CONFIG={cfg!r}; XUI_DB={db!r}
        _bot_all_admins() {{ echo "101"; }}; _bot_venv_healthy() {{ return 0; }}
        systemctl() {{
            case "${{1:-}}" in
                list-unit-files) return 0 ;;
                cat) case "${{2:-}}" in govlessctl.service|govless-bot.service) return 0 ;; *) return 1 ;; esac ;;
                *) return 0 ;;
            esac
        }}
        bot_show_status
    """], capture_output=True, text=True, check=True)
    assert "govlessctl:" in r.stdout and "govless-bot:" in r.stdout, r.stdout
    assert "webapp-frontend:" not in r.stdout and "cloudflared-quick:" not in r.stdout, r.stdout
assert 'systemctl list-unit-files "${svc}.service"' not in open("govless.sh", encoding="utf-8").read()

# 2. [LOW] egress_probe_remove: timer off, then the in-flight oneshot stopped
#    BEFORE loss files are deleted; reset-failed covers .service and .timer.
with tempfile.TemporaryDirectory() as td:
    edir = os.path.join(td, "egress"); sdir = os.path.join(td, "systemd")
    os.makedirs(edir); os.makedirs(os.path.join(sdir, "timers.target.wants"))
    for f in ("loss.log", ".lossnap"):
        open(os.path.join(edir, f), "w").write("x\n")
    for f in ("govless-egress-probe.service", "govless-egress-probe.timer"):
        open(os.path.join(sdir, f), "w").write("[Unit]\n")
    log = os.path.join(td, "sysctl.log")
    common = f"""
        set -euo pipefail
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/egress.sh
        EGRESS_DIR={edir!r}; EGRESS_LOSS="$EGRESS_DIR/loss.log"; EGRESS_SYSTEMD_DIR={sdir!r}
        EGRESS_PROBE_BIN={os.path.join(td, 'probe')!r}
        systemctl() {{
            local st=gone; [ -e "$EGRESS_LOSS" ] && st=present
            printf '%s loss=%s\\n' "$*" "$st" >> {log!r}
        }}
    """
    subprocess.run(["bash", "-c", common + "egress_probe_remove"], capture_output=True, text=True, check=True)
    calls = open(log).read().splitlines()
    assert calls[0] == "disable --now govless-egress-probe.timer loss=present", calls
    assert calls[1] == "stop govless-egress-probe.service loss=present", calls
    assert calls[2].startswith("daemon-reload loss=gone"), calls
    assert calls[3] == "reset-failed govless-egress-probe.service govless-egress-probe.timer loss=gone", calls
    assert not os.path.exists(os.path.join(edir, "loss.log")) and not os.path.exists(os.path.join(edir, ".lossnap"))

    # 3. [LOW] _egress_remove_units resets failed state on timers too
    os.remove(log)
    subprocess.run(["bash", "-c", common + "egress_awg_teardown() { :; }; _egress_remove_units"],
                   capture_output=True, text=True, check=True)
    rf = [c for c in open(log).read().splitlines() if c.startswith("reset-failed") and "govless-egress.service" in c]
    assert rf, open(log).read()
    for unit in ("govless-egress.service", "govless-egress-probe.service", "govless-egress-probe.timer",
                 "govless-awg-reconcile.service", "govless-awg-reconcile.timer", "govless-awg@*.service"):
        assert unit in rf[-1].split(), (unit, rf[-1])

# 4. [LOW] remove_everything stops tunnel-health / govless-audit-prune oneshots
#    (each after its timer) in the step-1 loop, before unit files are unlinked.
xui_src = open("lib/xui.sh", encoding="utf-8").read()
body = xui_src.split("remove_everything() {", 1)[1].split("\n}\n", 1)[0]
stop_idx = body.index('remove_try "stop $svc"')
loop = body[:stop_idx].rsplit("for svc in ", 1)[1].split("; do", 1)[0]
units = loop.replace("\\\n", " ").split()
for tmr, svc in (("tunnel-health.timer", "tunnel-health.service"),
                 ("govless-audit-prune.timer", "govless-audit-prune.service")):
    assert tmr in units and svc in units, (tmr, svc, units)
    assert units.index(tmr) < units.index(svc), units
assert stop_idx < body.index("/etc/systemd/system/tunnel-health.service"), "stop loop must run before unit files are removed"
assert "reset-failed \"$svc\"" in body[stop_idx:stop_idx + 400]

# 5. Release notes
rd = open("README.md", encoding="utf-8").read()
assert "### 1.5.8" in rd and rd.index("### 1.5.8") < rd.index("### 1.5.7")
assert "### 1.5.9" in rd and rd.index("### 1.5.9") < rd.index("### 1.5.8")
assert "### 1.5.10" in rd and rd.index("### 1.5.10") < rd.index("### 1.5.9")
assert "(`goVLESS pro` v1.5.10)" in open("NEIGHBOURS.md", encoding="utf-8").read()
PY
pass "v1.5.8: bot status skips absent units, probe oneshot stopped before loss-file wipe, timers reset-failed, remove_everything stops oneshots pre-rm"

# ── v1.5.9 Telegram bot RU/EN localization & language switcher ───────────
python3 - <<'PY'
import os

assert os.path.isfile("phase-a/bot/i18n.py"), "phase-a/bot/i18n.py missing"
sha_txt = open("gopack.sha256", encoding="utf-8").read()
assert "  phase-a/bot/i18n.py\n" in sha_txt, "phase-a/bot/i18n.py must be listed in gopack.sha256"

i18n_sh = open("lib/i18n.sh", encoding="utf-8").read()
assert 'chmod 0644 "${GOVLESS_DIR:-/opt/govless}/.language"' in i18n_sh, "save_language must chmod 0644 .language"

pa_sh = open("phase-a/systemd/install/install_phase_a.sh", encoding="utf-8").read()
assert "/opt/govless/.language" in pa_sh and "chmod 0644 /opt/govless/.language" in pa_sh, "install_phase_a.sh must seed/chmod .language"

bot_py = open("phase-a/bot/bot.py", encoding="utf-8").read()
assert '("ru", "uk", "be", "kk")' in bot_py and "language_code=lc" in bot_py and 'command="lang"' in bot_py, "bot.py must register /lang and CIS RU command descriptions"

menu_py = open("phase-a/bot/handlers/menu.py", encoding="utf-8").read()
assert 'callback_data="m:lang"' in menu_py and 'callback_data="lang:set:ru"' in menu_py and 'callback_data="lang:set:en"' in menu_py
assert 'Command("lang")' in menu_py

site_py = open("phase-a/bot/handlers/site.py", encoding="utf-8").read()
assert 'lang="en"' not in site_py, "site.py must pass active bot language instead of hardcoded lang='en'"
PY
pass "v1.5.9: Telegram bot RU/EN localization, /lang + menu switcher, .language 0644 seeding, gopack manifest"

# ── v1.5.10 Core/SSH/Bot/i18n regressions ───────────────────────────────
python3 - <<'PY'
import glob
import json
import os
import re
import sqlite3
import subprocess
import tarfile
import tempfile

# 1. _bot_installed drops /opt/govless/venv/bin/python requirement
govless_src = open("govless.sh", encoding="utf-8").read()
bi_body = govless_src.split("_bot_installed() {", 1)[1].split("\n}", 1)[0]
assert "venv/bin/python" not in bi_body, f"_bot_installed still checks venv: {bi_body}"
assert "/opt/govless/govlessctl" in bi_body and "/opt/govless/bot" in bi_body and "systemctl cat govless-bot" in bi_body
with tempfile.TemporaryDirectory() as td:
    os.makedirs(os.path.join(td, "govlessctl"))
    os.makedirs(os.path.join(td, "bot"))
    patched_fn = "_bot_installed() {\n" + bi_body.replace("/opt/govless", td) + "\n}"
    r_bi = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", f"{patched_fn}\nsystemctl() {{ return 0; }}\n_bot_installed"],
        capture_output=True, text=True,
    )
    assert r_bi.returncode == 0, f"_bot_installed failed without venv: {r_bi.stderr}"

# 2. .language + bot_langs.json backup/restore & install_phase_a.sh always-sync
pa_src = open("phase-a/systemd/install/install_phase_a.sh", encoding="utf-8").read()
assert "[ ! -e /opt/govless/.language ] && [ ! -L /opt/govless/.language ]" not in pa_src, \
    "install_phase_a.sh must always sync existing .language from config.json"
assert "[ ! -L /opt/govless/.language ] && { [ ! -e /opt/govless/.language ] || [ -f /opt/govless/.language ]; }" in pa_src

with tempfile.TemporaryDirectory() as td:
    rroot = os.path.join(td, "root")
    for rel in ("etc/x-ui", "var/lib/govless", "opt/govless", "etc/govless", "root"):
        os.makedirs(os.path.join(rroot, rel), exist_ok=True)
    xui_db = os.path.join(rroot, "etc/x-ui/x-ui.db")
    state_db = os.path.join(rroot, "var/lib/govless/state.db")
    cfg_p = os.path.join(rroot, "opt/govless/config.json")
    lang_p = os.path.join(rroot, "opt/govless/.language")
    blangs_p = os.path.join(rroot, "var/lib/govless/bot_langs.json")
    creds_p = os.path.join(rroot, "root/.govless_credentials")
    bak_dir = os.path.join(td, "backups")
    lock_p = os.path.join(td, "backup.lock")

    cx = sqlite3.connect(xui_db)
    cx.execute("CREATE TABLE settings(key TEXT, value TEXT)")
    cx.execute("INSERT INTO settings VALUES('webPort', '2053')")
    cx.commit(); cx.close()
    cs = sqlite3.connect(state_db)
    cs.execute("CREATE TABLE govless_meta(key TEXT PRIMARY KEY, value TEXT)")
    cs.execute("INSERT INTO govless_meta VALUES('k', 'v')")
    cs.commit(); cs.close()
    open(cfg_p, "w", encoding="utf-8").write(json.dumps({"mode": "lite", "language": "ru", "server_ip": "198.51.100.2"}))
    open(lang_p, "w", encoding="utf-8").write("ru\n")
    open(blangs_p, "w", encoding="utf-8").write(json.dumps({"12345": "ru"}))
    open(creds_p, "w", encoding="utf-8").write("USERNAME=admin\n")

    r_bak = subprocess.run(["bash", "-euo", "pipefail", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        XUI_DB={xui_db!r}; GOVLESS_STATE_DB={state_db!r}; GOVLESS_CONFIG={cfg_p!r}
        GOVLESS_DIR={os.path.dirname(cfg_p)!r}; GOVLESS_BOT_LANGS_FILE={blangs_p!r}
        CREDENTIALS_FILE={creds_p!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        backup_govless {bak_dir!r}
    """], capture_output=True, text=True, check=True)
    tgz = sorted(glob.glob(os.path.join(bak_dir, "govless-*.tgz")))[0]
    with tarfile.open(tgz, "r:gz") as tf:
        names = tf.getnames()
    assert any(n.endswith("/.language") for n in names), names
    assert any(n.endswith("/bot_langs.json") for n in names), names

    # Build a canonical-path archive (with config.json language=ru and bot_langs.json) and restore over stale en/.language
    canon_src = os.path.join(td, "canon")
    for rel in ("etc/x-ui", "var/lib/govless", "opt/govless", "root"):
        os.makedirs(os.path.join(canon_src, rel), exist_ok=True)
    for src_f, rel in ((xui_db, "etc/x-ui/x-ui.db"), (state_db, "var/lib/govless/state.db"),
                       (cfg_p, "opt/govless/config.json"), (blangs_p, "var/lib/govless/bot_langs.json"),
                       (creds_p, "root/.govless_credentials")):
        open(os.path.join(canon_src, rel), "wb").write(open(src_f, "rb").read())
    canon_tgz = os.path.join(td, "canon.tgz")
    with tarfile.open(canon_tgz, "w:gz") as tf:
        for rel in ("etc/x-ui/x-ui.db", "var/lib/govless/state.db", "opt/govless/config.json",
                    "var/lib/govless/bot_langs.json", "root/.govless_credentials"):
            tf.add(os.path.join(canon_src, rel), arcname=rel)

    open(lang_p, "w", encoding="utf-8").write("en\n")
    os.chmod(lang_p, 0o600)
    open(blangs_p, "w", encoding="utf-8").write(json.dumps({"99999": "en"}))
    subprocess.run(["bash", "-euo", "pipefail", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        GOVLESS_RESTORE_ROOT={rroot!r}; GOVLESS_BACKUP_LOCK={lock_p!r}
        XUI_DB="/etc/x-ui/x-ui.db"; GOVLESS_CONFIG="/opt/govless/config.json"; CREDENTIALS_FILE="/root/.govless_credentials"
        systemctl() {{ return 0; }}
        _restore_reconcile_mode_services() {{ return 0; }}
        restore_govless {canon_tgz!r}
    """], capture_output=True, text=True, check=True)
    assert open(lang_p, encoding="utf-8").read().strip() == "ru", "restore must sync .language from config.json"
    assert (os.stat(lang_p).st_mode & 0o777) == 0o644, oct(os.stat(lang_p).st_mode)
    assert json.load(open(blangs_p, encoding="utf-8")) == {"12345": "ru"}

# 3. bot_manage_admins int64 validation & state.db warning
with tempfile.TemporaryDirectory() as td:
    benv = os.path.join(td, "bot.env")
    sdb = os.path.join(td, "state.db")
    open(benv, "w", encoding="utf-8").write("ADMIN_IDS=111\n")
    con = sqlite3.connect(sdb)
    con.execute("CREATE TABLE govless_admins(tg_id TEXT PRIMARY KEY, invited_at INTEGER)")
    con.execute("INSERT INTO govless_admins VALUES('222', 1)")
    con.commit(); con.close()

    r_adm = subprocess.run(["bash", "-euo", "pipefail", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en
        eval "$(awk '/^BOT_ENV_FILE=/,/^_bot_getme\\(\\)/' govless.sh | sed '$d')"
        eval "$(awk '/^_bot_normalize_admin_ids\\(\\)/,/^bot_show_status\\(\\)/' govless.sh | sed '$d')"
        BOT_ENV_FILE={benv!r}; GOVLESS_STATE_DB={sdb!r}
        systemctl() {{ return 0; }}

        _bot_valid_admin_ids "1"
        _bot_valid_admin_ids "12345,9223372036854775807"
        ! _bot_valid_admin_ids "0"
        ! _bot_valid_admin_ids "0123"
        ! _bot_valid_admin_ids "-5"
        ! _bot_valid_admin_ids "9223372036854775808"
        ! _bot_valid_admin_ids "99999999999999999999"
        ! _bot_valid_admin_ids "abc"

        # Invalid int64 overflow leaves bot.env unchanged
        printf '9223372036854775808\\n' | bot_manage_admins >/dev/null 2>&1
        [ "$(_bot_env_get ADMIN_IDS)" = "111" ]

        # Valid ID saves to bot.env and warns that state.db admin 222 remains active
        out="$(printf '111, 333\\n' | bot_manage_admins 2>&1)"
        [ "$(_bot_env_get ADMIN_IDS)" = "111,333" ]
        printf '%s\\n' "$out"
    """], capture_output=True, text=True, check=True)
    assert "222" in r_adm.stdout and "state.db" in r_adm.stdout, r_adm.stdout

# 4. bot_show_status Named Tunnel URL label & masked token
with tempfile.TemporaryDirectory() as td:
    cfg = os.path.join(td, "cfg.json")
    open(cfg, "w", encoding="utf-8").write(json.dumps({"mode": "lite"}))
    db = os.path.join(td, "x-ui.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, enable INTEGER, stream_settings TEXT)")
    con.commit(); con.close()
    benv = os.path.join(td, "bot.env")
    open(benv, "w", encoding="utf-8").write("BOT_TOKEN=123456:ABCDEF_SECRET_TOKEN_VALUE_1234567890\n")
    fake_bin = os.path.join(td, "bin")
    os.makedirs(fake_bin)
    gctl = os.path.join(fake_bin, "govlessctl")
    open(gctl, "w", encoding="utf-8").write('#!/bin/bash\necho \'{"source":"named","url":"https://app.named.test?v=20270102-1510"}\'\n')
    os.chmod(gctl, 0o755)
    # Create a real UNIX socket path? Instead test both govlessctl JSON and direct named fallback
    named_fn = govless_src.split("bot_show_status() {", 1)[1].split("\n}", 1)[0]
    named_url_f = os.path.join(td, "tunnel.url.named")
    open(named_url_f, "w", encoding="utf-8").write("https://app.named.test\n")
    patched_status = "bot_show_status() {\n" + named_fn.replace("/run/govless/tunnel.url.named", named_url_f).replace("/run/govlessctl.sock", os.path.join(td, "missing.sock")) + "\n}"
    r_st = subprocess.run(["bash", "-euo", "pipefail", "-c", f"""
        source lib/common.sh; source lib/i18n.sh; load_language en; source lib/xui.sh
        eval "$(awk '/^BOT_ENV_FILE=/,/^_bot_getme\\(\\)/' govless.sh | sed '$d')"
        {patched_status}
        BOT_ENV_FILE={benv!r}; GOVLESS_CONFIG={cfg!r}; XUI_DB={db!r}
        _bot_all_admins() {{ echo "101"; }}; _bot_venv_healthy() {{ return 0; }}; _bot_getme() {{ return 1; }}
        systemctl() {{ case "${{1:-}}" in cat) return 1 ;; *) return 0 ;; esac; }}
        bot_show_status
    """], capture_output=True, text=True, check=True)
    assert "Named Tunnel URL" in r_st.stdout and "https://app.named.test" in r_st.stdout, r_st.stdout
    assert "123456…" in r_st.stdout and "SECRET_TOKEN_VALUE" not in r_st.stdout, r_st.stdout

# 5. lib/lang/{ru,en}.sh exact key parity & new v1.5.10 keys
key_re = re.compile(r"^I18N\[([A-Za-z0-9_]+)\]=", re.M)
ru_keys = key_re.findall(open("lib/lang/ru.sh", encoding="utf-8").read())
en_keys = key_re.findall(open("lib/lang/en.sh", encoding="utf-8").read())
assert len(ru_keys) == len(set(ru_keys)), "duplicate keys in lib/lang/ru.sh"
assert len(en_keys) == len(set(en_keys)), "duplicate keys in lib/lang/en.sh"
assert set(ru_keys) == set(en_keys), f"ru/en drift: only_ru={set(ru_keys)-set(en_keys)} only_en={set(en_keys)-set(ru_keys)}"
for k in ("bot_tunnel_url_named", "bot_wiz_keep_token_hint", "bot_admins_db_note", "bot_admins_db_still_active", "bot_reload_note"):
    assert k in set(ru_keys), f"missing v1.5.10 i18n key: {k}"
PY
pass "v1.5.10: _bot_installed without venv, .language+bot_langs backup/restore & sync, int64 admin validation, Named Tunnel label, RU/EN parity"
