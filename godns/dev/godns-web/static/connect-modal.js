// Kaskad K-3 style centered "Connect" popup modal for goDNS Pro.
// Single fixed-frame 248x248 QR card on the right, structured step-by-step instructions on the left,
// 2-tab mode switch (Auto Profile | Manual DoH/DoT), platform + router dropdown selector,
// Esc layered dismissal, and zero scroll/focus/width jitter across every switch.

import { t } from './i18n.js';
import { ROOT_PATH } from './api.js';
import {
  el, ic, icSvg, icon, U, toast, copyText, openDialog, avatarStyle, initials,
} from './ui.js';
import {
  PLATFORMS, ROUTERS, isRouterPlatform, routerMeta,
  detectInitialPlatform, buildGuideModel,
} from './connect-guides.js';

let rememberedMode = 'auto';
let rememberedPlatform = '';
let rememberedRouter = 'keenetic';
let rememberedBrowser = 'chrome';

const CONNECT_CACHE = new Map(); // userId -> { ts, conn, listData }
const CONNECT_CACHE_TTL = 60000;
const CONNECT_INFLIGHT = new Map(); // userId -> Promise

function normalizeCacheUid(rawId) {
  const s = String(rawId || '_admin').trim();
  return (s === '_admin_all' || !s) ? '_admin' : s;
}

function readConnectCache(userId) {
  const key = normalizeCacheUid(userId);
  const hit = CONNECT_CACHE.get(key);
  if (!hit) return null;
  if ((Date.now() - hit.ts) >= CONNECT_CACHE_TTL) {
    CONNECT_CACHE.delete(key);
    return null;
  }
  return hit;
}

function writeConnectCache(userId, conn, listData) {
  const key = normalizeCacheUid(userId);
  if (!conn) return;
  CONNECT_CACHE.set(key, { ts: Date.now(), conn, listData: listData || null });
}

export function invalidateConnectCache(userId = '') {
  if (!userId) {
    CONNECT_CACHE.clear();
    return;
  }
  const key = normalizeCacheUid(userId);
  CONNECT_CACHE.delete(key);
  if (String(userId) !== key) CONNECT_CACHE.delete(String(userId));
}

async function fetchConnectBundle(ctx, userId, opts = {}) {
  const key = normalizeCacheUid(userId);
  const isAdmin = key === '_admin' || Boolean(opts.isAdmin);
  if (CONNECT_INFLIGHT.has(key)) {
    return CONNECT_INFLIGHT.get(key);
  }
  const reqPromise = (async () => {
    let listData = opts.listData || null;
    if (!listData && ctx && ctx.api) {
      const uRes = await ctx.api.getQuiet('/users');
      if (uRes && uRes.data) listData = uRes.data;
    }
    let conn = null;
    if (ctx && ctx.api) {
      try {
        const cRes = await ctx.api.get(`/users/connect?id=${encodeURIComponent(key)}`);
        conn = (cRes && cRes.data) || {};
      } catch (err) {
        if (isAdmin) {
          const [c0, qr0] = await Promise.all([
            ctx.api.getQuiet('/connect'),
            ctx.api.getQuiet('/connect/qr'),
          ]);
          const cd = (c0 && c0.data) || {};
          const qd = (qr0 && qr0.data) || {};
          conn = {
            id: '_admin',
            name: t('ui_usr_admin_title'),
            doh_url: cd.doh_url || (listData && listData.admin && listData.admin.doh_url) || '',
            doh_qr_svg: qd.doh_qr_svg || (qd.ios && qd.ios.svg) || '',
            dot_host: cd.dot_enabled ? (cd.dot_addr || '') : '',
            dot_enabled: Boolean(cd.dot_enabled),
            android: qd.android || {},
            ios: qd.ios || {},
          };
        } else {
          throw err;
        }
      }
    }
    if (conn) writeConnectCache(key, conn, listData);
    return { conn, listData };
  })().finally(() => {
    CONNECT_INFLIGHT.delete(key);
  });
  CONNECT_INFLIGHT.set(key, reqPromise);
  return reqPromise;
}

export function prefetchConnectData(ctx, userId = '_admin', opts = {}) {
  if (!ctx || !ctx.api) return Promise.resolve(null);
  const key = normalizeCacheUid(userId);
  const cached = readConnectCache(key);
  if (cached) return Promise.resolve(cached);
  return fetchConnectBundle(ctx, key, opts).catch(() => null);
}

function resolveDownloadUrl(rawUrl) {
  const u = String(rawUrl || '').trim().replace(/^\.\//, '');
  if (!u) return '';
  if (/^https?:\/\//i.test(u)) return u;
  if (u.startsWith('/')) {
    if (ROOT_PATH && !u.startsWith(`${ROOT_PATH}/`)) return ROOT_PATH + u;
    return u;
  }
  return `${ROOT_PATH}/${u}`;
}

function triggerTextDownload(filename, text) {
  if (typeof Blob === 'undefined' || typeof URL === 'undefined') return;
  const blob = new Blob([String(text || '')], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function sanitizeQrSvg(svgRaw) {
  const s = String(svgRaw || '').trim();
  const startIdx = s.indexOf('<svg');
  const endIdx = s.lastIndexOf('</svg>');
  if (startIdx === -1 || endIdx <= startIdx || typeof DOMParser === 'undefined') return null;
  try {
    const doc = new DOMParser().parseFromString(s.slice(startIdx, endIdx + 6), 'image/svg+xml');
    const root = doc && doc.documentElement;
    if (!root || root.tagName.toLowerCase() !== 'svg' || doc.querySelector('parsererror')) return null;
    const SAFE_TAGS = new Set(['svg', 'g', 'defs', 'rect', 'path', 'use', 'title', 'desc']);
    const SAFE_ATTRS = new Set([
      'viewbox', 'width', 'height', 'x', 'y', 'd', 'fill', 'stroke', 'id',
      'href', 'xlink:href', 'transform', 'shape-rendering', 'xmlns', 'xmlns:xlink',
    ]);
    const NS = 'http://www.w3.org/2000/svg';
    const remap = (v) => {
      const lc = String(v || '').trim().toLowerCase();
      if (lc === '#ffffff' || lc === '#fff' || lc === 'white') return '#ffffff';
      if (lc === '#000000' || lc === '#000' || lc === 'black') return '#111111';
      return v;
    };
    const cloneSafe = (node) => {
      const tag = node.localName ? node.localName.toLowerCase() : '';
      if (!SAFE_TAGS.has(tag)) return null;
      const out = document.createElementNS(NS, tag);
      Array.from(node.attributes || []).forEach((attr) => {
        const nm = attr.name.toLowerCase();
        if (!SAFE_ATTRS.has(nm)) return;
        let val = attr.value;
        if ((nm === 'href' || nm === 'xlink:href') && !val.startsWith('#')) return;
        if (nm === 'fill' || nm === 'stroke') val = remap(val);
        out.setAttribute(attr.name, val);
      });
      Array.from(node.childNodes || []).forEach((ch) => {
        if (ch.nodeType === 1) {
          const sub = cloneSafe(ch);
          if (sub) out.append(sub);
        }
      });
      return out;
    };
    const clean = cloneSafe(root);
    if (!clean) return null;
    clean.removeAttribute('width');
    clean.removeAttribute('height');
    clean.setAttribute('aria-hidden', 'true');
    return clean;
  } catch (e) {
    return null;
  }
}

function filterModeChip(mode) {
  if (mode === 'on') return U.chip(t('ui_usr_flt_on'), 'success', { tiny: true });
  if (mode === 'off') return U.chip(t('ui_usr_flt_off'), 'warning', { tiny: true });
  return U.chip(t('ui_usr_flt_global'), 'accent', { tiny: true });
}

function buildStableCopyBtn(value, label, kind = 'secondary', opts = {}) {
  const isPrimary = kind === 'primary';
  const btnCls = `gs-kbtn${isPrimary ? ' gs-kbtn--primary' : ' gs-kbtn--sec'}${opts.compact ? ' gs-kbtn--sm' : ''}`;
  const iconNode = icon(opts.icon || 'copy', opts.compact ? 14 : 15);
  const labelSpan = el('span', { class: 'gs-kbtn__t', text: label });
  const btn = el('button', {
    type: 'button',
    class: btnCls,
    title: label,
    'data-gk': opts.gk || null,
  }, iconNode, labelSpan);

  let timer = null;
  btn.addEventListener('click', async (ev) => {
    ev.stopPropagation();
    const ok = await copyText(value, { quiet: true });
    if (!ok) return;
    btn.classList.add('is-done');
    iconNode.innerHTML = icSvg('check');
    labelSpan.textContent = t('ui_cm_cta_copied');
    clearTimeout(timer);
    timer = setTimeout(() => {
      btn.classList.remove('is-done');
      iconNode.innerHTML = icSvg(opts.icon || 'copy');
      labelSpan.textContent = label;
    }, 1500);
  });
  return btn;
}

export async function openConnectModal(userOrId, preloadedConn, ctx, opts = {}) {
  const userId = typeof userOrId === 'string'
    ? userOrId
    : String((userOrId && userOrId.id) || '_admin');
  const cacheKey = normalizeCacheUid(userId);
  const isAdmin = cacheKey === '_admin' || Boolean(opts.isAdmin);
  let userObj = (typeof userOrId === 'object' && userOrId) ? userOrId : (opts.userObj || null);
  const cachedHit = !preloadedConn ? readConnectCache(cacheKey) : null;
  let listData = opts.listData || (cachedHit && cachedHit.listData) || null;
  let connData = preloadedConn || (cachedHit && cachedHit.conn) || null;
  if (preloadedConn) {
    writeConnectCache(cacheKey, preloadedConn, listData);
  }
  if (!isAdmin && !userObj && listData && Array.isArray(listData.users)) {
    userObj = listData.users.find((u) => u.id === userId) || null;
  }

  let mode = rememberedMode || 'auto';
  let platform = rememberedPlatform || detectInitialPlatform();
  let routerId = isRouterPlatform(platform) ? platform : (rememberedRouter || 'keenetic');
  let browserId = rememberedBrowser || 'chrome';
  let routerMenuOpen = false;
  let activeQrId = '';
  let lastRenderedTab = '';
  let alive = true;

  const initTitle = isAdmin ? t('ui_usr_admin_title') : ((userObj && userObj.name) || t('ui_loading'));
  const initSub = isAdmin ? t('ui_usr_admin_sub') : ((userObj && userObj.path) ? `/${userObj.path}` : '');

  const dlg = openDialog({
    size: 'min(1040px, calc(100vw - 32px))',
    title: initTitle,
    sub: initSub,
    icon: isAdmin ? 'shield-check' : 'qr-code',
    onClose: () => {
      alive = false;
      detachGlobalListeners();
    },
  });

  dlg.box.classList.add('gs-dlg');
  dlg.el.classList.add('gs-dlg-bd');

  const root = el('div', { class: 'gs' });
  dlg.body.append(root);

  const onKeyCapture = (ev) => {
    if (!alive) return;
    if (ev.key === 'Escape' && routerMenuOpen) {
      ev.preventDefault();
      ev.stopPropagation();
      routerMenuOpen = false;
      renderModalBody();
      const rtBtn = dlg.box.querySelector('[data-gk="plat:router"]');
      if (rtBtn && typeof rtBtn.focus === 'function') rtBtn.focus({ preventScroll: true });
    }
  };

  const onDocClick = (ev) => {
    if (!alive || !routerMenuOpen) return;
    const target = ev.target;
    if (target && target.closest && target.closest('.gs-rtw')) return;
    routerMenuOpen = false;
    renderModalBody();
  };

  function detachGlobalListeners() {
    if (typeof document !== 'undefined') {
      document.removeEventListener('keydown', onKeyCapture, true);
      document.removeEventListener('click', onDocClick, true);
    }
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('keydown', onKeyCapture, true);
    document.addEventListener('click', onDocClick, true);
  }

  const headEl = dlg.box.querySelector('.gx-sheet__head');
  const paintHeader = () => {
    if (!headEl || !alive) return;
    const ov = (ctx && ctx.overview) || {};
    const displayName = isAdmin
      ? t('ui_usr_admin_title')
      : ((userObj && userObj.name) || (connData && connData.name) || userId);
    const subText = isAdmin
      ? ((listData && listData.domain) || ov.domain || t('ui_usr_admin_sub'))
      : (`/${(userObj && userObj.path) || (userObj && userObj.slug ? `dns/${userObj.slug}` : '')}`);
    const enabled = isAdmin
      ? true
      : (userObj ? userObj.enabled !== false : (connData ? connData.enabled !== false : true));

    headEl.innerHTML = '';
    headEl.append(
      isAdmin
        ? el('span', { class: 'gx-sheet__ic', html: ic('shield-check', 18) })
        : el('span', { class: 'gx-uav gx-uav--lg', style: avatarStyle(displayName), text: initials(displayName) }),
      el('div', { class: 'gx-sheet__tt' },
        el('div', { class: 'gs-headrow' },
          el('h2', { class: 'gx-sheet__title', text: displayName }),
          isAdmin
            ? U.chip(t('ui_usr_admin_badge'), 'accent', { tiny: true })
            : U.chip(enabled ? t('ui_usr_state_active') : t('ui_usr_state_paused'), enabled ? 'success' : 'warning', { tiny: true }),
          !isAdmin && userObj ? filterModeChip(userObj.filter_mode) : null),
        subText && subText !== '/' ? el('div', { class: 'gx-sheet__sub gx-mono', text: subText }) : null),
      el('div', { class: 'gs-headacts' },
        typeof opts.onManage === 'function' ? U.btn(
          isAdmin ? t('ui_cm_stats_btn') : t('ui_cm_manage_btn'),
          'tertiary',
          () => {
            dlg.close();
            opts.onManage();
          },
          { icon: isAdmin ? 'chart-column' : 'sliders' },
        ) : null,
        el('button', {
          type: 'button',
          class: 'gx-close',
          'aria-label': t('ui_dlg_close'),
          html: ic('xmark', 16),
          onclick: () => dlg.close(),
        })),
    );
  };

  paintHeader();
  const hasInstantConn = Boolean(connData);
  if (!hasInstantConn) {
    root.append(el('div', { class: 'gx-loader' }, el('span', { class: 'gx-spin' }), el('span', { text: t('ui_loading') })));
  }

  function renderStep(step, idx) {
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

    if (step.file) {
      const f = step.file;
      let actionEl = null;
      if (f.href) {
        actionEl = el('a', {
          class: 'ga-btn ga-btn--primary ga-btn--sm ga-btn--wi',
          href: f.href,
          target: '_blank',
          rel: 'noopener noreferrer',
        }, icon('arrow-down-to-line', 14), f.label);
      } else if (f.downloadText) {
        actionEl = U.btn(f.label, 'primary', () => triggerTextDownload(f.downloadName || f.name, f.downloadText), { icon: 'arrow-down-to-line' });
      }
      body.append(el('div', { class: 'gs-file' },
        el('span', { class: 'gs-file__ic', html: ic('file-text', 18) }),
        el('div', { class: 'gs-file__tx' },
          el('b', { text: f.name }),
          f.desc ? el('span', { text: f.desc }) : null),
        actionEl));
    }

    if (Array.isArray(step.fields) && step.fields.length) {
      const dl = el('dl', { class: 'gs-fields' });
      step.fields.forEach((fld, fi) => {
        dl.append(el('div', { class: 'gs-field' },
          el('dt', { text: fld.k }),
          el('dd', {},
            el('span', { class: `gs-field__v${fld.mono ? ' gx-mono' : ''}`, text: fld.v, title: fld.v }),
            buildStableCopyBtn(fld.copyValue || fld.v, t('ui_ov_copy'), 'secondary', { compact: true, gk: `fld:${idx}:${fi}` }))));
      });
      body.append(dl);
    }

    if (step.code && step.code.text) {
      const codePre = el('pre', { class: 'gs-code__pre', text: step.code.text });
      body.append(el('div', { class: 'gs-code' },
        el('div', { class: 'gs-code__h' },
          el('span', { text: step.code.title || 'CLI' }),
          buildStableCopyBtn(step.code.text, t('ui_ov_copy'), 'secondary', { compact: true, gk: `code:${idx}` })),
        codePre));
    }

    if (step.note) {
      body.append(el('p', { class: 'gs-step__note', text: step.note }));
    }

    if (body.childNodes.length) li.append(body);
    return li;
  }

  function renderModalBody() {
    if (!alive || !connData) return;

    const activeGk = (document.activeElement && dlg.box.contains(document.activeElement))
      ? document.activeElement.getAttribute('data-gk')
      : null;
    const prevCols = root.querySelector('.gs-cols');
    const tabKey = `${mode}:${platform}`;
    const sameTab = tabKey === lastRenderedTab;
    const savedColsScroll = (sameTab && prevCols) ? (prevCols.scrollTop || 0) : 0;
    const savedScrollTop = sameTab ? (dlg.body.scrollTop || 0) : 0;
    lastRenderedTab = tabKey;

    const ov = (ctx && ctx.overview) || {};
    const ios = connData.ios || {};
    const profileHref = resolveDownloadUrl(connData.profile_url || ios.download_url || ios.url || '');
    const vm = buildGuideModel(platform, mode, connData, {
      isAdmin,
      dohPort: connData.doh_port || (listData && listData.doh_port) || ov.doh_port || '443',
      dotEnabled: connData.dot_enabled !== undefined ? connData.dot_enabled : Boolean(listData ? listData.dot_enabled : ov.dot_enabled),
      dotPort: connData.dot_port || (listData && listData.dot_port) || ov.dot_port || '853',
      adminDotAddr: (listData && listData.admin && listData.admin.dot_addr) || ov.dot_addr || '',
      slug: (userObj && userObj.slug) || (isAdmin ? 'admin' : userId),
      profileHref,
      browserId,
    });

    if (!vm.qrOptions.some((q) => q.id === activeQrId)) {
      activeQrId = vm.defaultQrId;
    }

    // 1. Top 2-Tab Mode Bar (.gs-ktab)
    const modeBar = el('div', { class: 'gs-ktab', role: 'tablist', 'aria-label': t('ui_usr_tab_connect') },
      el('button', {
        type: 'button',
        role: 'tab',
        'aria-selected': String(mode === 'auto'),
        'data-gk': 'mode:auto',
        onclick: () => {
          if (mode === 'auto') return;
          mode = 'auto';
          rememberedMode = mode;
          activeQrId = '';
          renderModalBody();
        },
      },
      el('span', { class: 'gs-ktab__ic', html: ic('qr-code', 17) }),
      el('span', { class: 'gs-ktab__b' },
        el('b', {}, el('span', { text: t('ui_cm_tab_auto') }), U.chip(t('ui_cm_rec'), 'success', { tiny: true, nodot: true })),
        el('span', { text: t('ui_cm_tab_auto_d') }))),
      el('button', {
        type: 'button',
        role: 'tab',
        'aria-selected': String(mode === 'manual'),
        'data-gk': 'mode:manual',
        onclick: () => {
          if (mode === 'manual') return;
          mode = 'manual';
          rememberedMode = mode;
          activeQrId = '';
          renderModalBody();
        },
      },
      el('span', { class: 'gs-ktab__ic', html: ic('sliders', 17) }),
      el('span', { class: 'gs-ktab__b' },
        el('b', {}, el('span', { text: t('ui_cm_tab_manual') })),
        el('span', { text: t('ui_cm_tab_manual_d') }))));

    // 2. Platform Selector Bar (.gs-sel) + Router Dropdown
    const isRouterOn = isRouterPlatform(platform);
    const activeRouterMeta = routerMeta(routerId);
    const platChips = el('div', { class: 'gs-chips', role: 'group', 'aria-label': t('ui_cm_platform') });

    PLATFORMS.forEach((p) => {
      const on = platform === p.id;
      platChips.append(el('button', {
        type: 'button',
        class: `gs-chip${on ? ' is-on' : ''}`,
        'aria-pressed': String(on),
        'data-gk': `plat:${p.id}`,
        text: t(p.labelKey),
        onclick: () => {
          if (platform === p.id && !routerMenuOpen) return;
          platform = p.id;
          rememberedPlatform = platform;
          routerMenuOpen = false;
          activeQrId = '';
          renderModalBody();
        },
      }));
    });

    const routerBtn = el('button', {
      type: 'button',
      class: `gs-chip${isRouterOn ? ' is-on' : ''}`,
      'aria-haspopup': 'menu',
      'aria-expanded': String(routerMenuOpen),
      'data-gk': 'plat:router',
      onclick: (ev) => {
        ev.stopPropagation();
        routerMenuOpen = !routerMenuOpen;
        renderModalBody();
      },
    },
    el('span', { text: isRouterOn ? t('ui_cm_plat_router_sel', activeRouterMeta.short) : t('ui_cm_plat_router') }),
    icon('chevron-down', 12));

    const routerWrap = el('span', { class: 'gs-rtw' }, routerBtn);
    if (routerMenuOpen) {
      const menu = el('div', { class: 'gs-menu', role: 'menu' },
        ROUTERS.map((rt) => el('button', {
          type: 'button',
          role: 'menuitemradio',
          'aria-checked': String(platform === rt.id),
          class: `gs-menu__i${platform === rt.id ? ' is-on' : ''}`,
          'data-gk': `rt:${rt.id}`,
          text: rt.label,
          onclick: (ev) => {
            ev.stopPropagation();
            routerId = rt.id;
            rememberedRouter = rt.id;
            platform = rt.id;
            rememberedPlatform = rt.id;
            routerMenuOpen = false;
            activeQrId = '';
            renderModalBody();
          },
        })));
      routerWrap.append(menu);
    }
    platChips.append(routerWrap);

    const selRow = el('div', { class: 'gs-sel' },
      el('div', { class: 'gs-sel__row' },
        el('span', { class: 'gs-sel__l', text: t('ui_cm_platform') }),
        platChips));

    // 3. Left Column: Sub-Chips + Banner + Structured Steps + Collapsible Extra CLI + Collapsible Undo
    const leftCol = el('div', { class: 'gs-col gs-col--l' });
    if (vm.subChips && Array.isArray(vm.subChips.items) && vm.subChips.items.length) {
      const subBar = el('div', { class: 'gs-subchips', role: 'group', 'aria-label': vm.subChips.label || '' },
        vm.subChips.items.map((item) => {
          const on = item.id === vm.subChips.activeId;
          return el('button', {
            type: 'button',
            class: `gs-subchip${on ? ' is-on' : ''}`,
            'aria-pressed': String(on),
            'data-gk': `br:${item.id}`,
            text: item.label,
            onclick: () => {
              if (browserId === item.id) return;
              browserId = item.id;
              rememberedBrowser = browserId;
              activeQrId = '';
              renderModalBody();
            },
          });
        }));
      leftCol.append(subBar);
    }
    if (vm.banner) {
      leftCol.append(U.al(vm.banner.tone || 'accent', vm.banner.title, vm.banner.text));
    }
    if (vm.steps.length) {
      const ol = el('ol', { class: 'gs-steps-list' }, vm.steps.map((s, i) => renderStep(s, i)));
      leftCol.append(ol);
    }
    if (vm.extraDetails && vm.extraDetails.code && vm.extraDetails.code.text) {
      leftCol.append(el('details', { class: 'gs-undo gs-cli' },
        el('summary', { class: 'gs-undo__sum' },
          icon('chevron-right', 13, 'gs-undo__chev'),
          el('span', { text: vm.extraDetails.title })),
        el('div', { class: 'gs-cli__body' },
          el('div', { class: 'gs-code' },
            el('div', { class: 'gs-code__h' },
              el('span', { text: vm.extraDetails.code.title || 'CLI' }),
              buildStableCopyBtn(vm.extraDetails.code.text, t('ui_ov_copy'), 'secondary', { compact: true, gk: 'code:extra' })),
            el('pre', { class: 'gs-code__pre', text: vm.extraDetails.code.text })))));
    }
    if (vm.undo && Array.isArray(vm.undo.items) && vm.undo.items.length) {
      leftCol.append(el('details', { class: 'gs-undo' },
        el('summary', { class: 'gs-undo__sum' },
          icon('chevron-right', 13, 'gs-undo__chev'),
          el('span', { text: vm.undo.title })),
        el('div', { class: 'gs-undo__body' },
          vm.undo.items.map((line) => el('div', { text: line })))));
    }

    // 4. Right Column: Single Fixed-Frame 248x248 QR Card + Fixed-Height Action Buttons
    const qrFrame = el('div', { class: 'gs-qr__frame' });
    const qrCap = el('p', { class: 'gs-qrcap', text: '' });
    const qrTabBtns = [];

    const paintQrSlot = (qrId) => {
      activeQrId = qrId;
      const cur = vm.qrOptions.find((q) => q.id === qrId) || vm.qrOptions[0] || null;
      qrFrame.innerHTML = '';
      if (cur && cur.svg) {
        const cleanSvg = sanitizeQrSvg(cur.svg);
        if (cleanSvg) {
          qrFrame.append(cleanSvg);
        } else {
          qrFrame.append(el('div', { class: 'gs-qr__empty', text: t('ui_cm_qr_empty') }));
        }
        qrCap.textContent = cur.caption || '';
      } else {
        qrFrame.append(el('div', { class: 'gs-qr__empty', text: t('ui_cm_qr_empty') }));
        qrCap.textContent = t('ui_cm_qr_empty');
      }
      qrTabBtns.forEach(({ id, btn }) => {
        btn.setAttribute('aria-pressed', String(cur && id === cur.id));
      });
    };

    let qrTabsRow = null;
    if (vm.qrOptions.length > 1) {
      qrTabsRow = el('div', { class: 'gs-qrtabs', role: 'group' });
      vm.qrOptions.forEach((opt) => {
        const b = el('button', {
          type: 'button',
          class: 'gs-qrtab',
          'aria-pressed': String(opt.id === activeQrId),
          'data-gk': `qr:${opt.id}`,
          text: opt.label,
          onclick: () => paintQrSlot(opt.id),
        });
        qrTabBtns.push({ id: opt.id, btn: b });
        qrTabsRow.append(b);
      });
    }
    paintQrSlot(activeQrId);

    const keyBtns = el('div', { class: 'gs-keybtns' });
    vm.actions.forEach((act) => {
      if (act.href) {
        keyBtns.append(el('a', {
          class: `gs-kbtn${act.kind === 'primary' ? ' gs-kbtn--primary' : ' gs-kbtn--sec'}`,
          href: act.href,
          target: '_blank',
          rel: 'noopener noreferrer',
          title: act.label,
          'data-gk': `act:${act.id}`,
        }, icon(act.icon || 'arrow-down-to-line', 15), el('span', { class: 'gs-kbtn__t', text: act.label })));
      } else if (act.downloadText) {
        keyBtns.append(el('button', {
          type: 'button',
          class: `gs-kbtn${act.kind === 'primary' ? ' gs-kbtn--primary' : ' gs-kbtn--sec'}`,
          title: act.label,
          'data-gk': `act:${act.id}`,
          onclick: () => triggerTextDownload(act.downloadName || 'godns.rsc', act.downloadText),
        }, icon(act.icon || 'arrow-down-to-line', 15), el('span', { class: 'gs-kbtn__t', text: act.label })));
      } else if (act.copyValue) {
        keyBtns.append(buildStableCopyBtn(act.copyValue, act.label, act.kind, { icon: act.icon || 'copy', gk: `act:${act.id}` }));
      }
    });

    const rightCol = el('div', { class: 'gs-col gs-col--r' },
      el('div', { class: 'gs-key' },
        qrTabsRow,
        qrFrame,
        qrCap,
        keyBtns));

    const cols = el('div', { class: 'gs-cols' }, leftCol, rightCol);

    root.textContent = '';
    root.append(modeBar, selRow, el('hr', { class: 'gs-sep' }), cols);

    if (cols.scrollTop !== savedColsScroll) {
      cols.scrollTop = savedColsScroll;
    }
    if (dlg.body.scrollTop !== savedScrollTop) {
      dlg.body.scrollTop = savedScrollTop;
    }
    if (activeGk) {
      const target = dlg.box.querySelector(`[data-gk="${activeGk.replace(/"/g, '\\"')}"]`);
      if (target && typeof target.focus === 'function') {
        try { target.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
      }
    }
  }

  // Render immediately from CONNECT_CACHE / preloadedConn (0ms spinner flash), or fetch on cache miss
  if (hasInstantConn) {
    renderModalBody();
    return dlg;
  }

  try {
    const bundle = await fetchConnectBundle(ctx, cacheKey, { isAdmin, listData });
    if (bundle && bundle.listData) listData = bundle.listData;
    if (bundle && bundle.conn) connData = bundle.conn;
    if (!isAdmin && listData && Array.isArray(listData.users)) {
      userObj = listData.users.find((u) => u.id === userId) || userObj;
    }
    if (!alive) return dlg;
    paintHeader();
    renderModalBody();
  } catch (err) {
    if (!alive) return dlg;
    root.textContent = '';
    root.append(U.al('danger', (err && err.message) || t('ui_err_offline'), ''));
  }

  return dlg;
}
