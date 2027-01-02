// HTTP API client & async job poller for goDNS pro web panel.
// Relative BASE ensures requests work both on localhost (/) and under the secret HTTPS path (/<webui_path>/).

import { t, getLang } from './i18n.js';
import { getTgInitData } from './tg-webapp.js';

export const ROOT_PATH = location.pathname.replace(/\/[^/]*$/, '').replace(/\/$/, '');
export const BASE = ROOT_PATH + '/api';

const TOKEN_KEY = 'godns-web-token';
let tunnelToken = '';
try {
  const fromUrl = (new URLSearchParams(location.search).get('token') || '').trim();
  if (fromUrl) {
    sessionStorage.setItem(TOKEN_KEY, fromUrl);
    const cleanUrl = new URL(location.href);
    cleanUrl.searchParams.delete('token');
    history.replaceState(null, '', cleanUrl.pathname + (cleanUrl.search || '') + (cleanUrl.hash || ''));
  }
  tunnelToken = sessionStorage.getItem(TOKEN_KEY) || '';
} catch (e) {
  // Private browsing without sessionStorage
}

export const hasTunnelToken = () => Boolean(tunnelToken);
export const isLoopbackHost = () => ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(location.hostname);

// Live #progress HUD state for long mutations and /api/jobs/<jid> background jobs
let busyDepth = 0;
let inFlightCount = 0;
let busyStarted = 0;
let busyTimer = null;
let busyDelay = null;
let busyTitleText = '';
let busyHintText = '';
const mutationListeners = new Set();

function syncApiBusy() {
  if (typeof document !== 'undefined' && document.documentElement) {
    document.documentElement.dataset.apiBusy = (inFlightCount > 0 || busyDepth > 0) ? '1' : '0';
  }
}

export function onMutation(fn) {
  if (typeof fn !== 'function') return () => {};
  mutationListeners.add(fn);
  return () => { mutationListeners.delete(fn); };
}

function fmtClock(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function paintProgress() {
  const box = document.getElementById('progress');
  if (!box) return;
  box.innerHTML = '';
  const spin = document.createElement('span');
  spin.className = 'gx-spin';
  spin.setAttribute('aria-hidden', 'true');

  const body = document.createElement('div');
  body.className = 'gx-busy__b';
  const titleEl = document.createElement('div');
  titleEl.className = 'gx-busy__t';
  titleEl.textContent = busyTitleText || t('ui_lib_job_running');
  const hintEl = document.createElement('div');
  hintEl.className = 'gx-busy__h';
  hintEl.textContent = busyHintText || t('ui_busy_wait_hint');
  body.append(titleEl, hintEl);

  const clockEl = document.createElement('span');
  clockEl.className = 'gx-busy__c';
  clockEl.id = 'progressClock';
  clockEl.textContent = fmtClock((Date.now() - busyStarted) / 1000);

  box.append(spin, body, clockEl);
  box.hidden = false;
}

function tickProgressClock() {
  const clockEl = document.getElementById('progressClock');
  if (clockEl) clockEl.textContent = fmtClock((Date.now() - busyStarted) / 1000);
}

export function beginBusy(label, hint = '', immediate = false, delayMs = null) {
  busyDepth += 1;
  busyTitleText = label || t('ui_lib_job_running');
  busyHintText = hint || t('ui_busy_wait_hint');
  syncApiBusy();
  if (busyDepth === 1) {
    busyStarted = Date.now();
    clearTimeout(busyDelay);
    if (immediate) {
      paintProgress();
      clearInterval(busyTimer);
      busyTimer = setInterval(tickProgressClock, 1000);
    } else {
      const waitMs = (typeof delayMs === 'number' && Number.isFinite(delayMs))
        ? Math.max(0, delayMs)
        : (label ? 120 : 300);
      busyDelay = setTimeout(() => {
        paintProgress();
        clearInterval(busyTimer);
        busyTimer = setInterval(tickProgressClock, 1000);
      }, waitMs);
    }
  } else {
    const box = document.getElementById('progress');
    if (box && !box.hidden) paintProgress();
  }
}

export function updateBusy(hint) {
  busyHintText = hint || busyHintText;
  const box = document.getElementById('progress');
  if (box && !box.hidden) {
    const h = box.querySelector('.gx-busy__h');
    if (h) h.textContent = busyHintText;
  }
}

export function endBusy() {
  busyDepth = Math.max(0, busyDepth - 1);
  syncApiBusy();
  if (busyDepth > 0) return;
  clearTimeout(busyDelay);
  clearInterval(busyTimer);
  busyTimer = null;
  const box = document.getElementById('progress');
  if (box) box.hidden = true;
}

export const isBusy = () => busyDepth > 0;

async function req(method, path, body, opts = {}) {
  const initData = getTgInitData();
  const headers = {
    Accept: 'application/json',
    'X-GoDNS-Lang': getLang(),
    ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    ...(method !== 'GET' ? { 'X-GoDNS-Admin': '1' } : {}),
    ...(tunnelToken ? { 'X-GoDNS-Token': tunnelToken } : {}),
    ...(initData ? { 'X-Telegram-Init-Data': initData } : {}),
  };

  const showBusy = Boolean(opts.busy);
  const explicitLabel = typeof opts.busy === 'string' ? opts.busy.trim() : '';
  inFlightCount += 1;
  if (showBusy) {
    beginBusy(
      explicitLabel || t('ui_lib_job_running'),
      opts.busyHint || '',
      false,
      explicitLabel ? 120 : 300,
    );
  } else {
    syncApiBusy();
  }

  let r;
  try {
    try {
      r = await fetch(BASE + path, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        credentials: 'same-origin',
      });
    } catch (e) {
      const err = new Error(t('ui_err_offline'));
      err.offline = true;
      throw err;
    }

    if (r.status === 401 && !opts.noReloadOn401) {
      setTimeout(() => location.reload(), 700);
      const err = new Error(t('ui_err_relogin'));
      err.status = 401;
      throw err;
    }

    const txt = await r.text();
    let data = null;
    try { data = txt ? JSON.parse(txt) : null; } catch (e) { data = null; }

    if (r.status === 403) {
      const err = new Error((data && data.error) || t('ui_err_forbidden'));
      err.status = 403;
      throw err;
    }

    if (!r.ok || (data && data.ok === false)) {
      let msg = (data && (data.detail || data.error)) || t('ui_err_http', r.status);
      const out = data && data.data && typeof data.data.output === 'string' ? data.data.output : '';
      const why = out.split('\n').map((s) => s.trim()).filter(Boolean).pop();
      if (why && !msg.includes(why)) msg = `${msg} — ${why}`;
      const err = new Error(msg);
      err.status = r.status;
      err.output = out;
      if (data) err.data = data;
      throw err;
    }

    if (data === null && txt) {
      throw new Error(t('ui_err_notjson'));
    }
    if (method !== 'GET' && method !== 'HEAD') {
      Array.from(mutationListeners).forEach((fn) => {
        try { fn(path, method); } catch (e) { /* ignore listener errors */ }
      });
    }
    return data || { ok: true, data: {} };
  } finally {
    inFlightCount = Math.max(0, inFlightCount - 1);
    if (showBusy) endBusy();
    else syncApiBusy();
  }
}

export const get = (path, opts) => req('GET', path, undefined, opts);
export const getQuiet = (path, opts) => req('GET', path, undefined, { ...opts, noReloadOn401: true }).catch(() => null);
export const post = (path, body, opts) => req('POST', path, body || {}, opts);

// Poll an async background job (/api/jobs/<jid>) while keeping the top #progress banner updated.
export async function pollJob(jid, opts = {}) {
  const label = opts.label || t('ui_lib_job_running');
  beginBusy(label, opts.hint || t('ui_busy_wait_hint'), true);
  try {
    for (let i = 0; i < 600; i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 1250));
      const res = await get(`/jobs/${encodeURIComponent(jid)}`);
      const d = (res && res.data) || {};
      if (d.output) {
        const lastLine = d.output.split('\n').map((s) => s.trim()).filter(Boolean).pop();
        if (lastLine) updateBusy(lastLine);
      }
      if (opts.onTick) opts.onTick(d);
      if (d.state === 'done' || d.state === 'failed') return d;
    }
    throw new Error(t('ui_lib_job_timeout'));
  } finally {
    endBusy();
  }
}

// Execute a POST endpoint that either starts an async job ({ data: { job: "<jid>" } })
// or finishes synchronously ({ data: { output: "..." } }).
export async function runJob(startPath, body = {}, opts = {}) {
  const label = opts.label || t('ui_lib_job_running');
  beginBusy(label, opts.hint || t('ui_busy_wait_hint'), true);
  try {
    const started = await post(startPath, body);
    const payload = (started && started.data) || {};
    if (payload.job) {
      return await pollJob(payload.job, opts);
    }
    return { state: 'done', output: payload.output || '', data: payload };
  } finally {
    endBusy();
  }
}
