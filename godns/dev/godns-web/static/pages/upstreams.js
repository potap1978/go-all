// Encrypted Upstreams Catalogue, Balancing Policy, Latency Benchmark & Custom Upstreams
// page for goDNS Pro v1.1.0. Preserves the mandatory pre-save probe and explicit plain-DNS
// public-IP acknowledgement workflow.

import { t } from '../i18n.js';
import { el, U, toast, typedConfirm } from '../ui.js';

const DEF_PORT = { dot: '853', doh: '443', plain: '53' };

let picked = null;
let pickedPolicy = null;
let dirty = false;
let catFilter = 'all'; // 'all' | 'unfiltered' | 'filtering' | 'custom'
let termOutput = '';

const freshDraft = () => ({
  proto: 'dot',
  host: '',
  port: '',
  path: '',
  name: '',
  enable: true,
  ack: false,
  probe: null,
  anyway: '',
});

let draft = freshDraft();

const draftKey = () => [
  draft.proto,
  draft.host,
  draft.port,
  draft.proto === 'doh' ? draft.path : '',
  draft.ack ? 'ack' : '',
].join('|');

// Smart upstream address parser matching SSH custom_upstream_add rules:
// strips https://, extracts DoH path after '/', supports [v6]:port, [v6], bare v6, host:port, host.
export function parseAddress(proto, rawIn) {
  let s = String(rawIn || '').replace(/\s+/g, '');
  if (!s) return null;
  s = s.replace(/^https?:\/\//i, '');
  let path = '';
  if (proto === 'doh') {
    const idx = s.indexOf('/');
    if (idx >= 0) {
      path = s.slice(idx);
      s = s.slice(0, idx);
    }
  }
  let host = s;
  let port = '';
  let m;
  if ((m = s.match(/^\[([^\]]+)\]:([^:]*)$/))) {
    host = m[1];
    port = m[2];
  } else if ((m = s.match(/^\[([^\]]+)\]$/))) {
    host = m[1];
  } else if ((s.match(/:/g) || []).length >= 2) {
    host = s;
  } else if ((m = s.match(/^([^:]+):([^:]*)$/))) {
    host = m[1];
    port = m[2];
  }
  if (!host) return null;
  return { host, port, path };
}

function protoLabel(proto) {
  if (proto === 'dot') return t('ui_ups_cu_lbl_dot');
  if (proto === 'doh') return t('ui_ups_cu_lbl_doh');
  if (proto === 'plain') return t('ui_ups_cu_lbl_plain');
  return proto || '';
}

function latencyCell(measureObj) {
  if (!measureObj) return { text: '—', al: 'right', col: 'var(--muted)' };
  if (measureObj.error) return { chip: U.chip(measureObj.error, 'danger', { tiny: true }), al: 'right' };
  const warm = measureObj.warm != null ? t('ui_ups_ms', measureObj.warm) : '—';
  const cold = measureObj.cold != null ? t('ui_ups_cold_paren', measureObj.cold) : '';
  const part = measureObj.probes && measureObj.probes_ok != null && measureObj.probes_ok < measureObj.probes
    ? ` · ${measureObj.probes_ok}/${measureObj.probes}`
    : '';
  return {
    text: `${measureObj.degraded ? '~' : ''}${warm}`,
    sub: `${cold}${part}`.trim(),
    b: true,
    al: 'right',
  };
}

export default {
  async load(ctx) {
    const r = await ctx.api.get('/upstreams');
    const d = r.data || {};
    if (!dirty || !picked) {
      picked = new Set(d.current || []);
      pickedPolicy = d.policy || 'roundrobin';
      dirty = false;
    }
    return d;
  },

  render(host, d, ctx) {
    host.innerHTML = '';
    const catalog = Array.isArray(d.catalog) ? d.catalog : [];
    const customCount = catalog.filter((r) => r.custom).length;
    const customMax = Number(d.custom_max) || 8;
    const measureMap = d.measure || {};

    const applySelection = async (_ev, btn) => {
      if (!picked || !picked.size) {
        toast(t('ui_ups_need_one'), '', 'danger');
        return;
      }
      if (btn) btn.disabled = true;
      try {
        const res = await ctx.api.post('/upstreams', {
          ids: [...picked],
          policy: pickedPolicy,
        }, { busy: t('ui_svc_applying') });
        termOutput = (res && res.data && res.data.output) || '';
        dirty = false;
        toast(t('ui_ups_applied_toast'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const runBenchmark = async () => {
      try {
        const res = await ctx.api.runJob('/upstreams/measure', {}, {
          label: t('ui_ups_btn_measure'),
        });
        termOutput = (res && res.output) || '';
        if (res && res.state === 'failed') {
          const why = termOutput.split('\n').map((s) => s.trim()).filter(Boolean).pop() || t('ui_err_http', 502);
          toast(why, '', 'danger');
        }
        await ctx.refresh();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    const runLiveReport = async (_ev, btn) => {
      if (btn) btn.disabled = true;
      try {
        const res = await ctx.api.post('/upstreams/report', {}, { busy: t('ui_ups_report_wait') });
        termOutput = (res && res.data && res.data.output) || '—';
        await ctx.refresh();
      } catch (err) {
        toast(err.message, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const removeCustom = async (row) => {
      const word = t('ui_ups_word_curm');
      const confirmed = await typedConfirm({
        title: t('ui_ups_cu_btn_remove'),
        text: t('ui_ups_cu_rm_hint', row.name || row.id, protoLabel(row.proto), row.addr || ''),
        word,
        altWords: ['УБРАТЬ', 'REMOVE'],
        okLabel: t('ui_ups_cu_rm_go'),
        icon: 'trash-bin',
      });
      if (!confirmed) return;
      try {
        const res = await ctx.api.post('/upstreams/custom/remove', {
          id: row.id,
          confirm: confirmed,
        }, { busy: t('ui_svc_applying') });
        termOutput = (res && res.data && res.data.output) || '';
        picked.delete(row.id);
        delete measureMap[row.id];
        toast(t('ui_ups_cu_removed_toast'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    // 1. Policy & Upstream Selection Card
    if (dirty) {
      host.append(U.al('accent', t('ui_ups_dirty_banner', picked.size), '', {
        btns: [
          U.btn(t('ui_ups_btn_apply'), 'primary', applySelection, { icon: 'check' }),
          U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => {
            picked = new Set(d.current || []);
            pickedPolicy = d.policy || 'roundrobin';
            dirty = false;
            this.render(host, d, ctx);
          }),
        ],
      }));
    }

    const filteredCat = catalog.filter((r) => {
      if (catFilter === 'unfiltered') return r.filter === 'none' && !r.custom;
      if (catFilter === 'filtering') return r.filter !== 'none' && !r.custom;
      if (catFilter === 'custom') return Boolean(r.custom);
      return true;
    });

    const policySlide = U.slide([
      {
        label: t('ui_ups_policy_fastest'),
        on: pickedPolicy === 'fastest',
        pick: () => { pickedPolicy = 'fastest'; dirty = true; this.render(host, d, ctx); },
      },
      {
        label: t('ui_ups_policy_rr'),
        on: pickedPolicy === 'roundrobin',
        pick: () => { pickedPolicy = 'roundrobin'; dirty = true; this.render(host, d, ctx); },
      },
    ]);

    const catSeg = U.seg([
      { label: t('ui_usr_filter_all'), n: catalog.length, on: catFilter === 'all', pick: () => { catFilter = 'all'; this.render(host, d, ctx); } },
      { label: t('ui_ups_filter_none'), n: catalog.filter((r) => r.filter === 'none' && !r.custom).length, on: catFilter === 'unfiltered', pick: () => { catFilter = 'unfiltered'; this.render(host, d, ctx); } },
      { label: t('ui_ups_cat_filtering'), n: catalog.filter((r) => r.filter !== 'none' && !r.custom).length, on: catFilter === 'filtering', pick: () => { catFilter = 'filtering'; this.render(host, d, ctx); } },
      customCount > 0 ? { label: t('ui_ups_cu_badge'), n: customCount, on: catFilter === 'custom', pick: () => { catFilter = 'custom'; this.render(host, d, ctx); } } : null,
    ], { wrap: true });

    const tableNode = U.table(
      [
        '',
        t('ui_ups_col_resolver'),
        t('ui_ups_col_filter'),
        t('ui_ups_col_region'),
        { label: t('ui_ups_col_latency'), al: 'right' },
        { label: '', al: 'right' },
      ],
      filteredCat.map((r) => {
        const isChecked = picked.has(r.id);
        const toggleRow = () => {
          if (picked.has(r.id)) picked.delete(r.id);
          else picked.add(r.id);
          dirty = true;
          this.render(host, d, ctx);
        };
        return {
          click: toggleRow,
          cells: [
            { node: U.checkbox('', isChecked, toggleRow) },
            {
              text: r.name || r.id,
              b: true,
              chip: r.custom ? U.chip(t('ui_ups_cu_badge'), 'accent', { tiny: true, nodot: true }) : null,
              sub: r.custom ? `${protoLabel(r.proto)} · ${r.addr || ''}` : '',
            },
            {
              chip: r.filter === 'none'
                ? U.chip(t('ui_ups_filter_none'), 'success', { tiny: true })
                : U.chip(r.filter_label || r.filter || 'filter', 'default', { tiny: true }),
            },
            { text: r.region || '—' },
            latencyCell(measureMap[r.id]),
            {
              al: 'right',
              btns: r.custom
                ? [U.btn(t('ui_ups_cu_btn_remove'), 'gdanger', () => removeCustom(r), { icon: 'trash-bin' })]
                : [],
            },
          ],
        };
      }),
      {
        cols: '44px minmax(180px, 2fr) 135px 125px 150px 115px',
        minW: '740px',
        empty: t('ui_ups_catalog_empty'),
      },
    );

    const dirtyBottomBar = dirty
      ? el('div', { class: 'gx-split' },
          el('span', { class: 'gx-small', text: t('ui_ups_dirty_banner', picked.size) }),
          U.btns([
            U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => {
              picked = new Set(d.current || []);
              pickedPolicy = d.policy || 'roundrobin';
              dirty = false;
              this.render(host, d, ctx);
            }),
            U.btn(t('ui_ups_btn_apply'), 'primary', applySelection, { icon: 'check' }),
          ]))
      : null;

    host.append(U.sec(
      t('ui_ups_set_title'),
      t('ui_ups_set_note'),
      [
        el('div', { class: 'gx-split' }, catSeg, el('div', { style: 'flex:0 1 280px;min-width:min(240px,100%);max-width:100%' }, policySlide)),
        tableNode,
        dirtyBottomBar,
        el('div', { class: 'gx-small', text: t('ui_ups_lat_hint') }),
      ],
      {
        icon: 'arrow-right-arrow-left',
        chips: [U.chip(t('ui_ups_note_selected', picked.size), 'accent')],
        acts: [
          U.btn(t('ui_ups_btn_measure'), 'tertiary', runBenchmark, { icon: 'clock' }),
          U.btn(t('ui_ups_btn_report'), 'tertiary', runLiveReport, { icon: 'terminal' }),
          U.btn(t('ui_ups_btn_apply'), 'primary', applySelection, { icon: 'check' }),
        ],
      },
    ));

    // 2. Custom Upstream Form Card (DoT / DoH / Plain DNS)
    const cuFormHolder = el('div');

    const paintCuForm = () => {
      cuFormHolder.innerHTML = '';
      if (customCount >= customMax) {
        cuFormHolder.append(U.al('warning', t('ui_ups_cu_limit_reached', customMax), ''));
        return;
      }

      const protoSeg = U.seg([
        { label: t('ui_ups_cu_proto_dot'), on: draft.proto === 'dot', pick: () => { draft.proto = 'dot'; draft.probe = null; draft.anyway = ''; paintCuForm(); } },
        { label: t('ui_ups_cu_proto_doh'), on: draft.proto === 'doh', pick: () => { draft.proto = 'doh'; draft.probe = null; draft.anyway = ''; paintCuForm(); } },
        { label: t('ui_ups_cu_proto_plain'), on: draft.proto === 'plain', pick: () => { draft.proto = 'plain'; draft.probe = null; draft.anyway = ''; paintCuForm(); } },
      ]);

      const hostInp = U.input({
        mono: true,
        value: draft.host,
        ph: draft.proto === 'doh' ? t('ui_ups_cu_host_ph_doh') : 'dns.example.org',
        onInput: (v) => { draft.host = v; updateAddBtnLabel(); },
      });
      const portInp = U.input({
        num: true,
        im: 'numeric',
        value: draft.port,
        ph: DEF_PORT[draft.proto],
        onInput: (v) => { draft.port = v; updateAddBtnLabel(); },
      });
      const pathInp = U.input({
        mono: true,
        value: draft.path,
        ph: '/dns-query',
        onInput: (v) => { draft.path = v; updateAddBtnLabel(); },
      });
      const nameInp = U.input({
        value: draft.name,
        max: 40,
        ph: 'My Resolver',
        onInput: (v) => { draft.name = v; },
      });

      const addBtnText = () => (
        draft.probe && !draft.probe.error && !draft.probe.needs_ack && !draft.probe.ok && draft.anyway === draftKey()
          ? t('ui_ups_cu_btn_add_anyway')
          : t('ui_ups_cu_btn_add')
      );

      const addBtnLabel = el('span', { text: addBtnText() });
      const updateAddBtnLabel = () => {
        addBtnLabel.textContent = addBtnText();
      };

      const doProbe = async (_ev, btn) => {
        const parsed = parseAddress(draft.proto, draft.host);
        if (!parsed) {
          toast(t('ui_ups_cu_need_host'), '', 'danger');
          hostInp.focus();
          return null;
        }
        draft.host = parsed.host;
        if (parsed.port) draft.port = parsed.port;
        if (parsed.path) draft.path = parsed.path;
        const key = draftKey();
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/upstreams/custom/probe', {
            proto: draft.proto,
            host: draft.host,
            port: draft.port,
            path: draft.proto === 'doh' ? draft.path : '',
            ack_plain: draft.ack,
          }, { busy: t('ui_ups_cu_probing') });
          draft.probe = { key, ...(res.data || {}) };
        } catch (err) {
          draft.probe = { key, error: err.message };
          toast(err.message, '', 'danger');
        } finally {
          if (btn) btn.disabled = false;
          paintCuForm();
        }
        return draft.probe;
      };

      const doAdd = async (_ev, btn) => {
        let p = draft.probe;
        if (!p || p.error || p.key !== draftKey()) {
          p = await doProbe(null, btn);
          if (!p || p.error) return;
        }
        if (p.needs_ack) return;
        const key = draftKey();
        if (!p.ok && draft.anyway !== key) {
          draft.anyway = key;
          paintCuForm();
          return;
        }
        if (btn) btn.disabled = true;
        try {
          const enableNow = draft.enable && !dirty;
          const res = await ctx.api.post('/upstreams/custom', {
            proto: draft.proto,
            host: draft.host,
            port: draft.port,
            path: draft.proto === 'doh' ? draft.path : '',
            name: draft.name.trim(),
            enable: enableNow,
            ack_plain: draft.ack,
          }, { busy: t('ui_svc_applying') });
          termOutput = (res && res.data && res.data.output) || '';
          toast(t('ui_ups_cu_added_toast'));
          draft = freshDraft();
          if (enableNow) dirty = false;
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          toast(err.message, '', 'danger');
          if (err.output) termOutput = err.output;
        } finally {
          if (btn) btn.disabled = false;
        }
      };

      const probeSlot = el('div', { class: 'gx-plain' });
      if (draft.probe) {
        const p = draft.probe;
        if (p.error) {
          probeSlot.append(U.al('danger', p.error, ''));
        } else {
          if (p.needs_ack || p.private === false) {
            probeSlot.append(U.al('warning', t('ui_ups_cu_plain_public'), '', {
              extra: U.checkbox(t('ui_ups_cu_plain_ack'), draft.ack, (v) => {
                draft.ack = v;
                draft.anyway = '';
                paintCuForm();
              }),
            }));
          }
          if (!p.needs_ack) {
            const extraNotes = [];
            if (p.ip && p.ip !== draft.host) extraNotes.push(t('ui_ups_cu_resolved', draft.host, p.ip));
            if (p.private === true) extraNotes.push(t('ui_ups_cu_plain_private'));
            probeSlot.append(U.al(
              p.ok ? 'success' : 'warning',
              p.ok ? t('ui_ups_cu_probe_ok', p.latency || '?') : t('ui_ups_cu_probe_fail', p.latency || '?'),
              extraNotes.join(' · '),
            ));
          }
        }
      }

      const addBtnNode = U.btn(addBtnLabel, 'primary', doAdd, { icon: 'plus', md: true });

      cuFormHolder.append(
        el('div', { class: 'gx-plain' },
          protoSeg,
          U.row([
            U.field(t('ui_ups_cu_host'), hostInp),
            U.field(t('ui_ups_cu_port'), portInp),
            draft.proto === 'doh' ? U.field(t('ui_ups_cu_path'), pathInp) : null,
            U.field(t('ui_ups_cu_name'), nameInp, { opt: t('ui_field_optional') }),
          ], { min: '170px' }),
          U.checkbox(
            `${t('ui_ups_cu_enable')}${dirty ? ` ${t('ui_ups_cu_enable_dirty')}` : ''}`,
            draft.enable && !dirty,
            (v) => { draft.enable = v; paintCuForm(); },
            { dis: dirty },
          ),
          probeSlot,
          U.btns([
            U.btn(t('ui_ups_cu_btn_probe'), 'tertiary', doProbe, { icon: 'stethoscope', md: true }),
            addBtnNode,
          ]),
          el('div', { class: 'gx-small', text: t('ui_ups_cu_note') })),
      );
    };
    paintCuForm();

    host.append(U.sec(
      t('ui_ups_cu_title'),
      t('ui_ups_cu_limit', customCount, customMax),
      [cuFormHolder],
      { icon: 'plus' },
    ));

    if (termOutput) {
      host.append(U.term(termOutput, { title: 'dnsdist / upstreams', tall: true }));
    }
  },
};
