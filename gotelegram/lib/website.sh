#!/bin/bash
# GoTelegram v2.5.0 — Управление сайтом (nginx + certbot + шаблоны)

# ── Установка nginx ──────────────────────────────────────────────────────────
install_nginx() {
    if command -v nginx &>/dev/null; then
        log_dim "nginx уже установлен"
        return 0
    fi
    log_info "Установка nginx..."
    case "$(get_pkg_manager)" in
        apt) apt_update && apt_install nginx || return 1 ;;
        dnf) dnf install -y -q nginx || return 1 ;;
        yum) yum install -y -q nginx || return 1 ;;
    esac
    systemctl enable nginx 2>/dev/null
}

# ── Установка certbot ────────────────────────────────────────────────────────
install_certbot() {
    if command -v certbot &>/dev/null; then
        log_dim "certbot уже установлен"
        return 0
    fi
    log_info "Установка certbot..."
    case "$(get_pkg_manager)" in
        apt) apt_install certbot python3-certbot-nginx || return 1 ;;
        dnf) dnf install -y -q certbot python3-certbot-nginx || return 1 ;;
        yum) yum install -y -q certbot python3-certbot-nginx || return 1 ;;
    esac
}

# ── Генерация nginx конфига ──────────────────────────────────────────────────
# ── Разводка 443 по имени (WEB на отдельном имени) ───────────────────────────
# Имя WEB уходит в nginx мимо ядра telemt, всё остальное — в ядро с
# PROXY-заголовком. Почему так — см. «Отдельное имя для WEB» в telemt_config.sh.
WEB_FRONT_STREAM_CONF="${WEB_FRONT_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-web-front.conf}"

# Через nginx теперь идёт каждое соединение прокси, и каждое занимает у него
# два слота (клиент + ядро). Дефолт Ubuntu — 768 слотов на воркер, на одном
# ядре это ~380 одновременных соединений против 5000 у telemt.
web_front_tune_nginx_limits() {
    local conf="${NGINX_MAIN_CONF:-/etc/nginx/nginx.conf}" cur tmp
    [ -f "$conf" ] || return 0
    cur=$(awk '
        {
            line = $0; sub(/#.*/, "", line)
            if (match(line, /(^|[[:space:]{;])worker_connections[[:space:]]+[0-9]+[[:space:]]*;/)) {
                s = substr(line, RSTART, RLENGTH)
                gsub(/[^0-9]/, "", s)
                if (s != "") { print s; exit }
            }
        }
    ' "$conf")
    if [ -z "$cur" ] || [ "$cur" -lt 16384 ] 2>/dev/null; then
        [ -f "${conf}.gotelegram.orig" ] || cp -p "$conf" "${conf}.gotelegram.orig" 2>/dev/null || true
        tmp=$(mktemp "${conf}.XXXXXX") || return 1
        if [ -n "$cur" ]; then
            awk '
                {
                    code = $0; cmt = ""
                    idx = index($0, "#")
                    if (idx > 0) { code = substr($0, 1, idx - 1); cmt = substr($0, idx) }
                    if (!done && code ~ /(^|[[:space:]{;])worker_connections[[:space:]]+[0-9]+[[:space:]]*;/) {
                        sub(/worker_connections[[:space:]]+[0-9]+[[:space:]]*;/, "worker_connections 16384;", code)
                        done = 1
                    }
                    print code cmt
                }
            ' "$conf" > "$tmp" || { rm -f "$tmp"; return 1; }
        else
            awk '
                {
                    code = $0; cmt = ""
                    idx = index($0, "#")
                    if (idx > 0) { code = substr($0, 1, idx - 1); cmt = substr($0, idx) }
                    if (!done && code ~ /^[[:space:]]*events[[:space:]]*\{/) {
                        sub(/events[[:space:]]*\{/, "&\n    worker_connections 16384;", code)
                        done = 1
                    }
                    print code cmt
                }
            ' "$conf" > "$tmp" || { rm -f "$tmp"; return 1; }
        fi
        chmod --reference="$conf" "$tmp" 2>/dev/null || chmod 644 "$tmp" 2>/dev/null || true
        mv -f "$tmp" "$conf" || { rm -f "$tmp"; return 1; }
    fi
    if ! awk '{ line=$0; sub(/#.*/, "", line); if (line ~ /(^|[[:space:]{;])worker_rlimit_nofile[[:space:]]+[0-9]+/) { f=1; exit } } END { exit !f }' "$conf"; then
        tmp=$(mktemp "${conf}.XXXXXX") || return 1
        awk '
            {
                code = $0; sub(/#.*/, "", code)
                print $0
                if (!done && code ~ /^[[:space:]]*worker_processes[^;]*;/) {
                    print "worker_rlimit_nofile 65535;"
                    done = 1
                }
            }
        ' "$conf" > "$tmp" || { rm -f "$tmp"; return 1; }
        chmod --reference="$conf" "$tmp" 2>/dev/null || chmod 644 "$tmp" 2>/dev/null || true
        mv -f "$tmp" "$conf" || { rm -f "$tmp"; return 1; }
    fi
}

# Состояние map_hash_bucket_size в stream-контексте nginx (nginx.conf + stream-conf.d/*.conf,
# кроме исключённого файла $2). Возвращает:
#   0 — уже задано значение >= $req (писать нечего)
#   2 — уже задано значение < $req (на stdout печатает путь к файлу; ДУБЛИКАТ писать нельзя!)
#   1 — директива отсутствует (можно писать в наш stream-конфиг)
_web_front_stream_map_bucket_state() {
    local req="${1:-128}" exclude="${2:-$WEB_FRONT_STREAM_CONF}"
    local main_conf="${NGINX_MAIN_CONF:-/etc/nginx/nginx.conf}"
    local stream_dir; stream_dir=$(dirname "${exclude:-$WEB_FRONT_STREAM_CONF}")
    local f cur=""
    if [ -f "$main_conf" ]; then
        cur=$(awk '
            {
                line = $0; sub(/#.*/, "", line)
                if (!in_stream && line ~ /(^|[[:space:];}])stream[[:space:]]*\{/) {
                    in_stream = 1
                    depth = 0
                }
                if (in_stream) {
                    if (match(line, /(^|[[:space:];}])map_hash_bucket_size[[:space:]]+[0-9]+/)) {
                        val = substr(line, RSTART, RLENGTH)
                        sub(/^.*map_hash_bucket_size[[:space:]]+/, "", val)
                        if (val != "") { print val; exit }
                    }
                    depth += gsub(/\{/, "{", line) - gsub(/\}/, "}", line)
                    if (depth <= 0) in_stream = 0
                }
            }
        ' "$main_conf")
        if [ -n "$cur" ]; then
            if [ "$cur" -ge "$req" ] 2>/dev/null; then
                return 0
            fi
            printf '%s\n' "$main_conf"
            return 2
        fi
    fi
    for f in "$stream_dir"/*.conf; do
        [ -f "$f" ] || continue
        [ "$f" = "$exclude" ] && continue
        cur=$(awk '
            {
                line = $0; sub(/#.*/, "", line)
                if (match(line, /(^|[[:space:];}])map_hash_bucket_size[[:space:]]+[0-9]+/)) {
                    val = substr(line, RSTART, RLENGTH)
                    sub(/^.*map_hash_bucket_size[[:space:]]+/, "", val)
                    if (val != "") { print val; exit }
                }
            }
        ' "$f")
        if [ -n "$cur" ]; then
            if [ "$cur" -ge "$req" ] 2>/dev/null; then
                return 0
            fi
            printf '%s\n' "$f"
            return 2
        fi
    done
    return 1
}

_web_front_raise_stream_map_bucket() {
    local main_conf="$1" req="$2" tmp
    [ -f "$main_conf" ] && [[ "$req" =~ ^[0-9]+$ ]] || return 1
    tmp=$(mktemp "${main_conf}.XXXXXX" 2>/dev/null) || return 1
    awk -v req="$req" '
        {
            code = $0; cmt = ""
            idx = index($0, "#")
            if (idx > 0) { code = substr($0, 1, idx - 1); cmt = substr($0, idx) }
            if (!in_stream && code ~ /(^|[[:space:];}])stream[[:space:]]*\{/) {
                in_stream = 1
                depth = 0
            }
            if (in_stream) {
                if (!done && code ~ /(^|[[:space:];}])map_hash_bucket_size[[:space:]]+[0-9]+[[:space:]]*;/) {
                    sub(/map_hash_bucket_size[[:space:]]+[0-9]+[[:space:]]*;/, "map_hash_bucket_size " req ";", code)
                    done = 1
                }
                c2 = code
                depth += gsub(/\{/, "{", c2) - gsub(/\}/, "}", c2)
                if (depth <= 0) in_stream = 0
            }
            print code cmt
        }
    ' "$main_conf" > "$tmp" || { rm -f "$tmp"; return 1; }
    chmod --reference="$main_conf" "$tmp" 2>/dev/null || chmod 644 "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$main_conf" || { rm -f "$tmp"; return 1; }
}

_web_front_stream_has_map_bucket() {
    _web_front_stream_map_bucket_state "${1:-128}" "${2:-$WEB_FRONT_STREAM_CONF}" >/dev/null
}

web_front_write_stream_config() {
    local web_host="$1"
    [ -n "$web_host" ] || return 1
    if ! _website_valid_domain "$web_host"; then
        log_error "Некорректное имя WEB для nginx stream: $web_host"
        return 1
    fi
    type shared443_install_stream_module >/dev/null 2>&1 \
        || source "$(dirname "${BASH_SOURCE[0]}")/shared443.sh" 2>/dev/null
    # Общий 443 с 3x-ui держит свой stream-сервер на том же порту — двух быть не может
    if [ -f "${SHARED443_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-shared443.conf}" ]; then
        log_error "WEB на отдельном имени несовместим с общим 443 (shared-443) — сначала снимите его"
        return 1
    fi
    shared443_install_stream_module || { log_error "nginx stream (ssl_preread) недоступен"; return 1; }
    # include уже есть в файлах — nginx -T не нужен: он падает на любом битом
    # конфиге, и вывод «include нет» отказывал в разводке на ровном месте.
    # awk вместо sed|grep -q исключает SIGPIPE (rc=141) под set -o pipefail.
    local _ng_main="${NGINX_MAIN_CONF:-/etc/nginx/nginx.conf}"
    local _stream_dir; _stream_dir=$(dirname "$WEB_FRONT_STREAM_CONF")
    local _has_inc=0
    if [ -f "$_ng_main" ] && awk -v pat="${_stream_dir}/*.conf" '{ sub(/#.*/, ""); if (index($0, pat) > 0) f=1 } END { exit !f }' "$_ng_main" 2>/dev/null; then
        _has_inc=1
    elif [ -d /etc/nginx/conf.d ]; then
        local _cf
        for _cf in /etc/nginx/conf.d/*.conf; do
            [ -f "$_cf" ] || continue
            if awk -v pat="${_stream_dir}/*.conf" '{ sub(/#.*/, ""); if (index($0, pat) > 0) f=1 } END { exit !f }' "$_cf" 2>/dev/null; then
                _has_inc=1; break
            fi
        done
    fi
    if [ "$_has_inc" != "1" ]; then
        SHARED443_STREAM_CONF="${WEB_FRONT_STREAM_CONF}" shared443_ensure_nginx_include || return 1
    fi
    web_front_tune_nginx_limits || return 1
    mkdir -p "$(dirname "$WEB_FRONT_STREAM_CONF")"
    local _bsize=128
    [ "${#web_host}" -gt 96 ] && _bsize=256
    [ "${#web_host}" -gt 200 ] && _bsize=512
    local _bucket_line="" _mb_file="" _mb_rc=0
    _mb_file=$(_web_front_stream_map_bucket_state "$_bsize" "$WEB_FRONT_STREAM_CONF") || _mb_rc=$?
    if [ "$_mb_rc" = "1" ]; then
        _bucket_line="map_hash_bucket_size ${_bsize};"$'\n'
    elif [ "$_mb_rc" = "2" ]; then
        # Уже есть map_hash_bucket_size < _bsize: дубликат в stream-conf.d вызовет
        # [emerg] "map_hash_bucket_size" directive is duplicate. Повышаем на месте в nginx.conf
        # или предупреждаем (но дубликат не пишем никогда).
        if [ "$_mb_file" = "$_ng_main" ]; then
            _web_front_raise_stream_map_bucket "$_ng_main" "$_bsize" \
                || log_warning "stream {} в ${_ng_main} задаёт map_hash_bucket_size меньше ${_bsize}; увеличьте вручную"
        else
            log_warning "В ${_mb_file} уже задан map_hash_bucket_size меньше ${_bsize}; дубликат не добавлен"
        fi
    fi
    local _tmp_stream
    _tmp_stream=$(mktemp "${WEB_FRONT_STREAM_CONF}.XXXXXX") || return 1
    cat > "$_tmp_stream" << EOSTREAM
# goTelegram Pro: разводка 443 по имени. Имя WEB (${web_host}) — в nginx мимо ядра,
# всё остальное (обычные ссылки, сайт, сканеры) — в telemt с PROXY-заголовком.
${_bucket_line}map \$ssl_preread_server_name \$gotelegram_web_front {
    hostnames;
    ${web_host} 127.0.0.1:${WEB_FRONT_TLS_PORT:-8445};
    default 127.0.0.1:${WEB_FRONT_TELEMT_PORT:-7443};
}

server {
    # so_keepalive — как у ядра на его клиентских сокетах (client_keepalive = 15):
    # без него простаивающее соединение умирало в NAT телефона примерно за
    # 5 минут, телефон об этом не знал, и сообщение уходило в пустоту, пока
    # прокси не переключат руками. 4 пробы по 15 с — мёртвое видно за минуту.
    listen 0.0.0.0:443 backlog=4096 so_keepalive=15s:15s:4;
    ssl_preread on;
    proxy_pass \$gotelegram_web_front;
    proxy_protocol on;
    proxy_connect_timeout 5s;
    # MTProto держит соединения долго; закрывает их ядро, это лишь страховка.
    # keepalive — чтобы брошенные клиентом сокеты не висели этот час
    proxy_timeout 1h;
    proxy_socket_keepalive on;
}
EOSTREAM
    chmod 644 "$_tmp_stream" 2>/dev/null || true
    mv -f "$_tmp_stream" "$WEB_FRONT_STREAM_CONF" || { rm -f "$_tmp_stream"; return 1; }
}

web_front_remove_stream_config() {
    [ -f "$WEB_FRONT_STREAM_CONF" ] && rm -f "$WEB_FRONT_STREAM_CONF"
    return 0
}

_web_front_nginx_on_443() { ss -ltnpH '( sport = :443 )' 2>/dev/null | grep -q nginx; }

# Порт 443 держит либо ядро, либо nginx stream. Перед (пере)запуском ядра
# приводим nginx к конфигу ядра и соблюдаем порядок: при разводке сначала
# ядро отпускает 443, потом nginx его занимает; без разводки — наоборот.
# Зовут start_telemt/restart_telemt: через них идут все смены режима (WEB
# вкл/выкл, имя WEB, переход в Lite, смена ядра, восстановление бекапа).
_website_valid_domain() {
    local d="${1:-}"
    [ -n "$d" ] || return 1
    if type validate_domain >/dev/null 2>&1; then
        validate_domain "$d"
        return $?
    fi
    [[ "$d" =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$ ]]
}

_website_escape_sed_pipe() {
    printf '%s' "$1" | sed 's/[&|\\]/\\&/g'
}

web_front_sync_before_restart() {
    type web_front_in_core >/dev/null 2>&1 || return 0
    local svc="${TELEMT_SERVICE:-telemt}" _nt_err="" i
    if web_front_in_core; then
        local _wrote_stream=0
        if [ ! -f "$WEB_FRONT_STREAM_CONF" ]; then
            web_front_write_stream_config "$(web_vhost_host)" || return 1
            _wrote_stream=1
        fi
        _web_front_nginx_on_443 && return 0
        # Проверяем nginx -t ДО остановки telemt: иначе при битом конфиге telemt остался бы выключен.
        if ! _nt_err=$(nginx -t 2>&1); then
            [ "$_wrote_stream" = "1" ] && web_front_remove_stream_config
            log_error "nginx -t не прошёл — разводка 443 не применена: $(printf '%s' "$_nt_err" | tail -n 3 | tr '\n' ' ')"
            return 1
        fi
        # Старое ядро ещё на 0.0.0.0:443 — отпускаем порт до перезагрузки nginx
        ss -ltnpH '( sport = :443 )' 2>/dev/null | grep -q telemt && systemctl stop "$svc" 2>/dev/null
        systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null
        for i in 1 2 3 4 5 6 7 8 9 10; do _web_front_nginx_on_443 && return 0; sleep 0.5; done
        log_error "nginx не занял порт 443 для разводки по имени"
        return 1
    fi
    # Если активен shared-443, порт 443 намеренно держит nginx stream (не снимаем).
    if type shared443_is_active >/dev/null 2>&1 && shared443_is_active; then
        return 0
    fi
    if [ -f "$WEB_FRONT_STREAM_CONF" ]; then
        web_front_remove_stream_config
        if ! _nt_err=$(nginx -t 2>&1); then
            log_error "nginx -t не прошёл после снятия разводки 443: $(printf '%s' "$_nt_err" | tail -n 3 | tr '\n' ' ')"
            return 1
        fi
        systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
    fi
    # Даже если файл уже удалён generate_nginx_config перед асинхронным reload,
    # ждём освобождения :443 воркерами nginx до старта telemt.
    for i in 1 2 3 4 5 6 7 8 9 10; do _web_front_nginx_on_443 || return 0; sleep 0.5; done
    log_error "nginx не освободил порт 443 за 5 с"
    return 1
}

# ── Версии TLS сайта (ssl_protocols) ─────────────────────────────────────────
# 29.10.2026: домашний провайдер владельца периодически резал весь 443 на ~7 мин,
# пока nginx предлагал TLSv1.3; с ручным «ssl_protocols TLSv1.2;» окон не было
# 5 ч 46 мин, а обновление 2.10.54 перегенерировало nginx и вернуло 1.3. Выбор
# живёт в config.json (tls_protocols) и переживает обновление, смену имени WEB и
# перевыпуск сертификата. С 2.10.61 умолчание — «TLSv1.2» (решение владельца:
# всем 1.2): нет ключа или он мусорный — 1.2; 1.3 возвращает только явное
# «TLSv1.2 TLSv1.3» из меню или --action. Разовый перевод уже настроенных
# серверов при обновлении — nginx_tls_force12_once (пометка tls12_forced).
# В nginx попадает только одна из двух строк-литералов, сырое значение — никогда.
nginx_tls_protocols() {
    local v shown
    v=$(config_get tls_protocols 2>/dev/null) || v=""
    # пробелы по краям — не ошибка: «TLSv1.2 TLSv1.3 » — это 1.2+1.3, не мусор
    v="${v#"${v%%[![:space:]]*}"}"; v="${v%"${v##*[![:space:]]}"}"
    case "$v" in
        ""|"TLSv1.2")          echo "TLSv1.2" ;;
        "TLSv1.2 TLSv1.3")     echo "TLSv1.2 TLSv1.3" ;;
        *)
            # значение в сообщение — без переводов строк и управляющих символов
            shown=$(printf '%s' "$v" | tr -c '[:alnum:]. ;/_-' '?' | cut -c1-40)
            log_warning "config.json: tls_protocols «${shown}» недопустимо (можно «TLSv1.2» или «TLSv1.2 TLSv1.3») — беру TLSv1.2"
            type log_to_file >/dev/null 2>&1 \
                && log_to_file "nginx_tls: invalid tls_protocols in config.json, using default TLSv1.2"
            echo "TLSv1.2" ;;
    esac
}

# Запись ключа в config.json: temp рядом с целью + mv (читатели не увидят
# обрезанный файл), права 600. Нет файла или он не JSON-объект — отказ.
_nginx_tls_cfg_set() {
    local cfg="${GOTELEGRAM_CONFIG:-/opt/gotelegram/config.json}" tmp now
    [ -f "$cfg" ] && command -v jq >/dev/null 2>&1 || return 1
    tmp=$(mktemp "${cfg}.XXXXXX" 2>/dev/null) || return 1
    now=$(date -Iseconds 2>/dev/null || date +%s)
    if jq --arg v "$1" --arg t "$now" '.tls_protocols = $v | .updated_at = $t' "$cfg" > "$tmp" 2>/dev/null; then
        chmod 600 "$tmp" 2>/dev/null
        mv -f "$tmp" "$cfg" 2>/dev/null && return 0
    fi
    rm -f "$tmp"
    return 1
}

# Действующий конфиг сайта — тот, что читает nginx (см. nginx_tls_adopt_manual).
_nginx_tls_live_conf() {
    if [ -e "$NGINX_SITE_LINK" ]; then printf '%s' "$NGINX_SITE_LINK"; else printf '%s' "$NGINX_SITE_CONF"; fi
}

# Все директивы ssl_protocols действующего конфига — ровно «ssl_protocols $1;»,
# каждая одна на своей строке, и их не меньше одной. $1 — один из двух литералов.
# Комментарий (#…) отбрасывается. Директиву ищем не только в начале строки, но
# и после другой («ssl_session_tickets off; ssl_protocols …»): строка с ней
# обязана целиком совпасть с точным шаблоном, иначе ответ «нет». Края строки
# окаймлены пробелами — так начало и конец тоже граница директивы без «(^|…)»,
# который понимают не все awk (mawk, BSD awk, gawk).
_nginx_tls_live_all() {
    local live
    case "${1:-}" in "TLSv1.2"|"TLSv1.2 TLSv1.3") ;; *) return 1 ;; esac
    live=$(_nginx_tls_live_conf)
    [ -f "$live" ] || return 1
    awk -v want="$1" '
        BEGIN {
            v = (want == "TLSv1.2") ? "TLSv1[.]2" : "TLSv1[.]2[ \t]+TLSv1[.]3"
            exact = "^[ \t]*ssl_protocols[ \t]+" v "[ \t]*;[ \t\r]*$"
        }
        {
            sub(/#.*/, "")
            if ((" " $0 " ") ~ /[;{ \t]ssl_protocols[ \t;\r]/) { n++; if ($0 ~ exact) ok++ }
        }
        END { exit !(n > 0 && n == ok) }' "$live" 2>/dev/null
}

# Ручная фиксация: ключа tls_protocols нет, а в действующем конфиге nginx ВСЕ
# строки ssl_protocols — ровно «TLSv1.2;». Переносим выбор в config.json ДО
# перезаписи файла. Смесь, 1.2+1.3, ни одной строки (временный конфиг до SSL),
# нет файла — ничего. Действующий — тот, что читает nginx: sites-enabled (обычно
# симлинк на sites-available; `sed -i` по пути из sites-enabled заменяет симлинк
# обычным файлом — тогда действует он). rc 0 — фиксация найдена: брать TLSv1.2,
# даже если записать в config.json не вышло.
# С умолчанием 1.2 (2.10.61) итог тот же, что без ключа; явный ключ сохраняет 1.2
# и при откате на версию с умолчанием 1.2+1.3 (2.10.57–2.10.60). Удаление ключа
# 1.3 не возвращает — для этого меню и --action пишут явное «TLSv1.2 TLSv1.3».
nginx_tls_adopt_manual() {
    config_get tls_protocols >/dev/null 2>&1 && return 1
    local live; live=$(_nginx_tls_live_conf)
    _nginx_tls_live_all "TLSv1.2" || return 1
    if _nginx_tls_cfg_set "TLSv1.2"; then
        log_info "TLS: в nginx вручную стоял только TLSv1.2 — сохранил в config.json (tls_protocols), обновления его не сбросят"
        type log_to_file >/dev/null 2>&1 \
            && log_to_file "nginx_tls: manual 'ssl_protocols TLSv1.2;' in $live, saved tls_protocols=TLSv1.2 to config.json"
    else
        log_warning "TLS: в nginx вручную стоит только TLSv1.2 — оставляю, но записать в config.json не удалось"
        type log_to_file >/dev/null 2>&1 \
            && log_to_file "nginx_tls: manual 'ssl_protocols TLSv1.2;' in $live, kept; failed to save to config.json"
    fi
    return 0
}

# ── Переключатель версий TLS (SSH-меню, бот, панель) ────────────────────────
# Значение из бота/панели (--value=) → литерал ключа. Только «1.2» и «1.2+1.3»;
# всё остальное — отказ (rc 1) без вывода.
nginx_tls_cli_value() {
    case "${1-}" in
        "1.2")     echo "TLSv1.2" ;;
        "1.2+1.3") echo "TLSv1.2 TLSv1.3" ;;
        *) return 1 ;;
    esac
}
# Обратно: литерал → значение для --value (его же показывают бот и панель).
nginx_tls_cli_name() { if [ "${1-}" = "TLSv1.2" ]; then echo "1.2"; else echo "1.2+1.3"; fi; }
# Пункт экрана SSH-меню → литерал ключа: 1 — 1.2+1.3, 2 — только 1.2 (по умолчанию
# с 2.10.61). Номера и значения --value не менять: --value — API для будущих
# кнопок бота и панели (сейчас они tls-protocols не вызывают).
nginx_tls_menu_value() {
    case "${1-}" in
        1) echo "TLSv1.2 TLSv1.3" ;;
        2) echo "TLSv1.2" ;;
        *) return 1 ;;
    esac
}

# Что действует сейчас: ключ config.json; без ключа — что отдаёт nginx: хоть одна
# незакомментированная ssl_protocols с TLSv1.3 (настроено до 2.10.61, а перевод
# не прошёл, или смесь после ручной правки) — 1.2+1.3, пока его не сменит
# перегенерация; иначе (везде 1.2, нет директив или файла) — умолчание TLSv1.2.
# Ничего не пишет и не предупреждает (зовётся на каждой отрисовке меню).
nginx_tls_current() {
    if config_get tls_protocols >/dev/null 2>&1; then
        # о мусоре в ключе предупреждает генератор; здесь — ни stderr, ни журнала
        ( log_to_file() { :; }; nginx_tls_protocols ) 2>/dev/null
    elif sed 's/#.*//' "$(_nginx_tls_live_conf)" 2>/dev/null \
            | grep -qE '(^|[;{[:space:]])ssl_protocols[[:space:]][^;]*TLSv1[.]3'; then
        echo "TLSv1.2 TLSv1.3"
    else echo "TLSv1.2"; fi
}

# Почему переключать нечего: «mode» — не Pro (Lite: своего сайта и nginx нет),
# «no_site» — Pro, но нет домена или действующего конфига с сертификатом
# (установка не дошла, временный конфиг до выпуска SSL). Пусто — можно.
nginx_tls_blocker() {
    if [ "$(config_get mode 2>/dev/null || echo lite)" != "pro" ]; then echo mode; return 0; fi
    if [ -z "$(config_get domain 2>/dev/null)" ] \
       || ! grep -qE '^[[:space:]]*ssl_certificate[[:space:]]' "$(_nginx_tls_live_conf)" 2>/dev/null; then
        echo no_site
    fi
    return 0
}

# Снимок файлов до перегенерации: файл и симлинк — как есть (cp -P), отсутствие —
# пометкой. restore возвращает ровно прежнее состояние (лишний файл удаляется).
# Ни копии, ни пометки (снимок удалён или повреждён) — живой файл не трогаем, rc 1:
# иначе rm без cp оставил бы nginx без конфига.
_nginx_tls_snap() {
    local op="$1" dir="$2" f i=0 rc=0
    shift 2
    for f in "$@"; do
        i=$((i + 1))
        case "$op" in
            save)
                if [ -e "$f" ] || [ -L "$f" ]; then cp -P -p "$f" "$dir/$i" 2>/dev/null || rc=1
                else : > "$dir/$i.none" || rc=1; fi ;;
            restore)
                if [ -e "$dir/$i.none" ]; then rm -f "$f" 2>/dev/null
                elif [ -e "$dir/$i" ] || [ -L "$dir/$i" ]; then
                    rm -f "$f" 2>/dev/null; cp -P -p "$dir/$i" "$f" 2>/dev/null || rc=1
                else rc=1; fi ;;
        esac
    done
    return $rc
}

# Вернуть tls_protocols и updated_at (его тоже меняет _nginx_tls_cfg_set) как
# были: $1 — объект JSON с их прежними значениями (jq -c); ключа в объекте нет —
# его не было, удалить. Остальные поля config.json не трогаем: их мог поменять
# кто-то другой, пока шла проверка nginx.
_nginx_tls_cfg_restore() {
    local cfg="${GOTELEGRAM_CONFIG:-/opt/gotelegram/config.json}" tmp ok=0
    [ -f "$cfg" ] && [ -n "${1-}" ] && command -v jq >/dev/null 2>&1 || return 1
    tmp=$(mktemp "${cfg}.XXXXXX" 2>/dev/null) || return 1
    jq --argjson o "$1" 'reduce ("tls_protocols", "updated_at") as $k (.;
        if ($o | has($k)) then .[$k] = $o[$k] else del(.[$k]) end)' "$cfg" > "$tmp" 2>/dev/null && ok=1
    if [ "$ok" = 1 ]; then
        chmod 600 "$tmp" 2>/dev/null
        mv -f "$tmp" "$cfg" 2>/dev/null && return 0
    fi
    rm -f "$tmp"
    return 1
}

# Переключить версии TLS сайта и WEB. $1 — литерал ключа. Путь тот же, что у
# мини-аппа и имени WEB: ключ → generate_nginx_config → nginx -t → reload. Любой
# сбой возвращает прежний ключ и прежние файлы nginx (сайт, симлинк, разводка
# 443). telemt не трогаем: TLS сайта и WEB завершает nginx, reload соединения не рвёт.
# restart не делаем никогда: при WEB на отдельном имени 443 держит nginx stream,
# и restart оборвал бы все соединения. reload не прошёл, а nginx жив — откат;
# nginx стоял — start (рвать нечего).
# rc: 0 — применено; 9 — nginx уже так, его не трогали (ключ дописывается, если
# его не было или он с мусором); 2 — здесь не используется (причина —
# nginx_tls_blocker); 4 — недопустимое значение; 5 — не записался config.json;
# 6 — конфиг nginx не собрался или не прошёл проверку; 7 — nginx не перечитал
# конфиг; 8 — сбой и откат не удался (снимок файлов nginx оставлен, путь — в журнале).
nginx_tls_set() {
    if type gt_with_config_lock >/dev/null 2>&1; then gt_with_config_lock _nginx_tls_set_locked "$@"
    else _nginx_tls_set_locked "$@"; fi
}

_nginx_tls_set_locked() {
    local want="${1-}" cfg="${GOTELEGRAM_CONFIG:-/opt/gotelegram/config.json}" raw old snap rc=0 bad="" how="reloaded"
    case "$want" in "TLSv1.2"|"TLSv1.2 TLSv1.3") ;; *) return 4 ;; esac
    [ -z "$(nginx_tls_blocker)" ] || return 2
    raw=$(config_get tls_protocols 2>/dev/null) || raw=""
    # Во всех ssl_protocols nginx уже так: перегенерация и reload не нужны. Ключ —
    # ровно выбранный (явный выбор переживает обновление и ручную правку nginx);
    # нет его или он другой — дописываем, nginx не трогаем.
    if _nginx_tls_live_all "$want"; then
        [ "$raw" = "$want" ] || _nginx_tls_cfg_set "$want" || return 5
        return 9
    fi
    local files=("$NGINX_SITE_CONF" "$NGINX_SITE_LINK" "$WEB_FRONT_STREAM_CONF")
    old=$(jq -c 'if type == "object" then with_entries(select(.key == "tls_protocols" or .key == "updated_at"))
        else empty end' "$cfg" 2>/dev/null)
    [ -n "$old" ] || return 5   # без прежних значений откатить было бы нечем
    snap=$(mktemp -d "${TMPDIR:-/tmp}/gt-tls.XXXXXX" 2>/dev/null) || return 5
    if ! _nginx_tls_snap save "$snap" "${files[@]}" || ! _nginx_tls_cfg_set "$want"; then
        rm -rf "$snap"; return 5
    fi
    if ! generate_nginx_config "$(config_get domain 2>/dev/null)" 8443 >/dev/null 2>&1 \
       || ! _nginx_tls_live_all "$want" || ! nginx -t >/dev/null 2>&1; then
        rc=6
    elif ! systemctl reload nginx >/dev/null 2>&1; then
        # жив — работает на прежнем конфиге, его и оставляем (откат); стоял — поднимаем
        if systemctl is-active --quiet nginx 2>/dev/null; then rc=7
        elif systemctl start nginx >/dev/null 2>&1; then how="started"
        else rc=7; fi
    fi
    if [ "$rc" != 0 ]; then
        _nginx_tls_snap restore "$snap" "${files[@]}" || bad="nginx files"
        _nginx_tls_cfg_restore "$old" || bad="${bad:+$bad, }config.json"
        # nginx снова на прежнем конфиге: жив — reload, стоял — start (без restart)
        if [ "$rc" = 7 ] && [ -z "$bad" ] && nginx -t >/dev/null 2>&1; then
            systemctl reload nginx >/dev/null 2>&1 \
                || { systemctl is-active --quiet nginx 2>/dev/null || systemctl start nginx >/dev/null 2>&1; }
        fi
        if [ -n "$bad" ]; then
            type log_to_file >/dev/null 2>&1 \
                && log_to_file "nginx_tls: switch to '$want' failed (rc=$rc), ROLLBACK FAILED ($bad); previous tls_protocols/updated_at: $old; nginx snapshot kept in $snap"
            return 8
        fi
        type log_to_file >/dev/null 2>&1 \
            && log_to_file "nginx_tls: switch to '$want' failed (rc=$rc), previous key and nginx config restored"
    else
        type log_to_file >/dev/null 2>&1 && log_to_file "nginx_tls: switched to '$want' (nginx $how, telemt untouched)"
    fi
    rm -rf "$snap"
    return $rc
}

# ── Разовый перевод на TLS 1.2 при обновлении (2.10.61) ─────────────────────
# Решение владельца: всем — только TLS 1.2 (у части провайдеров, например МТС,
# при TLS 1.3 порт 443 периодически пропадал целиком на 4–8 минут). Один раз на
# установку; пометка — ключ tls12_forced в config.json. Без пометки ставим
# tls_protocols=TLSv1.2 — и поверх явного выбора 1.2+1.3 — и применяем к nginx
# (сайт и WEB) тем же nginx_tls_set, что меню: nginx -t, reload, при сбое —
# прежние файлы nginx и ключ. С пометкой ничего не трогаем: кто вернул 1.2+1.3
# через меню, остаётся на нём. Сбой — пометки нет; повтор — при обновлении до
# следующей версии (миграция идёт раз на версию: версия в config.json пишется и
# при сбое). Новая установка пишет ключ и пометку сразу (save_gotelegram_config).
# Итог — в NGINX_TLS_FORCE_STATE:
#   done     — пометка уже была, ничего не делали;
#   quiet    — пометка поставлена молча: Lite (своего nginx нет) или уже было 1.2;
#   switched — было 1.2+1.3 (в ключе или в nginx — сейчас или до миграции), стало 1.2 — сообщить;
#   failed   — не применилось, пометки нет; NGINX_TLS_FORCE_RC — код nginx_tls_set
#              или своей проверки nginx при rc 9 (5 — не записался config.json,
#              6 — nginx -t, 7 — reload, 8 — не удался откат);
#   пусто    — config.json нет или это не объект JSON: делать нечего.
NGINX_TLS_FORCE_MARK="2.10.61"
# shellcheck disable=SC2034  # NGINX_TLS_FORCE_STATE/RC читает tls12_force_on_upgrade (install.sh)
nginx_tls_force12_once() {
    NGINX_TLS_FORCE_STATE=""; NGINX_TLS_FORCE_RC=0
    if type gt_with_config_lock >/dev/null 2>&1; then gt_with_config_lock _nginx_tls_force12_locked
    else _nginx_tls_force12_locked; fi
    return 0
}

# Было ли уже 1.2: ключ (или его отсутствие — тогда то, что отдаёт nginx) даёт
# 1.2, и, если сайт есть, все ssl_protocols nginx — ровно TLSv1.2.
_nginx_tls_force12_was12() {
    [ "$(nginx_tls_current)" = "TLSv1.2" ] || return 1
    [ -n "$(nginx_tls_blocker)" ] && return 0
    _nginx_tls_live_all "TLSv1.2"
}

# Снимок «было 1.2» в начале миграции, до любых её правок. Миграция может
# перегенерировать nginx раньше перевода (WEB: схема nginx вслед за config.toml),
# и без ключа (установки до 2.10.58) новое умолчание молча дало бы 1.2 — перевод
# решил бы «уже было 1.2» и промолчал. NGINX_TLS_FORCE_WAS12: 1 — было, 0 — нет.
nginx_tls_force12_probe() {
    NGINX_TLS_FORCE_WAS12=0
    _nginx_tls_force12_was12 && NGINX_TLS_FORCE_WAS12=1
    return 0
}

# Пометка, а с $1 = key — заодно tls_protocols=TLSv1.2, одной записью: temp рядом
# с целью + mv, права 600 (как _nginx_tls_cfg_set). Не объект JSON — отказ.
_nginx_tls_force_mark() {
    local cfg="${GOTELEGRAM_CONFIG:-/opt/gotelegram/config.json}" tmp now f
    # shellcheck disable=SC2016  # $m и $t — переменные jq
    f='.tls12_forced = $m | .updated_at = $t'
    # shellcheck disable=SC2016
    [ "${1-}" = key ] && f='.tls_protocols = "TLSv1.2" | .tls12_forced = $m | .updated_at = $t'
    [ -f "$cfg" ] && command -v jq >/dev/null 2>&1 || return 1
    tmp=$(mktemp "${cfg}.XXXXXX" 2>/dev/null) || return 1
    now=$(date -Iseconds 2>/dev/null || date +%s)
    if jq --arg m "$NGINX_TLS_FORCE_MARK" --arg t "$now" "if type == \"object\" then $f else error end" \
          "$cfg" > "$tmp" 2>/dev/null; then
        chmod 600 "$tmp" 2>/dev/null
        mv -f "$tmp" "$cfg" 2>/dev/null && return 0
    fi
    rm -f "$tmp"
    return 1
}

# shellcheck disable=SC2034  # NGINX_TLS_FORCE_STATE/RC читает tls12_force_on_upgrade (install.sh)
_nginx_tls_force12_locked() {
    local cfg="${GOTELEGRAM_CONFIG:-/opt/gotelegram/config.json}" blk was12=0 rc=0 lg=":" old
    type log_to_file >/dev/null 2>&1 && lg=log_to_file
    jq -e 'type == "object"' "$cfg" >/dev/null 2>&1 || return 0
    if config_get tls12_forced >/dev/null 2>&1; then NGINX_TLS_FORCE_STATE="done"; return 0; fi
    blk=$(nginx_tls_blocker)
    if [ "$blk" = "mode" ]; then
        # Lite: своего сайта и nginx нет — только пометка, без сообщений
        _nginx_tls_force_mark || $lg "nginx_tls: one-time TLSv1.2 (lite): could not write tls12_forced, retry on the next version upgrade"
        NGINX_TLS_FORCE_STATE=quiet; return 0
    fi
    # «Было 1.2» — и сейчас, и по снимку до миграции (nginx_tls_force12_probe):
    # она могла уже перегенерировать nginx с новым умолчанием
    _nginx_tls_force12_was12 && was12=1
    [ "${NGINX_TLS_FORCE_WAS12:-}" = 0 ] && was12=0
    if [ -n "$blk" ]; then
        # Pro без TLS-сайта (нет домена или конфига с сертификатом): применять к
        # nginx нечего — ключ и пометка, сайт возьмёт 1.2 при настройке
        if ! _nginx_tls_force_mark key; then
            $lg "nginx_tls: one-time TLSv1.2 ($blk): could not write config.json, retry on the next version upgrade"
            if [ "$was12" = 1 ]; then NGINX_TLS_FORCE_STATE=quiet
            else NGINX_TLS_FORCE_STATE=failed; NGINX_TLS_FORCE_RC=5; fi
            return 0
        fi
    else
        old=$(jq -c 'with_entries(select(.key == "tls_protocols" or .key == "updated_at"))' "$cfg" 2>/dev/null)
        nginx_tls_set "TLSv1.2"; rc=$?
        # rc 9 — файл nginx уже 1.2, nginx_tls_set его не проверял и не перечитывал.
        # До миграции было не 1.2 — значит, файл переписала она сама (WEB: схема
        # nginx раньше перевода, а её сбой nginx -t/reload глушится), и живой nginx
        # мог остаться на прежнем конфиге с 1.3. Проверяем и перечитываем здесь, как
        # nginx_tls_set: restart никогда, nginx стоял — start. Сбой — ключ как был.
        if [ "$rc" = 9 ] && [ "${NGINX_TLS_FORCE_WAS12:-}" = 0 ]; then
            if ! nginx -t >/dev/null 2>&1; then rc=6
            elif ! systemctl reload nginx >/dev/null 2>&1; then
                if systemctl is-active --quiet nginx 2>/dev/null || ! systemctl start nginx >/dev/null 2>&1; then rc=7; fi
            fi
            [ "$rc" = 9 ] || _nginx_tls_cfg_restore "$old" || rc=8
        fi
        case "$rc" in
            0|9) ;;
            *)  $lg "nginx_tls: one-time switch to TLSv1.2 failed (rc=$rc), tls12_forced not set, retry on the next version upgrade"
                NGINX_TLS_FORCE_STATE=failed; NGINX_TLS_FORCE_RC=$rc; return 0 ;;
        esac
        # 1.2 уже стоит; не записалась пометка — обновление до следующей версии поставит её молча
        _nginx_tls_force_mark || $lg "nginx_tls: TLSv1.2 applied, could not write tls12_forced"
    fi
    if [ "$was12" = 1 ]; then
        NGINX_TLS_FORCE_STATE=quiet
        $lg "nginx_tls: one-time TLSv1.2: already TLSv1.2, marked tls12_forced=$NGINX_TLS_FORCE_MARK"
    else
        NGINX_TLS_FORCE_STATE=switched
        $lg "nginx_tls: one-time switch TLSv1.2 TLSv1.3 -> TLSv1.2 done (tls12_forced=$NGINX_TLS_FORCE_MARK); revert: --action=tls-protocols --value=1.2+1.3"
    fi
    return 0
}

# ── Бэкап и восстановление /etc/nginx/sites-enabled/default ──────────────────
NGINX_DEFAULT_SITE="${NGINX_DEFAULT_SITE:-/etc/nginx/sites-enabled/default}"
NGINX_DEFAULT_BACKUP_DIR="${NGINX_DEFAULT_BACKUP_DIR:-${GOTELEGRAM_DIR:-/opt/gotelegram}/backup}"

_nginx_backup_and_disable_default() {
    local def="${NGINX_DEFAULT_SITE:-/etc/nginx/sites-enabled/default}"
    local bk_dir="${NGINX_DEFAULT_BACKUP_DIR:-${GOTELEGRAM_DIR:-/opt/gotelegram}/backup}"
    [ -L "$def" ] || [ -e "$def" ] || return 0
    mkdir -p "$bk_dir" 2>/dev/null || true
    if [ ! -f "$bk_dir/nginx-default.symlink" ] && [ ! -f "$bk_dir/nginx-default.file" ]; then
        if [ -L "$def" ]; then
            local target
            target=$(readlink "$def" 2>/dev/null || true)
            if [ -n "$target" ]; then
                printf '%s\n' "$target" > "$bk_dir/nginx-default.symlink" 2>/dev/null || true
            fi
        elif [ -f "$def" ]; then
            cp -p "$def" "$bk_dir/nginx-default.file" 2>/dev/null || true
        fi
    fi
    rm -f "$def" 2>/dev/null || true
}

_nginx_port80_free() {
    local raw="" busy=""
    raw=$(ss -H -tlnp 2>/dev/null || true)
    if [ -n "$raw" ]; then
        busy=$(printf '%s\n' "$raw" | awk '!found && length($4)>=3 && substr($4, length($4)-2) == ":80" {print; found=1}')
        [ -n "$busy" ] && return 1
    else
        raw=$(netstat -tlnp 2>/dev/null || true)
        if [ -n "$raw" ]; then
            busy=$(printf '%s\n' "$raw" | awk 'NR>2 && !found && length($4)>=3 && substr($4, length($4)-2) == ":80" {print; found=1}')
            [ -n "$busy" ] && return 1
        fi
    fi
    # Также проверяем остальные активные сайты nginx (если nginx остановлен,
    # но соседний vhost в sites-enabled/ занимает :80).
    local sites_dir f base
    sites_dir=$(dirname "${NGINX_DEFAULT_SITE:-/etc/nginx/sites-enabled/default}")
    if [ -d "$sites_dir" ]; then
        for f in "$sites_dir"/*; do
            [ -e "$f" ] || continue
            base=$(basename "$f")
            case "$base" in default|gotelegram) continue ;; esac
            if awk '{ sub(/#.*/, ""); if ($0 ~ /(^|[[:space:];{])listen[[:space:]]+([^;]*:)?80([[:space:];]|$)/) { found=1; exit } } END { exit !found }' "$f" 2>/dev/null; then
                return 1
            fi
        done
    fi
    return 0
}

_nginx_restore_default_if_port80_free() {
    local def="${NGINX_DEFAULT_SITE:-/etc/nginx/sites-enabled/default}"
    local bk_dir="${NGINX_DEFAULT_BACKUP_DIR:-${GOTELEGRAM_DIR:-/opt/gotelegram}/backup}"
    local bk_sym="$bk_dir/nginx-default.symlink"
    local bk_file="$bk_dir/nginx-default.file"
    [ -f "$bk_sym" ] || [ -f "$bk_file" ] || return 0
    # Не затираем default, если оператор уже восстановил или создал его сам.
    if [ -L "$def" ] || [ -e "$def" ]; then
        return 0
    fi
    if ! _nginx_port80_free; then
        type log_dim >/dev/null 2>&1 && log_dim "Порт 80 занят — восстановление ${def} пропущено (бэкап сохранён в ${bk_dir})"
        return 0
    fi
    mkdir -p "$(dirname "$def")" 2>/dev/null || return 0
    local restored=0
    if [ -f "$bk_sym" ]; then
        local target="" check_target=""
        IFS= read -r target < "$bk_sym" || target=""
        if [ -n "$target" ]; then
            case "$target" in
                /*) check_target="$target" ;;
                *)  check_target="$(dirname "$def")/$target" ;;
            esac
            if [ -e "$check_target" ]; then
                ln -s "$target" "$def" 2>/dev/null && restored=1
            fi
        fi
    elif [ -f "$bk_file" ]; then
        cp -p "$bk_file" "$def" 2>/dev/null && restored=1
    fi
    if [ "$restored" = "1" ]; then
        if command -v nginx >/dev/null 2>&1 && ! nginx -t >/dev/null 2>&1; then
            rm -f "$def" 2>/dev/null || true
            type log_warning >/dev/null 2>&1 && log_warning "Восстановленный ${def} не прошёл nginx -t — откачено"
            return 1
        fi
        rm -f "$bk_sym" "$bk_file" 2>/dev/null || true
        type log_info >/dev/null 2>&1 && log_info "Восстановлен исходный сайт nginx: ${def}"
    fi
    return 0
}

generate_nginx_config() {
    local domain="$1"
    local proxy_port="${2:-443}"
    local use_ssl="${3:-true}"

    if ! _website_valid_domain "$domain"; then
        log_error "Некорректный домен для nginx: ${domain:-<пусто>}"
        return 1
    fi
    if ! [[ "$proxy_port" =~ ^[1-9][0-9]*$ ]] || [ "$proxy_port" -lt 1 ] || [ "$proxy_port" -gt 65535 ]; then
        log_error "Некорректный порт для nginx: $proxy_port"
        return 1
    fi

    mkdir -p /etc/nginx/sites-available /etc/nginx/sites-enabled

    # Версии TLS — до перезаписи файла: ручная фиксация TLSv1.2 сначала
    # переносится в config.json (см. nginx_tls_protocols).
    local tls_protocols
    if nginx_tls_adopt_manual; then tls_protocols="TLSv1.2"; else tls_protocols=$(nginx_tls_protocols); fi

    # WEB-прокси меняет схему: TLS остаётся здесь, но весь vhost уходит в
    # telemt, а прежний сайт становится decoy на внутреннем порту.
    # Источник правды — уже сгенерированный конфиг ядра: если в нём есть
    # WEB-listener, telemt шлёт PROXY-заголовок, и nginx обязан его ждать; если
    # нет — не обязан. Два генератора с разными условиями расходились.
    local tcfg="${TELEMT_CONFIG_READ:-${TELEMT_CONFIG:-/etc/telemt/config.toml}}"
    local web_on=0
    if [ -f "$tcfg" ] && grep -q '^transport = "web"' "$tcfg" 2>/dev/null; then
        web_on=1
    elif [ ! -f "$tcfg" ] \
         && type telemt_web_active >/dev/null 2>&1 && telemt_web_active 2>/dev/null \
         && [ "$(config_get mode 2>/dev/null || echo lite)" = "pro" ]; then
        web_on=1
    fi
    # WEB на отдельном имени — тоже по факту конфига ядра: главный listener за
    # nginx stream. Тогда WEB-блок слушает свой порт под своим именем, а
    # основной домен становится обычным сайтом (см. «Отдельное имя для WEB»).
    local front=0 web_host="" acme_names="$domain" cfg_wh=""
    if [ "$web_on" = "1" ] && type web_front_in_core >/dev/null 2>&1 && web_front_in_core "$tcfg"; then
        web_host=$(web_vhost_host "$tcfg" 2>/dev/null)
        [ -n "$web_host" ] && [ "$web_host" != "$domain" ] && front=1
    fi
    # Имя WEB слушает и порт 80 (ACME для сертификата с двумя именами) — ещё до
    # того, как разводка включена: выпуск идёт раньше переключения.
    type telemt_web_host >/dev/null 2>&1 && cfg_wh=$(telemt_web_host 2>/dev/null)
    # Новое имя до записи в config.json (web_set_host: сначала сертификат)
    [ -n "${WEB_HOST_PENDING:-}" ] && cfg_wh="$WEB_HOST_PENDING"
    if [ -n "$web_host" ] && ! _website_valid_domain "$web_host"; then
        log_warning "Некорректный web_host проигнорирован: $web_host"
        web_host=""; front=0
    fi
    if [ -n "$cfg_wh" ] && ! _website_valid_domain "$cfg_wh"; then
        log_warning "Некорректный cfg_wh проигнорирован: $cfg_wh"
        cfg_wh=""
    fi
    [ -n "$cfg_wh" ] && [ "$cfg_wh" != "$domain" ] && acme_names="$domain $cfg_wh"
    [ "$front" = "1" ] && [ "$web_host" != "$cfg_wh" ] && acme_names="$acme_names $web_host"

    cat > "$NGINX_SITE_CONF" << 'EONGINX'
# GoTelegram v2.5.0 — nginx config
# Pro: nginx на 127.0.0.1:8443 (внутренний), telemt на 0.0.0.0:443 (внешний)
# Обычный браузер → :443 → telemt → 127.0.0.1:8443 → nginx (сайт)

server {
    listen 80;
    listen [::]:80;
    server_name ACME_NAMES_PLACEHOLDER;

    # Let's Encrypt ACME challenge
    location /.well-known/acme-challenge/ {
        root /var/www/certbot;
        allow all;
    }

    # Редирект на HTTPS
    location / {
        # на то же имя, на которое пришли: $server_name — всегда первое имя блока
        # (основной домен), и http://www-имя уводило бы на домен без www
        return 301 https://$host$request_uri;
    }
}

EONGINX
    if [ "$web_on" = "1" ]; then
        # Общие куски: сертификат и тело сайта (заголовки, мини-апп, статика) —
        # сайт живёт и в decoy, и (при отдельном имени WEB) на основном домене.
        local ssl_block site_body
        ssl_block=$(cat << 'EOSSL'
    ssl_certificate /etc/letsencrypt/live/DOMAIN_PLACEHOLDER/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/DOMAIN_PLACEHOLDER/privkey.pem;
    ssl_protocols TLS_PROTOCOLS_PLACEHOLDER;
    ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;
    ssl_stapling on;
    ssl_stapling_verify on;
EOSSL
)
        site_body=$(cat << 'EOBODY'
    # Security headers
    add_header Strict-Transport-Security "max-age=63072000; includeSubDomains; preload" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;

    # ── Telegram Mini App (если включён) ─────────────────────────────────────
    # Отдаём панель управления с СОБСТВЕННОГО домена по секретному пути, а не
    # через сторонний туннель: чужой хост живёт своей жизнью и однажды просто
    # перестаёт резолвиться. Путь неугадываемый, но главная защита — проверка
    # подписи Telegram на стороне панели (см. verify_telegram_init_data).
    # X-Frame-Options здесь снимаем: Telegram Web показывает мини-апп в iframe.
    # Модификатор ^~ обязателен: ниже есть regex-локация кеширования статики
    # (\.(js|css|png|…)$), а regex в nginx приоритетнее префиксных — без ^~ она
    # перехватывала /<путь>/app.js и искала файл в корне сайта, отдавая 404.
    # Панель при этом грузилась, но без своего JS, то есть пустой.
    MINIAPP_LOCATION_PLACEHOLDER

    # Корень сайта
    root /var/www/gotelegram-site;
    index index.html;
    disable_symlinks on;

    # html не кешируем: шаблон подменяется на месте под тем же именем, и при
    # 30-дневном кеше владелец после смены шаблона видел бы прежний сайт.
    location / {
        try_files $uri $uri/ =404;
        expires -1;
    }

    # Кеширование статики: Cache-Control задаём через expires, а не add_header —
    # свой add_header на этом уровне отменил бы наследование пяти заголовков
    # безопасности с уровня server, и на .js/.css/.png они бы не отдавались.
    # Неделя вместо «года с immutable»: файлы шаблонов не версионируются, с
    # immutable вернувшийся посетитель после смены шаблона видел бы старую вёрстку.
    location ~* \.(jpg|jpeg|png|gif|ico|css|js|svg|woff|woff2|ttf|eot)$ {
        expires 7d;
    }

    # Скрываем служебные файлы
    location ~ /\. { deny all; }
    location = /robots.txt { allow all; log_not_found off; access_log off; }
    location = /favicon.ico { log_not_found off; access_log off; }
EOBODY
)
        {
        cat << 'EONGINX'
# ── WEB-прокси: весь vhost уходит в telemt, TLS терминируем здесь ───────────
# Требование ядра: направлять в WEB-listener весь публичный vhost, а не только
# известные пути, иначе обычные и аутентифицированные запросы ведут себя
# наблюдаемо по-разному и защита от зондирования обходится.
map $http_upgrade $telemt_connection_upgrade {
    default upgrade;
    ''      '';
}

upstream telemt_web {
    server 127.0.0.1:WEB_LISTEN_PLACEHOLDER;
    keepalive 64;
}

server {
    # PROXY-заголовок приходит от telemt (mask_proxy_protocol, WEB на основном
    # домене) или от nginx stream (WEB на отдельном имени)
    listen 127.0.0.1:WEBLISTEN_PLACEHOLDER ssl http2 proxy_protocol;
    server_name WEBVH_PLACEHOLDER;
    set_real_ip_from 127.0.0.1;
    real_ip_header proxy_protocol;

    # В URI живёт bridge capability, в Authorization — bearer сессии.
    # Логировать их нельзя.
    access_log off;

    ssl_certificate /etc/letsencrypt/live/DOMAIN_PLACEHOLDER/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/DOMAIN_PLACEHOLDER/privkey.pem;
    ssl_protocols TLS_PROTOCOLS_PLACEHOLDER;
    ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;
    ssl_stapling on;
    ssl_stapling_verify on;

    # Заголовки безопасности живут в decoy-блоке и приходят оттуда через ядро;
    # здесь их дублировать нельзя — двойной HSTS выдавал бы прокси-цепочку.
    client_max_body_size 2m;

    location / {
        proxy_pass http://telemt_web;
        proxy_http_version 1.1;
        # Host — статически: с чужим Host (IP-литерал, без SNI) ядро отвечало
        # своим «not found» вместо сайта, и сканер видел не-nginx 404 за nginx.
        proxy_set_header Host WEBVH_PLACEHOLDER;
        # перезаписываем, а не дополняем: ядро принимает ровно один адрес
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $telemt_connection_upgrade;
        # long poll 25 с и удвоенный интервал WebSocket-пингов — 65 с при front=1;
        # при front=0 через этот location идёт и Mini App (долгие действия до 600 с)
        proxy_connect_timeout 5s;
        proxy_send_timeout WEB_PROXY_TIMEOUT_PLACEHOLDER;
        proxy_read_timeout WEB_PROXY_TIMEOUT_PLACEHOLDER;
        proxy_request_buffering off;
        proxy_buffering off;
        # bridge сам повторяет запросы байт в байт; WebSocket повторить нельзя
        proxy_next_upstream off;
    }
}

EONGINX
        if [ "$front" = "1" ]; then
            cat << 'EONGINX'
# Основной домен при WEB на отдельном имени: сюда telemt пробрасывает всё, что
# не прошло FakeTLS (браузеры, сканеры), с PROXY-заголовком — это обычный сайт.
server {
    listen 127.0.0.1:SSL_PORT_PLACEHOLDER ssl http2 proxy_protocol;
    server_name DOMAIN_PLACEHOLDER;
    set_real_ip_from 127.0.0.1;
    real_ip_header proxy_protocol;

EONGINX
            printf '%s\n\n%s\n}\n\n' "$ssl_block" "$site_body"
        fi
        cat << 'EONGINX'
# Decoy: прежний сайт-маскировка и мини-апп. Сюда telemt отправляет обычные
# запросы; ответы уходят клиенту через тот же HTTPS.
server {
    listen 127.0.0.1:WEB_DECOY_PLACEHOLDER;
    server_name DOMAIN_PLACEHOLDER;
    # адрес клиента приезжает в X-Forwarded-For от публичного блока — иначе
    # панель и лимиты видели бы telemt вместо человека
    set_real_ip_from 127.0.0.1;
    real_ip_header X-Forwarded-For;
    # Сюда ядро отправляет и запросы с живой capability, которые не приняло
    # (неканоничная форма, исчерпан лимит bootstrap) — вместе с query. В логе
    # им не место.
    access_log off;

EONGINX
        printf '%s\n}\n' "$site_body"
        } >> "$NGINX_SITE_CONF"
    else
        cat >> "$NGINX_SITE_CONF" << 'EONGINX'
server {
    listen 127.0.0.1:SSL_PORT_PLACEHOLDER ssl http2;
    server_name DOMAIN_PLACEHOLDER;

    # SSL сертификаты
    ssl_certificate /etc/letsencrypt/live/DOMAIN_PLACEHOLDER/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/DOMAIN_PLACEHOLDER/privkey.pem;

    # Современные TLS настройки
    ssl_protocols TLS_PROTOCOLS_PLACEHOLDER;
    ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;

    # OCSP stapling
    ssl_stapling on;
    ssl_stapling_verify on;

    # Security headers
    add_header Strict-Transport-Security "max-age=63072000; includeSubDomains; preload" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;

    # ── Telegram Mini App (если включён) ─────────────────────────────────────
    # Отдаём панель управления с СОБСТВЕННОГО домена по секретному пути, а не
    # через сторонний туннель: чужой хост живёт своей жизнью и однажды просто
    # перестаёт резолвиться. Путь неугадываемый, но главная защита — проверка
    # подписи Telegram на стороне панели (см. verify_telegram_init_data).
    # X-Frame-Options здесь снимаем: Telegram Web показывает мини-апп в iframe.
    # Модификатор ^~ обязателен: ниже есть regex-локация кеширования статики
    # (\.(js|css|png|…)$), а regex в nginx приоритетнее префиксных — без ^~ она
    # перехватывала /<путь>/app.js и искала файл в корне сайта, отдавая 404.
    # Панель при этом грузилась, но без своего JS, то есть пустой.
    MINIAPP_LOCATION_PLACEHOLDER

    # Корень сайта
    root /var/www/gotelegram-site;
    index index.html;
    disable_symlinks on;

    # html не кешируем: шаблон подменяется на месте под тем же именем, и при
    # 30-дневном кеше владелец после смены шаблона видел бы прежний сайт.
    location / {
        try_files $uri $uri/ =404;
        expires -1;
    }

    # Кеширование статики: Cache-Control задаём через expires, а не add_header —
    # свой add_header на этом уровне отменил бы наследование пяти заголовков
    # безопасности с уровня server, и на .js/.css/.png они бы не отдавались.
    # Неделя вместо «года с immutable»: файлы шаблонов не версионируются, с
    # immutable вернувшийся посетитель после смены шаблона видел бы старую вёрстку.
    location ~* \.(jpg|jpeg|png|gif|ico|css|js|svg|woff|woff2|ttf|eot)$ {
        expires 7d;
    }

    # Скрываем служебные файлы
    location ~ /\. { deny all; }
    location = /robots.txt { allow all; log_not_found off; access_log off; }
    location = /favicon.ico { log_not_found off; access_log off; }
}
EONGINX
    fi

    # Подставляем значения (используем | как разделитель, экранируем [&|\])
    local _sed_i_flag=("-i")
    sed --version >/dev/null 2>&1 || _sed_i_flag=("-i" "")
    local escaped_domain escaped_acme escaped_web_host web_proxy_timeout="600s"
    [ "$front" = "1" ] && web_proxy_timeout="65s"
    escaped_domain=$(_website_escape_sed_pipe "$domain")
    escaped_acme=$(_website_escape_sed_pipe "$acme_names")
    escaped_web_host=$(_website_escape_sed_pipe "$web_host")
    sed "${_sed_i_flag[@]}" "s|DOMAIN_PLACEHOLDER|${escaped_domain}|g" "$NGINX_SITE_CONF"
    sed "${_sed_i_flag[@]}" "s|SSL_PORT_PLACEHOLDER|${proxy_port}|g" "$NGINX_SITE_CONF"
    sed "${_sed_i_flag[@]}" "s|WEB_LISTEN_PLACEHOLDER|${WEB_LISTEN_PORT:-18080}|g; s|WEB_DECOY_PLACEHOLDER|${WEB_DECOY_PORT:-8444}|g; s|WEB_PROXY_TIMEOUT_PLACEHOLDER|${web_proxy_timeout}|g" "$NGINX_SITE_CONF"
    sed "${_sed_i_flag[@]}" "s|ACME_NAMES_PLACEHOLDER|${escaped_acme}|g" "$NGINX_SITE_CONF"
    # tls_protocols — один из двух литералов nginx_tls_protocols, не сырой ввод
    sed "${_sed_i_flag[@]}" "s|TLS_PROTOCOLS_PLACEHOLDER|${tls_protocols}|g" "$NGINX_SITE_CONF"
    if [ "$front" = "1" ]; then
        sed "${_sed_i_flag[@]}" "s|WEBVH_PLACEHOLDER|${escaped_web_host}|g; s|WEBLISTEN_PLACEHOLDER|${WEB_FRONT_TLS_PORT:-8445}|g" "$NGINX_SITE_CONF"
    else
        sed "${_sed_i_flag[@]}" "s|WEBVH_PLACEHOLDER|${escaped_domain}|g; s|WEBLISTEN_PLACEHOLDER|${proxy_port}|g" "$NGINX_SITE_CONF"
    fi

    # Мини-апп: путь берём из config.json. Пусто = блок не создаётся вовсе,
    # то есть по умолчанию панель наружу НЕ смотрит.
    local _mp _mloc=""
    _mp=$(config_get miniapp_path 2>/dev/null || echo "")
    if [ -n "$_mp" ] && ! [[ "$_mp" =~ ^[A-Za-z0-9_-]{4,64}$ ]]; then
        log_warning "miniapp_path содержит недопустимые символы — блок Mini App пропущен"
        _mp=""
    fi
    if [ -n "$_mp" ]; then
        _mloc=$(cat <<EOMINI
location ^~ /${_mp}/ {
        proxy_pass http://127.0.0.1:1984/;
        # Панель держит строгий allowlist Host (защита от DNS-rebinding при
        # прямом обращении). Проксируем под её собственным именем, а реальный
        # домен отдаём отдельным заголовком — иначе она отвечает 403 и мини-апп
        # не загружается вообще.
        proxy_set_header Host 127.0.0.1:1984;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_http_version 1.1;
        # Долгие действия панели (включение WEB, имя WEB с выпуском сертификата)
        # идут минутами: на 60 с nginx отдавал 504, а действие шло дальше
        proxy_read_timeout 600s;
        # Telegram Web открывает мини-апп в iframe — SAMEORIGIN его убьёт
        proxy_hide_header X-Frame-Options;
        add_header X-Frame-Options "" always;
    }
EOMINI
)
    fi
    python3 - "$NGINX_SITE_CONF" "$_mloc" <<'EOPY' 2>/dev/null || sed "${_sed_i_flag[@]}" "s|MINIAPP_LOCATION_PLACEHOLDER||g" "$NGINX_SITE_CONF"
import sys
p, loc = sys.argv[1], sys.argv[2]
c = open(p, encoding='utf-8').read().replace('MINIAPP_LOCATION_PLACEHOLDER', loc)
open(p, 'w', encoding='utf-8').write(c)
EOPY

    # Активируем сайт
    _nginx_backup_and_disable_default
    ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"

    # Разводка 443 по имени живёт в stream-конфиге и следует за тем же фактом
    # конфига ядра: без неё ядро на loopback, и 443 никто бы не слушал.
    # Строго после того, как сайт дописан целиком: проверка stream-модуля
    # читает конфиг nginx, а недописанный файл (плейсхолдер мини-аппа) её роняет.
    if [ "$front" = "1" ]; then
        web_front_write_stream_config "$web_host" || return 1
    else
        web_front_remove_stream_config
    fi

    log_success "nginx конфиг создан для $domain"
}

# ── Каталог ACME (webroot certbot) ───────────────────────────────────────────
# nginx (www-data) отдаёт /.well-known/acme-challenge/ из ACME_WEBROOT. Каталог,
# созданный root через mkdir -p при umask 077/027, получал 700/750 — nginx
# отвечал 403, и падали выпуск под имя WEB и продление сертификата (certbot
# renew идёт тем же webroot). certbot свои каталоги создаёт 755, но уже
# существующие не чинит.
: "${ACME_WEBROOT:=/var/www/certbot}"

# «режим uid» пути: GNU stat, иначе BSD (selftest на macOS). $2 — «-L»: по симлинку.
_acme_stat() {
    if stat -c %a / >/dev/null 2>&1; then stat ${2:+"$2"} -c '%a %u' -- "$1" 2>/dev/null
    else stat ${2:+"$2"} -f '%Lp %u' -- "$1" 2>/dev/null; fi
}

# В каталоге никто, кроме root (или нас), не подменит запись симлинком: владелец
# root/мы, записи для группы и остальных нет. $2 — «-L» (родитель /var/www может
# быть ссылкой, её ставит root).
_acme_trusted() {
    local m u
    read -r m u <<<"$(_acme_stat "$1" "${2:-}")"
    [[ "$m" =~ ^[0-7]+$ ]] || return 1
    { [ "$u" = 0 ] || [ "$u" = "$(id -u)" ]; } && [ $(( 8#$m & 8#022 )) -eq 0 ]
}

# Подготовить webroot: ACME_WEBROOT, .well-known, .well-known/acme-challenge — 755
# (нет — создать, есть — chmod); родителю (/var/www) — только недостающий o+x.
# Симлинки не трогаем и по ним не идём; каталог, родитель которого открыт на
# запись не только root, не трогаем (симлинк подложили бы между проверкой и
# chmod). rc 1 — что-то осталось как было (причина в журнале).
acme_webroot_prepare() {
    local base="$ACME_WEBROOT" parent d m at=""
    parent=$(dirname -- "$base")
    if [ ! -e "$parent" ] && [ ! -L "$parent" ]; then
        { _acme_trusted "$(dirname -- "$parent")" -L && mkdir -m 755 -- "$parent" 2>/dev/null; } || at="$parent"
    elif [ -d "$parent" ] && [ ! -L "$parent" ]; then
        read -r m _ <<<"$(_acme_stat "$parent")"
        if [[ "$m" =~ ^[0-7]+$ ]] && [ $(( 8#$m & 1 )) -eq 0 ]; then
            { _acme_trusted "$(dirname -- "$parent")" -L && chmod o+x "$parent" 2>/dev/null; } || at="$parent"
        fi
    fi
    for d in "$base" "$base/.well-known" "$base/.well-known/acme-challenge"; do
        if [ -L "$d" ] || ! _acme_trusted "$(dirname -- "$d")" -L; then at="$d"; break; fi
        if [ ! -e "$d" ]; then
            mkdir -m 755 -- "$d" 2>/dev/null || { at="$d"; break; }
        elif [ -d "$d" ]; then
            read -r m _ <<<"$(_acme_stat "$d")"
            [ "$m" = 755 ] || chmod 755 "$d" 2>/dev/null || { at="$d"; break; }
        else
            at="$d"; break
        fi
    done
    [ -z "$at" ] && return 0
    type log_to_file >/dev/null 2>&1 \
        && log_to_file "acme: webroot left as is at ${at} (symlink, foreign owner, parent writable by others or not a directory) — nginx may answer 403 to Let's Encrypt"
    return 1
}

# Каталог $1 проходим для nginx (www-data): x для остальных или владелец www-data с u+x.
acme_web_enters() {
    local m u wu
    read -r m u <<<"$(_acme_stat "$1" -L)"
    [[ "$m" =~ ^[0-7]+$ ]] || return 1
    [ $(( 8#$m & 1 )) -ne 0 ] && return 0
    wu=$(id -u www-data 2>/dev/null) || return 1
    [ "$u" = "$wu" ] && [ $(( 8#$m & 8#100 )) -ne 0 ]
}

# acme_webroot_prepare что-то не тронул, но nginx всё равно проходит: родитель и
# существующие ACME_WEBROOT и подкаталоги проходимы (например, владелец
# www-data). Симлинк — «нет»: его не проверяем и не чиним. Каталога нет — не
# беда, certbot создаст его сам (755).
acme_webroot_web_ok() {
    local d
    acme_web_enters "$(dirname -- "$ACME_WEBROOT")" || return 1
    for d in "$ACME_WEBROOT" "$ACME_WEBROOT/.well-known" "$ACME_WEBROOT/.well-known/acme-challenge"; do
        [ -L "$d" ] && return 1
        [ -e "$d" ] || continue
        { [ -d "$d" ] && acme_web_enters "$d"; } || return 1
    done
}

# Временные файлы шага при Ctrl+C, обрыве SSH или TERM: ловушка INT/TERM/HUP
# выполняет $1 (уборку), возвращает прежние ловушки ($2 — вывод
# «trap -p INT TERM HUP» до вызова) и повторяет сигнал себе — дальше его
# обрабатывают они или умолчание (завершение), как без нас. Снять — _gt_tmp_untrap.
_gt_tmp_trap() {
    local s
    for s in INT TERM HUP; do
        # shellcheck disable=SC2064  # уборка и прежние ловушки — значения на момент вызова
        trap "$1; trap - INT TERM HUP; eval $(printf '%q' "$2"); kill -s $s \$BASHPID" "$s"
    done
}
_gt_tmp_untrap() { trap - INT TERM HUP; eval "$1"; }

# Вся цепочка webroot — настоящие каталоги, куда пишет только root (или мы):
# файл самопроверки можно класть без гонки с симлинком.
_acme_chain_trusted() {
    local d
    _acme_trusted "$(dirname -- "$ACME_WEBROOT")" -L || return 1
    for d in "$ACME_WEBROOT" "$ACME_WEBROOT/.well-known" "$ACME_WEBROOT/.well-known/acme-challenge"; do
        [ -d "$d" ] && [ ! -L "$d" ] && _acme_trusted "$d" || return 1
    done
}

# Самопроверка до certbot: случайный файл из acme-challenge запрашиваем у nginx
# по http на имя $1 — на 127.0.0.1:80 (--resolve, без DNS), мимо прокси.
# rc: 0 — отдан наш файл; 3 — 403 (у nginx нет доступа к каталогу); 4 — другой
# код или чужое тело (имя обслуживает не блок goTelegram на :80); 5 — нет ответа
# (80 не слушается); 2 — проверить нельзя (нет curl, имя не имя, каталог не
# наш) — тогда решает certbot.
acme_local_probe() {
    local host="$1" dir="$ACME_WEBROOT/.well-known/acme-challenge" f tok out code body traps
    command -v curl >/dev/null 2>&1 || return 2
    validate_domain "$host" 2>/dev/null || return 2
    _acme_chain_trusted || return 2
    traps=$(trap -p INT TERM HUP)
    f=$(mktemp "$dir/gtprobe-XXXXXXXXXXXX" 2>/dev/null) || return 2
    _gt_tmp_trap "rm -f -- $(printf '%q' "$f")" "$traps"
    tok=${f##*/}
    if ! printf '%s' "$tok" > "$f" || ! chmod 644 "$f"; then rm -f -- "$f"; _gt_tmp_untrap "$traps"; return 2; fi
    # -q первым: ~/.curlrc root (-L, -o, прокси) исказил бы ответ
    out=$(curl -q -s --noproxy '*' --max-time "${ACME_PROBE_TIMEOUT:-5}" -w '\n%{http_code}' \
        --resolve "${host}:80:127.0.0.1" "http://${host}/.well-known/acme-challenge/${tok}" 2>/dev/null)
    rm -f -- "$f"; _gt_tmp_untrap "$traps"
    code=${out##*$'\n'}; body=${out%$'\n'*}
    [ "$out" = "$code" ] && body=""
    case "$code" in
        200) [ "$body" = "$tok" ] && return 0; return 4 ;;
        403) return 3 ;;
        [1-9][0-9][0-9]) return 4 ;;
        *) return 5 ;;
    esac
}

# Причина отказа certbot по его выводу: ratelimit | dns | port80 | perm | other.
# port80 — Let's Encrypt не соединился с портом 80 сервера (а не certbot с
# Let's Encrypt: «Failed to establish a new connection» — other).
certbot_fail_kind() {
    local f="$1"
    if grep -qiE 'rateLimited|rate.?limit|too many (certificates|failed authori[sz]ations|new orders|registrations|requests)' "$f" 2>/dev/null; then
        echo ratelimit
    elif grep -qE 'Type:[[:space:]]*dns|acme:error:dns|DNS problem|NXDOMAIN|SERVFAIL' "$f" 2>/dev/null; then
        echo dns
    elif grep -qE 'Type:[[:space:]]*connection|acme:error:connection|Timeout during connect|Timeout after connect|likely firewall problem|(Detail:|Fetching http).*(Connection refused|Connection reset|[Tt]imeout)' "$f" 2>/dev/null; then
        echo port80
    elif grep -qE 'Type:[[:space:]]*unauthorized|acme:error:unauthorized|Invalid response from' "$f" 2>/dev/null; then
        echo perm
    else
        echo other
    fi
}

# Одна короткая строка ошибки certbot: Detail:, иначе последняя строка с ошибкой,
# иначе последняя непустая — обе без служебного шума certbot. Заголовок «An
# unexpected error occurred:» заменяется следующей непустой строкой (сама ошибка).
# Без управляющих символов и «\» (log_* печатают через echo -e), не длиннее 200 символов.
certbot_short_err() {
    local f="$1" line next
    local noise='some challenges have failed|ask for help|logfile|letsencrypt\.log|re-run certbot|saving debug log|^hint'
    line=$(grep -m1 -E '^[[:space:]]*Detail:' "$f" 2>/dev/null | sed -E 's/^[[:space:]]*Detail:[[:space:]]*//')
    [ -n "$line" ] || line=$(grep -iE 'error|failed|timeout|unable|could not|denied' "$f" 2>/dev/null \
        | grep -viE "$noise" | tail -n 1)
    [ -n "$line" ] || line=$(grep -vE '^[[:space:]]*$' "$f" 2>/dev/null | grep -viE "$noise" | tail -n 1)
    if printf '%s' "$line" | grep -qiE '^[[:space:]]*an unexpected error occurred:?[[:space:]]*$'; then
        next=$(awk 'hit; tolower($0) ~ /^[[:space:]]*an unexpected error occurred:?[[:space:]]*$/ { hit = 1 }' "$f" 2>/dev/null \
            | grep -vE '^[[:space:]]*$' | grep -viE "$noise" | head -n 1)
        [ -n "$next" ] && line=$next
    fi
    line=$(printf '%s' "$line" | tr -d '\000-\037\177\\')
    line=${line#"${line%%[![:space:]]*}"}
    [ "${#line}" -gt 200 ] && line="${line:0:200}…"
    printf '%s' "$line"
}

# Текст отказа certbot для человека. $1 — файл вывода, $2 — код certbot, $3 — имя.
certbot_fail_text() {
    local f="$1" rc="$2" host="$3" when wait line
    case "$(certbot_fail_kind "$f")" in
        port80) tf web_cert_port80 "$host" ;;
        perm)   tf web_cert_perm "$host" "$ACME_WEBROOT" ;;
        dns)    tf web_cert_dns "$host" ;;
        ratelimit)
            when=$(grep -oE 'retry after [0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(:[0-9]{2})?(Z| UTC)?' "$f" 2>/dev/null \
                | head -n 1 | sed 's/^retry after //')
            if [ -n "$when" ]; then wait=$(tf web_cert_wait_until "$when")
            elif grep -qiE 'failed authori[sz]ations|failed validation' "$f" 2>/dev/null; then wait=$(t web_cert_wait_hour)
            else wait=$(t web_cert_wait_week); fi
            tf web_cert_ratelimit "$wait" ;;
        *)
            if [ "$rc" = 124 ]; then line="timeout 100 s"; else line=$(certbot_short_err "$f"); fi
            if [ -n "$line" ]; then printf '%s certbot: %s' "$(tf web_host_cert "$host")" "$line"
            else tf web_host_cert "$host"; fi ;;
    esac
}

# ── Временный конфиг (до получения SSL) ──────────────────────────────────────
generate_nginx_temp_config() {
    local domain="$1"

    if ! _website_valid_domain "$domain"; then
        log_error "Некорректный домен для временного nginx конфига: ${domain:-<пусто>}"
        return 1
    fi

    # Временный конфиг без SSL затирает действующий (выпуск сертификата под новое
    # имя на живом сервере) — ручную фиксацию TLSv1.2 сохранить до этого.
    nginx_tls_adopt_manual || true

    cat > "$NGINX_SITE_CONF" << EONGINX_TEMP
# GoTelegram — временный конфиг (до получения SSL)
server {
    listen 80;
    listen [::]:80;
    server_name ${domain};

    location /.well-known/acme-challenge/ {
        root /var/www/certbot;
        allow all;
    }

    root /var/www/gotelegram-site;
    index index.html;
    disable_symlinks on;

    location / {
        try_files \$uri \$uri/ =404;
    }
}
EONGINX_TEMP

    _nginx_backup_and_disable_default
    ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"
    acme_webroot_prepare || true
}

# ── Получение SSL сертификата ────────────────────────────────────────────────
obtain_ssl_certificate() {
    local domain="$1"
    local email="${2:-}"

    # И при уже выпущенном сертификате: продление идёт тем же webroot
    acme_webroot_prepare || true
    if [ ! -d "/etc/letsencrypt/live/$domain" ]; then
        log_info "Получение SSL сертификата для $domain..."

        # Временный конфиг для ACME challenge
        generate_nginx_temp_config "$domain"
        systemctl restart nginx 2>/dev/null

        local certbot_args=(
            certonly
            --webroot
            -w "$ACME_WEBROOT"
            -d "$domain"
            --non-interactive
            --agree-tos
        )

        if [ -n "$email" ]; then
            certbot_args+=(--email "$email")
        else
            certbot_args+=(--register-unsafely-without-email)
        fi

        if certbot "${certbot_args[@]}" 2>/dev/null; then
            log_success "SSL сертификат получен для $domain"
            return 0
        else
            log_error "Не удалось получить SSL сертификат"
            log_dim "Убедитесь что домен $domain направлен на IP этого сервера"
            log_dim "и порт 80 открыт в файрволе."
            return 1
        fi
    else
        log_dim "SSL сертификат уже существует для $domain"
        return 0
    fi
}

# ── Авто-обновление сертификата ──────────────────────────────────────────────
setup_ssl_auto_renewal() {
    # Certbot systemd timer (предпочтительно)
    if [ -f /etc/systemd/system/certbot.timer ] || [ -f /lib/systemd/system/certbot.timer ]; then
        systemctl enable certbot.timer 2>/dev/null
        systemctl start certbot.timer 2>/dev/null
        log_success "Авто-обновление SSL через systemd timer"
        return 0
    fi

    # Fallback: cron
    if ! crontab -l 2>/dev/null | grep -q "certbot renew"; then
        (crontab -l 2>/dev/null; echo "0 3 * * * certbot renew --quiet --post-hook 'systemctl reload nginx'") | crontab -
        log_success "Авто-обновление SSL через cron (3:00 ежедневно)"
    fi
}

# ── Обновление сертификата вручную ───────────────────────────────────────────
renew_ssl_certificate() {
    log_info "Обновление SSL сертификата..."
    acme_webroot_prepare || true
    if certbot renew --quiet --post-hook "systemctl reload nginx" 2>/dev/null; then
        log_success "Сертификат обновлён"
        return 0
    else
        log_error "Ошибка обновления сертификата"
        return 1
    fi
}

# ── Дата истечения SSL ───────────────────────────────────────────────────────
get_ssl_expiry() {
    local domain="$1"
    local cert="/etc/letsencrypt/live/$domain/fullchain.pem"
    if [ -f "$cert" ]; then
        openssl x509 -enddate -noout -in "$cert" 2>/dev/null | sed 's/notAfter=//'
    else
        echo "N/A"
    fi
}

# ── Самопроверка сайта с самого сервера ──────────────────────────────────────
# Без DNS: у части хостеров в /etc/resolv.conf первым стоит резолвер, теряющий
# запросы, glibc ждёт 5 с перед следующим, и проверка падала по таймауту при
# живом сайте (29.10.2026). 443 слушается на 0.0.0.0 во всех вариантах Pro
# (ядро, nginx stream разводки WEB, общий 443 с 3x-ui), поэтому 127.0.0.1:443
# с SNI домена проходит ту же цепочку внутри сервера (443 → ядро/nginx → сайт).
# DNS, сеть хостера и внешний фаервол эта проверка не видит — DNS проверяют
# отдельные плашки в шапке. --noproxy: при https_proxy в окружении curl ушёл бы
# в прокси, и --resolve не действовал бы. Успех — любой HTTP-ответ.
site_local_ok() {
    local domain="$1"
    [ -n "$domain" ] || return 1
    curl -sk -o /dev/null --max-time "${SITE_PROBE_TIMEOUT:-5}" --noproxy '*' \
        --resolve "${domain}:443:127.0.0.1" "https://${domain}/" 2>/dev/null
}

# Служебные файлы шаблона в корне сайта — след для маскировки: у большинства
# репозиториев https://домен/Readme.txt отдаёт «Template Name: … / Author: …»,
# package.json и .github выдают происхождение. Сайту они не нужны — убираем
# после копирования (в корне и на один уровень ниже).
strip_template_service_files() {
    local root="$1"
    [ -d "$root" ] || return 0
    local patterns=(README LICENSE LICENCE CHANGELOG CONTRIBUTING SECURITY CODE_OF_CONDUCT
                    package.json package-lock.json yarn.lock pnpm-lock.yaml composer.json composer.lock
                    gulpfile.js gulpfile.babel.js Gruntfile.js webpack.config.js webpack.mix.js vite.config.js tailwind.config.js postcss.config.js
                    .gitignore .gitattributes .editorconfig .eslintrc .eslintrc.json .prettierrc .stylelintrc .travis.yml .nojekyll .htaccess .DS_Store Thumbs.db)
    local find_expr=(-iname '*.md')
    local pat
    for pat in "${patterns[@]}"; do
        find_expr+=(-o -iname "$pat" -o -iname "$pat.*")
    done
    find "$root" -maxdepth 2 -type f \( "${find_expr[@]}" \) -delete 2>/dev/null || true
    local dir
    for dir in .git .github .sass-cache node_modules .vscode .idea; do
        rm -rf "$root/$dir" 2>/dev/null || true
    done
}

# Уборка временных кэшей шаблонов из deploy_template_to_nginx при выходе процесса
declare -p _GT_DEPLOY_CLEANUP_DIRS >/dev/null 2>&1 || _GT_DEPLOY_CLEANUP_DIRS=()
_GT_DEPLOY_CLEANUP_REGISTERED="${_GT_DEPLOY_CLEANUP_REGISTERED:-0}"
_GT_DEPLOY_PREV_EXIT_TRAP="${_GT_DEPLOY_PREV_EXIT_TRAP:-}"
_GT_DEPLOY_EXIT_RUNNING=0
_website_cleanup_deploy_caches() {
    local d
    for d in "${_GT_DEPLOY_CLEANUP_DIRS[@]+"${_GT_DEPLOY_CLEANUP_DIRS[@]}"}"; do
        case "$d" in
            */gotelegram_templates.*) rm -rf "$d" 2>/dev/null || true ;;
        esac
    done
}
_website_exit_handler() {
    local _rc=$?
    [ "${_GT_DEPLOY_EXIT_RUNNING:-0}" = "1" ] && return "$_rc"
    _GT_DEPLOY_EXIT_RUNNING=1
    _website_cleanup_deploy_caches || true
    if [ -n "${_GT_DEPLOY_PREV_EXIT_TRAP:-}" ]; then
        if [ "$_rc" -eq 0 ]; then
            eval "${_GT_DEPLOY_PREV_EXIT_TRAP}"
        else
            (exit "$_rc") || eval "${_GT_DEPLOY_PREV_EXIT_TRAP}"
        fi
    fi
    return "$_rc"
}
_website_register_deploy_cache() {
    local cache_dir="$1"
    case "$cache_dir" in
        */gotelegram_templates.*) ;;
        *) return 0 ;;
    esac
    _GT_DEPLOY_CLEANUP_DIRS+=("$cache_dir")
    [ "${BASH_SUBSHELL:-0}" -eq 0 ] || return 0
    [ "$_GT_DEPLOY_CLEANUP_REGISTERED" = "1" ] && return 0
    _GT_DEPLOY_CLEANUP_REGISTERED=1
    local prev
    prev=$(trap -p EXIT)
    if [[ "$prev" == "trap -- '"*"' EXIT" ]]; then
        prev="${prev#trap -- \'}"
        prev="${prev%\' EXIT}"
        prev="${prev//\'\\\'\'/\'}"
    else
        prev=""
    fi
    # Guard against direct or mutual recursive self-chaining if called more than once
    case "$prev" in
        *_website_exit_handler*) return 0 ;;
    esac
    case "${_TPL_PREV_EXIT_TRAP:-}" in
        *_website_exit_handler*)
            case "$prev" in *_templates_exit_handler*) return 0 ;; esac
            ;;
    esac
    _GT_DEPLOY_PREV_EXIT_TRAP="$prev"
    trap '_website_exit_handler' EXIT
}

# ── Деплой шаблона сайта ─────────────────────────────────────────────────────
deploy_template_to_nginx() {
    local template_dir="$1"
    local template_id="${2:-}"
    local source_url=""

    if [ ! -d "$template_dir" ] || [ ! -f "$template_dir/index.html" ] || [ -L "$template_dir/index.html" ]; then
        log_error "Шаблон не содержит index.html: $template_dir"
        return 1
    fi
    [ -z "$template_id" ] && template_id=$(basename "$template_dir")
    [ -f "$template_dir/.custom_git_source" ] && [ ! -L "$template_dir/.custom_git_source" ] \
        && source_url=$(head -1 "$template_dir/.custom_git_source" 2>/dev/null || echo "")

    # Бекапим старый сайт. Путь — через mktemp -d: предсказуемый /tmp/site_backup_<дата>
    # позволял локальному юзеру заранее подложить симлинк и увести туда каталог сайта
    # (тот же класс, что и остальные /tmp-пути в модулях).
    if [ -d "$WEBSITE_ROOT" ] && [ "$(ls -A "$WEBSITE_ROOT" 2>/dev/null)" ]; then
        local site_bk_dir
        site_bk_dir=$(mktemp -d "${TMPDIR:-/tmp}/site_backup_$(date +%Y%m%d_%H%M%S).XXXXXX" 2>/dev/null)
        if [ -n "$site_bk_dir" ]; then
            # mktemp -d уже создал каталог — переносим содержимое, а не сам каталог
            cp -a "$WEBSITE_ROOT/." "$site_bk_dir/" 2>/dev/null && rm -rf "$WEBSITE_ROOT"
            log_dim "Старый сайт сохранён в $site_bk_dir"
        fi
    fi

    mkdir -p "$WEBSITE_ROOT"
    cp -RP "$template_dir/." "$WEBSITE_ROOT/"
    # Убираем все симлинки из шаблона до выдачи прав www-data (защита от утечки /etc/*)
    find "$WEBSITE_ROOT" -type l -delete 2>/dev/null || true
    if [ ! -f "$WEBSITE_ROOT/index.html" ] || [ -L "$WEBSITE_ROOT/index.html" ]; then
        log_error "Шаблон не содержит допустимого index.html после проверки симлинков: $template_dir"
        return 1
    fi
    rm -f "$WEBSITE_ROOT/.custom_git_source" 2>/dev/null || true
    strip_template_service_files "$WEBSITE_ROOT"
    echo "$template_id" > "$WEBSITE_ROOT/.gotelegram_template_id" 2>/dev/null || true
    [ -n "$source_url" ] && echo "$source_url" > "$WEBSITE_ROOT/.gotelegram_template_source" 2>/dev/null || true
    chown -R www-data:www-data "$WEBSITE_ROOT" 2>/dev/null || chown -R nginx:nginx "$WEBSITE_ROOT" 2>/dev/null
    chmod -R 755 "$WEBSITE_ROOT"

    # Освобождаем временный кэш шаблона (сохраняя .custom_git_source до конца процесса
    # для update_current_template_id, полный каталог удаляется по EXIT).
    local _tpl_parent
    _tpl_parent=$(dirname "$template_dir")
    case "$_tpl_parent" in
        */gotelegram_templates.*)
            find "$template_dir" -mindepth 1 -maxdepth 1 ! -name '.custom_git_source' -exec rm -rf {} + 2>/dev/null || true
            _website_register_deploy_cache "$_tpl_parent"
            ;;
    esac

    log_success "Шаблон развёрнут в $WEBSITE_ROOT"
}

# ── Полная установка pro-режима ──────────────────────────────────────────────
setup_pro_mode() {
    local domain="$1"
    local template_dir="$2"
    local proxy_port="${3:-443}"
    local email="${4:-}"

    log_step "Настройка pro-режима"

    # 1. Устанавливаем nginx
    run_with_spinner "Установка nginx" install_nginx || return 1

    # 2. Устанавливаем certbot
    run_with_spinner "Установка certbot" install_certbot || return 1

    # 3. Деплоим шаблон сайта
    deploy_template_to_nginx "$template_dir" || return 1

    # 4. Получаем SSL
    obtain_ssl_certificate "$domain" "$email" || return 1

    # 5. Генерируем полный nginx конфиг с SSL
    generate_nginx_config "$domain" "$proxy_port"

    # 6. Тестируем и перезапускаем nginx
    if nginx -t 2>/dev/null; then
        systemctl restart nginx
        log_success "nginx запущен с SSL"
    else
        log_error "Ошибка в конфигурации nginx"
        nginx -t
        return 1
    fi

    # 7. Настраиваем авто-обновление SSL
    setup_ssl_auto_renewal

    # 8. Показываем благодарности авторам шаблонов
    show_credits

    log_success "Pro-режим настроен: https://${domain}"
    return 0
}

# ── Управление nginx ────────────────────────────────────────────────────────
nginx_status() {
    if systemctl is-active --quiet nginx 2>/dev/null; then
        echo "running"
    else
        echo "stopped"
    fi
}

restart_nginx() {
    if nginx -t 2>/dev/null; then
        systemctl restart nginx 2>/dev/null
        log_success "nginx перезапущен"
    else
        log_error "Ошибка конфигурации nginx"
        nginx -t
        return 1
    fi
}

# ── Удаление pro-режима ──────────────────────────────────────────────────────
remove_pro_mode() {
    log_info "Удаление pro-режима..."
    rm -f "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"
    rm -rf "$WEBSITE_ROOT"
    # Разводка 443 без ядра за ней держала бы порт и слала всё в пустоту
    web_front_remove_stream_config
    # Перезагружаем nginx ДО проверки :80, чтобы он отпустил удалённый конфиг goTelegram pro.
    if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then
        systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
    fi
    _nginx_restore_default_if_port80_free || true
    if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then
        systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
    else
        systemctl restart nginx 2>/dev/null || true
    fi
    log_success "pro-режим удалён (nginx оставлен)"
}

# ── Смена шаблона ────────────────────────────────────────────────────────────
switch_template() {
    local new_template_dir="$1"
    deploy_template_to_nginx "$new_template_dir" "$(basename "$new_template_dir")"
    # nginx не требует перезапуска — статика обновилась на месте
    log_success "Шаблон сайта обновлён"
}
