#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.


# Функция для ожидания нажатия Enter
wait_for_enter() {
    echo -e "\nНажмите [Enter], чтобы продолжить..."
    read -r
}

# 1. Проверка на root
if [ "$EUID" -ne 0 ]; then
  echo "Ошибка: Запустите скрипт через sudo!"
  exit 1
fi

# Helper: detect public IPv4 first (falling back to IPv6) and format URL host
_detect_ext_ip() {
    local ip="" svc
    for svc in https://api.ipify.org https://ifconfig.me/ip https://icanhazip.com; do
        ip=$(curl -q -4 -fsSL --max-time 8 "$svc" 2>/dev/null | tr -d '[:space:]') || ip=""
        [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] && { printf '%s' "$ip"; return 0; }
    done
    for svc in https://api64.ipify.org https://ifconfig.me/ip https://icanhazip.com; do
        ip=$(curl -q -6 -fsSL --max-time 8 "$svc" 2>/dev/null | tr -d '[:space:]') || ip=""
        [[ "$ip" == *:* ]] && { printf '%s' "$ip"; return 0; }
    done
    printf '%s' "127.0.0.1"
}

_fmt_url_host() {
    local h="${1#[}"; h="${h%]}"
    if [[ "$h" == *:* ]]; then printf '[%s]' "$h"; else printf '%s' "$h"; fi
}

# 2. Проверка на уже установленную панель
if [ -f "/usr/local/x-ui/x-ui" ]; then
    DB_PATH="/etc/x-ui/x-ui.db"
    USER_EXT=""; PASS_EXT=""; PORT_EXT=""; PATH_EXT=""; URL_EXT=""
    if [ -f "/root/.govless_credentials" ]; then
        while IFS= read -r _l || [ -n "$_l" ]; do
            case "$_l" in ''|'#'*) continue ;; esac
            _k="${_l%%=*}"; _v="${_l#*=}"
            case "$_k" in
                USERNAME) USER_EXT="$_v" ;;
                PASSWORD) PASS_EXT="$_v" ;;
                PORT)     PORT_EXT="$_v" ;;
                WEB_PATH) PATH_EXT="$_v" ;;
                URL)      URL_EXT="$_v" ;;
            esac
        done < /root/.govless_credentials
    fi
    if [ -f "$DB_PATH" ] && command -v sqlite3 >/dev/null 2>&1; then
        [ -z "$USER_EXT" ] && USER_EXT=$(sqlite3 -init /dev/null -batch -noheader -list "$DB_PATH" "SELECT username FROM users LIMIT 1;" 2>/dev/null | head -1 | tr -d '\r\n')
        [ -z "$PORT_EXT" ] && PORT_EXT=$(sqlite3 -init /dev/null -batch -noheader -list "$DB_PATH" "SELECT value FROM settings WHERE key='webPort';" 2>/dev/null | head -1 | tr -d '[:space:]')
        [ -z "$PATH_EXT" ] && PATH_EXT=$(sqlite3 -init /dev/null -batch -noheader -list "$DB_PATH" "SELECT value FROM settings WHERE key='webBasePath';" 2>/dev/null | head -1 | tr -d '\r\n')
    fi
    [ -z "$USER_EXT" ] && USER_EXT="(см. /root/.govless_credentials)"
    case "$PASS_EXT" in
        ''|'$2a$'*|'$2b$'*|'$2y$'*) PASS_EXT="(скрыт — см. /root/.govless_credentials)" ;;
    esac
    [ -z "$PORT_EXT" ] && PORT_EXT="2053"
    PATH_CLEAN=$(echo "${PATH_EXT:-/}" | tr -d '"/')
    if [ -z "$URL_EXT" ]; then
        IP_EXT=$(_detect_ext_ip)
        IP_HOST=$(_fmt_url_host "$IP_EXT")
        if [ -n "$PATH_CLEAN" ]; then
            URL_EXT="https://${IP_HOST}:${PORT_EXT}/${PATH_CLEAN}/"
        else
            URL_EXT="https://${IP_HOST}:${PORT_EXT}/"
        fi
    fi
    clear
echo "═══════════════════════════════════════════════════════════"
echo "         УСТАНОВКА ЗАВЕРШЕНА! ДАННЫЕ ДЛЯ ВХОДА:            "
echo "═══════════════════════════════════════════════════════════"
echo -e "👤 Имя пользователя: \e[1m${USER_EXT}\e[0m"
echo -e "🔑 Пароль:           \e[1m${PASS_EXT}\e[0m"
echo -e "🔌 Порт:             \e[33m${PORT_EXT}\e[0m"
echo -e "📁 Путь панели:      /${PATH_CLEAN:+${PATH_CLEAN}/}"
echo -e "🌐 Ссылка для входа: \e[32m\e[4m${URL_EXT}\e[0m"
echo "═══════════════════════════════════════════════════════════"
echo -e "\e[1;33m⚠️  ОБЯЗАТЕЛЬНО СОХРАНИТЕ ЭТИ ДАННЫЕ!\e[0m"
echo "═══════════════════════════════════════════════════════════"
echo ""
echo -e "\e[1;36mℹ️  ИНФОРМАЦИЯ О СЕРТИФИКАТАХ:\e[0m"
echo -e "В новой сборке скрипта сертификаты на 10 лет \e[1mне выпускаются\e[0m."
echo "Они автоматически генерируются самой панелью на 6 дней"
echo "и затем автоматически продлеваются каждые 6 дней."
echo ""
echo "Ничего вручную прописывать не нужно — сертификаты"
echo "уже автоматически прописаны в саму панель."
echo ""
echo -e "\e[1;32m✅ Можно сразу приступать к настройке соединения!\e[0m"
echo "═══════════════════════════════════════════════════════════"
echo ""
    exit 0
fi

# 3. Установка зависимостей
echo "--- Подготовка системы (sqlite3, expect, qrencode) ---"
DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 update -qq || true
DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y expect qrencode curl sqlite3
sleep 1

echo "--- Запуск установки 3x-ui ---"
LOG_FILE="/tmp/3x_ui_install.log"
> "$LOG_FILE"

# 4. Установка через Expect (имитация ручного ввода с паузами)
expect <<EOF | tee $LOG_FILE
set timeout -1
spawn bash -c "curl -q -Ls https://raw.githubusercontent.com/mhsanaei/3x-ui/master/install.sh | bash"

expect "Confirm the installation"
sleep 1
send "y\r"

expect "customize the Panel Port settings"
sleep 1
send "n\r"

expect "Choose an option"
sleep 1
send "2\r"

expect "Port to use for ACME"
sleep 1
send "\r"

expect eof
EOF

echo -e "\n--- Обработка данных (пауза 2 сек) ---"
sleep 2

# --- ИЗВЛЕЧЕНИЕ ДАННЫХ (БАЗА ДАННЫХ + ЛОГ) ---
DB_PATH="/etc/x-ui/x-ui.db"

# Сначала пробуем достать из базы данных
if [ -f "$DB_PATH" ]; then
    USER_EXT=$(sqlite3 -init /dev/null -batch -noheader -list "$DB_PATH" "SELECT value FROM settings WHERE key='username';" 2>/dev/null | head -1 | tr -d '\r\n')
    PASS_EXT=$(sqlite3 -init /dev/null -batch -noheader -list "$DB_PATH" "SELECT value FROM settings WHERE key='password';" 2>/dev/null | head -1 | tr -d '\r\n')
    PORT_EXT=$(sqlite3 -init /dev/null -batch -noheader -list "$DB_PATH" "SELECT value FROM settings WHERE key='port';" 2>/dev/null | head -1 | tr -d '[:space:]')
    PATH_EXT=$(sqlite3 -init /dev/null -batch -noheader -list "$DB_PATH" "SELECT value FROM settings WHERE key='webBasePath';" 2>/dev/null | head -1 | tr -d '\r\n')
fi

# Если в базе пусто (например, файл еще не создался), вытаскиваем из лога установки
if [[ -z "$USER_EXT" ]] || [[ -z "$PASS_EXT" ]]; then
    USER_EXT=$(grep "Username:" $LOG_FILE | tail -1 | awk '{print $NF}' | tr -d '\r')
    PASS_EXT=$(grep "Password:" $LOG_FILE | tail -1 | awk '{print $NF}' | tr -d '\r')
fi

if [[ ! "$PORT_EXT" =~ ^[0-9]+$ ]]; then
    PORT_EXT=$(grep -E "Port:[[:space:]]+[0-9]+" $LOG_FILE | tail -1 | awk '{print $NF}' | tr -d '\r')
fi

if [[ -z "$PATH_EXT" ]]; then
    PATH_EXT=$(grep "WebBasePath:" $LOG_FILE | tail -1 | awk '{print $NF}' | tr -d '\r')
fi

# Формирование ссылки
IP_EXT=$(_detect_ext_ip)
IP_HOST=$(_fmt_url_host "$IP_EXT")
PATH_CLEAN=$(echo "$PATH_EXT" | tr -d '"/' )
if [ -n "$PATH_CLEAN" ]; then
    URL_EXT="https://${IP_HOST}:${PORT_EXT}/${PATH_CLEAN}/"
else
    URL_EXT="https://${IP_HOST}:${PORT_EXT}/"
fi

rm -f $LOG_FILE

# --- ВЫВОД ДАННЫХ ПАНЕЛИ ---
clear
echo "═══════════════════════════════════════════════════════════"
echo "         УСТАНОВКА ЗАВЕРШЕНА! ДАННЫЕ ДЛЯ ВХОДА:            "
echo "═══════════════════════════════════════════════════════════"
echo -e "👤 Имя пользователя: \e[1m${USER_EXT}\e[0m"
echo -e "🔑 Пароль:           \e[1m${PASS_EXT}\e[0m"
echo -e "🔌 Порт:             \e[33m${PORT_EXT}\e[0m"
echo -e "📁 Путь панели:      /${PATH_CLEAN}/"
echo -e "🌐 Ссылка для входа: \e[32m\e[4m${URL_EXT}\e[0m"
echo "═══════════════════════════════════════════════════════════"
echo -e "\e[1;33m⚠️  ОБЯЗАТЕЛЬНО СОХРАНИТЕ ЭТИ ДАННЫЕ!\e[0m"
echo "═══════════════════════════════════════════════════════════"
echo ""
echo -e "\e[1;36mℹ️  ИНФОРМАЦИЯ О СЕРТИФИКАТАХ:\e[0m"
echo -e "В новой сборке скрипта сертификаты на 10 лет \e[1mне выпускаются\e[0m."
echo "Они автоматически генерируются самой панелью на 6 дней"
echo "и затем автоматически продлеваются каждые 6 дней."
echo ""
echo "Ничего вручную прописывать не нужно — сертификаты"
echo "уже автоматически прописаны в саму панель."
echo ""
echo -e "\e[1;32m✅ Можно сразу приступать к настройке соединения!\e[0m"
echo "═══════════════════════════════════════════════════════════"
echo ""

wait_for_enter

# --- БЛОК QR-КОДОВ (ИНФОРМАЦИОННЫЕ) ---
cat << "EOF"
============================================================
         ПОДПИШИСЬ НА НАС НА YOUTUBE: potap1978
============================================================
EOF

echo -e "\n### QR-КОД YOUTUBE ###"
qrencode -t ANSIUTF8 "https://www.youtube.com/potap1978ru"
wait_for_enter

for i in {1..2}; do echo "============================================================"; done

echo -e "\n### QR-КОД BOOSTY ###"
wait_for_enter

for i in {1..2}; do echo "============================================================"; done

# --- ФИНАЛЬНЫЙ QR-КОД (ЧАЕВЫЕ В САМОМ КОНЦЕ) ---
echo -e "\n### ФИНАЛЬНЫЙ QR-КОД: ПОДДЕРЖАТЬ ПРОЕКТ (ЧАЕВЫЕ) ###"
echo "############################################################"
echo "############################################################"

echo -e "\nСкрипт полностью завершил работу. Удачи!"
