// Shared Server-Sent Events (SSE) live stream client for goDNS Pro Query Explorer.
// Single EventSource to ./api/logs/stream with exponential backoff, tab-visibility pause/resume,
// sequence tracking (since_seq), and zero-thrash 1s relative clock updates.

import { BASE } from './api.js';
import { t } from './i18n.js';

const BACKOFF = [1000, 2000, 5000, 10000];

let es = null;
let retryTimer = null;
let retryIdx = 0;
let wanted = false;
let connected = false;
let lastSeq = 0;
let liveEnabled = true;
let stats = { seq: 0, qps: 0, total_1m: 0, blocked_1m: 0, cached_1m: 0 };

const listeners = new Set();

function emit(ev) {
  Array.from(listeners).forEach((fn) => {
    try {
      fn(ev);
    } catch (err) {
      // Keep other subscribers healthy if one throws
    }
  });
}

function clearRetry() {
  if (retryTimer) {
    clearTimeout(retryTimer);
    retryTimer = null;
  }
}

function closeStream() {
  clearRetry();
  if (es) {
    try {
      es.close();
    } catch (err) {
      // ignore close errors
    }
    es = null;
  }
  connected = false;
}

function parseJson(raw) {
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (err) {
    return null;
  }
}

function updateStats(nextStats, seqHint) {
  if (nextStats && typeof nextStats === 'object') {
    stats = {
      seq: Number(nextStats.seq) || lastSeq,
      qps: Number(nextStats.qps) || 0,
      total_1m: Number(nextStats.total_1m) || 0,
      blocked_1m: Number(nextStats.blocked_1m) || 0,
      cached_1m: Number(nextStats.cached_1m) || 0,
    };
  }
  const s = Number(seqHint);
  if (Number.isFinite(s) && s > lastSeq) {
    lastSeq = s;
    stats.seq = Math.max(stats.seq || 0, lastSeq);
  }
}

function scheduleReconnect() {
  if (!wanted || (typeof document !== 'undefined' && document.hidden) || retryTimer) return;
  const delay = BACKOFF[Math.min(retryIdx, BACKOFF.length - 1)];
  retryIdx = Math.min(retryIdx + 1, BACKOFF.length - 1);
  retryTimer = setTimeout(() => {
    retryTimer = null;
    connect();
  }, delay);
}

function connect() {
  if (!wanted) return;
  if (typeof document !== 'undefined' && document.hidden) return;
  if (typeof EventSource === 'undefined') return;

  closeStream();

  const qs = lastSeq > 0 ? `?since_seq=${encodeURIComponent(String(lastSeq))}` : '';
  let src;
  try {
    src = new EventSource(`${BASE}/logs/stream${qs}`);
  } catch (err) {
    scheduleReconnect();
    return;
  }
  es = src;

  src.addEventListener('open', () => {
    if (es !== src) return;
    retryIdx = 0;
    connected = true;
    emit({
      type: 'status',
      connected: true,
      seq: lastSeq,
      stats: { ...stats },
      live_enabled: liveEnabled,
    });
  });

  src.addEventListener('hello', (ev) => {
    if (es !== src) return;
    const d = parseJson(ev.data) || {};
    retryIdx = 0;
    connected = true;
    if (typeof d.live_enabled === 'boolean') liveEnabled = d.live_enabled;
    updateStats(d.stats, d.seq ?? ev.lastEventId);
    emit({
      type: 'hello',
      seq: lastSeq,
      resync: Boolean(d.resync),
      stats: { ...stats },
      live_enabled: liveEnabled,
      storage: d.storage || null,
    });
    if (Array.isArray(d.missed) && d.missed.length) {
      let maxId = lastSeq;
      for (let i = 0; i < d.missed.length; i += 1) {
        const rid = Number(d.missed[i] && d.missed[i].id);
        if (Number.isFinite(rid) && rid > maxId) maxId = rid;
      }
      if (maxId > lastSeq) lastSeq = maxId;
      emit({
        type: 'queries',
        items: d.missed,
        seq: lastSeq,
        stats: { ...stats },
        replay: true,
      });
    }
  });

  src.addEventListener('queries', (ev) => {
    if (es !== src) return;
    const d = parseJson(ev.data) || {};
    const items = Array.isArray(d.items) ? d.items : [];
    retryIdx = 0;
    connected = true;
    let maxId = Number(d.seq ?? ev.lastEventId) || 0;
    for (let i = 0; i < items.length; i += 1) {
      const rid = Number(items[i] && items[i].id);
      if (Number.isFinite(rid) && rid > maxId) maxId = rid;
    }
    updateStats(d.stats, maxId);
    emit({
      type: 'queries',
      items,
      seq: lastSeq,
      stats: { ...stats },
    });
  });

  src.addEventListener('resync', (ev) => {
    if (es !== src) return;
    const d = parseJson(ev.data) || {};
    updateStats(d.stats, d.seq ?? ev.lastEventId);
    emit({
      type: 'resync',
      seq: lastSeq,
      stats: { ...stats },
    });
  });

  src.onerror = () => {
    if (es !== src) return;
    closeStream();
    emit({
      type: 'status',
      connected: false,
      seq: lastSeq,
      stats: { ...stats },
      live_enabled: liveEnabled,
    });
    scheduleReconnect();
  };
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      if (es || retryTimer) {
        closeStream();
        emit({
          type: 'status',
          connected: false,
          hidden: true,
          seq: lastSeq,
          stats: { ...stats },
          live_enabled: liveEnabled,
        });
      }
    } else if (wanted && !es) {
      retryIdx = 0;
      connect();
    }
  });
}

export function start() {
  wanted = true;
  retryIdx = 0;
  if (!es && !(typeof document !== 'undefined' && document.hidden)) {
    connect();
  }
}

export function stop() {
  wanted = false;
  closeStream();
  emit({
    type: 'status',
    connected: false,
    seq: lastSeq,
    stats: { ...stats },
    live_enabled: liveEnabled,
  });
}

export function subscribe(fn) {
  if (typeof fn !== 'function') return () => {};
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function getState() {
  return {
    connected,
    wanted,
    seq: lastSeq,
    live_enabled: liveEnabled,
    stats: { ...stats },
  };
}

export function noteSeq(seq) {
  const n = Number(seq);
  if (Number.isFinite(n) && n > lastSeq) {
    lastSeq = n;
    stats.seq = Math.max(stats.seq || 0, lastSeq);
  }
}

export function resetSeq() {
  lastSeq = 0;
  stats = { seq: 0, qps: 0, total_1m: 0, blocked_1m: 0, cached_1m: 0 };
}

export function formatAgeMs(tsMs, nowMs = Date.now()) {
  const ts = Number(tsMs);
  if (!Number.isFinite(ts) || ts <= 0) return '—';
  const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  if (diffSec < 3) return t('ui_log_age_now');
  if (diffSec < 60) return `${diffSec} ${t('ui_unit_sec')}`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} ${t('ui_unit_min')}`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} ${t('ui_unit_hour')}`;
  return `${Math.floor(diffSec / 86400)} ${t('ui_unit_day')}`;
}

export function tickClocks(root) {
  const scope = root || (typeof document !== 'undefined' ? document : null);
  if (!scope || typeof scope.querySelectorAll !== 'function') return;
  const now = Date.now();
  const nodes = scope.querySelectorAll('[data-ago-ts]');
  for (let i = 0; i < nodes.length; i += 1) {
    const node = nodes[i];
    const ts = Number(node.dataset.agoTs);
    if (!Number.isFinite(ts) || ts <= 0) continue;
    const nextText = formatAgeMs(ts, now);
    if (node.textContent !== nextText) {
      node.textContent = nextText;
    }
  }
}
