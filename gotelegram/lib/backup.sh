#!/bin/bash
# goTelegram Pro — backup and restore (i18n-aware)

# Единая глубина хранения бекапов: раньше SSH-меню чистило до 5 и молча удаляло архивы, накопленные ботом/таймером (у них 30)
BACKUP_KEEP_DEFAULT=30

# Атомарная копия через временный файл в той же ФС с нужными правами ДО mv.
_backup_atomic_copy() {
    local src="$1" dst="$2" mode="${3:-600}" tmp
    [ -f "$src" ] && [ ! -L "$src" ] || return 1
    mkdir -p "$(dirname "$dst")" || return 1
    tmp=$( (umask 077; mktemp "${dst}.XXXXXX") ) || return 1
    chmod "$mode" "$tmp" 2>/dev/null || true
    if ! cp -P "$src" "$tmp"; then
        rm -f "$tmp" 2>/dev/null || true
        return 1
    fi
    chmod "$mode" "$tmp" 2>/dev/null || true
    sync "$tmp" 2>/dev/null || true
    if ! mv -f "$tmp" "$dst"; then
        rm -f "$tmp" 2>/dev/null || true
        return 1
    fi
    return 0
}

# ── Создание бекапа ──────────────────────────────────────────────────────────
# Тело функции — подоболочка "( ... )": umask 077 действует только внутри и не
# протекает наружу. Внутри архива лежат .env с BOT_TOKEN, config.toml со всеми
# MTProto-секретами, config.json с warp_key и приватные ключи Let's Encrypt —
# ни архив, ни рабочие файлы не должны быть доступны никому, кроме root.
create_backup() (
    umask 077

    local password="$1"
    local output_dir="${2:-$BACKUP_DIR}"
    local timestamp
    timestamp=$(date +%Y%m%d_%H%M%S)
    local backup_name tmp_dir stage suffix=0

    mkdir -p "$output_dir"
    chmod 700 "$output_dir" 2>/dev/null || true

    # Приватная песочница со случайным именем: фиксированный /tmp/<имя> позволял
    # локальному юзеру заранее подложить симлинк и подставить root'у чужой путь.
    stage=$(mktemp -d "${TMPDIR:-/tmp}/gotelegram_backup.XXXXXXXX") || return 1
    chmod 700 "$stage" 2>/dev/null || true
    trap '[ -n "${stage:-}" ] && rm -rf "$stage"' EXIT

    while true; do
        if [ "$suffix" -eq 0 ]; then
            backup_name="gotelegram_backup_${timestamp}"
        else
            backup_name="gotelegram_backup_${timestamp}_${suffix}"
        fi
        tmp_dir="${stage}/${backup_name}"
        if [ ! -e "$tmp_dir" ] && \
           [ ! -e "${output_dir}/${backup_name}.tar.gz" ] && \
           [ ! -e "${output_dir}/${backup_name}.tar.gz.enc" ]; then
            break
        fi
        suffix=$((suffix + 1))
    done
    mkdir -p "$tmp_dir"

    # Собираем файлы
    log_info "$(_t_or backup_collecting 'Собираю конфигурацию...')"

    # telemt конфиг
    if [ -f "$TELEMT_CONFIG" ]; then
        cp "$TELEMT_CONFIG" "$tmp_dir/config.toml"
    fi

    # goTelegram Pro конфиг
    if [ -f "$GOTELEGRAM_CONFIG" ]; then
        cp "$GOTELEGRAM_CONFIG" "$tmp_dir/gotelegram.json"
    fi
    if [ -f "$GOTELEGRAM_DIR/disabled_users.json" ]; then
        cp "$GOTELEGRAM_DIR/disabled_users.json" "$tmp_dir/disabled_users.json" 2>/dev/null
    fi
    if [ -f "$GOTELEGRAM_DIR/backup_schedule.json" ]; then
        cp "$GOTELEGRAM_DIR/backup_schedule.json" "$tmp_dir/backup_schedule.json" 2>/dev/null
    fi

    # Language marker (i18n)
    if [ -f "$GOTELEGRAM_DIR/.language" ]; then
        cp "$GOTELEGRAM_DIR/.language" "$tmp_dir/.language"
    fi

    # nginx конфиг (stealth mode + stream-диспетчеры 443)
    if [ -f "$NGINX_SITE_CONF" ]; then
        cp "$NGINX_SITE_CONF" "$tmp_dir/nginx.conf"
    fi
    local _wf_stream="${WEB_FRONT_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-web-front.conf}"
    local _s443_stream="${SHARED443_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-shared443.conf}"
    if [ -f "$_wf_stream" ] || [ -f "$_s443_stream" ]; then
        mkdir -p "$tmp_dir/nginx-stream"
        [ -f "$_wf_stream" ] && cp "$_wf_stream" "$tmp_dir/nginx-stream/gotelegram-web-front.conf" 2>/dev/null
        [ -f "$_s443_stream" ] && cp "$_s443_stream" "$tmp_dir/nginx-stream/gotelegram-shared443.conf" 2>/dev/null
    fi

    # SSL сертификаты и renewal metadata для переносов между VPS
    local domain le_dir="${LETSENCRYPT_DIR:-/etc/letsencrypt}"
    domain=$(config_get domain 2>/dev/null)
    if [ -n "$domain" ] && [ -d "$le_dir/live/$domain" ]; then
        mkdir -p "$tmp_dir/letsencrypt/live" "$tmp_dir/letsencrypt/archive" "$tmp_dir/letsencrypt/renewal"
        cp -a "$le_dir/live/$domain" "$tmp_dir/letsencrypt/live/" 2>/dev/null
        [ -d "$le_dir/archive/$domain" ] && \
            cp -a "$le_dir/archive/$domain" "$tmp_dir/letsencrypt/archive/" 2>/dev/null
        [ -f "$le_dir/renewal/$domain.conf" ] && \
            cp -a "$le_dir/renewal/$domain.conf" "$tmp_dir/letsencrypt/renewal/" 2>/dev/null
        log_dim "SSL сертификаты включены"
    fi

    # Шаблон сайта (если есть)
    if [ -d "$WEBSITE_ROOT" ] && [ -f "$WEBSITE_ROOT/index.html" ]; then
        mkdir -p "$tmp_dir/site"
        cp -a "$WEBSITE_ROOT/." "$tmp_dir/site/"
        log_dim "$(_t_or backup_site_included 'Шаблон сайта включён')"
    fi

    # Custom templates (статичный 14.3 МБ templates_catalog.json в архив не кладём — приходит из дистрибутива)
    if [ -d "$GOTELEGRAM_DIR/custom_templates" ]; then
        mkdir -p "$tmp_dir/custom_templates"
        cp -a "$GOTELEGRAM_DIR/custom_templates/." "$tmp_dir/custom_templates/" 2>/dev/null
    fi

    # MEKO V2/V3/V4 состояние (state.conf, mtproto.conf, lua/mtproto.lua)
    local _mf_dir="${MEKOFIX_DIR:-/opt/gotelegram-mekofix}"
    if [ -f "$_mf_dir/state.conf" ]; then
        mkdir -p "$tmp_dir/mekofix"
        cp "$_mf_dir/state.conf" "$tmp_dir/mekofix/state.conf" 2>/dev/null
    fi
    local _v4_etc="$_mf_dir/v4/etc" _v4_lua="$_mf_dir/v4/lua" _v4f
    for _v4f in state.conf mtproto.conf; do
        if [ -f "$_v4_etc/$_v4f" ] && [ ! -L "$_v4_etc/$_v4f" ]; then
            mkdir -p "$tmp_dir/mekofix/v4/etc"
            cp "$_v4_etc/$_v4f" "$tmp_dir/mekofix/v4/etc/$_v4f" 2>/dev/null
        fi
    done
    if [ -f "$_v4_lua/mtproto.lua" ] && [ ! -L "$_v4_lua/mtproto.lua" ]; then
        mkdir -p "$tmp_dir/mekofix/v4/lua"
        cp "$_v4_lua/mtproto.lua" "$tmp_dir/mekofix/v4/lua/mtproto.lua" 2>/dev/null
    fi

    # WARP состояние (/opt/gotelegram-warp/*, кроме бинарника wgcf)
    local _warp_dir="${WARP_DIR:-/opt/gotelegram-warp}" _wf _wbn
    if [ -d "$_warp_dir" ]; then
        for _wf in "$_warp_dir"/*; do
            [ -f "$_wf" ] && [ ! -L "$_wf" ] || continue
            _wbn=$(basename "$_wf")
            [ "$_wbn" = "wgcf" ] && continue
            mkdir -p "$tmp_dir/warp"
            cp "$_wf" "$tmp_dir/warp/$_wbn" 2>/dev/null
        done
    fi

    # Bot state (.env has BotFather token, so encrypted backups are strongly recommended)
    if [ -d "$BOT_DIR" ]; then
        mkdir -p "$tmp_dir/bot"
        [ -f "$BOT_DIR/.env" ] && cp "$BOT_DIR/.env" "$tmp_dir/bot/.env" 2>/dev/null
        # i18n.py в архив не кладём: это исполняемый код, он должен приезжать только из дистрибутива — бекап не канал доставки кода
        [ -d "$BOT_DIR/lang" ] && cp -a "$BOT_DIR/lang" "$tmp_dir/bot/" 2>/dev/null
    fi

    # Код web-админки (server.py, static) в архив не кладём: восстановление чужого архива не должно привозить исполняемое (см. restore_backup)

    # Traffic history
    if [ -f "$GOTELEGRAM_DIR/stats_history.csv" ]; then
        cp "$GOTELEGRAM_DIR/stats_history.csv" "$tmp_dir/stats_history.csv" 2>/dev/null
    fi
    if [ -f "$GOTELEGRAM_DIR/user_stats_history.csv" ]; then
        cp "$GOTELEGRAM_DIR/user_stats_history.csv" "$tmp_dir/user_stats_history.csv" 2>/dev/null
    fi
    if [ -f "$GOTELEGRAM_DIR/shared-443.json" ]; then
        cp "$GOTELEGRAM_DIR/shared-443.json" "$tmp_dir/shared-443.json" 2>/dev/null
    fi

    # Метаданные
    local ip mode engine lang port domain
    ip=$(get_server_ip)
    mode=$(config_get mode 2>/dev/null || echo "unknown")
    engine=$(config_get engine 2>/dev/null || echo "telemt")
    lang=$(type get_language &>/dev/null && get_language 2>/dev/null || echo "en")
    port=$(config_get port 2>/dev/null || echo "443")
    # Ensure port is canonical positive integer; fall back to 443 if garbage
    if ! [[ "$port" =~ ^[1-9][0-9]*$ ]] || [ "${#port}" -gt 5 ] || [ "$port" -gt 65535 ]; then
        port=443
    fi
    domain=$(config_get domain 2>/dev/null || echo "")

    cat > "$tmp_dir/metadata.json" << EOMETA
{
    "backup_version": "1.6",
    "gotelegram_version": "$GOTELEGRAM_VERSION",
    "created_at": "$(date -Iseconds)",
    "hostname": "$(hostname)",
    "ip": "$ip",
    "engine": "$engine",
    "mode": "$mode",
    "language": "$lang",
    "port": $port,
    "domain": "$domain"
}
EOMETA

    # Архивируем (в той же приватной песочнице, 0600 благодаря umask 077)
    local tar_file="${stage}/${backup_name}.tar.gz"
    if ! tar czf "$tar_file" -C "$stage" "$backup_name" 2>/dev/null; then
        log_error "$(_t_or backup_archive_err 'Ошибка создания архива')"
        rm -rf "$stage"
        return 1
    fi

    if [ ! -f "$tar_file" ]; then
        log_error "$(_t_or backup_archive_missing 'Архив не создан')"
        rm -rf "$stage"
        return 1
    fi

    # Шифруем если задан пароль
    local final_file=""
    if [ -n "$password" ]; then
        final_file="${output_dir}/${backup_name}.tar.gz.enc"
        # Пароль — через файл (0600 благодаря umask 077), не через argv: -pass pass:… читается любым локальным юзером в /proc/*/cmdline
        local pass_file="${stage}/.pass"
        printf '%s' "$password" > "$pass_file" || { rm -rf "$stage"; return 1; }
        openssl enc -aes-256-cbc -salt -pbkdf2 -in "$tar_file" -out "$final_file" -pass "file:${pass_file}" 2>/dev/null
        if [ $? -ne 0 ]; then
            log_error "$(_t_or backup_encrypt_err 'Ошибка шифрования')"
            rm -f "$final_file"
            rm -rf "$stage"
            return 1
        fi
        rm -f "$tar_file" "$pass_file"   # незашифрованный tar и файл пароля не держим ни секунды дольше нужного
        log_success "$(_t_or backup_encrypted 'Бекап зашифрован (AES-256-CBC)')"
    else
        final_file="${output_dir}/${backup_name}.tar.gz"
        # /tmp и каталог бекапов часто на разных ФС: mv здесь = копирование, при ENOSPC файл обрезан — без проверки rc и сверки суммы «успех» фиктивен
        local src_sum
        src_sum=$(sha256sum "$tar_file" 2>/dev/null | awk '{print $1}')
        if ! mv "$tar_file" "$final_file"; then
            log_error "$(_t_or backup_archive_err 'Ошибка создания архива')"
            rm -f "$final_file"
            rm -rf "$stage"
            return 1
        fi
        if [ -n "$src_sum" ] && [ "$(sha256sum "$final_file" 2>/dev/null | awk '{print $1}')" != "$src_sum" ]; then
            log_error "$(_t_or backup_archive_err 'Ошибка создания архива')"
            rm -f "$final_file"
            rm -rf "$stage"
            return 1
        fi
    fi

    # Только root: внутри секреты бота, MTProto и приватные ключи TLS
    chmod 600 "$final_file" 2>/dev/null || true

    # SHA256 подпись
    sha256sum "$final_file" > "${final_file}.sha256" 2>/dev/null
    chmod 600 "${final_file}.sha256" 2>/dev/null || true

    # Очистка
    rm -rf "$stage"

    local size
    size=$(du -h "$final_file" | cut -f1)
    if type tf &>/dev/null; then
        log_success "$(tf backup_created_fmt "$final_file" "$size")"
    else
        log_success "Бекап создан: $final_file ($size)"
    fi
    echo "$final_file"
    return 0
)

# ── Восстановление из бекапа ────────────────────────────────────────────────
_restore_backup_configs_locked() {
    local backup_dir="$1"
    [ -d "$backup_dir" ] && [ ! -L "$backup_dir" ] || return 1
    local le_dir="${LETSENCRYPT_DIR:-/etc/letsencrypt}"
    local _wf_stream="${WEB_FRONT_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-web-front.conf}"
    local _s443_stream="${SHARED443_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-shared443.conf}"
    local _mf_dir="${MEKOFIX_DIR:-/opt/gotelegram-mekofix}"
    local _warp_dir="${WARP_DIR:-/opt/gotelegram-warp}"
    local _stream_restored=0

    # Восстанавливаем telemt конфиг (атомарно, 0600 до mv)
    if [ -f "$backup_dir/config.toml" ]; then
        _backup_atomic_copy "$backup_dir/config.toml" "$TELEMT_CONFIG" 600 && \
            log_success "$(_t_or backup_restored_telemt 'telemt конфиг восстановлен')"
    fi

    # Восстанавливаем goTelegram Pro конфиг (атомарно, 0600 до mv)
    if [ -f "$backup_dir/gotelegram.json" ]; then
        _backup_atomic_copy "$backup_dir/gotelegram.json" "$GOTELEGRAM_CONFIG" 600 && \
            log_success "$(_t_or backup_restored_gotelegram 'GoTelegram конфиг восстановлен')"
    fi
    if [ -f "$backup_dir/disabled_users.json" ]; then
        _backup_atomic_copy "$backup_dir/disabled_users.json" "$GOTELEGRAM_DIR/disabled_users.json" 600 || true
    fi
    if [ -f "$backup_dir/backup_schedule.json" ]; then
        _backup_atomic_copy "$backup_dir/backup_schedule.json" "$GOTELEGRAM_DIR/backup_schedule.json" 600 || true
    fi

    # Восстанавливаем language marker (i18n)
    if [ -f "$backup_dir/.language" ]; then
        _backup_atomic_copy "$backup_dir/.language" "$GOTELEGRAM_DIR/.language" 644 && \
            log_success "$(_t_or backup_restored_lang 'Язык интерфейса восстановлен')"
    fi

    # Восстанавливаем nginx конфиг и stream-диспетчеры
    if [ -f "$backup_dir/nginx.conf" ] && [ ! -L "$backup_dir/nginx.conf" ]; then
        mkdir -p "$(dirname "$NGINX_SITE_CONF")" "$(dirname "$NGINX_SITE_LINK")"
        if _backup_atomic_copy "$backup_dir/nginx.conf" "$NGINX_SITE_CONF" 644; then
            ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"
            log_success "$(_t_or backup_restored_nginx 'nginx конфиг восстановлен')"
        fi
    fi
    if [ -d "$backup_dir/nginx-stream" ] && [ ! -L "$backup_dir/nginx-stream" ]; then
        if [ -f "$backup_dir/nginx-stream/gotelegram-web-front.conf" ]; then
            _backup_atomic_copy "$backup_dir/nginx-stream/gotelegram-web-front.conf" "$_wf_stream" 644 && _stream_restored=1
        fi
        if [ -f "$backup_dir/nginx-stream/gotelegram-shared443.conf" ]; then
            _backup_atomic_copy "$backup_dir/nginx-stream/gotelegram-shared443.conf" "$_s443_stream" 644 && _stream_restored=1
        fi
    fi
    if [ "$_stream_restored" = "1" ] && type shared443_ensure_nginx_include >/dev/null 2>&1; then
        shared443_ensure_nginx_include >/dev/null 2>&1 || true
    fi

    # Восстанавливаем SSL / Let's Encrypt structure (приватные ключи строго 0600)
    if [ -d "$backup_dir/letsencrypt" ] && [ ! -L "$backup_dir/letsencrypt" ]; then
        mkdir -p "$le_dir/live" "$le_dir/archive" "$le_dir/renewal"
        local _le_dom _le_dname _le_f _le_fn _le_mode _le_tgt _le_prefix _le_rest
        if [ -d "$backup_dir/letsencrypt/archive" ] && [ ! -L "$backup_dir/letsencrypt/archive" ]; then
            for _le_dom in "$backup_dir/letsencrypt/archive"/*; do
                [ -d "$_le_dom" ] && [ ! -L "$_le_dom" ] || continue
                _le_dname=$(basename "$_le_dom")
                case "$_le_dname" in ""|.|..|*/*) continue ;; esac
                mkdir -p "$le_dir/archive/$_le_dname"
                for _le_f in "$_le_dom"/*; do
                    [ -f "$_le_f" ] && [ ! -L "$_le_f" ] || continue
                    _le_fn=$(basename "$_le_f")
                    _le_mode=644
                    case "$_le_fn" in privkey*.pem) _le_mode=600 ;; esac
                    _backup_atomic_copy "$_le_f" "$le_dir/archive/$_le_dname/$_le_fn" "$_le_mode" || true
                done
            done
        fi
        if [ -d "$backup_dir/letsencrypt/renewal" ] && [ ! -L "$backup_dir/letsencrypt/renewal" ]; then
            for _le_f in "$backup_dir/letsencrypt/renewal"/*; do
                [ -f "$_le_f" ] && [ ! -L "$_le_f" ] || continue
                _le_fn=$(basename "$_le_f")
                _backup_atomic_copy "$_le_f" "$le_dir/renewal/$_le_fn" 644 || true
            done
        fi
        if [ -d "$backup_dir/letsencrypt/live" ] && [ ! -L "$backup_dir/letsencrypt/live" ]; then
            for _le_dom in "$backup_dir/letsencrypt/live"/*; do
                [ -d "$_le_dom" ] && [ ! -L "$_le_dom" ] || continue
                _le_dname=$(basename "$_le_dom")
                case "$_le_dname" in ""|.|..|*/*) continue ;; esac
                mkdir -p "$le_dir/live/$_le_dname"
                _le_prefix="../../archive/${_le_dname}/"
                for _le_f in "$_le_dom"/*; do
                    [ -e "$_le_f" ] || [ -L "$_le_f" ] || continue
                    _le_fn=$(basename "$_le_f")
                    if [ -L "$_le_f" ]; then
                        _le_tgt=$(readlink "$_le_f" 2>/dev/null || echo "")
                        if [[ "$_le_tgt" == "${_le_prefix}"* ]]; then
                            _le_rest="${_le_tgt#"$_le_prefix"}"
                            if [ -n "$_le_rest" ] && [[ "$_le_rest" != */* ]] && [ "$_le_rest" != "." ] && [ "$_le_rest" != ".." ]; then
                                ln -sfn "$_le_tgt" "$le_dir/live/$_le_dname/$_le_fn" 2>/dev/null || true
                            fi
                        fi
                    elif [ -f "$_le_f" ]; then
                        _le_mode=644
                        case "$_le_fn" in privkey*.pem) _le_mode=600 ;; esac
                        _backup_atomic_copy "$_le_f" "$le_dir/live/$_le_dname/$_le_fn" "$_le_mode" || true
                    fi
                done
            done
        fi
        find "$le_dir/archive" "$le_dir/live" -type f -name 'privkey*.pem' -exec chmod 600 {} + 2>/dev/null || true
        log_success "$(_t_or backup_restored_ssl 'SSL сертификаты восстановлены')"
    elif [ -d "$backup_dir/certs" ] && [ ! -L "$backup_dir/certs" ]; then
        local domain
        domain=$(config_get domain 2>/dev/null)
        case "$domain" in
            ""|null|.|..|*/*|*\\*|*..*) domain="" ;;
        esac
        if [ -n "$domain" ]; then
            local cert_dir="$le_dir/live/$domain" _cf _cfn _cmode
            mkdir -p "$cert_dir"
            for _cf in "$backup_dir/certs/"*; do
                [ -f "$_cf" ] && [ ! -L "$_cf" ] || continue
                _cfn=$(basename "$_cf")
                _cmode=644
                case "$_cfn" in privkey*.pem) _cmode=600 ;; esac
                _backup_atomic_copy "$_cf" "$cert_dir/$_cfn" "$_cmode" || true
            done
            log_success "$(_t_or backup_restored_ssl 'SSL сертификаты восстановлены')"
        fi
    fi

    # Восстанавливаем шаблон сайта (без симлинков до выдачи прав www-data)
    if [ -d "$backup_dir/site" ] && [ ! -L "$backup_dir/site" ]; then
        mkdir -p "$WEBSITE_ROOT"
        cp -RP "$backup_dir/site/." "$WEBSITE_ROOT/"
        find "$WEBSITE_ROOT" -type l -delete 2>/dev/null || true
        find "$WEBSITE_ROOT" -type d -exec chmod 755 {} + 2>/dev/null || true
        find "$WEBSITE_ROOT" -type f -exec chmod 644 {} + 2>/dev/null || true
        chown -R www-data:www-data "$WEBSITE_ROOT" 2>/dev/null || true
        log_success "$(_t_or backup_restored_site 'Шаблон сайта восстановлен')"
    fi

    # Восстанавливаем custom templates / statistics / shared-443
    if [ -d "$backup_dir/custom_templates" ] && [ ! -L "$backup_dir/custom_templates" ]; then
        mkdir -p "$GOTELEGRAM_DIR/custom_templates"
        cp -RP "$backup_dir/custom_templates/." "$GOTELEGRAM_DIR/custom_templates/" 2>/dev/null
        find "$GOTELEGRAM_DIR/custom_templates" -type l -delete 2>/dev/null || true
        log_success "Пользовательские шаблоны восстановлены"
    fi
    # Старый каталог из архива не перетирает более новый каталог дистрибутива
    if [ -f "$backup_dir/templates_catalog.json" ] && [ ! -L "$backup_dir/templates_catalog.json" ]; then
        if [ ! -f "$GOTELEGRAM_DIR/templates_catalog.json" ] \
           || [ "$backup_dir/templates_catalog.json" -nt "$GOTELEGRAM_DIR/templates_catalog.json" ]; then
            _backup_atomic_copy "$backup_dir/templates_catalog.json" "$GOTELEGRAM_DIR/templates_catalog.json" 644 || true
        fi
    fi
    if [ -f "$backup_dir/stats_history.csv" ]; then
        _backup_atomic_copy "$backup_dir/stats_history.csv" "$GOTELEGRAM_DIR/stats_history.csv" 644 && \
            log_success "История статистики восстановлена"
    fi
    if [ -f "$backup_dir/user_stats_history.csv" ]; then
        _backup_atomic_copy "$backup_dir/user_stats_history.csv" "$GOTELEGRAM_DIR/user_stats_history.csv" 644 && \
            log_success "История статистики пользователей восстановлена"
    fi
    if [ -f "$backup_dir/shared-443.json" ]; then
        _backup_atomic_copy "$backup_dir/shared-443.json" "$GOTELEGRAM_DIR/shared-443.json" 600 || true
    fi

    # MEKO V2/V3/V4 состояние
    if [ -d "$backup_dir/mekofix" ] && [ ! -L "$backup_dir/mekofix" ]; then
        if [ -f "$backup_dir/mekofix/state.conf" ] && [ ! -L "$backup_dir/mekofix/state.conf" ]; then
            _backup_atomic_copy "$backup_dir/mekofix/state.conf" "$_mf_dir/state.conf" 600 || true
        fi
        if [ -d "$backup_dir/mekofix/v4" ] && [ ! -L "$backup_dir/mekofix/v4" ]; then
            local _v4f _v4_lua_restored=0
            if [ -d "$backup_dir/mekofix/v4/etc" ] && [ ! -L "$backup_dir/mekofix/v4/etc" ]; then
                for _v4f in state.conf mtproto.conf; do
                    if [ -f "$backup_dir/mekofix/v4/etc/$_v4f" ] && [ ! -L "$backup_dir/mekofix/v4/etc/$_v4f" ]; then
                        _backup_atomic_copy "$backup_dir/mekofix/v4/etc/$_v4f" "$_mf_dir/v4/etc/$_v4f" 600 || true
                    fi
                done
            fi
            if [ -d "$backup_dir/mekofix/v4/lua" ] && [ ! -L "$backup_dir/mekofix/v4/lua" ] \
               && [ -f "$backup_dir/mekofix/v4/lua/mtproto.lua" ] && [ ! -L "$backup_dir/mekofix/v4/lua/mtproto.lua" ]; then
                if _backup_atomic_copy "$backup_dir/mekofix/v4/lua/mtproto.lua" "$_mf_dir/v4/lua/mtproto.lua" 644; then
                    _v4_lua_restored=1
                fi
            fi
            # Legacy archive migration: older backups placed mtproto.lua under mekofix/v4/etc/
            if [ "$_v4_lua_restored" = "0" ] \
               && [ -d "$backup_dir/mekofix/v4/etc" ] && [ ! -L "$backup_dir/mekofix/v4/etc" ] \
               && [ -f "$backup_dir/mekofix/v4/etc/mtproto.lua" ] && [ ! -L "$backup_dir/mekofix/v4/etc/mtproto.lua" ]; then
                _backup_atomic_copy "$backup_dir/mekofix/v4/etc/mtproto.lua" "$_mf_dir/v4/lua/mtproto.lua" 644 || true
            fi
        fi
        # Ensure traversal permissions for nfqws2 (--uid=65534:65534) under restore_backup's umask 077
        local _mfd
        for _mfd in "$_mf_dir" "$_mf_dir/v4" "$_mf_dir/v4/etc" "$_mf_dir/v4/lua"; do
            if [ -n "$_mfd" ] && [ "$_mfd" != "/" ] && [ "$_mfd" != "." ] && [ -d "$_mfd" ] && [ ! -L "$_mfd" ]; then
                chmod 755 "$_mfd" 2>/dev/null || true
            fi
        done
    fi

    # WARP состояние (/opt/gotelegram-warp/*, 0600, бинарник wgcf не принимаем из бекапа)
    if [ -d "$backup_dir/warp" ] && [ ! -L "$backup_dir/warp" ]; then
        mkdir -p "$_warp_dir"
        chmod 700 "$_warp_dir" 2>/dev/null || true
        local _wf _wbn
        for _wf in "$backup_dir/warp"/*; do
            [ -f "$_wf" ] && [ ! -L "$_wf" ] || continue
            _wbn=$(basename "$_wf")
            [ "$_wbn" = "wgcf" ] && continue
            _backup_atomic_copy "$_wf" "$_warp_dir/$_wbn" 600 || true
        done
    fi

    # Восстанавливаем состояние бота (только данные: .env, строго 0600)
    if [ -d "$backup_dir/bot" ] && [ ! -L "$backup_dir/bot" ]; then
        mkdir -p "$BOT_DIR"
        if [ -f "$backup_dir/bot/.env" ]; then
            _backup_atomic_copy "$backup_dir/bot/.env" "$BOT_DIR/.env" 600 || true
        fi
        # i18n.py и lang/ из архива не берём: архив может быть «чужим» (та же модель угроз, что у tar выше), а бот перезапускается от root — их кладёт установщик из дистрибутива
        log_success "Конфигурация Telegram-бота восстановлена"
    fi

    # Явная гарантия прав 0600 на все секреты
    [ -f "$GOTELEGRAM_CONFIG" ] && chmod 600 "$GOTELEGRAM_CONFIG" 2>/dev/null || true
    [ -f "$GOTELEGRAM_DIR/shared-443.json" ] && chmod 600 "$GOTELEGRAM_DIR/shared-443.json" 2>/dev/null || true
    [ -f "$BOT_DIR/.env" ] && chmod 600 "$BOT_DIR/.env" 2>/dev/null || true
    [ -f "$TELEMT_CONFIG" ] && chmod 600 "$TELEMT_CONFIG" 2>/dev/null || true
    return 0
}

# Stop services only AFTER acquiring the config lock; if restore fails, bring
# nginx and telemt back up so a failed restore does not leave the server down.
_restore_stop_and_apply_locked() {
    local backup_dir="$1"
    stop_telemt 2>/dev/null || true
    systemctl stop nginx 2>/dev/null || true
    if ! _restore_backup_configs_locked "$backup_dir"; then
        if command -v nginx &>/dev/null; then
            systemctl start nginx 2>/dev/null || true
        fi
        if type is_telemt_installed &>/dev/null && is_telemt_installed; then
            start_telemt 2>/dev/null || true
        fi
        return 1
    fi
    return 0
}

# Тело функции — подоболочка "( ... )": umask 077 действует на распаковку и все
# временные файлы/секреты и не протекает наружу; trap убирает tmp_dir (включая
# расшифрованный tar) на любом выходе/ошибке/отмене.
restore_backup() (
    umask 077

    local backup_file="$1"
    # ${2:-}/${3:-} обязательны: interactive_restore зовёт с одним аргументом, под set -u голый $2 ронял весь install.sh
    local password="${2:-}"
    local assume_yes="${3:-}"

    if [ ! -f "$backup_file" ]; then
        if type tf &>/dev/null; then
            log_error "$(tf backup_file_not_found_fmt "$backup_file")"
        else
            log_error "Файл не найден: $backup_file"
        fi
        return 1
    fi

    # Целостность: если рядом лежит .sha256 — сверяем ДО распаковки
    if [ -f "${backup_file}.sha256" ] && command -v sha256sum >/dev/null 2>&1; then
        local want_sum got_sum
        want_sum=$(grep -oiE '[0-9a-fA-F]{64}' "${backup_file}.sha256" 2>/dev/null | head -1 | tr 'A-F' 'a-f')
        got_sum=$(sha256sum "$backup_file" 2>/dev/null | awk '{print tolower($1)}')
        if [ -n "$want_sum" ] && [ "$want_sum" != "$got_sum" ]; then
            log_error "$(_t_or backup_sha_mismatch 'Контрольная сумма бекапа не совпала — файл повреждён или подменён')"
            log_dim "ожидалось: $want_sum"
            log_dim "получено:  ${got_sum:-—}"
            return 1
        fi
        [ -n "$want_sum" ] && log_dim "$(_t_or backup_sha_ok 'Контрольная сумма бекапа подтверждена')"
    fi

    # mktemp: фиксированный /tmp/gotelegram_restore_$$ предсказуем — локальный
    # юзер мог подложить симлинк и подставить root'у произвольный путь.
    local tmp_dir extract_dir
    tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/gotelegram_restore.XXXXXXXX") || return 1
    chmod 700 "$tmp_dir" 2>/dev/null || true
    trap '[ -n "${tmp_dir:-}" ] && rm -rf "$tmp_dir"' EXIT INT TERM HUP
    extract_dir="${tmp_dir}/extract"
    mkdir -p "$extract_dir"

    # Расшифровываем ВНУТРИ tmp_dir: любой выход/отмена/ошибка tar гарантированно удалит plaintext tar
    local tar_file=""
    if [[ "$backup_file" == *.enc ]]; then
        if [ -z "$password" ]; then
            echo -ne "  $(_t_or backup_enter_pass 'Введите пароль от бекапа'): "
            read -rs password
            echo ""
        fi
        tar_file="${tmp_dir}/decrypted.tar.gz"
        local pass_file="${tmp_dir}/.pass"
        printf '%s' "$password" > "$pass_file"
        chmod 600 "$pass_file" 2>/dev/null || true
        if ! openssl enc -aes-256-cbc -d -pbkdf2 -in "$backup_file" -out "$tar_file" -pass "file:${pass_file}" 2>/dev/null; then
            log_error "$(_t_or backup_bad_pass 'Неверный пароль или повреждённый файл')"
            rm -f "$pass_file" "$tar_file"
            return 1
        fi
        rm -f "$pass_file"
        chmod 600 "$tar_file" 2>/dev/null || true
    else
        tar_file="$backup_file"
    fi

    # Распаковываем под umask 077: --no-same-owner/--no-same-permissions не дают
    # внести setuid-root файлы, а umask 077 не даёт секретам стать 0644.
    if ! tar xzf "$tar_file" -C "$extract_dir" --no-same-owner --no-same-permissions 2>/dev/null; then
        log_error "$(_t_or backup_extract_err 'Ошибка распаковки архива')"
        return 1
    fi
    # Расшифрованный tar больше не нужен — удаляем сразу
    [ "$tar_file" != "$backup_file" ] && rm -f "$tar_file"

    # Находим папку бекапа
    local backup_dir
    backup_dir=$(find "$extract_dir" -maxdepth 1 -type d -name "gotelegram_backup_*" | head -1)
    [ -z "$backup_dir" ] && backup_dir="$extract_dir"

    # Legacy bot backups before v2.5.0 stored absolute paths directly in tar:
    # opt/gotelegram/config.json and etc/telemt/config.toml.
    if [ ! -f "$backup_dir/config.toml" ] \
       && [ ! -L "$extract_dir/etc" ] && [ ! -L "$extract_dir/etc/telemt" ] \
       && [ -f "$extract_dir/etc/telemt/config.toml" ] && [ ! -L "$extract_dir/etc/telemt/config.toml" ]; then
        cp -P "$extract_dir/etc/telemt/config.toml" "$backup_dir/config.toml" 2>/dev/null || true
    fi
    if [ ! -L "$extract_dir/opt" ] && [ ! -L "$extract_dir/opt/gotelegram" ]; then
        if [ ! -f "$backup_dir/gotelegram.json" ] && [ -f "$extract_dir/opt/gotelegram/config.json" ] && [ ! -L "$extract_dir/opt/gotelegram/config.json" ]; then
            cp -P "$extract_dir/opt/gotelegram/config.json" "$backup_dir/gotelegram.json" 2>/dev/null || true
        fi
        if [ ! -f "$backup_dir/disabled_users.json" ] && [ -f "$extract_dir/opt/gotelegram/disabled_users.json" ] && [ ! -L "$extract_dir/opt/gotelegram/disabled_users.json" ]; then
            cp -P "$extract_dir/opt/gotelegram/disabled_users.json" "$backup_dir/disabled_users.json" 2>/dev/null || true
        fi
    fi

    # Проверяем метаданные
    if [ -f "$backup_dir/metadata.json" ] && [ ! -L "$backup_dir/metadata.json" ]; then
        local bk_version bk_mode bk_ip bk_lang bk_date
        bk_version=$(jq -r '.gotelegram_version // "unknown"' "$backup_dir/metadata.json")
        bk_mode=$(jq -r '.mode // "unknown"' "$backup_dir/metadata.json")
        bk_ip=$(jq -r '.ip // "unknown"' "$backup_dir/metadata.json")
        bk_lang=$(jq -r '.language // "-"' "$backup_dir/metadata.json")
        bk_date=$(jq -r '.created_at // "-"' "$backup_dir/metadata.json")
        echo ""
        echo -e "  ${BOLD}${WHITE}📦 $(_t_or backup_label 'Бекап'):${NC}"
        echo -e "  $(_t_or backup_version_label 'Версия'): $bk_version | $(_t_or backup_mode_label 'Режим'): $bk_mode | IP: $bk_ip | $(_t_or backup_lang_label 'Язык'): $bk_lang"
        echo -e "  $(_t_or backup_date_label 'Дата'): $bk_date"
        echo ""
    fi

    if [ "$assume_yes" != "yes" ] && ! confirm "$(_t_or backup_confirm_restore 'Восстановить конфигурацию? Текущие настройки будут перезаписаны.')"; then
        return 0
    fi

    # Acquire config lock BEFORE stopping services: lock timeout (rc 75) leaves
    # live telemt/nginx untouched, and any restore error restarts them cleanly.
    if type gt_with_config_lock >/dev/null 2>&1; then
        gt_with_config_lock _restore_stop_and_apply_locked "$backup_dir" || return 1
    else
        _restore_stop_and_apply_locked "$backup_dir" || return 1
    fi

    if [ -f "$GOTELEGRAM_DIR/backup_schedule.json" ] && command -v jq >/dev/null 2>&1; then
        local restored_schedule
        restored_schedule=$(jq -r '.frequency // "off"' "$GOTELEGRAM_DIR/backup_schedule.json" 2>/dev/null || echo "off")
        case "$restored_schedule" in
            off|daily|weekly|monthly) set_backup_schedule "$restored_schedule" >/dev/null 2>&1 || true ;;
        esac
    fi

    # Код web-админки (server.py, static) из архива не восстанавливаем: подменённый server.py из «чужого» бекапа исполнился бы от root после рестарта — код только из дистрибутива
    if [ -d "$backup_dir/admin_web" ] && [ ! -L "$backup_dir/admin_web" ]; then
        rm -f "$ADMIN_WEB_DIR/token" 2>/dev/null || true
        if type install_admin_web &>/dev/null; then
            install_admin_web || log_warning "Не удалось переустановить web-админку из дистрибутива"
        else
            log_warning "Код web-админки из бекапа не восстанавливается (безопасность): при необходимости переустановите панель установщиком"
        fi
    fi

    # Запускаем сервисы: сначала nginx (чтобы stream-диспетчер :443 / mask :8443 были готовы ДО telemt)
    if command -v nginx &>/dev/null; then
        if nginx -t >/dev/null 2>&1; then
            systemctl reload nginx 2>/dev/null || systemctl start nginx 2>/dev/null || true
        else
            systemctl start nginx 2>/dev/null || true
        fi
    fi
    if is_telemt_installed && [ ! -f "/etc/systemd/system/${TELEMT_SERVICE}.service" ]; then
        install_telemt_service
    fi
    if is_telemt_installed; then
        start_telemt
    fi

    # Reconcile MEKO V4 after restore (outside _restore_backup_configs_locked to preserve lock order)
    if type config_get >/dev/null 2>&1 && [ "$(config_get mekofix 2>/dev/null || echo "")" = "v4" ] \
       && type v4_is_installed >/dev/null 2>&1; then
        V4_ROOT="${V4_ROOT:-${MEKOFIX_DIR:-/opt/gotelegram-mekofix}/v4}"
        if v4_is_installed; then
            local _r_v4_was_active=0 _r_v4_port="" _r_v4_apply_ok=0
            type v4_is_active >/dev/null 2>&1 && v4_is_active 2>/dev/null && _r_v4_was_active=1
            type _v4_state_reset >/dev/null 2>&1 && _v4_state_reset
            type _v4_state_load >/dev/null 2>&1 && _v4_state_load
            _r_v4_port="${V4_PORT:-$(config_get port 2>/dev/null || echo 443)}"
            [[ "$_r_v4_port" =~ ^[0-9]+$ ]] || _r_v4_port=443
            if type _v4_with_lock >/dev/null 2>&1 && type _v4_apply_config_change >/dev/null 2>&1; then
                if _v4_with_lock _v4_apply_config_change "$_r_v4_port" >/dev/null 2>&1; then
                    _r_v4_apply_ok=1
                else
                    log_warning "Не удалось применить восстановленные настройки MEKO V4"
                fi
            fi
            if [ "$_r_v4_apply_ok" = "1" ] && [ "$_r_v4_was_active" = "0" ] && type v4_start >/dev/null 2>&1; then
                v4_start >/dev/null 2>&1 \
                    || log_warning "Не удалось запустить MEKO V4 после восстановления бекапа"
            fi
        else
            log_warning "В бекапе включён MEKO V4, но бинарь nfqws2 ещё не установлен на этом сервере — включите V4 в меню или Telegram-боте."
        fi
    fi

    # Очищаем tmp_dir ДО рестарта gotelegram-admin, чтобы при завершении cgroup не утечь в /tmp
    rm -rf "$tmp_dir"
    tmp_dir=""

    systemctl restart gotelegram-bot 2>/dev/null || true
    systemctl restart gotelegram-admin 2>/dev/null || true

    log_success "$(_t_or backup_restore_done 'Восстановление завершено!')"
    show_proxy_info
    return 0
)

# ── Список бекапов ───────────────────────────────────────────────────────────
list_backups() {
    if [ ! -d "$BACKUP_DIR" ] || [ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]; then
        log_info "$(_t_or backup_none 'Бекапов нет')"
        return 1
    fi

    echo ""
    echo -e "  ${BOLD}${WHITE}📦 $(_t_or backup_list_title 'Доступные бекапы'):${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..60})${NC}"

    local i=1
    for f in "$BACKUP_DIR"/*.tar.gz*; do
        [ -f "$f" ] || continue
        [[ "$f" == *.sha256 ]] && continue
        local size date_str name
        size=$(du -h "$f" | cut -f1)
        name=$(basename "$f")
        date_str=$(echo "$name" | grep -oE '[0-9]{8}_[0-9]{6}' | head -1)
        local encrypted=""
        [[ "$f" == *.enc ]] && encrypted=" 🔒"
        echo -e "  ${CYAN}${i})${NC} ${name} (${size})${encrypted}"
        ((i++))
    done
    echo -e "  ${DIM}$(printf '─%.0s' {1..60})${NC}"
}

# ── Очистка старых бекапов ───────────────────────────────────────────────────
cleanup_old_backups() {
    # было 5: ручной бекап из SSH молча удалял архивы, которые бот/панель/таймер хранят по 30
    local keep="${1:-$BACKUP_KEEP_DEFAULT}"
    local count
    count=$(find "$BACKUP_DIR" -name "*.tar.gz*" ! -name "*.sha256" 2>/dev/null | wc -l)

    if [ "$count" -gt "$keep" ]; then
        local to_delete=$((count - keep))
        find "$BACKUP_DIR" -name "*.tar.gz*" ! -name "*.sha256" 2>/dev/null | sort | head -n "$to_delete" | while read -r f; do
            rm -f "$f" "${f}.sha256"
        done
        if type tf &>/dev/null; then
            log_dim "$(tf backup_cleanup_fmt "$to_delete" "$keep")"
        else
            log_dim "Удалено $to_delete старых бекапов (оставлено $keep)"
        fi
    fi
}

# ── Расписание бекапов ───────────────────────────────────────────────────────
backup_schedule_calendar() {
    case "${1:-off}" in
        off) echo "" ;;
        daily) echo "*-*-* 03:20:00" ;;
        weekly) echo "Sun 03:20:00" ;;
        monthly) echo "*-*-01 03:20:00" ;;
        *) return 1 ;;
    esac
}

set_backup_schedule() {
    local frequency="${1:-off}"
    local calendar
    if ! calendar=$(backup_schedule_calendar "$frequency"); then
        log_error "Unsupported backup schedule: $frequency"
        return 1
    fi

    mkdir -p "$GOTELEGRAM_DIR" "$BACKUP_DIR"

    if [ "$frequency" = "off" ]; then
        systemctl disable --now gotelegram-backup.timer >/dev/null 2>&1 || true
        # идущий запуск останавливаем до удаления файла юнита
        systemctl stop gotelegram-backup.service >/dev/null 2>&1 || true
        rm -f /etc/systemd/system/gotelegram-backup.timer /etc/systemd/system/gotelegram-backup.service
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl reset-failed gotelegram-backup.timer gotelegram-backup.service >/dev/null 2>&1 || true
    else
        cat > /etc/systemd/system/gotelegram-backup.service << 'EOSVC'
[Unit]
Description=goTelegram Pro backup
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
Environment=GOTELEGRAM_BACKUP_KEEP=30
ExecStart=/bin/bash -lc 'source /opt/gotelegram/lib/common.sh; source /opt/gotelegram/lib/i18n.sh; source /opt/gotelegram/lib/telemt.sh; source /opt/gotelegram/lib/website.sh; source /opt/gotelegram/lib/backup.sh; load_language "$(detect_language 2>/dev/null || echo en)"; create_backup ""; cleanup_old_backups "${GOTELEGRAM_BACKUP_KEEP:-30}"'
EOSVC

        cat > /etc/systemd/system/gotelegram-backup.timer << EOTIMER
[Unit]
Description=goTelegram Pro scheduled backup

[Timer]
OnCalendar=$calendar
Persistent=true
RandomizedDelaySec=15m
Unit=gotelegram-backup.service

[Install]
WantedBy=timers.target
EOTIMER
        systemctl daemon-reload >/dev/null 2>&1 || return 1
        systemctl enable --now gotelegram-backup.timer >/dev/null 2>&1 || return 1
    fi

    cat > "$GOTELEGRAM_DIR/backup_schedule.json" << EOSCHEDULE
{
    "frequency": "$frequency",
    "calendar": "$calendar",
    "keep": $BACKUP_KEEP_DEFAULT,
    "updated_at": "$(date -Iseconds)"
}
EOSCHEDULE
    chmod 600 "$GOTELEGRAM_DIR/backup_schedule.json" 2>/dev/null || true
    log_success "Backup schedule: $frequency"
    echo "$frequency"
}

backup_schedule_status() {
    local frequency="off" calendar=""
    if [ -f "$GOTELEGRAM_DIR/backup_schedule.json" ] && command -v jq >/dev/null 2>&1; then
        frequency=$(jq -r '.frequency // "off"' "$GOTELEGRAM_DIR/backup_schedule.json" 2>/dev/null || echo "off")
        calendar=$(jq -r '.calendar // ""' "$GOTELEGRAM_DIR/backup_schedule.json" 2>/dev/null || echo "")
    fi
    echo "frequency=$frequency calendar=$calendar"
    systemctl list-timers gotelegram-backup.timer --no-pager 2>/dev/null || true
}

# ── Интерактивный бекап ──────────────────────────────────────────────────────
interactive_backup() {
    echo ""
    echo -e "  ${BOLD}${WHITE}💾 $(_t_or backup_create_title 'Создание бекапа')${NC}"
    echo -ne "  $(_t_or backup_encrypt_prompt 'Зашифровать бекап паролем?') [Y/n]: "
    read -r use_pass

    local password=""
    if [[ ! "$use_pass" =~ ^[Nn] ]]; then
        echo -ne "  $(_t_or backup_enter_pass 'Введите пароль'): "
        read -rs password
        echo ""
        echo -ne "  $(_t_or backup_repeat_pass 'Повторите пароль'): "
        read -rs password2
        echo ""
        if [ "$password" != "$password2" ]; then
            log_error "$(_t_or backup_pass_mismatch 'Пароли не совпадают')"
            return 1
        fi
        if [ ${#password} -lt 6 ]; then
            log_error "$(_t_or backup_pass_short 'Пароль слишком короткий (минимум 6 символов)')"
            return 1
        fi
    fi

    create_backup "$password"
    cleanup_old_backups
}

# ── Интерактивное восстановление ─────────────────────────────────────────────
interactive_restore() {
    list_backups || return 1

    echo -ne "  $(_t_or backup_pick_prompt 'Номер бекапа (или путь к файлу)'): "
    read -r choice

    local backup_file=""
    if [[ "$choice" =~ ^[0-9]+$ ]]; then
        local i=1
        for f in "$BACKUP_DIR"/*.tar.gz*; do
            [ -f "$f" ] || continue
            [[ "$f" == *.sha256 ]] && continue
            if [ "$i" -eq "$choice" ]; then
                backup_file="$f"
                break
            fi
            ((i++))
        done
    elif [ -f "$choice" ]; then
        backup_file="$choice"
    fi

    if [ -z "$backup_file" ]; then
        log_error "$(_t_or backup_not_found 'Бекап не найден')"
        return 1
    fi

    restore_backup "$backup_file"
}
