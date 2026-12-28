// Logs & Diagnostics page for goDNS Pro v1.1.0.
// Implements 4 Self-Test cards (Quick, Full, Open :53 Leak Audit, External Reachability) with
// live terminal output viewer, Live Query Feed table (grepq in-memory ring buffer with Refresh &
// Auto-poll 5s toggle), 15-minute Verbose Query Log toggle, Service Journal / scrubbed dnsdist.conf
// viewer, and Log Disk Budget & Sweep button.

import { t } from '../i18n.js';
import { el, U, toast, typedConfirm } from '../ui.js';

let autoPoll = false;
let queryFilter = '';
let checkOutput = '';
let checkTitle = '';
let svcOutput = '';
let svcTitle = '';

function rcodeChip(rcode) {
  const rc = String(rcode || '—');
  const low = rc.toLowerCase();
  if (low === 'noerror') return U.chip(rc, 'success', { tiny: true, mono: true });
  if (low === 'nxdomain' || low === 'refused') return U.chip(rc, 'warning', { tiny: true, mono: true });
  if (low.includes('fail') || low.includes('err')) return U.chip(rc, 'danger', { tiny: true, mono: true });
  return U.chip(rc, 'default', { tiny: true, mono: true });
}

function formatQuerySource(raw) {
  const s = String(raw || '').trim();
  if (!s || s === '—') return '—';
  const low = s.toLowerCase();
  if (low === 'cache') return t('ui_log_src_cache');
  if (low === 'timeout') return t('ui_log_src_timeout');
  return s;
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

export default {
  getInterval() {
    return autoPoll ? 5000 : 0;
  },

  async load(ctx) {
    const [logsRes, svcRes] = await Promise.all([
      ctx.api.getQuiet('/logs/status'),
      ctx.api.get('/service'),
    ]);
    return {
      logs: (logsRes && logsRes.data) || { query_log: 'off', budget_report: '', recent_queries: [] },
      service: (svcRes && svcRes.data) || {},
    };
  },

  render(host, payload, ctx) {
    host.innerHTML = '';
    const logs = (payload && payload.logs) || {};
    const svc = (payload && payload.service) || {};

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

    // 2. Live Query Feed (grepq Ring Buffer) & 15-Minute Verbose Query Log Toggle
    const recent = Array.isArray(logs.recent_queries) ? logs.recent_queries : [];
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

    const feedSlot = el('div');
    const paintFeed = () => {
      feedSlot.innerHTML = '';
      const q = queryFilter.trim().toLowerCase();
      const filtered = recent.filter((item) => {
        if (!q) return true;
        const hay = `${item.name || ''} ${item.client || ''} ${item.type || ''} ${item.rcode || ''} ${item.server || ''}`.toLowerCase();
        return hay.includes(q);
      });

      if (!filtered.length) {
        feedSlot.append(U.empty(
          'magnifier',
          recent.length ? t('ui_usr_no_match') : t('ui_log_feed_empty'),
          recent.length ? t('ui_usr_no_match_d') : t('ui_log_feed_empty_d'),
        ));
        return;
      }

      feedSlot.append(U.table(
        [
          t('ui_log_th_age'),
          t('ui_log_th_client'),
          t('ui_log_th_domain'),
          t('ui_log_th_type'),
          t('ui_log_th_rcode'),
          t('ui_log_th_upstream'),
          { label: t('ui_log_th_lat'), al: 'right' },
        ],
        filtered.map((item) => ({
          cells: [
            { text: formatQueryAge(item.age), mono: true },
            { text: item.client || '—', mono: true, nowrap: true, tip: item.client || '' },
            { text: item.name || '—', b: true, mono: true },
            { chip: U.chip(item.type || 'A', 'default', { tiny: true, mono: true, nodot: true }) },
            { chip: rcodeChip(item.rcode) },
            { text: formatQuerySource(item.server), mono: true },
            { text: (item.lat_ms && item.lat_ms !== '—') ? t('ui_ups_ms', item.lat_ms) : '—', mono: true, al: 'right' },
          ],
        })),
        {
          cols: '86px 170px minmax(150px, 2fr) 60px 104px 124px 82px',
          minW: '780px',
        },
      ));
    };

    const filterInp = U.input({
      id: 'logFilterInput',
      value: queryFilter,
      ph: t('ui_log_filter_ph'),
      onInput: (val) => {
        queryFilter = val;
        paintFeed();
      },
    });
    filterInp.style.maxWidth = '320px';

    paintFeed();

    host.append(U.sec(
      t('ui_log_feed_title'),
      t('ui_log_feed_desc'),
      [
        U.sw(
          t('ui_log_qlog_sw'),
          t('ui_log_qlog_sw_d'),
          qLogOn,
          toggleQueryLog,
          { top: true, last: true },
        ),
        el('div', { class: 'gx-split' },
          filterInp,
          el('span', { class: 'gx-small', text: t('ui_log_feed_count', recent.length) })),
        feedSlot,
      ],
      {
        icon: 'eye',
        chips: [
          qLogOn ? U.chip(t('ui_log_qlog_active_chip'), 'warning') : null,
          autoPoll ? U.chip(t('ui_log_autopoll_start'), 'success') : null,
        ],
        acts: [
          U.btn(
            autoPoll ? t('ui_log_autopoll_stop') : t('ui_log_autopoll_start'),
            autoPoll ? 'ssoft' : 'tertiary',
            () => {
              autoPoll = !autoPoll;
              if (ctx.reschedulePoll) ctx.reschedulePoll();
              ctx.refresh();
            },
            { icon: autoPoll ? 'pause' : 'play' },
          ),
          U.btn(t('ui_btn_refresh'), 'tertiary', () => ctx.refresh(), { icon: 'arrow-rotate-right' }),
        ],
      },
    ));

    // 3. Service Status, Journal & Scrubbed dnsdist.conf Viewer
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
        U.btns([
          U.btn(t('ui_svc_btn_restart'), 'primary', restartSvc, { icon: 'arrow-rotate-right', md: true }),
          U.btn(t('ui_svc_btn_logs_last', 60), 'tertiary', () => loadJournal(60), { icon: 'file-text', md: true }),
          U.btn(t('ui_svc_btn_logs_n', 200), 'tertiary', () => loadJournal(200), { icon: 'file-text', md: true }),
          U.btn(t('ui_svc_btn_config'), 'tertiary', loadConfig, { icon: 'code', md: true }),
        ]),
        svcTermSlot,
      ],
      { icon: 'server' },
    );

    // 4. Log Disk Budget & Sweep Card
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
        acts: [
          U.btn(t('ui_log_btn_sweep'), 'tertiary', sweepLogs, { icon: 'trash-bin' }),
        ],
      },
    );

    host.append(svcSec, budgetSec);
  },
};
