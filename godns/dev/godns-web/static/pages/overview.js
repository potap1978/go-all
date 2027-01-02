// Overview dashboard page for goDNS pro v1.1.0.
// Displays resolver health & version, active Bind IP & DoH/DoT ports, detected VPS Neighbours
// strip, 4 KPI cards (Queries 24h/1h, Blocked by filters + %, Cache hit %, Active personal users),
// SVG traffic chart, Upstream warm-RTT table, Domain & TLS Certificate expiry, and "How to Open Panel".

import { t, getLang } from '../i18n.js';
import {
  el, icon, U, toast, fmtNum, fmtShort, fmtBytes, fmtAgo, humanDate, daysUntil, certBadge, cleanOwnerLabel,
} from '../ui.js';
import * as live from '../live.js';

let analyticsWindow = '24h'; // '1h' | '24h' | '7d' | '30d'
let destTab = 'top'; // 'top' | 'sni' | 'categories' | 'blocked'
let analyticsReqSeq = 0;
let cachedUpstreams = null;
let cachedAnalytics = {};
let unsubLive = null;
let overviewVisHandler = null;
let livePaintRaf = null;
let activeHost = null;
let liveCtx = null;
let livePaused = false;
let resyncTimer = null;
let lastResyncAt = 0;
let lastSyncedSeq = 0;
let lastSyncedSniBytes = 0;
let pendingResync = false;

function cleanupLive() {
  if (unsubLive) {
    unsubLive();
    unsubLive = null;
  }
  if (overviewVisHandler) {
    document.removeEventListener('visibilitychange', overviewVisHandler);
    overviewVisHandler = null;
  }
  if (livePaintRaf) {
    cancelAnimationFrame(livePaintRaf);
    livePaintRaf = null;
  }
  if (resyncTimer) {
    clearTimeout(resyncTimer);
    resyncTimer = null;
  }
  pendingResync = false;
  liveCtx = null;
}

const EN_UPSTREAM_NAME_MAP = {
  'Quad9 без фильтрации': 'Quad9 unfiltered',
  'AdGuard без фильтрации': 'AdGuard non-filtering',
  'DNS4EU без фильтрации': 'DNS4EU unfiltered',
  'Яндекс DNS — базовый': 'Yandex DNS — Basic',
  'Яндекс DNS — безопасный': 'Yandex DNS — Safe',
};

function fmtUpstreamName(u) {
  const raw = String((u && (u.name || u.id)) || '');
  if (getLang() !== 'en') return raw;
  if (u && u.name_en) return String(u.name_en);
  if (Object.prototype.hasOwnProperty.call(EN_UPSTREAM_NAME_MAP, raw)) {
    return EN_UPSTREAM_NAME_MAP[raw];
  }
  return raw
    .replace(/без фильтрации/gi, 'unfiltered')
    .replace(/Яндекс DNS/g, 'Yandex DNS')
    .replace(/базовый/gi, 'Basic')
    .replace(/безопасный/gi, 'Safe')
    .replace(/семейный/gi, 'Family');
}

function fmtUpstreamFilterLabel(u) {
  const f = String((u && u.filter) || '').trim().toLowerCase();
  if (f === 'none') return t('ui_ups_filter_none');
  if (getLang() === 'en') {
    if (u && u.filter_label_en) return String(u.filter_label_en);
    if (f === 'ads' || f === 'adblock') return 'Adblock';
    if (f === 'security' || f === 'malware') return 'Security';
    if (f === 'family') return 'Family';
    return f || 'filter';
  }
  return (u && u.filter_label) || f || 'filter';
}

const CAT_LABEL_KEY = {
  ai: 'ui_ov_cat_ai',
  messaging: 'ui_ov_cat_messaging',
  media: 'ui_ov_cat_media',
  cloud_os: 'ui_ov_cat_cloud_os',
  dev: 'ui_ov_cat_dev',
  ads: 'ui_ov_cat_ads',
  other: 'ui_ov_cat_other',
};

const SNI_PRESET_SHORT_KEY = {
  gemini: 'ui_ov_sni_pr_gemini',
  openai: 'ui_ov_sni_pr_openai',
  claude: 'ui_ov_sni_pr_claude',
  dev_ai: 'ui_ov_sni_pr_dev_ai',
  dev_vendors: 'ui_ov_sni_pr_dev_vendors',
  media_work: 'ui_ov_sni_pr_media_work',
  games: 'ui_ov_sni_pr_games',
  streaming: 'ui_ov_sni_pr_streaming',
};

function fmtQpm(v) {
  const n = Number(v) || 0;
  if (n >= 100) return String(Math.round(n));
  return n.toFixed(1).replace(/\.0$/, '');
}

function fmtPct1(v) {
  const n = Math.max(0, Math.min(100, Number(v) || 0));
  if (n > 0 && n < 1) return n.toFixed(1);
  return String(Math.round(n));
}

function userDotIdx(seed) {
  let h = 0;
  const s = String(seed || 'u');
  for (let i = 0; i < s.length; i += 1) {
    h = (h * 31 + s.charCodeAt(i)) >>> 0;
  }
  return h % 8;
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

function winValue(w) {
  if (!w || w.mark === 'none') return '—';
  const body = typeof w.count === 'number' ? fmtShort(w.count) : w.human;
  return (w.mark === 'approx' ? '≈' : '') + body;
}

function formatBindLabel(bindIp, bindIp6) {
  const raw4 = String(bindIp || '').trim();
  const raw6 = String(bindIp6 || '').trim();
  const v4Off = raw4 === 'none' || raw4 === 'off';
  const v6Off = raw6 === 'none' || raw6 === 'off';
  const v4 = (!raw4 || raw4 === 'all' || raw4 === '0.0.0.0' || v4Off) ? '' : raw4;
  const v6 = (!raw6 || raw6 === 'all' || raw6 === '::' || v6Off) ? '' : raw6;
  if (v4Off) {
    return t('ui_net_v6_only_short', v6 || t('ui_net_all_ifaces_short'));
  }
  if (!v4 && !v6) return t('ui_net_all_ifaces_short');
  return [v4, v6].filter(Boolean).join(' / ');
}

function latencyCell(measureObj) {
  if (!measureObj) return { text: '—', al: 'right', col: 'var(--muted)' };
  if (measureObj.error) return { chip: U.chip(measureObj.error, 'danger', { tiny: true }), al: 'right' };
  const warm = measureObj.warm != null ? t('ui_ups_ms', measureObj.warm) : '—';
  const cold = measureObj.cold != null ? t('ui_ups_cold_paren', measureObj.cold) : '';
  return {
    text: `${measureObj.degraded ? '~' : ''}${warm}`,
    sub: cold,
    b: true,
    al: 'right',
  };
}

export default {
  interval: 10000,

  invalidateCache() {
    cachedUpstreams = null;
    cachedAnalytics = {};
  },

  unmount() {
    cleanupLive();
    live.release('overview');
    activeHost = null;
  },

  isLiveManaged() {
    return Boolean(liveCtx && activeHost && activeHost.childElementCount > 0);
  },

  onSilentData(payload, ctx) {
    if (!liveCtx || !activeHost) return;
    const nextOv = (payload && payload.overview) || payload || {};
    const prevOv = liveCtx.getOverview() || {};
    const infraChanged = nextOv.service !== prevOv.service
      || nextOv.cert_days !== prevOv.cert_days
      || nextOv.cert_mode !== prevOv.cert_mode
      || nextOv.doh_port !== prevOv.doh_port
      || nextOv.dot_enabled !== prevOv.dot_enabled
      || nextOv.bind_ip !== prevOv.bind_ip
      || nextOv.domain !== prevOv.domain;
    if (infraChanged) {
      this.render(activeHost, payload, ctx);
      return;
    }
    liveCtx.setOverview(nextOv);
    const nextAn = (payload && payload.analytics && (!payload.analytics.window || payload.analytics.window === analyticsWindow))
      ? payload.analytics
      : null;
    if (nextAn) {
      cachedAnalytics[analyticsWindow] = nextAn;
      liveCtx.setAnalytics(nextAn);
    } else {
      liveCtx.repaint();
    }
  },

  async load(ctx, opts = {}) {
    const manual = Boolean(opts && opts.manual);
    const needUps = manual || !cachedUpstreams;
    const win = analyticsWindow;
    const [ovRes, anRes, upsRes] = await Promise.all([
      ctx.api.get('/overview'),
      ctx.api.getQuiet(`/overview/analytics?window=${encodeURIComponent(win)}`),
      needUps ? ctx.api.getQuiet('/upstreams') : Promise.resolve(null),
    ]);
    if (upsRes && upsRes.data) {
      cachedUpstreams = upsRes.data;
    }
    if (anRes && anRes.data) {
      cachedAnalytics[win] = anRes.data;
    }
    return {
      overview: (ovRes && ovRes.data) || {},
      analytics: (anRes && anRes.data) || cachedAnalytics[win] || null,
      upstreams: (upsRes && upsRes.data) || cachedUpstreams || null,
    };
  },

  render(host, payload, ctx) {
    cleanupLive();
    activeHost = host;
    host.innerHTML = '';
    let d = (payload && payload.overview) || payload || {};
    const payloadAn = (payload && payload.analytics && (!payload.analytics.window || payload.analytics.window === analyticsWindow))
      ? payload.analytics
      : null;
    let analytics = payloadAn || cachedAnalytics[analyticsWindow] || null;
    const upsExtra = (payload && payload.upstreams) || {};
    const measureMap = upsExtra.measure || {};

    // 1. Actionable Alert Signals (only when needed)
    if (d.service === 'stopped') {
      host.append(U.al('warning', t('ui_ov_sig_stopped'), t('ui_ov_sig_stopped_d'), {
        card: true,
        btns: [
          U.btn(t('ui_svc_btn_restart'), 'primary', async (_ev, btn) => {
            btn.disabled = true;
            try {
              await ctx.api.post('/service/restart', {}, { busy: t('ui_svc_applying') });
              toast(t('ui_svc_applied'));
              await ctx.refresh();
              if (ctx.refreshShell) ctx.refreshShell();
            } catch (err) {
              toast(err.message, '', 'danger');
            } finally {
              btn.disabled = false;
            }
          }, { icon: 'play' }),
          U.btn(t('ui_nav_logs'), 'tertiary', () => ctx.go('logs'), { icon: 'stethoscope' }),
        ],
      }));
    }

    if (d.domain && d.cert_days !== null && d.cert_days !== undefined) {
      const days = Number(d.cert_days);
      if (days <= 0) {
        host.append(U.al('danger', t('ui_ov_sig_cert_expired'), d.domain, {
          card: true,
          btns: [U.btn(t('ui_nav_network'), 'danger', () => ctx.go('network'), { icon: 'globe' })],
        }));
      } else if (days <= 14) {
        host.append(U.al('warning', t('ui_ov_sig_cert_expiring', days), d.domain, {
          card: true,
          btns: [U.btn(t('ui_nav_network'), 'tertiary', () => ctx.go('network'), { icon: 'globe' })],
        }));
      }
    }

    // 1b. IP-Cert Status & Domain Upgrade Banner when running in IP-only cert mode
    if (d.cert_mode === 'ip') {
      const ipc = d.ip_cert || {};
      const isLeIp = ipc.kind === 'le';
      const ipLabel = d.cert_host || (d.bind_ip && d.bind_ip !== 'all' ? d.bind_ip : location.hostname);
      const hrs = ipc.hours_left != null ? Math.max(0, Math.round(Number(ipc.hours_left))) : 144;
      host.append(U.al(
        isLeIp ? 'accent' : 'warning',
        isLeIp ? t('ui_ipcert_le_title') : t('ui_ipcert_self_title'),
        isLeIp ? t('ui_ipcert_le_desc', ipLabel, hrs) : t('ui_ipcert_self_desc', ipLabel),
        {
          card: true,
          code: (!isLeIp && ipc.fingerprint) ? `SHA-256: ${ipc.fingerprint}` : '',
          btns: [
            U.btn(t('ui_ipcert_btn_upgrade'), isLeIp ? 'primary' : 'tertiary', () => ctx.go('network'), { icon: 'globe' }),
          ],
        },
      ));
    }

    // 1c. Dismissible Multi-IP Opportunity Banner (dedicated secondary IP with free :443)
    const mhint = d.multi_ip_hint || {};
    const recDedIp = String(mhint.recommended_dedicated_ip || '').trim();
    const bindRaw = String(d.bind_ip || '').trim().toLowerCase();
    const onWildcardOrNon443 = (String(d.doh_port || '443') !== '443') || !bindRaw || bindRaw === 'all' || bindRaw === '0.0.0.0';
    let multiDismissed = false;
    try { multiDismissed = sessionStorage.getItem('godns-multiip-dismissed') === recDedIp; } catch (e) { /* ignore */ }
    if (recDedIp && onWildcardOrNon443 && !multiDismissed && bindRaw !== recDedIp.toLowerCase()) {
      const mSlot = el('div');
      const rawOwner = mhint.primary_443_owner || '';
      const cleanOwner = cleanOwnerLabel(rawOwner) || rawOwner;
      const mDesc = (mhint.primary_443_busy && cleanOwner)
        ? t('ui_multiip_banner_desc', cleanOwner, recDedIp)
        : t('ui_multiip_banner_desc_wild', recDedIp);
      mSlot.append(U.al('accent', t('ui_multiip_banner_title', recDedIp), mDesc, {
        card: true,
        btns: [
          U.btn(t('ui_multiip_banner_btn'), 'primary', () => ctx.go('network'), { icon: 'globe' }),
          U.btn(t('ui_multiip_banner_hide'), 'ghost', () => {
            try { sessionStorage.setItem('godns-multiip-dismissed', recDedIp); } catch (e) { /* ignore */ }
            mSlot.remove();
          }),
        ],
      }));
      host.append(mSlot);
    }

    // 2. Upgraded 4-KPI Strip (synced live with active analytics window)
    const winLabelFor = (w) => {
      if (w === '1h') return t('ui_ov_an_win_1h');
      if (w === '7d') return t('ui_ov_an_win_7d');
      if (w === '30d') return t('ui_ov_an_win_30d');
      return t('ui_ov_an_win_24h');
    };

    const kpiSlot = el('div');
    host.append(kpiSlot);

    let kpiNodes = null;
    let sniStripRefs = null;
    let chartSlotRef = null;
    let distBarRefs = null;
    let renderDestListFn = null;
    let renderClientsListFn = null;
    let lastChartSig = '';
    let lastDestSig = '';
    let lastClientsSig = '';
    let hiddenDirty = false;
    let rafFlags = { chart: false, dist: false, dest: false, clients: false, bumpQ: false, bumpBlk: false };
    let liveState = live.getState();

    const liveChipDot = el('span', { class: `gx-snidot${(!livePaused && liveState.connected) ? ' gx-snidot--pulse' : ' gx-snidot--idle'}`, 'aria-hidden': 'true' });
    const liveChipLbl = el('span', { text: livePaused ? t('ui_live_paused_badge') : (liveState.connected ? t('ui_live_badge') : t('ui_live_reconn')) });
    const liveChip = el('button', {
      type: 'button',
      class: `gx-livechip gx-livechip--btn${livePaused ? ' is-paused' : (liveState.connected ? '' : ' is-off')}`,
      'aria-pressed': String(!livePaused),
      title: livePaused ? t('ui_ov_live_resume_tip') : t('ui_ov_live_pause_tip'),
    }, liveChipDot, liveChipLbl);

    const syncLiveChip = (isConn) => {
      liveChip.classList.toggle('is-paused', livePaused);
      liveChip.classList.toggle('is-off', !livePaused && !isConn);
      liveChip.setAttribute('aria-pressed', String(!livePaused));
      liveChip.title = livePaused ? t('ui_ov_live_resume_tip') : t('ui_ov_live_pause_tip');
      liveChipDot.classList.toggle('gx-snidot--pulse', !livePaused && Boolean(isConn));
      liveChipDot.classList.toggle('gx-snidot--paused', livePaused);
      liveChipDot.classList.toggle('gx-snidot--idle', !livePaused && !isConn);
      const nextLbl = livePaused
        ? t('ui_live_paused_badge')
        : (isConn ? t('ui_live_badge') : t('ui_live_reconn'));
      if (liveChipLbl.textContent !== nextLbl) liveChipLbl.textContent = nextLbl;
    };

    const setTextIfChanged = (node, txt) => {
      if (node && node.textContent !== txt) {
        node.textContent = txt;
        return true;
      }
      return false;
    };

    const bumpNode = (node) => {
      if (!node || !node.classList) return;
      node.classList.remove('gx-live-bump');
      if (typeof node.offsetWidth === 'number') { void node.offsetWidth; }
      node.classList.add('gx-live-bump');
    };

    const computeKpiViewModel = () => {
      const wins = (d.stats && Array.isArray(d.stats.windows)) ? d.stats.windows : [];
      const winMap = Object.fromEntries(wins.map((w) => [w.name, w]));
      const w1d = winMap['1d'];
      const w1h = winMap['1h'];
      const fs = d.filters_summary || {};
      const us = d.users_summary || {};
      const anSum = (analytics && analytics.summary) || {};
      const anHasData = Number(anSum.total) > 0;
      const sniSum = (analytics && analytics.sni) || d.sni_summary || {};
      const sniWin = (sniSum.windows && sniSum.windows[analyticsWindow]) || null;
      const sniDown = sniWin ? (Number(sniWin.bytes_down) || 0) : (Number(sniSum.window_bytes_down ?? sniSum.bytes_down) || 0);
      const sniUp = sniWin ? (Number(sniWin.bytes_up) || 0) : (Number(sniSum.window_bytes_up ?? sniSum.bytes_up) || 0);

      const q24Raw = w1d && typeof w1d.count === 'number' ? w1d.count : null;
      const blocked24 = anHasData ? (Number(anSum.blocked) || 0) : (Number(fs.blocked_24h) || 0);
      const blockedPctNum = anHasData
        ? Number(anSum.blocked_pct || 0)
        : ((q24Raw && q24Raw > 0 && blocked24 > 0) ? Math.min(100, Math.round((blocked24 / q24Raw) * 100)) : 0);
      const blockedPct = blockedPctNum > 0 ? ` (${fmtPct1(blockedPctNum)}%)` : '';

      const kpiQueriesKey = analyticsWindow === '24h'
        ? t('ui_ov_kpi_day')
        : `${t('ui_ov_kpi_day').replace(/\s*\([^)]*\)\s*$/, '')} (${winLabelFor(analyticsWindow)})`;
      const kpiQueriesVal = anHasData ? fmtShort(anSum.total) : winValue(w1d);
      const liveQpm = Number(anSum.qpm_now) || (liveState.stats && liveState.stats.qps > 0 ? liveState.stats.qps * 60 : 0);
      const kpiQueriesSub = (anHasData && liveQpm > 0)
        ? t('ui_ov_kpi_qpm', fmtQpm(liveQpm))
        : (w1h ? `${t('ui_usr_win_1h')}: ${winValue(w1h)}` : (
            d.stats && d.stats.last_ago != null
              ? t('ui_ov_slice_ago', fmtAgo(Date.now() / 1000 - d.stats.last_ago))
              : t('ui_ov_slices_pending')
          ));

      const kpiBlkVal = (fs.enabled || blocked24 > 0) ? `${fmtShort(blocked24)}${blockedPct}` : t('ui_flt_off_short');
      const kpiBlkSub = fs.enabled
        ? t('ui_ov_kpi_rules_sub', fmtShort(fs.total_rules || 0), fs.sources_enabled || 0)
        : t('ui_ov_kpi_flt_off_sub');

      const kpiCacheVal = anHasData
        ? `${fmtPct1(anSum.cache_hit_pct)}%`
        : (w1d && w1d.cache != null ? `${w1d.cache}%` : '—');
      const medLat = Number(anSum.p50_latency_ms || anSum.avg_latency_ms || 0);
      const kpiCacheSub = (anHasData && medLat > 0)
        ? t('ui_ov_kpi_lat_sub', Math.round(medLat))
        : (w1d && w1d.fails != null ? `SERVFAIL: ${fmtNum(w1d.fails)}` : t('ui_ov_slices_pending'));

      const sniTotalBytes = sniDown + sniUp;
      const kpiUsersVal = `${fmtNum(us.active ?? 0)} / ${fmtNum(us.total ?? 0)}`;
      const kpiSniSub = (sniSum.enabled || sniTotalBytes > 0)
        ? `SNI: ↓ ${fmtBytes(sniDown)} · ↑ ${fmtBytes(sniUp)}${Number(sniSum.active_conns) > 0 ? ` · ${t('ui_ov_sni_active_conns', fmtNum(sniSum.active_conns))}` : ''}`
        : t('ui_ov_kpi_sni_off');

      return {
        fsEnabled: Boolean(fs.enabled),
        kpiQueriesKey,
        kpiQueriesVal,
        kpiQueriesSub,
        kpiBlkVal,
        kpiBlkSub,
        kpiCacheVal,
        kpiCacheSub,
        kpiUsersVal,
        kpiSniSub,
      };
    };

    const paintKpis = (opts = {}) => {
      const vm = computeKpiViewModel();
      if (kpiNodes && kpiSlot.childElementCount > 0) {
        setTextIfChanged(kpiNodes.qKey, vm.kpiQueriesKey);
        if (setTextIfChanged(kpiNodes.qVal, vm.kpiQueriesVal) && opts.bumpQ) bumpNode(kpiNodes.qVal);
        setTextIfChanged(kpiNodes.qSub, vm.kpiQueriesSub);
        if (setTextIfChanged(kpiNodes.blkVal, vm.kpiBlkVal) && opts.bumpBlk) bumpNode(kpiNodes.blkVal);
        setTextIfChanged(kpiNodes.blkSub, vm.kpiBlkSub);
        setTextIfChanged(kpiNodes.cacheVal, vm.kpiCacheVal);
        setTextIfChanged(kpiNodes.cacheSub, vm.kpiCacheSub);
        setTextIfChanged(kpiNodes.usersVal, vm.kpiUsersVal);
        setTextIfChanged(kpiNodes.sniSub, vm.kpiSniSub);
        return;
      }
      kpiSlot.innerHTML = '';
      const tilesGrid = U.tiles([
        {
          k: vm.kpiQueriesKey,
          v: vm.kpiQueriesVal,
          big: true,
          tone: 'accent',
          icon: 'chart-column',
          s: vm.kpiQueriesSub,
        },
        {
          k: t('ui_ov_kpi_blocked'),
          v: vm.kpiBlkVal,
          big: true,
          tone: vm.fsEnabled ? 'success' : '',
          icon: 'shield-check',
          s: vm.kpiBlkSub,
        },
        {
          k: t('ui_ov_kpi_speed_cache'),
          v: vm.kpiCacheVal,
          big: true,
          icon: 'database',
          s: vm.kpiCacheSub,
        },
        {
          k: t('ui_ov_kpi_users_sni'),
          v: vm.kpiUsersVal,
          big: true,
          icon: 'persons',
          s: vm.kpiSniSub,
        },
      ], { min: '190px', kpi4: true });
      kpiSlot.append(tilesGrid);

      const tileCards = tilesGrid.querySelectorAll('.gx-tile');
      kpiNodes = tileCards.length >= 4 ? {
        qKey: tileCards[0].querySelector('.gx-tile__k'),
        qVal: tileCards[0].querySelector('.gx-tile__v'),
        qSub: tileCards[0].querySelector('.gx-tile__s'),
        blkVal: tileCards[1].querySelector('.gx-tile__v'),
        blkSub: tileCards[1].querySelector('.gx-tile__s'),
        cacheVal: tileCards[2].querySelector('.gx-tile__v'),
        cacheSub: tileCards[2].querySelector('.gx-tile__s'),
        usersVal: tileCards[3].querySelector('.gx-tile__v'),
        sniSub: tileCards[3].querySelector('.gx-tile__s'),
      } : null;
    };

    const updateDistBarInPlace = () => {
      if (!distBarRefs) return;
      const curSum = (analytics && analytics.summary) || {};
      const curTot = Number(curSum.total) || 0;
      const cachedCnt = Number(curSum.cached) || 0;
      const upsCnt = Number(curSum.upstream) || 0;
      const sniCnt = Number(curSum.sni_proxy) || 0;
      const blkCnt = Number(curSum.blocked) || 0;
      const pctOf = (v) => (curTot > 0 ? (v / curTot) * 100 : 0);

      const vals = [cachedCnt, upsCnt, sniCnt, blkCnt];
      const total = vals.reduce((acc, v) => acc + Math.max(0, v), 0);
      let curX = 0;
      for (let i = 0; i < distBarRefs.rects.length; i += 1) {
        const r = distBarRefs.rects[i];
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
      setTextIfChanged(distBarRefs.lblCache, t('ui_ov_leg_cache', fmtPct1(curSum.cache_hit_pct ?? pctOf(cachedCnt))));
      setTextIfChanged(distBarRefs.lblUps, t('ui_ov_leg_upstream', fmtPct1(pctOf(upsCnt))));
      setTextIfChanged(distBarRefs.lblSni, t('ui_ov_leg_sni', fmtPct1(curSum.sni_pct ?? pctOf(sniCnt))));
      setTextIfChanged(distBarRefs.lblBlk, t('ui_ov_leg_blocked', fmtPct1(curSum.blocked_pct ?? pctOf(blkCnt))));
    };

    const updateSniStripInPlace = () => {
      if (!sniStripRefs) return;
      const sni = (analytics && analytics.sni) || d.sni_summary || {};
      const wObj = (sni.windows && sni.windows[analyticsWindow]) || null;
      const downB = wObj ? (Number(wObj.bytes_down) || 0) : (Number(sni.window_bytes_down ?? sni.bytes_down) || 0);
      const upB = wObj ? (Number(wObj.bytes_up) || 0) : (Number(sni.window_bytes_up ?? sni.bytes_up) || 0);
      const actC = Number(sni.active_conns) || 0;
      const nextBw = `↓ ${fmtBytes(downB)} / ↑ ${fmtBytes(upB)}`;
      if (setTextIfChanged(sniStripRefs.sniBwEl, nextBw)) {
        bumpNode(sniStripRefs.sniBwEl);
      }
      const tNode = sniStripRefs.sniConnsChip.querySelector('.gx-chip__t') || sniStripRefs.sniConnsChip;
      setTextIfChanged(tNode, t('ui_ov_sni_active_conns', fmtNum(actC)));
      sniStripRefs.sniConnsChip.hidden = !(actC > 0);
      if (sniStripRefs.paintPresetChips && Array.isArray(sni.by_preset)) {
        sniStripRefs.paintPresetChips(sni.by_preset);
      }
    };

    const refreshAnalyticsInPlace = () => {
      paintKpis();
      if (chartSlotRef) chartSlotRef(false);
      updateDistBarInPlace();
      if (renderDestListFn) renderDestListFn(false);
      if (renderClientsListFn) renderClientsListFn(false);
      updateSniStripInPlace();
    };

    const scheduleLiveFlush = () => {
      if (document.hidden) {
        hiddenDirty = true;
        return;
      }
      if (livePaintRaf) return;
      livePaintRaf = requestAnimationFrame(() => {
        livePaintRaf = null;
        if (document.hidden || !activeHost || !activeHost.isConnected) {
          hiddenDirty = true;
          return;
        }
        const f = rafFlags;
        rafFlags = { chart: false, dist: false, dest: false, clients: false, bumpQ: false, bumpBlk: false };
        paintKpis({ bumpQ: f.bumpQ, bumpBlk: f.bumpBlk });
        if (f.chart && chartSlotRef) chartSlotRef(false);
        if (f.dist) updateDistBarInPlace();
        if (f.dest && renderDestListFn) renderDestListFn(false);
        if (f.clients && renderClientsListFn) renderClientsListFn(false);
      });
    };

    const scheduleSilentResync = (immediate = false) => {
      if (livePaused || document.hidden || !activeHost || !activeHost.isConnected) return;
      if (resyncTimer) return;
      const elapsed = Date.now() - lastResyncAt;
      const waitMs = immediate ? 0 : Math.max(0, 6000 - elapsed);
      resyncTimer = setTimeout(async () => {
        resyncTimer = null;
        if (livePaused || document.hidden || !pendingResync || !activeHost || !activeHost.isConnected) return;
        pendingResync = false;
        lastResyncAt = Date.now();
        const myWin = analyticsWindow;
        const mySeq = analyticsReqSeq;
        try {
          const res = await ctx.api.getQuiet(`/overview/analytics?window=${encodeURIComponent(myWin)}`);
          if (!activeHost || !activeHost.isConnected || myWin !== analyticsWindow || mySeq !== analyticsReqSeq) return;
          if (res && res.data) {
            cachedAnalytics[myWin] = res.data;
            analytics = res.data;
            if (document.hidden) {
              hiddenDirty = true;
            } else {
              refreshAnalyticsInPlace();
            }
          }
        } catch (err) {
          // Ignore transient resync errors; next pulse retries cleanly
        }
      }, waitMs);
    };

    liveChip.addEventListener('click', () => {
      livePaused = !livePaused;
      liveState = live.getState();
      syncLiveChip(Boolean(liveState.connected));
      if (!livePaused && pendingResync) {
        scheduleSilentResync(true);
      }
    });

    // 3. Unified Executive Analytics Cockpit (Traffic, Destinations & SNI Proxy)
    const anBody = el('div', { class: 'gx-ov-an' });
    const winSegSlot = el('div');
    const serFallback = (d.stats && d.stats.series) || {};

    const paintAnalytics = (isLoading = false) => {
      paintKpis();
      sniStripRefs = null;
      distBarRefs = null;
      lastChartSig = '';
      lastDestSig = '';
      lastClientsSig = '';
      anBody.classList.toggle('is-loading', Boolean(isLoading));
      winSegSlot.innerHTML = '';
      winSegSlot.append(U.seg([
        { label: t('ui_win_1h_s'), on: analyticsWindow === '1h', pick: () => switchWindow('1h') },
        { label: t('ui_win_24h_s'), on: analyticsWindow === '24h', pick: () => switchWindow('24h') },
        { label: t('ui_win_7d_s'), on: analyticsWindow === '7d', pick: () => switchWindow('7d') },
        { label: t('ui_win_30d_s'), on: analyticsWindow === '30d', pick: () => switchWindow('30d') },
      ], { wrap: true }));

      anBody.innerHTML = '';
      const an = analytics || {};
      const clients = Array.isArray(an.clients) ? an.clients : [];
      const sni = an.sni || d.sni_summary || {};

      // 3a. Multi-Layer SVG Activity Chart (signature-guarded for zero redundant rebuilds)
      const chartSlot = el('div');
      const paintChartOnly = (force = false) => {
        const curSum = (analytics && analytics.summary) || {};
        const curSer = (analytics && analytics.series) || null;
        const curTot = Number(curSum.total) || 0;
        const sig = `${analyticsWindow}|${curTot}|${curSer && Array.isArray(curSer.total) ? curSer.total.join(',') : 'legacy'}|${curSer && Array.isArray(curSer.blocked) ? curSer.blocked.join(',') : ''}`;
        if (!force && sig === lastChartSig && chartSlot.childElementCount > 0) return;
        lastChartSig = sig;
        chartSlot.innerHTML = '';
        if (curSer && Array.isArray(curSer.total) && curSer.total.length) {
          chartSlot.append(U.analyticsChart(curSer, {
            title: winLabelFor(analyticsWindow),
            meta: curTot > 0 ? t('ui_ov_tt_total', fmtNum(curTot)) : '',
            window: analyticsWindow,
          }));
        } else {
          const legacySer = serFallback[analyticsWindow === '1h' ? '1h' : '24h'] || serFallback['24h'] || serFallback['1h'];
          if (legacySer) {
            chartSlot.append(U.trafficChart(legacySer, {
              title: winLabelFor(analyticsWindow),
              height: 108,
            }));
          } else {
            chartSlot.append(el('div', { class: 'gx-small', text: t('ui_ov_an_empty') }));
          }
        }
      };
      paintChartOnly(true);
      chartSlotRef = paintChartOnly;
      anBody.append(chartSlot);

      // 3b. Proportional Outcome Distribution Bar + Clickable Legend (persistent nodes updated in place)
      const SVG_NS = 'http://www.w3.org/2000/svg';
      const distSvg = document.createElementNS(SVG_NS, 'svg');
      distSvg.setAttribute('class', 'gx-distbar__svg');
      distSvg.setAttribute('viewBox', '0 0 1000 10');
      distSvg.setAttribute('preserveAspectRatio', 'none');
      distSvg.setAttribute('aria-hidden', 'true');
      const bgRect = document.createElementNS(SVG_NS, 'rect');
      bgRect.setAttribute('x', '0');
      bgRect.setAttribute('y', '0');
      bgRect.setAttribute('width', '1000');
      bgRect.setAttribute('height', '10');
      bgRect.setAttribute('class', 'gx-distseg--empty');
      distSvg.append(bgRect);
      const segRects = ['gx-distseg--cache', 'gx-distseg--ups', 'gx-distseg--sni', 'gx-distseg--blk'].map((cls) => {
        const r = document.createElementNS(SVG_NS, 'rect');
        r.setAttribute('x', '0');
        r.setAttribute('y', '0');
        r.setAttribute('width', '0');
        r.setAttribute('height', '10');
        r.setAttribute('class', cls);
        distSvg.append(r);
        return r;
      });
      const lblCache = el('span');
      const lblUps = el('span');
      const lblSni = el('span');
      const lblBlk = el('span');
      distBarRefs = { rects: segRects, lblCache, lblUps, lblSni, lblBlk };
      updateDistBarInPlace();
      anBody.append(el('div', { class: 'gx-distbar' },
        distSvg,
        el('div', { class: 'gx-distbar__leg' },
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { outcome: 'cache' }) },
            el('span', { class: 'gx-legdot gx-legdot--cache' }), lblCache),
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { outcome: 'upstream' }) },
            el('span', { class: 'gx-legdot gx-legdot--ups' }), lblUps),
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { outcome: 'sni_proxy' }) },
            el('span', { class: 'gx-legdot gx-legdot--sni' }), lblSni),
          el('button', { type: 'button', class: 'gx-legpill', onclick: () => ctx.go('logs', { outcome: 'blocked' }) },
            el('span', { class: 'gx-legdot gx-legdot--blk' }), lblBlk))));

      // 3c. 2-Column Explorer: Top Destinations (Left) + Devices & SNI Proxy Traffic (Right)
      const destPanel = el('div', { class: 'gx-ov-panel' });
      const destListSlot = el('div', { class: 'gx-rank' });
      const destFog = U.fogBox('ov-dest', destListSlot, {
        limit: 4,
        collapsedHeight: '164px',
        surface: 'tile',
      });
      const destPillBtns = {};

      const renderDestList = (force = false) => {
        Object.entries(destPillBtns).forEach(([id, b]) => {
          b.setAttribute('aria-pressed', String(id === destTab));
        });

        const curDest = (analytics && analytics.destinations) || {};
        const curSni = (analytics && analytics.sni) || d.sni_summary || {};
        let rows = [];
        let emptyKey = 'ui_ov_dest_empty_top';
        let toneCls = 'gx-rank__fill';
        if (destTab === 'sni') {
          rows = Array.isArray(curDest.top_sni) ? curDest.top_sni : [];
          emptyKey = 'ui_ov_dest_empty_sni';
          toneCls = 'gx-rank__fill gx-rank__fill--sni';
        } else if (destTab === 'categories') {
          rows = Array.isArray(curDest.categories) ? curDest.categories : [];
          emptyKey = 'ui_ov_dest_empty_cat';
        } else if (destTab === 'blocked') {
          rows = Array.isArray(curDest.top_blocked) ? curDest.top_blocked : [];
          emptyKey = 'ui_ov_dest_empty_blk';
          toneCls = 'gx-rank__fill gx-rank__fill--blk';
        } else {
          rows = Array.isArray(curDest.top_allowed) ? curDest.top_allowed : [];
          emptyKey = 'ui_ov_dest_empty_top';
        }

        const visible = rows.slice(0, 12);
        const sig = `${destTab}|${visible.map((r) => `${r.domain || r.id}:${r.count}:${r.pct}:${r.bytes_down || 0}`).join(',')}`;
        if (!force && sig === lastDestSig && destListSlot.childElementCount > 0) return;
        lastDestSig = sig;
        destListSlot.textContent = '';

        if (!visible.length) {
          destListSlot.append(el('div', { class: 'gx-ov-empty', text: t(emptyKey) }));
          destFog.sync(0);
          return;
        }
        const maxCnt = Math.max(...visible.map((r) => Number(r.count) || 0), 1);

        visible.forEach((row) => {
          const isCat = destTab === 'categories';
          const cnt = Number(row.count) || 0;
          const pct = Number(row.pct) || 0;
          const fillPct = Math.max(3, (cnt / maxCnt) * 100);
          const label = isCat
            ? (CAT_LABEL_KEY[row.id] ? t(CAT_LABEL_KEY[row.id]) : String(row.id || 'other'))
            : String(row.domain || '—');
          const rowBytes = (Number(row.bytes_down) || 0) + (Number(row.bytes_up) || 0);
          const showSniTag = !isCat && (destTab === 'sni' || Boolean(row.is_sni));
          const rowTone = isCat && row.id === 'ads'
            ? 'gx-rank__fill gx-rank__fill--blk'
            : (isCat && row.id === 'ai' ? 'gx-rank__fill gx-rank__fill--sni' : toneCls);

          const onDrill = () => {
            if (isCat) {
              if (row.id === 'ads') ctx.go('logs', { outcome: 'blocked' });
              else if (row.id === 'ai' && curSni.enabled) ctx.go('logs', { outcome: 'sni_proxy' });
              else ctx.go('logs');
            } else if (destTab === 'blocked') {
              ctx.go('logs', { q: row.domain, outcome: 'blocked' });
            } else if (destTab === 'sni') {
              ctx.go('logs', { q: row.domain, outcome: 'sni_proxy' });
            } else {
              ctx.go('logs', { q: row.domain });
            }
          };

          const btn = el('button', {
            type: 'button',
            class: 'gx-rank__row',
            title: label,
            onclick: onDrill,
          },
          el('div', { class: 'gx-rank__top' },
            el('span', { class: 'gx-rank__name' },
              el('span', { class: `gx-rank__dom${isCat ? '' : ' gx-mono'}`, text: label }),
              showSniTag ? U.chip('SNI', 'accent', { tiny: true, nodot: true }) : null,
              rowBytes > 0 ? el('span', { class: 'gx-rank__bytes', text: `↓ ${fmtBytes(row.bytes_down || 0)}` }) : null),
            el('span', { class: 'gx-rank__val' },
              el('b', { text: fmtShort(cnt) }),
              el('span', { text: `${fmtPct1(pct)}%` }))),
          buildRankFillSvg(fillPct, rowTone));

          destListSlot.append(btn);
        });
        destFog.sync(visible.length);
      };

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
          'aria-pressed': String(destTab === tab.id),
          text: tab.label,
          onclick: () => {
            if (destTab === tab.id) return;
            destTab = tab.id;
            renderDestList(true);
          },
        });
        destPillBtns[tab.id] = b;
        destPills.append(b);
      });
      renderDestList(true);
      renderDestListFn = renderDestList;

      destPanel.append(
        el('div', { class: 'gx-ov-panel__head' },
          el('span', { class: 'gx-ov-panel__t', text: t('ui_ov_dest_title') }),
          destPills),
        destFog);

      // Right Column: Devices + SNI Proxy Services Strip
      const rightPanel = el('div', { class: 'gx-ov-panel' });
      const clientsSlot = el('div', { class: 'gx-ov-clients' });
      const clientsFog = U.fogBox('ov-sni-users', clientsSlot, {
        limit: 4,
        collapsedHeight: '152px',
        surface: 'tile',
      });
      const renderClientsList = (force = false) => {
        const curClients = (analytics && Array.isArray(analytics.clients)) ? analytics.clients : clients;
        const visClients = curClients.slice(0, 12);
        const sig = visClients.map((c) => `${c.user_id}:${c.count}:${c.blocked || 0}:${c.bytes_down || 0}:${c.pct || 0}`).join(',');
        if (!force && sig === lastClientsSig && clientsSlot.childElementCount > 0) return;
        lastClientsSig = sig;
        clientsSlot.textContent = '';
        if (!visClients.length) {
          clientsSlot.append(el('div', { class: 'gx-ov-empty', text: t('ui_ov_clients_empty') }));
          clientsFog.sync(0);
          return;
        }
        visClients.forEach((c) => {
          const uname = String(c.user_name || c.user_id || 'Admin');
          const cBlk = Number(c.blocked) || 0;
          const cDown = Number(c.bytes_down) || 0;
          const dotIdx = userDotIdx(c.user_id || uname);
          clientsSlot.append(el('button', {
            type: 'button',
            class: 'gx-ov-client',
            title: uname,
            onclick: () => ctx.go('logs', { user: c.user_id }),
          },
          el('span', { class: 'gx-ov-client__who' },
            el('span', { class: `gx-udot gx-udot--${dotIdx}`, 'aria-hidden': 'true' }),
            el('span', { class: 'gx-ov-client__name', text: uname }),
            cBlk > 0 ? U.chip(t('ui_ov_client_blk', fmtShort(cBlk)), 'danger', { tiny: true, nodot: true }) : null,
            cDown > 0 ? el('span', { class: 'gx-rank__bytes', text: `↓ ${fmtBytes(cDown)}` }) : null),
          el('span', { class: 'gx-rank__val' },
            el('b', { text: fmtShort(c.count || 0) }),
            el('span', { text: `${fmtPct1(c.pct || 0)}%` }))));
        });
        clientsFog.sync(visClients.length);
      };
      renderClientsList(true);
      renderClientsListFn = renderClientsList;

      // SNI Proxy Services Strip
      const sniWinObj = (sni.windows && sni.windows[analyticsWindow]) || null;
      const sniDispDown = sniWinObj ? (Number(sniWinObj.bytes_down) || 0) : (Number(sni.window_bytes_down ?? sni.bytes_down) || 0);
      const sniDispUp = sniWinObj ? (Number(sniWinObj.bytes_up) || 0) : (Number(sni.window_bytes_up ?? sni.bytes_up) || 0);
      const sniBytes = sniDispDown + sniDispUp + (Number(sni.bytes_down) || 0) + (Number(sni.bytes_up) || 0);
      const sniOn = Boolean(sni.enabled || sni.running);
      let sniStrip = null;
      if (sniOn || sniBytes > 0) {
        const presetChips = el('div', { class: 'gx-ov-sni__chips' });
        let lastPresetSig = '';
        const paintPresetChips = (byPresetArr) => {
          const rows = (Array.isArray(byPresetArr) ? byPresetArr : [])
            .filter((pr) => pr && (pr.enabled || (Number(pr.bytes_down) || 0) + (Number(pr.bytes_up) || 0) > 0 || Number(pr.conns) > 0));
          const sig = rows.map((pr) => `${pr.id}:${Number(pr.bytes_down) || 0}`).join('|');
          if (sig === lastPresetSig && (presetChips.childElementCount > 0 || rows.length === 0)) return;
          lastPresetSig = sig;
          presetChips.innerHTML = '';
          rows.forEach((pr) => {
            const pLbl = SNI_PRESET_SHORT_KEY[pr.id] ? t(SNI_PRESET_SHORT_KEY[pr.id]) : String(pr.id || '');
            const pDown = Number(pr.bytes_down) || 0;
            const txt = pDown > 0 ? `${pLbl} ↓ ${fmtBytes(pDown)}` : pLbl;
            presetChips.append(U.chip(txt, pDown > 0 ? 'accent' : 'default', { tiny: true, nodot: true }));
          });
          presetChips.hidden = !presetChips.childElementCount;
        };
        paintPresetChips(sni.by_preset);
        const sniConnsChip = U.chip(
          t('ui_ov_sni_active_conns', fmtNum(sni.active_conns || 0)),
          'success',
          { tiny: true, nodot: true },
        );
        sniConnsChip.hidden = !(Number(sni.active_conns) > 0);
        const sniBwEl = el('span', { class: 'gx-ov-sni__bw', text: `↓ ${fmtBytes(sniDispDown)} / ↑ ${fmtBytes(sniDispUp)}` });
        sniStripRefs = { sniConnsChip, sniBwEl, paintPresetChips };
        sniStrip = el('div', { class: 'gx-ov-sni' },
          el('div', { class: 'gx-ov-sni__top' },
            el('span', { class: 'gx-ov-sni__id' },
              sni.running ? el('span', { class: 'gx-snidot gx-snidot--pulse', 'aria-hidden': 'true' }) : icon('globe', 14),
              el('b', { text: 'SNI Proxy' }),
              sniConnsChip),
            sniBwEl),
          presetChips,
          el('div', { class: 'gx-ov-sni__act' },
            U.btn(t('ui_ov_sni_cfg_btn'), 'link', () => ctx.go('sni'), { icon: 'chevron-right' })));
      } else {
        sniStrip = el('div', { class: 'gx-ov-sni gx-ov-sni--off' },
          el('span', { class: 'gx-ov-sni__offtxt' },
            icon('globe', 14),
            el('span', { text: t('ui_ov_sni_off_callout') })),
          U.btn(t('ui_ov_sni_enable_cta'), 'link', () => ctx.go('sni'), { icon: 'chevron-right' }));
      }

      rightPanel.append(
        el('div', { class: 'gx-ov-panel__head' },
          el('span', { class: 'gx-ov-panel__t', text: t('ui_ov_clients_title') })),
        clientsFog,
        sniStrip);

      anBody.append(el('div', { class: 'gx-ov-split' }, destPanel, rightPanel));
    };

    const switchWindow = async (nextWin) => {
      if (analyticsWindow === nextWin) return;
      analyticsWindow = nextWin;
      const mySeq = ++analyticsReqSeq;
      if (cachedAnalytics[nextWin]) {
        analytics = cachedAnalytics[nextWin];
        paintAnalytics(false);
      } else {
        paintAnalytics(true);
      }
      try {
        const res = await ctx.api.getQuiet(`/overview/analytics?window=${encodeURIComponent(nextWin)}`);
        if (mySeq !== analyticsReqSeq) return;
        if (res && res.data) {
          cachedAnalytics[nextWin] = res.data;
          analytics = res.data;
        }
      } catch (err) {
        // Keep fallback silently on transient fetch errors
      }
      if (mySeq === analyticsReqSeq) {
        paintAnalytics(false);
      }
    };

    paintAnalytics(false);

    host.append(U.sec(
      t('ui_ov_an_title'),
      t('ui_ov_an_sub'),
      [anBody],
      {
        icon: 'chart-column',
        chips: [liveChip],
        acts: [winSegSlot],
      },
    ));

    // Wire shared live SSE bus for full in-place chart, destination, client, KPI & SNI updates
    const applyLiveTelemetry = (ev) => {
      if (!ev) return;
      if (ev.type === 'status' || ev.type === 'hello') {
        liveState = live.getState();
        if (!document.hidden) syncLiveChip(Boolean(ev.connected !== false && liveState.connected));
      }
      if (ev.type === 'queries' && Array.isArray(ev.items) && ev.items.length) {
        liveState = live.getState();
        if (!document.hidden) syncLiveChip(true);
        const nextSeq = Number(ev.stats && ev.stats.seq) || 0;
        if (nextSeq > lastSyncedSeq) lastSyncedSeq = nextSeq;
        pendingResync = true;
        if (livePaused) return;

        if (!analytics) {
          analytics = {
            window: analyticsWindow,
            summary: { total: 0, blocked: 0, cached: 0, upstream: 0, sni_proxy: 0 },
            destinations: { top_allowed: [], top_sni: [], top_blocked: [], categories: [] },
            clients: [],
          };
        }
        if (!analytics.summary) analytics.summary = { total: 0, blocked: 0, cached: 0, upstream: 0, sni_proxy: 0 };
        if (!analytics.destinations) analytics.destinations = { top_allowed: [], top_sni: [], top_blocked: [], categories: [] };
        if (!Array.isArray(analytics.clients)) analytics.clients = [];

        const sum = analytics.summary;
        const ser = analytics.series;
        const lastIdx = (ser && Array.isArray(ser.total) && ser.total.length) ? (ser.total.length - 1) : -1;
        let addBlk = 0;
        let servedCount = 0;

        const bumpDestRow = (arr, dom, isSniFlag) => {
          if (!Array.isArray(arr) || !dom) return;
          const clean = String(dom).replace(/\.$/, '').toLowerCase();
          if (!clean) return;
          let row = arr.find((r) => r && String(r.domain || '').toLowerCase() === clean);
          if (!row) {
            row = { domain: clean, count: 0, pct: 0, is_sni: Boolean(isSniFlag) };
            arr.push(row);
          }
          row.count = (Number(row.count) || 0) + 1;
          if (isSniFlag) row.is_sni = true;
        };

        for (let i = 0; i < ev.items.length; i += 1) {
          const it = ev.items[i] || {};
          const oc = String(it.outcome || '');
          const ocCode = Number(it.outcome_code);
          if (oc === 'paused' || ocCode === 5) continue;
          servedCount += 1;
          sum.total = (Number(sum.total) || 0) + 1;
          const isBlk = oc === 'blocked_list' || oc === 'blocked_custom';
          const isCache = oc === 'cache';
          const isSni = oc === 'sni_proxy' || oc === '7';
          if (isBlk) {
            sum.blocked = (Number(sum.blocked) || 0) + 1;
            addBlk += 1;
          } else if (isCache) {
            sum.cached = (Number(sum.cached) || 0) + 1;
          } else if (isSni) {
            sum.sni_proxy = (Number(sum.sni_proxy) || 0) + 1;
          } else {
            sum.upstream = (Number(sum.upstream) || 0) + 1;
          }
          if (lastIdx >= 0) {
            ser.total[lastIdx] = (Number(ser.total[lastIdx]) || 0) + 1;
            if (Array.isArray(ser.cached) && isCache) ser.cached[lastIdx] = (Number(ser.cached[lastIdx]) || 0) + 1;
            if (Array.isArray(ser.sni) && isSni) ser.sni[lastIdx] = (Number(ser.sni[lastIdx]) || 0) + 1;
            if (Array.isArray(ser.blocked) && isBlk) ser.blocked[lastIdx] = (Number(ser.blocked[lastIdx]) || 0) + 1;
            if (ser.total[lastIdx] > (Number(ser.peak) || 0)) ser.peak = ser.total[lastIdx];
          }
          if (it.domain) {
            if (isBlk) bumpDestRow(analytics.destinations.top_blocked, it.domain, false);
            else {
              bumpDestRow(analytics.destinations.top_allowed, it.domain, isSni);
              if (isSni) bumpDestRow(analytics.destinations.top_sni, it.domain, true);
            }
          }
          const uid = String(it.user_id || '_admin');
          let clRow = analytics.clients.find((c) => c && c.user_id === uid);
          if (!clRow) {
            clRow = {
              user_id: uid,
              user_name: String(it.user_name || (uid === '_admin' ? 'Admin' : (uid === '_dot' ? 'DoT' : uid))),
              count: 0,
              blocked: 0,
              pct: 0,
              bytes_down: 0,
            };
            analytics.clients.push(clRow);
          }
          clRow.count = (Number(clRow.count) || 0) + 1;
          if (isBlk) clRow.blocked = (Number(clRow.blocked) || 0) + 1;
        }

        if (servedCount > 0) {
          const totNow = Math.max(1, Number(sum.total) || 1);
          sum.cache_hit_pct = Math.round(((Number(sum.cached) || 0) / totNow) * 1000) / 10;
          sum.blocked_pct = Math.round(((Number(sum.blocked) || 0) / totNow) * 1000) / 10;
          sum.sni_pct = Math.round(((Number(sum.sni_proxy) || 0) / totNow) * 1000) / 10;
          ['top_allowed', 'top_sni', 'top_blocked'].forEach((k) => {
            const arr = analytics.destinations[k];
            if (!Array.isArray(arr)) return;
            arr.sort((a, b) => (Number(b.count) || 0) - (Number(a.count) || 0));
            arr.forEach((r) => { r.pct = Math.round(((Number(r.count) || 0) / totNow) * 1000) / 10; });
          });
          analytics.clients.sort((a, b) => (Number(b.count) || 0) - (Number(a.count) || 0));
          analytics.clients.forEach((c) => { c.pct = Math.round(((Number(c.count) || 0) / totNow) * 1000) / 10; });
          if (ev.stats && Number(ev.stats.qps) > 0) {
            sum.qpm_now = Number(ev.stats.qps) * 60;
          }
          if (document.hidden) {
            hiddenDirty = true;
            return;
          }
          rafFlags.chart = true;
          rafFlags.dist = true;
          rafFlags.dest = true;
          rafFlags.clients = true;
          rafFlags.bumpQ = true;
          if (addBlk > 0) rafFlags.bumpBlk = true;
          scheduleLiveFlush();
          scheduleSilentResync(false);
        }
      }
      if (ev.type === 'pulse') {
        liveState = live.getState();
        if (!document.hidden) syncLiveChip(true);
        const pSeq = Number(ev.stats && ev.stats.seq) || 0;
        const sl = ev.sni_live;
        const totalSniNow = sl ? ((Number(sl.bytes_down) || 0) + (Number(sl.bytes_up) || 0)) : lastSyncedSniBytes;
        const deltaChanged = (pSeq > 0 && pSeq !== lastSyncedSeq) || (totalSniNow !== lastSyncedSniBytes);
        if (deltaChanged) {
          if (pSeq > 0) lastSyncedSeq = pSeq;
          lastSyncedSniBytes = totalSniNow;
          pendingResync = true;
        }
        if (livePaused) return;

        if (sl && typeof sl === 'object') {
          if (analytics && analytics.sni) {
            analytics.sni.enabled = Boolean(sl.enabled);
            analytics.sni.running = Boolean(sl.running);
            analytics.sni.active_conns = Number(sl.active_conns) || 0;
            analytics.sni.bytes_down = Number(sl.bytes_down) || 0;
            analytics.sni.bytes_up = Number(sl.bytes_up) || 0;
            if (sl.windows) analytics.sni.windows = sl.windows;
            if (sl.presets && typeof sl.presets === 'object') {
              analytics.sni.by_preset = Object.entries(sl.presets).map(([pid, pObj]) => {
                const pw = (pObj && pObj.windows && pObj.windows[analyticsWindow]) || pObj || {};
                return {
                  id: pid,
                  enabled: true,
                  bytes_down: Number(pw.bytes_down) || 0,
                  bytes_up: Number(pw.bytes_up) || 0,
                  conns: Number(pw.conns) || 0,
                };
              });
            }
          }
        }
        let clientsDirty = false;
        if (ev.users_live && typeof ev.users_live === 'object' && analytics && Array.isArray(analytics.clients)) {
          analytics.clients.forEach((c) => {
            const p = ev.users_live[c.user_id];
            const pw = p && p.windows && p.windows[analyticsWindow];
            if (!pw) return;
            const nextDown = Number(pw.sni_bytes_down) || 0;
            if (Number(c.bytes_down) !== nextDown) {
              c.bytes_down = nextDown;
              clientsDirty = true;
            }
          });
        }
        if (document.hidden) {
          hiddenDirty = true;
          return;
        }
        if (ev.stats && Number(ev.stats.qps) > 0 && kpiNodes && kpiNodes.qSub) {
          setTextIfChanged(kpiNodes.qSub, t('ui_ov_kpi_qpm', fmtQpm(Number(ev.stats.qps) * 60)));
        }
        if (sl && typeof sl === 'object') {
          const wObj = (sl.windows && sl.windows[analyticsWindow]) || null;
          const downB = wObj ? (Number(wObj.bytes_down) || 0) : (Number(sl.bytes_down) || 0);
          const upB = wObj ? (Number(wObj.bytes_up) || 0) : (Number(sl.bytes_up) || 0);
          const actC = Number(sl.active_conns) || 0;
          if (kpiNodes && kpiNodes.sniSub) {
            setTextIfChanged(
              kpiNodes.sniSub,
              (sl.enabled || (downB + upB) > 0)
                ? `SNI: ↓ ${fmtBytes(downB)} · ↑ ${fmtBytes(upB)}${actC > 0 ? ` · ${t('ui_ov_sni_active_conns', fmtNum(actC))}` : ''}`
                : t('ui_ov_kpi_sni_off'),
            );
          }
          updateSniStripInPlace();
        }
        if (clientsDirty && renderClientsListFn) renderClientsListFn(false);
        if (deltaChanged) scheduleSilentResync(false);
      }
    };

    overviewVisHandler = () => {
      if (document.hidden || activeHost !== host) return;
      liveState = live.getState();
      syncLiveChip(Boolean(liveState.connected));
      if (hiddenDirty) {
        hiddenDirty = false;
        refreshAnalyticsInPlace();
      }
      if (pendingResync && !livePaused) {
        scheduleSilentResync(true);
      }
    };
    document.addEventListener('visibilitychange', overviewVisHandler);

    liveCtx = {
      getOverview: () => d,
      setOverview: (nextOv) => { d = nextOv; },
      setAnalytics: (nextAn) => {
        analytics = nextAn;
        if (document.hidden) {
          hiddenDirty = true;
          return;
        }
        refreshAnalyticsInPlace();
      },
      repaint: () => {
        if (document.hidden) {
          hiddenDirty = true;
          return;
        }
        refreshAnalyticsInPlace();
      },
    };
    live.acquire('overview');
    unsubLive = live.subscribe(applyLiveTelemetry);
    const cachedPulse = live.getLastPulse();
    if (cachedPulse) applyLiveTelemetry({ type: 'pulse', ...cachedPulse });

    // 4. Resolver Health, Active Bind IP & Root Admin Endpoints Card
    const svcTone = d.service === 'running' ? 'success' : (d.service === 'stopped' ? 'warning' : 'default');
    const svcLabel = d.service === 'running'
      ? t('ui_lib_svc_running')
      : (d.service === 'stopped' ? t('ui_lib_svc_stopped') : t('ui_lib_svc_not_installed'));

    const dotActive = Boolean(d.dot_enabled && d.cert_mode !== 'ip' && d.domain);
    const resolverChips = [
      U.chip(svcLabel, svcTone),
      U.chip(`v${d.version || '1.3.15'} · ${d.engine || 'dnsdist'}`, 'accent', { nodot: true, mono: true }),
      U.chip(`Bind: ${formatBindLabel(d.bind_ip, d.bind_ip6)}`, 'default', { nodot: true, mono: true }),
      d.doh_port ? U.chip(`DoH :${d.doh_port}`, 'success', { nodot: true, mono: true }) : null,
      dotActive
        ? U.chip(`DoT :${d.dot_port || '853'}`, 'success', { nodot: true, mono: true })
        : U.chip(t('ui_ov_dot_off'), 'default', { nodot: true }),
    ];

    const addrRows = [
      {
        k: 'DNS-over-HTTPS (DoH)',
        v: d.doh_url || t('ui_ov_not_configured'),
        mono: Boolean(d.doh_url),
        btns: d.doh_url ? [U.copyBtn(d.doh_url)] : [],
      },
      // Strict project invariant: show DoT address ONLY when dot_enabled is true
      d.dot_enabled && d.dot_addr
        ? {
            k: 'DNS-over-TLS (DoT)',
            v: d.dot_addr,
            mono: true,
            btns: [U.copyBtn(d.dot_addr)],
          }
        : {
            k: 'DNS-over-TLS (DoT)',
            chip: U.chip(t('ui_ov_dot_off'), 'default'),
            s: t('ui_ov_dot_off_hint'),
          },
    ];

    host.append(U.sec(
      t('ui_ov_resolver_admin_title'),
      '',
      [
        el('div', { class: 'gx-btns__row' }, resolverChips),
        U.kv(addrRows),
      ],
      {
        icon: 'server',
        acts: [
          U.btn(t('ui_usr_btn_connect_qr'), 'primary', async () => {
            try {
              const mod = await import('./users.js');
              mod.openConnectDrawer(ctx, '_admin', { isAdmin: true });
            } catch (err) {
              toast(err.message, '', 'danger');
            }
          }, { icon: 'qr-code' }),
          U.btn(t('ui_nav_network'), 'tertiary', () => ctx.go('network'), { icon: 'globe' }),
        ],
      },
    ));

    // 5. Detected VPS Neighbours Strip (hidden on overview when 0 external neighbours)
    const extNeighbours = (Array.isArray(d.neighbours) ? d.neighbours : [])
      .filter((c) => c && !c.loopback_only && c.id !== 'godns' && c.kind !== 'self');
    if (extNeighbours.length > 0) {
      host.append(U.sec(
        t('ui_ov_nbr_title'),
        '',
        [U.neighboursStrip(extNeighbours)],
        {
          icon: 'plug-connection',
          acts: [
            U.btn(t('ui_ov_btn_ipmap'), 'tertiary', () => ctx.go('network'), { icon: 'globe' }),
          ],
        },
      ));
    }

    // 6. Upstream Warm-RTT Table & Domain/TLS Certificate Card
    const upsList = Array.isArray(d.upstreams) ? d.upstreams : [];
    const policyLabel = d.policy === 'fastest'
      ? t('ui_ups_policy_fastest')
      : (d.policy === 'roundrobin'
          ? t('ui_ups_policy_rr')
          : (d.policy_label || d.policy || '—'));
    const upsSec = U.sec(
      t('ui_ov_sec_upstreams'),
      t('ui_ov_policy', policyLabel),
      [
        upsList.length
          ? U.table(
              [
                t('ui_ups_col_resolver'),
                t('ui_ups_col_filter'),
                { label: t('ui_ups_col_latency'), al: 'right' },
              ],
              upsList.map((u) => ({
                cells: [
                  { text: fmtUpstreamName(u), b: true },
                  {
                    chip: u.filter === 'none'
                      ? U.chip(t('ui_ups_filter_none'), 'success', { tiny: true })
                      : U.chip(fmtUpstreamFilterLabel(u), 'default', { tiny: true }),
                  },
                  latencyCell(measureMap[u.id]),
                ],
              })),
              { cols: 'minmax(120px, 1.8fr) minmax(90px, 115px) minmax(88px, 110px)', keepGrid: false },
            )
          : U.empty('arrow-right-arrow-left', t('ui_ov_no_upstreams'), ''),
      ],
      {
        icon: 'arrow-right-arrow-left',
        acts: [
          U.btn(t('ui_nav_upstreams'), 'tertiary', () => ctx.go('upstreams'), { icon: 'sliders' }),
        ],
      },
    );

    const cb = certBadge(d.cert_days);
    let regChip = null;
    if (d.domain_paid_status === 'ok' && d.domain_paid_until) {
      const left = daysUntil(d.domain_paid_until);
      const tone = left !== null && left <= 0 ? 'danger' : (left !== null && left <= 30 ? 'warning' : 'success');
      const txt = left !== null && left <= 0
        ? t('ui_ov_reg_expired', humanDate(d.domain_paid_until))
        : t('ui_ov_reg_paid', humanDate(d.domain_paid_until));
      regChip = U.chip(txt, tone, { tiny: true });
    } else if (d.domain_paid_status === 'pending') {
      regChip = U.chip(t('ui_ov_reg_pending'), 'default', { tiny: true, nodot: true });
    } else if (d.domain) {
      regChip = U.chip(t('ui_ov_reg_unknown'), 'default', { tiny: true, nodot: true });
    }

    const ipcCard = d.ip_cert || {};
    const ipCertMode = !d.domain && d.cert_mode === 'ip';
    const ipHrs = ipcCard.hours_left != null ? Math.max(0, Math.round(Number(ipcCard.hours_left))) : 144;
    const certBody = d.domain
      ? U.kv([
          { k: t('ui_ov_row_domain'), v: d.domain, mono: true, chip: regChip },
          {
            k: t('ui_ov_cert'),
            v: d.cert_until ? t('ui_ov_until', humanDate(d.cert_until)) : '',
            chip: U.chip(cb[0], cb[1], { tiny: true }),
          },
        ])
      : (ipCertMode
          ? U.kv([
              {
                k: t('ui_ipcert_mode_lbl'),
                v: d.cert_host || location.hostname,
                mono: true,
                chip: U.chip(
                  ipcCard.kind === 'le' ? t('ui_ipcert_kind_le', ipHrs) : t('ui_ipcert_kind_self'),
                  ipcCard.kind === 'le' ? 'success' : 'warning',
                  { tiny: true },
                ),
              },
              {
                k: t('ui_ov_cert'),
                v: ipcCard.expires_at ? t('ui_ov_until', humanDate(ipcCard.expires_at)) : t('ui_ipcert_renew_hint'),
                s: ipcCard.kind === 'le' ? t('ui_ipcert_renew_hint') : (ipcCard.fingerprint ? `SHA-256: ${ipcCard.fingerprint}` : ''),
              },
            ])
          : U.empty('lock', t('ui_ov_no_domain'), ''));

    const certSec = U.sec(
      t('ui_ov_sec_dates'),
      t('ui_ov_sec_dates_note'),
      [certBody],
      {
        icon: 'lock',
        acts: [
          U.btn(ipCertMode ? t('ui_ipcert_btn_upgrade') : t('ui_nav_network'), ipCertMode ? 'primary' : 'tertiary', () => ctx.go('network'), { icon: 'globe' }),
        ],
      },
    );

    host.append(U.row([upsSec, certSec], { stretch: true, min: '440px' }));

    // 7. "How to Open Panel" Quick Card linking to Settings -> Panel Access
    const pa = d.panel_access || {};
    const localTunnelUrl = `http://127.0.0.1:${pa.local_port || '8642'}/`;
    const panelKv = [
      pa.public_url
        ? {
            k: t('ui_acc_https_lbl'),
            v: pa.public_url,
            mono: true,
            btns: [U.copyBtn(pa.public_url)],
          }
        : {
            k: t('ui_acc_https_lbl'),
            chip: U.chip(t('ui_acc_https_off'), 'default', { tiny: true }),
          },
      {
        k: t('ui_acc_tunnel_lbl'),
        v: localTunnelUrl,
        mono: true,
        btns: [U.copyBtn(localTunnelUrl)],
      },
      {
        k: t('ui_acc_methods_lbl'),
        chips: [
          U.chip(
            pa.password_set ? t('ui_acc_pwd_ready') : t('ui_acc_pwd_unset'),
            pa.password_set ? 'success' : 'warning',
            { tiny: true },
          ),
          U.chip(
            pa.bot_configured ? t('ui_acc_bot_ready') : t('ui_acc_bot_unset'),
            pa.bot_configured ? 'success' : 'default',
            { tiny: true },
          ),
        ],
      },
    ];

    host.append(U.sec(
      t('ui_ov_panel_card_title'),
      t('ui_ov_panel_card_desc'),
      [U.kv(panelKv)],
      {
        icon: 'key',
        acts: [
          U.btn(t('ui_ov_btn_panel_access'), 'primary', () => ctx.go('settings', { tab: 'access' }), { icon: 'key' }),
        ],
      },
    ));
  },
};
