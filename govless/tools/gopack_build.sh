#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# Rebuild the install-key package files (contract v1, K5.3):
#   docs/terms.ru.txt, docs/terms.en.txt — terms of use, the same text the
#       installer shows at its disclaimer gate (lib/lang/*.sh);
#   gopack.sha256 — `sha256sum` lines for every file of the govless component.
# Run after any change to tracked files:  bash tools/gopack_build.sh
# Check only (tests):                      bash tools/gopack_build.sh --check
set -euo pipefail
cd "$(dirname "$0")/.."
CHECK=0; [ "${1:-}" = "--check" ] && CHECK=1

terms() {   # terms <lang> — the disclaimer, plain text
    (
        declare -A I18N=()
        # shellcheck disable=SC1090
        source "lib/lang/$1.sh"
        k() { printf '%s\n' "${I18N[$1]}"; }
        k disclaimer_title; echo
        k disclaimer_intro; echo
        k disclaimer_uses_header
        for i in 1 2 3 4 5; do k "disclaimer_uses_$i"; done; echo
        k disclaimer_legal_header
        for i in 1 2 3 4 5; do k "disclaimer_legal_$i"; done; echo
        k disclaimer_prohibited_header
        for i in 1 2 3 4; do k "disclaimer_prohibited_$i"; done; echo
        k disclaimer_anonymity_note
    )
}

# The component = what is installed on the node (K0 п. 6): the loader, the
# installer and its libraries, phase-a, bundled binaries, the template catalog,
# gopack.json and the terms. No tests, tools or documentation.
files() {
    git ls-files | grep -v '\.md$' | grep -E '^(bootstrap\.sh|govless\.sh|gopack\.json|LICENSE|templates_catalog\.json|lib/|phase-a/|bin/)'
    printf '%s\n' docs/terms.en.txt docs/terms.ru.txt
}

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/docs"
terms ru > "$tmp/docs/terms.ru.txt"
terms en > "$tmp/docs/terms.en.txt"
if [ "$CHECK" = 1 ]; then
    cmp -s "$tmp/docs/terms.ru.txt" docs/terms.ru.txt && cmp -s "$tmp/docs/terms.en.txt" docs/terms.en.txt \
        || { echo "docs/terms.*.txt are stale — run tools/gopack_build.sh" >&2; exit 1; }
else
    cp "$tmp/docs/terms.ru.txt" "$tmp/docs/terms.en.txt" docs/
fi
files | LC_ALL=C sort -u | while IFS= read -r f; do
    [ -f "$f" ] && sha256sum "$f" 2>/dev/null || shasum -a 256 "$f"
done > "$tmp/gopack.sha256"
if [ "$CHECK" = 1 ]; then
    cmp -s "$tmp/gopack.sha256" gopack.sha256 \
        || { echo "gopack.sha256 is stale — run tools/gopack_build.sh" >&2; diff "$tmp/gopack.sha256" gopack.sha256 | head -5 >&2; exit 1; }
    echo "gopack: up to date"
else
    cp "$tmp/gopack.sha256" gopack.sha256
    echo "gopack: $(wc -l < gopack.sha256 | tr -d ' ') files"
fi
