// Encrypted Upstreams Catalogue, Balancing Policy, Latency Benchmark & Custom Upstreams
// page for goDNS pro v1.1.0. Preserves the mandatory pre-save probe and explicit plain-DNS
// public-IP acknowledgement workflow.

import { t } from '../i18n.js';
import {
  el, icon, U, toast, openSheet, typedConfirm, fmtAgo, fmtNum,
} from '../ui.js';

const DEF_PORT = { dot: '853', doh: '443', plain: '53' };

let picked = null;
let pickedPolicy = null;
let dirty = false;
let catFilter = 'all'; // 'all' | 'unfiltered' | 'filtering' | 'custom'
let upsSearchQuery = '';
let upsSearchTimer = null;
let sortCol = ''; // '' | 'name' | 'filter' | 'region' | 'latency'
let sortDir = 'asc'; // 'asc' | 'desc'
let liveRows = [];
let termOutput = '';
let upsSavebarEl = null;

function removeUpsSavebar() {
  if (upsSavebarEl && upsSavebarEl.isConnected) {
    upsSavebarEl.remove();
  }
  upsSavebarEl = null;
}

function parseLiveReportRows(rawText) {
  const rows = [];
  const lines = String(rawText || '').split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].trim();
    if (!line || line.startsWith('#') || /^[-=]+$/.test(line) || /^all\b/i.test(line)) continue;
    // dnsdist showServers() format:
    // 0   cloudflare  1.1.1.1:853  up  0  1  100  0  0  42  0  12.4  ...
    const m = line.match(/^\d+\s+(\S+)\s+(\S+)\s+(up|down|UP|DOWN)\s+(.*)$/);
    if (!m) continue;
    const [, name, address, stateRaw, rest] = m;
    const nums = rest.trim().split(/\s+/);
    let queries = 0;
    let latencyMs = null;
    if (nums.length >= 6) {
      const qVal = Number(nums[5]);
      if (Number.isFinite(qVal) && qVal >= 0) queries = Math.round(qVal);
    }
    if (nums.length >= 8) {
      const lVal = Number(nums[7]);
      if (Number.isFinite(lVal) && lVal >= 0) latencyMs = Math.round(lVal * 10) / 10;
    }
    rows.push({
      name,
      address,
      state: stateRaw.toLowerCase(),
      queries,
      latency_ms: latencyMs,
    });
  }
  return rows;
}

function normalizeAddrKey(addr) {
  return String(addr || '').trim().toLowerCase().replace(/^\[|\]$/g, '');
}

function findLiveRow(catalogRow, rows) {
  if (!catalogRow || !Array.isArray(rows) || !rows.length) return null;
  const idLow = String(catalogRow.id || '').trim().toLowerCase();
  const nameLow = String(catalogRow.name || '').trim().toLowerCase();
  const addrLow = normalizeAddrKey(catalogRow.addr || '');
  for (let i = 0; i < rows.length; i += 1) {
    const lr = rows[i];
    if (!lr) continue;
    const lrName = String(lr.name || '').trim().toLowerCase();
    const lrAddr = normalizeAddrKey(lr.address || '');
    if (idLow && lrName === idLow) return lr;
    if (nameLow && lrName === nameLow) return lr;
    if (addrLow && lrAddr && (lrAddr === addrLow || lrAddr.startsWith(`${addrLow}:`))) return lr;
  }
  return null;
}

function isUpsSelectionDirty(d) {
  if (!picked) return false;
  const orig = new Set(d.current || []);
  if (picked.size !== orig.size) return true;
  for (const id of picked) {
    if (!orig.has(id)) return true;
  }
  return (pickedPolicy || 'roundrobin') !== (d.policy || 'roundrobin');
}

function stateBadge(stateRaw) {
  const s = String(stateRaw || '').trim().toLowerCase();
  if (s === 'up') return U.chip('UP', 'success', { tiny: true, mono: true });
  if (s === 'down') return U.chip('DOWN', 'danger', { tiny: true, mono: true });
  return U.chip(String(stateRaw || '—').toUpperCase(), 'warning', { tiny: true, mono: true });
}

function openLiveReportSheet(ctx, initialRows, initialRaw, onRowsUpdated) {
  const sh = openSheet({
    wide: true,
    title: t('ui_ups_report_sheet_title'),
    sub: t('ui_ups_report_sheet_sub'),
    icon: 'stethoscope',
  });

  const paintBody = (rows, rawText) => {
    sh.body.innerHTML = '';
    const list = Array.isArray(rows) ? rows : [];
    const tbl = list.length
      ? U.table(
        [
          t('ui_ups_col_resolver'),
          t('ui_ups_report_col_addr'),
          t('ui_ups_report_col_state'),
          { label: t('ui_ups_report_col_queries'), al: 'right' },
          { label: t('ui_ups_col_latency'), al: 'right' },
        ],
        list.map((row) => {
          const lat = row.latency_ms !== undefined && row.latency_ms !== null && row.latency_ms !== ''
            ? t('ui_ups_ms', row.latency_ms)
            : '—';
          return {
            cells: [
              { text: row.name || '—', b: true },
              { text: row.address || '—', mono: true },
              { chip: stateBadge(row.state) },
              { text: fmtNum(row.queries ?? 0), mono: true, al: 'right' },
              { text: lat, mono: true, al: 'right' },
            ],
          };
        }),
        { cols: 'minmax(120px, 1.4fr) minmax(130px, 1.5fr) 86px 96px 96px', minW: '540px', compact: true },
      )
      : U.empty('stethoscope', t('ui_ups_report_empty'), '');

    const rawDetails = rawText
      ? el('details', { class: 'gx-details' },
          el('summary', { class: 'gx-details__sum' },
            icon('chevron-right', 13, 'gx-details__chev'),
            el('span', { text: t('ui_ups_report_raw') })),
          el('div', { class: 'gx-details__body' }, U.term(rawText, { title: 'showServers()' })))
      : null;

    sh.body.append(el('div', { class: 'gx-plain' },
      tbl,
      U.al('accent', '', t('ui_ups_report_cache_note')),
      rawDetails));
  };

  paintBody(initialRows, initialRaw);

  const refreshReport = async (_ev, btn) => {
    if (btn) btn.disabled = true;
    try {
      const res = await ctx.api.post('/upstreams/report', {}, { busy: t('ui_ups_report_wait') });
      const raw = (res && res.data && res.data.output) || '';
      const nextRows = (res && res.data && Array.isArray(res.data.rows) && res.data.rows.length)
        ? res.data.rows
        : parseLiveReportRows(raw);
      liveRows = nextRows;
      if (typeof onRowsUpdated === 'function') onRowsUpdated(nextRows);
      paintBody(nextRows, raw);
    } catch (err) {
      toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  sh.setFoot([
    U.btn(t('ui_btn_refresh'), 'tertiary', refreshReport, { icon: 'arrow-rotate-right', md: true }),
    U.btn(t('ui_lk_done'), 'primary', () => sh.close(), { md: true, ml: true }),
  ]);
}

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
  unmount() {
    removeUpsSavebar();
    if (upsSearchTimer) {
      clearTimeout(upsSearchTimer);
      upsSearchTimer = null;
    }
  },

  async load(ctx) {
    const r = await ctx.api.get('/upstreams');
    const d = r.data || {};
    if (Array.isArray(d.live_rows) && d.live_rows.length) {
      liveRows = d.live_rows;
    }
    if (!dirty || !picked) {
      picked = new Set(d.current || []);
      pickedPolicy = d.policy || 'roundrobin';
      dirty = false;
    }
    return d;
  },

  render(host, d, ctx) {
    removeUpsSavebar();
    host.innerHTML = '';
    const catalog = Array.isArray(d.catalog) ? d.catalog : [];
    const customCount = catalog.filter((r) => r.custom).length;
    const customMax = Number(d.custom_max) || 8;
    const measureMap = d.measure || {};
    const measuredAt = Number(d.measured_at) || 0;
    const activeLiveRows = (Array.isArray(d.live_rows) && d.live_rows.length) ? d.live_rows : liveRows;
    const currentSet = new Set(d.current || []);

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
        removeUpsSavebar();
        toast(t('ui_ups_applied_toast'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const resetSelection = () => {
      picked = new Set(d.current || []);
      pickedPolicy = d.policy || 'roundrobin';
      dirty = false;
      removeUpsSavebar();
      this.render(host, d, ctx);
    };

    const syncUpsSavebar = () => {
      dirty = isUpsSelectionDirty(d);
      if (!dirty) {
        removeUpsSavebar();
        return;
      }
      removeUpsSavebar();
      const bar = el('div', { class: 'gx-savebar', role: 'region', 'aria-label': t('ui_ups_dirty_banner', picked.size) },
        el('div', { class: 'gx-savebar__msg' },
          el('span', { class: 'gx-savebar__dot', 'aria-hidden': 'true' }),
          el('span', { text: t('ui_ups_dirty_banner', picked.size) })),
        el('div', { class: 'gx-savebar__acts' },
          U.btn(t('ui_lib_arm_cancel'), 'tertiary', resetSelection, { md: true }),
          U.btn(t('ui_ups_btn_apply'), 'primary', applySelection, { icon: 'check', md: true })));
      const layers = document.getElementById('layers') || document.body;
      if (layers) layers.append(bar);
      upsSavebarEl = bar;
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

    const actionParam = ctx.params && ctx.params.get('action');
    if (actionParam === 'measure') {
      if (typeof ctx.scrubParams === 'function') {
        ctx.scrubParams(['action']);
      } else {
        if (location.hash.includes('?')) {
          history.replaceState(null, '', location.pathname + location.search + location.hash.split('?')[0]);
        }
        ctx.params.delete('action');
      }
      setTimeout(() => runBenchmark(), 30);
    }

    const runLiveReport = async (_ev, btn) => {
      if (btn) btn.disabled = true;
      try {
        const res = await ctx.api.post('/upstreams/report', {}, { busy: t('ui_ups_report_wait') });
        const raw = (res && res.data && res.data.output) || '';
        const rows = (res && res.data && Array.isArray(res.data.rows) && res.data.rows.length)
          ? res.data.rows
          : parseLiveReportRows(raw);
        liveRows = rows;
        d.live_rows = rows;
        this.render(host, d, ctx);
        openLiveReportSheet(ctx, rows, raw, (nextRows) => {
          d.live_rows = nextRows;
          this.render(host, d, ctx);
        });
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
    const selectedChip = U.chip(t('ui_ups_note_selected', picked.size), 'accent');
    const syncSelectedChip = () => {
      const tNode = selectedChip.querySelector('.gx-chip__t') || selectedChip;
      tNode.textContent = t('ui_ups_note_selected', picked.size);
    };

    const cmpText = (a, b) => String(a || '').localeCompare(String(b || ''), undefined, { sensitivity: 'base' });
    const tableSlot = el('div');

    const paintCatalogTable = () => {
      tableSlot.innerHTML = '';
      const q = upsSearchQuery.trim().toLowerCase();
      const filteredCat = catalog.filter((r) => {
        if (catFilter === 'unfiltered' && !(r.filter === 'none' && !r.custom)) return false;
        if (catFilter === 'filtering' && !(r.filter !== 'none' && !r.custom)) return false;
        if (catFilter === 'custom' && !r.custom) return false;
        if (q) {
          const hay = `${r.name || ''} ${r.id || ''} ${r.region || ''} ${r.filter || ''} ${r.filter_label || ''} ${r.addr || ''} ${r.proto || ''}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      const toggleSort = (colKey) => {
        if (sortCol === colKey) {
          sortDir = sortDir === 'asc' ? 'desc' : 'asc';
        } else {
          sortCol = colKey;
          sortDir = 'asc';
        }
        paintCatalogTable();
      };

      const sortedCat = filteredCat.slice();
      if (sortCol) {
        const dir = sortDir === 'desc' ? -1 : 1;
        sortedCat.sort((a, b) => {
          if (sortCol === 'name') {
            if (sortDir === 'asc') {
              const sa = picked.has(a.id) ? 0 : 1;
              const sb = picked.has(b.id) ? 0 : 1;
              if (sa !== sb) return sa - sb;
            }
            return dir * cmpText(a.name || a.id, b.name || b.id);
          }
          if (sortCol === 'filter') {
            const fa = a.filter === 'none' ? '' : (a.filter_label || a.filter || '');
            const fb = b.filter === 'none' ? '' : (b.filter_label || b.filter || '');
            const c = cmpText(fa, fb);
            return c !== 0 ? dir * c : cmpText(a.name || a.id, b.name || b.id);
          }
          if (sortCol === 'region') {
            const ra = String(a.region || '').trim();
            const rb = String(b.region || '').trim();
            if (!ra && !rb) return cmpText(a.name || a.id, b.name || b.id);
            if (!ra) return 1;
            if (!rb) return -1;
            const c = cmpText(ra, rb);
            return c !== 0 ? dir * c : cmpText(a.name || a.id, b.name || b.id);
          }
          if (sortCol === 'latency') {
            const ma = measureMap[a.id];
            const mb = measureMap[b.id];
            const va = (ma && !ma.error && ma.warm != null && Number.isFinite(Number(ma.warm))) ? Number(ma.warm) : null;
            const vb = (mb && !mb.error && mb.warm != null && Number.isFinite(Number(mb.warm))) ? Number(mb.warm) : null;
            if (va === null && vb === null) return cmpText(a.name || a.id, b.name || b.id);
            if (va === null) return 1;
            if (vb === null) return -1;
            return va !== vb ? dir * (va - vb) : cmpText(a.name || a.id, b.name || b.id);
          }
          return 0;
        });
      }

      const tableNode = U.table(
        [
          '',
          t('ui_ups_col_resolver'),
          t('ui_ups_col_filter'),
          t('ui_ups_col_region'),
          { label: t('ui_ups_col_latency'), al: 'right' },
          { label: '', al: 'right' },
        ],
        sortedCat.map((r) => {
          const isChecked = picked.has(r.id);
          const toggleRow = () => {
            if (picked.has(r.id)) picked.delete(r.id);
            else picked.add(r.id);
            dirty = isUpsSelectionDirty(d);
            syncSelectedChip();
            syncUpsSavebar();
            paintCatalogTable();
          };
          const lr = currentSet.has(r.id) ? findLiveRow(r, activeLiveRows) : null;
          const qBadge = lr && lr.queries !== undefined && lr.queries !== null
            ? U.chip(t('ui_ups_qcount', fmtNum(lr.queries)), 'default', { tiny: true, mono: true, nodot: true })
            : null;
          return {
            click: toggleRow,
            cells: [
              { node: U.checkbox('', isChecked, toggleRow) },
              {
                text: r.name || r.id,
                b: true,
                node: qBadge,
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
          empty: q ? t('ui_usr_no_match') : t('ui_ups_catalog_empty'),
        },
      );

      const headRow = tableNode.querySelector && tableNode.querySelector('.gx-tbl__h');
      if (headRow) {
        const sortMeta = [
          null,
          { key: 'name', label: t('ui_ups_col_resolver'), al: 'left' },
          { key: 'filter', label: t('ui_ups_col_filter'), al: 'left' },
          { key: 'region', label: t('ui_ups_col_region'), al: 'left' },
          { key: 'latency', label: t('ui_ups_col_latency'), al: 'right' },
          null,
        ];
        sortMeta.forEach((meta, idx) => {
          if (!meta || !headRow.children[idx]) return;
          const cell = headRow.children[idx];
          const isOn = sortCol === meta.key;
          const arrow = isOn ? (sortDir === 'asc' ? ' ↑' : ' ↓') : '';
          const btn = el('button', {
            type: 'button',
            class: `gx-th-sort${isOn ? ' is-on' : ''}${meta.al === 'right' ? ' is-r' : ''}`,
            title: t('ui_ups_sort_tip', meta.label),
            'aria-pressed': String(isOn),
            text: `${meta.label}${arrow}`,
            onclick: () => toggleSort(meta.key),
          });
          cell.textContent = '';
          cell.append(btn);
        });
      }

      tableSlot.append(tableNode);
    };

    const upsSearchInp = U.input({
      id: 'upsSearchInput',
      value: upsSearchQuery,
      ph: t('ui_cmd_search_btn'),
      onInput: (val) => {
        upsSearchQuery = val;
        if (upsSearchTimer) clearTimeout(upsSearchTimer);
        upsSearchTimer = setTimeout(() => {
          upsSearchTimer = null;
          paintCatalogTable();
        }, 80);
      },
    });
    upsSearchInp.classList.add('gx-ups-search');
    upsSearchInp.dataset.searchInput = '1';

    const policySlide = U.slide([
      {
        label: t('ui_ups_policy_fastest'),
        on: pickedPolicy === 'fastest',
        pick: () => { pickedPolicy = 'fastest'; dirty = isUpsSelectionDirty(d); this.render(host, d, ctx); },
      },
      {
        label: t('ui_ups_policy_rr'),
        on: pickedPolicy === 'roundrobin',
        pick: () => { pickedPolicy = 'roundrobin'; dirty = isUpsSelectionDirty(d); this.render(host, d, ctx); },
      },
    ]);

    const catSegHolder = el('div');
    const paintCatSeg = () => {
      catSegHolder.innerHTML = '';
      catSegHolder.append(U.seg([
        { label: t('ui_usr_filter_all'), n: catalog.length, on: catFilter === 'all', pick: () => { catFilter = 'all'; paintCatSeg(); paintCatalogTable(); } },
        { label: t('ui_ups_filter_none'), n: catalog.filter((r) => r.filter === 'none' && !r.custom).length, on: catFilter === 'unfiltered', pick: () => { catFilter = 'unfiltered'; paintCatSeg(); paintCatalogTable(); } },
        { label: t('ui_ups_cat_filtering'), n: catalog.filter((r) => r.filter !== 'none' && !r.custom).length, on: catFilter === 'filtering', pick: () => { catFilter = 'filtering'; paintCatSeg(); paintCatalogTable(); } },
        customCount > 0 ? { label: t('ui_ups_cu_badge'), n: customCount, on: catFilter === 'custom', pick: () => { catFilter = 'custom'; paintCatSeg(); paintCatalogTable(); } } : null,
      ], { wrap: true }));
    };
    paintCatSeg();
    paintCatalogTable();

    syncUpsSavebar();

    const headerActs = [];
    if (measuredAt > 0) {
      headerActs.push(U.chip(t('ui_ups_measured_ago', fmtAgo(measuredAt)), 'default', { tiny: true, nodot: true }));
    }
    headerActs.push(
      U.btn(t('ui_ups_btn_measure'), 'tertiary', runBenchmark, { icon: 'clock' }),
      U.btn(t('ui_ups_btn_report'), 'tertiary', runLiveReport, { icon: 'stethoscope' }),
    );

    host.append(U.sec(
      t('ui_ups_set_title'),
      t('ui_ups_set_note'),
      [
        el('div', { class: 'gx-split' },
          el('div', { class: 'gx-toolbar' }, upsSearchInp, catSegHolder),
          el('div', { class: 'gx-ups-policy' }, policySlide)),
        tableSlot,
        el('div', { class: 'gx-small', text: t('ui_ups_lat_hint') }),
      ],
      {
        icon: 'arrow-right-arrow-left',
        chips: [selectedChip],
        acts: headerActs,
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
