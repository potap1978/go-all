// Overview dashboard page for goDNS Pro v1.1.0.
// Displays resolver health & version, active Bind IP & DoH/DoT ports, detected VPS Neighbours
// strip, 4 KPI cards (Queries 24h/1h, Blocked by filters + %, Cache hit %, Active personal users),
// SVG traffic chart, Upstream warm-RTT table, Domain & TLS Certificate expiry, and "How to Open Panel".

import { t } from '../i18n.js';
import {
  el, U, toast, fmtNum, fmtShort, fmtAgo, humanDate, daysUntil, certBadge, cleanOwnerLabel,
} from '../ui.js';

let chartWindow = '24h'; // '24h' | '1h'
let cachedUpstreams = null;

const WIN_LABEL = {
  '1m': () => t('web_win_1m'),
  '15m': () => t('web_win_15m'),
  '1h': () => t('web_win_1h'),
  '1d': () => t('web_win_1d'),
  '7d': () => t('web_win_7d'),
};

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
    return t('ui_net_v6_only_short', v6 || '::');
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
  },

  async load(ctx, opts = {}) {
    const manual = Boolean(opts && opts.manual);
    const needUps = manual || !cachedUpstreams;
    const [ovRes, upsRes] = await Promise.all([
      ctx.api.get('/overview'),
      needUps ? ctx.api.getQuiet('/upstreams') : Promise.resolve(null),
    ]);
    if (upsRes && upsRes.data) {
      cachedUpstreams = upsRes.data;
    }
    return {
      overview: (ovRes && ovRes.data) || {},
      upstreams: (upsRes && upsRes.data) || cachedUpstreams || null,
    };
  },

  render(host, payload, ctx) {
    host.innerHTML = '';
    const d = (payload && payload.overview) || payload || {};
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

    // 2. 4 Primary KPI Cards
    const wins = (d.stats && Array.isArray(d.stats.windows)) ? d.stats.windows : [];
    const winMap = Object.fromEntries(wins.map((w) => [w.name, w]));
    const w1d = winMap['1d'];
    const w1h = winMap['1h'];

    const fs = d.filters_summary || {};
    const us = d.users_summary || {};

    const q24Raw = w1d && typeof w1d.count === 'number' ? w1d.count : null;
    const blocked24 = Number(fs.blocked_24h) || 0;
    const blockedPct = (q24Raw && q24Raw > 0 && blocked24 > 0)
      ? ` (${Math.min(100, Math.round((blocked24 / q24Raw) * 100))}%)`
      : '';

    const kpiGrid = U.tiles([
      {
        k: t('ui_ov_kpi_day'),
        v: winValue(w1d),
        big: true,
        tone: 'accent',
        icon: 'chart-column',
        s: w1h ? `${t('ui_usr_win_1h')}: ${winValue(w1h)}` : (
          d.stats && d.stats.last_ago != null
            ? t('ui_ov_slice_ago', fmtAgo(Date.now() / 1000 - d.stats.last_ago))
            : t('ui_ov_slices_pending')
        ),
      },
      {
        k: t('ui_ov_kpi_blocked'),
        v: fs.enabled ? `${fmtShort(blocked24)}${blockedPct}` : t('ui_flt_off_short'),
        big: true,
        tone: fs.enabled ? 'success' : '',
        icon: 'shield-check',
        s: fs.enabled
          ? t('ui_ov_kpi_rules_sub', fmtShort(fs.total_rules || 0), fs.sources_enabled || 0)
          : t('ui_ov_kpi_flt_off_sub'),
      },
      {
        k: t('ui_ov_kpi_cache'),
        v: w1d && w1d.cache != null ? `${w1d.cache}%` : '—',
        big: true,
        icon: 'database',
        s: w1d && w1d.fails != null ? `SERVFAIL: ${fmtNum(w1d.fails)}` : t('ui_ov_slices_pending'),
      },
      {
        k: t('ui_ov_kpi_users'),
        v: `${fmtNum(us.active ?? 0)} / ${fmtNum(us.total ?? 0)}`,
        big: true,
        icon: 'persons',
        s: t('ui_ov_kpi_users_sub'),
      },
    ], { min: '190px', kpi4: true });
    host.append(kpiGrid);

    // 3. Resolver Health, Active Bind IP & Root Admin Endpoints Card
    const svcTone = d.service === 'running' ? 'success' : (d.service === 'stopped' ? 'warning' : 'default');
    const svcLabel = d.service === 'running'
      ? t('ui_lib_svc_running')
      : (d.service === 'stopped' ? t('ui_lib_svc_stopped') : t('ui_lib_svc_not_installed'));

    const dotActive = Boolean(d.dot_enabled && d.cert_mode !== 'ip' && d.domain);
    const resolverChips = [
      U.chip(svcLabel, svcTone),
      U.chip(`v${d.version || '1.3.2'} · ${d.engine || 'dnsdist'}`, 'accent', { nodot: true, mono: true }),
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
      t('ui_ov_resolver_title'),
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

    // 4. Detected VPS Neighbours Strip (hidden on overview when 0 external neighbours)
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

    // 5. SVG Traffic & Queries Chart Card
    const ser = (d.stats && d.stats.series) || {};
    const chartBox = el('div', { class: 'gx-plain' });
    const segSlot = el('div');

    const paintChart = () => {
      segSlot.innerHTML = '';
      segSlot.append(U.seg([
        { label: t('ui_ov_chart_24h'), on: chartWindow === '24h', pick: () => { chartWindow = '24h'; paintChart(); } },
        { label: t('ui_ov_chart_1h'), on: chartWindow === '1h', pick: () => { chartWindow = '1h'; paintChart(); } },
      ], { wrap: true }));

      chartBox.innerHTML = '';
      const activeSer = ser[chartWindow] || ser['24h'] || ser['1h'];
      const peakVal = chartWindow === '1h'
        ? (d.stats && d.stats.peak_1h)
        : (d.stats && d.stats.peak_24h);
      if (activeSer) {
        chartBox.append(U.trafficChart(activeSer, {
          title: chartWindow === '1h' ? t('ui_ov_chart_1h') : t('ui_ov_chart_24h'),
          meta: peakVal ? t('ui_ov_peak', fmtNum(peakVal)) : '',
          height: 108,
        }));
        const hasGaps = Array.isArray(activeSer.values) && activeSer.values.some((v) => v === null);
        if (hasGaps) {
          chartBox.append(el('div', { class: 'gx-small', text: t('ui_ov_gap_legend') }));
        }
      } else {
        chartBox.append(el('div', { class: 'gx-small', text: t('ui_ov_slices_empty') }));
      }
    };
    paintChart();

    const winStrip = wins.length
      ? U.tiles(wins.map((w) => ({
          k: WIN_LABEL[w.name] ? WIN_LABEL[w.name]() : w.label,
          v: winValue(w),
          s: w.cache != null ? `${t('ui_ov_from_cache', w.cache)}${w.fails ? ` · FAIL ${w.fails}` : ''}` : '',
        })), { min: '125px' })
      : null;

    host.append(U.sec(
      t('ui_ov_sec_queries'),
      t('ui_ov_sec_queries_note'),
      [winStrip, chartBox],
      {
        icon: 'chart-column',
        acts: [segSlot],
      },
    ));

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
                  { text: u.name || u.id, b: true },
                  {
                    chip: u.filter === 'none'
                      ? U.chip(t('ui_ups_filter_none'), 'success', { tiny: true })
                      : U.chip(u.filter_label || u.filter || 'filter', 'default', { tiny: true }),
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
