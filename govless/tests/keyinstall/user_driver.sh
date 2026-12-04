#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# Drives key-user-add / key-user-del (lib/keyinstall.sh) against a sandbox
# x-ui.db: the panel API is a fake `curl` in PATH (tests/keyinstall/user_tests.sh)
# that answers as 3X-UI v3 (or v2 with $T/v2panel) and writes the database.
#   user_driver.sh <tree> --action=… --json      env: T (sandbox)
set -euo pipefail
SCRIPT_DIR="$1"; shift
for m in common i18n xui xui_api reality_domains website templates_catalog mode_switch egress migrate keyinstall; do
    # shellcheck disable=SC1090
    source "${SCRIPT_DIR}/lib/${m}.sh"
done
XUI_DB="$T/x-ui.db"; CREDENTIALS_FILE="$T/creds"
setup_api_base() { API_BASE="http://127.0.0.1:${XUI_PORT}${XUI_WEB_PATH%/}"; }
# Only the login itself is faked: the real api_login_with_retry runs (stand Н-74 —
# its loop counter once overwrote the one of key-user-add).
api_login() { [ ! -e "$T/login-fail" ] && : > "$1"; }
keyinstall_main "$@"
