#!/usr/bin/env bash
# Проверки, которым не нужен сервер.
set -u
cd "$(dirname "$0")/.." || exit 2
fail=0

printf '\n════ static guards (wrapper / os-release)\n'
if awk '
    {
        line = $0
        sub(/#.*/, "", line)
        if (line ~ /(^|[[:space:];&|])ln[[:space:]]+.*\/usr\/local\/bin\/gotelegram/) {
            printf "FORBIDDEN SYMLINK in %s:%d: %s\n", FILENAME, FNR, $0
            bad = 1
        }
    }
    END { exit bad }
' bootstrap.sh install.sh install_gotelegram_bot.sh lib/*.sh; then
    echo "   ✓ no ln -sf ... /usr/local/bin/gotelegram symlink"
else
    fail=$((fail+1))
fi

if awk '
    {
        line = $0
        sub(/#.*/, "", line)
        if (line ~ /(^|[[:space:];&|])(\.|source)[[:space:]]+\/etc\/os-release/) {
            printf "FORBIDDEN os-release source in %s:%d: %s\n", FILENAME, FNR, $0
            bad = 1
        }
    }
    END { exit bad }
' bootstrap.sh install.sh install_gotelegram_bot.sh lib/*.sh; then
    echo "   ✓ no source / . /etc/os-release"
else
    fail=$((fail+1))
fi

for t in tests/check_menu.py tests/check_i18n_bot.py tests/check_i18n_ssh.py \
         tests/test_bot_features.py tests/test_admin_features.py tests/test_tg_fixes.py tests/test_wave1_core.py tests/test_bootstrap.py; do
    printf '\n════ %s\n' "$t"
    case "$t" in
        */check_i18n_bot.py) python3 "$t" gotelegram-bot ;;
        */check_i18n_ssh.py) python3 "$t" . ;;
        *)                   python3 "$t" ;;
    esac || fail=$((fail+1))
done
printf '\n──────────────────────────────────────────\n'
[ $fail -eq 0 ] && echo "все проверки пройдены" || echo "НЕ ПРОШЛО проверок: $fail"
exit $fail
