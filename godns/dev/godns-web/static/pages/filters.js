// DNS Filtering Lists & Custom Rules page for goDNS pro.
// Implements global enable switch, block response selector (NXDOMAIN / 0.0.0.0 & :: / REFUSED),
// auto-update schedule + "Update Lists Now" async job (#progress), 1-click Curated Presets grid,
// Custom GitHub/HTTPS URLs table, Custom Rules Editor with syntax cheat-sheet, and interactive
// "Test Domain" checker showing verdict badge & matched list/rule.

import { t } from '../i18n.js';
import {
  el, U, toast, openSheet, typedConfirm, fmtNum, fmtShort, humanDate,
} from '../ui.js';

let rulesDraft = null;
let rulesDirty = false;
let testDomainDraft = '';
let lastTestResult = null;
let lastSyncOutput = '';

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
  async load(ctx) {
    if (ctx && ctx.params && ctx.params.get('tab') === 'sni') {
      return { _redirectSni: true, _preset: ctx.params.get('preset') || '' };
    }
    const r = await ctx.api.get('/filters');
    const d = { ...(r.data || {}) };
    if (!rulesDirty) {
      rulesDraft = String(d.custom_rules || '');
    }
    return d;
  },

  render(host, d, ctx) {
    host.innerHTML = '';

    // Backwards-compatible redirect for legacy #filters?tab=sni[&preset=...] links
    if (ctx && ctx.params && ctx.params.get('tab') === 'sni') {
      const preset = ctx.params.get('preset') || '';
      ctx.go('sni', preset ? { preset } : {});
      return;
    }
    if (d && d._redirectSni) {
      if (ctx && ctx.refresh) ctx.refresh();
      return;
    }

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
      if (typeof ctx.scrubParams === 'function') {
        ctx.scrubParams(['action']);
      } else {
        if (location.hash.includes('?')) {
          history.replaceState(null, '', location.pathname + location.search + location.hash.split('?')[0]);
        }
        ctx.params.delete('action');
      }
      if (actionParam === 'sync') {
        setTimeout(() => runSyncAll(''), 30);
      } else if (actionParam === 'test') {
        setTimeout(() => {
          const inp = host.querySelector('#fltTestInput');
          if (inp) {
            inp.focus();
            if (typeof inp.scrollIntoView === 'function') {
              inp.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
          }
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
        ? el('div', { class: 'gx-btns__row gx-flt-matchchips' }, chipsList)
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
    testInp.dataset.searchInput = '1';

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
          { cols: 'minmax(210px, 2.2fr) 135px 110px 150px 194px', minW: '760px' },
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
    rulesTa.dataset.focusKey = 'flt-custom-rules';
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
      }, el('b', { text: ex.syntax }), el('span', { class: 'gx-flt-cheatdesc', text: `— ${ex.desc()}` }))));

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
};
