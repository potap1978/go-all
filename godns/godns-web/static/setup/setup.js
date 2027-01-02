/* goDNS pro v1.3.0 — K-3 Browser Quick-Setup SPA (CSP: script-src 'self', style-src 'self').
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
      arch_srv: "goDNS pro",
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
      s0_why: "Этот пароль защитит веб-панель goDNS pro. Одноразовая ссылка станет недействительной сразу после сохранения.",
      s0_trust_ip: "Let's Encrypt IP · соединение защищено",
      s0_trust_ip_d: "Доверенный сертификат на IP (≈ {0} ч осталось, автопродление каждые 12 ч).",
      s0_trust_dom: "HTTPS-сертификат домена · соединение защищено",
      s0_trust_dom_d: "Браузер доверяет сертификату сервера.",
      s0_trust_dom_ip: "Сертификат домена {0} уже установлен",
      s0_trust_dom_ip_d: "Мастер открыт не по имени домена; для доверенного HTTPS откройте адрес через {0}.",
      s0_trust_tunnel: "Локальный SSH-туннель · соединение защищено",
      s0_trust_tunnel_d: "Мастер открыт через зашифрованный SSH-туннель на 127.0.0.1.",
      s0_trust_self: "Самоподписанный TLS · сверьте SHA-256",
      s0_trust_self_d: "Это нормально на первом запуске без домена. Сверьте отпечаток с выводом SSH:",
      s0_trust_self_nofp: "Самоподписанный TLS · первичный запуск",
      s0_trust_self_nofp_d: "Это нормально на первом запуске без домена. После настройки домена браузер начнёт доверять сертификату автоматически.",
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
      s1_all_ip_d: "Все адреса сервера",
      s1_free_443: "Свободен :443",
      s1_busy_443: ":443 занят ({0})",
      s1_nbrs: "Найденные соседи на VPS",
      s1_nbrs_short: "Соседи:",
      s1_nbrs_none: "Конфликтующих соседей на портах DNS не найдено.",
      s1_doh_port: "Порт DNS-over-HTTPS (DoH)",
      s1_dot_on: "Включить DNS-over-TLS (DoT) для Android / роутеров",
      s1_dot_port: "Порт DoT",
      s1_all_busy_443: "Порт 443 занят ({0}). Выберите свободный IP или порт {1}.",
      s1_wild_conflict: "Внимание: {0} слушает :443 на всех адресах сервера — используйте порт {1} или переведите соседа на конкретный IP.",
      s1_wild_short: "все IP",
      s1_multiip_rec: "На основном IP порт 443 занят ({0}) — выбран свободный второй IP {1}:443.",
      s1_role_primary: "Основной IP",
      s1_role_dedic443: "2-й IP · :443 ★",
      s1_role_extra: "Дополнительный IP",
      s1_port_free: "свободен",
      s1_adv_lbl: "Порты и панель",
      s1_adv_open: "Настроить",
      s1_adv_close: "Свернуть",
      s1_std_modes: "Стандартные режимы",
      s1_std_active: "Сейчас: {0}",
      s1_v6_on: "Подключён",
      s1_v6_avail: "Доступен",
      s1_v6_all_lbl: "Все IPv6",
      s1_v6_only: "Только IPv6 (без IPv4)",
      s1_v6_only_d: "Отключить IPv4 и слушать только IPv6",
      s1_v6_only_short: "Только IPv6",
      s1_webui_same_ip: "Привязать панель к этому IP ({0})",
      s1_webui_defer_hint: "Применится на финальном шаге, чтобы текущая вкладка не оборвалась.",
      s1_webui_sum: "Панель: {0}",
      s1_apply_sug_port: "Подставить порт {0}",
      s1_v6_lbl: "IPv6",
      s1_v6_all: "Все IPv6",
      s1_v6_off: "Выключить IPv6",
      s1_v6_auto_s: "Все IPv6",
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
      s4_sni_title: "Доступ к сервисам без VPN (SNI Proxy)",
      s4_sni_toggle: "Включить SNI Proxy (Gemini, ChatGPT, Claude…)",
      s4_sni_desc: "Прямой TLS-проброс на порту 443 без подмены сертификатов — авто-доступ только для ваших DNS-клиентов.",
      s4_sni_presets_lbl: "Наборы сервисов",
      s4_sni_doms: "{0} дом.",
      s4_sni_exit_lbl: "Выходной маршрут для SNI Proxy",
      s4_sni_exit_direct: "Прямой выход (IP сервера)",
      s4_sni_exit_direct_d: "Трафик сервисов уходит напрямую с IPv4 этого сервера.",
      s4_sni_exit_warp: "Через Cloudflare WARP (1 клик, скрыть IP для ИИ)",
      s4_sni_exit_warp_d: "Локальный SOCKS5-туннель :{0} — чистый IP Cloudflare для Gemini/ChatGPT без трогания SSH.",
      s4_sni_warp_detected: "WARP :{0} активен",
      s4_sni_warp_gh_ok: "goWARP готов (GitHub)",
      s4_warp_key_lbl: "Ключ WARP+ (необязательно)",
      s4_warp_key_hint: "Оставьте пустым для бесплатного WARP или вставьте ключ 1.1.1.1 (не сохраняется в setup.json).",
      s4_sni_inelig_443: "SNI Proxy станет доступен, когда DoH работает на порту :443.",
      s4_sni_inelig_ip: "SNI Proxy требует публичный IPv4-адрес сервера.",
      s4_deploy_btn: "Применить и запустить goDNS",
      s4_deploying: "Развёртывание goDNS pro…",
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
      s5_android_badport: "Системный Private DNS на Android работает только на порту DoT 853 (сейчас :{0}). Используйте DoH в Chrome, Intra, Nebulo или AdGuard.",
      s5_android_nodot: "DoT выключен — системный Private DNS на Android недоступен. Используйте DoH в Chrome, Intra, Nebulo или AdGuard.",
      s5_dl_profile: "Скачать .mobileconfig",
      s5_copy_doh: "Скопировать DoH",
      s5_copy_dot: "Скопировать DoT",
      s5_profile_active: "Профиль: {0}",
      s5_qr_apple: "Камера iPhone установит профиль DNS",
      s5_qr_dot: "Хост Private DNS (DoT :853)",
      s5_qr_doh: "Ссылка DoH для устройства или роутера",
      s5_undo_title: "Как отключить (Undo)",
      s5_lbl_doh: "Адрес DoH",
      s5_lbl_dot: "Хост DoT",
      s5_lbl_dot_port: "Порт DoT",
      s5_lbl_ip: "IP-адрес сервера",
      s5_lbl_cmd_ps: "PowerShell / Терминал (администратор)",
      s5_lbl_cmd_ros: "Терминал RouterOS",
      s5_lbl_cmd_ssh: "SSH на роутере",
      s5_lbl_cmd_undo: "Команда отката",
      s5_apple_unsigned: "Профиль не подписан Apple — предупреждение «Не проверено» нормально, это ваш личный сервер.",
      s5_apple_no_prof: "Профиль .mobileconfig требует DoH на порту 443 (или домен с DoT :853). Используйте ссылку DoH в приложении или переведите DoH на порт 443.",
      s5_apple_s1: "Наведите камеру iPhone/iPad на QR-код или нажмите «Скачать .mobileconfig» и разрешите загрузку профиля.",
      s5_apple_s2: "На iPhone / iPad откройте раздел и выберите goDNS pro → Установить:",
      s5_apple_s3: "На Mac откройте раздел и установите загруженный профиль goDNS pro:",
      s5_apple_undo: "Удалите профиль goDNS pro в системных настройках:",
      s5_and_s1: "Откройте раздел настроек частного DNS (на Samsung: Подключения › Другие настройки › Персональный DNS-сервер):",
      s5_and_s2: "Выберите «Имя хоста поставщика частного DNS», вставьте адрес ниже и нажмите «Сохранить»:",
      s5_and_s3: "Для браузера Chrome или приложения Intra / AdGuard можно также использовать DoH:",
      s5_and_undo_dot: "Переключите Частный DNS обратно в режим «Автоматически»:",
      s5_and_doh_s1: "Откройте безопасный DNS в Chrome, выберите «С пользовательским поставщиком» и вставьте адрес DoH:",
      s5_and_doh_s2: "Чтобы защитить весь Android целиком, установите Intra, Nebulo или AdGuard и укажите ту же ссылку DoH.",
      s5_and_undo_doh: "Верните системный DNS провайдера в Chrome:",
      s5_win_note: "Windows 11 принимает свой DoH только после регистрации через netsh (udpfallback=no закрывает утечку в открытый DNS).",
      s5_win_s1: "Запустите Терминал / PowerShell от имени администратора и зарегистрируйте DoH-шаблон:",
      s5_win_s2: "Откройте параметры сети и нажмите «Изменить» напротив «Назначение DNS-сервера»:",
      s5_win_s3: "Выберите «Вручную» → включите IPv4 → введите IP ниже и режим «Только зашифрованный (DNS через HTTPS)»:",
      s5_win_undo: "Удалите запись DoH в PowerShell и верните «Автоматически (DHCP)» в параметрах сети:",
      s5_br_s1: "Chrome / Edge / Brave — откройте настройки безопасного DNS:",
      s5_br_s2: "Выберите «С пользовательским поставщиком» и вставьте ссылку DoH:",
      s5_br_s3: "Firefox — включите «Максимальная защита» → «Другой» и вставьте ту же ссылку DoH:",
      s5_br_undo: "Верните «Безопасный DNS» в режим «Использовать текущего провайдера» / «По умолчанию».",
      s5_rt_keen_443: "Часть прошивок Keenetic отправляет DoH только на порт 443 (сейчас :{0}). Если запросы не идут, используйте DoT ниже или порт 443.",
      s5_rt_keen_s1: "Убедитесь, что установлен компонент «DNS-over-HTTPS» (и «DNS-over-TLS»):",
      s5_rt_keen_s2: "Добавьте сервер DNS-over-HTTPS и вставьте вашу ссылку DoH:",
      s5_rt_keen_s3: "Опционально добавьте DoT-сервер и отметьте «Игнорировать DNS провайдера»:",
      s5_rt_keen_s3_nodot: "Отметьте «Игнорировать DNS провайдера» и сохраните настройки.",
      s5_rt_keen_undo: "Удалите сервер goDNS и снимите галочку «Игнорировать DNS провайдера»:",
      s5_rt_mikro_note: "RouterOS 7+ поддерживает DoH и на нестандартных портах (:{0}). Нужна поддержка HTTP/2 (RouterOS 7.23+ ARM64/x86/CHR) и корневой сертификат ISRG Root X1.",
      s5_rt_mikro_s1: "Импортируйте корневой сертификат Let's Encrypt в терминале RouterOS:",
      s5_rt_mikro_s2: "Включите DoH с проверкой сертификата:",
      s5_rt_mikro_s3: "Проверьте в разделе ниже, что DoH активен и запросы доходят до goDNS:",
      s5_rt_mikro_undo: "Отключите DoH и очистите кэш DNS в терминале RouterOS:",
      s5_rt_owrt_s1: "Установите пакеты https-dns-proxy по SSH:",
      s5_rt_owrt_s2: "Откройте LuCI, добавьте провайдер и вставьте ссылку DoH:",
      s5_rt_owrt_s3: "Нажмите «Save & Apply» — dnsmasq переключится на локальный DoH-прокси автоматически.",
      s5_rt_owrt_undo: "Остановите и удалите https-dns-proxy по SSH:",
      s5_rt_asus_warn: "Штатный DNS Privacy (DoT) на ASUS / Asuswrt-Merlin требует доменное имя и включённый DoT. В IP-режиме или без DoT подключите домен позже либо настройте устройства напрямую.",
      s5_rt_asus_s1: "Откройте настройки WAN и выберите «DNS-over-TLS (DoT)»:",
      s5_rt_asus_s2: "Нажмите «+» в списке DoT-серверов и заполните поля:",
      s5_rt_asus_s3: "Установите режим «Strict» («Строгий») и нажмите «Применить».",
      s5_rt_asus_undo: "Переключите DNS Privacy Protocol обратно в «None» («Нет») и сохраните:",
      s5_rt_tpl_warn: "Штатная прошивка TP-Link не принимает свой DoH/DoT-сервер — только встроенный список Google/Cloudflare/Quad9.",
      s5_rt_tpl_s1: "Настройте goDNS напрямую на телефонах, компьютерах и в браузерах (вкладки выше).",
      s5_rt_tpl_s2: "Для защиты всей домашней сети перепрошейте роутер на OpenWrt (если поддерживается модель) или поднимите локальный DoH-пересыльщик в сети и укажите его IP в DHCP TP-Link.",
      s5_rt_tpl_undo: "Оставьте в настройках TP-Link получение DNS автоматически от провайдера:",
      s5_hs_wait: "Ожидаем первый DNS-запрос… Подключите устройство или нажмите «Проверить сейчас».",
      s5_hs_ok: "Подключено! Запросы успешно проходят через goDNS pro.",
      s5_probe_btn: "Проверить сейчас",
      s5_probe_ok: "Живая DoH-проба пройдена ({0} мс, RCODE=0)",
      s5_probe_fail: "Проба не прошла: {0}",
      s5_helper_t: "Персональные профили",
      s5_helper_p: "У каждого устройства своя персональная ссылка DoH, отдельная статистика и свой режим фильтрации рекламы.",

      s6_h1: "goDNS pro готов к работе!",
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
      job_t_warp: "Cloudflare WARP",
      job_t_sni: "SNI Proxy (:443)",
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
      job_d_warp_wait: "Установка и подключение Cloudflare WARP (:{0})…",
      job_d_warp_ok: "Cloudflare WARP активен (:{0})",
      job_d_warp_warn: "WARP недоступен; SNI Proxy запущен с прямым выходом",
      job_d_sni_wait: "Активация SNI Proxy на порту 443…",
      job_d_sni_ok: "SNI Proxy активен на :443",
      job_d_sni_warn: "DNS активен; SNI Proxy можно включить позже в панели",
      job_d_issue_wait: "Выпуск сертификата Let's Encrypt…",
      job_d_ipcert_wait: "Запрос IP-сертификата Let's Encrypt…",
      job_log_lbl: "Журнал развёртывания",
      job_log_ssh_hint: "Лог на сервере: /var/log/godns/setup-deploy.log · или запустите sudo godns в SSH"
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
      arch_srv: "goDNS pro",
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
      s0_why: "This password protects the goDNS pro web panel. The one-time link is burned immediately once saved.",
      s0_trust_ip: "Let's Encrypt IP · trusted connection",
      s0_trust_ip_d: "Trusted IP certificate (≈ {0} h left, auto-renews every 12 h).",
      s0_trust_dom: "Domain HTTPS certificate · trusted",
      s0_trust_dom_d: "Browser trusts the server's domain certificate.",
      s0_trust_dom_ip: "Domain certificate for {0} is already installed",
      s0_trust_dom_ip_d: "Opened by IP address or tunnel; open via {0} for browser-trusted HTTPS.",
      s0_trust_tunnel: "Local SSH tunnel · encrypted connection",
      s0_trust_tunnel_d: "Quick Setup is open over a local SSH tunnel on 127.0.0.1.",
      s0_trust_self: "Self-signed TLS · verify SHA-256",
      s0_trust_self_d: "Expected on a bare VPS before issuing a certificate. Match this fingerprint with SSH:",
      s0_trust_self_nofp: "Self-signed TLS · initial setup",
      s0_trust_self_nofp_d: "Expected on a bare VPS before issuing a certificate. Once a domain is configured, browsers will trust the certificate automatically.",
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
      s1_all_ip_d: "All server addresses",
      s1_free_443: "Free :443",
      s1_busy_443: ":443 busy ({0})",
      s1_nbrs: "Detected VPS neighbours",
      s1_nbrs_short: "Neighbours:",
      s1_nbrs_none: "No conflicting neighbours detected on DNS ports.",
      s1_doh_port: "DNS-over-HTTPS (DoH) port",
      s1_dot_on: "Enable DNS-over-TLS (DoT) for Android / routers",
      s1_dot_port: "DoT port",
      s1_all_busy_443: "Port 443 is busy ({0}). Pick a free IP or use port {1}.",
      s1_wild_conflict: "Notice: {0} listens on :443 across all server addresses — use port {1} or bind the neighbour to a dedicated IP.",
      s1_wild_short: "all IPs",
      s1_multiip_rec: "Primary :443 is busy ({0}) — auto-selected free 2nd IP {1}:443.",
      s1_role_primary: "Primary IP",
      s1_role_dedic443: "2nd IP · :443 ★",
      s1_role_extra: "Secondary IP",
      s1_port_free: "free",
      s1_adv_lbl: "Ports & panel",
      s1_adv_open: "Customize",
      s1_adv_close: "Hide",
      s1_std_modes: "Standard modes",
      s1_std_active: "Active: {0}",
      s1_v6_on: "Paired",
      s1_v6_avail: "Available",
      s1_v6_all_lbl: "All IPv6",
      s1_v6_only: "IPv6 only (no IPv4)",
      s1_v6_only_d: "Disable IPv4 and listen only on IPv6",
      s1_v6_only_short: "IPv6 only",
      s1_webui_same_ip: "Bind panel to this IP ({0})",
      s1_webui_defer_hint: "Applies on the final step so this setup tab stays connected.",
      s1_webui_sum: "Panel: {0}",
      s1_apply_sug_port: "Use port {0}",
      s1_v6_lbl: "IPv6",
      s1_v6_all: "All IPv6",
      s1_v6_off: "Disable IPv6",
      s1_v6_auto_s: "All IPv6",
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
      s4_sni_title: "Service Access without VPN (SNI Proxy)",
      s4_sni_toggle: "Enable SNI Proxy (Gemini, ChatGPT, Claude…)",
      s4_sni_desc: "Zero-MITM TLS passthrough on port 443 — auto-authorized strictly for your DNS clients.",
      s4_sni_presets_lbl: "Service presets",
      s4_sni_doms: "{0} dom.",
      s4_sni_exit_lbl: "Outbound route for SNI Proxy",
      s4_sni_exit_direct: "Direct exit (Server IP)",
      s4_sni_exit_direct_d: "Proxied AI/service traffic exits directly from this VPS IPv4.",
      s4_sni_exit_warp: "Via Cloudflare WARP (1-click, hide IP for AI)",
      s4_sni_exit_warp_d: "Local SOCKS5 tunnel :{0} — clean Cloudflare IP for Gemini/ChatGPT without touching SSH.",
      s4_sni_warp_detected: "WARP :{0} active",
      s4_sni_warp_gh_ok: "goWARP ready (GitHub)",
      s4_warp_key_lbl: "WARP+ license key (optional)",
      s4_warp_key_hint: "Leave blank for free WARP or paste a 1.1.1.1 key (never persisted to setup.json).",
      s4_sni_inelig_443: "SNI Proxy becomes available when DoH runs on port :443.",
      s4_sni_inelig_ip: "SNI Proxy requires a public IPv4 server address.",
      s4_deploy_btn: "Apply & launch goDNS",
      s4_deploying: "Deploying goDNS pro…",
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
      s5_android_badport: "Android System Private DNS works only on DoT port 853 (currently :{0}). Use DoH in Chrome, Intra, Nebulo, or AdGuard.",
      s5_android_nodot: "DoT is disabled — Android System Private DNS is unavailable. Use DoH in Chrome, Intra, Nebulo, or AdGuard.",
      s5_dl_profile: "Download .mobileconfig",
      s5_copy_doh: "Copy DoH URL",
      s5_copy_dot: "Copy DoT host",
      s5_profile_active: "Profile: {0}",
      s5_qr_apple: "Scan with iPhone camera to install profile",
      s5_qr_dot: "Private DNS hostname (DoT :853)",
      s5_qr_doh: "DoH URL for device or router",
      s5_undo_title: "How to revert (Undo)",
      s5_lbl_doh: "DoH URL",
      s5_lbl_dot: "DoT hostname",
      s5_lbl_dot_port: "DoT port",
      s5_lbl_ip: "Server IP",
      s5_lbl_cmd_ps: "PowerShell / Terminal (Admin)",
      s5_lbl_cmd_ros: "RouterOS Terminal",
      s5_lbl_cmd_ssh: "Router SSH",
      s5_lbl_cmd_undo: "Revert command",
      s5_apple_unsigned: "The profile is self-generated — Apple's «Not Verified» label is normal for your private server.",
      s5_apple_no_prof: "Apple .mobileconfig requires DoH on port 443 (or a domain with DoT :853). Use the DoH URL in an app or switch DoH to port 443.",
      s5_apple_s1: "Point your iPhone/iPad camera at the QR code (or tap «Download .mobileconfig») and allow the profile download.",
      s5_apple_s2: "On iPhone / iPad, open the menu below and tap goDNS pro → Install:",
      s5_apple_s3: "On Mac, open the menu below and install the downloaded goDNS pro profile:",
      s5_apple_undo: "Remove the goDNS pro profile in system settings:",
      s5_and_s1: "Open Private DNS settings (on Samsung: Connections › More connection settings › Private DNS):",
      s5_and_s2: "Select «Private DNS provider hostname», paste the hostname below, and tap Save:",
      s5_and_s3: "For Chrome or Intra / AdGuard, you can also use your DoH URL:",
      s5_and_undo_dot: "Switch Private DNS back to Automatic:",
      s5_and_doh_s1: "Open Chrome Secure DNS, choose «With Custom», and paste the DoH URL:",
      s5_and_doh_s2: "For system-wide protection on Android, install Intra, Nebulo, or AdGuard and paste the same DoH URL.",
      s5_and_undo_doh: "Restore default ISP DNS in Chrome:",
      s5_win_note: "Windows 11 accepts a custom DoH server only after registering it via netsh (udpfallback=no prevents plaintext DNS leaks).",
      s5_win_s1: "Open Terminal / PowerShell as Administrator and register the DoH template:",
      s5_win_s2: "Open Network settings and click Edit next to DNS server assignment:",
      s5_win_s3: "Choose Manual → enable IPv4 → enter the IP below and set «Encrypted only (DNS over HTTPS)»:",
      s5_win_undo: "Delete the DoH rule in PowerShell and switch DNS assignment back to Automatic (DHCP):",
      s5_br_s1: "Chrome / Edge / Brave — open Secure DNS settings:",
      s5_br_s2: "Choose «With Custom» and paste the DoH URL:",
      s5_br_s3: "Firefox — pick «Max Protection» → «Custom» and paste the same DoH URL:",
      s5_br_undo: "Switch «Use secure DNS» back to «With your current service provider» / Default Protection.",
      s5_rt_keen_443: "Some KeeneticOS builds only send DoH to port 443 (currently :{0}). If queries fail, use DoT below or switch DoH to :443.",
      s5_rt_keen_s1: "Ensure the «DNS-over-HTTPS» (and «DNS-over-TLS») component is installed:",
      s5_rt_keen_s2: "Add a DNS-over-HTTPS server and paste your DoH URL:",
      s5_rt_keen_s3: "Optionally add the DoT server and check «Ignore ISP DNS»:",
      s5_rt_keen_s3_nodot: "Check «Ignore ISP DNS» and save settings.",
      s5_rt_keen_undo: "Remove the goDNS server and uncheck «Ignore ISP DNS»:",
      s5_rt_mikro_note: "RouterOS 7+ supports DoH on custom ports too (:{0}). Requires HTTP/2 support (RouterOS 7.23+ ARM64/x86/CHR) and ISRG Root X1 imported.",
      s5_rt_mikro_s1: "Import the Let's Encrypt root certificate in RouterOS Terminal:",
      s5_rt_mikro_s2: "Enable DoH with certificate verification:",
      s5_rt_mikro_s3: "Check in the menu below that Use DoH Server is active:",
      s5_rt_mikro_undo: "Disable DoH and flush the DNS cache in RouterOS Terminal:",
      s5_rt_owrt_s1: "Install https-dns-proxy packages over SSH:",
      s5_rt_owrt_s2: "Open LuCI, add a resolver entry, and paste the DoH URL:",
      s5_rt_owrt_s3: "Click Save & Apply — dnsmasq switches to the local encrypted proxy automatically.",
      s5_rt_owrt_undo: "Stop and remove https-dns-proxy over SSH:",
      s5_rt_asus_warn: "Stock ASUS / Asuswrt-Merlin DNS Privacy (DoT) requires a domain name and DoT enabled. In IP mode or with DoT off, attach a domain later or configure devices directly.",
      s5_rt_asus_s1: "Open WAN settings and choose «DNS-over-TLS (DoT)»:",
      s5_rt_asus_s2: "Click «+» in the DoT Server List and fill in the fields:",
      s5_rt_asus_s3: "Set mode to Strict and click Apply.",
      s5_rt_asus_undo: "Set DNS Privacy Protocol back to None and click Apply:",
      s5_rt_tpl_warn: "Stock TP-Link firmware does not accept custom DoH/DoT URLs — only built-in Google/Cloudflare/Quad9.",
      s5_rt_tpl_s1: "Configure goDNS directly on your phones, laptops, and browsers (tabs above).",
      s5_rt_tpl_s2: "For whole-home router protection, flash OpenWrt (if supported) or run a local DoH forwarder on your LAN and point TP-Link DHCP DNS to it.",
      s5_rt_tpl_undo: "Leave TP-Link DNS on «Get Dynamically from ISP»:",
      s5_hs_wait: "Waiting for first DNS query… Connect a device or click «Test now».",
      s5_hs_ok: "Connected! Encrypted DNS queries are flowing through goDNS pro.",
      s5_probe_btn: "Test now",
      s5_probe_ok: "Live DoH probe passed ({0} ms, RCODE=0)",
      s5_probe_fail: "Probe failed: {0}",
      s5_helper_t: "Personal profiles",
      s5_helper_p: "Each device gets its own personal DoH link, separate stats, and independent ad-filter toggle.",

      s6_h1: "goDNS pro is ready!",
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
      job_t_warp: "Cloudflare WARP",
      job_t_sni: "SNI Proxy (:443)",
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
      job_d_warp_wait: "Setting up and connecting Cloudflare WARP (:{0})…",
      job_d_warp_ok: "Cloudflare WARP active (:{0})",
      job_d_warp_warn: "WARP unavailable; SNI Proxy started with direct exit",
      job_d_sni_wait: "Activating SNI Proxy on port 443…",
      job_d_sni_ok: "SNI Proxy active on :443",
      job_d_sni_warn: "DNS active; SNI Proxy can be enabled later in panel",
      job_d_issue_wait: "Issuing Let's Encrypt certificate…",
      job_d_ipcert_wait: "Requesting Let's Encrypt IP certificate…",
      job_log_lbl: "Deploy log",
      job_log_ssh_hint: "Server log: /var/log/godns/setup-deploy.log · or run sudo godns over SSH"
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
    protection: {
      preset: "basic",
      schedule: "12h",
      qps: 200,
      sni_enabled: false,
      sni_exit_mode: "direct",
      warp_plus_key: "",
      sni_presets: ["gemini", "openai", "claude", "dev_ai"],
      sniInit: false
    },
    deviceData: null,
    deviceTab: "apple",
    routerTab: "keenetic",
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

  function setBtnBusy(btn, busy, busyText) {
    if (!btn) return;
    if (busy) {
      if (btn.dataset.qsBusy !== "1") {
        btn.dataset.qsOrigLabel = btn.textContent || "";
        btn.dataset.qsHadAria = btn.hasAttribute("aria-label") ? "1" : "0";
        btn.dataset.qsPrevAria = btn.hasAttribute("aria-label") ? (btn.getAttribute("aria-label") || "") : "";
      }
      var origLabel = btn.dataset.qsOrigLabel || "";
      var showLabel = (busyText !== undefined && busyText !== null && String(busyText) !== "") ? String(busyText) : "";
      btn.dataset.qsBusy = "1";
      btn.disabled = true;
      btn.classList.add("is-loading");
      btn.setAttribute("aria-busy", "true");
      if (!showLabel && origLabel) {
        btn.setAttribute("aria-label", origLabel);
      } else if (btn.dataset.qsHadAria === "1") {
        btn.setAttribute("aria-label", btn.dataset.qsPrevAria || "");
      } else {
        btn.removeAttribute("aria-label");
      }
      btn.textContent = "";
      if (origLabel) {
        btn.appendChild(h("span", { class: "qs-btn__ghost", "aria-hidden": "true", text: origLabel }));
      }
      var busyWrap = h("span", { class: "qs-btn__busy" },
        h("span", { class: "qs-btn__spin", "aria-hidden": "true" })
      );
      if (showLabel) {
        busyWrap.appendChild(h("span", { class: "qs-btn__busy-t", text: showLabel }));
      }
      btn.appendChild(busyWrap);
      return;
    }
    var restore = btn.dataset.qsOrigLabel;
    var hadAria = btn.dataset.qsHadAria === "1";
    var prevAria = btn.dataset.qsPrevAria || "";
    delete btn.dataset.qsBusy;
    delete btn.dataset.qsOrigLabel;
    delete btn.dataset.qsHadAria;
    delete btn.dataset.qsPrevAria;
    btn.disabled = false;
    btn.classList.remove("is-loading");
    btn.removeAttribute("aria-busy");
    if (hadAria) {
      btn.setAttribute("aria-label", prevAria);
    } else {
      btn.removeAttribute("aria-label");
    }
    if (restore !== undefined) {
      btn.textContent = restore;
    }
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

  function cleanDeployLog(raw) {
    var src = String(raw || "");
    if (!src) return "";
    // Strip ANSI CSI/OSC escape sequences and normalize CR spinner updates
    var stripped = src
      .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, "")
      .replace(/\x1b\[[0-9;?]*[ -/]*[@-~]/g, "")
      .replace(/\x1b/g, "")
      .replace(/\r\n/g, "\n");
    var lines = [];
    stripped.split("\n").forEach(function (ln) {
      var finalPart = ln.indexOf("\r") !== -1 ? ln.split("\r").pop() : ln;
      var trimmed = String(finalPart || "").trimEnd();
      if (!trimmed.trim()) return;
      if (/^\s*@STEP:/.test(trimmed)) return;
      lines.push(trimmed);
    });
    if (lines.length > 35) lines = lines.slice(lines.length - 35);
    return lines.join("\n");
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
      warp: "job_t_warp",
      sni: "job_t_sni",
      issue: "job_t_issue",
      ipcert: "job_t_ipcert",
      engine: "job_t_engine",
      apply: "job_t_apply",
      selftest: "job_t_selftest"
    };
    var warpPortNum = (state.doc && Number(state.doc.warp_port)) || 40000;
    return h("div", { class: "qs-card qs-card--soft" },
      h("div", { class: "qs-card__top" },
        h("strong", { text: headLbl }),
        h("span", { class: "qs-chip qs-chip--mono", "data-tone": job.state === "done" ? "success" : (job.state === "failed" ? "danger" : "accent"), text: elapsed + "s" })
      ),
      h("ul", { class: "qs-jobs" },
        items.map(function (it) {
          var mark = it.state === "ok" ? "✓" : (it.state === "err" ? "✕" : (it.state === "warn" ? "!" : (it.state === "wait" ? "…" : "·")));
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
          } else if (it.item === "warp" && it.state === "wait") {
            locDetail = msg("job_d_warp_wait", warpPortNum);
          } else if (it.item === "warp" && it.state === "ok") {
            locDetail = msg("job_d_warp_ok", warpPortNum);
          } else if (it.item === "warp" && (it.state === "warn" || it.state === "err")) {
            locDetail = msg("job_d_warp_warn");
          } else if (it.item === "sni" && it.state === "wait") {
            locDetail = msg("job_d_sni_wait");
          } else if (it.item === "sni" && it.state === "ok") {
            locDetail = msg("job_d_sni_ok");
          } else if (it.item === "sni" && it.state === "warn") {
            locDetail = msg("job_d_sni_warn");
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
      ),
      (function () {
        if (job.state !== "failed") return null;
        var res = job.result || {};
        var rawLog = res.log || res.output || res.error || "";
        var cleanedLog = cleanDeployLog(rawLog);
        if (!cleanedLog && job.step !== "deploy") return null;
        return h("div", { class: "qs-job-log" },
          cleanedLog ? renderCodeBox(msg("job_log_lbl"), cleanedLog) : null,
          h("div", { class: "qs-job-log-hint", text: msg("job_log_ssh_hint") })
        );
      })()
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
          h("span", { class: "qs-brand__name", text: "goDNS pro" }),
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
          if (submitBtn.dataset.qsBusy === "1") return;
          setBtnBusy(submitBtn, true);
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
            setBtnBusy(submitBtn, false);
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
    var fp = String(srv.fingerprint || "").trim();
    var hostLow = String(location.hostname || "").toLowerCase();
    var isLoopback = hostLow === "127.0.0.1" || hostLow === "localhost" || hostLow === "::1" || hostLow === "[::1]";
    var trustTone = "warning";
    var trustTitle = fp ? msg("s0_trust_self") : msg("s0_trust_self_nofp");
    var trustDesc = fp ? msg("s0_trust_self_d") : msg("s0_trust_self_nofp_d");
    if (isLoopback && location.protocol === "http:") {
      trustTone = "success";
      trustTitle = msg("s0_trust_tunnel");
      trustDesc = msg("s0_trust_tunnel_d");
      fp = "";
    } else if (srv.has_domain_cert && srv.domain && hostLow === String(srv.domain).toLowerCase()) {
      trustTone = "success";
      trustTitle = msg("s0_trust_dom");
      trustDesc = msg("s0_trust_dom_d");
      fp = "";
    } else if (srv.has_domain_cert && srv.domain && !fp) {
      trustTone = "accent";
      trustTitle = msg("s0_trust_dom_ip", srv.domain);
      trustDesc = msg("s0_trust_dom_ip_d", srv.domain);
      fp = "";
    } else if (srv.ip_cert_kind === "ip") {
      trustTone = "success";
      trustTitle = msg("s0_trust_ip");
      trustDesc = msg("s0_trust_ip_d", srv.ip_cert_hours != null ? srv.ip_cert_hours : 159);
      fp = "";
    }

    var trustBanner = h("div", { class: "qs-note", "data-tone": trustTone },
      h("span", { class: "qs-note__dot", text: trustTone === "success" ? "✓" : (trustTone === "accent" ? "i" : "!") }),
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
      if (saveBtn.dataset.qsBusy === "1") return;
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
      setBtnBusy(saveBtn, true, msg("saving"));
      try {
        await apiPost("api/setup/step/password", {
          login: state.pwdDraft.login.trim() || "admin",
          password: state.pwdDraft.password
        });
        await refreshState();
        await goStage("network");
      } catch (err) {
        showToast(err.message, "danger");
        setBtnBusy(saveBtn, false);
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
    var bkPickBtn = null;
    var fileInp = h("input", {
      type: "file",
      accept: ".tar.gz,.tgz,application/gzip",
      hidden: true,
      onchange: async function (ev) {
        var f = ev.target.files && ev.target.files[0];
        if (!f) return;
        setBtnBusy(bkPickBtn, true);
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
          setBtnBusy(bkPickBtn, false);
        } finally {
          fileInp.value = "";
        }
      }
    });
    bkPickBtn = h("button", { type: "button", class: "qs-btn qs-btn--secondary", text: msg("s0_bk_pick"), onclick: function () { fileInp.click(); } });

    var bkDetails = h("details", { class: "qs-details" },
      h("summary", { text: msg("s0_bk_summary") }),
      h("div", { class: "qs-details__body" },
        h("p", { class: "qs-field__hint", text: msg("s0_bk_desc") }),
        h("div", { class: "qs-drop" },
          fileInp,
          bkPickBtn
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
      var tip = busy ? (":" + pn + " " + (wild ? msg("s1_wild_short") + " · " : "") + prettyOwner) : null;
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
        stdModesOpen: false,
        advOpen: false,
        conflictErr: null
      };
    }
    var draft = state.netDraft;
    var v4List = ips.filter(function (item) { return item && (item.family === 4 || (!item.family && String(item.ip || "").indexOf(":") < 0)); });
    var v6Ips = ips.filter(function (item) { return item && (item.family === 6 || String(item.ip || "").indexOf(":") >= 0); });

    var pickIp = function (ipVal, recPort) {
      var prevBind = draft.bind_ip;
      draft.bind_ip = ipVal;
      draft.conflictErr = null;
      if (!draft.manualPort && recPort) draft.doh_port = String(recPort);
      if (!ipVal || ipVal === "none") {
        draft.sync_webui = false;
        draft.webui_bind_ip = "";
      } else {
        if ((!prevBind || prevBind === "none") && (!draft.bind_ip6 || draft.bind_ip6 === "all")) {
          draft.bind_ip6 = "none";
        }
        if (draft.sync_webui) draft.webui_bind_ip = ipVal;
      }
      render();
    };

    var ifaceCards = [];
    var totalConcrete = v4List.length + v6Ips.length;
    v4List.forEach(function (item, idx) {
      var p443 = (item.ports && item.ports["443"]) || {};
      var free443 = !p443.state || p443.state === "free" || p443.state === "self" || p443.state === "ours";
      var isPrimary = Boolean(item.is_primary || (idx === 0 && !v4List.some(function (x) { return x.is_primary; })));
      var isRecDedicated = Boolean(!isPrimary && free443 && (hint.recommended_dedicated_ip === item.ip || v4List.length > 1));
      var roleText = isRecDedicated ? msg("s1_role_dedic443") : (isPrimary ? msg("s1_role_primary") : msg("s1_role_extra"));
      var ipRecPort = free443 ? "443" : String(item.recommended_doh_port || recDohPort);
      var v4Span = (totalConcrete === 1 || (v6Ips.length === 0 && totalConcrete > 2 && totalConcrete % 2 === 1 && idx === v4List.length - 1));
      ifaceCards.push(
        h("button", {
          type: "button",
          class: v4Span ? "qs-choice qs-choice--span2" : "qs-choice",
          title: item.iface ? (item.ip + " · " + item.iface) : item.ip,
          "aria-checked": String(draft.bind_ip === item.ip),
          onclick: function () { pickIp(item.ip, ipRecPort); }
        },
          h("div", { class: "qs-choice__head" },
            h("div", { class: "qs-ip-head" },
              h("span", { class: "qs-ip-fam", text: "IPv4" }),
              h("span", { class: "qs-choice__t qs-choice__t--ip qs-mono", text: item.ip })
            ),
            h("span", { class: "qs-radio" })
          ),
          h("div", { class: "qs-choice__meta" },
            h("span", { class: isRecDedicated ? "qs-choice__sub qs-choice__sub--ok" : "qs-choice__sub", text: roleText }),
            item.iface ? h("span", { class: "qs-choice__iface", text: item.iface }) : null
          ),
          portPillList(item.ports)
        )
      );
    });

    v6Ips.forEach(function (item) {
      var v6Paired = draft.bind_ip6 === item.ip;
      var v6Span = (totalConcrete > 2 && totalConcrete % 2 === 1 && item === v6Ips[v6Ips.length - 1]);
      ifaceCards.push(
        h("button", {
          type: "button",
          class: (totalConcrete === 1 || v6Span) ? "qs-choice qs-choice--span2" : "qs-choice",
          title: item.iface ? (item.ip + " · " + item.iface) : item.ip,
          "aria-pressed": String(v6Paired),
          onclick: function () {
            if (draft.bind_ip === "none" && v6Paired) return;
            draft.bind_ip6 = v6Paired ? "none" : item.ip;
            draft.conflictErr = null;
            render();
          }
        },
          h("div", { class: "qs-choice__head" },
            h("div", { class: "qs-ip-head" },
              h("span", { class: "qs-ip-fam qs-ip-fam--v6", text: "IPv6" }),
              h("span", { class: "qs-choice__t qs-choice__t--ip qs-mono", text: item.ip, title: item.ip })
            ),
            h("span", { class: "qs-box", text: v6Paired ? "✓" : "" })
          ),
          h("div", { class: "qs-choice__meta" },
            h("span", { class: v6Paired ? "qs-choice__sub qs-choice__sub--ok" : "qs-choice__sub", text: v6Paired ? msg("s1_v6_on") : msg("s1_v6_avail") }),
            item.iface ? h("span", { class: "qs-choice__iface", text: item.iface }) : null
          ),
          portPillList(item.ports)
        )
      );
    });

    var hasConcreteV4 = Boolean(draft.bind_ip && draft.bind_ip !== "none");
    var stdStatusParts = [];
    if (draft.bind_ip === "") stdStatusParts.push(msg("s1_all_ip"));
    else if (draft.bind_ip === "none") stdStatusParts.push(msg("s1_v6_only_short"));
    if (v6Ips.length && (!draft.bind_ip6 || draft.bind_ip6 === "all") && draft.bind_ip !== "") {
      stdStatusParts.push(msg("s1_v6_all_lbl"));
    }
    var stdExpanded = Boolean(draft.stdModesOpen || totalConcrete === 0);

    var stdModesBlock = h("div", { class: "qs-stdmodes" },
      h("div", { class: "qs-stdmodes__bar" },
        h("button", {
          type: "button",
          class: "qs-btn qs-btn--ghost qs-btn--sm",
          "aria-expanded": String(stdExpanded),
          text: msg("s1_std_modes") + (stdExpanded ? " ▴" : " ▾"),
          onclick: function () { draft.stdModesOpen = !stdExpanded; render(); }
        }),
        stdStatusParts.length ? h("span", {
          class: "qs-chip",
          "data-tone": "accent",
          text: msg("s1_std_active", stdStatusParts.join(" · "))
        }) : null
      ),
      stdExpanded ? h("div", { class: "qs-stdmodes__panel" },
        h("div", { class: "qs-grid-2" },
          h("button", {
            type: "button",
            class: v6Ips.length ? "qs-choice" : "qs-choice qs-choice--span2",
            "aria-checked": String(draft.bind_ip === ""),
            onclick: function () { pickIp("", all443Busy ? recDohPort : "443"); }
          },
            h("div", { class: "qs-choice__head" },
              h("span", { class: "qs-choice__t", text: msg("s1_all_ip") }),
              h("span", { class: "qs-radio" })
            ),
            h("span", { class: "qs-choice__sub", text: msg("s1_all_ip_d") }),
            portPillList(allPorts4)
          ),
          v6Ips.length ? h("button", {
            type: "button",
            class: "qs-choice",
            "aria-checked": String(draft.bind_ip === "none"),
            onclick: function () {
              draft.bind_ip = "none";
              var pickV6 = null;
              if (!draft.bind_ip6 || draft.bind_ip6 === "none") {
                pickV6 = v6Ips.find(function (x) {
                  var p = x.ports && x.ports["443"];
                  return !p || !p.state || p.state === "free" || p.state === "self" || p.state === "ours";
                }) || v6Ips[0];
                draft.bind_ip6 = pickV6.ip;
              } else if (draft.bind_ip6 !== "all") {
                pickV6 = v6Ips.find(function (x) { return x.ip === draft.bind_ip6; }) || null;
              }
              if (!draft.manualPort && pickV6) {
                var p4 = pickV6.ports && pickV6.ports["443"];
                var freeV6 = !p4 || !p4.state || p4.state === "free" || p4.state === "self" || p4.state === "ours";
                draft.doh_port = freeV6 ? "443" : String(pickV6.recommended_doh_port || recDohPort);
              }
              draft.sync_webui = false;
              draft.webui_bind_ip = "";
              draft.conflictErr = null;
              render();
            }
          },
            h("div", { class: "qs-choice__head" },
              h("span", { class: "qs-choice__t", text: msg("s1_v6_only") }),
              h("span", { class: "qs-radio" })
            ),
            h("span", { class: "qs-choice__sub", text: msg("s1_v6_only_d") })
          ) : null
        ),
        v6Ips.length ? h("div", { class: "qs-stdmodes__v6" },
          h("span", { class: "qs-field__lbl", text: msg("s1_v6_lbl") }),
          h("div", { class: "qs-tabs", role: "group", "aria-label": msg("s1_v6_lbl") },
            h("button", {
              type: "button",
              class: "qs-tab",
              "aria-selected": String(!draft.bind_ip6 || draft.bind_ip6 === "all"),
              text: msg("s1_v6_all"),
              onclick: function () { draft.bind_ip6 = "all"; draft.conflictErr = null; render(); }
            }),
            h("button", {
              type: "button",
              class: "qs-tab",
              disabled: draft.bind_ip === "none",
              "aria-selected": String(draft.bind_ip6 === "none"),
              text: msg("s1_v6_off"),
              onclick: function () {
                if (draft.bind_ip === "none") return;
                draft.bind_ip6 = "none";
                draft.conflictErr = null;
                render();
              }
            })
          )
        ) : null
      ) : null
    );

    var submitNet = async function () {
      if (saveBtn.dataset.qsBusy === "1") return;
      setBtnBusy(saveBtn, true, msg("saving"));
      draft.conflictErr = null;
      try {
        await apiPost("api/setup/step/network", {
          bind_ip: draft.bind_ip,
          bind_ip6: draft.bind_ip6,
          webui_bind_ip: (hasConcreteV4 && draft.sync_webui) ? draft.bind_ip : (hasConcreteV4 ? "all" : ""),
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
          setBtnBusy(saveBtn, false);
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

    var selEntry = hasConcreteV4 ? v4List.find(function (x) { return x.ip === draft.bind_ip; }) : null;
    var selV6Entry = (draft.bind_ip === "none" && draft.bind_ip6 && draft.bind_ip6 !== "all" && draft.bind_ip6 !== "none")
      ? v6Ips.find(function (x) { return x.ip === draft.bind_ip6; })
      : null;
    var allPorts6 = (imap.all_interfaces && imap.all_interfaces.ports_v6) || {};
    var selP443 = draft.bind_ip === "none"
      ? ((selV6Entry && selV6Entry.ports) ? selV6Entry.ports["443"] : allPorts6["443"])
      : ((selEntry && selEntry.ports) ? selEntry.ports["443"] : allP443);
    var selWild443 = Boolean(selP443 && (selP443.state === "wildcard_busy" || selP443.scope === "wildcard" || selP443.bind_addr === "0.0.0.0" || selP443.bind_addr === "::"));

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
    if (hasConcreteV4 && draft.sync_webui) {
      sumParts.push(msg("s1_webui_sum", draft.bind_ip));
    }

    var advExpanded = Boolean(draft.advOpen || portWarn);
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
        hasConcreteV4 ? h("div", { class: "qs-field" },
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
        ifaceCards.length ? h("div", { class: "qs-grid-2" }, ifaceCards) : null,
        stdModesBlock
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
            setBtnBusy(btn, true, msg("saving"));
            try {
              await apiPost("api/setup/step/cert", { mode: "existing", cert_path: draft.existing });
              await refreshState();
              await goStage("upstreams");
            } catch (err) {
              showToast(err.message, "danger");
              setBtnBusy(btn, false);
            }
          }
        });
      }
    } else if (state.certModePick === "issue_domain") {
      var dnsCheckBtn = null;
      var runDnsCheck = async function () {
        if (dnsCheckBtn && dnsCheckBtn.dataset.qsBusy === "1") return;
        var dm = (draft.domain || "").trim();
        if (!dm || dm.indexOf(".") < 1) return;
        setBtnBusy(dnsCheckBtn, true);
        try {
          state.dnsResult = await apiPost("api/setup/dns-check", { domain: dm, bind_ip: boundBindIp });
          render();
        } catch (err) {
          showToast(err.message, "danger");
          setBtnBusy(dnsCheckBtn, false);
        }
      };

      var submitIssueDom = async function (btn) {
        if (isRunning || (btn && btn.dataset.qsBusy === "1")) return;
        setBtnBusy(btn, true, msg("s2_issuing"));
        try {
          var res = await apiPost("api/setup/step/cert", { mode: "issue_domain", domain: draft.domain, email: draft.email });
          state.job = res.job;
          render();
          startJobPoll(function (doneJob) {
            if (doneJob && doneJob.state === "done") goStage("upstreams");
          });
        } catch (err) {
          showToast(err.message, "danger");
          setBtnBusy(btn, false);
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

      dnsCheckBtn = h("button", { type: "button", class: "qs-btn qs-btn--secondary", text: msg("s2_dns_check"), onclick: runDnsCheck });
      detailCard = h("div", { class: "qs-card" },
        targetIpBar,
        h("div", { class: "qs-field" },
          h("span", { class: "qs-field__lbl", text: msg("s2_dom_lbl") }),
          h("div", { class: "qs-field__row" },
            domInp,
            dnsCheckBtn
          )
        ),
        dnsBanner,
        h("label", { class: "qs-field" }, h("span", { class: "qs-field__lbl", text: msg("s2_email_lbl") }), emailInp)
      );
      primaryFootBtn = h("button", {
        type: "button",
        class: "qs-btn qs-btn--primary",
        text: msg("s2_issue_dom"),
        onclick: function (ev) { submitIssueDom(ev.currentTarget); }
      });
      if (isRunning) setBtnBusy(primaryFootBtn, true, msg("s2_issuing"));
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
        text: msg("s2_ip_btn"),
        onclick: async function (ev) {
          var btn = ev.currentTarget;
          setBtnBusy(btn, true, msg("s2_issuing"));
          try {
            var res = await apiPost("api/setup/step/cert", { mode: "ip_cert", ip: targetIp, self_signed_fallback: true });
            state.job = res.job;
            render();
            startJobPoll(function (doneJob) {
              if (doneJob && doneJob.state === "done") goStage("upstreams");
            });
          } catch (err) {
            showToast(err.message, "danger");
            setBtnBusy(btn, false);
          }
        }
      });
      if (isRunning) setBtnBusy(primaryFootBtn, true, msg("s2_issuing"));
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

    var benchRunning = Boolean(activeBench && activeBench.state === "running");
    var benchBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--secondary",
      text: msg("s3_bench_btn"),
      onclick: async function () {
        setBtnBusy(benchBtn, true);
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
          setBtnBusy(benchBtn, false);
        }
      }
    });
    if (benchRunning) setBtnBusy(benchBtn, true);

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
            setBtnBusy(btn, true);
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
              setBtnBusy(btn, false);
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
        setBtnBusy(saveBtn, true, msg("saving"));
        try {
          await apiPost("api/setup/step/upstreams", { ids: state.selectedUps, policy: state.selectedPolicy });
          await refreshState();
          await goStage("deploy");
        } catch (err) {
          showToast(err.message, "danger");
          setBtnBusy(saveBtn, false);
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

  // ── Stage 4: Ad Filtering, Protection, SNI Proxy & Live Deploy ───────
  function renderStageDeploy() {
    var pr = state.protection;
    var doc = state.doc || {};
    var sniEligible = Boolean(doc.sni_eligible);
    var sniReason = String(doc.sni_ineligible_reason || "");
    var warpDetected = Boolean(doc.warp_detected);
    var warpPort = Number(doc.warp_port) || 40000;
    var ghTokenAvail = Boolean(doc.gh_token_available);
    var sniCatalog = Array.isArray(doc.sni_presets_catalog) && doc.sni_presets_catalog.length
      ? doc.sni_presets_catalog
      : [
          { id: "gemini", name: "Google Gemini", domain_count: 75 },
          { id: "openai", name: "ChatGPT & OpenAI", domain_count: 21 },
          { id: "claude", name: "Claude", domain_count: 8 },
          { id: "dev_ai", name: "Cursor & AI IDE", domain_count: 67 },
          { id: "dev_vendors", name: "JetBrains, Docker & GitHub", domain_count: 51 },
          { id: "media_work", name: "Spotify / Notion", domain_count: 55 },
          { id: "games", name: "Games", domain_count: 27 },
          { id: "streaming", name: "Streaming", domain_count: 16 }
        ];
    if (!pr.sniInit && state.doc) {
      pr.sniInit = true;
      var hasSavedProt = Boolean(doc.answers && doc.answers.protection && typeof doc.answers.protection.sni_enabled === "boolean");
      pr.sni_enabled = Boolean(sniEligible && (hasSavedProt ? doc.sni_enabled : true));
      pr.sni_exit_mode = doc.sni_exit_mode === "warp" ? "warp" : "direct";
      if (Array.isArray(doc.sni_presets) && doc.sni_presets.length) {
        pr.sni_presets = doc.sni_presets.slice();
      }
    }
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

    var warpKeyInp = h("input", {
      class: "qs-input qs-input--mono",
      type: "password",
      autocomplete: "off",
      spellcheck: "false",
      maxlength: "32",
      "data-focus-key": "s4-warp-key",
      value: pr.warp_plus_key || "",
      placeholder: "XXXX-XXXX-XXXX-XXXX",
      oninput: function (ev) { pr.warp_plus_key = ev.target.value; }
    });

    var sniExitBlock = pr.sni_enabled ? h("div", { class: "qs-sni-exit" },
      h("div", { class: "qs-sni-exit__head" },
        h("span", { class: "qs-field__lbl", text: msg("s4_sni_exit_lbl") }),
        h("div", { class: "qs-chips" },
          warpDetected ? h("span", { class: "qs-chip qs-chip--mono", "data-tone": "success", text: msg("s4_sni_warp_detected", warpPort) }) : null,
          ghTokenAvail ? h("span", { class: "qs-chip", "data-tone": "accent", text: msg("s4_sni_warp_gh_ok") }) : null
        )
      ),
      h("div", { class: "qs-grid-2", role: "radiogroup", "aria-label": msg("s4_sni_exit_lbl") },
        h("button", {
          type: "button",
          role: "radio",
          class: "qs-choice",
          "aria-checked": String(pr.sni_exit_mode !== "warp"),
          onclick: function () { pr.sni_exit_mode = "direct"; render(); }
        },
          h("div", { class: "qs-choice__head" },
            h("span", { class: "qs-choice__t", text: msg("s4_sni_exit_direct") }),
            h("span", { class: "qs-radio" })
          ),
          h("span", { class: "qs-choice__d", text: msg("s4_sni_exit_direct_d") })
        ),
        h("button", {
          type: "button",
          role: "radio",
          class: "qs-choice",
          "aria-checked": String(pr.sni_exit_mode === "warp"),
          onclick: function () { pr.sni_exit_mode = "warp"; render(); }
        },
          h("div", { class: "qs-choice__head" },
            h("span", { class: "qs-choice__t", text: msg("s4_sni_exit_warp") }),
            h("span", { class: "qs-radio" })
          ),
          h("span", { class: "qs-choice__d", text: msg("s4_sni_exit_warp_d", warpPort) })
        )
      ),
      pr.sni_exit_mode === "warp" ? h("label", { class: "qs-field" },
        h("span", { class: "qs-field__lbl", text: msg("s4_warp_key_lbl") }),
        warpKeyInp,
        h("span", { class: "qs-field__hint", text: msg("s4_warp_key_hint") })
      ) : null
    ) : null;

    var sniCard = h("div", { class: "qs-card qs-sni-card" },
      h("div", { class: "qs-card__top" },
        h("strong", { text: msg("s4_sni_title") }),
        sniEligible ? h("span", { class: "qs-chip", "data-tone": pr.sni_enabled ? "success" : "accent", text: "Zero-MITM :443" }) : null
      ),
      sniEligible
        ? [
            h("label", { class: "qs-switch" },
              h("input", {
                type: "checkbox",
                class: "qs-switch__input",
                checked: Boolean(pr.sni_enabled),
                onchange: function (ev) {
                  pr.sni_enabled = Boolean(ev.target.checked);
                  if (pr.sni_enabled && (!pr.sni_presets || !pr.sni_presets.length)) {
                    pr.sni_presets = ["gemini", "openai", "claude", "dev_ai"];
                  }
                  render();
                }
              }),
              h("span", { class: "qs-switch__track", "aria-hidden": "true" }),
              h("span", { class: "qs-switch__tx" },
                h("span", { class: "qs-switch__t", text: msg("s4_sni_toggle") }),
                h("span", { class: "qs-switch__d", text: msg("s4_sni_desc") })
              )
            ),
            pr.sni_enabled ? h("div", { class: "qs-field" },
              h("span", { class: "qs-field__lbl", text: msg("s4_sni_presets_lbl") }),
              h("div", { class: "qs-sni-presets", role: "group", "aria-label": msg("s4_sni_presets_lbl") },
                sniCatalog.map(function (sp) {
                  var isOn = pr.sni_presets.indexOf(sp.id) >= 0;
                  return h("button", {
                    type: "button",
                    class: "qs-sni-pill",
                    "aria-pressed": String(isOn),
                    onclick: function () {
                      if (isOn) {
                        pr.sni_presets = pr.sni_presets.filter(function (x) { return x !== sp.id; });
                      } else {
                        pr.sni_presets = pr.sni_presets.concat([sp.id]);
                      }
                      render();
                    }
                  },
                    h("span", { text: (isOn ? "✓ " : "") + sp.name }),
                    sp.domain_count ? h("span", { class: "qs-sni-pill__cnt", text: msg("s4_sni_doms", sp.domain_count) }) : null
                  );
                })
              )
            ) : null,
            sniExitBlock
          ]
        : h("p", {
            class: "qs-sni-note",
            text: sniReason === "no_public_ipv4" ? msg("s4_sni_inelig_ip") : msg("s4_sni_inelig_443")
          })
    );

    var deployRunning = Boolean(activeDeploy && activeDeploy.state === "running");
    var deployBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--primary",
      text: msg("s4_deploy_btn"),
      onclick: async function () {
        setBtnBusy(deployBtn, true);
        try {
          var effSniOn = Boolean(sniEligible && pr.sni_enabled);
          var effExit = (effSniOn && pr.sni_exit_mode === "warp") ? "warp" : "direct";
          var protBody = {
            preset: pr.preset,
            schedule: pr.schedule,
            qps: pr.qps,
            sni_enabled: effSniOn,
            sni_presets: (pr.sni_presets || []).slice(),
            sni_exit_mode: effExit
          };
          var cleanWarpKey = String(pr.warp_plus_key || "").trim();
          if (effExit === "warp" && cleanWarpKey) {
            protBody.warp_plus_key = cleanWarpKey;
          }
          await apiPost("api/setup/step/protection", protBody);
          pr.warp_plus_key = "";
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
          setBtnBusy(deployBtn, false);
        }
      }
    });
    if (deployRunning) setBtnBusy(deployBtn, true);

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
      sniCard,
      renderJobCard(activeDeploy),
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("upstreams"); } }),
        h("div", { class: "qs-foot__end" }, deployBtn)
      )
    ];
  }

  // ── Stage 5: Formatted K-3 Device & Router Guides + Live Handshake ───
  function escRouterOs(val) {
    return String(val || "").replace(/[\r\n]/g, "").replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\$/g, "\\$");
  }

  function escNetsh(val) {
    return String(val || "").replace(/[\r\n\t "'\\`$;|&<>^]/g, "");
  }

  function renderGuidePath(crumbs) {
    if (!crumbs || !crumbs.length) return null;
    var nodes = [];
    crumbs.forEach(function (label, idx) {
      if (idx > 0) nodes.push(h("span", { class: "qs-path__sep", "aria-hidden": "true", text: "›" }));
      nodes.push(h("span", { class: "qs-pill", text: label }));
    });
    return h("div", { class: "qs-path" }, nodes);
  }

  function renderGuideField(label, value) {
    if (!value) return null;
    return h("div", { class: "qs-gfield" },
      h("div", { class: "qs-gfield__tx" },
        h("span", { class: "qs-gfield__k", text: label }),
        h("code", { class: "qs-gfield__v", text: value })
      ),
      h("button", {
        type: "button",
        class: "qs-btn qs-btn--secondary qs-btn--sm qs-gfield__btn",
        text: msg("copy"),
        onclick: function () { copyStr(value); }
      })
    );
  }

  function renderGuideCmd(label, cmd) {
    if (!cmd) return null;
    return h("div", { class: "qs-gcmd" },
      h("div", { class: "qs-gcmd__head" },
        h("span", { class: "qs-gcmd__lbl", text: label }),
        h("button", {
          type: "button",
          class: "qs-btn qs-btn--secondary qs-btn--sm",
          text: msg("copy"),
          onclick: function () { copyStr(cmd); }
        })
      ),
      h("pre", { class: "qs-gcmd__pre", text: cmd })
    );
  }

  function renderGuideSteps(steps) {
    return h("ol", { class: "qs-gsteps" },
      steps.filter(Boolean).map(function (st, idx) {
        return h("li", { class: "qs-gstep" },
          h("span", { class: "qs-gstep__n", text: String(idx + 1) }),
          h("div", { class: "qs-gstep__b" },
            st.text ? h("p", { class: "qs-gstep__t", text: st.text }) : null,
            st.sub ? h("p", { class: "qs-gstep__d", text: st.sub }) : null,
            st.path ? renderGuidePath(st.path) : null,
            st.fields ? st.fields.map(function (f) { return f ? renderGuideField(f.label, f.value) : null; }) : null,
            st.cmd ? renderGuideCmd(st.cmd.label, st.cmd.text) : null
          )
        );
      })
    );
  }

  function renderGuideUndo(spec) {
    if (!spec) return null;
    return h("details", { class: "qs-undo" },
      h("summary", { class: "qs-undo__sum", text: msg("s5_undo_title") }),
      h("div", { class: "qs-undo__body" },
        spec.text ? h("p", { class: "qs-gstep__d", text: spec.text }) : null,
        spec.path ? renderGuidePath(spec.path) : null,
        spec.cmd ? renderGuideCmd(spec.cmd.label, spec.cmd.text) : null
      )
    );
  }

  function renderStageDevice() {
    var d = state.deviceData || {};
    var srv = (state.doc && state.doc.server) || {};
    var dohUrl = d.doh_url || srv.doh_url || "";
    var dom = String(srv.domain || "").trim();
    var certMode = String(d.cert_mode || srv.cert_mode || (dom ? "domain" : "ip"));
    var isIpMode = certMode === "ip" || !dom;
    var dohPort = String(srv.doh_port || "443");
    var dotOn = d.dot_enabled !== undefined ? Boolean(d.dot_enabled) : Boolean(srv.dot_enabled);
    var dotPort = String(srv.dot_port || "853");
    var dotHost = isIpMode ? "" : String(d.dot_host || dom || "").trim();
    var serverIpRaw = (srv.bind_ip && srv.bind_ip !== "none" && srv.bind_ip !== "all")
      ? srv.bind_ip
      : (srv.target_ip || srv.cert_host || location.hostname || "");
    var serverIp = String(serverIpRaw || "").trim().replace(/^\[|\]$/g, "");
    var activeProfileName = (d.user && d.user.name) ? String(d.user.name) : "Admin";
    var isEn = state.lang === "en";
    var hs = state.handshake || {};
    var connected = Boolean(hs.connected);

    var createDeviceBtn = null;
    var submitCreateDevice = async function () {
      if (createDeviceBtn && createDeviceBtn.dataset.qsBusy === "1") return;
      var nm = (state.devNameDraft || "").trim() || "My Phone";
      setBtnBusy(createDeviceBtn, true, msg("saving"));
      try {
        state.deviceData = await apiPost("api/setup/step/device", { action: "create", name: nm, filter_mode: "global" });
        render();
      } catch (err) {
        showToast(err.message, "danger");
        setBtnBusy(createDeviceBtn, false);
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
          onclick: async function (ev) {
            var btn = ev.currentTarget;
            setBtnBusy(btn, true);
            try {
              state.deviceData = await apiPost("api/setup/step/device", { action: "select", user_id: "_admin" });
              render();
            } catch (err) {
              showToast(err.message, "danger");
              setBtnBusy(btn, false);
            }
          }
        }),
        d.can_undo ? h("button", {
          type: "button", class: "qs-btn qs-btn--danger qs-btn--sm", text: msg("s5_usr_undo"),
          onclick: async function (ev) {
            var btn = ev.currentTarget;
            setBtnBusy(btn, true);
            try {
              state.deviceData = await apiPost("api/setup/step/device", { action: "undo" });
              render();
            } catch (err) {
              showToast(err.message, "danger");
              setBtnBusy(btn, false);
            }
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

    var routerChips = [
      { id: "keenetic", lbl: "Keenetic" },
      { id: "mikrotik", lbl: "MikroTik" },
      { id: "openwrt", lbl: "OpenWrt" },
      { id: "asus", lbl: "ASUS" },
      { id: "tplink", lbl: "TP-Link" }
    ];

    var noteNode = null;
    var subBarNode = null;
    var steps = [];
    var undoSpec = null;
    var qrSvgRaw = d.qr_doh_svg || "";
    var qrCaption = msg("s5_qr_doh");
    var qrActions = [];

    if (state.deviceTab === "apple") {
      var hasProfile = Boolean(d.ios && d.ios.download_url);
      if (hasProfile && d.ios.svg) {
        qrSvgRaw = d.ios.svg;
        qrCaption = msg("s5_qr_apple");
      }
      noteNode = hasProfile
        ? h("div", { class: "qs-note", "data-tone": "accent" },
            h("span", { class: "qs-note__dot", text: "i" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_apple_unsigned") }))
          )
        : h("div", { class: "qs-note", "data-tone": "warning" },
            h("span", { class: "qs-note__dot", text: "!" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_apple_no_prof") }))
          );
      steps = [
        {
          text: msg("s5_apple_s1"),
          fields: dohUrl ? [{ label: msg("s5_lbl_doh"), value: dohUrl }] : null
        },
        {
          text: msg("s5_apple_s2"),
          path: isEn
            ? ["Settings", "General", "VPN & Device Management", "goDNS pro", "Install"]
            : ["Настройки", "Основные", "VPN и управление устройством", "goDNS pro", "Установить"]
        },
        {
          text: msg("s5_apple_s3"),
          path: isEn
            ? ["System Settings", "General", "Device Management", "goDNS pro"]
            : ["Системные настройки", "Основные", "Управление устройством", "goDNS pro"]
        }
      ];
      undoSpec = {
        text: msg("s5_apple_undo"),
        path: isEn
          ? ["Settings", "General", "VPN & Device Management", "goDNS pro", "Remove Profile"]
          : ["Настройки", "Основные", "VPN и управление устройством", "goDNS pro", "Удалить профиль"]
      };
      if (hasProfile) {
        qrActions.push(h("a", {
          class: "qs-btn qs-btn--primary qs-btn--sm qs-btn--full",
          href: d.ios.download_url,
          text: msg("s5_dl_profile")
        }));
      }
      if (dohUrl) {
        qrActions.push(h("button", {
          type: "button",
          class: hasProfile ? "qs-btn qs-btn--secondary qs-btn--sm qs-btn--full" : "qs-btn qs-btn--primary qs-btn--sm qs-btn--full",
          text: msg("s5_copy_doh"),
          onclick: function () { copyStr(dohUrl); }
        }));
      }
    } else if (state.deviceTab === "android") {
      var and = d.android || {};
      var andOk = and.state === "ok" && Boolean(and.host);
      if (andOk) {
        if (and.svg) {
          qrSvgRaw = and.svg;
          qrCaption = msg("s5_qr_dot");
        }
        steps = [
          {
            text: msg("s5_and_s1"),
            path: isEn
              ? ["Settings", "Network & Internet", "Private DNS"]
              : ["Настройки", "Сеть и интернет", "Частный DNS"]
          },
          {
            text: msg("s5_and_s2"),
            fields: [{ label: msg("s5_lbl_dot"), value: and.host }]
          },
          dohUrl ? {
            text: msg("s5_and_s3"),
            fields: [{ label: msg("s5_lbl_doh"), value: dohUrl }]
          } : null
        ];
        undoSpec = {
          text: msg("s5_and_undo_dot"),
          path: isEn
            ? ["Settings", "Network & Internet", "Private DNS", "Automatic"]
            : ["Настройки", "Сеть и интернет", "Частный DNS", "Автоматически"]
        };
        qrActions.push(h("button", {
          type: "button",
          class: "qs-btn qs-btn--primary qs-btn--sm qs-btn--full",
          text: msg("s5_copy_dot"),
          onclick: function () { copyStr(and.host); }
        }));
        if (dohUrl) {
          qrActions.push(h("button", {
            type: "button",
            class: "qs-btn qs-btn--secondary qs-btn--sm qs-btn--full",
            text: msg("s5_copy_doh"),
            onclick: function () { copyStr(dohUrl); }
          }));
        }
      } else {
        var andWarnTxt = (and.state === "ip_mode" || isIpMode)
          ? msg("s5_android_ip")
          : (and.state === "badport" ? msg("s5_android_badport", and.port || dotPort) : msg("s5_android_nodot"));
        noteNode = h("div", { class: "qs-note", "data-tone": "warning" },
          h("span", { class: "qs-note__dot", text: "!" }),
          h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: andWarnTxt }))
        );
        steps = [
          {
            text: msg("s5_and_doh_s1"),
            path: isEn
              ? ["Chrome", "Settings", "Privacy & Security", "Use secure DNS", "With Custom"]
              : ["Chrome", "Настройки", "Конфиденциальность и безопасность", "Безопасный DNS", "С пользовательским поставщиком"],
            fields: dohUrl ? [{ label: msg("s5_lbl_doh"), value: dohUrl }] : null
          },
          { text: msg("s5_and_doh_s2") }
        ];
        undoSpec = {
          text: msg("s5_and_undo_doh"),
          path: isEn
            ? ["Chrome", "Settings", "Privacy & Security", "Use secure DNS", "Current provider"]
            : ["Chrome", "Настройки", "Конфиденциальность и безопасность", "Безопасный DNS", "Текущий провайдер"]
        };
        if (dohUrl) {
          qrActions.push(h("button", {
            type: "button",
            class: "qs-btn qs-btn--primary qs-btn--sm qs-btn--full",
            text: msg("s5_copy_doh"),
            onclick: function () { copyStr(dohUrl); }
          }));
        }
      }
    } else if (state.deviceTab === "win") {
      var safeIpWin = escNetsh(serverIp) || "<SERVER_IP>";
      var safeUrlWin = escNetsh(dohUrl) || "<DOH_URL>";
      var winAddCmd = "netsh dns add encryption server=" + safeIpWin + " dohtemplate=" + safeUrlWin + " autoupgrade=yes udpfallback=no";
      var winDelCmd = "netsh dns delete encryption server=" + safeIpWin;
      noteNode = h("div", { class: "qs-note", "data-tone": "accent" },
        h("span", { class: "qs-note__dot", text: "i" }),
        h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_win_note") }))
      );
      steps = [
        {
          text: msg("s5_win_s1"),
          cmd: { label: msg("s5_lbl_cmd_ps"), text: winAddCmd }
        },
        {
          text: msg("s5_win_s2"),
          path: isEn
            ? ["Settings", "Network & Internet", "Wi-Fi / Ethernet", "DNS server assignment", "Edit"]
            : ["Параметры", "Сеть и Интернет", "Wi-Fi / Ethernet", "Назначение DNS-сервера", "Изменить"]
        },
        {
          text: msg("s5_win_s3"),
          fields: [
            serverIp ? { label: msg("s5_lbl_ip"), value: serverIp } : null,
            dohUrl ? { label: msg("s5_lbl_doh"), value: dohUrl } : null
          ]
        }
      ];
      undoSpec = {
        text: msg("s5_win_undo"),
        cmd: { label: msg("s5_lbl_cmd_undo"), text: winDelCmd }
      };
      if (dohUrl) {
        qrActions.push(h("button", {
          type: "button",
          class: "qs-btn qs-btn--primary qs-btn--sm qs-btn--full",
          text: msg("s5_copy_doh"),
          onclick: function () { copyStr(dohUrl); }
        }));
      }
    } else if (state.deviceTab === "router") {
      var rId = state.routerTab || "keenetic";
      subBarNode = h("div", { class: "qs-rchips", role: "tablist", "aria-label": msg("s5_tab_router") },
        routerChips.map(function (rc) {
          return h("button", {
            type: "button",
            role: "tab",
            class: "qs-rchip",
            "aria-selected": String(rId === rc.id),
            text: rc.lbl,
            onclick: function () { state.routerTab = rc.id; render(); }
          });
        })
      );

      if (rId === "keenetic") {
        if (dohPort !== "443") {
          noteNode = h("div", { class: "qs-note", "data-tone": "warning" },
            h("span", { class: "qs-note__dot", text: "!" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_rt_keen_443", dohPort) }))
          );
        }
        var keenDotVal = (dotOn && dotHost) ? (dotPort === "853" ? dotHost : (dotHost + ":" + dotPort)) : "";
        steps = [
          {
            text: msg("s5_rt_keen_s1"),
            path: isEn
              ? ["Management", "System settings", "Component options", "DNS-over-HTTPS"]
              : ["Управление", "Параметры системы", "Изменить набор компонентов", "DNS-over-HTTPS"]
          },
          {
            text: msg("s5_rt_keen_s2"),
            path: isEn
              ? ["Internet safety", "DNS configuration", "Add DNS-over-HTTPS server"]
              : ["Интернет-фильтры", "Настройка DNS", "Добавить сервер DNS-over-HTTPS"],
            fields: dohUrl ? [{ label: msg("s5_lbl_doh"), value: dohUrl }] : null
          },
          keenDotVal
            ? {
                text: msg("s5_rt_keen_s3"),
                fields: [{ label: msg("s5_lbl_dot"), value: keenDotVal }]
              }
            : { text: msg("s5_rt_keen_s3_nodot") }
        ];
        undoSpec = {
          text: msg("s5_rt_keen_undo"),
          path: isEn
            ? ["Internet safety", "DNS configuration"]
            : ["Интернет-фильтры", "Настройка DNS"]
        };
      } else if (rId === "mikrotik") {
        var rosUrl = escRouterOs(dohUrl);
        var rosDom = escRouterOs(dom);
        var rosIp = escRouterOs(serverIp) || "<SERVER_IP>";
        var rosStaticType = serverIp.indexOf(":") >= 0 ? " type=AAAA" : "";
        var mikroCertCmd = '/tool fetch url="https://letsencrypt.org/certs/isrgrootx1.pem"\n/certificate import file-name=isrgrootx1.pem passphrase=""';
        var mikroSetCmd = (!isIpMode && rosDom)
          ? ('/ip dns static add name="' + rosDom + '"' + rosStaticType + ' address="' + rosIp + '"\n/ip dns set use-doh-server="' + rosUrl + '" verify-doh-cert=yes')
          : ('/ip dns set use-doh-server="' + rosUrl + '" verify-doh-cert=yes');
        var mikroUndoCmd = (!isIpMode && rosDom)
          ? ('/ip dns set use-doh-server="" verify-doh-cert=no\n/ip dns static remove [find name="' + rosDom + '"]\n/ip dns cache flush')
          : '/ip dns set use-doh-server="" verify-doh-cert=no\n/ip dns cache flush';
        noteNode = h("div", { class: "qs-note", "data-tone": "accent" },
          h("span", { class: "qs-note__dot", text: "i" }),
          h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_rt_mikro_note", dohPort) }))
        );
        steps = [
          {
            text: msg("s5_rt_mikro_s1"),
            cmd: { label: msg("s5_lbl_cmd_ros"), text: mikroCertCmd }
          },
          {
            text: msg("s5_rt_mikro_s2"),
            cmd: { label: msg("s5_lbl_cmd_ros"), text: mikroSetCmd }
          },
          {
            text: msg("s5_rt_mikro_s3"),
            path: ["IP", "DNS", "Use DoH Server"]
          }
        ];
        undoSpec = {
          text: msg("s5_rt_mikro_undo"),
          cmd: { label: msg("s5_lbl_cmd_undo"), text: mikroUndoCmd }
        };
      } else if (rId === "openwrt") {
        var owrtInst = "opkg update && opkg install https-dns-proxy luci-app-https-dns-proxy";
        var owrtUndo = "/etc/init.d/https-dns-proxy stop && /etc/init.d/https-dns-proxy disable\nopkg remove luci-app-https-dns-proxy https-dns-proxy";
        steps = [
          {
            text: msg("s5_rt_owrt_s1"),
            cmd: { label: msg("s5_lbl_cmd_ssh"), text: owrtInst }
          },
          {
            text: msg("s5_rt_owrt_s2"),
            path: isEn ? ["LuCI", "Services", "HTTPS DNS Proxy"] : ["LuCI", "Службы", "HTTPS DNS Proxy"],
            fields: dohUrl ? [{ label: msg("s5_lbl_doh"), value: dohUrl }] : null
          },
          { text: msg("s5_rt_owrt_s3") }
        ];
        undoSpec = {
          text: msg("s5_rt_owrt_undo"),
          cmd: { label: msg("s5_lbl_cmd_undo"), text: owrtUndo }
        };
      } else if (rId === "asus") {
        var asusReady = Boolean(!isIpMode && dotOn && dotHost);
        if (!asusReady) {
          noteNode = h("div", { class: "qs-note", "data-tone": "warning" },
            h("span", { class: "qs-note__dot", text: "!" }),
            h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_rt_asus_warn") }))
          );
        }
        steps = [
          {
            text: msg("s5_rt_asus_s1"),
            path: isEn
              ? ["WAN", "Internet Connection", "DNS Privacy Protocol", "DNS-over-TLS (DoT)"]
              : ["WAN", "Интернет-подключение", "DNS Privacy Protocol", "DNS-over-TLS (DoT)"]
          },
          {
            text: msg("s5_rt_asus_s2"),
            fields: [
              serverIp ? { label: msg("s5_lbl_ip"), value: serverIp } : null,
              dotHost ? { label: msg("s5_lbl_dot"), value: dotHost } : null,
              { label: msg("s5_lbl_dot_port"), value: dotPort }
            ]
          },
          { text: msg("s5_rt_asus_s3") }
        ];
        undoSpec = {
          text: msg("s5_rt_asus_undo"),
          path: isEn
            ? ["WAN", "Internet Connection", "DNS Privacy Protocol", "None"]
            : ["WAN", "Интернет-подключение", "DNS Privacy Protocol", "Нет"]
        };
      } else {
        noteNode = h("div", { class: "qs-note", "data-tone": "warning" },
          h("span", { class: "qs-note__dot", text: "!" }),
          h("div", { class: "qs-note__body" }, h("span", { class: "qs-note__t", text: msg("s5_rt_tpl_warn") }))
        );
        steps = [
          { text: msg("s5_rt_tpl_s1") },
          {
            text: msg("s5_rt_tpl_s2"),
            fields: dohUrl ? [{ label: msg("s5_lbl_doh"), value: dohUrl }] : null
          }
        ];
        undoSpec = {
          text: msg("s5_rt_tpl_undo"),
          path: isEn
            ? ["Network", "Internet", "DNS", "Get Dynamically from ISP"]
            : ["Сеть", "Интернет", "DNS", "Получать автоматически"]
        };
      }

      if (dohUrl) {
        qrActions.push(h("button", {
          type: "button",
          class: "qs-btn qs-btn--primary qs-btn--sm qs-btn--full",
          text: msg("s5_copy_doh"),
          onclick: function () { copyStr(dohUrl); }
        }));
      }
      if (dotOn && dotHost && !isIpMode) {
        qrActions.push(h("button", {
          type: "button",
          class: "qs-btn qs-btn--secondary qs-btn--sm qs-btn--full",
          text: msg("s5_copy_dot"),
          onclick: function () { copyStr(dotHost); }
        }));
      }
    } else {
      steps = [
        {
          text: msg("s5_br_s1"),
          path: isEn
            ? ["Settings", "Privacy and security", "Security", "Use secure DNS"]
            : ["Настройки", "Конфиденциальность и безопасность", "Безопасность", "Безопасный DNS"]
        },
        {
          text: msg("s5_br_s2"),
          fields: dohUrl ? [{ label: msg("s5_lbl_doh"), value: dohUrl }] : null
        },
        {
          text: msg("s5_br_s3"),
          path: isEn
            ? ["Firefox", "Settings", "Privacy & Security", "DNS over HTTPS", "Max Protection", "Custom"]
            : ["Firefox", "Настройки", "Приватность и защита", "DNS через HTTPS", "Максимальная защита", "Другой"]
        }
      ];
      undoSpec = { text: msg("s5_br_undo") };
      if (dohUrl) {
        qrActions.push(h("button", {
          type: "button",
          class: "qs-btn qs-btn--primary qs-btn--sm qs-btn--full",
          text: msg("s5_copy_doh"),
          onclick: function () { copyStr(dohUrl); }
        }));
      }
    }

    var qrNode = safeSvgNode(qrSvgRaw);
    var tabBody = h("div", { class: "qs-s5-grid" },
      h("div", { class: "qs-s5-main" },
        subBarNode,
        noteNode,
        renderGuideSteps(steps),
        renderGuideUndo(undoSpec)
      ),
      h("aside", { class: "qs-s5-qr" },
        h("div", { class: "qs-qr-paper qs-qr-paper--s5" }, qrNode),
        h("p", { class: "qs-s5-qr__cap", text: qrCaption }),
        qrActions.length ? h("div", { class: "qs-s5-qr__acts" }, qrActions) : null
      )
    );

    var probeBtn = h("button", {
      type: "button",
      class: "qs-btn qs-btn--secondary qs-btn--sm",
      text: msg("s5_probe_btn"),
      onclick: async function () {
        setBtnBusy(probeBtn, true);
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
          setBtnBusy(probeBtn, false);
        }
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
        h("div", { class: "qs-s5-head" },
          h("div", { class: "qs-tabs", role: "tablist" },
            devTabs.map(function (tb) {
              return h("button", {
                type: "button", role: "tab", class: "qs-tab",
                "aria-selected": String(state.deviceTab === tb.id), text: tb.lbl,
                onclick: function () { state.deviceTab = tb.id; render(); }
              });
            })
          ),
          h("span", { class: "qs-chip", "data-tone": "accent", text: msg("s5_profile_active", activeProfileName) })
        ),
        tabBody
      ),
      hsCard,
      h("div", { class: "qs-foot" },
        h("button", { type: "button", class: "qs-btn qs-btn--ghost", text: msg("back"), onclick: function () { goStage("deploy"); } }),
        h("div", { class: "qs-foot__end" },
          h("button", {
            type: "button",
            class: "qs-btn qs-btn--primary",
            text: msg("next"),
            onclick: async function (ev) {
              var btn = ev.currentTarget;
              setBtnBusy(btn, true);
              try {
                await goStage("finish");
              } catch (err) {
                showToast(err.message, "danger");
                setBtnBusy(btn, false);
              }
            }
          })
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
              var btn = ev.currentTarget;
              setBtnBusy(btn, true);
              try {
                var mv = await apiPost("api/setup/move-token", { host: dom });
                if (mv.url) location.href = mv.url;
                else setBtnBusy(btn, false);
              } catch (err) {
                showToast(err.message, "danger");
                setBtnBusy(btn, false);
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
        setBtnBusy(finishBtn, true);
        try {
          var fin = await apiPost("api/setup/step/finish", {});
          if (fin.panel_url) location.replace(fin.panel_url);
          else setBtnBusy(finishBtn, false);
        } catch (err) {
          showToast(err.message, "danger");
          setBtnBusy(finishBtn, false);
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
          h("span", { class: "qs-brand__name", text: "goDNS pro" }),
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
