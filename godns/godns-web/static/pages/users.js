// Personal DNS Users (/dns/<secret>), Unified Admin Card & Full-Screen Per-User Live Cockpit.
// Supports live SSE telemetry, clickable 1h/24h/7d/30d windows, per-user & per-device SNI Proxy
// toggles, zero-scroll stacked device cards, accurate paused-user visual state, and full-screen
// per-user analytics + live query feed (#users?user=<uid>).

import { t, getLang } from '../i18n.js';
import {
  el, ic, icon, U, toast, openSheet, typedConfirm, copyText,
  fmtNum, fmtShort, fmtBytes, fmtAgo, humanDate, avatarStyle, initials, randomSecret,
} from '../ui.js';
import {
  openConnectModal, prefetchConnectData, invalidateConnectCache,
} from '../connect-modal.js';
import * as live from '../live.js';

const USR_WIN_KEY = 'godns-users-win';
const WIN_ORDER = ['1h', '24h', '7d', '30d'];
const WIN_SERIES_LEN = { '1h': 30, '24h': 24, '7d': 28, '30d': 30 };
const COCKPIT_MAX_FEED_ROWS = 120;
const DRAWER_AN_TTL = 30000;
const DRAWER_AN_CACHE = new Map(); // `${uid}:${win}` -> { ts, data }

let lastUsersData = null;

let activeWin = (() => {
  try {
    const saved = sessionStorage.getItem(USR_WIN_KEY);
    return WIN_ORDER.includes(saved) ? saved : '24h';
  } catch (e) {
    return '24h';
  }
})();

let searchQuery = '';
let statusFilter = 'all'; // 'all' | 'active' | 'paused'
let sortBy = 'queries'; // 'queries' | 'sni_bytes' | 'blocked' | 'last_seen' | 'name'
let cockpitDestTab = 'top'; // 'top' | 'sni' | 'categories' | 'blocked'

let unsubUsersLive = null;
let usersVisHandler = null;
let usersClockTimer = null;
let cockpitResyncTimer = null;
let cockpitPaintRaf = null;
let usrSearchTimer = null;
let feedSearchTimer = null;
let activeUsersHost = null;
let usersLiveCtrl = null;

const CAT_LABEL_KEY = {
  ai: 'ui_ov_cat_ai',
  messaging: 'ui_ov_cat_messaging',
  media: 'ui_ov_cat_media',
  cloud_os: 'ui_ov_cat_cloud_os',
  dev: 'ui_ov_cat_dev',
  ads: 'ui_ov_cat_ads',
  other: 'ui_ov_cat_other',
};

function cleanupUsersLive(releaseBus = false) {
  if (unsubUsersLive) {
    unsubUsersLive();
    unsubUsersLive = null;
  }
  if (usersVisHandler) {
    document.removeEventListener('visibilitychange', usersVisHandler);
    usersVisHandler = null;
  }
  if (usersClockTimer) {
    clearInterval(usersClockTimer);
    usersClockTimer = null;
  }
  if (cockpitResyncTimer) {
    clearTimeout(cockpitResyncTimer);
    cockpitResyncTimer = null;
  }
  if (cockpitPaintRaf) {
    cancelAnimationFrame(cockpitPaintRaf);
    cockpitPaintRaf = null;
  }
  usersLiveCtrl = null;
  if (releaseBus) {
    live.release('users');
  }
}

function winShortLabel(win) {
  if (win === '1h') return t('ui_win_1h_s');
  if (win === '7d') return t('ui_win_7d_s');
  if (win === '30d') return t('ui_win_30d_s');
  return t('ui_win_24h_s');
}

function winLongLabel(win) {
  if (win === '1h') return t('ui_ov_an_win_1h');
  if (win === '7d') return t('ui_ov_an_win_7d');
  if (win === '30d') return t('ui_ov_an_win_30d');
  return t('ui_ov_an_win_24h');
}

function nextWinOf(cur) {
  const idx = WIN_ORDER.indexOf(cur);
  return WIN_ORDER[(idx + 1) % WIN_ORDER.length];
}

function fmtPct1(v) {
  const n = Math.max(0, Math.min(100, Number(v) || 0));
  if (n > 0 && n < 1) return n.toFixed(1);
  return String(Math.round(n));
}

function fmtClockHms(tsMs) {
  const ts = Number(tsMs);
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const dt = new Date(ts);
  if (Number.isNaN(dt.getTime())) return '';
  return `${String(dt.getHours()).padStart(2, '0')}:${String(dt.getMinutes()).padStart(2, '0')}:${String(dt.getSeconds()).padStart(2, '0')}`;
}

function isUserPaused(uObj) {
  if (!uObj) return false;
  if (uObj.id === '_admin' || uObj.id === '_dot' || uObj.id === '_admin_all') return false;
  return uObj.enabled === false;
}

function userWinStats(uObj, win) {
  const st = (uObj && uObj.stats) || {};
  const wMap = st.windows || {};
  const w = wMap[win];
  if (w) {
    return {
      queries: Number(w.queries) || 0,
      blocked: Number(w.blocked) || 0,
      paused: Number(w.paused) || 0,
      sni_queries: Number(w.sni_queries) || 0,
      sni_bytes_down: Number(w.sni_bytes_down) || 0,
      sni_bytes_up: Number(w.sni_bytes_up) || 0,
      sni_conns: Number(w.sni_conns) || 0,
    };
  }
  const sniWin = st.sni && st.sni.windows && st.sni.windows[win];
  const qMap = { '1h': st.queries_1h, '24h': st.queries_24h, '7d': st.queries_7d, '30d': st.queries_30d ?? st.queries_total };
  const bMap = { '1h': st.blocked_1h, '24h': st.blocked_24h, '7d': st.blocked_7d, '30d': st.blocked_30d ?? st.blocked_total };
  return {
    queries: Number(qMap[win]) || 0,
    blocked: Number(bMap[win]) || 0,
    paused: 0,
    sni_queries: 0,
    sni_bytes_down: Number((sniWin && sniWin.bytes_down) ?? (st.sni && st.sni.bytes_down)) || 0,
    sni_bytes_up: Number((sniWin && sniWin.bytes_up) ?? (st.sni && st.sni.bytes_up)) || 0,
    sni_conns: Number((sniWin && sniWin.conns) ?? (st.sni && st.sni.conns_total)) || 0,
  };
}

function userLastSeenMs(uObj) {
  const st = (uObj && uObj.stats) || {};
  if (isUserPaused(uObj)) {
    const actMs = Number(st.last_active_seen_ms) || 0;
    if (actMs > 0) return actMs;
    const pMs = Number(st.paused_seen_ms) || 0;
    if (pMs > 0) return pMs;
  }
  const actMs = Number(st.last_active_seen_ms) || 0;
  if (actMs > 0) return actMs;
  const ms = Number(st.last_seen_ms) || 0;
  if (ms > 0) return ms;
  const sec = Number(st.last_seen) || 0;
  return sec > 0 ? sec * 1000 : 0;
}

function userLastDomain(uObj) {
  const st = (uObj && uObj.stats) || {};
  if (isUserPaused(uObj)) return String(st.last_active_domain || '').trim();
  return String(st.last_active_domain || st.last_domain || '').trim();
}

function isUserActiveNow(uObj, nowMs = Date.now()) {
  if (isUserPaused(uObj)) return false;
  const st = (uObj && uObj.stats) || {};
  if ((Number(st.active_conns) || 0) > 0) return true;
  if (st.sni && (Number(st.sni.active_conns) || 0) > 0) return true;
  const lastMs = userLastSeenMs(uObj);
  return lastMs > 0 && (nowMs - lastMs) < 60000;
}

function mergeAdminDevices(dataDoc) {
  const admDevs = (dataDoc && dataDoc.admin && Array.isArray(dataDoc.admin.devices)) ? dataDoc.admin.devices : [];
  const dotDevs = (dataDoc && dataDoc.dot_shared && Array.isArray(dataDoc.dot_shared.devices)) ? dataDoc.dot_shared.devices : [];
  const byKey = new Map();
  const addDev = (raw, fallbackProto) => {
    if (!raw || typeof raw !== 'object') return;
    const key = String(raw.prefix || raw.ip || '').trim();
    if (!key) return;
    const lastMs = Number(raw.last_seen_ms) || (Number(raw.last_seen) ? Number(raw.last_seen) * 1000 : 0);
    const protoStr = String(raw.proto || fallbackProto || '').trim();
    const prev = byKey.get(key);
    if (!prev) {
      byKey.set(key, {
        ...raw,
        prefix: raw.prefix || key,
        ip: raw.ip || key.replace(/\/\d+$/, ''),
        proto: protoStr,
        last_seen_ms: lastMs,
        queries_24h: Number(raw.queries_24h) || 0,
        sni_bytes_down: Number(raw.sni_bytes_down) || 0,
        sni_bytes_up: Number(raw.sni_bytes_up) || 0,
        sni_conns: Number(raw.sni_conns) || 0,
        active_conns: Number(raw.active_conns) || 0,
        device_sni_enabled: raw.device_sni_enabled !== false,
      });
      return;
    }
    const protos = new Set(String(prev.proto || '').split(/\s*·\s*/).filter(Boolean));
    if (protoStr) protos.add(protoStr);
    prev.proto = Array.from(protos).join(' · ');
    prev.queries_24h = (Number(prev.queries_24h) || 0) + (Number(raw.queries_24h) || 0);
    prev.sni_bytes_down = Math.max(Number(prev.sni_bytes_down) || 0, Number(raw.sni_bytes_down) || 0);
    prev.sni_bytes_up = Math.max(Number(prev.sni_bytes_up) || 0, Number(raw.sni_bytes_up) || 0);
    prev.sni_conns = Math.max(Number(prev.sni_conns) || 0, Number(raw.sni_conns) || 0);
    prev.active_conns = Math.max(Number(prev.active_conns) || 0, Number(raw.active_conns) || 0);
    prev.device_sni_enabled = prev.device_sni_enabled !== false && raw.device_sni_enabled !== false;
    if (lastMs >= (Number(prev.last_seen_ms) || 0)) {
      prev.last_seen_ms = lastMs;
      if (raw.last_domain) prev.last_domain = raw.last_domain;
      if (raw.last_host) prev.last_host = raw.last_host;
    }
  };
  admDevs.forEach((dev) => addDev(dev, 'DoH'));
  dotDevs.forEach((dev) => addDev(dev, 'DoT'));
  return Array.from(byKey.values()).sort((a, b) => (Number(b.last_seen_ms) || 0) - (Number(a.last_seen_ms) || 0));
}

function adminCombinedWinStats(dataDoc, win) {
  const wa = userWinStats(dataDoc && dataDoc.admin, win);
  const wd = dataDoc && dataDoc.dot_shared ? userWinStats(dataDoc.dot_shared, win) : null;
  if (!wd) return wa;
  return {
    queries: wa.queries + wd.queries,
    blocked: wa.blocked + wd.blocked,
    paused: wa.paused + wd.paused,
    sni_queries: wa.sni_queries + wd.sni_queries,
    sni_bytes_down: wa.sni_bytes_down + wd.sni_bytes_down,
    sni_bytes_up: wa.sni_bytes_up + wd.sni_bytes_up,
    sni_conns: wa.sni_conns + wd.sni_conns,
  };
}

function adminCombinedActivity(dataDoc, nowMs = Date.now()) {
  const adm = (dataDoc && dataDoc.admin) || {};
  const dot = (dataDoc && dataDoc.dot_shared) || null;
  const aMs = userLastSeenMs(adm);
  const dMs = dot ? userLastSeenMs(dot) : 0;
  const pick = dMs > aMs ? dot : adm;
  const st = (pick && pick.stats) || {};
  const aConns = ((adm.stats && Number(adm.stats.active_conns)) || 0)
    + ((dot && dot.stats && Number(dot.stats.active_conns)) || 0);
  const lastMs = Math.max(aMs, dMs);
  return {
    lastMs,
    activeNow: aConns > 0 || (lastMs > 0 && (nowMs - lastMs) < 60000),
    activeConns: aConns,
    domain: String(st.last_active_domain || st.last_domain || '').trim(),
    ip: String(st.last_ip || '').trim(),
    proto: String(st.last_proto || (pick === dot ? 'DoT' : '')).trim(),
  };
}

function userSniSeries(uObj, win) {
  const wantLen = WIN_SERIES_LEN[win] || 24;
  const raw = uObj && uObj.stats && uObj.stats.sni_series && uObj.stats.sni_series[win];
  if (Array.isArray(raw) && raw.length) {
    return raw.map((v) => Math.max(0, Number(v) || 0));
  }
  return new Array(wantLen).fill(0);
}

function adminCombinedSniSeries(dataDoc, win) {
  const wantLen = WIN_SERIES_LEN[win] || 24;
  const admAll = dataDoc && dataDoc.admin && dataDoc.admin.stats
    && dataDoc.admin.stats.sni_series_all && dataDoc.admin.stats.sni_series_all[win];
  if (Array.isArray(admAll) && admAll.length) {
    return admAll.map((v) => Math.max(0, Number(v) || 0));
  }
  // Wave 2C populates admin.stats.sni_series directly from user_series["_admin_all"]
  const admRaw = dataDoc && dataDoc.admin && dataDoc.admin.stats
    && dataDoc.admin.stats.sni_series && dataDoc.admin.stats.sni_series[win];
  if (Array.isArray(admRaw) && admRaw.length) {
    return admRaw.map((v) => Math.max(0, Number(v) || 0));
  }
  const dotRaw = dataDoc && dataDoc.dot_shared && dataDoc.dot_shared.stats
    && dataDoc.dot_shared.stats.sni_series && dataDoc.dot_shared.stats.sni_series[win];
  if (Array.isArray(dotRaw) && dotRaw.length) {
    return dotRaw.map((v) => Math.max(0, Number(v) || 0));
  }
  return new Array(wantLen).fill(0);
}

function ipv4Slash24(rawIp) {
  let s = String(rawIp || '').trim();
  if (!s) return '';
  if (s.toLowerCase().startsWith('::ffff:')) s = s.slice(7);
  const slash = s.indexOf('/');
  if (slash >= 0) s = s.slice(0, slash);
  const parts = s.split('.');
  if (parts.length !== 4) return '';
  if (!parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255)) return '';
  return `${parts[0]}.${parts[1]}.${parts[2]}.0/24`;
}

function shouldAutoGroupCgnat(devices) {
  if (!Array.isArray(devices) || devices.length <= 6) return false;
  const counts = new Map();
  for (let i = 0; i < devices.length; i += 1) {
    const net = ipv4Slash24(devices[i] && (devices[i].ip || devices[i].prefix));
    if (!net) continue;
    const next = (counts.get(net) || 0) + 1;
    if (next >= 2) return true;
    counts.set(net, next);
  }
  return false;
}

function normalizeCockpitBundleToList(cd, userParam) {
  if (!cd || typeof cd !== 'object') return null;
  if (cd.users_data && typeof cd.users_data === 'object' && !Array.isArray(cd.users_data)) return cd.users_data;
  if (cd.users && typeof cd.users === 'object' && !Array.isArray(cd.users)) return cd.users;
  const isAdm = userParam === '_admin' || userParam === '_admin_all';
  const base = lastUsersData ? { ...lastUsersData } : { admin: { id: '_admin', stats: {}, devices: [] }, users: [] };
  if (cd.admin && typeof cd.admin === 'object') base.admin = cd.admin;
  if (cd.dot_shared && typeof cd.dot_shared === 'object') base.dot_shared = cd.dot_shared;
  if (Array.isArray(cd.users)) base.users = cd.users;
  if (cd.user && typeof cd.user === 'object') {
    const uObj = { ...cd.user };
    if (Array.isArray(cd.devices) && !Array.isArray(uObj.devices)) uObj.devices = cd.devices;
    if (isAdm || uObj.id === '_admin') {
      base.admin = { ...(base.admin || {}), ...uObj, id: '_admin' };
    } else if (uObj.id === '_dot') {
      base.dot_shared = { ...(base.dot_shared || {}), ...uObj, id: '_dot' };
    } else if (uObj.id) {
      const prev = Array.isArray(base.users) ? [...base.users] : [];
      const idx = prev.findIndex((x) => x && x.id === uObj.id);
      if (idx >= 0) prev[idx] = { ...prev[idx], ...uObj };
      else prev.push(uObj);
      base.users = prev;
    }
  } else if (Array.isArray(cd.devices) && isAdm) {
    base.admin = { ...(base.admin || { id: '_admin', stats: {} }), devices: cd.devices };
  }
  if (cd.dot_enabled !== undefined) base.dot_enabled = Boolean(cd.dot_enabled);
  if (cd.domain !== undefined) base.domain = cd.domain;
  return base;
}

function scheduleIdlePrefetch(ctx, listData) {
  if (!ctx || !ctx.api || !listData) return;
  const run = () => {
    prefetchConnectData(ctx, '_admin', { isAdmin: true, listData });
    const list = Array.isArray(listData.users) ? listData.users.slice(0, 3) : [];
    list.forEach((u) => {
      if (u && u.id) prefetchConnectData(ctx, u.id, { listData, userObj: u });
    });
  };
  if (typeof requestIdleCallback === 'function') {
    requestIdleCallback(run, { timeout: 1200 });
  } else {
    setTimeout(run, 250);
  }
}

function buildRankFillSvg(pctVal, toneCls) {
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', 'gx-rank__svg');
  svg.setAttribute('viewBox', '0 0 100 4');
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('aria-hidden', 'true');

  const track = document.createElementNS(SVG_NS, 'rect');
  track.setAttribute('x', '0');
  track.setAttribute('y', '0');
  track.setAttribute('width', '100');
  track.setAttribute('height', '4');
  track.setAttribute('class', 'gx-rank__trackbg');
  svg.append(track);

  const w = Math.max(2, Math.min(100, Number(pctVal) || 0));
  const fill = document.createElementNS(SVG_NS, 'rect');
  fill.setAttribute('x', '0');
  fill.setAttribute('y', '0');
  fill.setAttribute('width', w.toFixed(1));
  fill.setAttribute('height', '4');
  fill.setAttribute('class', toneCls || 'gx-rank__fill');
  svg.append(fill);
  return svg;
}

function buildInlineSniSwitch(checked, ariaLabel, onToggle, disabled = false, tip = '') {
  const btn = el('button', {
    type: 'button',
    role: 'switch',
    class: 'gx-usr-sw',
    'aria-checked': String(Boolean(checked)),
    'aria-label': ariaLabel || 'SNI Proxy',
    title: tip || ariaLabel || null,
    disabled: disabled ? true : null,
    onclick: (ev) => {
      ev.stopPropagation();
      if (btn.disabled) return;
      onToggle(btn);
    },
  }, el('span', { class: 'gx-usr-sw__track', 'aria-hidden': 'true' }));
  return btn;
}

function bumpEl(node) {
  if (!node || !node.classList) return;
  node.classList.remove('gx-live-bump');
  if (typeof node.offsetWidth === 'number') { void node.offsetWidth; }
  node.classList.add('gx-live-bump');
}

function filterModeChip(mode) {
  if (mode === 'on') return U.chip(t('ui_usr_flt_on'), 'success', { tiny: true });
  if (mode === 'off') return U.chip(t('ui_usr_flt_off'), 'warning', { tiny: true });
  return U.chip(t('ui_usr_flt_global'), 'accent', { tiny: true });
}

function blockedPctText(queries, blocked) {
  const q = Number(queries) || 0;
  const b = Number(blocked) || 0;
  if (q <= 0 || b <= 0) return fmtNum(b);
  const pct = Math.min(100, Math.round((b / q) * 100));
  return `${fmtNum(b)} (${pct}%)`;
}

function scrubHashParams(ctx) {
  if (ctx && typeof ctx.scrubParams === 'function') {
    ctx.scrubParams(['action', 'user']);
    return;
  }
  if (!location.hash.includes('?')) return;
  const base = location.hash.split('?')[0];
  history.replaceState(null, '', location.pathname + location.search + base);
  if (ctx && ctx.params) {
    ['action', 'user'].forEach((k) => ctx.params.delete(k));
  }
}

// ── Stacked Zero-Scroll Device Card (.gx-udev-card) ─────────────────────
function buildDeviceCard(dev, opts = {}) {
  const userPaused = Boolean(opts.userPaused);
  const userSniOn = !userPaused && opts.userSniOn !== false;
  const inFlight = Boolean(opts.inFlight);
  const lastMs = Number(dev.last_seen_ms) || (Number(dev.last_seen) ? Number(dev.last_seen) * 1000 : 0);
  const activeNow = !userPaused && ((Number(dev.active_conns) || 0) > 0 || (lastMs > 0 && (Date.now() - lastMs) < 60000));
  const lastTarget = String(dev.last_host || dev.last_domain || '').trim();
  const sniDown = Number(dev.sni_bytes_down) || 0;
  const sniUp = Number(dev.sni_bytes_up) || 0;
  const sniTot = sniDown + sniUp;
  const devSniOn = dev.device_sni_enabled !== false;
  const effectiveOn = userSniOn && devSniOn;
  const ipLabel = String(dev.ip || dev.prefix || '—');

  const dotEl = el('span', {
    class: `gx-snidot${userPaused ? ' gx-snidot--paused' : (activeNow ? ' gx-snidot--pulse' : ' gx-snidot--idle')}`,
    'aria-hidden': 'true',
  });
  const agoEl = el('span', {
    class: 'gx-udev-card__ago',
    text: lastMs > 0 ? live.formatAgeMs(lastMs) : '—',
  });
  if (lastMs > 0) agoEl.dataset.agoTs = String(lastMs);

  const swTip = userPaused
    ? t('ui_usr_paused_sni_tip')
    : (!userSniOn ? t('ui_usr_dev_user_off') : `${ipLabel} — SNI Proxy`);
  const sw = buildInlineSniSwitch(
    effectiveOn,
    `${ipLabel} — SNI Proxy`,
    (btn) => opts.onToggle && opts.onToggle(dev, !devSniOn, btn),
    !userSniOn || inFlight,
    swTip,
  );

  const protos = String(dev.proto || '').split(/\s*·\s*/).filter(Boolean);
  const card = el('div', { class: `gx-udev-card${!effectiveOn ? ' is-dim' : ''}` },
    el('div', { class: 'gx-udev-card__top' },
      el('div', { class: 'gx-udev-card__id' },
        dotEl,
        el('span', { class: 'gx-udev-card__ip gx-mono', text: ipLabel, title: dev.prefix || ipLabel }),
        ...protos.map((pr) => U.chip(pr, 'default', { tiny: true, nodot: true }))),
      el('div', { class: 'gx-udev-card__sw' },
        el('span', { class: 'gx-udev-card__swlbl', text: t('ui_usr_dev_sni_lbl') }),
        sw)),
    el('div', { class: 'gx-udev-card__bot' },
      el('div', { class: 'gx-udev-card__act' },
        agoEl,
        lastTarget ? el('span', { class: 'gx-udev-card__dom gx-mono', text: `· ${lastTarget}`, title: lastTarget }) : null),
      el('div', { class: 'gx-udev-card__pills' },
        U.chip(t('ui_usr_dev_dns_24h', fmtShort(dev.queries_24h || 0)), 'default', { tiny: true, nodot: true }),
        U.chip(
          sniTot > 0 ? `↓ ${fmtBytes(sniDown)} · ↑ ${fmtBytes(sniUp)}` : `${t('ui_usr_dev_sni_lbl')}: ${fmtBytes(0)}`,
          sniTot > 0 ? 'accent' : 'default',
          { tiny: true, nodot: true },
        ))));
  return card;
}

// ── Add User Drawer ─────────────────────────────────────────────────────
export function openAddUserDrawer(ctx, onCreated = null) {
  let filterMode = 'global';
  let sniEnabled = true;
  const nameInp = U.input({ ph: t('ui_usr_name_ph'), max: 48, lg: true });
  const noteInp = U.input({ ph: t('ui_usr_note_ph'), max: 120 });
  const tokenInp = U.input({ mono: true, ph: t('ui_usr_token_auto_ph'), max: 48 });

  const sh = openSheet({
    title: t('ui_usr_add_title'),
    sub: t('ui_usr_add_sub'),
    icon: 'plus',
  });

  const modeWrap = el('div');
  const drawMode = () => {
    modeWrap.innerHTML = '';
    modeWrap.append(U.radio([
      {
        title: t('ui_usr_flt_global'),
        desc: t('ui_usr_flt_global_d'),
        on: filterMode === 'global',
        pick: () => { filterMode = 'global'; drawMode(); },
      },
      {
        title: t('ui_usr_flt_on'),
        desc: t('ui_usr_flt_on_d'),
        on: filterMode === 'on',
        pick: () => { filterMode = 'on'; drawMode(); },
      },
      {
        title: t('ui_usr_flt_off'),
        desc: t('ui_usr_flt_off_d'),
        on: filterMode === 'off',
        pick: () => { filterMode = 'off'; drawMode(); },
      },
    ], { aria: t('ui_usr_field_filter') }));
  };
  drawMode();

  const sniWrap = el('div');
  const drawSniSw = () => {
    sniWrap.innerHTML = '';
    sniWrap.append(U.sw(
      t('ui_usr_sw_sni'),
      t('ui_usr_sw_sni_d'),
      sniEnabled,
      (v) => { sniEnabled = Boolean(v); drawSniSw(); },
      { top: true, last: true },
    ));
  };
  drawSniSw();

  const diceBtn = U.btn(t('ui_usr_btn_dice'), 'tertiary', () => {
    tokenInp.value = randomSecret(16);
  }, { icon: 'dice', md: true });

  const clearBtn = U.btn(t('ui_usr_btn_auto'), 'ghost', () => {
    tokenInp.value = '';
  }, { md: true });

  const errSlot = el('div');

  const submit = async (_ev, btn) => {
    const nm = nameInp.value.trim();
    if (!nm) {
      toast(t('ui_usr_err_name'), '', 'danger');
      nameInp.focus();
      return;
    }
    if (btn) btn.disabled = true;
    errSlot.innerHTML = '';
    try {
      const res = await ctx.api.post('/users', {
        name: nm,
        filter_mode: filterMode,
        sni_enabled: sniEnabled,
        note: noteInp.value.trim(),
        token: tokenInp.value.trim(),
      }, { busy: t('ui_usr_creating_busy') });
      const created = res && res.data && res.data.user;
      toast(t('ui_usr_created_toast', nm));
      sh.close();
      await ctx.refresh();
      if (ctx.refreshShell) ctx.refreshShell();
      if (created && created.id) {
        if (onCreated) onCreated(created);
        else openConnectDrawer(ctx, created.id, { userObj: created });
      }
    } catch (err) {
      errSlot.innerHTML = '';
      errSlot.append(U.al('danger', err.message, ''));
      if (btn) btn.disabled = false;
    }
  };

  const createBtn = U.btn(t('ui_usr_btn_create'), 'primary', submit, { icon: 'check', md: true, ml: true });

  nameInp.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      createBtn.click();
    }
  });

  sh.body.append(
    el('div', { class: 'gx-plain' },
      errSlot,
      U.field(t('ui_usr_field_name'), nameInp, { hint: t('ui_usr_field_name_h') }),
      el('div', { class: 'gx-field' },
        el('span', { class: 'gx-field__l', text: t('ui_usr_field_filter') }),
        modeWrap),
      sniWrap,
      U.field(t('ui_usr_field_note'), noteInp, { opt: t('ui_field_optional') }),
      U.field(t('ui_usr_field_token'), tokenInp, {
        opt: t('ui_field_optional'),
        hint: t('ui_usr_field_token_h'),
        btns: [diceBtn, clearBtn],
      })),
  );

  sh.setFoot([
    U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => sh.close(), { md: true }),
    createBtn,
  ]);
  setTimeout(() => nameInp.focus(), 40);
}

// ── Zero-Scroll User Devices Sheet (CGNAT /24 Grouping + Filters + Prune) ─
export async function openUserDevicesDrawer(ctx, userId, meta = {}) {
  const isAdmin = userId === '_admin' || userId === '_admin_all';
  const isDot = userId === '_dot';
  let listData = meta.listData || lastUsersData || null;
  let userObj = meta.userObj || null;
  const inFlightDev = new Set();
  let devFilter = 'all'; // 'all' | 'sni'
  let groupCgnat = null; // null until initialized from device count
  const expandedGroups = new Set();
  let pruneBusy = false;

  const resolveEntity = () => {
    if (isAdmin) {
      const adm = (listData && listData.admin) || userObj || { id: '_admin', name: t('ui_usr_admin_title'), sni_enabled: true, devices: [] };
      return {
        ...adm,
        id: '_admin',
        devices: listData ? mergeAdminDevices(listData) : (Array.isArray(adm.devices) ? adm.devices : []),
      };
    }
    if (isDot) return (listData && listData.dot_shared) || userObj || { id: '_dot', name: t('ui_usr_dot_shared_title'), sni_enabled: true, devices: [] };
    if (listData && Array.isArray(listData.users)) {
      const found = listData.users.find((u) => u.id === userId);
      if (found) return found;
    }
    return userObj || { id: userId, name: userId, sni_enabled: true, devices: [] };
  };

  const initEnt = resolveEntity();
  const displayName = isAdmin
    ? t('ui_usr_admin_title')
    : (isDot ? t('ui_usr_dot_shared_title') : (initEnt.name || userId));

  let sheetClock = null;
  const sh = openSheet({
    wide: true,
    title: t('ui_usr_dev_title', displayName),
    sub: t('ui_usr_dev_sub'),
    icon: 'smartphone',
    onClose: () => {
      if (sheetClock) {
        clearInterval(sheetClock);
        sheetClock = null;
      }
    },
  });

  const handleToggleDevice = async (dObj, nextOn, btn) => {
    if (!dObj.prefix || inFlightDev.has(dObj.prefix)) return;
    inFlightDev.add(dObj.prefix);
    btn.disabled = true;
    try {
      await ctx.api.post('/sni/devices/toggle', { prefix: dObj.prefix, enabled: nextOn }, { busy: t('ui_svc_applying') });
      toast(nextOn ? t('ui_usr_dev_toggled_on', dObj.ip || dObj.prefix) : t('ui_usr_dev_toggled_off', dObj.ip || dObj.prefix));
      const uRes = await ctx.api.getQuiet('/users');
      if (uRes && uRes.data) {
        listData = uRes.data;
        lastUsersData = listData;
        if (usersLiveCtrl) usersLiveCtrl.applyUsersData(listData);
      } else {
        dObj.device_sni_enabled = nextOn;
      }
      draw();
    } catch (err) {
      toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
    } finally {
      inFlightDev.delete(dObj.prefix);
      btn.disabled = false;
    }
  };

  const handlePruneInactive = async (_ev, btn) => {
    if (pruneBusy) return;
    pruneBusy = true;
    if (btn) btn.disabled = true;
    try {
      const res = await ctx.api.post('/sni/devices/prune', {
        user_id: isAdmin ? '_admin_all' : userId,
        mode: 'inactive',
      }, { busy: t('ui_svc_applying') });
      if (res && res.data && res.data.users_data) {
        listData = res.data.users_data;
      } else {
        const uRes = await ctx.api.getQuiet('/users');
        if (uRes && uRes.data) listData = uRes.data;
      }
      if (listData) {
        lastUsersData = listData;
        if (usersLiveCtrl) usersLiveCtrl.applyUsersData(listData);
      }
      toast(t('ui_usr_dev_pruned_toast'));
      pruneBusy = false;
      draw();
    } catch (err) {
      pruneBusy = false;
      if (btn) btn.disabled = false;
      toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
    }
  };

  const draw = () => {
    if (!sh.el.isConnected) return;
    const ent = resolveEntity();
    const devices = Array.isArray(ent.devices) ? ent.devices : [];
    if (groupCgnat === null && devices.length > 0) {
      groupCgnat = shouldAutoGroupCgnat(devices);
    }
    const userPaused = isUserPaused(ent);
    const userSniOn = !userPaused && ent.sni_enabled !== false;

    sh.body.textContent = '';
    const wrap = el('div', { class: 'gx-plain' });

    if (userPaused) {
      wrap.append(U.al('warning', t('ui_usr_paused_sni_tip'), t('ui_usr_paused_live')));
    } else if (!userSniOn) {
      wrap.append(U.al('warning', t('ui_usr_dev_user_off'), t('ui_usr_sw_sni_d'), {
        btns: [U.btn(t('ui_sni_btn_enable'), 'primary', async () => {
          try {
            const payload = isAdmin
              ? { id: '_admin', sni_enabled: true, sync_dot: true }
              : { id: userId, sni_enabled: true };
            const res = await ctx.api.post('/users/sni', payload, { busy: t('ui_svc_applying') });
            if (res && res.data && res.data.users_data) {
              listData = res.data.users_data;
              lastUsersData = listData;
              if (usersLiveCtrl) usersLiveCtrl.applyUsersData(listData);
            } else {
              ent.sni_enabled = true;
            }
            toast(t('ui_usr_sni_on_toast', displayName));
            draw();
          } catch (err) {
            toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
          }
        }, { icon: 'play' })],
      }));
    }

    if (!devices.length) {
      wrap.append(U.empty('smartphone', t('ui_usr_dev_empty'), t('ui_usr_dev_empty_d')));
    } else {
      const sniDevs = devices.filter((dv) => ((Number(dv.sni_bytes_down) || 0) + (Number(dv.sni_bytes_up) || 0) + (Number(dv.sni_conns) || 0)) > 0);
      const visible = devFilter === 'sni' ? sniDevs : devices;
      const isGrouped = Boolean(groupCgnat);

      wrap.append(el('div', { class: 'gx-dev-toolbar' },
        el('div', { class: 'gx-ov-pills', role: 'group' },
          el('button', {
            type: 'button',
            class: 'gx-ov-pill',
            'aria-pressed': String(devFilter === 'all'),
            text: t('ui_usr_dev_flt_all', fmtNum(devices.length)),
            onclick: () => { devFilter = 'all'; draw(); },
          }),
          el('button', {
            type: 'button',
            class: 'gx-ov-pill',
            'aria-pressed': String(devFilter === 'sni'),
            text: t('ui_usr_dev_flt_sni', fmtNum(sniDevs.length)),
            onclick: () => { devFilter = 'sni'; draw(); },
          }),
          el('button', {
            type: 'button',
            class: 'gx-ov-pill',
            'aria-pressed': String(isGrouped),
            text: t('ui_usr_dev_cgnat_toggle'),
            onclick: () => { groupCgnat = !isGrouped; draw(); },
          })),
        U.btn(t('ui_usr_dev_btn_prune'), 'tertiary', handlePruneInactive, {
          icon: 'trash-bin',
          dis: pruneBusy,
        })));

      if (!visible.length) {
        wrap.append(el('div', { class: 'gx-ov-empty', text: t('ui_usr_dev_no_sni') }));
      } else {
        const list = el('div', { class: 'gx-udev-list' });
        const cardOpts = (dv) => ({
          userPaused,
          userSniOn,
          inFlight: inFlightDev.has(dv.prefix),
          onToggle: handleToggleDevice,
        });

        if (isGrouped) {
          const buckets = new Map();
          const orderedItems = [];
          visible.forEach((dv) => {
            const net = ipv4Slash24(dv.ip || dv.prefix);
            if (!net) {
              orderedItems.push({ kind: 'single', dev: dv });
              return;
            }
            if (!buckets.has(net)) {
              const entry = { kind: 'group', net, devs: [] };
              buckets.set(net, entry);
              orderedItems.push(entry);
            }
            buckets.get(net).devs.push(dv);
          });

          orderedItems.forEach((entry) => {
            if (entry.kind === 'single') {
              list.append(buildDeviceCard(entry.dev, cardOpts(entry.dev)));
              return;
            }
            if (entry.devs.length === 1) {
              list.append(buildDeviceCard(entry.devs[0], cardOpts(entry.devs[0])));
              return;
            }
            const grpDown = entry.devs.reduce((a, x) => a + (Number(x.sni_bytes_down) || 0), 0);
            const grpUp = entry.devs.reduce((a, x) => a + (Number(x.sni_bytes_up) || 0), 0);
            const grpDns = entry.devs.reduce((a, x) => a + (Number(x.queries_24h) || 0), 0);
            const grpTot = grpDown + grpUp;
            const grpOpen = expandedGroups.has(entry.net);

            const bodyEl = el('div', { class: 'gx-cgnat-grp__body', hidden: !grpOpen },
              entry.devs.map((dv) => buildDeviceCard(dv, cardOpts(dv))));
            const chevWrap = el('span', { class: 'gx-cgnat-grp__chev', 'aria-hidden': 'true' },
              icon(grpOpen ? 'chevron-down' : 'chevron-right', 13));
            const headBtn = el('button', {
              type: 'button',
              class: 'gx-cgnat-grp__head',
              'aria-expanded': String(grpOpen),
              onclick: () => {
                const nowOpen = !expandedGroups.has(entry.net);
                if (nowOpen) expandedGroups.add(entry.net);
                else expandedGroups.delete(entry.net);
                bodyEl.hidden = !nowOpen;
                headBtn.setAttribute('aria-expanded', String(nowOpen));
                chevWrap.textContent = '';
                chevWrap.append(icon(nowOpen ? 'chevron-down' : 'chevron-right', 13));
              },
            },
            el('div', { class: 'gx-cgnat-grp__l' },
              chevWrap,
              el('span', { class: 'gx-mono gx-cgnat-grp__net', text: entry.net }),
              U.chip(t('ui_usr_dev_cgnat_ips', fmtNum(entry.devs.length)), 'accent', { tiny: true, nodot: true })),
            el('div', { class: 'gx-udev-card__pills' },
              U.chip(t('ui_usr_dev_dns_24h', fmtShort(grpDns)), 'default', { tiny: true, nodot: true }),
              U.chip(
                grpTot > 0 ? `↓ ${fmtBytes(grpDown)} · ↑ ${fmtBytes(grpUp)}` : `${t('ui_usr_dev_sni_lbl')}: ${fmtBytes(0)}`,
                grpTot > 0 ? 'accent' : 'default',
                { tiny: true, nodot: true },
              )));

            list.append(el('div', { class: 'gx-cgnat-grp' }, headBtn, bodyEl));
          });
        } else {
          visible.forEach((dev) => {
            list.append(buildDeviceCard(dev, cardOpts(dev)));
          });
        }
        wrap.append(list);
      }
    }

    sh.body.append(wrap);
    sh.setFoot([
      U.btn(t('ui_lk_done'), 'tertiary', () => sh.close(), { md: true, ml: true }),
    ]);
  };

  draw();
  const onSheetVis = () => {
    if (!sh.el.isConnected) {
      document.removeEventListener('visibilitychange', onSheetVis);
      return;
    }
    if (!document.hidden) live.tickClocks(sh.body);
  };
  document.addEventListener('visibilitychange', onSheetVis);
  sheetClock = setInterval(() => {
    if (!sh.el.isConnected) {
      clearInterval(sheetClock);
      sheetClock = null;
      document.removeEventListener('visibilitychange', onSheetVis);
      return;
    }
    if (document.hidden) return;
    live.tickClocks(sh.body);
  }, 1000);
  if (!listData && ctx && ctx.api) {
    try {
      const r = await ctx.api.getQuiet('/users');
      if (r && r.data) {
        listData = r.data;
        lastUsersData = listData;
        draw();
      }
    } catch (e) { /* keep initial render */ }
  }
}

// ── User Stats & Settings Management Drawer ─────────────────────────────
export async function openManageDrawer(ctx, userId, meta = {}) {
  const isAdmin = userId === '_admin' || userId === '_admin_all' || Boolean(meta.isAdmin);
  const analyticsUid = isAdmin ? '_admin_all' : userId;
  let activeTab = meta.tab === 'manage' && !isAdmin ? 'manage' : 'stats';
  let statsWin = activeWin || '24h';
  let statsReqSeq = 0;
  let listData = meta.listData || lastUsersData || null;
  let userObj = meta.userObj || null;

  const sh = openSheet({
    wide: true,
    title: isAdmin ? t('ui_usr_admin_title') : ((userObj && userObj.name) || t('ui_loading')),
    sub: isAdmin ? t('ui_usr_admin_sub') : ((userObj && userObj.path) ? `/${userObj.path}` : ''),
    icon: isAdmin ? 'shield-check' : 'person',
  });

  sh.body.append(el('div', { class: 'gx-loader' }, el('span', { class: 'gx-spin' }), el('span', { text: t('ui_loading') })));

  const syncUserInList = (nextUser) => {
    if (!nextUser) return;
    userObj = nextUser;
    if (listData && Array.isArray(listData.users)) {
      const idx = listData.users.findIndex((u) => u.id === nextUser.id);
      if (idx >= 0) listData.users[idx] = nextUser;
    }
  };

  const fetchAll = async () => {
    if (!listData) {
      const uRes = await ctx.api.getQuiet('/users');
      if (uRes && uRes.data) listData = uRes.data;
    }
    if (!isAdmin && listData && Array.isArray(listData.users)) {
      userObj = listData.users.find((u) => u.id === userId) || userObj;
    }
  };

  const draw = () => {
    if (!sh.el.isConnected) return;
    const ov = ctx.overview || {};
    const adminInfo = (listData && listData.admin) || {};
    const statsObj = isAdmin
      ? (adminInfo.stats || null)
      : ((userObj && userObj.stats) || null);

    const displayName = isAdmin
      ? t('ui_usr_admin_title')
      : ((userObj && userObj.name) || userId);

    const subText = isAdmin
      ? ((listData && listData.domain) || ov.domain || t('ui_usr_admin_sub'))
      : (`/${(userObj && userObj.path) || `dns/${userObj ? userObj.slug : ''}`}`);

    sh.setHead([
      isAdmin
        ? el('span', { class: 'gx-sheet__ic', html: ic('shield-check', 18) })
        : el('span', { class: 'gx-uav gx-uav--lg', style: avatarStyle(displayName), text: initials(displayName) }),
      el('div', { class: 'gx-sheet__tt' },
        el('div', { class: 'gx-btns__row gx-gap-8' },
          el('h2', { class: 'gx-sheet__title', text: displayName }),
          !isAdmin && userObj
            ? U.chip(userObj.enabled !== false ? t('ui_usr_state_active') : t('ui_usr_state_paused'), userObj.enabled !== false ? 'success' : 'warning', { tiny: true })
            : U.chip(t('ui_usr_admin_badge'), 'accent', { tiny: true })),
        el('div', { class: 'gx-sheet__sub gx-mono', text: subText })),
      U.btn(t('ui_usr_btn_connect_qr'), 'primary', () => {
        sh.close();
        openConnectDrawer(ctx, isAdmin ? '_admin' : userId, { isAdmin, listData, userObj });
      }, { icon: 'qr-code' }),
      sh.closeBtn(),
    ]);

    sh.body.innerHTML = '';

    const tabItems = [
      { id: 'stats', icon: 'chart-column', label: t('ui_usr_tab_stats') },
    ];
    if (!isAdmin && userObj) {
      tabItems.push({ id: 'manage', icon: 'sliders', label: t('ui_usr_tab_manage') });
    }
    if (!tabItems.some((x) => x.id === activeTab)) activeTab = 'stats';

    const wrap = el('div', { class: 'gx-plain' });
    if (tabItems.length > 1) {
      wrap.append(U.seg(tabItems.map((it) => ({
        icon: it.icon,
        label: it.label,
        on: activeTab === it.id,
        pick: () => { activeTab = it.id; draw(); },
      })), { tabs: true, full: true }));
    }

    if (activeTab === 'stats') {
      const st = statsObj || {};
      const statEntity = isAdmin ? adminInfo : userObj;
      const winStatsFor = (w) => (isAdmin && listData ? adminCombinedWinStats(listData, w) : userWinStats(statEntity, w));
      const allTimeQ = Number(st.queries_total ?? winStatsFor('30d').queries) || 0;

      const winSpecs = [
        { id: '1h', label: t('ui_usr_win_1h'), icon: 'clock' },
        { id: '24h', label: t('ui_usr_win_24h'), icon: 'chart-column' },
        { id: '7d', label: t('ui_usr_win_7d'), icon: 'chart-column' },
        { id: '30d', label: t('ui_usr_win_30d'), icon: 'database' },
      ];

      const chartSlot = el('div');
      const pickBtns = {};

      const paintDrawerChart = async (winId) => {
        Object.entries(pickBtns).forEach(([k, b]) => {
          const on = k === winId;
          b.classList.toggle('is-on', on);
          b.setAttribute('aria-pressed', String(on));
        });
        const cacheKey = `${analyticsUid}:${winId}`;
        const hit = DRAWER_AN_CACHE.get(cacheKey);
        const freshHit = hit && (Date.now() - hit.ts) < DRAWER_AN_TTL ? hit.data : null;

        const renderAn = (anObj) => {
          chartSlot.textContent = '';
          const ser = anObj && anObj.series;
          const sum = (anObj && anObj.summary) || {};
          if (ser && Array.isArray(ser.total) && ser.total.length) {
            chartSlot.append(U.analyticsChart(ser, {
              title: winLongLabel(winId),
              meta: Number(sum.total) > 0 ? t('ui_ov_tt_total', fmtNum(sum.total)) : '',
              window: winId,
            }));
          } else if (winId === '24h' && Array.isArray(st.series_24h) && st.series_24h.length) {
            chartSlot.append(U.trafficChart(st.series_24h, { title: t('ui_ov_chart_24h'), height: 104 }));
          } else {
            chartSlot.append(el('div', { class: 'gx-small', text: t('ui_ov_an_empty') }));
          }
        };

        if (freshHit) {
          renderAn(freshHit);
          return;
        }
        chartSlot.textContent = '';
        chartSlot.append(el('div', { class: 'gx-loader' }, el('span', { class: 'gx-spin' }), el('span', { text: t('ui_loading') })));
        const mySeq = ++statsReqSeq;
        try {
          const res = await ctx.api.getQuiet(`/overview/analytics?window=${encodeURIComponent(winId)}&user=${encodeURIComponent(analyticsUid)}`);
          if (mySeq !== statsReqSeq || !sh.el.isConnected) return;
          const anData = (res && res.data) || null;
          if (anData) DRAWER_AN_CACHE.set(cacheKey, { ts: Date.now(), data: anData });
          renderAn(anData);
        } catch (err) {
          if (mySeq === statsReqSeq && sh.el.isConnected) renderAn(null);
        }
      };

      const pickerGrid = el('div', { class: 'gx-statpick-grid', role: 'group', 'aria-label': t('ui_usr_tab_stats') },
        winSpecs.map((wsMeta) => {
          const wObj = winStatsFor(wsMeta.id);
          const on = statsWin === wsMeta.id;
          const btn = el('button', {
            type: 'button',
            class: `gx-statpick${on ? ' is-on' : ''}`,
            'aria-pressed': String(on),
            onclick: () => {
              if (statsWin === wsMeta.id) return;
              statsWin = wsMeta.id;
              paintDrawerChart(wsMeta.id);
            },
          },
          el('span', { class: 'gx-statpick__k' }, icon(wsMeta.icon, 13), el('span', { text: wsMeta.label })),
          el('span', { class: 'gx-statpick__v', text: fmtNum(wObj.queries) }),
          el('span', { class: 'gx-statpick__s', text: `${t('ui_usr_stat_blocked')}: ${blockedPctText(wObj.queries, wObj.blocked)}` }));
          pickBtns[wsMeta.id] = btn;
          return btn;
        }));

      wrap.append(
        pickerGrid,
        U.sec(
          t('ui_ov_an_title'),
          t('ui_usr_stats_all_time', fmtNum(allTimeQ)),
          [chartSlot],
          {
            icon: 'chart-column',
            chips: [U.chip(t('ui_usr_stats_all_time', fmtShort(allTimeQ)), 'default', { tiny: true, nodot: true })],
          },
        ),
        U.sec(t('ui_usr_meta_title'), '', [
          U.kv([
            { k: t('ui_usr_last_seen'), v: st.last_seen ? fmtAgo(st.last_seen) : t('ui_usr_never_seen') },
            !isAdmin && userObj && userObj.created_at ? { k: t('ui_usr_created_at'), v: humanDate(userObj.created_at) } : null,
            !isAdmin && userObj && userObj.slug ? { k: 'Slug', v: userObj.slug, mono: true } : null,
          ]),
        ]),
      );
      paintDrawerChart(statsWin);
    }

    if (activeTab === 'manage' && !isAdmin && userObj) {
      let editMode = userObj.filter_mode || 'global';
      const editName = U.input({ value: userObj.name || '', max: 48 });
      const editNote = U.input({ value: userObj.note || '', max: 120, ph: t('ui_usr_note_ph') });

      const editModeBox = el('div');
      const paintEditMode = () => {
        editModeBox.innerHTML = '';
        editModeBox.append(U.slide([
          { label: t('ui_usr_flt_global'), on: editMode === 'global', pick: () => { editMode = 'global'; paintEditMode(); } },
          { label: t('ui_usr_flt_on'), on: editMode === 'on', pick: () => { editMode = 'on'; paintEditMode(); } },
          { label: t('ui_usr_flt_off'), on: editMode === 'off', pick: () => { editMode = 'off'; paintEditMode(); } },
        ]));
      };
      paintEditMode();

      const saveProfile = async (_ev, btn) => {
        const nm = editName.value.trim();
        if (!nm) {
          toast(t('ui_usr_err_name'), '', 'danger');
          return;
        }
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/users/update', {
            id: userObj.id,
            name: nm,
            filter_mode: editMode,
            note: editNote.value.trim(),
          }, { busy: t('ui_svc_applying') });
          if (res && res.data && res.data.user) syncUserInList(res.data.user);
          toast(t('ui_usr_saved_toast'));
          await ctx.refresh();
          draw();
        } catch (err) {
          toast(err.message, '', 'danger');
        } finally {
          if (btn) btn.disabled = false;
        }
      };

      const toggleEnabled = async (nextOn) => {
        try {
          const res = await ctx.api.post('/users/toggle', {
            id: userObj.id,
            enabled: nextOn,
          }, { busy: t('ui_svc_applying') });
          if (res && res.data && res.data.user) syncUserInList(res.data.user);
          toast(nextOn ? t('ui_usr_resumed_toast') : t('ui_usr_paused_toast'));
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
          draw();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const rotateSecret = async () => {
        const customTokenInp = U.input({ mono: true, ph: t('ui_usr_token_auto_ph'), max: 48 });
        const diceBtn = U.btn(t('ui_usr_btn_dice'), 'tertiary', () => {
          customTokenInp.value = randomSecret(16);
        }, { icon: 'dice', md: true });
        const word = t('ui_ports_word_rotate');
        const confirmed = await typedConfirm({
          title: t('ui_usr_rotate_title'),
          text: t('ui_usr_rotate_desc', userObj.name),
          warn: t('ui_usr_rotate_warn'),
          word,
          altWords: ['СМЕНИТЬ', 'ROTATE'],
          okLabel: t('ui_usr_btn_rotate'),
          extra: [
            U.field(t('ui_usr_field_token'), customTokenInp, {
              opt: t('ui_field_optional'),
              btns: [diceBtn],
            }),
          ],
        });
        if (!confirmed) return;
        try {
          const res = await ctx.api.post('/users/rotate', {
            id: userObj.id,
            confirm: confirmed,
            token: customTokenInp.value.trim(),
          }, { busy: t('ui_svc_applying') });
          if (res && res.data && res.data.user) userObj = res.data.user;
          invalidateConnectCache(userObj.id);
          toast(t('ui_usr_rotated_toast'));
          sh.close();
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
          openConnectDrawer(ctx, userObj.id, { userObj });
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const removeUser = async () => {
        const confirmed = await typedConfirm({
          title: t('ui_usr_remove_title'),
          text: t('ui_usr_remove_desc', userObj.name),
          warn: t('ui_usr_remove_warn'),
          word: userObj.name,
          altWords: [t('ui_ups_word_curm'), 'УБРАТЬ', 'REMOVE'],
          okLabel: t('ui_usr_btn_remove'),
          icon: 'trash-bin',
        });
        if (!confirmed) return;
        try {
          await ctx.api.post('/users/remove', {
            id: userObj.id,
            confirm: confirmed,
          }, { busy: t('ui_svc_applying') });
          invalidateConnectCache(userObj.id);
          toast(t('ui_usr_removed_toast', userObj.name));
          sh.close();
          if (ctx.params && ctx.params.get('user') === userObj.id) {
            ctx.go('users');
          } else {
            await ctx.refresh();
          }
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      wrap.append(
        U.sec(t('ui_usr_sec_profile'), '', [
          U.sw(
            t('ui_usr_sw_enabled'),
            t('ui_usr_sw_enabled_d'),
            userObj.enabled !== false,
            toggleEnabled,
            { top: true, last: true },
          ),
          U.field(t('ui_usr_field_name'), editName),
          el('div', { class: 'gx-field' },
            el('span', { class: 'gx-field__l', text: t('ui_usr_field_filter') }),
            editModeBox),
          U.field(t('ui_usr_field_note'), editNote, { opt: t('ui_field_optional') }),
          U.btns([
            U.btn(t('ui_btn_save'), 'primary', saveProfile, { icon: 'check', md: true }),
          ], { end: true }),
        ], { icon: 'pencil' }),
        U.sec(t('ui_usr_sec_danger'), t('ui_usr_sec_danger_d'), [
          U.btns([
            U.btn(t('ui_usr_btn_rotate'), 'dsoft', rotateSecret, { icon: 'arrow-rotate-right', md: true }),
            U.btn(t('ui_usr_btn_remove'), 'danger', removeUser, { icon: 'trash-bin', md: true }),
          ]),
        ], { icon: 'triangle-exclamation', iconTone: 'danger' }),
      );
    }

    sh.body.append(wrap);
    sh.setFoot([
      U.btn(t('ui_lk_done'), 'tertiary', () => sh.close(), { md: true, ml: true }),
    ]);
  };

  try {
    await fetchAll();
    draw();
  } catch (err) {
    sh.body.innerHTML = '';
    sh.body.append(U.al('danger', err.message, ''));
  }
}

// ── Local VPN Neighbors Integration Tab for Connect Modal ───────────────
function makeVpnCopyBtn(value, label, kind = 'secondary', compact = false) {
  const isPrimary = kind === 'primary';
  const btnCls = `gs-kbtn${isPrimary ? ' gs-kbtn--primary' : ' gs-kbtn--sec'}${compact ? ' gs-kbtn--sm' : ''}`;
  const icWrap = el('span', { class: 'gx-vpn-ic' }, icon('copy', compact ? 14 : 15));
  const labelSpan = el('span', { class: 'gs-kbtn__t', text: label });
  const btn = el('button', {
    type: 'button',
    class: btnCls,
    title: label,
  }, icWrap, labelSpan);
  let timer = null;
  btn.addEventListener('click', async (ev) => {
    ev.stopPropagation();
    const ok = await copyText(value, { quiet: true });
    if (!ok) return;
    btn.classList.add('is-done');
    icWrap.textContent = '';
    icWrap.append(icon('check', compact ? 14 : 15));
    labelSpan.textContent = t('ui_cm_cta_copied');
    clearTimeout(timer);
    timer = setTimeout(() => {
      btn.classList.remove('is-done');
      icWrap.textContent = '';
      icWrap.append(icon('copy', compact ? 14 : 15));
      labelSpan.textContent = label;
    }, 1500);
  });
  return btn;
}

function renderVpnStep(step, idx) {
  const li = el('li', { class: 'gs-step' },
    el('div', { class: 'gs-step__h' },
      el('span', { class: 'gs-num', text: String(idx + 1) }),
      el('div', { class: 'gs-step__ht' },
        el('b', { class: 'gs-step__t', text: step.title }),
        step.sub ? el('p', { class: 'gs-step__sub', text: step.sub }) : null)));
  const body = el('div', { class: 'gs-step__b' });
  if (Array.isArray(step.path) && step.path.length) {
    const pathRow = el('div', { class: 'gs-path' });
    step.path.forEach((seg, si) => {
      if (si > 0) pathRow.append(el('span', { class: 'gs-path__sep', 'aria-hidden': 'true', text: '›' }));
      pathRow.append(el('span', { class: 'gs-pill', text: seg }));
    });
    body.append(pathRow);
  }
  if (Array.isArray(step.fields) && step.fields.length) {
    const dl = el('dl', { class: 'gs-fields' });
    step.fields.forEach((fld) => {
      dl.append(el('div', { class: 'gs-field' },
        el('dt', { text: fld.k }),
        el('dd', {},
          el('span', { class: `gs-field__v${fld.mono ? ' gx-mono' : ''}`, text: fld.v, title: fld.v }),
          makeVpnCopyBtn(fld.v, t('ui_ov_copy'), 'secondary', true))));
    });
    body.append(dl);
  }
  if (step.code && step.code.text) {
    body.append(el('div', { class: 'gs-code' },
      el('div', { class: 'gs-code__h' },
        el('span', { text: step.code.title || 'Config' }),
        makeVpnCopyBtn(step.code.text, t('ui_ov_copy'), 'secondary', true)),
      el('pre', { class: 'gs-code__pre', text: step.code.text })));
  }
  if (step.note) body.append(el('p', { class: 'gs-step__note', text: step.note }));
  if (body.childNodes.length) li.append(body);
  return li;
}

function attachLocalVpnTab(dlg, resolveDohUrl) {
  if (!dlg || !dlg.body) return;
  let localVpnOn = false;
  let subStack = '3xui'; // '3xui' | 'awg' | 'kaskad'
  let savedColsNodes = null;
  let savedPrevChipGk = '';
  let applyingDom = false;

  const xrayJsonSnippet = JSON.stringify({
    servers: ['127.0.0.1'],
    queryStrategy: 'UseIP',
  }, null, 2);

  const buildLocalVpnView = (colsEl) => {
    const en = getLang() === 'en';
    const dohUrl = String(resolveDohUrl() || '').trim();
    const xrayDohSnippet = dohUrl
      ? JSON.stringify({ servers: [dohUrl.replace(/^https:\/\//i, 'https+local://')], queryStrategy: 'UseIP' }, null, 2)
      : '';
    const awgConfSnippet = '[Interface]\nDNS = 127.0.0.1\n# Local VPS loopback DNS (never exposed externally)';
    const kaskadSnippet = [
      '# On the same VPS as goDNS pro (Xray / 3X-UI exit or relay):',
      '"dns": { "servers": ["127.0.0.1"], "queryStrategy": "UseIP" }',
      dohUrl ? `# From another VPS (encrypted DoH):\n"dns": { "servers": ["${dohUrl.replace(/^https:\/\//i, 'https+local://')}"] }` : '',
    ].filter(Boolean).join('\n');

    const leftCol = el('div', { class: 'gs-col gs-col--l gs-col--vpn' });

    const stacks = [
      { id: '3xui', label: 'goVLESS / 3X-UI' },
      { id: 'awg', label: 'goAmnezia pro (AWG)' },
      { id: 'kaskad', label: 'goKaskad K-3' },
    ];
    leftCol.append(el('div', { class: 'gs-subchips', role: 'group', 'aria-label': t('ui_cm_plat_localvpn_full') },
      stacks.map((st) => el('button', {
        type: 'button',
        class: `gs-subchip${subStack === st.id ? ' is-on' : ''}`,
        'aria-pressed': String(subStack === st.id),
        text: st.label,
        onclick: () => {
          if (subStack === st.id) return;
          subStack = st.id;
          buildLocalVpnView(colsEl);
        },
      }))));

    leftCol.append(U.al('accent', t('ui_cm_vpn_loop_t'), t('ui_cm_vpn_loop_d')));

    const baseFields = [{ k: t('ui_cm_vpn_fld_loop'), v: '127.0.0.1:53', mono: true }];
    if (dohUrl) baseFields.push({ k: t('ui_cm_fld_doh'), v: dohUrl, mono: true });

    let stackStep = null;
    let undoLines = [];
    if (subStack === '3xui') {
      stackStep = {
        title: t('ui_cm_vpn_3xui_t'),
        sub: t('ui_cm_vpn_3xui_d'),
        path: en
          ? ['3X-UI', 'Xray Configs', 'DNS', 'Save & Restart Xray']
          : ['3X-UI', 'Настройки Xray', 'DNS', 'Сохранить и перезапустить Xray'],
        code: { title: '3X-UI · Xray DNS JSON', text: xrayJsonSnippet },
        note: xrayDohSnippet ? t('ui_cm_vpn_3xui_doh_note') : '',
      };
      undoLines = [t('ui_cm_vpn_undo_3xui')];
    } else if (subStack === 'awg') {
      stackStep = {
        title: t('ui_cm_vpn_awg_t'),
        sub: t('ui_cm_vpn_awg_d'),
        path: en
          ? ['AmneziaWG', 'Server / Peer Config', '[Interface]', 'DNS']
          : ['AmneziaWG', 'Конфиг сервера / клиента', '[Interface]', 'DNS'],
        code: { title: 'AmneziaWG · DNS', text: awgConfSnippet },
        note: t('ui_cm_vpn_awg_note'),
      };
      undoLines = [t('ui_cm_vpn_undo_awg')];
    } else {
      stackStep = {
        title: t('ui_cm_vpn_kaskad_t'),
        sub: t('ui_cm_vpn_kaskad_d'),
        path: en
          ? ['goKaskad K-3', 'Exit / Relay Node', 'DNS Routing']
          : ['goKaskad K-3', 'Выходной / релейный узел', 'Маршрутизация DNS'],
        code: { title: 'goKaskad K-3 · DNS', text: kaskadSnippet },
        note: t('ui_cm_vpn_kaskad_note'),
      };
      undoLines = [t('ui_cm_vpn_undo_kaskad')];
    }

    const steps = [
      {
        title: t('ui_cm_vpn_s1_t'),
        sub: t('ui_cm_vpn_s1_d'),
        fields: baseFields,
      },
      stackStep,
      {
        title: t('ui_cm_vpn_verify_t'),
        sub: t('ui_cm_vpn_verify_d'),
        code: {
          title: 'SSH',
          text: "dig @127.0.0.1 -p 53 example.com +short\nss -lunp | grep ':53 '",
        },
      },
    ];

    leftCol.append(el('ol', { class: 'gs-steps-list' }, steps.map((s, i) => renderVpnStep(s, i))));
    leftCol.append(el('details', { class: 'gs-undo' },
      el('summary', { class: 'gs-undo__sum' },
        icon('chevron-right', 13, 'gs-undo__chev'),
        el('span', { text: t('ui_cm_undo_toggle') })),
      el('div', { class: 'gs-undo__body' }, undoLines.map((ln) => el('div', { text: ln })))));

    const sideBtns = [
      makeVpnCopyBtn('127.0.0.1:53', t('ui_cm_vpn_cta_loop'), 'primary'),
      makeVpnCopyBtn(xrayJsonSnippet, t('ui_cm_vpn_cta_3xui'), 'secondary'),
    ];
    if (dohUrl) {
      sideBtns.push(makeVpnCopyBtn(dohUrl, t('ui_cm_cta_copy_doh'), 'secondary'));
    }

    const rightCol = el('div', { class: 'gs-col gs-col--r' },
      el('div', { class: 'gs-key gx-vpn-side' },
        el('div', { class: 'gx-vpn-side__ic' }, icon('server', 22)),
        el('div', { class: 'gx-vpn-side__t', text: t('ui_cm_vpn_side_t') }),
        U.chip('127.0.0.1:53 · loopback', 'success', { tiny: true, mono: true }),
        el('p', { class: 'gx-vpn-side__d', text: t('ui_cm_vpn_side_d') }),
        el('div', { class: 'gs-keybtns' }, sideBtns)));

    applyingDom = true;
    colsEl.textContent = '';
    colsEl.append(leftCol, rightCol);
    colsEl.scrollTop = 0;
    applyingDom = false;
  };

  const syncIntoModal = () => {
    if (applyingDom || !dlg.body) return;
    const gsRoot = dlg.body.querySelector('.gs');
    if (!gsRoot) return;
    const chipsBar = gsRoot.querySelector('.gs-chips');
    const colsEl = gsRoot.querySelector('.gs-cols');
    if (!chipsBar || !colsEl) return;

    if (!chipsBar.dataset.vpnBound) {
      chipsBar.dataset.vpnBound = '1';
      chipsBar.addEventListener('click', (ev) => {
        const hitBtn = ev.target && ev.target.closest ? ev.target.closest('.gs-chip') : null;
        if (!hitBtn || hitBtn.getAttribute('data-gk') === 'plat:localvpn') return;
        if (!localVpnOn) return;
        const clickedGk = hitBtn.getAttribute('data-gk') || '';
        localVpnOn = false;
        const vpnChip = chipsBar.querySelector('[data-gk="plat:localvpn"]');
        if (vpnChip) {
          vpnChip.classList.remove('is-on');
          vpnChip.setAttribute('aria-pressed', 'false');
        }
        // If user clicked the previously active platform chip, connect-modal.js skips re-render;
        // restore the saved columns & active chip immediately.
        if (clickedGk && clickedGk === savedPrevChipGk && savedColsNodes) {
          hitBtn.classList.add('is-on');
          hitBtn.setAttribute('aria-pressed', 'true');
          applyingDom = true;
          colsEl.textContent = '';
          colsEl.append(savedColsNodes);
          savedColsNodes = null;
          applyingDom = false;
        } else {
          savedColsNodes = null;
        }
      }, true);
    }

    let vpnBtn = chipsBar.querySelector('[data-gk="plat:localvpn"]');
    if (!vpnBtn) {
      vpnBtn = el('button', {
        type: 'button',
        class: `gs-chip${localVpnOn ? ' is-on' : ''}`,
        'aria-pressed': String(localVpnOn),
        'data-gk': 'plat:localvpn',
        title: t('ui_cm_plat_localvpn_full'),
        text: t('ui_cm_plat_localvpn'),
        onclick: (ev) => {
          ev.stopPropagation();
          if (localVpnOn) return;
          const prevOn = chipsBar.querySelector('.gs-chip.is-on');
          savedPrevChipGk = prevOn ? (prevOn.getAttribute('data-gk') || '') : '';
          savedColsNodes = document.createDocumentFragment();
          while (colsEl.firstChild) savedColsNodes.appendChild(colsEl.firstChild);
          chipsBar.querySelectorAll('.gs-chip').forEach((ch) => {
            ch.classList.remove('is-on');
            if (ch.hasAttribute('aria-pressed')) ch.setAttribute('aria-pressed', 'false');
            if (ch.hasAttribute('aria-expanded')) ch.setAttribute('aria-expanded', 'false');
          });
          const openMenu = chipsBar.querySelector('.gs-menu');
          if (openMenu) openMenu.remove();
          vpnBtn.classList.add('is-on');
          vpnBtn.setAttribute('aria-pressed', 'true');
          localVpnOn = true;
          buildLocalVpnView(colsEl);
        },
      });
      applyingDom = true;
      chipsBar.append(vpnBtn);
      applyingDom = false;
    }

    if (localVpnOn) {
      const prevOn = chipsBar.querySelector('.gs-chip.is-on');
      if (prevOn && prevOn.getAttribute('data-gk') !== 'plat:localvpn') {
        savedPrevChipGk = prevOn.getAttribute('data-gk') || '';
        savedColsNodes = document.createDocumentFragment();
        while (colsEl.firstChild) savedColsNodes.appendChild(colsEl.firstChild);
      }
      chipsBar.querySelectorAll('.gs-chip').forEach((ch) => {
        const isVpn = ch.getAttribute('data-gk') === 'plat:localvpn';
        ch.classList.toggle('is-on', isVpn);
        if (ch.hasAttribute('aria-pressed')) ch.setAttribute('aria-pressed', String(isVpn));
      });
      buildLocalVpnView(colsEl);
    }
  };

  syncIntoModal();
  if (typeof MutationObserver !== 'undefined') {
    const gsRoot = dlg.body.querySelector('.gs') || dlg.body;
    const obs = new MutationObserver(() => {
      if (!dlg.el || !dlg.el.isConnected) {
        obs.disconnect();
        return;
      }
      syncIntoModal();
    });
    obs.observe(gsRoot, { childList: true });
    if (dlg.el && dlg.el.parentNode) {
      const lifeObs = new MutationObserver(() => {
        if (!dlg.el.isConnected) {
          obs.disconnect();
          lifeObs.disconnect();
        }
      });
      lifeObs.observe(dlg.el.parentNode, { childList: true });
    }
  }
}

// ── Connect Entry Point (Opens K-3 Centered 1040px Connect Modal) ───────
export async function openConnectDrawer(ctx, userId, meta = {}) {
  if (meta.tab === 'stats' || meta.tab === 'manage') {
    return openManageDrawer(ctx, userId, meta);
  }
  const isAdmin = userId === '_admin' || userId === '_admin_all' || Boolean(meta.isAdmin);
  const targetId = isAdmin ? '_admin' : userId;
  const dlg = await openConnectModal(targetId, null, ctx, {
    ...meta,
    isAdmin,
    onManage: isAdmin
      ? () => ctx.go('users', { user: '_admin_all' })
      : () => openManageDrawer(ctx, targetId, { ...meta, isAdmin: false, tab: 'manage' }),
  });
  attachLocalVpnTab(dlg, () => {
    if (!isAdmin && meta.userObj && meta.userObj.doh_url) return meta.userObj.doh_url;
    if (isAdmin && meta.listData && meta.listData.admin && meta.listData.admin.doh_url) return meta.listData.admin.doh_url;
    if (ctx && ctx.overview && ctx.overview.doh_url) return ctx.overview.doh_url;
    const fld = dlg && dlg.body && Array.from(dlg.body.querySelectorAll('.gs-field__v'))
      .find((n) => /^https:\/\//i.test(String(n.textContent || '').trim()));
    return fld ? String(fld.textContent || '').trim() : '';
  });
  return dlg;
}

// ── Cockpit Query Feed Normalization & Compact Row Builder ──────────────
function normalizeCockpitQuery(raw, idx = 0) {
  const r = raw || {};
  let tsMs = Number(r.ts_ms);
  if (!Number.isFinite(tsMs) || tsMs <= 0) {
    const tsSec = Number(r.ts);
    tsMs = (Number.isFinite(tsSec) && tsSec > 0) ? Math.round(tsSec * 1000) : 0;
  }
  const domain = String(r.domain || r.qname || '—').replace(/\.$/, '') || '—';
  const qtype = String(r.qtype || r.type || 'A').toUpperCase();
  const rcode = String(r.rcode || 'NOERROR').toUpperCase();
  const ip = String(r.ip || r.client || '—');
  const proto = String(r.proto || (r.user_id === '_dot' ? 'DoT' : 'DoH'));
  const userId = String(r.user_id || '_admin');
  let outcome = String(r.outcome ?? '');
  if (outcome === '7' || outcome === 'sni') outcome = 'sni_proxy';
  if (outcome === '5') outcome = 'paused';
  if (!outcome) outcome = 'upstream';
  const source = String(r.source || r.upstream || '');
  let latMs = '—';
  if (r.lat_ms !== undefined && r.lat_ms !== null && r.lat_ms !== '' && r.lat_ms !== '—') {
    const n = Number(r.lat_ms);
    latMs = Number.isFinite(n)
      ? (n < 10 ? n.toFixed(1).replace(/\.0$/, '') : String(Math.round(n * 10) / 10))
      : String(r.lat_ms);
  } else if (r.lat_us !== undefined && r.lat_us !== null && Number(r.lat_us) > 0) {
    const n = Number(r.lat_us) / 1000;
    latMs = n < 10 ? n.toFixed(1).replace(/\.0$/, '') : String(Math.round(n));
  }
  const id = Number.isFinite(Number(r.id)) ? Number(r.id) : -(idx + 1);
  return { id, ts_ms: tsMs, domain, qtype, rcode, ip, proto, user_id: userId, outcome, source, lat_ms: latMs };
}

function cockpitOutcomeMeta(item) {
  const out = String(item.outcome || 'upstream');
  const src = String(item.source || '').trim();
  const lowSrc = src.toLowerCase();
  if (out === 'blocked_custom') return { cls: 'blocked', label: t('ui_log_out_badge_blocked_custom') };
  if (out === 'blocked_list') return { cls: 'blocked', label: t('ui_log_out_badge_blocked_list') };
  if (out === 'allowed_rule') return { cls: 'allowed', label: t('ui_log_out_badge_allowed') };
  if (out === 'sni_proxy') return { cls: 'sni', label: t('ui_log_out_badge_sni') };
  if (out === 'cache') return { cls: 'cache', label: t('ui_log_out_badge_cache') };
  if (out === 'paused') return { cls: 'paused', label: t('ui_log_out_badge_paused') };
  if (out === 'error') return { cls: 'error', label: t('ui_log_out_badge_error') };
  const lbl = src && lowSrc !== 'upstream' && lowSrc !== 'cache'
    ? `${t('ui_log_out_badge_upstream')} · ${src}`
    : t('ui_log_out_badge_upstream');
  return { cls: 'upstream', label: lbl };
}

function buildCockpitQueryRow(item, flash = false) {
  const isBlk = item.outcome === 'blocked_list' || item.outcome === 'blocked_custom';
  const isErr = item.outcome === 'error';
  const tr = document.createElement('tr');
  tr.className = `gx-qrow gx-qrow--dense${flash ? ' gx-qrow--flash' : ''}${isBlk ? ' gx-qrow--blk' : ''}${isErr ? ' gx-qrow--err' : ''}`;
  tr.dataset.qid = String(item.id);

  // 1. When
  const tdWhen = document.createElement('td');
  const whenWrap = el('div', { class: 'gx-qcell-when' });
  const agoSpan = el('span', { class: 'gx-q-ago', text: item.ts_ms > 0 ? live.formatAgeMs(item.ts_ms) : '—' });
  if (item.ts_ms > 0) agoSpan.dataset.agoTs = String(item.ts_ms);
  whenWrap.append(agoSpan);
  const clk = fmtClockHms(item.ts_ms);
  if (clk) whenWrap.append(el('span', { class: 'gx-q-clock', text: clk }));
  tdWhen.append(whenWrap);

  // 2. IP & Proto
  const tdIp = document.createElement('td');
  tdIp.append(el('div', { class: 'gx-q-sub gx-q-sub--ip' },
    el('span', { class: 'gx-q-ip', text: item.ip, title: item.ip }),
    item.proto ? el('span', { class: 'gx-q-proto', text: item.proto }) : null));

  // 3. Domain & QType
  const tdDom = document.createElement('td');
  tdDom.append(el('div', { class: 'gx-qcell-where' },
    el('span', { class: 'gx-q-dom', text: item.domain, title: item.domain }),
    el('span', { class: 'gx-q-type', text: item.qtype })));

  // 4. Outcome & RCode
  const tdRes = document.createElement('td');
  const om = cockpitOutcomeMeta(item);
  const rcLow = item.rcode.toLowerCase();
  const rcCls = rcLow === 'noerror' ? 'ok' : ((rcLow === 'nxdomain' || rcLow === 'refused') ? 'warn' : (rcLow.includes('fail') || rcLow.includes('err') ? 'bad' : ''));
  tdRes.append(el('div', { class: 'gx-qcell-res', title: om.label },
    el('span', { class: `gx-q-out gx-q-out--${om.cls}`, text: om.label }),
    el('span', { class: `gx-q-rc${rcCls ? ` gx-q-rc--${rcCls}` : ''}`, text: item.rcode })));

  // 5. Latency
  const tdLat = document.createElement('td');
  const latNum = Number(item.lat_ms);
  const latCls = Number.isFinite(latNum) && latNum >= 400 ? ' gx-qcell-lat--bad' : (Number.isFinite(latNum) && latNum >= 120 ? ' gx-qcell-lat--slow' : '');
  tdLat.className = `gx-qcell-lat${latCls}`;
  tdLat.textContent = item.lat_ms === '0' || item.lat_ms === 0
    ? t('ui_ups_ms', '0')
    : (item.lat_ms && item.lat_ms !== '—' ? t('ui_ups_ms', item.lat_ms) : '—');

  tr.append(tdWhen, tdIp, tdDom, tdRes, tdLat);
  return tr;
}

async function fetchCockpitQueries(ctx, analyticsUser, dotEnabled) {
  try {
    if (analyticsUser === '_admin_all') {
      const reqs = [ctx.api.getQuiet('/logs/queries?user=_admin&window=live&limit=60')];
      if (dotEnabled) reqs.push(ctx.api.getQuiet('/logs/queries?user=_dot&window=live&limit=40'));
      const results = await Promise.all(reqs);
      const merged = [];
      const seenIds = new Set();
      results.forEach((res) => {
        const items = (res && res.data && Array.isArray(res.data.items)) ? res.data.items : [];
        items.forEach((it) => {
          const id = Number(it && it.id);
          if (Number.isFinite(id) && id > 0) {
            if (seenIds.has(id)) return;
            seenIds.add(id);
          }
          merged.push(it);
        });
      });
      merged.sort((a, b) => (Number(b.ts_ms || 0) - Number(a.ts_ms || 0)) || (Number(b.id || 0) - Number(a.id || 0)));
      return merged.slice(0, 80);
    }
    const res = await ctx.api.getQuiet(`/logs/queries?user=${encodeURIComponent(analyticsUser)}&window=live&limit=80`);
    return (res && res.data && Array.isArray(res.data.items)) ? res.data.items : [];
  } catch (err) {
    return [];
  }
}

// ── Full-Screen Per-User Live Cockpit (#users?user=<uid>) ───────────────
function renderUserCockpit(host, initialData, ctx, rawUserId) {
  let d = initialData || {};
  const isAdminCockpit = rawUserId === '_admin' || rawUserId === '_admin_all';
  const isDotCockpit = rawUserId === '_dot';
  const analyticsUser = isAdminCockpit ? '_admin_all' : rawUserId;

  const resolveCockpitEntity = () => {
    if (isAdminCockpit) {
      const adm = d.admin || { id: '_admin', sni_enabled: true, stats: {}, devices: [] };
      return {
        ...adm,
        id: '_admin',
        name: t('ui_usr_admin_title'),
        enabled: true,
        devices: mergeAdminDevices(d),
      };
    }
    if (isDotCockpit) {
      const dot = d.dot_shared || { id: '_dot', sni_enabled: true, stats: {}, devices: [] };
      return { ...dot, id: '_dot', name: t('ui_usr_dot_shared_title'), enabled: true };
    }
    return (Array.isArray(d.users) ? d.users : []).find((u) => u && u.id === rawUserId) || null;
  };

  let ent = resolveCockpitEntity();
  if (!ent) {
    host.append(
      el('div', { class: 'gx-ucock-head' },
        U.btn(t('ui_usr_back_all'), 'tertiary', () => ctx.go('users'), { icon: 'chevron-left' })),
      U.empty('person', t('ui_usr_cockpit_not_found'), '', {
        btns: [U.btn(t('ui_usr_back_all'), 'primary', () => ctx.go('users'), { icon: 'chevron-left', md: true })],
      }),
    );
    return;
  }

  const preCockpit = (d._cockpit && d._cockpit.analyticsUser === analyticsUser) ? d._cockpit : null;
  let analytics = (preCockpit && preCockpit.window === activeWin && preCockpit.analytics) ? preCockpit.analytics : null;
  let feedItems = (preCockpit && Array.isArray(preCockpit.queries))
    ? preCockpit.queries.map((q, i) => normalizeCockpitQuery(q, i))
    : [];
  let feedSearch = '';
  let reqSeq = 0;
  let lastResyncAt = 0;
  let pendingResync = false;
  let lastSeqSeen = 0;
  const inFlightDev = new Set();
  let sniToggleBusy = false;

  const matchesCockpitUser = (uidRaw) => {
    let uid = String(uidRaw || '_admin');
    if (uid === 'admin') uid = '_admin';
    if (uid === 'dot') uid = '_dot';
    if (isAdminCockpit) return uid === '_admin' || uid === '_dot';
    return uid === rawUserId;
  };

  // Slots for zero-flicker live updates
  const headSlot = el('div');
  const kpiSlot = el('div');
  const chartSlot = el('div');
  const distSlot = el('div');
  const destListSlot = el('div', { class: 'gx-rank' });
  const destFog = U.fogBox('cockpit-dest', destListSlot, {
    limit: 4,
    collapsedHeight: '200px',
    surface: 'card',
  });
  const devsSlot = el('div', { class: 'gx-udev-list' });
  const devsFog = U.fogBox('cockpit-devs', devsSlot, {
    limit: 4,
    collapsedHeight: '200px',
    surface: 'card',
  });
  const feedBody = document.createElement('tbody');
  const feedEmpty = el('div', { class: 'gx-ov-empty', text: t('ui_usr_cockpit_feed_empty') });
  const feedWrap = el('div', { class: 'gx-qwrap gx-qwrap--cockpit' });
  const renderedFeedIds = new Set();

  const initLive = live.getState();
  const liveDot = el('span', { class: `gx-snidot${initLive.connected ? ' gx-snidot--pulse' : ' gx-snidot--idle'}`, 'aria-hidden': 'true' });
  const liveLbl = el('span', { text: initLive.connected ? t('ui_live_badge') : t('ui_live_reconn') });
  const liveChip = el('span', { class: `gx-livechip${initLive.connected ? '' : ' is-off'}` }, liveDot, liveLbl);
  const feedLiveDot = el('span', { class: `gx-snidot${initLive.connected ? ' gx-snidot--pulse' : ' gx-snidot--idle'}`, 'aria-hidden': 'true' });
  const feedLiveLbl = el('span', { text: initLive.connected ? t('ui_live_badge') : t('ui_live_reconn') });
  const feedLiveChip = el('span', { class: `gx-livechip${initLive.connected ? '' : ' is-off'}` }, feedLiveDot, feedLiveLbl);

  const syncLiveChips = (isConn) => {
    [liveChip, feedLiveChip].forEach((ch) => ch.classList.toggle('is-off', !isConn));
    [liveDot, feedLiveDot].forEach((dt) => {
      dt.classList.toggle('gx-snidot--pulse', Boolean(isConn));
      dt.classList.toggle('gx-snidot--idle', !isConn);
    });
    const txt = isConn ? t('ui_live_badge') : t('ui_live_reconn');
    liveLbl.textContent = txt;
    feedLiveLbl.textContent = txt;
  };

  const paintHeader = () => {
    headSlot.innerHTML = '';
    ent = resolveCockpitEntity() || ent;
    const paused = isUserPaused(ent);
    const displayName = isAdminCockpit ? t('ui_usr_admin_title') : (isDotCockpit ? t('ui_usr_dot_shared_title') : (ent.name || rawUserId));
    const sniChecked = !paused && ent.sni_enabled !== false;

    const sniSw = buildInlineSniSwitch(
      sniChecked,
      `${displayName} — SNI Proxy`,
      async (btn) => {
        if (sniToggleBusy || paused) return;
        const nextOn = !sniChecked;
        sniToggleBusy = true;
        btn.disabled = true;
        try {
          const payload = isAdminCockpit
            ? { id: '_admin', sni_enabled: nextOn, sync_dot: true }
            : { id: rawUserId, sni_enabled: nextOn };
          const res = await ctx.api.post('/users/sni', payload, { busy: t('ui_svc_applying') });
          toast(nextOn ? t('ui_usr_sni_on_toast', displayName) : t('ui_usr_sni_off_toast', displayName));
          if (res && res.data && res.data.users_data) {
            d = res.data.users_data;
            ent = resolveCockpitEntity() || ent;
          } else {
            ent.sni_enabled = nextOn;
          }
          paintHeader();
          paintDevices();
        } catch (err) {
          toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
        } finally {
          sniToggleBusy = false;
          btn.disabled = paused;
        }
      },
      paused || sniToggleBusy,
      paused ? t('ui_usr_paused_sni_tip') : `${displayName} — SNI Proxy`,
    );

    const winSeg = U.seg(
      WIN_ORDER.map((w) => ({
        label: winShortLabel(w),
        on: activeWin === w,
        pick: () => switchCockpitWin(w),
      })),
      { aria: t('ui_usr_win_cycle_tip') },
    );

    const statusChip = isAdminCockpit
      ? U.chip(t('ui_usr_admin_badge'), 'accent', { tiny: true })
      : (paused
          ? U.chip(t('ui_usr_state_paused'), 'warning', { tiny: true })
          : U.chip(t('ui_usr_state_active'), 'success', { tiny: true }));

    headSlot.append(el('div', { class: 'gx-ucock-head' },
      el('div', { class: 'gx-ucock-head__l' },
        U.btn(t('ui_usr_back_all'), 'tertiary', () => ctx.go('users'), { icon: 'chevron-left' }),
        el('div', { class: 'gx-ucock-id' },
          isAdminCockpit
            ? el('span', { class: 'gx-sheet__ic', html: ic('shield-check', 18) })
            : el('span', { class: 'gx-uav', style: avatarStyle(displayName), text: initials(displayName) }),
          el('div', { class: 'gx-ucock-id__t' },
            el('div', { class: 'gx-ucock-id__row' },
              el('h2', { class: 'gx-ucock-title', text: displayName }),
              statusChip,
              liveChip),
            !isAdminCockpit && ent.path ? el('div', { class: 'gx-small gx-mono', text: `/${ent.path}` }) : null))),
      el('div', { class: 'gx-ucock-head__r' },
        el('span', { class: 'gx-ucock-sni' },
          sniSw,
          el('span', { class: 'gx-small', text: t('ui_usr_th_sni') })),
        winSeg,
        U.btn(t('ui_usr_btn_connect_qr'), 'primary', () => openConnectDrawer(ctx, isAdminCockpit ? '_admin' : rawUserId, { isAdmin: isAdminCockpit, listData: d, userObj: ent }), { icon: 'qr-code' }),
        U.btn(
          t('ui_usr_cockpit_settings'),
          'tertiary',
          () => (isAdminCockpit
            ? ctx.go('network')
            : openManageDrawer(ctx, rawUserId, { listData: d, userObj: ent, tab: 'manage' })),
          { icon: 'sliders' },
        ))));
  };

  let cockpitKpiRefs = null;
  let cockpitDistRefs = null;
  let lastCockpitChartSig = '';
  let lastCockpitDevsSig = '';

  const setNodeText = (node, text) => {
    if (node && node.textContent !== text) node.textContent = text;
  };

  const paintKpis = () => {
    ent = resolveCockpitEntity() || ent;
    const paused = isUserPaused(ent);
    const ws = isAdminCockpit ? adminCombinedWinStats(d, activeWin) : userWinStats(ent, activeWin);
    const sum = (analytics && analytics.summary) || {};
    const anSni = (analytics && analytics.sni) || {};
    const totalQ = sum.total !== undefined ? Number(sum.total) || 0 : ws.queries;
    const blockedQ = sum.blocked !== undefined ? Number(sum.blocked) || 0 : ws.blocked;
    const cachePct = sum.cache_hit_pct !== undefined
      ? `${fmtPct1(sum.cache_hit_pct)}%`
      : (totalQ > 0 ? `${fmtPct1(((Number(sum.cached) || 0) / totalQ) * 100)}%` : '—');
    const blkPct = totalQ > 0 && blockedQ > 0 ? ` (${fmtPct1((blockedQ / totalQ) * 100)}%)` : '';
    const sniDown = anSni.window_bytes_down !== undefined ? Number(anSni.window_bytes_down) || 0 : ws.sni_bytes_down;
    const sniUp = anSni.window_bytes_up !== undefined ? Number(anSni.window_bytes_up) || 0 : ws.sni_bytes_up;
    const sniConns = anSni.window_conns !== undefined ? Number(anSni.window_conns) || 0 : ws.sni_conns;
    const actConns = Number(anSni.active_conns) || 0;
    const devs = Array.isArray(ent.devices) ? ent.devices : [];
    const latestDev = devs[0] || null;
    const qSub = paused
      ? (ws.paused > 0 ? t('ui_usr_paused_refused', fmtNum(ws.paused)) : t('ui_usr_paused_live'))
      : (Number(sum.qpm_now) > 0
          ? t('ui_ov_kpi_qpm', Number(sum.qpm_now) >= 100 ? String(Math.round(sum.qpm_now)) : Number(sum.qpm_now).toFixed(1).replace(/\.0$/, ''))
          : winLongLabel(activeWin));

    const dnsK = `${t('ui_usr_cockpit_kpi_dns')} (${winShortLabel(activeWin)})`;
    const dnsV = fmtShort(totalQ);
    const cacheS = `${t('ui_usr_stat_blocked')}: ${fmtShort(blockedQ)}${blkPct}`;
    const sniK = `${t('ui_usr_cockpit_kpi_sni')} (${winShortLabel(activeWin)})`;
    const sniV = (sniDown + sniUp) > 0 ? `↓ ${fmtBytes(sniDown)} · ↑ ${fmtBytes(sniUp)}` : fmtBytes(0);
    const sniS = paused
      ? t('ui_usr_paused_sni_tip')
      : (ent.sni_enabled === false
          ? t('ui_ov_kpi_sni_off')
          : `${t('ui_sni_conns_short', fmtNum(sniConns))}${actConns > 0 ? ` · ${t('ui_ov_sni_active_conns', fmtNum(actConns))}` : ''}`);
    const devsV = fmtNum(devs.length);
    const devsS = latestDev ? `${latestDev.ip || latestDev.prefix}${latestDev.proto ? ` · ${latestDev.proto}` : ''}` : t('ui_usr_idle_live');

    if (cockpitKpiRefs && kpiSlot.childElementCount > 0) {
      setNodeText(cockpitKpiRefs.dnsK, dnsK);
      setNodeText(cockpitKpiRefs.dnsV, dnsV);
      setNodeText(cockpitKpiRefs.dnsS, qSub);
      if (cockpitKpiRefs.dnsCard) {
        cockpitKpiRefs.dnsCard.classList.toggle('gx-tile--warning', paused);
        cockpitKpiRefs.dnsCard.classList.toggle('gx-tile--accent', !paused);
      }
      setNodeText(cockpitKpiRefs.cacheV, cachePct);
      setNodeText(cockpitKpiRefs.cacheS, cacheS);
      setNodeText(cockpitKpiRefs.sniK, sniK);
      setNodeText(cockpitKpiRefs.sniV, sniV);
      setNodeText(cockpitKpiRefs.sniS, sniS);
      setNodeText(cockpitKpiRefs.devsV, devsV);
      setNodeText(cockpitKpiRefs.devsS, devsS);
      return;
    }

    kpiSlot.innerHTML = '';
    const grid = U.tiles([
      {
        k: dnsK,
        v: dnsV,
        big: true,
        tone: paused ? 'warning' : 'accent',
        icon: 'chart-column',
        s: qSub,
      },
      {
        k: t('ui_usr_cockpit_kpi_cache'),
        v: cachePct,
        big: true,
        tone: 'success',
        icon: 'shield-check',
        s: cacheS,
      },
      {
        k: sniK,
        v: sniV,
        big: true,
        icon: 'globe',
        s: sniS,
      },
      {
        k: t('ui_usr_cockpit_kpi_devs'),
        v: devsV,
        big: true,
        icon: 'smartphone',
        s: devsS,
      },
    ], { min: '190px', kpi4: true });
    kpiSlot.append(grid);
    const cards = grid.querySelectorAll('.gx-tile');
    cockpitKpiRefs = cards.length >= 4 ? {
      dnsCard: cards[0],
      dnsK: cards[0].querySelector('.gx-tile__k'),
      dnsV: cards[0].querySelector('.gx-tile__v'),
      dnsS: cards[0].querySelector('.gx-tile__s'),
      cacheV: cards[1].querySelector('.gx-tile__v'),
      cacheS: cards[1].querySelector('.gx-tile__s'),
      sniK: cards[2].querySelector('.gx-tile__k'),
      sniV: cards[2].querySelector('.gx-tile__v'),
      sniS: cards[2].querySelector('.gx-tile__s'),
      devsV: cards[3].querySelector('.gx-tile__v'),
      devsS: cards[3].querySelector('.gx-tile__s'),
    } : null;
  };

  const paintChart = (force = false) => {
    const sum = (analytics && analytics.summary) || {};
    const ser = (analytics && analytics.series) || null;
    const tot = Number(sum.total) || 0;
    const chartSig = `${activeWin}|${tot}|${ser && Array.isArray(ser.total) ? ser.total.join(',') : 'empty'}|${ser && Array.isArray(ser.blocked) ? ser.blocked.join(',') : ''}`;
    if (force || chartSig !== lastCockpitChartSig || chartSlot.childElementCount === 0) {
      lastCockpitChartSig = chartSig;
      chartSlot.innerHTML = '';
      if (ser && Array.isArray(ser.total) && ser.total.length) {
        chartSlot.append(U.analyticsChart(ser, {
          title: winLongLabel(activeWin),
          meta: tot > 0 ? t('ui_ov_tt_total', fmtNum(tot)) : '',
          window: activeWin,
        }));
      } else {
        chartSlot.append(el('div', { class: 'gx-small', text: t('ui_ov_an_empty') }));
      }
    }

    const cachedCnt = Number(sum.cached) || 0;
    const upsCnt = Number(sum.upstream) || 0;
    const sniCnt = Number(sum.sni_proxy) || 0;
    const blkCnt = Number(sum.blocked) || 0;
    const pctOf = (v) => (tot > 0 ? (v / tot) * 100 : 0);
    const logsUser = isAdminCockpit ? '_admin' : rawUserId;

    if (!cockpitDistRefs || distSlot.childElementCount === 0) {
      distSlot.innerHTML = '';
      const SVG_NS = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(SVG_NS, 'svg');
      svg.setAttribute('class', 'gx-distbar__svg');
      svg.setAttribute('viewBox', '0 0 1000 10');
      svg.setAttribute('preserveAspectRatio', 'none');
      svg.setAttribute('aria-hidden', 'true');
      const bg = document.createElementNS(SVG_NS, 'rect');
      bg.setAttribute('x', '0');
      bg.setAttribute('y', '0');
      bg.setAttribute('width', '1000');
      bg.setAttribute('height', '10');
      bg.setAttribute('class', 'gx-distseg--empty');
      svg.append(bg);
      const rects = ['gx-distseg--cache', 'gx-distseg--ups', 'gx-distseg--sni', 'gx-distseg--blk'].map((cls) => {
        const r = document.createElementNS(SVG_NS, 'rect');
        r.setAttribute('x', '0');
        r.setAttribute('y', '0');
        r.setAttribute('width', '0');
        r.setAttribute('height', '10');
        r.setAttribute('class', cls);
        svg.append(r);
        return r;
      });
      const lblCache = el('span');
      const lblUps = el('span');
      const lblSni = el('span');
      const lblBlk = el('span');
      cockpitDistRefs = { rects, lblCache, lblUps, lblSni, lblBlk };
      distSlot.append(el('div', { class: 'gx-distbar' },
        svg,
        el('div', { class: 'gx-distbar__leg' },
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { user: logsUser, outcome: 'cache' }) },
            el('span', { class: 'gx-legdot gx-legdot--cache' }), lblCache),
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { user: logsUser, outcome: 'upstream' }) },
            el('span', { class: 'gx-legdot gx-legdot--ups' }), lblUps),
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { user: logsUser, outcome: 'sni_proxy' }) },
            el('span', { class: 'gx-legdot gx-legdot--sni' }), lblSni),
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { user: logsUser, outcome: 'blocked' }) },
            el('span', { class: 'gx-legdot gx-legdot--blk' }), lblBlk))));
    }

    const vals = [cachedCnt, upsCnt, sniCnt, blkCnt];
    const total = vals.reduce((acc, v) => acc + Math.max(0, v), 0);
    let curX = 0;
    for (let i = 0; i < cockpitDistRefs.rects.length; i += 1) {
      const r = cockpitDistRefs.rects[i];
      const v = Math.max(0, vals[i]);
      if (total > 0 && v > 0) {
        const w = Math.max(4, Math.round((v / total) * 1000));
        const drawW = Math.min(w, Math.max(0, 1000 - curX));
        r.setAttribute('x', String(curX));
        r.setAttribute('width', String(drawW));
        curX += drawW;
      } else {
        r.setAttribute('x', '0');
        r.setAttribute('width', '0');
      }
    }
    setNodeText(cockpitDistRefs.lblCache, t('ui_ov_leg_cache', fmtPct1(sum.cache_hit_pct ?? pctOf(cachedCnt))));
    setNodeText(cockpitDistRefs.lblUps, t('ui_ov_leg_upstream', fmtPct1(pctOf(upsCnt))));
    setNodeText(cockpitDistRefs.lblSni, t('ui_ov_leg_sni', fmtPct1(sum.sni_pct ?? pctOf(sniCnt))));
    setNodeText(cockpitDistRefs.lblBlk, t('ui_ov_leg_blocked', fmtPct1(sum.blocked_pct ?? pctOf(blkCnt))));
  };

  const destPillBtns = {};
  const paintDestinations = () => {
    destListSlot.innerHTML = '';
    Object.entries(destPillBtns).forEach(([id, b]) => b.setAttribute('aria-pressed', String(id === cockpitDestTab)));
    const dest = (analytics && analytics.destinations) || {};
    let rows = [];
    let emptyKey = 'ui_ov_dest_empty_top';
    let toneCls = 'gx-rank__fill';
    if (cockpitDestTab === 'sni') {
      rows = Array.isArray(dest.top_sni) ? dest.top_sni : [];
      emptyKey = 'ui_ov_dest_empty_sni';
      toneCls = 'gx-rank__fill gx-rank__fill--sni';
    } else if (cockpitDestTab === 'categories') {
      rows = Array.isArray(dest.categories) ? dest.categories : [];
      emptyKey = 'ui_ov_dest_empty_cat';
    } else if (cockpitDestTab === 'blocked') {
      rows = Array.isArray(dest.top_blocked) ? dest.top_blocked : [];
      emptyKey = 'ui_ov_dest_empty_blk';
      toneCls = 'gx-rank__fill gx-rank__fill--blk';
    } else {
      rows = Array.isArray(dest.top_allowed) ? dest.top_allowed : [];
      emptyKey = 'ui_ov_dest_empty_top';
    }

    const visible = rows.slice(0, 12);
    if (!visible.length) {
      destListSlot.append(el('div', { class: 'gx-ov-empty', text: t(emptyKey) }));
      destFog.sync(0);
      return;
    }
    const maxCnt = Math.max(...visible.map((r) => Number(r.count) || 0), 1);
    const logsUser = isAdminCockpit ? '_admin' : rawUserId;

    visible.forEach((row) => {
      const isCat = cockpitDestTab === 'categories';
      const cnt = Number(row.count) || 0;
      const pct = Number(row.pct) || 0;
      const fillPct = Math.max(3, (cnt / maxCnt) * 100);
      const label = isCat
        ? (CAT_LABEL_KEY[row.id] ? t(CAT_LABEL_KEY[row.id]) : String(row.id || 'other'))
        : String(row.domain || '—');
      const rowBytes = (Number(row.bytes_down) || 0) + (Number(row.bytes_up) || 0);
      const showSniTag = !isCat && (cockpitDestTab === 'sni' || Boolean(row.is_sni));
      const rowTone = isCat && row.id === 'ads'
        ? 'gx-rank__fill gx-rank__fill--blk'
        : (isCat && row.id === 'ai' ? 'gx-rank__fill gx-rank__fill--sni' : toneCls);

      destListSlot.append(el('button', {
        type: 'button',
        class: 'gx-rank__row',
        title: label,
        onclick: () => {
          if (isCat) {
            if (row.id === 'ads') ctx.go('logs', { user: logsUser, outcome: 'blocked' });
            else if (row.id === 'ai') ctx.go('logs', { user: logsUser, outcome: 'sni_proxy' });
            else ctx.go('logs', { user: logsUser });
          } else {
            ctx.go('logs', { user: logsUser, q: row.domain });
          }
        },
      },
      el('div', { class: 'gx-rank__top' },
        el('span', { class: 'gx-rank__name' },
          el('span', { class: `gx-rank__dom${isCat ? '' : ' gx-mono'}`, text: label }),
          showSniTag ? U.chip('SNI', 'accent', { tiny: true, nodot: true }) : null,
          rowBytes > 0 ? el('span', { class: 'gx-rank__bytes', text: `↓ ${fmtBytes(row.bytes_down || 0)}` }) : null),
        el('span', { class: 'gx-rank__val' },
          el('b', { text: fmtShort(cnt) }),
          el('span', { text: `${fmtPct1(pct)}%` }))),
      buildRankFillSvg(fillPct, rowTone)));
    });
    destFog.sync(visible.length);
  };

  const paintDevices = (force = false) => {
    ent = resolveCockpitEntity() || ent;
    const paused = isUserPaused(ent);
    const userSniOn = !paused && ent.sni_enabled !== false;
    const devs = Array.isArray(ent.devices) ? ent.devices : [];
    const devSig = `${paused ? 1 : 0}:${userSniOn ? 1 : 0}:${devs.map((x) => `${x.ip || x.prefix || ''}:${x.sni_enabled !== false ? 1 : 0}:${x.queries_24h || 0}:${x.sni_bytes_down || 0}:${x.sni_bytes_up || 0}`).join(',')}`;
    if (!force && devSig === lastCockpitDevsSig && devsSlot.childElementCount > 0) return;
    lastCockpitDevsSig = devSig;
    devsSlot.textContent = '';
    if (!devs.length) {
      devsSlot.append(el('div', { class: 'gx-ov-empty', text: t('ui_usr_dev_empty') }));
      devsFog.sync(0);
      return;
    }
    devs.forEach((dev) => {
      devsSlot.append(buildDeviceCard(dev, {
        userPaused: paused,
        userSniOn,
        inFlight: inFlightDev.has(dev.prefix),
        onToggle: async (dObj, nextOn, btn) => {
          if (!dObj.prefix || inFlightDev.has(dObj.prefix)) return;
          inFlightDev.add(dObj.prefix);
          btn.disabled = true;
          try {
            await ctx.api.post('/sni/devices/toggle', { prefix: dObj.prefix, enabled: nextOn }, { busy: t('ui_svc_applying') });
            toast(nextOn ? t('ui_usr_dev_toggled_on', dObj.ip || dObj.prefix) : t('ui_usr_dev_toggled_off', dObj.ip || dObj.prefix));
            const uRes = await ctx.api.getQuiet('/users');
            if (uRes && uRes.data) {
              d = uRes.data;
              lastUsersData = d;
              ent = resolveCockpitEntity() || ent;
            } else {
              dObj.device_sni_enabled = nextOn;
            }
            paintDevices();
            paintKpis();
          } catch (err) {
            toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
          } finally {
            inFlightDev.delete(dObj.prefix);
            btn.disabled = false;
          }
        },
      }));
    });
    devsFog.sync(devs.length);
  };

  const feedMatchesSearch = (item) => {
    const q = feedSearch.trim().toLowerCase();
    if (!q) return true;
    return `${item.domain} ${item.ip} ${item.qtype} ${item.rcode} ${item.outcome}`.toLowerCase().includes(q);
  };

  const paintFeedFull = () => {
    renderedFeedIds.clear();
    feedBody.textContent = '';
    const filtered = feedItems.filter(feedMatchesSearch).slice(0, COCKPIT_MAX_FEED_ROWS);
    const frag = document.createDocumentFragment();
    filtered.forEach((it) => {
      if (it.id > 0) renderedFeedIds.add(it.id);
      frag.appendChild(buildCockpitQueryRow(it, false));
    });
    feedBody.appendChild(frag);
    const isEmpty = filtered.length === 0;
    feedEmpty.hidden = !isEmpty;
    feedWrap.hidden = isEmpty;
  };

  const prependFeedRows = (rows) => {
    if (!rows.length) return;
    const frag = document.createDocumentFragment();
    let added = 0;
    for (let i = rows.length - 1; i >= 0; i -= 1) {
      const it = rows[i];
      if (!feedMatchesSearch(it)) continue;
      if (it.id > 0 && renderedFeedIds.has(it.id)) continue;
      if (it.id > 0) renderedFeedIds.add(it.id);
      frag.appendChild(buildCockpitQueryRow(it, true));
      added += 1;
    }
    if (!added) return;
    feedBody.prepend(frag);
    while (feedBody.childElementCount > COCKPIT_MAX_FEED_ROWS) {
      const last = feedBody.lastElementChild;
      if (!last) break;
      const qid = Number(last.dataset.qid);
      if (Number.isFinite(qid) && qid > 0) renderedFeedIds.delete(qid);
      last.remove();
    }
    feedEmpty.hidden = true;
    feedWrap.hidden = false;
  };

  const fetchCockpitData = async (win, includeQueries = false) => {
    const mySeq = ++reqSeq;
    try {
      const cockRes = await ctx.api.getQuiet(`/users/cockpit?user=${encodeURIComponent(analyticsUser)}&window=${encodeURIComponent(win)}&limit=80`).catch(() => null);
      if (mySeq !== reqSeq || !activeUsersHost || !activeUsersHost.isConnected) return;
      if (cockRes && cockRes.data && (cockRes.data.analytics || cockRes.data.users_data || cockRes.data.users || cockRes.data.user || cockRes.data.queries || cockRes.data.items)) {
        const cd = cockRes.data;
        const mergedList = normalizeCockpitBundleToList(cd, rawUserId);
        if (mergedList) {
          d = mergedList;
          lastUsersData = d;
          ent = resolveCockpitEntity() || ent;
        }
        if (cd.analytics) analytics = cd.analytics;
        const rawQ = Array.isArray(cd.queries)
          ? cd.queries
          : (cd.queries && Array.isArray(cd.queries.items) ? cd.queries.items : (Array.isArray(cd.items) ? cd.items : null));
        if (includeQueries && rawQ) {
          feedItems = rawQ.map((q, i) => normalizeCockpitQuery(q, i));
          paintFeedFull();
        }
        paintKpis();
        paintChart();
        paintDestinations();
        paintDevices();
        return;
      }
      // Graceful fallback for older backends without /api/users/cockpit
      const [anRes, qItems] = await Promise.all([
        ctx.api.getQuiet(`/overview/analytics?window=${encodeURIComponent(win)}&user=${encodeURIComponent(analyticsUser)}`).catch(() => null),
        includeQueries ? fetchCockpitQueries(ctx, analyticsUser, Boolean(d.dot_enabled)).catch(() => null) : Promise.resolve(null),
      ]);
      if (mySeq !== reqSeq || !activeUsersHost || !activeUsersHost.isConnected) return;
      if (anRes && anRes.data) {
        analytics = anRes.data;
        paintKpis();
        paintChart();
        paintDestinations();
      }
      if (Array.isArray(qItems)) {
        feedItems = qItems.map((q, i) => normalizeCockpitQuery(q, i));
        paintFeedFull();
      }
    } catch (err) { /* keep current render */ }
  };

  const switchCockpitWin = (nextWin) => {
    if (!WIN_ORDER.includes(nextWin) || activeWin === nextWin) return;
    activeWin = nextWin;
    try { sessionStorage.setItem(USR_WIN_KEY, nextWin); } catch (e) { /* ignore */ }
    paintHeader();
    paintKpis();
    fetchCockpitData(nextWin, false);
  };

  const scheduleCockpitResync = () => {
    if (document.hidden || cockpitResyncTimer || !activeUsersHost || !activeUsersHost.isConnected) return;
    const waitMs = Math.max(0, 6000 - (Date.now() - lastResyncAt));
    cockpitResyncTimer = setTimeout(async () => {
      cockpitResyncTimer = null;
      if (document.hidden || !pendingResync || !activeUsersHost || !activeUsersHost.isConnected) return;
      pendingResync = false;
      lastResyncAt = Date.now();
      await fetchCockpitData(activeWin, false);
    }, waitMs);
  };

  // Assemble Cockpit Page Sections
  const destPills = el('div', { class: 'gx-ov-pills', role: 'group', 'aria-label': t('ui_ov_dest_title') });
  [
    { id: 'top', label: t('ui_ov_dest_top') },
    { id: 'sni', label: t('ui_ov_dest_sni') },
    { id: 'categories', label: t('ui_ov_dest_cat') },
    { id: 'blocked', label: t('ui_ov_dest_blk') },
  ].forEach((tab) => {
    const b = el('button', {
      type: 'button',
      class: 'gx-ov-pill',
      'aria-pressed': String(cockpitDestTab === tab.id),
      text: tab.label,
      onclick: () => {
        if (cockpitDestTab === tab.id) return;
        cockpitDestTab = tab.id;
        paintDestinations();
      },
    });
    destPillBtns[tab.id] = b;
    destPills.append(b);
  });

  const destPanel = el('div', { class: 'gx-ov-panel' },
    el('div', { class: 'gx-ov-panel__head' },
      el('span', { class: 'gx-ov-panel__t', text: t('ui_ov_dest_title') }),
      destPills),
    destFog);

  const devsPanel = el('div', { class: 'gx-ov-panel' },
    el('div', { class: 'gx-ov-panel__head' },
      el('span', { class: 'gx-ov-panel__t', text: t('ui_usr_cockpit_devs_title') })),
    devsFog);

  const chartSec = U.sec(
    t('ui_ov_an_title'),
    '',
    [el('div', { class: 'gx-ov-an' }, chartSlot, distSlot)],
    { icon: 'chart-column' },
  );

  const feedTbl = document.createElement('table');
  feedTbl.className = 'gx-qtbl gx-qtbl--cockpit';
  const thead = document.createElement('thead');
  const htr = document.createElement('tr');
  [
    [t('ui_log_th_when'), 'gx-qcol-when'],
    [t('ui_usr_dev_th_ip'), 'gx-qcol-ip'],
    [t('ui_log_th_where'), 'gx-qcol-where'],
    [t('ui_log_th_result'), 'gx-qcol-res'],
    [t('ui_log_th_lat'), 'gx-qcol-lat is-r'],
  ].forEach(([lbl, cls]) => {
    const th = document.createElement('th');
    th.className = cls;
    th.textContent = lbl;
    htr.appendChild(th);
  });
  thead.appendChild(htr);
  feedTbl.append(thead, feedBody);
  feedWrap.append(feedTbl);

  const feedSearchInp = U.input({
    value: feedSearch,
    ph: t('ui_usr_cockpit_feed_search'),
    onInput: (val) => {
      feedSearch = val;
      if (feedSearchTimer) clearTimeout(feedSearchTimer);
      feedSearchTimer = setTimeout(() => {
        feedSearchTimer = null;
        paintFeedFull();
      }, 80);
    },
  });
  feedSearchInp.classList.add('gx-ucock-search');
  feedSearchInp.dataset.searchInput = '1';
  feedSearchInp.dataset.focusKey = 'usr-cockpit-search';

  const feedSec = U.sec(
    t('ui_usr_cockpit_feed_title'),
    '',
    [feedEmpty, feedWrap],
    {
      icon: 'stethoscope',
      chips: [feedLiveChip],
      acts: [
        feedSearchInp,
        U.btn(t('ui_usr_cockpit_open_logs'), 'tertiary', () => ctx.go('logs', { user: isAdminCockpit ? '_admin' : rawUserId }), { icon: 'chevron-right' }),
      ],
    },
  );

  paintHeader();
  paintKpis();
  paintChart();
  paintDestinations();
  paintDevices();
  paintFeedFull();

  host.append(
    headSlot,
    kpiSlot,
    chartSec,
    el('div', { class: 'gx-ov-split' }, destPanel, devsPanel),
    feedSec,
  );

  // Hydrate analytics + queries smoothly in place after instant (<16ms) shell render
  if (d._pendingCockpit || !analytics || !preCockpit) {
    fetchCockpitData(activeWin, Boolean(d._pendingCockpit || !preCockpit));
  }

  let cockpitHiddenDirty = false;
  let cockpitHiddenFeedDirty = false;
  let cockpitHiddenHeaderDirty = false;
  let cockpitRafNeedChart = false;

  const scheduleCockpitPaint = (withChart = false) => {
    if (withChart) cockpitRafNeedChart = true;
    if (document.hidden) {
      cockpitHiddenDirty = true;
      return;
    }
    if (cockpitPaintRaf) return;
    cockpitPaintRaf = requestAnimationFrame(() => {
      cockpitPaintRaf = null;
      if (document.hidden || activeUsersHost !== host) {
        cockpitHiddenDirty = true;
        return;
      }
      const needChart = cockpitRafNeedChart;
      cockpitRafNeedChart = false;
      paintKpis();
      if (needChart) paintChart(false);
    });
  };

  // Live SSE Handler for User Cockpit (guarded against document.hidden, zero full-section innerHTML rebuilds)
  const onCockpitLive = (ev) => {
    if (!ev) return;
    if (ev.type === 'status' || ev.type === 'hello') {
      const st = live.getState();
      if (!document.hidden) syncLiveChips(Boolean(ev.connected !== false && st.connected));
    }
    if (ev.type === 'queries' && Array.isArray(ev.items) && ev.items.length) {
      if (!document.hidden) syncLiveChips(true);
      const matched = [];
      let servedDelta = 0;
      for (let i = 0; i < ev.items.length; i += 1) {
        const raw = ev.items[i] || {};
        if (!matchesCockpitUser(raw.user_id || raw.user)) continue;
        const norm = normalizeCockpitQuery(raw, i);
        matched.push(norm);
        const isPausedOut = norm.outcome === 'paused' || Number(raw.outcome_code) === 5 || isUserPaused(ent);
        if (!isPausedOut) servedDelta += 1;
      }
      if (matched.length) {
        feedItems = [...matched.slice().reverse(), ...feedItems].slice(0, COCKPIT_MAX_FEED_ROWS);
        if (servedDelta > 0) {
          if (!analytics) analytics = { window: activeWin, summary: { total: 0, blocked: 0, cached: 0, upstream: 0, sni_proxy: 0 }, destinations: { top_allowed: [], top_sni: [], top_blocked: [], categories: [] } };
          if (!analytics.summary) analytics.summary = { total: 0, blocked: 0, cached: 0, upstream: 0, sni_proxy: 0 };
          const sum = analytics.summary;
          const ser = analytics.series;
          const lastIdx = (ser && Array.isArray(ser.total) && ser.total.length) ? (ser.total.length - 1) : -1;
          matched.forEach((it) => {
            if (it.outcome === 'paused') return;
            sum.total = (Number(sum.total) || 0) + 1;
            const isBlk = it.outcome === 'blocked_list' || it.outcome === 'blocked_custom';
            const isCache = it.outcome === 'cache';
            const isSni = it.outcome === 'sni_proxy';
            if (isBlk) sum.blocked = (Number(sum.blocked) || 0) + 1;
            else if (isCache) sum.cached = (Number(sum.cached) || 0) + 1;
            else if (isSni) sum.sni_proxy = (Number(sum.sni_proxy) || 0) + 1;
            else sum.upstream = (Number(sum.upstream) || 0) + 1;
            if (lastIdx >= 0) {
              ser.total[lastIdx] = (Number(ser.total[lastIdx]) || 0) + 1;
              if (Array.isArray(ser.cached) && isCache) ser.cached[lastIdx] = (Number(ser.cached[lastIdx]) || 0) + 1;
              if (Array.isArray(ser.sni) && isSni) ser.sni[lastIdx] = (Number(ser.sni[lastIdx]) || 0) + 1;
              if (Array.isArray(ser.blocked) && isBlk) ser.blocked[lastIdx] = (Number(ser.blocked[lastIdx]) || 0) + 1;
              if (ser.total[lastIdx] > (Number(ser.peak) || 0)) ser.peak = ser.total[lastIdx];
            }
          });
          const totNow = Math.max(1, Number(sum.total) || 1);
          sum.cache_hit_pct = Math.round(((Number(sum.cached) || 0) / totNow) * 1000) / 10;
          sum.blocked_pct = Math.round(((Number(sum.blocked) || 0) / totNow) * 1000) / 10;
          sum.sni_pct = Math.round(((Number(sum.sni_proxy) || 0) / totNow) * 1000) / 10;
        }
        pendingResync = true;
        if (document.hidden) {
          cockpitHiddenFeedDirty = true;
          cockpitHiddenDirty = true;
          return;
        }
        prependFeedRows(matched);
        if (servedDelta > 0) scheduleCockpitPaint(true);
        scheduleCockpitResync();
      }
    }
    if (ev.type === 'pulse') {
      if (!document.hidden) syncLiveChips(true);
      const pSeq = Number(ev.stats && ev.stats.seq) || 0;
      if (pSeq > lastSeqSeen) {
        lastSeqSeen = pSeq;
        pendingResync = true;
        if (!document.hidden) scheduleCockpitResync();
      }
      if (ev.users_live && typeof ev.users_live === 'object') {
        const keysToApply = isAdminCockpit ? ['_admin', '_dot'] : [rawUserId];
        let headerDirty = false;
        let kpiDirty = false;
        keysToApply.forEach((uid) => {
          const patch = ev.users_live[uid];
          if (!patch || typeof patch !== 'object') return;
          const target = uid === '_admin'
            ? d.admin
            : (uid === '_dot'
                ? d.dot_shared
                : ((Array.isArray(d.users) ? d.users.find((u) => u && u.id === uid) : null) || ent));
          if (!target) return;
          if (!target.stats) target.stats = {};
          const prevSniOn = target.sni_enabled !== false;
          const prevWin = userWinStats(target, activeWin);
          const prevAct = Number(target.stats.active_conns) || 0;
          const prevDevs = Number(target.devices_count) || (Array.isArray(target.devices) ? target.devices.length : 0);

          if (patch.windows && typeof patch.windows === 'object') {
            target.stats.windows = { ...(target.stats.windows || {}), ...patch.windows };
          }
          if (patch.active_conns !== undefined) {
            target.stats.active_conns = Number(patch.active_conns) || 0;
          }
          if (patch.devices_count !== undefined) {
            target.devices_count = Number(patch.devices_count) || 0;
          }
          if (typeof patch.sni_enabled === 'boolean' && prevSniOn !== patch.sni_enabled) {
            target.sni_enabled = patch.sni_enabled;
            headerDirty = true;
            kpiDirty = true;
          }

          const nextWin = userWinStats(target, activeWin);
          const nextAct = Number(target.stats.active_conns) || 0;
          const nextDevs = Number(target.devices_count) || (Array.isArray(target.devices) ? target.devices.length : 0);
          if (
            nextWin.queries !== prevWin.queries
            || nextWin.blocked !== prevWin.blocked
            || nextWin.paused !== prevWin.paused
            || nextWin.sni_bytes_down !== prevWin.sni_bytes_down
            || nextWin.sni_bytes_up !== prevWin.sni_bytes_up
            || nextWin.sni_conns !== prevWin.sni_conns
            || nextAct !== prevAct
            || nextDevs !== prevDevs
          ) {
            kpiDirty = true;
          }
        });
        if (kpiDirty && analytics && analytics.sni) {
          const curWs = isAdminCockpit ? adminCombinedWinStats(d, activeWin) : userWinStats(resolveCockpitEntity() || ent, activeWin);
          const curAct = isAdminCockpit
            ? adminCombinedActivity(d).activeConns
            : Number((resolveCockpitEntity() || ent).stats && (resolveCockpitEntity() || ent).stats.active_conns) || 0;
          analytics.sni.window_bytes_down = curWs.sni_bytes_down;
          analytics.sni.window_bytes_up = curWs.sni_bytes_up;
          analytics.sni.window_conns = curWs.sni_conns;
          analytics.sni.active_conns = curAct;
        }
        if (document.hidden) {
          if (headerDirty) cockpitHiddenHeaderDirty = true;
          if (kpiDirty) cockpitHiddenDirty = true;
          return;
        }
        if (headerDirty) paintHeader();
        if (kpiDirty) scheduleCockpitPaint(false);
      }
    }
  };

  usersLiveCtrl = {
    get data() { return d; },
    cockpit: true,
    applyUsersData: (nextData) => {
      const prevEnt = resolveCockpitEntity() || ent;
      d = nextData;
      const nextEnt = resolveCockpitEntity() || ent;
      const headerChanged = !prevEnt
        || (prevEnt.enabled !== false) !== (nextEnt.enabled !== false)
        || (prevEnt.sni_enabled !== false) !== (nextEnt.sni_enabled !== false)
        || String(prevEnt.name || '') !== String(nextEnt.name || '')
        || String(prevEnt.path || '') !== String(nextEnt.path || '');
      ent = nextEnt;
      if (document.hidden) {
        if (headerChanged) cockpitHiddenHeaderDirty = true;
        cockpitHiddenDirty = true;
        return;
      }
      if (headerChanged) paintHeader();
      paintKpis();
      paintDevices(false);
    },
  };

  usersVisHandler = () => {
    if (document.hidden || activeUsersHost !== host) return;
    live.tickClocks(host);
    const st = live.getState();
    syncLiveChips(Boolean(st.connected));
    if (cockpitHiddenHeaderDirty) {
      cockpitHiddenHeaderDirty = false;
      paintHeader();
    }
    if (cockpitHiddenDirty) {
      cockpitHiddenDirty = false;
      paintKpis();
      paintChart(false);
      paintDevices(false);
    }
    if (cockpitHiddenFeedDirty) {
      cockpitHiddenFeedDirty = false;
      paintFeedFull();
    }
    if (pendingResync) {
      scheduleCockpitResync();
    }
  };
  document.addEventListener('visibilitychange', usersVisHandler);

  live.acquire('users');
  unsubUsersLive = live.subscribe(onCockpitLive);
  usersClockTimer = setInterval(() => {
    if (!document.hidden) live.tickClocks(host);
  }, 1000);
}

// ── Main Users Page Module ──────────────────────────────────────────────
export default {
  interval: 15000,

  unmount() {
    cleanupUsersLive(true);
    if (usrSearchTimer) {
      clearTimeout(usrSearchTimer);
      usrSearchTimer = null;
    }
    if (feedSearchTimer) {
      clearTimeout(feedSearchTimer);
      feedSearchTimer = null;
    }
    activeUsersHost = null;
  },

  isLiveManaged() {
    return Boolean(usersLiveCtrl && activeUsersHost && activeUsersHost.childElementCount > 0);
  },

  onSilentData(nextData, ctx) {
    if (!usersLiveCtrl || !activeUsersHost || !nextData) return;
    if (ctx && ctx.setUsersSnap) ctx.setUsersSnap(nextData.users || []);
    if (usersLiveCtrl.cockpit) {
      usersLiveCtrl.applyUsersData(nextData);
      return;
    }
    const prevIds = (usersLiveCtrl.data.users || []).map((u) => u.id).join(',');
    const nextIds = (nextData.users || []).map((u) => u.id).join(',');
    if (prevIds !== nextIds) {
      this.render(activeUsersHost, nextData, ctx);
      return;
    }
    usersLiveCtrl.applyUsersData(nextData);
  },

  async load(ctx) {
    const userParam = ctx && ctx.params && ctx.params.get('user');
    if (userParam) {
      const analyticsUser = (userParam === '_admin' || userParam === '_admin_all') ? '_admin_all' : userParam;
      const cachedList = (usersLiveCtrl && usersLiveCtrl.data) || lastUsersData;
      const hasCached = Boolean(
        cachedList && (
          analyticsUser === '_admin_all'
          || userParam === '_dot'
          || (Array.isArray(cachedList.users) && cachedList.users.some((u) => u && u.id === userParam))
        ),
      );
      if (hasCached) {
        return {
          ...cachedList,
          _pendingCockpit: { userId: userParam, analyticsUser, window: activeWin },
        };
      }
      // Cold load: single /api/users/cockpit round-trip with graceful fallback for older backends
      const cockRes = await ctx.api.getQuiet(`/users/cockpit?user=${encodeURIComponent(analyticsUser)}&window=${encodeURIComponent(activeWin)}&limit=80`).catch(() => null);
      if (cockRes && cockRes.data && (cockRes.data.users_data || cockRes.data.users || cockRes.data.analytics || cockRes.data.user || cockRes.data.admin)) {
        const cd = cockRes.data;
        const baseList = normalizeCockpitBundleToList(cd, userParam);
        if (baseList) {
          lastUsersData = baseList;
          if (ctx.setUsersSnap && Array.isArray(baseList.users)) ctx.setUsersSnap(baseList.users);
          const coldQ = Array.isArray(cd.queries)
            ? cd.queries
            : (cd.queries && Array.isArray(cd.queries.items) ? cd.queries.items : (Array.isArray(cd.items) ? cd.items : []));
          return {
            ...baseList,
            _cockpit: {
              userId: userParam,
              analyticsUser,
              window: activeWin,
              analytics: cd.analytics || null,
              queries: coldQ,
            },
          };
        }
      }
      const [uRes, anRes] = await Promise.all([
        ctx.api.get('/users'),
        ctx.api.getQuiet(`/overview/analytics?window=${encodeURIComponent(activeWin)}&user=${encodeURIComponent(analyticsUser)}`),
      ]);
      const d = (uRes && uRes.data) || {};
      lastUsersData = d;
      if (ctx.setUsersSnap) ctx.setUsersSnap(d.users || []);
      const queries = await fetchCockpitQueries(ctx, analyticsUser, Boolean(d.dot_enabled));
      return {
        ...d,
        _cockpit: {
          userId: userParam,
          analyticsUser,
          window: activeWin,
          analytics: (anRes && anRes.data) || null,
          queries,
        },
      };
    }
    const r = await ctx.api.get('/users');
    const d = r.data || {};
    lastUsersData = d;
    if (ctx.setUsersSnap) ctx.setUsersSnap(d.users || []);
    return d;
  },

  render(host, initialData, ctx) {
    cleanupUsersLive(false);
    activeUsersHost = host;
    host.innerHTML = '';

    let d = initialData || {};

    // Full-Screen Per-User Live Cockpit when #users?user=<uid> is active
    const userParam = ctx.params && ctx.params.get('user');
    if (userParam) {
      renderUserCockpit(host, d, ctx, userParam);
      return;
    }

    // One-shot deep link #users?action=add
    const actionParam = ctx.params && ctx.params.get('action');
    if (actionParam === 'add') {
      scrubHashParams(ctx);
      setTimeout(() => openAddUserDrawer(ctx), 20);
    }

    const rowRefs = new Map(); // uid -> DOM refs for 0-flicker in-place live updates
    const entityMap = new Map(); // uid -> live entity object
    const inFlightSni = new Set();

    const indexEntities = (dataDoc) => {
      entityMap.clear();
      const adm = dataDoc.admin || { id: '_admin', stats: {}, devices: [] };
      adm.id = '_admin';
      entityMap.set('_admin', adm);
      if (dataDoc.dot_shared) {
        dataDoc.dot_shared.id = '_dot';
        entityMap.set('_dot', dataDoc.dot_shared);
      }
      (Array.isArray(dataDoc.users) ? dataDoc.users : []).forEach((u) => {
        if (u && u.id) entityMap.set(u.id, u);
      });
    };
    indexEntities(d);

    const toggleEntitySni = async (uid, displayName, swBtn) => {
      if (inFlightSni.has(uid)) return;
      const ent = entityMap.get(uid);
      if (!ent || isUserPaused(ent)) return;
      const nextOn = ent.sni_enabled === false;
      inFlightSni.add(uid);
      if (swBtn) swBtn.disabled = true;
      try {
        const payload = uid === '_admin'
          ? { id: '_admin', sni_enabled: nextOn, sync_dot: true }
          : { id: uid, sni_enabled: nextOn };
        const res = await ctx.api.post('/users/sni', payload, { busy: t('ui_svc_applying') });
        toast(nextOn ? t('ui_usr_sni_on_toast', displayName) : t('ui_usr_sni_off_toast', displayName));
        if (res && res.data && res.data.users_data) {
          d = res.data.users_data;
          indexEntities(d);
          syncAllEntityRefs();
        } else {
          ent.sni_enabled = nextOn;
          if (uid === '_admin' && d.dot_shared) d.dot_shared.sni_enabled = nextOn;
          syncOneEntityRef(uid);
        }
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        inFlightSni.delete(uid);
        if (swBtn) swBtn.disabled = isUserPaused(entityMap.get(uid));
      }
    };

    const syncOneEntityRef = (uid, bumpKind = '') => {
      if (uid === '_dot') {
        syncOneEntityRef('_admin', bumpKind);
        return;
      }
      const ref = rowRefs.get(uid);
      const ent = entityMap.get(uid);
      if (!ref || !ent) return;

      const isAdminRow = uid === '_admin';
      const paused = isUserPaused(ent);
      const ws = isAdminRow ? adminCombinedWinStats(d, activeWin) : userWinStats(ent, activeWin);
      const nowMs = Date.now();
      const admAct = isAdminRow ? adminCombinedActivity(d, nowMs) : null;
      const st = ent.stats || {};
      const lastMs = isAdminRow ? admAct.lastMs : userLastSeenMs(ent);
      const activeNow = isAdminRow ? admAct.activeNow : isUserActiveNow(ent, nowMs);
      const activeConns = isAdminRow
        ? admAct.activeConns
        : ((Number(st.active_conns) || 0) || (st.sni ? Number(st.sni.active_conns) || 0 : 0));
      const devsCount = isAdminRow
        ? mergeAdminDevices(d).length
        : (Array.isArray(ent.devices) ? ent.devices.length : (Number(ent.devices_count) || 0));

      if (ref.liveDot) {
        ref.liveDot.classList.toggle('gx-snidot--pulse', !paused && activeNow);
        ref.liveDot.classList.toggle('gx-snidot--paused', paused);
        ref.liveDot.classList.toggle('gx-snidot--idle', !paused && !activeNow);
      }

      if (ref.liveLineEl) {
        ref.liveLineEl.classList.toggle('is-paused', paused);
      }

      if (ref.agoEl) {
        if (paused) {
          delete ref.agoEl.dataset.agoTs;
          ref.agoEl.textContent = ws.paused > 0
            ? `⏸ ${t('ui_usr_paused_live')} · ${t('ui_usr_paused_refused', fmtNum(ws.paused))}`
            : `⏸ ${t('ui_usr_paused_live')}`;
        } else if (lastMs > 0) {
          ref.agoEl.dataset.agoTs = String(lastMs);
          ref.agoEl.textContent = live.formatAgeMs(lastMs, nowMs);
        } else {
          delete ref.agoEl.dataset.agoTs;
          ref.agoEl.textContent = t('ui_usr_idle_live');
        }
      }
      if (ref.domEl) {
        const dom = paused ? '' : (isAdminRow ? admAct.domain : userLastDomain(ent));
        ref.domEl.textContent = dom ? `· ${dom}` : '';
        ref.domEl.title = dom;
        ref.domEl.hidden = !dom;
      }
      if (ref.ipMetaEl) {
        const ip = paused ? '' : String(isAdminRow ? admAct.ip : (st.last_ip || '')).trim();
        const proto = paused ? '' : String(isAdminRow ? admAct.proto : (st.last_proto || '')).trim();
        const parts = [ip, proto].filter(Boolean).join(' · ');
        ref.ipMetaEl.textContent = parts ? `· ${parts}` : '';
        ref.ipMetaEl.title = parts;
        ref.ipMetaEl.hidden = !parts;
      }
      if (ref.sniSw) {
        ref.sniSw.setAttribute('aria-checked', String(!paused && ent.sni_enabled !== false));
        ref.sniSw.disabled = paused || inFlightSni.has(uid);
        ref.sniSw.title = paused ? t('ui_usr_paused_sni_tip') : `${ent.name || 'Admin'} — SNI Proxy`;
      }
      if (ref.devBtn) {
        const txt = ref.devBtnIsLong
          ? t('ui_usr_devices_btn', fmtNum(devsCount))
          : t('ui_usr_dev_cnt', fmtNum(devsCount));
        const tNode = ref.devBtn.querySelector('.gx-devbtn__t') || ref.devBtn;
        tNode.textContent = txt;
      }
      if (ref.qValEl) {
        const nextQ = fmtNum(ws.queries);
        if (ref.qValEl.textContent !== nextQ) {
          ref.qValEl.textContent = nextQ;
          if (bumpKind === 'query' && !paused) bumpEl(ref.qValEl);
        }
      }
      if (ref.qSubEl) {
        if (paused && ws.paused > 0) {
          ref.qSubEl.textContent = t('ui_usr_paused_refused', fmtNum(ws.paused));
        } else {
          ref.qSubEl.textContent = ws.blocked > 0
            ? `${t('ui_usr_stat_blocked')}: ${blockedPctText(ws.queries, ws.blocked)}`
            : (lastMs > 0 ? live.formatAgeMs(lastMs, nowMs) : t('ui_usr_never_seen'));
        }
      }
      if (ref.sniBox) {
        const totBytes = ws.sni_bytes_down + ws.sni_bytes_up;
        ref.sniBox.classList.toggle('is-idle', paused || (totBytes === 0 && activeConns === 0));
        if (ref.sniActiveDot) ref.sniActiveDot.hidden = paused || !(activeConns > 0);
        if (ref.sniTopText) {
          const txt = totBytes > 0
            ? `↓ ${fmtBytes(ws.sni_bytes_down)} · ↑ ${fmtBytes(ws.sni_bytes_up)}`
            : fmtBytes(0);
          if (ref.sniTopText.textContent !== txt) {
            ref.sniTopText.textContent = txt;
            if (bumpKind === 'sni' && !paused) bumpEl(ref.sniTopText);
          }
        }
        if (ref.sniSubText) {
          ref.sniSubText.textContent = ws.sni_conns > 0 ? t('ui_sni_conns_short', fmtNum(ws.sni_conns)) : '';
          ref.sniSubText.hidden = !(ws.sni_conns > 0);
        }
        if (ref.sniSpark && typeof ref.sniSpark.update === 'function') {
          const ser = paused ? new Array(WIN_SERIES_LEN[activeWin] || 24).fill(0) : userSniSeries(ent, activeWin);
          ref.sniSpark.update(ser, { window: activeWin });
        }
      }
      // Unified Admin Card dedicated windowed SNI + DNS metric strip (expanded & collapsed)
      if (ref.admSniWinLbl) ref.admSniWinLbl.textContent = `${t('ui_usr_adm_sni_lbl')} [${winShortLabel(activeWin)}]`;
      if (ref.admSniValEl) {
        const sniTot = ws.sni_bytes_down + ws.sni_bytes_up;
        const nextVal = sniTot > 0
          ? `↓ ${fmtBytes(ws.sni_bytes_down)} · ↑ ${fmtBytes(ws.sni_bytes_up)}${ws.sni_conns > 0 ? ` · ${t('ui_sni_conns_short', fmtNum(ws.sni_conns))}` : ''}`
          : `${fmtBytes(0)}${ws.sni_conns > 0 ? ` · ${t('ui_sni_conns_short', fmtNum(ws.sni_conns))}` : ''}`;
        if (ref.admSniValEl.textContent !== nextVal) {
          ref.admSniValEl.textContent = nextVal;
          if (bumpKind === 'sni') bumpEl(ref.admSniValEl);
        }
      }
      if (ref.admSniDot) ref.admSniDot.hidden = !(activeConns > 0);
      if (ref.admSniSpark && typeof ref.admSniSpark.update === 'function') {
        ref.admSniSpark.update(adminCombinedSniSeries(d, activeWin), { window: activeWin });
      }
      if (ref.admDnsWinLbl) ref.admDnsWinLbl.textContent = `${t('ui_usr_adm_dns_lbl')} [${winShortLabel(activeWin)}]`;
      if (ref.admDnsValEl) {
        const nextQ = ws.blocked > 0
          ? `${fmtNum(ws.queries)} (${t('ui_usr_stat_blocked')}: ${fmtNum(ws.blocked)})`
          : fmtNum(ws.queries);
        if (ref.admDnsValEl.textContent !== nextQ) {
          ref.admDnsValEl.textContent = nextQ;
          if (bumpKind === 'query') bumpEl(ref.admDnsValEl);
        }
      }
    };

    const syncAllEntityRefs = () => {
      rowRefs.forEach((_r, uid) => syncOneEntityRef(uid));
      syncHeaderWindowBadges();
    };

    // Header Live Chip + Window Switcher (1h | 24h | 7d | 30d)
    const initLiveSt = live.getState();
    const liveDot = el('span', { class: `gx-snidot${initLiveSt.connected ? ' gx-snidot--pulse' : ' gx-snidot--idle'}`, 'aria-hidden': 'true' });
    const liveLbl = el('span', { text: initLiveSt.connected ? t('ui_live_badge') : t('ui_live_reconn') });
    const liveMeta = el('span', { class: 'gx-livechip__meta', text: '' });
    const liveChip = el('span', { class: `gx-livechip${initLiveSt.connected ? '' : ' is-off'}` }, liveDot, liveLbl, liveMeta);

    const syncLiveChip = (isConn, qpsVal = 0) => {
      liveChip.classList.toggle('is-off', !isConn);
      liveDot.classList.toggle('gx-snidot--pulse', Boolean(isConn));
      liveDot.classList.toggle('gx-snidot--idle', !isConn);
      liveLbl.textContent = isConn ? t('ui_live_badge') : t('ui_live_reconn');
      const qpm = Number(qpsVal) > 0 ? (Number(qpsVal) * 60) : 0;
      liveMeta.textContent = isConn && qpm > 0 ? `· ~${qpm >= 10 ? Math.round(qpm) : qpm.toFixed(1).replace(/\.0$/, '')}/m` : '';
    };

    const winSegSlot = el('div');
    const headerWinBadges = [];
    const syncHeaderWindowBadges = () => {
      const lbl = winShortLabel(activeWin);
      headerWinBadges.forEach((b) => { b.textContent = lbl; });
    };

    const setActiveWindow = (nextWin) => {
      if (!WIN_ORDER.includes(nextWin) || activeWin === nextWin) return;
      activeWin = nextWin;
      try { sessionStorage.setItem(USR_WIN_KEY, nextWin); } catch (e) { /* ignore */ }
      paintWinSeg();
      syncAllEntityRefs();
    };
    const cycleWindow = () => setActiveWindow(nextWinOf(activeWin));

    const paintWinSeg = () => {
      winSegSlot.innerHTML = '';
      winSegSlot.append(U.seg(
        WIN_ORDER.map((w) => ({
          label: winShortLabel(w),
          on: activeWin === w,
          pick: () => setActiveWindow(w),
        })),
        { aria: t('ui_usr_win_cycle_tip') },
      ));
    };
    paintWinSeg();

    const topBar = el('div', { class: 'gx-usr-topbar' }, liveChip, winSegSlot);

    // 1. Unified Collapsible & Clickable Primary Admin Card (U.readFogState/writeFogState + SNI Sparkline)
    let adminCardOpen = U.readFogState('users-admin-card', true);
    const adminCardHost = el('div');

    const paintAdminCard = () => {
      adminCardHost.textContent = '';
      const admin = d.admin || { id: '_admin', sni_enabled: true, stats: {}, devices: [] };
      const admDot = el('span', { class: 'gx-snidot gx-snidot--idle', 'aria-hidden': 'true' });
      const admAgoEl = el('span', { class: 'gx-usr-live__ago', text: t('ui_usr_idle_live') });
      const admDomEl = el('span', { class: 'gx-usr-live__dom gx-mono' });
      const admIpMetaEl = el('span', { class: 'gx-usr-live__meta gx-mono' });
      const admLiveLine = el('div', { class: 'gx-usr-live' }, admAgoEl, admDomEl, admIpMetaEl);

      const admSniSw = buildInlineSniSwitch(
        admin.sni_enabled !== false,
        `${t('ui_usr_admin_title')} — SNI Proxy`,
        (btn) => toggleEntitySni('_admin', t('ui_usr_admin_title'), btn),
      );
      const admDevCount = mergeAdminDevices(d).length;
      const admDevBtnText = el('span', { class: 'gx-devbtn__t', text: t('ui_usr_devices_btn', fmtNum(admDevCount)) });
      const admDevBtn = el('button', {
        type: 'button',
        class: 'ga-btn ga-btn--tertiary ga-btn--sm ga-btn--wi',
        onclick: () => openUserDevicesDrawer(ctx, '_admin_all', { listData: d }),
      }, icon('smartphone', 14), admDevBtnText);

      const admSniWinLbl = el('span', { class: 'gx-usr-admstat__k', text: `${t('ui_usr_adm_sni_lbl')} [${winShortLabel(activeWin)}]` });
      const admSniDot = el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true', hidden: true });
      const admSniValEl = el('span', { class: 'gx-usr-admstat__v', text: fmtBytes(0) });
      const admSniSpark = U.sniSparkline(adminCombinedSniSeries(d, activeWin), {
        window: activeWin,
        width: '100%',
        height: '20px',
        cls: 'gx-adm-snispark',
      });

      const admDnsWinLbl = el('span', { class: 'gx-usr-admstat__k', text: `${t('ui_usr_adm_dns_lbl')} [${winShortLabel(activeWin)}]` });
      const admDnsValEl = el('span', { class: 'gx-usr-admstat__v', text: '0' });

      const openAdminCockpit = () => ctx.go('users', { user: '_admin_all' });
      const toggleAdminCard = () => {
        adminCardOpen = !adminCardOpen;
        U.writeFogState('users-admin-card', adminCardOpen);
        paintAdminCard();
      };

      rowRefs.set('_admin', {
        liveDot: admDot,
        liveLineEl: admLiveLine,
        agoEl: admAgoEl,
        domEl: admDomEl,
        ipMetaEl: admIpMetaEl,
        sniSw: admSniSw,
        devBtn: admDevBtn,
        devBtnIsLong: true,
        admSniWinLbl,
        admSniDot,
        admSniValEl,
        admSniSpark,
        admDnsWinLbl,
        admDnsValEl,
      });
      syncOneEntityRef('_admin');

      if (!adminCardOpen) {
        const bar = el('div', { class: 'gx-admbar' },
          el('button', {
            type: 'button',
            class: 'gx-admbar__who gx-adm-click',
            title: t('ui_usr_adm_cockpit_tip'),
            onclick: openAdminCockpit,
          },
          admDot,
          el('span', { class: 'gx-admbar__ic', 'aria-hidden': 'true' }, icon('shield-check', 15)),
          el('span', { class: 'gx-admbar__t', text: t('ui_usr_admin_title') }),
          U.chip(t('ui_usr_admin_badge'), 'accent', { tiny: true, nodot: true })),
          el('button', {
            type: 'button',
            class: 'gx-admbar__metrics gx-adm-click',
            title: t('ui_usr_adm_cockpit_tip'),
            onclick: openAdminCockpit,
          },
          el('span', { class: 'gx-admbar__m' }, admSniWinLbl, admSniDot, admSniValEl),
          el('span', { class: 'gx-admbar__sep', 'aria-hidden': 'true', text: '·' }),
          el('span', { class: 'gx-admbar__m' }, admDnsWinLbl, admDnsValEl)),
          el('div', { class: 'gx-admbar__acts' },
            el('span', { class: 'gx-usr-sni-cell' }, admSniSw),
            U.btn(t('ui_usr_btn_connect_qr'), 'primary', () => openConnectDrawer(ctx, '_admin', { isAdmin: true, listData: d }), { icon: 'qr-code' }),
            U.btn(t('ui_usr_adm_expand'), 'tertiary', toggleAdminCard, { icon: 'chevron-down' })));
        adminCardHost.append(bar);
        return;
      }

      const admControlBar = el('div', { class: 'gx-usr-admlive' },
        el('div', { class: 'gx-usr-admlive__l' }, admDot, admLiveLine),
        el('div', { class: 'gx-usr-admlive__r' },
          el('span', { class: 'gx-usr-sni-cell' },
            admSniSw,
            el('span', { class: 'gx-small', text: t('ui_usr_th_sni') })),
          admDevBtn));

      const admStatsStrip = el('div', { class: 'gx-usr-admstats' },
        el('button', {
          type: 'button',
          class: 'gx-usr-admstat gx-adm-click',
          title: t('ui_usr_adm_cockpit_tip'),
          onclick: openAdminCockpit,
        },
        el('span', { class: 'gx-usr-admstat__head' }, admSniWinLbl, icon('chevron-right', 12)),
        el('span', { class: 'gx-usr-admstat__row' }, admSniDot, admSniValEl),
        admSniSpark),
        el('button', {
          type: 'button',
          class: 'gx-usr-admstat gx-adm-click',
          title: t('ui_usr_adm_cockpit_tip'),
          onclick: openAdminCockpit,
        },
        el('span', { class: 'gx-usr-admstat__head' }, admDnsWinLbl, icon('chevron-right', 12)),
        el('span', { class: 'gx-usr-admstat__row' }, admDnsValEl)));

      const adminKvRows = [
        {
          k: 'DNS-over-HTTPS (DoH)',
          v: admin.doh_url || t('ui_ov_not_configured'),
          mono: Boolean(admin.doh_url),
          btns: admin.doh_url ? [U.copyBtn(admin.doh_url)] : [],
        },
        d.dot_enabled && admin.dot_addr
          ? {
              k: 'DNS-over-TLS (DoT)',
              v: admin.dot_addr,
              mono: true,
              btns: [U.copyBtn(admin.dot_addr)],
            }
          : {
              k: 'DNS-over-TLS (DoT)',
              chip: U.chip(t('ui_ov_dot_off'), 'default'),
              s: t('ui_ov_dot_off_hint'),
            },
      ];

      const adminSec = U.sec(
        t('ui_usr_admin_title'),
        '',
        [admControlBar, admStatsStrip, U.kv(adminKvRows)],
        {
          icon: 'shield-check',
          chips: [
            U.chip(t('ui_usr_admin_badge'), 'accent'),
            d.wildcard_dot ? U.chip('Wildcard DoT ★', 'success', { tiny: true }) : null,
          ],
          acts: [
            U.btn(t('ui_fog_collapse'), 'ghost', toggleAdminCard, { icon: 'chevron-up' }),
            U.btn(t('ui_usr_btn_stats'), 'tertiary', openAdminCockpit, { icon: 'chart-column' }),
            U.btn(t('ui_usr_btn_connect_qr'), 'primary', () => openConnectDrawer(ctx, '_admin', { isAdmin: true, listData: d }), { icon: 'qr-code' }),
          ],
        },
      );
      const secTitleEl = adminSec.querySelector('.gx-h2');
      if (secTitleEl) {
        secTitleEl.textContent = '';
        secTitleEl.append(el('button', {
          type: 'button',
          class: 'gx-adm-click gx-adm-titlebtn',
          title: t('ui_usr_adm_cockpit_tip'),
          onclick: openAdminCockpit,
        }, el('span', { text: t('ui_usr_admin_title') }), icon('chevron-right', 13)));
      }
      adminCardHost.append(adminSec);
    };
    paintAdminCard();

    // 2. Personal DNS Users Card (Balanced Full-Width Grid + Clickable Row -> Full-Screen User Cockpit)
    const users = Array.isArray(d.users) ? d.users : [];
    const activeCount = users.filter((u) => u.enabled !== false).length;
    const listSlot = el('div');

    const paintList = () => {
      listSlot.innerHTML = '';
      Array.from(rowRefs.keys()).forEach((k) => {
        if (k !== '_admin') rowRefs.delete(k);
      });
      headerWinBadges.length = 0;

      const curUsers = Array.isArray(d.users) ? d.users : [];
      if (!curUsers.length) {
        listSlot.append(U.empty(
          'persons',
          t('ui_usr_empty_title'),
          t('ui_usr_empty_desc'),
          {
            btns: [U.btn(t('ui_usr_btn_add'), 'primary', () => openAddUserDrawer(ctx), { icon: 'plus', md: true })],
          },
        ));
        return;
      }

      const q = searchQuery.trim().toLowerCase();
      const filtered = curUsers.filter((u) => {
        if (statusFilter === 'active' && u.enabled === false) return false;
        if (statusFilter === 'paused' && u.enabled !== false) return false;
        if (!q) return true;
        const st = u.stats || {};
        const hay = `${u.name || ''} ${u.slug || ''} ${u.note || ''} ${u.path || ''} ${st.last_domain || ''} ${st.last_ip || ''}`.toLowerCase();
        return hay.includes(q);
      });

      filtered.sort((a, b) => {
        const wa = userWinStats(a, activeWin);
        const wb = userWinStats(b, activeWin);
        if (sortBy === 'name') return String(a.name || '').localeCompare(String(b.name || ''));
        if (sortBy === 'sni_bytes') return (wb.sni_bytes_down + wb.sni_bytes_up) - (wa.sni_bytes_down + wa.sni_bytes_up);
        if (sortBy === 'blocked' || sortBy === 'blocked_24h') return wb.blocked - wa.blocked;
        if (sortBy === 'last_seen') return userLastSeenMs(b) - userLastSeenMs(a);
        return wb.queries - wa.queries;
      });

      if (!filtered.length) {
        listSlot.append(U.empty('magnifier', t('ui_usr_no_match'), t('ui_usr_no_match_d')));
        return;
      }

      const rows = filtered.map((u) => {
        const enabled = u.enabled !== false;
        const liveDotEl = el('span', { class: `gx-snidot${enabled ? ' gx-snidot--idle' : ' gx-snidot--paused'}`, 'aria-hidden': 'true' });
        const agoEl = el('span', { class: 'gx-usr-live__ago', text: t('ui_usr_idle_live') });
        const domEl = el('span', { class: 'gx-usr-live__dom gx-mono' });
        const ipMetaEl = el('span', { class: 'gx-usr-live__meta gx-mono' });
        const liveLineEl = el('div', { class: `gx-usr-live${!enabled ? ' is-paused' : ''}` }, agoEl, domEl, ipMetaEl);

        const whoNode = el('div', { class: 'gx-uname' },
          el('span', { class: 'gx-uav', style: avatarStyle(u.name), text: initials(u.name) }),
          el('div', { class: 'gx-uname__t' },
            el('div', { class: 'gx-usr-namerow' },
              liveDotEl,
              el('span', { class: 'gx-uname__n', text: u.name }),
              !enabled ? U.chip(t('ui_usr_state_paused'), 'warning', { tiny: true, nodot: true }) : null),
            liveLineEl));

        const sniSw = buildInlineSniSwitch(
          enabled && u.sni_enabled !== false,
          `${u.name} — SNI Proxy`,
          (btn) => toggleEntitySni(u.id, u.name, btn),
          !enabled || inFlightSni.has(u.id),
          !enabled ? t('ui_usr_paused_sni_tip') : `${u.name} — SNI Proxy`,
        );
        const devPillText = el('span', { class: 'gx-devbtn__t', text: t('ui_usr_dev_cnt', fmtNum((u.devices || []).length)) });
        const devPill = el('button', {
          type: 'button',
          class: 'gx-usr-devpill',
          title: t('ui_usr_devices_tip'),
          onclick: (ev) => {
            ev.stopPropagation();
            openUserDevicesDrawer(ctx, u.id, { listData: d, userObj: entityMap.get(u.id) || u });
          },
        }, icon('smartphone', 11), devPillText);
        const sniCell = el('div', { class: 'gx-usr-sni-cell', onclick: (ev) => ev.stopPropagation() }, sniSw, devPill);

        const sniActiveDot = el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' });
        const sniTopText = el('span', { text: fmtBytes(0) });
        const sniSubText = el('div', { class: 'gx-usr-snitraf__sub' });
        const sniSpark = U.sniSparkline(userSniSeries(u, activeWin), {
          window: activeWin,
          width: '100%',
          height: '18px',
          cls: 'gx-usr-snispark',
        });
        const sniBox = el('div', { class: 'gx-usr-snitraf is-idle' },
          el('div', { class: 'gx-usr-snitraf__top' }, sniActiveDot, sniTopText),
          sniSubText,
          sniSpark);

        const qValEl = el('span', { class: 'gx-usr-qval', text: '0' });
        const qSubEl = el('span', { class: 'gx-usr-qsub', text: '' });
        const qBox = el('div', { class: 'gx-usr-qbox' }, qValEl, qSubEl);

        rowRefs.set(u.id, {
          liveDot: liveDotEl,
          liveLineEl,
          agoEl,
          domEl,
          ipMetaEl,
          sniSw,
          devBtn: devPill,
          devBtnIsLong: false,
          qValEl,
          qSubEl,
          sniBox,
          sniActiveDot,
          sniTopText,
          sniSubText,
          sniSpark,
        });
        syncOneEntityRef(u.id);

        return {
          dim: !enabled,
          click: (ev) => {
            const tgt = ev && ev.target;
            if (tgt && typeof tgt.closest === 'function'
              && tgt.closest('button, a, input, select, textarea, [role="switch"], [role="checkbox"], .gx-usr-sni-cell, .gx-tbl__btns')) {
              return;
            }
            ctx.go('users', { user: u.id });
          },
          cells: [
            { node: whoNode },
            { node: sniCell },
            { node: sniBox },
            { node: qBox, al: 'right' },
            { chip: filterModeChip(u.filter_mode) },
            {
              al: 'right',
              btns: [
                U.btn(
                  '',
                  'tertiary',
                  () => ctx.go('users', { user: u.id }),
                  { icon: 'chart-column', tip: t('ui_usr_stats_tip') },
                ),
                U.btn(
                  t('ui_usr_btn_connect_qr'),
                  'tertiary',
                  () => openConnectDrawer(ctx, u.id, { listData: d, userObj: entityMap.get(u.id) || u }),
                  { icon: 'qr-code' },
                ),
                U.btn(
                  '',
                  'tertiary',
                  () => openManageDrawer(ctx, u.id, { listData: d, userObj: entityMap.get(u.id) || u, tab: 'manage' }),
                  { icon: 'sliders', tip: t('ui_usr_more_tip') },
                ),
              ],
            },
          ],
        };
      });

      const tblNode = U.table(
        [
          t('ui_usr_th_user_live'),
          t('ui_usr_th_sni'),
          t('ui_usr_th_sni_traffic'),
          { label: t('ui_usr_th_queries_short'), al: 'right' },
          t('ui_usr_th_filter'),
          { label: t('ui_usr_th_actions'), al: 'right' },
        ],
        rows,
        {
          cols: 'minmax(138px, 1.35fr) minmax(122px, 0.72fr) minmax(114px, 0.9fr) 86px minmax(108px, 0.75fr) 208px',
          minW: '846px',
          compact: true,
        },
      );
      tblNode.classList.add('gx-usr-tbl');

      const headRow = tblNode.querySelector('.gx-tbl__h');
      if (headRow && headRow.children && headRow.children.length >= 4) {
        const makeClickableTh = (colIdx, labelText) => {
          const cell = headRow.children[colIdx];
          if (!cell) return;
          const badge = el('span', { class: 'gx-thbtn__win', text: winShortLabel(activeWin) });
          headerWinBadges.push(badge);
          cell.textContent = '';
          cell.append(el('button', {
            type: 'button',
            role: 'button',
            class: 'gx-thbtn',
            title: t('ui_usr_win_cycle_tip'),
            onclick: () => cycleWindow(),
          }, el('span', { text: labelText }), badge));
        };
        makeClickableTh(2, t('ui_usr_th_sni_traffic'));
        makeClickableTh(3, t('ui_usr_th_queries_short'));
      }

      listSlot.append(tblNode);
    };

    const toolbarSlot = el('div');
    if (users.length > 0) {
      const searchInp = U.input({
        id: 'usrSearchInput',
        value: searchQuery,
        ph: t('ui_usr_search_ph'),
        onInput: (val) => {
          searchQuery = val;
          if (usrSearchTimer) clearTimeout(usrSearchTimer);
          usrSearchTimer = setTimeout(() => {
            usrSearchTimer = null;
            paintList();
          }, 80);
        },
      });
      searchInp.style.width = 'auto';
      searchInp.style.flex = '1 1 180px';
      searchInp.style.maxWidth = '260px';
      searchInp.dataset.searchInput = '1';

      const segHolder = el('div');
      const paintSeg = () => {
        segHolder.innerHTML = '';
        segHolder.append(U.seg([
          { label: t('ui_usr_filter_all'), n: users.length, on: statusFilter === 'all', pick: () => { statusFilter = 'all'; paintSeg(); paintList(); } },
          { label: t('ui_usr_state_active'), n: activeCount, on: statusFilter === 'active', pick: () => { statusFilter = 'active'; paintSeg(); paintList(); } },
          { label: t('ui_usr_state_paused'), n: users.length - activeCount, on: statusFilter === 'paused', pick: () => { statusFilter = 'paused'; paintSeg(); paintList(); } },
        ]));
      };
      paintSeg();

      const sortSel = U.select([
        { v: 'queries', l: t('ui_usr_sort_queries') },
        { v: 'sni_bytes', l: t('ui_usr_sort_sni') },
        { v: 'blocked', l: t('ui_usr_sort_blocked') },
        { v: 'last_seen', l: t('ui_usr_sort_seen') },
        { v: 'name', l: t('ui_usr_sort_name') },
      ], sortBy, (val) => {
        sortBy = val;
        paintList();
      }, { aria: t('ui_usr_sort_aria') });
      sortSel.style.width = 'auto';

      toolbarSlot.append(el('div', { class: 'gx-split' },
        el('div', { class: 'gx-toolbar' }, searchInp, segHolder),
        sortSel));
    }

    paintList();

    const usersSec = U.sec(
      t('ui_usr_sec_personal'),
      t('ui_usr_sec_personal_d'),
      users.length > 0 ? [toolbarSlot, listSlot] : [listSlot],
      {
        icon: 'persons',
        chips: [U.chip(`${activeCount} / ${users.length}`, activeCount > 0 ? 'success' : 'default')],
        acts: [
          U.btn(t('ui_usr_btn_add'), 'primary', () => openAddUserDrawer(ctx), { icon: 'plus' }),
        ],
      },
    );

    host.append(topBar, adminCardHost, usersSec);
    scheduleIdlePrefetch(ctx, d);

    // Live SSE event handler (zero-flicker in-place Map<uid, domRefs> updates + document.hidden guard)
    const hiddenTouchedUids = new Set();
    let hiddenAllDirty = false;
    let hiddenChipDirty = false;

    const applyLiveEvent = (ev) => {
      if (!ev) return;
      if (ev.type === 'status' || ev.type === 'hello') {
        const st = live.getState();
        if (document.hidden) hiddenChipDirty = true;
        else syncLiveChip(Boolean(ev.connected !== false && st.connected), st.stats && st.stats.qps);
      }
      if (ev.type === 'queries' && Array.isArray(ev.items) && ev.items.length) {
        const stState = live.getState();
        if (document.hidden) hiddenChipDirty = true;
        else syncLiveChip(true, (ev.stats && ev.stats.qps) || (stState.stats && stState.stats.qps));
        const touched = new Set();
        for (let i = 0; i < ev.items.length; i += 1) {
          const qItem = ev.items[i] || {};
          let uid = String(qItem.user_id || qItem.user || '_admin');
          if (uid === 'admin') uid = '_admin';
          if (uid === 'dot') uid = '_dot';
          const ent = entityMap.get(uid);
          if (!ent) continue;
          if (!ent.stats) ent.stats = {};
          const st = ent.stats;
          if (!st.windows) st.windows = {};
          const oc = String(qItem.outcome || '');
          const ocCode = Number(qItem.outcome_code);
          const pausedOutcome = oc === 'paused' || ocCode === 5 || isUserPaused(ent);
          const isBlk = oc === 'blocked_list' || oc === 'blocked_custom';
          const tsMs = Number(qItem.ts_ms) || (Number(qItem.ts) ? Number(qItem.ts) * 1000 : Date.now());

          WIN_ORDER.forEach((wk) => {
            if (!st.windows[wk]) {
              st.windows[wk] = userWinStats(ent, wk);
            }
            if (pausedOutcome) {
              st.windows[wk].paused = (Number(st.windows[wk].paused) || 0) + 1;
            } else {
              st.windows[wk].queries = (Number(st.windows[wk].queries) || 0) + 1;
              if (isBlk) st.windows[wk].blocked = (Number(st.windows[wk].blocked) || 0) + 1;
            }
          });
          if (pausedOutcome) {
            if (tsMs >= (Number(st.paused_seen_ms) || 0)) st.paused_seen_ms = tsMs;
          } else if (tsMs >= (Number(st.last_seen_ms) || 0)) {
            st.last_seen_ms = tsMs;
            st.last_active_seen_ms = tsMs;
            st.last_seen = Math.floor(tsMs / 1000);
            if (qItem.domain) {
              st.last_domain = String(qItem.domain);
              st.last_active_domain = String(qItem.domain);
            }
            if (qItem.ip || qItem.client_ip) st.last_ip = String(qItem.ip || qItem.client_ip);
            if (qItem.proto) st.last_proto = String(qItem.proto);
          }
          touched.add(uid);
        }
        if (document.hidden) {
          touched.forEach((uid) => hiddenTouchedUids.add(uid));
        } else {
          touched.forEach((uid) => syncOneEntityRef(uid, 'query'));
        }
      }
      if (ev.type === 'pulse') {
        const stState = live.getState();
        if (document.hidden) hiddenChipDirty = true;
        else syncLiveChip(true, (ev.stats && ev.stats.qps) || (stState.stats && stState.stats.qps));
        let sniChanged = false;
        const uLive = ev.users_live;
        if (uLive && typeof uLive === 'object') {
          Object.entries(uLive).forEach(([uid, patch]) => {
            const ent = entityMap.get(uid);
            if (!ent || !patch || typeof patch !== 'object') return;
            if (!ent.stats) ent.stats = {};
            const st = ent.stats;
            const prevWin = userWinStats(ent, activeWin);
            if (patch.last_seen_ms) {
              st.last_seen_ms = Number(patch.last_seen_ms) || st.last_seen_ms;
              st.last_seen = Math.floor(st.last_seen_ms / 1000);
            }
            if (patch.last_active_seen_ms !== undefined) st.last_active_seen_ms = Number(patch.last_active_seen_ms) || 0;
            if (patch.last_active_domain !== undefined) st.last_active_domain = String(patch.last_active_domain || '');
            if (patch.paused_seen_ms !== undefined) st.paused_seen_ms = Number(patch.paused_seen_ms) || 0;
            if (patch.last_domain) st.last_domain = patch.last_domain;
            if (patch.last_ip) st.last_ip = patch.last_ip;
            if (patch.last_proto) st.last_proto = patch.last_proto;
            if (patch.active_conns !== undefined) st.active_conns = Number(patch.active_conns) || 0;
            if (typeof patch.sni_enabled === 'boolean') ent.sni_enabled = patch.sni_enabled;
            if (patch.devices_count !== undefined) ent.devices_count = Number(patch.devices_count) || 0;
            if (patch.windows && typeof patch.windows === 'object') {
              st.windows = { ...(st.windows || {}), ...patch.windows };
            }
            if (patch.sni_series && typeof patch.sni_series === 'object') {
              st.sni_series = { ...(st.sni_series || {}), ...patch.sni_series };
              sniChanged = true;
            }
            const nextWin = userWinStats(ent, activeWin);
            const bumped = (nextWin.sni_bytes_down + nextWin.sni_bytes_up) > (prevWin.sni_bytes_down + prevWin.sni_bytes_up) ? 'sni' : '';
            if (bumped) sniChanged = true;
            if (document.hidden) hiddenTouchedUids.add(uid);
            else syncOneEntityRef(uid, bumped);
          });
        }
        const applyUserSeriesEntry = (uid, winKey, arr) => {
          if (!Array.isArray(arr)) return;
          if (uid === '_admin_all' && d.admin) {
            if (!d.admin.stats) d.admin.stats = {};
            d.admin.stats.sni_series_all = { ...(d.admin.stats.sni_series_all || {}), [winKey]: arr };
            sniChanged = true;
            return;
          }
          const ent = entityMap.get(uid);
          if (ent) {
            if (!ent.stats) ent.stats = {};
            ent.stats.sni_series = { ...(ent.stats.sni_series || {}), [winKey]: arr };
            sniChanged = true;
          }
        };
        const rawUserSeries = ev.sni_live && ev.sni_live.user_series;
        if (rawUserSeries && typeof rawUserSeries === 'object') {
          Object.entries(rawUserSeries).forEach(([k1, v1]) => {
            if (!v1 || typeof v1 !== 'object') return;
            if (Object.prototype.hasOwnProperty.call(WIN_SERIES_LEN, k1)) {
              // Window-keyed shape: { "1h": { "_admin_all": [...], "u1": [...] }, ... }
              Object.entries(v1).forEach(([uid, arr]) => applyUserSeriesEntry(uid, k1, arr));
            } else {
              // User-keyed shape: { "_admin_all": { "1h": [...] }, "u1": { "1h": [...] } }
              Object.entries(v1).forEach(([winKey, arr]) => applyUserSeriesEntry(k1, winKey, arr));
            }
          });
        }
        if (sniChanged) {
          if (document.hidden) hiddenAllDirty = true;
          else rowRefs.forEach((_r, uid) => syncOneEntityRef(uid));
        }
      }
    };

    usersLiveCtrl = {
      get data() { return d; },
      cockpit: false,
      applyUsersData: (nextData) => {
        d = nextData;
        lastUsersData = d;
        indexEntities(d);
        if (document.hidden) {
          hiddenAllDirty = true;
          return;
        }
        syncAllEntityRefs();
      },
    };

    usersVisHandler = () => {
      if (document.hidden || activeUsersHost !== host) return;
      live.tickClocks(host);
      if (hiddenChipDirty) {
        hiddenChipDirty = false;
        const stState = live.getState();
        syncLiveChip(Boolean(stState.connected), stState.stats && stState.stats.qps);
      }
      if (hiddenAllDirty) {
        hiddenAllDirty = false;
        hiddenTouchedUids.clear();
        syncAllEntityRefs();
      } else if (hiddenTouchedUids.size) {
        const uids = Array.from(hiddenTouchedUids);
        hiddenTouchedUids.clear();
        uids.forEach((uid) => syncOneEntityRef(uid));
      }
    };
    document.addEventListener('visibilitychange', usersVisHandler);

    live.acquire('users');
    unsubUsersLive = live.subscribe(applyLiveEvent);
    usersClockTimer = setInterval(() => {
      if (!document.hidden) live.tickClocks(host);
    }, 1000);
    const cachedPulse = live.getLastPulse();
    if (cachedPulse) applyLiveEvent({ type: 'pulse', ...cachedPulse });
  },
};
