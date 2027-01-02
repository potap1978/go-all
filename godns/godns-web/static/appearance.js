// Appearance engine & "Вид" (Appearance) customizer for goDNS pro.
// Supports light/dark/system/Telegram themes, Ocean cyan-blue default accent ('dns') plus
// curated presets ('ga', 'blue', 'sky', 'lavender', 'mint', 'coral', 'graphite', 'custom' hue),
// density, card styles, button radius, font scale, and persists to /api/appearance + localStorage.

import { t } from './i18n.js';
import * as api from './api.js';
import { isTelegramWebApp, getTgThemeParams, syncTgChromeColors, onTgThemeChange } from './tg-webapp.js';
import { el, ic, icon, U, openSheet, toast } from './ui.js';

export const LOOK_KEY = 'godns-appearance-v1';
const LOOK_DIRTY_KEY = 'godns-appearance-dirty-at';
const LOOK_DIRTY_TTL_MS = 15000;
const TG_THEME_KEY = 'godns-tg-theme';
const PHONE_MQ = '(max-width: 699.98px)';
const NARROW_MQ = '(max-width: 899.98px)';

export const LOOK_DEFAULTS = {
  theme: 'system',
  accent: 'dns',
  hue: 205,
  tint: 'neutral',
  density: 'detailed',
  btn: 'pill',
  cards: 'shadow',
  fs: 'm',
  radius: 10,
  vibrant: false,
  motion: true,
  nav: 'full',
};

const LOOK_ENUM = {
  theme: ['light', 'dark', 'system', 'telegram'],
  accent: ['dns', 'ga', 'blue', 'sky', 'lavender', 'mint', 'coral', 'graphite', 'custom'],
  tint: ['neutral', 'warm', 'cool'],
  density: ['min', 'balanced', 'detailed'],
  btn: ['pill', 'round'],
  cards: ['shadow', 'border', 'flat'],
  nav: ['full', 'icons', 'top'],
  fs: ['s', 'm', 'l'],
};

const FG_LIGHT = 'oklch(0.9911 0 0)';
const FG_DARK = 'oklch(0.2103 0.0059 285.89)';
const FG_INK = 'oklch(0.14 0.01 286)';

export function accentsFor(th, hue) {
  if (th === 'dark') {
    return {
      dns: ['oklch(0.64 0.145 232)', FG_INK],
      ga: ['oklch(0.64 0.13 222)', FG_INK],
      blue: ['oklch(0.68 0.175 253.83)', FG_INK],
      sky: ['oklch(0.72 0.13 228)', FG_DARK],
      lavender: ['oklch(0.66 0.18 293)', FG_INK],
      mint: ['oklch(0.74 0.15 163)', FG_DARK],
      coral: ['oklch(0.68 0.18 33)', FG_INK],
      graphite: ['oklch(0.95 0 0)', FG_DARK],
      custom: [`oklch(0.66 0.16 ${hue})`, FG_INK],
    };
  }
  return {
    dns: ['oklch(0.48 0.145 232)', FG_LIGHT],
    ga: ['oklch(0.47 0.13 222)', FG_LIGHT],
    blue: ['oklch(0.49 0.195 253.83)', FG_LIGHT],
    sky: ['oklch(0.47 0.13 228)', FG_LIGHT],
    lavender: ['oklch(0.49 0.19 293)', FG_LIGHT],
    mint: ['oklch(0.46 0.125 163)', FG_LIGHT],
    coral: ['oklch(0.50 0.185 33)', FG_LIGHT],
    graphite: ['oklch(0.24 0.006 286)', FG_LIGHT],
    custom: [`oklch(0.48 0.155 ${hue})`, FG_LIGHT],
  };
}

const PRESETS = [
  { id: 'dns', label: () => t('ui_lk_preset_ocean'), accent: 'dns', tint: 'neutral', radius: 10, btn: 'pill', cards: 'shadow' },
  { id: 'ga', label: () => t('ui_lk_preset_lagoon'), accent: 'ga', tint: 'neutral', radius: 8, btn: 'pill', cards: 'shadow' },
  { id: 'hero', label: () => t('ui_lk_preset_indigo'), accent: 'blue', tint: 'neutral', radius: 8, btn: 'pill', cards: 'border' },
  { id: 'sky', label: () => t('ui_lk_acc_sky'), accent: 'sky', tint: 'cool', radius: 10, btn: 'pill', cards: 'shadow' },
  { id: 'lavender', label: () => t('ui_lk_acc_lavender'), accent: 'lavender', tint: 'cool', radius: 10, btn: 'pill', cards: 'shadow' },
  { id: 'mint', label: () => t('ui_lk_acc_mint'), accent: 'mint', tint: 'neutral', radius: 12, btn: 'round', cards: 'flat' },
  { id: 'graphite', label: () => t('ui_lk_acc_graphite'), accent: 'graphite', tint: 'neutral', radius: 4, btn: 'round', cards: 'border' },
  { id: 'paper', label: () => t('ui_lk_preset_paper'), accent: 'coral', tint: 'warm', radius: 6, btn: 'round', cards: 'flat' },
];

function accentLabel(key) {
  const map = {
    dns: () => t('ui_lk_acc_ocean'),
    ga: () => t('ui_lk_acc_lagoon'),
    blue: () => t('ui_lk_acc_blue'),
    sky: () => t('ui_lk_acc_sky'),
    lavender: () => t('ui_lk_acc_lavender'),
    mint: () => t('ui_lk_acc_mint'),
    coral: () => t('ui_lk_acc_coral'),
    graphite: () => t('ui_lk_acc_graphite'),
    custom: () => t('ui_lk_acc_custom'),
  };
  return (map[key] || map.dns)();
}

const mq = (q) => { try { return matchMedia(q).matches; } catch (e) { return false; } };
const lsGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } };
const lsDel = (k) => { try { localStorage.removeItem(k); } catch (e) { /* private mode */ } };

function readPendingLocalLook() {
  const dirtyAt = parseInt(lsGet(LOOK_DIRTY_KEY) || '0', 10);
  if (!dirtyAt || dirtyAt <= Date.now() - LOOK_DIRTY_TTL_MS) return null;
  try {
    const parsed = JSON.parse(lsGet(LOOK_KEY) || 'null');
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (e) {
    return null;
  }
}

export function normLook(raw) {
  const src = raw && typeof raw === 'object' ? raw : {};
  const out = { ...LOOK_DEFAULTS };
  Object.keys(LOOK_ENUM).forEach((k) => {
    if (LOOK_ENUM[k].includes(src[k])) out[k] = src[k];
  });
  const hue = Math.round(Number(src.hue));
  if (Number.isFinite(hue) && hue >= 0 && hue < 360) out.hue = hue;
  const rad = Math.round(Number(src.radius));
  if (Number.isFinite(rad) && rad >= 0 && rad <= 16) out.radius = rad;
  if (typeof src.vibrant === 'boolean') out.vibrant = src.vibrant;
  if (typeof src.motion === 'boolean') out.motion = src.motion;
  return out;
}

const pendingInitial = readPendingLocalLook();
const initialRaw = pendingInitial
  || (typeof window !== 'undefined' && window.__GODNS_APPEARANCE__)
  || (() => { try { return JSON.parse(lsGet(LOOK_KEY) || 'null'); } catch (e) { return null; } })();

let look = normLook(initialRaw);
let serverTheme = look.theme === 'telegram' ? 'system' : look.theme;
if (isTelegramWebApp()) {
  const savedTg = lsGet(TG_THEME_KEY);
  look.theme = LOOK_ENUM.theme.includes(savedTg) ? savedTg : 'telegram';
} else if (look.theme === 'telegram') {
  look.theme = 'system';
}

const changeListeners = new Set();
let saveTimer = null;
let lookDrawer = null;
let diceState = { face: 5, roll: 0 };

export const getLook = () => ({ ...look });
export const onLookChange = (fn) => { changeListeners.add(fn); return () => changeListeners.delete(fn); };

function hexLuminance(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
  if (!m) return 1;
  const n = parseInt(m[1], 16);
  return ((n >> 16) * 0.299 + ((n >> 8) & 255) * 0.587 + (n & 255) * 0.114) / 255;
}

export function getResolvedTheme() {
  const tg = getTgThemeParams();
  if (look.theme === 'telegram' && isTelegramWebApp() && tg && tg.bg_color) {
    return hexLuminance(tg.bg_color) < 0.5 ? 'dark' : 'light';
  }
  if (look.theme === 'system' || look.theme === 'telegram') {
    return mq('(prefers-color-scheme: dark)') ? 'dark' : 'light';
  }
  return look.theme === 'dark' ? 'dark' : 'light';
}

export function getNavMode() {
  if (mq(PHONE_MQ)) return 'phone';
  if ((look.nav === 'full' || look.nav === 'top') && mq(NARROW_MQ)) return 'icons';
  return look.nav;
}

function colorToHex(cssColor) {
  if (/^#[0-9a-f]{6}$/i.test(cssColor)) return cssColor;
  try {
    const cv = document.createElement('canvas');
    cv.width = 1;
    cv.height = 1;
    const ctx = cv.getContext('2d');
    ctx.fillStyle = '#000';
    ctx.fillStyle = cssColor;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
    return `#${[r, g, b].map((v) => v.toString(16).padStart(2, '0')).join('')}`;
  } catch (e) {
    return '';
  }
}

export function applyLookToDom() {
  const root = document.documentElement;
  const th = getResolvedTheme();
  const tg = getTgThemeParams();
  const useTg = isTelegramWebApp() && look.theme === 'telegram' && Boolean(tg && tg.bg_color);

  root.dataset.hero = '';
  root.dataset.theme = th;
  root.dataset.tint = look.tint;
  root.dataset.density = look.density;
  root.dataset.btn = look.btn;
  root.dataset.cards = look.cards;
  root.dataset.fs = look.fs;
  root.dataset.vibrant = look.vibrant ? 'true' : 'false';
  root.dataset.motion = look.motion ? 'on' : 'off';
  root.dataset.device = mq(PHONE_MQ) ? 'phone' : 'desktop';
  root.dataset.nav = look.nav;
  root.dataset.tgc = useTg ? 'on' : 'off';

  const AC = accentsFor(th, look.hue);
  let [acc, accFg] = AC[look.accent] || AC.dns;
  if (useTg) {
    if (tg.button_color) acc = tg.button_color;
    if (tg.button_text_color) accFg = tg.button_text_color;
    root.style.setProperty('--tg-bg', tg.bg_color);
    root.style.setProperty('--tg-secondary-bg', tg.secondary_bg_color || tg.bg_color);
    root.style.setProperty('--tg-text', tg.text_color || (th === 'dark' ? '#ffffff' : '#000000'));
    root.style.setProperty('--tg-hint', tg.hint_color || '#8e8e93');
  } else {
    ['--tg-bg', '--tg-secondary-bg', '--tg-text', '--tg-hint'].forEach((prop) => root.style.removeProperty(prop));
  }

  root.style.setProperty('--accent', acc);
  root.style.setProperty('--accent-foreground', accFg);
  root.style.setProperty('--radius', `${look.radius}px`);

  if (isTelegramWebApp()) {
    const bg = getComputedStyle(document.body || root).backgroundColor;
    const hex = colorToHex(bg);
    if (hex) syncTgChromeColors(hex);
  }
}

function scheduleServerSave(delayMs = 150) {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    const stampBefore = lsGet(LOOK_DIRTY_KEY);
    const payload = {
      ...look,
      theme: isTelegramWebApp() ? (serverTheme || 'system') : look.theme,
    };
    try {
      await api.post('/appearance', payload);
      if (typeof window !== 'undefined') window.__GODNS_APPEARANCE__ = payload;
      if (lsGet(LOOK_DIRTY_KEY) === stampBefore) lsDel(LOOK_DIRTY_KEY);
    } catch (e) {
      // Kept locally in localStorage if server endpoint is unreachable
    }
  }, delayMs);
}

if (pendingInitial) {
  scheduleServerSave(40);
}

export function setLook(patch, opts = {}) {
  look = normLook({ ...look, ...patch });
  if (isTelegramWebApp() && patch.theme) {
    lsSet(TG_THEME_KEY, look.theme);
  } else if (!isTelegramWebApp() && patch.theme && patch.theme !== 'telegram') {
    serverTheme = look.theme;
  }
  const stored = {
    ...look,
    theme: isTelegramWebApp() ? (serverTheme || 'system') : look.theme,
  };
  lsSet(LOOK_KEY, JSON.stringify(stored));
  if (!opts.local) {
    lsSet(LOOK_DIRTY_KEY, String(Date.now()));
    if (typeof window !== 'undefined') window.__GODNS_APPEARANCE__ = stored;
  }
  applyLookToDom();
  if (!opts.live) {
    if (lookDrawer && lookDrawer.redraw) lookDrawer.redraw();
    changeListeners.forEach((fn) => {
      try { fn(look); } catch (e) { /* ignore */ }
    });
  }
  if (!opts.local) scheduleServerSave();
}

export async function loadServerAppearance() {
  if (readPendingLocalLook()) return;
  const res = await api.getQuiet('/appearance');
  if (readPendingLocalLook()) return;
  const srv = res && (res.data && (res.data.appearance || res.data));
  if (!srv || typeof srv !== 'object' || !srv.accent) return;
  const next = normLook(srv);
  serverTheme = next.theme === 'telegram' ? 'system' : next.theme;
  if (isTelegramWebApp()) next.theme = look.theme;
  if (JSON.stringify(next) !== JSON.stringify(look)) {
    setLook(next, { local: true });
  }
}

// Listen to OS dark-mode changes & Telegram theme changes
try {
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (look.theme === 'system') {
      applyLookToDom();
      changeListeners.forEach((fn) => { try { fn(look); } catch (e) { /* ignore */ } });
    }
  });
} catch (e) { /* legacy */ }

onTgThemeChange(() => {
  if (look.theme === 'telegram') {
    applyLookToDom();
    changeListeners.forEach((fn) => { try { fn(look); } catch (e) { /* ignore */ } });
  }
});

// ── Reusable Appearance Control Blocks (Drawer & Settings Sub-tab) ──────
const TINT_BG = {
  light: {
    neutral: ['oklch(0.97 0 0)', '#fff', 'oklch(0.9 0.004 286)'],
    warm: ['oklch(0.966 0.008 80)', '#fff', 'oklch(0.9 0.012 80)'],
    cool: ['oklch(0.966 0.007 255)', '#fff', 'oklch(0.9 0.011 255)'],
  },
  dark: {
    neutral: ['oklch(0.12 0.005 286)', 'oklch(0.21 0.006 286)', 'oklch(0.3 0.006 286)'],
    warm: ['oklch(0.135 0.006 70)', 'oklch(0.212 0.008 70)', 'oklch(0.3 0.009 70)'],
    cool: ['oklch(0.13 0.012 255)', 'oklch(0.205 0.015 255)', 'oklch(0.3 0.016 255)'],
  },
};

const PIPS = { 1: [4], 2: [0, 8], 3: [0, 4, 8], 4: [0, 2, 6, 8], 5: [0, 2, 4, 6, 8], 6: [0, 2, 3, 5, 6, 8] };

function rollRandomLook() {
  const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];
  let accent = pick(['dns', 'ga', 'blue', 'sky', 'lavender', 'mint', 'coral', 'graphite', 'custom', 'custom']);
  if (accent === look.accent && accent !== 'custom') accent = 'custom';
  const patch = {
    accent,
    hue: Math.floor(Math.random() * 360),
    tint: pick(['neutral', 'warm', 'cool']),
    cards: pick(['shadow', 'border', 'flat']),
    btn: pick(['pill', 'round']),
    radius: pick([4, 6, 8, 10, 12, 14]),
    density: pick(['min', 'balanced', 'detailed']),
  };
  diceState = { face: 1 + Math.floor(Math.random() * 6), roll: diceState.roll + 1 };
  setLook(patch);
  toast(t('ui_lk_random_done'), accent === 'custom' ? `${patch.hue}°` : accentLabel(accent), 'accent');
}

function buildDiceButton() {
  const cube = el('span', { class: 'gx-dice__cube' });
  for (let i = 0; i < 9; i += 1) {
    cube.append(el('i', { class: PIPS[diceState.face].includes(i) ? 'is-on' : '' }));
  }
  cube.style.transform = `rotate(${diceState.roll * 360 + (diceState.roll % 2 ? 16 : -12)}deg)`;
  return el('button', {
    type: 'button',
    class: 'gx-dice',
    onclick: rollRandomLook,
  }, cube, document.createTextNode(t('ui_lk_random')));
}

function buildPresetsGrid(wide) {
  const th = getResolvedTheme();
  const dark = th === 'dark';
  const AC = accentsFor(th, look.hue);
  const grid = el('div', { class: `gx-presets${wide ? ' gx-presets--wide' : ''}` });
  PRESETS.forEach((p) => {
    const on = look.accent === p.accent && look.tint === p.tint && look.radius === p.radius && look.btn === p.btn && look.cards === p.cards;
    const [bg, surface, bd] = TINT_BG[dark ? 'dark' : 'light'][p.tint];
    const surf = p.cards === 'flat' ? (dark ? 'oklch(0.26 0.005 286)' : 'oklch(0.945 0.002 286)') : surface;
    const line = dark ? 'oklch(0.38 0.006 286)' : 'oklch(0.88 0.004 286)';
    const acc = AC[p.accent][0];

    const pic = el('span', { class: 'gx-preset__pic' });
    pic.style.cssText = `border-radius:${p.radius}px;background:${bg}`;
    const col = el('span', { class: 'gx-preset__col' }, el('i'), el('i'), el('i'));
    col.children[0].style.background = acc;
    col.children[1].style.background = line;
    col.children[2].style.background = line;

    const card = el('span', { class: 'gx-preset__card' }, el('i'), el('i', { class: 'is-btn' }));
    card.style.cssText = `border-radius:${Math.max(3, p.radius * 0.8)}px;background:${surf};border-color:${p.cards === 'border' ? bd : 'transparent'}`;
    card.children[0].style.background = line;
    card.children[1].style.background = acc;
    card.children[1].style.borderRadius = p.btn === 'pill' ? '999px' : `${Math.max(3, p.radius * 0.6)}px`;
    pic.append(col, card);

    const nm = el('span', { class: 'gx-preset__name' },
      el('span', { text: p.label() }),
      on ? icon('circle-check-fill', 14) : null);

    grid.append(el('button', {
      type: 'button',
      class: 'gx-preset',
      'aria-pressed': String(on),
      onclick: () => setLook({ accent: p.accent, tint: p.tint, radius: p.radius, btn: p.btn, cards: p.cards }),
    }, pic, nm));
  });
  return grid;
}

function buildSwatches(compact = false) {
  const th = getResolvedTheme();
  const AC = accentsFor(th, look.hue);
  const box = el('div', { class: `gx-swatches${compact ? ' gx-swatches--compact' : ''}`, role: 'radiogroup', 'aria-label': t('ui_lk_accent') });
  LOOK_ENUM.accent.forEach((k) => {
    const on = look.accent === k;
    const [c, fg] = AC[k];
    const lbl = accentLabel(k);
    const btn = el('button', {
      type: 'button',
      class: 'gx-swatch',
      role: 'radio',
      'data-acc': k,
      'aria-checked': String(on),
      'aria-label': lbl,
      title: lbl,
      onclick: () => setLook({ accent: k }),
    });
    btn.style.background = c;
    btn.style.color = fg;
    if (on) {
      btn.style.boxShadow = `0 0 0 2px var(--overlay), 0 0 0 4px ${c}`;
      btn.append(icon('check', 15));
    }
    box.append(btn);
  });
  return box;
}

export function renderAppearanceControls({ wide = false } = {}) {
  const themeOpts = [
    ['light', t('ui_lk_light'), 'sun'],
    ['dark', t('ui_lk_dark'), 'moon'],
    ['system', t('ui_lk_system'), 'display'],
  ];
  if (isTelegramWebApp()) themeOpts.push(['telegram', 'Telegram', 'paper-plane']);

  const mkSeg = (title, key, opts) => el('div', { class: 'gx-look__sec' },
    el('span', { class: 'gx-look__lbl', text: title }),
    U.slide(opts.map(([v, label, ico]) => ({
      label,
      icon: ico,
      on: look[key] === v,
      pick: () => setLook({ [key]: v }),
    })), { aria: title }));

  const swatchBox = buildSwatches(wide);
  const syncSwatchesInPlace = (accKey, hVal) => {
    const AC = accentsFor(getResolvedTheme(), hVal);
    swatchBox.querySelectorAll('.gx-swatch').forEach((btn) => {
      const k = btn.dataset.acc || '';
      const pair = AC[k];
      if (!pair) return;
      const [c, fg] = pair;
      const on = k === accKey;
      btn.setAttribute('aria-checked', String(on));
      btn.style.background = c;
      btn.style.color = fg;
      btn.style.boxShadow = on ? `0 0 0 2px var(--overlay), 0 0 0 4px ${c}` : '';
      if (on && !btn.firstChild) btn.append(icon('check', 15));
      else if (!on && btn.firstChild) btn.innerHTML = '';
    });
  };

  const hueRange = el('input', {
    type: 'range',
    min: '0',
    max: '359',
    value: String(look.hue),
    'aria-label': t('ui_lk_hue'),
  });
  const hueVal = el('span', { text: `${look.hue}°` });
  const applyHueLive = () => {
    const hVal = Number(hueRange.value) || 0;
    hueVal.textContent = `${hVal}°`;
    // live:true updates CSS vars + persists without destroying the focused range input
    setLook({ accent: 'custom', hue: hVal }, { live: true });
    syncSwatchesInPlace('custom', hVal);
  };
  hueRange.addEventListener('input', applyHueLive);
  hueRange.addEventListener('change', applyHueLive);

  const radRange = el('input', {
    type: 'range',
    min: '0',
    max: '16',
    step: '2',
    value: String(look.radius),
    'aria-label': t('ui_lk_radius'),
  });
  const radVal = el('span', { text: `${look.radius}px` });
  const radFill = el('span', { class: 'gx-range__fill' });
  radFill.style.width = `${Math.max(0, Math.min(100, (look.radius / 16) * 100))}%`;
  const applyRadLive = () => {
    const rVal = Number(radRange.value) || 0;
    radVal.textContent = `${rVal}px`;
    radFill.style.width = `${Math.max(0, Math.min(100, (rVal / 16) * 100))}%`;
    setLook({ radius: rVal }, { live: true });
  };
  radRange.addEventListener('input', applyRadLive);
  radRange.addEventListener('change', applyRadLive);

  const DENS = [
    ['min', t('ui_lk_dens_min'), t('ui_lk_dens_min_d'), [['span 2', '28px'], ['span 2', '28px']]],
    ['balanced', t('ui_lk_dens_bal'), t('ui_lk_dens_bal_d'), [['span 1', '11px'], ['span 1', '11px'], ['span 1', '11px'], ['span 1', '11px'], ['span 2', '15px'], ['span 2', '15px']]],
    ['detailed', t('ui_lk_dens_det'), t('ui_lk_dens_det_d'), [['span 1', '7px'], ['span 1', '7px'], ['span 1', '7px'], ['span 1', '7px'], ['span 2', '10px'], ['span 2', '10px'], ['span 1', '8px'], ['span 1', '8px'], ['span 1', '8px'], ['span 1', '8px']]],
  ];

  const densGrid = el('div', { class: `gx-dens${wide ? ' gx-dens--wide' : ''}` });
  DENS.forEach(([k, nm, desc, cellsSpec]) => {
    const cells = el('span', { class: 'gx-dens__cells gx-dens__cells--tight' });
    cellsSpec.forEach(([col, hPx]) => {
      const bar = el('i');
      bar.style.gridColumn = col;
      bar.style.height = hPx;
      cells.append(bar);
    });
    densGrid.append(el('button', {
      type: 'button',
      class: 'gx-dens__i',
      'aria-pressed': String(look.density === k),
      onclick: () => setLook({ density: k }),
    },
    cells,
    el('span', { class: 'gx-dens__n', text: nm }),
    wide ? el('span', { class: 'gx-dens__d', text: desc }) : null));
  });

  const presetsSec = el('div', { class: 'gx-look__sec' },
    el('div', { class: 'gx-look__cap' }, el('span', { text: t('ui_lk_presets') }), buildDiceButton()),
    buildPresetsGrid(wide));
  const accentSec = el('div', { class: 'gx-look__sec' },
    el('span', { class: 'gx-look__lbl', text: t('ui_lk_accent') }),
    swatchBox,
    el('div', { class: 'gx-hue' },
      el('div', { class: 'gx-hue__l' }, el('span', { text: t('ui_lk_hue') }), hueVal),
      el('div', { class: 'gx-range' }, el('span', { class: 'gx-range__track' }), hueRange)));
  const radiusSec = el('div', { class: 'gx-look__sec' },
    el('div', { class: 'gx-hue__l' }, el('span', { class: 'gx-look__lbl', text: t('ui_lk_radius') }), radVal),
    el('div', { class: 'gx-range' },
      el('span', { class: 'gx-range__track gx-range__track--plain' }),
      radFill,
      radRange));
  const themeSeg = mkSeg(t('ui_lk_theme'), 'theme', themeOpts);
  const tintSeg = mkSeg(t('ui_lk_tint'), 'tint', [['neutral', t('ui_lk_neutral')], ['warm', t('ui_lk_warm')], ['cool', t('ui_lk_cool')]]);
  const cardsSeg = mkSeg(t('ui_lk_cards'), 'cards', [['shadow', t('ui_lk_shadow')], ['border', t('ui_lk_border')], ['flat', t('ui_lk_flat')]]);
  const btnSeg = mkSeg(t('ui_lk_buttons'), 'btn', [['pill', t('ui_lk_pills')], ['round', t('ui_lk_rounded')]]);
  const navSeg = mq(PHONE_MQ) ? null : mkSeg(t('ui_lk_menu'), 'nav', [['full', t('ui_lk_menu_full')], ['icons', t('ui_lk_menu_icons')], ['top', t('ui_lk_menu_top')]]);
  const fsSeg = mkSeg(t('ui_lk_fs'), 'fs', [['s', t('ui_lk_fs_s')], ['m', t('ui_lk_fs_m')], ['l', t('ui_lk_fs_l')]]);
  const densSec = el('div', { class: 'gx-look__sec' },
    el('span', { class: 'gx-look__lbl', text: t('ui_lk_density') }),
    densGrid);
  const effectsSec = el('div', { class: 'gx-look__sec' },
    U.sw(t('ui_lk_vivid'), t('ui_lk_vivid_d'), look.vibrant, (v) => setLook({ vibrant: v }), { top: true }),
    U.sw(t('ui_lk_motion'), t('ui_lk_motion_d'), look.motion, (v) => setLook({ motion: v }), { last: true }));

  if (wide) {
    const mkCard = (title, children, full = false) => el('div', { class: `gx-look-card${full ? ' gx-look-card--full' : ''}` },
      title ? el('div', { class: 'gx-look-card__head' }, el('span', { class: 'gx-look-card__t', text: title })) : null,
      ...children.filter(Boolean));
    return el('div', { class: 'gx-look-wide' },
      el('div', { class: 'gx-look-card gx-look-card--full' }, presetsSec),
      el('div', { class: 'gx-look-grid' },
        mkCard(t('ui_lk_grp_color'), [accentSec]),
        mkCard(t('ui_lk_grp_surface'), [themeSeg, tintSeg, cardsSeg]),
        mkCard(t('ui_lk_grp_shape'), [btnSeg, radiusSec, navSeg]),
        mkCard(t('ui_lk_grp_text'), [fsSeg, densSec, effectsSec])));
  }

  return el('div', { class: 'gx-plain gx-look__body' },
    presetsSec,
    accentSec,
    themeSeg,
    tintSeg,
    cardsSeg,
    btnSeg,
    radiusSec,
    navSeg,
    fsSeg,
    densSec,
    effectsSec);
}

export function resetAppearance() {
  setLook({ ...LOOK_DEFAULTS, theme: look.theme });
}

export function openAppearanceDrawer() {
  if (lookDrawer) return;
  const sh = openSheet({
    look: true,
    clear: true,
    title: t('ui_lk_title'),
    sub: t('ui_lk_saved'),
    icon: 'palette',
    onClose: () => { lookDrawer = null; },
  });
  const redraw = () => {
    sh.setHead([
      el('span', { class: 'gx-sheet__ic', html: ic('palette', 18) }),
      el('div', { class: 'gx-sheet__tt' },
        el('h2', { class: 'gx-sheet__title', text: t('ui_lk_title') }),
        el('div', { class: 'gx-sheet__sub', text: t('ui_lk_saved') })),
      sh.closeBtn(),
    ]);
    const scrollPos = sh.body.scrollTop;
    sh.body.innerHTML = '';
    sh.body.append(renderAppearanceControls({ wide: false }));
    sh.body.scrollTop = scrollPos;
    sh.setFoot([
      U.btn(t('ui_lk_reset'), 'ghost', () => resetAppearance(), { md: true }),
      U.btn(t('ui_lk_done'), 'primary', () => sh.close(), { md: true, ml: true }),
    ]);
  };
  sh.redraw = redraw;
  lookDrawer = sh;
  redraw();
}
