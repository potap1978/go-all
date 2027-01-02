// Real-Time DNS Query Explorer, Visited-Sites Analytics, History Storage Quota Manager,
// Self-Tests & Service Diagnostics page for goDNS pro.

import { t, getLang } from '../i18n.js';
import { BASE } from '../api.js';
import { getTgInitData } from '../tg-webapp.js';
import {
  el, icon, U, toast, fmtNum, fmtShort, fmtAgo, humanDate, hueOf,
  openSheet, confirmDialog, typedConfirm,
} from '../ui.js';
import * as live from '../live.js';

const MAX_DOM_ROWS = 250;
const PAGE_LIMIT = 200;
const STD_QTYPES = new Set(['A', 'AAAA', 'HTTPS', 'TXT', 'MX', 'CNAME', 'PTR', 'ANY']);

let activeView = 'feed'; // 'feed' | 'sites' | 'diag'
const filters = {
  window: 'live',
  user: '',
  ip: '',
  q: '',
  outcome: 'all',
  qtype: '',
};

let livePaused = false;
let pendingNew = [];
let rafQueue = [];
let rafId = null;
let renderedIds = new Set();
let nextBeforeId = 0;
let hasMore = false;
let loadingMore = false;
let currentRowsCount = 0;
let customQuotaOpen = false;

let cachedUsers = [];
let cachedDotEnabled = null;
let seenDotQuery = false;
let cachedStorage = null;
let cachedDiag = null;
let cachedTop = null;

let checkOutput = '';
let checkTitle = '';
let svcOutput = '';
let svcTitle = '';

let unsubLive = null;
let logsVisHandler = null;
let clockTimer = null;
let searchTimer = null;
let activeQueryReq = 0;
let activeHost = null;
let liveDom = null; // references to currently mounted live explorer elements
let hiddenQueue = [];
let hiddenDirty = false;
let hiddenResync = false;
let hiddenStorageDirty = false;

function cleanupLive() {
  if (unsubLive) {
    unsubLive();
    unsubLive = null;
  }
  if (logsVisHandler) {
    document.removeEventListener('visibilitychange', logsVisHandler);
    logsVisHandler = null;
  }
  if (clockTimer) {
    clearInterval(clockTimer);
    clockTimer = null;
  }
  if (rafId) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (searchTimer) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
  rafQueue = [];
  hiddenQueue = [];
  hiddenDirty = false;
  hiddenResync = false;
  hiddenStorageDirty = false;
  liveDom = null;
}

function fmtBytes(raw) {
  const n = Number(raw);
  if (!Number.isFinite(n) || n < 0) return '—';
  const en = getLang() === 'en';
  if (n < 1024) return `${Math.round(n)} ${en ? 'B' : 'Б'}`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1).replace(/\.0$/, '')} ${en ? 'KB' : 'КБ'}`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')} ${en ? 'MB' : 'МБ'}`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2).replace(/\.00$/, '')} ${en ? 'GB' : 'ГБ'}`;
}

function fmtClockHms(tsMs) {
  const ts = Number(tsMs);
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '';
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`;
}

function fmtFullDateTime(tsMs) {
  const ts = Number(tsMs);
  if (!Number.isFinite(ts) || ts <= 0) return '—';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '—';
  const loc = getLang() === 'en' ? 'en-US' : 'ru-RU';
  return d.toLocaleString(loc, { dateStyle: 'short', timeStyle: 'medium' });
}

function formatQueryAge(raw) {
  const s = String(raw || '').trim();
  if (!s || s === '—') return '—';
  const parts = [];
  const re = /([0-9]+(?:\.[0-9]+)?)\s*([smhd])/gi;
  let m;
  while ((m = re.exec(s)) !== null) {
    const u = m[2].toLowerCase();
    const unit = u === 's' ? t('ui_unit_sec')
      : (u === 'm' ? t('ui_unit_min')
        : (u === 'h' ? t('ui_unit_hour') : t('ui_unit_day')));
    parts.push(`${m[1]} ${unit}`);
  }
  return parts.length ? parts.join(' ') : s;
}

function formatQuerySource(raw) {
  const s = String(raw || '').trim();
  if (!s || s === '—') return '—';
  const low = s.toLowerCase();
  if (low === 'cache') return t('ui_log_src_cache');
  if (low === 'timeout') return t('ui_log_src_timeout');
  return s;
}

function formatQueryLat(item) {
  if (item && item.lat_ms === 0) return t('ui_ups_ms', '0');
  if (item && item.lat_ms && item.lat_ms !== '—') return t('ui_ups_ms', item.lat_ms);
  return '—';
}

function formatTtl(ttlVal, verbose = false) {
  const n = Number(ttlVal);
  if (!Number.isFinite(n) || n < 0) return '—';
  const rounded = Math.round(n);
  if (rounded < 60) return `${rounded} ${t('ui_unit_sec')}`;
  if (rounded < 3600) {
    const mins = Math.floor(rounded / 60);
    return verbose ? `${mins} ${t('ui_unit_min')} (${rounded} ${t('ui_unit_sec')})` : `${mins} ${t('ui_unit_min')}`;
  }
  const hrs = Math.floor(rounded / 3600);
  return verbose ? `${hrs} ${t('ui_unit_hour')} (${rounded} ${t('ui_unit_sec')})` : `${hrs} ${t('ui_unit_hour')}`;
}

function rcodeChip(rcode) {
  const rc = String(rcode || '—');
  const low = rc.toLowerCase();
  if (low === 'noerror') return U.chip(rc, 'success', { tiny: true, mono: true });
  if (low === 'nxdomain' || low === 'refused') return U.chip(rc, 'warning', { tiny: true, mono: true });
  if (low.includes('fail') || low.includes('err')) return U.chip(rc, 'danger', { tiny: true, mono: true });
  return U.chip(rc, 'default', { tiny: true, mono: true });
}

function normalizeRow(raw, fallbackIdx = 0) {
  const r = raw || {};
  let tsMs = Number(r.ts_ms);
  if (!Number.isFinite(tsMs) || tsMs <= 0) {
    const tsSec = Number(r.ts);
    tsMs = (Number.isFinite(tsSec) && tsSec > 0) ? Math.round(tsSec * 1000) : 0;
  }
  const domain = String(r.domain || r.qname || r.name || '—').replace(/\.$/, '') || '—';
  const qtype = String(r.qtype || r.type || 'A').toUpperCase();
  const rcode = String(r.rcode || 'NOERROR').toUpperCase();
  const ip = String(r.ip || r.client || '—');
  const proto = String(r.proto || (r.user_id === '_dot' ? 'DoT' : 'DoH'));
  let userId = String(r.user_id || '');
  let userName = String(r.user_name || '');
  if (!userId && r.user) {
    userId = r.user === 'admin' ? '_admin' : (r.user === 'dot' ? '_dot' : String(r.user));
  }
  if (!userId) userId = '_admin';
  if (!userName) {
    if (userId === '_admin') userName = 'Admin';
    else if (userId === '_dot') userName = 'DoT';
    else userName = String(r.user || userId);
  }
  let outcome = String(r.outcome ?? '');
  if (outcome === '7' || outcome === 'sni') outcome = 'sni_proxy';
  if (!outcome) {
    const act = String(r.action || '').toLowerCase();
    const frule = String(r.frule || '').toLowerCase();
    const srv = String(r.source || r.upstream || r.server || '').toLowerCase();
    if (act === 'block' || act === 'blocked') outcome = 'blocked_list';
    else if (frule === 'sni') outcome = 'sni_proxy';
    else if (srv === 'cache') outcome = 'cache';
    else if (rcode === 'SERVFAIL' || rcode === 'FORMERR') outcome = 'error';
    else outcome = 'upstream';
  }
  const source = String(r.source || r.upstream || r.server || '');
  const ttlNum = (r.ttl !== undefined && r.ttl !== null && r.ttl !== '') ? Number(r.ttl) : -1;

  let latMs = '—';
  if (r.lat_ms !== undefined && r.lat_ms !== null && r.lat_ms !== '' && r.lat_ms !== '—') {
    const n = Number(r.lat_ms);
    if (Number.isFinite(n)) {
      latMs = n < 10 ? n.toFixed(1).replace(/\.0$/, '') : String(Math.round(n * 10) / 10);
    } else {
      latMs = String(r.lat_ms);
    }
  } else if (r.latency_ms !== undefined && r.latency_ms !== null && r.latency_ms !== '') {
    const n = Number(r.latency_ms);
    if (Number.isFinite(n)) {
      latMs = n < 10 ? n.toFixed(1).replace(/\.0$/, '') : String(Math.round(n * 10) / 10);
    }
  } else if (r.lat_us !== undefined && r.lat_us !== null && Number(r.lat_us) > 0) {
    const n = Number(r.lat_us) / 1000;
    latMs = n < 10 ? n.toFixed(1).replace(/\.0$/, '') : String(Math.round(n));
  }

  const rawId = r.id !== undefined && r.id !== null ? Number(r.id) : NaN;
  const id = Number.isFinite(rawId) ? rawId : -(fallbackIdx + 1);

  return {
    id,
    ts_ms: tsMs,
    age: String(r.age || ''),
    user_id: userId,
    user_name: userName,
    user_slug: String(r.user_slug || ''),
    ip,
    proto,
    domain,
    qtype,
    rcode,
    outcome,
    source,
    ttl: Number.isFinite(ttlNum) ? ttlNum : -1,
    lat_ms: latMs,
  };
}

function outcomeMeta(item) {
  const out = String(item.outcome || 'upstream');
  const src = String(item.source || '').trim();
  const lowSrc = src.toLowerCase();
  if (out === 'blocked_custom') return { cls: 'blocked', label: t('ui_log_out_badge_blocked_custom'), tone: 'danger' };
  if (out === 'blocked_list') return { cls: 'blocked', label: t('ui_log_out_badge_blocked_list'), tone: 'danger' };
  if (out === 'allowed_rule') {
    const extra = src && lowSrc !== 'allow' && lowSrc !== 'allow_imp' ? formatQuerySource(src) : '';
    return {
      cls: 'allowed',
      label: extra ? `${t('ui_log_out_badge_allowed')} · ${extra}` : t('ui_log_out_badge_allowed'),
      tone: 'success',
    };
  }
  if (out === 'sni_proxy') {
    return { cls: 'sni', label: t('ui_log_out_badge_sni'), tone: 'accent' };
  }
  if (out === 'cache') return { cls: 'cache', label: t('ui_log_out_badge_cache'), tone: 'success' };
  if (out === 'paused') return { cls: 'paused', label: t('ui_log_out_badge_paused'), tone: 'warning' };
  if (out === 'error') return { cls: 'error', label: t('ui_log_out_badge_error'), tone: 'danger' };
  const label = src && lowSrc !== 'upstream' && lowSrc !== 'cache'
    ? `${t('ui_log_out_badge_upstream')} · ${src}`
    : t('ui_log_out_badge_upstream');
  return { cls: 'upstream', label, tone: 'accent' };
}

function displayUserLabel(item) {
  if (item.user_id === '_admin') return 'Admin';
  if (item.user_id === '_dot') return 'DoT';
  return item.user_name || item.user_id || 'Admin';
}

function matchesActiveFilters(row) {
  if (filters.user) {
    if (row.user_id !== filters.user && row.user_slug !== filters.user) return false;
  }
  if (filters.ip && row.ip !== filters.ip) return false;
  if (filters.outcome && filters.outcome !== 'all') {
    if (filters.outcome === 'blocked') {
      if (row.outcome !== 'blocked_list' && row.outcome !== 'blocked_custom') return false;
    } else if (filters.outcome === 'allowed') {
      if (row.outcome !== 'allowed_rule') return false;
    } else if (filters.outcome === 'sni' || filters.outcome === 'sni_proxy') {
      if (row.outcome !== 'sni_proxy') return false;
    } else if (row.outcome !== filters.outcome) {
      return false;
    }
  }
  if (filters.qtype) {
    if (filters.qtype === 'other') {
      if (STD_QTYPES.has(row.qtype)) return false;
    } else if (row.qtype !== filters.qtype) {
      return false;
    }
  }
  const q = filters.q.trim().toLowerCase();
  if (q) {
    const dom = String(row.domain || '').toLowerCase().replace(/\.$/, '');
    if (q.startsWith('*.')) {
      const base = q.slice(2).replace(/\.$/, '');
      if (base && dom !== base && !dom.endsWith(`.${base}`)) return false;
    } else if (q.startsWith('=')) {
      const exact = q.slice(1).replace(/\.$/, '');
      if (exact && dom !== exact) return false;
    } else {
      const hay = `${dom} ${row.ip} ${row.user_name} ${row.source} ${row.rcode} ${row.qtype}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
  }
  return true;
}

function hasActiveFilters() {
  return Boolean(
    filters.user
    || filters.ip
    || filters.q.trim()
    || (filters.outcome && filters.outcome !== 'all')
    || filters.qtype,
  );
}

function buildQueriesUrl(beforeId = 0) {
  const qs = new URLSearchParams();
  qs.set('window', filters.window || 'live');
  qs.set('limit', String(PAGE_LIMIT));
  if (filters.user) qs.set('user', filters.user);
  if (filters.ip) qs.set('ip', filters.ip);
  if (filters.q.trim()) qs.set('q', filters.q.trim());
  if (filters.outcome && filters.outcome !== 'all') qs.set('outcome', filters.outcome);
  if (filters.qtype && filters.qtype !== 'other') qs.set('qtype', filters.qtype);
  if (beforeId > 0) qs.set('before_id', String(beforeId));
  return `/logs/queries?${qs.toString()}`;
}

function buildExportUrl(fmt) {
  const qs = new URLSearchParams();
  qs.set('format', fmt === 'json' ? 'json' : 'csv');
  qs.set('window', filters.window || 'live');
  qs.set('limit', '10000');
  if (filters.user) qs.set('user', filters.user);
  if (filters.ip) qs.set('ip', filters.ip);
  if (filters.q.trim()) qs.set('q', filters.q.trim());
  if (filters.outcome && filters.outcome !== 'all') qs.set('outcome', filters.outcome);
  if (filters.qtype && filters.qtype !== 'other') qs.set('qtype', filters.qtype);
  return `/logs/export?${qs.toString()}`;
}

async function downloadFilteredLogs(fmt) {
  const ext = fmt === 'json' ? 'json' : 'csv';
  const url = BASE + buildExportUrl(ext);
  let tok = '';
  try { tok = sessionStorage.getItem('godns-web-token') || ''; } catch (e) { /* ignore */ }
  const initData = getTgInitData();
  const headers = {
    'X-GoDNS-Lang': getLang(),
    ...(tok ? { 'X-GoDNS-Token': tok } : {}),
    ...(initData ? { 'X-Telegram-Init-Data': initData } : {}),
  };
  let resp;
  try {
    resp = await fetch(url, { method: 'GET', headers, credentials: 'same-origin' });
  } catch (e) {
    toast(t('ui_err_offline'), '', 'danger');
    return;
  }
  if (!resp.ok) {
    let msg = t('ui_err_http', resp.status);
    try {
      const j = await resp.json();
      if (j && (j.detail || j.error)) msg = String(j.detail || j.error);
    } catch (e) { /* non-json error */ }
    toast(msg, '', 'danger');
    return;
  }
  const cd = resp.headers && typeof resp.headers.get === 'function' ? (resp.headers.get('Content-Disposition') || '') : '';
  const m = /filename="?([^";\r\n]+)"?/i.exec(cd);
  const filename = (m && m[1]) ? m[1] : `godns-queries.${ext}`;
  const blob = await resp.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 2000);
  toast(t('ui_log_export_done', ext.toUpperCase()));
}

function buildTopUrl() {
  const qs = new URLSearchParams();
  const win = filters.window === 'live' ? '24h' : (filters.window || '24h');
  qs.set('window', win);
  qs.set('limit', '50');
  if (filters.user) qs.set('user', filters.user);
  return `/logs/top?${qs.toString()}`;
}

function hasSelectionInside(node) {
  if (!node || typeof window === 'undefined' || !window.getSelection) return false;
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed) return false;
  const anc = sel.anchorNode;
  return Boolean(anc && node.contains(anc));
}

function isScrolledAway(wrap) {
  return Boolean(wrap && wrap.scrollTop > 60);
}

async function applyDomainRule(domainRaw, mode, ctx, btn) {
  const clean = String(domainRaw || '').trim().toLowerCase().replace(/\.$/, '');
  if (!clean || clean === '—') return;
  if (!/^[a-z0-9._-]+$/i.test(clean) || !clean.includes('.')) {
    toast(t('web_filters_bad_domain'), '', 'warning');
    return;
  }
  const targetRule = mode === 'allow' ? `@@||${clean}^` : `||${clean}^`;
  const oppositeRule = mode === 'allow' ? `||${clean}^` : `@@||${clean}^`;
  if (btn) btn.disabled = true;
  try {
    const res = await ctx.api.get('/filters', { busy: t('ui_svc_applying') });
    const rawRules = String((res && res.data && res.data.custom_rules) || '');
    const lines = rawRules.split(/\r?\n/);
    const normLines = lines.map((l) => l.trim());
    if (normLines.includes(targetRule)) {
      toast(t('ui_log_rule_exists', clean), '', 'accent');
      return;
    }
    const kept = lines.filter((l) => l.trim() !== oppositeRule);
    while (kept.length && kept[kept.length - 1].trim() === '') kept.pop();
    kept.push(targetRule);
    await ctx.api.post('/filters/custom', { rules: `${kept.join('\n')}\n` }, { busy: t('ui_svc_applying') });
    toast(mode === 'allow' ? t('ui_log_rule_added_allow', clean) : t('ui_log_rule_added_block', clean));
    if (ctx.refreshShell) ctx.refreshShell();
  } catch (err) {
    toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function userDotColor(name) {
  const hh = hueOf(name || 'Admin');
  return `oklch(0.62 0.14 ${hh})`;
}

function buildQueryRow(item, ctx, opts = {}) {
  const isBlk = item.outcome === 'blocked_list' || item.outcome === 'blocked_custom';
  const isErr = item.outcome === 'error';
  const tr = document.createElement('tr');
  tr.className = `gx-qrow${opts.flash ? ' gx-qrow--flash' : ''}${isBlk ? ' gx-qrow--blk' : ''}${isErr ? ' gx-qrow--err' : ''}`;
  tr.dataset.qid = String(item.id);
  tr.tabIndex = 0;

  // 1. When
  const tdWhen = document.createElement('td');
  const whenWrap = document.createElement('div');
  whenWrap.className = 'gx-qcell-when';
  const agoSpan = document.createElement('span');
  agoSpan.className = 'gx-q-ago';
  if (item.ts_ms > 0) {
    agoSpan.dataset.agoTs = String(item.ts_ms);
    agoSpan.textContent = live.formatAgeMs(item.ts_ms);
  } else {
    agoSpan.textContent = formatQueryAge(item.age);
  }
  whenWrap.appendChild(agoSpan);
  const clk = fmtClockHms(item.ts_ms);
  if (clk) {
    const clkSpan = document.createElement('span');
    clkSpan.className = 'gx-q-clock';
    clkSpan.textContent = clk;
    whenWrap.appendChild(clkSpan);
  }
  tdWhen.appendChild(whenWrap);

  // 2. Who (User + IP + Proto)
  const tdWho = document.createElement('td');
  const whoWrap = document.createElement('div');
  whoWrap.className = 'gx-qcell-who';
  const uBtn = document.createElement('button');
  uBtn.type = 'button';
  uBtn.className = 'gx-q-user';
  const uLabel = displayUserLabel(item);
  uBtn.title = uLabel;
  const dot = document.createElement('span');
  dot.className = 'gx-q-user__dot';
  dot.style.background = userDotColor(uLabel);
  const nameSpan = document.createElement('span');
  nameSpan.className = 'gx-q-user__name';
  nameSpan.textContent = uLabel;
  uBtn.append(dot, nameSpan);
  uBtn.addEventListener('click', (ev) => {
    ev.stopPropagation();
    filters.user = filters.user === item.user_id ? '' : item.user_id;
    syncFilterControlsAndReload(ctx);
  });
  const subRow = document.createElement('div');
  subRow.className = 'gx-q-sub';
  const ipSpan = document.createElement('span');
  ipSpan.className = 'gx-q-ip';
  ipSpan.textContent = item.ip;
  ipSpan.title = item.ip;
  subRow.appendChild(ipSpan);
  if (item.proto) {
    const prSpan = document.createElement('span');
    prSpan.className = 'gx-q-proto';
    prSpan.textContent = item.proto;
    subRow.appendChild(prSpan);
  }
  whoWrap.append(uBtn, subRow);
  tdWho.appendChild(whoWrap);

  // 3. Where (Domain + QType)
  const tdWhere = document.createElement('td');
  const whereWrap = document.createElement('div');
  whereWrap.className = 'gx-qcell-where';
  const domSpan = document.createElement('span');
  domSpan.className = 'gx-q-dom';
  domSpan.textContent = item.domain;
  domSpan.title = item.domain;
  const qtSpan = document.createElement('span');
  qtSpan.className = 'gx-q-type';
  qtSpan.textContent = item.qtype;
  whereWrap.append(domSpan, qtSpan);
  tdWhere.appendChild(whereWrap);

  // 4. Outcome & RCode
  const tdRes = document.createElement('td');
  const resWrap = document.createElement('div');
  resWrap.className = 'gx-qcell-res';
  const om = outcomeMeta(item);
  const outSpan = document.createElement('span');
  outSpan.className = `gx-q-out gx-q-out--${om.cls}`;
  outSpan.textContent = om.label;
  const outTip = (item.source && !om.label.includes(item.source))
    ? `${om.label} (${item.source})`
    : om.label;
  outSpan.title = outTip;
  resWrap.title = outTip;
  const rcSpan = document.createElement('span');
  const rcLow = item.rcode.toLowerCase();
  const rcCls = rcLow === 'noerror' ? 'ok' : ((rcLow === 'nxdomain' || rcLow === 'refused') ? 'warn' : (rcLow.includes('fail') || rcLow.includes('err') ? 'bad' : ''));
  rcSpan.className = `gx-q-rc${rcCls ? ` gx-q-rc--${rcCls}` : ''}`;
  rcSpan.textContent = item.rcode;
  resWrap.append(outSpan, rcSpan);
  tdRes.appendChild(resWrap);

  // 5. TTL
  const tdTtl = document.createElement('td');
  tdTtl.className = 'gx-qcell-ttl';
  tdTtl.textContent = formatTtl(item.ttl);

  // 6. Latency
  const tdLat = document.createElement('td');
  const latNum = Number(item.lat_ms);
  const latSlow = Number.isFinite(latNum) && latNum >= 400 ? ' gx-qcell-lat--bad' : (Number.isFinite(latNum) && latNum >= 120 ? ' gx-qcell-lat--slow' : '');
  tdLat.className = `gx-qcell-lat${latSlow}`;
  tdLat.textContent = formatQueryLat(item);

  tr.append(tdWhen, tdWho, tdWhere, tdRes, tdTtl, tdLat);

  const openDetail = () => openQueryDrawer(item, ctx);
  tr.addEventListener('click', openDetail);
  tr.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' || ev.key === ' ') {
      ev.preventDefault();
      openDetail();
    }
  });
  return tr;
}

function openQueryDrawer(item, ctx) {
  const om = outcomeMeta(item);
  const uLabel = displayUserLabel(item);
  const sheet = openSheet({
    title: t('ui_log_det_title'),
    sub: item.domain,
    icon: 'eye',
    tone: om.tone,
  });

  const timeStr = item.ts_ms > 0
    ? `${fmtFullDateTime(item.ts_ms)} · ${live.formatAgeMs(item.ts_ms)}`
    : formatQueryAge(item.age);

  sheet.body.append(
    U.kv([
      { k: t('ui_log_det_time'), v: timeStr, mono: true },
      { k: t('ui_log_det_client'), v: uLabel },
      {
        k: t('ui_log_det_ip_proto'),
        v: item.ip,
        mono: true,
        chips: item.proto ? [U.chip(item.proto, 'default', { tiny: true, mono: true, nodot: true })] : [],
      },
      {
        k: t('ui_log_det_domain'),
        v: item.domain,
        mono: true,
        btns: [U.copyBtn(item.domain, '', { iconOnly: true })],
      },
      {
        k: t('ui_log_det_qtype'),
        chip: U.chip(item.qtype, 'default', { tiny: true, mono: true, nodot: true }),
      },
      {
        k: t('ui_log_det_outcome'),
        chip: U.chip(om.label, om.tone, { tiny: true }),
      },
      { k: t('ui_log_det_source'), v: formatQuerySource(item.source), mono: true },
      { k: t('ui_log_det_rcode'), chip: rcodeChip(item.rcode) },
      { k: t('ui_log_det_ttl'), v: formatTtl(item.ttl, true), mono: true },
      { k: t('ui_log_det_lat'), v: formatQueryLat(item), mono: true },
    ]),
    U.btns([
      U.btn(t('ui_log_det_act_client'), 'tertiary', () => {
        sheet.close();
        filters.user = item.user_id;
        syncFilterControlsAndReload(ctx);
      }, { icon: 'person' }),
      item.ip && item.ip !== '—' ? U.btn(t('ui_log_det_act_ip'), 'tertiary', () => {
        sheet.close();
        filters.ip = item.ip;
        syncFilterControlsAndReload(ctx);
      }, { icon: 'globe' }) : null,
      U.btn(t('ui_log_det_act_domain'), 'tertiary', () => {
        sheet.close();
        filters.q = item.domain;
        syncFilterControlsAndReload(ctx);
      }, { icon: 'magnifier' }),
    ]),
    U.btns([
      U.btn(t('ui_log_det_act_allow'), 'ssoft', (_ev, btn) => applyDomainRule(item.domain, 'allow', ctx, btn), { icon: 'circle-check', md: true }),
      U.btn(t('ui_log_det_act_block'), 'dsoft', (_ev, btn) => applyDomainRule(item.domain, 'block', ctx, btn), { icon: 'ban', md: true }),
    ], { sep: true }),
  );
}

function updateLiveBarStats(st, connected, liveEnabled) {
  if (!liveDom) return;
  const s = st || {};
  const badge = liveDom.stateBadge;
  const badgeText = liveDom.stateText;
  if (badge && badgeText) {
    let nextCls = 'gx-livestate gx-livestate--off';
    let nextTxt = t('ui_log_live_reconn');
    if (liveEnabled === false) {
      nextTxt = t('ui_log_live_off');
    } else if (livePaused) {
      nextCls = 'gx-livestate gx-livestate--paused';
      nextTxt = t('ui_log_live_paused');
    } else if (connected) {
      nextCls = 'gx-livestate gx-livestate--on';
      nextTxt = t('ui_log_live_on');
    }
    if (badge.className !== nextCls) badge.className = nextCls;
    if (badgeText.textContent !== nextTxt) badgeText.textContent = nextTxt;
  }
  if (liveDom.qpsEl) {
    const qps = Number(s.qps) || 0;
    const nextQps = t('ui_log_stat_qps', qps < 10 ? qps.toFixed(1).replace(/\.0$/, '') : Math.round(qps));
    if (liveDom.qpsEl.textContent !== nextQps) liveDom.qpsEl.textContent = nextQps;
  }
  if (liveDom.m1El) {
    const nextM1 = t('ui_log_stat_1m', fmtNum(s.total_1m || 0));
    if (liveDom.m1El.textContent !== nextM1) liveDom.m1El.textContent = nextM1;
  }
  if (liveDom.blkEl) {
    const nextBlk = t('ui_log_stat_blk', fmtNum(s.blocked_1m || 0));
    if (liveDom.blkEl.textContent !== nextBlk) liveDom.blkEl.textContent = nextBlk;
  }
  if (liveDom.cacheEl) {
    const nextCache = t('ui_log_stat_cache', fmtNum(s.cached_1m || 0));
    if (liveDom.cacheEl.textContent !== nextCache) liveDom.cacheEl.textContent = nextCache;
  }
}

function updatePendingPill() {
  if (!liveDom || !liveDom.pendBtn) return;
  if (pendingNew.length > 0) {
    liveDom.pendBtn.hidden = false;
    liveDom.pendBtn.textContent = t('ui_log_live_pending', fmtNum(pendingNew.length));
  } else {
    liveDom.pendBtn.hidden = true;
  }
}

function updateCountAndFooter() {
  if (!liveDom) return;
  if (liveDom.countEl) {
    liveDom.countEl.textContent = t('ui_log_shown_count', fmtNum(currentRowsCount));
  }
  if (liveDom.emptyBox && liveDom.tableWrap) {
    const isEmpty = currentRowsCount === 0;
    liveDom.emptyBox.hidden = !isEmpty;
    liveDom.tableWrap.hidden = isEmpty;
    if (isEmpty) {
      const filtered = hasActiveFilters();
      if (liveDom.emptyBox.dataset.filtered !== String(filtered)) {
        liveDom.emptyBox.dataset.filtered = String(filtered);
        liveDom.emptyBox.innerHTML = '';
        liveDom.emptyBox.append(U.empty(
          'magnifier',
          filtered ? t('ui_usr_no_match') : t('ui_log_feed_empty_new'),
          filtered ? t('ui_usr_no_match_d') : t('ui_log_feed_empty_new_d'),
        ));
      }
    }
  }
  if (liveDom.moreBtn) {
    liveDom.moreBtn.hidden = !hasMore;
    const isSpinning = Boolean(liveDom.moreBtn.classList && liveDom.moreBtn.classList.contains('is-loading'));
    liveDom.moreBtn.disabled = loadingMore || isSpinning;
    const lblText = loadingMore ? t('ui_log_loading_more') : t('ui_log_load_more');
    if (liveDom.moreBtnLbl) {
      liveDom.moreBtnLbl.textContent = lblText;
    } else {
      const txtNode = Array.from(liveDom.moreBtn.childNodes || []).find((n) => n && n.nodeType === 3);
      if (txtNode) txtNode.nodeValue = lblText;
      else liveDom.moreBtn.append(document.createTextNode(lblText));
    }
  }
  if (liveDom.noMoreEl) {
    liveDom.noMoreEl.hidden = hasMore || currentRowsCount === 0;
  }
}

function prependNormalizedRows(rows, ctx, flash = true) {
  if (!liveDom || !liveDom.tbody || !rows.length) return;
  const tbody = liveDom.tbody;
  const frag = document.createDocumentFragment();
  let added = 0;
  // Insert newest at top: iterate oldest-to-newest pushing into frag in reverse (newest first)
  const slice = rows.length > 100 ? rows.slice(-100) : rows;
  for (let i = slice.length - 1; i >= 0; i -= 1) {
    const row = slice[i];
    if (row.id > 0 && renderedIds.has(row.id)) continue;
    if (row.id > 0) renderedIds.add(row.id);
    frag.appendChild(buildQueryRow(row, ctx, { flash }));
    added += 1;
  }
  if (!added) return;
  tbody.prepend(frag);
  while (tbody.childElementCount > MAX_DOM_ROWS) {
    const last = tbody.lastElementChild;
    if (!last) break;
    const qid = Number(last.dataset.qid);
    if (Number.isFinite(qid) && qid > 0) renderedIds.delete(qid);
    last.remove();
  }
  currentRowsCount = tbody.childElementCount;
  updateCountAndFooter();
}

function scheduleRafFlush(ctx) {
  if (rafId) return;
  rafId = requestAnimationFrame(() => {
    rafId = null;
    if (!rafQueue.length || !liveDom) return;
    const batch = rafQueue;
    rafQueue = [];
    prependNormalizedRows(batch, ctx, true);
  });
}

function flushPending(ctx) {
  if (!pendingNew.length) return;
  const items = pendingNew;
  pendingNew = [];
  updatePendingPill();
  prependNormalizedRows(items, ctx, true);
  if (liveDom && liveDom.tableWrap) {
    liveDom.tableWrap.scrollTop = 0;
  }
}

function replaceTableRows(rawItems, ctx) {
  if (!liveDom || !liveDom.tbody) return;
  const tbody = liveDom.tbody;
  renderedIds = new Set();
  pendingNew = [];
  rafQueue = [];
  updatePendingPill();

  const normalized = [];
  for (let i = 0; i < rawItems.length; i += 1) {
    const row = normalizeRow(rawItems[i], i);
    if (filters.qtype === 'other' && STD_QTYPES.has(row.qtype)) continue;
    normalized.push(row);
  }

  const frag = document.createDocumentFragment();
  const capped = normalized.slice(0, MAX_DOM_ROWS);
  for (let i = 0; i < capped.length; i += 1) {
    const row = capped[i];
    if (row.id > 0) renderedIds.add(row.id);
    frag.appendChild(buildQueryRow(row, ctx, { flash: false }));
  }
  tbody.textContent = '';
  tbody.appendChild(frag);
  currentRowsCount = tbody.childElementCount;
  updateCountAndFooter();
}

function appendTableRows(rawItems, ctx) {
  if (!liveDom || !liveDom.tbody) return;
  const tbody = liveDom.tbody;
  const frag = document.createDocumentFragment();
  for (let i = 0; i < rawItems.length; i += 1) {
    const row = normalizeRow(rawItems[i], currentRowsCount + i);
    if (filters.qtype === 'other' && STD_QTYPES.has(row.qtype)) continue;
    if (row.id > 0 && renderedIds.has(row.id)) continue;
    if (row.id > 0) renderedIds.add(row.id);
    frag.appendChild(buildQueryRow(row, ctx, { flash: false }));
  }
  tbody.appendChild(frag);
  currentRowsCount = tbody.childElementCount;
  updateCountAndFooter();
}

async function reloadQueriesOnly(ctx) {
  const reqId = ++activeQueryReq;
  try {
    const res = await ctx.api.getQuiet(buildQueriesUrl(0));
    if (reqId !== activeQueryReq || activeView !== 'feed' || !liveDom) return;
    const d = (res && res.data) || {};
    const items = Array.isArray(d.items) ? d.items : (Array.isArray(d.queries) ? d.queries : []);
    nextBeforeId = Number(d.next_before_id) || 0;
    hasMore = Boolean(d.has_more && nextBeforeId > 0);
    if (d.seq) live.noteSeq(d.seq);
    replaceTableRows(items, ctx);
  } catch (err) {
    if (reqId === activeQueryReq) toast((err && err.message) || t('ui_err_offline'), '', 'danger');
  }
}

async function loadMoreQueries(ctx) {
  if (loadingMore || !hasMore || !nextBeforeId) return;
  loadingMore = true;
  updateCountAndFooter();
  try {
    const res = await ctx.api.get(buildQueriesUrl(nextBeforeId));
    const d = (res && res.data) || {};
    const items = Array.isArray(d.items) ? d.items : [];
    nextBeforeId = Number(d.next_before_id) || 0;
    hasMore = Boolean(d.has_more && nextBeforeId > 0);
    appendTableRows(items, ctx);
  } catch (err) {
    toast((err && err.message) || t('ui_err_offline'), '', 'danger');
  } finally {
    loadingMore = false;
    updateCountAndFooter();
  }
}

function syncFilterControlsAndReload(ctx) {
  if (!liveDom) {
    ctx.refresh();
    return;
  }
  if (liveDom.searchInput && liveDom.searchInput.value !== filters.q) {
    liveDom.searchInput.value = filters.q;
  }
  if (liveDom.clearSearchBtn) {
    liveDom.clearSearchBtn.hidden = !filters.q;
  }
  if (liveDom.userSelect && liveDom.userSelect.value !== filters.user) {
    // Ensure option exists if filtering by an unlisted user_id
    if (filters.user && !Array.from(liveDom.userSelect.options).some((o) => o.value === filters.user)) {
      liveDom.userSelect.append(el('option', { value: filters.user, text: filters.user }));
    }
    liveDom.userSelect.value = filters.user;
  }
  if (liveDom.qtypeSelect && liveDom.qtypeSelect.value !== filters.qtype) {
    liveDom.qtypeSelect.value = filters.qtype;
  }
  if (liveDom.winBtns) {
    liveDom.winBtns.forEach(({ id, btn }) => {
      btn.setAttribute('aria-pressed', String(filters.window === id));
    });
  }
  if (liveDom.outBtns) {
    liveDom.outBtns.forEach(({ id, btn }) => {
      btn.setAttribute('aria-pressed', String(filters.outcome === id));
    });
  }
  if (liveDom.ipChipSlot) {
    liveDom.ipChipSlot.innerHTML = '';
    if (filters.ip) {
      liveDom.ipChipSlot.append(el('button', {
        type: 'button',
        class: 'gx-qpill gx-qpill--rm',
        onclick: () => {
          filters.ip = '';
          syncFilterControlsAndReload(ctx);
        },
      }, el('span', { text: t('ui_log_ip_chip', filters.ip) }), icon('xmark', 12)));
    }
  }
  if (liveDom.resetBtn) {
    liveDom.resetBtn.hidden = !hasActiveFilters();
  }
  reloadQueriesOnly(ctx);
}

function buildStorageCard(storageData, ctx) {
  const slot = el('div');
  let storRefs = null;
  let builtMaxMb = null;
  let builtCustomOpen = null;

  const paint = (st) => {
    const d = st || {};
    const maxMb = Number(d.max_mb ?? 5120);
    const totalBytes = Number(d.total_bytes || 0);
    const effMax = Number(d.effective_max_bytes || 0);
    const pct = (maxMb > 0 && effMax > 0) ? Math.min(100, Math.round((totalBytes / effMax) * 1000) / 10) : 0;
    const fillTone = pct >= 90 ? ' gx-qbar__fill--danger' : (pct >= 75 ? ' gx-qbar__fill--warn' : '');
    const usedLabel = maxMb === 0
      ? t('ui_log_stor_ram_only')
      : t('ui_log_stor_used', fmtBytes(totalBytes), fmtBytes(effMax || (maxMb * 1024 * 1024)));
    const pctText = maxMb > 0 ? `${pct}%` : 'RAM';
    const barWidth = `${maxMb > 0 ? Math.max(pct, totalBytes > 0 ? 1 : 0) : 0}%`;
    const rowsShown = maxMb === 0 ? (d.ram_rows || 0) : (d.rows_count || 0);
    const rowsText = fmtNum(rowsShown);
    const domsText = fmtNum(d.unique_domains || 0);
    const oldestStr = d.oldest_ts_ms ? humanDate(new Date(Number(d.oldest_ts_ms)).toISOString()) : '—';
    const estStr = d.est_capacity_rows > 0 ? `~${fmtShort(d.est_capacity_rows)}` : '—';
    const diskText = fmtBytes(d.disk_free_bytes);

    if (storRefs && builtMaxMb === maxMb && builtCustomOpen === customQuotaOpen && slot.childElementCount > 0) {
      if (storRefs.usedEl.textContent !== usedLabel) storRefs.usedEl.textContent = usedLabel;
      if (storRefs.pctEl.textContent !== pctText) storRefs.pctEl.textContent = pctText;
      const nextFillCls = `gx-qbar__fill${fillTone}`;
      if (storRefs.fillEl.className !== nextFillCls) storRefs.fillEl.className = nextFillCls;
      if (storRefs.fillEl.style.width !== barWidth) storRefs.fillEl.style.width = barWidth;
      if (storRefs.rowsEl.textContent !== rowsText) storRefs.rowsEl.textContent = rowsText;
      if (storRefs.domsEl.textContent !== domsText) storRefs.domsEl.textContent = domsText;
      if (storRefs.oldestEl.textContent !== oldestStr) {
        storRefs.oldestEl.textContent = oldestStr;
        storRefs.oldestEl.title = oldestStr;
      }
      if (storRefs.estEl.textContent !== estStr) storRefs.estEl.textContent = estStr;
      if (storRefs.diskEl.textContent !== diskText) storRefs.diskEl.textContent = diskText;
      return;
    }

    slot.innerHTML = '';
    builtMaxMb = maxMb;
    builtCustomOpen = customQuotaOpen;

    const fillEl = el('div', { class: `gx-qbar__fill${fillTone}` });
    fillEl.style.width = barWidth;
    const barEl = el('div', { class: 'gx-qbar' }, fillEl);

    const applyQuota = async (mbVal) => {
      const n = Number(mbVal);
      if (!Number.isFinite(n) || (n !== 0 && (n < 64 || n > 102400))) {
        toast(t('ui_log_stor_bad_mb'), '', 'warning');
        return;
      }
      try {
        const res = await ctx.api.post('/logs/storage', { max_mb: Math.round(n) }, { busy: t('ui_svc_applying') });
        cachedStorage = (res && res.data) || cachedStorage;
        customQuotaOpen = false;
        paint(cachedStorage);
        toast(t('ui_log_stor_saved'));
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      }
    };

    const presets = [
      { mb: 0, label: t('ui_log_stor_preset_ram') },
      { mb: 256, label: getLang() === 'en' ? '256 MB' : '256 МБ' },
      { mb: 1024, label: getLang() === 'en' ? '1 GB' : '1 ГБ' },
      { mb: 5120, label: getLang() === 'en' ? '5 GB' : '5 ГБ' },
      { mb: 10240, label: getLang() === 'en' ? '10 GB' : '10 ГБ' },
    ];
    const isPreset = presets.some((p) => p.mb === maxMb);

    const quotaRow = el('div', { class: 'gx-stor__quotas' },
      el('span', { class: 'gx-small', text: `${t('ui_log_stor_quota_lbl')}:` }),
      ...presets.map((p) => el('button', {
        type: 'button',
        class: 'gx-qpill',
        'aria-pressed': String(!customQuotaOpen && maxMb === p.mb),
        text: p.label,
        onclick: () => applyQuota(p.mb),
      })),
      el('button', {
        type: 'button',
        class: 'gx-qpill',
        'aria-pressed': String(customQuotaOpen || !isPreset),
        text: !isPreset && !customQuotaOpen
          ? `${t('ui_log_stor_preset_custom')} (${maxMb} ${getLang() === 'en' ? 'MB' : 'МБ'})`
          : t('ui_log_stor_preset_custom'),
        onclick: () => {
          customQuotaOpen = !customQuotaOpen;
          paint(d);
        },
      }));

    let customBox = null;
    if (customQuotaOpen) {
      const mbInp = U.input({
        type: 'number',
        num: true,
        value: maxMb > 0 ? String(maxMb) : '2048',
        ph: t('ui_log_stor_custom_ph'),
        onEnter: (v) => applyQuota(v),
      });
      customBox = el('div', { class: 'gx-stor__custom' },
        mbInp,
        U.btn(t('ui_log_stor_apply'), 'primary', () => applyQuota(mbInp.value)));
    }

    const clearHistory = async () => {
      const ok = await confirmDialog({
        title: t('ui_log_stor_clear_title'),
        text: t('ui_log_stor_clear_desc'),
        okLabel: t('ui_log_stor_clear_btn'),
        danger: true,
        icon: 'trash-bin',
      });
      if (!ok) return;
      try {
        const res = await ctx.api.post('/logs/clear', {}, { busy: t('ui_svc_applying') });
        cachedStorage = (res && res.data) || cachedStorage;
        live.resetSeq();
        nextBeforeId = 0;
        hasMore = false;
        replaceTableRows([], ctx);
        paint(cachedStorage);
        toast(t('ui_log_stor_cleared'));
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      }
    };

    const usedEl = el('span', { class: 'gx-stor__used', text: usedLabel });
    const pctEl = el('span', { class: 'gx-stor__pct', text: pctText });
    const rowsEl = el('span', { class: 'gx-stor__v', text: rowsText });
    const domsEl = el('span', { class: 'gx-stor__v', text: domsText });
    const oldestEl = el('span', { class: 'gx-stor__v', text: oldestStr, title: oldestStr });
    const estEl = el('span', { class: 'gx-stor__v', text: estStr });
    const diskEl = el('span', { class: 'gx-stor__v', text: diskText });
    storRefs = { usedEl, pctEl, fillEl, rowsEl, domsEl, oldestEl, estEl, diskEl };

    slot.append(U.sec(
      t('ui_log_stor_title'),
      t('ui_log_stor_desc'),
      [
        el('div', { class: 'gx-stor' },
          el('div', { class: 'gx-stor__barhead' }, usedEl, pctEl),
          barEl,
          el('div', { class: 'gx-stor__stats' },
            el('div', { class: 'gx-stor__stat' },
              el('span', { class: 'gx-stor__k', text: t('ui_log_stor_rows') }),
              rowsEl),
            el('div', { class: 'gx-stor__stat' },
              el('span', { class: 'gx-stor__k', text: t('ui_log_stor_domains') }),
              domsEl),
            el('div', { class: 'gx-stor__stat' },
              el('span', { class: 'gx-stor__k', text: t('ui_log_stor_oldest') }),
              oldestEl),
            el('div', { class: 'gx-stor__stat' },
              el('span', { class: 'gx-stor__k', text: t('ui_log_stor_est') }),
              estEl),
            el('div', { class: 'gx-stor__stat' },
              el('span', { class: 'gx-stor__k', text: t('ui_log_stor_disk') }),
              diskEl)),
          quotaRow,
          customBox),
      ],
      {
        icon: 'database',
        acts: [
          U.btn(t('ui_log_stor_clear_btn'), 'gdanger', clearHistory, { icon: 'trash-bin' }),
        ],
      },
    ));
  };

  paint(storageData);
  return { node: slot, paint };
}

function buildUserOptions(ctx = null) {
  const ovDot = (ctx && ctx.overview && typeof ctx.overview.dot_enabled === 'boolean')
    ? ctx.overview.dot_enabled
    : cachedDotEnabled;
  const includeDot = (ovDot !== false) || seenDotQuery || filters.user === '_dot';
  const opts = [
    { v: '', l: t('ui_log_user_all') },
    { v: '_admin', l: t('ui_log_user_admin') },
  ];
  const seen = new Set(['', '_admin']);
  if (includeDot) {
    opts.push({ v: '_dot', l: t('ui_log_user_dot') });
    seen.add('_dot');
  }
  (cachedUsers || []).forEach((u) => {
    if (!u || !u.id || seen.has(u.id)) return;
    seen.add(u.id);
    opts.push({ v: u.id, l: String(u.name || u.slug || u.id) });
  });
  if (filters.user && !seen.has(filters.user)) {
    opts.push({ v: filters.user, l: filters.user === '_dot' ? t('ui_log_user_dot') : filters.user });
  }
  return opts;
}

function renderFeedView(host, payload, ctx) {
  const qData = (payload && payload.queries) || {};
  const rawItems = Array.isArray(qData.items) ? qData.items : (Array.isArray(qData.queries) ? qData.queries : []);
  if (rawItems.some((it) => it && (it.user_id === '_dot' || it.user === 'dot'))) {
    seenDotQuery = true;
  }
  const stor = (payload && payload.storage) || cachedStorage || {};
  nextBeforeId = Number(qData.next_before_id) || 0;
  hasMore = Boolean(qData.has_more && nextBeforeId > 0);
  if (qData.seq) live.noteSeq(qData.seq);

  // Live status bar
  const liveState = live.getState();
  const initStats = {
    qps: liveState.stats.qps || stor.qps || 0,
    total_1m: liveState.stats.total_1m || stor.total_1m || 0,
    blocked_1m: liveState.stats.blocked_1m || stor.blocked_1m || 0,
    cached_1m: liveState.stats.cached_1m || stor.cached_1m || 0,
  };

  const stateText = el('span', { text: '' });
  const stateBadge = el('span', { class: 'gx-livestate' },
    el('span', { class: 'gx-livedot', 'aria-hidden': 'true' }),
    stateText);

  const qpsEl = el('span', { class: 'gx-livestats__pill' });
  const m1El = el('span', { class: 'gx-livestats__pill' });
  const blkEl = el('span', { class: 'gx-livestats__pill gx-livestats__pill--blk' });
  const cacheEl = el('span', { class: 'gx-livestats__pill gx-livestats__pill--cache' });

  const pendBtn = el('button', {
    type: 'button',
    class: 'gx-livepend',
    hidden: true,
    onclick: () => {
      livePaused = false;
      paintPauseBtn();
      flushPending(ctx);
      const ls = live.getState();
      updateLiveBarStats(ls.stats, ls.connected, ls.live_enabled);
    },
  });

  const pauseBtn = U.btn(
    livePaused ? t('ui_log_live_btn_resume') : t('ui_log_live_btn_pause'),
    livePaused ? 'primary' : 'tertiary',
    () => {
      livePaused = !livePaused;
      paintPauseBtn();
      if (!livePaused) flushPending(ctx);
      const ls = live.getState();
      updateLiveBarStats(ls.stats, ls.connected, ls.live_enabled);
    },
    { icon: livePaused ? 'play' : 'pause' },
  );

  function paintPauseBtn() {
    pauseBtn.className = `ga-btn ${livePaused ? 'gx-btn--primary' : 'gx-btn--tertiary'} ga-btn--sm ga-btn--wi`;
    pauseBtn.innerHTML = '';
    pauseBtn.append(icon(livePaused ? 'play' : 'pause', 14), document.createTextNode(livePaused ? t('ui_log_live_btn_resume') : t('ui_log_live_btn_pause')));
  }

  const liveBar = el('div', { class: 'gx-livebar' },
    el('div', { class: 'gx-livebar__left' },
      stateBadge,
      el('div', { class: 'gx-livestats' }, qpsEl, m1El, blkEl, cacheEl)),
    el('div', { class: 'gx-livebar__right' },
      pendBtn,
      pauseBtn));

  // Multi-facet filter bar
  const winItems = [
    { id: 'live', label: `● ${t('ui_log_win_live')}` },
    { id: '15m', label: t('ui_log_win_15m') },
    { id: '1h', label: t('ui_log_win_1h') },
    { id: '24h', label: t('ui_log_win_24h') },
    { id: '7d', label: t('ui_log_win_7d') },
    { id: 'all', label: t('ui_log_win_all') },
  ];
  const winBtns = [];
  const winSeg = el('div', { class: 'gx-seg gx-seg--wrap', role: 'group', 'aria-label': t('ui_log_th_when') });
  winItems.forEach((w) => {
    const b = el('button', {
      type: 'button',
      'aria-pressed': String(filters.window === w.id),
      text: w.label,
      onclick: () => {
        if (filters.window === w.id) return;
        filters.window = w.id;
        syncFilterControlsAndReload(ctx);
      },
    });
    winBtns.push({ id: w.id, btn: b });
    winSeg.append(b);
  });

  const userSelect = U.select(buildUserOptions(ctx), filters.user, (val) => {
    filters.user = val;
    syncFilterControlsAndReload(ctx);
  }, { aria: t('ui_log_th_who') });
  userSelect.classList.add('gx-qselect');

  const qtypeOpts = [
    { v: '', l: t('ui_log_qtype_all') },
    { v: 'A', l: 'A' },
    { v: 'AAAA', l: 'AAAA' },
    { v: 'HTTPS', l: 'HTTPS' },
    { v: 'TXT', l: 'TXT' },
    { v: 'MX', l: 'MX' },
    { v: 'CNAME', l: 'CNAME' },
    { v: 'PTR', l: 'PTR' },
    { v: 'ANY', l: 'ANY' },
    { v: 'other', l: t('ui_log_qtype_other') },
  ];
  const qtypeSelect = U.select(qtypeOpts, filters.qtype, (val) => {
    filters.qtype = val;
    syncFilterControlsAndReload(ctx);
  }, { aria: t('ui_log_det_qtype') });
  qtypeSelect.classList.add('gx-qselect', 'gx-qselect--sm');

  const clearSearchBtn = el('button', {
    type: 'button',
    class: 'gx-qsearch__clr',
    hidden: !filters.q,
    'aria-label': t('ui_log_search_clear'),
    title: t('ui_log_search_clear'),
    onclick: () => {
      filters.q = '';
      clearTimeout(searchTimer);
      syncFilterControlsAndReload(ctx);
      searchInput.focus();
    },
  }, icon('xmark', 13));

  const searchInput = U.input({
    id: 'logFilterInput',
    value: filters.q,
    ph: t('ui_log_filter_ph'),
    onInput: (val) => {
      filters.q = val;
      clearSearchBtn.hidden = !val;
      if (liveDom && liveDom.resetBtn) liveDom.resetBtn.hidden = !hasActiveFilters();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        reloadQueriesOnly(ctx);
      }, 180);
    },
    onEnter: () => {
      clearTimeout(searchTimer);
      reloadQueriesOnly(ctx);
    },
  });
  searchInput.dataset.searchInput = '1';

  const searchWrap = el('div', { class: 'gx-qsearch' },
    icon('magnifier', 15),
    searchInput,
    clearSearchBtn);

  const outcomeItems = [
    { id: 'all', label: t('ui_log_out_all'), tone: '' },
    { id: 'blocked', label: t('ui_log_out_blocked'), tone: 'danger' },
    { id: 'upstream', label: t('ui_log_out_upstream'), tone: '' },
    { id: 'cache', label: t('ui_log_out_cache'), tone: 'success' },
    { id: 'allowed', label: t('ui_log_out_allowed'), tone: 'success' },
    { id: 'sni_proxy', label: t('ui_log_out_sni'), tone: 'accent' },
    { id: 'error', label: t('ui_log_out_error'), tone: 'danger' },
  ];
  const outBtns = [];
  const outcomeBar = el('div', { class: 'gx-qoutcomes', role: 'group', 'aria-label': t('ui_log_det_outcome') });
  outcomeItems.forEach((o) => {
    const b = el('button', {
      type: 'button',
      class: `gx-qpill${o.tone ? ` gx-qpill--${o.tone}` : ''}`,
      'aria-pressed': String(filters.outcome === o.id),
      text: o.label,
      onclick: () => {
        if (filters.outcome === o.id) return;
        filters.outcome = o.id;
        syncFilterControlsAndReload(ctx);
      },
    });
    outBtns.push({ id: o.id, btn: b });
    outcomeBar.append(b);
  });

  const ipChipSlot = el('span', { class: 'gx-qoutcomes' });
  if (filters.ip) {
    ipChipSlot.append(el('button', {
      type: 'button',
      class: 'gx-qpill gx-qpill--rm',
      onclick: () => {
        filters.ip = '';
        syncFilterControlsAndReload(ctx);
      },
    }, el('span', { text: t('ui_log_ip_chip', filters.ip) }), icon('xmark', 12)));
  }

  const resetBtn = U.btn(t('ui_log_reset_filters'), 'link', () => {
    filters.user = '';
    filters.ip = '';
    filters.q = '';
    filters.outcome = 'all';
    filters.qtype = '';
    syncFilterControlsAndReload(ctx);
  });
  resetBtn.hidden = !hasActiveFilters();

  const exportBtns = el('div', { class: 'gx-qexport' },
    U.btn(t('ui_log_btn_csv'), 'tertiary', () => downloadFilteredLogs('csv'), {
      icon: 'arrow-down-to-line',
      tip: t('ui_log_export_csv_tip'),
    }),
    U.btn(t('ui_log_btn_json'), 'tertiary', () => downloadFilteredLogs('json'), {
      icon: 'arrow-down-to-line',
      tip: t('ui_log_export_json_tip'),
    }));

  const filterBar = el('div', { class: 'gx-qfilters' },
    el('div', { class: 'gx-qfilters__row' },
      el('div', { class: 'gx-segwrap' }, winSeg),
      userSelect,
      qtypeSelect,
      searchWrap),
    el('div', { class: 'gx-qfilters__row' },
      outcomeBar,
      ipChipSlot,
      resetBtn,
      exportBtns));

  // Explorer table
  const tbody = document.createElement('tbody');
  const tableEl = el('table', { class: 'gx-qtbl' },
    el('colgroup', {},
      el('col', { class: 'gx-qcol-when' }),
      el('col', { class: 'gx-qcol-who' }),
      el('col', { class: 'gx-qcol-where' }),
      el('col', { class: 'gx-qcol-res' }),
      el('col', { class: 'gx-qcol-ttl' }),
      el('col', { class: 'gx-qcol-lat' })),
    el('thead', {},
      el('tr', {},
        el('th', { text: t('ui_log_th_when') }),
        el('th', { text: t('ui_log_th_who') }),
        el('th', { text: t('ui_log_th_where') }),
        el('th', { text: t('ui_log_th_result') }),
        el('th', { text: t('ui_log_th_ttl') }),
        el('th', { class: 'is-r', text: t('ui_log_th_lat') }))),
    tbody);

  const tableWrap = el('div', { class: 'gx-qwrap gx-qwrap--scroll' }, tableEl);
  tableWrap.addEventListener('scroll', () => {
    if (!livePaused && pendingNew.length > 0 && tableWrap.scrollTop <= 20) {
      flushPending(ctx);
    }
  });

  const emptyBox = el('div', { hidden: true },
    U.empty(
      'magnifier',
      hasActiveFilters() ? t('ui_usr_no_match') : t('ui_log_feed_empty_new'),
      hasActiveFilters() ? t('ui_usr_no_match_d') : t('ui_log_feed_empty_new_d'),
    ));

  const countEl = el('span', { class: 'gx-small', text: '' });
  const moreBtnLbl = el('span', { class: 'gx-btn__lbl', text: t('ui_log_load_more') });
  const moreBtn = U.btn(moreBtnLbl, 'tertiary', () => loadMoreQueries(ctx), { icon: 'arrow-down-to-line' });
  const noMoreEl = el('span', { class: 'gx-small', text: t('ui_log_no_more'), hidden: true });
  const footRow = el('div', { class: 'gx-qfoot' }, countEl, el('div', { class: 'gx-livebar__right' }, noMoreEl, moreBtn));

  liveDom = {
    stateBadge,
    stateText,
    qpsEl,
    m1El,
    blkEl,
    cacheEl,
    pendBtn,
    tbody,
    tableWrap,
    emptyBox,
    countEl,
    moreBtn,
    moreBtnLbl,
    noMoreEl,
    searchInput,
    clearSearchBtn,
    userSelect,
    qtypeSelect,
    winBtns,
    outBtns,
    ipChipSlot,
    resetBtn,
  };

  replaceTableRows(rawItems, ctx);
  updateLiveBarStats(initStats, liveState.connected, liveState.live_enabled);

  const storageCard = buildStorageCard(stor, ctx);
  liveDom.storagePaint = storageCard.paint;

  host.append(
    U.sec(
      t('ui_log_feed_title'),
      t('ui_log_feed_desc'),
      [liveBar, filterBar, tableWrap, emptyBox, footRow],
      {
        icon: 'eye',
        acts: [
          U.btn(t('ui_btn_refresh'), 'tertiary', () => ctx.refresh(), { icon: 'arrow-rotate-right' }),
        ],
      },
    ),
    storageCard.node,
  );

  // Subscribe to SSE live events and start 1s relative clock ticker (guarded against document.hidden)
  unsubLive = live.subscribe((ev) => {
    if (!ev || activeView !== 'feed' || !liveDom) return;
    if (ev.type === 'status' || ev.type === 'hello') {
      if (ev.type === 'hello' && ev.storage) {
        cachedStorage = ev.storage;
        if (document.hidden) hiddenStorageDirty = true;
        else storageCard.paint(cachedStorage);
      }
      if (document.hidden) {
        hiddenDirty = true;
        if (ev.type === 'hello' && ev.resync) hiddenResync = true;
        return;
      }
      updateLiveBarStats(ev.stats, ev.type === 'hello' ? true : ev.connected, ev.live_enabled);
      if (ev.type === 'hello' && ev.resync && !livePaused) {
        reloadQueriesOnly(ctx);
      }
      return;
    }
    if (ev.type === 'resync') {
      if (document.hidden) {
        hiddenDirty = true;
        hiddenResync = true;
        return;
      }
      updateLiveBarStats(ev.stats, true, live.getState().live_enabled);
      if (!livePaused) reloadQueriesOnly(ctx);
      return;
    }
    if (ev.type === 'queries') {
      const incoming = Array.isArray(ev.items) ? ev.items : [];
      if (!document.hidden) {
        updateLiveBarStats(ev.stats, true, live.getState().live_enabled);
      } else {
        hiddenDirty = true;
      }
      if (!incoming.length) return;
      const matched = [];
      let sawNewDot = false;
      for (let i = 0; i < incoming.length; i += 1) {
        const row = normalizeRow(incoming[i], i);
        if (row.user_id === '_dot' && !seenDotQuery) {
          seenDotQuery = true;
          sawNewDot = true;
        }
        if (row.id > 0 && renderedIds.has(row.id)) continue;
        if (!matchesActiveFilters(row)) continue;
        matched.push(row);
      }
      if (sawNewDot && !document.hidden) syncUserSelectOptions(ctx);
      if (!matched.length) return;
      if (document.hidden) {
        for (let i = 0; i < matched.length; i += 1) hiddenQueue.push(matched[i]);
        if (hiddenQueue.length > MAX_DOM_ROWS) hiddenQueue = hiddenQueue.slice(-MAX_DOM_ROWS);
        return;
      }
      if (livePaused || hasSelectionInside(tableWrap) || isScrolledAway(tableWrap)) {
        for (let i = 0; i < matched.length; i += 1) pendingNew.push(matched[i]);
        if (pendingNew.length > 500) pendingNew = pendingNew.slice(-500);
        updatePendingPill();
      } else {
        for (let i = 0; i < matched.length; i += 1) rafQueue.push(matched[i]);
        scheduleRafFlush(ctx);
      }
    }
  });

  logsVisHandler = () => {
    if (document.hidden || activeView !== 'feed' || !liveDom) return;
    if (liveDom.tbody) live.tickClocks(liveDom.tbody);
    const ls = live.getState();
    updateLiveBarStats(ls.stats, ls.connected, ls.live_enabled);
    if (hiddenStorageDirty) {
      hiddenStorageDirty = false;
      storageCard.paint(cachedStorage);
    }
    if (hiddenResync) {
      hiddenResync = false;
      hiddenQueue = [];
      hiddenDirty = false;
      if (!livePaused) reloadQueriesOnly(ctx);
      return;
    }
    if (hiddenQueue.length) {
      const batch = hiddenQueue;
      hiddenQueue = [];
      if (livePaused || hasSelectionInside(tableWrap) || isScrolledAway(tableWrap)) {
        for (let i = 0; i < batch.length; i += 1) pendingNew.push(batch[i]);
        if (pendingNew.length > 500) pendingNew = pendingNew.slice(-500);
        updatePendingPill();
      } else {
        prependNormalizedRows(batch, ctx, false);
      }
    }
    hiddenDirty = false;
  };
  document.addEventListener('visibilitychange', logsVisHandler);

  live.start();
  clockTimer = setInterval(() => {
    if (document.hidden) return;
    if (liveDom && liveDom.tbody) live.tickClocks(liveDom.tbody);
  }, 1000);
}

function renderSitesView(host, payload, ctx) {
  const top = (payload && payload.top) || cachedTop || {};
  const domains = Array.isArray(top.domains) ? top.domains : [];
  const blocked = Array.isArray(top.blocked_domains) ? top.blocked_domains : [];
  const clients = Array.isArray(top.clients) ? top.clients : [];

  const curWin = filters.window === 'live' ? '24h' : (filters.window || '24h');
  const winItems = [
    { id: '15m', label: t('ui_log_win_15m') },
    { id: '1h', label: t('ui_log_win_1h') },
    { id: '24h', label: t('ui_log_win_24h') },
    { id: '7d', label: t('ui_log_win_7d') },
    { id: 'all', label: t('ui_log_win_all') },
  ];

  if (clients.some((c) => c && c.user_id === '_dot')) {
    seenDotQuery = true;
  }
  const userSel = U.select(buildUserOptions(ctx), filters.user, (val) => {
    filters.user = val;
    ctx.refresh();
  }, { aria: t('ui_log_th_who') });
  userSel.classList.add('gx-qselect');

  const drillToFeed = (patch) => {
    Object.assign(filters, patch);
    activeView = 'feed';
    ctx.refresh();
  };

  const maxDomHits = Math.max(1, ...domains.map((d) => Number(d.hits) || 0));
  const maxBlkHits = Math.max(1, ...blocked.map((d) => Number(d.blocked_hits ?? d.hits) || 0));
  const maxCliHits = Math.max(1, ...clients.map((c) => Number(c.hits) || 0));

  const domTable = domains.length
    ? U.table(
      [
        t('ui_log_th_where'),
        { label: t('ui_log_top_th_hits'), al: 'right' },
        { label: t('ui_log_top_th_cache'), al: 'right' },
        { label: t('ui_log_top_th_avg'), al: 'right' },
        { label: t('ui_log_top_th_last'), al: 'right' },
        { label: '', al: 'right' },
      ],
      domains.map((d) => {
        const hits = Number(d.hits) || 0;
        const cPct = hits > 0 ? Math.round(((Number(d.cached_hits) || 0) / hits) * 100) : 0;
        const avgMs = d.avg_lat_ms !== undefined && d.avg_lat_ms !== null
          ? t('ui_ups_ms', Number(d.avg_lat_ms).toFixed(1).replace(/\.0$/, ''))
          : '—';
        return {
          open: () => drillToFeed({ q: d.domain, outcome: 'all' }),
          cells: [
            { text: d.domain, b: true, mono: true, tip: d.domain },
            {
              text: fmtNum(hits),
              mono: true,
              al: 'right',
              bar: { pct: Math.round((hits / maxDomHits) * 100), tone: 'accent' },
            },
            { text: `${cPct}%`, mono: true, al: 'right' },
            { text: avgMs, mono: true, al: 'right' },
            { text: d.last_ts_ms ? fmtAgo(Math.floor(Number(d.last_ts_ms) / 1000)) : '—', mono: true, al: 'right' },
            {
              al: 'right',
              btns: [U.btn(t('ui_log_top_btn_show'), 'tertiary', () => drillToFeed({ q: d.domain, outcome: 'all' }))],
            },
          ],
        };
      }),
      { cols: 'minmax(160px, 2fr) 110px 66px 76px 92px 92px', minW: '620px', compact: true },
    )
    : U.empty('chart-column', t('ui_log_top_empty'), t('ui_log_top_empty_d'));

  const blkTable = blocked.length
    ? U.table(
      [
        t('ui_log_th_where'),
        { label: t('ui_log_top_th_blocked'), al: 'right' },
        { label: t('ui_log_top_th_last'), al: 'right' },
        { label: '', al: 'right' },
      ],
      blocked.map((d) => {
        const bh = Number(d.blocked_hits ?? d.hits) || 0;
        return {
          open: () => drillToFeed({ q: d.domain, outcome: 'blocked' }),
          cells: [
            { text: d.domain, b: true, mono: true, tip: d.domain },
            {
              text: fmtNum(bh),
              mono: true,
              al: 'right',
              bar: { pct: Math.round((bh / maxBlkHits) * 100), tone: 'danger' },
            },
            { text: d.last_ts_ms ? fmtAgo(Math.floor(Number(d.last_ts_ms) / 1000)) : '—', mono: true, al: 'right' },
            {
              al: 'right',
              btns: [
                U.btn(t('ui_log_det_act_allow'), 'ssoft', (_ev, btn) => applyDomainRule(d.domain, 'allow', ctx, btn), { icon: 'circle-check' }),
                U.btn(t('ui_log_top_btn_show'), 'tertiary', () => drillToFeed({ q: d.domain, outcome: 'blocked' })),
              ],
            },
          ],
        };
      }),
      { cols: 'minmax(150px, 2fr) 110px 88px 210px', minW: '580px', compact: true },
    )
    : U.empty('circle-check', t('ui_log_top_empty'), t('ui_log_top_empty_d'));

  const cliTable = clients.length
    ? U.table(
      [
        t('ui_log_th_who'),
        { label: t('ui_log_top_th_hits'), al: 'right' },
        { label: t('ui_log_top_th_blocked'), al: 'right' },
        { label: t('ui_log_top_th_cache'), al: 'right' },
        { label: t('ui_log_top_th_last'), al: 'right' },
        { label: '', al: 'right' },
      ],
      clients.map((c) => {
        const hits = Number(c.hits) || 0;
        const bh = Number(c.blocked_hits) || 0;
        const ch = Number(c.cached_hits) || 0;
        const label = c.user_id === '_admin' ? t('ui_log_user_admin')
          : (c.user_id === '_dot' ? t('ui_log_user_dot') : (c.user_name || c.user_id));
        return {
          open: () => drillToFeed({ user: c.user_id, q: '', outcome: 'all' }),
          cells: [
            { text: label, b: true },
            {
              text: fmtNum(hits),
              mono: true,
              al: 'right',
              bar: { pct: Math.round((hits / maxCliHits) * 100), tone: 'accent' },
            },
            { text: fmtNum(bh), mono: true, al: 'right' },
            { text: hits > 0 ? `${Math.round((ch / hits) * 100)}%` : '0%', mono: true, al: 'right' },
            { text: c.last_ts_ms ? fmtAgo(Math.floor(Number(c.last_ts_ms) / 1000)) : '—', mono: true, al: 'right' },
            {
              al: 'right',
              btns: [U.btn(t('ui_log_top_btn_show'), 'tertiary', () => drillToFeed({ user: c.user_id, q: '', outcome: 'all' }))],
            },
          ],
        };
      }),
      { cols: 'minmax(150px, 2fr) 110px 80px 66px 92px 92px', minW: '600px', compact: true },
    )
    : U.empty('persons', t('ui_log_top_empty'), t('ui_log_top_empty_d'));

  host.append(
    U.sec(
      t('ui_log_top_title'),
      t('ui_log_top_desc'),
      [
        el('div', { class: 'gx-qfilters__row' },
          U.seg(winItems.map((w) => ({
            label: w.label,
            on: curWin === w.id,
            pick: () => {
              filters.window = w.id;
              ctx.refresh();
            },
          })), { wrap: true }),
          userSel),
      ],
      {
        icon: 'chart-column',
        acts: [U.btn(t('ui_btn_refresh'), 'tertiary', () => ctx.refresh(), { icon: 'arrow-rotate-right' })],
      },
    ),
    U.sec(t('ui_log_top_domains'), '', [domTable], { icon: 'globe' }),
    U.sec(t('ui_log_top_blocked'), '', [blkTable], { icon: 'ban' }),
    U.sec(t('ui_log_top_clients'), '', [cliTable], { icon: 'persons' }),
  );
}

function renderDiagView(host, payload, ctx) {
  const diag = (payload && payload.diag) || cachedDiag || {};
  const logs = diag.logs || {};
  const svc = diag.service || {};

  // 1. 4 Self-Test Cards + Live Terminal Output
  const checkTermSlot = el('div');
  const paintCheckTerm = () => {
    checkTermSlot.innerHTML = '';
    if (checkOutput) {
      checkTermSlot.append(U.term(checkOutput, { title: checkTitle || 'selftest', tall: true }));
    }
  };
  paintCheckTerm();

  const runSelfTest = async (kind, label, body = {}) => {
    checkTitle = label;
    checkOutput = t('ui_lib_job_running');
    paintCheckTerm();
    try {
      const res = await ctx.api.runJob(`/check/${kind}`, body, {
        label,
        onTick: (jobData) => {
          if (jobData && jobData.output) {
            checkOutput = jobData.output;
            paintCheckTerm();
          }
        },
      });
      checkOutput = (res && res.output) || '—';
      paintCheckTerm();
      if (res && res.state === 'failed') {
        toast(t('ui_log_check_failed'), '', 'warning');
      } else {
        toast(t('ui_log_check_done'));
      }
    } catch (err) {
      checkOutput = err.message;
      paintCheckTerm();
      toast(err.message, '', 'danger');
    }
  };

  const runExternalCheck = async () => {
    const word = t('ui_chk_word_ext');
    const confirmed = await typedConfirm({
      title: t('ui_chk_outside'),
      text: t('ui_chk_ext_confirm'),
      warn: t('ui_chk_ext_note'),
      word,
      altWords: ['СОГЛАСЕН', 'I AGREE'],
      okLabel: t('ui_chk_ext_go'),
      icon: 'globe',
    });
    if (!confirmed) return;
    await runSelfTest('external', t('ui_chk_outside'), { confirm: confirmed });
  };

  const testCards = U.cards([
    {
      icon: 'circle-check',
      iconTone: 'success',
      title: t('ui_chk_quick'),
      desc: t('ui_log_chk_quick_d'),
      btns: [U.btn(t('ui_log_btn_run'), 'primary', () => runSelfTest('quick', t('ui_chk_quick')), { icon: 'play' })],
    },
    {
      icon: 'stethoscope',
      title: t('ui_chk_full'),
      desc: t('ui_chk_full_hint'),
      btns: [U.btn(t('ui_log_btn_run'), 'tertiary', () => runSelfTest('full', t('ui_chk_full')), { icon: 'play' })],
    },
    {
      icon: 'shield-exclamation',
      iconTone: 'warning',
      title: t('ui_chk_leak'),
      desc: t('ui_log_chk_leak_d'),
      btns: [U.btn(t('ui_log_btn_run'), 'tertiary', () => runSelfTest('leak', t('ui_chk_leak')), { icon: 'play' })],
    },
    {
      icon: 'globe',
      title: t('ui_chk_outside'),
      desc: t('ui_chk_outside_note'),
      btns: [U.btn(t('ui_chk_ext_btn'), 'tertiary', runExternalCheck, { icon: 'arrow-up-right-from-square' })],
    },
  ], { quad: true });

  host.append(U.sec(
    t('ui_sec_check'),
    t('ui_chk_inside_note'),
    [testCards, checkTermSlot],
    { icon: 'stethoscope' },
  ));

  // 2. Service Status, 15m Verbose Query Log Toggle, Journal & Scrubbed Config
  const qLogOn = logs.query_log === 'on';
  const toggleQueryLog = async (nextOn) => {
    try {
      await ctx.api.post('/logs/querylog', { enabled: nextOn }, { busy: t('ui_svc_applying') });
      toast(nextOn ? t('ui_log_qlog_on_toast') : t('ui_log_qlog_off_toast'));
      await ctx.refresh();
    } catch (err) {
      toast(err.message, '', 'danger');
    }
  };

  const svcTermSlot = el('div');
  const paintSvcTerm = () => {
    svcTermSlot.innerHTML = '';
    if (svcOutput) {
      svcTermSlot.append(U.term(svcOutput, { title: svcTitle || 'dnsdist', tall: true }));
    }
  };
  paintSvcTerm();

  const loadJournal = async (lines) => {
    try {
      const res = await ctx.api.get(`/service/logs?lines=${encodeURIComponent(lines)}`, { busy: t('ui_loading') });
      svcTitle = `journalctl -u dnsdist (-n ${lines})`;
      svcOutput = (res && res.data && res.data.text) || '—';
      paintSvcTerm();
    } catch (err) {
      toast(err.message, '', 'danger');
    }
  };

  const loadConfig = async () => {
    try {
      const res = await ctx.api.get('/service/config', { busy: t('ui_loading') });
      svcTitle = 'dnsdist.conf (scrubbed)';
      svcOutput = (res && res.data && res.data.text) || '—';
      paintSvcTerm();
    } catch (err) {
      toast(err.message, '', 'danger');
    }
  };

  const restartSvc = async (_ev, btn) => {
    if (btn) btn.disabled = true;
    try {
      const res = await ctx.api.post('/service/restart', {}, { busy: t('ui_svc_applying') });
      svcTitle = t('ui_svc_btn_restart');
      svcOutput = (res && res.data && res.data.output) || t('ui_svc_done');
      paintSvcTerm();
      toast(t('ui_svc_applied'));
      await ctx.refresh();
      if (ctx.refreshShell) ctx.refreshShell();
    } catch (err) {
      toast(err.message, '', 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  const svcChip = svc.service === 'running'
    ? U.chip(t('ui_lib_svc_running'), 'success')
    : (svc.service === 'stopped' ? U.chip(t('ui_lib_svc_stopped'), 'warning') : U.chip(t('ui_lib_svc_not_installed'), 'default'));

  const svcSec = U.sec(
    t('ui_svc_title'),
    t('ui_svc_restart_hint'),
    [
      U.kv([
        { k: t('ui_svc_row_service'), chips: svc.drift ? [svcChip, U.chip(t('ui_svc_drift'), 'warning')] : [svcChip] },
        { k: t('ui_svc_row_engine'), v: svc.engine_version || svc.engine || 'dnsdist', mono: true },
        { k: t('ui_svc_row_since'), v: svc.since || '—' },
        { k: 'PID', v: svc.main_pid || '—', mono: true },
        { k: t('ui_svc_row_listen'), v: Array.isArray(svc.listen) && svc.listen.length ? svc.listen.join('  ') : '—', mono: true },
      ]),
      U.sw(
        t('ui_log_qlog_sw'),
        t('ui_log_qlog_sw_d'),
        qLogOn,
        toggleQueryLog,
        { top: true, last: true },
      ),
      U.btns([
        U.btn(t('ui_svc_btn_restart'), 'primary', restartSvc, { icon: 'arrow-rotate-right', md: true }),
        U.btn(t('ui_svc_btn_logs_last', 60), 'tertiary', () => loadJournal(60), { icon: 'file-text', md: true }),
        U.btn(t('ui_svc_btn_logs_n', 200), 'tertiary', () => loadJournal(200), { icon: 'file-text', md: true }),
        U.btn(t('ui_svc_btn_config'), 'tertiary', loadConfig, { icon: 'code', md: true }),
      ]),
      svcTermSlot,
    ],
    {
      icon: 'server',
      chips: qLogOn ? [U.chip(t('ui_log_qlog_active_chip'), 'warning')] : [],
    },
  );

  // 3. Log Disk Budget & Sweep Card
  const sweepLogs = async (_ev, btn) => {
    if (btn) btn.disabled = true;
    try {
      const res = await ctx.api.post('/logs/sweep', {}, { busy: t('ui_log_sweeping_busy') });
      toast(t('ui_log_swept_toast'));
      if (res && res.data && res.data.output) {
        svcTitle = t('ui_log_budget_title');
        svcOutput = res.data.output;
        paintSvcTerm();
      }
      await ctx.refresh();
    } catch (err) {
      toast(err.message, '', 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  const budgetSec = U.sec(
    t('ui_log_budget_title'),
    t('ui_log_budget_desc'),
    [
      logs.budget_report
        ? U.term(logs.budget_report, { title: 'disk / journald' })
        : U.p(t('ui_log_budget_clean')),
    ],
    {
      icon: 'hard-drive',
      acts: [U.btn(t('ui_log_btn_sweep'), 'tertiary', sweepLogs, { icon: 'trash-bin' })],
    },
  );

  host.append(svcSec, budgetSec);
}

function scrubHashParams(ctx) {
  if (ctx && typeof ctx.scrubParams === 'function') {
    ctx.scrubParams(['view', 'user', 'q', 'outcome']);
    return;
  }
  if (typeof location !== 'undefined' && location.hash && location.hash.includes('?')) {
    const base = location.hash.split('?')[0];
    if (typeof history !== 'undefined' && typeof history.replaceState === 'function') {
      history.replaceState(null, '', location.pathname + location.search + base);
    }
  }
  if (ctx && ctx.params) {
    ['view', 'user', 'q', 'outcome'].forEach((k) => ctx.params.delete(k));
  }
}

function syncUserSelectOptions(ctx = null) {
  if (!liveDom || !liveDom.userSelect) return;
  const curVal = liveDom.userSelect.value;
  liveDom.userSelect.innerHTML = '';
  buildUserOptions(ctx).forEach((op) => {
    liveDom.userSelect.append(el('option', { value: op.v, text: op.l }));
  });
  liveDom.userSelect.value = curVal;
}

export default {
  interval: 0,

  isLiveManaged() {
    return activeView === 'feed' && Boolean(liveDom && activeHost && activeHost.childElementCount > 0);
  },

  onSilentData(data, ctx) {
    if (ctx && ctx.overview && typeof ctx.overview.dot_enabled === 'boolean') {
      cachedDotEnabled = ctx.overview.dot_enabled;
    }
    if (ctx && Array.isArray(ctx.users)) {
      cachedUsers = ctx.users;
      syncUserSelectOptions(ctx);
    }
    if (data && data.storage) {
      cachedStorage = data.storage;
      if (document.hidden) {
        hiddenStorageDirty = true;
      } else if (liveDom && typeof liveDom.storagePaint === 'function') {
        liveDom.storagePaint(cachedStorage);
      }
    }
  },

  unmount() {
    cleanupLive();
    live.stop();
    activeHost = null;
  },

  async load(ctx, opts = {}) {
    const manual = Boolean(opts && opts.manual);
    if (ctx && Array.isArray(ctx.users)) {
      cachedUsers = ctx.users;
    }
    const viewParam = ctx.params && ctx.params.get('view');
    const userParam = ctx.params && ctx.params.get('user');
    const qParam = ctx.params && ctx.params.get('q');
    const rawOutParam = ctx.params && ctx.params.get('outcome');
    const normOutParam = rawOutParam === 'sni' ? 'sni_proxy' : rawOutParam;
    const validOutParam = ['all', 'blocked', 'upstream', 'cache', 'allowed', 'sni_proxy', 'error'].includes(normOutParam)
      ? normOutParam
      : '';
    if (viewParam || userParam || qParam || validOutParam) {
      if (viewParam && ['feed', 'sites', 'diag'].includes(viewParam)) {
        activeView = viewParam;
      } else {
        activeView = 'feed';
      }
      if (userParam || qParam || validOutParam) {
        filters.user = userParam || '';
        filters.q = qParam || '';
        filters.outcome = validOutParam || 'all';
        filters.ip = '';
        filters.qtype = '';
      }
      scrubHashParams(ctx);
    }

    if (ctx && ctx.overview && typeof ctx.overview.dot_enabled === 'boolean') {
      cachedDotEnabled = ctx.overview.dot_enabled;
    }
    const usersPromise = !cachedUsers.length
      ? ctx.api.getQuiet('/users').then((r) => {
        if (r && r.data) {
          if (typeof r.data.dot_enabled === 'boolean') cachedDotEnabled = r.data.dot_enabled;
          if (Array.isArray(r.data.users)) {
            cachedUsers = r.data.users;
            if (ctx.setUsersSnap) ctx.setUsersSnap(cachedUsers);
          }
        }
      })
      : (manual ? (ctx.api.getQuiet('/users').then((r) => {
        if (r && r.data) {
          if (typeof r.data.dot_enabled === 'boolean') cachedDotEnabled = r.data.dot_enabled;
          if (Array.isArray(r.data.users)) {
            cachedUsers = r.data.users;
            if (ctx.setUsersSnap) ctx.setUsersSnap(cachedUsers);
            syncUserSelectOptions(ctx);
          }
        }
      }), Promise.resolve()) : Promise.resolve());

    if (activeView === 'sites') {
      const [topRes] = await Promise.all([
        ctx.api.getQuiet(buildTopUrl()),
        usersPromise,
      ]);
      cachedTop = (topRes && topRes.data) || { domains: [], blocked_domains: [], clients: [] };
      return { view: 'sites', top: cachedTop };
    }

    if (activeView === 'diag') {
      const [logsRes, svcRes] = await Promise.all([
        ctx.api.getQuiet('/logs/status'),
        ctx.api.get('/service'),
      ]);
      cachedDiag = {
        logs: (logsRes && logsRes.data) || { query_log: 'off', budget_report: '', recent_queries: [] },
        service: (svcRes && svcRes.data) || {},
      };
      return { view: 'diag', diag: cachedDiag };
    }

    // Default 'feed' view: fast query log + storage status only (no systemctl/journalctl overhead!)
    const [qRes, storRes] = await Promise.all([
      ctx.api.getQuiet(buildQueriesUrl(0)),
      ctx.api.getQuiet('/logs/storage'),
      usersPromise,
    ]);
    const queries = (qRes && qRes.data) || { items: [], next_before_id: 0, has_more: false, seq: 0 };
    cachedStorage = (storRes && storRes.data) || cachedStorage || {};
    if (queries.seq) live.noteSeq(queries.seq);
    return {
      view: 'feed',
      queries,
      storage: cachedStorage,
    };
  },

  render(host, payload, ctx) {
    cleanupLive();
    activeHost = host;
    if (ctx && Array.isArray(ctx.users)) {
      cachedUsers = ctx.users;
    }
    host.innerHTML = '';

    const switcher = el('div', { class: 'gx-loghead' },
      U.seg([
        {
          label: t('ui_log_tab_feed'),
          icon: 'eye',
          on: activeView === 'feed',
          pick: () => {
            if (activeView === 'feed') return;
            activeView = 'feed';
            ctx.refresh();
          },
        },
        {
          label: t('ui_log_tab_sites'),
          icon: 'chart-column',
          on: activeView === 'sites',
          pick: () => {
            if (activeView === 'sites') return;
            activeView = 'sites';
            cleanupLive();
            live.stop();
            ctx.refresh();
          },
        },
        {
          label: t('ui_log_tab_diag'),
          icon: 'stethoscope',
          on: activeView === 'diag',
          pick: () => {
            if (activeView === 'diag') return;
            activeView = 'diag';
            cleanupLive();
            live.stop();
            ctx.refresh();
          },
        },
      ], { tabs: true, wrap: true }));

    host.append(switcher);

    if (activeView === 'sites') {
      live.stop();
      renderSitesView(host, payload, ctx);
    } else if (activeView === 'diag') {
      live.stop();
      renderDiagView(host, payload, ctx);
    } else {
      renderFeedView(host, payload, ctx);
    }
  },
};
