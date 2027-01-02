#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS v3.0.0 — i18n engine
# Usage:
#   source lib/i18n.sh
#   load_language "ru"
#   echo "$(t menu_install)"
#   printf "$(tf greeting)\n" "$name"

declare -gA I18N
LANG_CODE="${LANG_CODE:-en}"

# ── Load a language ─────────────────────────────────────────────────────
load_language() {
    local lang="${1:-en}"
    [[ "$lang" =~ ^[a-z]{2}$ ]] || lang="en"

    local lang_dir
    lang_dir="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lang"
    local lang_file="${lang_dir}/${lang}.sh"

    if [ ! -f "$lang_file" ]; then
        lang_file="${lang_dir}/en.sh"
        lang="en"
    fi

    if [ -f "$lang_file" ]; then
        I18N=()
        # shellcheck disable=SC1090
        source "$lang_file"
        LANG_CODE="$lang"
        return 0
    fi
    return 1
}

# ── Translate ───────────────────────────────────────────────────────────
t() {
    local key="$1"
    echo "${I18N[$key]:-$key}"
}

# ── Translate + printf formatting ───────────────────────────────────────
tf() {
    local key="$1"; shift
    local fmt="${I18N[$key]:-}"
    if [ -z "$fmt" ]; then
        # Key not found — print key name and args literally
        echo "$key $*"
        return
    fi
    # shellcheck disable=SC2059
    printf "$fmt" "$@" 2>/dev/null || printf '%s' "$fmt"
}

# ── Get current language ────────────────────────────────────────────────
get_language() { echo "$LANG_CODE"; }

# ── Detect saved language ───────────────────────────────────────────────
detect_language() {
    local cfg="${GOVLESS_CONFIG:-/opt/govless/config.json}"
    local marker="${GOVLESS_DIR:-/opt/govless}/.language"
    local lang=""
    if [[ "${GOVLESS_LANG:-}" =~ ^(en|ru)$ ]]; then
        echo "$GOVLESS_LANG"
        return 0
    fi
    if [ -f "$cfg" ] && command -v jq &>/dev/null; then
        lang=$(jq -r '.language // empty' "$cfg" 2>/dev/null)
    fi
    if [ -z "$lang" ] && [ -f "$marker" ]; then
        lang=$(head -c 2 "$marker" 2>/dev/null | tr -d '[:space:]')
    fi
    if [ -z "$lang" ]; then
        local -a _seed_files=(
            /opt/go-installer/.language
            /opt/gotelegram/.language
            /opt/godns/.language
            /opt/goamnezia/.language
            /opt/gowarp/.language
            /opt/gokaskad/.language
        )
        if [ -n "${GOVLESS_LANG_SEED_FILES+x}" ]; then
            IFS=':' read -r -a _seed_files <<< "$GOVLESS_LANG_SEED_FILES"
        fi
        local _sf _cand
        for _sf in "${_seed_files[@]}"; do
            [ -n "$_sf" ] && [ -f "$_sf" ] || continue
            _cand=$(head -c 2 "$_sf" 2>/dev/null | tr -d '[:space:]')
            if [[ "$_cand" =~ ^(en|ru)$ ]]; then
                lang="$_cand"
                save_language "$lang" 2>/dev/null || true
                break
            fi
        done
    fi
    [[ "$lang" =~ ^(en|ru)$ ]] || lang="en"
    echo "$lang"
}

# ── Persist language ────────────────────────────────────────────────────
save_language() {
    local lang="$1"
    [[ "$lang" =~ ^(en|ru)$ ]] || return 1
    mkdir -p "${GOVLESS_DIR:-/opt/govless}" 2>/dev/null
    local lang_file="${GOVLESS_DIR:-/opt/govless}/.language"
    if [ ! -L "$lang_file" ] && { [ ! -e "$lang_file" ] || [ -f "$lang_file" ]; }; then
        echo "$lang" > "${GOVLESS_DIR:-/opt/govless}/.language" 2>/dev/null
        chmod 0644 "${GOVLESS_DIR:-/opt/govless}/.language" 2>/dev/null || true
    fi

    local cfg="${GOVLESS_CONFIG:-/opt/govless/config.json}"
    if [ -f "$cfg" ] && command -v jq &>/dev/null; then
        local tmp
        tmp=$(mktemp "${cfg}.tmp.XXXXXX") || return 1
        if jq --arg l "$lang" '. + {language: $l}' "$cfg" > "$tmp" 2>/dev/null; then
            chmod 600 "$tmp" 2>/dev/null || true
            mv -f "$tmp" "$cfg"
        else
            rm -f "$tmp"
        fi
    fi
}

# ── Interactive language picker ─────────────────────────────────────────
pick_language_interactive() {
    echo "" >&2
    echo "  ┌──────────────────────────────────────────┐" >&2
    echo "  │  Выберите язык / Select language         │" >&2
    echo "  ├──────────────────────────────────────────┤" >&2
    echo "  │  1) Русский                              │" >&2
    echo "  │  2) English                              │" >&2
    echo "  └──────────────────────────────────────────┘" >&2
    echo -n "  ▸ " >&2
    local ch=""
    if { : </dev/tty; } 2>/dev/null; then
        read -r ch </dev/tty || true
    else
        read -r ch 2>/dev/null || true
    fi
    case "$ch" in
        1|ru|RU|русский|Русский) echo "ru" ;;
        2|en|EN|english|English) echo "en" ;;
        *) echo "" ;;   # empty/invalid input = no selection (preserve current language)
    esac
}
