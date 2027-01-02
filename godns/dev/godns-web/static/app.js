// Main application shell & router for goDNS pro web panel.
// Coordinates the 8 pages, desktop sidebar / top nav / mobile tabs, drift & stale banners,
// RU/EN live switch, Appearance drawer, ⌘K command palette, and smart background polling.

import { t, getLang, setLang, initI18n, onLangChange } from './i18n.js';
import * as api from './api.js';
import { initTelegram } from './tg-webapp.js';
import {
  el, ic, icon, U, toast, hasOpenModal, closeTopLayer, closeAllLayers, openCommandPalette,
} from './ui.js';
import {
  applyLookToDom, getLook, getResolvedTheme, getNavMode, setLook,
  loadServerAppearance, onLookChange, openAppearanceDrawer,
} from './appearance.js';

const PAGE_LOADERS = {
  overview: () => import('./pages/overview.js'),
  users: () => import('./pages/users.js'),
  filters: () => import('./pages/filters.js'),
  sni: () => import('./pages/sni.js'),
  upstreams: () => import('./pages/upstreams.js'),
  network: () => import('./pages/network.js'),
  logs: () => import('./pages/logs.js'),
  settings: () => import('./pages/settings.js'),
};
const LOADED_PAGES = {};
const PAGE_PROMISES = {};
const PREWARM_PROMISES = {};
const PREWARM_ORDER = ['overview', 'users', 'sni', 'filters'];
const SWR_FRESH_MS = 4000;
let prefetchScheduled = false;
let prewarmStarted = false;

function ensurePage(pageId) {
  if (LOADED_PAGES[pageId]) return Promise.resolve(LOADED_PAGES[pageId]);
  const loader = PAGE_LOADERS[pageId];
  if (!loader) return Promise.resolve(null);
  if (!PAGE_PROMISES[pageId]) {
    PAGE_PROMISES[pageId] = loader().then((ns) => {
      const mod = (ns && ns.default) || ns;
      LOADED_PAGES[pageId] = mod;
      return mod;
    }).catch((err) => {
      delete PAGE_PROMISES[pageId];
      throw err;
    });
  }
  return PAGE_PROMISES[pageId];
}

function stableSig(val) {
  try {
    return JSON.stringify(val);
  } catch (err) {
    return '';
  }
}

function scheduleDataPrewarm() {
  if (prewarmStarted) return;
  prewarmStarted = true;
  setTimeout(() => {
    if (document.hidden) return;
    const queue = PREWARM_ORDER.filter((id) => id !== appState.page && !appState.pageData[id]);
    let cursor = 0;
    const worker = async () => {
      while (cursor < queue.length) {
        const id = queue[cursor];
        cursor += 1;
        if (document.hidden || appState.pageData[id] || PREWARM_PROMISES[id]) continue;
        try {
          const mod = await ensurePage(id);
          if (!mod || appState.pageData[id] || typeof mod.load !== 'function') continue;
          const req = mod.load(makeCtx(new URLSearchParams()), { manual: false, prewarm: true });
          PREWARM_PROMISES[id] = req;
          const data = await req;
          delete PREWARM_PROMISES[id];
          if (data && !appState.pageData[id]) {
            appState.pageData[id] = data;
            appState.pageDataAt[id] = Date.now();
            appState.pageDataSig[id] = stableSig(data);
            if (id === 'users' && Array.isArray(data.users)) {
              appState.usersSnap = data.users;
            }
          }
        } catch (err) {
          delete PREWARM_PROMISES[id];
          // Ignore background prewarm failures; live route open will fetch normally
        }
      }
    };
    worker();
  }, 900);
}

function schedulePagePrefetch() {
  if (prefetchScheduled) return;
  prefetchScheduled = true;
  const kick = () => {
    setTimeout(() => {
      const run = () => {
        Object.keys(PAGE_LOADERS).forEach((id) => {
          if (!LOADED_PAGES[id] && !PAGE_PROMISES[id]) {
            ensurePage(id).catch(() => {});
          }
        });
        scheduleDataPrewarm();
      };
      if (typeof requestIdleCallback === 'function') {
        requestIdleCallback(run, { timeout: 600 });
      } else {
        run();
      }
    }, 120);
  };
  if (document.readyState === 'complete') kick();
  else window.addEventListener('load', kick, { once: true });
}

const NAV_ITEMS = [
  { id: 'overview', icon: 'house', label: () => t('ui_nav_overview') },
  { id: 'users', icon: 'persons', label: () => t('ui_nav_users') },
  { id: 'filters', icon: 'shield-check', label: () => t('ui_nav_filters') },
  { id: 'sni', icon: 'plug-connection', label: () => t('ui_nav_sni') },
  { id: 'upstreams', icon: 'arrow-right-arrow-left', label: () => t('ui_nav_upstreams') },
  { id: 'network', icon: 'globe', label: () => t('ui_nav_network') },
  { id: 'logs', icon: 'stethoscope', label: () => t('ui_nav_logs') },
  { id: 'settings', icon: 'gear', label: () => t('ui_nav_settings') },
];

// Backward-compatible aliases for legacy bookmarks & deep links
const ROUTE_ALIAS = {
  cert: { id: 'network' },
  ports: { id: 'network' },
  check: { id: 'logs' },
  service: { id: 'logs' },
  backups: { id: 'settings', params: { tab: 'backups' } },
  connect: { id: 'users' },
};

const appState = {
  page: 'overview',
  params: new URLSearchParams(),
  pageData: {},
  pageDataAt: {},
  pageDataSig: {},
  pageScroll: {},
  overviewSnap: null,
  usersSnap: null,
  authMethods: null,
  updateSnap: null,
  staleError: '',
  moreOpen: false,
  revalidating: false,
  syncedHash: '',
  initialized: false,
  lastShellSig: '',
  pollTimer: null,
  loadSeq: 0,
};

function setRevalidating(active) {
  const on = Boolean(active);
  appState.revalidating = on;
  const head = document.getElementById('head');
  if (head) {
    head.classList.toggle('is-revalidating', on);
    head.dataset.revalidating = on ? '1' : '0';
  }
  if (document.documentElement) {
    document.documentElement.dataset.revalidating = on ? '1' : '0';
  }
}

function shellMetaSig() {
  const ov = appState.overviewSnap || {};
  const upd = appState.updateSnap || {};
  return JSON.stringify([
    appState.page,
    getNavMode(),
    getLang(),
    getResolvedTheme(),
    getLook().density,
    ov.domain || '',
    ov.service || '',
    ov.version || '',
    Boolean(ov.drift),
    ov.cert_days ?? '',
    ov.users_summary ? `${ov.users_summary.active ?? ''}/${ov.users_summary.total ?? ''}` : '',
    ov.filters_summary ? Boolean(ov.filters_summary.enabled) : false,
    ov.sni_summary ? `${Boolean(ov.sni_summary.enabled)}:${ov.sni_summary.exit_mode || ''}:${ov.sni_summary.warp_presets_count || 0}` : '',
    Boolean(upd.running),
    upd.last_check ? `${Boolean(upd.last_check.update_available)}:${upd.last_check.remote_version || ''}` : '',
    Boolean(isTunnelSession()),
    Boolean(canLogout()),
    appState.staleError || '',
  ]);
}

const tg = initTelegram();

function syncTgBackButton() {
  if (!tg || !tg.inside) return;
  const inCockpit = appState.page === 'users' && Boolean(appState.params && appState.params.get('user'));
  const hasOverlay = hasOpenModal() || Boolean(appState.moreOpen);
  const shouldShow = hasOverlay || inCockpit || appState.page !== 'overview';
  tg.setBackButton(shouldShow);
}

function handleTgBackPress() {
  if (appState.moreOpen) {
    closeMoreSheet();
    renderMobileTabs(getNavMode());
    syncTgBackButton();
    return;
  }
  if (hasOpenModal()) {
    closeTopLayer();
    syncTgBackButton();
    return;
  }
  if (appState.page === 'users' && appState.params && appState.params.get('user')) {
    navigate('users');
    return;
  }
  if (appState.page !== 'overview') {
    navigate('overview');
  }
}

function parseLocationHash() {
  const raw = (location.hash || '').replace(/^#\/?/, '').trim();
  if (!raw || raw.startsWith('tgWebAppData=')) {
    return { id: 'overview', params: new URLSearchParams() };
  }
  const [rawId, qs = ''] = raw.split('?');
  const cleanId = rawId.replace(/\/+$/, '').toLowerCase();
  const params = new URLSearchParams(qs);
  if (ROUTE_ALIAS[cleanId]) {
    const alias = ROUTE_ALIAS[cleanId];
    if (alias.params) {
      Object.entries(alias.params).forEach(([k, v]) => { if (!params.has(k)) params.set(k, v); });
    }
    return { id: alias.id, params };
  }
  return { id: PAGE_LOADERS[cleanId] ? cleanId : 'overview', params };
}

export function navigate(pageId, paramsObj = null) {
  let target = String(pageId || '').toLowerCase();
  const merged = new URLSearchParams();
  if (ROUTE_ALIAS[target]) {
    const alias = ROUTE_ALIAS[target];
    target = alias.id;
    if (alias.params) {
      Object.entries(alias.params).forEach(([k, v]) => merged.set(k, v));
    }
  }
  if (paramsObj) {
    Object.entries(paramsObj).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') merged.set(k, String(v));
    });
  }
  if (!PAGE_LOADERS[target]) target = 'overview';
  const qs = merged.toString();
  const nextHash = `#${target}${qs ? `?${qs}` : ''}`;
  if (location.hash === nextHash) {
    appState.params = merged;
    const hasCached = Boolean(appState.pageData[target] && LOADED_PAGES[target]);
    loadCurrentPage(true, { preserveView: hasCached }).then(() => scheduleNextPoll());
  } else {
    location.hash = nextHash;
    syncRouteFromHash();
  }
}

function hostSubtitle() {
  const ov = appState.overviewSnap;
  return (ov && ov.domain) || location.hostname || 'goDNS pro';
}

function serviceChip() {
  const ov = appState.overviewSnap;
  if (!ov || !ov.service) return null;
  if (ov.service === 'running') return U.chip(t('ui_lib_svc_running'), 'success');
  if (ov.service === 'stopped') return U.chip(t('ui_lib_svc_stopped'), 'warning');
  return U.chip(t('ui_lib_svc_not_installed'), 'default');
}

function navBadgeFor(id) {
  const ov = appState.overviewSnap;
  if (!ov) return null;
  if (id === 'users' && ov.users_summary && Number(ov.users_summary.total) > 0) {
    return { text: String(ov.users_summary.active ?? ov.users_summary.total), tone: 'accent' };
  }
  if (id === 'filters' && ov.filters_summary && ov.filters_summary.enabled) {
    return { text: 'ON', tone: 'success' };
  }
  if (id === 'sni' && ov.sni_summary && ov.sni_summary.enabled) {
    const hasWarp = ov.sni_summary.exit_mode === 'warp'
      || Number(ov.sni_summary.warp_presets_count) > 0
      || (Array.isArray(ov.sni_summary.warp_presets) && ov.sni_summary.warp_presets.length > 0);
    if (hasWarp) return { text: 'WARP', tone: 'accent' };
    return { text: t('ui_sni_nav_on'), tone: 'success' };
  }
  if (id === 'network' && ov.domain && ov.cert_days !== null && ov.cert_days !== undefined && Number(ov.cert_days) <= 14) {
    return { text: '!', tone: Number(ov.cert_days) <= 0 ? 'danger' : 'warning' };
  }
  const upd = appState.updateSnap;
  if (id === 'settings' && upd && (upd.running || (upd.last_check && upd.last_check.update_available))) {
    return { text: '↑', tone: upd.running ? 'warning' : 'accent' };
  }
  return null;
}

function buildUpdatePill(compact = false) {
  const upd = appState.updateSnap;
  if (!upd) return null;
  if (upd.running) {
    return el('button', {
      type: 'button',
      class: `gx-updpill gx-updpill--run${compact ? ' gx-updpill--sm' : ''}`,
      title: t('ui_upd_pill_running'),
      onclick: () => navigate('settings', { tab: 'updates' }),
    }, icon('arrow-rotate-right', 14), el('span', { text: compact ? '…' : t('ui_upd_pill_running') }));
  }
  const chk = upd.last_check;
  if (chk && chk.update_available && chk.remote_version) {
    return el('button', {
      type: 'button',
      class: `gx-updpill${compact ? ' gx-updpill--sm' : ''}`,
      title: t('ui_upd_pill_tip', chk.remote_version),
      onclick: () => navigate('settings', { tab: 'updates' }),
    }, el('span', { text: t('ui_upd_pill', chk.remote_version) }));
  }
  return null;
}

async function refreshUpdateBadge() {
  const res = await api.getQuiet('/update/status');
  if (res && res.data) {
    appState.updateSnap = res.data;
    renderShell();
  }
}

async function handleLogout() {
  try {
    await api.post('/auth/logout', {});
  } catch (e) {
    // Reload regardless so server renders sign-in page
  }
  location.reload();
}

async function handleApplyDrift(btn) {
  if (btn) btn.disabled = true;
  try {
    await api.post('/service/restart', {}, { busy: t('ui_svc_applying') });
    toast(t('ui_svc_applied'));
    await refreshOverviewSnap();
    await loadCurrentPage(true);
  } catch (err) {
    toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderDriftAndStale() {
  const driftBar = document.getElementById('driftBar');
  const ov = appState.overviewSnap;
  const drifted = Boolean(ov && ov.drift);
  if (driftBar) {
    driftBar.hidden = !drifted;
    driftBar.innerHTML = '';
    if (drifted) {
      driftBar.append(U.al('warning', t('ui_drift_title'), t('ui_drift_desc'), {
        card: true,
        btns: [
          U.btn(t('ui_drift_apply_btn'), 'primary', (_ev, btn) => handleApplyDrift(btn), { icon: 'arrow-rotate-right' }),
        ],
      }));
    }
  }

  const staleBar = document.getElementById('staleBar');
  if (staleBar) {
    staleBar.hidden = !appState.staleError;
    staleBar.innerHTML = '';
    if (appState.staleError) {
      staleBar.append(U.al('warning', t('ui_stale', appState.staleError), '', {
        btns: [U.btn(t('ui_btn_retry'), 'tertiary', () => loadCurrentPage(true), { icon: 'arrow-rotate-right' })],
      }));
    }
  }
}

function buildNavBtn(item, mode) {
  const cur = item.id === appState.page;
  const lbl = item.label();
  const badge = navBadgeFor(item.id);
  if (mode === 'icons') {
    const b = el('button', {
      type: 'button',
      class: 'gx-nav__item',
      title: lbl,
      'aria-label': lbl,
      'aria-current': cur ? 'page' : null,
      onclick: () => navigate(item.id),
    }, icon(item.icon, 20));
    if (badge) b.append(el('span', { class: `gx-nav__dot gx-nav__dot--${badge.tone}` }));
    return b;
  }
  if (mode === 'top') {
    return el('button', {
      type: 'button',
      'aria-current': cur ? 'page' : null,
      onclick: () => navigate(item.id),
    }, icon(item.icon, 15), lbl);
  }
  const b = el('button', {
    type: 'button',
    class: 'gx-nav__item',
    'aria-current': cur ? 'page' : null,
    onclick: () => navigate(item.id),
  }, icon(item.icon, 18), el('span', { class: 'gx-nav__label', text: lbl }));
  if (badge) b.append(el('span', { class: `gx-badge gx-badge--${badge.tone}`, text: badge.text }));
  return b;
}

function isTunnelSession() {
  if (appState.authMethods && typeof appState.authMethods.local_listener === 'boolean') {
    return appState.authMethods.local_listener;
  }
  return api.isLoopbackHost();
}

function canLogout() {
  if (tg.inside) return false;
  if (isTunnelSession() && appState.authMethods && appState.authMethods.trust_tunnel && !api.hasTunnelToken()) {
    return false;
  }
  return true;
}

function renderSidebar(mode) {
  const side = document.getElementById('side');
  if (!side) return;
  side.innerHTML = '';
  const visible = mode === 'full' || mode === 'icons';
  side.hidden = !visible;
  side.className = `gx-side${mode === 'icons' ? ' gx-side--icons' : ''}`;
  if (!visible) return;

  const tunnel = isTunnelSession();
  const ver = (appState.overviewSnap && appState.overviewSnap.version) || '1.3.15';

  if (mode === 'icons') {
    side.append(
      el('div', { class: 'gx-logo', 'aria-hidden': 'true', text: 'DNS' }),
      el('nav', { class: 'gx-nav', 'aria-label': t('ui_burger') }, NAV_ITEMS.map((it) => buildNavBtn(it, 'icons'))),
      el('div', { class: 'gx-side__foot' },
        canLogout() ? el('button', {
          type: 'button',
          class: 'gx-side__ic',
          title: t('ui_logout'),
          'aria-label': t('ui_logout'),
          html: ic('arrow-right-from-square', 19),
          onclick: handleLogout,
        }) : null,
        el('button', {
          type: 'button',
          class: 'gx-side__ic',
          title: t('ui_lk_title'),
          'aria-label': t('ui_lk_title'),
          html: ic('palette', 19),
          onclick: openAppearanceDrawer,
        })),
    );
    return;
  }

  const sessBox = el('div', { class: `gx-sess${tunnel ? ' is-tunnel' : ''}` },
    el('div', { class: 'gx-sess__top' },
      icon(tunnel ? 'terminal' : 'lock', 15),
      el('span', { class: 'gx-sess__title', text: tunnel ? t('ui_sess_tunnel') : t('ui_sess_https') }),
      canLogout() ? el('button', {
        type: 'button',
        class: 'gx-sess__out',
        onclick: handleLogout,
      }, icon('arrow-right-from-square', 13), t('ui_logout')) : null),
    el('div', { class: 'gx-sess__who', text: tg.inside ? 'Telegram Mini App' : hostSubtitle() }),
    el('div', { class: 'gx-sess__sys' },
      el('span', {}, icon('shield-check', 13), `goDNS pro v${ver} · dnsdist`)));

  side.append(
    el('div', { class: 'gx-brand' },
      el('div', { class: 'gx-logo', 'aria-hidden': 'true', text: 'DNS' }),
      el('div', { class: 'gx-minw0' },
        el('div', { class: 'gx-brand__name', text: 'goDNS pro' }),
        el('div', { class: 'gx-brand__host', text: hostSubtitle() }))),
    el('nav', { class: 'gx-nav', 'aria-label': t('ui_burger') },
      el('div', { class: 'gx-nav__cap', text: t('ui_nav_group_resolver') }),
      NAV_ITEMS.map((it) => buildNavBtn(it, 'full'))),
    el('div', { class: 'gx-side__foot' },
      sessBox,
      el('button', { type: 'button', class: 'gx-side__look', onclick: openAppearanceDrawer },
        icon('palette', 17),
        t('ui_lk_title'),
        el('span', { class: 'gx-side__swatch', 'aria-hidden': 'true' }))),
  );
}

function buildLangSwitch() {
  const cur = getLang();
  return el('div', { class: 'gx-langseg', role: 'group', 'aria-label': 'Language' },
    [['ru', 'RU'], ['en', 'EN']].map(([code, label]) => el('button', {
      type: 'button',
      'aria-pressed': String(cur === code),
      text: label,
      onclick: () => setLang(code),
    })));
}

function renderHeader(mode) {
  const head = document.getElementById('head');
  if (!head) return;
  head.innerHTML = '';
  const navMeta = NAV_ITEMS.find((n) => n.id === appState.page) || NAV_ITEMS[0];
  const titleText = navMeta.label();
  const dark = getResolvedTheme() === 'dark';
  const kbd = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '') ? '⌘K' : 'Ctrl K';

  if (mode === 'phone') {
    head.className = `gx-phead${appState.revalidating ? ' is-revalidating' : ''}`;
    head.dataset.revalidating = appState.revalidating ? '1' : '0';
    const phoneNodes = [
      el('div', { class: 'gx-logo gx-logo--sm', 'aria-hidden': 'true', text: 'DNS' }),
      el('div', { class: 'gx-phead__t' },
        el('div', { class: 'gx-phead__host' },
          el('span', { class: 'gx-phead__dom', text: hostSubtitle() }),
          serviceChip(),
          el('span', { class: 'gx-reval-dot', 'aria-hidden': 'true' })),
        el('h1', { class: 'gx-phead__title', text: titleText, title: titleText })),
      buildUpdatePill(true),
      el('button', {
        type: 'button',
        class: 'gx-roundbtn',
        'aria-label': t('ui_cmd_placeholder'),
        html: ic('magnifier', 18),
        onclick: () => openCommandPalette(buildCommandItems),
      }),
      el('button', {
        type: 'button',
        class: 'gx-roundbtn',
        'aria-label': t('ui_lk_title'),
        html: ic('palette', 18),
        onclick: openAppearanceDrawer,
      }),
    ].filter(Boolean);
    head.append(...phoneNodes);
    return;
  }

  head.className = `gx-head${appState.revalidating ? ' is-revalidating' : ''}`;
  head.dataset.revalidating = appState.revalidating ? '1' : '0';
  if (mode === 'top') {
    head.append(
      el('div', { class: 'gx-logo gx-logo--sm', 'aria-hidden': 'true', text: 'DNS' }),
      el('nav', { class: 'gx-topnav', 'aria-label': t('ui_burger') }, NAV_ITEMS.map((it) => buildNavBtn(it, 'top'))),
      el('h1', { class: 'gx-vh', text: titleText }),
    );
  } else {
    const titleWrap = el('div', { class: 'gx-head__title' });
    if (getLook().density !== 'min') {
      titleWrap.append(el('div', { class: 'gx-crumb' },
        el('span', { text: hostSubtitle() }),
        icon('chevron-right', 11),
        el('span', { text: titleText })));
    }
    titleWrap.append(el('div', { class: 'gx-h1row' },
      el('h1', { class: 'gx-h1', text: titleText, title: titleText }),
      serviceChip(),
      el('span', { class: 'gx-reval-dot', 'aria-hidden': 'true' })));
    head.append(titleWrap);
  }

  const headRight = [
    el('div', { class: 'gx-head__sp' }),
    buildUpdatePill(false),
    el('button', {
      type: 'button',
      class: 'gx-search',
      title: `${t('ui_cmd_placeholder')} (${kbd})`,
      onclick: () => openCommandPalette(buildCommandItems),
    }, icon('magnifier', 15), el('span', { class: 'gx-search__t', text: t('ui_cmd_search_btn') }), el('kbd', { class: 'ga-kbd', text: kbd })),
    el('button', {
      type: 'button',
      class: 'gx-iconbtn',
      'data-role': 'refresh',
      'aria-label': t('ui_btn_refresh'),
      title: t('ui_btn_refresh'),
      html: ic('arrow-rotate-right', 17),
      onclick: (ev) => {
        const b = ev.currentTarget;
        b.classList.remove('is-spin');
        void b.offsetWidth;
        b.classList.add('is-spin');
        setTimeout(() => b.classList.remove('is-spin'), 700);
        refreshOverviewSnap();
        loadCurrentPage(true, { preserveView: true });
      },
    }),
    el('button', {
      type: 'button',
      class: 'gx-iconbtn',
      'aria-label': dark ? t('ui_lk_light') : t('ui_lk_dark'),
      title: dark ? t('ui_lk_light') : t('ui_lk_dark'),
      html: ic(dark ? 'sun' : 'moon', 17),
      onclick: () => setLook({ theme: dark ? 'light' : 'dark' }),
    }),
    buildLangSwitch(),
    el('button', { type: 'button', class: 'gx-viewbtn', onclick: openAppearanceDrawer },
      icon('sliders', 15),
      el('span', { text: t('ui_lk_short') })),
  ].filter(Boolean);
  head.append(...headRight);

  if (isTunnelSession()) {
    head.append(el('span', { class: 'gx-tunchip', title: t('ui_sess_tunnel') },
      icon('terminal', 15),
      el('span', { class: 'gx-tunchip__t', text: t('ui_sess_tunnel') })));
  }
  if (canLogout()) {
    head.append(el('button', {
      type: 'button',
      class: 'gx-iconbtn',
      title: t('ui_logout'),
      'aria-label': t('ui_logout'),
      html: ic('arrow-right-from-square', 17),
      onclick: handleLogout,
    }));
  }
}

function closeMoreSheet() {
  appState.moreOpen = false;
  document.querySelectorAll('.gx-more-bd, .gx-more').forEach((n) => n.remove());
  syncTgBackButton();
}

function openMoreSheet() {
  if (appState.moreOpen) {
    closeMoreSheet();
    renderMobileTabs(getNavMode());
    return;
  }
  appState.moreOpen = true;
  const bd = el('div', { class: 'gx-more-bd', onclick: () => { closeMoreSheet(); renderMobileTabs(getNavMode()); } });
  const box = el('div', { class: 'gx-more', role: 'dialog' },
    ...NAV_ITEMS.slice(3).map((it) => el('button', {
      type: 'button',
      class: 'gx-more__item',
      'aria-current': it.id === appState.page ? 'page' : null,
      onclick: () => {
        closeMoreSheet();
        navigate(it.id);
      },
    }, icon(it.icon, 20), el('span', { text: it.label() }), icon('chevron-right', 14))),
    el('div', { class: 'gx-more__foot' },
      buildLangSwitch(),
      canLogout() ? U.btn(t('ui_logout'), 'tertiary', handleLogout, { icon: 'arrow-right-from-square' }) : null));
  document.getElementById('layers').append(bd, box);
  renderMobileTabs(getNavMode());
  syncTgBackButton();
}

function renderMobileTabs(mode) {
  const tabs = document.getElementById('tabs');
  if (!tabs) return;
  tabs.innerHTML = '';
  tabs.hidden = mode !== 'phone';
  if (tabs.hidden) {
    closeMoreSheet();
    return;
  }
  const inMore = !['overview', 'users', 'filters'].includes(appState.page) || appState.moreOpen;
  NAV_ITEMS.slice(0, 3).forEach((it) => {
    const cur = it.id === appState.page && !appState.moreOpen;
    tabs.append(el('button', {
      type: 'button',
      'aria-current': cur ? 'page' : null,
      onclick: () => { closeMoreSheet(); navigate(it.id); },
    }, el('span', { class: 'gx-tabs__pill', html: ic(it.icon, 20) }), it.label()));
  });
  tabs.append(el('button', {
    type: 'button',
    class: inMore ? 'is-on' : '',
    'aria-expanded': String(appState.moreOpen),
    onclick: openMoreSheet,
  }, el('span', { class: 'gx-tabs__pill', html: ic('ellipsis', 20) }), t('ui_nav_more')));
}

export function renderShell() {
  const mode = getNavMode();
  const appEl = document.getElementById('app');
  if (appEl) appEl.classList.toggle('has-side', mode === 'full' || mode === 'icons');
  const navMeta = NAV_ITEMS.find((n) => n.id === appState.page) || NAV_ITEMS[0];
  document.title = `${navMeta.label()} · goDNS pro`;
  renderSidebar(mode);
  renderHeader(mode);
  renderMobileTabs(mode);
  renderDriftAndStale();
  appState.lastShellSig = shellMetaSig();
}

function renderShellIfChanged() {
  const nextSig = shellMetaSig();
  if (nextSig !== appState.lastShellSig) {
    renderShell();
  } else {
    renderDriftAndStale();
  }
}

function syncHashInPlace(nextHash) {
  if (typeof location !== 'undefined' && location.hash !== nextHash) {
    if (typeof history !== 'undefined' && typeof history.replaceState === 'function') {
      history.replaceState(null, '', location.pathname + location.search + nextHash);
    }
  }
  appState.syncedHash = (typeof location !== 'undefined' && location.hash) || nextHash || '';
}

function scrubParams(keys = null) {
  if (keys && Array.isArray(keys)) {
    keys.forEach((k) => appState.params.delete(k));
  } else {
    appState.params = new URLSearchParams();
  }
  const qs = appState.params.toString();
  syncHashInPlace(`#${appState.page}${qs ? `?${qs}` : ''}`);
}

function makeCtx(paramsOverride = null) {
  return {
    api,
    go: navigate,
    params: paramsOverride || appState.params,
    scrubParams,
    syncHash: syncHashInPlace,
    overview: appState.overviewSnap,
    get users() {
      return appState.usersSnap;
    },
    boot: {
      get via_tunnel() {
        return isTunnelSession();
      },
    },
    openAppearance: openAppearanceDrawer,
    refresh: () => loadCurrentPage(true).then(() => scheduleNextPoll()),
    reschedulePoll: () => scheduleNextPoll(),
    refreshShell: async () => {
      await refreshOverviewSnap();
      renderShell();
    },
    refreshUpdateBadge: () => refreshUpdateBadge(),
    setUsersSnap: (list) => { appState.usersSnap = list; },
  };
}

function isEditableElement(node) {
  if (!node) return false;
  if (node.isContentEditable) return true;
  const tag = (node.tagName || '').toUpperCase();
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') {
    const kind = (node.type || 'text').toLowerCase();
    return !['button', 'submit', 'reset', 'checkbox', 'radio'].includes(kind);
  }
  return false;
}

function hasEditingFocus() {
  const elAct = document.activeElement;
  if (!elAct) return false;
  const tag = (elAct.tagName || '').toUpperCase();
  return tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(elAct.isContentEditable);
}

function isNodeVisible(node) {
  if (!node || !node.isConnected || node.disabled || node.hidden) return false;
  if (typeof node.closest === 'function' && node.closest('[hidden]')) return false;
  if (typeof node.getBoundingClientRect === 'function') {
    const rect = node.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) return false;
  }
  return true;
}

const PAGE_SEARCH_SELECTORS = {
  users: ['#usrSearchInput', '.gx-ucock-search'],
  sni: ['[data-focus-key="sni-dev-search"]', '[data-search-fallback="1"]'],
  logs: ['#logFilterInput'],
  filters: ['#fltTestInput'],
  upstreams: ['#upsSearchInput'],
};

function focusActivePageSearch() {
  const host = document.querySelector(`section[data-page="${appState.page}"]`);
  if (!host || host.hidden) return false;
  const candidates = [];
  host.querySelectorAll('[data-search-input="1"]').forEach((n) => candidates.push(n));
  const fallbackSels = PAGE_SEARCH_SELECTORS[appState.page] || [];
  fallbackSels.forEach((sel) => {
    const found = host.querySelector(sel);
    if (found && !candidates.includes(found)) candidates.push(found);
  });
  const target = candidates.find(isNodeVisible);
  if (!target) return false;
  try {
    target.focus({ preventScroll: false });
    if (typeof target.select === 'function' && target.value) {
      target.select();
    }
    if (typeof target.scrollIntoView === 'function') {
      target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  } catch (e) { /* ignore */ }
  return true;
}

function captureInputFocus(host) {
  const elAct = document.activeElement;
  if (!elAct || !host || !host.contains(elAct)) return null;
  const tag = (elAct.tagName || '').toUpperCase();
  if (tag !== 'INPUT' && tag !== 'TEXTAREA' && tag !== 'SELECT') return null;
  const snap = {
    tag,
    id: elAct.id || '',
    focusKey: (elAct.dataset && elAct.dataset.focusKey) || '',
    fieldIndex: -1,
    start: null,
    end: null,
    dir: 'none',
  };
  if (!snap.id && !snap.focusKey) {
    const allFields = Array.from(host.querySelectorAll(tag.toLowerCase()));
    snap.fieldIndex = allFields.indexOf(elAct);
  }
  try {
    if (tag === 'INPUT' || tag === 'TEXTAREA') {
      snap.start = elAct.selectionStart;
      snap.end = elAct.selectionEnd;
      snap.dir = elAct.selectionDirection || 'none';
    }
  } catch (e) { /* range/checkbox inputs don't expose selectionStart */ }
  return snap;
}

function restoreInputFocus(host, snap) {
  if (!snap || !host) return;
  let target = null;
  if (snap.id) {
    target = document.getElementById(snap.id);
    if (target && !host.contains(target)) target = null;
  } else if (snap.focusKey) {
    target = host.querySelector(`[data-focus-key="${snap.focusKey.replace(/"/g, '\\"')}"]`);
  } else if (snap.fieldIndex >= 0) {
    const allFields = host.querySelectorAll(snap.tag.toLowerCase());
    target = allFields[snap.fieldIndex] || null;
  }
  if (!target) return;
  try {
    target.focus({ preventScroll: true });
    if (snap.start !== null && snap.end !== null && typeof target.setSelectionRange === 'function') {
      target.setSelectionRange(snap.start, snap.end, snap.dir);
    }
  } catch (e) { /* ignore */ }
}

function ensurePageSection(pageId) {
  let sec = document.querySelector(`section[data-page="${pageId}"]`);
  if (!sec && PAGE_LOADERS[pageId]) {
    const main = document.getElementById('main');
    if (main) {
      sec = el('section', { class: 'gx-page', 'data-page': pageId, hidden: true });
      const flt = main.querySelector('section[data-page="filters"]');
      if (pageId === 'sni' && flt && flt.parentNode === main) {
        flt.insertAdjacentElement('afterend', sec);
      } else {
        main.append(sec);
      }
    }
  }
  return sec;
}

function renderActivePage(opts = {}) {
  const pageId = appState.page;
  const mod = LOADED_PAGES[pageId];
  const host = ensurePageSection(pageId);
  const data = appState.pageData[pageId];
  if (!mod || !host || !data) return;
  const main = document.getElementById('main');
  const prevScroll = main ? main.scrollTop : 0;
  const focusSnap = captureInputFocus(host);
  const loader = document.getElementById('pageLoader');
  if (loader) loader.hidden = true;
  try {
    mod.render(host, data, makeCtx());
    if (parseLocationHash().id === pageId) {
      appState.syncedHash = location.hash || '';
    }
    if (main) {
      if (opts && opts.restoreScrollTop !== undefined && opts.restoreScrollTop !== null) {
        main.scrollTop = Math.max(0, Number(opts.restoreScrollTop) || 0);
      } else if (opts && opts.preserveScroll) {
        main.scrollTop = prevScroll;
      }
    }
    restoreInputFocus(host, focusSnap);
  } catch (err) {
    host.innerHTML = '';
    host.append(U.al('danger', t('ui_render_failed', (err && err.message) || t('ui_err_http', 500)), ''));
  }
}

async function refreshOverviewSnap() {
  const res = await api.getQuiet('/overview');
  if (res && res.data) {
    appState.overviewSnap = res.data;
    renderDriftAndStale();
  }
}

async function loadCurrentPage(manual = false, opts = {}) {
  const pageId = appState.page;
  if (!PAGE_LOADERS[pageId]) return;
  const silent = Boolean(opts && opts.silent);
  const preserveView = Boolean((opts && opts.preserveView) || silent);
  const mySeq = ++appState.loadSeq;
  const host = ensurePageSection(pageId);
  const loader = document.getElementById('pageLoader');
  const hasCached = Boolean(appState.pageData[pageId]);
  const hasRenderedDom = Boolean(host && host.childElementCount > 0);
  const hasVisibleContent = hasCached || hasRenderedDom;
  if (loader) loader.hidden = hasVisibleContent;
  if (hasVisibleContent) setRevalidating(true);

  try {
    const mod = await ensurePage(pageId);
    if (!mod || mySeq !== appState.loadSeq || pageId !== appState.page) return;
    const hasParams = Boolean(appState.params && appState.params.toString());
    const inflight = (!hasCached && !hasParams && PREWARM_PROMISES[pageId]) || null;
    const data = inflight ? await inflight : await mod.load(makeCtx(), { manual });
    if (mySeq !== appState.loadSeq || pageId !== appState.page) return;
    if (parseLocationHash().id === pageId) {
      appState.syncedHash = location.hash || '';
    }
    const prevSig = appState.pageDataSig[pageId] || '';
    const liveSelfManaged = !manual && typeof mod.isLiveManaged === 'function' && mod.isLiveManaged();
    const nextSig = liveSelfManaged ? '' : stableSig(data);
    appState.pageData[pageId] = data;
    appState.pageDataAt[pageId] = Date.now();
    if (!liveSelfManaged) {
      appState.pageDataSig[pageId] = nextSig;
    }
    if (pageId === 'overview' && data && data.overview) {
      appState.overviewSnap = data.overview;
    } else if (pageId === 'overview' && data && data.service) {
      appState.overviewSnap = data;
    }
    if (pageId === 'users' && data && Array.isArray(data.users)) {
      appState.usersSnap = data.users;
    }
    if (pageId === 'sni' && data && data.sni && appState.overviewSnap) {
      const s = data.sni;
      const wpCnt = Array.isArray(s.warp_presets) ? s.warp_presets.length : Number(s.warp_presets_count) || 0;
      appState.overviewSnap.sni_summary = {
        ...(appState.overviewSnap.sni_summary || {}),
        enabled: Boolean(s.enabled),
        running: Boolean(s.running),
        exit_mode: s.exit_mode || 'direct',
        warp_presets_count: wpCnt,
      };
    }
    appState.staleError = '';
    if (loader) loader.hidden = true;
    const selectFocused = Boolean(
      silent
      && host
      && document.activeElement
      && host.contains(document.activeElement)
      && (document.activeElement.tagName || '').toUpperCase() === 'SELECT',
    );
    const shouldRender = !selectFocused && (manual || !hasRenderedDom || (!liveSelfManaged && (!silent || nextSig !== prevSig)));
    if (shouldRender) {
      if (silent) renderShellIfChanged();
      else renderShell();
      renderActivePage({ preserveScroll: preserveView });
    } else {
      if (liveSelfManaged && typeof mod.onSilentData === 'function') {
        try { mod.onSilentData(data, makeCtx()); } catch (err) { /* ignore */ }
      }
      renderShellIfChanged();
    }
    schedulePagePrefetch();
  } catch (err) {
    if (mySeq !== appState.loadSeq || pageId !== appState.page) return;
    if (loader) loader.hidden = true;
    if (hasCached) {
      appState.staleError = (err && err.message) || t('ui_err_offline');
      renderDriftAndStale();
    } else if (host) {
      host.innerHTML = '';
      host.append(U.al('danger', (err && err.message) || t('ui_err_offline'), '', {
        card: true,
        btns: [U.btn(t('ui_btn_retry'), 'primary', () => loadCurrentPage(true), { icon: 'arrow-rotate-right' })],
      }));
    }
  } finally {
    if (mySeq === appState.loadSeq) {
      if (loader) loader.hidden = true;
      setRevalidating(false);
    }
  }
}

function scheduleNextPoll() {
  clearTimeout(appState.pollTimer);
  const mod = LOADED_PAGES[appState.page];
  const interval = mod && typeof mod.getInterval === 'function'
    ? mod.getInterval()
    : (mod && mod.interval ? mod.interval : 0);
  if (!interval) return;
  appState.pollTimer = setTimeout(async () => {
    if (!document.hidden && !hasOpenModal() && !api.isBusy() && !hasEditingFocus()) {
      await loadCurrentPage(false, { silent: true, preserveView: true });
    }
    scheduleNextPoll();
  }, interval);
}

function syncRouteFromHash(force = false) {
  const curHash = location.hash || '';
  if (!force && appState.initialized && appState.syncedHash === curHash) return;
  appState.syncedHash = curHash;
  appState.initialized = true;

  const { id, params } = parseLocationHash();
  const prevPage = appState.page;
  const prevParamsStr = appState.params ? appState.params.toString() : '';
  const nextParamsStr = params.toString();
  const changed = id !== prevPage;
  const paramsChanged = nextParamsStr !== prevParamsStr;
  const main = document.getElementById('main');

  if (changed && main && !prevParamsStr) {
    appState.pageScroll[prevPage] = main.scrollTop;
  }

  if (changed || (paramsChanged && id === 'users')) {
    const prevMod = LOADED_PAGES[prevPage];
    if (prevMod && typeof prevMod.unmount === 'function') {
      try { prevMod.unmount(); } catch (err) { /* ignore unmount error */ }
    }
  }
  appState.page = id;
  appState.params = params;
  setRevalidating(false);
  const host = ensurePageSection(id);
  document.querySelectorAll('section[data-page]').forEach((sec) => {
    sec.hidden = sec.dataset.page !== id;
  });
  if (changed) {
    closeMoreSheet();
    closeAllLayers();
  }
  renderShell();
  syncTgBackButton();

  const hasCached = Boolean(appState.pageData[id] && LOADED_PAGES[id]);
  const needsParamFetch = Boolean(
    nextParamsStr !== '' && (
      (id === 'users' && params.has('user'))
      || (id === 'logs' && (params.has('view') || params.has('user') || params.has('q') || params.has('outcome')))
    ),
  );

  if (hasCached && !needsParamFetch) {
    const loader = document.getElementById('pageLoader');
    if (loader) loader.hidden = true;
    const restoreScrollTop = changed
      ? (!nextParamsStr ? (appState.pageScroll[id] || 0) : 0)
      : null;
    renderActivePage({ preserveScroll: !changed, restoreScrollTop });
    const age = Date.now() - (appState.pageDataAt[id] || 0);
    if (!paramsChanged && age < SWR_FRESH_MS) {
      scheduleNextPoll();
      return;
    }
    loadCurrentPage(false, { silent: true, preserveView: true }).then(() => scheduleNextPoll());
    return;
  }

  if (changed && main) main.scrollTop = 0;
  if (host && host.childElementCount > 0 && !needsParamFetch) {
    const loader = document.getElementById('pageLoader');
    if (loader) loader.hidden = true;
  }
  loadCurrentPage(true).then(() => scheduleNextPoll());
}

function buildCommandItems() {
  const grpSec = t('ui_cmd_grp_sections');
  const grpSni = t('ui_cmd_grp_sni');
  const grpUsr = t('ui_cmd_grp_users');
  const grpAct = t('ui_cmd_grp_actions');
  const dark = getResolvedTheme() === 'dark';

  const items = NAV_ITEMS.map((n) => ({
    group: grpSec,
    icon: n.icon,
    label: n.label(),
    keys: `${n.id} ${n.id === 'sni' ? 'sni proxy warp bypass ai gemini chatgpt claude прокси обход' : ''} ${n.id === 'network' ? 'tls cert ip ports dot doh сеть сертификат порты' : ''} ${n.id === 'logs' ? 'queries live feed selftest diagnostics журнал логи лента диагностика' : ''}`,
    go: () => navigate(n.id),
  }));

  items.push(
    { group: grpSec, icon: 'eye', label: t('ui_log_tab_feed'), hint: t('ui_nav_logs'), keys: 'live query feed queries dns stream logs лента запросов журнал онлайн', go: () => navigate('logs', { view: 'feed' }) },
    { group: grpSec, icon: 'key', label: t('ui_set_tab_access'), keys: 'settings access password tunnel ssh 2fa login доступ пароль вход', go: () => navigate('settings', { tab: 'access' }) },
    { group: grpSec, icon: 'arrow-down-to-line', label: t('ui_set_tab_updates'), keys: 'settings update github version branch pat token upgrade обновления', go: () => navigate('settings', { tab: 'updates' }) },
    { group: grpSec, icon: 'database', label: t('ui_set_tab_backups'), keys: 'settings backup restore archive бэкап копии восстановить', go: () => navigate('settings', { tab: 'backups' }) },
    { group: grpSec, icon: 'palette', label: t('ui_cmd_set_look'), keys: 'settings theme dark light accent appearance look тема оформление вид', go: () => navigate('settings', { tab: 'look' }) },
    { group: grpSec, icon: 'circle-info', label: t('ui_cmd_set_about'), keys: 'settings about version language ru en версия язык о программе', go: () => navigate('settings', { tab: 'about' }) },
    { group: grpSni, icon: 'plug-connection', label: t('ui_sni_cmd_label'), hint: t('ui_nav_sni'), keys: 'sni proxy services bypass ai warp прокси обход сервисы', go: () => navigate('sni') },
    { group: grpSni, icon: 'globe', label: t('ui_sni_geo_btn'), hint: 'SNI Proxy', keys: 'sni proxy gemini geo ip check region warp google проверка гео', go: () => navigate('sni', { action: 'geo' }) },
    { group: grpSni, icon: 'globe', label: t('ui_sni_pr_gemini'), hint: 'SNI Proxy', keys: 'sni proxy gemini google aistudio ai', go: () => navigate('sni', { preset: 'gemini' }) },
    { group: grpSni, icon: 'paper-plane', label: t('ui_sni_pr_openai'), hint: 'SNI Proxy', keys: 'sni proxy chatgpt openai gpt sora ai', go: () => navigate('sni', { preset: 'openai' }) },
    { group: grpSni, icon: 'shield-check', label: t('ui_sni_pr_claude'), hint: 'SNI Proxy', keys: 'sni proxy claude anthropic ai', go: () => navigate('sni', { preset: 'claude' }) },
    { group: grpSni, icon: 'code', label: t('ui_sni_pr_dev_ai'), hint: 'SNI Proxy', keys: 'sni proxy cursor copilot perplexity dev ai ide', go: () => navigate('sni', { preset: 'dev_ai' }) },
    { group: grpSni, icon: 'server', label: t('ui_sni_pr_dev_vendors'), hint: 'SNI Proxy', keys: 'sni proxy jetbrains docker github microsoft adobe dev vendors', go: () => navigate('sni', { preset: 'dev_vendors' }) },
    { group: grpSni, icon: 'display', label: t('ui_sni_pr_media_work'), hint: 'SNI Proxy', keys: 'sni proxy spotify notion figma deepl media work', go: () => navigate('sni', { preset: 'media_work' }) },
    { group: grpSni, icon: 'dice', label: t('ui_sni_pr_games'), hint: 'SNI Proxy', keys: 'sni proxy games brawl supercell epic riot blizzard xbox playstation', go: () => navigate('sni', { preset: 'games' }) },
    { group: grpSni, icon: 'play', label: t('ui_sni_pr_streaming'), hint: 'SNI Proxy', keys: 'sni proxy streaming netflix twitch hulu disney prime', go: () => navigate('sni', { preset: 'streaming' }) },
  );

  items.push({
    group: grpUsr,
    icon: 'shield-check',
    label: t('ui_cmd_admin_cockpit'),
    hint: 'Admin · DoT',
    keys: 'admin administrator root dot doh stats cockpit админ статистика',
    go: () => navigate('users', { user: '_admin_all' }),
  });

  (appState.usersSnap || []).forEach((u) => {
    if (!u) return;
    items.push({
      group: grpUsr,
      icon: 'person',
      label: String(u.name || u.slug || u.id || ''),
      hint: u.enabled === false ? t('ui_usr_state_paused') : (u.slug || ''),
      keys: `${u.name || ''} ${u.slug || ''} ${u.note || ''} ${u.id || ''} user stats cockpit`,
      go: () => navigate('users', { user: u.id }),
    });
  });

  items.push(
    { group: grpAct, icon: 'plus', label: t('ui_usr_btn_add'), hint: t('ui_nav_users'), keys: 'add create user dns новый пользователь добавить', go: () => navigate('users', { action: 'add' }) },
    { group: grpAct, icon: 'magnifier', label: t('ui_flt_test_title'), hint: t('ui_nav_filters'), keys: 'test check domain filter проверка домена фильтр', go: () => navigate('filters', { action: 'test' }) },
    { group: grpAct, icon: 'clock', label: t('ui_ups_btn_measure'), hint: t('ui_nav_upstreams'), keys: 'benchmark latency rtt upstream measure ping замер апстрим скорость', go: () => navigate('upstreams', { action: 'measure' }) },
    { group: grpAct, icon: 'globe', label: t('ui_sni_geo_btn'), hint: 'SNI Proxy', keys: 'gemini geo ip check sni warp region проверка гео', go: () => navigate('sni', { action: 'geo' }) },
    { group: grpAct, icon: 'eye', label: t('ui_log_tab_feed'), hint: t('ui_nav_logs'), keys: 'live query feed stream dns лента запросов', go: () => navigate('logs', { view: 'feed' }) },
    { group: grpAct, icon: 'arrow-rotate-right', label: t('ui_flt_btn_sync_now'), hint: t('ui_nav_filters'), keys: 'sync update filter blocklist adguard обновить списки', go: () => navigate('filters', { action: 'sync' }) },
    { group: grpAct, icon: 'stethoscope', label: t('ui_chk_quick'), hint: t('ui_log_tab_diag'), keys: 'selftest check diagnostic проверка диагностика', go: () => navigate('logs', { view: 'diag' }) },
    { group: grpAct, icon: 'palette', label: t('ui_lk_title'), keys: 'theme dark light accent appearance drawer тема оформление', go: () => openAppearanceDrawer() },
    { group: grpAct, icon: dark ? 'sun' : 'moon', label: dark ? t('ui_lk_light') : t('ui_lk_dark'), keys: 'theme dark light тема светлая темная', go: () => setLook({ theme: dark ? 'light' : 'dark' }) },
    { group: grpAct, icon: 'globe', label: getLang() === 'ru' ? 'Switch to English' : 'Переключить на русский', keys: 'lang language ru en язык', go: () => setLang(getLang() === 'ru' ? 'en' : 'ru') },
  );

  return items;
}

// ── Bootstrap ───────────────────────────────────────────────────────────
async function start() {
  applyLookToDom();
  await initI18n();
  api.onMutation(() => {
    appState.pageDataAt = {};
  });

  const loaderText = document.getElementById('pageLoaderText');
  if (loaderText) loaderText.textContent = t('ui_loading');

  onLangChange(() => {
    const lt = document.getElementById('pageLoaderText');
    if (lt) lt.textContent = t('ui_loading');
    const curData = appState.pageData[appState.page];
    appState.pageData = curData ? { [appState.page]: curData } : {};
    appState.pageDataAt = {};
    appState.pageDataSig = {};
    document.querySelectorAll('section[data-page]').forEach((sec) => {
      const pid = sec.dataset.page;
      if (!pid || pid === appState.page) return;
      const mod = LOADED_PAGES[pid];
      if (mod && typeof mod.unmount === 'function') {
        try { mod.unmount(sec); } catch (err) { /* ignore unmount error */ }
      }
      sec.innerHTML = '';
    });
    if (LOADED_PAGES.overview && typeof LOADED_PAGES.overview.invalidateCache === 'function') {
      LOADED_PAGES.overview.invalidateCache();
    }
    renderShell();
    renderActivePage();
    if (appState.page !== 'overview') {
      refreshOverviewSnap().then(() => renderShell());
    }
    loadCurrentPage(true).then(() => scheduleNextPoll());
  });

  onLookChange(() => {
    renderShell();
    renderActivePage();
  });

  let resizeTimer = null;
  const layoutTier = () => (window.innerWidth <= 700 ? 0 : (window.innerWidth <= 1024 ? 1 : (window.innerWidth <= 1260 ? 2 : 3)));
  let lastTier = layoutTier();
  window.addEventListener('resize', () => {
    applyLookToDom();
    renderShell();
    const nowTier = layoutTier();
    if (nowTier !== lastTier) {
      lastTier = nowTier;
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => renderActivePage(), 80);
    }
  });

  window.addEventListener('hashchange', () => syncRouteFromHash());
  if (tg.inside) {
    tg.onBackButton(handleTgBackPress);
    const layersHost = document.getElementById('layers');
    if (layersHost && typeof MutationObserver === 'function') {
      const mo = new MutationObserver(() => syncTgBackButton());
      mo.observe(layersHost, { childList: true });
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !hasOpenModal() && !api.isBusy()) {
      loadCurrentPage(false, { silent: true, preserveView: true });
    }
  });

  document.addEventListener('keydown', (ev) => {
    if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'k') {
      ev.preventDefault();
      openCommandPalette(buildCommandItems);
      return;
    }
    if (
      ev.key === '/'
      && !ev.metaKey
      && !ev.ctrlKey
      && !ev.altKey
      && !ev.isComposing
      && !ev.defaultPrevented
      && !hasOpenModal()
      && !appState.moreOpen
      && !isEditableElement(document.activeElement)
    ) {
      if (focusActivePageSearch()) {
        ev.preventDefault();
      }
      return;
    }
    if (ev.key === 'Escape') {
      if (appState.moreOpen) {
        closeMoreSheet();
        renderMobileTabs(getNavMode());
        return;
      }
      closeTopLayer();
    }
  });

  // Load auth methods & server appearance in background without blocking initial route render.
  // Skip duplicate /api/overview fetch when initial route is already #overview.
  api.getQuiet('/auth/methods').then((res) => {
    if (res && res.data) {
      appState.authMethods = res.data;
      renderShell();
    }
  });
  loadServerAppearance();
  setTimeout(() => { refreshUpdateBadge(); }, 1200);
  const initialRoute = parseLocationHash();
  if (initialRoute.id !== 'overview') {
    refreshOverviewSnap().then(() => renderShell());
  }

  syncRouteFromHash(true);
}

start();
