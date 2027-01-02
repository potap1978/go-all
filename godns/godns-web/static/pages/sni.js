// SNI Proxy & Cloudflare WARP page (#sni) for goDNS pro v1.3.7.
// Features: live SSE status & windowed traffic hero, all 8 curated service presets with
// Preset Domains Inspector Drawer and selective per-preset WARP pills, Authorized Devices
// with user filter chips + search + CGNAT (/24) grouping + inactive pruning wrapped in U.fogBox,
// Custom Domains + Default Compatibility Exclusions + External HTTPS Domain Lists,
// Access Security & Egress Route (WARP card hidden in pure Direct mode),
// standalone Route Tester card, and floating sticky .gx-savebar.

import { t, getLang } from '../i18n.js';
import {
  el, icon, U, toast, openDialog, openSheet, copyText, fmtNum, fmtShort, fmtBytes, humanDate,
} from '../ui.js';
import * as live from '../live.js';

let sniDraft = null;
let sniDirty = false;
let sniTestDomain = '';
let sniTestResult = null;
let sniDomainsOpen = false;
let sniSecurityOpen = false;
let warpPlusKeyDraft = '';
let warpFeedback = null;
let warpJobLogLine = '';
let warpActionBusy = false;

let sniGeoResult = null;
let sniGeoBusy = false;
let sniGeoAutoChecked = false;

let devUserFilter = 'all';
let devSearchQuery = '';
let devGroupCgnat = false;
let devGroupCgnatTouched = false;
const expandedCgnatGroups = new Set();

let activeSavebarEl = null;
let unsubSniLive = null;
let sniClockTimer = null;
let devSearchTimer = null;
let activeSniHost = null;
let sniLiveState = null;

const WARP_PLUS_KEY_RE = /^(?:[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}|[A-Za-z0-9]{8}-[A-Za-z0-9]{8}-[A-Za-z0-9]{8})$/;

const SNI_WIN_KEY = 'godns-sni-win';
const SNI_WINDOWS = ['1h', '24h', '7d', '30d'];
let sniWindow = (() => {
  try {
    const v = sessionStorage.getItem(SNI_WIN_KEY);
    return SNI_WINDOWS.includes(v) ? v : '24h';
  } catch (e) {
    return '24h';
  }
})();

const SNI_PRESET_META = {
  gemini: { icon: 'globe', titleKey: 'ui_sni_pr_gemini' },
  openai: { icon: 'paper-plane', titleKey: 'ui_sni_pr_openai' },
  claude: { icon: 'shield-check', titleKey: 'ui_sni_pr_claude' },
  dev_ai: { icon: 'code', titleKey: 'ui_sni_pr_dev_ai' },
  dev_vendors: { icon: 'server', titleKey: 'ui_sni_pr_dev_vendors' },
  media_work: { icon: 'display', titleKey: 'ui_sni_pr_media_work' },
  games: { icon: 'dice', titleKey: 'ui_sni_pr_games' },
  streaming: { icon: 'play', titleKey: 'ui_sni_pr_streaming' },
};

const CUSTOM_BLOCK_ICONS = ['globe', 'code', 'play', 'dice', 'server', 'shield-check', 'display', 'paper-plane'];
const CUSTOM_BLOCK_PICKER_ICONS = ['globe', 'code', 'play', 'dice', 'server', 'shield-check'];
const CUSTOM_BLOCK_ID_RE = /^cb_[a-z0-9][a-z0-9_-]{0,39}$/;
const MAX_CUSTOM_BLOCKS = 32;
const MAX_CUSTOM_BLOCK_DOMAINS = 500;
const CYR_TRANSLIT = {
  а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z',
  и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r',
  с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'shch',
  ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya',
};

const DEFAULT_EXT_CATALOG = [
  {
    id: 'itdog_geoblock',
    name: 'itdoginfo — Geoblock',
    url: 'https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Categories/geoblock.lst',
  },
];

const SNI_FORBIDDEN_TLDS = new Set([
  'localhost', 'local', 'internal', 'invalid', 'arpa', 'lan', 'home', 'corp', 'intranet', 'onion',
]);
const SNI_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

function removeSavebar() {
  if (activeSavebarEl && activeSavebarEl.parentNode) {
    activeSavebarEl.remove();
  }
  activeSavebarEl = null;
}

let sniVisHandler = null;

function cleanupSniLive(releaseBus = false) {
  if (unsubSniLive) {
    unsubSniLive();
    unsubSniLive = null;
  }
  if (sniVisHandler) {
    document.removeEventListener('visibilitychange', sniVisHandler);
    sniVisHandler = null;
  }
  if (sniClockTimer) {
    clearInterval(sniClockTimer);
    sniClockTimer = null;
  }
  if (devSearchTimer) {
    clearTimeout(devSearchTimer);
    devSearchTimer = null;
  }
  sniLiveState = null;
  if (releaseBus) {
    live.release('sni');
  }
}

function isValidWarpPlusKey(raw) {
  const s = String(raw || '').trim();
  return Boolean(s && WARP_PLUS_KEY_RE.test(s));
}

function warpReasonFeedback(reason, fallbackMsg = '') {
  const r = String(reason || '').trim().toLowerCase();
  if (r === 'ok') return { tone: 'success', text: t('ui_sni_warp_rsn_ok') };
  if (r === 'bad-format') return { tone: 'danger', text: t('ui_sni_warp_rsn_bad_format') };
  if (r === 'device-limit-1056') return { tone: 'warning', text: t('ui_sni_warp_rsn_1056') };
  if (r === 'key-free') return { tone: 'warning', text: t('ui_sni_warp_rsn_key_free') };
  if (r === 'rejected') return { tone: 'danger', text: t('ui_sni_warp_rsn_rejected') };
  if (r === 'unverifiable') return { tone: 'warning', text: t('ui_sni_warp_rsn_unverifiable') };
  if (r === 'proxy-mode-failed') return { tone: 'danger', text: t('ui_sni_warp_rsn_proxy_failed') };
  return { tone: 'danger', text: fallbackMsg || r || t('ui_err_http', 502) };
}

function warpStatusBadge(w) {
  const tier = String((w && w.tier) || 'off').toLowerCase();
  if (w && w.connected) {
    if (tier === 'plus') return U.chip(t('ui_sni_warp_st_plus'), 'success', { tiny: true });
    return U.chip(t('ui_sni_warp_st_free'), 'accent', { tiny: true });
  }
  if (w && w.installed) {
    return U.chip(t('ui_sni_warp_st_off'), 'warning', { tiny: true });
  }
  return U.chip(t('ui_sni_warp_st_not_inst'), 'default', { tiny: true, nodot: true });
}

function buildInlineSwitch(checked, ariaLabel, onToggle, disabled = false) {
  const btn = el('button', {
    type: 'button',
    role: 'switch',
    class: 'gx-usr-sw',
    'aria-checked': String(Boolean(checked)),
    'aria-label': ariaLabel || 'SNI Proxy',
    disabled: disabled ? true : null,
    onclick: (ev) => {
      ev.stopPropagation();
      if (btn.disabled) return;
      onToggle(btn);
    },
  }, el('span', { class: 'gx-usr-sw__track', 'aria-hidden': 'true' }));
  return btn;
}

function sniWinLabel(win) {
  if (win === '1h') return t('ui_win_1h_s');
  if (win === '7d') return t('ui_win_7d_s');
  if (win === '30d') return t('ui_win_30d_s');
  return t('ui_win_24h_s');
}

function normalizeSniRule(raw) {
  let norm = String(raw || '').trim().toLowerCase();
  if (!norm) return '';
  if (norm.startsWith('full:')) {
    let h = norm.slice(5).trim();
    if (h.endsWith('.') && !h.endsWith('..')) h = h.slice(0, -1);
    return `full:${h}`;
  }
  if (norm.endsWith('.') && !norm.endsWith('..')) norm = norm.slice(0, -1);
  return norm;
}

function parseRuleEntry(raw) {
  const rule = normalizeSniRule(raw);
  const exact = rule.startsWith('full:');
  const host = exact ? rule.slice(5) : rule;
  return { rule, exact, host };
}

function isValidSniRule(raw) {
  const s = String(raw || '').trim().toLowerCase();
  if (!s || s.length > 258) return false;
  if (/[\x00-\x20\x7f]/.test(s)) return false;
  let host = s;
  if (s.startsWith('full:')) {
    host = s.slice(5);
    if (!host || host.includes(':')) return false;
  } else if (s.includes(':')) {
    return false;
  }
  if (host.endsWith('.') && !host.endsWith('..')) host = host.slice(0, -1);
  if (!host || host.length > 253 || !host.includes('.') || host.startsWith('.') || host.endsWith('.') || host.includes('..')) {
    return false;
  }
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(host)) return false;
  const labels = host.split('.');
  if (labels.length < 2) return false;
  const tld = labels[labels.length - 1];
  if (/^\d+$/.test(tld) || SNI_FORBIDDEN_TLDS.has(tld)) return false;
  return labels.every((lbl) => SNI_LABEL_RE.test(lbl));
}

function parseSniLines(rawText) {
  const items = [];
  const seen = new Set();
  String(rawText || '').split(/[\r\n,]+/).forEach((part) => {
    const clean = part.trim();
    if (!clean || clean.startsWith('#')) return;
    const norm = normalizeSniRule(clean);
    if (norm && !seen.has(norm)) {
      seen.add(norm);
      items.push(norm);
    }
  });
  return items;
}

function isValidCidrClient(raw) {
  const s = String(raw || '').trim();
  if (!s || /[\x00-\x20\x7f]/.test(s)) return false;
  const slash = s.indexOf('/');
  const ip = slash >= 0 ? s.slice(0, slash) : s;
  const pfxRaw = slash >= 0 ? s.slice(slash + 1) : '';
  if (slash >= 0 && !/^\d{1,3}$/.test(pfxRaw)) return false;
  if (ip.includes(':')) {
    if (!/^[0-9a-fA-F:]+$/.test(ip)) return false;
    const pfx = slash >= 0 ? Number(pfxRaw) : 128;
    if (ip === '::1') return pfx === 128;
    if (/^f[cd][0-9a-f]{0,2}:/i.test(ip)) return pfx >= 7 && pfx <= 128;
    return pfx >= 32 && pfx <= 128;
  }
  const parts = ip.split('.');
  if (parts.length !== 4 || !parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255)) return false;
  const pfx = slash >= 0 ? Number(pfxRaw) : 32;
  return pfx >= 8 && pfx <= 32;
}

function isValidSocks5Addr(raw) {
  const s = String(raw || '').trim();
  if (!s || /[\x00-\x20\x7f]/.test(s)) return false;
  let host = '';
  let portStr = '';
  if (s.startsWith('[')) {
    const close = s.indexOf(']:');
    if (close < 2) return false;
    host = s.slice(1, close);
    portStr = s.slice(close + 2);
  } else {
    const idx = s.lastIndexOf(':');
    if (idx < 1) return false;
    host = s.slice(0, idx);
    portStr = s.slice(idx + 1);
  }
  if (!host || !/^\d{1,5}$/.test(portStr)) return false;
  const port = Number(portStr);
  return port >= 1 && port <= 65535;
}

function isValidHttpsUrl(raw) {
  const s = String(raw || '').trim();
  if (!/^https:\/\/[^\s]+$/i.test(s) || s.length > 512) return false;
  try {
    const u = new URL(s);
    return u.protocol === 'https:' && Boolean(u.hostname);
  } catch (e) {
    return false;
  }
}

function hostFromUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    return u.hostname + (u.pathname.length > 36 ? `${u.pathname.slice(0, 34)}…` : u.pathname);
  } catch (e) {
    return String(rawUrl || '');
  }
}

function ipv4Subnet24(rawIp) {
  const clean = String(rawIp || '').trim().split('/')[0];
  const m = clean.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
  if (!m) return null;
  if (Number(m[1]) > 255 || Number(m[2]) > 255 || Number(m[3]) > 255 || Number(m[4]) > 255) return null;
  return `${m[1]}.${m[2]}.${m[3]}.0/24`;
}

function normalizeExtLists(raw) {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((it) => it && typeof it === 'object' && String(it.url || '').trim())
    .map((it, idx) => ({
      id: String(it.id || `ext_${idx}`),
      name: String(it.name || hostFromUrl(it.url)),
      url: String(it.url || '').trim(),
      enabled: it.enabled !== false,
      rules_count: Number(it.rules_count) || 0,
      synced_at: it.synced_at || null,
      last_error: String(it.last_error || ''),
    }));
}

function extListsSig(list) {
  return normalizeExtLists(list)
    .map((it) => `${it.id}|${it.name}|${it.url}|${it.enabled ? '1' : '0'}`)
    .sort()
    .join('\n');
}

function normalizeCustomBlocks(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  const seen = new Set();
  raw.forEach((it) => {
    if (!it || typeof it !== 'object') return;
    const id = String(it.id || '').trim().toLowerCase();
    if (!id || seen.has(id) || !CUSTOM_BLOCK_ID_RE.test(id)) return;
    seen.add(id);
    const ico = String(it.icon || 'globe').trim();
    const doms = parseSniLines(Array.isArray(it.domains) ? it.domains.join('\n') : '');
    out.push({
      id,
      name: String(it.name || id).trim().slice(0, 48),
      icon: CUSTOM_BLOCK_ICONS.includes(ico) ? ico : 'globe',
      enabled: it.enabled !== false,
      domains: doms,
    });
  });
  return out;
}

function customBlocksSig(list) {
  return normalizeCustomBlocks(list)
    .map((b) => `${b.id}|${b.name}|${b.icon}|${b.enabled ? '1' : '0'}|${b.domains.join(',')}`)
    .join('\n');
}

function generateCustomBlockId(name, usedIds) {
  const lower = String(name || '').trim().toLowerCase();
  let translit = '';
  for (let i = 0; i < lower.length; i += 1) {
    const ch = lower[i];
    translit += Object.prototype.hasOwnProperty.call(CYR_TRANSLIT, ch) ? CYR_TRANSLIT[ch] : ch;
  }
  let slug = translit
    .replace(/[^a-z0-9_-]+/g, '_')
    .replace(/[_-]{2,}/g, '_')
    .replace(/^[_-]+|[_-]+$/g, '')
    .slice(0, 34);
  if (!slug || !/^[a-z0-9]/.test(slug)) {
    slug = Date.now().toString(36);
  }
  let cand = `cb_${slug}`.slice(0, 43);
  if (!usedIds.has(cand) && CUSTOM_BLOCK_ID_RE.test(cand)) return cand;
  for (let n = 2; n < 1000; n += 1) {
    const sfx = `_${n}`;
    cand = `cb_${slug.slice(0, 40 - sfx.length)}${sfx}`;
    if (!usedIds.has(cand) && CUSTOM_BLOCK_ID_RE.test(cand)) return cand;
  }
  return `cb_${Date.now().toString(36)}`;
}

function makeSniDraft(sni) {
  const src = sni || {};
  const enabledPresets = Array.isArray(src.presets)
    ? src.presets.filter((p) => p && p.enabled).map((p) => p.id)
    : [];
  return {
    presets: enabledPresets,
    custom_blocks: normalizeCustomBlocks(src.custom_blocks),
    warp_presets: Array.isArray(src.warp_presets) ? [...src.warp_presets] : [],
    warp_domains: Array.isArray(src.warp_domains) ? [...src.warp_domains] : [],
    default_excludes_enabled: src.default_excludes_enabled !== false,
    external_lists: normalizeExtLists(src.external_lists),
    customText: Array.isArray(src.custom_domains) ? src.custom_domains.join('\n') : '',
    excludeText: Array.isArray(src.exclude_domains) ? src.exclude_domains.join('\n') : '',
    acl_mode: src.acl_mode === 'all' ? 'all' : 'authorized',
    auth_ttl_hours: Number(src.auth_ttl_hours) || 24,
    cidrsText: Array.isArray(src.allow_cidrs) ? src.allow_cidrs.join(', ') : '',
    exit_mode: ['direct', 'warp', 'socks5'].includes(src.exit_mode) ? src.exit_mode : 'direct',
    socks5_addr: String(src.socks5_addr || '127.0.0.1:40000'),
    socks5_user: String(src.socks5_user || ''),
    socks5_pass: '',
    socks5_clear_pass: false,
  };
}

function isSniDraftDirty(draft, sni) {
  if (!draft || !sni) return false;
  const base = makeSniDraft(sni);
  const normArr = (arr) => [...(Array.isArray(arr) ? arr : [])].sort().join(',');
  return normArr(draft.presets) !== normArr(base.presets)
    || customBlocksSig(draft.custom_blocks) !== customBlocksSig(base.custom_blocks)
    || normArr(draft.warp_presets) !== normArr(base.warp_presets)
    || normArr(draft.warp_domains) !== normArr(base.warp_domains)
    || Boolean(draft.default_excludes_enabled) !== Boolean(base.default_excludes_enabled)
    || extListsSig(draft.external_lists) !== extListsSig(base.external_lists)
    || parseSniLines(draft.customText).join('\n') !== parseSniLines(base.customText).join('\n')
    || parseSniLines(draft.excludeText).join('\n') !== parseSniLines(base.excludeText).join('\n')
    || draft.acl_mode !== base.acl_mode
    || Number(draft.auth_ttl_hours) !== Number(base.auth_ttl_hours)
    || parseSniLines(draft.cidrsText).join(',') !== parseSniLines(base.cidrsText).join(',')
    || draft.exit_mode !== base.exit_mode
    || String(draft.socks5_addr || '').trim() !== String(base.socks5_addr || '').trim()
    || String(draft.socks5_user || '').trim() !== String(base.socks5_user || '').trim()
    || Boolean(draft.socks5_pass)
    || Boolean(draft.socks5_clear_pass);
}

function getDomainTraffic(entry, activeMap) {
  if (!activeMap || typeof activeMap !== 'object' || !entry || !entry.host) {
    return { conns: 0, bytes_down: 0, bytes_up: 0, total_bytes: 0 };
  }
  const h = entry.host;
  if (entry.exact) {
    const rec = activeMap[h];
    if (!rec || typeof rec !== 'object') return { conns: 0, bytes_down: 0, bytes_up: 0, total_bytes: 0 };
    const down = Number(rec.bytes_down) || 0;
    const up = Number(rec.bytes_up) || 0;
    return { conns: Number(rec.conns) || 0, bytes_down: down, bytes_up: up, total_bytes: down + up };
  }
  let conns = 0;
  let down = 0;
  let up = 0;
  const suffix = `.${h}`;
  Object.entries(activeMap).forEach(([k, rec]) => {
    if (!rec || typeof rec !== 'object') return;
    const kl = String(k || '').toLowerCase();
    if (kl === h || kl.endsWith(suffix)) {
      conns += Number(rec.conns) || 0;
      down += Number(rec.bytes_down) || 0;
      up += Number(rec.bytes_up) || 0;
    }
  });
  return { conns, bytes_down: down, bytes_up: up, total_bytes: down + up };
}

function hasSharedCgnatSubnet(devices) {
  const seen = new Set();
  for (let i = 0; i < devices.length; i += 1) {
    const d = devices[i];
    const sub = ipv4Subnet24(d && (d.ip || d.prefix));
    if (!sub) continue;
    const key = `${(d && d.user_id) || ''}::${sub}`;
    if (seen.has(key)) return true;
    seen.add(key);
  }
  return false;
}

export default {
  unmount() {
    cleanupSniLive(true);
    removeSavebar();
    activeSniHost = null;
  },

  isLiveManaged() {
    return Boolean(sniLiveState && activeSniHost && activeSniHost.childElementCount > 0);
  },

  onSilentData(d) {
    if (!sniLiveState || !d || !d.sni) return;
    sniLiveState.applyStatus(d.sni);
  },

  async load(ctx) {
    const [sniRes, warpRes] = await Promise.all([
      ctx.api.getQuiet('/sni/status'),
      ctx.api.getQuiet('/warp/status'),
    ]);
    const data = {
      sni: (sniRes && sniRes.data) || null,
      warp: (warpRes && warpRes.data) || null,
    };
    if (!sniDirty && data.sni) {
      sniDraft = makeSniDraft(data.sni);
    }
    return data;
  },

  render(host, d, ctx) {
    cleanupSniLive(false);
    removeSavebar();
    activeSniHost = host;
    host.innerHTML = '';

    const sni = (d && d.sni) || null;
    const warpInit = (d && d.warp) || null;

    const rerender = (nextWarp) => {
      if (nextWarp !== undefined && d) d.warp = nextWarp;
      this.render(host, d, ctx);
    };

    if (!sni) {
      host.append(U.empty(
        'plug-connection',
        t('ui_sni_unavail_title'),
        t('ui_sni_unavail_desc'),
        {
          btns: [U.btn(t('ui_btn_retry'), 'tertiary', () => ctx.refresh(), { icon: 'arrow-rotate-right', md: true })],
        },
      ));
      return;
    }

    if (!sniDraft) {
      sniDraft = makeSniDraft(sni);
    }

    const liveSni = { ...sni };
    const presets = Array.isArray(liveSni.presets) ? liveSni.presets : [];
    const serverCustomBlocks = Array.isArray(liveSni.custom_blocks) ? liveSni.custom_blocks : [];
    const eligible = liveSni.eligible !== false;
    const isEnabled = Boolean(liveSni.enabled);
    const isRunning = Boolean(liveSni.running);
    const errSlot = el('div');

    // Track per-preset & per-custom-block live telemetry + active user chips + authorized devices refs
    const presetRefs = new Map();
    const presetDataMap = new Map(presets.map((p) => [p.id, { ...p }]));
    serverCustomBlocks.forEach((cb) => {
      if (cb && cb.id) presetDataMap.set(cb.id, { ...cb, custom: true });
    });
    (Array.isArray(sniDraft.custom_blocks) ? sniDraft.custom_blocks : []).forEach((cb) => {
      if (!cb || !cb.id) return;
      const prev = presetDataMap.get(cb.id) || {};
      presetDataMap.set(cb.id, {
        ...prev,
        ...cb,
        custom: true,
        domain_count: Array.isArray(cb.domains) ? cb.domains.length : 0,
        domains_sample: Array.isArray(cb.domains) ? cb.domains.slice(0, 5) : [],
      });
    });
    const inFlightUsers = new Set();
    const inFlightPrefixes = new Set();
    let usersAccessList = Array.isArray(liveSni.users_access) ? [...liveSni.users_access] : [];
    let authDevicesList = Array.isArray(liveSni.authorized_devices) ? [...liveSni.authorized_devices] : [];

    if (!devGroupCgnatTouched && authDevicesList.length > 6 && hasSharedCgnatSubnet(authDevicesList)) {
      devGroupCgnat = true;
    }

    // WARP state initialized early so per-preset WARP pills & WARP card stay in lockstep
    let warpData = warpInit ? { ...warpInit } : {
      ok: true,
      installed: Boolean(sni.warp_detected),
      gowarp_cli: false,
      gowarp_managed: false,
      gh_token_available: false,
      gh_token_source: '',
      service_active: Boolean(sni.warp_detected),
      connected: Boolean(sni.warp_detected),
      tier: sni.warp_detected ? 'on' : 'off',
      socks_port: Number(sni.warp_port) || 40000,
      egress_ip: '',
      rtt_ms: null,
      masked_key: '',
      last_reason: '',
    };

    const shouldShowWarpCard = () => sniDraft.exit_mode === 'warp'
      || (sniDraft.exit_mode === 'direct' && Array.isArray(sniDraft.warp_presets) && sniDraft.warp_presets.length > 0);

    const getHeroTrafficForWin = (stObj, win) => {
      const wMap = (stObj && stObj.windows) || {};
      const w = wMap[win];
      if (w) {
        return {
          down: Number(w.bytes_down) || 0,
          up: Number(w.bytes_up) || 0,
          conns: Number(w.conns) || 0,
        };
      }
      return {
        down: Number(stObj && stObj.bytes_down) || 0,
        up: Number(stObj && stObj.bytes_up) || 0,
        conns: Number(stObj && stObj.conns_total) || 0,
      };
    };

    const getPresetWindowStats = (pObj, win) => {
      const wMap = (pObj && pObj.windows) || {};
      const w = wMap[win];
      if (w) {
        const down = Number(w.bytes_down) || 0;
        const up = Number(w.bytes_up) || 0;
        const conns = Number(w.conns) || 0;
        const bytesTotal = Number(w.bytes_total) || (down + up);
        let users = [];
        if (Array.isArray(w.users)) {
          users = (bytesTotal === 0 && conns === 0)
            ? w.users.filter((u) => u && u.active)
            : w.users;
        } else if (bytesTotal > 0 || conns > 0) {
          users = Array.isArray(pObj && pObj.users) ? pObj.users : [];
        }
        return { down, up, conns, users };
      }
      return {
        down: Number(pObj && pObj.bytes_down) || 0,
        up: Number(pObj && pObj.bytes_up) || 0,
        conns: Number(pObj && pObj.conns) || 0,
        users: Array.isArray(pObj && pObj.users) ? pObj.users : [],
      };
    };

    const buildExtListsPayload = () => normalizeExtLists(sniDraft.external_lists).map((it) => ({
      id: it.id,
      name: it.name,
      url: it.url,
      enabled: it.enabled !== false,
    }));

    const buildCustomBlocksPayload = (rawList = sniDraft.custom_blocks) => {
      const list = Array.isArray(rawList) ? rawList : [];
      if (list.length > MAX_CUSTOM_BLOCKS) {
        return { error: t('ui_sni_cb_max_err', String(MAX_CUSTOM_BLOCKS)) };
      }
      const seen = new Set();
      const blocks = [];
      for (let i = 0; i < list.length; i += 1) {
        const b = list[i] || {};
        const id = String(b.id || '').trim().toLowerCase();
        if (!CUSTOM_BLOCK_ID_RE.test(id) || seen.has(id)) {
          return { error: t('ui_sni_cb_err_name') };
        }
        seen.add(id);
        const name = String(b.name || '').trim();
        if (!name || name.length > 48 || /[\x00-\x1f\x7f]/.test(name)) {
          return { error: t('ui_sni_cb_err_name') };
        }
        const doms = parseSniLines(Array.isArray(b.domains) ? b.domains.join('\n') : '');
        if (!doms.length) {
          return { error: t('ui_sni_cb_err_doms_empty') };
        }
        if (doms.length > MAX_CUSTOM_BLOCK_DOMAINS) {
          return { error: t('ui_sni_cb_err_doms_max', String(MAX_CUSTOM_BLOCK_DOMAINS)) };
        }
        const badDoms = doms.filter((x) => !isValidSniRule(x));
        if (badDoms.length) {
          return { error: t('ui_sni_bad_domains', badDoms.slice(0, 3).join(', ')) };
        }
        const ico = CUSTOM_BLOCK_ICONS.includes(b.icon) ? b.icon : 'globe';
        blocks.push({
          id,
          name,
          icon: ico,
          enabled: b.enabled !== false,
          domains: doms,
        });
      }
      return { blocks };
    };

    const buildPayload = (enabledOverride) => {
      const customDomains = parseSniLines(sniDraft.customText);
      const excludeDomains = parseSniLines(sniDraft.excludeText);
      const allowCidrs = parseSniLines(sniDraft.cidrsText);
      const badCustom = customDomains.filter((x) => !isValidSniRule(x));
      const badExclude = excludeDomains.filter((x) => !isValidSniRule(x));
      const badDomains = [...badCustom, ...badExclude];
      if (badDomains.length) {
        return { error: t('ui_sni_bad_domains', badDomains.slice(0, 3).join(', ')) };
      }
      const badCidrs = allowCidrs.filter((x) => !isValidCidrClient(x));
      if (badCidrs.length) {
        return { error: t('ui_sni_bad_cidrs', badCidrs.slice(0, 3).join(', ')) };
      }
      const socks5Addr = String(sniDraft.socks5_addr || '').trim();
      if (sniDraft.exit_mode === 'socks5' && !isValidSocks5Addr(socks5Addr)) {
        return { error: t('ui_sni_bad_socks5') };
      }
      const socks5User = String(sniDraft.socks5_user || '').trim();
      if (socks5User.length > 128 || /[\x00-\x1f\x7f]/.test(socks5User)) {
        return { error: t('ui_sni_bad_socks5_auth') };
      }
      const socks5Pass = String(sniDraft.socks5_pass || '');
      if (socks5Pass.length > 256 || /[\x00-\x1f\x7f]/.test(socks5Pass)) {
        return { error: t('ui_sni_bad_socks5_auth') };
      }
      const extLists = normalizeExtLists(sniDraft.external_lists);
      const badExt = extLists.find((it) => !isValidHttpsUrl(it.url));
      if (badExt) {
        return { error: t('ui_sni_ext_bad_url') };
      }
      const cbBuilt = buildCustomBlocksPayload(sniDraft.custom_blocks);
      if (cbBuilt.error) {
        return { error: cbBuilt.error };
      }
      const validWarpTargets = new Set([
        ...presets.map((p) => p.id),
        ...cbBuilt.blocks.map((b) => b.id),
      ]);
      const cleanWarpPresets = (Array.isArray(sniDraft.warp_presets) ? sniDraft.warp_presets : [])
        .filter((pid) => validWarpTargets.has(pid));

      const payload = {
        enabled: Boolean(enabledOverride),
        presets: Array.isArray(sniDraft.presets) ? [...sniDraft.presets] : [],
        custom_blocks: cbBuilt.blocks,
        warp_presets: cleanWarpPresets,
        warp_domains: Array.isArray(sniDraft.warp_domains) ? [...sniDraft.warp_domains] : [],
        default_excludes_enabled: Boolean(sniDraft.default_excludes_enabled),
        external_lists: buildExtListsPayload(),
        custom_domains: customDomains,
        exclude_domains: excludeDomains,
        acl_mode: sniDraft.acl_mode === 'all' ? 'all' : 'authorized',
        auth_ttl_hours: Number(sniDraft.auth_ttl_hours) || 24,
        allow_cidrs: allowCidrs,
        exit_mode: sniDraft.exit_mode,
      };
      if (sniDraft.exit_mode === 'socks5' || isValidSocks5Addr(socks5Addr)) {
        payload.socks5_addr = socks5Addr;
      }
      if (sniDraft.exit_mode === 'socks5' || socks5User !== String(sni.socks5_user || '').trim()) {
        payload.socks5_user = socks5User;
      }
      if (sniDraft.socks5_clear_pass) {
        payload.socks5_clear_pass = true;
      } else if (socks5Pass !== '') {
        payload.socks5_pass = socks5Pass;
      }
      return { payload };
    };

    const saveSniConfig = async (enabledVal, btn = null) => {
      errSlot.innerHTML = '';
      const disableOnly = enabledVal === false && isEnabled;
      let reqPayload = null;
      if (disableOnly) {
        reqPayload = { enabled: false };
      } else {
        const built = buildPayload(enabledVal);
        if (built.error) {
          errSlot.append(U.al('danger', built.error, ''));
          toast(built.error, '', 'danger');
          return;
        }
        reqPayload = built.payload;
      }
      if (btn) btn.disabled = true;
      try {
        await ctx.api.post('/sni/config', reqPayload, { busy: t('ui_svc_applying') });
        if (!disableOnly) {
          sniDirty = false;
          sniDraft = null;
          removeSavebar();
        }
        sniTestResult = null;
        toast(t('ui_sni_saved_toast'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        const reason = (err && err.data && err.data.reason) || (err && err.message) || '';
        let msg = (err && err.message) || t('ui_err_http', 500);
        if (reason === 'port_not_443') msg = t('ui_sni_inelig_port_t');
        else if (reason === 'no_public_ipv4') msg = t('ui_sni_inelig_ip_t');
        errSlot.innerHTML = '';
        errSlot.append(U.al('danger', msg, ''));
        toast(msg, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const resetSniDraft = () => {
      sniDraft = makeSniDraft(sni);
      sniDirty = false;
      removeSavebar();
      rerender();
    };

    // Dirty state & floating sticky .gx-savebar
    let unsavedChip = null;
    const syncSavebar = () => {
      if (!sniDirty) {
        removeSavebar();
        return;
      }
      if (activeSavebarEl && activeSavebarEl.isConnected) return;
      const bar = el('div', { class: 'gx-savebar', role: 'region', 'aria-label': t('ui_sni_savebar_dirty') },
        el('div', { class: 'gx-savebar__msg' },
          el('span', { class: 'gx-savebar__dot', 'aria-hidden': 'true' }),
          el('span', { text: t('ui_sni_savebar_dirty') })),
        el('div', { class: 'gx-savebar__acts' },
          U.btn(t('ui_sni_btn_reset'), 'tertiary', resetSniDraft, { md: true }),
          U.btn(t('ui_sni_btn_save'), 'primary', (_ev, btn) => saveSniConfig(isEnabled, btn), { icon: 'check', md: true })));
      const layers = document.getElementById('layers') || document.body;
      if (layers) layers.append(bar);
      activeSavebarEl = bar;
    };

    const syncDirtyState = () => {
      sniDirty = isSniDraftDirty(sniDraft, sni);
      if (unsavedChip) unsavedChip.hidden = !sniDirty;
      syncSavebar();
    };

    // Forward-declared helpers linked to sections below
    let customTa = null;
    let excludeTa = null;
    let syncCustomChip = () => {};
    let warpCardHost = null;
    let syncWarpSummaryChips = () => {};
    let syncWarpPillsVisibility = () => {};
    let paintGeoResult = () => {};
    let geoCheckBtn = null;

    const diagBannersSlot = el('div', { class: 'gx-sni-diag' });

    const runGeminiGeoProbe = async ({ force = false, quiet = false } = {}) => {
      if (sniGeoBusy) return null;
      sniGeoBusy = true;
      if (geoCheckBtn) geoCheckBtn.disabled = true;
      try {
        const opts = quiet
          ? { noReloadOn401: true }
          : { busy: t('ui_sni_geo_checking') };
        const res = await ctx.api.post('/sni/gemini-geo', force ? { force: true } : {}, opts);
        if (res && res.data) {
          sniGeoResult = { ...res.data };
        }
        return sniGeoResult;
      } catch (err) {
        if (!quiet) {
          toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
        }
        return null;
      } finally {
        sniGeoBusy = false;
        if (geoCheckBtn) geoCheckBtn.disabled = false;
        if (activeSniHost === host) {
          paintDiagBanners();
          paintGeoResult();
        }
      }
    };

    const fixGeminiViaWarp = async (btn = null) => {
      if (warpActionBusy || sniGeoBusy) return;
      warpActionBusy = true;
      if (btn) btn.disabled = true;
      try {
        const warpReadyNow = Boolean(
          warpData.connected
          || liveSni.warp_detected
          || (sniGeoResult && sniGeoResult.warp_available),
        );
        if (!warpReadyNow) {
          const jobRes = await ctx.api.runJob(
            '/warp/setup',
            { activate_sni: false },
            { label: t('ui_sni_warp_setup_running') },
          );
          if (jobRes && jobRes.state === 'failed') {
            const detail = String(jobRes.output || '').split('\n').map((x) => x.trim()).filter(Boolean).pop() || '';
            toast(detail || t('ui_sni_warp_setup_fail'), '', 'danger');
            return;
          }
          const freshWarp = await ctx.api.getQuiet('/warp/status?probe=1');
          if (freshWarp && freshWarp.data) {
            warpData = { ...freshWarp.data };
            liveSni.warp_detected = Boolean(warpData.connected);
          }
        }
        sniDraft.exit_mode = 'direct';
        if (!sniDraft.presets.includes('gemini')) {
          sniDraft.presets = [...sniDraft.presets, 'gemini'];
        }
        if (!Array.isArray(sniDraft.warp_presets)) sniDraft.warp_presets = [];
        if (!sniDraft.warp_presets.includes('gemini')) {
          sniDraft.warp_presets = [...sniDraft.warp_presets, 'gemini'];
        }
        const built = buildPayload(isEnabled);
        if (built.error) {
          toast(built.error, '', 'danger');
          return;
        }
        await ctx.api.post('/sni/config', built.payload, { busy: t('ui_svc_applying') });
        sni.warp_presets = [...built.payload.warp_presets];
        liveSni.warp_presets = [...built.payload.warp_presets];
        sniTestResult = null;
        warpActionBusy = false;
        await runGeminiGeoProbe({ force: true, quiet: true });
        sniDirty = false;
        sniDraft = null;
        removeSavebar();
        toast(t('ui_sni_geo_fix_warp_ok'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        warpActionBusy = false;
        if (btn) btn.disabled = false;
        if (activeSniHost === host) {
          paintDiagBanners();
          paintGeoResult();
        }
      }
    };

    const fixAclOpenMode = async (btn = null) => {
      sniDraft.acl_mode = 'all';
      if (btn) btn.disabled = true;
      try {
        const built = buildPayload(isEnabled);
        if (built.error) {
          toast(built.error, '', 'danger');
          return;
        }
        await ctx.api.post('/sni/config', built.payload, { busy: t('ui_svc_applying') });
        sniDirty = false;
        sniDraft = null;
        removeSavebar();
        toast(t('ui_sni_acl_fix_open_ok'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const paintDiagBanners = () => {
      diagBannersSlot.textContent = '';
      const geoBlocked = Boolean(
        sniGeoResult
        && sniGeoResult.direct
        && sniGeoResult.direct.reachable
        && sniGeoResult.direct.region_restricted
        && !sniGeoResult.gemini_on_warp
        && sniGeoResult.effective_exit === 'direct',
      );
      if (geoBlocked) {
        diagBannersSlot.append(U.al(
          'warning',
          t('ui_sni_geo_warn_t'),
          t('ui_sni_geo_warn_d'),
          {
            btns: [
              U.btn(
                t('ui_sni_geo_fix_warp'),
                'primary',
                (_ev, btn) => fixGeminiViaWarp(btn),
                { icon: 'shield-check', dis: warpActionBusy || sniGeoBusy },
              ),
            ],
          },
        ));
      }

      const deniedAcl = Number((liveSni.stats && liveSni.stats.conns_denied_acl) || 0);
      if (liveSni.acl_mode === 'authorized' && deniedAcl > 0) {
        const absN = Math.abs(Math.trunc(deniedAcl));
        let aclWarnTitle = '';
        if (getLang() === 'en') {
          aclWarnTitle = absN === 1
            ? t('ui_sni_acl_warn_t_one', fmtNum(deniedAcl))
            : t('ui_sni_acl_warn_t', fmtNum(deniedAcl));
        } else {
          const mod10 = absN % 10;
          const mod100 = absN % 100;
          aclWarnTitle = (mod10 === 1 && mod100 !== 11)
            ? t('ui_sni_acl_warn_t_one', fmtNum(deniedAcl))
            : ((mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14))
              ? t('ui_sni_acl_warn_t_few', fmtNum(deniedAcl))
              : t('ui_sni_acl_warn_t', fmtNum(deniedAcl)));
        }
        diagBannersSlot.append(U.al(
          'warning',
          aclWarnTitle,
          t('ui_sni_acl_warn_d'),
          {
            btns: [
              U.btn(
                t('ui_sni_acl_fix_open'),
                'tertiary',
                (_ev, btn) => fixAclOpenMode(btn),
                { icon: 'shield-check' },
              ),
            ],
          },
        ));
      }
    };

    // 1. Hero Status, Live Chip, Window Switcher & Master Switch Card
    let statusChip = U.chip(t('ui_sni_st_off'), 'default');
    if (isEnabled && isRunning) {
      statusChip = U.chip(t('ui_sni_st_active', liveSni.spoof_ipv4 || liveSni.bind_ip || 'IP'), 'success');
    } else if (isEnabled) {
      statusChip = U.chip(t('ui_sni_st_stopped'), 'warning');
    }

    const initLive = live.getState();
    const sniActiveLive = Boolean(liveSni.enabled && liveSni.running);
    const liveChipDot = el('span', { class: `gx-snidot${(sniActiveLive && initLive.connected) ? ' gx-snidot--pulse' : ' gx-snidot--idle'}`, 'aria-hidden': 'true' });
    const liveChipLbl = el('span', { text: initLive.connected ? t('ui_live_badge') : t('ui_live_reconn') });
    const liveChip = el('span', { class: `gx-livechip${initLive.connected ? '' : ' is-off'}`, hidden: !sniActiveLive }, liveChipDot, liveChipLbl);
    const syncLiveChip = (isConn) => {
      const active = Boolean(liveSni.enabled && liveSni.running);
      liveChip.hidden = !active;
      if (!active) return;
      liveChip.classList.toggle('is-off', !isConn);
      liveChipDot.classList.toggle('gx-snidot--pulse', Boolean(isConn));
      liveChipDot.classList.toggle('gx-snidot--idle', !isConn);
      liveChipLbl.textContent = isConn ? t('ui_live_badge') : t('ui_live_reconn');
    };

    const masterBtn = U.btn(
      isEnabled ? t('ui_sni_btn_disable') : t('ui_sni_btn_enable'),
      isEnabled ? 'tertiary' : 'primary',
      (_ev, btn) => saveSniConfig(!isEnabled, btn),
      {
        icon: isEnabled ? 'pause' : 'play',
        dis: !eligible && !isEnabled,
      },
    );

    const heroBlocks = [errSlot];
    if (!eligible) {
      const isPortErr = liveSni.ineligible_reason === 'port_not_443' || String(liveSni.doh_port || '443') !== '443';
      heroBlocks.push(U.al(
        'warning',
        isPortErr ? t('ui_sni_inelig_port_t') : t('ui_sni_inelig_ip_t'),
        isPortErr ? t('ui_sni_inelig_port_d', String(liveSni.doh_port || '443')) : t('ui_sni_inelig_ip_d'),
        {
          btns: [U.btn(t('ui_sni_inelig_cta'), 'primary', () => ctx.go('network'), { icon: 'globe' })],
        },
      ));
    }

    const winSegSlot = el('div');
    const heroDevValEl = el('span', { class: 'gx-sni-metric__v' });
    const heroConnsValEl = el('span', { class: 'gx-sni-metric__v' });
    const heroTrafLblEl = el('span', { class: 'gx-sni-metric__k' });
    const heroTrafValEl = el('span', { class: 'gx-sni-metric__v' });
    const heroDomValEl = el('span', { class: 'gx-sni-metric__v' });

    const paintHeroMetrics = () => {
      const curStats = liveSni.stats || {};
      const wt = getHeroTrafficForWin(curStats, sniWindow);
      const devicesVal = liveSni.acl_mode === 'all'
        ? t('ui_sni_m_devices_all')
        : fmtNum(liveSni.authorized_clients_count || 0);
      const connsVal = `${fmtNum(curStats.active_conns || 0)} / ${fmtNum(wt.conns || curStats.conns_total || 0)}`;
      const trafficVal = `↓ ${fmtBytes(wt.down)} / ↑ ${fmtBytes(wt.up)}`;
      const domainsVal = fmtNum(liveSni.total_domains || 0);

      heroDevValEl.textContent = devicesVal;
      heroDevValEl.title = devicesVal;
      heroConnsValEl.textContent = connsVal;
      heroConnsValEl.title = connsVal;
      heroTrafLblEl.textContent = `${t('ui_sni_m_traffic')} (${sniWinLabel(sniWindow)})`;
      heroTrafValEl.textContent = trafficVal;
      heroTrafValEl.title = trafficVal;
      heroDomValEl.textContent = domainsVal;
      heroDomValEl.title = domainsVal;
    };

    const paintPresetCardLive = (pid) => {
      const ref = presetRefs.get(pid);
      const pObj = presetDataMap.get(pid);
      if (!ref || !pObj) return;
      const ws = getPresetWindowStats(pObj, sniWindow);
      const nowMs = Date.now();
      const totalNow = ws.down + ws.up;
      if (ref.lastTotalBytes !== null && totalNow > ref.lastTotalBytes) {
        ref.lastTrafficAt = nowMs;
      }
      ref.lastTotalBytes = totalNow;
      const isLiveNow = (Number(pObj.active_conns) || 0) > 0 || (ref.lastTrafficAt > 0 && (nowMs - ref.lastTrafficAt) < 10000);
      ref.liveDot.hidden = !isLiveNow;
      ref.liveBadge.hidden = !isLiveNow;

      const hasTraffic = totalNow > 0 || ws.conns > 0;
      ref.statsEl.textContent = hasTraffic
        ? `↓ ${fmtBytes(ws.down)} · ↑ ${fmtBytes(ws.up)} · ${t('ui_sni_conns_short', fmtNum(ws.conns))}`
        : '';
      ref.statsEl.hidden = !hasTraffic;

      ref.usersSlot.innerHTML = '';
      const pUsers = (Array.isArray(ws.users) ? ws.users : []).slice(0, 4);
      ref.usersSlot.hidden = pUsers.length === 0;
      pUsers.forEach((pu) => {
        const bw = Number(pu.bytes_total ?? ((Number(pu.bytes_down) || 0) + (Number(pu.bytes_up) || 0))) || 0;
        const uLabel = String(pu.user_name || pu.user_id || '');
        if (!uLabel) return;
        ref.usersSlot.append(el('span', { class: 'gx-sni-puser', title: uLabel },
          pu.active ? el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' }) : null,
          el('span', { text: uLabel }),
          bw > 0 ? el('span', { class: 'gx-sni-puser__bw', text: `· ${fmtBytes(bw)}` }) : null));
      });
    };

    const paintWinSeg = () => {
      winSegSlot.innerHTML = '';
      winSegSlot.append(U.seg(
        SNI_WINDOWS.map((w) => ({
          label: sniWinLabel(w),
          on: sniWindow === w,
          pick: () => {
            if (sniWindow === w) return;
            sniWindow = w;
            try { sessionStorage.setItem(SNI_WIN_KEY, w); } catch (e) { /* ignore */ }
            paintWinSeg();
            paintHeroMetrics();
            presetRefs.forEach((_ref, pid) => paintPresetCardLive(pid));
          },
        })),
        { aria: t('ui_sni_win_aria') },
      ));
    };
    paintWinSeg();
    paintHeroMetrics();

    heroBlocks.push(el('div', { class: 'gx-sni-herobar' }, liveChip, winSegSlot));

    heroBlocks.push(el('div', { class: 'gx-sni-metrics' },
      el('div', { class: 'gx-sni-metric' },
        el('span', { class: 'gx-sni-metric__k', text: t('ui_sni_m_devices') }),
        heroDevValEl),
      el('div', { class: 'gx-sni-metric' },
        el('span', { class: 'gx-sni-metric__k', text: t('ui_sni_m_conns') }),
        heroConnsValEl),
      el('div', { class: 'gx-sni-metric' },
        heroTrafLblEl,
        heroTrafValEl),
      el('div', { class: 'gx-sni-metric' },
        el('span', { class: 'gx-sni-metric__k', text: t('ui_sni_m_domains') }),
        heroDomValEl)));

    heroBlocks.push(el('div', { class: 'gx-sni-note' },
      icon('circle-info', 15),
      el('span', { text: t('ui_sni_boundary_note') })));

    paintDiagBanners();
    heroBlocks.push(diagBannersSlot);

    if (isEnabled && isRunning && sniDraft.presets.includes('gemini') && !sniGeoAutoChecked && !sniGeoBusy) {
      sniGeoAutoChecked = true;
      runGeminiGeoProbe({ force: false, quiet: true });
    }

    host.append(U.sec(
      t('ui_sni_title'),
      t('ui_sni_sub'),
      heroBlocks,
      {
        icon: 'plug-connection',
        chips: [statusChip],
        acts: [masterBtn],
      },
    ));

    // ── Preset & Custom Block Domains Inspector Drawer ──────────────────
    const openPresetDomainsDrawer = (presetId) => {
      const findDraftBlock = () => (Array.isArray(sniDraft.custom_blocks)
        ? sniDraft.custom_blocks.find((b) => b && b.id === presetId)
        : null);
      const pObj = presetDataMap.get(presetId) || {};
      const draftBlockInit = findDraftBlock();
      const isCustomBlock = Boolean(draftBlockInit || pObj.custom);
      const meta = SNI_PRESET_META[presetId] || {
        icon: (draftBlockInit && draftBlockInit.icon) || pObj.icon || 'globe',
        titleKey: '',
      };
      const titleText = meta.titleKey
        ? t(meta.titleKey)
        : ((draftBlockInit && draftBlockInit.name) || pObj.name || presetId);

      const getLiveEntries = () => {
        const curBlock = findDraftBlock();
        const curObj = presetDataMap.get(presetId) || pObj;
        const srcList = curBlock && Array.isArray(curBlock.domains)
          ? curBlock.domains
          : (Array.isArray(curObj.domains) && curObj.domains.length
            ? curObj.domains
            : (Array.isArray(curObj.domains_sample) ? curObj.domains_sample : []));
        return srcList
          .filter((x) => {
            const s = String(x || '').trim();
            return Boolean(s && !s.startsWith('#'));
          })
          .map(parseRuleEntry)
          .filter((x) => x.host);
      };

      const activeMap = (pObj.active_domains && typeof pObj.active_domains === 'object') ? pObj.active_domains : {};
      let inspFilter = 'all'; // 'all' | 'traffic' | 'excluded'
      let inspQuery = '';

      const sh = openSheet({
        wide: true,
        title: titleText,
        sub: t('ui_sni_insp_sub', fmtNum(getLiveEntries().length)),
        icon: meta.icon,
      });

      const syncCustomCardDomPreview = (curBlock) => {
        if (!curBlock) return;
        const doms = Array.isArray(curBlock.domains) ? curBlock.domains : [];
        const prev = presetDataMap.get(curBlock.id) || {};
        presetDataMap.set(curBlock.id, {
          ...prev,
          ...curBlock,
          custom: true,
          domain_count: doms.length,
          domains_sample: doms.slice(0, 5),
        });
        const ref = presetRefs.get(curBlock.id);
        if (ref) {
          if (ref.domainsBtn) {
            const lblNode = ref.domainsBtn.querySelector('span:last-child') || ref.domainsBtn;
            lblNode.textContent = t('ui_sni_btn_domains', fmtNum(doms.length));
          }
          if (ref.sampleEl) {
            const sample3 = doms.slice(0, 3);
            const txt = sample3.length ? `${sample3.join(', ')}${doms.length > sample3.length ? '…' : ''}` : '';
            ref.sampleEl.textContent = txt;
            ref.sampleEl.title = txt;
            ref.sampleEl.hidden = !txt;
          }
        }
        const subEl = sh.box && sh.box.querySelector('.gx-sheet__sub');
        if (subEl) subEl.textContent = t('ui_sni_insp_sub', fmtNum(doms.length));
      };

      const getExclSet = () => new Set(parseSniLines(sniDraft.excludeText));
      const isEntryExcluded = (entry, exclSet) => exclSet.has(entry.rule)
        || exclSet.has(entry.host)
        || exclSet.has(`full:${entry.host}`);

      const toggleRuleExclude = (entry) => {
        const curList = parseSniLines(sniDraft.excludeText);
        const curSet = new Set(curList);
        if (isEntryExcluded(entry, curSet)) {
          const drop = new Set([entry.rule, entry.host, `full:${entry.host}`]);
          sniDraft.excludeText = curList.filter((r) => !drop.has(r)).join('\n');
        } else {
          curList.push(entry.rule);
          sniDraft.excludeText = curList.join('\n');
        }
        if (excludeTa) excludeTa.value = sniDraft.excludeText;
        syncCustomChip();
        syncDirtyState();
        paintInspector();
      };

      const removeDomainFromCustomBlock = (entry) => {
        const curBlock = findDraftBlock();
        if (!curBlock) return;
        const curDoms = Array.isArray(curBlock.domains) ? curBlock.domains : [];
        if (curDoms.length <= 1) {
          toast(t('ui_sni_cb_dom_last_err'), '', 'warning');
          return;
        }
        curBlock.domains = curDoms.filter((r) => normalizeSniRule(r) !== entry.rule);
        syncCustomCardDomPreview(curBlock);
        syncDirtyState();
        paintInspector();
      };

      const filterSlot = el('div');
      const listEl = el('div', { class: 'gx-domlist' });

      const searchInp = U.input({
        ph: t('ui_sni_insp_search_ph'),
        onInput: (val) => {
          inspQuery = String(val || '').trim().toLowerCase();
          paintInspector();
        },
      });

      const paintInspector = () => {
        const entries = getLiveEntries();
        const exclSet = getExclSet();
        let trafCnt = 0;
        let exclCnt = 0;
        const enriched = entries.map((entry) => {
          const traf = getDomainTraffic(entry, activeMap);
          const hasTraf = traf.total_bytes > 0 || traf.conns > 0;
          const excl = isEntryExcluded(entry, exclSet);
          if (hasTraf) trafCnt += 1;
          if (excl) exclCnt += 1;
          return { entry, traf, hasTraf, excl };
        });

        filterSlot.textContent = '';
        filterSlot.append(U.seg([
          { label: t('ui_sni_insp_flt_all', fmtNum(entries.length)), on: inspFilter === 'all', pick: () => { inspFilter = 'all'; paintInspector(); } },
          { label: t('ui_sni_insp_flt_traf', fmtNum(trafCnt)), on: inspFilter === 'traffic', pick: () => { inspFilter = 'traffic'; paintInspector(); } },
          { label: t('ui_sni_insp_flt_excl', fmtNum(exclCnt)), on: inspFilter === 'excluded', pick: () => { inspFilter = 'excluded'; paintInspector(); } },
        ], { wrap: true }));

        const filtered = enriched.filter((row) => {
          if (inspFilter === 'traffic' && !row.hasTraf) return false;
          if (inspFilter === 'excluded' && !row.excl) return false;
          if (inspQuery && !row.entry.rule.includes(inspQuery) && !row.entry.host.includes(inspQuery)) return false;
          return true;
        });

        listEl.textContent = '';
        if (!filtered.length) {
          listEl.append(el('div', { class: 'gx-ov-empty', text: t('ui_sni_insp_empty') }));
          return;
        }

        filtered.forEach(({ entry, traf, hasTraf, excl }) => {
          const trafLabel = hasTraf
            ? `${traf.bytes_down > 0 || traf.bytes_up === 0 ? `↓ ${fmtBytes(traf.bytes_down)}` : `↑ ${fmtBytes(traf.bytes_up)}`} · ${t('ui_sni_conns_short', fmtNum(traf.conns))}`
            : '';
          const rowEl = el('div', { class: `gx-domrow${excl ? ' is-excluded' : ''}` },
            el('div', { class: 'gx-domrow__host' },
              U.chip(entry.exact ? 'full:' : '*.', entry.exact ? 'accent' : 'default', { tiny: true, mono: true, nodot: true }),
              el('span', { class: 'gx-domrow__name gx-mono', text: entry.host, title: entry.rule })),
            el('div', { class: 'gx-domrow__meta' },
              hasTraf ? U.chip(trafLabel, 'success', { tiny: true, mono: true }) : null,
              excl ? U.chip(t('ui_sni_insp_excluded_chip'), 'warning', { tiny: true, nodot: true }) : null,
              U.btn(
                excl ? t('ui_sni_insp_restore') : t('ui_sni_insp_exclude'),
                excl ? 'tertiary' : 'ghost',
                () => toggleRuleExclude(entry),
              ),
              isCustomBlock ? U.btn('', 'ghost', () => removeDomainFromCustomBlock(entry), {
                icon: 'trash-bin',
                tip: t('ui_sni_cb_dom_rm_tip'),
              }) : null));
          listEl.append(rowEl);
        });
      };

      const addDomainInp = U.input({
        mono: true,
        ph: t('ui_sni_insp_add_ph'),
        onEnter: () => addCustomFromInspector(),
      });

      const addCustomFromInspector = () => {
        const raw = String(addDomainInp.value || '').trim();
        if (!raw) return;
        const norm = normalizeSniRule(raw);
        if (!isValidSniRule(norm)) {
          toast(t('ui_sni_bad_domains', raw), '', 'danger');
          addDomainInp.focus();
          return;
        }
        if (isCustomBlock) {
          const curBlock = findDraftBlock();
          if (!curBlock) return;
          const curDoms = Array.isArray(curBlock.domains) ? [...curBlock.domains] : [];
          if (curDoms.includes(norm)) {
            toast(t('ui_sni_cb_dom_dup', norm), '', 'warning');
            return;
          }
          if (curDoms.length >= MAX_CUSTOM_BLOCK_DOMAINS) {
            toast(t('ui_sni_cb_err_doms_max', String(MAX_CUSTOM_BLOCK_DOMAINS)), '', 'danger');
            return;
          }
          curBlock.domains = [...curDoms, norm];
          addDomainInp.value = '';
          syncCustomCardDomPreview(curBlock);
          syncDirtyState();
          paintInspector();
          toast(t('ui_sni_cb_dom_added', norm));
          return;
        }
        const curList = parseSniLines(sniDraft.customText);
        if (curList.includes(norm)) {
          toast(t('ui_sni_insp_dup', norm), '', 'warning');
          return;
        }
        curList.push(norm);
        sniDraft.customText = curList.join('\n');
        if (customTa) customTa.value = sniDraft.customText;
        addDomainInp.value = '';
        syncCustomChip();
        syncDirtyState();
        toast(t('ui_sni_insp_added', norm));
      };

      paintInspector();

      sh.body.append(el('div', { class: 'gx-plain' },
        searchInp,
        filterSlot,
        listEl,
        U.field(isCustomBlock ? t('ui_sni_cb_dom_add_lbl') : t('ui_sni_insp_add_lbl'), addDomainInp, {
          btns: [U.btn(t('ui_sni_insp_add_btn'), 'tertiary', addCustomFromInspector, { icon: 'plus', md: true })],
        })));

      sh.setFoot([
        U.btn(t('ui_sni_insp_copy'), 'tertiary', async () => {
          const curEntries = getLiveEntries();
          const text = curEntries.map((e) => e.rule).join('\n');
          if (!text) return;
          const ok = await copyText(text, { quiet: true });
          if (ok) toast(t('ui_sni_insp_copied', fmtNum(curEntries.length)));
        }, { icon: 'copy', md: true }),
        U.btn(t('ui_sni_insp_close'), 'primary', () => sh.close(), { md: true, ml: true }),
      ]);
    };

    // ── Custom SNI Block Create / Edit Slide-Over Drawer & Delete Confirm ──
    const persistCustomBlocksNow = async (nextBlocks, nextWarpPresets, successToast, errTarget = null) => {
      const prevBlocks = sniDraft.custom_blocks;
      const prevWarp = sniDraft.warp_presets;
      sniDraft.custom_blocks = nextBlocks;
      sniDraft.warp_presets = nextWarpPresets;
      const built = buildPayload(isEnabled);
      if (built.error) {
        sniDraft.custom_blocks = prevBlocks;
        sniDraft.warp_presets = prevWarp;
        if (errTarget) {
          errTarget.innerHTML = '';
          errTarget.append(U.al('danger', built.error, ''));
        }
        toast(built.error, '', 'danger');
        return false;
      }
      try {
        await ctx.api.post('/sni/config', built.payload, { busy: t('ui_svc_applying') });
        sni.custom_blocks = nextBlocks.map((b) => ({ ...b, domains: [...b.domains] }));
        liveSni.custom_blocks = nextBlocks.map((b) => ({ ...b, domains: [...b.domains] }));
        sni.warp_presets = [...built.payload.warp_presets];
        sniDirty = false;
        sniDraft = null;
        removeSavebar();
        sniTestResult = null;
        toast(successToast);
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
        return true;
      } catch (err) {
        sniDraft.custom_blocks = prevBlocks;
        sniDraft.warp_presets = prevWarp;
        const msg = (err && err.message) || t('ui_err_http', 500);
        if (errTarget) {
          errTarget.innerHTML = '';
          errTarget.append(U.al('danger', msg, ''));
        }
        toast(msg, '', 'danger');
        return false;
      }
    };

    const confirmDeleteCustomBlock = (block) => {
      if (!block || !block.id) return;
      const domCnt = Array.isArray(block.domains) ? block.domains.length : 0;
      const dlg = openDialog({
        stack: true,
        alert: true,
        tone: 'danger',
        icon: 'trash-bin',
        title: t('ui_sni_cb_del_title', block.name || block.id),
        blocks: [el('p', { class: 'gx-dlg__text', text: t('ui_sni_cb_del_desc', fmtNum(domCnt)) })],
      });
      dlg.setFoot([
        U.btn(t('ui_sni_cb_cancel'), 'tertiary', () => dlg.close(false), { md: true }),
        U.btn(t('ui_sni_cb_del_btn'), 'danger', async (_ev, btn) => {
          if (btn) btn.disabled = true;
          const nextBlocks = (sniDraft.custom_blocks || []).filter((b) => b.id !== block.id);
          const nextWarp = (sniDraft.warp_presets || []).filter((pid) => pid !== block.id);
          const ok = await persistCustomBlocksNow(
            nextBlocks,
            nextWarp,
            t('ui_sni_cb_deleted_toast', block.name || block.id),
          );
          if (ok) dlg.close(true);
          else if (btn) btn.disabled = false;
        }, { icon: 'trash-bin', md: true, ml: true }),
      ]);
    };

    const openCustomBlockSheet = (existingBlock = null) => {
      const isEdit = Boolean(existingBlock && existingBlock.id);
      if (!isEdit && (sniDraft.custom_blocks || []).length >= MAX_CUSTOM_BLOCKS) {
        toast(t('ui_sni_cb_max_err', String(MAX_CUSTOM_BLOCKS)), '', 'danger');
        return;
      }
      let pickedIcon = isEdit && CUSTOM_BLOCK_ICONS.includes(existingBlock.icon)
        ? existingBlock.icon
        : 'globe';
      let enabledVal = isEdit ? existingBlock.enabled !== false : true;
      const canSelectiveWarp = Boolean((warpData.installed || warpData.connected || liveSni.warp_detected) && sniDraft.exit_mode === 'direct');
      let warpVal = isEdit
        ? Boolean(Array.isArray(sniDraft.warp_presets) && sniDraft.warp_presets.includes(existingBlock.id))
        : false;

      const sheetErrSlot = el('div');
      const sh = openSheet({
        wide: true,
        title: isEdit ? t('ui_sni_cb_edit_title') : t('ui_sni_cb_new_title'),
        sub: t('ui_sni_cb_sheet_sub'),
        icon: pickedIcon,
      });

      const nameInp = U.input({
        max: 48,
        lg: true,
        value: isEdit ? String(existingBlock.name || '') : '',
        ph: t('ui_sni_cb_name_ph'),
      });

      const pickerIcons = CUSTOM_BLOCK_PICKER_ICONS.includes(pickedIcon)
        ? CUSTOM_BLOCK_PICKER_ICONS
        : [...CUSTOM_BLOCK_PICKER_ICONS.slice(0, 5), pickedIcon];
      const iconBtns = new Map();
      const iconGrid = el('div', { class: 'gx-iconpick', role: 'group', 'aria-label': t('ui_sni_cb_icon_lbl') },
        pickerIcons.map((icoName) => {
          const btn = el('button', {
            type: 'button',
            class: `gx-iconpick__btn${pickedIcon === icoName ? ' is-on' : ''}`,
            'aria-pressed': String(pickedIcon === icoName),
            'aria-label': icoName,
            title: icoName,
            onclick: () => {
              pickedIcon = icoName;
              iconBtns.forEach((node, k) => {
                node.classList.toggle('is-on', k === icoName);
                node.setAttribute('aria-pressed', String(k === icoName));
              });
            },
          }, icon(icoName, 18));
          iconBtns.set(icoName, btn);
          return btn;
        }));

      const domMetaSlot = el('div', { class: 'gx-cb-dommeta' });
      const paintDomMeta = (rawText) => {
        const parsed = parseSniLines(rawText);
        const validCnt = parsed.filter(isValidSniRule).length;
        const badCnt = parsed.length - validCnt;
        domMetaSlot.textContent = '';
        domMetaSlot.append(
          U.chip(t('ui_sni_cb_doms_cnt', fmtNum(validCnt)), validCnt > 0 ? 'success' : 'default', { tiny: true, nodot: true }),
        );
        if (badCnt > 0) {
          domMetaSlot.append(
            U.chip(t('ui_sni_cb_doms_bad', fmtNum(badCnt)), 'danger', { tiny: true, nodot: true }),
          );
        }
      };

      const initDomsText = isEdit && Array.isArray(existingBlock.domains)
        ? existingBlock.domains.join('\n')
        : '';
      const domsTa = U.input({
        tag: 'textarea',
        mono: true,
        rows: 6,
        value: initDomsText,
        ph: 'midjourney.com\nperplexity.ai\nfull:api.example.com',
        onInput: (val) => paintDomMeta(val),
      });
      paintDomMeta(initDomsText);

      const enSwSlot = el('div');
      const paintEnSw = () => {
        enSwSlot.textContent = '';
        enSwSlot.append(U.sw(
          t('ui_sni_cb_enable_sw'),
          t('ui_sni_cb_enable_sw_d'),
          enabledVal,
          (v) => { enabledVal = Boolean(v); paintEnSw(); },
          { top: true, last: !canSelectiveWarp },
        ));
      };
      paintEnSw();

      const warpSwSlot = el('div');
      const paintWarpSw = () => {
        warpSwSlot.textContent = '';
        if (!canSelectiveWarp) return;
        warpSwSlot.append(U.sw(
          t('ui_sni_cb_warp_sw'),
          t('ui_sni_cb_warp_sw_d'),
          warpVal,
          (v) => { warpVal = Boolean(v); paintWarpSw(); },
          { top: false, last: true },
        ));
      };
      paintWarpSw();

      const submitBlock = async (_ev, btn) => {
        sheetErrSlot.innerHTML = '';
        const name = String(nameInp.value || '').trim();
        if (!name || name.length > 48 || /[\x00-\x1f\x7f]/.test(name)) {
          sheetErrSlot.append(U.al('danger', t('ui_sni_cb_err_name'), ''));
          nameInp.focus();
          return;
        }
        const doms = parseSniLines(domsTa.value);
        if (!doms.length) {
          sheetErrSlot.append(U.al('danger', t('ui_sni_cb_err_doms_empty'), ''));
          domsTa.focus();
          return;
        }
        if (doms.length > MAX_CUSTOM_BLOCK_DOMAINS) {
          sheetErrSlot.append(U.al('danger', t('ui_sni_cb_err_doms_max', String(MAX_CUSTOM_BLOCK_DOMAINS)), ''));
          domsTa.focus();
          return;
        }
        const badDoms = doms.filter((x) => !isValidSniRule(x));
        if (badDoms.length) {
          sheetErrSlot.append(U.al('danger', t('ui_sni_bad_domains', badDoms.slice(0, 3).join(', ')), ''));
          domsTa.focus();
          return;
        }

        const curBlocks = Array.isArray(sniDraft.custom_blocks) ? sniDraft.custom_blocks : [];
        const usedIds = new Set([
          ...presets.map((p) => p.id),
          ...curBlocks.map((b) => b.id),
        ]);
        const blockId = isEdit ? existingBlock.id : generateCustomBlockId(name, usedIds);
        const blockObj = {
          id: blockId,
          name,
          icon: pickedIcon,
          enabled: Boolean(enabledVal),
          domains: doms,
        };
        const nextBlocks = isEdit
          ? curBlocks.map((b) => (b.id === blockId ? blockObj : b))
          : [...curBlocks, blockObj];

        let nextWarp = Array.isArray(sniDraft.warp_presets) ? [...sniDraft.warp_presets] : [];
        if (canSelectiveWarp) {
          nextWarp = nextWarp.filter((pid) => pid !== blockId);
          if (warpVal) nextWarp.push(blockId);
        }

        if (btn) btn.disabled = true;
        const ok = await persistCustomBlocksNow(
          nextBlocks,
          nextWarp,
          isEdit ? t('ui_sni_cb_updated_toast', name) : t('ui_sni_cb_created_toast', name),
          sheetErrSlot,
        );
        if (ok) {
          sh.close();
        } else if (btn) {
          btn.disabled = false;
        }
      };

      sh.body.append(el('div', { class: 'gx-plain' },
        sheetErrSlot,
        U.field(t('ui_sni_cb_name_lbl'), nameInp),
        el('div', { class: 'gx-plain' },
          el('div', { class: 'gx-field__lbl', text: t('ui_sni_cb_icon_lbl') }),
          iconGrid),
        U.field(t('ui_sni_cb_doms_lbl'), domsTa, { hint: t('ui_sni_cb_doms_h') }),
        domMetaSlot,
        enSwSlot,
        warpSwSlot));

      sh.setFoot([
        U.btn(t('ui_sni_cb_cancel'), 'tertiary', () => sh.close(), { md: true }),
        U.btn(t('ui_sni_btn_save'), 'primary', submitBlock, { icon: 'check', md: true, ml: true }),
      ]);
      setTimeout(() => nameInp.focus(), 40);
    };

    // 2. Turnkey Service Presets & Custom Blocks Grid (2-col desktop / 1-col mobile)
    const presetGrid = el('div', { class: 'gx-sni-grid' });
    const warpPillRefs = new Map();

    syncWarpPillsVisibility = () => {
      const canSelectiveWarp = Boolean((warpData.installed || warpData.connected || liveSni.warp_detected) && sniDraft.exit_mode === 'direct');
      warpPillRefs.forEach((pill, pid) => {
        const isWarpOn = Array.isArray(sniDraft.warp_presets) && sniDraft.warp_presets.includes(pid);
        pill.hidden = !canSelectiveWarp;
        pill.classList.toggle('is-on', isWarpOn);
        pill.setAttribute('aria-pressed', String(isWarpOn));
        pill.title = isWarpOn ? t('ui_sni_warp_pill_on_tip') : t('ui_sni_warp_pill_tip');
      });
    };

    const appendPresetOrBlockCard = (p, isCustom = false) => {
      const meta = isCustom
        ? { icon: CUSTOM_BLOCK_ICONS.includes(p.icon) ? p.icon : 'globe', titleKey: '' }
        : (SNI_PRESET_META[p.id] || { icon: 'globe', titleKey: '' });
      const titleText = meta.titleKey ? t(meta.titleKey) : (p.name || p.id);
      const isOn = isCustom ? p.enabled !== false : sniDraft.presets.includes(p.id);
      const rawDomList = Array.isArray(p.domains) ? p.domains : [];
      const sampleList = Array.isArray(p.domains_sample) && p.domains_sample.length
        ? p.domains_sample.slice(0, 3)
        : rawDomList.slice(0, 3);
      const domCount = isCustom
        ? rawDomList.length
        : (Number(p.domain_count) || (rawDomList.length || sampleList.length));
      const sampleStr = sampleList.length
        ? `${sampleList.join(', ')}${domCount > sampleList.length ? '…' : ''}`
        : '';

      const domainsBtn = U.btn(
        t('ui_sni_btn_domains', fmtNum(domCount)),
        'tertiary',
        (ev) => {
          ev.stopPropagation();
          openPresetDomainsDrawer(p.id);
        },
        { icon: 'list-check' },
      );

      const warpOnInit = Array.isArray(sniDraft.warp_presets) && sniDraft.warp_presets.includes(p.id);
      const warpPill = el('button', {
        type: 'button',
        class: `gx-warppill${warpOnInit ? ' is-on' : ''}`,
        'aria-pressed': String(warpOnInit),
        title: warpOnInit ? t('ui_sni_warp_pill_on_tip') : t('ui_sni_warp_pill_tip'),
        text: '⚡ WARP',
        onclick: (ev) => {
          ev.stopPropagation();
          const cur = Array.isArray(sniDraft.warp_presets) && sniDraft.warp_presets.includes(p.id);
          if (cur) {
            sniDraft.warp_presets = sniDraft.warp_presets.filter((x) => x !== p.id);
          } else {
            sniDraft.warp_presets = [...(sniDraft.warp_presets || []), p.id];
          }
          const nowOn = !cur;
          warpPill.classList.toggle('is-on', nowOn);
          warpPill.setAttribute('aria-pressed', String(nowOn));
          warpPill.title = nowOn ? t('ui_sni_warp_pill_on_tip') : t('ui_sni_warp_pill_tip');
          if (warpCardHost) warpCardHost.hidden = !shouldShowWarpCard();
          syncWarpSummaryChips();
          syncDirtyState();
        },
      });
      warpPillRefs.set(p.id, warpPill);

      const liveDot = el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' });
      const liveBadge = U.chip(t('ui_sni_preset_live'), 'success', { tiny: true, nodot: true });
      const statsEl = el('span', { class: 'gx-sni-card__stats' });
      const usersSlot = el('div', { class: 'gx-sni-pusers' });
      const sampleEl = el('span', { class: 'gx-sni-card__ex', text: sampleStr, title: sampleStr, hidden: !sampleStr });

      presetRefs.set(p.id, {
        liveDot,
        liveBadge,
        statsEl,
        usersSlot,
        domainsBtn,
        sampleEl,
        lastTotalBytes: null,
        lastTrafficAt: 0,
      });

      const togglePresetCard = () => {
        let nowOn = false;
        if (isCustom) {
          p.enabled = !(p.enabled !== false);
          nowOn = p.enabled;
        } else {
          const cur = sniDraft.presets.includes(p.id);
          if (cur) {
            sniDraft.presets = sniDraft.presets.filter((x) => x !== p.id);
          } else {
            sniDraft.presets = [...sniDraft.presets, p.id];
          }
          nowOn = !cur;
        }
        card.classList.toggle('is-on', nowOn);
        card.setAttribute('aria-checked', String(nowOn));
        syncDirtyState();
      };

      const footLeft = el('div', { class: 'gx-sni-card__footl' },
        domainsBtn,
        warpPill,
        isCustom ? U.btn('', 'ghost', (ev) => {
          ev.stopPropagation();
          openCustomBlockSheet(p);
        }, { icon: 'pencil', tip: t('ui_sni_cb_edit_tip') }) : null,
        isCustom ? U.btn('', 'ghost', (ev) => {
          ev.stopPropagation();
          confirmDeleteCustomBlock(p);
        }, { icon: 'trash-bin', tip: t('ui_sni_cb_del_tip') }) : null);

      const card = el('div', {
        role: 'checkbox',
        tabindex: '0',
        'aria-checked': String(isOn),
        class: `gx-sni-card${isOn ? ' is-on' : ''}`,
        onclick: togglePresetCard,
        onkeydown: (ev) => {
          if (ev.target !== card) return;
          if (ev.key === ' ' || ev.key === 'Enter') {
            ev.preventDefault();
            togglePresetCard();
          }
        },
      },
      el('div', { class: 'gx-sni-card__top' },
        el('div', { class: 'gx-sni-card__id' },
          el('span', { class: 'gx-sni-card__ic' }, icon(meta.icon, 16)),
          el('div', { class: 'gx-sni-card__tt' },
            el('div', { class: 'gx-usr-namerow' },
              liveDot,
              el('span', { class: 'gx-sni-card__name', text: titleText }),
              isCustom ? U.chip(t('ui_sni_cb_badge'), 'accent', { tiny: true, nodot: true }) : null,
              liveBadge),
            sampleEl)),
        el('div', { class: 'gx-sni-card__right' },
          el('span', { class: 'gx-sni-sw', 'aria-hidden': 'true' }))),
      el('div', { class: 'gx-sni-card__foot' },
        footLeft,
        statsEl),
      usersSlot);

      paintPresetCardLive(p.id);
      if (ctx.params && ctx.params.get('preset') === p.id) {
        card.classList.add('is-focus-jump');
        setTimeout(() => {
          if (card.scrollIntoView) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
          setTimeout(() => card.classList.remove('is-focus-jump'), 1600);
        }, 60);
      }
      presetGrid.append(card);
    };

    presets.forEach((p) => appendPresetOrBlockCard(p, false));
    (Array.isArray(sniDraft.custom_blocks) ? sniDraft.custom_blocks : []).forEach((cb) => {
      appendPresetOrBlockCard(cb, true);
    });

    const atBlockLimit = (Array.isArray(sniDraft.custom_blocks) ? sniDraft.custom_blocks.length : 0) >= MAX_CUSTOM_BLOCKS;
    const addBlockTile = el('button', {
      type: 'button',
      class: 'gx-sni-card gx-sni-card--add',
      disabled: atBlockLimit ? true : null,
      title: atBlockLimit ? t('ui_sni_cb_max_err', String(MAX_CUSTOM_BLOCKS)) : t('ui_sni_cb_tile_title'),
      onclick: () => openCustomBlockSheet(null),
    },
    el('span', { class: 'gx-sni-card__ic', 'aria-hidden': 'true' }, icon('plus', 18)),
    el('span', { class: 'gx-sni-card--add__t', text: t('ui_sni_cb_tile_title') }),
    el('span', { class: 'gx-sni-card--add__d', text: t('ui_sni_cb_tile_desc') }));
    presetGrid.append(addBlockTile);

    syncWarpPillsVisibility();

    unsavedChip = U.chip(t('ui_flt_unsaved_chip'), 'warning', { tiny: true });
    unsavedChip.hidden = !sniDirty;

    host.append(U.sec(
      t('ui_sni_presets_title'),
      t('ui_sni_presets_desc'),
      [presetGrid],
      {
        icon: 'list-check',
        chips: [unsavedChip],
        acts: [
          U.btn(t('ui_sni_cb_btn_add'), 'primary', () => openCustomBlockSheet(null), {
            icon: 'plus',
            dis: atBlockLimit,
          }),
        ],
      },
    ));

    // 3. Authorized Devices & Per-User SNI Proxy Access (filter chips, search, CGNAT /24, prune, U.fogBox)
    const usersAccessSlot = el('div', { class: 'gx-sni-uaccess' });
    const devUserChipsSlot = el('div');
    const devicesSlot = el('div', { class: 'gx-sni-devwrap' });
    let lastDevicesVisibleCount = 0;
    let devicesFog = null;

    const toggleUserSni = async (uItem, swBtn) => {
      if (!uItem || inFlightUsers.has(uItem.id)) return;
      const nextOn = !uItem.sni_enabled;
      inFlightUsers.add(uItem.id);
      if (swBtn) swBtn.disabled = true;
      try {
        const res = await ctx.api.post('/users/sni', { id: uItem.id, sni_enabled: nextOn }, { busy: t('ui_svc_applying') });
        toast(nextOn ? t('ui_usr_sni_on_toast', uItem.name || uItem.id) : t('ui_usr_sni_off_toast', uItem.name || uItem.id));
        const nextSni = res && res.data && res.data.sni;
        inFlightUsers.delete(uItem.id);
        if (nextSni && sniLiveState) {
          sniLiveState.applyStatus(nextSni);
        } else {
          uItem.sni_enabled = nextOn;
          paintUsersAccessStrip();
          paintAuthorizedDevices();
        }
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        inFlightUsers.delete(uItem.id);
        if (swBtn) swBtn.disabled = false;
      }
    };

    const toggleDeviceSni = async (dev, swBtn) => {
      if (!dev || !dev.prefix || inFlightPrefixes.has(dev.prefix)) return;
      const nextOn = !dev.device_sni_enabled;
      inFlightPrefixes.add(dev.prefix);
      if (swBtn) swBtn.disabled = true;
      try {
        const res = await ctx.api.post('/sni/devices/toggle', { prefix: dev.prefix, enabled: nextOn }, { busy: t('ui_svc_applying') });
        toast(nextOn ? t('ui_usr_dev_toggled_on', dev.ip || dev.prefix) : t('ui_usr_dev_toggled_off', dev.ip || dev.prefix));
        const nextSni = res && res.data;
        inFlightPrefixes.delete(dev.prefix);
        if (nextSni && sniLiveState) {
          sniLiveState.applyStatus(nextSni);
        } else {
          dev.device_sni_enabled = nextOn;
          paintAuthorizedDevices();
        }
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        inFlightPrefixes.delete(dev.prefix);
        if (swBtn) swBtn.disabled = false;
      }
    };

    const userDisplayName = (uid, fallbackName = '') => {
      if (uid === '_admin') return t('ui_usr_admin_badge');
      if (uid === '_dot') return 'DoT';
      return String(fallbackName || uid || '—');
    };

    const paintUsersAccessStrip = () => {
      usersAccessSlot.innerHTML = '';
      if (!usersAccessList.length) return;
      usersAccessList.forEach((uItem) => {
        const isOn = uItem.sni_enabled !== false;
        const label = userDisplayName(uItem.id, uItem.name);
        const sw = buildInlineSwitch(
          isOn,
          `${label} — SNI Proxy`,
          (btn) => toggleUserSni(uItem, btn),
          inFlightUsers.has(uItem.id),
        );
        usersAccessSlot.append(el('div', { class: `gx-sni-upill${isOn ? '' : ' is-off'}` },
          sw,
          el('span', { text: label }),
          Number(uItem.devices_count) > 0
            ? el('span', { class: 'gx-sni-upill__cnt', text: t('ui_usr_dev_cnt', fmtNum(uItem.devices_count)) })
            : null));
      });
    };

    const paintDevUserChips = () => {
      const seen = new Map();
      usersAccessList.forEach((u) => {
        if (u && u.id) seen.set(u.id, userDisplayName(u.id, u.name));
      });
      authDevicesList.forEach((dev) => {
        if (dev && dev.user_id && !seen.has(dev.user_id)) {
          seen.set(dev.user_id, userDisplayName(dev.user_id, dev.user_name));
        }
      });
      const ordered = [];
      if (seen.has('_admin')) ordered.push(['_admin', seen.get('_admin')]);
      seen.forEach((lbl, uid) => {
        if (uid !== '_admin' && uid !== '_dot') ordered.push([uid, lbl]);
      });
      if (seen.has('_dot')) ordered.push(['_dot', seen.get('_dot')]);

      if (devUserFilter !== 'all' && !seen.has(devUserFilter)) {
        devUserFilter = 'all';
      }

      devUserChipsSlot.textContent = '';
      if (!ordered.length) return;
      const segItems = [
        {
          label: t('ui_sni_dev_flt_all'),
          on: devUserFilter === 'all',
          pick: () => {
            devUserFilter = 'all';
            paintDevUserChips();
            paintAuthorizedDevices();
          },
        },
        ...ordered.map(([uid, lbl]) => ({
          label: lbl,
          on: devUserFilter === uid,
          pick: () => {
            devUserFilter = uid;
            paintDevUserChips();
            paintAuthorizedDevices();
          },
        })),
      ];
      devUserChipsSlot.append(U.seg(segItems, { wrap: true }));
    };

    const SNI_DEV_COLS = 'minmax(120px, 1.1fr) minmax(172px, 1.35fr) minmax(146px, 1.35fr) 156px 108px';
    const getDevTableOpts = () => ({
      cols: SNI_DEV_COLS,
      minW: '702px',
      compact: true,
      keepGrid: typeof window !== 'undefined' ? window.innerWidth > 700 : true,
    });
    const devTableHeaders = () => [
      t('ui_sni_auth_th_user'),
      t('ui_usr_dev_th_ip'),
      t('ui_usr_dev_th_act'),
      t('ui_usr_dev_th_sni'),
      { label: t('ui_usr_th_sni'), al: 'right' },
    ];

    let devStructSig = '';
    const devRowRefs = new Map();
    const cgnatGroupRefs = new Map();

    const deviceRefKey = (dev) => `${(dev && dev.user_id) || ''}::${(dev && (dev.prefix || dev.ip)) || ''}`;

    const buildDeviceRowObj = (dev) => {
      const uLabel = userDisplayName(dev.user_id, dev.user_name);
      const userSniOn = dev.user_sni_enabled !== false;
      const devSniOn = dev.device_sni_enabled !== false;
      const lastMs = Number(dev.last_seen_ms) || (Number(dev.last_seen) ? Number(dev.last_seen) * 1000 : 0);
      const isActNow = Number(dev.active_conns) > 0;
      const dotAct = el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true', hidden: !isActNow });
      const agoEl = el('span', { text: lastMs > 0 ? live.formatAgeMs(lastMs) : '—' });
      if (lastMs > 0) agoEl.dataset.agoTs = String(lastMs);
      const hostEl = el('span', {
        class: 'gx-usr-live__dom gx-mono',
        text: dev.last_host || '',
        title: dev.last_host || '',
        hidden: !dev.last_host,
      });
      const actNode = el('div', { class: 'gx-dev-ipcell' },
        el('div', { class: 'gx-usr-live' }, dotAct, agoEl),
        hostEl);

      const ipNode = el('div', { class: 'gx-dev-ipcell' },
        el('div', { class: 'gx-dev-iprow' },
          el('span', { class: 'gx-mono gx-dev-ip', text: dev.ip || dev.prefix || '—', title: dev.prefix || dev.ip || '' }),
          dev.proto ? U.chip(String(dev.proto), 'default', { tiny: true, nodot: true }) : null));

      const sniDown = Number(dev.bytes_down) || 0;
      const sniUp = Number(dev.bytes_up) || 0;
      const sniConns = Number(dev.conns) || 0;
      const dotTraf = el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true', hidden: !isActNow });
      const trafTxt = el('span', { text: (sniDown + sniUp) > 0 ? `↓ ${fmtBytes(sniDown)} · ↑ ${fmtBytes(sniUp)}` : fmtBytes(0) });
      const connsEl = el('div', {
        class: 'gx-usr-snitraf__sub',
        text: sniConns > 0 ? t('ui_sni_conns_short', fmtNum(sniConns)) : '',
        hidden: !(sniConns > 0),
      });
      const trafWrap = el('div', { class: `gx-usr-snitraf${(sniDown + sniUp) === 0 ? ' is-idle' : ''}` },
        el('div', { class: 'gx-usr-snitraf__top' }, dotTraf, trafTxt),
        connsEl);

      const sw = buildInlineSwitch(
        devSniOn,
        `${dev.ip || dev.prefix} — SNI Proxy`,
        (btn) => toggleDeviceSni(dev, btn),
        !userSniOn || inFlightPrefixes.has(dev.prefix),
      );
      const swCell = el('div', { class: 'gx-dev-ipcell' },
        sw,
        !userSniOn ? el('span', { class: 'gx-dev-hint', text: t('ui_usr_dev_user_off') }) : null);

      devRowRefs.set(deviceRefKey(dev), {
        dotAct,
        agoEl,
        hostEl,
        trafWrap,
        dotTraf,
        trafTxt,
        connsEl,
      });

      return {
        dim: !userSniOn || !devSniOn,
        cells: [
          { text: uLabel, b: true },
          { node: ipNode },
          { node: actNode },
          { node: trafWrap },
          { node: swCell, al: 'right' },
        ],
      };
    };

    const patchDeviceRowInPlace = (dev) => {
      const ref = devRowRefs.get(deviceRefKey(dev));
      if (!ref) return;
      const isActNow = Number(dev.active_conns) > 0;
      const lastMs = Number(dev.last_seen_ms) || (Number(dev.last_seen) ? Number(dev.last_seen) * 1000 : 0);
      ref.dotAct.hidden = !isActNow;
      ref.agoEl.textContent = lastMs > 0 ? live.formatAgeMs(lastMs) : '—';
      if (lastMs > 0) ref.agoEl.dataset.agoTs = String(lastMs);
      else delete ref.agoEl.dataset.agoTs;
      const nextHost = String(dev.last_host || '');
      if (ref.hostEl.textContent !== nextHost) {
        ref.hostEl.textContent = nextHost;
        ref.hostEl.title = nextHost;
      }
      ref.hostEl.hidden = !nextHost;

      const sniDown = Number(dev.bytes_down) || 0;
      const sniUp = Number(dev.bytes_up) || 0;
      const sniTot = sniDown + sniUp;
      const sniConns = Number(dev.conns) || 0;
      ref.trafWrap.classList.toggle('is-idle', sniTot === 0);
      ref.dotTraf.hidden = !isActNow;
      const nextTraf = sniTot > 0 ? `↓ ${fmtBytes(sniDown)} · ↑ ${fmtBytes(sniUp)}` : fmtBytes(0);
      if (ref.trafTxt.textContent !== nextTraf) ref.trafTxt.textContent = nextTraf;
      const nextConns = sniConns > 0 ? t('ui_sni_conns_short', fmtNum(sniConns)) : '';
      if (ref.connsEl.textContent !== nextConns) ref.connsEl.textContent = nextConns;
      ref.connsEl.hidden = !(sniConns > 0);
    };

    const computeGroupMetrics = (g) => {
      let sumDown = 0;
      let sumUp = 0;
      let sumActive = 0;
      let maxLastMs = 0;
      g.items.forEach((it) => {
        sumDown += Number(it.bytes_down) || 0;
        sumUp += Number(it.bytes_up) || 0;
        sumActive += Number(it.active_conns) || 0;
        const lm = Number(it.last_seen_ms) || (Number(it.last_seen) ? Number(it.last_seen) * 1000 : 0);
        if (lm > maxLastMs) maxLastMs = lm;
      });
      return { sumDown, sumUp, sumActive, maxLastMs };
    };

    const patchCgnatGroupInPlace = (g) => {
      const ref = cgnatGroupRefs.get(g.key);
      if (!ref) return;
      const { sumDown, sumUp, sumActive, maxLastMs } = computeGroupMetrics(g);
      const sumTot = sumDown + sumUp;
      const nextCnt = t('ui_sni_dev_cgnat_cnt', fmtNum(g.items.length));
      if (ref.cntTxt.textContent !== nextCnt) ref.cntTxt.textContent = nextCnt;
      ref.liveDot.hidden = !(sumActive > 0);
      const nextTraf = sumTot > 0 ? `↓ ${fmtBytes(sumDown)} · ↑ ${fmtBytes(sumUp)}` : fmtBytes(0);
      if (ref.trafEl.textContent !== nextTraf) ref.trafEl.textContent = nextTraf;
      ref.trafEl.classList.toggle('is-idle', sumTot === 0);
      ref.agoEl.textContent = maxLastMs > 0 ? live.formatAgeMs(maxLastMs) : '—';
      if (maxLastMs > 0) ref.agoEl.dataset.agoTs = String(maxLastMs);
      else delete ref.agoEl.dataset.agoTs;
    };

    const devItemSig = (d) => `${deviceRefKey(d)}:${d.user_sni_enabled !== false ? 1 : 0}:${d.device_sni_enabled !== false ? 1 : 0}:${inFlightPrefixes.has(d.prefix) ? 1 : 0}:${d.proto || ''}:${d.user_name || ''}`;

    const paintAuthorizedDevices = (forceRebuild = false) => {
      if (!authDevicesList.length) {
        if (!forceRebuild && devStructSig === 'empty-all' && devicesSlot.childElementCount > 0) return;
        devRowRefs.clear();
        cgnatGroupRefs.clear();
        devStructSig = 'empty-all';
        devicesSlot.innerHTML = '';
        lastDevicesVisibleCount = 0;
        devicesSlot.append(el('div', { class: 'gx-ov-empty', text: t('ui_sni_auth_empty') }));
        if (devicesFog) devicesFog.sync(0);
        return;
      }

      const q = devSearchQuery.trim().toLowerCase();
      const filtered = authDevicesList.filter((dev) => {
        if (devUserFilter !== 'all' && dev.user_id !== devUserFilter) return false;
        if (q) {
          const hay = [
            dev.ip, dev.prefix, dev.user_name, dev.user_id,
            userDisplayName(dev.user_id, dev.user_name),
            dev.last_host, dev.proto,
          ].filter(Boolean).join(' ').toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      if (!filtered.length) {
        const emptySig = `empty-flt|${devUserFilter}|${q}`;
        if (!forceRebuild && devStructSig === emptySig && devicesSlot.childElementCount > 0) return;
        devRowRefs.clear();
        cgnatGroupRefs.clear();
        devStructSig = emptySig;
        devicesSlot.innerHTML = '';
        lastDevicesVisibleCount = 0;
        devicesSlot.append(el('div', { class: 'gx-ov-empty', text: t('ui_sni_dev_flt_empty') }));
        if (devicesFog) devicesFog.sync(0);
        return;
      }

      let groups = [];
      let ungrouped = [];
      if (devGroupCgnat) {
        const buckets = new Map();
        filtered.forEach((dev) => {
          const sub = ipv4Subnet24(dev.ip || dev.prefix);
          if (!sub) {
            ungrouped.push(dev);
            return;
          }
          const gKey = `${dev.user_id || ''}::${sub}`;
          if (!buckets.has(gKey)) {
            buckets.set(gKey, {
              key: gKey,
              subnet: sub,
              user_id: dev.user_id || '',
              user_name: dev.user_name || '',
              items: [],
            });
          }
          buckets.get(gKey).items.push(dev);
        });
        buckets.forEach((g) => {
          if (g.items.length >= 2) groups.push(g);
          else ungrouped.push(g.items[0]);
        });
      }

      const curDevTableOpts = getDevTableOpts();
      const kgFlag = curDevTableOpts.keepGrid ? 1 : 0;
      const useGrouped = groups.length > 0;
      const nextStructSig = useGrouped
        ? `g|${kgFlag}|${devUserFilter}|${q}|${groups.map((g) => `${g.key}[${g.items.map(devItemSig).join(',')}]`).join(';')}|${ungrouped.map(devItemSig).join(',')}`
        : `t|${kgFlag}|${devUserFilter}|${q}|${filtered.map(devItemSig).join(',')}`;

      if (!forceRebuild && nextStructSig === devStructSig && devicesSlot.childElementCount > 0) {
        if (useGrouped) {
          groups.forEach((g) => {
            patchCgnatGroupInPlace(g);
            g.items.forEach(patchDeviceRowInPlace);
          });
          ungrouped.forEach(patchDeviceRowInPlace);
        } else {
          filtered.forEach(patchDeviceRowInPlace);
        }
        return;
      }

      devRowRefs.clear();
      cgnatGroupRefs.clear();
      devStructSig = nextStructSig;
      devicesSlot.innerHTML = '';

      if (useGrouped) {
        const stack = el('div', { class: 'gx-sni-devstack' });
        const sharedHead = el('div', { class: 'gx-tbl__h gx-sni-devhead' },
          devTableHeaders().map((hCol) => {
            const lbl = typeof hCol === 'string' ? hCol : hCol.label;
            const isR = typeof hCol === 'object' && hCol.al === 'right';
            return el('span', { class: isR ? 'gx-tbl__c--r' : null, text: lbl });
          }));
        stack.append(sharedHead);

        groups.forEach((g) => {
          const isOpen = expandedCgnatGroups.has(g.key);
          const { sumDown, sumUp, sumActive, maxLastMs } = computeGroupMetrics(g);
          const sumTot = sumDown + sumUp;
          const uLabel = userDisplayName(g.user_id, g.user_name);

          const bodyEl = el('div', { class: 'gx-cgnat-grp__body gx-cgnat-grp__body--sni', hidden: !isOpen },
            U.table(devTableHeaders(), g.items.map(buildDeviceRowObj), {
              ...curDevTableOpts,
              noHead: true,
              cls: 'gx-sni-devtbl--nohead',
            }));

          const chevWrap = el('span', { class: 'gx-cgnat-grp__chev', 'aria-hidden': 'true' }, icon(isOpen ? 'chevron-down' : 'chevron-right', 14));
          const cntChip = U.chip(t('ui_sni_dev_cgnat_cnt', fmtNum(g.items.length)), 'default', { tiny: true, nodot: true });
          const cntTxt = cntChip.querySelector('.gx-chip__t') || cntChip;
          const liveDot = el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true', hidden: !(sumActive > 0) });
          const trafEl = el('span', {
            class: `gx-cgnat-cell gx-cgnat-cell--traf${sumTot === 0 ? ' is-idle' : ''}`,
            text: sumTot > 0 ? `↓ ${fmtBytes(sumDown)} · ↑ ${fmtBytes(sumUp)}` : fmtBytes(0),
          });
          const agoEl = el('span', {
            class: 'gx-cgnat-cell gx-cgnat-cell--age gx-dev-hint',
            text: maxLastMs > 0 ? live.formatAgeMs(maxLastMs) : '—',
          });
          if (maxLastMs > 0) agoEl.dataset.agoTs = String(maxLastMs);

          cgnatGroupRefs.set(g.key, { cntTxt, liveDot, trafEl, agoEl });

          const headBtn = el('button', {
            type: 'button',
            class: 'gx-cgnat-grp__head gx-cgnat-grp__head--sni',
            'aria-expanded': String(isOpen),
            onclick: () => {
              const next = !expandedCgnatGroups.has(g.key);
              if (next) expandedCgnatGroups.add(g.key);
              else expandedCgnatGroups.delete(g.key);
              bodyEl.hidden = !next;
              headBtn.setAttribute('aria-expanded', String(next));
              chevWrap.textContent = '';
              chevWrap.append(icon(next ? 'chevron-down' : 'chevron-right', 14));
            },
          },
          el('span', { class: 'gx-cgnat-cell gx-cgnat-cell--user' },
            chevWrap,
            el('strong', { class: 'gx-cgnat-cell__name', text: uLabel, title: uLabel })),
          el('span', { class: 'gx-cgnat-cell gx-cgnat-cell--net' },
            U.chip(g.subnet, 'accent', { tiny: true, mono: true, nodot: true })),
          el('span', { class: 'gx-cgnat-cell gx-cgnat-cell--cnt' },
            cntChip,
            liveDot),
          trafEl,
          agoEl);

          stack.append(el('div', { class: 'gx-cgnat-grp' }, headBtn, bodyEl));
        });

        if (ungrouped.length) {
          stack.append(U.table(devTableHeaders(), ungrouped.map(buildDeviceRowObj), {
            ...curDevTableOpts,
            noHead: true,
            cls: 'gx-sni-devtbl--nohead',
          }));
        }
        devicesSlot.append(stack);
        lastDevicesVisibleCount = groups.length + ungrouped.length;
        if (devicesFog) devicesFog.sync(lastDevicesVisibleCount);
        return;
      }

      devicesSlot.append(U.table(devTableHeaders(), filtered.map(buildDeviceRowObj), curDevTableOpts));
      lastDevicesVisibleCount = filtered.length;
      if (devicesFog) devicesFog.sync(lastDevicesVisibleCount);
    };

    const devSearchInp = U.input({
      value: devSearchQuery,
      ph: t('ui_sni_dev_search_ph'),
      onInput: (val) => {
        devSearchQuery = String(val || '');
        if (devSearchTimer) clearTimeout(devSearchTimer);
        devSearchTimer = setTimeout(() => {
          devSearchTimer = null;
          paintAuthorizedDevices();
        }, 80);
      },
    });
    devSearchInp.dataset.focusKey = 'sni-dev-search';
    devSearchInp.dataset.searchInput = '1';

    const cgnatSwBtn = buildInlineSwitch(
      devGroupCgnat,
      t('ui_sni_dev_cgnat_lbl'),
      (btn) => {
        devGroupCgnatTouched = true;
        devGroupCgnat = !devGroupCgnat;
        btn.setAttribute('aria-checked', String(devGroupCgnat));
        paintAuthorizedDevices();
      },
    );
    const cgnatTogglePill = el('div', { class: 'gx-sni-upill' },
      cgnatSwBtn,
      el('span', { text: t('ui_sni_dev_cgnat_lbl') }));

    const runPruneDevices = async (_ev, btn) => {
      if (btn) btn.disabled = true;
      try {
        const body = { mode: 'inactive' };
        if (devUserFilter && devUserFilter !== 'all') body.user_id = devUserFilter;
        const res = await ctx.api.post('/sni/devices/prune', body, { busy: t('ui_svc_applying') });
        const payload = (res && res.data) || {};
        const nextSni = payload.sni || (Array.isArray(payload.authorized_devices) ? payload : null);
        const pruned = Number(payload.pruned ?? payload.removed ?? 0);
        toast(pruned > 0 ? t('ui_sni_dev_prune_cnt', fmtNum(pruned)) : t('ui_sni_dev_prune_ok'));
        if (nextSni && sniLiveState) {
          sniLiveState.applyStatus(nextSni);
        } else {
          await ctx.refresh();
        }
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const devToolbar = el('div', { class: 'gx-plain' },
      devUserChipsSlot,
      el('div', { class: 'gx-sni-devbar' },
        el('div', { class: 'gx-sni-devsearch' }, devSearchInp),
        cgnatTogglePill,
        U.btn(t('ui_sni_dev_prune_btn'), 'tertiary', runPruneDevices, { icon: 'trash-bin', md: true })));

    devicesFog = U.fogBox('sni-devices', devicesSlot, {
      limit: 5,
      totalCount: () => lastDevicesVisibleCount,
      surface: 'card',
    });

    paintUsersAccessStrip();
    paintDevUserChips();
    paintAuthorizedDevices();

    host.append(U.sec(
      t('ui_sni_auth_sec_title'),
      t('ui_sni_auth_sec_desc', String(liveSni.auth_ttl_hours || 24)),
      [
        usersAccessList.length ? el('div', { class: 'gx-plain' },
          el('div', { class: 'gx-field__lbl', text: t('ui_sni_auth_users_lbl') }),
          usersAccessSlot) : null,
        devToolbar,
        devicesFog,
      ].filter(Boolean),
      { icon: 'smartphone' },
    ));

    // Live SSE Pulse Consumer (updates ONLY telemetry DOM refs, NEVER touches sniDraft)
    const applyLiveStatus = (nextStatus) => {
      if (!nextStatus || typeof nextStatus !== 'object') return;
      liveSni.enabled = nextStatus.enabled !== undefined ? Boolean(nextStatus.enabled) : liveSni.enabled;
      liveSni.running = nextStatus.running !== undefined ? Boolean(nextStatus.running) : liveSni.running;
      syncLiveChip(Boolean(live.getState().connected));
      if (nextStatus.authorized_clients_count !== undefined) {
        liveSni.authorized_clients_count = Number(nextStatus.authorized_clients_count) || 0;
      }
      if (nextStatus.total_domains !== undefined) {
        liveSni.total_domains = Number(nextStatus.total_domains) || 0;
      }
      if (nextStatus.warp_detected !== undefined) {
        liveSni.warp_detected = Boolean(nextStatus.warp_detected);
        syncWarpPillsVisibility();
      }
      if (nextStatus.stats && typeof nextStatus.stats === 'object') {
        liveSni.stats = { ...(liveSni.stats || {}), ...nextStatus.stats };
      }
      if (Array.isArray(nextStatus.presets)) {
        nextStatus.presets.forEach((p) => {
          if (p && p.id) {
            presetDataMap.set(p.id, { ...(presetDataMap.get(p.id) || {}), ...p });
            paintPresetCardLive(p.id);
          }
        });
      }
      if (Array.isArray(nextStatus.custom_blocks)) {
        nextStatus.custom_blocks.forEach((cb) => {
          if (cb && cb.id) {
            const prev = presetDataMap.get(cb.id) || {};
            presetDataMap.set(cb.id, {
              ...prev,
              bytes_down: cb.bytes_down,
              bytes_up: cb.bytes_up,
              conns: cb.conns,
              active_conns: cb.active_conns,
              windows: cb.windows,
              users: cb.users,
              active_domains: cb.active_domains,
              custom: true,
            });
            paintPresetCardLive(cb.id);
          }
        });
      }
      if (Array.isArray(nextStatus.users_access)) {
        usersAccessList = [...nextStatus.users_access];
        paintUsersAccessStrip();
        paintDevUserChips();
      }
      if (Array.isArray(nextStatus.authorized_devices)) {
        authDevicesList = [...nextStatus.authorized_devices];
        paintDevUserChips();
        paintAuthorizedDevices();
      }
      paintHeroMetrics();
      paintDiagBanners();
    };

    const applyPulseEvent = (ev) => {
      if (!ev) return;
      if (ev.type === 'status' || ev.type === 'hello') {
        const st = live.getState();
        syncLiveChip(Boolean(ev.connected !== false && st.connected));
      }
      if (ev.type === 'pulse' && ev.sni_live && typeof ev.sni_live === 'object') {
        const sl = ev.sni_live;
        liveSni.enabled = sl.enabled !== undefined ? Boolean(sl.enabled) : liveSni.enabled;
        liveSni.running = sl.running !== undefined ? Boolean(sl.running) : liveSni.running;
        syncLiveChip(true);
        if (sl.authorized_clients_count !== undefined) {
          liveSni.authorized_clients_count = Number(sl.authorized_clients_count) || 0;
        }
        const prevDeniedAcl = Number((liveSni.stats && liveSni.stats.conns_denied_acl) || 0);
        liveSni.stats = {
          ...(liveSni.stats || {}),
          active_conns: Number(sl.active_conns) || 0,
          conns_total: Number(sl.conns_total) || 0,
          conns_denied_acl: sl.conns_denied_acl !== undefined
            ? (Number(sl.conns_denied_acl) || 0)
            : prevDeniedAcl,
          conns_denied_sni: sl.conns_denied_sni !== undefined
            ? (Number(sl.conns_denied_sni) || 0)
            : Number((liveSni.stats && liveSni.stats.conns_denied_sni) || 0),
          dial_errors: sl.dial_errors !== undefined
            ? (Number(sl.dial_errors) || 0)
            : Number((liveSni.stats && liveSni.stats.dial_errors) || 0),
          bytes_down: Number(sl.bytes_down) || 0,
          bytes_up: Number(sl.bytes_up) || 0,
          windows: sl.windows || (liveSni.stats && liveSni.stats.windows) || {},
        };
        if (liveSni.stats.conns_denied_acl !== prevDeniedAcl) {
          paintDiagBanners();
        }
        if (sl.presets && typeof sl.presets === 'object') {
          Object.entries(sl.presets).forEach(([pid, pPatch]) => {
            if (!pPatch || typeof pPatch !== 'object') return;
            const prev = presetDataMap.get(pid);
            if (!prev) return;
            const merged = { ...prev, ...pPatch };
            if (pPatch.windows && typeof pPatch.windows === 'object') {
              const prevWins = (prev.windows && typeof prev.windows === 'object') ? prev.windows : {};
              const nextWins = { ...prevWins };
              Object.entries(pPatch.windows).forEach(([wk, wPatch]) => {
                if (!wPatch || typeof wPatch !== 'object') return;
                const prevW = (prevWins[wk] && typeof prevWins[wk] === 'object') ? prevWins[wk] : {};
                const wNext = { ...prevW, ...wPatch };
                const wBytes = Number(wNext.bytes_total) || ((Number(wNext.bytes_down) || 0) + (Number(wNext.bytes_up) || 0));
                const wConns = Number(wNext.conns) || 0;
                if (Array.isArray(wPatch.users)) {
                  wNext.users = wPatch.users;
                } else if (wBytes === 0 && wConns === 0) {
                  wNext.users = [];
                } else if (Array.isArray(prevW.users)) {
                  wNext.users = prevW.users;
                }
                nextWins[wk] = wNext;
              });
              merged.windows = nextWins;
            }
            presetDataMap.set(pid, merged);
            paintPresetCardLive(pid);
          });
        }
        if (Array.isArray(sl.devices)) {
          const devKey = (dObj) => String((dObj && (dObj.prefix || dObj.ip)) || '');
          const totalAuth = Number(sl.authorized_clients_count) || 0;
          const truncatedPulse = sl.devices.length >= 16
            || (sl.devices.length === 8 && authDevicesList.length > 8 && totalAuth > 8);
          if (truncatedPulse) {
            const incomingKeys = new Set();
            const mergedDevs = [];
            sl.devices.forEach((dObj) => {
              const k = devKey(dObj);
              if (k) incomingKeys.add(k);
              mergedDevs.push(dObj);
            });
            authDevicesList.forEach((oldDev) => {
              const k = devKey(oldDev);
              if (!k || !incomingKeys.has(k)) {
                const copy = { ...oldDev };
                const uLive = ev.users_live && copy.user_id ? ev.users_live[copy.user_id] : null;
                if (uLive && typeof uLive.sni_enabled === 'boolean') {
                  copy.user_sni_enabled = uLive.sni_enabled;
                  copy.effective_allowed = Boolean(copy.user_sni_enabled && copy.device_sni_enabled !== false);
                }
                mergedDevs.push(copy);
              }
            });
            authDevicesList = mergedDevs;
          } else {
            authDevicesList = [...sl.devices];
          }
          paintAuthorizedDevices();
        }
        if (ev.users_live && typeof ev.users_live === 'object' && usersAccessList.length) {
          let uaDirty = false;
          usersAccessList.forEach((ua) => {
            const p = ev.users_live[ua.id];
            if (!p) return;
            if (typeof p.sni_enabled === 'boolean' && ua.sni_enabled !== p.sni_enabled) {
              ua.sni_enabled = p.sni_enabled;
              uaDirty = true;
            }
            if (p.devices_count !== undefined && Number(ua.devices_count) !== Number(p.devices_count)) {
              ua.devices_count = Number(p.devices_count) || 0;
              uaDirty = true;
            }
          });
          if (uaDirty) paintUsersAccessStrip();
        }
        paintHeroMetrics();
      }
    };

    let sniHiddenPulse = null;
    const handleSniLiveEvent = (ev) => {
      if (!ev) return;
      if (document.hidden) {
        if (ev.type === 'pulse') sniHiddenPulse = ev;
        return;
      }
      applyPulseEvent(ev);
    };

    sniVisHandler = () => {
      if (document.hidden || activeSniHost !== host) return;
      live.tickClocks(host);
      if (sniHiddenPulse) {
        const pending = sniHiddenPulse;
        sniHiddenPulse = null;
        applyPulseEvent(pending);
      }
    };
    document.addEventListener('visibilitychange', sniVisHandler);

    sniLiveState = { applyStatus: applyLiveStatus };
    live.acquire('sni');
    unsubSniLive = live.subscribe(handleSniLiveEvent);
    sniClockTimer = setInterval(() => {
      if (!document.hidden) live.tickClocks(host);
    }, 1000);
    const cachedPulse = live.getLastPulse();
    if (cachedPulse) handleSniLiveEvent({ type: 'pulse', ...cachedPulse });

    // 4. Collapsible Settings: Custom Domains, Default Exclusions & External HTTPS Domain Lists
    const countCustomBadge = () => parseSniLines(sniDraft.customText).length
      + parseSniLines(sniDraft.excludeText).length
      + normalizeExtLists(sniDraft.external_lists).filter((x) => x.enabled !== false).length;

    const customCountChip = U.chip(String(countCustomBadge()), 'accent', { tiny: true, nodot: true });
    customCountChip.hidden = countCustomBadge() === 0;
    syncCustomChip = () => {
      const total = countCustomBadge();
      const tNode = customCountChip.querySelector('.gx-chip__t') || customCountChip;
      tNode.textContent = String(total);
      customCountChip.hidden = total === 0;
    };

    customTa = U.input({
      tag: 'textarea',
      mono: true,
      rows: 4,
      value: sniDraft.customText,
      ph: 'gemini.google.com\nfull:api.github.com',
      onInput: (val) => {
        sniDraft.customText = val;
        syncCustomChip();
        syncDirtyState();
      },
    });
    excludeTa = U.input({
      tag: 'textarea',
      mono: true,
      rows: 4,
      value: sniDraft.excludeText,
      ph: 'update.example.com',
      onInput: (val) => {
        sniDraft.excludeText = val;
        syncCustomChip();
        syncDirtyState();
      },
    });

    // Default Compatibility Exclusions switch
    const defExclSlot = el('div');
    const paintDefExclSw = () => {
      defExclSlot.textContent = '';
      defExclSlot.append(U.sw(
        t('ui_sni_def_excl_t'),
        t('ui_sni_def_excl_d'),
        Boolean(sniDraft.default_excludes_enabled),
        (v) => {
          sniDraft.default_excludes_enabled = Boolean(v);
          paintDefExclSw();
          syncDirtyState();
        },
        { top: true, last: true },
      ));
    };
    paintDefExclSw();

    // External HTTPS Domain Lists block
    const extCatalog = Array.isArray(liveSni.external_catalog) && liveSni.external_catalog.length
      ? liveSni.external_catalog
      : DEFAULT_EXT_CATALOG;
    const extCatalogSlot = el('div', { class: 'gx-plain' });
    const extListSlot = el('div', { class: 'gx-plain' });

    const findExtByCatalog = (cat) => sniDraft.external_lists.find(
      (it) => it.id === cat.id || String(it.url || '').trim() === String(cat.url || '').trim(),
    );

    const paintExtListsBlock = () => {
      // Curated catalog 1-click toggles (e.g. itdoginfo — Geoblock)
      extCatalogSlot.textContent = '';
      extCatalog.forEach((cat, idx) => {
        const existing = findExtByCatalog(cat);
        const isCatOn = Boolean(existing && existing.enabled !== false);
        extCatalogSlot.append(U.sw(
          cat.name || cat.id,
          t('ui_sni_ext_cat_d'),
          isCatOn,
          (nextVal) => {
            const match = findExtByCatalog(cat);
            if (nextVal) {
              if (match) {
                match.enabled = true;
              } else {
                sniDraft.external_lists = [
                  ...sniDraft.external_lists,
                  {
                    id: cat.id,
                    name: cat.name || cat.id,
                    url: cat.url,
                    enabled: true,
                    rules_count: 0,
                    synced_at: null,
                    last_error: '',
                  },
                ];
              }
            } else if (match) {
              match.enabled = false;
            }
            paintExtListsBlock();
            syncCustomChip();
            syncDirtyState();
          },
          { top: idx === 0, last: idx === extCatalog.length - 1 },
        ));
      });

      // Active / configured external lists rows
      extListSlot.textContent = '';
      if (!sniDraft.external_lists.length) {
        extListSlot.append(el('div', { class: 'gx-dev-hint', text: t('ui_sni_ext_empty') }));
        return;
      }
      const listBox = el('div', { class: 'gx-domlist' });
      sniDraft.external_lists.forEach((item) => {
        const isOn = item.enabled !== false;
        let stChip = U.chip(t('ui_flt_src_pending'), 'warning', { tiny: true, nodot: true });
        if (item.last_error) {
          stChip = U.chip(t('ui_flt_src_error'), 'danger', { tiny: true, tip: item.last_error });
        } else if (Number(item.rules_count) > 0) {
          stChip = U.chip(`${fmtShort(item.rules_count)} ${t('ui_sni_ext_rules')}`, 'success', { tiny: true });
        } else if (!isOn) {
          stChip = U.chip(t('ui_flt_src_off'), 'default', { tiny: true, nodot: true });
        }
        const syncedStr = item.synced_at ? t('ui_sni_ext_synced', humanDate(item.synced_at)) : '';
        const sw = buildInlineSwitch(isOn, item.name || item.url, () => {
          item.enabled = !isOn;
          paintExtListsBlock();
          syncCustomChip();
          syncDirtyState();
        });
        const delBtn = U.btn('', 'ghost', () => {
          sniDraft.external_lists = sniDraft.external_lists.filter((x) => x !== item);
          paintExtListsBlock();
          syncCustomChip();
          syncDirtyState();
        }, { icon: 'trash-bin', tip: t('ui_sni_ext_del_tip') });

        const extTitle = item.name || hostFromUrl(item.url);
        listBox.append(el('div', { class: `gx-domrow${isOn ? '' : ' is-excluded'}` },
          sw,
          el('div', { class: 'gx-dev-ipcell gx-ext-ipcell' },
            el('span', { class: 'gx-domrow__name', text: extTitle, title: extTitle }),
            el('span', { class: 'gx-dev-hint gx-mono', text: hostFromUrl(item.url), title: item.url }),
            syncedStr ? el('span', { class: 'gx-dev-hint', text: syncedStr }) : null),
          el('div', { class: 'gx-domrow__meta' }, stChip, delBtn)));
      });
      extListSlot.append(listBox);
    };
    paintExtListsBlock();

    const extUrlInp = U.input({
      mono: true,
      max: 512,
      ph: t('ui_sni_ext_url_ph'),
      onEnter: () => addCustomExtList(),
    });
    const extNameInp = U.input({
      max: 64,
      ph: t('ui_sni_ext_name_ph'),
      onEnter: () => addCustomExtList(),
    });

    const addCustomExtList = () => {
      const url = String(extUrlInp.value || '').trim();
      if (!isValidHttpsUrl(url)) {
        toast(t('ui_sni_ext_bad_url'), '', 'danger');
        extUrlInp.focus();
        return;
      }
      if (sniDraft.external_lists.some((x) => String(x.url || '').trim() === url)) {
        toast(t('ui_sni_ext_dup_url'), '', 'warning');
        return;
      }
      const name = String(extNameInp.value || '').trim() || hostFromUrl(url);
      sniDraft.external_lists = [
        ...sniDraft.external_lists,
        {
          id: `ext_${Date.now().toString(36)}`,
          name,
          url,
          enabled: true,
          rules_count: 0,
          synced_at: null,
          last_error: '',
        },
      ];
      extUrlInp.value = '';
      extNameInp.value = '';
      paintExtListsBlock();
      syncCustomChip();
      syncDirtyState();
    };

    const runSyncExtLists = async (_ev, btn) => {
      const extPayload = buildExtListsPayload();
      if (extPayload.some((it) => !isValidHttpsUrl(it.url))) {
        toast(t('ui_sni_ext_bad_url'), '', 'danger');
        return;
      }
      if (btn) btn.disabled = true;
      try {
        const res = await ctx.api.post(
          '/sni/lists/sync',
          { external_lists: extPayload },
          { busy: t('ui_sni_ext_syncing') },
        );
        const payload = (res && res.data) || {};
        const nextStatus = payload.sni_status || payload.sni || payload;
        if (nextStatus && Array.isArray(nextStatus.external_lists)) {
          const syncedLists = normalizeExtLists(nextStatus.external_lists);
          sni.external_lists = syncedLists.map((it) => ({ ...it }));
          liveSni.external_lists = syncedLists.map((it) => ({ ...it }));
          sniDraft.external_lists = syncedLists.map((it) => ({ ...it }));
          paintExtListsBlock();
          syncCustomChip();
        } else {
          sni.external_lists = normalizeExtLists(sniDraft.external_lists).map((it) => ({ ...it }));
        }
        syncDirtyState();
        if (nextStatus && sniLiveState) {
          sniLiveState.applyStatus(nextStatus);
        }
        const syncResults = Array.isArray(payload.sync_results)
          ? payload.sync_results
          : (Array.isArray(nextStatus && nextStatus.sync_results) ? nextStatus.sync_results : []);
        const failed = syncResults.filter((r) => r && r.ok === false);
        if (failed.length > 0) {
          const firstFail = failed[0];
          const listObj = sniDraft.external_lists.find((x) => x.id === firstFail.id);
          const listName = (listObj && listObj.name) || firstFail.id || '';
          const detail = String(firstFail.error || '').trim();
          const msg = listName && detail ? `${listName}: ${detail}` : (detail || listName || t('ui_flt_src_error'));
          const tone = failed.length === syncResults.length ? 'danger' : 'warning';
          toast(msg, '', tone);
        } else {
          toast(t('ui_sni_ext_sync_ok'));
        }
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const extSectionBlock = el('div', { class: 'gx-plain' },
      el('div', { class: 'gx-sni-herobar' },
        el('div', { class: 'gx-dev-ipcell' },
          el('div', { class: 'gx-field__lbl', text: t('ui_sni_ext_title') }),
          el('div', { class: 'gx-dev-hint', text: t('ui_sni_ext_desc') })),
        U.btn(t('ui_sni_ext_sync_btn'), 'tertiary', runSyncExtLists, { icon: 'arrow-rotate-right', md: true })),
      extCatalogSlot,
      extListSlot,
      U.row([
        U.field(t('ui_sni_ext_url_lbl'), extUrlInp),
        U.field(t('ui_sni_ext_name_ph'), extNameInp, {
          opt: t('ui_field_optional'),
          btns: [U.btn(t('ui_sni_ext_add_btn'), 'tertiary', addCustomExtList, { icon: 'plus', md: true })],
        }),
      ], { min: '220px' }));

    const domainsDetails = el('details', {
      class: 'gx-sni-adv',
      open: sniDomainsOpen ? true : null,
      ontoggle: (ev) => { sniDomainsOpen = Boolean(ev.currentTarget && ev.currentTarget.open); },
    },
    el('summary', { class: 'gx-sni-adv__sum' },
      el('span', { class: 'gx-sni-adv__sl' },
        icon('chevron-right', 14, 'gx-sni-adv__chev'),
        icon('code', 15),
        el('span', { text: t('ui_sni_adv_domains_t') })),
      customCountChip),
    el('div', { class: 'gx-sni-adv__body' },
      U.row([
        U.field(t('ui_sni_custom_lbl'), customTa, { hint: t('ui_sni_custom_h') }),
        U.field(t('ui_sni_exclude_lbl'), excludeTa, { hint: t('ui_sni_exclude_h') }),
      ], { min: '240px' }),
      defExclSlot,
      extSectionBlock));

    host.append(domainsDetails);

    // 5. Collapsible Settings: Access Security & Egress Route
    const cidrsInp = U.input({
      mono: true,
      value: sniDraft.cidrsText,
      ph: '203.0.113.10/32',
      onInput: (val) => {
        sniDraft.cidrsText = val;
        syncDirtyState();
      },
    });

    const ttlSelect = U.select([
      { v: '6', l: t('ui_sni_ttl_6h') },
      { v: '24', l: t('ui_sni_ttl_24h') },
      { v: '72', l: t('ui_sni_ttl_72h') },
      { v: '168', l: t('ui_sni_ttl_7d') },
    ], String(sniDraft.auth_ttl_hours || 24), (val) => {
      sniDraft.auth_ttl_hours = Number(val) || 24;
      syncDirtyState();
    }, { aria: t('ui_sni_ttl_lbl') });

    const socks5Inp = U.input({
      mono: true,
      value: sniDraft.socks5_addr,
      ph: '127.0.0.1:1080',
      onInput: (val) => {
        sniDraft.socks5_addr = val;
        syncDirtyState();
      },
    });
    const socks5UserInp = U.input({
      mono: true,
      ac: 'off',
      max: 128,
      value: sniDraft.socks5_user,
      ph: t('ui_sni_socks5_user_ph'),
      onInput: (val) => {
        sniDraft.socks5_user = val;
        syncDirtyState();
      },
    });
    const hasSavedS5Pass = Boolean(sni.socks5_auth_set);
    const socks5PassInp = U.input({
      type: 'password',
      mono: true,
      ac: 'new-password',
      max: 256,
      value: sniDraft.socks5_pass,
      ph: (hasSavedS5Pass && !sniDraft.socks5_clear_pass)
        ? `•••••• (${t('ui_sni_socks5_pass_set')})`
        : t('ui_sni_socks5_pass_ph'),
      onInput: (val) => {
        sniDraft.socks5_pass = val;
        if (val) sniDraft.socks5_clear_pass = false;
        syncDirtyState();
      },
    });
    socks5PassInp.disabled = Boolean(sniDraft.socks5_clear_pass);

    const s5PassBar = el('div', { class: 'gx-s5-authbar' });
    const paintS5PassBar = () => {
      s5PassBar.textContent = '';
      if (!hasSavedS5Pass) {
        s5PassBar.hidden = true;
        return;
      }
      s5PassBar.hidden = false;
      if (sniDraft.socks5_clear_pass) {
        s5PassBar.append(
          U.chip(t('ui_sni_socks5_pass_clearing'), 'warning', { tiny: true, nodot: true }),
          U.btn(t('ui_sni_socks5_pass_keep'), 'ghost', () => {
            sniDraft.socks5_clear_pass = false;
            socks5PassInp.disabled = false;
            socks5PassInp.placeholder = `•••••• (${t('ui_sni_socks5_pass_set')})`;
            paintS5PassBar();
            syncDirtyState();
          }),
        );
      } else {
        s5PassBar.append(
          U.chip(t('ui_sni_socks5_pass_set'), 'success', { tiny: true }),
          U.btn(t('ui_sni_socks5_pass_clear'), 'ghost', () => {
            sniDraft.socks5_clear_pass = true;
            sniDraft.socks5_pass = '';
            socks5PassInp.value = '';
            socks5PassInp.disabled = true;
            socks5PassInp.placeholder = t('ui_sni_socks5_pass_ph');
            paintS5PassBar();
            syncDirtyState();
          }, { icon: 'xmark' }),
        );
      }
    };
    paintS5PassBar();

    const socks5Field = el('div', { class: 'gx-plain gx-s5-wrap' },
      U.field(t('ui_sni_socks5_lbl'), socks5Inp),
      U.row([
        U.field(t('ui_sni_socks5_user_lbl'), socks5UserInp, { opt: t('ui_field_optional') }),
        U.field(t('ui_sni_socks5_pass_lbl'), socks5PassInp, { opt: t('ui_field_optional') }),
      ], { min: '200px' }),
      s5PassBar);
    socks5Field.hidden = sniDraft.exit_mode !== 'socks5';

    // ── 1-Click Cloudflare WARP / goWARP Card (hidden in pure Direct mode!) ──
    let warpKeyReveal = false;
    warpCardHost = el('div', { class: 'gx-warp-wrap' });
    warpCardHost.hidden = !shouldShowWarpCard();

    const initWarpReady = Boolean(warpData.connected || sni.warp_detected);
    const initWarpTier = String(warpData.tier || 'off').toLowerCase();
    const initWarpPort = Number(warpData.socks_port || sni.warp_port) || 40000;
    const initWarpPresetsCnt = Array.isArray(sniDraft.warp_presets) ? sniDraft.warp_presets.length : 0;

    const secSummaryChip = U.chip(
      sniDraft.exit_mode === 'warp'
        ? (initWarpReady && initWarpTier === 'plus' ? 'WARP+' : (initWarpReady ? 'WARP Free' : 'WARP'))
        : (sniDraft.exit_mode === 'socks5'
          ? 'SOCKS5'
          : (initWarpPresetsCnt > 0 ? t('ui_sni_exit_mixed', fmtNum(initWarpPresetsCnt)) : t('ui_sni_exit_direct'))),
      (sniDraft.exit_mode === 'warp' && initWarpReady)
        ? (initWarpTier === 'plus' ? 'success' : 'accent')
        : (sniDraft.exit_mode === 'direct' && initWarpPresetsCnt > 0 ? 'accent' : 'default'),
      { tiny: true, nodot: true },
    );

    const exitBtnMap = {};

    syncWarpSummaryChips = () => {
      const wPort = Number(warpData.socks_port || sni.warp_port) || 40000;
      const wReady = Boolean(warpData.connected || sni.warp_detected);
      const wTier = String(warpData.tier || 'off').toLowerCase();
      const curExit = (sniDraft && sniDraft.exit_mode) || sni.exit_mode || 'direct';
      const wpCnt = Array.isArray(sniDraft && sniDraft.warp_presets) ? sniDraft.warp_presets.length : 0;
      const secTextNode = secSummaryChip.querySelector('.gx-chip__t') || secSummaryChip;
      if (curExit === 'warp') {
        secTextNode.textContent = wReady && wTier === 'plus'
          ? 'WARP+'
          : (wReady ? 'WARP Free' : 'WARP');
        secSummaryChip.classList.toggle('gx-chip--success', wReady && wTier === 'plus');
        secSummaryChip.classList.toggle('gx-chip--accent', wReady && wTier !== 'plus');
      } else if (curExit === 'socks5') {
        secTextNode.textContent = 'SOCKS5';
        secSummaryChip.classList.remove('gx-chip--success', 'gx-chip--accent');
      } else if (wpCnt > 0) {
        secTextNode.textContent = t('ui_sni_exit_mixed', fmtNum(wpCnt));
        secSummaryChip.classList.remove('gx-chip--success');
        secSummaryChip.classList.add('gx-chip--accent');
      } else {
        secTextNode.textContent = t('ui_sni_exit_direct');
        secSummaryChip.classList.remove('gx-chip--success', 'gx-chip--accent');
      }
      const warpOptBtn = exitBtnMap.warp;
      if (warpOptBtn) {
        const chipEl = warpOptBtn.querySelector('.gx-chip');
        if (chipEl) {
          const ct = chipEl.querySelector('.gx-chip__t') || chipEl;
          ct.textContent = wReady
            ? (wTier === 'plus' ? `WARP+ :${wPort}` : `WARP :${wPort}`)
            : t('ui_sni_warp_off');
          chipEl.classList.toggle('gx-chip--success', wReady && wTier === 'plus');
          chipEl.classList.toggle('gx-chip--accent', wReady && wTier !== 'plus');
        }
      }
    };

    const paintWarpCard = () => {
      warpCardHost.textContent = '';
      const w = warpData || {};
      const wPort = Number(w.socks_port || sni.warp_port) || 40000;
      const isInst = Boolean(w.installed);
      const isConn = Boolean(w.connected);
      const tier = String(w.tier || 'off').toLowerCase();

      const metaChips = [
        U.chip(`127.0.0.1:${wPort}`, isConn ? 'accent' : 'default', { tiny: true, mono: true, nodot: true }),
      ];
      if (w.egress_ip) {
        const ipTxt = w.rtt_ms !== null && w.rtt_ms !== undefined
          ? `${w.egress_ip} · ${t('ui_ups_ms', Math.round(Number(w.rtt_ms)))}`
          : String(w.egress_ip);
        metaChips.push(U.chip(ipTxt, isConn ? 'success' : 'default', { tiny: true, mono: true }));
      }
      if (w.gowarp_cli || w.gowarp_managed) {
        metaChips.push(U.chip(t('ui_sni_warp_gowarp_badge'), 'accent', { tiny: true, nodot: true }));
      }
      if (w.gh_token_available) {
        const ghLabel = w.gh_token_source
          ? t('ui_sni_warp_gh_avail_src', w.gh_token_source)
          : t('ui_sni_warp_gh_avail');
        metaChips.push(U.chip(ghLabel, 'success', { tiny: true, nodot: true }));
      }
      if (w.masked_key) {
        metaChips.push(U.chip(w.masked_key, tier === 'plus' ? 'success' : 'default', { tiny: true, mono: true, nodot: true }));
      }

      const runWarpProbe = async (_ev, btn) => {
        if (warpActionBusy) return;
        warpActionBusy = true;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.get('/warp/status?probe=1', { busy: t('ui_sni_warp_probing') });
          if (res && res.data) {
            warpData = { ...res.data };
            if (warpData.connected) sni.warp_detected = true;
            toast(warpData.connected
              ? t('ui_sni_warp_probe_ok', warpData.egress_ip || `:${wPort}`)
              : t('ui_sni_warp_probe_off'));
          }
        } catch (err) {
          toast((err && err.message) || t('ui_err_http', 502), '', 'danger');
        } finally {
          warpActionBusy = false;
          syncWarpPillsVisibility();
          syncWarpSummaryChips();
          paintWarpCard();
        }
      };

      const runWarpSetup = async (_ev, btn) => {
        if (warpActionBusy) return;
        const pk = String(warpPlusKeyDraft || '').trim();
        if (pk && !isValidWarpPlusKey(pk)) {
          warpFeedback = warpReasonFeedback('bad-format');
          paintWarpCard();
          toast(warpFeedback.text, '', 'danger');
          return;
        }
        warpActionBusy = true;
        warpFeedback = null;
        warpJobLogLine = t('ui_sni_warp_setup_running');
        if (btn) btn.disabled = true;
        paintWarpCard();
        try {
          const body = { activate_sni: true };
          if (pk) body.plus_key = pk;
          const jobRes = await ctx.api.runJob('/warp/setup', body, {
            label: t('ui_sni_warp_setup_running'),
            onTick: (snap) => {
              if (snap && snap.output) {
                const last = String(snap.output).split('\n').map((x) => x.trim()).filter(Boolean).pop();
                if (last) {
                  warpJobLogLine = last;
                  const logNode = warpCardHost.querySelector('.gx-warp-jobline');
                  if (logNode) logNode.textContent = last;
                }
              }
            },
          });
          warpJobLogLine = '';
          if (jobRes && jobRes.state === 'failed') {
            const detail = String(jobRes.output || '').split('\n').map((x) => x.trim()).filter(Boolean).pop() || '';
            warpFeedback = { tone: 'danger', text: detail || t('ui_sni_warp_setup_fail') };
            toast(warpFeedback.text, '', 'danger');
          } else {
            warpPlusKeyDraft = '';
            warpFeedback = { tone: 'success', text: t('ui_sni_warp_setup_ok') };
            toast(t('ui_sni_warp_setup_ok'));
            sniDirty = false;
            sniDraft = null;
            removeSavebar();
          }
          const freshWarp = await ctx.api.getQuiet('/warp/status?probe=1');
          if (freshWarp && freshWarp.data) warpData = { ...freshWarp.data };
          warpActionBusy = false;
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          warpJobLogLine = '';
          const rsn = (err && err.data && (err.data.last_reason || (err.data.data && err.data.data.last_reason))) || '';
          warpFeedback = warpReasonFeedback(rsn, err && err.message);
          toast(warpFeedback.text, '', 'danger');
        } finally {
          warpActionBusy = false;
          syncWarpPillsVisibility();
          syncWarpSummaryChips();
          paintWarpCard();
        }
      };

      const runWarpToggle = async (action, btn) => {
        if (warpActionBusy) return;
        warpActionBusy = true;
        warpFeedback = null;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/warp/toggle', { action }, { busy: t('ui_svc_applying') });
          if (res && res.data) {
            warpData = { ...res.data };
            sni.warp_detected = Boolean(warpData.connected);
          }
          warpActionBusy = false;
          toast(action === 'connect' ? t('ui_sni_warp_resumed_toast') : t('ui_sni_warp_paused_toast'));
          rerender(warpData);
        } catch (err) {
          warpActionBusy = false;
          const rsn = (err && err.data && (err.data.last_reason || (err.data.data && err.data.data.last_reason))) || '';
          warpFeedback = warpReasonFeedback(rsn, err && err.message);
          toast(warpFeedback.text, '', 'danger');
          paintWarpCard();
        } finally {
          warpActionBusy = false;
        }
      };

      const runWarpApplyKey = async (_ev, btn) => {
        if (warpActionBusy) return;
        const pk = String(warpPlusKeyDraft || '').trim();
        if (!isValidWarpPlusKey(pk)) {
          warpFeedback = warpReasonFeedback('bad-format');
          paintWarpCard();
          toast(warpFeedback.text, '', 'danger');
          return;
        }
        warpActionBusy = true;
        warpFeedback = null;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/warp/key', { plus_key: pk }, { busy: t('ui_sni_warp_applying_key') });
          if (res && res.data) warpData = { ...warpData, ...res.data };
          warpPlusKeyDraft = '';
          warpFeedback = warpReasonFeedback((res && res.data && res.data.last_reason) || 'ok');
          toast(warpFeedback.text);
        } catch (err) {
          if (err && err.data && err.data.data && typeof err.data.data === 'object') {
            warpData = { ...warpData, ...err.data.data };
          }
          const rsn = (err && err.data && (err.data.last_reason || (err.data.data && err.data.data.last_reason))) || '';
          warpFeedback = warpReasonFeedback(rsn, err && err.message);
          toast(warpFeedback.text, '', warpFeedback.tone === 'warning' ? 'warning' : 'danger');
        } finally {
          warpActionBusy = false;
          syncWarpPillsVisibility();
          syncWarpSummaryChips();
          paintWarpCard();
        }
      };

      const keyInp = U.input({
        type: warpKeyReveal ? 'text' : 'password',
        mono: true,
        ac: 'off',
        max: 32,
        value: warpPlusKeyDraft,
        ph: 'XXXX-XXXX-XXXX-XXXX',
        onInput: (val) => { warpPlusKeyDraft = val; },
        onEnter: () => runWarpApplyKey(),
      });
      keyInp.setAttribute('spellcheck', 'false');

      const eyeBtn = U.btn('', 'ghost', () => {
        warpKeyReveal = !warpKeyReveal;
        keyInp.type = warpKeyReveal ? 'text' : 'password';
      }, { icon: 'eye', tip: t('ui_sni_warp_key_reveal') });

      const actBtns = [];
      if (!isInst) {
        actBtns.push(U.btn(t('ui_sni_warp_btn_setup'), 'primary', runWarpSetup, {
          icon: 'play',
          md: true,
          dis: warpActionBusy,
        }));
      } else {
        if (!isConn || sni.exit_mode !== 'warp') {
          actBtns.push(U.btn(t('ui_sni_warp_btn_connect'), 'primary', runWarpSetup, {
            icon: 'play',
            md: true,
            dis: warpActionBusy,
          }));
        }
        actBtns.push(U.btn(
          isConn ? t('ui_sni_warp_btn_pause') : t('ui_sni_warp_btn_resume'),
          'tertiary',
          (_ev, b) => runWarpToggle(isConn ? 'disconnect' : 'connect', b),
          { icon: isConn ? 'pause' : 'play', md: true, dis: warpActionBusy },
        ));
      }

      const card = el('div', { class: `gx-warp-card${isConn ? ' is-on' : ''}` },
        el('div', { class: 'gx-warp-card__head' },
          el('div', { class: 'gx-warp-card__id' },
            el('span', { class: 'gx-warp-card__ic' }, icon('shield-check', 16)),
            el('div', { class: 'gx-warp-card__tt' },
              el('div', { class: 'gx-warp-card__row' },
                el('span', { class: 'gx-warp-card__t', text: t('ui_sni_warp_card_t') }),
                warpStatusBadge(w)),
              el('span', { class: 'gx-warp-card__d', text: t('ui_sni_warp_card_d') }))),
          U.btn(t('ui_sni_warp_btn_probe'), 'tertiary', runWarpProbe, {
            icon: 'arrow-rotate-right',
            dis: warpActionBusy,
          })),
        el('div', { class: 'gx-warp-meta' }, metaChips),
        warpJobLogLine
          ? el('div', { class: 'gx-warp-job' },
              el('span', { class: 'gx-spin', 'aria-hidden': 'true' }),
              el('span', { class: 'gx-warp-jobline gx-mono', text: warpJobLogLine }))
          : null,
        warpFeedback ? U.al(warpFeedback.tone, warpFeedback.text, '') : null,
        U.btns(actBtns),
        el('div', { class: 'gx-warp-key' },
          U.field(t('ui_sni_warp_key_lbl'), keyInp, {
            opt: t('ui_field_optional'),
            hint: t('ui_sni_warp_key_hint'),
            btns: [
              eyeBtn,
              U.btn(t('ui_sni_warp_btn_apply_key'), 'tertiary', runWarpApplyKey, {
                icon: 'key',
                md: true,
                dis: warpActionBusy,
              }),
            ],
          })));

      warpCardHost.append(card);
    };

    const aclRadios = el('div', { class: 'gx-sni-radios', role: 'radiogroup', 'aria-label': t('ui_sni_acl_lbl') });
    const aclBtnMap = {};
    [
      { id: 'authorized', title: t('ui_sni_acl_auth_t'), desc: t('ui_sni_acl_auth_d'), rec: true },
      { id: 'all', title: t('ui_sni_acl_all_t'), desc: t('ui_sni_acl_all_d'), rec: false },
    ].forEach((opt) => {
      const on = sniDraft.acl_mode === opt.id;
      const b = el('button', {
        type: 'button',
        role: 'radio',
        'aria-checked': String(on),
        class: `gx-sni-radio${on ? ' is-on' : ''}`,
        onclick: () => {
          sniDraft.acl_mode = opt.id;
          Object.entries(aclBtnMap).forEach(([id, node]) => {
            node.classList.toggle('is-on', id === opt.id);
            node.setAttribute('aria-checked', String(id === opt.id));
          });
          syncDirtyState();
        },
      },
      el('div', { class: 'gx-sni-radio__t' },
        el('span', { text: opt.title }),
        opt.rec ? U.chip(t('ui_cm_rec'), 'success', { tiny: true, nodot: true }) : null),
      el('div', { class: 'gx-sni-radio__d', text: opt.desc }));
      aclBtnMap[opt.id] = b;
      aclRadios.append(b);
    });

    const exitWrap = el('div', { class: 'gx-sni-exits', role: 'radiogroup', 'aria-label': t('ui_sni_exit_lbl') });
    [
      { id: 'direct', label: t('ui_sni_exit_direct'), chip: null },
      {
        id: 'warp',
        label: t('ui_sni_exit_warp'),
        chip: U.chip(
          initWarpReady
            ? (initWarpTier === 'plus' ? `WARP+ :${initWarpPort}` : `WARP :${initWarpPort}`)
            : t('ui_sni_warp_off'),
          initWarpReady ? (initWarpTier === 'plus' ? 'success' : 'accent') : 'default',
          { tiny: true, nodot: !initWarpReady },
        ),
      },
      { id: 'socks5', label: t('ui_sni_exit_socks5'), chip: null },
    ].forEach((opt) => {
      const on = sniDraft.exit_mode === opt.id;
      const b = el('button', {
        type: 'button',
        role: 'radio',
        'aria-checked': String(on),
        class: `gx-sni-exit${on ? ' is-on' : ''}`,
        onclick: () => {
          sniDraft.exit_mode = opt.id;
          Object.entries(exitBtnMap).forEach(([id, node]) => {
            node.classList.toggle('is-on', id === opt.id);
            node.setAttribute('aria-checked', String(id === opt.id));
          });
          socks5Field.hidden = opt.id !== 'socks5';
          warpCardHost.hidden = !shouldShowWarpCard();
          syncWarpPillsVisibility();
          syncWarpSummaryChips();
          syncDirtyState();
        },
      },
      el('span', { text: opt.label }),
      opt.chip);
      exitBtnMap[opt.id] = b;
      exitWrap.append(b);
    });

    paintWarpCard();

    const secDetails = el('details', {
      class: 'gx-sni-adv',
      open: sniSecurityOpen ? true : null,
      ontoggle: (ev) => { sniSecurityOpen = Boolean(ev.currentTarget && ev.currentTarget.open); },
    },
    el('summary', { class: 'gx-sni-adv__sum' },
      el('span', { class: 'gx-sni-adv__sl' },
        icon('chevron-right', 14, 'gx-sni-adv__chev'),
        icon('lock', 15),
        el('span', { text: t('ui_sni_adv_sec_t') })),
      secSummaryChip),
    el('div', { class: 'gx-sni-adv__body' },
      el('div', { class: 'gx-plain' },
        el('div', { class: 'gx-field__lbl', text: t('ui_sni_acl_lbl') }),
        aclRadios),
      U.row([
        U.field(t('ui_sni_cidrs_lbl'), cidrsInp, { hint: t('ui_sni_cidrs_h') }),
        U.field(t('ui_sni_ttl_lbl'), ttlSelect),
      ], { min: '220px' }),
      el('div', { class: 'gx-plain' },
        el('div', { class: 'gx-field__lbl', text: t('ui_sni_exit_lbl') }),
        exitWrap),
      warpCardHost,
      socks5Field));

    host.append(secDetails);

    // 6. Standalone Route Tester Card
    const testResultSlot = el('div', { class: 'gx-sni-testres' });
    const geoResultSlot = el('div', { class: 'gx-sni-testres' });

    paintGeoResult = () => {
      geoResultSlot.innerHTML = '';
      if (!sniGeoResult) return;
      const g = sniGeoResult;
      const dRes = g.direct || null;
      const wRes = g.warp || null;
      if (g.effective_exit === 'warp' && wRes && wRes.ok) {
        geoResultSlot.append(U.al(
          'success',
          t('ui_sni_geo_res_warp_ok', fmtNum(Math.round(Number(wRes.latency_ms) || 0))),
          '',
        ));
      } else if (dRes && dRes.reachable && dRes.region_restricted) {
        const subDesc = (wRes && wRes.ok)
          ? t('ui_sni_geo_res_warp_ready', fmtNum(Math.round(Number(wRes.latency_ms) || 0)))
          : t('ui_sni_geo_warn_d');
        geoResultSlot.append(U.al(
          'warning',
          t('ui_sni_geo_res_blocked'),
          subDesc,
          {
            btns: !g.gemini_on_warp ? [
              U.btn(
                t('ui_sni_geo_fix_warp'),
                'primary',
                (_ev, btn) => fixGeminiViaWarp(btn),
                { icon: 'shield-check', dis: warpActionBusy || sniGeoBusy },
              ),
            ] : [],
          },
        ));
      } else if (dRes && dRes.ok) {
        geoResultSlot.append(U.al(
          'success',
          t('ui_sni_geo_res_direct_ok', fmtNum(Math.round(Number(dRes.latency_ms) || 0))),
          '',
        ));
      } else {
        const errMsg = (wRes && g.effective_exit === 'warp' && wRes.error)
          || (dRes && dRes.error)
          || 'timeout';
        geoResultSlot.append(U.al('warning', t('ui_sni_geo_res_err', errMsg), ''));
      }
    };
    paintGeoResult();

    const paintSniTest = () => {
      testResultSlot.innerHTML = '';
      if (!sniTestResult) return;
      const r = sniTestResult;
      const dom = r.domain || sniTestDomain || 'gemini.google.com';
      const lat = r.latency_ms !== undefined && r.latency_ms !== null ? fmtNum(r.latency_ms) : '0';
      const usedExit = r.exit_used || r.egress || (r.via_warp ? 'warp' : '');
      const egressTag = usedExit === 'warp' ? ' · WARP' : (usedExit === 'socks5' ? ' · SOCKS5' : '');
      if (r.matched && r.sni_running) {
        testResultSlot.append(U.al(
          'success',
          t('ui_sni_test_ok', dom, `${r.spoof_ipv4 || r.preset || 'SNI'}${egressTag}`, lat),
          '',
        ));
      } else if (r.matched && !r.sni_running) {
        const pMeta = r.preset ? presetDataMap.get(r.preset) : null;
        const pLabel = (pMeta && pMeta.name) || r.preset || 'custom';
        testResultSlot.append(U.al(
          'warning',
          t('ui_sni_test_stopped', dom, pLabel),
          '',
        ));
      } else {
        testResultSlot.append(U.al('warning', t('ui_sni_test_miss', dom), ''));
      }
    };
    paintSniTest();

    let sniTestInp = null;
    let sniTestBtn = null;
    const runSniTest = async (explicitDom = '') => {
      const dom = String(explicitDom || sniTestDomain || '').trim().toLowerCase();
      if (explicitDom) {
        sniTestDomain = dom;
        if (sniTestInp) sniTestInp.value = dom;
      }
      try {
        const res = await ctx.api.post('/sni/test', dom ? { domain: dom } : {});
        sniTestResult = (res && res.data) || null;
        paintSniTest();
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      }
    };

    sniTestInp = U.input({
      mono: true,
      value: sniTestDomain,
      ph: t('ui_sni_test_ph_v2'),
      onInput: (val) => { sniTestDomain = val; },
      onEnter: () => { if (sniTestBtn) sniTestBtn.click(); else runSniTest(); },
    });
    sniTestInp.dataset.searchFallback = '1';
    sniTestBtn = U.btn(t('ui_sni_btn_test'), 'tertiary', () => runSniTest(), { icon: 'magnifier', md: true });
    geoCheckBtn = U.btn(
      t('ui_sni_geo_btn'),
      'tertiary',
      () => runGeminiGeoProbe({ force: true, quiet: false }),
      { icon: 'globe', md: true, dis: sniGeoBusy },
    );

    const quickTestDomains = [
      'gemini.google.com',
      'robinfrontend-pa.googleapis.com',
      'optimizationguide-pa.googleapis.com',
      'chatgpt.com',
      'claude.ai',
    ];
    const quickTestRow = el('div', { class: 'gx-quick' },
      quickTestDomains.map((dom) => el('button', {
        type: 'button',
        onclick: () => runSniTest(dom),
      }, el('b', { text: dom }))));

    const testSec = U.sec(
      t('ui_sni_test_title'),
      t('ui_sni_test_desc'),
      [
        el('div', { class: 'gx-sni-foot__test' }, sniTestInp, sniTestBtn, geoCheckBtn),
        quickTestRow,
        testResultSlot,
        geoResultSlot,
      ],
      { icon: 'magnifier' },
    );
    host.append(testSec);

    if (ctx && ctx.params && ctx.params.get('action') === 'geo') {
      if (typeof ctx.scrubParams === 'function') {
        ctx.scrubParams(['action']);
      } else {
        if (location.hash.includes('?')) {
          history.replaceState(null, '', location.pathname + location.search + location.hash.split('?')[0]);
        }
        ctx.params.delete('action');
      }
      setTimeout(() => {
        if (testSec && typeof testSec.scrollIntoView === 'function') {
          testSec.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
        runGeminiGeoProbe({ force: true, quiet: false });
      }, 40);
    }

    // Mount floating sticky savebar if draft is already dirty on re-render
    syncSavebar();
  },
};
