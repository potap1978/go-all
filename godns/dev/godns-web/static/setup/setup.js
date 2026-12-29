/* goDNS Pro v1.3.0 — K-3 Browser Quick-Setup SPA (CSP: script-src 'self', style-src 'self').
 * Zero inline scripts/styles, zero external CDN dependencies, never shadows `t`.
 */
(function () {
  "use strict";

  var LOOK_KEY = "godns-appearance-v1";
  var LANG_KEY = "godns-web-lang";
  var PWD_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%^&*-_=+";

  var STAGES = [
    { id: "password", num: "0", min: 1 },
    { id: "network", num: "1", min: 1 },
    { id: "cert", num: "2", min: 2 },
    { id: "upstreams", num: "3", min: 1 },
    { id: "deploy", num: "4", min: 2 },
    { id: "device", num: "5", min: 1 },
    { id: "finish", num: "6", min: 0 }
  ];

  var STR = {
    ru: {
      brand_sub: "Быстрая настройка",
      step_of: "Шаг {0} из 6",
      eta_min: "≈ {0} мин",
      ssh_escape: "Резерв в SSH",
      stages_title: "Этапы настройки",
      close: "Закрыть",
      back: "Назад",
      next: "Продолжить",
      save_next: "Сохранить и далее →",
      copy: "Копировать",
      copied: "Скопировано",
      retry: "Повторить",
      why_cap: "Зачем этот шаг",
      arch_cap: "Схема подключения",
      arch_dev: "Устройства",
      arch_proto: "DoH / DoT",
      arch_srv: "goDNS Pro",
      arch_ups: "Апстримы",

      st_password: "Пароль панели",
      st_password_s: "Защита доступа",
      st_network: "Сеть и порты",
      st_network_s: "IP и соседи",
      st_cert: "Сертификат TLS",
      st_cert_s: "Домен или IP",
      st_upstreams: "Апстримы",
      st_upstreams_s: "Замер скорости",
      st_deploy: "Защита и запуск",
      st_deploy_s: "Фильтр и dnsdist",
      st_device: "Первое устройство",
      st_device_s: "QR и проверка",
      st_finish: "Готово",
      st_finish_s: "Вход в панель",

      gate_title: "Вход в мастер настройки",
      gate_expired: "Срок действия ссылки истёк.",
      gate_used: "Эта одноразовая ссылка уже была использована.",
      gate_revoked: "Ссылка отозвана после установки пароля.",
      gate_limit: "Слишком много попыток входа. Подождите немного.",
      gate_bad_creds: "Неверный логин или пароль.",
      gate_link_hint: "Запросите новую одноразовую ссылку в SSH на сервере:",
      gate_pwd_desc: "Пароль администратора уже задан. Войдите, чтобы продолжить настройку.",
      login_lbl: "Логин",
      pwd_lbl: "Пароль",
      sign_in: "Войти",

      s0_h1: "Задайте пароль администратора",
      s0_why: "Этот пароль защитит веб-панель goDNS Pro. Одноразовая ссылка станет недействительной сразу после сохранения.",
      s0_trust_ip: "Let's Encrypt IP · соединение защищено",
      s0_trust_ip_d: "Доверенный сертификат на IP (≈ {0} ч осталось, автопродление каждые 12 ч).",
      s0_trust_dom: "HTTPS-сертификат домена · соединение защищено",
      s0_trust_dom_d: "Браузер доверяет сертификату сервера.",
      s0_trust_self: "Самоподписанный TLS · сверьте SHA-256",
      s0_trust_self_d: "Это нормально на первом запуске без домена. Сверьте отпечаток с выводом SSH:",
      s0_gen: "Сгенерировать",
      s0_show: "Показать",
      s0_hide: "Скрыть",
      s0_pwd_hint: "Минимум 12 символов. На диске хранится только scrypt-хеш.",
      s0_saved_chk: "Я сохранил пароль администратора",
      s0_weak: "Слабый",
      s0_fair: "Средний",
      s0_good: "Надёжный",
      s0_strong: "Отличный",
      s0_err_short: "Пароль должен быть не короче 12 символов.",
      s0_err_chk: "Скопируйте пароль и отметьте подтверждение.",
      s0_bk_summary: "Восстановить из резервной копии (.tar.gz)",
      s0_bk_desc: "Переносите сервер? Загрузите архив .tar.gz (до 20 МБ) — настройки, пользователи и списки восстановятся автоматически.",
      s0_bk_pick: "Выбрать .tar.gz",
      s0_bk_restoring: "Восстановление копии…",
      s0_bk_done: "Резервная копия восстановлена!",
      s0_helper_t: "Защита панели с первой минуты",
      s0_helper_p: "После сохранения пароля одноразовая ссылка сгорает навсегда, а сессия переходит на вход по паролю (scrypt).",

      s1_h1: "Сеть, соседи и порты",
      s1_why: "Мы просканировали интерфейсы сервера и соседние сервисы, чтобы занять чистый порт 443 без конфликтов.",
      s1_ifaces: "Интерфейсы сервера",
      s1_all_ip: "Все интерфейсы",
      s1_all_ip_d: "Все адреса сервера (0.0.0.0 / ::)",
      s1_free_443: "Свободен :443",
      s1_busy_443: ":443 занят ({0})",
      s1_nbrs: "Найденные соседи на VPS",
      s1_nbrs_short: "Соседи:",
      s1_nbrs_none: "Конфликтующих соседей на портах DNS не найдено.",
      s1_doh_port: "Порт DNS-over-HTTPS (DoH)",
      s1_dot_on: "Включить DNS-over-TLS (DoT) для Android / роутеров",
      s1_dot_port: "Порт DoT",
      s1_all_busy_443: "Порт 443 занят ({0}). Выберите свободный IP или порт {1}.",
      s1_wild_conflict: "Внимание: {0} слушает 0.0.0.0:443 на всех IP сразу — используйте порт {1} или переведите соседа на конкретный IP.",
      s1_wild_short: "все IP",
      s1_multiip_rec: "На основном IP порт 443 занят ({0}) — выбран свободный второй IP {1}:443.",
      s1_role_primary: "Основной IP",
      s1_role_dedic443: "Второй IP · :443 ★",
      s1_role_extra: "Второй IP",
      s1_port_free: "свободен",
      s1_adv_lbl: "Порты и IPv6",
      s1_adv_open: "Настроить",
      s1_adv_close: "Свернуть",
      s1_webui_same_ip: "Привязать панель к этому IP ({0})",
      s1_webui_defer_hint: "Применится на финальном шаге, чтобы текущая вкладка не оборвалась.",
      s1_webui_sum: "Панель: {0}",
      s1_apply_sug_port: "Подставить порт {0}",
      s1_v6_lbl: "IPv6",
      s1_v6_all: "Авто",
      s1_v6_off: "Выкл",
      s1_v6_auto_s: "IPv6 авто",
      s1_v6_off_s: "IPv6 выкл",
      s1_dot_off_s: "DoT выкл",
      s1_helper_t: "Почему важен чистый порт 443",
      s1_helper_p: "DoH на порту 443 без указания номера порта в адресе проходит через строгие корпоративные сети и поддерживается системными профилями Apple.",

      s2_h1: "Выберите TLS-сертификат",
      s2_why: "DoH и DoT требуют валидный HTTPS-сертификат. Можно использовать домен соседа, выпустить новый или стартовать сразу по IP.",
      s2_c_exist: "Готовый сертификат",
      s2_c_exist_d: "Подключить сертификат соседа только на чтение.",
      s2_c_dom: "Свой домен (LE)",
      s2_c_dom_d: "Проверка DNS и автовыпуск Let's Encrypt.",
      s2_c_ip: "По IP без домена",
      s2_c_ip_d: "Let's Encrypt на IP (6 дн., автопродление).",
      s2_found_n: "Найдено: {0}",
      s2_ip_badge: "≈ 6 дн. LE",
      s2_ro_badge: "Только чтение · обновление соседа не трогается",
      s2_no_acme_badge: "Без выпуска ACME · мгновенно",
      s2_no_exist: "Готовых сертификатов соседей на сервере не найдено.",
      s2_days_left: "{0} дн.",
      s2_attach: "Подключить сертификат →",
      s2_issuing: "Выпускаем сертификат…",
      s2_dom_lbl: "Доменное имя (A/AAAA на этот сервер)",
      s2_target_ip_lbl: "Целевой IP для DNS и сертификата",
      s2_email_lbl: "Email для уведомлений Let's Encrypt (необязательно)",
      s2_dns_check: "Проверить DNS",
      s2_dns_ok: "DNS настроен верно: {0} указывает на нужный IP сервера.",
      s2_dns_cf: "Обнаружен прокси Cloudflare (оранжевое облако)! Отключите прокси на DNS-записи (DNS only), иначе HTTP-01 не пройдёт.",
      s2_dns_wrong_bind: "Домен указывает на другой IP этого сервера ({0}), а goDNS привязан к {1}! Измените A-запись на {1}.",
      s2_copy_ip: "Скопировать {0}",
      s2_dns_mis: "Записи DNS ({0}) не совпадают с IP этого сервера ({1}).",
      s2_dns_nx: "DNS-записи A/AAAA для {0} пока не найдены.",
      s2_issue_dom: "Выпустить сертификат домена →",
      s2_ip_btn: "Выпустить IP-сертификат Let's Encrypt →",
      s2_ip_target_lbl: "Сертификат будет выпущен для IP",
      s2_ip_compat: "Совместимость IP-режима: Chrome, Firefox, Safari, iOS/macOS профили, Windows и роутеры работают сразу по DoH. Системный Private DNS в Android (DoT) требует домен — его можно подключить позже в один клик.",
      s2_ip_fb_title: "Порт 80 занят или лимит LE — активен самоподписанный резерв",
      s2_ip_fb_desc: "Причина: {0}. Панель продолжает работать по самоподписанному TLS. Сверьте SHA-256 отпечаток или выберите домен.",
      s2_helper_t: "Домен или голый IP?",
      s2_helper_p: "IP-сертификат Let's Encrypt позволяет запустить приватный DoH за 30 секунд без покупки домена. Домен понадобится, если нужен Android Private DNS (DoT :853).",

      s3_h1: "Зашифрованные апстримы",
      s3_why: "Замерим реальную задержку DoT/DoH с вашего сервера и выберем 2–3 самых быстрых резолвера.",
      s3_bench_btn: "Замерить задержки",
      s3_benching: "Идёт замер апстримов…",
      s3_policy_lbl: "Политика балансировки",
      s3_pol_fast: "Кто быстрее (Fastest)",
      s3_pol_fast_d: "dnsdist автоматически отправляет запросы на самый быстрый доступный апстрим.",
      s3_pol_rr: "По очереди (Round-robin)",
      s3_pol_rr_d: "Равномерно распределяет нагрузку между выбранными резолверами.",
      s3_custom_sum: "+ Добавить свой апстрим (DoT / DoH)",
      s3_custom_add: "Добавить",
      s3_custom_added: "Апстрим добавлен",
      s3_ms: "{0} мс",
      s3_err_pick: "Выберите хотя бы один апстрим.",
      s3_helper_t: "Зачем несколько апстримов",
      s3_helper_p: "2–3 независимых зашифрованных резолвера дают резерв на случай сбоя одного провайдера и минимальный пинг по медиане.",

      s4_h1: "Фильтрация рекламы и запуск",
      s4_why: "Выберите уровень блокировки рекламы и трекеров, затем разверните и запустите движок dnsdist.",
      s4_p_off: "Без фильтрации",
      s4_p_off_d: "Чистый приватный DNS без списков блокировки.",
      s4_p_basic: "Базовая защита (Рекомендуется)",
      s4_p_basic_d: "AdGuard DNS + OISD Small — убирает рекламу и трекеры без поломок сайтов.",
      s4_p_strict: "Строгая защита",
      s4_p_strict_d: "AdGuard + OISD Big + HaGeZi Pro — максимальная очистка телеметрии.",
      s4_sched_lbl: "Автообновление списков",
      s4_qps_lbl: "Лимит QPS на клиента (0 — без лимита)",
      s4_deploy_btn: "Применить и запустить goDNS",
      s4_deploying: "Развёртывание goDNS Pro…",
      s4_deployed: "dnsdist развёрнут и работает!",
      s4_helper_t: "Безопасное развёртывание",
      s4_helper_p: "dnsdist проверяет конфигурацию до перезапуска, открывает только нужные порты и оставляет порт 53 закрытым снаружи.",

      s5_h1: "Подключите первое устройство",
      s5_why: "Создайте персональный профиль устройства или используйте основной, отсканируйте QR и проверьте живое подключение.",
      s5_usr_name: "Имя первого устройства / пользователя",
      s5_usr_ph: "Например: Мой iPhone",
      s5_usr_create: "Создать персональный профиль",
      s5_usr_main: "Использовать основной (Admin)",
      s5_usr_undo: "Удалить созданный профиль (Undo)",
      s5_tab_apple: "iPhone / iPad / Mac",
      s5_tab_android: "Android",
      s5_tab_win: "Windows",
      s5_tab_router: "Роутер",
      s5_tab_browser: "Браузер",
      s5_android_ip: "Системный Private DNS (DoT :853) на Android требует доменное имя. В IP-режиме используйте DoH в Chrome/Intra или подключите домен позже.",
      s5_dl_profile: "Скачать .mobileconfig",
      s5_undo_title: "Как откатить на устройстве (Undo)",
      s5_hs_wait: "Ожидаем первый DNS-запрос… Подключите устройство или нажмите «Проверить сейчас».",
      s5_hs_ok: "Подключено! Запросы успешно проходят через goDNS Pro.",
      s5_probe_btn: "Проверить сейчас",
      s5_probe_ok: "Живая DoH-проба пройдена ({0} мс, RCODE=0)",
      s5_probe_fail: "Проба не прошла: {0}",
      s5_helper_t: "Персональные профили",
      s5_helper_p: "У каждого устройства своя персональная ссылка DoH, отдельная статистика и свой режим фильтрации рекламы.",

      s6_h1: "goDNS Pro готов к работе!",
      s6_why: "Сервер настроен, защищён и принимает зашифрованные DNS-запросы. Можно переходить в панель управления.",
      s6_ready_badge: "Резолвер запущен и отвечает",
      s6_flt_on: "Вкл · {0}",
      s6_flt_off: "Выкл",
      s6_move_title: "Переключиться на домен {0}",
      s6_move_desc: "Вы открыли мастер по IP, но сертификат домена уже готов. Перейдём на домен без повторного входа.",
      s6_move_btn: "Перейти на {0}",
      s6_open_panel: "Открыть панель управления →",
      s6_t_endpoint: "Адрес DoH",
      s6_t_ports: "Порты",
      s6_t_tls: "Сертификат TLS",
      s6_t_ups: "Апстримы",
      s6_t_flt: "Фильтрация",
      s6_helper_t: "Бесшовный переход в панель",
      s6_helper_p: "Нажатие «Открыть панель управления» закроет одноразовый мастер, сожжёт все временные токены и сразу авторизует вас в панели.",
      theme_light: "☀ Светлая",
      theme_dark: "☾ Тёмная",
      saving: "Сохраняем…",
      job_ok: "Готово",
      job_err: "Ошибка",
      job_t_bench: "Замер апстримов",
      job_t_deploy: "Развёртывание dnsdist",
      job_t_filters: "Списки фильтрации",
      job_t_issue: "Сертификат домена",
      job_t_ipcert: "IP-сертификат Let's Encrypt",
      job_t_engine: "Движок dnsdist",
      job_t_apply: "Применение конфигурации",
      job_t_selftest: "Быстрая самопроверка",
      job_bench_wait: "Замеряем задержки DoT/DoH…",
      job_bench_done: "Проверено {0} резолверов · быстрейшие: {1}",
      job_bench_err: "Не удалось завершить замер апстримов",
      job_d_deploy_wait: "Настройка и запуск dnsdist…",
      job_d_deploy_ok: "dnsdist запущен и работает",
      job_d_filters_wait: "Синхронизация списков фильтрации…",
      job_d_filters_ok: "Списки фильтрации обновлены",
      job_d_issue_wait: "Выпуск сертификата Let's Encrypt…",
      job_d_ipcert_wait: "Запрос IP-сертификата Let's Encrypt…"
    },
    en: {
      brand_sub: "Quick Setup",
      step_of: "Step {0} of 6",
      eta_min: "≈ {0} min",
      ssh_escape: "SSH fallback",
      stages_title: "Setup stages",
      close: "Close",
      back: "Back",
      next: "Continue",
      save_next: "Save & continue →",
      copy: "Copy",
      copied: "Copied",
      retry: "Retry",
      why_cap: "Why this step",
      arch_cap: "Live architecture",
      arch_dev: "Devices",
      arch_proto: "DoH / DoT",
      arch_srv: "goDNS Pro",
      arch_ups: "Upstreams",

      st_password: "Admin password",
      st_password_s: "Access protection",
      st_network: "Network & ports",
      st_network_s: "IP & neighbours",
      st_cert: "TLS certificate",
      st_cert_s: "Domain or IP",
      st_upstreams: "Upstreams",
      st_upstreams_s: "Latency benchmark",
      st_deploy: "Protection & deploy",
      st_deploy_s: "Filters & dnsdist",
      st_device: "First device",
      st_device_s: "QR & handshake",
      st_finish: "Ready",
      st_finish_s: "Open panel",

      gate_title: "Quick Setup Sign-In",
      gate_expired: "This setup link has expired.",
      gate_used: "This one-time setup link has already been used.",
      gate_revoked: "This setup link was revoked after setting the admin password.",
      gate_limit: "Too many sign-in attempts. Please wait a moment.",
      gate_bad_creds: "Wrong login or password.",
      gate_link_hint: "Issue a fresh one-time link over SSH on the server:",
      gate_pwd_desc: "Admin password is already configured. Sign in to resume setup.",
      login_lbl: "Login",
      pwd_lbl: "Password",
      sign_in: "Sign in",

      s0_h1: "Set your admin password",
      s0_why: "This password protects the goDNS Pro web panel. The one-time link is burned immediately once saved.",
      s0_trust_ip: "Let's Encrypt IP · trusted connection",
      s0_trust_ip_d: "Trusted IP certificate (≈ {0} h left, auto-renews every 12 h).",
      s0_trust_dom: "Domain HTTPS certificate · trusted",
      s0_trust_dom_d: "Browser trusts the server's domain certificate.",
      s0_trust_self: "Self-signed TLS · verify SHA-256",
      s0_trust_self_d: "Expected on a bare VPS before issuing a certificate. Match this fingerprint with SSH:",
      s0_gen: "Generate",
      s0_show: "Show",
      s0_hide: "Hide",
      s0_pwd_hint: "Minimum 12 characters. Only the scrypt hash is saved on disk.",
      s0_saved_chk: "I have saved the admin password",
      s0_weak: "Weak",
      s0_fair: "Fair",
      s0_good: "Good",
      s0_strong: "Strong",
      s0_err_short: "Password must be at least 12 characters.",
      s0_err_chk: "Copy the password and confirm you saved it.",
      s0_bk_summary: "Restore from backup (.tar.gz)",
      s0_bk_desc: "Migrating a server? Upload a .tar.gz backup (up to 20 MB) to restore settings, users, and filter lists.",
      s0_bk_pick: "Choose .tar.gz",
      s0_bk_restoring: "Restoring backup…",
      s0_bk_done: "Backup restored!",
      s0_helper_t: "Secured from minute one",
      s0_helper_p: "Saving the password burns all unused setup links immediately and upgrades your session to scrypt password auth.",

      s1_h1: "Network, neighbours & ports",
      s1_why: "We scanned your VPS interfaces and neighbouring services so goDNS can use clean port 443 without conflicts.",
      s1_ifaces: "Server interfaces",
      s1_all_ip: "All interfaces",
      s1_all_ip_d: "All server addresses (0.0.0.0 / ::)",
      s1_free_443: "Free :443",
      s1_busy_443: ":443 busy ({0})",
      s1_nbrs: "Detected VPS neighbours",
      s1_nbrs_short: "Neighbours:",
      s1_nbrs_none: "No conflicting neighbours detected on DNS ports.",
      s1_doh_port: "DNS-over-HTTPS (DoH) port",
      s1_dot_on: "Enable DNS-over-TLS (DoT) for Android / routers",
      s1_dot_port: "DoT port",
      s1_all_busy_443: "Port 443 is busy ({0}). Pick a free IP or use port {1}.",
      s1_wild_conflict: "Notice: {0} listens on wildcard 0.0.0.0:443 across all IPs — use port {1} or bind the neighbour to a dedicated IP.",
      s1_wild_short: "all IPs",
      s1_multiip_rec: "Primary :443 is busy ({0}) — auto-selected free 2nd IP {1}:443.",
      s1_role_primary: "Primary IP",
      s1_role_dedic443: "2nd IP · :443 ★",
      s1_role_extra: "Secondary IP",
      s1_port_free: "free",
      s1_adv_lbl: "Ports & IPv6",
      s1_adv_open: "Customize",
      s1_adv_close: "Hide",
      s1_webui_same_ip: "Bind panel to this IP ({0})",
      s1_webui_defer_hint: "Applies on the final step so this setup tab stays connected.",
      s1_webui_sum: "Panel: {0}",
      s1_apply_sug_port: "Use port {0}",
      s1_v6_lbl: "IPv6",
      s1_v6_all: "Auto",
      s1_v6_off: "Off",
      s1_v6_auto_s: "IPv6 auto",
      s1_v6_off_s: "IPv6 off",
      s1_dot_off_s: "DoT off",
      s1_helper_t: "Why clean port 443 matters",
      s1_helper_p: "DoH on port 443 avoids port numbers in URLs, passes strict corporate firewalls, and works seamlessly with Apple profiles.",

      s2_h1: "Choose TLS certificate mode",
      s2_why: "DoH and DoT require valid HTTPS. Attach a neighbour cert, issue a new domain cert, or start immediately on an IP cert.",
      s2_c_exist: "Neighbour certificate",
      s2_c_exist_d: "Read-only attach without touching renewal.",
      s2_c_dom: "New domain cert",
      s2_c_dom_d: "Live DNS check + automated Let's Encrypt.",
      s2_c_ip: "Instant IP cert",
      s2_c_ip_d: "Trusted LE IP cert (6d, auto-renews).",
      s2_found_n: "{0} found",
      s2_ip_badge: "≈ 6d LE",
      s2_ro_badge: "Read-only · neighbour renewal untouched",
      s2_no_acme_badge: "Zero ACME · instant reuse",
      s2_no_exist: "No existing neighbour certificates found on this server.",
      s2_days_left: "{0} d left",
      s2_attach: "Attach certificate →",
      s2_issuing: "Issuing certificate…",
      s2_dom_lbl: "Domain name (A/AAAA pointing here)",
      s2_target_ip_lbl: "Target IP for DNS & certificate",
      s2_email_lbl: "Let's Encrypt email (optional)",
      s2_dns_check: "Check DNS",
      s2_dns_ok: "DNS verified: {0} points to the expected server IP.",
      s2_dns_cf: "Cloudflare proxy (orange cloud) detected! Switch the record to DNS-only so HTTP-01 can succeed.",
      s2_dns_wrong_bind: "Domain resolves to another IP on this server ({0}) while goDNS is bound to {1}! Point the A record to {1}.",
      s2_copy_ip: "Copy {0}",
      s2_dns_mis: "DNS records ({0}) do not match this server's IP ({1}).",
      s2_dns_nx: "No A/AAAA records found for {0} yet.",
      s2_issue_dom: "Issue domain certificate →",
      s2_ip_btn: "Issue Let's Encrypt IP certificate →",
      s2_ip_target_lbl: "Certificate will be issued for IP",
      s2_ip_compat: "IP mode compatibility: Chrome, Firefox, Safari, iOS/macOS profiles, Windows, and routers work immediately over DoH. Android System Private DNS (DoT) requires a domain — you can add one anytime later.",
      s2_ip_fb_title: "Port 80 busy or LE limit — self-signed fallback active",
      s2_ip_fb_desc: "Reason: {0}. Panel remains reachable via self-signed TLS. Verify the SHA-256 fingerprint or pick a domain.",
      s2_helper_t: "Domain vs bare IP",
      s2_helper_p: "Let's Encrypt IP certificates launch private DoH in 30 seconds with no domain purchase. Add a domain later if you need Android Private DNS (DoT :853).",

      s3_h1: "Encrypted upstreams",
      s3_why: "Benchmark real DoT/DoH latencies from this VPS and pre-select the fastest 2–3 resolvers.",
      s3_bench_btn: "Benchmark latencies",
      s3_benching: "Benchmarking upstreams…",
      s3_policy_lbl: "Balancing policy",
      s3_pol_fast: "Fastest",
      s3_pol_fast_d: "dnsdist automatically routes queries to the lowest-latency healthy upstream.",
      s3_pol_rr: "Round-robin",
      s3_pol_rr_d: "Distributes queries evenly across all selected upstreams.",
      s3_custom_sum: "+ Add custom upstream (DoT / DoH)",
      s3_custom_add: "Add",
      s3_custom_added: "Upstream added",
      s3_ms: "{0} ms",
      s3_err_pick: "Select at least one upstream.",
      s3_helper_t: "Why multiple upstreams",
      s3_helper_p: "2–3 independent encrypted resolvers ensure zero downtime if one provider has an outage while keeping median latency low.",

      s4_h1: "Ad filtering, protection & deploy",
      s4_why: "Pick your ad-blocking level, set QPS protection, and deploy the live dnsdist engine.",
      s4_p_off: "Off",
      s4_p_off_d: "Pure private DNS with no filter lists.",
      s4_p_basic: "Basic protection (Recommended)",
      s4_p_basic_d: "AdGuard DNS + OISD Small — blocks ads & trackers without breaking sites.",
      s4_p_strict: "Strict protection",
      s4_p_strict_d: "AdGuard + OISD Big + HaGeZi Pro — maximum telemetry blocking.",
      s4_sched_lbl: "List auto-update schedule",
      s4_qps_lbl: "Per-client QPS limit (0 = unlimited)",
      s4_deploy_btn: "Apply & launch goDNS",
      s4_deploying: "Deploying goDNS Pro…",
      s4_deployed: "dnsdist deployed and running!",
      s4_helper_t: "Safe deployment",
      s4_helper_p: "dnsdist validates syntax before restarting, opens only configured encrypted ports, and keeps port 53 closed externally.",

      s5_h1: "Connect your first device",
      s5_why: "Create a personal device profile or use Admin, scan the QR code, and verify the live handshake.",
      s5_usr_name: "First device / user name",
      s5_usr_ph: "e.g. My iPhone",
      s5_usr_create: "Create personal profile",
      s5_usr_main: "Use main Admin resolver",
      s5_usr_undo: "Remove created profile (Undo)",
      s5_tab_apple: "iPhone / iPad / Mac",
      s5_tab_android: "Android",
      s5_tab_win: "Windows",
      s5_tab_router: "Router",
      s5_tab_browser: "Browser",
      s5_android_ip: "Android Private DNS (DoT :853) requires a domain name. In IP mode, use DoH in Chrome/Intra or attach a domain later.",
      s5_dl_profile: "Download .mobileconfig",
      s5_undo_title: "How to revert on device (Undo)",
      s5_hs_wait: "Waiting for first DNS query… Connect a device or click «Test now».",
      s5_hs_ok: "Connected! Encrypted DNS queries are flowing through goDNS Pro.",
      s5_probe_btn: "Test now",
      s5_probe_ok: "Live DoH probe passed ({0} ms, RCODE=0)",
      s5_probe_fail: "Probe failed: {0}",
      s5_helper_t: "Personal profiles",
      s5_helper_p: "Each device gets its own personal DoH link, separate stats, and independent ad-filter toggle.",

      s6_h1: "goDNS Pro is ready!",
      s6_why: "Your private encrypted DNS server is live and verified. Open the full control panel anytime.",
      s6_ready_badge: "Resolver online and verified",
      s6_flt_on: "ON · {0}",
      s6_flt_off: "OFF",
      s6_move_title: "Switch to domain {0}",
      s6_move_desc: "You opened setup via IP, and your domain certificate is now live. Move to the domain origin with zero re-login.",
      s6_move_btn: "Open on {0}",
      s6_open_panel: "Open Control Panel →",
      s6_t_endpoint: "DoH endpoint",
      s6_t_ports: "Ports",
      s6_t_tls: "TLS certificate",
      s6_t_ups: "Upstreams",
      s6_t_flt: "Ad filter",
      s6_helper_t: "Seamless panel handoff",
      s6_helper_p: "Clicking «Open Control Panel» closes this one-time wizard, burns all temporary tokens, and signs you straight into the panel.",
      theme_light: "☀ Light",
      theme_dark: "☾ Dark",
      saving: "Saving…",
      job_ok: "Done",
      job_err: "Error",
      job_t_bench: "Upstream Benchmark",
      job_t_deploy: "Deploy DNS Engine",
      job_t_filters: "Ad & Malware Filters",
      job_t_issue: "Domain Certificate",
      job_t_ipcert: "Let's Encrypt IP Certificate",
      job_t_engine: "dnsdist Engine",
      job_t_apply: "Apply Configuration",
      job_t_selftest: "Quick Self-Test",
      job_bench_wait: "Measuring DoT/DoH latencies…",
      job_bench_done: "Measured {0} resolvers · fastest: {1}",
      job_bench_err: "Upstream benchmark failed",
      job_d_deploy_wait: "Configuring and starting dnsdist…",
      job_d_deploy_ok: "dnsdist deployed and running",
      job_d_filters_wait: "Syncing ad & malware filter lists…",
      job_d_filters_ok: "Filter lists synced",
      job_d_issue_wait: "Issuing Let's Encrypt certificate…",
      job_d_ipcert_wait: "Requesting Let's Encrypt IP certificate…"
    }
  };

  var state = {
    lang: (document.documentElement.lang || "ru").toLowerCase().startsWith("en") ? "en" : "ru",
    theme: "dark",
    session: null,
    doc: null,
    stage: "password",
    helperOverride: null,
    scan: null,
    certs: null,
    certModePick: "ip_cert",
    dnsResult: null,
    upstreams: null,
    selectedUps: [],
    selectedPolicy: "fastest",
    protection: { preset: "basic", schedule: "12h", qps: 200 },
    deviceData: null,
    deviceTab: "apple",
    handshake: null,
    job: null,
    jobTimer: null,
    hsTimer: null,
    dnsTimer: null,
    sheetOpen: false,
    toastTimer: null,
    linkErr: (new URLSearchParams(location.search).get("link") || "").trim(),
    pwdDraft: { login: "admin", password: "", reveal: false, savedAck: false },
    cuDraft: { open: false, proto: "dot", host: "", port: "853", path: "", name: "" }
  };

  function msg(key) {
    var dict = STR[state.lang] || STR.ru;
    var out = dict[key] !== undefined ? dict[key] : (STR.en[key] || key);
    for (var idx = 1; idx < arguments.length; idx += 1) {
      out = out.split("{" + (idx - 1) + "}").join(String(arguments[idx] == null ? "" : arguments[idx]));
    }
    return out;
  }

  function initThemeAndLang() {
    try {
      var savedLang = localStorage.getItem(LANG_KEY);
      if (savedLang === "ru" || savedLang === "en") state.lang = savedLang;
      var rawLook = localStorage.getItem(LOOK_KEY);
      if (rawLook) {
        var parsedLook = JSON.parse(rawLook);
        if (parsedLook && parsedLook.theme === "light") state.theme = "light";
      }
    } catch (e) { /* ignore private browsing */ }
    document.documentElement.lang = state.lang;
    document.documentElement.dataset.theme = state.theme;
  }

  function setTheme(next) {
    state.theme = next === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = state.theme;
    try {
      var cur = {};
      var raw = localStorage.getItem(LOOK_KEY);
      if (raw) cur = JSON.parse(raw) || {};
      cur.theme = state.theme;
      localStorage.setItem(LOOK_KEY, JSON.stringify(cur));
    } catch (e) { /* ignore */ }
    render();
  }

  function setLanguage(next) {
    state.lang = next === "en" ? "en" : "ru";
    document.documentElement.lang = state.lang;
    try { localStorage.setItem(LANG_KEY, state.lang); } catch (e) { /* ignore */ }
    if (state.session && state.session.auth) {
      apiPost("api/setup/lang", { lang: state.lang }).catch(function () {});
    }
    render();
  }

  function clearToast() {
    var box = document.getElementById("toast");
    clearTimeout(state.toastTimer);
    if (box) box.hidden = true;
  }

  function showToast(text, tone) {
    var box = document.getElementById("toast");
    if (!box) return;
    clearTimeout(state.toastTimer);
    box.textContent = text;
    if (tone) box.dataset.tone = tone;
    else delete box.dataset.tone;
    box.hidden = false;
    if (!box.dataset.boundClick) {
      box.dataset.boundClick = "1";
      box.addEventListener("click", clearToast);
    }
    state.toastTimer = setTimeout(clearToast, 3400);
  }

  function copyStr(val) {
    if (!val) return Promise.resolve(false);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(val).then(function () {
        showToast(msg("copied"));
        return true;
      }, function () { return fallbackCopy(val); });
    }
    return Promise.resolve(fallbackCopy(val));
  }

  function fallbackCopy(val) {
    try {
      var ta = document.createElement("textarea");
      ta.value = val;
      ta.setAttribute("readonly", "");
      ta.className = "qs-sr";
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand("copy");
      document.body.removeChild(ta);
      if (ok) showToast(msg("copied"));
      return ok;
    } catch (e) {
      return false;
    }
  }

  function genPassword(len) {
    var arr = new Uint32Array(len || 20);
    crypto.getRandomValues(arr);
    var out = "";
    for (var idx = 0; idx < arr.length; idx += 1) {
      out += PWD_CHARS[arr[idx] % PWD_CHARS.length];
    }
    return out;
  }

  function pwdStrength(pw) {
    if (!pw || pw.length < 8) return 1;
    var score = 0;
    if (pw.length >= 12) score += 1;
    if (pw.length >= 16) score += 1;
    if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) score += 1;
    if (/[0-9]/.test(pw) && /[^A-Za-z0-9]/.test(pw)) score += 1;
    return Math.max(1, Math.min(4, score));
  }

  function h(tag, attrs) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "text") node.textContent = String(v);
        else if (k === "class") node.className = String(v);
        else if (k.indexOf("on") === 0 && typeof v === "function") node.addEventListener(k.slice(2), v);
        else if (k === "checked") node.checked = Boolean(v);
        else if (k === "value") node.value = String(v);
        else if (k === "disabled") node.disabled = Boolean(v);
        else node.setAttribute(k, v === true ? "" : String(v));
      });
    }
    for (var idx = 2; idx < arguments.length; idx += 1) {
      var child = arguments[idx];
      if (child === null || child === undefined || child === false) continue;
      if (Array.isArray(child)) {
        child.forEach(function (c) { if (c) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
      } else {
        node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
      }
    }
    return node;
  }

  function safeSvgNode(rawSvg) {
    if (!rawSvg || typeof rawSvg !== "string") return null;
    try {
      var doc = new DOMParser().parseFromString(rawSvg, "image/svg+xml");
      var root = doc.documentElement;
      if (!root || root.tagName.toLowerCase() !== "svg") return null;
      var bad = root.querySelectorAll("script,foreignObject,iframe,object,embed");
      bad.forEach(function (n) { n.remove(); });
      root.querySelectorAll("*").forEach(function (elNode) {
        Array.from(elNode.attributes).forEach(function (attr) {
          var nm = attr.name.toLowerCase();
          if (nm.indexOf("on") === 0 || nm === "style") elNode.removeAttribute(attr.name);
        });
      });
      root.removeAttribute("style");
      return document.importNode(root, true);
    } catch (e) {
      return null;
    }
  }

  function truncateEnd(val, maxLen) {
    var s = String(val || "");
    if (s.length <= maxLen) return s;
    return s.slice(0, Math.max(3, maxLen - 1)) + "…";
  }

  function cleanOwner(raw) {
    var s = String(raw || "").trim();
    if (!s) return "";
    s = s.replace(/^(?:0\.0\.0\.0|\[::\]|::|\*)\s*[·•:\-]\s*/i, "");
    s = s.replace(/\s*\(pid=\d+[^)]*\)/gi, "");
    s = s.replace(/\b(goVLESS(?:\s+Pro)?|goKaskad(?:\s+Pro)?|goAmnezia(?:\s+Pro)?|goTelegram(?:\s+Pro)?|goDNS(?:\s+Pro)?|3X-UI)\s*\([^)]*\)/gi, "$1");
    s = s.replace(/\bxray-linux-[a-z0-9_-]*/gi, "Xray");
    s = s.replace(/\bxray-core\b/gi, "Xray");
    return s.replace(/\s+/g, " ").trim();
  }

  function buildArchSvg(activeId) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 300 116");
    svg.setAttribute("class", "qs-arch");
    svg.setAttribute("aria-hidden", "true");

    function rect(x, y, w, ht, cls) {
      var r = document.createElementNS(ns, "rect");
      r.setAttribute("x", x); r.setAttribute("y", y);
      r.setAttribute("width", w); r.setAttribute("height", ht);
      r.setAttribute("rx", "10"); r.setAttribute("class", cls);
      svg.appendChild(r);
    }
    function txt(x, y, val, cls, tip) {
      var elT = document.createElementNS(ns, "text");
      elT.setAttribute("x", x); elT.setAttribute("y", y);
      elT.setAttribute("text-anchor", "middle");
      elT.setAttribute("class", cls);
      elT.textContent = val;
      if (tip && tip !== val) {
        var elTip = document.createElementNS(ns, "title");
        elTip.textContent = tip;
        elT.appendChild(elTip);
      }
      svg.appendChild(elT);
    }
    function path(d) {
      var p = document.createElementNS(ns, "path");
      p.setAttribute("d", d); p.setAttribute("class", "qs-arch__line");
      svg.appendChild(p);
    }

    var devCls = activeId === "device" || activeId === "finish" ? "qs-arch__box qs-arch__box--on" : "qs-arch__box";
    var srvCls = ["password", "network", "cert", "deploy"].indexOf(activeId) >= 0 ? "qs-arch__box qs-arch__box--on" : (activeId === "finish" ? "qs-arch__box qs-arch__box--ok" : "qs-arch__box");
    var upsCls = activeId === "upstreams" ? "qs-arch__box qs-arch__box--on" : "qs-arch__box";

    path("M 74 58 L 90 58");
    path("M 210 58 L 226 58");
    rect(2, 32, 72, 52, devCls);
    txt(38, 55, msg("arch_dev"), "qs-arch__txt");
    txt(38, 71, msg("arch_proto"), "qs-arch__sub");

    rect(90, 22, 120, 72, srvCls);
    txt(150, 52, msg("arch_srv"), "qs-arch__txt");
    var srvSub = (state.doc && state.doc.server && (state.doc.server.domain || state.doc.server.cert_host || "dnsdist")) || "dnsdist";
    txt(150, 70, truncateEnd(srvSub, 14), "qs-arch__sub", srvSub);

    rect(226, 32, 72, 52, upsCls);
    txt(262, 55, msg("arch_ups"), "qs-arch__txt");
    txt(262, 71, "DoT / DoH", "qs-arch__sub");
    return svg;
  }

  async function apiGet(path) {
    var resp = await fetch(path, {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
      headers: { Accept: "application/json", "X-GoDNS-Lang": state.lang }
    });
    var data = await resp.json().catch(function () { return {}; });
    if (!resp.ok || data.ok === false) {
      var err = new Error(data.error || ("HTTP " + resp.status));
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  async function apiPost(path, body) {
    var resp = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-GoDNS-Admin": "1",
        "X-GoDNS-Lang": state.lang
      },
      body: JSON.stringify(body || {})
    });
    var data = await resp.json().catch(function () { return {}; });
    if (!resp.ok || data.ok === false) {
      var err = new Error(data.error || ("HTTP " + resp.status));
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function stopTimers() {
    clearTimeout(state.jobTimer); state.jobTimer = null;
    clearInterval(state.hsTimer); state.hsTimer = null;
    clearTimeout(state.dnsTimer); state.dnsTimer = null;
  }

  function stageIndex(id) {
    for (var i = 0; i < STAGES.length; i += 1) {
      if (STAGES[i].id === id) return i;
    }
    return 0;
  }

  function stageStatus(id) {
    if (state.stage === id) return "current";
    var stMap = (state.doc && state.doc.stages) || {};
    if (id === "password" && state.doc && state.doc.password_set) return "done";
    if (stMap[id] === "done") return "done";
    return "ahead";
  }

  function remainingMinutes() {
    var curIdx = stageIndex(state.stage);
    var total = 0;
    for (var i = curIdx; i < STAGES.length; i += 1) {
      if (stageStatus(STAGES[i].id) !== "done") total += STAGES[i].min;
    }
    return Math.max(0, total);
  }

  async function loadAll() {
    state.session = await apiGet("api/setup/session");
    if (state.session.lang && !localStorage.getItem(LANG_KEY)) {
      state.lang = state.session.lang === "en" ? "en" : "ru";
      document.documentElement.lang = state.lang;
    }
    if (state.session.auth) {
      await refreshState();
      await hydrateStageData(state.stage);
    }
    render();
  }

  async function refreshState() {
    state.doc = await apiGet("api/setup/state");
    var cur = state.doc.current || "welcome";
    if (cur === "welcome") cur = state.doc.password_set ? "network" : "password";
    if (!state.doc.password_set) cur = "password";
    state.stage = cur;
    state.job = state.doc.job || null;
    if (state.job && (state.job.state === "running" || state.job.state === "starting")) {
      startJobPoll();
    }
  }

  async function goStage(nextId) {
    stopTimers();
    clearToast();
    state.helperOverride = null;
    state.stage = nextId;
    if (state.session && state.session.auth) {
      try { await apiPost("api/setup/stage", { stage: nextId }); } catch (e) { /* ignore */ }
    }
    await hydrateStageData(nextId);
    render();
    try { window.scrollTo(0, 0); } catch (e) { /* ignore */ }
  }

  async function hydrateStageData(id) {
    if (!state.doc || !state.doc.password_set) return;
    if (id === "network" && !state.scan) {
      try { state.scan = (await apiGet("api/setup/scan")).ip_map || {}; } catch (e) { state.scan = {}; }
    }
    if (id === "cert" && !state.certs) {
      try {
        state.certs = await apiGet("api/setup/certs");
        if (state.certs.certs && state.certs.certs.some(function (c) { return c.usable; })) {
          state.certModePick = "existing";
        } else if (state.doc.server && state.doc.server.domain) {
          state.certModePick = "issue_domain";
        } else {
          state.certModePick = "ip_cert";
        }
      } catch (e) { state.certs = { certs: [] }; }
    }
    if (id === "upstreams" && !state.upstreams) {
      try {
        state.upstreams = await apiGet("api/setup/upstreams");
        state.selectedUps = (state.upstreams.current && state.upstreams.current.length)
          ? state.upstreams.current.slice()
          : ["cloudflare", "quad9-unfiltered"];
        state.selectedPolicy = state.upstreams.policy || "fastest";
      } catch (e) { state.upstreams = { catalog: [], measure: {} }; }
    }
    if (id === "device") {
      if (!state.deviceData) {
        try {
          state.deviceData = await apiPost("api/setup/step/device", { action: "select" });
        } catch (e) { state.deviceData = null; }
      }
      startHandshakePoll();
    }
  }

  function startJobPoll(onComplete) {
    clearTimeout(state.jobTimer);
    var poll = async function () {
      try {
        var res = await apiGet("api/setup/job");
        state.job = res.job || null;
        if (!state.job || state.job.state === "done" || state.job.state === "failed") {
          state.jobTimer = null;
          if (state.job && state.job.step !== "bench") {
            await refreshState();
          }
          if (onComplete) onComplete(state.job);
          render();
          return;
        }
        render();
      } catch (e) { /* keep polling */ }
      state.jobTimer = setTimeout(poll, 500);
    };
    state.jobTimer = setTimeout(poll, 500);
  }

  function startHandshakePoll() {
    clearInterval(state.hsTimer);
    var tick = async function () {
      try {
        var nextHs = await apiGet("api/setup/handshake");
        var prevSig = state.handshake ? JSON.stringify([state.handshake.connected, state.handshake.count, state.handshake.last_probe]) : "";
        var nextSig = nextHs ? JSON.stringify([nextHs.connected, nextHs.count, nextHs.last_probe]) : "";
        state.handshake = nextHs;
        if (prevSig !== nextSig) render();
        if (state.handshake && state.handshake.connected) {
          clearInterval(state.hsTimer);
          state.hsTimer = null;
        }
      } catch (e) { /* ignore */ }
    };
    tick();
    state.hsTimer = setInterval(tick, 3000);
  }

  // ── Shared Components ────────────────────────────────────────────────
  function renderCodeBox(label, textVal) {
    return h("div", { class: "qs-code-wrap" },
      h("div", { class: "qs-code-bar" },
        h("span", { class: "qs-field__lbl", text: label }),
        h("button", { type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: msg("copy"), onclick: function () { copyStr(textVal); } })
      ),
      h("pre", { class: "qs-code", text: textVal })
    );
  }

  function renderJobCard(job) {
    if (!job) return null;
    var items = Array.isArray(job.items) ? job.items : [];
    var endTs = (job.state === "done" || job.state === "failed") && job.finished ? Number(job.finished) : (Date.now() / 1000);
    var elapsed = Math.max(0, Math.floor(endTs - Number(job.started || endTs)));
    var headLbl = job.state === "running"
      ? (job.step === "bench" ? msg("s3_benching") : (job.step === "deploy" ? msg("s4_deploying") : msg("s2_issuing")))
      : (job.state === "done" ? msg("job_ok") : msg("job_err"));
    var itemTitleMap = {
      bench: "job_t_bench",
      deploy: "job_t_deploy",
      filters: "job_t_filters",
      issue: "job_t_issue",
      ipcert: "job_t_ipcert",
      engine: "job_t_engine",
      apply: "job_t_apply",
      selftest: "job_t_selftest"
    };
    return h("div", { class: "qs-card qs-card--soft" },
      h("div", { class: "qs-card__top" },
        h("strong", { text: headLbl }),
        h("span", { class: "qs-chip qs-chip--mono", "data-tone": job.state === "done" ? "success" : (job.state === "failed" ? "danger" : "accent"), text: elapsed + "s" })
      ),
      h("ul", { class: "qs-jobs" },
        items.map(function (it) {
          var mark = it.state === "ok" ? "✓" : (it.state === "err" ? "✕" : (it.state === "wait" ? "…" : "·"));
          var locTitle = itemTitleMap[it.item] ? msg(itemTitleMap[it.item]) : (it.title || it.item);
          var locDetail = it.detail || "";
          if (it.item === "bench") {
            if (it.state === "wait") locDetail = msg("job_bench_wait");
            else if (job.state === "done" && job.result && Array.isArray(job.result.ranked)) {
              locDetail = msg("job_bench_done", job.result.ranked.length, (job.result.recommended || []).join(", ") || "—");
            } else if (it.state === "err") locDetail = msg("job_bench_err");
          } else if (it.item === "deploy" && it.state === "wait") {
            locDetail = msg("job_d_deploy_wait");
          } else if (it.item === "deploy" && it.state === "ok") {
            locDetail = msg("job_d_deploy_ok");
          } else if (it.item === "filters" && it.state === "wait") {
            locDetail = msg("job_d_filters_wait");
          } else if (it.item === "filters" && it.state === "ok") {
            locDetail = msg("job_d_filters_ok");
          } else if (it.item === "issue" && it.state === "wait") {
            locDetail = msg("job_d_issue_wait");
          } else if (it.item === "ipcert" && it.state === "wait") {
            locDetail = msg("job_d_ipcert_wait");
          }
          return h("li", { class: "qs-job-row", "data-state": it.state || "idle" },
            h("span", { class: "qs-job-ic", text: mark }),
            h("div", { class: "qs-job-b" },
              h("strong", { text: locTitle }),
              locDetail ? h("span", { class: "qs-job-d", text: locDetail }) : null
            )
          );
        })
      )
    );
  }

  // ── Auth Gate (Expired / Used Link or Password Sign-In) ──────────────
  function renderAuthGate() {
    var reason = state.linkErr || (state.session && state.session.reason) || "link";
    var isPwd = state.session && state.session.password_set && !state.linkErr;
    var cardChildren = [
      h("div", { class: "qs-brand" },
        h("span", { class: "qs-brand__mark", text: "DNS" }),
        h("div", { class: "qs-brand__meta" },
          h("span", { class: "qs-brand__name", text: "goDNS Pro" }),
          h("span", { class: "qs-brand__host", text: location.host })
        )
      ),
      h("h1", { class: "qs-h1", text: msg("gate_title") })
    ];

    if (isPwd) {
      var loginInp = h("input", { class: "qs-input qs-input--mono", value: "admin", autocomplete: "username" });
      var pwdInp = h("input", { class: "qs-input qs-input--mono", type: "password", autocomplete: "current-password" });
      var errSlot = h("div");
      var submitBtn = h("button", { type: "submit", class: "qs-btn qs-btn--primary qs-btn--full", text: msg("sign_in") });
      var form = h("form", {
        class: "qs-card qs-gate__card",
        onsubmit: async function (ev) {
          ev.preventDefault();
          submitBtn.disabled = true;
          errSlot.textContent = "";
          try {
            await apiPost("api/setup/login", { login: loginInp.value.trim(), password: pwdInp.value });
            await loadAll();
          } catch (err) {
            var errTxt = (err && err.status === 401) ? msg("gate_bad_creds") : err.message;
            errSlot.appendChild(h("div", { class: "qs-note", "data-tone": "danger" },
              h("span", { class: "qs-note__dot", text: "!" }),
              h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: errTxt }))
            ));
            submitBtn.disabled = false;
          }
        }
      },
        cardChildren,
        h("p", { class: "qs-why", text: msg("gate_pwd_desc") }),
        errSlot,
        h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("login_lbl") }), loginInp),
        h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("pwd_lbl") }), pwdInp),
        submitBtn
      );
      return h("main", { class: "qs-gate" }, form);
    }

    var whyKey = "gate_" + reason;
    if (!STR.ru[whyKey]) whyKey = "gate_expired";
    return h("main", { class: "qs-gate" },
      h("section", { class: "qs-card qs-gate__card" },
        cardChildren,
        h("div", { class: "qs-note", "data-tone": "warning" },
          h("span", { class: "qs-note__dot", text: "!" }),
          h("div", { class: "qs-note__body" },
            h("span", { class: "qs-note__t", text: msg(whyKey) }),
            h("span", { class: "qs-note__d", text: msg("gate_link_hint") })
          )
        ),
        renderCodeBox("SSH", "sudo godns --setup-link --new")
      )
    );
  }

  // ── Stage 0: Welcome & Admin Password + Backup Restore ───────────────
  function renderStagePassword() {
    var srv = (state.doc && state.doc.server) || {};
    var trustTone = "warning";
    var trustTitle = msg("s0_trust_self");
    var trustDesc = msg("s0_trust_self_d");
    var fp = srv.fingerprint || "";
    if (srv.has_domain_cert && srv.domain && location.hostname === srv.domain) {
      trustTone = "success";
      trustTitle = msg("s0_trust_dom");
      trustDesc = msg("s0_trust_dom_d");
      fp = "";
    } else if (srv.ip_cert_kind === "ip") {
      trustTone = "success";
      trustTitle = msg("s0_trust_ip");
      trustDesc = msg("s0_trust_ip_d", srv.ip_cert_hours != null ? srv.ip_cert_hours : 159);
      fp = "";
    }

    var trustBanner = h("div", { class: "qs-note", "data-tone": trustTone },
      h("span", { class: "qs-note__dot", text: trustTone === "success" ? "✓" : "!" }),
      h("div", { class: "qs-note__body" },
        h("span", { class: "qs-note__t", text: trustTitle }),
        h("span", { class: "qs-note__d", text: trustDesc }),
        fp ? h("div", { class: "qs-btn-row" },
          h("code", { class: "qs-chip qs-chip--mono", text: fp }),
          h("button", { type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: msg("copy"), onclick: function () { copyStr(fp); } })
        ) : null
      )
    );

    if (!state.pwdDraft.password) {
      state.pwdDraft.password = genPassword(20);
      state.pwdDraft.reveal = true;
    }

    var submitPwd = async function () {
      errSlot.textContent = "";
      if ((state.pwdDraft.password || "").length < 12) {
        showToast(msg("s0_err_short"), "danger");
        pwdInp.focus();
        return;
      }
      if (!state.pwdDraft.savedAck) {
        showToast(msg("s0_err_chk"), "danger");
        return;
      }
      saveBtn.disabled = true;
      saveBtn.textContent = msg("saving");
      try {
        await apiPost("api/setup/step/password", {
          login: state.pwdDraft.login.trim() || "admin",
          password: state.pwdDraft.password
        });
        await refreshState();
        await goStage("network");
      } catch (err) {
        showToast(err.message, "danger");
        saveBtn.disabled = false;
        saveBtn.textContent = msg("save_next");
      }
    };

    var loginInp = h("input", {
      class: "qs-input qs-input--mono",
      "data-focus-key": "s0-login",
      value: state.pwdDraft.login,
      autocomplete: "username",
      oninput: function (ev) { state.pwdDraft.login = ev.target.value; },
      onkeydown: function (ev) { if (ev.key === "Enter") { ev.preventDefault(); submitPwd(); } }
    });
    var pwdInp = h("input", {
      class: "qs-input qs-input--mono",
      "data-focus-key": "s0-pwd",
      type: state.pwdDraft.reveal ? "text" : "password",
      value: state.pwdDraft.password,
      autocomplete: "new-password",
      oninput: function (ev) {
        state.pwdDraft.password = ev.target.value;
        updateMeter();
      },
      onkeydown: function (ev) { if (ev.key === "Enter") { ev.preventDefault(); submitPwd(); } }
    });
    var meterEl = h("div", { class: "qs-meter", "data-lv": String(pwdStrength(state.pwdDraft.password)) },
      h("span", { class: "qs-meter__bar" }),
      h("span", { class: "qs-meter__bar" }),
      h("span", { class: "qs-meter__bar" }),
      h("span", { class: "qs-meter__bar" }),
      h("span", { class: "qs-meter__lbl" })
    );
    function updateMeter() {
      var lv = pwdStrength(state.pwdDraft.password);
      meterEl.dataset.lv = String(lv);
      var lbls = ["", msg("s0_weak"), msg("s0_fair"), msg("s0_good"), msg("s0_strong")];
      meterEl.lastChild.textContent = lbls[lv];
    }
    updateMeter();

    var ackChk = h("input", {
      type: "checkbox",
      checked: state.pwdDraft.savedAck,
      onchange: function (ev) { state.pwdDraft.savedAck = ev.target.checked; }
    });

    var errSlot = h("div");
    var saveBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--primary",
      text: msg("save_next"),
      onclick: submitPwd
    });

    // Secondary backup restore uploader (20 MB cap)
    var fileInp = h("input", {
      type: "file",
      accept: ".tar.gz,.tgz,application/gzip",
      hidden: true,
      onchange: async function (ev) {
        var f = ev.target.files && ev.target.files[0];
        if (!f) return;
        showToast(msg("s0_bk_restoring"));
        try {
          var resp = await fetch("api/setup/step/backup-restore", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/gzip", "X-GoDNS-Admin": "1" },
            body: f
          });
          var j = await resp.json().catch(function () { return {}; });
          if (!resp.ok || !j.ok) throw new Error(j.error || ("HTTP " + resp.status));
          showToast(msg("s0_bk_done"));
          await refreshState();
          render();
        } catch (err) {
          showToast(err.message, "danger");
        }
      }
    });

    var bkDetails = h("details", { class: "qs-details" },
      h("summary", { text: msg("s0_bk_summary") }),
      h("div", { class: "qs-details__body" },
        h("p", { class: "qs-field__hint", text: msg("s0_bk_desc") }),
        h("div", { class: "qs-drop" },
          fileInp,
          h("button", { type: "button", class: "qs-btn qs-btn--secondary", text: msg("s0_bk_pick"), onclick: function () { fileInp.click(); } })
        )
      )
    );

    return [
      trustBanner,
      h("div", { class: "qs-card" },
        errSlot,
        h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("login_lbl") }), loginInp),
        h("div", { class: "qs-field" },
          h("span", { class: "qs-field__lbl", text: msg("pwd_lbl") }),
          h("div", { class: "qs-field__row" },
            pwdInp,
            h("button", {
              type: "button",
              class: "qs-btn qs-btn--secondary",
              text: state.pwdDraft.reveal ? msg("s0_hide") : msg("s0_show"),
              onclick: function () { state.pwdDraft.reveal = !state.pwdDraft.reveal; render(); }
            }),
            h("button", {
              type: "button",
              class: "qs-btn qs-btn--secondary",
              text: msg("s0_gen"),
              onclick: function () {
                state.pwdDraft.password = genPassword(20);
                state.pwdDraft.reveal = true;
                state.pwdDraft.savedAck = false;
                render();
              }
            }),
            h("button", {
              type: "button",
              class: "qs-btn qs-btn--secondary",
              text: msg("copy"),
              onclick: function () {
                copyStr(state.pwdDraft.password).then(function (ok) {
                  if (ok) { state.pwdDraft.savedAck = true; render(); }
                });
              }
            })
          ),
          meterEl,
          h("span", { class: "qs-field__hint", text: msg("s0_pwd_hint") })
        ),
        h("label", { class: "qs-check" }, ackChk, h("span", { text: msg("s0_saved_chk") }))
      ),
      bkDetails,
      h("div", { class: "qs-foot" },
        h("div", { class: "qs-foot__end" }, saveBtn)
      )
    ];
  }

  function deriveMultiIpHint(imap) {
    if (!imap || typeof imap !== "object") return { has_multiple_public_v4: false, free_dedicated_ips: [], primary_443_busy: false, primary_443_owner: "", recommended_dedicated_ip: "" };
    if (imap.multi_ip_hint && typeof imap.multi_ip_hint === "object" && "recommended_dedicated_ip" in imap.multi_ip_hint) {
      return imap.multi_ip_hint;
    }
    var ips = Array.isArray(imap.ips) ? imap.ips : [];
    var pubV4 = ips.filter(function (x) { return x && (x.family === 4 || (!x.family && String(x.ip || "").indexOf(":") < 0)) && x.is_public !== false; });
    var isBusy = function (p) { return Boolean(p && p.state && p.state !== "free" && p.state !== "self" && p.state !== "ours"); };
    var freeIps = pubV4.filter(function (x) { return !isBusy(x.ports && x.ports["443"]); }).map(function (x) { return x.ip; });
    var prim = pubV4.find(function (x) { return x.is_primary; }) || pubV4[0] || null;
    var prim443 = prim && prim.ports ? prim.ports["443"] : null;
    var allP443 = (imap.all_interfaces && (imap.all_interfaces.ports_v4 || imap.all_interfaces.ports) && (imap.all_interfaces.ports_v4 || imap.all_interfaces.ports)["443"]) || null;
    var primBusy = isBusy(prim443) || isBusy(allP443);
    var primOwner = (isBusy(prim443) && (prim443.owner || prim443.process)) || (isBusy(allP443) && (allP443.owner || allP443.process)) || "";
    var secFree = pubV4.filter(function (x) { return x !== prim && freeIps.indexOf(x.ip) >= 0; }).map(function (x) { return x.ip; });
    return {
      has_multiple_public_v4: pubV4.length > 1,
      free_dedicated_ips: freeIps,
      primary_443_busy: primBusy,
      primary_443_owner: primOwner,
      recommended_dedicated_ip: (pubV4.length > 1 && secFree.length) ? secFree[0] : ""
    };
  }

  function portPillList(portsObj) {
    var pm = portsObj || {};
    var out = [];
    ["443", "853", "80", "53"].forEach(function (pn) {
      var p = pm[pn];
      if (pn === "53" && (!p || !p.state || p.state === "free")) return;
      var busy = Boolean(p && p.state && p.state !== "free" && p.state !== "self" && p.state !== "ours");
      var ours = Boolean(p && (p.state === "ours" || p.state === "self"));
      var wild = Boolean(p && (p.state === "wildcard_busy" || p.scope === "wildcard" || p.bind_addr === "0.0.0.0" || p.bind_addr === "::"));
      var tone = ours ? "accent" : (busy ? (pn === "443" && !wild ? "danger" : "warning") : (pn === "443" ? "success" : "default"));
      var rawOwner = busy ? String(p.owner || p.process || "busy") : "";
      var prettyOwner = busy ? (cleanOwner(rawOwner) || "busy") : "";
      var lbl = ":" + pn + " " + (ours ? "goDNS" : (busy ? prettyOwner + (wild ? " · " + msg("s1_wild_short") : "") : msg("s1_port_free") + (pn === "443" ? " ★" : "")));
      var tip = busy ? (":" + pn + " " + (wild ? "0.0.0.0 · " : "") + rawOwner) : null;
      out.push(h("span", { class: "qs-port-pill", "data-tone": tone, text: lbl, title: tip }));
    });
    return h("div", { class: "qs-port-pills" }, out);
  }

  // ── Stage 1: Server Scan, Neighbours & Bind IP / Ports ───────────────
  function renderStageNetwork() {
    var srv = (state.doc && state.doc.server) || {};
    var imap = state.scan || {};
    var ips = Array.isArray(imap.ips) ? imap.ips : [];
    var comps = Array.isArray(imap.components) ? imap.components.filter(function (c) { return c && c.active && c.id !== "godns"; }) : [];
    var hint = deriveMultiIpHint(imap);
    var allPorts4 = (imap.all_interfaces && (imap.all_interfaces.ports_v4 || imap.all_interfaces.ports)) || {};
    var allP443 = allPorts4["443"] || {};
    var all443Busy = Boolean(allP443.state && allP443.state !== "free" && allP443.state !== "self" && allP443.state !== "ours");
    var recDohPort = String((imap.all_interfaces && (imap.all_interfaces.recommended_doh_port_v4 || imap.all_interfaces.recommended_doh_port)) || imap.recommended_doh_port || "4443");

    if (!state.netDraft) {
      var netDone = Boolean(state.doc && state.doc.stages && state.doc.stages.network === "done");
      var autoDed = (!netDone && !srv.bind_ip && hint.primary_443_busy && hint.recommended_dedicated_ip) ? hint.recommended_dedicated_ip : "";
      var initBind = autoDed || srv.bind_ip || "";
      var initPort = autoDed ? "443" : ((!netDone && all443Busy && !initBind) ? recDohPort : (srv.doh_port || "443"));
      var savedWb = srv.setup_pending_webui_bind_ip || srv.webui_bind_ip || "";
      state.netDraft = {
        bind_ip: initBind,
        bind_ip6: autoDed ? "none" : (srv.bind_ip6 || ""),
        webui_bind_ip: savedWb === "all" ? "" : savedWb,
        sync_webui: Boolean(initBind && savedWb && savedWb === initBind),
        doh_port: initPort,
        dot_enabled: srv.dot_enabled !== false,
        dot_port: srv.dot_port || "853",
        manualPort: false,
        autoSelectedIp: autoDed,
        advOpen: false,
        conflictErr: null
      };
    }
    var draft = state.netDraft;
    var v4List = ips.filter(function (item) { return item && (item.family === 4 || (!item.family && String(item.ip || "").indexOf(":") < 0)); });
    var v6Ips = ips.filter(function (item) { return item && (item.family === 6 || String(item.ip || "").indexOf(":") >= 0); });

    var pickIp = function (ipVal, recPort) {
      draft.bind_ip = ipVal;
      draft.conflictErr = null;
      if (!draft.manualPort && recPort) draft.doh_port = String(recPort);
      if (!ipVal) {
        draft.sync_webui = false;
        draft.webui_bind_ip = "";
      } else {
        if (!draft.bind_ip6 || draft.bind_ip6 === "all") draft.bind_ip6 = "none";
        if (draft.sync_webui) draft.webui_bind_ip = ipVal;
      }
      render();
    };

    var ifaceCards = [];
    v4List.forEach(function (item, idx) {
      var p443 = (item.ports && item.ports["443"]) || {};
      var free443 = !p443.state || p443.state === "free" || p443.state === "self" || p443.state === "ours";
      var isPrimary = Boolean(item.is_primary || (idx === 0 && !v4List.some(function (x) { return x.is_primary; })));
      var isRecDedicated = Boolean(!isPrimary && free443 && (hint.recommended_dedicated_ip === item.ip || v4List.length > 1));
      var roleText = isRecDedicated ? msg("s1_role_dedic443") : (isPrimary ? msg("s1_role_primary") : msg("s1_role_extra"));
      var ipRecPort = free443 ? "443" : String(item.recommended_doh_port || recDohPort);
      ifaceCards.push(
        h("button", {
          type: "button",
          class: "qs-choice",
          title: item.iface ? (item.ip + " · " + item.iface) : item.ip,
          "aria-checked": String(draft.bind_ip === item.ip),
          onclick: function () { pickIp(item.ip, ipRecPort); }
        },
          h("div", { class: "qs-choice__head" },
            h("span", { class: "qs-choice__t qs-mono", text: item.ip }),
            h("span", { class: "qs-radio" })
          ),
          h("span", { class: isRecDedicated ? "qs-choice__sub qs-choice__sub--ok" : "qs-choice__sub", text: roleText }),
          portPillList(item.ports)
        )
      );
    });

    var allCardSpan = (v4List.length >= 2 && (v4List.length + 1) % 2 === 1);
    ifaceCards.push(
      h("button", {
        type: "button",
        class: allCardSpan ? "qs-choice qs-choice--span2" : "qs-choice",
        "aria-checked": String(!draft.bind_ip),
        onclick: function () { pickIp("", all443Busy ? recDohPort : "443"); }
      },
        h("div", { class: "qs-choice__head" },
          h("span", { class: "qs-choice__t", text: msg("s1_all_ip") }),
          h("span", { class: "qs-radio" })
        ),
        h("span", { class: "qs-choice__sub", text: msg("s1_all_ip_d") }),
        portPillList(allPorts4)
      )
    );

    var submitNet = async function () {
      saveBtn.disabled = true;
      saveBtn.textContent = msg("saving");
      draft.conflictErr = null;
      try {
        await apiPost("api/setup/step/network", {
          bind_ip: draft.bind_ip,
          bind_ip6: draft.bind_ip6,
          webui_bind_ip: (draft.bind_ip && draft.sync_webui) ? draft.bind_ip : (draft.bind_ip ? "all" : ""),
          doh_port: draft.doh_port,
          dot_enabled: draft.dot_enabled,
          dot_port: draft.dot_port
        });
        state.certs = null;
        state.dnsResult = null;
        await refreshState();
        await goStage("cert");
      } catch (err) {
        if (err && err.status === 409 && err.data && err.data.reason === "port_conflict") {
          draft.conflictErr = err.data;
          draft.advOpen = true;
          render();
        } else {
          showToast(err.message, "danger");
          saveBtn.disabled = false;
          saveBtn.textContent = msg("save_next");
        }
      }
    };

    var dohInp = h("input", {
      class: "qs-input qs-input--mono",
      "data-focus-key": "s1-doh",
      value: draft.doh_port,
      oninput: function (ev) { draft.doh_port = ev.target.value.trim(); draft.manualPort = true; draft.conflictErr = null; },
      onkeydown: function (ev) { if (ev.key === "Enter") { ev.preventDefault(); submitNet(); } }
    });
    var dotInp = h("input", {
      class: "qs-input qs-input--mono",
      "data-focus-key": "s1-dot",
      value: draft.dot_port,
      disabled: !draft.dot_enabled,
      oninput: function (ev) { draft.dot_port = ev.target.value.trim(); draft.conflictErr = null; },
      onkeydown: function (ev) { if (ev.key === "Enter") { ev.preventDefault(); submitNet(); } }
    });

    var saveBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--primary",
      text: msg("save_next"),
      onclick: submitNet
    });

    var primOwnerClean = cleanOwner(hint.primary_443_owner) || "neighbour";
    var multiRecBanner = (draft.autoSelectedIp && draft.bind_ip === draft.autoSelectedIp)
      ? h("div", { class: "qs-note", "data-tone": "success" },
          h("span", { class: "qs-note__dot", text: "★" }),
          h("div", { class: "qs-note__body" },
            h("span", { class: "qs-note__t", text: msg("s1_multiip_rec", primOwnerClean, draft.autoSelectedIp) })
          )
        )
      : null;

    var selEntry = draft.bind_ip ? v4List.find(function (x) { return x.ip === draft.bind_ip; }) : null;
    var selP443 = selEntry && selEntry.ports ? selEntry.ports["443"] : allP443;
    var selWild443 = Boolean(selP443 && (selP443.state === "wildcard_busy" || selP443.scope === "wildcard" || selP443.bind_addr === "0.0.0.0"));

    var portWarn = null;
    if (draft.conflictErr) {
      var ce = draft.conflictErr;
      var ceOwner = cleanOwner(ce.owner) || "busy";
      portWarn = h("div", { class: "qs-note", "data-tone": "danger" },
        h("span", { class: "qs-note__dot", text: "!" }),
        h("div", { class: "qs-note__body" },
          h("span", { class: "qs-note__t", text: msg("s1_all_busy_443", ceOwner, ce.suggested_port || recDohPort) }),
          ce.suggested_port ? h("div", { class: "qs-btn-row" },
            h("button", {
              type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm",
              text: msg("s1_apply_sug_port", ce.suggested_port),
              onclick: function () {
                if (ce.kind === "dot") draft.dot_port = String(ce.suggested_port);
                else draft.doh_port = String(ce.suggested_port);
                draft.conflictErr = null;
                render();
              }
            })
          ) : null
        )
      );
    } else if (selWild443 && draft.doh_port === "443") {
      portWarn = h("div", { class: "qs-note", "data-tone": "warning" },
        h("span", { class: "qs-note__dot", text: "!" }),
        h("div", { class: "qs-note__body" },
          h("span", { class: "qs-note__t", text: msg("s1_wild_conflict", cleanOwner(selP443.owner || allP443.owner) || "service", recDohPort) })
        )
      );
    } else if (!draft.bind_ip && all443Busy && draft.doh_port === "443") {
      portWarn = h("div", { class: "qs-note", "data-tone": "warning" },
        h("span", { class: "qs-note__dot", text: "!" }),
        h("div", { class: "qs-note__body" },
          h("span", { class: "qs-note__t", text: msg("s1_all_busy_443", cleanOwner(allP443.owner) || "busy", recDohPort) })
        )
      );
    }

    var nbrInline = comps.length
      ? h("div", { class: "qs-nbr-inline" },
          h("span", { class: "qs-nbr-inline__lbl", text: msg("s1_nbrs_short") }),
          comps.map(function (c) {
            var nm = cleanOwner(c.name || c.id);
            var tip = (c.name || c.id) + (c.domain ? " · " + c.domain : "") + (c.summary ? " (" + c.summary + ")" : "");
            return h("span", { class: "qs-chip", "data-tone": "accent", text: nm, title: tip });
          })
        )
      : null;

    var sumParts = [
      "DoH :" + draft.doh_port,
      draft.dot_enabled ? ("DoT :" + draft.dot_port) : msg("s1_dot_off_s")
    ];
    if (v6Ips.length) {
      sumParts.push(
        draft.bind_ip6 === "none" ? msg("s1_v6_off_s")
          : (!draft.bind_ip6 || draft.bind_ip6 === "all" ? msg("s1_v6_auto_s") : ("IPv6 " + truncateEnd(draft.bind_ip6, 16)))
      );
    }
    if (draft.bind_ip && draft.sync_webui) {
      sumParts.push(msg("s1_webui_sum", draft.bind_ip));
    }

    var advExpanded = Boolean(draft.advOpen || portWarn);
    var v6PillBar = v6Ips.length ? h("div", { class: "qs-field" },
      h("span", { class: "qs-field__lbl", text: msg("s1_v6_lbl") }),
      h("div", { class: "qs-tabs", role: "group", "aria-label": msg("s1_v6_lbl") },
        h("button", {
          type: "button", class: "qs-tab",
          "aria-selected": String(!draft.bind_ip6 || draft.bind_ip6 === "all"),
          text: msg("s1_v6_all"),
          onclick: function () { draft.bind_ip6 = ""; draft.conflictErr = null; render(); }
        }),
        h("button", {
          type: "button", class: "qs-tab",
          "aria-selected": String(draft.bind_ip6 === "none"),
          text: msg("s1_v6_off"),
          onclick: function () { draft.bind_ip6 = "none"; draft.conflictErr = null; render(); }
        }),
        v6Ips.map(function (item) {
          return h("button", {
            type: "button", class: "qs-tab qs-mono",
            title: item.ip + (item.iface ? " · " + item.iface : ""),
            "aria-selected": String(draft.bind_ip6 === item.ip),
            text: truncateEnd(item.ip, 20),
            onclick: function () { draft.bind_ip6 = item.ip; draft.conflictErr = null; render(); }
          });
        })
      )
    ) : null;

    var advCard = h("div", { class: "qs-adv" },
      h("div", { class: "qs-adv__head" },
        h("div", { class: "qs-adv__meta" },
          h("span", { class: "qs-adv__lbl", text: msg("s1_adv_lbl") }),
          h("span", { class: "qs-adv__sum", text: sumParts.join(" · ") })
        ),
        h("button", {
          type: "button",
          class: "qs-btn qs-btn--secondary qs-btn--sm",
          text: advExpanded ? msg("s1_adv_close") : msg("s1_adv_open"),
          onclick: function () { draft.advOpen = !advExpanded; render(); }
        })
      ),
      advExpanded ? h("div", { class: "qs-adv__body" },
        portWarn,
        h("div", { class: "qs-grid-2" },
          h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("s1_doh_port") }), dohInp),
          h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("s1_dot_port") }), dotInp)
        ),
        h("label", { class: "qs-check" },
          h("input", {
            type: "checkbox",
            checked: draft.dot_enabled,
            onchange: function (ev) { draft.dot_enabled = ev.target.checked; render(); }
          }),
          h("span", { text: msg("s1_dot_on") })
        ),
        v6PillBar,
        draft.bind_ip ? h("div", { class: "qs-field" },
          h("label", { class: "qs-check" },
            h("input", {
              type: "checkbox",
              checked: Boolean(draft.sync_webui),
              onchange: function (ev) {
                draft.sync_webui = ev.target.checked;
                draft.webui_bind_ip = draft.sync_webui ? draft.bind_ip : "";
                render();
              }
            }),
            h("span", { text: msg("s1_webui_same_ip", draft.bind_ip) })
          ),
          draft.sync_webui ? h("span", { class: "qs-field__hint", text: msg("s1_webui_defer_hint") }) : null
        ) : null
      ) : null
    );

    return [
      multiRecBanner,
      h("div", { class: "qs-card" },
        h("div", { class: "qs-card__top" },
          h("strong", { text: msg("s1_ifaces") }),
          nbrInline
        ),
        h("div", { class: "qs-grid-2" }, ifaceCards)
      ),
      advCard,
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("password"); } }),
        h("div", { class: "qs-foot__end" }, saveBtn)
      )
    ];
  }

  // ── Stage 2: TLS Certificate Mode (Existing / Domain LE / IP Cert) ───
  function renderStageCert() {
    var certsInfo = state.certs || { certs: [] };
    var srv = (state.doc && state.doc.server) || {};
    var boundBindIp = (state.netDraft && state.netDraft.bind_ip) || certsInfo.bind_ip || srv.bind_ip || "";
    var targetIp = (boundBindIp && boundBindIp !== "none" && boundBindIp !== "all")
      ? boundBindIp
      : (certsInfo.target_ip || srv.target_ip || location.hostname);
    var usableCerts = (certsInfo.certs || []).filter(function (c) { return c && c.usable; });
    var draft = state.certDraft || {
      domain: (state.doc && state.doc.server && state.doc.server.domain) || certsInfo.suggested_domain || "",
      email: "",
      existing: usableCerts.length ? usableCerts[0].cert_path : ""
    };
    state.certDraft = draft;

    var cards = [
      { id: "existing", t: msg("s2_c_exist"), d: msg("s2_c_exist_d"), badge: usableCerts.length ? msg("s2_found_n", usableCerts.length) : null },
      { id: "issue_domain", t: msg("s2_c_dom"), d: msg("s2_c_dom_d"), badge: "DoH + DoT" },
      { id: "ip_cert", t: msg("s2_c_ip"), d: msg("s2_c_ip_d"), badge: msg("s2_ip_badge") }
    ];

    var modeRow = h("div", {
      class: "qs-grid-3",
      onmouseleave: function () {
        state.helperOverride = null;
        paintHelperText();
      }
    },
      cards.map(function (c) {
        return h("button", {
          type: "button",
          class: "qs-choice",
          "aria-checked": String(state.certModePick === c.id),
          onmouseenter: function () {
            state.helperOverride = { title: c.t, text: c.d };
            paintHelperText();
          },
          onclick: function () { state.certModePick = c.id; state.helperOverride = null; render(); }
        },
          h("div", { class: "qs-choice__head" },
            h("span", { class: "qs-choice__t", text: c.t }),
            h("span", { class: "qs-radio" })
          ),
          h("span", { class: "qs-choice__d", text: c.d }),
          c.badge ? h("span", { class: "qs-chip qs-chip--mono", "data-tone": "accent", text: c.badge }) : null
        );
      })
    );

    var detailCard = null;
    var activeJob = state.job && (state.job.step === "cert_issue_domain" || state.job.step === "cert_ip") ? state.job : null;
    var isRunning = Boolean(activeJob && activeJob.state === "running");
    var primaryFootBtn = null;

    if (state.certModePick === "existing") {
      if (!usableCerts.length) {
        detailCard = h("div", { class: "qs-card qs-card--soft" }, h("span", { class: "qs-field__hint", text: msg("s2_no_exist") }));
        primaryFootBtn = h("button", { type: "button", class: "qs-btn qs-btn--primary", disabled: true, text: msg("s2_attach") });
      } else {
        detailCard = h("div", { class: "qs-card" },
          h("div", { class: "qs-chips" },
            h("span", { class: "qs-chip", "data-tone": "success", text: msg("s2_no_acme_badge") }),
            h("span", { class: "qs-chip", "data-tone": "accent", text: msg("s2_ro_badge") })
          ),
          usableCerts.map(function (c) {
            return h("button", {
              type: "button",
              class: "qs-choice",
              title: c.cert_path || c.source || "",
              "aria-checked": String(draft.existing === c.cert_path),
              onclick: function () { draft.existing = c.cert_path; render(); }
            },
              h("div", { class: "qs-choice__head" },
                h("span", { class: "qs-choice__t qs-mono", text: c.domain }),
                h("span", { class: "qs-chip qs-chip--mono", "data-tone": "success", text: msg("s2_days_left", c.days != null ? c.days : "?") })
              ),
              c.product ? h("div", { class: "qs-chips" },
                h("span", { class: "qs-chip", "data-tone": "accent", text: c.product })
              ) : null
            );
          })
        );
        primaryFootBtn = h("button", {
          type: "button",
          class: "qs-btn qs-btn--primary",
          text: msg("s2_attach"),
          onclick: async function (ev) {
            var btn = ev.currentTarget;
            btn.disabled = true;
            btn.textContent = msg("saving");
            try {
              await apiPost("api/setup/step/cert", { mode: "existing", cert_path: draft.existing });
              await refreshState();
              await goStage("upstreams");
            } catch (err) {
              showToast(err.message, "danger");
              btn.disabled = false;
              btn.textContent = msg("s2_attach");
            }
          }
        });
      }
    } else if (state.certModePick === "issue_domain") {
      var runDnsCheck = async function () {
        var dm = (draft.domain || "").trim();
        if (!dm || dm.indexOf(".") < 1) return;
        try {
          state.dnsResult = await apiPost("api/setup/dns-check", { domain: dm, bind_ip: boundBindIp });
          render();
        } catch (err) {
          showToast(err.message, "danger");
        }
      };

      var submitIssueDom = async function (btn) {
        if (isRunning) return;
        if (btn) { btn.disabled = true; btn.textContent = msg("s2_issuing"); }
        try {
          var res = await apiPost("api/setup/step/cert", { mode: "issue_domain", domain: draft.domain, email: draft.email });
          state.job = res.job;
          render();
          startJobPoll(function (doneJob) {
            if (doneJob && doneJob.state === "done") goStage("upstreams");
          });
        } catch (err) {
          showToast(err.message, "danger");
          if (btn) { btn.disabled = false; btn.textContent = msg("s2_issue_dom"); }
        }
      };

      var domInp = h("input", {
        class: "qs-input qs-input--mono",
        "data-focus-key": "s2-dom",
        value: draft.domain,
        placeholder: "dns.example.com",
        oninput: function (ev) {
          draft.domain = ev.target.value.trim();
          clearTimeout(state.dnsTimer);
          if (draft.domain.indexOf(".") >= 1) {
            state.dnsTimer = setTimeout(runDnsCheck, 650);
          }
        },
        onkeydown: function (ev) {
          if (ev.key === "Enter") {
            ev.preventDefault();
            clearTimeout(state.dnsTimer);
            runDnsCheck();
          }
        }
      });
      var emailInp = h("input", {
        class: "qs-input",
        "data-focus-key": "s2-email",
        value: draft.email,
        placeholder: "ops@example.com",
        oninput: function (ev) { draft.email = ev.target.value.trim(); },
        onkeydown: function (ev) { if (ev.key === "Enter") { ev.preventDefault(); submitIssueDom(primaryFootBtn); } }
      });

      var dnsBanner = null;
      if (state.dnsResult && state.dnsResult.domain === draft.domain.toLowerCase()) {
        var r = state.dnsResult;
        if (r.status === "ok") {
          dnsBanner = h("div", { class: "qs-note", "data-tone": "success" },
            h("span", { class: "qs-note__dot", text: "✓" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s2_dns_ok", r.domain) }))
          );
        } else if (r.status === "cloudflare") {
          dnsBanner = h("div", { class: "qs-note", "data-tone": "warning" },
            h("span", { class: "qs-note__dot", text: "!" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s2_dns_cf") }))
          );
        } else if (r.status === "wrong_bind_ip") {
          var expIp = r.expected_ip || targetIp;
          var resIps = (r.resolved_ips || r.a || []).join(", ");
          dnsBanner = h("div", { class: "qs-note", "data-tone": "warning" },
            h("span", { class: "qs-note__dot", text: "!" }),
            h("div", { class: "qs-note__body" },
              h("span", { class: "qs-note__t", text: msg("s2_dns_wrong_bind", resIps, expIp) }),
              expIp ? h("div", { class: "qs-btn-row" },
                h("button", {
                  type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm",
                  text: msg("s2_copy_ip", expIp),
                  onclick: function () { copyStr(expIp); }
                })
              ) : null
            )
          );
        } else if (r.status === "mismatch") {
          dnsBanner = h("div", { class: "qs-note", "data-tone": "warning" },
            h("span", { class: "qs-note__dot", text: "!" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s2_dns_mis", (r.a || []).concat(r.aaaa || []).join(", "), r.expected_ip || (r.server_v4 || []).join(", ")) }))
          );
        } else {
          dnsBanner = h("div", { class: "qs-note", "data-tone": "warning" },
            h("span", { class: "qs-note__dot", text: "!" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s2_dns_nx", r.domain) }))
          );
        }
      }

      var targetIpBar = targetIp ? h("div", { class: "qs-ip-target" },
        h("div", { class: "qs-ip-target__l" },
          h("span", { class: "qs-ip-target__k", text: msg("s2_target_ip_lbl") }),
          h("span", { class: "qs-ip-target__v", text: targetIp })
        ),
        h("button", { type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: msg("copy"), onclick: function () { copyStr(targetIp); } })
      ) : null;

      detailCard = h("div", { class: "qs-card" },
        targetIpBar,
        h("div", { class: "qs-field" },
          h("span", { class: "qs-field__lbl", text: msg("s2_dom_lbl") }),
          h("div", { class: "qs-field__row" },
            domInp,
            h("button", { type: "button", class: "qs-btn qs-btn--secondary", text: msg("s2_dns_check"), onclick: runDnsCheck })
          )
        ),
        dnsBanner,
        h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("s2_email_lbl") }), emailInp)
      );
      primaryFootBtn = h("button", {
        type: "button",
        class: "qs-btn qs-btn--primary",
        disabled: isRunning,
        text: isRunning ? msg("s2_issuing") : msg("s2_issue_dom"),
        onclick: function (ev) { submitIssueDom(ev.currentTarget); }
      });
    } else {
      var fbBanner = null;
      if (activeJob && activeJob.state === "failed" && activeJob.result && activeJob.result.fallback === "self_signed") {
        fbBanner = h("div", { class: "qs-note", "data-tone": "warning" },
          h("span", { class: "qs-note__dot", text: "!" }),
          h("div", { class: "qs-note__body" },
            h("span", { class: "qs-note__t", text: msg("s2_ip_fb_title") }),
            h("span", { class: "qs-note__d", text: msg("s2_ip_fb_desc", activeJob.result.reason || "port80") }),
            activeJob.result.fingerprint ? renderCodeBox("SHA-256", activeJob.result.fingerprint) : null
          )
        );
      }
      detailCard = h("div", { class: "qs-card" },
        targetIp ? h("div", { class: "qs-ip-target" },
          h("div", { class: "qs-ip-target__l" },
            h("span", { class: "qs-ip-target__k", text: msg("s2_ip_target_lbl") }),
            h("span", { class: "qs-ip-target__v", text: targetIp })
          ),
          h("button", { type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: msg("copy"), onclick: function () { copyStr(targetIp); } })
        ) : null,
        h("p", { class: "qs-choice__d", text: msg("s2_ip_compat") }),
        fbBanner
      );
      primaryFootBtn = h("button", {
        type: "button",
        class: "qs-btn qs-btn--primary",
        disabled: isRunning,
        text: isRunning ? msg("s2_issuing") : msg("s2_ip_btn"),
        onclick: async function (ev) {
          var btn = ev.currentTarget;
          btn.disabled = true;
          btn.textContent = msg("s2_issuing");
          try {
            var res = await apiPost("api/setup/step/cert", { mode: "ip_cert", ip: targetIp, self_signed_fallback: true });
            state.job = res.job;
            render();
            startJobPoll(function (doneJob) {
              if (doneJob && doneJob.state === "done") goStage("upstreams");
            });
          } catch (err) {
            showToast(err.message, "danger");
            btn.disabled = false;
            btn.textContent = msg("s2_ip_btn");
          }
        }
      });
    }

    return [
      modeRow,
      detailCard,
      renderJobCard(activeJob),
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("network"); } }),
        h("div", { class: "qs-foot__end" }, primaryFootBtn)
      )
    ];
  }

  // ── Stage 3: Encrypted Upstreams & Live Latency Benchmark ────────────
  function renderStageUpstreams() {
    var ups = state.upstreams || { catalog: [], measure: {} };
    var cat = Array.isArray(ups.catalog) ? ups.catalog.slice() : [];
    var meas = ups.measure || {};
    var activeBench = state.job && state.job.step === "bench" ? state.job : null;
    if (activeBench && activeBench.state === "done" && activeBench.result && activeBench.result.results) {
      meas = activeBench.result.results;
      ups.measure = meas;
    }

    cat.sort(function (a, b) {
      var wa = meas[a.id] && meas[a.id].warm != null ? Number(meas[a.id].warm) : 99999;
      var wb = meas[b.id] && meas[b.id].warm != null ? Number(meas[b.id].warm) : 99999;
      return wa - wb;
    });

    var maxWarm = 120;
    cat.forEach(function (c) {
      var w = meas[c.id] && meas[c.id].warm;
      if (w != null && Number(w) > maxWarm) maxWarm = Number(w);
    });

    var benchBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--secondary",
      disabled: Boolean(activeBench && activeBench.state === "running"),
      text: activeBench && activeBench.state === "running" ? msg("s3_benching") : msg("s3_bench_btn"),
      onclick: async function () {
        try {
          var res = await apiPost("api/setup/bench", {});
          state.job = res.job;
          render();
          startJobPoll(function (doneJob) {
            if (doneJob && doneJob.state === "done" && doneJob.result && Array.isArray(doneJob.result.recommended) && doneJob.result.recommended.length) {
              state.selectedUps = doneJob.result.recommended.slice(0, 3);
            }
          });
        } catch (err) {
          showToast(err.message, "danger");
        }
      }
    });

    var rows = cat.map(function (c) {
      var picked = state.selectedUps.indexOf(c.id) >= 0;
      var m = meas[c.id];
      var warm = m && m.warm != null ? Math.round(Number(m.warm)) : null;
      var barCls = "qs-progress qs-progress--lat " + (warm == null ? "" : (warm <= 40 ? "qs-progress--fast" : (warm <= 120 ? "qs-progress--med" : "qs-progress--slow")));
      var pct = warm == null ? 0 : Math.max(8, Math.min(100, Math.round((warm / maxWarm) * 100)));
      return h("button", {
        type: "button",
        class: "qs-ups-row",
        "aria-pressed": String(picked),
        onclick: function () {
          var idx = state.selectedUps.indexOf(c.id);
          if (idx >= 0) state.selectedUps.splice(idx, 1);
          else state.selectedUps.push(c.id);
          render();
        }
      },
        h("div", { class: "qs-ups-row__top" },
          h("div", { class: "qs-ups-row__l" },
            h("span", { class: "qs-box", text: picked ? "✓" : "" }),
            h("span", { class: "qs-ups-row__name", text: c.name || c.id }),
            h("span", { class: "qs-chip qs-chip--mono", text: (c.proto || "dot").toUpperCase() })
          ),
          h("span", {
            class: "qs-ups-row__ms",
            text: warm != null ? msg("s3_ms", warm) : (m && m.error ? m.error : "—")
          })
        ),
        warm != null ? h("progress", { class: barCls, value: String(pct), max: "100" }) : null
      );
    });

    // Inline + Custom upstream collapsible form (persisted across polling re-renders)
    var cu = state.cuDraft;
    var cuProto = h("select", {
      class: "qs-select",
      "data-focus-key": "s3-cu-proto",
      onchange: function (ev) {
        cu.proto = ev.target.value;
        if (!cu.port || cu.port === "853" || cu.port === "443") cu.port = cu.proto === "doh" ? "443" : "853";
        render();
      }
    },
      h("option", { value: "dot", selected: cu.proto !== "doh" ? true : null, text: "DoT (853)" }),
      h("option", { value: "doh", selected: cu.proto === "doh" ? true : null, text: "DoH (443)" })
    );
    var cuHost = h("input", {
      class: "qs-input qs-input--mono",
      "data-focus-key": "s3-cu-host",
      value: cu.host,
      placeholder: "dns.example.org",
      oninput: function (ev) { cu.host = ev.target.value; }
    });
    var cuPort = h("input", {
      class: "qs-input qs-input--mono",
      "data-focus-key": "s3-cu-port",
      value: cu.port,
      placeholder: cu.proto === "doh" ? "443" : "853",
      oninput: function (ev) { cu.port = ev.target.value; }
    });
    var cuPath = h("input", {
      class: "qs-input qs-input--mono",
      "data-focus-key": "s3-cu-path",
      value: cu.path,
      placeholder: "/dns-query",
      oninput: function (ev) { cu.path = ev.target.value; }
    });
    var cuName = h("input", {
      class: "qs-input",
      "data-focus-key": "s3-cu-name",
      value: cu.name,
      placeholder: "My Upstream",
      oninput: function (ev) { cu.name = ev.target.value; }
    });
    var customDetails = h("details", {
      class: "qs-details",
      open: cu.open ? true : null,
      ontoggle: function (ev) { cu.open = Boolean(ev.currentTarget.open); }
    },
      h("summary", { text: msg("s3_custom_sum") }),
      h("div", { class: "qs-details__body" },
        h("div", { class: "qs-grid-2" }, cuProto, cuPort),
        cuHost, cuPath, cuName,
        h("button", {
          type: "button",
          class: "qs-btn qs-btn--secondary",
          text: msg("s3_custom_add"),
          onclick: async function (ev) {
            var btn = ev.currentTarget;
            btn.disabled = true;
            try {
              var added = await apiPost("api/setup/custom-upstream", {
                proto: cu.proto, host: cu.host.trim(), port: cu.port.trim(),
                path: cu.path.trim(), name: cu.name.trim()
              });
              state.upstreams.catalog = added.catalog || state.upstreams.catalog;
              if (added.id && state.selectedUps.indexOf(added.id) < 0) state.selectedUps.push(added.id);
              state.cuDraft = { open: false, proto: "dot", host: "", port: "853", path: "", name: "" };
              showToast(msg("s3_custom_added"));
              render();
            } catch (err) {
              showToast(err.message, "danger");
              btn.disabled = false;
            }
          }
        })
      )
    );

    var saveBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--primary",
      text: msg("save_next"),
      onclick: async function () {
        if (!state.selectedUps.length) { showToast(msg("s3_err_pick"), "danger"); return; }
        saveBtn.disabled = true;
        saveBtn.textContent = msg("saving");
        try {
          await apiPost("api/setup/step/upstreams", { ids: state.selectedUps, policy: state.selectedPolicy });
          await refreshState();
          await goStage("deploy");
        } catch (err) {
          showToast(err.message, "danger");
          saveBtn.disabled = false;
          saveBtn.textContent = msg("save_next");
        }
      }
    });

    var catById = {};
    cat.forEach(function (c) { catById[c.id] = c.name || c.id; });
    var benchNote = null;
    if (activeBench) {
      if (activeBench.state === "running") {
        benchNote = h("div", { class: "qs-note", "data-tone": "accent" },
          h("span", { class: "qs-note__dot", text: "…" }),
          h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("job_bench_wait") }))
        );
      } else if (activeBench.state === "done" && activeBench.result && Array.isArray(activeBench.result.ranked)) {
        var topNames = (activeBench.result.recommended || []).map(function (rid) { return catById[rid] || rid; }).join(", ") || "—";
        benchNote = h("div", { class: "qs-note", "data-tone": "success" },
          h("span", { class: "qs-note__dot", text: "✓" }),
          h("div", { class: "qs-note__body" },
            h("span", { class: "qs-note__t", text: msg("job_bench_done", activeBench.result.ranked.length, topNames) })
          )
        );
      } else if (activeBench.state === "failed") {
        benchNote = h("div", { class: "qs-note", "data-tone": "danger" },
          h("span", { class: "qs-note__dot", text: "!" }),
          h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("job_bench_err") }))
        );
      }
    }

    return [
      h("div", { class: "qs-card" },
        h("div", { class: "qs-card__top" },
          h("strong", { text: msg("st_upstreams") }),
          benchBtn
        ),
        benchNote,
        h("div", { class: "qs-ups-list" }, rows)
      ),
      h("div", { class: "qs-card" },
        h("strong", { text: msg("s3_policy_lbl") }),
        h("div", { class: "qs-grid-2" },
          h("button", {
            type: "button", class: "qs-choice", "aria-checked": String(state.selectedPolicy === "fastest"),
            onclick: function () { state.selectedPolicy = "fastest"; render(); }
          },
            h("div", { class: "qs-choice__head" }, h("span", { class: "qs-choice__t", text: msg("s3_pol_fast") }), h("span", { class: "qs-radio" })),
            h("span", { class: "qs-choice__d", text: msg("s3_pol_fast_d") })
          ),
          h("button", {
            type: "button", class: "qs-choice", "aria-checked": String(state.selectedPolicy === "roundrobin"),
            onclick: function () { state.selectedPolicy = "roundrobin"; render(); }
          },
            h("div", { class: "qs-choice__head" }, h("span", { class: "qs-choice__t", text: msg("s3_pol_rr") }), h("span", { class: "qs-radio" })),
            h("span", { class: "qs-choice__d", text: msg("s3_pol_rr_d") })
          )
        )
      ),
      customDetails,
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("cert"); } }),
        h("div", { class: "qs-foot__end" }, saveBtn)
      )
    ];
  }

  // ── Stage 4: Ad Filtering, Protection & Live Deploy ──────────────────
  function renderStageDeploy() {
    var pr = state.protection;
    var activeDeploy = state.job && state.job.step === "deploy" ? state.job : null;
    var presets = [
      { id: "off", t: msg("s4_p_off"), d: msg("s4_p_off_d") },
      { id: "basic", t: msg("s4_p_basic"), d: msg("s4_p_basic_d") },
      { id: "strict", t: msg("s4_p_strict"), d: msg("s4_p_strict_d") }
    ];

    var qpsInp = h("input", {
      class: "qs-input qs-input--mono",
      type: "number",
      min: "0",
      max: "100000",
      value: String(pr.qps),
      oninput: function (ev) { pr.qps = Number(ev.target.value || 0); }
    });

    var deployBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--primary",
      disabled: Boolean(activeDeploy && activeDeploy.state === "running"),
      text: activeDeploy && activeDeploy.state === "running" ? msg("s4_deploying") : msg("s4_deploy_btn"),
      onclick: async function () {
        deployBtn.disabled = true;
        try {
          await apiPost("api/setup/step/protection", pr);
          var res = await apiPost("api/setup/step/deploy", {});
          state.job = res.job;
          render();
          startJobPoll(function (doneJob) {
            if (doneJob && doneJob.state === "done") {
              showToast(msg("s4_deployed"));
              goStage("device");
            }
          });
        } catch (err) {
          showToast(err.message, "danger");
          deployBtn.disabled = false;
        }
      }
    });

    return [
      h("div", { class: "qs-grid-3" },
        presets.map(function (p) {
          return h("button", {
            type: "button", class: "qs-choice", "aria-checked": String(pr.preset === p.id),
            onclick: function () { pr.preset = p.id; render(); }
          },
            h("div", { class: "qs-choice__head" }, h("span", { class: "qs-choice__t", text: p.t }), h("span", { class: "qs-radio" })),
            h("span", { class: "qs-choice__d", text: p.d })
          );
        })
      ),
      h("div", { class: "qs-card" },
        h("div", { class: "qs-grid-2" },
          h("div", { class: "qs-field" },
            h("span", { class: "qs-field__lbl", text: msg("s4_sched_lbl") }),
            h("div", { class: "qs-tabs" },
              ["off", "6h", "12h", "24h"].map(function (sc) {
                return h("button", {
                  type: "button", class: "qs-tab", "aria-selected": String(pr.schedule === sc), text: sc,
                  onclick: function () { pr.schedule = sc; render(); }
                });
              })
            )
          ),
          h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("s4_qps_lbl") }), qpsInp)
        )
      ),
      renderJobCard(activeDeploy),
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("upstreams"); } }),
        h("div", { class: "qs-foot__end" }, deployBtn)
      )
    ];
  }

  // ── Stage 5: First Device, QR, Snippets + Undo & Live Handshake ──────
  function renderStageDevice() {
    var d = state.deviceData || {};
    var dohUrl = d.doh_url || (state.doc && state.doc.server && state.doc.server.doh_url) || "";
    var hs = state.handshake || {};
    var connected = Boolean(hs.connected);

    var createDeviceBtn = null;
    var submitCreateDevice = async function () {
      var nm = (state.devNameDraft || "").trim() || "My Phone";
      if (createDeviceBtn) { createDeviceBtn.disabled = true; createDeviceBtn.textContent = msg("saving"); }
      try {
        state.deviceData = await apiPost("api/setup/step/device", { action: "create", name: nm, filter_mode: "global" });
        render();
      } catch (err) {
        showToast(err.message, "danger");
        if (createDeviceBtn) { createDeviceBtn.disabled = false; createDeviceBtn.textContent = msg("s5_usr_create"); }
      }
    };

    var nameInp = h("input", {
      class: "qs-input",
      "data-focus-key": "s5-name",
      placeholder: msg("s5_usr_ph"),
      value: state.devNameDraft || "",
      oninput: function (ev) { state.devNameDraft = ev.target.value; },
      onkeydown: function (ev) { if (ev.key === "Enter") { ev.preventDefault(); submitCreateDevice(); } }
    });

    createDeviceBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--primary",
      text: msg("s5_usr_create"),
      onclick: submitCreateDevice
    });

    var createCard = h("div", { class: "qs-card" },
      h("div", { class: "qs-field" },
        h("span", { class: "qs-field__lbl", text: msg("s5_usr_name") }),
        h("div", { class: "qs-field__row" },
          nameInp,
          createDeviceBtn
        )
      ),
      h("div", { class: "qs-btn-row" },
        h("button", {
          type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: msg("s5_usr_main"),
          onclick: async function () {
            state.deviceData = await apiPost("api/setup/step/device", { action: "select", user_id: "_admin" });
            render();
          }
        }),
        d.can_undo ? h("button", {
          type: "button", class: "qs-btn qs-btn--danger qs-btn--sm", text: msg("s5_usr_undo"),
          onclick: async function () {
            state.deviceData = await apiPost("api/setup/step/device", { action: "undo" });
            render();
          }
        }) : null
      )
    );

    var devTabs = [
      { id: "apple", lbl: msg("s5_tab_apple") },
      { id: "android", lbl: msg("s5_tab_android") },
      { id: "win", lbl: msg("s5_tab_win") },
      { id: "router", lbl: msg("s5_tab_router") },
      { id: "browser", lbl: msg("s5_tab_browser") }
    ];

    var tabBody = null;
    var undoCmd = "";
    if (state.deviceTab === "apple") {
      var iosQr = (d.ios && d.ios.svg) ? safeSvgNode(d.ios.svg) : safeSvgNode(d.qr_doh_svg);
      undoCmd = state.lang === "en"
        ? "Settings -> General -> VPN & Device Management -> goDNS Pro -> Remove Profile"
        : "Настройки → Основные → VPN и управление устройством → goDNS Pro → Удалить профиль";
      tabBody = h("div", { class: "qs-card qs-card--soft" },
        h("div", { class: "qs-qr-zone" },
          iosQr ? h("div", { class: "qs-qr-paper" }, iosQr) : null,
          h("div", { class: "qs-field" },
            d.ios && d.ios.download_url ? h("a", { class: "qs-btn qs-btn--primary", href: d.ios.download_url, text: msg("s5_dl_profile") }) : null,
            dohUrl ? renderCodeBox("DoH URL", dohUrl) : null
          )
        )
      );
    } else if (state.deviceTab === "android") {
      var and = d.android || {};
      var isIpMode = and.state === "ip_mode";
      var andQr = and.svg ? safeSvgNode(and.svg) : safeSvgNode(d.qr_doh_svg);
      undoCmd = isIpMode
        ? (state.lang === "en"
          ? "Chrome -> Settings -> Privacy & Security -> Use secure DNS -> With your current service provider"
          : "Chrome → Настройки → Конфиденциальность и безопасность → Безопасный DNS → Использовать текущего провайдера")
        : (state.lang === "en"
          ? "Settings -> Network & Internet -> Private DNS -> Automatic"
          : "Настройки → Сеть и интернет → Частный DNS → Автоматически");
      tabBody = h("div", { class: "qs-card qs-card--soft" },
        isIpMode ? h("div", { class: "qs-note", "data-tone": "warning" },
          h("span", { class: "qs-note__dot", text: "!" }),
          h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_android_ip") }))
        ) : null,
        h("div", { class: "qs-qr-zone" },
          andQr ? h("div", { class: "qs-qr-paper" }, andQr) : null,
          h("div", { class: "qs-field" },
            and.host ? renderCodeBox("Private DNS (DoT :853)", and.host) : renderCodeBox("DoH (Chrome / Intra)", dohUrl)
          )
        )
      );
    } else if (state.deviceTab === "win") {
      undoCmd = "netsh dns delete encryption server=all";
      tabBody = h("div", { class: "qs-card qs-card--soft" },
        renderCodeBox("Windows 11 DoH", (d.snippets && d.snippets.os) || dohUrl)
      );
    } else if (state.deviceTab === "router") {
      undoCmd = state.lang === "en" ? "Disable DoH in router DNS settings and revert to ISP DNS." : "Отключите DoH в настройках DNS роутера и верните DNS провайдера.";
      tabBody = h("div", { class: "qs-card qs-card--soft" },
        renderCodeBox("Keenetic / MikroTik / OpenWrt", (d.snippets && d.snippets.routers) || dohUrl)
      );
    } else {
      undoCmd = state.lang === "en" ? "Browser Settings -> Security -> Use secure DNS -> OS default" : "Настройки браузера → Безопасность → Безопасный DNS → По умолчанию";
      tabBody = h("div", { class: "qs-card qs-card--soft" },
        renderCodeBox("Chrome / Firefox / Edge", (d.snippets && d.snippets.browsers) || dohUrl)
      );
    }

    var probeBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--secondary qs-btn--sm",
      text: msg("s5_probe_btn"),
      onclick: async function () {
        probeBtn.disabled = true;
        try {
          var pr = await apiPost("api/setup/handshake/probe", {});
          if (pr.probe_ok) {
            state.handshake = Object.assign({}, state.handshake || {}, { connected: true, last_probe: pr });
            showToast(msg("s5_probe_ok", pr.latency_ms != null ? pr.latency_ms : "?"));
          } else {
            showToast(msg("s5_probe_fail", pr.detail || "HTTP " + pr.status_code), "danger");
          }
          render();
        } catch (err) {
          showToast(err.message, "danger");
        } finally { probeBtn.disabled = false; }
      }
    });

    var hsCard = h("div", { class: "qs-pulse-card", "data-connected": String(connected) },
      h("span", { class: "qs-pulse-dot" }),
      h("div", { class: "qs-note__body" },
        h("span", { class: "qs-note__t", text: connected ? msg("s5_hs_ok") : msg("s5_hs_wait") }),
        hs.last_probe && hs.last_probe.latency_ms != null
          ? h("span", { class: "qs-note__d qs-mono", text: msg("s5_probe_ok", hs.last_probe.latency_ms) })
          : null
      ),
      probeBtn
    );

    return [
      createCard,
      h("div", { class: "qs-card" },
        h("div", { class: "qs-tabs", role: "tablist" },
          devTabs.map(function (tb) {
            return h("button", {
              type: "button", role: "tab", class: "qs-tab",
              "aria-selected": String(state.deviceTab === tb.id), text: tb.lbl,
              onclick: function () { state.deviceTab = tb.id; render(); }
            });
          })
        ),
        tabBody,
        h("details", { class: "qs-details" },
          h("summary", { text: msg("s5_undo_title") }),
          h("div", { class: "qs-details__body" }, h("pre", { class: "qs-code", text: undoCmd }))
        )
      ),
      hsCard,
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("deploy"); } }),
        h("div", { class: "qs-foot__end" },
          h("button", { type: "button", class: "qs-btn qs-btn--primary", text: msg("next"), onclick: function () { goStage("finish"); } })
        )
      )
    ];
  }

  // ── Stage 6: Ready & Seamless Panel Handoff ──────────────────────────
  function renderStageFinish() {
    var srv = (state.doc && state.doc.server) || {};
    var dom = srv.domain || "";
    var onIpWithDomainReady = Boolean(dom && srv.has_domain_cert && location.hostname !== dom);

    var moveCard = onIpWithDomainReady ? h("div", { class: "qs-note", "data-tone": "accent" },
      h("span", { class: "qs-note__dot", text: "→" }),
      h("div", { class: "qs-note__body" },
        h("span", { class: "qs-note__t", text: msg("s6_move_title", dom) }),
        h("span", { class: "qs-note__d", text: msg("s6_move_desc") }),
        h("div", { class: "qs-btn-row" },
          h("button", {
            type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: msg("s6_move_btn", dom),
            onclick: async function (ev) {
              ev.currentTarget.disabled = true;
              try {
                var mv = await apiPost("api/setup/move-token", { host: dom });
                if (mv.url) location.href = mv.url;
              } catch (err) {
                showToast(err.message, "danger");
                ev.currentTarget.disabled = false;
              }
            }
          })
        )
      )
    ) : null;

    var finishBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--primary",
      text: msg("s6_open_panel"),
      onclick: async function () {
        finishBtn.disabled = true;
        try {
          var fin = await apiPost("api/setup/step/finish", {});
          if (fin.panel_url) location.replace(fin.panel_url);
        } catch (err) {
          showToast(err.message, "danger");
          finishBtn.disabled = false;
        }
      }
    });

    var catById = {};
    if (state.upstreams && Array.isArray(state.upstreams.catalog)) {
      state.upstreams.catalog.forEach(function (c) { catById[c.id] = c.name || c.id; });
    }
    var upsNames = (srv.upstream_ids || []).map(function (id) { return catById[id] || id; }).join(", ")
      || (srv.policy === "roundrobin" ? msg("s3_pol_rr") : msg("s3_pol_fast"));
    var tlsLabel = srv.cert_mode === "ip" ? ("Let's Encrypt IP · " + (srv.cert_host || "")) : (srv.domain || "TLS");
    var fltSched = String(srv.filters_schedule || "").trim().toLowerCase();
    var fltLabel = !srv.filters_enabled
      ? msg("s6_flt_off")
      : ((!fltSched || fltSched === "off") ? (state.lang === "en" ? "ON" : "Вкл") : msg("s6_flt_on", fltSched));
    var portsLabel = "DoH :" + (srv.doh_port || "443") + (srv.dot_enabled !== false ? (" · DoT :" + (srv.dot_port || "853")) : "");

    return [
      h("div", { class: "qs-card" },
        h("div", { class: "qs-ready-head" },
          h("span", { class: "qs-ready-head__ic", text: "✓" }),
          h("div", { class: "qs-ready-head__b" },
            h("span", { class: "qs-ready-head__t", text: msg("s6_ready_badge") }),
            h("span", { class: "qs-ready-head__s", text: tlsLabel })
          )
        ),
        h("div", { class: "qs-tiles" },
          h("div", { class: "qs-tile" }, h("span", { class: "qs-tile__k", text: msg("s6_t_tls") }), h("span", { class: "qs-tile__v", text: tlsLabel })),
          h("div", { class: "qs-tile" }, h("span", { class: "qs-tile__k", text: msg("s6_t_ports") }), h("span", { class: "qs-tile__v", text: portsLabel })),
          h("div", { class: "qs-tile" }, h("span", { class: "qs-tile__k", text: msg("s6_t_ups") }), h("span", { class: "qs-tile__v", text: upsNames })),
          h("div", { class: "qs-tile" }, h("span", { class: "qs-tile__k", text: msg("s6_t_flt") }), h("span", { class: "qs-tile__v", text: fltLabel }))
        ),
        srv.doh_url ? renderCodeBox(msg("s6_t_endpoint"), srv.doh_url) : null
      ),
      moveCard,
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("device"); } }),
        h("div", { class: "qs-foot__end" }, finishBtn)
      )
    ];
  }

  // ── Left Rail, Mobile Bar, Contextual Helper & Root Render ───────────
  function renderControls() {
    return h("div", { class: "qs-ctrl-row" },
      h("div", { class: "qs-seg", role: "group", "aria-label": "Language" },
        h("button", { type: "button", class: "qs-seg__b", "aria-pressed": String(state.lang === "ru"), text: "RU", onclick: function () { setLanguage("ru"); } }),
        h("button", { type: "button", class: "qs-seg__b", "aria-pressed": String(state.lang === "en"), text: "EN", onclick: function () { setLanguage("en"); } })
      ),
      h("button", {
        type: "button",
        class: "qs-btn qs-btn--secondary qs-btn--sm",
        text: state.theme === "dark" ? msg("theme_light") : msg("theme_dark"),
        onclick: function () { setTheme(state.theme === "dark" ? "light" : "dark"); }
      })
    );
  }

  function renderStageList(closeSheetAfter) {
    var pwReady = Boolean(state.doc && state.doc.password_set);
    return h("ol", { class: "qs-steps" },
      STAGES.map(function (st) {
        var stState = stageStatus(st.id);
        var clickable = st.id === "password" || (pwReady && (stState === "done" || stState === "current" || stageIndex(st.id) <= stageIndex(state.stage) + 1));
        return h("li", {},
          h("button", {
            type: "button",
            class: "qs-step",
            "data-state": stState,
            "data-clickable": String(clickable),
            disabled: !clickable,
            onclick: function () {
              if (!clickable) return;
              if (closeSheetAfter) state.sheetOpen = false;
              goStage(st.id);
            }
          },
            h("span", { class: "qs-step__n", text: stState === "done" ? "✓" : st.num }),
            h("span", { class: "qs-step__b" },
              h("span", { class: "qs-step__t", text: msg("st_" + st.id) }),
              h("span", { class: "qs-step__s", text: msg("st_" + st.id + "_s") })
            )
          )
        );
      })
    );
  }

  function paintHelperText() {
    var prefix = "s" + stageIndex(state.stage);
    var title = (state.helperOverride && state.helperOverride.title) || msg(prefix + "_helper_t");
    var body = (state.helperOverride && state.helperOverride.text) || msg(prefix + "_helper_p");
    document.querySelectorAll("[data-qs-helper-title]").forEach(function (n) { n.textContent = title; });
    document.querySelectorAll("[data-qs-helper-text]").forEach(function (n) { n.textContent = body; });
  }

  function renderHelperContent() {
    var prefix = "s" + stageIndex(state.stage);
    var title = (state.helperOverride && state.helperOverride.title) || msg(prefix + "_helper_t");
    var body = (state.helperOverride && state.helperOverride.text) || msg(prefix + "_helper_p");
    return [
      h("div", { class: "qs-helper__card" },
        h("span", { class: "qs-helper__cap", text: msg("arch_cap") }),
        buildArchSvg(state.stage)
      ),
      h("div", { class: "qs-helper__card" },
        h("span", { class: "qs-helper__cap", text: msg("why_cap") }),
        h("h2", { class: "qs-helper__title", "data-qs-helper-title": "1", text: title }),
        h("p", { class: "qs-helper__text", "data-qs-helper-text": "1", text: body })
      )
    ];
  }

  function captureFocus(root) {
    var act = document.activeElement;
    if (!act || !root || !root.contains(act)) return null;
    var fkey = act.getAttribute("data-focus-key");
    if (!fkey) return null;
    var snap = { key: fkey, start: null, end: null };
    try { snap.start = act.selectionStart; snap.end = act.selectionEnd; } catch (e) { /* ignore */ }
    return snap;
  }

  function restoreFocus(root, snap) {
    if (!snap || !root) return;
    var elTarget = root.querySelector('[data-focus-key="' + snap.key + '"]');
    if (!elTarget) return;
    try {
      elTarget.focus({ preventScroll: true });
      if (snap.start !== null && snap.end !== null && typeof elTarget.setSelectionRange === "function") {
        elTarget.setSelectionRange(snap.start, snap.end);
      }
    } catch (e) { /* ignore */ }
  }

  function render() {
    var root = document.getElementById("app");
    var layers = document.getElementById("layers");
    if (!root) return;
    var focusSnap = captureFocus(root);
    root.textContent = "";
    if (layers) layers.textContent = "";

    if (!state.session || !state.session.auth) {
      root.appendChild(renderAuthGate());
      return;
    }

    var idx = stageIndex(state.stage);
    var stepPos = Math.min(6, idx);
    var eta = remainingMinutes();
    var hostTxt = (state.doc && state.doc.server && (state.doc.server.domain || state.doc.server.cert_host)) || location.hostname;

    var rail = h("aside", { class: "qs-rail", "aria-label": msg("stages_title") },
      h("div", { class: "qs-brand" },
        h("span", { class: "qs-brand__mark", text: "DNS" }),
        h("div", { class: "qs-brand__meta" },
          h("span", { class: "qs-brand__name", text: "goDNS Pro" }),
          h("span", { class: "qs-brand__host", text: hostTxt })
        )
      ),
      h("div", { class: "qs-rail__prog" },
        h("div", { class: "qs-rail__prog-row" },
          h("span", { class: "qs-rail__prog-title", text: msg("step_of", stepPos) }),
          eta > 0 ? h("span", { class: "qs-rail__prog-eta", text: msg("eta_min", eta) }) : null
        ),
        h("progress", { class: "qs-progress", value: String(stepPos), max: "6" })
      ),
      renderStageList(false),
      h("div", { class: "qs-rail__sp" }),
      h("div", { class: "qs-rail__foot" },
        renderControls(),
        h("div", { class: "qs-ssh-hint" },
          h("span", { text: msg("ssh_escape") }),
          h("code", { text: "sudo godns" })
        )
      )
    );

    var mbar = h("header", { class: "qs-mbar" },
      h("span", { class: "qs-brand__mark", text: "DNS" }),
      h("button", {
        type: "button", class: "qs-mbar__main",
        onclick: function () { state.sheetOpen = true; render(); }
      },
        h("span", { class: "qs-mbar__title", text: msg("step_of", stepPos) + " · " + msg("st_" + state.stage) }),
        h("span", { class: "qs-mbar__dots" },
          STAGES.slice(1).map(function (st) {
            return h("span", { class: "qs-mbar__dot", "data-state": stageStatus(st.id) });
          })
        )
      ),
      h("button", { type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: state.lang.toUpperCase(), onclick: function () { setLanguage(state.lang === "ru" ? "en" : "ru"); } }),
      h("button", { type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: state.theme === "dark" ? "☀" : "☾", onclick: function () { setTheme(state.theme === "dark" ? "light" : "dark"); } })
    );

    var prefix = "s" + idx;
    var stageNodes = [];
    if (state.stage === "password") stageNodes = renderStagePassword();
    else if (state.stage === "network") stageNodes = renderStageNetwork();
    else if (state.stage === "cert") stageNodes = renderStageCert();
    else if (state.stage === "upstreams") stageNodes = renderStageUpstreams();
    else if (state.stage === "deploy") stageNodes = renderStageDeploy();
    else if (state.stage === "device") stageNodes = renderStageDevice();
    else stageNodes = renderStageFinish();

    var mobileHelper = h("details", { class: "qs-details qs-mhelper" },
      h("summary", { text: msg("why_cap") + " — " + msg(prefix + "_helper_t") }),
      h("div", { class: "qs-details__body" },
        h("p", { class: "qs-helper__text", text: msg(prefix + "_helper_p") })
      )
    );

    var mainCol = h("main", { class: "qs-main" },
      h("div", { class: "qs-head" },
        h("span", { class: "qs-caption", text: msg("step_of", stepPos) }),
        h("h1", { class: "qs-h1", text: msg(prefix + "_h1") }),
        h("p", { class: "qs-why", text: msg(prefix + "_why") })
      ),
      mobileHelper,
      stageNodes
    );

    var helperCol = h("aside", { class: "qs-helper", "aria-label": msg("why_cap") }, renderHelperContent());

    var shell = h("div", { class: "qs" },
      rail,
      h("div", { class: "qs-workspace" },
        mbar,
        h("div", { class: "qs-stage-grid" }, mainCol, helperCol)
      )
    );
    root.appendChild(shell);

    if (state.sheetOpen && layers) {
      layers.appendChild(h("div", { class: "qs-backdrop", onclick: function () { state.sheetOpen = false; render(); } }));
      layers.appendChild(h("div", { class: "qs-sheet", role: "dialog", "aria-label": msg("stages_title") },
        h("div", { class: "qs-sheet__head" },
          h("strong", { text: msg("stages_title") }),
          h("button", { type: "button", class: "qs-btn qs-btn--secondary qs-btn--sm", text: msg("close"), onclick: function () { state.sheetOpen = false; render(); } })
        ),
        renderStageList(true),
        renderControls()
      ));
    }
    restoreFocus(root, focusSnap);
  }

  initThemeAndLang();
  loadAll().catch(function (err) {
    var root = document.getElementById("app");
    if (root) {
      root.textContent = "";
      root.appendChild(h("main", { class: "qs-boot" }, h("p", { text: err && err.message ? err.message : "Setup load failed" })));
    }
  });
})();
