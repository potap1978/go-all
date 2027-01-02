/* generated from app.jsx by tools/build-webapp.js — DO NOT EDIT (edit the .jsx) */
// goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
// Licensed under the goVLESS Source-Available License (see the LICENSE file).
// Redistribution, mirroring, or republishing in any form — whole or partial,
// modified or not — is prohibited without prior written permission.

// goVLESS Mini App — production React build (v1.4.0: + cover-site template picker).
// Single-file app that mounts every screen from phase-a/webapp/dist/design/
// in a routed shell. React+Babel from cdnjs. Hash-based routing.
//
// Three screens have FULL production wiring (real RPC + actions):
//   #/                       Home (custom React, design-spec layout)
//   #/clients                ClientsList (custom React, real RPC)
//   #/clients/<uuid>         ClientCard (custom React, real RPC + actions)
//
// The other ~30 screens from the canvas are mounted as visual-only
// previews (Wizard, Inbounds, Admins, Backup, System detail, Settings,
// Partners, Intro, Disclaimer, Theme picker). They read from the same
// real client.list / system.status feed, but their internal buttons are
// not yet wired — Batch 3 work.

const {
  useState,
  useEffect,
  useRef
} = React;

/* ─────────── Bundled theme tokens (L5 Pastel Mint / D2 Midnight Slate) ─────────── */
const DEFAULT_TOKENS = {
  L5: {
    id: "L5",
    isDark: false,
    bg: "#dfeee3",
    bgSoft: "#eaf2ed",
    card: "#ffffff",
    card2: "#f7f6f2",
    border: "#e6efea",
    hair: "#eaf2ed",
    ink: "#1c2820",
    ink2: "#3b524a",
    ink3: "#5b7568",
    accent: "#337a50",
    accent2: "#2c6045",
    accentSoft: "#e1efe4",
    warn: "#9c5705",
    warnSoft: "rgba(255,180,0,0.16)",
    danger: "#b3322f",
    dangerSoft: "rgba(232,90,90,0.12)",
    switchOff: "#cfd9d3",
    shadow: "0 6px 24px rgba(33,72,52,0.05)",
    chromeBg: "#fbf9f2",
    font: '"IBM Plex Sans", "Inter", system-ui, sans-serif',
    mono: '"IBM Plex Mono", monospace',
    focusRing: "rgba(51,122,80,0.35)",
    avatarRadius: "50%",
    primaryInk: "#ffffff"
  },
  D2: {
    id: "D2",
    isDark: true,
    bg: "#13161f",
    bgSoft: "#191c27",
    card: "#1b2030",
    card2: "#1f243a",
    border: "#232838",
    hair: "#22273a",
    ink: "#e8e7e2",
    ink2: "#b9bccb",
    ink3: "#8e94a8",
    accent: "#6ee0a6",
    accent2: "#86e3b0",
    accentSoft: "rgba(110,224,166,0.10)",
    warn: "#e6b066",
    warnSoft: "rgba(230,176,102,0.10)",
    danger: "#e87a7a",
    dangerSoft: "rgba(232,122,122,0.10)",
    switchOff: "#2a3046",
    shadow: "none",
    chromeBg: "#191c27",
    font: '"Manrope", "IBM Plex Sans", sans-serif',
    mono: '"IBM Plex Mono", monospace',
    focusRing: "rgba(110,224,166,0.35)",
    avatarRadius: "12px",
    primaryInk: "#0c1322"
  }
};
if (typeof window !== "undefined") {
  window.TOKENS = window.TOKENS || DEFAULT_TOKENS;
  window.getTokens = window.getTokens || (t => window.TOKENS[t] || window.TOKENS.D2);
}

/* ─────────── Real-data feed: mutate window.CONTENT before mount ─────────── */
window.CONTENT = window.CONTENT || {
  appName: "goVLESS",
  status: "Под защитой",
  statusEn: "Protected",
  mode: "lite",
  modeFull: "Reality · Cloudflare tunnel",
  server: "—",
  uptime: "—",
  clientsActive: 0,
  clientsTotal: 0,
  trafficMonth: "0 GB",
  trafficCap: "1 TB",
  trafficPct: 0,
  clients: []
};
const TG = window.Telegram && window.Telegram.WebApp;
if (TG) {
  TG.ready();
  TG.expand();
  if (typeof TG.enableClosingConfirmation === "function") TG.enableClosingConfirmation();
}
// Best-effort light haptic on primary actions; no-op when TG/Haptics absent.
function haptic() {
  try {
    if (TG && TG.HapticFeedback && TG.HapticFeedback.impactOccurred) TG.HapticFeedback.impactOccurred('light');
  } catch (e) {}
}
const INIT_DATA = TG && TG.initData || "";
const USER_ID = TG && TG.initDataUnsafe && TG.initDataUnsafe.user && TG.initDataUnsafe.user.id || 0;
function detectLang(raw) {
  const base = String(raw || "").trim().toLowerCase().split(/[-_]/)[0];
  if (!base) return "ru";
  return base === "ru" || base === "uk" || base === "be" || base === "kk" ? "ru" : "en";
}
let TG_LANG = (() => {
  try {
    const ls = localStorage.getItem("gov_lang");
    if (ls === "ru" || ls === "en") return ls;
  } catch (e) {}
  const raw = TG && TG.initDataUnsafe && TG.initDataUnsafe.user && TG.initDataUnsafe.user.language_code || typeof navigator !== "undefined" && navigator.language || "";
  return detectLang(raw);
})();
let _retryBackoff = {
  count: 0,
  ts: 0
};
const LONG_RPC_METHODS = new Set(["backup.create", "backup.restore", "repair.run", "panel.creds_rotate", "cert.force_renew"]);
const RESTARTING_RPC_METHODS = new Set(["tls.set", "panel.access_set", "panel.creds_rotate", "cert.force_renew", "repair.run", "backup.restore", "inbound.toggle", "system.restart"]);
const READ_ONLY_RPC_METHODS = new Set(["system.status", "client.list", "client.qr", "client.sub_url", "inbound.list", "panel.access_get", "audit.tail", "admin.list", "tunnel.url_get", "backup.list", "notifications.get", "site.template_status", "site.template_categories", "site.template_list", "site.template_get", "site.template_random", "site.template_job", "tls.get"]);
let lastRestartRpcAt = 0;
let rpcSeq = 0;
function sleepMs(ms) {
  return new Promise(r => setTimeout(r, ms));
}
function isAuthError(e) {
  return !!(e && (e.code === 401 || e.code === 403));
}
function isTransientError(e) {
  if (!e) return false;
  if (e.code === 429 || e.code === 502 || e.code === 503 || e.code === 504) return true;
  if (e.isNetworkError || e.code == null) return true;
  return false;
}
async function rpcOnce(method, params) {
  rpcSeq += 1;
  const body = {
    jsonrpc: "2.0",
    id: rpcSeq,
    method,
    params: params || {},
    caller: "webapp",
    initData: INIT_DATA
  };
  const timeoutMs = LONG_RPC_METHODS.has(method) ? 190000 : 25000;
  const ctrl = new AbortController();
  const timer = setTimeout(() => {
    try {
      ctrl.abort();
    } catch (e) {}
  }, timeoutMs);
  try {
    const resp = await fetch("/api/rpc", {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify(body),
      signal: ctrl.signal
    });
    const j = await resp.json().catch(() => ({}));
    if (j.error) {
      const friendly = j.error.code === 503 ? STR[TG_LANG] && STR[TG_LANG].server_down || j.error.message : j.error.message || "RPC " + j.error.code;
      const e = new Error(friendly);
      e.code = j.error.code;
      e.detail = j.error.data;
      throw e;
    }
    if (!resp.ok) {
      const code = resp.status >= 500 ? 503 : resp.status;
      const friendly = code === 503 ? STR[TG_LANG] && STR[TG_LANG].server_down || "HTTP " + resp.status : "HTTP " + resp.status;
      const e = new Error(friendly);
      e.code = code;
      throw e;
    }
    _retryBackoff.count = 0;
    return j.result;
  } catch (e) {
    if (e && (e.name === "AbortError" || e.code === 20)) {
      const te = new Error(STR[TG_LANG] && STR[TG_LANG].server_down || "Server is not responding");
      te.code = 504;
      throw te;
    }
    if (e && e.code == null) e.isNetworkError = true;
    throw e;
  } finally {
    clearTimeout(timer);
  }
}
async function rpc(method, params, opts) {
  const canRetry = READ_ONLY_RPC_METHODS.has(method) && (opts && opts.retryOnTransient || Date.now() - lastRestartRpcAt < 10000);
  const maxAttempts = canRetry ? 4 : 1;
  let lastErr = null;
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      const res = await rpcOnce(method, params);
      if (RESTARTING_RPC_METHODS.has(method) || res && typeof res === "object" && res.restarting) {
        lastRestartRpcAt = Date.now();
      }
      return res;
    } catch (e) {
      lastErr = e;
      if (attempt + 1 < maxAttempts && !isAuthError(e) && isTransientError(e)) {
        await sleepMs(1200);
        continue;
      }
      throw e;
    }
  }
  throw lastErr;
}
function pickConfirmDesc(detail, fallback, lang) {
  const curLang = lang || TG_LANG;
  const d = detail && typeof detail === "object" ? detail : null;
  if (d) {
    const localized = curLang === "ru" ? d.description_ru : d.description_en;
    if (typeof localized === "string" && localized.trim()) return localized.trim();
    const raw = typeof d.description === "string" ? d.description.trim() : "";
    if (raw && !d.description_is_default && !/requires typed confirmation$/i.test(raw)) {
      if (raw.indexOf(" / ") !== -1) {
        const parts = raw.split(" / ").map(s => s.trim()).filter(Boolean);
        if (parts.length >= 2) {
          return curLang === "ru" ? parts[0] : parts.slice(1).join(" / ");
        }
      }
      if (curLang === "en" && /[А-Яа-яЁё]/.test(raw) && fallback) {
        return fallback;
      }
      return raw;
    }
  }
  return fallback || "";
}
function openExternalUrl(u) {
  if (typeof u !== "string" || !/^https?:\/\//i.test(u)) return;
  try {
    if (TG && TG.openLink) {
      TG.openLink(u);
      return;
    }
  } catch (e) {}
  window.open(u, "_blank", "noopener,noreferrer");
}
const T_GET = theme => window.TOKENS && window.TOKENS[theme] || DEFAULT_TOKENS[theme] || DEFAULT_TOKENS.D2;
const STR = {
  ru: {
    site_changed_sub: "Шаблон сайта-маскировки заменён",
    creds_changed_sub: "Выданы новые логин и пароль панели",
    pw_unavailable: "Пароля нет на сервере — в базе панели хранится только его хеш. Посмотрите пароль в SSH: cat /root/.govless_credentials, или нажмите «Ротировать креды» ниже, чтобы задать новый.",
    site_template: "Сайт-маскировка",
    site_pro_only: "Сайт-маскировка есть только в Pro (свой домен + TLS). Переключение режима — в SSH: govless → 1 → 4.",
    site_current: "Текущий шаблон",
    site_stub: "стандартная заглушка",
    site_custom: "свой из Git",
    site_unknown: "неизвестен (положен вручную)",
    site_none: "сайта нет",
    site_catalog_fmt: "{n} проверенных шаблонов · {c} категорий",
    site_open: "Открыть сайт",
    site_random: "🎲 Случайный",
    site_random_label: "случайный шаблон",
    site_stub_btn: "⏭ Заглушка",
    site_backups: "↩ Бэкапы",
    site_search_ph: "Поиск по названию…",
    site_search: "Найти",
    site_categories: "Категории",
    site_results_fmt: "Найдено: {n}",
    site_prev: "« Назад",
    site_next: "Дальше »",
    site_apply: "Применить",
    site_apply_q: "Установить «{n}»? Текущий сайт будет сохранён в бэкап.",
    site_started: "Запущено — скачиваю и проверяю шаблон",
    site_applying_fmt: "Применяю: {n} · {s}с",
    site_done: "Шаблон установлен",
    site_failed: "Не удалось: ",
    site_prev_saved: "прежний сайт сохранён",
    site_preview: "Превью",
    site_repo: "Репозиторий",
    site_license: "Лицензия",
    site_custom_title: "Свой шаблон из Git",
    site_custom_hint: "Публичный https-репозиторий со статическим сайтом (index.html в корне, dist/, public/ или build/), до 100 МБ.",
    site_restore: "Вернуть",
    site_restore_q: "Вернуть сайт из {n}?",
    site_no_backups: "Бэкапов пока нет — они создаются при каждой смене шаблона",
    site_empty_list: "Ничего не найдено",
    site_hint: "Шаблон меняется и в боте (/site), и в SSH-меню (govless → 1 → 5).",
    site_pick_hint: "Выберите категорию, найдите по названию или возьмите случайный.",
    site_http_fmt: "Проверка HTTP: {c}",
    qr: "QR",
    vless: "VLESS-ссылка",
    subscr: "Subscription URL",
    uuid_label: "UUID",
    online: "Online",
    appName: "goVLESS",
    rpc_unavailable: "RPC недоступен",
    copy: "Копировать",
    rotate: "Ротировать",
    actions: "Действия",
    search: "Поиск",
    add: "+ Добавить",
    copied: "Скопировано",
    cancelled: "Отменено",
    rotated: "Новый URL",
    deleted: "Удалено",
    err: "Ошибка: ",
    cancel: "Отмена",
    ok: "Подтвердить",
    btn_disable: "Отключить",
    btn_enable: "Включить",
    btn_limit: "Лимит трафика",
    btn_expiry: "Срок",
    btn_reset: "Сброс трафика",
    btn_rename: "Переименовать",
    btn_delete: "Удалить",
    confirm_title: "Подтвердите действие",
    confirm_type: "Введите точную строку:",
    loading: "Загрузка…",
    not_found: "Клиент не найден",
    rpc_unavail_hint: "Открой из Telegram-бота",
    empty: "Никого пока нет.",
    traffic: "Трафик",
    expires: "Истекает",
    never: "никогда",
    status: "Статус",
    shield_on: "Защита активна",
    theme_label: "Тема",
    state_on: "включён",
    state_off: "выключен",
    clients_online: "клиентов онлайн",
    clients: "Клиенты",
    menu: "Меню",
    system: "Система",
    panel_access: "Доступ к панели",
    repair: "Восстановление",
    backups: "Резервные копии",
    notifications: "Уведомления",
    admins: "Админы",
    settings: "Настройки",
    about: "О приложении",
    disclaimer: "Дисклеймер",
    empty_hint: "Добавь первого клиента — он получит свой VLESS-ключ и подписку.",
    no_results: "Ничего не найдено.",
    disabled: "Отключено",
    enabled: "Включено",
    confirm_q: "Подтвердить?",
    done: "Готово",
    reset_done: "Сброшено",
    is_on: "Включён",
    is_off: "Отключён",
    copy_key: "Копировать ключ",
    copy_sub: "Копировать подписку",
    applied: "Сохранено",
    theme_and_lang: "Тема и язык",
    lang_ru: "Русский",
    apply_hint: "Применится после нажатия «Применить».",
    theme_system: "Системная",
    theme_sys_hint: "следует за Telegram",
    theme_light: "Светлая",
    theme_dark: "Тёмная",
    btn_apply: "Применить",
    services: "Сервисы",
    mode: "Режим",
    transport: "Транспорт",
    version: "Версия",
    tunnel: "Туннель",
    not_active: "Не активен",
    restart_2s: "Перезапуск через 2 сек",
    restart_q: "Перезапустить?",
    recent_actions: "Последние действия",
    audit_empty: "Пока тихо.",
    bad_tg_id: "Неверный TG ID",
    invited: "Приглашён",
    current_admins: "Текущие админы",
    nobody: "Никого",
    invite: "Пригласить",
    inviting: "Приглашаю…",
    port: "Порт",
    protocol: "Протокол",
    more: "Подробнее",
    restored: "Восстановлено",
    backup_done_q: "Бэкап восстановлен. Перезагрузить Mini App?",
    creating_backup: "Создаю бэкап…",
    no_backups: "Резервных копий ещё нет.",
    restore_done: "Восстановление выполнено",
    what_will_happen: "Что будет сделано",
    repair_ip: "Заново определить публичный IP сервера",
    restoring: "Восстановление…",
    btn_run: "Запустить",
    result: "Результат",
    success: "Успешно",
    with_warnings: "С предупреждениями",
    build: "Сборка",
    license: "Лицензия",
    src_github: "Исходники на GitHub",
    read_disc: "Прочитать дисклеймер",
    accepted: "Принято",
    tos: "Условия использования",
    read_first: "Прочитайте перед использованием",
    legal_warn: "Правовое предупреждение",
    already_acc: "Уже принято",
    btn_decline: "Не согласен",
    btn_accept: "Согласен · продолжить",
    name_rules32: "Имя: латиница/цифры/-_.@+, до 32",
    client_created: "Клиент создан",
    new_client: "Новый клиент",
    name: "Имя",
    name_ph: "например, iphone-anna",
    limit_gb: "Лимит трафика (ГБ, 0 = ∞)",
    expiry_opt: "Срок действия (опц.)",
    creating: "Создаю…",
    btn_create: "Создать",
    client_name: "имя клиента",
    limit_gb2: "Лимит трафика (ГБ, 0 или пусто = ∞)",
    expiry_empty: "Срок действия (пусто = ∞)",
    name_rules: "Имя: латиница/цифры/-_.@+",
    confirm_big: "Подтвердите крупное изменение",
    expiry: "Срок действия",
    saving: "Сохраняю…",
    btn_save: "Сохранить",
    params: "Параметры",
    hide: "скрыть",
    show: "показать",
    mask_domain: "Маскирующий домен",
    server_down: "Сервер не отвечает",
    retry_now: "Повторить сейчас",
    what_to_chat: "Что приходит в чат",
    client_added: "Добавлен клиент",
    new_key_made: "новый VLESS-ключ создан",
    limit_hit: "Достигнут лимит трафика",
    quota_used: "клиент израсходовал свою квоту",
    mode_switched: "Переключён режим",
    mode_switch: "Переключён режим",
    daemon_restart: "Перезапуск демона",
    daemons: "Перезапуск демона",
    restart_all: "⟲ Перезапустить всё",
    panel_ssh_only_btn: "🔒 Только по SSH",
    panel_public_btn: "🌐 Открыть публично",
    creds_updated: "Креды обновлены",
    rotate_creds_q: "Ротировать креды панели?",
    rotate_wip: "Ротация кредов: в разработке",
    login: "Логин",
    password: "Пароль",
    public: "Публичный",
    rotating: "Ротация…",
    keys_tile: "Ключи",
    lang_section: "Язык интерфейса",
    clients_count: "клиентов",
    vpn_off: "VPN выключен",
    files_count: "файлов",
    all_n: "Все",
    vpn_word: "VPN",
    cf_tunnel: "Cloudflare tunnel",
    nginx_le: "nginx + LE cert",
    qr_sub: "QR подписки",
    qr_vless: "QR VLESS",
    qr_unavail: "QR недоступен",
    restore_btn: "Восстановить",
    rotate_creds_btn: "Ротировать креды",
    inbound_not_found: "Inbound не найден",
    time_locale: "ru-RU",
    repair_warn: "Восстановление завершено с предупреждениями",
    screen_in_dev: "Экран «{name}» в разработке",
    design_note2: "Дизайн готов в /design/, RPC-wiring запланирован в Batch 3.",
    retry_in: "Повторная попытка через",
    tg_id_hint: "Чтобы получить TG ID, попроси пользователя написать /start боту — он увидит свой id в первом ответе.",
    decline_close: "Если вы не согласны с этими условиями или намерены использовать материалы в целях, противоречащих законодательству, — закройте приложение.",
    disc_h1: "01 · Назначение материалов",
    disc_h2: "02 · Законность и ответственность",
    disc_h3: "03 · Категорически запрещено",
    disc_h4: "04 · Что важно понимать",
    disc_p1: "Скрипт и ключи предоставляются исключительно в образовательных целях и для законной защиты приватности и безопасности вашего собственного трафика.",
    disc_p2: "Вы используете инструмент на свой страх и риск и несёте полную ответственность за соблюдение законодательства вашей страны.",
    disc_dont_1: "для обхода блокировок доступа к экстремистским и иным запрещённым ресурсам;",
    disc_dont_2: "для анонимного доступа к деструктивному, пиратскому или вредоносному контенту;",
    disc_dont_3: "для любой противоправной деятельности и распространения запрещённой информации.",
    disc_p3: "Программа поставляется «как есть», без каких-либо гарантий. Авторы не контролируют и не несут ответственности за способ её использования.",
    theme_sys_lc: "системную",
    theme_light_lc: "светлую",
    theme_dark_lc: "тёмную",
    theme_prefix: "Тема: ",
    repair_sub: "Восстановить сервер подписок",
    repair_links: "Перегенерировать ссылки и QR клиентов",
    no_inbounds: "Inbound'ов нет.",
    btn_create_backup: "+ Создать бэкап",
    panel_url: "URL панели",
    backup_empty_sub: "Нажми «Создать бэкап» — текущая x-ui.db, state.db и config.json соберутся в .tgz архив на сервере.",
    tunnel_changed: "Туннель изменился",
    cf_new_addr: "Новый адрес Cloudflare",
    lite_pro_done: "Переключение Lite/Pro завершено",
    daemons_restarted: "Демоны перезапущены",
    search_no_match: "По запросу «{q}» нет совпадений",
    confirm_rotate_sub_fmt: "Ротировать subscription URL для «{n}»?",
    confirm_reset_fmt: "Сбросить трафик для «{n}»?",
    confirm_delete_fmt: "Удалить «{n}»? Необратимо.",
    confirm_restore_fmt: "Восстановить из «{n}»?",
    created_fmt: "Создан: {n} ({s})",
    expiry_until: "до",
    count_active: "активных",
    disable_inbound_fmt: "Отключить inbound {id}? Активные сессии разорвутся.",
    tls_title: "Режим TLS (Pro)",
    tls_current: "Активный режим",
    tls_pro_only: "Переключение версии TLS доступно только в режиме Pro (свой домен + сертификат). В режиме Lite протокол Reality всегда работает поверх TLS 1.3.",
    tls_12_13_title: "TLS 1.2–1.3 + Vision (по умолчанию)",
    tls_12_13_desc: "Максимум маскировки и скорости из коробки (min 1.2 · max 1.3 · XTLS Vision на TCP).",
    tls_12_title: "Только TLS 1.2 (при обрывах у провайдера)",
    tls_12_desc: "Ставит min 1.2 · max 1.2 и аккуратно убирает Vision на TCP (и возвращает при переключении назад).",
    tls_13_title: "Только TLS 1.3 + Vision",
    tls_13_desc: "Строго TLS 1.3 (min 1.3 · max 1.3 · XTLS Vision на TCP).",
    tls_sub_hint: "У пользователей по подписке конфиг обновляется одной кнопкой «Обновить подписку» в приложении. Прямые ключи vless:// при смене Vision можно скопировать заново в разделе «Клиенты».",
    tls_switched_fmt: "Режим TLS переключён: {v}",
    tls_vision_on: "Vision включён",
    tls_vision_off: "Без Vision",
    tls_active_badge: "Выбрано",
    bad_limit_gb: "Лимит трафика должен быть от 0 до 1048576 ГБ",
    bad_expiry_date: "Укажите корректную дату (до 9999-12-31)",
    past_expiry_date: "Дата истечения не может быть в прошлом",
    expiry_after_use_fmt: "{d} дн. после 1-го подключения",
    expiry_hours_after_use_fmt: "{h} ч. после 1-го подключения",
    rel_expiry_warn_fmt: "Сейчас задан относительный срок: {v}. Если оставить поле пустым и сохранить, срок сбросится в безлимит (∞).",
    access_denied: "Нет доступа администратора",
    access_denied_hint: "Этот Telegram-аккаунт не добавлен в список администраторов. Попросите администратора выполнить /invite с вашим ID.",
    rate_limited: "Слишком много запросов",
    terms_declined_title: "Условия не приняты",
    review_terms: "Вернуться к условиям",
    network: "Сеть",
    security: "Шифрование",
    public_key: "Публичный ключ",
    sni_dest: "SNI · Назначение",
    short_ids: "Short IDs",
    empty_val: "(пусто)",
    copy_failed: "Не удалось скопировать",
    sec_short: "с",
    inbounds: "Инбаунды",
    inbound_num_fmt: "Инбаунд #{id}",
    online_lc: "онлайн",
    svc_active: "активен",
    svc_inactive: "не активен",
    svc_inactive_lite: "не активен (Lite)",
    tg_id_ph: "Telegram ID пользователя",
    confirm_expired: "Время вышло — закройте окно и повторите действие",
    back: "Назад",
    close: "Закрыть",
    refresh: "Обновить",
    clear_search: "Очистить поиск",
    clients_load_err: "Не удалось загрузить клиентов",
    open_panel: "Открыть панель",
    pro_only_badge: "PRO"
  },
  en: {
    site_changed_sub: "The cover-site template was replaced",
    creds_changed_sub: "New panel login and password issued",
    pw_unavailable: "The password is not stored on the server — the panel database keeps only its hash. Read it over SSH: cat /root/.govless_credentials, or press “Rotate credentials” below to set a new one.",
    site_template: "Cover site",
    site_pro_only: "The cover (masquerade) site exists only in Pro (own domain + TLS). Switch modes in SSH: govless → 1 → 4.",
    site_current: "Current template",
    site_stub: "built-in stub page",
    site_custom: "custom from Git",
    site_unknown: "unknown (placed manually)",
    site_none: "no site",
    site_catalog_fmt: "{n} verified templates · {c} categories",
    site_open: "Open site",
    site_random: "🎲 Random",
    site_random_label: "random template",
    site_stub_btn: "⏭ Stub page",
    site_backups: "↩ Backups",
    site_search_ph: "Search by name…",
    site_search: "Search",
    site_categories: "Categories",
    site_results_fmt: "Found: {n}",
    site_prev: "« Prev",
    site_next: "Next »",
    site_apply: "Apply",
    site_apply_q: "Deploy “{n}”? The current site is backed up first.",
    site_started: "Started — downloading and verifying the template",
    site_applying_fmt: "Applying: {n} · {s}s",
    site_done: "Template deployed",
    site_failed: "Failed: ",
    site_prev_saved: "previous site saved",
    site_preview: "Preview",
    site_repo: "Repository",
    site_license: "License",
    site_custom_title: "Custom template from Git",
    site_custom_hint: "A public https repository with a static site (index.html in the root, dist/, public/ or build/), up to 100 MB.",
    site_restore: "Restore",
    site_restore_q: "Bring the site back from {n}?",
    site_no_backups: "No backups yet — one is created on every template change",
    site_empty_list: "Nothing found",
    site_hint: "The template can also be changed in the bot (/site) and the SSH menu (govless → 1 → 5).",
    site_pick_hint: "Pick a category, search by name, or take a random one.",
    site_http_fmt: "HTTP check: {c}",
    clients_count: "clients",
    vpn_off: "VPN off",
    qr_unavail: "QR unavailable",
    restore_btn: "Restore",
    rotate_creds_btn: "Rotate credentials",
    inbound_not_found: "Inbound not found",
    time_locale: "en-US",
    repair_warn: "Repair finished with warnings",
    tunnel_changed: "Tunnel changed",
    cf_new_addr: "New Cloudflare address",
    lite_pro_done: "Lite/Pro switch complete",
    daemons_restarted: "Daemons restarted",
    qr: "QR",
    vless: "VLESS link",
    subscr: "Subscription URL",
    uuid_label: "UUID",
    online: "Online",
    appName: "goVLESS",
    rpc_unavailable: "RPC unavailable",
    copy: "Copy",
    rotate: "Rotate",
    actions: "Actions",
    search: "Search",
    add: "+ Add",
    copied: "Copied",
    cancelled: "Cancelled",
    rotated: "New URL",
    deleted: "Deleted",
    err: "Error: ",
    cancel: "Cancel",
    ok: "Confirm",
    btn_disable: "Disable",
    btn_enable: "Enable",
    btn_limit: "Traffic limit",
    btn_expiry: "Expiry",
    btn_reset: "Reset traffic",
    btn_rename: "Rename",
    btn_delete: "Delete",
    confirm_title: "Confirm action",
    confirm_type: "Type the exact string:",
    loading: "Loading…",
    not_found: "Client not found",
    rpc_unavail_hint: "Open from Telegram bot",
    empty: "Nobody yet.",
    traffic: "Traffic",
    expires: "Expires",
    never: "never",
    status: "Status",
    shield_on: "Shield active",
    theme_label: "Theme",
    state_on: "on",
    state_off: "off",
    clients_online: "clients online",
    clients: "Clients",
    menu: "Menu",
    system: "System",
    panel_access: "Panel access",
    repair: "Repair",
    backups: "Backups",
    notifications: "Notifications",
    admins: "Admins",
    settings: "Settings",
    about: "About",
    disclaimer: "Disclaimer",
    empty_hint: "Add the first client — it will get its own VLESS key and subscription.",
    no_results: "No results.",
    disabled: "Disabled",
    enabled: "Enabled",
    confirm_q: "Confirm?",
    done: "Done",
    reset_done: "Reset done",
    is_on: "On",
    is_off: "Off",
    copy_key: "Copy key",
    copy_sub: "Copy subscription",
    applied: "Saved",
    theme_and_lang: "Theme and language",
    lang_ru: "Русский",
    apply_hint: "Will apply after you press Apply.",
    theme_system: "System",
    theme_sys_hint: "follows Telegram",
    theme_light: "Light",
    theme_dark: "Dark",
    btn_apply: "Apply",
    services: "Services",
    mode: "Mode",
    transport: "Transport",
    version: "Version",
    tunnel: "Tunnel",
    not_active: "Not active",
    restart_2s: "Restarting in 2s",
    restart_q: "Restart?",
    recent_actions: "Recent actions",
    audit_empty: "Nothing yet.",
    bad_tg_id: "Invalid TG ID",
    invited: "Invited",
    current_admins: "Current admins",
    nobody: "Nobody",
    invite: "Invite",
    inviting: "Inviting…",
    port: "Port",
    protocol: "Protocol",
    more: "More",
    restored: "Restored",
    backup_done_q: "Backup restored. Reload Mini App?",
    creating_backup: "Creating backup…",
    no_backups: "No backups yet.",
    restore_done: "Restore complete",
    what_will_happen: "What will happen",
    repair_ip: "Re-detect server public IP",
    disc_h1: "01 · Purpose of the materials",
    disc_h2: "02 · Legality and responsibility",
    disc_h3: "03 · Strictly prohibited",
    disc_h4: "04 · What to keep in mind",
    disc_p1: "The script and keys are provided solely for educational purposes and for lawfully protecting the privacy and security of your own traffic.",
    disc_p2: "You use this tool at your own risk and are fully responsible for complying with the laws of your country.",
    disc_dont_1: "bypassing access blocks to extremist or otherwise prohibited resources;",
    disc_dont_2: "anonymous access to destructive, pirated or malicious content;",
    disc_dont_3: "any unlawful activity or distribution of prohibited information.",
    disc_p3: "The software is provided “as is”, without any warranty. The authors do not control and are not responsible for how it is used.",
    theme_sys_lc: "system",
    theme_light_lc: "light",
    theme_dark_lc: "dark",
    theme_prefix: "Theme: ",
    repair_sub: "Restore the subscription server",
    repair_links: "Regenerate client links & QR",
    all_n: "All",
    count_active: "active",
    files_count: "files",
    expiry_until: "until",
    vpn_word: "VPN",
    cf_tunnel: "Cloudflare tunnel",
    nginx_le: "nginx + LE cert",
    qr_sub: "Subscription QR",
    qr_vless: "VLESS QR",
    retry_in: "Retry in",
    confirm_delete_fmt: "Delete “{n}”? Irreversible.",
    confirm_reset_fmt: "Reset traffic for “{n}”?",
    confirm_rotate_sub_fmt: "Rotate the subscription URL for “{n}”?",
    confirm_restore_fmt: "Restore from “{n}”?",
    created_fmt: "Created: {n} ({s})",
    search_no_match: "No matches for “{q}”",
    decline_close: "If you do not agree with these terms or intend to use the materials unlawfully, close the app.",
    disable_inbound_fmt: "Disable inbound {id}? Active sessions will drop.",
    screen_in_dev: "Screen “{name}” is under development",
    design_note2: "Design ready in /design/, RPC wiring planned for Batch 3.",
    tg_id_hint: "To get a TG ID, ask the user to send /start to the bot — they'll see their id in the first reply.",
    no_inbounds: "No inbounds.",
    btn_create_backup: "+ Create backup",
    panel_url: "Panel URL",
    backup_empty_sub: "Tap “Create backup” — the current x-ui.db, state.db and config.json are packed into a .tgz archive on the server.",
    restoring: "Repairing…",
    btn_run: "Run",
    result: "Result",
    success: "Success",
    with_warnings: "With warnings",
    build: "Build",
    license: "License",
    src_github: "Sources on GitHub",
    read_disc: "Read disclaimer",
    accepted: "Accepted",
    tos: "Terms of use",
    read_first: "Please read before using",
    legal_warn: "Legal notice",
    already_acc: "Already accepted",
    btn_decline: "Decline",
    btn_accept: "Accept · continue",
    name_rules32: "Name: latin/digits/-_.@+, up to 32",
    client_created: "Client created",
    new_client: "New client",
    name: "Name",
    name_ph: "e.g., iphone-anna",
    limit_gb: "Traffic limit (GB, 0 = inf)",
    expiry_opt: "Expiry (optional)",
    creating: "Creating…",
    btn_create: "Create",
    client_name: "client name",
    limit_gb2: "Traffic limit (GB, 0 or empty = inf)",
    expiry_empty: "Expiry (empty = inf)",
    name_rules: "Name: latin/digits/-_.@+",
    confirm_big: "Confirm large change",
    expiry: "Expiry",
    saving: "Saving…",
    btn_save: "Save",
    params: "Parameters",
    hide: "hide",
    show: "show",
    mask_domain: "Masking domain",
    server_down: "Server is not responding",
    retry_now: "Retry now",
    what_to_chat: "What goes to chat",
    client_added: "Client added",
    new_key_made: "new VLESS key created",
    limit_hit: "Traffic limit reached",
    quota_used: "client used up its quota",
    mode_switched: "Mode switched",
    mode_switch: "Mode switched",
    daemon_restart: "Daemon restart",
    daemons: "Daemon restart",
    restart_all: "⟲ Restart all",
    panel_ssh_only_btn: "🔒 Switch to SSH-only",
    panel_public_btn: "🌐 Switch to Public",
    creds_updated: "Credentials updated",
    rotate_creds_q: "Rotate panel credentials?",
    rotate_wip: "Credential rotation: in development",
    login: "Login",
    password: "Password",
    public: "Public",
    rotating: "Rotating…",
    keys_tile: "Keys",
    lang_section: "Interface language",
    tls_title: "TLS mode (Pro)",
    tls_current: "Active mode",
    tls_pro_only: "TLS version switching is available in Pro mode only (own domain + TLS certificate). In Lite mode, Reality requires TLS 1.3 by protocol design.",
    tls_12_13_title: "TLS 1.2–1.3 + Vision (default)",
    tls_12_13_desc: "Maximum stealth and speed out of the box (min 1.2 · max 1.3 · XTLS Vision on TCP).",
    tls_12_title: "TLS 1.2 only (for ISP TLS 1.3 drops)",
    tls_12_desc: "Sets min 1.2 · max 1.2 and cleanly removes TCP Vision (restored automatically when switched back).",
    tls_13_title: "TLS 1.3 only + Vision",
    tls_13_desc: "Strict TLS 1.3 only (min 1.3 · max 1.3 · XTLS Vision on TCP).",
    tls_sub_hint: "Subscription users get the updated config in one tap (“Update subscription” in their app). Re-copy direct vless:// links in Clients if Vision changed.",
    tls_switched_fmt: "TLS mode switched: {v}",
    tls_vision_on: "Vision active",
    tls_vision_off: "Vision off",
    tls_active_badge: "Active",
    bad_limit_gb: "Traffic limit must be between 0 and 1048576 GB",
    bad_expiry_date: "Enter a valid expiry date (up to 9999-12-31)",
    past_expiry_date: "Expiry date cannot be in the past",
    expiry_after_use_fmt: "{d}d after first use",
    expiry_hours_after_use_fmt: "{h}h after first use",
    rel_expiry_warn_fmt: "Current relative timer: {v}. Saving with an empty date will clear it to unlimited (∞).",
    access_denied: "Admin access required",
    access_denied_hint: "This Telegram account is not in the admin list. Ask an existing admin to run /invite with your ID.",
    rate_limited: "Too many requests",
    terms_declined_title: "Terms declined",
    review_terms: "Review terms",
    network: "Network",
    security: "Security",
    public_key: "Public key",
    sni_dest: "SNI · dest",
    short_ids: "Short IDs",
    empty_val: "(empty)",
    copy_failed: "Copy failed",
    sec_short: "s",
    inbounds: "Inbounds",
    inbound_num_fmt: "Inbound #{id}",
    online_lc: "online",
    svc_active: "active",
    svc_inactive: "inactive",
    svc_inactive_lite: "inactive (Lite)",
    tg_id_ph: "Telegram user ID",
    confirm_expired: "Expired — close this dialog and try again",
    back: "Back",
    close: "Close",
    refresh: "Refresh",
    clear_search: "Clear search",
    clients_load_err: "Could not load clients",
    open_panel: "Open panel",
    pro_only_badge: "PRO"
  }
};

/* ─────────── theme hook ─────────── */
function useTheme() {
  const lsKey = "gov_" + USER_ID + "_theme";
  const [tgScheme, setTgScheme] = useState(() => TG && TG.colorScheme || "dark");
  const [pref, setPref] = useState(() => {
    try {
      return localStorage.getItem(lsKey) || "system";
    } catch (e) {
      return "system";
    }
  });
  const resolved = pref === "system" ? tgScheme === "light" ? "L5" : "D2" : pref === "light" ? "L5" : "D2";
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", pref);
    try {
      localStorage.setItem(lsKey, pref);
    } catch (e) {}
  }, [pref]);
  useEffect(() => {
    if (!TG || !TG.onEvent) return;
    const onThemeChanged = () => setTgScheme(TG && TG.colorScheme || "dark");
    TG.onEvent("themeChanged", onThemeChanged);
    return () => {
      try {
        TG.offEvent("themeChanged", onThemeChanged);
      } catch (e) {}
    };
  }, []);
  const cycle = () => setPref(p => p === "system" ? "light" : p === "light" ? "dark" : "system");
  return {
    pref,
    resolved,
    cycle,
    setPref
  };
}

/* ─────────── router hook ─────────── */
function parentRouteForHash(h) {
  const path = String(h || "#/").split("?")[0];
  if (path === "#/" || path === "" || path === "#") return null;
  if (path.startsWith("#/clients/") && path.length > 10) return "#/clients";
  if (path.startsWith("#/inbounds/") && path.length > 11) return "#/inbounds";
  return "#/";
}
function useRoute() {
  const [hash, setHash] = useState(() => window.location.hash || "#/");
  useEffect(() => {
    const cb = () => setHash(window.location.hash || "#/");
    window.addEventListener("hashchange", cb);
    return () => window.removeEventListener("hashchange", cb);
  }, []);
  const navigate = (h, opts) => {
    if (opts && opts.replace) {
      try {
        if (window.history && typeof window.history.replaceState === "function") {
          window.history.replaceState(null, "", h);
          setHash(h);
          dismissAllModals();
          return;
        }
      } catch (e) {}
    }
    window.location.hash = h;
  };
  return {
    hash,
    navigate
  };
}

/* ─────────── toast bus ─────────── */
const ToastBus = {
  listeners: new Set()
};
const toast = (msg, kind) => ToastBus.listeners.forEach(cb => cb(msg, kind));
function ToastHost() {
  const [list, setList] = useState([]);
  const timersRef = useRef(new Map());
  const dismiss = id => {
    const tid = timersRef.current.get(id);
    if (tid != null) {
      clearTimeout(tid);
      timersRef.current.delete(id);
    }
    setList(l => l.filter(x => x.id !== id));
  };
  useEffect(() => {
    const cb = (msg, kind) => {
      const id = Math.random();
      setList(l => [...l, {
        id,
        msg,
        kind
      }]);
      const ms = kind === "err" ? 4500 : kind === "warn" ? 3400 : 2400;
      const tid = setTimeout(() => {
        timersRef.current.delete(id);
        setList(l => l.filter(x => x.id !== id));
      }, ms);
      timersRef.current.set(id, tid);
    };
    ToastBus.listeners.add(cb);
    return () => {
      ToastBus.listeners.delete(cb);
      timersRef.current.forEach(tid => clearTimeout(tid));
      timersRef.current.clear();
    };
  }, []);
  return /*#__PURE__*/React.createElement("div", {
    role: "status",
    "aria-live": "polite",
    "aria-atomic": "true",
    style: {
      position: "fixed",
      top: 64,
      left: 0,
      right: 0,
      zIndex: 300,
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      gap: 6,
      padding: "0 12px",
      pointerEvents: "none"
    }
  }, list.map(t => /*#__PURE__*/React.createElement("div", {
    key: t.id,
    onClick: () => dismiss(t.id),
    style: {
      background: t.kind === "err" ? "#b3322f" : t.kind === "warn" ? "#9c5705" : t.kind === "ok" ? "#2e7d32" : "rgba(18,22,31,0.92)",
      color: "#fff",
      padding: "10px 16px",
      borderRadius: 14,
      fontSize: 13,
      lineHeight: 1.35,
      maxWidth: "min(440px, calc(100vw - 24px))",
      wordBreak: "break-word",
      textAlign: "center",
      boxShadow: "0 6px 20px rgba(0,0,0,0.28)",
      pointerEvents: "auto",
      cursor: "pointer",
      animation: "toastin 200ms cubic-bezier(0.32,0.72,0,1)"
    }
  }, t.msg)));
}

/* ─────────── modal bus (stack + hashchange auto-dismiss) ─────────── */
let _modalIdSeq = 0;
const MODAL_INTERACTIVE_SEL = 'button,a[href],input,select,textarea,[tabindex]:not([tabindex="-1"])';
function _isUsableOpener(el) {
  if (!el || typeof el.focus !== "function") return false;
  if (typeof document !== "undefined" && (el === document.body || el === document.documentElement)) return false;
  const tag = String(el.tagName || el.tag || "").toUpperCase();
  if (tag === "BODY" || tag === "HTML") return false;
  if (el.isConnected === false) return false;
  return true;
}
function _isDisabledEl(el) {
  return Boolean(el && (el.disabled || typeof el.hasAttribute === "function" && el.hasAttribute("disabled")));
}
const ModalBus = {
  stack: [],
  set: null,
  onDismiss: null,
  opener: null,
  lastFocus: null,
  listeners: new Set(),
  _sync() {
    const top = ModalBus.stack.length ? ModalBus.stack[ModalBus.stack.length - 1] : null;
    ModalBus.onDismiss = top ? top.onDismiss : null;
    if (ModalBus.set) ModalBus.set([...ModalBus.stack]);
    ModalBus.listeners.forEach(cb => {
      try {
        cb(ModalBus.stack.length);
      } catch (e) {}
    });
  }
};
const openModal = (n, onDismiss = null) => {
  // R6-UI-02 / R6-LIVE-01: capture opener synchronously BEFORE React commits modal autoFocus inputs.
  // If an async 412-gated trigger disabled itself and Chromium blurred it to BODY, fall back to ModalBus.lastFocus.
  if (ModalBus.stack.length === 0) {
    const active = typeof document !== "undefined" && document.activeElement ? document.activeElement : null;
    if (_isUsableOpener(active)) {
      ModalBus.opener = active;
    } else if (_isUsableOpener(ModalBus.lastFocus)) {
      ModalBus.opener = ModalBus.lastFocus;
    } else {
      ModalBus.opener = active;
    }
  }
  ModalBus.stack.push({
    id: ++_modalIdSeq,
    node: n,
    onDismiss: onDismiss || null
  });
  ModalBus._sync();
};
const closeModal = () => {
  if (ModalBus.stack.length) ModalBus.stack.pop();
  ModalBus._sync();
};
const dismissTopModal = () => {
  if (!ModalBus.stack.length) return;
  const entry = ModalBus.stack.pop();
  ModalBus._sync();
  if (entry && entry.onDismiss) {
    try {
      entry.onDismiss();
    } catch (e) {}
  }
};
const dismissAllModals = () => {
  if (!ModalBus.stack.length) return;
  const popped = ModalBus.stack.splice(0, ModalBus.stack.length).reverse();
  ModalBus._sync();
  for (const entry of popped) {
    if (entry && entry.onDismiss) {
      try {
        entry.onDismiss();
      } catch (e) {}
    }
  }
};
const MODAL_FOCUSABLE_SEL = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
function _modalFocusableNodes(container) {
  if (!container || typeof container.querySelectorAll !== "function") return [];
  return Array.from(container.querySelectorAll(MODAL_FOCUSABLE_SEL)).filter(el => el && !el.disabled && el.getAttribute && el.getAttribute("aria-hidden") !== "true");
}
function ModalHost() {
  const [stack, setStack] = useState(() => [...ModalBus.stack]);
  const topDialogRef = useRef(null);
  const prevFocusRef = useRef(null);
  const topId = stack && stack.length > 0 ? stack[stack.length - 1].id : 0;
  useEffect(() => {
    ModalBus.set = setStack;
    const onHash = () => {
      ModalBus.lastFocus = null;
      dismissAllModals();
    };
    // R6-LIVE-01: track last focused/clicked non-modal interactive element in capture phase
    // before React click handlers can set disabled={true} during async 412 handshakes.
    const onDocInteract = e => {
      if (ModalBus.stack.length > 0) return;
      const raw = e && e.target;
      if (!raw) return;
      if (raw.dataset && raw.dataset.govlessCopyHelper === "1" || typeof raw.getAttribute === "function" && raw.getAttribute("data-govless-copy-helper") === "1") {
        return;
      }
      if (typeof raw.closest === "function") {
        if (raw.closest('[role="dialog"]')) return;
        const interactive = raw.closest(MODAL_INTERACTIVE_SEL);
        if (_isUsableOpener(interactive)) ModalBus.lastFocus = interactive;
      } else if (_isUsableOpener(raw)) {
        ModalBus.lastFocus = raw;
      }
    };
    window.addEventListener("hashchange", onHash);
    const docTarget = typeof document !== "undefined" && typeof document.addEventListener === "function" ? document : null;
    if (docTarget) {
      docTarget.addEventListener("focusin", onDocInteract, true);
      docTarget.addEventListener("click", onDocInteract, true);
    }
    return () => {
      window.removeEventListener("hashchange", onHash);
      if (docTarget && typeof docTarget.removeEventListener === "function") {
        docTarget.removeEventListener("focusin", onDocInteract, true);
        docTarget.removeEventListener("click", onDocInteract, true);
      }
      ModalBus.set = null;
    };
  }, []);
  useEffect(() => {
    if (!topId) {
      const prev = prevFocusRef.current || ModalBus.opener;
      prevFocusRef.current = null;
      ModalBus.opener = null;
      if (!prev || typeof prev.focus !== "function" || prev.isConnected === false) return;
      if (!_isDisabledEl(prev)) {
        try {
          prev.focus();
        } catch (e) {}
        return;
      }
      // R6-LIVE-01: opener button is still disabled while caller's `finally { setBusy(false) }`
      // re-renders; retry across microtask/frame boundaries until re-enabled.
      let cancelled = false;
      let timerId = null;
      let rafId = null;
      let attempts = 0;
      const maxAttempts = 12;
      const retry = () => {
        timerId = null;
        rafId = null;
        if (cancelled || ModalBus.stack.length > 0 || prev.isConnected === false) return;
        const cur = typeof document !== "undefined" ? document.activeElement : null;
        if (cur && cur !== prev && _isUsableOpener(cur)) return;
        if (!_isDisabledEl(prev)) {
          try {
            prev.focus();
          } catch (e) {}
          return;
        }
        if (++attempts >= maxAttempts) return;
        if (attempts <= 3 && typeof requestAnimationFrame === "function") {
          rafId = requestAnimationFrame(retry);
        } else {
          timerId = setTimeout(retry, 25);
        }
      };
      timerId = setTimeout(retry, 0);
      return () => {
        cancelled = true;
        if (timerId != null) clearTimeout(timerId);
        if (rafId != null && typeof cancelAnimationFrame === "function") cancelAnimationFrame(rafId);
      };
    }
    if (!prevFocusRef.current) {
      if (ModalBus.opener) {
        prevFocusRef.current = ModalBus.opener;
      } else {
        const active = typeof document !== "undefined" && document.activeElement ? document.activeElement : null;
        prevFocusRef.current = _isUsableOpener(active) ? active : _isUsableOpener(ModalBus.lastFocus) ? ModalBus.lastFocus : active;
      }
    }
    const container = topDialogRef.current;
    if (container) {
      const active = typeof document !== "undefined" ? document.activeElement : null;
      const inside = active && typeof container.contains === "function" && container.contains(active);
      if (!inside) {
        const nodes = _modalFocusableNodes(container);
        const target = nodes[0] || container;
        if (target && typeof target.focus === "function") {
          try {
            target.focus();
          } catch (e) {}
        }
      }
    }
    const onKeyDown = e => {
      if (!e) return;
      if (e.key === "Escape") {
        if (e.preventDefault) e.preventDefault();
        dismissTopModal();
        return;
      }
      if (e.key === "Tab") {
        const dlg = topDialogRef.current;
        if (!dlg) return;
        const nodes = _modalFocusableNodes(dlg);
        if (nodes.length === 0) {
          if (e.preventDefault) e.preventDefault();
          if (typeof dlg.focus === "function") {
            try {
              dlg.focus();
            } catch (_e) {}
          }
          return;
        }
        const first = nodes[0];
        const last = nodes[nodes.length - 1];
        const active = typeof document !== "undefined" ? document.activeElement : null;
        const inside = active && typeof dlg.contains === "function" && dlg.contains(active);
        if (!inside) {
          if (e.preventDefault) e.preventDefault();
          (e.shiftKey ? last : first).focus();
        } else if (e.shiftKey) {
          if (active === first || active === dlg) {
            if (e.preventDefault) e.preventDefault();
            last.focus();
          }
        } else if (active === last) {
          if (e.preventDefault) e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [topId]);
  if (!stack || stack.length === 0) return null;
  return /*#__PURE__*/React.createElement(React.Fragment, null, stack.map((entry, idx) => {
    const isTop = idx === stack.length - 1;
    return /*#__PURE__*/React.createElement("div", {
      key: entry.id,
      ref: isTop ? topDialogRef : undefined,
      role: "dialog",
      "aria-modal": "true",
      "aria-hidden": !isTop || undefined,
      tabIndex: -1,
      onClick: e => {
        if (isTop && e.target === e.currentTarget) dismissTopModal();
      },
      style: {
        position: "fixed",
        inset: 0,
        zIndex: 200 + idx,
        background: isTop ? "rgba(0,0,0,0.78)" : "rgba(0,0,0,0.35)",
        backdropFilter: isTop ? "blur(6px)" : "none",
        WebkitBackdropFilter: isTop ? "blur(6px)" : "none",
        display: "flex",
        alignItems: "flex-end",
        justifyContent: "center",
        padding: "12px 12px calc(12px + env(safe-area-inset-bottom))",
        animation: "fadein 180ms ease-out"
      }
    }, entry.node);
  }));
}

/* ─────────── helpers ─────────── */
function stripAnsi(s) {
  return s == null ? "" : String(s).replace(/\x1b\[[0-9;?]*[A-Za-z]/g, "");
}
function ruPlural(n, one, few, many) {
  const a = Math.abs(Math.floor(Number(n) || 0)) % 100;
  const b = a % 10;
  if (a >= 11 && a <= 19) return many;
  if (b === 1) return one;
  if (b >= 2 && b <= 4) return few;
  return many;
}
function fmtRuCount(n, one, few, many, enOne, enMany, lang) {
  const curLang = lang || TG_LANG;
  if (curLang === "ru") return `${n} ${ruPlural(n, one, few, many)}`;
  return `${n} ${Math.abs(Number(n)) === 1 ? enOne : enMany}`;
}
function goBackOrHome(navigate) {
  const parent = parentRouteForHash(window.location.hash || "#/");
  navigate(parent || "#/", {
    replace: true
  });
}
function askConfirm(msg) {
  return new Promise(res => {
    try {
      if (TG && TG.showConfirm) {
        TG.showConfirm(msg, ok => res(Boolean(ok)));
        return;
      }
    } catch (e) {}
    try {
      res(Boolean(window.confirm(msg)));
    } catch (e) {
      res(false);
    }
  });
}
function _execCopySync(s) {
  let ta = null;
  const prevFocus = typeof document !== "undefined" && document.activeElement ? document.activeElement : null;
  try {
    ta = document.createElement("textarea");
    ta.value = s;
    ta.setAttribute("readonly", "");
    ta.setAttribute("data-govless-copy-helper", "1");
    ta.style.position = "fixed";
    ta.style.top = "0";
    ta.style.left = "-9999px";
    ta.style.opacity = "0";
    ta.style.fontSize = "16px";
    document.body.appendChild(ta);
    if (typeof ta.focus === "function") {
      try {
        ta.focus({
          preventScroll: true
        });
      } catch (_e) {
        ta.focus();
      }
    }
    ta.select();
    if (typeof ta.setSelectionRange === "function") ta.setSelectionRange(0, s.length);
    return Boolean(document.execCommand && document.execCommand("copy"));
  } catch (e) {
    return false;
  } finally {
    if (ta && ta.parentNode) {
      try {
        ta.parentNode.removeChild(ta);
      } catch (_e) {}
    } else if (ta && typeof document !== "undefined" && document.body && typeof document.body.removeChild === "function") {
      try {
        document.body.removeChild(ta);
      } catch (_e) {}
    }
    if (prevFocus && prevFocus !== ta && _isUsableOpener(prevFocus)) {
      try {
        prevFocus.focus({
          preventScroll: true
        });
      } catch (_e) {}
    }
  }
}
async function copyText(txt, L) {
  haptic();
  const s = txt == null ? "" : String(txt);
  const ua = typeof navigator !== "undefined" && navigator.userAgent || "";
  const preferSync = Boolean(TG) || /Android|iPad|iPhone|iPod/i.test(ua);
  if (preferSync) {
    if (_execCopySync(s)) {
      toast(L.copied, "ok");
      return true;
    }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(s);
        toast(L.copied, "ok");
        return true;
      }
    } catch (e) {}
  } else {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(s);
        toast(L.copied, "ok");
        return true;
      }
    } catch (e) {}
    if (_execCopySync(s)) {
      toast(L.copied, "ok");
      return true;
    }
  }
  toast(L.err + (L.copy_failed || "copy failed"), "err");
  return false;
}
function formatBytes(n) {
  if (!n) return "0 B";
  // 1024-based units are KiB/MiB/GiB — labeling them KB/GB diverges from IEC values.
  const u = ["B", "KiB", "MiB", "GiB", "TiB"];
  let v = n,
    i = 0;
  while (v >= 1024 && i < 4) {
    v /= 1024;
    i++;
  }
  return v.toFixed(v < 10 ? 2 : 1) + " " + u[i];
}
function formatLimitGbPrefill(bytes) {
  if (!bytes || bytes <= 0) return "";
  const gb = bytes / (1024 * 1024 * 1024);
  if (gb >= 0.01) return gb.toFixed(2).replace(/\.?0+$/, "");
  // Avoid rounding small non-zero caps (<10 MiB) to "0" (= unlimited) and avoid scientific notation.
  const s = gb.toFixed(6).replace(/\.?0+$/, "");
  return !s || s === "0" ? "0.000001" : s;
}
function formatTs(ts) {
  if (!ts || ts <= 0 || ts > 253402300799) return null;
  const d = new Date(ts * 1000);
  return isNaN(d.getTime()) ? null : d.toISOString().slice(0, 10);
}
function formatTsDateTime(ts) {
  if (!ts || ts <= 0 || ts > 253402300799) return null;
  const d = new Date(ts * 1000);
  return isNaN(d.getTime()) ? null : d.toISOString().slice(0, 19).replace("T", " ");
}
function formatClientExpiry(ts, L, withUntil) {
  if (typeof ts === "number" && ts < 0) {
    const days = Math.floor(Math.abs(ts) / 86400);
    if (days >= 1) return (L.expiry_after_use_fmt || "{d}d after first use").replace("{d}", days);
    const hours = Math.max(1, Math.floor(Math.abs(ts) / 3600));
    return (L.expiry_hours_after_use_fmt || "{h}h after first use").replace("{h}", hours);
  }
  const f = formatTs(ts);
  if (!f) return withUntil ? "∞" : L.never;
  return withUntil ? L.expiry_until + " " + f : f;
}
function parseLimitGbInput(raw) {
  const s = (raw == null ? "" : String(raw)).trim().replace(",", ".");
  if (s === "") return {
    ok: true,
    empty: true,
    bytes: 0
  };
  if (!/^\d+(\.\d+)?$/.test(s)) return {
    ok: false
  };
  const gb = Number(s);
  if (!Number.isFinite(gb) || gb < 0 || gb > 1048576) return {
    ok: false
  };
  return {
    ok: true,
    empty: false,
    bytes: gb === 0 ? 0 : Math.max(1, Math.floor(gb * 1024 * 1024 * 1024))
  };
}
function parseExpiryDateInput(raw) {
  const s = (raw == null ? "" : String(raw)).trim();
  if (s === "") return {
    ok: true,
    empty: true,
    ts: 0
  };
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return {
    ok: false
  };
  const ms = Date.parse(s + "T23:59:59Z");
  if (!Number.isFinite(ms)) return {
    ok: false
  };
  const d = new Date(ms);
  if (isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== s) return {
    ok: false
  };
  const ts = Math.floor(ms / 1000);
  if (ts < 1 || ts > 253402300799) return {
    ok: false
  };
  const nowSec = Math.floor(Date.now() / 1000);
  if (ts <= nowSec) return {
    ok: false,
    past: true
  };
  return {
    ok: true,
    empty: false,
    ts
  };
}
function hueFor(s) {
  let h = 0;
  for (const ch of s || "") h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}
function Header({
  T,
  L,
  title,
  sub,
  onBack,
  themePref,
  onThemeClick,
  onSettings
}) {
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      alignItems: "center",
      height: 54,
      padding: "0 8px",
      gap: 4,
      background: T.chromeBg,
      borderBottom: `1px solid ${T.hair}`,
      position: "sticky",
      top: 0,
      zIndex: 10,
      flexShrink: 0
    }
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    "aria-label": onBack ? L.back : L.close,
    title: onBack ? L.back : L.close,
    onClick: onBack || (() => {
      try {
        if (TG && TG.close) {
          TG.close();
          return;
        }
      } catch (e) {}
      window.history.back();
    }),
    style: {
      width: 44,
      height: 44,
      flexShrink: 0,
      background: "transparent",
      border: 0,
      color: T.ink3,
      cursor: "pointer",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      borderRadius: 10
    }
  }, onBack ? /*#__PURE__*/React.createElement("svg", {
    width: "18",
    height: "18",
    viewBox: "0 0 18 18",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: "1.8",
    strokeLinecap: "round"
  }, /*#__PURE__*/React.createElement("path", {
    d: "M11.5 3.5L6 9l5.5 5.5"
  })) : /*#__PURE__*/React.createElement("span", {
    style: {
      fontSize: 20,
      lineHeight: 1,
      fontWeight: 300
    }
  }, "\u2715")), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0,
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap",
      textAlign: "center",
      fontSize: 14.5,
      fontWeight: 600,
      lineHeight: 1.15,
      color: T.ink
    }
  }, title, sub && /*#__PURE__*/React.createElement("small", {
    style: {
      display: "block",
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap",
      fontSize: 11,
      fontWeight: 400,
      color: T.ink3,
      marginTop: 1
    }
  }, sub)), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: onThemeClick,
    title: L.theme_label,
    "aria-label": L.theme_label,
    style: {
      width: 40,
      height: 44,
      flexShrink: 0,
      background: "transparent",
      border: 0,
      color: T.ink3,
      cursor: "pointer",
      fontSize: 16,
      borderRadius: 10,
      display: "flex",
      alignItems: "center",
      justifyContent: "center"
    }
  }, themePref === "light" ? "☀" : themePref === "dark" ? "☾" : "◐"), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: onSettings || (() => {
      window.location.hash = "#/settings";
    }),
    title: L.settings,
    "aria-label": L.settings,
    style: {
      width: 40,
      height: 44,
      flexShrink: 0,
      background: "transparent",
      border: 0,
      color: T.ink3,
      cursor: "pointer",
      fontSize: 18,
      letterSpacing: 1,
      borderRadius: 10,
      display: "flex",
      alignItems: "center",
      justifyContent: "center"
    }
  }, "\u22EF"));
}
function Pill({
  T,
  kind,
  children
}) {
  const p = kind === "warn" ? {
    bg: T.warnSoft,
    fg: T.warn,
    dot: T.warn
  } : kind === "bad" || kind === "err" ? {
    bg: T.dangerSoft,
    fg: T.danger,
    dot: T.danger
  } : {
    bg: T.accentSoft,
    fg: T.accent2 || T.accent,
    dot: T.accent
  };
  return /*#__PURE__*/React.createElement("span", {
    style: {
      display: "inline-flex",
      alignItems: "center",
      gap: 6,
      padding: "3px 10px",
      borderRadius: 999,
      background: p.bg,
      color: p.fg,
      fontSize: 11,
      fontWeight: 700,
      letterSpacing: "0.02em",
      flexShrink: 0,
      border: T.isDark && kind !== "warn" && kind !== "bad" ? "1px solid rgba(110,224,166,0.18)" : "1px solid transparent"
    }
  }, /*#__PURE__*/React.createElement("span", {
    style: {
      width: 6,
      height: 6,
      borderRadius: "50%",
      background: p.dot
    }
  }), children);
}
function Avatar({
  T,
  name,
  hue,
  size = 36
}) {
  const ini = (name || "?").split(/[\s\-_]+/).filter(Boolean).map(w => w[0]).join("").slice(0, 2).toUpperCase() || "?";
  return /*#__PURE__*/React.createElement("div", {
    style: {
      width: size,
      height: size,
      borderRadius: T.avatarRadius,
      background: `hsl(${hue || 145} 38% 45%)`,
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      color: "#fff",
      fontSize: size > 40 ? 16 : 12,
      fontWeight: 700,
      flexShrink: 0
    }
  }, ini);
}
function linkBlock(T) {
  return {
    fontFamily: T.mono,
    fontSize: 11,
    lineHeight: 1.45,
    wordBreak: "break-all",
    whiteSpace: "normal",
    color: T.ink,
    background: T.card2,
    border: `1px solid ${T.border}`,
    padding: "10px 12px",
    borderRadius: 10,
    marginTop: 6,
    userSelect: "all",
    cursor: "copy"
  };
}
function btn(T, kind) {
  const b = {
    minHeight: 44,
    padding: "0 14px",
    borderRadius: 10,
    border: "none",
    fontFamily: T.font,
    fontSize: 13.5,
    fontWeight: 600,
    cursor: "pointer"
  };
  if (kind === "secondary") return {
    ...b,
    background: T.card2,
    color: T.ink,
    border: `1px solid ${T.border}`
  };
  if (kind === "warn") return {
    ...b,
    background: T.warn,
    color: T.isDark ? "#0c1322" : "#fff"
  };
  if (kind === "danger") return {
    ...b,
    background: T.danger,
    color: T.isDark ? "#0c1322" : "#fff"
  };
  if (kind === "ok") return {
    ...b,
    background: T.accent,
    color: T.primaryInk
  };
  return {
    ...b,
    background: T.accent,
    color: T.primaryInk
  };
}

/* ─────────── Typed-confirm modal ─────────── */
function TypedConfirm({
  T,
  L,
  expected,
  description,
  initialTtl = 60,
  onResolve
}) {
  const [val, setVal] = useState("");
  const [ttl, setTtl] = useState(() => {
    const n = Number(initialTtl);
    return Number.isFinite(n) && n > 0 ? Math.floor(n) : 60;
  });
  useEffect(() => {
    const id = setInterval(() => setTtl(x => Math.max(0, x - 1)), 1000);
    return () => clearInterval(id);
  }, []);
  const ok = val === expected && ttl > 0;
  const onSubmit = e => {
    if (e && e.preventDefault) e.preventDefault();
    if (!ok) return;
    closeModal();
    onResolve(true);
  };
  return /*#__PURE__*/React.createElement("form", {
    noValidate: true,
    onSubmit: onSubmit,
    style: {
      width: "100%",
      maxWidth: 480,
      maxHeight: "min(85vh, 100%)",
      overflowY: "auto",
      WebkitOverflowScrolling: "touch",
      background: T.card,
      color: T.ink,
      border: `1px solid ${T.border}`,
      borderRadius: 16,
      padding: 18,
      boxShadow: "0 -12px 40px rgba(0,0,0,0.45)",
      animation: "slidein 220ms cubic-bezier(0.32,0.72,0,1)"
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 16,
      margin: "0 0 8px",
      color: T.ink
    }
  }, "\u26A0\uFE0F ", L.confirm_title), /*#__PURE__*/React.createElement("p", {
    style: {
      fontSize: 13,
      color: T.ink2,
      margin: "6px 0",
      lineHeight: 1.5
    }
  }, description), /*#__PURE__*/React.createElement("p", {
    style: {
      fontSize: 12,
      color: T.ink3,
      margin: "10px 0 4px"
    }
  }, L.confirm_type, " ", /*#__PURE__*/React.createElement("code", {
    style: {
      fontFamily: T.mono,
      background: T.card2,
      padding: "2px 6px",
      borderRadius: 4,
      color: T.ink,
      fontSize: 12.5
    }
  }, expected), /*#__PURE__*/React.createElement("span", {
    style: {
      marginLeft: 6,
      fontFamily: T.mono,
      color: ttl < 10 ? T.danger : T.ink3
    }
  }, ttl, L.sec_short)), /*#__PURE__*/React.createElement("input", {
    value: val,
    onChange: e => setVal(e.target.value),
    autoFocus: true,
    autoCapitalize: "none",
    autoCorrect: "off",
    spellCheck: false,
    autoComplete: "off",
    style: {
      width: "100%",
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 8,
      fontFamily: T.mono,
      fontSize: 13,
      minHeight: 44
    }
  }), ttl === 0 && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.danger,
      marginTop: 6,
      lineHeight: 1.4
    }
  }, L.confirm_expired), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8,
      marginTop: 14
    }
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => {
      closeModal();
      onResolve(false);
    },
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto",
      padding: "0 18px"
    }
  }, L.cancel), /*#__PURE__*/React.createElement("button", {
    type: "submit",
    disabled: !ok,
    onClick: onSubmit,
    style: {
      ...btn(T, "danger"),
      flex: 1,
      opacity: ok ? 1 : 0.6,
      cursor: ok ? "pointer" : "not-allowed"
    }
  }, L.ok)));
}
function typedConfirm(T, L, expected, description, initialTtl = 60) {
  return new Promise(res => {
    let settled = false;
    const finish = v => {
      if (!settled) {
        settled = true;
        res(Boolean(v));
      }
    };
    openModal(/*#__PURE__*/React.createElement(TypedConfirm, {
      T: T,
      L: L,
      expected: expected,
      description: description,
      initialTtl: initialTtl,
      onResolve: finish
    }), () => finish(false));
  });
}

/* ─────────── HOME ─────────── */
function HomeScreen({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [data, setData] = useState({
    status: null,
    clients: null,
    clientsErr: null,
    err: null,
    loaded: false
  });
  const [reloadKey, setReloadKey] = useState(0);
  const reload = () => {
    setData({
      status: null,
      clients: null,
      clientsErr: null,
      err: null,
      loaded: false
    });
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [statusRes, clientsRes] = await Promise.allSettled([rpc("system.status", {}), rpc("client.list", {})]);
      if (cancelled) return;
      const statusErr = statusRes.status === "rejected" ? statusRes.reason : null;
      const clientsErr = clientsRes.status === "rejected" ? clientsRes.reason : null;
      if (statusErr && isAuthError(statusErr)) {
        setData({
          status: null,
          clients: null,
          clientsErr: null,
          err: statusErr,
          loaded: true
        });
        return;
      }
      if (clientsErr && isAuthError(clientsErr)) {
        setData({
          status: null,
          clients: null,
          clientsErr: null,
          err: clientsErr,
          loaded: true
        });
        return;
      }
      if (statusErr) {
        setData({
          status: null,
          clients: null,
          clientsErr: null,
          err: statusErr,
          loaded: true
        });
        return;
      }
      const s = statusRes.value;
      const c = clientsErr ? null : clientsRes.value || [];
      if (c) {
        window.CONTENT.clients = c;
        window.CONTENT.clientsActive = c.filter(x => x.enabled && x.online).length;
        window.CONTENT.clientsTotal = c.length;
      }
      window.CONTENT.mode = s ? s.mode : "lite";
      setData({
        status: s,
        clients: c,
        clientsErr: clientsErr,
        err: null,
        loaded: true
      });
    })();
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  if (data.err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: data.err,
    onRetry: reload,
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!data.loaded) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const s = data.status || {
    mode: "—",
    transport: null,
    xui_active: false,
    xray_active: false,
    version: "—"
  };
  const cs = data.clients || [];
  const hasClients = data.clients !== null && !data.clientsErr;
  const isOn = s.xui_active && s.xray_active;
  // Online count is c.online from 3X-UI, not c.enabled.
  const enabled = cs.filter(c => c.enabled).length;
  const online = cs.filter(c => c.enabled && c.online).length;
  const modeLabel = s.mode === "pro" ? "Pro" : s.mode === "lite" ? "Lite" : s.mode || "—";
  const homeSub = s.transport ? `${modeLabel} · ${s.transport}` : modeLabel;
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.appName || "goVLESS",
    sub: homeSub,
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "6px 16px calc(24px + env(safe-area-inset-bottom))",
      display: "flex",
      flexDirection: "column",
      gap: 12
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.isDark ? "linear-gradient(160deg,#1b2030,#171a26)" : T.card,
      borderRadius: 22,
      padding: "20px 18px",
      boxShadow: T.shadow,
      border: T.isDark ? `1px solid ${T.border}` : "none"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: isOn ? "ok" : "warn"
  }, isOn ? L.shield_on : L.vpn_off), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: reload,
    title: L.refresh,
    "aria-label": L.refresh,
    style: {
      width: 40,
      height: 40,
      flexShrink: 0,
      borderRadius: 10,
      border: `1px solid ${T.border}`,
      background: T.card2,
      color: T.ink2,
      fontSize: 16,
      cursor: "pointer",
      display: "flex",
      alignItems: "center",
      justifyContent: "center"
    }
  }, "\u21BB")), /*#__PURE__*/React.createElement("h1", {
    style: {
      fontSize: 22,
      fontWeight: 700,
      margin: "12px 0 6px",
      letterSpacing: "-0.4px",
      color: T.ink,
      lineHeight: 1.15
    }
  }, "VPN ", /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.accent
    }
  }, isOn ? L.state_on : L.state_off), "."), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12.5,
      color: T.ink3
    }
  }, s.mode === "lite" ? L.cf_tunnel : L.nginx_le, hasClients ? ` · ${fmtRuCount(enabled, "клиент", "клиента", "клиентов", "client", "clients", activeLang)}` : ""), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 18,
      marginTop: 18,
      paddingTop: 16,
      borderTop: `1px solid ${T.isDark ? T.hair : "#e6efea"}`
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 20,
      fontWeight: 700,
      letterSpacing: "-0.3px",
      fontVariantNumeric: "tabular-nums",
      color: T.ink
    }
  }, hasClients ? `${online} / ${enabled}` : "—"), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      marginTop: 2
    }
  }, L.clients_online)), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 20,
      fontWeight: 700,
      letterSpacing: "-0.3px",
      fontVariantNumeric: "tabular-nums",
      color: T.ink
    }
  }, "v", s.version || "—"), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      marginTop: 2
    }
  }, "goVLESS")))), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "1fr 2fr",
      gap: 10
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/clients?add=1"),
    style: {
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      gap: 8,
      padding: "14px 6px",
      background: T.accent,
      color: T.primaryInk,
      border: "none",
      borderRadius: 14,
      fontFamily: T.font,
      fontSize: 12.5,
      fontWeight: 600,
      cursor: "pointer",
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("svg", {
    viewBox: "0 0 24 24",
    width: "22",
    height: "22",
    fill: "none",
    stroke: T.primaryInk,
    strokeWidth: "2",
    strokeLinecap: "round"
  }, /*#__PURE__*/React.createElement("path", {
    d: "M12 5v14M5 12h14"
  })), L.add), /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/clients"),
    style: {
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      gap: 8,
      padding: "14px 6px",
      background: T.card,
      color: T.ink,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      fontFamily: T.font,
      fontSize: 12.5,
      fontWeight: 600,
      cursor: "pointer"
    }
  }, /*#__PURE__*/React.createElement("svg", {
    viewBox: "0 0 24 24",
    width: "22",
    height: "22",
    fill: "none",
    stroke: T.accent,
    strokeWidth: "1.7",
    strokeLinecap: "round",
    strokeLinejoin: "round"
  }, /*#__PURE__*/React.createElement("circle", {
    cx: "8",
    cy: "15",
    r: "4"
  }), /*#__PURE__*/React.createElement("path", {
    d: "M10.85 12.15L19 4M15 8l3 3M14 9l3 3"
  })), L.keys_tile)), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      justifyContent: "space-between",
      alignItems: "center",
      padding: "0 4px"
    }
  }, /*#__PURE__*/React.createElement("h2", {
    style: {
      margin: 0,
      fontSize: 13,
      fontWeight: 600,
      color: T.ink3,
      textTransform: "uppercase",
      letterSpacing: "0.06em"
    }
  }, L.clients), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => navigate("#/clients"),
    style: {
      minHeight: 40,
      padding: "0 10px",
      marginRight: -6,
      background: "transparent",
      border: 0,
      borderRadius: 8,
      fontSize: 13,
      color: T.accent2,
      fontWeight: 600,
      cursor: "pointer"
    }
  }, L.all_n, hasClients ? ` (${cs.length})` : "")), data.clientsErr ? /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 18,
      padding: "16px 14px",
      textAlign: "center",
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13.5,
      fontWeight: 600,
      color: T.danger,
      marginBottom: 4
    }
  }, "\u26A0 ", L.clients_load_err), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginBottom: 12,
      wordBreak: "break-word"
    }
  }, data.clientsErr.message || String(data.clientsErr)), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: reload,
    style: {
      ...btn(T, "secondary"),
      padding: "0 20px"
    }
  }, L.retry_now)) : cs.length === 0 ? /*#__PURE__*/React.createElement("div", {
    style: {
      textAlign: "center",
      color: T.ink3,
      padding: "32px 12px",
      fontSize: 13
    }
  }, L.empty) : /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      borderRadius: 22,
      padding: "6px 0",
      boxShadow: T.shadow,
      border: T.isDark ? `1px solid ${T.border}` : "none"
    }
  }, cs.slice(0, 5).map((c, i) => /*#__PURE__*/React.createElement("div", {
    key: `${c.inbound_id || 0}:${c.uuid}`,
    onClick: () => navigate("#/clients/" + c.uuid + (c.inbound_id ? "?inbound_id=" + encodeURIComponent(c.inbound_id) : "")),
    style: {
      display: "flex",
      alignItems: "center",
      gap: 12,
      padding: "11px 18px",
      cursor: "pointer",
      borderTop: i > 0 ? `1px solid ${T.hair}` : "none"
    }
  }, /*#__PURE__*/React.createElement(Avatar, {
    T: T,
    name: c.name,
    hue: hueFor(c.name)
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 14,
      fontWeight: 600,
      color: T.ink,
      whiteSpace: "nowrap",
      overflow: "hidden",
      textOverflow: "ellipsis"
    }
  }, c.name), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11.5,
      color: T.ink3,
      marginTop: 2,
      fontFamily: T.mono
    }
  }, formatBytes(c.traffic_used), " \xB7 ", formatClientExpiry(c.expiry_ts, L, true))), /*#__PURE__*/React.createElement("div", {
    style: {
      width: 8,
      height: 8,
      borderRadius: "50%",
      background: c.enabled && c.online ? T.accent : c.enabled ? T.switchOff : T.danger,
      boxShadow: c.enabled && c.online ? `0 0 6px ${T.accent}` : "none"
    }
  })))), /*#__PURE__*/React.createElement("div", {
    style: {
      marginTop: 16
    }
  }, /*#__PURE__*/React.createElement("h2", {
    style: {
      margin: "0 4px 8px",
      fontSize: 13,
      fontWeight: 600,
      color: T.ink3,
      textTransform: "uppercase",
      letterSpacing: "0.06em"
    }
  }, L.menu), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)",
      gap: 10
    }
  }, [[L.inbounds, "#/inbounds"], [L.tls_title, "#/tls"], [L.site_template, "#/site"], [L.system, "#/system"], [L.panel_access, "#/panel"], [L.repair, "#/repair"], [L.backups, "#/backup"], [L.notifications, "#/notifications"], [L.admins, "#/admins"], [L.settings, "#/settings"], [L.about, "#/about"], [L.disclaimer, "#/disclaimer"]].map(([label, h]) => {
    const isProOnly = s.mode === "lite" && (h === "#/tls" || h === "#/site");
    return /*#__PURE__*/React.createElement("button", {
      key: h,
      onClick: () => navigate(h),
      style: {
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: 4,
        minHeight: 56,
        minWidth: 0,
        padding: "10px 8px",
        background: T.card,
        color: T.ink,
        border: `1px solid ${T.border}`,
        borderRadius: 14,
        fontFamily: T.font,
        fontSize: 13,
        fontWeight: 600,
        cursor: "pointer",
        boxShadow: T.shadow,
        opacity: isProOnly ? 0.72 : 1,
        textAlign: "center"
      }
    }, /*#__PURE__*/React.createElement("span", {
      style: {
        maxWidth: "100%",
        overflow: "hidden",
        textOverflow: "ellipsis"
      }
    }, label), isProOnly && /*#__PURE__*/React.createElement("span", {
      style: {
        fontSize: 10,
        fontWeight: 700,
        letterSpacing: "0.05em",
        padding: "1px 6px",
        borderRadius: 999,
        background: T.warnSoft,
        color: T.warn
      }
    }, L.pro_only_badge));
  })))));
}

/* ─────────── CLIENTS LIST ─────────── */
function ClientsListScreen({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [cs, setCs] = useState(null);
  const [err, setErr] = useState(null);
  const [filter, setFilter] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const reload = () => {
    setErr(null);
    setCs(null);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    let cancelled = false;
    rpc("client.list", {}).then(res => {
      if (!cancelled) setCs(res);
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  useEffect(() => {
    if (window.location.hash.indexOf("add=1") !== -1) {
      try {
        window.history.replaceState(null, "", "#/clients");
      } catch (e) {}
      openAddClient(T, L, navigate);
    }
  }, []);
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const f = (cs || []).filter(c => !filter || c.name.toLowerCase().includes(filter.toLowerCase()));
  const activeCount = cs ? cs.filter(c => c.enabled).length : 0;
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.clients,
    sub: cs ? fmtRuCount(activeCount, "активный", "активных", "активных", "active", "active", activeLang) : "",
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "6px 16px calc(84px + env(safe-area-inset-bottom))",
      display: "flex",
      flexDirection: "column",
      gap: 10
    }
  }, /*#__PURE__*/React.createElement("input", {
    value: filter,
    onChange: e => setFilter(e.target.value),
    placeholder: L.search,
    style: {
      width: "100%",
      background: T.card,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 14px",
      borderRadius: 14,
      fontSize: 14,
      minHeight: 44,
      fontFamily: T.font
    }
  }), cs === null ? /*#__PURE__*/React.createElement(ClientsSkeleton, {
    T: T
  }) : f.length === 0 ? cs.length === 0 ? /*#__PURE__*/React.createElement(EmptyState, {
    T: T,
    icon: "\uD83D\uDC65",
    title: L.empty,
    sub: L.empty_hint,
    actionLabel: L.add,
    onAction: () => openAddClient(T, L, navigate)
  }) : /*#__PURE__*/React.createElement(EmptyState, {
    T: T,
    icon: "\uD83D\uDD0D",
    title: L.no_results,
    sub: `${L.search_no_match.replace("{q}", filter)}`
  }) : /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      borderRadius: 22,
      padding: "6px 0",
      boxShadow: T.shadow,
      border: T.isDark ? `1px solid ${T.border}` : "none"
    }
  }, f.map((c, i) => /*#__PURE__*/React.createElement("div", {
    key: `${c.inbound_id || 0}:${c.uuid}`,
    onClick: () => navigate("#/clients/" + c.uuid + (c.inbound_id ? "?inbound_id=" + encodeURIComponent(c.inbound_id) : "")),
    style: {
      display: "flex",
      alignItems: "center",
      gap: 12,
      padding: "11px 18px",
      cursor: "pointer",
      borderTop: i > 0 ? `1px solid ${T.hair}` : "none"
    }
  }, /*#__PURE__*/React.createElement(Avatar, {
    T: T,
    name: c.name,
    hue: hueFor(c.name)
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 14,
      fontWeight: 600,
      color: T.ink,
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap"
    }
  }, c.name), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11.5,
      color: T.ink3,
      marginTop: 2,
      fontFamily: T.mono
    }
  }, formatBytes(c.traffic_used), " \xB7 ", formatClientExpiry(c.expiry_ts, L, true))), /*#__PURE__*/React.createElement("div", {
    style: {
      width: 8,
      height: 8,
      borderRadius: "50%",
      background: c.enabled && c.online ? T.accent : c.enabled ? T.switchOff : T.danger,
      boxShadow: c.enabled && c.online ? `0 0 6px ${T.accent}` : "none"
    }
  }))))), cs && cs.length > 0 && /*#__PURE__*/React.createElement("button", {
    onClick: () => openAddClient(T, L, navigate),
    style: {
      position: "fixed",
      bottom: "calc(16px + env(safe-area-inset-bottom))",
      right: 16,
      minHeight: 48,
      padding: "0 20px",
      borderRadius: 999,
      background: T.accent,
      color: T.primaryInk,
      border: 0,
      fontFamily: T.font,
      fontSize: 14,
      fontWeight: 600,
      cursor: "pointer",
      boxShadow: T.isDark ? "0 8px 24px rgba(110,224,166,0.20)" : "0 8px 24px rgba(51,122,80,0.25)",
      zIndex: 50
    }
  }, L.add));
}

/* ─────────── CLIENT CARD ─────────── */
function ClientCardScreen({
  T,
  L,
  lang,
  uuid,
  inboundId,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [cl, setCl] = useState(null);
  const [err, setErr] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [actionBusy, setActionBusy] = useState(false);
  const actionBusyRef = useRef(false);
  const qrBusyRef = useRef(false);
  useEffect(() => {
    let cancelled = false;
    setCl(null);
    setErr(null);
    rpc("client.list", {}).then(list => {
      if (cancelled) return;
      const c = inboundId && list.find(x => x.uuid === uuid && String(x.inbound_id) === String(inboundId)) || list.find(x => x.uuid === uuid);
      if (!c) setErr(new Error(L.not_found));else setCl(c);
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [uuid, inboundId, reloadKey]);
  const reload = () => setReloadKey(k => k + 1);
  const onCopy = txt => copyText(txt, L);
  const onShowQR = async preferSub => {
    if (qrBusyRef.current) return;
    qrBusyRef.current = true;
    haptic();
    try {
      const qrParams = {
        uuid,
        prefer_subscription: preferSub
      };
      if (cl && cl.inbound_id) qrParams.inbound_id = cl.inbound_id;
      const r = await rpc("client.qr", qrParams);
      const showSubCopy = r.kind !== "subscription" && r.sub_url;
      openModal(/*#__PURE__*/React.createElement(QRModal, {
        T: T,
        L: L,
        qr: r,
        onCopyLink: () => onCopy(r.link),
        onCopySub: showSubCopy ? () => onCopy(r.sub_url) : null
      }));
    } catch (e) {
      toast(L.err + e.message, "err");
    } finally {
      qrBusyRef.current = false;
    }
  };
  const runIssuedConfirm = async (method, description, onOk) => {
    if (actionBusyRef.current) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      try {
        await rpc(method, {
          uuid
        });
        onOk();
      } catch (e) {
        if (!(e.code === 412 && e.detail && e.detail.confirm)) {
          toast(L.err + e.message, "err");
          return;
        }
        const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, description, activeLang), e.detail.ttl);
        if (!ok) {
          toast(L.cancelled, "warn");
          return;
        }
        try {
          await rpc(method, {
            uuid,
            confirm: e.detail.confirm,
            confirm_token: e.detail.confirm_token
          });
          onOk();
        } catch (ee) {
          toast(L.err + ee.message, "err");
        }
      }
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };
  const onToggle = async () => {
    if (actionBusyRef.current) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      const method = cl.enabled ? "client.disable" : "client.enable";
      try {
        await rpc(method, {
          uuid
        });
        toast(cl.enabled ? L.disabled : L.enabled, "ok");
        reload();
      } catch (e) {
        if (e.code === 412 && e.detail && e.detail.confirm) {
          const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, L.confirm_q, activeLang), e.detail.ttl);
          if (!ok) {
            toast(L.cancelled, "warn");
            return;
          }
          try {
            await rpc(method, {
              uuid,
              confirm: e.detail.confirm,
              confirm_token: e.detail.confirm_token
            });
            toast(L.done, "ok");
            reload();
          } catch (ee) {
            toast(L.err + ee.message, "err");
          }
        } else toast(L.err + e.message, "err");
      }
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };
  const onDelete = async () => {
    await runIssuedConfirm("client.delete", L.confirm_delete_fmt.replace("{n}", cl.name), () => {
      toast(L.deleted, "ok");
      navigate("#/clients", {
        replace: true
      });
    });
  };
  const onReset = async () => {
    await runIssuedConfirm("client.reset_traffic", L.confirm_reset_fmt.replace("{n}", cl.name), () => {
      toast(L.reset_done, "ok");
      reload();
    });
  };
  const onRotateSub = async () => {
    await runIssuedConfirm("subscription.rotate", L.confirm_rotate_sub_fmt.replace("{n}", cl.name), () => {
      toast(L.rotated, "ok");
      reload();
    });
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/clients"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!cl) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/clients"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const card = children => /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 18,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, children);
  const actBtnStyle = {
    minWidth: 0,
    whiteSpace: "normal",
    lineHeight: 1.2,
    padding: "6px 10px"
  };
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: cl.name,
    sub: cl.uuid.slice(0, 8) + "…",
    onBack: () => navigate("#/clients"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, card(/*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      alignItems: "center",
      gap: 14,
      marginBottom: 14
    }
  }, /*#__PURE__*/React.createElement(Avatar, {
    T: T,
    name: cl.name,
    hue: hueFor(cl.name),
    size: 56
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 16,
      fontWeight: 700,
      color: T.ink,
      letterSpacing: "-0.2px",
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap"
    }
  }, cl.name), /*#__PURE__*/React.createElement("div", {
    style: {
      marginTop: 6
    }
  }, /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: cl.enabled ? "ok" : "warn"
  }, cl.enabled ? L.is_on : L.is_off, cl.online ? ` · ${L.online_lc}` : "")))), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "max-content 1fr",
      gap: "8px 14px",
      fontSize: 13
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.traffic), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      fontFamily: T.mono,
      fontSize: 12
    }
  }, formatBytes(cl.traffic_used), " ", cl.traffic_limit ? "/ " + formatBytes(cl.traffic_limit) : "/ ∞"), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.expires), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      fontFamily: T.mono,
      fontSize: 12
    }
  }, formatClientExpiry(cl.expiry_ts, L, false)), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.uuid_label), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      fontFamily: T.mono,
      fontSize: 11,
      wordBreak: "break-all"
    }
  }, cl.uuid)))), cl.sub_url && card(/*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 8px",
      color: T.ink
    }
  }, L.subscr), /*#__PURE__*/React.createElement("div", {
    onClick: () => onCopy(cl.sub_url),
    style: linkBlock(T)
  }, cl.sub_url), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexWrap: "wrap",
      gap: 8,
      marginTop: 8
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: () => onCopy(cl.sub_url),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 88px",
      minWidth: 0
    }
  }, L.copy), /*#__PURE__*/React.createElement("button", {
    onClick: () => onShowQR(true),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 70px",
      minWidth: 0
    }
  }, L.qr), /*#__PURE__*/React.createElement("button", {
    onClick: onRotateSub,
    disabled: actionBusy,
    style: {
      ...btn(T, "warn"),
      flex: "1 1 96px",
      minWidth: 0,
      opacity: actionBusy ? 0.6 : 1
    }
  }, L.rotate)))), cl.link && card(/*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 8px",
      color: T.ink
    }
  }, L.vless), /*#__PURE__*/React.createElement("div", {
    onClick: () => onCopy(cl.link),
    style: linkBlock(T)
  }, cl.link), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexWrap: "wrap",
      gap: 8,
      marginTop: 8
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: () => onCopy(cl.link),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 100px",
      minWidth: 0
    }
  }, L.copy), /*#__PURE__*/React.createElement("button", {
    onClick: () => onShowQR(false),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 70px",
      minWidth: 0
    }
  }, L.qr)))), card(/*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.actions), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: onToggle,
    disabled: actionBusy,
    style: {
      ...btn(T, cl.enabled ? "warn" : "ok"),
      ...actBtnStyle,
      opacity: actionBusy ? 0.6 : 1
    }
  }, cl.enabled ? L.btn_disable : L.btn_enable), /*#__PURE__*/React.createElement("button", {
    disabled: actionBusy,
    onClick: () => openModal(/*#__PURE__*/React.createElement(EditFieldModal, {
      T: T,
      L: L,
      lang: activeLang,
      kind: "limit",
      client: cl,
      onSave: reload
    })),
    style: {
      ...btn(T, "secondary"),
      ...actBtnStyle,
      opacity: actionBusy ? 0.6 : 1
    }
  }, L.btn_limit), /*#__PURE__*/React.createElement("button", {
    disabled: actionBusy,
    onClick: () => openModal(/*#__PURE__*/React.createElement(EditFieldModal, {
      T: T,
      L: L,
      lang: activeLang,
      kind: "expiry",
      client: cl,
      onSave: reload
    })),
    style: {
      ...btn(T, "secondary"),
      ...actBtnStyle,
      opacity: actionBusy ? 0.6 : 1
    }
  }, L.btn_expiry), /*#__PURE__*/React.createElement("button", {
    onClick: onReset,
    disabled: actionBusy,
    style: {
      ...btn(T, "warn"),
      ...actBtnStyle,
      opacity: actionBusy ? 0.6 : 1
    }
  }, L.btn_reset), /*#__PURE__*/React.createElement("button", {
    disabled: actionBusy,
    onClick: () => openModal(/*#__PURE__*/React.createElement(EditFieldModal, {
      T: T,
      L: L,
      lang: activeLang,
      kind: "name",
      client: cl,
      onSave: reload
    })),
    style: {
      ...btn(T, "secondary"),
      ...actBtnStyle,
      opacity: actionBusy ? 0.6 : 1
    }
  }, L.btn_rename), /*#__PURE__*/React.createElement("button", {
    onClick: onDelete,
    disabled: actionBusy,
    style: {
      ...btn(T, "danger"),
      ...actBtnStyle,
      opacity: actionBusy ? 0.6 : 1
    }
  }, L.btn_delete))))));
}
function QRModal({
  T,
  L,
  qr,
  onCopyLink,
  onCopySub
}) {
  return /*#__PURE__*/React.createElement("div", {
    style: {
      width: "100%",
      maxWidth: 480,
      maxHeight: "min(85vh, 100%)",
      overflowY: "auto",
      WebkitOverflowScrolling: "touch",
      background: T.card,
      color: T.ink,
      border: `1px solid ${T.border}`,
      borderRadius: 16,
      padding: 18,
      boxShadow: "0 -12px 40px rgba(0,0,0,0.45)",
      animation: "slidein 220ms cubic-bezier(0.32,0.72,0,1)"
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 16,
      margin: "0 0 10px",
      color: T.ink
    }
  }, qr.kind === "subscription" ? L.qr_sub : L.qr_vless), qr.qr_svg ? /*#__PURE__*/React.createElement("div", {
    className: "qr-svg",
    style: {
      width: "min(78vw, 320px)",
      maxWidth: "100%",
      margin: "6px auto",
      background: "#fff",
      borderRadius: 10,
      padding: 12,
      boxShadow: "0 2px 10px rgba(0,0,0,0.2)"
    },
    dangerouslySetInnerHTML: {
      __html: qr.qr_svg
    }
  }) : /*#__PURE__*/React.createElement("pre", {
    style: {
      fontFamily: T.mono,
      fontSize: 6,
      lineHeight: "6px",
      whiteSpace: "pre",
      background: "#fff",
      color: "#000",
      padding: 12,
      borderRadius: 10,
      margin: "6px auto",
      width: "max-content",
      maxWidth: "100%",
      overflowX: "auto"
    }
  }, qr.qr_text || L.qr_unavail), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexWrap: "wrap",
      gap: 8,
      marginTop: 14
    }
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: onCopyLink,
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 120px"
    }
  }, qr.kind === "subscription" ? L.copy_sub : L.copy_key), qr.kind !== "subscription" && onCopySub && /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: onCopySub,
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 120px"
    }
  }, L.copy_sub), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: closeModal,
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto",
      padding: "0 18px"
    }
  }, L.cancel)));
}
function LoadingPane({
  T,
  L,
  onBack,
  themePref,
  onThemeClick,
  embedded
}) {
  const spinner = /*#__PURE__*/React.createElement("div", {
    style: {
      width: 28,
      height: 28,
      borderRadius: "50%",
      border: `3px solid ${T.bgSoft}`,
      borderTopColor: T.accent,
      animation: "spin 800ms linear infinite"
    }
  });
  if (embedded) return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      justifyContent: "center",
      padding: 40
    }
  }, spinner);
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, (onBack !== undefined || themePref) && /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: "goVLESS",
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      display: "flex",
      alignItems: "center",
      justifyContent: "center"
    }
  }, spinner));
}
function ErrorPane({
  T,
  L,
  error,
  onRetry,
  onBack,
  themePref,
  onThemeClick
}) {
  const is401 = error && error.code === 401;
  const is403 = error && error.code === 403;
  // Fatal auth dead-end (401/HMAC): don't strand the user in a Mini App with
  // no way out — close it after a short delay so they return to Telegram.
  useEffect(() => {
    if (!is401 || !(TG && TG.close)) return;
    const t = setTimeout(() => {
      try {
        TG.close();
      } catch (e) {}
    }, 2500);
    return () => clearTimeout(t);
  }, [is401]);
  const icon = is401 ? "🔒" : is403 ? "🚫" : "⚠";
  const heading = is401 ? L.rpc_unavailable : is403 ? L.access_denied : L.err.trim();
  const detail = is401 ? L.rpc_unavail_hint : is403 ? L.access_denied_hint : error?.message || String(error);
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: "goVLESS",
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      padding: 24,
      textAlign: "center"
    }
  }, /*#__PURE__*/React.createElement("div", null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 32,
      marginBottom: 8
    }
  }, icon), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 15,
      fontWeight: 600,
      color: T.ink,
      marginBottom: 6
    }
  }, heading), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      color: T.ink3,
      lineHeight: 1.45,
      maxWidth: 280,
      margin: "0 auto"
    }
  }, detail), !is401 && !is403 && onRetry && /*#__PURE__*/React.createElement("button", {
    onClick: onRetry,
    style: {
      ...btn(T, "ok"),
      marginTop: 16,
      padding: "0 22px"
    }
  }, L.retry_now))));
}
function LoadErrorView({
  T,
  L,
  error,
  onRetry,
  onBack,
  themePref,
  onThemeClick
}) {
  if (!isAuthError(error) && isTransientError(error)) {
    return /*#__PURE__*/React.createElement(ErrorTimeoutPane, {
      T: T,
      L: L,
      error: error,
      onRetry: onRetry,
      onBack: onBack,
      themePref: themePref,
      onThemeClick: onThemeClick
    });
  }
  return /*#__PURE__*/React.createElement(ErrorPane, {
    T: T,
    L: L,
    error: error,
    onRetry: onRetry,
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  });
}

/* ─────────── SETTINGS (theme + language) ─────────── */
function SettingsScreen({
  T,
  L,
  themePref,
  onThemeClick,
  onSetTheme,
  navigate,
  langPref,
  onLangChange
}) {
  const [lang, setLang] = useState(langPref);
  const [pref, setPref] = useState(themePref);
  const navTimerRef = useRef(null);
  useEffect(() => {
    setPref(themePref);
  }, [themePref]);
  useEffect(() => {
    setLang(langPref);
  }, [langPref]);
  useEffect(() => () => {
    if (navTimerRef.current) clearTimeout(navTimerRef.current);
  }, []);
  const apply = () => {
    const langChanged = lang !== langPref;
    if (pref !== themePref && typeof onSetTheme === "function") onSetTheme(pref);
    if (langChanged && typeof onLangChange === "function") onLangChange(lang);
    const nextL = STR[lang] || L;
    toast(nextL.applied, "ok");
    if (navTimerRef.current) clearTimeout(navTimerRef.current);
    navTimerRef.current = setTimeout(() => navigate("#/", {
      replace: true
    }), 300);
  };
  const radio = (val, currentVal, onPick, labelText, sub) => /*#__PURE__*/React.createElement("button", {
    onClick: () => onPick(val),
    style: {
      display: "flex",
      alignItems: "center",
      gap: 10,
      padding: "12px 14px",
      background: currentVal === val ? T.isDark ? "rgba(110,224,166,0.10)" : "#f3f0e6" : "transparent",
      border: 0,
      width: "100%",
      textAlign: "left",
      borderRadius: 9,
      color: T.ink,
      fontFamily: T.font,
      cursor: "pointer"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      width: 22,
      height: 22,
      borderRadius: 11,
      border: `1.5px solid ${currentVal === val ? T.accent : T.border}`,
      background: currentVal === val ? T.accent : "transparent",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      flexShrink: 0
    }
  }, currentVal === val && /*#__PURE__*/React.createElement("svg", {
    width: "11",
    height: "11",
    viewBox: "0 0 12 12",
    fill: "none",
    stroke: T.primaryInk,
    strokeWidth: "2.2",
    strokeLinecap: "round"
  }, /*#__PURE__*/React.createElement("path", {
    d: "M2.5 6.5L5 9l4.5-5.5"
  }))), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 14,
      fontWeight: 600,
      color: T.ink
    }
  }, labelText), sub && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11.5,
      color: T.ink3,
      marginTop: 2
    }
  }, sub)));
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.settings,
    sub: L.theme_and_lang,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 16px 24px",
      display: "flex",
      flexDirection: "column",
      gap: 18
    }
  }, /*#__PURE__*/React.createElement("div", null, /*#__PURE__*/React.createElement("h2", {
    style: {
      margin: "0 4px 8px",
      fontSize: 11,
      fontWeight: 600,
      color: T.ink3,
      textTransform: "uppercase",
      letterSpacing: "0.06em"
    }
  }, L.lang_section), /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 6,
      display: "flex",
      flexDirection: "column",
      gap: 2
    }
  }, radio("ru", lang, setLang, L.lang_ru, "RU"), radio("en", lang, setLang, "English", "EN")), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11.5,
      color: T.ink3,
      padding: "6px 4px 0"
    }
  }, L.apply_hint)), /*#__PURE__*/React.createElement("div", null, /*#__PURE__*/React.createElement("h2", {
    style: {
      margin: "0 4px 8px",
      fontSize: 11,
      fontWeight: 600,
      color: T.ink3,
      textTransform: "uppercase",
      letterSpacing: "0.06em"
    }
  }, L.theme_label), /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 6,
      display: "flex",
      flexDirection: "column",
      gap: 2
    }
  }, radio("system", pref, setPref, L.theme_system, L.theme_sys_hint), radio("light", pref, setPref, L.theme_light, "L5 Pastel Mint"), radio("dark", pref, setPref, L.theme_dark, "D2 Midnight Slate")))), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: "0 0 auto",
      padding: "10px 16px calc(14px + env(safe-area-inset-bottom))",
      borderTop: `1px solid ${T.hair}`,
      background: T.chromeBg,
      display: "flex",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/"),
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto",
      padding: "0 18px"
    }
  }, L.cancel), /*#__PURE__*/React.createElement("button", {
    onClick: apply,
    style: {
      ...btn(T, "ok"),
      flex: 1
    }
  }, L.btn_apply)));
}

/* ─────────── SYSTEM (real RPC) ─────────── */
function SystemScreenReal({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [status, setStatus] = useState(null);
  const [tunnel, setTunnel] = useState(null);
  const [audit, setAudit] = useState([]);
  const [err, setErr] = useState(null);
  const [loaded, setLoaded] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [restartBusy, setRestartBusy] = useState(false);
  const restartBusyRef = useRef(false);
  const mountedRef = useRef(true);
  const restartTimerRef = useRef(null);
  const reload = () => {
    setErr(null);
    setLoaded(false);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (restartTimerRef.current) {
        clearTimeout(restartTimerRef.current);
        restartTimerRef.current = null;
      }
    };
  }, []);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      let s = null;
      try {
        s = await rpc("system.status", {});
      } catch (e) {
        if (!cancelled) {
          setErr(e);
          setLoaded(true);
        }
        return;
      }
      if (cancelled) return;
      setStatus(s);
      const [tunRes, audRes] = await Promise.allSettled([rpc("tunnel.url_get", {}), rpc("audit.tail", {
        limit: 10
      })]);
      if (cancelled) return;
      if (tunRes.status === "fulfilled") setTunnel(tunRes.value);
      if (audRes.status === "fulfilled") setAudit(audRes.value || []);
      setLoaded(true);
    })();
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!loaded) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const s = status || {};
  const row = (k, v) => /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "max-content 1fr",
      gap: "8px 14px",
      padding: "6px 0",
      fontSize: 13,
      borderBottom: `1px solid ${T.hair}`
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, k), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right",
      fontFamily: T.mono,
      fontSize: 12,
      minWidth: 0,
      overflowWrap: "anywhere"
    }
  }, v));
  const dot = (on, muted) => /*#__PURE__*/React.createElement("span", {
    style: {
      display: "inline-block",
      width: 8,
      height: 8,
      borderRadius: "50%",
      background: on ? T.accent : muted ? T.switchOff : T.danger,
      boxShadow: on ? `0 0 6px ${T.accent}` : "none",
      marginRight: 6
    }
  });
  const actBtnStyle = {
    minWidth: 0,
    whiteSpace: "normal",
    lineHeight: 1.2,
    padding: "6px 10px"
  };
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.system,
    sub: `v${s.version || "—"}`,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.services), row(/*#__PURE__*/React.createElement(React.Fragment, null, dot(s.xui_active), "x-ui"), s.xui_active ? L.svc_active : L.svc_inactive), row(/*#__PURE__*/React.createElement(React.Fragment, null, dot(s.xray_active), "xray"), s.xray_active ? L.svc_active : L.svc_inactive), row(/*#__PURE__*/React.createElement(React.Fragment, null, dot(s.nginx_active, s.mode === "lite"), "nginx"), s.nginx_active ? L.svc_active : s.mode === "lite" ? L.svc_inactive_lite : L.svc_inactive), row(L.mode, s.mode || "—"), row(L.transport, s.transport || "—"), s.mode === "pro" && s.tls_version && row(L.tls_title, s.tls_version)), /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.version), row("goVLESS", "v" + (s.version || "—")), row("3X-UI / Xray", (s.xui_version || "—") + " / " + (s.xray_version || "—"))), tunnel && /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.tunnel), /*#__PURE__*/React.createElement("div", {
    style: {
      marginBottom: 8
    }
  }, /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: tunnel.url ? "ok" : "warn"
  }, tunnel.source === "pro" ? "Pro · nginx" : tunnel.source === "quick" ? `${s.mode === "pro" ? "Pro" : "Lite"} · Cloudflare Quick` : tunnel.source === "named" ? `${s.mode === "pro" ? "Pro" : "Lite"} · Named` : L.not_active)), tunnel.url && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      fontFamily: T.mono,
      wordBreak: "break-all"
    }
  }, (() => {
    try {
      return new URL(tunnel.url).host;
    } catch (e) {
      return tunnel.url;
    }
  })())), /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.actions), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)",
      gap: 8,
      marginBottom: 6
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/repair"),
    style: {
      ...btn(T, "secondary"),
      ...actBtnStyle
    }
  }, "\u21BB ", L.repair), /*#__PURE__*/React.createElement("button", {
    disabled: restartBusy,
    onClick: async () => {
      if (restartBusyRef.current) return;
      restartBusyRef.current = true;
      setRestartBusy(true);
      try {
        try {
          await rpc("system.restart", {});
          toast(L.restart_2s, "ok");
          restartTimerRef.current = setTimeout(() => {
            if (mountedRef.current) window.location.reload();
          }, 8000);
        } catch (e) {
          if (e.code === 412 && e.detail && e.detail.confirm) {
            const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, L.restart_q, activeLang), e.detail.ttl);
            if (!ok) {
              toast(L.cancelled, "warn");
              return;
            }
            try {
              await rpc("system.restart", {
                confirm: e.detail.confirm,
                confirm_token: e.detail.confirm_token
              });
              toast(L.restart_2s, "ok");
              restartTimerRef.current = setTimeout(() => {
                if (mountedRef.current) window.location.reload();
              }, 8000);
            } catch (ee) {
              toast(L.err + ee.message, "err");
            }
          } else toast(L.err + e.message, "err");
        }
      } finally {
        restartBusyRef.current = false;
        if (mountedRef.current) setRestartBusy(false);
      }
    },
    style: {
      ...btn(T, "warn"),
      ...actBtnStyle,
      opacity: restartBusy ? 0.6 : 1
    }
  }, L.restart_all))), /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.recent_actions), audit.length === 0 ? /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3,
      fontSize: 13,
      padding: "8px 0"
    }
  }, L.audit_empty) : audit.map((e, i) => /*#__PURE__*/React.createElement("div", {
    key: i,
    style: {
      display: "flex",
      flexDirection: "column",
      gap: 2,
      padding: "7px 0",
      fontSize: 12,
      borderTop: i > 0 ? `1px solid ${T.hair}` : "none"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      justifyContent: "space-between",
      gap: 8,
      fontFamily: T.mono,
      fontSize: 11,
      color: T.ink3
    }
  }, /*#__PURE__*/React.createElement("span", null, formatTsDateTime(e.ts) || "—"), e.admin_tg != null && /*#__PURE__*/React.createElement("span", null, "tg=", String(e.admin_tg))), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8,
      alignItems: "baseline"
    }
  }, /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.accent2,
      fontWeight: 500
    }
  }, e.action || "—"), /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.ink3,
      flex: 1,
      textAlign: "right",
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap"
    }
  }, e.target || "")))))));
}

/* ─────────── ADMINS (real RPC) ─────────── */
function AdminsScreenReal({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [ids, setIds] = useState(null);
  const [err, setErr] = useState(null);
  const [val, setVal] = useState("");
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [reloadKey, setReloadKey] = useState(0);
  const mountedRef = useRef(true);
  const reload = () => {
    setErr(null);
    setIds(null);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  useEffect(() => {
    let cancelled = false;
    rpc("admin.list", {}).then(res => {
      if (!cancelled) setIds(res);
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  const onInvite = async () => {
    if (busyRef.current) return;
    const tgid = val.trim();
    if (!/^[1-9]\d{0,18}$/.test(tgid)) {
      toast(L.bad_tg_id, "err");
      return;
    }
    busyRef.current = true;
    setBusy(true);
    try {
      await rpc("admin.invite", {
        tg_id: tgid
      });
      toast(L.invited, "ok");
      if (mountedRef.current) {
        setVal("");
        setReloadKey(k => k + 1);
      }
    } catch (e) {
      toast(L.err + e.message, "err");
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(false);
    }
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!ids) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.admins,
    sub: fmtRuCount(ids.length, "активный", "активных", "активных", "active", "active", activeLang),
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.current_admins), ids.length === 0 ? /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3,
      fontSize: 13,
      padding: "12px 0",
      textAlign: "center"
    }
  }, L.nobody) : /*#__PURE__*/React.createElement("ul", {
    style: {
      listStyle: "none",
      padding: 0,
      margin: 0,
      fontSize: 13,
      fontFamily: T.mono
    }
  }, ids.map((id, i) => /*#__PURE__*/React.createElement("li", {
    key: id,
    style: {
      padding: "8px 0",
      borderBottom: i < ids.length - 1 ? `1px solid ${T.hair}` : "none",
      color: T.ink
    }
  }, id)))), /*#__PURE__*/React.createElement("form", {
    noValidate: true,
    onSubmit: e => {
      e.preventDefault();
      onInvite();
    },
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.invite), /*#__PURE__*/React.createElement("input", {
    value: val,
    onChange: e => setVal(e.target.value),
    placeholder: L.tg_id_ph,
    inputMode: "numeric",
    autoCapitalize: "none",
    autoCorrect: "off",
    spellCheck: false,
    style: {
      width: "100%",
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 8,
      fontFamily: T.mono,
      fontSize: 14,
      minHeight: 44,
      marginBottom: 8
    }
  }), /*#__PURE__*/React.createElement("button", {
    type: "submit",
    disabled: busy,
    style: {
      ...btn(T, "ok"),
      width: "100%",
      opacity: busy ? 0.6 : 1
    }
  }, busy ? L.inviting : L.invite), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11.5,
      color: T.ink3,
      padding: "8px 4px 0"
    }
  }, L.tg_id_hint))));
}

/* ─────────── INBOUNDS (real RPC) ─────────── */
function InboundsScreenReal({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [list, setList] = useState(null);
  const [err, setErr] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [toggleBusy, setToggleBusy] = useState(false);
  const toggleBusyRef = useRef(false);
  const mountedRef = useRef(true);
  const reload = () => {
    setErr(null);
    setList(null);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  useEffect(() => {
    let cancelled = false;
    rpc("inbound.list", {}).then(res => {
      if (!cancelled) setList(res);
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  const onToggle = async ib => {
    if (toggleBusyRef.current) return;
    toggleBusyRef.current = true;
    setToggleBusy(true);
    try {
      if (ib.enable) {
        // Disable needs a server-issued DISABLE-INBOUND confirm token:
        // first call returns 412 with the token + expected string, then retry with both.
        try {
          await rpc("inbound.toggle", {
            inbound_id: ib.id,
            enable: false
          });
          toast(L.disabled, "ok");
          if (mountedRef.current) setReloadKey(k => k + 1);
          return;
        } catch (e) {
          if (!(e.code === 412 && e.detail && e.detail.confirm)) {
            toast(L.err + e.message, "err");
            return;
          }
          const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, L.disable_inbound_fmt.replace("{id}", ib.id), activeLang), e.detail.ttl);
          if (!ok) {
            toast(L.cancelled, "warn");
            return;
          }
          try {
            await rpc("inbound.toggle", {
              inbound_id: ib.id,
              enable: false,
              confirm: e.detail.confirm,
              confirm_token: e.detail.confirm_token
            });
            toast(L.disabled, "ok");
            if (mountedRef.current) setReloadKey(k => k + 1);
          } catch (ee) {
            toast(L.err + ee.message, "err");
          }
        }
      } else {
        try {
          await rpc("inbound.toggle", {
            inbound_id: ib.id,
            enable: true
          });
          toast(L.enabled, "ok");
          if (mountedRef.current) setReloadKey(k => k + 1);
        } catch (e) {
          toast(L.err + e.message, "err");
        }
      }
    } finally {
      toggleBusyRef.current = false;
      if (mountedRef.current) setToggleBusy(false);
    }
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!list) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const activeIb = list.filter(ib => ib.enable).length;
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.inbounds,
    sub: fmtRuCount(activeIb, "активный", "активных", "активных", "active", "active", activeLang),
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, list.length === 0 ? /*#__PURE__*/React.createElement("div", {
    style: {
      textAlign: "center",
      color: T.ink3,
      padding: "32px 12px",
      fontSize: 13
    }
  }, L.no_inbounds) : list.map(ib => /*#__PURE__*/React.createElement("div", {
    key: ib.id,
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      gap: 8,
      marginBottom: 10
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: 0,
      color: T.ink,
      flex: 1,
      minWidth: 0,
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap"
    }
  }, ib.remark || L.inbound_num_fmt.replace("{id}", ib.id)), /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: ib.enable ? "ok" : "warn"
  }, ib.enable ? L.is_on : L.is_off)), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "max-content 1fr",
      gap: "6px 14px",
      fontSize: 13,
      marginBottom: 10
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.port), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      fontFamily: T.mono,
      fontSize: 12,
      textAlign: "right"
    }
  }, ib.port), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.protocol), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.protocol), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.network), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.network || "—"), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.security), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.security || "—"), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.clients), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.client_count)), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/inbounds/" + ib.id),
    style: {
      ...btn(T, "secondary"),
      flex: 1
    }
  }, L.more), /*#__PURE__*/React.createElement("button", {
    disabled: toggleBusy,
    onClick: () => onToggle(ib),
    style: {
      ...btn(T, ib.enable ? "warn" : "ok"),
      flex: 1,
      opacity: toggleBusy ? 0.6 : 1
    }
  }, ib.enable ? L.btn_disable : L.btn_enable))))));
}

/* ─────────── BACKUP ─────────── */
function BackupScreenReal({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [list, setList] = useState(null);
  const [err, setErr] = useState(null);
  const [busyOp, setBusyOp] = useState(null); // "create" | "restore" | null
  const busy = busyOp !== null;
  const busyRef = useRef(false);
  const [reloadKey, setReloadKey] = useState(0);
  const mountedRef = useRef(true);
  const reloadTimerRef = useRef(null);
  const reload = () => {
    setErr(null);
    setList(null);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (reloadTimerRef.current) {
        clearTimeout(reloadTimerRef.current);
        reloadTimerRef.current = null;
      }
    };
  }, []);
  useEffect(() => {
    let cancelled = false;
    rpc("backup.list", {}).then(r => {
      if (!cancelled) setList(r.backups || []);
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  const onCreate = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusyOp("create");
    try {
      const r = await rpc("backup.create", {});
      toast(`${L.created_fmt.replace("{n}", r.name).replace("{s}", formatBytes(r.size))}`, "ok");
      if (mountedRef.current) setReloadKey(k => k + 1);
    } catch (e) {
      toast(L.err + e.message, "err");
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusyOp(null);
    }
  };
  const onRestore = async bk => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusyOp("restore");
    try {
      try {
        await rpc("backup.restore", {
          path: bk.path
        });
        toast(L.restored, "ok");
      } catch (e) {
        if (e.code === 412 && e.detail && e.detail.confirm) {
          const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, `${L.confirm_restore_fmt.replace("{n}", bk.name)}`, activeLang), e.detail.ttl);
          if (!ok) {
            toast(L.cancelled, "warn");
            return;
          }
          try {
            await rpc("backup.restore", {
              path: bk.path,
              confirm: e.detail.confirm,
              confirm_token: e.detail.confirm_token
            });
            toast(L.restored, "ok");
            // After restore — recommend reload via Telegram WebApp confirm API
            reloadTimerRef.current = setTimeout(async () => {
              if (mountedRef.current && (await askConfirm(L.backup_done_q))) window.location.reload();
            }, 1500);
          } catch (ee) {
            toast(L.err + ee.message, "err");
          }
        } else toast(L.err + e.message, "err");
      }
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusyOp(null);
    }
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (list === null) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.backups,
    sub: fmtRuCount(list.length, "файл", "файла", "файлов", "file", "files", activeLang),
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("button", {
    onClick: onCreate,
    disabled: busy,
    style: {
      ...btn(T, "ok"),
      width: "100%",
      marginBottom: 12,
      opacity: busy ? 0.6 : 1
    }
  }, busyOp === "create" ? L.creating_backup : L.btn_create_backup), list.length === 0 ? /*#__PURE__*/React.createElement(EmptyState, {
    T: T,
    icon: "\uD83D\uDCE6",
    title: L.no_backups,
    sub: L.backup_empty_sub
  }) : /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: "6px 0",
      boxShadow: T.shadow
    }
  }, list.map((bk, i) => /*#__PURE__*/React.createElement("div", {
    key: bk.path,
    style: {
      padding: "12px 14px",
      borderTop: i > 0 ? `1px solid ${T.hair}` : "none"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      justifyContent: "space-between",
      alignItems: "baseline",
      gap: 8,
      marginBottom: 6
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      fontWeight: 600,
      color: T.ink,
      fontFamily: T.mono,
      flex: 1,
      minWidth: 0,
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap"
    }
  }, bk.name), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      fontFamily: T.mono,
      flexShrink: 0,
      whiteSpace: "nowrap"
    }
  }, formatBytes(bk.size))), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      fontFamily: T.mono,
      marginBottom: 8
    }
  }, new Date(bk.ts * 1000).toLocaleString(L.time_locale)), /*#__PURE__*/React.createElement("button", {
    disabled: busy,
    onClick: () => onRestore(bk),
    style: {
      ...btn(T, "warn"),
      width: "100%",
      fontSize: 13,
      opacity: busy ? 0.6 : 1
    }
  }, "\u21BB ", L.restore_btn))))));
}

/* ─────────── REPAIR ─────────── */
function RepairScreen({
  T,
  L,
  themePref,
  onThemeClick,
  navigate
}) {
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [err, setErr] = useState(null);
  const [lastResult, setLastResult] = useState(null);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  const onBack = () => goBackOrHome(navigate);
  const onRun = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      const r = await rpc("repair.run", {});
      if (mountedRef.current) setLastResult(r);
      if (r.ok) toast(L.restore_done, "ok");else toast(L.repair_warn, "warn");
    } catch (e) {
      if (isAuthError(e)) {
        if (mountedRef.current) setErr(e);
      } else toast(L.err + e.message, "err");
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(false);
    }
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.repair,
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.what_will_happen), /*#__PURE__*/React.createElement("ul", {
    style: {
      margin: "0 0 12px",
      paddingLeft: 20,
      color: T.ink2,
      fontSize: 13,
      lineHeight: 1.6
    }
  }, /*#__PURE__*/React.createElement("li", null, L.repair_ip), /*#__PURE__*/React.createElement("li", null, L.repair_sub), /*#__PURE__*/React.createElement("li", null, L.repair_links)), /*#__PURE__*/React.createElement("button", {
    onClick: onRun,
    disabled: busy,
    style: {
      ...btn(T, "ok"),
      width: "100%",
      opacity: busy ? 0.6 : 1
    }
  }, busy ? L.restoring : L.btn_run)), lastResult && /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card2,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, L.result), /*#__PURE__*/React.createElement("div", {
    style: {
      marginBottom: 8
    }
  }, /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: lastResult.ok ? "ok" : "warn"
  }, lastResult.ok ? L.success : L.with_warnings)), lastResult.stdout && /*#__PURE__*/React.createElement("pre", {
    style: {
      fontFamily: T.mono,
      fontSize: 10,
      color: T.ink2,
      background: T.bg,
      padding: 8,
      borderRadius: 6,
      overflow: "auto",
      maxHeight: 200,
      margin: 0,
      whiteSpace: "pre-wrap"
    }
  }, stripAnsi(lastResult.stdout)), lastResult.stderr && /*#__PURE__*/React.createElement("pre", {
    style: {
      fontFamily: T.mono,
      fontSize: 10,
      color: T.danger,
      background: T.bg,
      padding: 8,
      borderRadius: 6,
      overflow: "auto",
      maxHeight: 120,
      margin: "8px 0 0",
      whiteSpace: "pre-wrap"
    }
  }, stripAnsi(lastResult.stderr)))));
}

/* ─────────── ABOUT ─────────── */
function AboutScreenReal({
  T,
  L,
  themePref,
  onThemeClick,
  navigate
}) {
  const [s, setS] = useState(null);
  const [err, setErr] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const reload = () => {
    setErr(null);
    setS(null);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    let cancelled = false;
    rpc("system.status", {}).then(res => {
      if (!cancelled) setS(res);
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!s) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const row = (k, v) => /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      justifyContent: "space-between",
      padding: "8px 0",
      fontSize: 13,
      borderBottom: `1px solid ${T.hair}`
    }
  }, /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.ink3
    }
  }, k), /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.ink,
      fontFamily: T.mono,
      fontSize: 12
    }
  }, v));
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.about,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 18,
      padding: 18,
      marginBottom: 12,
      boxShadow: T.shadow,
      textAlign: "center"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      width: 64,
      height: 64,
      borderRadius: 14,
      background: T.accent,
      margin: "0 auto 12px",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      color: T.primaryInk,
      fontSize: 24,
      fontWeight: 800
    }
  }, "gV"), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 20,
      fontWeight: 700,
      color: T.ink
    }
  }, "goVLESS"), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      color: T.ink3,
      fontFamily: T.mono,
      marginTop: 6
    }
  }, "v", s?.version || "—")), /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: "4px 14px 14px",
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, row(L.build, "goVLESS v" + (s?.version || "—")), row("3X-UI / Xray", (s?.xui_version || "—") + " / " + (s?.xray_version || "—")), row(L.license, "Source-Available"), row(L.mode, s?.mode || "—")), /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow,
      display: "flex",
      flexDirection: "column",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement("a", {
    href: "https://github.com/potap1978/go-all",
    target: "_blank",
    rel: "noopener",
    onClick: e => {
      if (TG && TG.openLink) {
        e.preventDefault();
        TG.openLink("https://github.com/potap1978/go-all");
      }
    },
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      padding: "10px 0",
      color: T.ink,
      textDecoration: "none",
      borderBottom: `1px solid ${T.hair}`
    }
  }, /*#__PURE__*/React.createElement("span", {
    style: {
      fontSize: 14,
      fontWeight: 500
    }
  }, L.src_github), /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.ink3
    }
  }, "\u2192")), /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/disclaimer"),
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      padding: "10px 0",
      background: "transparent",
      border: 0,
      color: T.ink,
      cursor: "pointer",
      fontFamily: T.font,
      fontSize: 14,
      fontWeight: 500,
      borderBottom: `1px solid ${T.hair}`,
      textAlign: "left"
    }
  }, /*#__PURE__*/React.createElement("span", null, L.read_disc), /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.ink3
    }
  }, "\u2192")), /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/settings"),
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      padding: "10px 0",
      background: "transparent",
      border: 0,
      color: T.ink,
      cursor: "pointer",
      fontFamily: T.font,
      fontSize: 14,
      fontWeight: 500,
      textAlign: "left"
    }
  }, /*#__PURE__*/React.createElement("span", null, L.settings), /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.ink3
    }
  }, "\u2192")))));
}

/* ─────────── DISCLAIMER ─────────── */
function DisclaimerScreenReal({
  T,
  L,
  themePref,
  onThemeClick,
  navigate,
  onDeclinedChange
}) {
  const lsKey = "gov_" + USER_ID + "_disclaimer_accepted_v1";
  const [accepted, setAccepted] = useState(() => {
    try {
      return localStorage.getItem(lsKey) === "1";
    } catch (e) {
      return false;
    }
  });
  const [declined, setDeclined] = useState(false);
  const navTimerRef = useRef(null);
  useEffect(() => {
    if (typeof onDeclinedChange === "function") onDeclinedChange(declined);
    return () => {
      if (typeof onDeclinedChange === "function") onDeclinedChange(false);
    };
  }, [declined, onDeclinedChange]);
  useEffect(() => () => {
    if (navTimerRef.current) clearTimeout(navTimerRef.current);
  }, []);
  const onAccept = () => {
    try {
      localStorage.setItem(lsKey, "1");
    } catch (e) {}
    setAccepted(true);
    setDeclined(false);
    toast(L.accepted, "ok");
    if (navTimerRef.current) clearTimeout(navTimerRef.current);
    navTimerRef.current = setTimeout(() => navigate("#/", {
      replace: true
    }), 400);
  };
  const onDecline = () => {
    try {
      if (TG && TG.close) {
        TG.close();
      }
    } catch (e) {}
    setDeclined(true);
  };
  if (declined) {
    return /*#__PURE__*/React.createElement("div", {
      style: {
        display: "flex",
        flexDirection: "column",
        height: "100%",
        background: T.bg,
        color: T.ink,
        fontFamily: T.font
      }
    }, /*#__PURE__*/React.createElement(Header, {
      T: T,
      L: L,
      title: L.tos,
      themePref: themePref,
      onThemeClick: onThemeClick
    }), /*#__PURE__*/React.createElement("div", {
      style: {
        flex: 1,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
        textAlign: "center"
      }
    }, /*#__PURE__*/React.createElement("div", {
      style: {
        maxWidth: 300
      }
    }, /*#__PURE__*/React.createElement("div", {
      style: {
        fontSize: 32,
        marginBottom: 10
      }
    }, "\uD83D\uDEAB"), /*#__PURE__*/React.createElement("div", {
      style: {
        fontSize: 16,
        fontWeight: 700,
        color: T.ink,
        marginBottom: 8
      }
    }, L.terms_declined_title), /*#__PURE__*/React.createElement("div", {
      style: {
        fontSize: 13,
        color: T.ink3,
        lineHeight: 1.5,
        marginBottom: 18
      }
    }, L.decline_close), /*#__PURE__*/React.createElement("button", {
      onClick: () => setDeclined(false),
      style: {
        ...btn(T, "secondary"),
        padding: "0 20px"
      }
    }, L.review_terms))));
  }
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.tos,
    sub: L.read_first,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px 24px",
      fontSize: 13,
      color: T.ink2,
      lineHeight: 1.55
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.warnSoft,
      border: `1px solid ${T.warn}`,
      borderRadius: 12,
      padding: "12px 14px",
      marginBottom: 14,
      color: T.ink
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.warn,
      fontWeight: 700,
      fontSize: 11.5,
      textTransform: "uppercase",
      letterSpacing: "0.06em",
      marginBottom: 4
    }
  }, L.legal_warn), L.decline_close), /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 15,
      fontWeight: 700,
      color: T.ink,
      margin: "16px 0 8px"
    }
  }, L.disc_h1), /*#__PURE__*/React.createElement("p", {
    style: {
      margin: "0 0 10px"
    }
  }, L.disc_p1), /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 15,
      fontWeight: 700,
      color: T.ink,
      margin: "16px 0 8px"
    }
  }, L.disc_h2), /*#__PURE__*/React.createElement("p", {
    style: {
      margin: "0 0 10px"
    }
  }, L.disc_p2), /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 15,
      fontWeight: 700,
      color: T.danger,
      margin: "16px 0 8px"
    }
  }, L.disc_h3), /*#__PURE__*/React.createElement("ul", {
    style: {
      margin: "0 0 10px",
      paddingLeft: 18
    }
  }, /*#__PURE__*/React.createElement("li", null, L.disc_dont_1), /*#__PURE__*/React.createElement("li", null, L.disc_dont_2), /*#__PURE__*/React.createElement("li", null, L.disc_dont_3)), /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 15,
      fontWeight: 700,
      color: T.ink,
      margin: "16px 0 8px"
    }
  }, L.disc_h4), /*#__PURE__*/React.createElement("p", {
    style: {
      margin: "0 0 10px"
    }
  }, L.disc_p3), /*#__PURE__*/React.createElement("div", {
    style: {
      fontFamily: T.mono,
      fontSize: 11,
      color: T.ink3,
      textAlign: "center",
      padding: "12px",
      border: `1px dashed ${T.border}`,
      borderRadius: 10,
      marginTop: 14
    }
  }, "as is \xB7 Source-Available \xB7 goVLESS")), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: "0 0 auto",
      padding: "10px 14px calc(14px + env(safe-area-inset-bottom))",
      borderTop: `1px solid ${T.hair}`,
      background: T.chromeBg,
      display: "flex",
      gap: 8
    }
  }, accepted ? /*#__PURE__*/React.createElement("button", {
    onClick: () => navigate("#/"),
    style: {
      ...btn(T, "secondary"),
      flex: 1
    }
  }, L.already_acc) : /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("button", {
    onClick: onDecline,
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto",
      padding: "0 18px"
    }
  }, L.btn_decline), /*#__PURE__*/React.createElement("button", {
    onClick: onAccept,
    style: {
      ...btn(T, "ok"),
      flex: 1
    }
  }, L.btn_accept))));
}

/* ─────────── AddClient sheet (Etap 1) ─────────── */
function AddClientSheet({
  T,
  L,
  onDone
}) {
  const [name, setName] = useState("");
  const [limitGB, setLimitGB] = useState("");
  const [limitBadInput, setLimitBadInput] = useState(false);
  const [expiry, setExpiry] = useState("");
  const [expiryBadInput, setExpiryBadInput] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const limitRef = useRef(null);
  const expiryRef = useRef(null);
  const submit = async () => {
    if (busyRef.current) return;
    const nm = name.trim();
    if (!nm || !/^[A-Za-z0-9_.\-@+]{1,32}$/.test(nm)) {
      toast(L.name_rules32, "err");
      return;
    }
    const hasLimitBad = limitRef.current && limitRef.current.validity ? Boolean(limitRef.current.validity.badInput) : limitBadInput;
    if (hasLimitBad) {
      toast(L.err + L.bad_limit_gb, "err");
      return;
    }
    const lim = parseLimitGbInput(limitGB);
    if (!lim.ok) {
      toast(L.err + L.bad_limit_gb, "err");
      return;
    }
    const hasExpiryBad = expiryRef.current && expiryRef.current.validity ? Boolean(expiryRef.current.validity.badInput) : expiryBadInput;
    if (hasExpiryBad) {
      toast(L.err + L.bad_expiry_date, "err");
      return;
    }
    const exp = parseExpiryDateInput(expiry);
    if (!exp.ok) {
      toast(L.err + (exp.past ? L.past_expiry_date : L.bad_expiry_date), "err");
      return;
    }
    busyRef.current = true;
    setBusy(true);
    try {
      const params = {
        name: nm
      };
      if (!lim.empty && lim.bytes > 0) {
        params.traffic_limit = lim.bytes;
        params.traffic_unit = "bytes";
      }
      if (!exp.empty) params.expiry_ts = exp.ts;
      const r = await rpc("client.add", params);
      closeModal();
      toast(L.client_created, "ok");
      if (r && r.uuid) onDone(r.uuid);
    } catch (e) {
      toast(L.err + e.message, "err");
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };
  const onSubmit = e => {
    if (e && e.preventDefault) e.preventDefault();
    return submit();
  };
  return /*#__PURE__*/React.createElement("form", {
    noValidate: true,
    onSubmit: onSubmit,
    style: {
      width: "100%",
      maxWidth: 480,
      maxHeight: "min(85vh, 100%)",
      overflowY: "auto",
      WebkitOverflowScrolling: "touch",
      background: T.card,
      color: T.ink,
      border: `1px solid ${T.border}`,
      borderRadius: 16,
      padding: 18,
      boxShadow: "0 -12px 40px rgba(0,0,0,0.45)",
      animation: "slidein 220ms cubic-bezier(0.32,0.72,0,1)"
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 16,
      margin: "0 0 12px",
      color: T.ink,
      fontFamily: T.font
    }
  }, L.new_client), /*#__PURE__*/React.createElement("label", {
    style: {
      display: "block",
      fontSize: 12,
      color: T.ink3,
      margin: "8px 0 4px"
    }
  }, L.name), /*#__PURE__*/React.createElement("input", {
    value: name,
    onChange: e => setName(e.target.value),
    autoFocus: true,
    placeholder: L.name_ph,
    autoCapitalize: "none",
    autoCorrect: "off",
    spellCheck: false,
    style: {
      width: "100%",
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 8,
      fontFamily: T.mono,
      fontSize: 13,
      minHeight: 44
    }
  }), /*#__PURE__*/React.createElement("label", {
    style: {
      display: "block",
      fontSize: 12,
      color: T.ink3,
      margin: "12px 0 4px"
    }
  }, L.limit_gb), /*#__PURE__*/React.createElement("input", {
    ref: limitRef,
    value: limitGB,
    onChange: e => {
      setLimitGB(e.target.value);
      setLimitBadInput(Boolean(e.target.validity && e.target.validity.badInput));
    },
    type: "number",
    min: "0",
    step: "any",
    placeholder: "0",
    style: {
      width: "100%",
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 8,
      fontFamily: T.mono,
      fontSize: 13,
      minHeight: 44
    }
  }), /*#__PURE__*/React.createElement("label", {
    style: {
      display: "block",
      fontSize: 12,
      color: T.ink3,
      margin: "12px 0 4px"
    }
  }, L.expiry_opt), /*#__PURE__*/React.createElement("input", {
    ref: expiryRef,
    value: expiry,
    onChange: e => {
      setExpiry(e.target.value);
      setExpiryBadInput(Boolean(e.target.validity && e.target.validity.badInput));
    },
    type: "date",
    style: {
      width: "100%",
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 8,
      fontFamily: T.font,
      fontSize: 13,
      minHeight: 44
    }
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8,
      marginTop: 14
    }
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: closeModal,
    disabled: busy,
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto",
      padding: "0 18px"
    }
  }, L.cancel), /*#__PURE__*/React.createElement("button", {
    type: "submit",
    onClick: onSubmit,
    disabled: busy,
    style: {
      ...btn(T, "ok"),
      flex: 1,
      opacity: busy ? 0.6 : 1
    }
  }, busy ? L.creating : L.btn_create)));
}
function openAddClient(T, L, navigate) {
  haptic();
  openModal(/*#__PURE__*/React.createElement(AddClientSheet, {
    T: T,
    L: L,
    onDone: uuid => {
      if (uuid) navigate("#/clients/" + uuid);else navigate("#/clients");
    }
  }));
}

/* ─────────── EditField modal (rename/limit/expiry) ─────────── */
function EditFieldModal({
  T,
  L,
  lang,
  kind,
  client,
  onSave
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  let initial = "";
  let label = "";
  let inputType = "text";
  let placeholder = "";
  if (kind === "name") {
    initial = client.name;
    label = L.name;
    placeholder = L.client_name;
  } else if (kind === "limit") {
    initial = formatLimitGbPrefill(client.traffic_limit);
    label = L.limit_gb2;
    inputType = "number";
    placeholder = "0";
  } else if (kind === "expiry") {
    initial = client.expiry_ts && client.expiry_ts > 0 ? formatTs(client.expiry_ts) || "" : "";
    label = L.expiry_empty;
    inputType = "date";
  }
  const hasRelativeExpiry = kind === "expiry" && typeof client.expiry_ts === "number" && client.expiry_ts < 0;
  const [val, setVal] = useState(initial);
  const [badInput, setBadInput] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const inputRef = useRef(null);
  const submit = async () => {
    if (busyRef.current) return;
    const hasBadInput = inputRef.current && inputRef.current.validity ? Boolean(inputRef.current.validity.badInput) : badInput;
    busyRef.current = true;
    setBusy(true);
    const fields = {};
    try {
      if (kind === "name") {
        if (!val.trim() || !/^[A-Za-z0-9_.\-@+]{1,32}$/.test(val.trim())) {
          toast(L.name_rules, "err");
          return;
        }
        fields.name = val.trim();
      } else if (kind === "limit") {
        if (hasBadInput) {
          toast(L.err + L.bad_limit_gb, "err");
          return;
        }
        const lim = parseLimitGbInput(val);
        if (!lim.ok) {
          toast(L.err + L.bad_limit_gb, "err");
          return;
        }
        fields.traffic_limit = lim.bytes;
        fields.traffic_unit = "bytes";
      } else if (kind === "expiry") {
        if (hasBadInput) {
          toast(L.err + L.bad_expiry_date, "err");
          return;
        }
        const exp = parseExpiryDateInput(val);
        if (!exp.ok) {
          toast(L.err + (exp.past ? L.past_expiry_date : L.bad_expiry_date), "err");
          return;
        }
        fields.expiry_ts = exp.ts;
      }
      await rpc("client.update", {
        uuid: client.uuid,
        fields
      });
      closeModal();
      toast(L.applied, "ok");
      onSave();
    } catch (e) {
      if (e.code === 412 && e.detail && e.detail.confirm) {
        const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, L.confirm_big, activeLang), e.detail.ttl);
        if (!ok) {
          toast(L.cancelled, "warn");
          return;
        }
        try {
          await rpc("client.update", {
            uuid: client.uuid,
            fields: fields,
            confirm: e.detail.confirm,
            confirm_token: e.detail.confirm_token
          });
          closeModal();
          toast(L.applied, "ok");
          onSave();
        } catch (ee) {
          toast(L.err + ee.message, "err");
        }
      } else toast(L.err + e.message, "err");
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };
  const onSubmit = e => {
    if (e && e.preventDefault) e.preventDefault();
    return submit();
  };
  return /*#__PURE__*/React.createElement("form", {
    noValidate: true,
    onSubmit: onSubmit,
    style: {
      width: "100%",
      maxWidth: 480,
      maxHeight: "min(85vh, 100%)",
      overflowY: "auto",
      WebkitOverflowScrolling: "touch",
      background: T.card,
      color: T.ink,
      border: `1px solid ${T.border}`,
      borderRadius: 16,
      padding: 18,
      boxShadow: "0 -12px 40px rgba(0,0,0,0.45)",
      animation: "slidein 220ms cubic-bezier(0.32,0.72,0,1)"
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 16,
      margin: "0 0 8px",
      color: T.ink
    }
  }, kind === "name" ? L.btn_rename : kind === "limit" ? L.btn_limit : L.expiry, " \xB7 ", client.name), hasRelativeExpiry && /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.warnSoft,
      border: `1px solid ${T.warn}`,
      borderRadius: 10,
      padding: "9px 11px",
      margin: "8px 0 10px",
      fontSize: 12,
      color: T.ink,
      lineHeight: 1.45
    }
  }, L.rel_expiry_warn_fmt.replace("{v}", formatClientExpiry(client.expiry_ts, L, false))), /*#__PURE__*/React.createElement("label", {
    style: {
      display: "block",
      fontSize: 12,
      color: T.ink3,
      margin: "8px 0 4px"
    }
  }, label), /*#__PURE__*/React.createElement("input", {
    ref: inputRef,
    value: val,
    onChange: e => {
      setVal(e.target.value);
      setBadInput(Boolean(e.target.validity && e.target.validity.badInput));
    },
    autoFocus: true,
    type: inputType,
    min: inputType === "number" ? "0" : undefined,
    step: inputType === "number" ? "any" : undefined,
    autoCapitalize: "none",
    autoCorrect: "off",
    spellCheck: false,
    placeholder: placeholder,
    style: {
      width: "100%",
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 8,
      fontFamily: inputType === "number" || inputType === "date" ? T.font : T.mono,
      fontSize: 13,
      minHeight: 44
    }
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8,
      marginTop: 14
    }
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: closeModal,
    disabled: busy,
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto",
      padding: "0 18px"
    }
  }, L.cancel), /*#__PURE__*/React.createElement("button", {
    type: "submit",
    onClick: onSubmit,
    disabled: busy,
    style: {
      ...btn(T, "ok"),
      flex: 1,
      opacity: busy ? 0.6 : 1
    }
  }, busy ? L.saving : L.btn_save)));
}

/* ─────────── InboundDetail ─────────── */
function InboundDetailScreen({
  T,
  L,
  id,
  themePref,
  onThemeClick,
  navigate
}) {
  const [ib, setIb] = useState(null);
  const [err, setErr] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const reload = () => {
    setErr(null);
    setIb(null);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    let cancelled = false;
    setIb(null);
    setErr(null);
    rpc("inbound.list", {}).then(list => {
      if (cancelled) return;
      const found = list.find(x => String(x.id) === String(id));
      if (!found) setErr(new Error(L.inbound_not_found));else setIb(found);
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [id, reloadKey]);
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/inbounds"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!ib) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/inbounds"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const reality = ib.stream && ib.stream.realitySettings;
  const maskHost = reality && reality.dest ? String(reality.dest).replace(/:\d+$/, "") : "";
  const sniDestText = reality ? `${(reality.serverNames || []).join(", ") || "—"} · ${reality.dest || "—"}` : "";
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.inbound_num_fmt.replace("{id}", ib.id),
    sub: ib.remark || "",
    onBack: () => navigate("#/inbounds"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      marginBottom: 10
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: 0,
      color: T.ink
    }
  }, L.params), /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: ib.enable ? "ok" : "warn"
  }, ib.enable ? L.is_on : L.is_off)), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "max-content 1fr",
      gap: "6px 14px",
      fontSize: 13
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.port), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      fontFamily: T.mono,
      fontSize: 12,
      textAlign: "right"
    }
  }, ib.port), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.protocol), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.protocol), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.network), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.network || "—"), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.security), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.security || "—"), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink3
    }
  }, L.clients), /*#__PURE__*/React.createElement("div", {
    style: {
      color: T.ink,
      textAlign: "right"
    }
  }, ib.client_count))), reality && /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, "Reality"), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginBottom: 4
    }
  }, L.public_key), /*#__PURE__*/React.createElement("div", {
    onClick: () => {
      if (reality.publicKey) copyText(reality.publicKey, L);
    },
    style: {
      ...linkBlock(T),
      cursor: reality.publicKey ? "copy" : "default"
    }
  }, reality.publicKey || "—"), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      margin: "12px 0 4px"
    }
  }, L.sni_dest), /*#__PURE__*/React.createElement("div", {
    onClick: () => copyText(sniDestText, L),
    style: linkBlock(T)
  }, sniDestText), reality.shortIds && reality.shortIds.length > 0 && /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      margin: "12px 0 4px"
    }
  }, L.short_ids), reality.shortIds.map((s, i) => /*#__PURE__*/React.createElement("div", {
    key: i,
    onClick: () => {
      if (s) copyText(s, L);
    },
    style: {
      ...linkBlock(T),
      margin: "4px 0",
      cursor: s ? "copy" : "default"
    }
  }, s || L.empty_val))), maskHost && /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      margin: "12px 0 4px"
    }
  }, L.mask_domain), /*#__PURE__*/React.createElement("div", {
    onClick: () => copyText(maskHost, L),
    style: linkBlock(T)
  }, maskHost)))));
}

/* ─────────── ErrorTimeout pane ─────────── */
function _nextBackoffSecs(is429) {
  const now = Date.now();
  if (now - _retryBackoff.ts > 90000) _retryBackoff.count = 0;
  const ladder = is429 ? [15, 30, 45, 60] : [5, 10, 20, 30];
  const idx = Math.min(_retryBackoff.count, ladder.length - 1);
  return ladder[idx];
}
function ErrorTimeoutPane({
  T,
  L,
  error,
  onRetry,
  onBack,
  themePref,
  onThemeClick
}) {
  const is429 = Boolean(error && error.code === 429);
  const [secs, setSecs] = useState(() => _nextBackoffSecs(is429));
  const retryRef = useRef(onRetry);
  retryRef.current = onRetry;
  useEffect(() => {
    const id = setInterval(() => {
      setSecs(s => s <= 1 ? 0 : s - 1);
    }, 1000);
    return () => clearInterval(id);
  }, []);
  useEffect(() => {
    if (secs === 0) {
      _retryBackoff.count = Math.min(_retryBackoff.count + 1, 6);
      _retryBackoff.ts = Date.now();
      setSecs(_nextBackoffSecs(is429));
      if (retryRef.current) retryRef.current();
    }
  }, [secs, is429]);
  const onManualRetry = () => {
    _retryBackoff.count = 0;
    _retryBackoff.ts = Date.now();
    if (onRetry) onRetry();
  };
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: "goVLESS",
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      padding: 24,
      textAlign: "center"
    }
  }, /*#__PURE__*/React.createElement("div", null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 32,
      marginBottom: 8
    }
  }, "\u23F1"), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 15,
      fontWeight: 600,
      color: T.ink,
      marginBottom: 6
    }
  }, is429 ? L.rate_limited : L.server_down), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      color: T.ink3,
      lineHeight: 1.45,
      marginBottom: 18,
      maxWidth: 280
    }
  }, L.retry_in, " ", secs, L.sec_short), onRetry && /*#__PURE__*/React.createElement("button", {
    onClick: onManualRetry,
    style: {
      ...btn(T, "ok"),
      padding: "0 24px"
    }
  }, L.retry_now))));
}

/* ─────────── Better Skeleton (Etap 1) ─────────── */
function ClientsSkeleton({
  T
}) {
  const lines = [60, 75, 50, 80, 65];
  return /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      borderRadius: 22,
      padding: "6px 0",
      boxShadow: T.shadow,
      border: T.isDark ? `1px solid ${T.border}` : "none"
    }
  }, lines.map((w, i) => /*#__PURE__*/React.createElement("div", {
    key: i,
    style: {
      display: "flex",
      alignItems: "center",
      gap: 12,
      padding: "11px 18px",
      borderTop: i > 0 ? `1px solid ${T.hair}` : "none"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      width: 36,
      height: 36,
      borderRadius: T.avatarRadius,
      background: T.bgSoft,
      animation: "shimmer 1.4s ease-in-out infinite"
    }
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      width: `${w}%`,
      height: 14,
      background: T.bgSoft,
      borderRadius: 4,
      marginBottom: 6,
      animation: "shimmer 1.4s ease-in-out infinite"
    }
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      width: `${w * 0.7}%`,
      height: 11,
      background: T.bgSoft,
      borderRadius: 4,
      animation: "shimmer 1.4s ease-in-out infinite"
    }
  })), /*#__PURE__*/React.createElement("div", {
    style: {
      width: 8,
      height: 8,
      borderRadius: "50%",
      background: T.bgSoft,
      animation: "shimmer 1.4s ease-in-out infinite"
    }
  }))));
}

/* ─────────── Empty state with icon (Etap 1) ─────────── */
function EmptyState({
  T,
  icon = "👥",
  title,
  sub,
  actionLabel,
  onAction
}) {
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      padding: "48px 16px",
      textAlign: "center"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 48,
      marginBottom: 8,
      opacity: 0.6
    }
  }, icon), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 15,
      fontWeight: 600,
      color: T.ink,
      marginBottom: 6
    }
  }, title), sub && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      color: T.ink3,
      marginBottom: 18,
      maxWidth: 240,
      lineHeight: 1.45
    }
  }, sub), actionLabel && onAction && /*#__PURE__*/React.createElement("button", {
    onClick: onAction,
    style: {
      ...btn(T, "ok"),
      padding: "0 22px"
    }
  }, actionLabel));
}

/* ─────────── NOTIFICATIONS ─────────── */
function NotificationsScreen({
  T,
  L,
  themePref,
  onThemeClick,
  navigate
}) {
  const [prefs, setPrefs] = useState(null);
  const [events, setEvents] = useState([]);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const busyRef = useRef(false);
  const mountedRef = useRef(true);
  const reload = () => {
    setErr(null);
    setPrefs(null);
    setReloadKey(k => k + 1);
  };
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  useEffect(() => {
    let cancelled = false;
    rpc("notifications.get", {}).then(r => {
      if (!cancelled) {
        setPrefs(r.prefs || {});
        setEvents(r.events || Object.keys(r.prefs || {}));
      }
    }).catch(e => {
      if (!cancelled) setErr(e);
    });
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  const toggle = async k => {
    if (!prefs || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    const snapshot = prefs;
    const next = {
      ...snapshot,
      [k]: !snapshot[k]
    };
    setPrefs(next);
    try {
      await rpc("notifications.set", {
        prefs: next
      });
      toast(L.applied, "ok");
    } catch (e) {
      toast(L.err + e.message, "err");
      if (mountedRef.current) setPrefs(snapshot);
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(false);
    }
  };
  const row = (k, label, sub) => /*#__PURE__*/React.createElement("div", {
    onClick: () => toggle(k),
    style: {
      display: "flex",
      alignItems: "center",
      gap: 12,
      padding: "12px 14px",
      cursor: busy ? "wait" : "pointer",
      opacity: busy ? 0.7 : 1,
      borderBottom: `1px solid ${T.hair}`
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 14,
      fontWeight: 500,
      color: T.ink
    }
  }, label), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11.5,
      color: T.ink3,
      marginTop: 2
    }
  }, sub)), /*#__PURE__*/React.createElement("div", {
    style: {
      width: 34,
      height: 20,
      borderRadius: 10,
      position: "relative",
      flexShrink: 0,
      background: prefs && prefs[k] ? T.accent : T.switchOff,
      transition: "background 240ms cubic-bezier(0.32,0.72,0,1)"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      position: "absolute",
      top: 2,
      left: prefs && prefs[k] ? 16 : 2,
      width: 16,
      height: 16,
      borderRadius: 8,
      background: "#fff",
      transition: "left 240ms cubic-bezier(0.32,0.72,0,1)"
    }
  })));
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: reload,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!prefs) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.notifications,
    sub: L.what_to_chat,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      boxShadow: T.shadow,
      overflow: "hidden"
    }
  }, (events.length ? events : Object.keys(prefs)).map(k => {
    const meta = {
      tunnel_url_changed: [L.tunnel_changed, L.cf_new_addr],
      site_template_changed: [L.site_template, L.site_changed_sub],
      client_added: [L.client_added, L.new_key_made],
      panel_creds_rotated: [L.panel_access, L.creds_changed_sub],
      mode_switched: [L.mode_switch, L.lite_pro_done],
      daemon_restart: [L.daemons, L.daemons_restarted]
    }[k] || [k, ""];
    return /*#__PURE__*/React.createElement("div", {
      key: k
    }, row(k, meta[0], meta[1]));
  }))));
}

/* ─────────── PANEL ACCESS ─────────── */
function PanelAccessScreen({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [info, setInfo] = useState(null);
  const [err, setErr] = useState(null);
  const [showPw, setShowPw] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const mountedRef = useRef(true);
  const restartTimerRef = useRef(null);
  const onBack = () => goBackOrHome(navigate);
  const load = opts => {
    setErr(null);
    return rpc("panel.access_get", {}, opts).then(res => {
      if (mountedRef.current) setInfo(res);
    }).catch(e => {
      if (mountedRef.current) setErr(e);
    });
  };
  const refreshAfterRestart = () => {
    if (restartTimerRef.current) clearTimeout(restartTimerRef.current);
    restartTimerRef.current = setTimeout(() => {
      restartTimerRef.current = null;
      if (!mountedRef.current) return;
      rpc("panel.access_get", {}, {
        retryOnTransient: true
      }).then(res => {
        if (mountedRef.current) setInfo(res);
      }).catch(() => {});
    }, 1500);
  };
  useEffect(() => {
    mountedRef.current = true;
    load();
    return () => {
      mountedRef.current = false;
      if (restartTimerRef.current) {
        clearTimeout(restartTimerRef.current);
        restartTimerRef.current = null;
      }
    };
  }, []);
  const applyRotateResult = res => {
    if (mountedRef.current && res && typeof res === "object" && (res.username || res.password)) {
      setInfo(prev => ({
        ...(prev || {}),
        username: res.username || prev && prev.username,
        password: res.password != null ? res.password : prev && prev.password,
        password_available: res.password ? true : prev && prev.password_available
      }));
    }
    refreshAfterRestart();
  };
  const onRotate = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      try {
        const r = await rpc("panel.creds_rotate", {});
        toast(L.creds_updated, "ok");
        applyRotateResult(r);
      } catch (e) {
        if (e.code === 412 && e.detail && e.detail.confirm) {
          const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, L.rotate_creds_q, activeLang), e.detail.ttl);
          if (!ok) {
            toast(L.cancelled, "warn");
            return;
          }
          try {
            const r = await rpc("panel.creds_rotate", {
              confirm: e.detail.confirm,
              confirm_token: e.detail.confirm_token
            });
            toast(L.creds_updated, "ok");
            applyRotateResult(r);
          } catch (ee) {
            toast(L.err + ee.message, "err");
          }
        } else if (e.code === -32601 || /method not found/i.test(e.message || "")) {
          toast(L.rotate_wip, "warn");
        } else toast(L.err + e.message, "err");
      }
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(false);
    }
  };
  const onToggleAccess = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    const nextMode = info.mode === "ssh-only" ? "public" : "ssh-only";
    setBusy(true);
    const applyMode = () => {
      if (mountedRef.current) {
        setInfo(prev => ({
          ...(prev || {}),
          mode: nextMode,
          listen: nextMode === "ssh-only" ? "127.0.0.1" : "0.0.0.0"
        }));
      }
      refreshAfterRestart();
    };
    try {
      try {
        await rpc("panel.access_set", {
          mode: nextMode
        });
        toast(L.applied, "ok");
        applyMode();
      } catch (e) {
        if (e.code === 412 && e.detail && e.detail.confirm) {
          const ok = await typedConfirm(T, L, e.detail.confirm, pickConfirmDesc(e.detail, L.confirm_q, activeLang), e.detail.ttl);
          if (!ok) {
            toast(L.cancelled, "warn");
            return;
          }
          try {
            await rpc("panel.access_set", {
              mode: nextMode,
              confirm: e.detail.confirm,
              confirm_token: e.detail.confirm_token
            });
            toast(L.applied, "ok");
            applyMode();
          } catch (ee) {
            toast(L.err + ee.message, "err");
          }
        } else toast(L.err + e.message, "err");
      }
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(false);
    }
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: () => load(),
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!info) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const onCopy = txt => copyText(txt, L);
  const canOpenPanel = info.mode === "public" && typeof info.url === "string" && /^https?:\/\//i.test(info.url);
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.panel_access,
    onBack: onBack,
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card,
      border: `1px solid ${T.border}`,
      borderRadius: 14,
      padding: 14,
      marginBottom: 12,
      boxShadow: T.shadow
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 10px",
      color: T.ink
    }
  }, "3X-UI"), info.url && /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginBottom: 4
    }
  }, L.panel_url), /*#__PURE__*/React.createElement("div", {
    onClick: () => onCopy(info.url),
    style: linkBlock(T)
  }, info.url), canOpenPanel && /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => openExternalUrl(info.url),
    style: {
      ...btn(T, "secondary"),
      width: "100%",
      marginTop: 8
    }
  }, "\uD83C\uDF10 ", L.open_panel)), info.username && /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      margin: "10px 0 4px"
    }
  }, L.login), /*#__PURE__*/React.createElement("div", {
    onClick: () => onCopy(info.username),
    style: linkBlock(T)
  }, info.username)), !info.password && info.username && /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      margin: "10px 0 4px"
    }
  }, L.password), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12.5,
      color: T.ink2,
      lineHeight: 1.45,
      background: T.card2,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 10
    }
  }, L.pw_unavailable)), info.password && /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      margin: "10px 0 4px",
      display: "flex",
      justifyContent: "space-between",
      alignItems: "center",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement("span", null, L.password), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 6
    }
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => onCopy(info.password),
    style: {
      minHeight: 40,
      padding: "0 12px",
      borderRadius: 8,
      background: T.card2,
      border: `1px solid ${T.border}`,
      color: T.ink,
      cursor: "pointer",
      fontSize: 12,
      fontWeight: 600
    }
  }, L.copy), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => setShowPw(!showPw),
    style: {
      minHeight: 40,
      padding: "0 12px",
      borderRadius: 8,
      background: T.card2,
      border: `1px solid ${T.border}`,
      color: T.accent2,
      cursor: "pointer",
      fontSize: 12,
      fontWeight: 600
    }
  }, showPw ? L.hide : L.show))), /*#__PURE__*/React.createElement("div", {
    onClick: () => {
      if (showPw) onCopy(info.password);
    },
    style: {
      ...linkBlock(T),
      cursor: showPw ? "copy" : "default",
      userSelect: showPw ? "all" : "none"
    }
  }, showPw ? info.password : "••••••••••••••••")), info.mode && /*#__PURE__*/React.createElement("div", {
    style: {
      marginTop: 10
    }
  }, /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: info.mode === "ssh-only" ? "ok" : "warn"
  }, info.mode === "ssh-only" ? "SSH-only" : L.public)), info.mode && /*#__PURE__*/React.createElement("button", {
    onClick: onToggleAccess,
    disabled: busy,
    style: {
      ...btn(T, "secondary"),
      width: "100%",
      marginTop: 14,
      opacity: busy ? 0.6 : 1
    }
  }, info.mode === "ssh-only" ? L.panel_public_btn : L.panel_ssh_only_btn), /*#__PURE__*/React.createElement("button", {
    onClick: onRotate,
    disabled: busy,
    style: {
      ...btn(T, "warn"),
      width: "100%",
      marginTop: 8,
      opacity: busy ? 0.6 : 1
    }
  }, busy ? L.rotating : L.rotate_creds_btn))));
}

/* ─────────── COVER SITE / TEMPLATE (Pro, real RPC) ─────────── */
// Same backend as the SSH menu (govless → 1 → 5) and the bot (/site):
// site.template_status / categories / list / get / random / apply / job.
// Applying is a daemon-side background job (a clone can take 30-180 s), so the
// screen polls site.template_job every 2.5 s and shows progress inline.
const SITE_PER_PAGE = 24;
const SiteJobBus = {
  running: false,
  listeners: new Set(),
  set(v) {
    const b = Boolean(v);
    if (SiteJobBus.running === b) return;
    SiteJobBus.running = b;
    SiteJobBus.listeners.forEach(cb => {
      try {
        cb(b);
      } catch (e) {}
    });
  }
};
function SiteTemplateCardModal({
  T,
  L,
  t,
  catLabel,
  openLink,
  onApply
}) {
  const [running, setRunning] = useState(SiteJobBus.running);
  useEffect(() => {
    setRunning(SiteJobBus.running);
    const cb = v => setRunning(v);
    SiteJobBus.listeners.add(cb);
    return () => {
      SiteJobBus.listeners.delete(cb);
    };
  }, []);
  return /*#__PURE__*/React.createElement("div", {
    style: {
      width: "100%",
      maxWidth: 480,
      maxHeight: "min(85vh, 100%)",
      overflowY: "auto",
      WebkitOverflowScrolling: "touch",
      background: T.card,
      color: T.ink,
      border: `1px solid ${T.border}`,
      borderRadius: 16,
      padding: 18,
      boxShadow: "0 -12px 40px rgba(0,0,0,0.45)",
      animation: "slidein 220ms cubic-bezier(0.32,0.72,0,1)"
    }
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 16,
      margin: "0 0 6px",
      color: T.ink,
      wordBreak: "break-word"
    }
  }, t.name), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginBottom: 8,
      fontFamily: T.mono
    }
  }, t.source, " \xB7 ", catLabel, t.license ? ` · ${L.site_license}: ${t.license}` : "", t.stars ? ` · ★ ${t.stars}` : ""), t.description && /*#__PURE__*/React.createElement("p", {
    style: {
      fontSize: 13,
      color: T.ink2,
      margin: "6px 0 10px",
      lineHeight: 1.5
    }
  }, t.description), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      fontFamily: T.mono,
      wordBreak: "break-all",
      marginBottom: 12
    }
  }, "id: ", t.id), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8,
      flexWrap: "wrap",
      marginBottom: 12
    }
  }, t.preview_url && /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => openLink(t.preview_url),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 120px"
    }
  }, "\uD83D\uDC41 ", L.site_preview), t.repo_url && /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => openLink(t.repo_url),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 120px"
    }
  }, "\uD83D\uDCE6 ", L.site_repo)), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: closeModal,
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto",
      padding: "0 18px"
    }
  }, L.cancel), /*#__PURE__*/React.createElement("button", {
    type: "button",
    disabled: running,
    onClick: onApply,
    style: {
      ...btn(T, "ok"),
      flex: 1,
      opacity: running ? 0.6 : 1
    }
  }, "\u2705 ", L.site_apply)));
}
function SiteTemplateScreen({
  T,
  L,
  lang,
  themePref,
  onThemeClick,
  navigate
}) {
  const activeLang = lang || (L === STR.en ? "en" : TG_LANG);
  const [st, setSt] = useState(null);
  const [err, setErr] = useState(null);
  const [cats, setCats] = useState([]);
  const [cat, setCat] = useState("");
  const [q, setQ] = useState("");
  const [activeQ, setActiveQ] = useState("");
  const [list, setList] = useState(null);
  const [listBusy, setListBusy] = useState(false);
  const [job, setJob] = useState(null);
  const [now, setNow] = useState(Date.now());
  const [url, setUrl] = useState("");
  const [showBackups, setShowBackups] = useState(false);
  const [pollErr, setPollErr] = useState("");
  const mountedRef = useRef(true);
  const pollRef = useRef(null);
  const pollErrCountRef = useRef(0);
  const busyRef = useRef(false);
  const listReqRef = useRef(0);
  const jobAnchorRef = useRef({
    id: null,
    localStartMs: 0
  });
  const scrollRef = useRef(null);
  const ask = askConfirm;
  const openLink = u => {
    if (typeof u !== "string" || !/^https?:\/\//i.test(u)) return;
    try {
      if (TG && TG.openLink) {
        TG.openLink(u);
        return;
      }
    } catch (e) {}
    window.open(u, "_blank", "noopener,noreferrer");
  };
  const stopPoll = () => {
    if (pollRef.current) {
      clearTimeout(pollRef.current);
      pollRef.current = null;
    }
  };
  const jobRunning = !!(job && job.state === "running");
  if (jobRunning) {
    const jKey = job.id || `${job.started_ts || ""}:${job.name || job.target || ""}`;
    if (jobAnchorRef.current.id !== jKey) {
      jobAnchorRef.current = {
        id: jKey,
        localStartMs: Date.now()
      };
    }
  } else if (jobAnchorRef.current.id !== null) {
    jobAnchorRef.current = {
      id: null,
      localStartMs: 0
    };
  }
  SiteJobBus.set(jobRunning);
  const loadCategories = () => {
    rpc("site.template_categories", {}).then(c => {
      if (mountedRef.current) setCats(c || []);
    }).catch(e => {
      if (mountedRef.current) toast(L.err + e.message, "err");
    });
  };
  const loadStatus = async () => {
    setErr(null);
    try {
      const s = await rpc("site.template_status", {});
      if (!mountedRef.current) return;
      setSt(s);
      setJob(s.job || null);
      if (s && s.available) loadCategories();
      if (s.job && s.job.state === "running") startPoll();
    } catch (e) {
      if (!mountedRef.current) return;
      setErr(e);
    }
  };
  const startPoll = () => {
    if (!mountedRef.current) return;
    stopPoll();
    pollErrCountRef.current = 0;
    setPollErr("");
    const tick = async () => {
      if (!mountedRef.current) {
        stopPoll();
        return;
      }
      try {
        const r = await rpc("site.template_job", {});
        if (!mountedRef.current) {
          stopPoll();
          return;
        }
        pollErrCountRef.current = 0;
        setPollErr("");
        const j = r.job || null;
        setJob(j);
        if (!j || j.state !== "running") {
          stopPoll();
          if (j && j.ok) toast(L.site_done, "ok");else if (j) toast(L.site_failed + (j.error || j.error_code || ""), "err");
          loadStatus();
          return;
        }
      } catch (e) {
        if (!mountedRef.current) {
          stopPoll();
          return;
        }
        if (isAuthError(e)) {
          stopPoll();
          setErr(e);
          return;
        }
        pollErrCountRef.current += 1;
        if (pollErrCountRef.current >= 3) {
          const msg = L.err + (e && e.message ? e.message : L.server_down);
          setPollErr(msg);
          if (pollErrCountRef.current === 3) toast(msg, "err");
        }
      }
      if (mountedRef.current) {
        pollRef.current = setTimeout(tick, 2500);
      }
    };
    pollRef.current = setTimeout(tick, 2500);
  };
  useEffect(() => {
    mountedRef.current = true;
    loadStatus();
    return () => {
      mountedRef.current = false;
      stopPoll();
      SiteJobBus.set(false);
    };
  }, []);
  useEffect(() => {
    if (!jobRunning) return;
    setNow(Date.now());
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [jobRunning]);
  const loadList = async (c, page, query) => {
    const reqId = ++listReqRef.current;
    setListBusy(true);
    try {
      const params = query ? {
        q: query,
        page,
        per: SITE_PER_PAGE
      } : {
        category: c,
        page,
        per: SITE_PER_PAGE
      };
      const res = await rpc("site.template_list", params);
      if (!mountedRef.current || listReqRef.current !== reqId) return;
      setList(res);
    } catch (e) {
      if (!mountedRef.current || listReqRef.current !== reqId) return;
      toast(L.err + e.message, "err");
    } finally {
      if (mountedRef.current && listReqRef.current === reqId) setListBusy(false);
    }
  };
  const pickCat = c => {
    setCat(c);
    setActiveQ("");
    setQ("");
    loadList(c, 0, "");
  };
  const doSearch = () => {
    const w = q.trim();
    if (!w) return;
    setActiveQ(w);
    setCat("");
    loadList("", 0, w);
  };
  const clearSearch = () => {
    setQ("");
    setActiveQ("");
    if (!cat) {
      listReqRef.current += 1;
      setList(null);
      setListBusy(false);
    }
  };
  const goPage = p => {
    loadList(cat, p, activeQ);
    if (scrollRef.current) {
      try {
        scrollRef.current.scrollTop = 0;
      } catch (e) {}
    }
  };
  const apply = async (params, label, confirmTpl = L.site_apply_q) => {
    if (busyRef.current || job && job.state === "running") return;
    busyRef.current = true;
    try {
      if (!(await ask((confirmTpl || L.site_apply_q).replace("{n}", label)))) return;
      haptic();
      const r = await rpc("site.template_apply", {
        ...params,
        lang: activeLang
      });
      if (!mountedRef.current) return;
      setJob(r.job || null);
      closeModal();
      startPoll();
      toast(L.site_started, "ok");
    } catch (e) {
      toast(L.err + e.message, "err");
    } finally {
      busyRef.current = false;
    }
  };
  const openCard = t => {
    const catObj = cats.find(c => c.id === t.category);
    const catLabel = activeLang === "en" ? t.category_en || catObj && (catObj.name_en || catObj.name) || t.category : t.category_ru || catObj && catObj.name || t.category;
    openModal(/*#__PURE__*/React.createElement(SiteTemplateCardModal, {
      T: T,
      L: L,
      t: t,
      catLabel: catLabel,
      openLink: openLink,
      onApply: () => apply({
        template_id: t.id
      }, t.name)
    }));
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: loadStatus,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!st) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const card = {
    background: T.card,
    border: `1px solid ${T.border}`,
    borderRadius: 14,
    padding: 14,
    marginBottom: 12,
    boxShadow: T.shadow
  };
  const cur = st.current || null;
  const curLabel = !cur ? L.site_none : cur.kind === "stub" ? L.site_stub : cur.kind === "custom" ? `${L.site_custom}: ${cur.source_url || cur.id}` : cur.kind === "catalog" ? cur.template ? `${cur.template.name}  [${cur.template.source}]` : cur.id : `${L.site_unknown}`;
  const elapsed = jobRunning ? Math.max(0, Math.floor((now - (jobAnchorRef.current.localStartMs || now)) / 1000)) : 0;
  const backups = st.backups || [];
  const urlOk = /^https:\/\/\S+$/.test(url.trim());
  const activeCatObj = cat ? cats.find(c => c.id === cat) : null;
  const activeCatLabel = activeCatObj ? activeLang === "en" ? activeCatObj.name_en || activeCatObj.name : activeCatObj.name : "";
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.site_template,
    sub: st.domain || st.mode || "lite",
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    ref: scrollRef,
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, !st.available ? /*#__PURE__*/React.createElement("div", {
    style: card
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      color: T.ink2,
      lineHeight: 1.5
    }
  }, L.site_pro_only), st.error && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.danger,
      marginTop: 8
    }
  }, st.error)) : /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: card
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 8px",
      color: T.ink
    }
  }, L.site_current), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 14,
      fontWeight: 600,
      color: T.ink,
      wordBreak: "break-word"
    }
  }, curLabel), cur && cur.template && cur.template.id && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      fontFamily: T.mono,
      marginTop: 4,
      wordBreak: "break-all"
    }
  }, cur.template.id), st.catalog && st.catalog.ok && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginTop: 8
    }
  }, L.site_catalog_fmt.replace("{n}", st.catalog.total).replace("{c}", st.catalog.categories)), st.catalog && !st.catalog.ok && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.danger,
      marginTop: 8
    }
  }, st.catalog.error), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8,
      marginTop: 12,
      flexWrap: "wrap"
    }
  }, st.site_url && /*#__PURE__*/React.createElement("button", {
    onClick: () => openLink(st.site_url),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 110px"
    }
  }, "\uD83C\uDF10 ", L.site_open), /*#__PURE__*/React.createElement("button", {
    disabled: jobRunning,
    onClick: () => apply({
      random: true
    }, L.site_random_label),
    style: {
      ...btn(T, "ok"),
      flex: "1 1 110px",
      opacity: jobRunning ? 0.6 : 1
    }
  }, L.site_random), /*#__PURE__*/React.createElement("button", {
    disabled: jobRunning,
    onClick: () => apply({
      stub: true
    }, L.site_stub),
    style: {
      ...btn(T, "secondary"),
      flex: "1 1 110px",
      opacity: jobRunning ? 0.6 : 1
    }
  }, L.site_stub_btn)), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      marginTop: 10
    }
  }, L.site_hint)), job && /*#__PURE__*/React.createElement("div", {
    style: {
      ...card,
      borderColor: job.state === "failed" ? T.danger : job.state === "done" ? T.accent : T.border
    }
  }, jobRunning ? /*#__PURE__*/React.createElement("div", null, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      alignItems: "center",
      gap: 10,
      fontSize: 13
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      width: 18,
      height: 18,
      border: `3px solid ${T.hair}`,
      borderTopColor: T.accent,
      borderRadius: "50%",
      animation: "spin 800ms linear infinite",
      flexShrink: 0
    }
  }), /*#__PURE__*/React.createElement("div", null, L.site_applying_fmt.replace("{n}", job.name || job.target || "").replace("{s}", elapsed))), pollErr && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.danger,
      marginTop: 6,
      lineHeight: 1.4
    }
  }, pollErr)) : job.ok ? /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontWeight: 600,
      color: T.accent
    }
  }, "\u2705 ", L.site_done, ": ", job.name || job.template_id), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginTop: 4
    }
  }, L.site_http_fmt.replace("{c}", job.http_code || "?"), job.backup ? ` · ${L.site_prev_saved}` : "")) : /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontWeight: 600,
      color: T.danger
    }
  }, "\u274C ", L.site_failed, job.error_code || ""), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink2,
      marginTop: 4,
      lineHeight: 1.45
    }
  }, job.error || ""))), /*#__PURE__*/React.createElement("div", {
    style: card
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 6,
      marginBottom: 10
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0,
      position: "relative",
      display: "flex",
      alignItems: "center"
    }
  }, /*#__PURE__*/React.createElement("input", {
    value: q,
    onChange: e => setQ(e.target.value),
    onKeyDown: e => {
      if (e.key === "Enter") doSearch();
    },
    placeholder: L.site_search_ph,
    autoCapitalize: "none",
    autoCorrect: "off",
    spellCheck: false,
    style: {
      width: "100%",
      minWidth: 0,
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: q || activeQ ? "10px 40px 10px 12px" : "10px 12px",
      borderRadius: 10,
      fontFamily: T.font,
      fontSize: 13,
      minHeight: 44
    }
  }), (q || activeQ) && /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: clearSearch,
    "aria-label": L.clear_search,
    title: L.clear_search,
    style: {
      position: "absolute",
      right: 2,
      width: 40,
      height: 40,
      background: "transparent",
      border: 0,
      color: T.ink3,
      cursor: "pointer",
      fontSize: 16,
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      borderRadius: 8
    }
  }, "\u2715")), /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: doSearch,
    style: {
      ...btn(T, "secondary"),
      flex: "0 0 auto"
    }
  }, "\uD83D\uDD0D ", L.site_search)), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      textTransform: "uppercase",
      letterSpacing: "0.06em",
      marginBottom: 6
    }
  }, L.site_categories), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "grid",
      gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)",
      gap: 6
    }
  }, cats.map(c => /*#__PURE__*/React.createElement("button", {
    key: c.id,
    onClick: () => pickCat(c.id),
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      gap: 6,
      minWidth: 0,
      width: "100%",
      overflow: "hidden",
      padding: "9px 10px",
      borderRadius: 10,
      fontSize: 12,
      fontWeight: 600,
      cursor: "pointer",
      fontFamily: T.font,
      textAlign: "left",
      minHeight: 40,
      background: cat === c.id ? T.accent : T.card2,
      color: cat === c.id ? T.primaryInk : T.ink,
      border: `1px solid ${cat === c.id ? T.accent : T.border}`
    }
  }, /*#__PURE__*/React.createElement("span", {
    style: {
      flex: 1,
      minWidth: 0,
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap",
      overflowWrap: "anywhere"
    }
  }, activeLang === "en" ? c.name_en || c.name : c.name), /*#__PURE__*/React.createElement("span", {
    style: {
      opacity: 0.7,
      flexShrink: 0,
      fontVariantNumeric: "tabular-nums"
    }
  }, c.count)))), !list && !listBusy && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginTop: 8
    }
  }, L.site_pick_hint), listBusy && /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      justifyContent: "center",
      padding: 16
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      width: 22,
      height: 22,
      border: `3px solid ${T.hair}`,
      borderTopColor: T.accent,
      borderRadius: "50%",
      animation: "spin 800ms linear infinite"
    }
  })), list && !listBusy && /*#__PURE__*/React.createElement("div", {
    style: {
      marginTop: 10
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginBottom: 6
    }
  }, activeQ ? L.site_results_fmt.replace("{n}", list.total) : activeCatLabel ? `${activeCatLabel}: ${list.total}` : `${list.total}`, " \xB7 ", list.page + 1, "/", list.pages), list.items.length === 0 ? /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      color: T.ink3,
      padding: "10px 0"
    }
  }, L.site_empty_list) : /*#__PURE__*/React.createElement("div", {
    style: {
      background: T.card2,
      border: `1px solid ${T.border}`,
      borderRadius: 12,
      padding: "2px 0"
    }
  }, list.items.map((t, i) => /*#__PURE__*/React.createElement("div", {
    key: t.id,
    onClick: () => openCard(t),
    style: {
      display: "flex",
      alignItems: "center",
      gap: 8,
      padding: "10px 12px",
      cursor: "pointer",
      borderTop: i > 0 ? `1px solid ${T.hair}` : "none"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13.5,
      fontWeight: 600,
      color: T.ink,
      whiteSpace: "nowrap",
      overflow: "hidden",
      textOverflow: "ellipsis"
    }
  }, t.name), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      fontFamily: T.mono,
      marginTop: 2,
      whiteSpace: "nowrap",
      overflow: "hidden",
      textOverflow: "ellipsis"
    }
  }, t.source, t.license ? ` · ${t.license}` : "", t.stars ? ` · ★ ${t.stars}` : "")), (t.preview_url || t.repo_url) && /*#__PURE__*/React.createElement("button", {
    type: "button",
    "aria-label": t.preview_url ? L.site_preview : L.site_repo,
    title: t.preview_url ? L.site_preview : L.site_repo,
    onClick: e => {
      e.stopPropagation();
      openLink(t.preview_url || t.repo_url);
    },
    style: {
      ...btn(T, "secondary"),
      minWidth: 40,
      minHeight: 40,
      padding: "0 10px",
      fontSize: 15,
      flex: "0 0 auto",
      display: "flex",
      alignItems: "center",
      justifyContent: "center"
    }
  }, t.preview_url ? "👁" : "📦"), /*#__PURE__*/React.createElement("span", {
    "aria-hidden": "true",
    style: {
      color: T.ink3,
      fontSize: 18,
      fontWeight: 600,
      flexShrink: 0,
      lineHeight: 1
    }
  }, "\u203A")))), list.pages > 1 && /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8,
      marginTop: 10
    }
  }, /*#__PURE__*/React.createElement("button", {
    disabled: list.page <= 0,
    onClick: () => goPage(list.page - 1),
    style: {
      ...btn(T, "secondary"),
      flex: 1,
      opacity: list.page <= 0 ? 0.5 : 1
    }
  }, L.site_prev), /*#__PURE__*/React.createElement("button", {
    disabled: list.page >= list.pages - 1,
    onClick: () => goPage(list.page + 1),
    style: {
      ...btn(T, "secondary"),
      flex: 1,
      opacity: list.page >= list.pages - 1 ? 0.5 : 1
    }
  }, L.site_next)))), /*#__PURE__*/React.createElement("div", {
    style: card
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 6px",
      color: T.ink
    }
  }, "\uD83D\uDD17 ", L.site_custom_title), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginBottom: 8,
      lineHeight: 1.45
    }
  }, L.site_custom_hint), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      gap: 8
    }
  }, /*#__PURE__*/React.createElement("input", {
    value: url,
    onChange: e => setUrl(e.target.value),
    placeholder: "https://github.com/user/repo",
    inputMode: "url",
    autoCapitalize: "none",
    autoCorrect: "off",
    spellCheck: false,
    style: {
      flex: 1,
      minWidth: 0,
      background: T.card2,
      color: T.ink,
      border: `1px solid ${T.border}`,
      padding: "10px 12px",
      borderRadius: 10,
      fontFamily: T.mono,
      fontSize: 12,
      minHeight: 44
    }
  }), /*#__PURE__*/React.createElement("button", {
    disabled: jobRunning || !urlOk,
    onClick: () => apply({
      custom_url: url.trim()
    }, url.trim()),
    style: {
      ...btn(T, "ok"),
      flex: "0 0 auto",
      opacity: jobRunning || !urlOk ? 0.5 : 1
    }
  }, L.site_apply))), /*#__PURE__*/React.createElement("div", {
    style: card
  }, /*#__PURE__*/React.createElement("button", {
    type: "button",
    onClick: () => setShowBackups(v => !v),
    "aria-expanded": showBackups,
    style: {
      width: "100%",
      minHeight: 44,
      padding: "4px 0",
      background: "transparent",
      border: 0,
      display: "flex",
      justifyContent: "space-between",
      alignItems: "center",
      cursor: "pointer",
      textAlign: "left"
    }
  }, /*#__PURE__*/React.createElement("span", {
    style: {
      fontSize: 14,
      fontWeight: 700,
      color: T.ink
    }
  }, L.site_backups, " (", backups.length, ")"), /*#__PURE__*/React.createElement("span", {
    style: {
      color: T.ink3,
      fontSize: 15
    }
  }, showBackups ? "▾" : "▸")), showBackups && (backups.length === 0 ? /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginTop: 8
    }
  }, L.site_no_backups) : /*#__PURE__*/React.createElement("div", {
    style: {
      marginTop: 8
    }
  }, backups.map((b, i) => /*#__PURE__*/React.createElement("div", {
    key: b.path,
    style: {
      display: "flex",
      alignItems: "center",
      gap: 10,
      padding: "8px 0",
      borderTop: i > 0 ? `1px solid ${T.hair}` : "none"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      minWidth: 0
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      fontFamily: T.mono,
      color: T.ink,
      whiteSpace: "nowrap",
      overflow: "hidden",
      textOverflow: "ellipsis"
    }
  }, b.name), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 11,
      color: T.ink3,
      fontFamily: T.mono
    }
  }, formatBytes(b.size), " \xB7 ", new Date(b.ts * 1000).toLocaleString(L.time_locale))), /*#__PURE__*/React.createElement("button", {
    disabled: jobRunning,
    onClick: () => apply({
      restore: b.path
    }, b.name, L.site_restore_q),
    style: {
      ...btn(T, "warn"),
      fontSize: 12,
      minHeight: 40,
      padding: "0 12px",
      flexShrink: 0,
      opacity: jobRunning ? 0.6 : 1
    }
  }, "\u21BB ", L.site_restore)))))))));
}
function TlsModeScreen({
  T,
  L,
  themePref,
  onThemeClick,
  navigate
}) {
  const [info, setInfo] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState("");
  const busyRef = useRef(false);
  const mountedRef = useRef(true);
  const load = async () => {
    setErr(null);
    try {
      const res = await rpc("tls.get", {});
      if (mountedRef.current) setInfo(res);
    } catch (e) {
      if (mountedRef.current) setErr(e);
    }
  };
  useEffect(() => {
    mountedRef.current = true;
    load();
    return () => {
      mountedRef.current = false;
    };
  }, []);
  const pick = async v => {
    if (busyRef.current || busy || info && info.tls_version === v) return;
    busyRef.current = true;
    haptic();
    setBusy(v);
    try {
      const next = await rpc("tls.set", {
        tls_version: v
      });
      if (mountedRef.current) setInfo(next);
      toast(L.tls_switched_fmt.replace("{v}", v), "ok");
    } catch (e) {
      toast(L.err + e.message, "err");
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy("");
    }
  };
  if (err) return /*#__PURE__*/React.createElement(LoadErrorView, {
    T: T,
    L: L,
    error: err,
    onRetry: load,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  if (!info) return /*#__PURE__*/React.createElement(LoadingPane, {
    T: T,
    L: L,
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  });
  const card = {
    background: T.card,
    border: `1px solid ${T.border}`,
    borderRadius: 14,
    padding: 14,
    marginBottom: 12,
    boxShadow: T.shadow
  };
  const opts = [["1.2-1.3", L.tls_12_13_title, L.tls_12_13_desc], ["1.2", L.tls_12_title, L.tls_12_desc], ["1.3", L.tls_13_title, L.tls_13_desc]];
  const cur = info.tls_version || "1.2-1.3";
  return /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      flexDirection: "column",
      height: "100%",
      background: T.bg,
      color: T.ink,
      fontFamily: T.font
    }
  }, /*#__PURE__*/React.createElement(Header, {
    T: T,
    L: L,
    title: L.tls_title,
    sub: info.domain || info.mode || "lite",
    onBack: () => navigate("#/"),
    themePref: themePref,
    onThemeClick: onThemeClick
  }), /*#__PURE__*/React.createElement("div", {
    style: {
      flex: 1,
      overflowY: "auto",
      padding: "14px 14px calc(32px + env(safe-area-inset-bottom))"
    }
  }, !info.available ? /*#__PURE__*/React.createElement("div", {
    style: card
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 13,
      color: T.ink2,
      lineHeight: 1.5
    }
  }, info.mode === "pro" && !info.error ? L.inbound_not_found : L.tls_pro_only), info.error && /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.danger,
      marginTop: 8
    }
  }, info.error)) : /*#__PURE__*/React.createElement(React.Fragment, null, /*#__PURE__*/React.createElement("div", {
    style: card
  }, /*#__PURE__*/React.createElement("h3", {
    style: {
      fontSize: 14,
      margin: "0 0 8px",
      color: T.ink
    }
  }, L.tls_current), /*#__PURE__*/React.createElement("div", {
    style: {
      display: "flex",
      alignItems: "center",
      justifyContent: "space-between",
      gap: 10,
      flexWrap: "wrap"
    }
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 16,
      fontWeight: 700,
      fontFamily: T.mono,
      color: T.ink
    }
  }, "TLS ", cur), /*#__PURE__*/React.createElement(Pill, {
    T: T,
    kind: info.vision ? "ok" : "warn"
  }, info.vision ? L.tls_vision_on : L.tls_vision_off)), /*#__PURE__*/React.createElement("div", {
    style: {
      fontSize: 12,
      color: T.ink3,
      marginTop: 8,
      lineHeight: 1.45
    }
  }, L.tls_sub_hint)), opts.map(([val, title, desc]) => {
    const active = cur === val;
    return /*#__PURE__*/React.createElement("div", {
      key: val,
      style: {
        ...card,
        borderColor: active ? T.accent : T.border
      }
    }, /*#__PURE__*/React.createElement("div", {
      style: {
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 8,
        marginBottom: 6
      }
    }, /*#__PURE__*/React.createElement("div", {
      style: {
        fontSize: 14,
        fontWeight: 700,
        color: T.ink
      }
    }, title), active && /*#__PURE__*/React.createElement(Pill, {
      T: T,
      kind: "ok"
    }, L.tls_active_badge)), /*#__PURE__*/React.createElement("div", {
      style: {
        fontSize: 12.5,
        color: T.ink2,
        lineHeight: 1.45,
        marginBottom: 10
      }
    }, desc), /*#__PURE__*/React.createElement("button", {
      disabled: active || !!busy,
      onClick: () => pick(val),
      style: {
        ...btn(T, active ? "secondary" : "ok"),
        width: "100%",
        opacity: active || !!busy ? 0.65 : 1
      }
    }, busy === val ? L.saving : active ? L.tls_active_badge : L.btn_apply));
  }))));
}
function App() {
  const {
    pref,
    resolved,
    cycle,
    setPref
  } = useTheme();
  const [lang, setLangState] = useState(TG_LANG);
  const [disclaimerDeclined, setDisclaimerDeclined] = useState(false);
  const setLang = nextLang => {
    const normalized = nextLang === "en" ? "en" : "ru";
    TG_LANG = normalized;
    try {
      localStorage.setItem("gov_lang", normalized);
    } catch (e) {}
    setLangState(normalized);
  };
  const T = window.TOKENS && window.TOKENS[resolved] || DEFAULT_TOKENS[resolved];
  const L = STR[lang] || STR.ru;
  const {
    hash,
    navigate
  } = useRoute();
  const onThemeClick = () => {
    cycle();
    const next = pref === "system" ? "light" : pref === "light" ? "dark" : "system";
    const names = {
      system: L.theme_sys_lc,
      light: L.theme_light_lc,
      dark: L.theme_dark_lc
    };
    toast(L.theme_prefix + names[next], "ok");
  };
  let screen;
  if (hash === "#/" || hash === "" || hash === "#") {
    screen = /*#__PURE__*/React.createElement(HomeScreen, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/clients/")) {
    const [uuidPart, qs = ""] = hash.slice(10).split("?");
    let inboundId = "";
    try {
      inboundId = new URLSearchParams(qs).get("inbound_id") || "";
    } catch (e) {}
    screen = /*#__PURE__*/React.createElement(ClientCardScreen, {
      T: T,
      L: L,
      lang: lang,
      uuid: uuidPart,
      inboundId: inboundId,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/clients")) {
    screen = /*#__PURE__*/React.createElement(ClientsListScreen, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/system")) {
    screen = /*#__PURE__*/React.createElement(SystemScreenReal, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/admins")) {
    screen = /*#__PURE__*/React.createElement(AdminsScreenReal, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/inbounds/")) {
    const id = hash.slice(11).split("?")[0];
    screen = /*#__PURE__*/React.createElement(InboundDetailScreen, {
      T: T,
      L: L,
      id: id,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/inbounds")) {
    screen = /*#__PURE__*/React.createElement(InboundsScreenReal, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/backup")) {
    screen = /*#__PURE__*/React.createElement(BackupScreenReal, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/repair")) {
    screen = /*#__PURE__*/React.createElement(RepairScreen, {
      T: T,
      L: L,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/notifications")) {
    screen = /*#__PURE__*/React.createElement(NotificationsScreen, {
      T: T,
      L: L,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/panel")) {
    screen = /*#__PURE__*/React.createElement(PanelAccessScreen, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/tls")) {
    screen = /*#__PURE__*/React.createElement(TlsModeScreen, {
      T: T,
      L: L,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/site")) {
    screen = /*#__PURE__*/React.createElement(SiteTemplateScreen, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/settings")) {
    screen = /*#__PURE__*/React.createElement(SettingsScreen, {
      T: T,
      L: L,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate,
      onSetTheme: setPref,
      langPref: lang,
      onLangChange: setLang
    });
  } else if (hash.startsWith("#/about")) {
    screen = /*#__PURE__*/React.createElement(AboutScreenReal, {
      T: T,
      L: L,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  } else if (hash.startsWith("#/disclaimer")) {
    screen = /*#__PURE__*/React.createElement(DisclaimerScreenReal, {
      T: T,
      L: L,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate,
      onDeclinedChange: setDisclaimerDeclined
    });
  } else {
    screen = /*#__PURE__*/React.createElement(HomeScreen, {
      T: T,
      L: L,
      lang: lang,
      themePref: pref,
      onThemeClick: onThemeClick,
      navigate: navigate
    });
  }
  useEffect(() => {
    TG_LANG = lang;
    if (typeof document !== "undefined" && document.documentElement) {
      document.documentElement.lang = lang;
    }
  }, [lang]);
  useEffect(() => {
    if (document.documentElement && document.documentElement.style) {
      document.documentElement.style.background = T.bg;
      document.documentElement.style.colorScheme = T.isDark ? "dark" : "light";
    }
    document.body.style.background = T.bg;
    document.body.style.color = T.ink;
    document.body.style.fontFamily = T.font;
    try {
      if (TG && typeof TG.setHeaderColor === "function") TG.setHeaderColor(T.chromeBg);
      if (TG && typeof TG.setBackgroundColor === "function") TG.setBackgroundColor(T.bg);
    } catch (e) {}
  }, [T]);
  useEffect(() => {
    try {
      if (typeof document === "undefined" || !document.head || typeof document.createElement !== "function") return;
      const id = "govless-google-fonts";
      if (document.getElementById && document.getElementById(id)) return;
      const link = document.createElement("link");
      link.id = id;
      link.rel = "stylesheet";
      link.href = "https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&family=Manrope:wght@400;500;600;700;800&display=swap";
      document.head.appendChild(link);
    } catch (e) {}
  }, []);

  // T3714/T3744/R4-BW-08: sync TG.BackButton with parent-route map, modal stack & disclaimer decline
  useEffect(() => {
    if (!TG || !TG.BackButton) return;
    const syncBackBtn = () => {
      const isHome = hash === "#/" || hash === "" || hash === "#";
      if ((isHome || disclaimerDeclined) && ModalBus.stack.length === 0) {
        TG.BackButton.hide();
      } else {
        TG.BackButton.show();
      }
    };
    syncBackBtn();
    ModalBus.listeners.add(syncBackBtn);
    const onBack = () => {
      if (ModalBus.stack.length > 0) {
        dismissTopModal();
        return;
      }
      if (disclaimerDeclined) return;
      const parent = parentRouteForHash(hash);
      navigate(parent || "#/", {
        replace: true
      });
    };
    TG.BackButton.onClick(onBack);
    return () => {
      ModalBus.listeners.delete(syncBackBtn);
      try {
        TG.BackButton.offClick(onBack);
      } catch (e) {}
    };
  }, [hash, disclaimerDeclined]);
  return /*#__PURE__*/React.createElement(React.Fragment, null, screen, /*#__PURE__*/React.createElement(ToastHost, null), /*#__PURE__*/React.createElement(ModalHost, null), /*#__PURE__*/React.createElement("style", null, `
        @keyframes spin { to { transform: rotate(360deg); } }
        @keyframes fadein { from { opacity: 0; } to { opacity: 1; } }
        @keyframes slidein { from { transform: translateY(24px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
        @keyframes toastin { from { opacity: 0; transform: translateY(-12px) scale(0.96); } to { opacity: 1; transform: translateY(0) scale(1); } }
        html, body { margin: 0; padding: 0; overscroll-behavior-y: contain; -webkit-tap-highlight-color: transparent; }
        * { box-sizing: border-box; }
        button { font-family: inherit; }
        button:active:not(:disabled) { transform: scale(0.97); opacity: 0.88; }
        @keyframes shimmer { 0%,100% { opacity: 1; } 50% { opacity: 0.55; } }
        @media (prefers-reduced-motion: reduce) {
          *, *::before, *::after { animation-duration: 0.001ms !important; animation-delay: 0ms !important; animation-iteration-count: 1 !important; }
        }
      `));
}
ReactDOM.createRoot(document.getElementById("root")).render(/*#__PURE__*/React.createElement(App, null));
