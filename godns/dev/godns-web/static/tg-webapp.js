// Telegram Mini App integration with ZERO external telegram.org CDN dependency.
// Reads initData and themeParams parsed from location.hash by index.html into sessionStorage,
// falls back to window.Telegram.WebApp if injected natively, and communicates with the Telegram
// host via WebView postEvent / postMessage.

const TG_INIT_KEY = 'godns-tg-init';
const TG_PARAMS_KEY = 'godns-tg-theme-params';
const TG_HEX_RE = /^#[0-9a-f]{6}$/i;
const TG_COLOR_KEYS = ['bg_color', 'secondary_bg_color', 'text_color', 'hint_color', 'button_color', 'button_text_color'];

const themeListeners = new Set();

function safeSessionGet(key) {
  try { return sessionStorage.getItem(key) || ''; } catch (e) { return ''; }
}

function safeSessionSet(key, val) {
  try { sessionStorage.setItem(key, val); } catch (e) { /* private mode */ }
}

export function sanitizeTgColors(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const out = {};
  let any = false;
  TG_COLOR_KEYS.forEach((k) => {
    const v = raw[k];
    if (typeof v === 'string' && TG_HEX_RE.test(v)) {
      out[k] = v;
      any = true;
    }
  });
  return any ? out : null;
}

export function getTgInitData() {
  const stored = safeSessionGet(TG_INIT_KEY);
  if (stored) return stored;
  const wa = typeof window !== 'undefined' && window.Telegram && window.Telegram.WebApp;
  if (wa && typeof wa.initData === 'string' && wa.initData) {
    safeSessionSet(TG_INIT_KEY, wa.initData);
    return wa.initData;
  }
  return '';
}

export function isTelegramWebApp() {
  return Boolean(getTgInitData());
}

export function getTgThemeParams() {
  try {
    const parsed = JSON.parse(safeSessionGet(TG_PARAMS_KEY) || 'null');
    const clean = sanitizeTgColors(parsed);
    if (clean) return clean;
  } catch (e) { /* ignore malformed json */ }
  const wa = typeof window !== 'undefined' && window.Telegram && window.Telegram.WebApp;
  if (wa && wa.themeParams) {
    const clean = sanitizeTgColors(wa.themeParams);
    if (clean) return clean;
  }
  return null;
}

export function tgPostEvent(eventType, eventData) {
  const payload = JSON.stringify({ eventType, eventData: eventData || {} });
  try {
    if (window.TelegramWebviewProxy && typeof window.TelegramWebviewProxy.postEvent === 'function') {
      window.TelegramWebviewProxy.postEvent(eventType, JSON.stringify(eventData || {}));
    } else if (window.external && 'notify' in window.external && typeof window.external.notify === 'function') {
      window.external.notify(payload);
    } else if (window.parent && window.parent !== window) {
      window.parent.postMessage(payload, 'https://web.telegram.org');
    }
  } catch (e) { /* outside Telegram host */ }
}

export function syncTgChromeColors(hexColor) {
  if (!isTelegramWebApp() || !TG_HEX_RE.test(hexColor || '')) return;
  tgPostEvent('web_app_set_header_color', { color: hexColor });
  tgPostEvent('web_app_set_background_color', { color: hexColor });
  const wa = window.Telegram && window.Telegram.WebApp;
  if (wa) {
    try {
      if (wa.setHeaderColor) wa.setHeaderColor(hexColor);
      if (wa.setBackgroundColor) wa.setBackgroundColor(hexColor);
    } catch (e) { /* legacy client */ }
  }
}

export function tgHaptic(kind = 'tap') {
  if (!isTelegramWebApp()) return;
  const wa = window.Telegram && window.Telegram.WebApp;
  if (wa && wa.HapticFeedback) {
    try {
      if (kind === 'ok') wa.HapticFeedback.notificationOccurred('success');
      else if (kind === 'bad') wa.HapticFeedback.notificationOccurred('error');
      else if (kind === 'warn') wa.HapticFeedback.notificationOccurred('warning');
      else wa.HapticFeedback.impactOccurred(kind === 'heavy' ? 'medium' : 'light');
      return;
    } catch (e) { /* fallback to postEvent */ }
  }
  if (kind === 'ok' || kind === 'bad' || kind === 'warn') {
    const map = { ok: 'success', bad: 'error', warn: 'warning' };
    tgPostEvent('web_app_trigger_haptic_feedback', { type: 'notification', notification_type: map[kind] });
  } else {
    tgPostEvent('web_app_trigger_haptic_feedback', { type: 'impact', impact_style: kind === 'heavy' ? 'medium' : 'light' });
  }
}

export function onTgThemeChange(fn) {
  themeListeners.add(fn);
  return () => themeListeners.delete(fn);
}

export function initTelegram() {
  const inside = isTelegramWebApp();
  if (!inside) return { inside: false, haptic() {}, close() {} };

  document.documentElement.dataset.tg = '1';
  tgPostEvent('web_app_ready');
  tgPostEvent('web_app_expand');
  tgPostEvent('web_app_setup_swipe_behavior', { allow_vertical_swipe: false });

  const wa = window.Telegram && window.Telegram.WebApp;
  if (wa) {
    try {
      if (wa.ready) wa.ready();
      if (wa.expand) wa.expand();
      if (wa.disableVerticalSwipes) wa.disableVerticalSwipes();
    } catch (e) { /* ignore */ }
  }

  const handleReceive = (eventType, eventData) => {
    if (eventType !== 'theme_changed') return;
    const clean = sanitizeTgColors(eventData && eventData.theme_params);
    if (!clean) return;
    safeSessionSet(TG_PARAMS_KEY, JSON.stringify(clean));
    themeListeners.forEach((fn) => {
      try { fn(clean); } catch (e) { /* ignore */ }
    });
  };

  try {
    window.Telegram = window.Telegram || {};
    window.Telegram.WebView = window.Telegram.WebView || {};
    const prev = window.Telegram.WebView.receiveEvent;
    window.Telegram.WebView.receiveEvent = (evType, evData) => {
      if (typeof prev === 'function') { try { prev(evType, evData); } catch (e) { /* ignore */ } }
      handleReceive(evType, evData);
    };
  } catch (e) { /* read-only object */ }

  window.addEventListener('message', (ev) => {
    if (ev.source !== window.parent) return;
    try {
      const parsed = typeof ev.data === 'string' ? JSON.parse(ev.data) : ev.data;
      if (parsed && parsed.eventType) handleReceive(parsed.eventType, parsed.eventData);
    } catch (e) { /* foreign postMessage */ }
  });

  return {
    inside: true,
    haptic: tgHaptic,
    close() {
      if (wa && wa.close) wa.close();
      else tgPostEvent('web_app_close');
    },
  };
}
