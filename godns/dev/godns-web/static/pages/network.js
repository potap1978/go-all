// Network, Interactive Bind IP / Port Map, Rate Limiting & TLS Certificate page for goDNS Pro v1.1.0.
// Displays detected VPS Neighbours (goVLESS Pro, goTelegram Pro, goAmnezia Pro, etc.), interactive
// per-IP bind cards with port conflict pills (:443, :853, :80, :53), live impact preview banner,
// DoH/DoT port controls, MaxQPSIPRule flood limit, root DoH path rotation, and TLS certificate management.

import { t } from '../i18n.js';
import {
  el, icon, U, toast, openSheet, typedConfirm, humanDate, certBadge,
  cleanOwnerLabel, formatCertIssuer,
} from '../ui.js';

let bindDirty = false;
let pickedBindIp = 'all';
let pickedBindIp6 = 'all';
let pickedDohPort = '443';
let pickedDotEnabled = false;
let pickedDotPort = '853';
let pickedQps = '200';
let syncWebuiBind = false;
let stdModesOpen = false;
let lastNetOutput = '';
let activeSavebarEl = null;

function removeSavebar() {
  if (activeSavebarEl && activeSavebarEl.isConnected) {
    activeSavebarEl.remove();
  }
  activeSavebarEl = null;
}

const isPortBusy = (p) => Boolean(p && p.state !== 'free' && p.state !== 'self' && p.state !== 'ours');
const isPortOurs = (p) => Boolean(p && (p.state === 'ours' || p.state === 'self'));
const isWildcardConflict = (p) => Boolean(
  p && (
    p.state === 'wildcard_busy'
    || p.scope === 'wildcard'
    || p.bind_addr === '0.0.0.0'
    || p.bind_addr === '::'
  ),
);

function normBindIp(val) {
  const s = String(val || '').trim();
  const lc = s.toLowerCase();
  if (lc === 'none' || lc === 'off') return 'none';
  return (!s || s === '0.0.0.0' || lc === 'all' || s === '*') ? 'all' : s;
}

function normBindIp6(val, bindIpVal) {
  const s = String(val || '').trim();
  const lc = s.toLowerCase();
  if (lc === 'none' || lc === 'off') return 'none';
  if (lc === 'all' || s === '::' || s === '*') return 'all';
  if (!s) return bindIpVal === 'all' ? 'all' : 'none';
  return s;
}

function cleanCertSource(rawSource, domain) {
  let s = String(rawSource || '').trim();
  if (!s) return '';
  const dom = String(domain || '').trim();
  if (dom) {
    const escDom = dom.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    s = s.replace(new RegExp(`\\s*\\(${escDom}\\)`, 'gi'), '').trim();
    if (s.toLowerCase() === dom.toLowerCase()) s = '';
  }
  return s;
}

function portPillFor443(p) {
  if (!p || p.state === 'free') {
    return U.chip(`:443 ${t('ui_net_port_free')} ★`, 'success', { tiny: true, mono: true, nodot: true });
  }
  if (isPortOurs(p)) {
    const rawOwn = String(p.owner || '');
    const isSni = /sni\s*proxy/i.test(rawOwn);
    return U.chip(isSni ? ':443 goDNS · SNI' : ':443 goDNS Pro', 'accent', {
      tiny: true,
      mono: true,
      nodot: true,
      tip: rawOwn || 'goDNS Pro',
    });
  }
  const rawOwner = p.owner || p.process || t('ui_net_port_busy');
  const owner = cleanOwnerLabel(rawOwner) || t('ui_net_port_busy');
  if (isWildcardConflict(p)) {
    return U.chip(`:443 ${owner} · ${t('ui_net_all_ips_tag')}`, 'warning', {
      tiny: true,
      mono: true,
      nodot: true,
      tip: t('ui_net_wildcard_tip', owner),
    });
  }
  return U.chip(`:443 ${owner}`, 'danger', {
    tiny: true,
    mono: true,
    nodot: true,
    tip: owner,
  });
}

function portPillGeneric(portNum, p) {
  if (!p || p.state === 'free') {
    return U.chip(`:${portNum} ${t('ui_net_port_free')}`, 'default', { tiny: true, mono: true, nodot: true });
  }
  if (isPortOurs(p)) {
    return U.chip(`:${portNum} goDNS`, 'accent', { tiny: true, mono: true, nodot: true });
  }
  const rawOwner = p.owner || p.process || t('ui_net_port_busy');
  const owner = cleanOwnerLabel(rawOwner) || t('ui_net_port_busy');
  if (isWildcardConflict(p)) {
    return U.chip(`:${portNum} ${owner} · ${t('ui_net_all_ips_tag')}`, 'warning', {
      tiny: true,
      mono: true,
      nodot: true,
      tip: t('ui_net_wildcard_tip', owner),
    });
  }
  return U.chip(`:${portNum} ${owner}`, 'warning', {
    tiny: true,
    mono: true,
    nodot: true,
    tip: owner,
  });
}

function buildPortPills(portsObj) {
  const pm = portsObj || {};
  return [
    portPillFor443(pm['443']),
    portPillGeneric('853', pm['853']),
    portPillGeneric('80', pm['80']),
    pm['53'] && pm['53'].state !== 'free' ? portPillGeneric('53', pm['53']) : null,
  ].filter(Boolean);
}

function openIssueCertDrawer(ctx, suggestedDomain = '', targetBindIp = '') {
  const domInp = U.input({
    mono: true,
    value: suggestedDomain || '',
    ph: suggestedDomain || 'dns.example.com',
    max: 253,
    lg: true,
  });
  const emailInp = U.input({
    mono: true,
    ph: 'admin@example.com',
    max: 128,
  });

  const sh = openSheet({
    wide: true,
    title: t('ui_net_cert_issue_title'),
    sub: t('ui_net_cert_issue_desc'),
    icon: 'lock',
  });

  const errSlot = el('div');
  const dnsSlot = el('div');
  const termSlot = el('div');

  const checkDns = async (_ev, btn) => {
    const domVal = domInp.value.trim().toLowerCase().replace(/\.$/, '');
    if (!domVal || domVal.startsWith('*.') || !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/.test(domVal)) {
      toast(t('web_cert_bad_domain'), '', 'danger');
      domInp.focus();
      return;
    }
    if (btn) btn.disabled = true;
    dnsSlot.innerHTML = '';
    try {
      const res = await ctx.api.post('/cert/dns-check', { domain: domVal, bind_ip: targetBindIp || '' });
      const r = (res && res.data) || {};
      const expIp = r.expected_ip || targetBindIp || (r.server_v4 || [])[0] || '';
      const resolved = (r.resolved_ips || r.a || []).join(', ');
      if (r.status === 'ok') {
        dnsSlot.append(U.al('success', t('ui_net_cert_dns_ok', r.domain, expIp || resolved), ''));
      } else if (r.status === 'cloudflare') {
        dnsSlot.append(U.al('warning', t('ui_net_cert_dns_cf'), ''));
      } else if (r.status === 'wrong_bind_ip') {
        dnsSlot.append(U.al('warning', t('ui_net_cert_dns_wrong_bind', resolved, expIp), '', {
          btns: expIp ? [U.copyBtn(expIp)] : [],
        }));
      } else if (r.status === 'mismatch') {
        dnsSlot.append(U.al('warning', t('ui_net_cert_dns_mis', resolved, expIp), ''));
      } else {
        dnsSlot.append(U.al('warning', t('ui_net_cert_dns_nx', r.domain), ''));
      }
    } catch (err) {
      dnsSlot.append(U.al('danger', err.message, ''));
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  const submit = async (_ev, btn) => {
    const domVal = domInp.value.trim().toLowerCase().replace(/\.$/, '');
    const emailVal = emailInp.value.trim();
    if (!domVal || domVal.startsWith('*.') || !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/.test(domVal)) {
      toast(t('web_cert_bad_domain'), '', 'danger');
      domInp.focus();
      return;
    }
    if (emailVal && !/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(emailVal)) {
      toast(t('web_cert_bad_email'), '', 'danger');
      emailInp.focus();
      return;
    }
    if (btn) btn.disabled = true;
    errSlot.innerHTML = '';
    termSlot.innerHTML = '';
    termSlot.append(U.term(t('ui_net_cert_issuing'), { title: `Let's Encrypt · ${domVal}`, tall: true }));
    try {
      const res = await ctx.api.runJob('/cert/issue', {
        domain: domVal,
        email: emailVal,
      }, {
        label: t('ui_net_cert_issuing'),
        onTick: (jobData) => {
          if (jobData && jobData.output) {
            termSlot.innerHTML = '';
            termSlot.append(U.term(jobData.output, { title: `Let's Encrypt · ${domVal}`, tall: true }));
          }
        },
      });
      const outText = (res && res.output) || '';
      lastNetOutput = outText;
      if (outText) {
        termSlot.innerHTML = '';
        termSlot.append(U.term(outText, { title: `Let's Encrypt · ${domVal}`, tall: true }));
      }
      if (res && res.state === 'failed') {
        errSlot.innerHTML = '';
        errSlot.append(U.al('danger', outText.split('\n').filter(Boolean).pop() || t('ui_log_check_failed'), ''));
        if (btn) btn.disabled = false;
        return;
      }
      toast(t('ui_net_cert_issued_ok'));
      sh.close();
      await new Promise((r) => setTimeout(r, 250));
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
    targetBindIp ? U.kv([{
      k: t('ui_net_cert_bind_hint'),
      v: targetBindIp,
      mono: true,
      btns: [U.copyBtn(targetBindIp)],
    }]) : null,
    U.field(t('ui_net_cert_domain_lbl'), domInp, {
      btns: [U.btn(t('ui_net_cert_dns_check_btn'), 'tertiary', checkDns, { icon: 'magnifier', md: true })],
    }),
    dnsSlot,
    U.field(t('ui_net_cert_email_short'), emailInp, { opt: t('ui_field_optional') }),
    termSlot));

  sh.setFoot([
    U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => sh.close(), { md: true }),
    U.btn(t('ui_net_cert_issue_start'), 'primary', submit, { icon: 'check', md: true, ml: true }),
  ]);
  setTimeout(() => domInp.focus(), 40);
}

export default {
  unmount() {
    removeSavebar();
  },

  async load(ctx) {
    const [netRes, clRes, authRes, sniRes] = await Promise.all([
      ctx.api.getQuiet('/network'),
      ctx.api.getQuiet('/cert/list'),
      ctx.api.getQuiet('/auth/methods'),
      ctx.api.getQuiet('/sni/status'),
    ]);
    const viaTunnel = (authRes && authRes.data && typeof authRes.data.local_listener === 'boolean')
      ? authRes.data.local_listener
      : Boolean(ctx && ctx.boot && ctx.boot.via_tunnel);
    const certList = (clRes && clRes.data) || { items: [], suggested_domain: '' };
    const sniStatus = (sniRes && sniRes.data) || null;

    if (netRes && netRes.data) {
      const d = { ...netRes.data, cert_list: certList, via_tunnel: viaTunnel, sni_status: sniStatus };
      if (!bindDirty) {
        pickedBindIp = normBindIp(d.bind_ip);
        pickedBindIp6 = normBindIp6(d.bind_ip6, pickedBindIp);
        pickedDohPort = String(d.doh_port || '443');
        pickedDotEnabled = Boolean(d.dot_enabled);
        pickedDotPort = String(d.dot_port || '853');
        pickedQps = String(d.ratelimit_qps !== undefined && d.ratelimit_qps !== null ? Number(d.ratelimit_qps) : 200);
        syncWebuiBind = Boolean(
          d.bind_ip
          && d.bind_ip !== 'none'
          && d.effective_webui_bind_ip === d.bind_ip,
        );
      }
      return d;
    }
    // Fallback if running against older server snapshot
    const [pRes, cRes] = await Promise.all([
      ctx.api.get('/ports'),
      ctx.api.get('/cert'),
    ]);
    const pd = (pRes && pRes.data) || {};
    const cd = (cRes && cRes.data) || {};
    if (!bindDirty) {
      pickedBindIp = 'all';
      pickedBindIp6 = 'all';
      pickedDohPort = String(pd.doh_port || '443');
      pickedDotEnabled = Boolean(pd.dot_enabled);
      pickedDotPort = String(pd.dot_port || '853');
      pickedQps = '200';
      syncWebuiBind = false;
    }
    return {
      bind_ip: '',
      bind_ip6: '',
      webui_bind_ip: '',
      webui_port: '',
      public_enabled: true,
      doh_port: pd.doh_port || '443',
      dot_port: pd.dot_port || '853',
      dot_enabled: Boolean(pd.dot_enabled),
      doh_path: pd.doh_path || '',
      ratelimit_qps: 200,
      ip_map: { components: [], ips: [], all_interfaces: {} },
      cert: cd,
      cert_list: certList,
      via_tunnel: viaTunnel,
      sni_status: sniStatus,
    };
  },

  render(host, d, ctx) {
    removeSavebar();
    host.innerHTML = '';

    const ipMap = d.ip_map || {};
    const components = Array.isArray(ipMap.components) ? ipMap.components : [];
    const visibleComps = components.filter((c) => c && !c.loopback_only);
    const allIps = Array.isArray(ipMap.ips) ? ipMap.ips : [];
    const ipv4List = allIps.filter((x) => Number(x.family) === 4 || (!x.family && !String(x.ip).includes(':')));
    const ipv6List = allIps.filter((x) => Number(x.family) === 6 || String(x.ip).includes(':'));
    const allIfaces = ipMap.all_interfaces || {};
    const cert = d.cert || {};
    const certList = d.cert_list || { items: [], suggested_domain: '' };
    const activeBind = normBindIp(d.bind_ip);
    const activeBind6 = normBindIp6(d.bind_ip6, activeBind);
    const initSyncWebui = Boolean(
      d.bind_ip
      && d.bind_ip !== 'none'
      && d.effective_webui_bind_ip === d.bind_ip,
    );
    const curDohPort = String(d.doh_port || '443');
    const curDotEnabled = Boolean(d.dot_enabled);
    const curDotPort = String(d.dot_port || '853');
    const curQps = d.ratelimit_qps !== undefined && d.ratelimit_qps !== null ? Number(d.ratelimit_qps) : 200;
    const viaTunnel = Boolean(d.via_tunnel || (ctx && ctx.boot && ctx.boot.via_tunnel));
    const hasActiveNeighbours = visibleComps.some((c) => c.id !== 'godns' && c.kind !== 'self' && c.active !== false);

    if (!bindDirty) {
      pickedBindIp = activeBind;
      pickedBindIp6 = activeBind6;
      pickedDohPort = curDohPort;
      pickedDotEnabled = curDotEnabled;
      pickedDotPort = curDotPort;
      pickedQps = String(curQps);
      syncWebuiBind = initSyncWebui;
    }

    let syncSavebar = () => {};
    let repaintImpact = () => {};
    let dohPortInpRef = null;
    let bindDohInpRef = null;

    const isNetworkDirty = () => {
      if (pickedBindIp !== activeBind) return true;
      if (pickedBindIp6 !== activeBind6) return true;
      if (pickedBindIp !== 'all' && pickedBindIp !== 'none' && syncWebuiBind !== initSyncWebui) return true;
      if (String(pickedDohPort || '').trim() !== curDohPort) return true;
      if (Boolean(pickedDotEnabled) !== curDotEnabled) return true;
      if (String(pickedDotPort || '').trim() !== curDotPort) return true;
      if (String(pickedQps || '').trim() !== String(curQps)) return true;
      return false;
    };

    const syncDraftDirty = () => {
      bindDirty = isNetworkDirty();
      syncSavebar();
    };

    // 1. Detected VPS Neighbours Strip
    const nbrBlocks = [U.neighboursStrip(visibleComps)];
    if (hasActiveNeighbours && ipv4List.length > 1) {
      nbrBlocks.push(el('div', { class: 'gx-small', style: 'margin-top:8px', text: t('ui_net_nbr_coexist_note') }));
    }
    host.append(U.sec(
      t('ui_net_nbr_title'),
      t('ui_net_nbr_desc'),
      nbrBlocks,
      { icon: 'plug-connection' },
    ));

    // 2. Interactive Bind IP Cards & Live Impact Preview
    const bindHolder = el('div', { class: 'gx-plain' });

    const v6HasPortConflict = (v6Ip, wantDohPort) => {
      if (!v6Ip || v6Ip === 'none') return false;
      const ports6 = v6Ip === 'all'
        ? (allIfaces.ports_v6 || allIfaces.ports)
        : (ipv6List.find((x) => x.ip === v6Ip) || {}).ports;
      if (!ports6) return false;
      const pDoh = ports6[String(wantDohPort || '443')];
      if (isPortBusy(pDoh)) return true;
      if (pickedDotEnabled) {
        const pDot = ports6[String(pickedDotPort || '853')];
        if (isPortBusy(pDot)) return true;
      }
      return false;
    };

    const computeNextWebuiTarget = () => {
      const prevEff = String(d.effective_webui_bind_ip || '');
      if (pickedBindIp === 'all' || pickedBindIp === 'none') {
        return '';
      }
      if (syncWebuiBind) {
        return pickedBindIp;
      }
      if (prevEff && prevEff !== 'none' && prevEff !== pickedBindIp) {
        return prevEff;
      }
      return 'all';
    };

    const paintBindSection = () => {
      bindHolder.innerHTML = '';
      const totalConcrete = ipv4List.length + ipv6List.length;
      const effectiveStdOpen = stdModesOpen || totalConcrete === 0;
      const multiHint = d.multi_ip_hint || ipMap.multi_ip_hint || {};

      const selectConcreteV4 = (entry) => {
        const prevBind = pickedBindIp;
        pickedBindIp = entry.ip;
        const recPort = entry.recommended_doh_port || d.doh_port || '443';
        if (recPort) {
          pickedDohPort = String(recPort);
          if (dohPortInpRef) dohPortInpRef.value = pickedDohPort;
        }
        // Narrow wildcard IPv6 or conflicting paired IPv6 so dedicated IPv4 never collides unexpectedly
        if (!pickedBindIp6 || pickedBindIp6 === 'all' || v6HasPortConflict(pickedBindIp6, pickedDohPort)) {
          pickedBindIp6 = 'none';
        }
        if (entry.ip !== activeBind && entry.ip !== prevBind && !viaTunnel) {
          syncWebuiBind = false;
        } else if (entry.ip === activeBind) {
          syncWebuiBind = Boolean(d.bind_ip && d.bind_ip !== 'none' && d.effective_webui_bind_ip === d.bind_ip);
        }
        paintBindSection();
        syncDraftDirty();
      };

      const toggleConcreteV6 = (entry) => {
        if (pickedBindIp === 'none') {
          // IPv6-only mode: switch concrete IPv6 without allowing both IPv4 & IPv6 to be 'none'
          pickedBindIp6 = entry.ip;
          if (entry.recommended_doh_port) {
            pickedDohPort = String(entry.recommended_doh_port);
            if (dohPortInpRef) dohPortInpRef.value = pickedDohPort;
          }
        } else {
          pickedBindIp6 = (pickedBindIp6 === entry.ip) ? 'none' : entry.ip;
        }
        paintBindSection();
        syncDraftDirty();
      };

      // Primary grid: ONLY concrete server IPv4 and concrete IPv6 cards
      if (totalConcrete > 0) {
        const cardsGrid = el('div', {
          class: `gx-ipgrid${(totalConcrete === 2 || totalConcrete === 4) ? ' gx-ipgrid--quad' : ''}`,
        });

        // Concrete IPv4 cards
        ipv4List.forEach((entry) => {
          const isPicked = pickedBindIp === entry.ip;
          const isCurrent = activeBind === entry.ip;
          const isPrivate = entry.is_public === false;
          const isRecDed = Boolean(multiHint.recommended_dedicated_ip && multiHint.recommended_dedicated_ip === entry.ip);
          const topChips = el('div', { class: 'gx-btns__row', style: 'gap:4px;flex-wrap:wrap;justify-content:flex-end' });
          if (isPrivate) {
            topChips.append(U.chip(t('ui_net_private_nat'), 'warning', { tiny: true, nodot: true }));
          }
          if (isCurrent) {
            topChips.append(U.chip(t('ui_net_bind_current'), 'accent', { tiny: true }));
          } else if (isRecDed) {
            topChips.append(U.chip(t('ui_net_dedic_443_badge'), 'success', { tiny: true }));
          } else if (!isPrivate && !isPortBusy(entry.ports && entry.ports['443'])) {
            topChips.append(U.chip(t('ui_net_clean_443'), 'success', { tiny: true }));
          }
          const card = el('button', {
            type: 'button',
            class: `gx-ipcard${isPicked ? ' is-selected' : ''}`,
            'aria-pressed': String(isPicked),
            onclick: () => selectConcreteV4(entry),
          },
          el('div', { class: 'gx-ipcard__top' },
            el('div', {},
              el('div', { class: 'gx-ipcard__headrow' },
                el('span', { class: 'gx-ipfam gx-ipfam--v4', text: 'IPv4' }),
                el('span', { class: 'gx-ipcard__iface', text: entry.iface || 'eth0' })),
              el('div', { class: 'gx-ipcard__addr', text: entry.ip, title: entry.ip }),
              el('div', { class: 'gx-ipcard__sub', text: entry.is_primary ? t('ui_net_primary_ip') : t('ui_net_extra_ip') })),
            topChips),
          el('div', { class: 'gx-portpills' }, buildPortPills(entry.ports)));
          cardsGrid.append(card);
        });

        // Concrete IPv6 cards
        ipv6List.forEach((entry) => {
          const isPaired = pickedBindIp6 === entry.ip;
          const isCurrent = activeBind6 === entry.ip;
          const topChips = el('div', { class: 'gx-btns__row', style: 'gap:4px;flex-wrap:wrap;justify-content:flex-end' });
          if (isCurrent && isPaired) {
            topChips.append(U.chip(t('ui_net_bind_current'), 'accent', { tiny: true }));
          } else if (isPaired) {
            topChips.append(U.chip(t('ui_net_v6_paired'), 'success', { tiny: true }));
          } else if (isCurrent) {
            topChips.append(U.chip(t('ui_net_bind_current'), 'default', { tiny: true }));
          } else {
            topChips.append(U.chip(t('ui_net_v6_avail'), 'default', { tiny: true, nodot: true }));
          }
          const card = el('button', {
            type: 'button',
            class: `gx-ipcard${isPaired ? ' is-selected' : ''}`,
            'aria-pressed': String(isPaired),
            onclick: () => toggleConcreteV6(entry),
          },
          el('div', { class: 'gx-ipcard__top' },
            el('div', {},
              el('div', { class: 'gx-ipcard__headrow' },
                el('span', { class: 'gx-ipfam gx-ipfam--v6', text: 'IPv6' }),
                el('span', { class: 'gx-ipcard__iface', text: entry.iface || 'eth0' })),
              el('div', { class: 'gx-ipcard__addr gx-ipcard__addr--v6', text: entry.ip, title: entry.ip })),
            topChips),
          el('div', { class: 'gx-portpills' }, buildPortPills(entry.ports)));
          cardsGrid.append(card);
        });

        bindHolder.append(cardsGrid);
      }

      // Standard / Wildcard Bind Modes disclosure button + status chip + collapsible panel
      const hasV6Option = ipv6List.length > 0 || pickedBindIp === 'none' || activeBind === 'none' || pickedBindIp6 === 'all' || activeBind6 === 'all';
      const isWildcardDraft = (pickedBindIp === 'all' || pickedBindIp === 'none' || pickedBindIp6 === 'all');
      let stdStatusText = '';
      if (pickedBindIp === 'all' && pickedBindIp6 === 'none') {
        stdStatusText = t('ui_net_std_sel_all_v4');
      } else if (pickedBindIp === 'all' && pickedBindIp6 === 'all') {
        stdStatusText = t('ui_net_std_sel_all');
      } else if (pickedBindIp === 'all') {
        stdStatusText = t('ui_net_std_sel_all_v4');
      } else if (pickedBindIp === 'none') {
        stdStatusText = t('ui_net_std_sel_v6only');
      } else if (pickedBindIp6 === 'all') {
        stdStatusText = t('ui_net_std_sel_all_v6');
      }

      const stdBar = el('div', { class: 'gx-stdmodes-bar' },
        el('button', {
          type: 'button',
          class: 'gx-stdmodes-btn',
          'aria-expanded': String(effectiveStdOpen),
          onclick: () => {
            stdModesOpen = !effectiveStdOpen;
            paintBindSection();
          },
        },
        icon('chevron-right', 13, `gx-stdmodes-chev${effectiveStdOpen ? ' is-open' : ''}`),
        el('span', { text: t('ui_net_std_modes_btn') })),
        isWildcardDraft && stdStatusText ? U.chip(stdStatusText, 'accent', { tiny: true }) : null);
      bindHolder.append(stdBar);

      if (effectiveStdOpen) {
        const allCardPorts = (pickedBindIp6 === 'none' && allIfaces.ports_v4) ? allIfaces.ports_v4 : allIfaces.ports;
        const allRecPort = (pickedBindIp6 === 'none' && allIfaces.recommended_doh_port_v4)
          ? allIfaces.recommended_doh_port_v4
          : (allIfaces.recommended_doh_port || d.doh_port || '443');
        const stdGrid = el('div', { class: 'gx-stdmodes-grid' });

        // Standard option 1: All server IPv4 addresses
        stdGrid.append(el('button', {
          type: 'button',
          class: `gx-stdmode${pickedBindIp === 'all' ? ' is-selected' : ''}`,
          'aria-pressed': String(pickedBindIp === 'all'),
          onclick: () => {
            pickedBindIp = 'all';
            if (allRecPort) {
              pickedDohPort = String(allRecPort);
              if (dohPortInpRef) dohPortInpRef.value = pickedDohPort;
            }
            syncWebuiBind = false;
            paintBindSection();
            syncDraftDirty();
          },
        },
        el('div', { class: 'gx-stdmode__t', text: t('ui_net_std_all_v4_title') }),
        el('div', { class: 'gx-stdmode__d', text: t('ui_net_std_all_v4_desc') }),
        el('div', { class: 'gx-portpills' }, buildPortPills(allCardPorts))));

        if (hasV6Option) {
          // Standard option 2: All server IPv6 addresses
          stdGrid.append(el('button', {
            type: 'button',
            class: `gx-stdmode${pickedBindIp6 === 'all' ? ' is-selected' : ''}`,
            'aria-pressed': String(pickedBindIp6 === 'all'),
            onclick: () => {
              pickedBindIp6 = 'all';
              paintBindSection();
              syncDraftDirty();
            },
          },
          el('div', { class: 'gx-stdmode__t', text: t('ui_net_std_all_v6_title') }),
          el('div', { class: 'gx-stdmode__d', text: t('ui_net_std_all_v6_desc') })));

          // Standard option 3: Disable IPv6
          const noV6Selected = pickedBindIp !== 'none' && pickedBindIp6 === 'none';
          stdGrid.append(el('button', {
            type: 'button',
            class: `gx-stdmode${noV6Selected ? ' is-selected' : ''}`,
            'aria-pressed': String(noV6Selected),
            disabled: pickedBindIp === 'none' ? true : null,
            onclick: () => {
              if (pickedBindIp === 'none') return;
              pickedBindIp6 = 'none';
              if (pickedBindIp === 'all' && allIfaces.recommended_doh_port_v4) {
                pickedDohPort = String(allIfaces.recommended_doh_port_v4);
                if (dohPortInpRef) dohPortInpRef.value = pickedDohPort;
              }
              paintBindSection();
              syncDraftDirty();
            },
          },
          el('div', { class: 'gx-stdmode__t', text: t('ui_net_std_no_v6_title') }),
          el('div', { class: 'gx-stdmode__d', text: t('ui_net_std_no_v6_desc') })));

          // Standard option 4: IPv6-only (no IPv4)
          stdGrid.append(el('button', {
            type: 'button',
            class: `gx-stdmode${pickedBindIp === 'none' ? ' is-selected' : ''}`,
            'aria-pressed': String(pickedBindIp === 'none'),
            onclick: () => {
              pickedBindIp = 'none';
              const cleanV6 = ipv6List.find((x) => !isPortBusy(x.ports && x.ports['443'])) || ipv6List[0];
              if (!pickedBindIp6 || pickedBindIp6 === 'none') {
                pickedBindIp6 = cleanV6 ? cleanV6.ip : 'all';
              }
              if (cleanV6 && cleanV6.recommended_doh_port) {
                pickedDohPort = String(cleanV6.recommended_doh_port);
                if (dohPortInpRef) dohPortInpRef.value = pickedDohPort;
              }
              syncWebuiBind = false;
              paintBindSection();
              syncDraftDirty();
            },
          },
          el('div', { class: 'gx-stdmode__t', text: t('ui_net_std_v6only_title') }),
          el('div', { class: 'gx-stdmode__d', text: t('ui_net_std_v6only_desc') })));
        }

        bindHolder.append(el('div', { class: 'gx-stdmodes-panel' }, stdGrid));
      }

      // Companion controls: DoH port on target IP and WebUI sync checkbox
      const bindDohInp = U.input({
        num: true,
        im: 'numeric',
        value: pickedDohPort,
        onInput: (val) => {
          pickedDohPort = val.trim();
          if (dohPortInpRef && dohPortInpRef.value !== pickedDohPort) dohPortInpRef.value = pickedDohPort;
          paintImpact();
          syncDraftDirty();
        },
        onEnter: () => applyBind(),
      });
      bindDohInpRef = bindDohInp;

      bindHolder.append(U.row([
        U.field(t('ui_ports_doh_port'), bindDohInp, { hint: t('ui_net_doh_port_hint') }),
      ], { min: '220px' }));

      if (pickedBindIp !== 'all' && pickedBindIp !== 'none') {
        bindHolder.append(U.checkbox(
          t('ui_net_sync_webui_chk', pickedBindIp),
          syncWebuiBind,
          (v) => {
            syncWebuiBind = v;
            paintBindSection();
            syncDraftDirty();
          },
        ));
        const prevEff = String(d.effective_webui_bind_ip || '');
        if (syncWebuiBind && pickedBindIp !== prevEff && d.public_enabled !== false && !viaTunnel) {
          bindHolder.append(U.al(
            'warning',
            '',
            t('ui_net_webui_move_warn', pickedBindIp, d.webui_port || '9445'),
          ));
        }
      }

      // Live Impact Preview Banner before applying via unified floating save bar
      const impactSlot = el('div');
      const paintImpact = () => {
        impactSlot.innerHTML = '';
        const wantPort = String(pickedDohPort || '443').trim();
        const dotPort = String(pickedDotPort || '853').trim();
        const targetEntry = pickedBindIp === 'all'
          ? allIfaces
          : (pickedBindIp === 'none' ? {} : (ipv4List.find((x) => x.ip === pickedBindIp) || {}));

        const notes = [];
        let hasConflict = false;

        if (pickedBindIp === 'all') {
          notes.push(
            pickedBindIp6 === 'none'
              ? t('ui_net_impact_all_v4only', wantPort)
              : t('ui_net_impact_all', wantPort),
          );
        } else if (pickedBindIp === 'none') {
          notes.push(
            (!pickedBindIp6 || pickedBindIp6 === 'all')
              ? t('ui_net_impact_v6only_all', wantPort)
              : t('ui_net_impact_v6only', pickedBindIp6, wantPort),
          );
        } else {
          if (pickedBindIp6 && pickedBindIp6 !== 'none' && pickedBindIp6 !== 'all') {
            notes.push(t('ui_net_impact_ip_dual', pickedBindIp, pickedBindIp6, wantPort));
          } else {
            notes.push(t('ui_net_impact_ip', pickedBindIp, wantPort));
          }
          if (cert.domain) {
            notes.push(t('ui_net_impact_dns_a', cert.domain, pickedBindIp));
          }
        }

        // Check IPv4 port conflicts on wantPort and (when DoT enabled) dotPort
        if (pickedBindIp !== 'none') {
          const targetPorts4 = pickedBindIp === 'all'
            ? (allIfaces.ports_v4 || allIfaces.ports)
            : targetEntry.ports;
          const pDoh = targetPorts4 && targetPorts4[wantPort];
          if (wantPort === '443') {
            if (isPortBusy(pDoh)) {
              hasConflict = true;
              const owner = cleanOwnerLabel(pDoh.owner || pDoh.process) || 'service';
              if (isWildcardConflict(pDoh)) {
                notes.push(t('ui_net_impact_wildcard_conflict', owner));
              } else {
                notes.push(t('ui_net_impact_443_busy', owner));
              }
            } else if (pickedBindIp6 === 'none' || !v6HasPortConflict(pickedBindIp6, '443')) {
              notes.push(t('ui_net_impact_443_clean'));
            }
          } else if (isPortBusy(pDoh)) {
            hasConflict = true;
            notes.push(`${t('ui_net_port_busy')} :${wantPort} (${cleanOwnerLabel(pDoh.owner || pDoh.process) || 'service'}).`);
          }

          if (pickedDotEnabled) {
            const pDot = targetPorts4 && targetPorts4[dotPort];
            if (isPortBusy(pDot)) {
              hasConflict = true;
              notes.push(t('ui_net_impact_853_busy', cleanOwnerLabel(pDot.owner || pDot.process) || 'service'));
            }
          }
        }

        // Check IPv6 port conflicts when IPv6 listener is enabled
        if (pickedBindIp6 && pickedBindIp6 !== 'none') {
          const v6Ports = pickedBindIp6 === 'all'
            ? (allIfaces.ports_v6 || allIfaces.ports)
            : (ipv6List.find((x) => x.ip === pickedBindIp6) || {}).ports;
          const v6Label = pickedBindIp6 === 'all' ? t('ui_net_all_v6_tag') : pickedBindIp6;
          const p6Doh = v6Ports && v6Ports[wantPort];
          if (isPortBusy(p6Doh)) {
            hasConflict = true;
            notes.push(t('ui_net_impact_v6_busy', wantPort, v6Label, cleanOwnerLabel(p6Doh.owner || p6Doh.process) || 'service'));
          } else if (pickedBindIp === 'none' && wantPort === '443') {
            notes.push(t('ui_net_impact_443_clean'));
          }
          if (pickedDotEnabled) {
            const p6Dot = v6Ports && v6Ports[dotPort];
            if (isPortBusy(p6Dot)) {
              hasConflict = true;
              notes.push(t('ui_net_impact_v6_busy', dotPort, v6Label, cleanOwnerLabel(p6Dot.owner || p6Dot.process) || 'service'));
            }
          }
        }

        const prevEffWebui = String(d.effective_webui_bind_ip || '');
        if (syncWebuiBind && pickedBindIp !== 'all' && pickedBindIp !== 'none' && pickedBindIp !== prevEffWebui) {
          notes.push(t('ui_net_impact_webui_move', pickedBindIp));
        }

        impactSlot.append(U.al(
          hasConflict ? 'danger' : (wantPort === '443' ? 'success' : 'accent'),
          t('ui_net_impact_title'),
          notes.join(' '),
        ));
      };
      paintImpact();
      repaintImpact = paintImpact;
      bindHolder.append(impactSlot);
    };

    const applyNetworkSave = async (btn = null) => {
      const numVal = Number(String(pickedQps || '').trim());
      if (!Number.isFinite(numVal) || numVal < 0 || numVal > 100000) {
        toast(t('ui_net_qps_err_range'), '', 'danger');
        return;
      }
      const wantDoh = String(pickedDohPort || curDohPort || '443').trim();
      const wantDot = String(pickedDotPort || curDotPort || '853').trim();
      let confirmDotOff = '';
      if (curDotEnabled && !pickedDotEnabled) {
        const word = t('ui_ports_word_dotoff');
        const confirmed = await typedConfirm({
          title: t('ui_ports_btn_dotoff'),
          text: t('ui_ports_dotoff_warn'),
          word,
          altWords: ['ВЫКЛЮЧИТЬ', 'DISABLE'],
          okLabel: t('ui_ports_btn_dotoff'),
        });
        if (!confirmed) return;
        confirmDotOff = confirmed;
      }
      if (btn) btn.disabled = true;
      try {
        const webuiTarget = computeNextWebuiTarget();
        const prevEffWebui = String(d.effective_webui_bind_ip || '');
        const nextEffWebui = webuiTarget === 'all'
          ? ''
          : (webuiTarget || (pickedBindIp === 'all' ? '' : (pickedBindIp === 'none' ? pickedBindIp6 : pickedBindIp)));
        const sendBindIp6 = pickedBindIp6 === 'all'
          ? (pickedBindIp === 'all' ? '' : 'all')
          : (pickedBindIp6 || 'none');

        const payload = {
          bind_ip: pickedBindIp,
          bind_ip6: sendBindIp6,
          doh_port: wantDoh,
          dot_enabled: Boolean(pickedDotEnabled),
          dot_port: wantDot,
          ratelimit_qps: Math.round(numVal),
        };
        if (pickedBindIp !== activeBind || pickedBindIp6 !== activeBind6 || syncWebuiBind !== initSyncWebui) {
          payload.webui_bind_ip = webuiTarget;
        }
        if (confirmDotOff) {
          payload.confirm_dot_off = confirmDotOff;
        }

        const res = await ctx.api.post('/network/save', payload, { busy: t('ui_svc_applying') });
        lastNetOutput = (res && res.data && res.data.output) || '';
        bindDirty = false;
        removeSavebar();
        toast(t('ui_net_saved_toast'));
        if (payload.webui_bind_ip !== undefined && nextEffWebui !== prevEffWebui) {
          await new Promise((r) => setTimeout(r, 340));
        }
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast((err && err.message) || t('ui_err_http', 500), '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const applyBind = (_ev, btn) => applyNetworkSave(btn);
    const savePorts = (_ev, btn) => applyNetworkSave(btn);
    const saveQps = (_ev, btn) => applyNetworkSave(btn);

    paintBindSection();

    const headerChips = [];
    if (activeBind === 'all') {
      const lbl = activeBind6 === 'none' ? t('ui_net_all_v4_short') : t('ui_net_all_ifaces_short');
      headerChips.push(U.chip(lbl, activeBind6 === 'none' ? 'accent' : 'default'));
      if (activeBind6 && activeBind6 !== 'all' && activeBind6 !== 'none') {
        headerChips.push(U.chip(activeBind6, 'accent', { mono: true }));
      }
    } else if (activeBind === 'none') {
      const lbl = activeBind6 === 'all'
        ? t('ui_net_v6_only_all_short')
        : t('ui_net_v6_only_short', activeBind6);
      headerChips.push(U.chip(lbl, 'accent', { mono: activeBind6 !== 'all' }));
    } else {
      headerChips.push(U.chip(activeBind, 'accent', { mono: true }));
      if (activeBind6 && activeBind6 !== 'none') {
        headerChips.push(U.chip(
          activeBind6 === 'all' ? t('ui_net_all_v6_tag') : activeBind6,
          'default',
          { mono: activeBind6 !== 'all' },
        ));
      }
    }

    const sni = d.sni_status || null;
    const sniActive = Boolean(d.sni_proxy_enabled || (sni && sni.enabled && sni.running));
    const sniReady = Boolean(!sniActive && sni && sni.eligible && String(d.doh_port || '443') === '443');
    const bindActs = [];
    if (sniActive || sniReady) {
      bindActs.push(el('button', {
        type: 'button',
        class: `gx-snishort${sniActive ? ' gx-snishort--on' : ''}`,
        title: t('ui_sni_net_chip_tip'),
        onclick: () => ctx.go('sni'),
      },
      sniActive ? el('span', { class: 'gx-snidot', 'aria-hidden': 'true' }) : icon('globe', 13),
      el('span', { text: sniActive ? t('ui_sni_net_chip_on') : t('ui_sni_net_chip_ready') }),
      icon('chevron-right', 12)));
    }

    host.append(U.sec(
      t('ui_net_bind_title'),
      t('ui_net_bind_desc'),
      [bindHolder],
      {
        icon: 'globe',
        chips: headerChips,
        acts: bindActs,
      },
    ));

    // 3. Ports / Integrated DoT Switch & Rate-Limit / Root Secret Path Row
    const dohPortInp = U.input({
      num: true,
      im: 'numeric',
      value: pickedDohPort,
      onInput: (val) => {
        pickedDohPort = val.trim();
        if (bindDohInpRef && bindDohInpRef.value !== pickedDohPort) bindDohInpRef.value = pickedDohPort;
        repaintImpact();
        syncDraftDirty();
      },
      onEnter: () => savePorts(),
    });
    dohPortInpRef = dohPortInp;

    const dotPortInp = U.input({
      num: true,
      im: 'numeric',
      value: pickedDotPort,
      dis: !pickedDotEnabled,
      onInput: (val) => {
        pickedDotPort = val.trim();
        repaintImpact();
        syncDraftDirty();
      },
      onEnter: () => savePorts(),
    });

    const dotSwSlot = el('div');
    const paintDotSwitch = () => {
      dotSwSlot.innerHTML = '';
      dotPortInp.disabled = !pickedDotEnabled;
      dotSwSlot.append(U.sw(
        t('ui_net_dot_sw_title'),
        pickedDotEnabled ? t('ui_ports_dot_open_note') : t('ui_ports_dot_need_note'),
        pickedDotEnabled,
        (nextOn) => {
          pickedDotEnabled = Boolean(nextOn);
          paintDotSwitch();
          repaintImpact();
          syncDraftDirty();
        },
        { top: true, last: true },
      ));
    };
    paintDotSwitch();

    const portsSec = U.sec(
      t('ui_ports_sec_ports'),
      t('ui_ports_note_ports'),
      [
        U.row([
          U.field(t('ui_ports_doh_port'), dohPortInp),
          U.field(t('ui_ports_dot_port'), dotPortInp),
        ], { min: '130px' }),
        el('div', { class: 'gx-small', text: t('ui_ports_hint_busy') }),
        dotSwSlot,
      ],
      { icon: 'sliders' },
    );

    // Rate limit (MaxQPSIPRule) + Root DoH Path Rotation Card
    const qpsPresetBtns = [];
    const syncQpsPressed = (rawVal) => {
      const s = String(rawVal ?? '').trim();
      qpsPresetBtns.forEach(([val, btn]) => {
        btn.setAttribute('aria-pressed', String(s === String(val)));
      });
    };
    const qpsInp = U.input({
      num: true,
      im: 'numeric',
      value: pickedQps,
      onInput: (val) => {
        pickedQps = val.trim();
        syncQpsPressed(val);
        syncDraftDirty();
      },
      onEnter: () => saveQps(),
    });

    const qpsPresets = el('div', { class: 'gx-quick', role: 'group', 'aria-label': t('ui_net_qps_lbl') },
      [0, 100, 200, 500, 1000].map((val) => {
        const btn = el('button', {
          type: 'button',
          'aria-pressed': String(String(pickedQps) === String(val)),
          text: val === 0 ? `0 (${t('ui_flt_off_short')})` : `${val} qps`,
          onclick: () => {
            pickedQps = String(val);
            qpsInp.value = pickedQps;
            syncQpsPressed(val);
            syncDraftDirty();
          },
        });
        qpsPresetBtns.push([val, btn]);
        return btn;
      }));

    const rotateRootPath = async () => {
      const word = t('ui_ports_word_rotate');
      const confirmed = await typedConfirm({
        title: t('ui_ports_btn_rotate'),
        text: t('ui_ports_rotate_warn'),
        word,
        altWords: ['СМЕНИТЬ', 'ROTATE'],
        okLabel: t('ui_ports_rotate_go'),
      });
      if (!confirmed) return;
      try {
        const res = await ctx.api.post('/path/rotate', { confirm: confirmed }, { busy: t('ui_svc_applying') });
        lastNetOutput = (res && res.data && res.data.output) || '';
        toast(t('ui_ports_rotated_toast'));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      }
    };

    const secProtect = U.sec(
      t('ui_net_protect_title'),
      t('ui_net_protect_desc'),
      [
        U.field(t('ui_net_qps_lbl'), qpsInp, {
          hint: t('ui_net_qps_hint'),
        }),
        qpsPresets,
        U.code(`/${d.doh_path || '—'}`, {
          label: t('ui_ports_sec_path'),
          hint: t('ui_ports_note_path'),
          btns: [U.btn(t('ui_ports_btn_rotate'), 'dsoft', rotateRootPath, { icon: 'arrow-rotate-right' })],
        }),
      ],
      { icon: 'shield' },
    );

    const resetAllNetworkDraft = () => {
      bindDirty = false;
      pickedBindIp = activeBind;
      pickedBindIp6 = activeBind6;
      pickedDohPort = curDohPort;
      pickedDotEnabled = curDotEnabled;
      pickedDotPort = curDotPort;
      pickedQps = String(curQps);
      syncWebuiBind = initSyncWebui;
      dohPortInp.value = pickedDohPort;
      dotPortInp.value = pickedDotPort;
      qpsInp.value = pickedQps;
      syncQpsPressed(pickedQps);
      paintDotSwitch();
      paintBindSection();
      syncSavebar();
    };

    syncSavebar = () => {
      const dirtyNow = isNetworkDirty();
      if (!dirtyNow) {
        removeSavebar();
        return;
      }
      if (activeSavebarEl && activeSavebarEl.isConnected) return;
      const bar = el('div', { class: 'gx-savebar', role: 'region', 'aria-label': t('ui_net_savebar_dirty') },
        el('div', { class: 'gx-savebar__msg' },
          el('span', { class: 'gx-savebar__dot', 'aria-hidden': 'true' }),
          el('span', { text: t('ui_net_savebar_dirty') })),
        el('div', { class: 'gx-savebar__acts' },
          U.btn(t('ui_net_savebar_reset'), 'tertiary', resetAllNetworkDraft, { md: true }),
          U.btn(t('ui_net_savebar_apply'), 'primary', (_ev, btn) => applyNetworkSave(btn), { icon: 'check', md: true })));
      const layers = document.getElementById('layers') || document.body;
      if (layers) layers.append(bar);
      activeSavebarEl = bar;
    };
    syncSavebar();

    host.append(U.row([portsSec, secProtect], { stretch: true, min: '440px' }));

    // 4. TLS Certificate Card (Read-Only Neighbour-Safe + Select Discovered + Issue Let's Encrypt)
    const cb = certBadge(cert.days);
    const sanList = Array.isArray(cert.san)
      ? cert.san.map((x) => String(x || '').trim()).filter(Boolean)
      : String(cert.san || '').split(',').map((x) => x.trim()).filter(Boolean);
    const domLower = String(cert.domain || '').trim().toLowerCase();
    const showSanRow = sanList.length > 0 && !(sanList.length === 1 && sanList[0].toLowerCase() === domLower);
    const hookChip = cert.renew_hook === 'certbot'
      ? U.chip(t('ui_cert_hook_certbot'), 'success')
      : (cert.renew_hook === 'acme_path_unit'
          ? U.chip(t('ui_cert_hook_acme'), 'success')
          : U.chip(t('ui_cert_hook_none'), 'warning'));

    const reloadCert = async (_ev, btn) => {
      if (btn) btn.disabled = true;
      try {
        const res = await ctx.api.post('/cert/reload', {}, { busy: t('ui_svc_applying') });
        lastNetOutput = (res && res.data && res.data.output) || '';
        toast(t('ui_cert_reload_ok'));
        await ctx.refresh();
      } catch (err) {
        toast(err.message, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const reinstallHook = async (_ev, btn) => {
      if (btn) btn.disabled = true;
      try {
        const res = await ctx.api.post('/cert/rehook', {}, { busy: t('ui_svc_applying') });
        lastNetOutput = (res && res.data && res.data.output) || '';
        toast(t('ui_cert_rehook_ok'));
        await ctx.refresh();
      } catch (err) {
        toast(err.message, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    const discoveredItems = Array.isArray(certList.items) ? certList.items : [];
    const usableCerts = discoveredItems.filter((c) => c && c.usable);
    const canSwitchCert = usableCerts.length > 1 || (usableCerts.length === 1 && !usableCerts[0].current);

    const certBlocks = [];
    if (cert.domain) {
      const cleanIssuer = formatCertIssuer(cert.issuer);
      const certKvRows = [
        {
          k: t('ui_cert_row_domain'),
          v: cert.domain,
          mono: true,
          chip: cert.is_wildcard ? U.chip('Wildcard *.domain ★', 'success', { tiny: true }) : null,
        },
        {
          k: t('ui_cert_row_until'),
          v: cert.until ? humanDate(cert.until) : '',
          chip: U.chip(cb[0], cb[1], { tiny: true }),
        },
        {
          k: t('ui_cert_row_issuer'),
          v: cleanIssuer,
          tip: cert.issuer && cert.issuer !== cleanIssuer ? cert.issuer : '',
        },
        showSanRow ? { k: 'SAN', v: sanList.join(', '), mono: true } : null,
        {
          k: t('ui_cert_sec_renew'),
          chip: hookChip,
          s: t('ui_cert_renew_hint'),
          btns: [U.btn(t('ui_cert_btn_rehook'), 'tertiary', reinstallHook, { icon: 'link' })],
        },
      ].filter(Boolean);
      certBlocks.push(U.kv(certKvRows));
      if (cert.cert_path || cert.issuer) {
        const techRows = [
          cert.cert_path ? { k: t('ui_cert_row_file'), v: cert.cert_path, mono: true, tip: cert.cert_path } : null,
          cert.issuer ? { k: t('ui_cert_row_issuer'), v: cert.issuer, mono: true } : null,
        ].filter(Boolean);
        if (techRows.length) {
          certBlocks.push(el('details', { class: 'gx-details' },
            el('summary', { class: 'gx-details__sum' },
              icon('chevron-right', 13, 'gx-details__chev'),
              el('span', { text: t('ui_net_cert_tech_details') })),
            el('div', { class: 'gx-details__body' }, U.kv(techRows))));
        }
      }
    } else if (d.cert_mode === 'ip' || (ctx.overview && ctx.overview.cert_mode === 'ip')) {
      const ipc = d.ip_cert || (ctx.overview && ctx.overview.ip_cert) || {};
      const isLe = ipc.kind === 'le' || ipc.kind === 'ip';
      const ipHost = d.cert_host || (ctx.overview && ctx.overview.cert_host) || location.hostname;
      const hrs = ipc.hours_left != null ? Math.max(0, Math.round(Number(ipc.hours_left))) : 144;
      certBlocks.push(U.kv([
        {
          k: t('ui_ipcert_mode_lbl'),
          v: ipHost,
          mono: true,
          chip: U.chip(
            isLe ? t('ui_ipcert_kind_le', hrs) : t('ui_ipcert_kind_self'),
            isLe ? 'success' : 'warning',
            { tiny: true },
          ),
        },
        {
          k: t('ui_cert_row_until'),
          v: ipc.expires_at ? humanDate(ipc.expires_at) : t('ui_ipcert_renew_hint'),
          s: isLe ? t('ui_ipcert_renew_hint') : (ipc.fingerprint ? `SHA-256: ${ipc.fingerprint}` : ''),
        },
      ]));
    } else {
      certBlocks.push(U.empty('lock', t('ui_cert_no_domain'), ''));
    }

    if (canSwitchCert) {
      const initialCertVal = (usableCerts.find((c) => !c.current) || usableCerts[0]).cert_path;
      let selectedCertPath = initialCertVal;
      const formatCertOption = (c) => {
        const parts = [c.domain];
        const src = cleanCertSource(c.source, c.domain);
        if (src) parts.push(src);
        if (c.days != null && c.days !== '') parts.push(`${c.days} ${t('ui_unit_day')}`);
        if (c.current) parts.push(t('ui_net_cert_current_tag'));
        return parts.join(' · ');
      };
      const certSel = U.select(
        usableCerts.map((c) => ({ v: c.cert_path, l: formatCertOption(c) })),
        selectedCertPath,
        (val) => { selectedCertPath = val; },
      );
      const applyCertSwitch = async (_ev, btn) => {
        if (!selectedCertPath) return;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/cert/select', {
            cert_path: selectedCertPath,
          }, { busy: t('ui_svc_applying') });
          lastNetOutput = (res && res.data && res.data.output) || '';
          toast(t('ui_net_cert_switched'));
          await new Promise((r) => setTimeout(r, 250));
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          toast(err.message, '', 'danger');
        } finally {
          if (btn) btn.disabled = false;
        }
      };
      certBlocks.push(U.field(t('ui_net_cert_switch_lbl'), certSel, {
        btns: [U.btn(t('ui_net_cert_switch_btn'), 'primary', applyCertSwitch, { icon: 'check', md: true })],
      }));
    }

    const activeTargetIp = (activeBind && activeBind !== 'all' && activeBind !== 'none')
      ? activeBind
      : (activeBind === 'none' && activeBind6 && activeBind6 !== 'all' && activeBind6 !== 'none'
        ? activeBind6
        : ((ipv4List.find((x) => x.is_primary) || ipv4List[0] || {}).ip || ''));

    const switchToIpCert = async (_ev, btn) => {
      if (btn) btn.disabled = true;
      const ipLabel = activeTargetIp || location.hostname;
      try {
        const res = await ctx.api.runJob('/cert/ip', { ip: activeTargetIp || '' }, {
          label: t('ui_net_cert_ip_issuing', ipLabel),
        });
        lastNetOutput = (res && res.output) || '';
        if (res && res.state === 'failed') {
          toast(lastNetOutput.split('\n').filter(Boolean).pop() || t('ui_log_check_failed'), '', 'danger');
          return;
        }
        toast(t('ui_net_cert_ip_ok', ipLabel));
        await new Promise((r) => setTimeout(r, 250));
        await ctx.refresh();
        if (ctx.refreshShell) ctx.refreshShell();
      } catch (err) {
        toast(err.message, '', 'danger');
      } finally {
        if (btn) btn.disabled = false;
      }
    };

    host.append(U.sec(
      t('ui_cert_title'),
      t('ui_cert_sec_renew_note'),
      certBlocks,
      {
        icon: 'lock',
        acts: [
          U.btn(
            t('ui_net_cert_issue_short'),
            cert.domain ? 'tertiary' : 'primary',
            () => openIssueCertDrawer(ctx, certList.suggested_domain || '', activeTargetIp),
            { icon: 'plus', tip: t('ui_net_cert_issue_btn') },
          ),
          U.btn(
            d.cert_mode === 'ip' ? t('ui_net_cert_renew_ip_btn') : t('ui_net_cert_switch_ip_btn'),
            'tertiary',
            switchToIpCert,
            { icon: 'shield-check' },
          ),
          ...(cert.domain ? [
            U.btn(t('ui_btn_refresh'), 'tertiary', reloadCert, { icon: 'arrow-rotate-right', tip: t('ui_cert_btn_reload') }),
          ] : []),
        ],
      },
    ));

    if (lastNetOutput) {
      host.append(U.term(lastNetOutput, { title: 'network / dnsdist' }));
    }
  },
};
