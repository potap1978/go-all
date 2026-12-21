#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# Runs the code that handles secrets on a key install — panel API calls (the
# URL has the secret panel path, POSTs the session's CSRF token), panel login
# over the API and into x-ui.db, the Reality private key into the inbound
# payload and into config.json — with argv-logging shims for python3, curl,
# sqlite3 and jq first in PATH. test_keyinstall.sh then checks that no secret
# is on any logged command line (stand Н-10, Н-17, K0 п. 8) and that each one
# still reached its place.   argv_driver.sh <tree>      env: T, PATH (shims first)
set -uo pipefail
SCRIPT_DIR="$1"
for m in common i18n xui xui_api mode_switch keyinstall; do
    # shellcheck disable=SC1090
    source "${SCRIPT_DIR}/lib/${m}.sh"
done
KI_ACTIVE=1
KI_WORK="$T/argv-work"; mkdir -p "$KI_WORK"
cp "${SCRIPT_DIR}/lib/keyinstall.py" "$KI_WORK/ki.py"

XUI_PORT=2053; XUI_WEB_PATH="/argvPanelPathZ7/"
wait_for_api 4 || echo "argv_driver: wait_for_api failed" >&2     # sets API_BASE (secret path)
XUI_USER="argvUserZ1"; XUI_PASS="argvPassZ2"
api_login "$T/argv-cookie" || echo "argv_driver: api_login failed" >&2
ki_fetch_xray_default "$T/argv-xdef.json"

XUI_DB="$T/argv-x.db"
ki_xui_login "argvUserZ3" "argvPassZ4" "/argvPathZ5" || echo "argv_driver: ki_xui_login failed" >&2

_rt=$(_gv_runtime_dir)
REALITY_PRIVATE_KEY="argvPrivZ6"; REALITY_PUBLIC_KEY="pubKeyZ"; XUI_TRANSPORT=tcp; XUI_FP=chrome
printf '[{"id":"11111111-2222-4333-8444-555555555555","email":"alice","flow":"xtls-rprx-vision","enable":true}]' \
    > "${_rt}/govless_clients.json"
api_create_reality_inbound "www.example.com" "$T/argv-cookie" || echo "argv_driver: reality inbound failed" >&2
cp "${_rt}/govless_payload.json" "$T/argv-payload.json" 2>/dev/null
api_delete_inbound 5 "$T/argv-cookie" >/dev/null || echo "argv_driver: api_delete_inbound failed" >&2

GOVLESS_CONFIG="$T/argv-config.json"; printf '{"mode":"lite"}\n' > "$GOVLESS_CONFIG"
# the same call as ki_install's config step
ki_py cfgset "$GOVLESS_CONFIG" reality_private_key <<<"$REALITY_PRIVATE_KEY" >/dev/null 2>&1 \
    || echo "argv_driver: cfgset failed" >&2
rm -f "${_rt}/govless_clients.json" "${_rt}/govless_payload.json" "${_rt}/govless_api_resp.json" "${_rt}/govless_login_resp.json"
exit 0
