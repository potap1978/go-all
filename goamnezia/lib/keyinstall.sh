#!/bin/bash
# goAmnezia pro — установка и откат по ключу goInstaller: действия key-install и key-rollback
# (ТЗ SPEC-exit-node-install-key-2026-11-10: К7.2 вызов, К8 задание, К9.1 ответ, К10 коды, К14 повтор и откат).
#
# Задание — JSON в stdin, ответ — ОДНА строка JSON К9.1 в stdout, всё прочее — в stderr. Разбор и проверки задания,
# отметка установки, реестр портов /etc/go-ports.d и сборка ответа — lib/keytask.py (только стандартная библиотека,
# запуск python3 -I из рабочего каталога в памяти); здесь — шаги установки и снятия теми же функциями, что у меню и
# моста (профиль — amnezia_profile_install, пользователь — users_add, ключ — export_conf).
#
# Установка по ключу — обычная установка Lite (ТЗ §5.5): профили, DNS и язык из задания, каждый пользователь — в своём
# профиле, условия отмечаются только при accepted=true; бота и MCP по HTTP нет. Режимы с доменом (lite_site, pro;
# EXIT-NODE-KEY-2) — дальше путём «Ленивого Pro»: сайт из пакета (<pkg_dir>/site-template), домен и сертификат
# (website_enable_pro), панель на домене; вход в неё — только в ответ (access К9.1). Отказ — до первой записи на
# ноду: на ней ничего не меняется (К10). Сбой посреди установки — продукт сам снимает своё: rc 4 — снято всё, rc 5 —
# не всё (что осталось — в W_LEFT; отметка и команда отката остаются до key-rollback, Н-28).
#
# Отметка /opt/goamnezia/.key-install.json: iid, состояние, SHA-256 задания без pkg_dir, профили, что было до
# установки (образы, контексты сборки, сеть Docker); рядом — .key-install.pkgs, полный список пакетов до установки.
# Секретов в них нет. По отметке повтор того же задания отдаёт тот же ответ без перезапусков (К14.1), а откат снимает
# только поставленное этим iid (К14.2). Ключи пользователей (приватные) живут только в users.json продукта и в
# рабочем каталоге этого вызова (tmpfs, затирается на выходе; после kill -9 — следующим вызовом, _gk_orphans).
#
# Замок установки по ключу /run/goamnezia/key-install.lock (К4 п. 13, К14.1 «установка идёт → E_BUSY») держится всё
# время вызова и снимается сам со смертью процесса. Под ним брошенная установка (отметка installing/partial, а
# команды отката нет — К7.2) снимается и ставится заново (_gk_heal).
# shellcheck disable=SC2148

GK_W=""         # рабочий каталог вызова (ga_mktemp_secret_dir): задание, ответ, ключи — затирается на выходе
GK_ACT=""       # install | rollback
GK_PY="python3"
GK_STEP=""      # шаг установки для E_INSTALL_FAILED.step (^[a-z0-9:_-]{1,32}$)
GK_IID="" GK_LANG="" GK_REF="" GK_ADDR4="" GK_ADDR6="" GK_DNS=""
GK_PROFILES=()  # «профиль порт пресет линия|-»
GK_USERS=()     # «имя профиль семейство»
GK_LFD=""       # дескриптор файла замка установки по ключу: открыт до выхода процесса (на нём flock)

# ── Ответ без python (E_USAGE, нет python3, сбой подготовки) ─────────────────────────────────────────────────────

_gk_jstr() {
    local s="${1:-}"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s=$(printf '%s' "$s" | LC_ALL=C tr -d '\000-\037\177')
    printf '"%s"' "$s"
}

# _gk_static <код> <rc> <detail JSON> <текст> — строка К9.1 в fd 3, возврат rc.
_gk_static() {
    local code="$1" rc="$2" detail="$3" msg="$4" status=refused ver=null
    # Выдача и удаление выходов (key-user-add, key-user-del) отвечают своей формой (ТЗ U1.2).
    case "${GK_ACT:-}" in
        user-add) printf '{"ok":false,"code":"%s","message":%s,"detail":%s,"exits":[]}\n' \
                      "$code" "$(_gk_jstr "$msg")" "$detail" >&3; return "$rc" ;;
        user-del) printf '{"ok":false,"code":"%s","message":%s,"detail":%s,"removed":[],"missing":[]}\n' \
                      "$code" "$(_gk_jstr "$msg")" "$detail" >&3; return "$rc" ;;
    esac
    case "$code" in E_INTERNAL|E_INSTALL_FAILED|E_ROLLBACK_FAILED) status=failed ;; esac
    [[ "${GOAMNEZIA_VERSION:-}" =~ ^[0-9][0-9A-Za-z.+-]{0,31}$ ]] && ver="\"$GOAMNEZIA_VERSION\""
    printf '{"contract":1,"iid":null,"id":"goamnezia","status":"%s","code":"%s","message":%s,"detail":%s,"changed":false,"replayed":false,"version":%s,"ref":null,"mode":null,"domain":null,"ports":[],"exits":[],"access":[],"warnings":[]}\n' \
        "$status" "$code" "$(_gk_jstr "$msg")" "$detail" "$ver" >&3
    return "$rc"
}

# _gk_os_id → «<ID>-<VERSION_ID>» из os-release, только [A-Za-z0-9._-], не длиннее 32.
_gk_os_id() {
    local f=/etc/os-release id ver s
    ga_dry && [ -n "${GOAMNEZIA_OS_RELEASE:-}" ] && f="$GOAMNEZIA_OS_RELEASE"
    id=$(grep -m1 '^ID=' "$f" 2>/dev/null | cut -d= -f2- | tr -d "\"'")
    ver=$(grep -m1 '^VERSION_ID=' "$f" 2>/dev/null | cut -d= -f2- | tr -d "\"'")
    s=$(printf '%s-%s' "${id:-unknown}" "${ver:-unknown}" | LC_ALL=C tr -cd 'A-Za-z0-9._-' | cut -c1-32)
    printf '%s' "${s:-unknown}"
}

# ── Рабочий каталог и вызов keytask.py ───────────────────────────────────────────────────────────────────────────

# Копия keytask.py и текстов — в рабочий каталог: шаг files заменяет код в /opt/goamnezia, откат его удаляет.
_gk_setup() {
    local l src="$LIB_DIR"
    # Только с меткой продукта и pid хозяина: каталог убитой установки снимает следующий вызов (_gk_tmp_sweep, Н-20).
    # Безымянный запасной `mktemp -d` уборка не узнала бы — без каталога в памяти отказ (E_INTERNAL).
    GK_W=$(ga_mktemp_secret_dir gk 2>/dev/null) || GK_W=""
    if [ -z "$GK_W" ] || [ ! -d "$GK_W" ]; then GK_W=""; return 1; fi
    chmod 700 "$GK_W" 2>/dev/null || return 1
    # Чей каталог: по pid следующий вызов отличит брошенный (kill -9 ловушку EXIT не зовёт) от живого (_gk_orphans).
    { printf '%s\n' "$$" >"$GK_W/pid"; } 2>/dev/null || return 1
    cp "$src/keytask.py" "$GK_W/keytask.py" 2>/dev/null || return 1
    mkdir -p "$GK_W/lang" "$GK_W/exits" 2>/dev/null || return 1
    chmod 700 "$GK_W/exits" 2>/dev/null || return 1
    for l in ru en; do
        cp "$src/lang/$l.d/keyinstall.sh" "$GK_W/lang/$l.sh" 2>/dev/null || true
    done
    return 0
}

_gk_cleanup() {
    [ -n "$GK_W" ] && [ -d "$GK_W" ] && ga_wipe_dir "$GK_W"
    GK_W=""
}

_gk_signal() {
    trap - TERM INT HUP EXIT
    _gk_cleanup
    exit "$1"
}

# Ссылки и реестр портов. Сухой прогон пишет только в каталоги, заданные проверкой, иначе — в рабочий каталог.
_gk_bindir() {
    if ga_dry; then printf '%s' "${GOAMNEZIA_BIN_DIR:-$GK_W/nobin}"; else printf '/usr/local/bin'; fi
}
_gk_portsdir() {
    if ga_dry; then printf '%s' "${GOAMNEZIA_PORTS_DIR:-$GK_W/noports}"; else printf '/etc/go-ports.d'; fi
}

# stderr keytask.py — в никуда: трассировка могла бы показать значение из задания.
# Н-22: снимки неудачных попыток по iid (keytask.py keystate) — вне каталога продукта; сухой прогон — только
# заданный проверкой каталог.
_gk_statedir() {
    if [ -n "${GOAMNEZIA_KEY_STATE_DIR:-}" ]; then
        printf '%s' "$GOAMNEZIA_KEY_STATE_DIR"
    elif ! ga_dry; then
        printf '/var/lib/goamnezia-key'
    fi
}

_gk_py() {
    local dry=0 sc="" sr=""
    ga_dry && dry=1
    # Сайт продукта — след «стоит» (К0 п. 6); сухой прогон — только стенд проверки.
    if type ga_site_conf_path >/dev/null 2>&1; then
        ga_site_fs_nginx_ok && sc=$(ga_site_conf_path)
        ga_site_fs_root_ok && sr=$(ga_site_root)
    fi
    "$GK_PY" -I "$GK_W/keytask.py" --work "$GK_W" --gdir "$GOAMNEZIA_DIR" --config "$CONFIG_FILE" \
        --bin "$(_gk_bindir)" --ports-dir "$(_gk_portsdir)" --state-dir "$(_gk_statedir)" \
        --version "${GOAMNEZIA_VERSION:-}" --site-conf "$sc" --site-root "$sr" --admin-dir "$ADMIN_DIR" \
        --others "$BOT_DIR:$ADMIN_DIR:$MCP_DIR" --dry "$dry" --action "$GK_ACT" \
        --lang "${GOAMNEZIA_LANG:-${LANG_CODE:-}}" "$@" 2>/dev/null
}

# Готовый ответ — в fd 3, возврат — его rc. Ответа нет (сбой keytask.py) — E_INTERNAL.
_gk_out() {
    local rc
    if [ -n "$GK_W" ] && [ -s "$GK_W/result.json" ]; then
        cat "$GK_W/result.json" >&3
        rc=$(head -c 8 "$GK_W/result.rc" 2>/dev/null | LC_ALL=C tr -cd '0-9')
        return "${rc:-1}"
    fi
    _gk_static E_INTERNAL 1 '{}' "$(t gk_e_internal)"
}

# ── Факты ноды ───────────────────────────────────────────────────────────────────────────────────────────────────

_gk_facts() {
    local l
    : >"$GK_W/containers"
    if ga_dry || command -v docker >/dev/null 2>&1; then
        docker_ps_all 2>/dev/null | cut -f1 >"$GK_W/containers"
    fi
    rm -f "$GK_W/listen" "$GK_W/listen.ok" "$GK_W/listen_tcp.ok"
    [ "$GK_ACT" = install ] || return 0
    : >"$GK_W/listen"
    if l=$(ga_pf_listeners udp 2>/dev/null); then
        printf '%s\n' "$l" | sed '/^$/d; s/^/udp|/' >>"$GK_W/listen"
        echo 1 >"$GK_W/listen.ok"
    fi
    # TCP — для режимов с доменом (443, 80 и панель на петле 1985, К11.1, Q1).
    if l=$(ga_pf_listeners tcp 2>/dev/null); then
        printf '%s\n' "$l" | sed '/^$/d; s/^/tcp|/' >>"$GK_W/listen"
        echo 1 >"$GK_W/listen_tcp.ok"
    fi
    return 0
}

# Все установленные пакеты (К0 п. 8: в W_LEFT — все, что поставила установка, с зависимостями apt и curl/jq/tar
# загрузчика, а не перечень продукта). Сбой dpkg-query — возврат 1: «неизвестно», а не «пакетов не было».
_gk_pkgs() {
    local which="$1" fx out
    if ga_dry; then
        fx="${GOAMNEZIA_DPKG_FIXTURE:-}"
        [ "$which" = now ] && fx="${GOAMNEZIA_DPKG_FIXTURE_NOW:-$fx}"
        [ -n "$fx" ] && [ -f "$fx" ] && cat "$fx"
        return 0
    fi
    command -v dpkg-query >/dev/null 2>&1 || return 1
    out=$(dpkg-query -W -f '${db:Status-Abbrev} ${Package}\n' 2>/dev/null) || return 1
    awk '$1 == "ii" {print $2}' <<<"$out"
}

# Образы продукта: собранные профили (amnezia-awgN) и скачанные с Docker Hub (amneziavpn/…).
_gk_images() {
    local which="$1" fx
    if ga_dry; then
        fx="${GOAMNEZIA_DOCKER_IMAGES_FIXTURE:-}"
        [ "$which" = now ] && fx="${GOAMNEZIA_DOCKER_IMAGES_FIXTURE_NOW:-$fx}"
        [ -n "$fx" ] && [ -f "$fx" ] && cat "$fx"
        return 0
    fi
    command -v docker >/dev/null 2>&1 || return 0
    ga_docker image ls --format '{{.Repository}}' 2>/dev/null \
        | grep -E '^(amnezia-awg[0-9]+|amneziavpn/[A-Za-z0-9._-]+)$' | sort -u
}

# Каталог контекстов сборки образов профилей (ga_amn_build_dir): /opt/amnezia; сухой прогон — только заданный
# проверкой (без него сборка идёт во временный каталог).
_gk_build_root() {
    if [ -n "${GOAMNEZIA_BUILD_ROOT:-}" ]; then
        printf '%s' "$GOAMNEZIA_BUILD_ROOT"
    elif ga_dry; then
        return 1
    else
        printf '/opt/amnezia'
    fi
}

# Контексты сборки профилей продукта, что есть сейчас (у приложения Amnezia те же имена — их не трогаем).
_gk_builds() {
    local root c
    root=$(_gk_build_root) || return 0
    for c in amnezia-awg1 amnezia-awg2 amnezia-awg3; do
        [ -e "$root/$c" ] && echo "$c"
    done
    return 0
}

# Каталог дополнений journald (logb_apply_journald); сухой прогон — только заданный проверкой.
_gk_journald_dir() {
    if [ -n "${GOAMNEZIA_JOURNALD_DIR:-}" ]; then
        printf '%s' "$GOAMNEZIA_JOURNALD_DIR"
    elif ga_dry; then
        return 1
    else
        printf '/etc/systemd/journald.conf.d'
    fi
}

# _gk_snapshot before|now. «До» берётся до первого шага (отметка, затем files — там apt-get загрузчика) и не
# перезаписывает унаследованное от брошенной установки (_gk_heal: marker inherit).
_gk_snapshot() {
    local which="$1" f="$GK_W/pkgs_$1" jd
    if [ "$which" = now ] || [ ! -e "$f" ]; then
        rm -f "$f"
        _gk_pkgs "$which" >"$f.part" && mv -f "$f.part" "$f"
        rm -f "$f.part"
    fi
    [ "$which" = before ] && [ -e "$GK_W/images_before" ] || _gk_images "$which" >"$GK_W/images_$which"
    if [ "$which" = before ]; then
        if [ ! -e "$GK_W/net_before" ]; then
            if ! ga_dry && command -v docker >/dev/null 2>&1 \
               && ga_docker network inspect "$GA_DOCKER_NET" >/dev/null 2>&1; then
                echo 1
            else
                echo 0
            fi >"$GK_W/net_before"
        fi
        [ -e "$GK_W/builds_before" ] || _gk_builds >"$GK_W/builds_before"
        # Н-19: был ли каталог journald.conf.d до установки (его создаёт logb_apply_journald).
        if [ ! -e "$GK_W/journald_before" ] && jd=$(_gk_journald_dir); then
            if [ -d "$jd" ]; then echo 1; else echo 0; fi >"$GK_W/journald_before"
        fi
        _gk_site_before
    fi
    return 0
}

# _gk_flag <файл> <команда…> — 1 или 0 в рабочий каталог по коду команды; уже есть (унаследован) — не трогать.
# _gk_cert_any <каталог LE> <домен> — есть хоть одно звено цепочки certbot домена.
_gk_cert_any() { [ -e "$1/live/$2" ] || [ -L "$1/live/$2" ] || [ -e "$1/archive/$2" ] || [ -e "$1/renewal/$2.conf" ]; }

_gk_present() { [ -e "$1" ] || [ -L "$1" ]; }
_gk_flag() {
    local f="$GK_W/$1"
    shift
    [ -e "$f" ] && return 0
    if "$@" 2>/dev/null; then echo 1; else echo 0; fi >"$f"
}

# Режимы с доменом: что было до установки — сертификат домена, каталог Let's Encrypt, каталоги и ссылка default у
# nginx, веб-корни, служба nginx. Откат (_gk_site_remove) возвращает это и не трогает чужое. Сухой прогон — только то,
# что задал стенд проверки (ga_site_fs_*_ok); служба — только на ноде.
_gk_site_before() {
    local le ndir f
    case "$GK_MODE" in lite_site|pro) ;; *) return 0 ;; esac
    if ga_site_fs_le_ok; then
        le=$(ga_site_le_dir)
        _gk_flag le_before test -d "$le"
        # Учётная запись certbot (Q8): была до установки — не наша; завёл certbot этой установки — откат её называет.
        _gk_flag le_accounts_before _gk_nonempty_dir "$le/accounts"
        # Сертификат домена был — любое звено цепочки certbot: откат снимает все три (live, archive, renewal), и чужой
        # остаток без live/ (ручная правка, сбой certbot) иначе ушёл бы вместе с ними (P-i).
        _gk_flag cert_before _gk_cert_any "$le" "$GK_DOMAIN"
    fi
    if ga_site_fs_nginx_ok; then
        ndir=$(ga_site_nginx_dir)
        _gk_flag nginx_dir_before test -d "$ndir"
        _gk_flag nginx_sa_before test -d "$ndir/sites-available"
        _gk_flag nginx_se_before test -d "$ndir/sites-enabled"
        # website_ensure_nginx снимает ссылку default (она перехватывала бы проверку Let's Encrypt) — откат вернёт.
        if [ ! -e "$GK_W/nginx_default_link" ]; then
            if [ -L "$ndir/sites-enabled/default" ]; then readlink "$ndir/sites-enabled/default"; fi \
                2>/dev/null >"$GK_W/nginx_default_link"
        fi
        # Обычный файл default (правленый вручную) он снимает тоже (Q13) — копией в рабочий каталог; keytask.py marker
        # кладёт её рядом с отметкой (.key-install.nginx-default), права и владельца — в отметку. Не наследуется:
        # самолечение файл уже вернуло, копия снимается заново.
        f="$ndir/sites-enabled/default"
        if [ ! -e "$GK_W/nginx_default_file" ] && [ -f "$f" ] && [ ! -L "$f" ]; then
            cp -p -- "$f" "$GK_W/nginx_default_file" 2>/dev/null || rm -f "$GK_W/nginx_default_file"
        fi
    fi
    ga_site_fs_root_ok && _gk_flag site_root_before test -d "$(ga_site_root)"
    ga_site_fs_acme_ok && _gk_flag acme_before test -d "$(ga_site_acme_root)"
    # Н-27: журналы и рабочий каталог certbot — не было до установки: их заведёт certbot этой установки, откат снимет.
    f=$(ga_site_le_log_dir); [ -n "$f" ] && _gk_flag le_log_before _gk_present "$f"
    f=$(ga_site_le_work_dir); [ -n "$f" ] && _gk_flag le_work_before _gk_present "$f"
    # Р5-3: certbot эта установка ещё не звала (ga_key_certbot_mark поставит 1 перед вызовом); унаследован — не трогать.
    [ -e "$GK_W/certbot_called" ] || echo 0 >"$GK_W/certbot_called"
    if ! ga_dry; then
        _gk_flag nginx_active_before systemctl is-active --quiet nginx
        _gk_flag nginx_enabled_before systemctl is-enabled --quiet nginx
    fi
    return 0
}

# task.env (значения уже прошли выражения keytask.py) → переменные GK_*.
_gk_task_load() {
    local k v
    GK_IID="" GK_LANG="" GK_REF="" GK_ADDR4="" GK_ADDR6="" GK_DNS="" GK_MODE="" GK_DOMAIN=""
    GK_SITE_SRC="" GK_SITE_ID=""
    GK_PROFILES=() GK_USERS=()
    [ -f "$GK_W/task.env" ] || return 1
    while IFS='=' read -r k v; do
        case "$k" in
            iid) GK_IID="$v" ;; lang) GK_LANG="$v" ;; ref) GK_REF="$v" ;;
            addr4) GK_ADDR4="$v" ;; addr6) GK_ADDR6="$v" ;; dns) GK_DNS="$v" ;;
            mode) GK_MODE="$v" ;; domain) GK_DOMAIN="$v" ;;
            profile) GK_PROFILES+=("$v") ;; user) GK_USERS+=("$v") ;;
        esac
    done <"$GK_W/task.env"
    # Сайт из пакета — путь и id, что проверил keytask.py probe (режимы с доменом).
    [ -f "$GK_W/site_src" ] && GK_SITE_SRC=$(head -n 1 "$GK_W/site_src")
    [ -f "$GK_W/site_id" ] && GK_SITE_ID=$(head -n 1 "$GK_W/site_id")
    [[ "$GK_IID" =~ ^[0-9a-f]{16}$ ]]
}

# ── Шаги установки ───────────────────────────────────────────────────────────────────────────────────────────────

# _gk_hold <точка> — только сухой прогон проверки (tests/test_key_install_dryrun.sh): GOAMNEZIA_KEY_TEST_HOLD=
# «<точка>:<файл>» (files, panel, keys) — на этой точке отметиться файлом <файл>.at и ждать, пока есть <файл> (не дольше 120 с), чтобы
# проверка убила установку (kill -9) или застала её идущей. Вне сухого прогона переменная не действует.
_gk_hold() {
    local spec="${GOAMNEZIA_KEY_TEST_HOLD:-}" f n=0
    ga_dry && [ -n "$spec" ] && [ "${spec%%:*}" = "$1" ] || return 0
    f="${spec#*:}"
    { : >"$f.at"; } 2>/dev/null || return 0
    while [ -e "$f" ] && [ "$n" -lt 1200 ]; do
        # Дескриптор замка sleep не получает (ga_key_main прячет его на весь вызов): убитая установка не держит
        # замок через дочерний sleep.
        sleep 0.1
        n=$((n + 1))
    done
    return 0
}

# Код — в /opt/goamnezia тем же загрузчиком, что у установки однострочником (из каталога пакета, без GitHub);
# дальше всё работает из /opt/goamnezia — каталог пакета goInstaller удаляет после install-ack. Времянки загрузчика
# (goamnezia-snap.*) — в рабочем каталоге этого вызова: после kill -9 их снимет следующий вызов вместе с ним
# (_gk_orphans), а чужие /tmp/goamnezia-snap.* (обновление из меню рядом) не трогаем.
_gk_files() {
    local here dest bindir
    here=$(cd "$SCRIPT_DIR" 2>/dev/null && pwd -P) || return 1
    dest=$(cd "$GOAMNEZIA_DIR" 2>/dev/null && pwd -P) || dest=""
    if [ "$here" != "$dest" ]; then
        [ -f "$here/bootstrap.sh" ] || return 1
        mkdir -p "$GK_W/tmp" && chmod 700 "$GK_W/tmp" || return 1
        env -u GOAMNEZIA_REF -u GOAMNEZIA_PAT -u GOAMNEZIA_EXPECT_VERSION -u GOAMNEZIA_BOOTSTRAP_CHECK \
            GOAMNEZIA_DIR="$GOAMNEZIA_DIR" GOAMNEZIA_LOCAL_TREE="$here" GOAMNEZIA_BS_LAYOUT_ONLY=1 \
            GOAMNEZIA_BRANCH="$GK_REF" GOAMNEZIA_LANG="$GK_LANG" TMPDIR="$GK_W/tmp" \
            "${BASH:-bash}" "$here/bootstrap.sh" </dev/null >&2 || return 1
        [ -f "$GOAMNEZIA_DIR/install.sh" ] && [ -f "$GOAMNEZIA_DIR/lib/keytask.py" ] || return 1
    fi
    _gk_hold files
    # Ссылку-команду (вход отката К7.2) ставит загрузчик, но только вне сухого прогона; сухой — ставим её в каталог
    # команд проверки, чтобы откат шёл тем же входом, что у goInstaller.
    bindir=$(_gk_bindir)
    if ga_dry && [ -n "${GOAMNEZIA_BIN_DIR:-}" ] && [ -d "$bindir" ]; then
        ln -sfn "$GOAMNEZIA_DIR/install.sh" "$bindir/goamnezia" || return 1
    fi
    SCRIPT_DIR="$GOAMNEZIA_DIR"
    LIB_DIR="$SCRIPT_DIR/lib"
    GA_LIB_DIR="$LIB_DIR"
    [ -n "${GOAMNEZIA_ACTIONS_JSON:-}" ] || ACTIONS_JSON="$LIB_DIR/actions.json"
    return 0
}

# Lite: адрес сервера, DNS и язык — из задания; режим без сайта и домена.
_gk_config() {
    local js
    js=$(jq -nc --arg v "$GOAMNEZIA_VERSION" --arg ip "$GK_ADDR4" --arg d "$GK_DNS" \
        '{version: $v, server_ip: $ip, client_dns: ($d | split(" ") | map(select(. != ""))), mode: "lite", domain: ""}') \
        || return 1
    ga_config_merge "$js" >&2 || return 1
    save_language "$GK_LANG" >&2 || return 1
    load_language "$GK_LANG"
    export GOAMNEZIA_SERVER_IP="$GK_ADDR4"
    return 0
}

_gk_terms() {
    local at
    at=$(_gk_py terms) || return 1
    [[ "$at" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] || return 1
    { printf '%s\n' "$at" >"$GOAMNEZIA_DIR/.disclaimer-accepted"; } 2>/dev/null
}

# Ключ каждого пользователя — .conf его профиля; Endpoint — адрес задания: IPv4 или [IPv6] (export_conf, разовый
# адрес). IPv6 из задания разрешён только на время этого шага (GA_EXPORT_TRUSTED_HOSTS, lib/export.sh).
_gk_keys() {
    local i=0 spec name prof fam ep rc=0
    GA_EXPORT_TRUSTED_HOSTS="$GK_ADDR6"
    export GOAMNEZIA_SERVER_IP="$GK_ADDR4"
    for spec in "${GK_USERS[@]}"; do
        read -r name prof fam <<<"$spec"
        ep="$GK_ADDR4"
        [ "$fam" = 6 ] && ep="[$GK_ADDR6]"
        if ! ( umask 077; export_conf "$name" "$prof" "$ep" >"$GK_W/exits/$i.conf" ); then rc=1; break; fi
        printf '%s %s\n' "$(ga_profile_line "$prof")" "$(ga_profile_field "$prof" port)" >"$GK_W/exits/$i.meta"
        i=$((i + 1))
    done
    GA_EXPORT_TRUSTED_HOSTS=""
    return "$rc"
}

# Сайт маскировки — из пакета как есть (К0 п. 1 и 5): <pkg_dir>/site-template/, его проверил keytask.py probe.
# Разворачивает тот же _website_deploy_dir_locked, что и смена шаблона в меню (deploy_template_to_nginx, уборка
# трекеров, id в config.json); каталог шаблонов — templates_catalog.json компонента, к GitHub не ходим. .template-id —
# служебный файл узла: в веб-корень не идёт, id — в .goamnezia_template_id.
_gk_site() {
    local src="" root
    [ -n "$GK_SITE_SRC" ] && [ -d "$GK_SITE_SRC" ] && [ -n "$GK_SITE_ID" ] || return 1
    # Q13: обычный файл default снимет website_ensure_nginx (шаг cert) — без копии рядом с отметкой дальше не идём.
    _gk_default_saved || return 1
    ga_site_tpl_env
    src=$(get_template_field "$GK_SITE_ID" repo_url 2>/dev/null) || src=""
    ga_with_config_lock _website_deploy_dir_locked "$GK_SITE_SRC" "$GK_SITE_ID" "$src" >&2 || return 1
    ga_site_fs_root_ok || return 0
    root=$(ga_site_root)
    rm -f "$root/.template-id" 2>/dev/null
    [ -f "$root/index.html" ] && [ ! -e "$root/.template-id" ]
}

# Домен и сертификат Let's Encrypt — тем же website_enable_pro, что у «Ленивого Pro» и смены режима: nginx, vhost,
# выпуск, режим и домен в config.json, путь панели. Сайт уже развёрнут (index.html на месте) — шаблон модуль не
# скачивает. Адрес панели в поток ошибок не печатается (GA_SITE_SECRET_QUIET).
_gk_cert() {
    local GA_DEPS_FAIL_KIND="" GA_ERR_CODE=""
    GK_STEP=cert
    if ! GA_SITE_SECRET_QUIET=1 website_enable_pro "$GK_DOMAIN" "" "$GK_MODE" >&2; then
        case "$GA_ERR_CODE" in
            nginx_install_failed)
                case "$GA_DEPS_FAIL_KIND" in
                    lock)  GK_STEP=nginx:lock ;;
                    dns)   GK_STEP=nginx:dns ;;
                    space) GK_STEP=nginx:space ;;
                    *)     GK_STEP=nginx:package ;;
                esac ;;
            certbot_install_failed)
                case "$GA_DEPS_FAIL_KIND" in
                    lock)  GK_STEP=cert:lock ;;
                    dns)   GK_STEP=cert:dns ;;
                    space) GK_STEP=cert:space ;;
                    *)     GK_STEP=cert:package ;;
                esac ;;
        esac
        return 1
    fi
    [ "$(ga_site_cert_kind)" = letsencrypt ] && [ "$(ga_site_mode)" = "$GK_MODE" ]
}

# Р5-3: certbot звала эта установка — в отметку (certbot_called) до вызова certbot: крючок перед ним зовёт
# _website_issue_cert_locked (lib/website.sh). Убитый certbot тоже оставляет учётную запись и журналы. Признак
# наследует самолечение; без него откат не называет учётную запись и журналы certbot при чужом сертификате (Q8 а,
# № 16, К0 п. 10). Только на шаге cert установки по ключу (меню и «Ленивый Pro» — мимо); не записалось — certbot не
# зовём, шаг cert не удался.
ga_key_certbot_mark() {
    [ "$GK_ACT" = install ] && [ "$GK_STEP" = cert ] && [ -n "$GK_W" ] && [ -d "$GK_W" ] || return 0
    _gk_py marker certbot
}

# Панель на домене: служба — тем же _panel_ensure_local, что у «Ленивого Pro»; путь выдал шаг cert. Пароль — новый,
# только в ответ (access К9.1, keytask.py access): в python — потоком (в argv его видел бы любой пользователь машины),
# на диске — лишь хеш (server.py --set-password).
_gk_panel() {
    local path pw url
    _panel_ensure_local >&2 || return 1
    path=$(_cfg '.panel.miniapp_path')
    ga_site_panel_path_valid "$path" || return 1
    pw=$("$GK_PY" -I -c 'import secrets, string
a = string.ascii_letters + string.digits
print("".join(secrets.choice(a) for _ in range(20)))') || return 1
    if ga_dry; then
        ga_dry_echo "admin-web/server.py --set-password --login=admin"
    elif ! printf '%s\n' "$pw" | GOAMNEZIA_DIR="$GOAMNEZIA_DIR" GOAMNEZIA_ADMIN_DIR="$ADMIN_DIR" \
            "$GK_PY" "$ADMIN_DIR/server.py" --set-password --login=admin >/dev/null 2>&1; then
        pw=""
        return 1
    fi
    _panel_password_pending_clear
    url=$(_site_panel_url "$GK_DOMAIN" "$path")
    if ! printf '%s\n%s\n' "$url" "$pw" | _gk_py access admin; then
        pw="" url=""
        return 1
    fi
    pw="" url=""
    return 0
}

# The goInstaller contract allows a short substep in detail.step. Only send
# known values, never the text returned by APT or the Docker daemon.
_gk_docker() {
    local GA_DEPS_FAIL_KIND="" GA_ERR_CODE=""
    GK_STEP=docker
    if ! docker_ensure_installed >&2; then
        case "$GA_ERR_CODE" in
            docker_unsupported_runtime) GK_STEP=docker:podman ;;
            docker_not_running) GK_STEP=docker:service ;;
            docker_api_unavailable) GK_STEP=docker:api ;;
            docker_install_failed)
                case "$GA_DEPS_FAIL_KIND" in
                    lock) GK_STEP=docker:lock ;;
                    dns) GK_STEP=docker:dns ;;
                    space) GK_STEP=docker:space ;;
                    *) GK_STEP=docker:package ;;
                esac ;;
        esac
        return 1
    fi
    if ! docker_ensure_network >&2; then
        case "$GA_ERR_CODE" in
            docker_network_overlap) GK_STEP=docker:overlap ;;
            docker_network_firewall) GK_STEP=docker:firewall ;;
            docker_network_space) GK_STEP=docker:space ;;
            *) GK_STEP=docker:network ;;
        esac
        return 1
    fi
}

# Install all apt dependencies required for GK_MODE in a single upfront batch so
# unattended-upgrades cannot grab the dpkg lock between docker, qr, nginx and certbot.
_gk_deps() {
    local -a profs=(core) profs_no_qr=(core)
    local GA_DEPS_FAIL_KIND="" GA_DEPS_QR_UNAVAILABLE=""
    if ! (command -v docker >/dev/null 2>&1 && docker --version 2>/dev/null | grep -qi podman); then
        profs+=(docker)
        profs_no_qr+=(docker)
    fi
    profs+=(qr)
    # Both lite_site and pro invoke website_enable_pro (nginx + certbot) during key-install.
    case "$GK_MODE" in
        lite_site|pro)
            profs+=(web tls)
            profs_no_qr+=(web tls)
            ;;
    esac
    GK_STEP=deps
    if ga_dry; then
        _ga_ensure_deps >&2 || return 1
        return 0
    fi
    type deps_install_missing >/dev/null 2>&1 || return 1
    if ! deps_install_missing --yes "${profs[@]}" >&2; then
        # Keep optional qrencode in the single upfront batch, but never let an unavailable
        # optional package abort key-install; never retry lock/space/dns or critical failures.
        if [ -z "$GA_DEPS_FAIL_KIND" ] && [ "${GA_DEPS_QR_UNAVAILABLE:-}" = 1 ]; then
            log_warning "$(t deps_install_retry)"
            GA_DEPS_FAIL_KIND=""
            GA_DEPS_QR_UNAVAILABLE=""
            if deps_install_missing --yes "${profs_no_qr[@]}" >&2; then
                return 0
            fi
        fi
        case "$GA_DEPS_FAIL_KIND" in
            lock)  GK_STEP=deps:lock ;;
            dns)   GK_STEP=deps:dns ;;
            space) GK_STEP=deps:space ;;
            *)     GK_STEP=deps:package ;;
        esac
        return 1
    fi
    return 0
}

_gk_install_steps() {
    local spec p port preset line name prof fam GA_KEY_DEPS_BATCHED=1
    GK_STEP=marker
    _gk_py marker set installing || return 1
    GK_STEP=files
    _gk_files || return 1
    _gk_deps || return 1
    init_dirs
    GK_STEP=config
    _gk_config || return 1
    GK_STEP=docker
    docker_ensure_installed >&2 || return 1
    docker_ensure_network >&2 || return 1
    for spec in "${GK_PROFILES[@]}"; do
        read -r p port preset line <<<"$spec"
        [ "$line" = "-" ] && line=""
        GK_STEP="profile:$p"
        amnezia_profile_install "$p" "$port" "$preset" "" "$line" >&2 || return 1
    done
    GK_STEP=users
    for spec in "${GK_USERS[@]}"; do
        read -r name prof fam <<<"$spec"
        users_add "$name" "$name" "$prof" >&2 || return 1
    done
    GK_STEP=terms
    _gk_terms || return 1
    case "$GK_MODE" in
        lite_site|pro)
            GK_STEP=site
            _gk_site || return 1
            _gk_cert || return 1
            _gk_hold panel
            GK_STEP=panel
            _gk_panel || return 1
            ;;
    esac
    GK_STEP=finish
    _ga_mark_installed >&2
    [ "$(_cfg '.installed')" = true ] || return 1
    _gk_py registry write || return 1
    GK_STEP=keys
    _gk_keys || return 1
    _gk_hold keys
    return 0
}

# ── Снятие (сбой установки, key-rollback) ────────────────────────────────────────────────────────────────────────

# _gk_dir_sys <путь без «..»> — 0, если путь мелкий (глубина меньше 2) или системный: внутри /usr, /etc, /proc, /sys,
# /dev, /boot, /bin, /sbin, /lib*; или сам системный каталог глубины 2 (/var/lib, /home/<имя>, /run/<что-то>).
_gk_dir_sys() {
    case "$1" in
        //*|*/|*/../*|*/..|*/./*|*/.) return 0 ;;
        /*/*) ;;
        *) return 0 ;;
    esac
    case "$1" in
        /usr/*|/etc/*|/proc/*|/sys/*|/dev/*|/boot/*|/bin/*|/sbin/*|/lib/*|/lib32/*|/lib64/*|/libx32/*) return 0 ;;
        /var/*/*|/home/*/*|/run/*/*|/snap/*/*) return 1 ;;
        /var/*|/home/*|/run/*|/snap/*) return 0 ;;
    esac
    return 1
}

# Каталог, который можно удалить целиком (P1): абсолютный, и путь — и как записан (без «..»: realpath -ms), и после
# разбора ссылок (realpath -m) — не системный по _gk_dir_sys. /opt/goamnezia, /opt/goamnezia-admin и временные
# каталоги проходят; /opt/../etc, /var/lib, /usr/local — нет.
_gk_dir_ok() {
    local d="${1:-}" n="" r=""
    case "$d" in
        /*) ;;
        *) return 1 ;;
    esac
    case "$d" in *$'\n'*) return 1 ;; esac
    n=$(realpath -ms -- "$d" 2>/dev/null) || n=""
    r=$(realpath -m -- "$d" 2>/dev/null) || r=""
    if [ -z "$n" ] || [ -z "$r" ]; then
        # realpath без -m (macOS, busybox) — тот же разбор в python.
        { IFS= read -r n; IFS= read -r r; } < <("${GK_PY:-python3}" -c 'import os, sys
p = sys.argv[1]
print(os.path.normpath(p)); print(os.path.realpath(p))' "$d" 2>/dev/null)
    fi
    [ -n "$n" ] && [ -n "$r" ] || return 1
    ! _gk_dir_sys "$n" && ! _gk_dir_sys "$r"
}

# Профили этой установки — из отметки (К14.2: контейнер amnezia-awgN с тем же именем мог поставить не продукт, а
# приложение Amnezia на свободный слот). Поля нет (сбой до записи отметки) — профили задания этого вызова; нет и
# их — все три (отметка сборки до EXIT-NODE-KEY-1).
_gk_profiles() {
    local out spec
    if out=$(_gk_py marker get profiles); then
        grep -xE 'awg[1-3]' <<<"$out"
        return 0
    fi
    if [ "${#GK_PROFILES[@]}" -gt 0 ]; then
        for spec in "${GK_PROFILES[@]}"; do printf '%s\n' "${spec%% *}"; done
        return 0
    fi
    printf '%s\n' awg1 awg2 awg3
}

# Обычный файл sites-enabled/default (Q13): нет его (или это ссылка) — 0; есть — 0, только если копия рядом с отметкой
# и её права в отметке уже есть.
_gk_default_saved() {
    local f
    ga_site_fs_nginx_ok || return 0
    f="$(ga_site_nginx_dir)/sites-enabled/default"
    [ -f "$f" ] && [ ! -L "$f" ] || return 0
    [ -f "$GOAMNEZIA_DIR/.key-install.nginx-default" ] && _gk_py marker get nginx_default_file >/dev/null
}

# ga_key_nginx_default_restore — Q13: обычный файл sites-enabled/default, который сняла установка по ключу, — на место
# из копии рядом с отметкой (.key-install.nginx-default) с правами и владельцем из отметки. Зовут откат
# (_gk_site_remove) и «Удалить всё» (install.sh). 0 — вернули или возвращать нечего (копии нет, файл на месте — его не
# трогаем); 1 — не вышло, путь файла — в stdout (откат пишет его в left, «Удалить всё» называет человеку).
ga_key_nginx_default_restore() {
    local g="$GOAMNEZIA_DIR" c f mode="" uid="" gid=""
    c="$g/.key-install.nginx-default"
    { [ -e "$c" ] || [ -L "$c" ]; } || return 0
    ga_site_fs_nginx_ok || return 0
    f="$(ga_site_nginx_dir)/sites-enabled/default"
    { [ -e "$f" ] || [ -L "$f" ]; } && return 0
    read -r mode uid gid < <(jq -r '.nginx_default_file | "\(.mode) \(.uid) \(.gid)"' "$g/.key-install.json" \
        2>/dev/null)
    if [ -f "$c" ] && [ ! -L "$c" ] && [[ "$mode" =~ ^0[0-7]{3}$ ]] && [[ "$uid" =~ ^[0-9]{1,10}$ ]] \
       && [[ "$gid" =~ ^[0-9]{1,10}$ ]] && [ -d "${f%/*}" ] && [ ! -L "${f%/*}" ] && cp -- "$c" "$f" 2>/dev/null; then
        # Права или владелец не встали — файл не оставляем: повторный откат вернёт его заново.
        if chmod "$mode" "$f" 2>/dev/null && { [ "$(id -u)" != 0 ] || chown "$uid:$gid" "$f" 2>/dev/null; }; then
            return 0
        fi
        rm -f "$f" 2>/dev/null
    fi
    printf '%s\n' "$f"
    return 1
}

# ga_key_wipe_traces — R14-1 (К11.2): следы установки по ключу вне каталога продукта — для «Удалить всё» (install.sh),
# до сноса каталога продукта: по его отметке видно, кто создал каталог реестра. Снимает свой файл реестра портов
# (<каталог реестра>/goamnezia.json, только его), сам каталог реестра — только если его создала установка
# (ports_dir_created в отметке) и он пуст, и свой каталог снимков неудачных попыток (Н-22). Без этого после сноса
# новая установка по ключу получала E_PRODUCT_PRESENT (реестр — след продукта), откат — E_IID_CONFLICT, а соседи по
# реестру видели занятыми порты, которых уже нет. Пути на ноде — боевые (/etc/go-ports.d, /var/lib/goamnezia-key);
# переменные с путями — только в сухом прогоне, без них сухой прогон ничего не трогает.
# 0 — снято или снимать нечего; 1 — не вышло, пути того, что осталось, — в stdout по одному в строке.
ga_key_wipe_traces() {
    local pd="" sd="" reg m left=""
    if ga_dry; then
        pd="${GOAMNEZIA_PORTS_DIR:-}"
        sd="${GOAMNEZIA_KEY_STATE_DIR:-}"
    else
        pd=/etc/go-ports.d
        sd=/var/lib/goamnezia-key
    fi
    if [ -n "$pd" ]; then
        reg="$pd/goamnezia.json"
        if [ -e "$reg" ] || [ -L "$reg" ]; then
            rm -f -- "$reg" 2>/dev/null
            { [ -e "$reg" ] || [ -L "$reg" ]; } && left+="$reg"$'\n'
        fi
        # Каталог общий: пустой, но созданный не установкой (соседом, руками) — остаётся.
        m="$GOAMNEZIA_DIR/.key-install.json"
        if [ -f "$m" ] && [ ! -L "$m" ] && [ -d "$pd" ] && [ ! -L "$pd" ] \
           && jq -e '.ports_dir_created == true' "$m" >/dev/null 2>&1; then
            rmdir -- "$pd" 2>/dev/null
        fi
    fi
    if [ -n "$sd" ]; then
        # Каталог снимков — целиком свой; ссылка — снимаем только её (по ссылке в чужое не ходим).
        if [ -L "$sd" ]; then
            rm -f -- "$sd" 2>/dev/null
        elif [ -e "$sd" ]; then
            rm -rf -- "${sd:?}" 2>/dev/null
        fi
        { [ -e "$sd" ] || [ -L "$sd" ]; } && left+="$sd"$'\n'
    fi
    [ -z "$left" ] && return 0
    printf '%s' "$left"
    return 1
}

# _gk_nonempty_dir <каталог> — 0, если каталог есть и в нём что-то лежит.
_gk_nonempty_dir() { [ -d "$1" ] && [ -n "$(ls -A "$1" 2>/dev/null)" ]; }

# _gk_le_real <путь> — Р5-4: каталог по боевому пути настоящий. Путь абсолютный, как записан (без «.», «..», «//» и
# «/» в конце); сам последний компонент — каталог, не ссылка; его путь после разбора ссылок (cd -P) — разобранный путь
# родителя плюс то же имя. Родитель может быть ссылкой: /var/log, вынесенный на другой диск, — можно.
_gk_le_real() {
    local d="${1:-}" p r
    case "$d" in
        /*) ;;
        *) return 1 ;;
    esac
    case "$d" in *$'\n'*|*//*|*/./*|*/../*|*/.|*/..|*/) return 1 ;; esac
    [ -d "$d" ] && [ ! -L "$d" ] || return 1
    p="${d%/*}"
    p=$(cd -P "${p:-/}" 2>/dev/null && pwd) || return 1
    r=$(cd -P "$d" 2>/dev/null && pwd) || return 1
    [ -n "$p" ] && [ "$r" = "${p%/}/${d##*/}" ]
}

# Каталог Let's Encrypt или certbot, который откат удаляет целиком (Q8, Н-27): настоящий каталог, не ссылка; боевой
# путь /etc/letsencrypt, /var/log/letsencrypt, /var/lib/letsencrypt — по одному правилу _gk_le_real (Р5-4) или —
# только в сухом прогоне — каталог стенда, годный для _gk_dir_ok (тот считает системным всё под /etc и боевой путь не
# пропустил бы). Иное (путь подменён на ноде) — не удаляем: остаток в left.
_gk_le_dir_ok() {
    local d="${1:-}"
    [ -d "$d" ] && [ ! -L "$d" ] || return 1
    case "$d" in
        /etc/letsencrypt|/var/log/letsencrypt|/var/lib/letsencrypt) _gk_le_real "$d" ;;
        *) ga_dry && _gk_dir_ok "$d" ;;
    esac
}

# _gk_le_foreign <каталог LE> <домен своего сертификата> — 0, если в каталоге есть сертификат не этого домена (live,
# archive, renewal): появился после установки (Q8, К14.2) — каталог не удаляем, снят только свой. Домена нет (своего
# сертификата нет: был до установки) — чужим считается любой.
_gk_le_foreign() {
    local le="$1" d="$2" sub n
    for sub in live archive renewal; do
        while IFS= read -r n; do
            case "$sub:$n" in
                live:README) ;;
                "live:$d"|"archive:$d"|"renewal:$d.conf") [ -n "$d" ] || return 0 ;;
                *) return 0 ;;
            esac
        done < <(ls -A "$le/$sub" 2>/dev/null)
    done
    return 1
}

# _gk_certbot_remove <домен своего сертификата | пусто> — часть certbot отката: сертификат этой установки, каталог
# Let's Encrypt с учётной записью certbot, журнал и рабочий каталог certbot. Общая для режимов с доменом и lite после
# самолечения брошенной установки с доменом (Р5б-1; домена нет — своего сертификата нет, чужим считается любой). Что
# было до установки — флаги отметки (_gk_site_before; у lite — унаследованные); поля нет — не трогаем. Не снялось — в
# remove_left (откат неполный, rc 5); оставлено намеренно — в kept (W_LEFT, откат полный). Каталог Let's Encrypt (Q8):
# не было до установки — удаляется целиком с учётной записью certbot, если в нём нет чужого сертификата (тогда
# остаётся, в kept — dir:<каталог>/accounts, если учётная запись есть); был — учётная запись, которую завела установка,
# остаётся и называется (dir:<каталог>/accounts в kept). Журналы certbot (Н-27): не было до установки — удаляются;
# при чужом сертификате (№ 16) — остаются и называются (dir:<журнал> в kept). Называется — только если certbot звала
# эта установка или брошенная, которую она лечила (Р5-3, № 17).
_gk_certbot_remove() {
    local d="$1" left="$GK_W/remove_left" le own_cert="" foreign own_cb k lg
    le=$(ga_site_le_dir)
    # Сертификат, выпущенный этой установкой (до неё его не было), — certbot delete; нет certbot — файлы.
    if [ -n "$d" ] && ga_site_fs_le_ok && [ "$(_gk_py marker get cert_before)" = 0 ]; then
        own_cert=1
        if [ -e "$le/live/$d" ] || [ -e "$le/archive/$d" ] || [ -e "$le/renewal/$d.conf" ]; then
            if ! ga_dry && command -v certbot >/dev/null 2>&1; then
                certbot delete --non-interactive --cert-name "$d" >/dev/null 2>&1 || true
            fi
            rm -rf "${le:?}/live/$d" "${le:?}/archive/$d" 2>/dev/null
            rm -f "$le/renewal/$d.conf" 2>/dev/null
        fi
    fi
    # Чужой сертификат в каталоге Let's Encrypt (при любом le_before): каталог остаётся (Q8 а), журналы certbot — тоже
    # (№ 16, К0 п. 11).
    foreign=""
    ga_site_fs_le_ok && _gk_present "$le" && _gk_le_foreign "$le" "${own_cert:+$d}" && foreign=1
    # Р5-3: учётная запись и журналы certbot — этой установки, только если certbot звала она (или брошенная, которую
    # она лечила). Не звала — их завёл чужой certbot: не трогаем и не называем. Отметка без поля (прежняя версия) —
    # как звала: называем, как раньше.
    own_cb=1
    [ "$(_gk_py marker get certbot_called)" = 0 ] && own_cb=""
    if ga_site_fs_le_ok && { [ -e "$le" ] || [ -L "$le" ]; }; then
        case "$(_gk_py marker get le_before)" in
            0)
                if [ -n "$foreign" ]; then
                    # Каталог остаётся ради чужого сертификата; учётную запись certbot при le_before=0 завела эта
                    # установка, если certbot звала она, — она и называется (Q8 а), если есть.
                    [ -n "$own_cb" ] && _gk_nonempty_dir "$le/accounts" && echo "dir:$le/accounts" >>"$GK_W/kept"
                else
                    _gk_le_dir_ok "$le" && rm -rf "$le" 2>/dev/null
                    { [ -e "$le" ] || [ -L "$le" ]; } && echo "dir:$le" >>"$left"
                fi
                ;;
            1)
                [ -n "$own_cb" ] && [ "$(_gk_py marker get le_accounts_before)" = 0 ] \
                    && _gk_nonempty_dir "$le/accounts" && echo "dir:$le/accounts" >>"$GK_W/kept"
                ;;
        esac
    fi
    if [ -n "$own_cert" ] && { [ -e "$le/live/$d" ] || [ -e "$le/archive/$d" ] || [ -e "$le/renewal/$d.conf" ]; }; then
        echo "cert:$d" >>"$left"
    fi
    # Н-27: журнал и рабочий каталог certbot, которых до установки не было, — после certbot delete (он пишет журнал).
    # Только настоящий каталог; не снялся — откат неполный. Были или неизвестно — не трогаем и не называем. № 16:
    # в Let's Encrypt чужой сертификат — в них записи и замок чужого certbot: не удаляем, называем в W_LEFT (если
    # certbot звала эта установка, Р5-3; иначе они чужие — не называем).
    for k in le_log le_work; do
        if [ "$k" = le_log ]; then lg=$(ga_site_le_log_dir); else lg=$(ga_site_le_work_dir); fi
        [ -n "$lg" ] && _gk_present "$lg" || continue
        [ "$(_gk_py marker get "${k}_before")" = 0 ] || continue
        if [ -n "$foreign" ]; then
            [ -n "$own_cb" ] && echo "dir:$lg" >>"$GK_W/kept"
            continue
        fi
        _gk_le_dir_ok "$lg" && rm -rf "$lg" 2>/dev/null
        _gk_present "$lg" && echo "dir:$lg" >>"$left"
    done
}

# Сайт режимов с доменом (EXIT-NODE-KEY-2 п. 5, К14): vhost, веб-корни, хук и таймер продления (website_wipe; сухой
# прогон — то же на стенде проверки), сертификат этой установки, nginx — каким был до неё (ссылка default, каталоги,
# служба). Что было до установки — из отметки (_gk_site_before); поля нет — не трогаем. Что снять не вышло — в
# remove_left (откат неполный, rc 5); что оставлено намеренно — в kept (W_LEFT, откат полный). Сертификат, каталог
# Let's Encrypt и журналы certbot — _gk_certbot_remove. Режим lite — только она и только с флагами certbot,
# унаследованными от брошенной установки с доменом, которая certbot звала (Р5б-1, Р5в-1); обычный lite сайта и certbot
# не трогает.
_gk_site_remove() {
    local left="$GK_W/remove_left" mode d le ndir root acme sdir t="" f ndr="" nf
    mode=$(_gk_py marker get mode) || return 0
    case "$mode" in
        lite_site|pro) ;;
        # Р5б-1: самолечение брошенной установки с доменом в lite — её флаги certbot (le_before, le_log_before,
        # le_work_before, certbot_called) в отметке lite (marker inherit). Что завёл её certbot и осталось при чужом
        # сертификате, откат, сбой шага и самолечение lite снимают или называют по тем же правилам; домена нет —
        # своего сертификата нет. Р5в-1: certbot брошенная не звала (certbot_called false) — всё в Let's Encrypt и
        # журналах certbot завёл человек (lite туда не пишет): не трогаем и не называем. Поля нет — как звала (own_cb).
        lite)
            { _gk_py marker get le_before || _gk_py marker get le_log_before || _gk_py marker get le_work_before; } \
                >/dev/null 2>&1 && [ "$(_gk_py marker get certbot_called)" != 0 ] && _gk_certbot_remove ""
            return 0
            ;;
        *) return 0 ;;
    esac
    GK_SITE_WIPED=1
    d=$(_gk_py marker get domain) || d=""
    [[ "$d" =~ ^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$ ]] && [[ "$d" != *..* ]] || d=""
    le=$(ga_site_le_dir); ndir=$(ga_site_nginx_dir); root=$(ga_site_root); acme=$(ga_site_acme_root)
    sdir=$(ga_site_systemd_dir)
    if ! ga_dry; then
        website_wipe >/dev/null 2>&1
    else
        _website_remove_vhost_locked >/dev/null 2>&1
        ga_site_fs_le_ok && rm -f "$le/renewal-hooks/deploy/goamnezia-nginx-reload.sh" 2>/dev/null
        ga_site_fs_systemd_ok && rm -f "$sdir/goamnezia-cert-renew.timer" "$sdir/goamnezia-cert-renew.service" 2>/dev/null
        ga_site_fs_root_ok && _gk_dir_ok "$root" && rm -rf "$root" 2>/dev/null
        ga_site_fs_acme_ok && _gk_dir_ok "$acme" && rm -rf "$acme" 2>/dev/null
    fi
    # Пустые веб-корни, что были до установки, — на месте.
    ga_site_fs_root_ok && [ "$(_gk_py marker get site_root_before)" = 1 ] && [ ! -e "$root" ] && mkdir -p "$root" 2>/dev/null
    ga_site_fs_acme_ok && [ "$(_gk_py marker get acme_before)" = 1 ] && [ ! -e "$acme" ] && mkdir -p "$acme" 2>/dev/null
    _gk_certbot_remove "$d"
    if ga_site_fs_nginx_ok; then
        t=$(_gk_py marker get nginx_default_link) || t=""
        f="$ndir/sites-enabled/default"
        if [ -n "$t" ] && [ -d "$ndir/sites-enabled" ] && [ ! -e "$f" ] && [ ! -L "$f" ]; then
            ln -s "$t" "$f" 2>/dev/null
        fi
        # Обычный файл default — из копии (Q13); не вышло — откат неполный, копия остаётся для повторного.
        if [ -f "$GOAMNEZIA_DIR/.key-install.nginx-default" ] && [ ! -e "$f" ] && [ ! -L "$f" ]; then
            if nf=$(ga_key_nginx_default_restore); then ndr=1; else echo "file:$nf" >>"$left"; fi
        fi
        # Сироты записи vhost после kill -9 (website.sh: копия ${conf}.prev.XXXXXX, времянка ${conf}.XXXXXX) — в них путь
        # панели. До установки vhost не было (иначе отказ «продукт стоит»), значит такие имена — наши. Ссылки не трогаем.
        f=$(ga_site_conf_path)
        for nf in "$f".prev.?????? "$f".??????; do
            [ -f "$nf" ] && [ ! -L "$nf" ] || continue
            rm -f -- "$nf" 2>/dev/null
            [ -e "$nf" ] && echo "file:$nf" >>"$left"
        done
        [ "$(_gk_py marker get nginx_se_before)" = 0 ] && rmdir "$ndir/sites-enabled" 2>/dev/null
        [ "$(_gk_py marker get nginx_sa_before)" = 0 ] && rmdir "$ndir/sites-available" 2>/dev/null
        [ "$(_gk_py marker get nginx_dir_before)" = 0 ] && rmdir "$ndir" 2>/dev/null
        for f in "$(ga_site_conf_path)" "$(ga_site_link_path)"; do
            { [ -e "$f" ] || [ -L "$f" ]; } && echo "file:$f" >>"$left"
        done
    fi
    if ga_site_fs_root_ok && [ -e "$root" ]; then
        if [ "$(_gk_py marker get site_root_before)" != 1 ] || [ -n "$(ls -A "$root" 2>/dev/null)" ]; then
            echo "dir:$root" >>"$left"
        fi
    fi
    # Служба nginx — как до установки: не работала — остановить, не включалась — выключить; ссылку или файл default
    # вернули — перечитать.
    if ! ga_dry && command -v systemctl >/dev/null 2>&1; then
        [ "$(_gk_py marker get nginx_enabled_before)" = 0 ] && systemctl disable nginx >/dev/null 2>&1
        if [ "$(_gk_py marker get nginx_active_before)" = 0 ]; then
            systemctl stop nginx >/dev/null 2>&1
        elif [ -n "$t" ] || [ -n "$ndr" ]; then
            systemctl reload nginx >/dev/null 2>&1
        fi
    fi
    return 0
}

# Н-28: команда отката — то, без чего `goamnezia --action=key-rollback --json` не запустится: ссылки goamnezia и
# goamnezia-mcp в каталоге команд, install.sh и lib/ каталога продукта; с ней отметка и снимки рядом (по ним повтор
# знает, что снимать). Остальное в каталоге продукта — не она.
_gk_cmd_entry() {
    case "$1" in
        install.sh|lib|.key-install.json|.key-install.pkgs|.key-install.nginx-default) return 0 ;;
    esac
    return 1
}

# Копия команды отката — с правами оригинала (в том числе каталог без права записи): снять её — вернув себе запись.
_gk_cmd_bk_drop() {
    [ -e "$1" ] || return 0
    chmod -R u+w "$1" 2>/dev/null
    rm -rf "$1" 2>/dev/null
}

# Н-28: команда отката — последней и только при пустом остатке. Сначала копия (в рабочем каталоге вызова), потом
# ссылки, install.sh и lib/, отметка со снимками, сам каталог. Не снялось что-то из этого — всё возвращается из
# копии и в остатке каталог продукта (rc 5): повтор key-rollback командой на ноде запускается. Не снялась ссылка —
# в остатке и она (file:, Р5-1). Убили посреди — ссылок уже нет, отметка ещё есть: установка лечит брошенную
# (_gk_heal), откат идёт из дерева пакета.
_gk_cmd_remove() {
    local left="$1" d="$GOAMNEZIA_DIR" bindir bk="$GK_W/cmd" l stuck=""
    bindir=$(_gk_bindir)
    _gk_cmd_bk_drop "$bk"
    if ! mkdir -p "$bk/bin" 2>/dev/null \
       || { { [ -e "$d" ] || [ -L "$d" ]; } && ! cp -RPp "$d" "$bk/tree" 2>/dev/null; }; then
        _gk_cmd_bk_drop "$bk"
        echo "dir:$d" >>"$left"
        return 1
    fi
    for l in goamnezia goamnezia-mcp; do
        [ -L "$bindir/$l" ] || [ -e "$bindir/$l" ] || continue
        cp -RPp "$bindir/$l" "$bk/bin/$l" 2>/dev/null || { _gk_cmd_bk_drop "$bk"; echo "dir:$d" >>"$left"; return 1; }
    done
    for l in goamnezia goamnezia-mcp; do
        { [ -L "$bindir/$l" ] || [ -e "$bindir/$l" ]; } || continue
        rm -f "$bindir/$l" 2>/dev/null
        { [ -L "$bindir/$l" ] || [ -e "$bindir/$l" ]; } && stuck+=" $l"
    done
    if [ -L "$d" ]; then
        # Каталог продукта — ссылкой: снимаем только её (по ссылке в чужое не ходим).
        rm -f "$d" 2>/dev/null
    elif [ -e "$d" ]; then
        rm -rf "${d:?}/install.sh" "${d:?}/lib" 2>/dev/null
        rm -f "$d/.key-install.pkgs" "$d/.key-install.nginx-default" "$d/.key-install.json" 2>/dev/null
        rmdir "$d" 2>/dev/null
    fi
    if [ ! -e "$d" ] && [ ! -L "$d" ] && [ ! -L "$bindir/goamnezia" ] && [ ! -e "$bindir/goamnezia" ] \
       && [ ! -L "$bindir/goamnezia-mcp" ] && [ ! -e "$bindir/goamnezia-mcp" ]; then
        _gk_cmd_bk_drop "$bk"
        return 0
    fi
    # Вернуть: каталог (недостающее в нём), затем ссылки. Что не вернулось — проверит повтор; в остатке — каталог.
    if [ -e "$bk/tree" ] || [ -L "$bk/tree" ]; then
        if [ ! -e "$d" ] && [ ! -L "$d" ]; then
            cp -RPp "$bk/tree" "$d" 2>/dev/null
        elif [ -d "$d" ] && [ ! -L "$d" ] && [ -d "$bk/tree" ]; then
            cp -RPp "$bk/tree/." "$d/" 2>/dev/null
        fi
    fi
    for l in goamnezia goamnezia-mcp; do
        { [ -L "$bk/bin/$l" ] || [ -e "$bk/bin/$l" ]; } || continue
        [ -L "$bindir/$l" ] || [ -e "$bindir/$l" ] || cp -RPp "$bk/bin/$l" "$bindir/$l" 2>/dev/null
    done
    _gk_cmd_bk_drop "$bk"
    for l in $stuck; do echo "file:$bindir/$l" >>"$left"; done
    echo "dir:$d" >>"$left"
    return 1
}

# Всё, что ставит установка; что снять не вышло — строкой «вид:имя» в remove_left. Каталоги продукта удаляются,
# только если всё прочее снялось; команда отката с отметкой и снимками — последними и только при пустом остатке
# (_gk_cmd_remove): иначе они нужны повторному key-rollback, отметка остаётся в состоянии partial.
_gk_remove_all() {
    local p c i n unit d e root before profs left="$GK_W/remove_left" drop_icmp="" jd jb
    : >"$left"
    : >"$GK_W/kept"
    GK_SITE_WIPED=0
    drop_icmp=$(_cfg '.options.drop_icmp' 2>/dev/null)
    # Таймеры и службы продукта — первыми: тик quota/watch/stats посреди снятия ждал бы замка и после отката заново
    # создал бы каталог продукта или журнал.
    type timers_remove >/dev/null 2>&1 && timers_remove >/dev/null 2>&1
    if ! ga_dry; then
        for unit in goamnezia-bot.service goamnezia-admin.service goamnezia-mcp-http.service goamnezia-pages.service \
                    goamnezia-backup.timer goamnezia-backup.service goamnezia-logbudget.timer \
                    goamnezia-logbudget.service goamnezia-logrotate.timer goamnezia-logrotate.service; do
            systemctl disable --now "$unit" >/dev/null 2>&1 || true
            rm -f "/etc/systemd/system/$unit" 2>/dev/null || true
            [ -e "/etc/systemd/system/$unit" ] && echo "unit:$unit" >>"$left"
        done
    fi
    profs=$(_gk_profiles)
    # Профили — как «Удалить профиль»: контейнер, правила изоляции и портов, ключи сервера.
    for p in $profs; do
        ga_profile_installed "$p" 2>/dev/null || continue
        amnezia_profile_remove "$p" >/dev/null 2>&1 || true
    done
    if ga_dry || command -v docker >/dev/null 2>&1; then
        for p in $profs; do
            c="amnezia-$p"
            docker_container_gone "$c" && continue
            docker_rm "$c" >/dev/null 2>&1 || true
            for i in 1 2 3 4 5 6 7 8 9 10; do
                docker_container_gone "$c" && break
                ga_dry && break
                sleep 0.5
            done
            docker_container_gone "$c" || echo "container:$c" >>"$left"
        done
        # Н-21: висячие слои прерванной сборки профиля — по метке продукта.
        docker_prune_build_layers || true
        # Сеть продукта — если её создала эта установка. Чужой контейнер в ней (приложение Amnezia) — остаётся.
        if ! ga_dry && [ "$(_gk_py marker get net_before)" != 1 ] \
           && ga_docker network inspect "$GA_DOCKER_NET" >/dev/null 2>&1; then
            n=$(ga_docker network inspect -f '{{len .Containers}}' "$GA_DOCKER_NET" 2>/dev/null)
            if [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -gt 0 ]; then
                echo "network:$GA_DOCKER_NET" >>"$GK_W/kept"
            elif ! ga_docker network rm "$GA_DOCKER_NET" >/dev/null 2>&1; then
                echo "network:$GA_DOCKER_NET" >>"$left"
            fi
        fi
    fi
    # Контексты сборки профилей этой установки (/opt/amnezia/amnezia-awgN), которых до установки не было. Не знаем,
    # что было, — не трогаем.
    if root=$(_gk_build_root) && { before=$(_gk_py marker get builds_before) \
           || { [ -f "$GK_W/builds_before" ] && before=$(cat "$GK_W/builds_before"); }; }; then
        for p in $profs; do
            c="amnezia-$p"
            [ -e "$root/$c" ] || continue
            grep -qxF "$c" <<<"$before" && continue
            rm -rf "${root:?}/$c" 2>/dev/null
            [ -e "$root/$c" ] && echo "dir:$root/$c" >>"$left"
        done
    fi
    _gk_site_remove
    if ! ga_dry; then
        type ga_kmod_remove >/dev/null 2>&1 && [ -f "$(ga_kmod_state_file 2>/dev/null)" ] && ga_kmod_remove wipe >/dev/null 2>&1
        type share_revoke_all >/dev/null 2>&1 && share_revoke_all >/dev/null 2>&1
        # Сайт продукта — только если он есть: перечитывание nginx соседа (goVLESS) без нужды не трогаем.
        # Режимы с доменом сайт уже сняли (_gk_site_remove) и вернули пустой веб-корень, если он был до установки.
        if [ "$GK_SITE_WIPED" != 1 ] && type website_wipe >/dev/null 2>&1 \
           && { [ -e "$(ga_site_conf_path)" ] || [ -d "$(ga_site_root)" ]; }; then
            website_wipe >/dev/null 2>&1
        fi
        type ga_edge_rules_remove >/dev/null 2>&1 && ga_edge_rules_remove >/dev/null 2>&1
        [ "$drop_icmp" = true ] && iptables -D INPUT -p icmp --icmp-type echo-request -j DROP >/dev/null 2>&1
        type logb_remove_logrotate >/dev/null 2>&1 && logb_remove_logrotate >/dev/null 2>&1
        rm -f /etc/sysctl.d/99-goamnezia.conf /run/goamnezia-logbudget.state 2>/dev/null || true
        rm -f /var/log/goamnezia*.log* 2>/dev/null || true
        rmdir /opt/amnezia/awg /opt/amnezia 2>/dev/null || true
    else
        [ -n "${GOAMNEZIA_LOG_FILE:-}" ] && rm -f "$LOG_FILE" 2>/dev/null
        [ -n "${GOAMNEZIA_AUDIT_LOG:-}" ] && rm -f "$AUDIT_LOG" 2>/dev/null
    fi
    if jd=$(_gk_journald_dir); then
        if [ -f "$jd/99-goamnezia.conf" ]; then
            rm -f "$jd/99-goamnezia.conf" 2>/dev/null
            ga_dry || systemctl restart systemd-journald >/dev/null 2>&1 || true
        fi
        # Н-19: каталог создала установка (до неё его не было) и в нём ничего нет — убрать. Не знаем, был ли, —
        # не трогаем.
        jb=$(_gk_py marker get journald_dir_before) || jb=$(cat "$GK_W/journald_before" 2>/dev/null)
        [ "$jb" = 0 ] && [ -d "$jd" ] && [ ! -L "$jd" ] && rmdir "$jd" 2>/dev/null
    fi
    _gk_py registry remove || echo "registry:$(_gk_portsdir)/goamnezia.json" >>"$left"
    if [ ! -s "$left" ]; then
        for d in "$BOT_DIR" "$ADMIN_DIR" "$MCP_DIR"; do
            [ -e "$d" ] || continue
            _gk_dir_ok "$d" || { echo "dir:$d" >>"$left"; continue; }
            rm -rf "$d" 2>/dev/null
            [ -e "$d" ] && echo "dir:$d" >>"$left"
        done
        d="$GOAMNEZIA_DIR"
        if [ ! -L "$d" ] && [ -e "$d" ]; then
            if ! _gk_dir_ok "$d"; then
                echo "dir:$d" >>"$left"
            else
                # Н-28: команда отката (install.sh, lib/) с отметкой и снимками — не здесь, а последними (_gk_cmd_remove).
                for e in "$d"/* "$d"/.[!.]* "$d"/..?*; do
                    [ -e "$e" ] || [ -L "$e" ] || continue
                    _gk_cmd_entry "${e##*/}" && continue
                    rm -rf "$e" 2>/dev/null
                done
                for e in "$d"/* "$d"/.[!.]* "$d"/..?*; do
                    [ -e "$e" ] || [ -L "$e" ] || continue
                    _gk_cmd_entry "${e##*/}" && continue
                    echo "dir:$d" >>"$left"
                    break
                done
            fi
        fi
    fi
    type ga_mcp_dropin_remove >/dev/null 2>&1 && { ga_mcp_dropin_remove >/dev/null 2>&1 || true; }
    if ! ga_dry; then
        # Н-24, Р5-2: в конце снятия, после всех юнитов (и goamnezia-cert-renew из website_wipe): daemon-reload, и
        # снятые юниты продукта не висят в failed (not-found failed до перезагрузки).
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl reset-failed 'goamnezia-*' >/dev/null 2>&1 || true
    fi
    [ -s "$left" ] || _gk_cmd_remove "$left"
    [ ! -s "$left" ]
}

# Сбой шага установки: отметка «partial», снять всё; вышло — rc 4, нет — rc 5 и что осталось. changed (К9.1) — у
# rc 5 всегда, у rc 4 — если на ноде что-то осталось (пакеты, образы — W_LEFT).
_gk_fail() {
    local step="${GK_STEP:-unknown}"
    [[ "$step" =~ ^[a-z0-9:_-]{1,32}$ ]] || step=unknown
    _gk_py marker set partial
    _gk_snapshot now
    _gk_py left
    # Н-22: повтор с тем же iid считает поставленное этой попыткой своим (снимок «до» у него — уже с ним).
    _gk_py keystate fail
    if _gk_remove_all; then
        _gk_py emit E_INSTALL_FAILED --rc 4 --detail "{\"product\":\"goamnezia\",\"step\":\"$step\"}" --left \
            --changed-if-left
    else
        _gk_py emit E_INSTALL_FAILED --rc 5 --detail "{\"product\":\"goamnezia\",\"step\":\"$step\"}" --left \
            --changed
    fi
}

# Брошенная установка (probe → heal, под замком установки по ключу): снять своё тем же _gk_remove_all, что и сбой
# шага, — по её отметке (профили, сеть, контексты сборки, каталог реестра); что было на ноде до неё, наследуем.
# Отметку не переписываем: снялось не всё — она остаётся как есть, ответ rc 5 и W_LEFT; снялось — её уже нет.
_gk_heal() {
    GK_STEP=heal
    : >"$GK_W/healed"
    _gk_py marker inherit
    _gk_snapshot now
    _gk_py left
    if ! _gk_remove_all; then
        _gk_py emit E_INSTALL_FAILED --rc 5 --detail '{"product":"goamnezia","step":"heal"}' --left --changed
        return 1
    fi
    rm -f "$GK_W/left.json" "$GK_W/remove_left" "$GK_W/kept" "$GK_W/pkgs_now" "$GK_W/images_now"
    return 0
}

# Рабочие каталоги убитых вызовов (kill -9 ловушку EXIT не зовёт; в них ключи выходов и задание): .gk.* рядом со
# своим, свой не трогаем; только каталог (не ссылка) нашего владельца с именем по шаблону ga_mktemp_secret_dir.
# Живой вызов (ждёт замка, чтобы ответить E_BUSY) узнаём по pid в каталоге; каталог без pid — только старше минуты.
_gk_orphans() {
    local base d pid
    [ -n "$GK_W" ] || return 0
    base=$(dirname "$GK_W")
    for d in "$base"/.gk.*; do
        [ "$d" != "$GK_W" ] && [ -d "$d" ] && [ ! -L "$d" ] && [ -O "$d" ] || continue
        [[ "${d##*/}" =~ ^\.gk\.([0-9]{1,10}\.)?[A-Za-z0-9]{6,16}$ ]] || continue
        pid=$(head -c 16 "$d/pid" 2>/dev/null | LC_ALL=C tr -cd '0-9')
        if [ -n "$pid" ]; then
            kill -0 "$pid" 2>/dev/null && continue
        else
            [ -n "$(find "$d" -maxdepth 0 -mmin +1 2>/dev/null)" ] || continue
        fi
        ga_wipe_dir "$d"
    done
    _gk_tmp_sweep
    return 0
}

# _gk_tmp_sweep — временные файлы и каталоги продукта, брошенные убитыми процессами (Н-20, К0 п. 8: «/tmp — в том
# числе после убитой установки»). Только свои: имя по шаблону ga_mktemp (goamnezia-<метка>.<pid>.<6 знаков>) или
# ga_mktemp_secret (.<префикс продукта>.<pid>.<8 знаков>), владелец — мы, не ссылка, процесса <pid> уже нет.
_gk_tmp_sweep() {
    local dir e name pid seen=" "
    for dir in "${TMPDIR:-/tmp}" "$(ga_secret_tmpdir 2>/dev/null)" /dev/shm "${LOCK_DIR:-}"; do
        [ -n "$dir" ] && [ -d "$dir" ] && [ ! -L "$dir" ] || continue
        case "$seen" in *" $dir "*) continue ;; esac
        seen="$seen$dir "
        for e in "$dir"/goamnezia-* "$dir"/.[a-z]*; do
            [ -e "$e" ] && [ ! -L "$e" ] && [ -O "$e" ] || continue
            name="${e##*/}"
            if [[ "$name" =~ ^goamnezia-[a-z0-9_-]{1,32}\.([0-9]{1,10})\.[A-Za-z0-9]{6}$ ]]; then
                pid="${BASH_REMATCH[1]}"
            elif [[ "$name" =~ ^\.(goamnezia|goamnezia-conf|gacap|gaval|galim|gai1|garestore|garb|dockerwrite)\.([0-9]{1,10})\.[A-Za-z0-9]{8}$ ]]; then
                pid="${BASH_REMATCH[2]}"
            else
                continue
            fi
            [ "$pid" = "$$" ] && continue
            { kill -0 "$pid" 2>/dev/null || [ -e "/proc/$pid" ]; } && continue
            if [ -d "$e" ]; then ga_wipe_dir "$e"; else ga_wipe_file "$e"; fi
        done
    done
    return 0
}

# ── Действия под общим замком ────────────────────────────────────────────────────────────────────────────────────

_gk_install_locked() {
    _gk_facts
    _gk_py probe || return 0
    _gk_orphans
    _gk_task_load || { _gk_py emit E_INTERNAL; return 0; }
    case "$(head -n 1 "$GK_W/probe" 2>/dev/null)" in
        replay)
            # К14.1: тот же iid и то же задание — ключи заново из users.json, ничего не перезапускается.
            GK_STEP=keys
            if _gk_keys; then
                _gk_py emit OK --replayed --full
            else
                _gk_py emit E_INSTALL_FAILED --rc 5 --detail '{"product":"goamnezia","step":"keys"}'
            fi
            return 0 ;;
        heal)
            # Сняли брошенную — дальше как на чистой ноде: проверки следов и портов заново.
            _gk_heal || return 0
            _gk_facts
            _gk_py probe || return 0
            [ "$(head -n 1 "$GK_W/probe" 2>/dev/null)" = proceed ] || { _gk_py emit E_INTERNAL; return 0; }
            ;;
        proceed) ;;
        *) _gk_py emit E_INTERNAL; return 0 ;;
    esac
    # Н-22: снимки неудачных попыток других iid — не наши (их остаток назвали их ответы сбоя).
    _gk_py keystate others
    _gk_snapshot before
    if ! _gk_install_steps; then
        _gk_fail
        return 0
    fi
    # Н-29: висячие слои прежних сборок профиля (образ убитой попытки после пересборки — <none> с меткой продукта) —
    # и после удачной установки, до снимка «после». Здесь — под замком конфигурации: все сборки продукта (профиль,
    # ядро, починка) идут под ним, другой сейчас нет.
    docker_prune_build_layers || true
    # Н-23: снимок сразу после установки — в отметку «done» ляжет своя разница (pkgs_own, images_own).
    _gk_snapshot now
    if ! _gk_py marker set "done"; then
        GK_STEP=finish
        _gk_fail
        return 0
    fi
    _gk_py emit OK --changed --full
    return 0
}

_gk_rollback_locked() {
    _gk_facts
    _gk_py probe || return 0
    _gk_orphans
    case "$(head -n 1 "$GK_W/probe" 2>/dev/null)" in
        nothing)
            # Н-22: установки нет, а неудачные попытки этого iid оставили пакеты или образы — назвать, что из них
            # ещё стоит, и забыть снимок (полный откат, ответ которого назвал остаток).
            if _gk_py keystate has; then
                _gk_snapshot now
                _gk_py left
                _gk_py emit OK --left
                _gk_py keystate drop
            else
                _gk_py emit OK
            fi
            return 0 ;;
        remove) ;;
        *) _gk_py emit E_INTERNAL; return 0 ;;
    esac
    _gk_py marker set partial
    _gk_snapshot now
    _gk_py left
    if _gk_remove_all; then
        _gk_py emit OK --changed --left
        _gk_py keystate drop
    else
        _gk_py emit E_ROLLBACK_FAILED --left --changed
    fi
    return 0
}

# Каталог замков, созданный этим вызовом, после отказа — убрать (К10: на ноде ничего не менялось); после полного
# снятия установки — убрать целиком, как «Удалить всё»: откат rc 0 и (Н-30) сбой шага rc 4, каталога продукта нет.
# Файл замка установки по ключу — вместе с ним (замок держим до выхода, файл без имени ему не мешает; следующий
# вызов сверяет, что взял замок на файле, который лежит по пути). Отметка проверки зависимостей (deps-*.ok,
# lib/deps.sh) — тоже: её пишет этот вызов.
_gk_lock_tidy() {
    local had="$1" rc="$2"
    ga_dry && [ -z "${GOAMNEZIA_LOCK_DIR:-}" ] && return 0
    if { { [ "$GK_ACT" = rollback ] && [ "$rc" = 0 ]; } || { [ "$GK_ACT" = install ] && [ "$rc" = 4 ]; }; } \
       && [ ! -e "$GOAMNEZIA_DIR" ] && [ ! -L "$GOAMNEZIA_DIR" ]; then
        if [ "$LOCK_DIR" = /run/goamnezia ]; then
            rm -rf "$LOCK_DIR" 2>/dev/null
        else
            rm -f "$LOCK_FILE" "$LOCK_DIR/key-install.lock" "$LOCK_DIR"/deps-*.ok 2>/dev/null
            rmdir "$LOCK_DIR" 2>/dev/null
        fi
        return 0
    fi
    [ "$had" = 0 ] || return 0
    case "$rc" in
        0) [ "$GK_ACT" = rollback ] || return 0 ;;
        2|3|4) ;;
        *) return 0 ;;
    esac
    rm -f "$LOCK_FILE" "$LOCK_DIR/key-install.lock" "$LOCK_DIR"/deps-*.ok 2>/dev/null
    rmdir "$LOCK_DIR" 2>/dev/null
    return 0
}

# Замок установки по ключу (К4 п. 13, К14.1: «установка с этим iid идёт → E_BUSY»): берётся без ожидания и
# держится до выхода процесса — flock на открытом файле, со смертью процесса снимается сам (kill -9 тоже). Он же у
# отката: откат не идёт поверх живой установки по ключу и не принимает её рабочий каталог за брошенный.
# 0 — взят; 75 — занят; 1 — файл замка не открыть.
_gk_key_lock() {
    local f="$LOCK_DIR/key-install.lock"
    mkdir -p "$LOCK_DIR" 2>/dev/null
    { exec {GK_LFD}>>"$f"; } 2>/dev/null || { GK_LFD=""; return 1; }
    _gk_py lock "$GK_LFD" "$f"
}

# ── Выходы на стоящем продукте: key-user-add, key-user-del (ТЗ U1, U1.1, U1.2) ────────────────────────────────
# Продукт уже стоит (по ключу или вручную). Пользователей заводит и снимает тот же users_add / users_del, что у
# панели и бота, под замком конфигурации продукта; решение по каждому выходу — keytask.py uplan, до изменений.
# Ключ выхода — только файлом 0600 в рабочем каталоге (tmpfs) и в строке ответа; в журналы и stderr не идёт.

# Факты ноды для uplan: профили, публичные адреса интерфейсов, версия Docker, имена пользователей (без ключей).
# enabled и off — правило выдачи ключа в продукте (export_conf): выключен, если .enabled == false у пользователя
# или .active == false у пира на профиле; сравнение с false явное — `false // true` в jq даёт true.
_gk_user_facts() {
    local profs="" p j
    ga_users_load j || return 1
    jq -c '[.users[]? | {name, profiles: ((.peers // {}) | keys), enabled: (.enabled != false),
        off: [(.peers // {}) | to_entries[] | select(.value.active == false) | .key]}]' <<<"$j" >"$GK_W/unames.json" \
        || return 1
    j=""
    : >"$GK_W/uprof"
    if ga_profiles_load profs 2>/dev/null; then
        for p in $profs; do
            printf '%s %s %s %s\n' "$p" "$(ga_profile_line "$p" 2>/dev/null)" \
                "$(ga_profile_field "$p" port 2>/dev/null)" \
                "$(ga_config_get ".profiles.$p.enabled" 2>/dev/null)" >>"$GK_W/uprof"
        done
    fi
    { ga_edge_list 2>/dev/null || true; } >"$GK_W/own4"
    { ga_site_own_ips6 2>/dev/null || true; } >"$GK_W/own6"
    { ga_docker_json_field "$(ga_docker_version_raw 2>/dev/null)" Version 2>/dev/null || true; } >"$GK_W/docker"
    return 0
}

_gk_user_add_locked() {
    local -a plan=() made=()
    local spec name prof fam addr ex is_main ep i=0 step="" trust="" n left=0
    _gk_user_facts || { _gk_py emit E_INTERNAL; return 1; }
    _gk_py uplan || return 0
    mapfile -t plan <"$GK_W/uplan"
    for spec in "${plan[@]}"; do
        read -r name prof fam addr ex is_main <<<"$spec"
        [ "$is_main" = 1 ] && trust+=" $addr"
        [ "$ex" = 1 ] && continue
        if ! users_add "$name" "$name" "$prof" >&2; then step=users; break; fi
        made+=("$name")
    done
    if [ -z "$step" ]; then
        # Основной адрес запроса (addr4 / addr6) сверил goInstaller: за NAT его на интерфейсе может не быть — для
        # export_conf он доверенный на этот вызов; остальные адреса uplan нашёл на интерфейсах.
        GA_EXPORT_TRUSTED_HOSTS="${trust# }"
        for spec in "${plan[@]}"; do
            read -r name prof fam addr ex is_main <<<"$spec"
            ep="$addr"
            [ "$fam" = 6 ] && ep="[$addr]"
            if ! ( umask 077; export_conf "$name" "$prof" "$ep" >"$GK_W/exits/$i.conf" ); then step=keys; break; fi
            printf '%s %s\n' "$(ga_profile_line "$prof")" "$(ga_profile_field "$prof" port)" >"$GK_W/exits/$i.meta"
            i=$((i + 1))
        done
        GA_EXPORT_TRUSTED_HOSTS=""
    fi
    if [ -z "$step" ]; then
        _gk_py emit OK
        return 0
    fi
    # Сбой — заведённых этим вызовом снимаем; бывшие до вызова не трогаем.
    for n in "${made[@]}"; do
        users_del "$n" >&2 || left=1
    done
    _gk_py emit E_INSTALL_FAILED --rc "$([ "$left" = 0 ] && echo 4 || echo 5)" \
        --detail "{\"product\":\"goamnezia\",\"step\":\"$step\"}"
    return 0
}

_gk_user_del_locked() {
    local -a names=()
    local n
    ga_users_intact || { _gk_py emit E_INTERNAL; return 1; }
    mapfile -t names <"$GK_W/udel"
    : >"$GK_W/uremoved"
    : >"$GK_W/umissing"
    for n in "${names[@]}"; do
        if ! users_exists "$n"; then
            printf '%s\n' "$n" >>"$GK_W/umissing"
            continue
        fi
        if ! users_del "$n" >&2; then
            # users_del при сбое применения оставляет пользователя выключенным — на ноде уже не как до вызова.
            _gk_py emit E_INSTALL_FAILED --rc 5 --detail '{"product":"goamnezia","step":"user-del"}'
            return 0
        fi
        printf '%s\n' "$n" >>"$GK_W/uremoved"
    done
    _gk_py emit OK
    return 0
}

# ── Вход ─────────────────────────────────────────────────────────────────────────────────────────────────────────

# ga_key_main <аргументы install.sh> — зовёт main() install.sh для --action=key-install | key-rollback |
# key-user-add | key-user-del.
ga_key_main() {
    exec 3>&1 1>&2
    local a act="" bad=0 json=0 rc=0 had_lock=0
    for a in "$@"; do
        case "$a" in
            --action=key-install|--action=key-rollback|--action=key-user-add|--action=key-user-del)
                [ -z "$act" ] || bad=1
                act="${a#--action=key-}" ;;
            --json)
                [ "$json" = 0 ] || bad=1
                json=1 ;;
            *) bad=1 ;;
        esac
    done
    # К7.2: вызов — всегда с --json; без него — E_USAGE (P3).
    [ "$json" = 1 ] || bad=1
    case "${GOAMNEZIA_LANG:-}" in
        ru|en) type load_language >/dev/null 2>&1 && load_language "$GOAMNEZIA_LANG" ;;
    esac
    # Форма ответа (К9.1 или выдачи выходов) — по действию, и у отказа разбора аргументов тоже.
    GK_ACT="$act"
    if [ "$bad" = 1 ] || [ -z "$act" ]; then
        _gk_static E_USAGE 64 '{}' "$(t gk_e_usage)"
        return $?
    fi
    GK_PY=python3
    ga_dry && GK_PY="${GOAMNEZIA_KEY_PYTHON:-python3}"
    if ! command -v "$GK_PY" >/dev/null 2>&1; then
        local os
        os=$(_gk_os_id)
        _gk_static E_OS_UNSUPPORTED 3 "{\"os\":$(_gk_jstr "$os")}" "$(tf gk_e_os "$os")"
        return $?
    fi
    if ! _gk_setup; then
        _gk_cleanup
        _gk_static E_INTERNAL 1 '{}' "$(t gk_e_internal)"
        return $?
    fi
    trap '_gk_cleanup' EXIT
    trap '_gk_signal 143' TERM
    trap '_gk_signal 130' INT
    trap '_gk_signal 129' HUP
    # К8: задание — stdin; терминал вместо задания — то же, что пустое задание.
    if [ -t 0 ]; then
        : >"$GK_W/stdin"
    else
        local lim=65537
        case "$GK_ACT" in user-add|user-del) lim=4097 ;; esac
        head -c "$lim" 2>/dev/null >"$GK_W/stdin" || : >"$GK_W/stdin"
    fi
    chmod 600 "$GK_W/stdin" 2>/dev/null
    if ! _gk_py check; then
        _gk_out
        return $?
    fi
    if ! ga_dry && [ "$(id -u)" != 0 ]; then
        _gk_py emit E_NOT_ROOT
        _gk_out
        return $?
    fi
    [ -d "$LOCK_DIR" ] && had_lock=1
    _gk_key_lock
    rc=$?
    # Сухой прогон без каталога замков проверки (/run/goamnezia не создать) — как ga_with_config_lock без flock.
    [ "$rc" = 1 ] && ga_dry && rc=0
    case "$rc" in
        0)
            # Замок установки по ключу и fd 3 (ответ goInstaller) — не детям: долгоживущий процесс, запущенный
            # установкой (воркер зеркала, раздача, демон), держал бы key-install.lock вечно (E_BUSY каждому
            # следующему вызову), а goInstaller не дождался бы конца stdout. На время вызова bash прячет оба fd
            # в копии с FD_CLOEXEC: замок остаётся за этим процессом, exec-нутые дети их не получают.
            if [ -n "${GK_LFD:-}" ]; then
                GA_LOCK_QUIET=1 ga_with_config_lock "_gk_${GK_ACT//-/_}_locked" {GK_LFD}>&- 3>&-
            else
                GA_LOCK_QUIET=1 ga_with_config_lock "_gk_${GK_ACT//-/_}_locked" 3>&-
            fi
            rc=$? ;;
        75) ;;
        *) _gk_py emit E_INTERNAL ;;
    esac
    if [ "$rc" = 75 ] && [ ! -s "$GK_W/result.json" ]; then
        _gk_py emit E_BUSY
    fi
    _gk_out
    rc=$?
    _gk_lock_tidy "$had_lock" "$rc"
    return "$rc"
}
