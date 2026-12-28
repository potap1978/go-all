// Personal DNS Users (/dns/<secret>) & Root Admin connection page for goDNS Pro v1.1.0.
// Implements the pinned Primary Admin Resolver card, searchable/sortable personal users list
// with 24h SVG sparklines, Add User drawer with 🎲 generator, and full User Detail / Connect
// drawer (DoH URL + QR, iOS/macOS .mobileconfig with honest non-443 port warning, wildcard DoT,
// Router/OS/Browser/Android setup tabs, 1h/24h/7d/total stats, pause/resume, rotate, and delete).

import { t } from '../i18n.js';
import { ROOT_PATH } from '../api.js';
import {
  el, ic, icon, U, toast, openSheet, typedConfirm,
  fmtNum, fmtAgo, humanDate, avatarStyle, initials, randomSecret,
} from '../ui.js';

let searchQuery = '';
let statusFilter = 'all'; // 'all' | 'active' | 'paused'
let sortBy = 'queries_24h'; // 'queries_24h' | 'blocked_24h' | 'last_seen' | 'name'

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

function resolveDownloadUrl(rawUrl) {
  const u = String(rawUrl || '').trim().replace(/^\.\//, '');
  if (!u) return '';
  if (/^https?:\/\//i.test(u)) return u;
  if (u.startsWith('/')) {
    if (ROOT_PATH && !u.startsWith(ROOT_PATH + '/')) return ROOT_PATH + u;
    return u;
  }
  return `${ROOT_PATH}/${u}`;
}

function scrubHashParams(ctx) {
  if (!location.hash.includes('?')) return;
  const base = location.hash.split('?')[0];
  history.replaceState(null, '', location.pathname + location.search + base);
  if (ctx && ctx.params) {
    ['action', 'user'].forEach((k) => ctx.params.delete(k));
  }
}

// ── Add User Drawer ─────────────────────────────────────────────────────
export function openAddUserDrawer(ctx, onCreated = null) {
  let filterMode = 'global';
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

  nameInp.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      submit();
    }
  });

  sh.body.append(
    el('div', { class: 'gx-plain' },
      errSlot,
      U.field(t('ui_usr_field_name'), nameInp, { hint: t('ui_usr_field_name_h') }),
      el('div', { class: 'gx-field' },
        el('span', { class: 'gx-field__l', text: t('ui_usr_field_filter') }),
        modeWrap),
      U.field(t('ui_usr_field_note'), noteInp, { opt: t('ui_field_optional') }),
      U.field(t('ui_usr_field_token'), tokenInp, {
        opt: t('ui_field_optional'),
        hint: t('ui_usr_field_token_h'),
        btns: [diceBtn, clearBtn],
      })),
  );

  sh.setFoot([
    U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => sh.close(), { md: true }),
    U.btn(t('ui_usr_btn_create'), 'primary', submit, { icon: 'check', md: true, ml: true }),
  ]);
  setTimeout(() => nameInp.focus(), 40);
}

// ── User Detail & Connect Drawer (Personal User or Root _admin) ─────────
export async function openConnectDrawer(ctx, userId, meta = {}) {
  const isAdmin = userId === '_admin' || Boolean(meta.isAdmin);
  let activeTab = meta.tab || 'connect'; // 'connect' | 'stats' | 'manage'
  let instrTab = 'routers'; // 'routers' | 'os' | 'browsers' | 'android'
  let listData = meta.listData || null;
  let userObj = meta.userObj || null;
  let connData = null;
  const snippetCache = {};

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
    try {
      const cRes = await ctx.api.get(`/users/connect?id=${encodeURIComponent(userId)}`);
      connData = cRes.data || {};
    } catch (err) {
      if (isAdmin) {
        // Fallback to legacy /connect + /connect/qr endpoints if needed
        const [c0, qr0] = await Promise.all([
          ctx.api.getQuiet('/connect'),
          ctx.api.getQuiet('/connect/qr'),
        ]);
        const cd = (c0 && c0.data) || {};
        const qd = (qr0 && qr0.data) || {};
        connData = {
          id: '_admin',
          name: t('ui_usr_admin_title'),
          doh_url: cd.doh_url || (listData && listData.admin && listData.admin.doh_url) || '',
          doh_qr_svg: qd.doh_qr_svg || (qd.ios && qd.ios.svg) || '',
          dot_host: cd.dot_enabled ? (cd.dot_addr || '') : '',
          android: qd.android || {},
          ios: qd.ios || {},
          snippets: {},
        };
      } else {
        throw err;
      }
    }
    if (connData && connData.snippets) {
      Object.assign(snippetCache, connData.snippets);
    }
  };

  const ensureSnippet = async (which) => {
    if (snippetCache[which]) return snippetCache[which];
    const qs = `which=${encodeURIComponent(which)}${!isAdmin && userId ? `&id=${encodeURIComponent(userId)}` : ''}`;
    const r = await ctx.api.getQuiet(`/connect/snippets?${qs}`);
    if (r && r.data && r.data.text) {
      snippetCache[which] = r.data.text;
      return r.data.text;
    }
    return '';
  };

  const draw = () => {
    if (!sh.el.isConnected) return;
    const ov = ctx.overview || {};
    const dohPort = String((listData && listData.doh_port) || ov.doh_port || '443');
    const dotEnabled = Boolean(listData ? listData.dot_enabled : ov.dot_enabled);
    const dotPort = String((listData && listData.dot_port) || ov.dot_port || '853');
    const adminInfo = (listData && listData.admin) || {};
    const statsObj = isAdmin
      ? (adminInfo.stats || null)
      : ((userObj && userObj.stats) || null);

    const displayName = isAdmin
      ? t('ui_usr_admin_title')
      : ((userObj && userObj.name) || (connData && connData.name) || userId);

    const subText = isAdmin
      ? ((listData && listData.domain) || ov.domain || t('ui_usr_admin_sub'))
      : (`/${(userObj && userObj.path) || `dns/${userObj ? userObj.slug : ''}`}`);

    sh.setHead([
      isAdmin
        ? el('span', { class: 'gx-sheet__ic', html: ic('shield-check', 18) })
        : el('span', { class: 'gx-uav gx-uav--lg', style: avatarStyle(displayName), text: initials(displayName) }),
      el('div', { class: 'gx-sheet__tt' },
        el('div', { class: 'gx-btns__row', style: 'gap:8px' },
          el('h2', { class: 'gx-sheet__title', text: displayName }),
          !isAdmin && userObj
            ? U.chip(userObj.enabled !== false ? t('ui_usr_state_active') : t('ui_usr_state_paused'), userObj.enabled !== false ? 'success' : 'warning', { tiny: true })
            : U.chip(t('ui_usr_admin_badge'), 'accent', { tiny: true })),
        el('div', { class: 'gx-sheet__sub gx-mono', text: subText })),
      sh.closeBtn(),
    ]);

    sh.body.innerHTML = '';

    const tabItems = [
      { id: 'connect', icon: 'qr-code', label: t('ui_usr_tab_connect') },
      { id: 'stats', icon: 'chart-column', label: t('ui_usr_tab_stats') },
    ];
    if (!isAdmin && userObj) {
      tabItems.push({ id: 'manage', icon: 'sliders', label: t('ui_usr_tab_manage') });
    }
    if (!tabItems.some((x) => x.id === activeTab)) activeTab = 'connect';

    const topNav = U.seg(tabItems.map((it) => ({
      icon: it.icon,
      label: it.label,
      on: activeTab === it.id,
      pick: () => { activeTab = it.id; draw(); },
    })), { tabs: true, full: true });

    const wrap = el('div', { class: 'gx-plain' }, topNav);

    // ── TAB 1: CONNECT & QR ─────────────────────────────────────────────
    if (activeTab === 'connect') {
      const dohUrl = (connData && connData.doh_url)
        || (isAdmin ? adminInfo.doh_url : (userObj && userObj.doh_url))
        || '';

      // DoT display invariant: NEVER show DoT address when dot_enabled is false!
      const rawDotHost = isAdmin
        ? (adminInfo.dot_addr || (ov.dot_enabled ? ov.dot_addr : ''))
        : ((connData && connData.dot_host) || (userObj && userObj.dot_host) || '');
      const dotAddr = dotEnabled && rawDotHost
        ? (rawDotHost.includes(':') || dotPort === '853' ? rawDotHost : `${rawDotHost}:${dotPort}`)
        : '';

      const endpointsBlocks = [];
      if (dohUrl) {
        endpointsBlocks.push(U.code(dohUrl, {
          label: 'DNS-over-HTTPS (DoH)',
          hint: t('ui_usr_doh_hint'),
        }));
      } else {
        endpointsBlocks.push(U.al('warning', t('ui_cn_not_configured'), ''));
      }

      if (dotEnabled && dotAddr) {
        endpointsBlocks.push(U.code(dotAddr, {
          label: isAdmin ? 'DNS-over-TLS (DoT)' : t('ui_usr_wildcard_dot_lbl'),
          hint: isAdmin ? t('ui_usr_admin_dot_hint') : t('ui_usr_wildcard_dot_hint'),
        }));
      } else if (!dotEnabled) {
        endpointsBlocks.push(U.kv([{
          k: 'DNS-over-TLS (DoT)',
          chip: U.chip(t('ui_ov_dot_off'), 'default'),
          s: t('ui_ov_dot_off_hint'),
        }]));
      } else if (!isAdmin) {
        endpointsBlocks.push(U.kv([{
          k: 'DNS-over-TLS (DoT)',
          chip: U.chip(t('ui_usr_no_wildcard_chip'), 'default'),
          s: t('ui_usr_no_wildcard_hint'),
        }]));
      }

      if (connData && connData.doh_qr_svg) {
        endpointsBlocks.push(U.qrBox(connData.doh_qr_svg, t('ui_usr_doh_qr_cap')));
      }

      wrap.append(U.sec(t('ui_usr_sec_endpoints'), t('ui_usr_sec_endpoints_d'), endpointsBlocks, { icon: 'link' }));

      // Apple iOS / macOS .mobileconfig card with honest non-443 warning
      const ios = (connData && connData.ios) || {};
      const non443 = dohPort !== '443';
      const iosBlocks = [];
      if (non443 || ios.warning) {
        iosBlocks.push(U.al(
          'warning',
          t('ui_usr_ios_non443_title', dohPort),
          ios.warning || t('ui_usr_ios_non443_desc', dohPort),
        ));
      }
      if (ios.error) {
        iosBlocks.push(U.al('danger', ios.error, ''));
      } else if (ios.available !== false && (ios.download_url || ios.url || ios.svg)) {
        const dlUrl = resolveDownloadUrl(ios.download_url || ios.url);
        const shareUrl = ios.qr_url || (dlUrl ? new URL(dlUrl, location.href).href : '');
        if (dlUrl) {
          const dlLink = el('a', {
            class: 'ga-btn ga-btn--primary ga-btn--sm ga-btn--wi',
            href: dlUrl,
            target: '_blank',
            rel: 'noopener',
          }, icon('arrow-down-to-line', 14), t('ui_usr_ios_download'));
          iosBlocks.push(U.btns([
            dlLink,
            shareUrl ? U.copyBtn(() => shareUrl, t('ui_usr_ios_copy_link')) : null,
          ]));
        }
        if (ios.svg) {
          iosBlocks.push(U.qrBox(ios.svg, t('ui_cn_qr_ios_after')));
        } else if (ios.qr_hint) {
          iosBlocks.push(U.al('accent', '', ios.qr_hint));
        }
      } else {
        iosBlocks.push(U.p(t('ui_usr_ios_manual_hint')));
      }
      iosBlocks.push(el('div', {
        class: 'gx-small',
        style: 'display:grid;gap:3px;padding-top:8px;border-top:1px solid var(--separator)',
      },
      el('b', { style: 'color:var(--foreground)', text: `${t('ui_usr_undo_title')}:` }),
      el('span', { text: t('ui_usr_undo_apple_ios') }),
      el('span', { text: t('ui_usr_undo_apple_mac') })));
      wrap.append(U.sec('Apple iOS / iPadOS / macOS (.mobileconfig)', t('ui_cn_qr_ios_scan'), iosBlocks, { icon: 'smartphone' }));

      // Client Instructions Tabs: Routers / OS / Browsers / Android
      const instrBody = el('div', { class: 'gx-plain' });
      const paintInstr = async () => {
        instrBody.innerHTML = '';
        if (instrTab === 'android') {
          const andr = (connData && connData.android) || {};
          const andrBlocks = [];
          if (dotEnabled && andr.state === 'ok' && andr.host) {
            andrBlocks.push(
              U.code(andr.host, { label: t('ui_usr_android_dot_lbl'), hint: t('ui_cn_qr_android_warn') }),
              andr.svg ? U.qrBox(andr.svg, t('ui_cn_qr_android_scan')) : null,
            );
          } else if (dotEnabled && andr.state === 'shared' && andr.host) {
            andrBlocks.push(
              U.al('accent', t('ui_usr_android_shared_title'), t('ui_usr_android_shared_desc')),
              U.code(andr.host, { label: t('ui_usr_android_shared_lbl'), hint: t('ui_cn_qr_android_warn') }),
              andr.svg ? U.qrBox(andr.svg, t('ui_cn_qr_android_scan')) : null,
            );
          } else if (andr.state === 'badport') {
            andrBlocks.push(U.al('warning', t('ui_cn_qr_android_badport', andr.port || dotPort), t('ui_usr_android_doh_fallback')));
          } else {
            andrBlocks.push(U.al('accent', t('ui_cn_qr_android_nodot'), t('ui_usr_android_doh_fallback')));
          }
          const appDoh = andr.doh_app_url || dohUrl;
          if (appDoh) {
            andrBlocks.push(U.code(appDoh, {
              label: t('ui_usr_android_doh_lbl'),
              hint: t('ui_usr_android_apps_hint'),
            }));
          }
          andrBlocks.push(el('div', {
            class: 'gx-small',
            style: 'display:grid;gap:3px;padding-top:8px;border-top:1px solid var(--separator)',
          },
          el('b', { style: 'color:var(--foreground)', text: `${t('ui_usr_undo_title')}:` }),
          el('span', { text: t('ui_usr_undo_android') })));
          instrBody.append(...andrBlocks.filter(Boolean));
          return;
        }

        const cached = snippetCache[instrTab];
        if (cached) {
          instrBody.append(U.term(cached, { title: instrTab.toUpperCase(), tall: true }));
          return;
        }
        instrBody.append(el('div', { class: 'gx-small', text: t('ui_loading') }));
        const fetched = await ensureSnippet(instrTab);
        if (!instrBody.isConnected) return;
        instrBody.innerHTML = '';
        let txt = fetched || '—';
        if (!isAdmin && dohUrl && adminInfo.doh_url && txt.includes(adminInfo.doh_url)) {
          txt = txt.split(adminInfo.doh_url).join(dohUrl);
        }
        instrBody.append(U.term(txt, { title: instrTab.toUpperCase(), tall: true }));
      };

      const instrTabsWrap = el('div');
      const drawInstrTabs = () => {
        instrTabsWrap.innerHTML = '';
        instrTabsWrap.append(U.seg([
          { label: t('ui_cn_tab_routers'), on: instrTab === 'routers', pick: () => { instrTab = 'routers'; drawInstrTabs(); paintInstr(); } },
          { label: t('ui_cn_tab_os'), on: instrTab === 'os', pick: () => { instrTab = 'os'; drawInstrTabs(); paintInstr(); } },
          { label: t('ui_cn_tab_browsers'), on: instrTab === 'browsers', pick: () => { instrTab = 'browsers'; drawInstrTabs(); paintInstr(); } },
          { label: 'Android', on: instrTab === 'android', pick: () => { instrTab = 'android'; drawInstrTabs(); paintInstr(); } },
        ], { wrap: true }));
      };
      drawInstrTabs();
      paintInstr();

      wrap.append(U.sec(t('ui_cn_instructions'), t('ui_cn_instr_note'), [instrTabsWrap, instrBody], { icon: 'terminal' }));
    }

    // ── TAB 2: STATS ────────────────────────────────────────────────────
    if (activeTab === 'stats') {
      const st = statsObj || {};
      wrap.append(
        U.tiles([
          {
            k: t('ui_usr_win_1h'),
            v: fmtNum(st.queries_1h ?? 0),
            s: `${t('ui_usr_stat_blocked')}: ${blockedPctText(st.queries_1h, st.blocked_1h)}`,
            icon: 'clock',
          },
          {
            k: t('ui_usr_win_24h'),
            v: fmtNum(st.queries_24h ?? 0),
            s: `${t('ui_usr_stat_blocked')}: ${blockedPctText(st.queries_24h, st.blocked_24h)}`,
            icon: 'chart-column',
            tone: 'accent',
          },
          {
            k: t('ui_usr_win_7d'),
            v: fmtNum(st.queries_7d ?? 0),
            s: `${t('ui_usr_stat_blocked')}: ${blockedPctText(st.queries_7d, st.blocked_7d)}`,
            icon: 'chart-column',
          },
          {
            k: t('ui_usr_win_total'),
            v: fmtNum(st.queries_total ?? 0),
            s: `${t('ui_usr_stat_blocked')}: ${blockedPctText(st.queries_total, st.blocked_total)}`,
            icon: 'database',
          },
        ], { min: '135px' }),
        U.sec(t('ui_ov_chart_24h'), t('ui_usr_chart_desc'), [
          U.trafficChart(st.series_24h || [], { title: t('ui_ov_chart_24h'), height: 104 }),
        ], { icon: 'chart-column' }),
        U.sec(t('ui_usr_meta_title'), '', [
          U.kv([
            { k: t('ui_usr_last_seen'), v: st.last_seen ? fmtAgo(st.last_seen) : t('ui_usr_never_seen') },
            !isAdmin && userObj && userObj.created_at ? { k: t('ui_usr_created_at'), v: humanDate(userObj.created_at) } : null,
            !isAdmin && userObj && userObj.slug ? { k: 'Slug', v: userObj.slug, mono: true } : null,
          ]),
        ]),
      );
    }

    // ── TAB 3: MANAGE (Personal Users) ──────────────────────────────────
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
          listData = null;
          Object.keys(snippetCache).forEach((k) => delete snippetCache[k]);
          toast(t('ui_usr_rotated_toast'));
          await fetchAll();
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
          activeTab = 'connect';
          draw();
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
          toast(t('ui_usr_removed_toast', userObj.name));
          sh.close();
          await ctx.refresh();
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

// ── Main Users Page Module ──────────────────────────────────────────────
export default {
  interval: 15000,

  async load(ctx) {
    const r = await ctx.api.get('/users');
    const d = r.data || {};
    if (ctx.setUsersSnap) ctx.setUsersSnap(d.users || []);
    return d;
  },

  render(host, d, ctx) {
    host.innerHTML = '';

    // Handle one-shot deep links (#users?action=add or #users?user=u_...)
    const actionParam = ctx.params && ctx.params.get('action');
    const userParam = ctx.params && ctx.params.get('user');
    if (actionParam === 'add') {
      scrubHashParams(ctx);
      setTimeout(() => openAddUserDrawer(ctx), 20);
    } else if (userParam) {
      scrubHashParams(ctx);
      const found = (d.users || []).find((u) => u.id === userParam);
      setTimeout(() => openConnectDrawer(ctx, userParam, { listData: d, userObj: found || null }), 20);
    }

    const admin = d.admin || {};
    const adminStats = admin.stats || {};
    const users = Array.isArray(d.users) ? d.users : [];
    const activeCount = users.filter((u) => u.enabled !== false).length;

    // 1. Pinned Primary Admin Resolver Card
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

    if (d.dot_enabled && d.shared_dot_stats && Number(d.shared_dot_stats.queries_24h) > 0) {
      adminKvRows.push({
        k: t('ui_usr_shared_dot_24h'),
        v: fmtNum(d.shared_dot_stats.queries_24h),
      });
    }

    const adminStatsStrip = el('div', { class: 'gx-split' },
      el('div', { class: 'gx-btns__row', style: 'gap:14px' },
        el('span', { class: 'gx-small' }, `${t('ui_usr_win_24h')}: `, el('b', { text: fmtNum(adminStats.queries_24h ?? 0) })),
        el('span', { class: 'gx-small' }, `${t('ui_usr_stat_blocked')}: `, el('b', { text: blockedPctText(adminStats.queries_24h, adminStats.blocked_24h) })),
        adminStats.last_seen ? el('span', { class: 'gx-small' }, `${t('ui_usr_last_seen')}: `, el('b', { text: fmtAgo(adminStats.last_seen) })) : null),
      U.sparkline(adminStats.series_24h || []));

    const adminSec = U.sec(
      t('ui_usr_admin_title'),
      t('ui_usr_admin_card_desc'),
      [U.kv(adminKvRows), adminStatsStrip],
      {
        icon: 'shield-check',
        chips: [
          U.chip(t('ui_usr_admin_badge'), 'accent'),
          d.wildcard_dot ? U.chip('Wildcard DoT ★', 'success') : null,
        ],
        acts: [
          U.btn(t('ui_usr_btn_connect_qr'), 'primary', () => openConnectDrawer(ctx, '_admin', { isAdmin: true, listData: d }), { icon: 'qr-code' }),
          U.btn(t('ui_nav_network'), 'tertiary', () => ctx.go('network'), { icon: 'globe' }),
        ],
      },
    );

    // 2. Personal DNS Users Card
    const listSlot = el('div');

    const paintList = () => {
      listSlot.innerHTML = '';
      if (!users.length) {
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
      const filtered = users.filter((u) => {
        if (statusFilter === 'active' && u.enabled === false) return false;
        if (statusFilter === 'paused' && u.enabled !== false) return false;
        if (!q) return true;
        const hay = `${u.name || ''} ${u.slug || ''} ${u.note || ''} ${u.path || ''}`.toLowerCase();
        return hay.includes(q);
      });

      filtered.sort((a, b) => {
        const sa = a.stats || {};
        const sb = b.stats || {};
        if (sortBy === 'name') return String(a.name || '').localeCompare(String(b.name || ''));
        if (sortBy === 'blocked_24h') return (Number(sb.blocked_24h) || 0) - (Number(sa.blocked_24h) || 0);
        if (sortBy === 'last_seen') return (Number(sb.last_seen) || 0) - (Number(sa.last_seen) || 0);
        return (Number(sb.queries_24h) || 0) - (Number(sa.queries_24h) || 0);
      });

      if (!filtered.length) {
        listSlot.append(U.empty('magnifier', t('ui_usr_no_match'), t('ui_usr_no_match_d')));
        return;
      }

      const toggleInline = async (u) => {
        try {
          await ctx.api.post('/users/toggle', { id: u.id, enabled: u.enabled === false }, { busy: t('ui_svc_applying') });
          toast(u.enabled === false ? t('ui_usr_resumed_toast') : t('ui_usr_paused_toast'));
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const rows = filtered.map((u) => {
        const st = u.stats || {};
        const enabled = u.enabled !== false;
        const whoNode = el('div', { class: 'gx-uname' },
          el('span', { class: 'gx-uav', style: avatarStyle(u.name), text: initials(u.name) }),
          el('div', { class: 'gx-uname__t' },
            el('div', { class: 'gx-uname__n', text: u.name }),
            el('div', { class: 'gx-uname__s', text: u.note ? `${u.note} · /${u.path}` : `/${u.path}` })));

        return {
          dim: !enabled,
          click: () => openConnectDrawer(ctx, u.id, { listData: d, userObj: u }),
          cells: [
            { node: whoNode },
            {
              chip: U.chip(
                enabled ? t('ui_usr_state_active') : t('ui_usr_state_paused'),
                enabled ? 'success' : 'warning',
                { tiny: true },
              ),
            },
            { chip: filterModeChip(u.filter_mode) },
            { node: U.sparkline(st.series_24h || []) },
            {
              text: fmtNum(st.queries_24h ?? 0),
              b: true,
              al: 'right',
              sub: st.last_seen ? fmtAgo(st.last_seen) : t('ui_usr_never_seen'),
            },
            {
              text: blockedPctText(st.queries_24h, st.blocked_24h),
              al: 'right',
            },
            {
              al: 'right',
              btns: [
                u.doh_url ? U.copyBtn(u.doh_url, t('ui_ov_copy')) : null,
                U.btn(
                  '',
                  'tertiary',
                  () => toggleInline(u),
                  { icon: enabled ? 'pause' : 'play', tip: enabled ? t('ui_usr_tip_pause') : t('ui_usr_tip_resume') },
                ),
                U.btn(
                  t('ui_usr_btn_qr_short'),
                  'tertiary',
                  () => openConnectDrawer(ctx, u.id, { listData: d, userObj: u }),
                  { icon: 'qr-code' },
                ),
              ],
            },
          ],
        };
      });

      listSlot.append(U.table(
        [
          t('ui_usr_th_user'),
          t('ui_usr_th_status'),
          t('ui_usr_th_filter'),
          t('ui_usr_th_24h_spark'),
          { label: t('ui_usr_th_queries_24h'), al: 'right' },
          { label: t('ui_usr_th_blocked_24h'), al: 'right' },
          { label: '', al: 'right' },
        ],
        rows,
        {
          cols: 'minmax(165px, 1.5fr) 88px 144px 100px 96px 86px 282px',
          minW: '1015px',
        },
      ));
    };

    const toolbarSlot = el('div');
    if (users.length > 0) {
      const searchInp = U.input({
        id: 'usrSearchInput',
        value: searchQuery,
        ph: t('ui_usr_search_ph'),
        onInput: (val) => {
          searchQuery = val;
          paintList();
        },
      });
      searchInp.style.width = 'auto';
      searchInp.style.flex = '1 1 180px';
      searchInp.style.maxWidth = '260px';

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
        { v: 'queries_24h', l: t('ui_usr_sort_queries') },
        { v: 'blocked_24h', l: t('ui_usr_sort_blocked') },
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

    host.append(adminSec, usersSec);
  },
};
