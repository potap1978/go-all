// DNS Filtering Lists & Custom Rules page for goDNS Pro v1.1.0.
// Implements global enable switch, block response selector (NXDOMAIN / 0.0.0.0 & :: / REFUSED),
// auto-update schedule + "Update Lists Now" async job (#progress), 1-click Curated Presets grid,
// Custom GitHub/HTTPS URLs table, Custom Rules Editor with syntax cheat-sheet, and interactive
// "Test Domain" checker showing verdict badge & matched list/rule.

import { t } from '../i18n.js';
import {
  el, icon, U, toast, openSheet, typedConfirm, fmtNum, fmtShort, fmtBytes, humanDate,
} from '../ui.js';
import * as live from '../live.js';

let activeTab = 'adblock'; // 'adblock' | 'sni'
let rulesDraft = null;
let rulesDirty = false;
let testDomainDraft = '';
let lastTestResult = null;
let lastSyncOutput = '';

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

const WARP_PLUS_KEY_RE = /^(?:[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}|[A-Za-z0-9]{8}-[A-Za-z0-9]{8}-[A-Za-z0-9]{8})$/;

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

let unsubSniLive = null;
let sniClockTimer = null;
let activeFiltersHost = null;
let sniLiveState = null;

function cleanupSniLive(releaseBus = false) {
  if (unsubSniLive) {
    unsubSniLive();
    unsubSniLive = null;
  }
  if (sniClockTimer) {
    clearInterval(sniClockTimer);
    sniClockTimer = null;
  }
  sniLiveState = null;
  if (releaseBus) {
    live.release('filters');
  }
}

export function setFiltersTab(tab) {
  if (tab === 'adblock' || tab === 'sni') activeTab = tab;
}

const SNI_PRESET_META = {
  gemini: { icon: 'globe', titleKey: 'ui_sni_pr_gemini' },
  openai: { icon: 'paper-plane', titleKey: 'ui_sni_pr_openai' },
  claude: { icon: 'shield-check', titleKey: 'ui_sni_pr_claude' },
  dev_ai: { icon: 'code', titleKey: 'ui_sni_pr_dev_ai' },
  media_work: { icon: 'display', titleKey: 'ui_sni_pr_media_work' },
};

const SNI_FORBIDDEN_TLDS = new Set([
  'localhost', 'local', 'internal', 'invalid', 'arpa', 'lan', 'home', 'corp', 'intranet', 'onion',
]);
const SNI_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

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
    let norm = clean.toLowerCase();
    if (norm.startsWith('full:')) {
      let h = norm.slice(5);
      if (h.endsWith('.') && !h.endsWith('..')) h = h.slice(0, -1);
      norm = `full:${h}`;
    } else if (norm.endsWith('.') && !norm.endsWith('..')) {
      norm = norm.slice(0, -1);
    }
    if (!seen.has(norm)) {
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

function makeSniDraft(sni) {
  const src = sni || {};
  const enabledPresets = Array.isArray(src.presets)
    ? src.presets.filter((p) => p && p.enabled).map((p) => p.id)
    : [];
  return {
    presets: enabledPresets,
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
  const normArr = (arr) => [...arr].sort().join(',');
  return normArr(draft.presets) !== normArr(base.presets)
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

const CHEAT_EXAMPLES = [
  { syntax: '||ads.example.com^', desc: () => t('ui_flt_cheat_block') },
  { syntax: '@@||ok.example.com^', desc: () => t('ui_flt_cheat_allow') },
  { syntax: '|exact.example.com^', desc: () => t('ui_flt_cheat_exact') },
  { syntax: '0.0.0.0 tracker.example.com', desc: () => t('ui_flt_cheat_hosts') },
];

function sourceStatusChip(src) {
  if (!src.enabled) return U.chip(t('ui_flt_src_off'), 'default', { tiny: true });
  if (src.last_status === 'error' || src.last_error) {
    return U.chip(t('ui_flt_src_error'), 'danger', { tiny: true, tip: src.last_error || '' });
  }
  if (src.last_status === 'ok') {
    return U.chip(`${fmtShort(src.rules_count || 0)} ${t('ui_flt_rules_unit')}`, 'success', { tiny: true });
  }
  return U.chip(t('ui_flt_src_pending'), 'warning', { tiny: true });
}

function hostFromUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    return u.hostname + (u.pathname.length > 36 ? u.pathname.slice(0, 34) + '…' : u.pathname);
  } catch (e) {
    return String(rawUrl || '');
  }
}

function openAddSourceDrawer(ctx) {
  let enableNow = true;
  const nameInp = U.input({ ph: 'My Blocklist', max: 60, lg: true });
  const urlInp = U.input({ mono: true, ph: 'https://raw.githubusercontent.com/.../hosts.txt', max: 512 });
  const errSlot = el('div');

  const sh = openSheet({
    title: t('ui_flt_add_title'),
    sub: t('ui_flt_add_sub'),
    icon: 'plus',
  });

  const swHolder = el('div');
  const drawSw = () => {
    swHolder.innerHTML = '';
    swHolder.append(U.sw(
      t('ui_flt_add_enable_sw'),
      t('ui_flt_add_enable_sw_d'),
      enableNow,
      (v) => { enableNow = v; drawSw(); },
      { top: true, last: true },
    ));
  };
  drawSw();

  const submit = async (_ev, btn) => {
    const nm = nameInp.value.trim();
    const url = urlInp.value.trim();
    if (!nm || !url) {
      toast(t('ui_flt_add_err_req'), '', 'danger');
      return;
    }
    if (!/^https:\/\//i.test(url)) {
      toast(t('ui_flt_add_err_https'), '', 'danger');
      urlInp.focus();
      return;
    }
    if (btn) btn.disabled = true;
    errSlot.innerHTML = '';
    try {
      const res = await ctx.api.runJob('/filters/source/add', {
        name: nm,
        url,
        enable: enableNow,
      }, { label: t('ui_flt_sync_running') });
      if (res && res.state === 'failed') {
        const detail = String(res.output || '').split('\n').map((s) => s.trim()).filter(Boolean).pop() || t('ui_flt_sync_failed');
        errSlot.innerHTML = '';
        errSlot.append(U.al('danger', t('ui_flt_sync_failed'), detail));
        toast(detail, '', 'danger');
        if (btn) btn.disabled = false;
        return;
      }
      toast(t('ui_flt_added_toast', nm));
      sh.close();
      await ctx.refresh();
      if (ctx.refreshShell) ctx.refreshShell();
    } catch (err) {
      errSlot.innerHTML = '';
      errSlot.append(U.al('danger', err.message, ''));
      if (btn) btn.disabled = false;
    }
  };

  sh.body.append(el('div', { class: 'gx-plain' },
    errSlot,
    U.field(t('ui_flt_field_name'), nameInp),
    U.field(t('ui_flt_field_url'), urlInp, { hint: t('ui_flt_field_url_h') }),
    swHolder));

  sh.setFoot([
    U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => sh.close(), { md: true }),
    U.btn(t('ui_flt_btn_add_list'), 'primary', submit, { icon: 'check', md: true, ml: true }),
  ]);
  setTimeout(() => nameInp.focus(), 40);
}

export default {
  unmount() {
    cleanupSniLive(true);
    activeFiltersHost = null;
  },

  isLiveManaged() {
    return Boolean(activeTab === 'sni' && sniLiveState && activeFiltersHost && activeFiltersHost.childElementCount > 0);
  },

  onSilentData(d) {
    if (!sniLiveState || !d || !d._sni) return;
    sniLiveState.applyStatus(d._sni);
  },

  async load(ctx) {
    if (ctx && ctx.params) {
      activeTab = ctx.params.get('tab') === 'sni' ? 'sni' : 'adblock';
    }
    const [r, sniRes, warpRes] = await Promise.all([
      ctx.api.get('/filters'),
      ctx.api.getQuiet('/sni/status'),
      ctx.api.getQuiet('/warp/status'),
    ]);
    const d = {
      ...(r.data || {}),
      _sni: (sniRes && sniRes.data) || null,
      _warp: (warpRes && warpRes.data) || null,
    };
    if (!rulesDirty) {
      rulesDraft = String(d.custom_rules || '');
    }
    if (!sniDirty && d._sni) {
      sniDraft = makeSniDraft(d._sni);
    }
    return d;
  },

  render(host, d, ctx) {
    cleanupSniLive(false);
    activeFiltersHost = host;
    host.innerHTML = '';

    if (ctx && ctx.params) {
      activeTab = ctx.params.get('tab') === 'sni' ? 'sni' : 'adblock';
    }

    const sni = d._sni || null;
    const sniRunning = Boolean(sni && sni.enabled && sni.running);

    const switchTab = (nextId) => {
      if (activeTab === nextId) return;
      activeTab = nextId;
      if (ctx.params) {
        if (nextId === 'sni') ctx.params.set('tab', 'sni');
        else ctx.params.delete('tab');
      }
      const nextHash = nextId === 'sni' ? '#filters?tab=sni' : '#filters';
      if (location.hash !== nextHash) {
        history.replaceState(null, '', location.pathname + location.search + nextHash);
      }
      if (nextId !== 'sni') {
        cleanupSniLive(true);
      }
      this.render(host, d, ctx);
    };

    const subTabs = U.seg([
      { icon: 'shield-check', label: t('ui_flt_tab_adblock'), on: activeTab === 'adblock', pick: () => switchTab('adblock') },
      { icon: 'globe', label: t('ui_flt_tab_sni'), on: activeTab === 'sni', pick: () => switchTab('sni') },
    ], { tabs: true, wrap: true });

    if (sniRunning) {
      const sniTabBtn = subTabs.querySelectorAll('button')[1];
      if (sniTabBtn) {
        sniTabBtn.append(el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' }));
      }
    }
    host.append(subTabs);

    if (activeTab === 'sni') {
      this._renderSniTab(host, sni, d._warp || null, ctx, (nextWarp) => {
        if (nextWarp !== undefined) d._warp = nextWarp;
        this.render(host, d, ctx);
      });
      return;
    }
    live.release('filters');

    const sources = Array.isArray(d.sources) ? d.sources : [];
    const presets = sources.filter((s) => s.preset);
    const customLists = sources.filter((s) => !s.preset);
    const enabledCount = sources.filter((s) => s.enabled).length;
    const meta = d.meta || {};
    const stats = d.stats || {};

    const runSyncAll = async (sourceId = '') => {
      try {
        const res = await ctx.api.runJob('/filters/sync', { id: sourceId }, {
          label: t('ui_flt_sync_running'),
        });
        lastSyncOutput = (res && res.output) || '';
        if (res && res.state === 'failed') {
          toast(t('ui_flt_sync_failed'), '', 'danger');
        } else {
          toast(t('ui_flt_sync_done'));
        }
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    const actionParam = ctx.params && ctx.params.get('action');
    if (actionParam) {
      if (location.hash.includes('?')) {
        history.replaceState(null, '', location.pathname + location.search + location.hash.split('?')[0]);
      }
      ctx.params.delete('action');
      if (actionParam === 'sync') {
        setTimeout(() => runSyncAll(''), 30);
      } else if (actionParam === 'test') {
        setTimeout(() => {
          const inp = host.querySelector('#fltTestInput');
          if (inp) inp.focus();
        }, 40);
      }
    }

    const saveSettings = async (patch) => {
      const next = {
        enabled: patch.enabled !== undefined ? patch.enabled : Boolean(d.enabled),
        action: patch.action || d.action || 'nxdomain',
        schedule: patch.schedule || d.schedule || '24h',
      };
      try {
        await ctx.api.post('/filters/settings', next, { busy: t('ui_svc_applying') });
        toast(t('ui_flt_settings_saved'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    const toggleSource = async (src) => {
      try {
        const res = await ctx.api.runJob('/filters/source/toggle', {
          id: src.id,
          enabled: !src.enabled,
        }, { label: t('ui_flt_sync_running') });
        if (res && res.state === 'failed') {
          toast(res.output || t('ui_flt_sync_failed'), '', 'danger');
        } else {
          toast(!src.enabled ? t('ui_flt_list_enabled', src.name) : t('ui_flt_list_disabled', src.name));
        }
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    const removeSource = async (src) => {
      const word = t('ui_ups_word_curm');
      const confirmed = await typedConfirm({
        title: t('ui_flt_rm_title'),
        text: t('ui_flt_rm_desc', src.name),
        word,
        altWords: ['УБРАТЬ', 'REMOVE'],
        okLabel: t('ui_ups_cu_btn_remove'),
        icon: 'trash-bin',
      });
      if (!confirmed) return;
      try {
        await ctx.api.post('/filters/source/remove', {
          id: src.id,
          confirm: confirmed,
        }, { busy: t('ui_svc_applying') });
        toast(t('ui_flt_removed_toast', src.name));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    // 1. KPI Summary Strip
    host.append(U.tiles([
      {
        k: t('ui_flt_kpi_rules'),
        v: fmtNum(meta.total_effective ?? 0),
        big: true,
        tone: d.enabled ? 'accent' : '',
        icon: 'shield-check',
        s: meta.updated_at ? `${t('ui_flt_updated_at')}: ${humanDate(meta.updated_at)}` : t('ui_flt_not_synced'),
      },
      {
        k: t('ui_flt_kpi_blocked_24h'),
        v: fmtNum(stats.blocked_24h ?? 0),
        big: true,
        tone: d.enabled && Number(stats.blocked_24h) > 0 ? 'success' : '',
        icon: 'ban',
        s: `${t('ui_usr_win_1h')}: ${fmtNum(stats.blocked_1h ?? 0)}`,
      },
      {
        k: t('ui_flt_kpi_blocked_7d'),
        v: fmtNum(stats.blocked_7d ?? 0),
        big: true,
        icon: 'chart-column',
        s: `${t('ui_usr_win_total')}: ${fmtNum(stats.blocked_total ?? 0)}`,
      },
      {
        k: t('ui_flt_kpi_lists'),
        v: `${enabledCount} / ${sources.length}`,
        big: true,
        icon: 'list-check',
        s: t('ui_flt_allow_count', fmtNum((Number(meta.allow_suffix) || 0) + (Number(meta.allow_exact) || 0))),
      },
    ], { min: '185px', kpi4: true }));

    // 2. Global Filtering Policy & Schedule Card
    const curAction = d.action || 'nxdomain';
    const curSchedule = d.schedule || '24h';

    host.append(U.sec(
      t('ui_flt_global_title'),
      t('ui_flt_global_desc'),
      [
        U.sw(
          t('ui_flt_sw_enable'),
          t('ui_flt_sw_enable_d'),
          Boolean(d.enabled),
          (v) => saveSettings({ enabled: v }),
          { top: true, last: true },
        ),
        U.row([
          U.seg([
            { label: 'NXDOMAIN', on: curAction === 'nxdomain', pick: () => saveSettings({ action: 'nxdomain' }) },
            { label: '0.0.0.0 / ::', on: curAction === 'zero', pick: () => saveSettings({ action: 'zero' }) },
            { label: 'REFUSED', on: curAction === 'refused', pick: () => saveSettings({ action: 'refused' }) },
          ], { label: t('ui_flt_action_lbl'), hint: t('ui_flt_action_hint') }),
          U.seg([
            { label: t('ui_flt_sched_off'), on: curSchedule === 'off', pick: () => saveSettings({ schedule: 'off' }) },
            { label: '6h', on: curSchedule === '6h', pick: () => saveSettings({ schedule: '6h' }) },
            { label: '12h', on: curSchedule === '12h', pick: () => saveSettings({ schedule: '12h' }) },
            { label: '24h', on: curSchedule === '24h', pick: () => saveSettings({ schedule: '24h' }) },
          ], { label: t('ui_flt_sched_lbl'), hint: t('ui_flt_sched_hint') }),
        ], { min: '260px' }),
        lastSyncOutput ? U.term(lastSyncOutput, { title: t('ui_flt_sync_log_title') }) : null,
      ],
      {
        icon: 'shield-check',
        chips: [
          U.chip(d.enabled ? t('ui_flt_on_chip') : t('ui_flt_off_short'), d.enabled ? 'success' : 'default'),
        ],
        acts: [
          U.btn(t('ui_flt_btn_sync_now'), 'primary', () => runSyncAll(''), { icon: 'arrow-rotate-right' }),
        ],
      },
    ));

function normalizeDomainInput(raw) {
  let s = String(raw || '').trim();
  if (!s) return '';
  // Strip hosts-file prefix ("0.0.0.0 ...", "127.0.0.1 ...", "::1 ...", "::0 ...", ":: ...")
  const hostsMatch = s.match(/^(?:0\.0\.0\.0|127\.0\.0\.1|::1|::0|::)\s+(\S+)/);
  if (hostsMatch) s = hostsMatch[1];
  // Strip AdGuard / ABP wrappers: @@||domain^$important, ||domain^, |domain^
  s = s.replace(/^@@/, '').replace(/^\|\|?/, '');
  s = s.replace(/^[a-z][a-z0-9+.-]*:\/\//i, '');
  s = s.split(/[/^$?#]/)[0];
  // Strip URL userinfo ("user:pass@host")
  if (s.includes('@')) s = s.slice(s.lastIndexOf('@') + 1);
  // Strip optional :port (non-IPv6 hostname)
  if ((s.match(/:/g) || []).length === 1) {
    s = s.split(':')[0];
  }
  s = s.replace(/^\*\./, '');
  return s.replace(/\.+$/, '').toLowerCase();
}

function localizeFilterReason(reason) {
  const map = {
    block_suffix: () => t('ui_flt_reason_block_suffix'),
    block_exact: () => t('ui_flt_reason_block_exact'),
    allow_suffix: () => t('ui_flt_reason_allow_suffix'),
    allow_exact: () => t('ui_flt_reason_allow_exact'),
    none: () => '',
  };
  const key = String(reason || '').trim().toLowerCase();
  if (!key) return '';
  return map[key] ? map[key]() : String(reason);
}

    // 3. "Test Domain" Interactive Checker Card
    const testResultSlot = el('div');
    const paintTestResult = () => {
      testResultSlot.innerHTML = '';
      if (!lastTestResult) return;
      const r = lastTestResult;
      const verdictMap = {
        blocked: { tone: 'danger', icon: 'ban', label: t('ui_flt_verdict_blocked') },
        allowed: { tone: 'success', icon: 'circle-check', label: t('ui_flt_verdict_allowed') },
        pass: { tone: 'accent', icon: 'circle-info', label: t('ui_flt_verdict_pass') },
      };
      const vm = verdictMap[r.verdict] || verdictMap.pass;
      const chipsList = [];
      if (r.important) {
        chipsList.push(U.chip(t('ui_flt_important_badge'), 'warning', { tiny: true, nodot: true }));
      }
      if (Array.isArray(r.sources)) {
        r.sources.forEach((s) => {
          let lbl = '';
          if (s && typeof s === 'object') {
            lbl = s.id === 'custom' ? t('ui_flt_editor_title') : (s.name || s.title || s.id || '');
          } else {
            lbl = String(s ?? '');
          }
          if (lbl) chipsList.push(U.chip(String(lbl), vm.tone, { tiny: true, nodot: true }));
        });
      }
      const matchedSources = chipsList.length
        ? el('div', { class: 'gx-btns__row', style: 'margin-top:6px;gap:6px' }, chipsList)
        : null;
      const detailParts = [];
      if (r.matched_domain) detailParts.push(`${t('ui_flt_matched_rule')}: ${r.matched_domain}`);
      const localizedReason = localizeFilterReason(r.reason);
      if (localizedReason) detailParts.push(localizedReason);

      testResultSlot.append(U.al(
        vm.tone,
        `${r.domain} — ${vm.label}`,
        detailParts.join(' · '),
        { icon: vm.icon, card: true, extra: matchedSources, anim: true },
      ));
    };
    paintTestResult();

    const runDomainTest = async () => {
      const dom = normalizeDomainInput(testInp.value);
      if (!dom) {
        toast(t('ui_flt_test_need_domain'), '', 'warning');
        testInp.focus();
        return;
      }
      testDomainDraft = dom;
      testInp.value = dom;
      try {
        const res = await ctx.api.post('/filters/test', { domain: dom });
        lastTestResult = (res && res.data) || null;
        paintTestResult();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    const testInp = U.input({
      id: 'fltTestInput',
      mono: true,
      value: testDomainDraft,
      ph: 'doubleclick.net',
      onInput: (val) => { testDomainDraft = val; },
      onEnter: runDomainTest,
    });

    host.append(U.sec(
      t('ui_flt_test_title'),
      t('ui_flt_test_desc'),
      [
        U.field(t('ui_flt_test_lbl'), testInp, {
          btns: [U.btn(t('ui_flt_btn_test'), 'primary', runDomainTest, { icon: 'magnifier', md: true })],
        }),
        testResultSlot,
      ],
      { icon: 'magnifier' },
    ));

    // 4. 1-Click Curated Presets Grid
    if (presets.length) {
      const presetCards = U.cards(presets.map((s) => {
        const hasCountChip = Boolean(s.enabled && s.last_status === 'ok' && !s.last_error);
        const cardRows = [
          (!hasCountChip && Number(s.rules_count) > 0)
            ? { k: t('ui_flt_th_rules'), v: fmtNum(s.rules_count), mono: true }
            : null,
          { k: t('ui_flt_th_synced'), v: s.last_sync ? humanDate(s.last_sync) : t('ui_flt_never') },
        ].filter(Boolean);
        return {
          cur: Boolean(s.enabled),
          danger: Boolean(s.enabled && s.last_error),
          icon: s.enabled ? 'shield-check' : 'shield',
          iconTone: s.enabled ? (s.last_error ? 'danger' : 'success') : '',
          title: s.name || s.id,
          sub: hostFromUrl(s.url),
          subTip: s.url || '',
          mono: true,
          chipsR: [sourceStatusChip(s)],
          rows: cardRows,
          extra: s.last_error ? U.al('danger', '', s.last_error) : null,
          btns: [
            U.btn(
              s.enabled ? t('ui_flt_btn_disable') : t('ui_flt_btn_enable'),
              'tertiary',
              () => toggleSource(s),
              { icon: s.enabled ? 'xmark' : 'check' },
            ),
            s.enabled ? U.btn('', 'ghost', () => runSyncAll(s.id), { icon: 'arrow-rotate-right', tip: t('ui_flt_btn_sync_one') }) : null,
          ],
        };
      }));

      host.append(U.sec(
        t('ui_flt_presets_title'),
        t('ui_flt_presets_desc'),
        [presetCards],
        { icon: 'list-check' },
      ));
    }

    // 5. Custom GitHub / HTTPS Blocklist URLs Table
    const customTable = customLists.length
      ? U.table(
          [
            t('ui_flt_th_list'),
            t('ui_flt_th_status'),
            { label: t('ui_flt_th_rules'), al: 'right' },
            t('ui_flt_th_synced'),
            { label: '', al: 'right' },
          ],
          customLists.map((s) => ({
            dim: !s.enabled,
            cells: [
              {
                text: s.name || s.id,
                b: true,
                sub: s.last_error ? `⚠ ${s.last_error}` : (s.url || ''),
              },
              { chip: sourceStatusChip(s) },
              { text: fmtNum(s.rules_count || 0), mono: true, al: 'right' },
              { text: s.last_sync ? humanDate(s.last_sync) : t('ui_flt_never') },
              {
                al: 'right',
                btns: [
                  U.btn(
                    s.enabled ? t('ui_flt_btn_disable') : t('ui_flt_btn_enable'),
                    'tertiary',
                    () => toggleSource(s),
                  ),
                  U.btn('', 'tertiary', () => runSyncAll(s.id), { icon: 'arrow-rotate-right', tip: t('ui_flt_btn_sync_one') }),
                  U.btn('', 'gdanger', () => removeSource(s), { icon: 'trash-bin', tip: t('ui_ups_cu_btn_remove') }),
                ],
              },
            ],
          })),
          { cols: 'minmax(220px, 2.2fr) 135px 110px 150px 185px', minW: '760px' },
        )
      : U.empty('link', t('ui_flt_custom_empty'), t('ui_flt_custom_empty_d'), {
          btns: [U.btn(t('ui_flt_btn_add_list'), 'tertiary', () => openAddSourceDrawer(ctx), { icon: 'plus', md: true })],
        });

    host.append(U.sec(
      t('ui_flt_custom_urls_title'),
      t('ui_flt_custom_urls_desc'),
      [customTable],
      {
        icon: 'link',
        acts: [
          U.btn(t('ui_flt_btn_add_list'), 'primary', () => openAddSourceDrawer(ctx), { icon: 'plus' }),
        ],
      },
    ));

    // 6. Custom Rules Editor with Syntax Cheat-Sheet
    const unsavedChip = U.chip(t('ui_flt_unsaved_chip'), 'warning', { tiny: true });
    unsavedChip.hidden = !rulesDirty;

    const syncRulesDirtyUi = () => {
      discardBtn.hidden = !rulesDirty;
      unsavedChip.hidden = !rulesDirty;
    };

    const rulesTa = U.input({
      tag: 'textarea',
      mono: true,
      rows: 9,
      value: rulesDraft ?? String(d.custom_rules || ''),
      ph: '# ||ads.example.com^\n# @@||allowed.example.com^\n# 0.0.0.0 tracker.example.com',
      onInput: (val) => {
        rulesDraft = val;
        rulesDirty = val !== String(d.custom_rules || '');
        syncRulesDirtyUi();
      },
    });
    rulesTa.addEventListener('keydown', (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === 'Enter') {
        ev.preventDefault();
        saveCustomRules();
      }
    });

    const saveCustomRules = async (_ev, btn) => {
      if (btn) btn.disabled = true;
      try {
        await ctx.api.post('/filters/custom', {
          rules: rulesTa.value,
        }, { busy: t('ui_svc_applying') });
        rulesDirty = false;
        rulesDraft = rulesTa.value;
        syncRulesDirtyUi();
        toast(t('ui_flt_rules_saved'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const discardBtn = U.btn(t('ui_flt_btn_discard'), 'ghost', () => {
      rulesDraft = String(d.custom_rules || '');
      rulesTa.value = rulesDraft;
      rulesDirty = false;
      syncRulesDirtyUi();
    }, { md: true });
    discardBtn.hidden = !rulesDirty;

    const cheatRow = el('div', { class: 'gx-quick' },
      CHEAT_EXAMPLES.map((ex) => el('button', {
        type: 'button',
        title: ex.desc(),
        onclick: () => {
          const cur = rulesTa.value;
          const sep = cur && !cur.endsWith('\n') ? '\n' : '';
          rulesTa.value = `${cur}${sep}${ex.syntax}\n`;
          rulesDraft = rulesTa.value;
          rulesDirty = rulesDraft !== String(d.custom_rules || '');
          syncRulesDirtyUi();
          rulesTa.focus();
        },
      }, el('b', { text: ex.syntax }), el('span', { style: 'opacity:.75;margin-left:5px', text: `— ${ex.desc()}` }))));

    host.append(U.sec(
      t('ui_flt_editor_title'),
      t('ui_flt_editor_desc'),
      [
        cheatRow,
        rulesTa,
        U.btns([
          discardBtn,
          U.btn(t('ui_flt_btn_save_rules'), 'primary', saveCustomRules, { icon: 'check', md: true }),
        ], { end: true }),
      ],
      { icon: 'code', chips: [unsavedChip] },
    ));
  },

  _renderSniTab(host, sni, warpInit, ctx, rerender) {
    if (!sni) {
      host.append(U.empty(
        'globe',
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
    const stats = liveSni.stats || {};
    const presets = Array.isArray(liveSni.presets) ? liveSni.presets : [];
    const eligible = liveSni.eligible !== false;
    const isEnabled = Boolean(liveSni.enabled);
    const isRunning = Boolean(liveSni.running);
    const errSlot = el('div');

    // Track per-preset live telemetry + active user chips + authorized devices refs
    const presetRefs = new Map();
    const presetDataMap = new Map(presets.map((p) => [p.id, { ...p }]));
    const inFlightUsers = new Set();
    const inFlightPrefixes = new Set();
    let usersAccessList = Array.isArray(liveSni.users_access) ? [...liveSni.users_access] : [];
    let authDevicesList = Array.isArray(liveSni.authorized_devices) ? [...liveSni.authorized_devices] : [];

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
      const payload = {
        enabled: Boolean(enabledOverride),
        presets: Array.isArray(sniDraft.presets) ? [...sniDraft.presets] : [],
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

    const saveSniConfig = async (enabledVal) => {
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
      try {
        await ctx.api.post('/sni/config', reqPayload, { busy: t('ui_svc_applying') });
        if (!disableOnly) {
          sniDirty = false;
          sniDraft = null;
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
    const liveChipDot = el('span', { class: `gx-snidot${initLive.connected ? ' gx-snidot--pulse' : ' gx-snidot--idle'}`, 'aria-hidden': 'true' });
    const liveChipLbl = el('span', { text: initLive.connected ? t('ui_live_badge') : t('ui_live_reconn') });
    const liveChip = el('span', { class: `gx-livechip${initLive.connected ? '' : ' is-off'}` }, liveChipDot, liveChipLbl);
    const syncLiveChip = (isConn) => {
      liveChip.classList.toggle('is-off', !isConn);
      liveChipDot.classList.toggle('gx-snidot--pulse', Boolean(isConn));
      liveChipDot.classList.toggle('gx-snidot--idle', !isConn);
      liveChipLbl.textContent = isConn ? t('ui_live_badge') : t('ui_live_reconn');
    };

    const masterBtn = U.btn(
      isEnabled ? t('ui_sni_btn_disable') : t('ui_sni_btn_enable'),
      isEnabled ? 'tertiary' : 'primary',
      () => saveSniConfig(!isEnabled),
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

    host.append(U.sec(
      t('ui_sni_title'),
      t('ui_sni_sub'),
      heroBlocks,
      {
        icon: 'globe',
        chips: [statusChip],
        acts: [masterBtn],
      },
    ));

    // Footer dirty-sync references (populated below)
    let resetBtn = null;
    let saveBtn = null;
    let unsavedChip = null;

    const syncDirtyState = () => {
      sniDirty = isSniDraftDirty(sniDraft, sni);
      if (resetBtn) resetBtn.hidden = !sniDirty;
      if (unsavedChip) unsavedChip.hidden = !sniDirty;
      if (saveBtn) saveBtn.disabled = !sniDirty;
    };

    // 2. Turnkey Service Presets Grid (2-col desktop / 1-col mobile)
    const presetGrid = el('div', { class: 'gx-sni-grid' });
    presets.forEach((p) => {
      const meta = SNI_PRESET_META[p.id] || { icon: 'globe', titleKey: '' };
      const titleText = meta.titleKey ? t(meta.titleKey) : (p.name || p.id);
      const isOn = sniDraft.presets.includes(p.id);
      const sampleList = Array.isArray(p.domains_sample) ? p.domains_sample.slice(0, 3) : [];
      const sampleStr = sampleList.length
        ? `${sampleList.join(', ')}${Number(p.domain_count || 0) > sampleList.length ? '…' : ''}`
        : '';

      const domChip = U.chip(
        t('ui_sni_domains_cnt', fmtNum(p.domain_count || 0)),
        isOn ? 'accent' : 'default',
        { tiny: true, nodot: true },
      );
      const liveDot = el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' });
      const liveBadge = U.chip(t('ui_sni_preset_live'), 'success', { tiny: true, nodot: true });
      const statsEl = el('span', { class: 'gx-sni-card__stats' });
      const usersSlot = el('div', { class: 'gx-sni-pusers' });

      presetRefs.set(p.id, {
        liveDot,
        liveBadge,
        statsEl,
        usersSlot,
        lastTotalBytes: null,
        lastTrafficAt: 0,
      });

      const card = el('button', {
        type: 'button',
        role: 'checkbox',
        'aria-checked': String(isOn),
        class: `gx-sni-card${isOn ? ' is-on' : ''}`,
        onclick: () => {
          const cur = sniDraft.presets.includes(p.id);
          if (cur) {
            sniDraft.presets = sniDraft.presets.filter((x) => x !== p.id);
          } else {
            sniDraft.presets = [...sniDraft.presets, p.id];
          }
          const nowOn = !cur;
          card.classList.toggle('is-on', nowOn);
          card.setAttribute('aria-checked', String(nowOn));
          domChip.classList.toggle('gx-chip--accent', nowOn);
          syncDirtyState();
        },
      },
      el('div', { class: 'gx-sni-card__top' },
        el('div', { class: 'gx-sni-card__id' },
          el('span', { class: 'gx-sni-card__ic' }, icon(meta.icon, 16)),
          el('div', { class: 'gx-sni-card__tt' },
            el('div', { class: 'gx-usr-namerow' },
              liveDot,
              el('span', { class: 'gx-sni-card__name', text: titleText }),
              liveBadge),
            sampleStr ? el('span', { class: 'gx-sni-card__ex', text: sampleStr, title: sampleStr }) : null)),
        el('div', { class: 'gx-sni-card__right' },
          el('span', { class: 'gx-sni-sw', 'aria-hidden': 'true' }))),
      el('div', { class: 'gx-sni-card__foot' },
        domChip,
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
    });

    unsavedChip = U.chip(t('ui_flt_unsaved_chip'), 'warning', { tiny: true });
    unsavedChip.hidden = !sniDirty;

    host.append(U.sec(
      t('ui_sni_presets_title'),
      t('ui_sni_presets_desc'),
      [presetGrid],
      { icon: 'list-check', chips: [unsavedChip] },
    ));

    // 2b. Open-by-Default: Authorized Devices & Per-User SNI Proxy Access
    const usersAccessSlot = el('div', { class: 'gx-sni-uaccess' });
    const devicesSlot = el('div', { class: 'gx-sni-devwrap' });

    const toggleUserSni = async (uItem, swBtn) => {
      if (!uItem || inFlightUsers.has(uItem.id)) return;
      const nextOn = !uItem.sni_enabled;
      inFlightUsers.add(uItem.id);
      if (swBtn) swBtn.disabled = true;
      try {
        const res = await ctx.api.post('/users/sni', { id: uItem.id, sni_enabled: nextOn }, { busy: t('ui_svc_applying') });
        toast(nextOn ? t('ui_usr_sni_on_toast', uItem.name || uItem.id) : t('ui_usr_sni_off_toast', uItem.name || uItem.id));
        const nextSni = res && res.data && res.data.sni;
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

    const paintUsersAccessStrip = () => {
      usersAccessSlot.innerHTML = '';
      if (!usersAccessList.length) return;
      usersAccessList.forEach((uItem) => {
        const isOn = uItem.sni_enabled !== false;
        const label = uItem.id === '_admin'
          ? t('ui_usr_admin_badge')
          : (uItem.id === '_dot' ? 'DoT' : (uItem.name || uItem.id));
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

    const paintAuthorizedDevices = () => {
      devicesSlot.innerHTML = '';
      if (!authDevicesList.length) {
        devicesSlot.append(el('div', { class: 'gx-ov-empty', text: t('ui_sni_auth_empty') }));
        return;
      }
      const rows = authDevicesList.map((dev) => {
        const uLabel = dev.user_id === '_admin'
          ? t('ui_usr_admin_badge')
          : (dev.user_id === '_dot' ? 'DoT' : (dev.user_name || dev.user_id || '—'));
        const userSniOn = dev.user_sni_enabled !== false;
        const devSniOn = dev.device_sni_enabled !== false;
        const lastMs = Number(dev.last_seen_ms) || (Number(dev.last_seen) ? Number(dev.last_seen) * 1000 : 0);
        const agoEl = el('span', { text: lastMs > 0 ? live.formatAgeMs(lastMs) : '—' });
        if (lastMs > 0) agoEl.dataset.agoTs = String(lastMs);
        const actNode = el('div', { class: 'gx-dev-ipcell' },
          el('div', { class: 'gx-usr-live' },
            Number(dev.active_conns) > 0 ? el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' }) : null,
            agoEl),
          dev.last_host
            ? el('span', { class: 'gx-usr-live__dom gx-mono', text: dev.last_host, title: dev.last_host })
            : null);

        const ipNode = el('div', { class: 'gx-dev-ipcell' },
          el('div', { class: 'gx-dev-iprow' },
            el('span', { class: 'gx-mono', text: dev.ip || dev.prefix || '—', title: dev.prefix || dev.ip || '' }),
            dev.proto ? U.chip(String(dev.proto), 'default', { tiny: true, nodot: true }) : null));

        const sniDown = Number(dev.bytes_down) || 0;
        const sniUp = Number(dev.bytes_up) || 0;
        const sniConns = Number(dev.conns) || 0;
        const trafNode = el('div', { class: `gx-usr-snitraf${(sniDown + sniUp) === 0 ? ' is-idle' : ''}` },
          el('div', { class: 'gx-usr-snitraf__top' },
            Number(dev.active_conns) > 0 ? el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' }) : null,
            el('span', { text: (sniDown + sniUp) > 0 ? `↓ ${fmtBytes(sniDown)} · ↑ ${fmtBytes(sniUp)}` : fmtBytes(0) })),
          sniConns > 0 ? el('div', { class: 'gx-usr-snitraf__sub', text: t('ui_sni_conns_short', fmtNum(sniConns)) }) : null);

        const sw = buildInlineSwitch(
          devSniOn,
          `${dev.ip || dev.prefix} — SNI Proxy`,
          (btn) => toggleDeviceSni(dev, btn),
          !userSniOn || inFlightPrefixes.has(dev.prefix),
        );
        const swCell = el('div', { class: 'gx-dev-ipcell' },
          sw,
          !userSniOn ? el('span', { class: 'gx-dev-hint', text: t('ui_usr_dev_user_off') }) : null);

        return {
          dim: !userSniOn || !devSniOn,
          cells: [
            { text: uLabel, b: true },
            { node: ipNode },
            { node: actNode },
            { node: trafNode },
            { node: swCell, al: 'right' },
          ],
        };
      });

      devicesSlot.append(U.table(
        [
          t('ui_sni_auth_th_user'),
          t('ui_usr_dev_th_ip'),
          t('ui_usr_dev_th_act'),
          t('ui_usr_dev_th_sni'),
          { label: t('ui_usr_th_sni'), al: 'right' },
        ],
        rows,
        { cols: 'minmax(110px, 1.1fr) minmax(150px, 1.35fr) minmax(140px, 1.4fr) 136px 120px', minW: '680px', compact: true },
      ));
    };

    paintUsersAccessStrip();
    paintAuthorizedDevices();

    host.append(U.sec(
      t('ui_sni_auth_sec_title'),
      t('ui_sni_auth_sec_desc', String(liveSni.auth_ttl_hours || 24)),
      [
        usersAccessList.length ? el('div', { class: 'gx-plain' },
          el('div', { class: 'gx-field__lbl', text: t('ui_sni_auth_users_lbl') }),
          usersAccessSlot) : null,
        devicesSlot,
      ].filter(Boolean),
      { icon: 'smartphone' },
    ));

    // Live SSE Pulse Consumer (updates ONLY telemetry DOM refs, NEVER touches sniDraft)
    const applyLiveStatus = (nextStatus) => {
      if (!nextStatus || typeof nextStatus !== 'object') return;
      liveSni.enabled = nextStatus.enabled !== undefined ? Boolean(nextStatus.enabled) : liveSni.enabled;
      liveSni.running = nextStatus.running !== undefined ? Boolean(nextStatus.running) : liveSni.running;
      if (nextStatus.authorized_clients_count !== undefined) {
        liveSni.authorized_clients_count = Number(nextStatus.authorized_clients_count) || 0;
      }
      if (nextStatus.total_domains !== undefined) {
        liveSni.total_domains = Number(nextStatus.total_domains) || 0;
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
      if (Array.isArray(nextStatus.users_access)) {
        usersAccessList = [...nextStatus.users_access];
        paintUsersAccessStrip();
      }
      if (Array.isArray(nextStatus.authorized_devices)) {
        authDevicesList = [...nextStatus.authorized_devices];
        paintAuthorizedDevices();
      }
      paintHeroMetrics();
    };

    const applyPulseEvent = (ev) => {
      if (!ev) return;
      if (ev.type === 'status' || ev.type === 'hello') {
        const st = live.getState();
        syncLiveChip(Boolean(ev.connected !== false && st.connected));
      }
      if (ev.type === 'pulse' && ev.sni_live && typeof ev.sni_live === 'object') {
        syncLiveChip(true);
        const sl = ev.sni_live;
        liveSni.enabled = sl.enabled !== undefined ? Boolean(sl.enabled) : liveSni.enabled;
        liveSni.running = sl.running !== undefined ? Boolean(sl.running) : liveSni.running;
        if (sl.authorized_clients_count !== undefined) {
          liveSni.authorized_clients_count = Number(sl.authorized_clients_count) || 0;
        }
        liveSni.stats = {
          ...(liveSni.stats || {}),
          active_conns: Number(sl.active_conns) || 0,
          conns_total: Number(sl.conns_total) || 0,
          bytes_down: Number(sl.bytes_down) || 0,
          bytes_up: Number(sl.bytes_up) || 0,
          windows: sl.windows || (liveSni.stats && liveSni.stats.windows) || {},
        };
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
          const devKey = (d) => String((d && (d.prefix || d.ip)) || '');
          const totalAuth = Number(sl.authorized_clients_count) || 0;
          const truncatedPulse = sl.devices.length >= 16
            || (sl.devices.length === 8 && authDevicesList.length > 8 && totalAuth > 8);
          if (truncatedPulse) {
            const incomingKeys = new Set();
            const mergedDevs = [];
            sl.devices.forEach((d) => {
              const k = devKey(d);
              if (k) incomingKeys.add(k);
              mergedDevs.push(d);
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

    sniLiveState = { applyStatus: applyLiveStatus };
    live.acquire('filters');
    unsubSniLive = live.subscribe(applyPulseEvent);
    sniClockTimer = setInterval(() => live.tickClocks(host), 1000);
    const cachedPulse = live.getLastPulse();
    if (cachedPulse) applyPulseEvent({ type: 'pulse', ...cachedPulse });

    // 3. Collapsible Clean Settings: Custom Domains & Exclusions
    const customCnt = parseSniLines(sniDraft.customText).length;
    const excludeCnt = parseSniLines(sniDraft.excludeText).length;
    const customCountChip = U.chip(String(customCnt + excludeCnt), 'accent', { tiny: true, nodot: true });
    customCountChip.hidden = (customCnt + excludeCnt) === 0;
    const syncCustomChip = () => {
      const total = parseSniLines(sniDraft.customText).length + parseSniLines(sniDraft.excludeText).length;
      const tNode = customCountChip.querySelector('.gx-chip__t') || customCountChip;
      tNode.textContent = String(total);
      customCountChip.hidden = total === 0;
    };

    const customTa = U.input({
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
    const excludeTa = U.input({
      tag: 'textarea',
      mono: true,
      rows: 3,
      value: sniDraft.excludeText,
      ph: 'update.example.com',
      onInput: (val) => {
        sniDraft.excludeText = val;
        syncCustomChip();
        syncDirtyState();
      },
    });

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
      ], { min: '240px' })));

    host.append(domainsDetails);

    // 4. Collapsible Clean Settings: Access Security & Egress Route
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

    // ── 1-Click Cloudflare WARP / goWARP Card ──────────────────────────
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
    let warpKeyReveal = false;
    const warpCardHost = el('div', { class: 'gx-warp-wrap' });
    warpCardHost.hidden = sniDraft.exit_mode === 'socks5';

    const syncWarpSummaryChips = () => {
      const wPort = Number(warpData.socks_port || sni.warp_port) || 40000;
      const wReady = Boolean(warpData.connected || sni.warp_detected);
      const wTier = String(warpData.tier || 'off').toLowerCase();
      const curExit = (sniDraft && sniDraft.exit_mode) || sni.exit_mode || 'direct';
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

    const initWarpReady = Boolean(warpData.connected || sni.warp_detected);
    const initWarpTier = String(warpData.tier || 'off').toLowerCase();
    const initWarpPort = Number(warpData.socks_port || sni.warp_port) || 40000;
    const secSummaryChip = U.chip(
      sniDraft.exit_mode === 'warp'
        ? (initWarpReady && initWarpTier === 'plus' ? 'WARP+' : (initWarpReady ? 'WARP Free' : 'WARP'))
        : (sniDraft.exit_mode === 'socks5' ? 'SOCKS5' : t('ui_sni_exit_direct')),
      sniDraft.exit_mode === 'warp' && initWarpReady ? (initWarpTier === 'plus' ? 'success' : 'accent') : 'default',
      { tiny: true, nodot: true },
    );

    const exitWrap = el('div', { class: 'gx-sni-exits', role: 'radiogroup', 'aria-label': t('ui_sni_exit_lbl') });
    const exitBtnMap = {};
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
          warpCardHost.hidden = opt.id === 'socks5';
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

    // 5. Save & Route Test Footer
    const testResultSlot = el('div', { class: 'gx-sni-testres' });
    const paintSniTest = () => {
      testResultSlot.innerHTML = '';
      if (!sniTestResult) return;
      const r = sniTestResult;
      const dom = r.domain || sniTestDomain || 'gemini.google.com';
      const lat = r.latency_ms !== undefined && r.latency_ms !== null ? fmtNum(r.latency_ms) : '0';
      if (r.matched && r.sni_running) {
        testResultSlot.append(U.al(
          'success',
          t('ui_sni_test_ok', dom, r.spoof_ipv4 || r.preset || 'SNI', lat),
          '',
        ));
      } else if (r.matched && !r.sni_running) {
        testResultSlot.append(U.al(
          'warning',
          t('ui_sni_test_stopped', dom, r.preset || 'custom'),
          '',
        ));
      } else {
        testResultSlot.append(U.al('warning', t('ui_sni_test_miss', dom), ''));
      }
    };
    paintSniTest();

    const runSniTest = async () => {
      const dom = String(sniTestDomain || '').trim().toLowerCase();
      try {
        const res = await ctx.api.post('/sni/test', dom ? { domain: dom } : {});
        sniTestResult = (res && res.data) || null;
        paintSniTest();
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      }
    };

    let sniTestBtn = null;
    const sniTestInp = U.input({
      mono: true,
      value: sniTestDomain,
      ph: t('ui_sni_test_ph'),
      onInput: (val) => { sniTestDomain = val; },
      onEnter: () => { if (sniTestBtn) sniTestBtn.click(); else runSniTest(); },
    });
    sniTestBtn = U.btn(t('ui_sni_btn_test'), 'tertiary', runSniTest, { icon: 'magnifier', md: true });

    resetBtn = U.btn(t('ui_sni_btn_reset'), 'ghost', () => {
      sniDraft = makeSniDraft(sni);
      sniDirty = false;
      rerender();
    }, { md: true });
    resetBtn.hidden = !sniDirty;

    saveBtn = U.btn(
      t('ui_sni_btn_save'),
      'primary',
      () => saveSniConfig(isEnabled),
      { icon: 'check', md: true, dis: !sniDirty },
    );

    host.append(el('div', { class: 'gx-sni-foot' },
      el('div', { class: 'gx-sni-foot__test' },
        sniTestInp,
        sniTestBtn),
      el('div', { class: 'gx-sni-foot__acts' },
        resetBtn,
        saveBtn),
      testResultSlot));
  },
};
