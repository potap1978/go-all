// Declarative device & router setup guide view-models for goDNS pro Connect Modal.
// Pure data builders (zero DOM dependencies) producing structured steps, UI breadcrumb paths,
// copyable fields, escaped CLI commands, downloadable files, Undo instructions, and QR options.

import { t, getLang } from './i18n.js';

export const PLATFORMS = [
  { id: 'ios', labelKey: 'ui_cm_plat_ios' },
  { id: 'android', labelKey: 'ui_cm_plat_android' },
  { id: 'windows', labelKey: 'ui_cm_plat_windows' },
  { id: 'macos', labelKey: 'ui_cm_plat_macos' },
  { id: 'linux', labelKey: 'ui_cm_plat_linux' },
  { id: 'browsers', labelKey: 'ui_cm_plat_browsers' },
];

export const ROUTERS = [
  { id: 'keenetic', label: 'Keenetic / Netcraze', short: 'Keenetic' },
  { id: 'mikrotik', label: 'MikroTik (RouterOS)', short: 'MikroTik' },
  { id: 'openwrt', label: 'OpenWrt', short: 'OpenWrt' },
  { id: 'asus', label: 'ASUS / Merlin', short: 'ASUS' },
  { id: 'tplink', label: 'TP-Link', short: 'TP-Link' },
];

export const BROWSERS = [
  { id: 'chrome', label: 'Chrome / Edge / Brave' },
  { id: 'firefox', label: 'Firefox' },
  { id: 'safari', label: 'Safari' },
];

const ROUTER_IDS = new Set(ROUTERS.map((r) => r.id));
const BROWSER_IDS = new Set(BROWSERS.map((b) => b.id));

export function isRouterPlatform(id) {
  return ROUTER_IDS.has(String(id || ''));
}

export function normalizeBrowserId(id) {
  const s = String(id || '');
  return BROWSER_IDS.has(s) ? s : 'chrome';
}

export function routerMeta(id) {
  return ROUTERS.find((r) => r.id === id) || ROUTERS[0];
}

export function detectInitialPlatform() {
  if (typeof navigator === 'undefined') return 'ios';
  const ua = String(navigator.userAgent || '');
  if (/iPhone|iPad|iPod/i.test(ua)) return 'ios';
  if (/Android/i.test(ua)) return 'android';
  if (/Macintosh|Mac OS X/i.test(ua)) return 'macos';
  if (/Windows/i.test(ua)) return 'windows';
  if (/Linux/i.test(ua)) return 'linux';
  return 'ios';
}

function stripCtl(raw) {
  return String(raw || '').replace(/[\x00-\x1f\x7f]/g, '');
}

function safeIpLiteral(raw) {
  const s = stripCtl(raw).trim();
  return /^[0-9a-fA-F:.]+$/.test(s) ? s : '';
}

export function escapeRouterOsStr(raw) {
  return stripCtl(raw)
    .replace(/\\/g, '\\\\')
    .replace(/"/g, '\\"')
    .replace(/\$/g, '\\$');
}

export function escapeShellSingle(raw) {
  return `'${stripCtl(raw).replace(/'/g, "'\\''")}'`;
}

function escapePsSingle(raw) {
  return `'${stripCtl(raw).replace(/'/g, "''")}'`;
}

function extractHost(urlStr) {
  try {
    return new URL(String(urlStr || '')).hostname.replace(/^\[|\]$/g, '');
  } catch (e) {
    return '';
  }
}

function isIpLiteral(host) {
  if (!host) return false;
  return /^\d{1,3}(?:\.\d{1,3}){3}$/.test(host) || host.includes(':');
}

function safeCliToken(raw) {
  return stripCtl(raw).replace(/\s+/g, '');
}

export function buildMikrotikRsc(conn) {
  const dohUrl = stripCtl((conn && conn.doh_url) || '').trim();
  const host = extractHost(dohUrl);
  const srvIp = safeIpLiteral(conn && conn.server_ip);
  const srvIp6 = safeIpLiteral(conn && conn.server_ip6);
  const lines = [
    '# goDNS pro — MikroTik RouterOS 7.23+ DNS-over-HTTPS',
    '/tool/fetch url="https://letsencrypt.org/certs/isrgrootx1.pem"',
    '/certificate/import file-name=isrgrootx1.pem passphrase=""',
  ];
  if (host && !isIpLiteral(host) && (srvIp || srvIp6)) {
    lines.push(`/ip/dns/static remove [find name="${escapeRouterOsStr(host)}"]`);
    if (srvIp) {
      lines.push(`/ip/dns/static add name="${escapeRouterOsStr(host)}" address="${srvIp}" comment="goDNS pro bootstrap"`);
    }
    if (srvIp6) {
      lines.push(`/ip/dns/static add name="${escapeRouterOsStr(host)}" type=AAAA address="${srvIp6}" comment="goDNS pro bootstrap"`);
    }
  }
  lines.push(`/ip/dns set servers="" use-doh-server="${escapeRouterOsStr(dohUrl)}" verify-doh-cert=yes allow-remote-requests=yes`);
  lines.push('/ip/dns/cache flush');
  return `${lines.join('\n')}\n`;
}

export function buildKeeneticCli(conn, dotHost) {
  const dohTok = safeCliToken(conn && conn.doh_url);
  const srvIp = safeIpLiteral(conn && conn.server_ip) || safeIpLiteral(conn && conn.server_ip6);
  const hostTok = safeCliToken(dotHost);
  const lines = [];
  if (dohTok) {
    lines.push(`dns-proxy https upstream ${dohTok}`);
  }
  if (hostTok && srvIp) {
    lines.push(`# DoT fallback: dns-proxy tls upstream ${srvIp} sni ${hostTok}`);
  }
  lines.push('system configuration save');
  return lines.join('\n');
}

function buildWindowsPsCmd(conn) {
  const dohUrl = stripCtl((conn && conn.doh_url) || '').trim();
  const srvIp = safeIpLiteral(conn && conn.server_ip) || safeIpLiteral(conn && conn.server_ip6);
  if (!srvIp) {
    return [
      "Remove-DnsClientDohServerAddress -ServerAddress '<SERVER_IP>' -ErrorAction SilentlyContinue",
      `Add-DnsClientDohServerAddress -ServerAddress '<SERVER_IP>' -DohTemplate ${escapePsSingle(dohUrl)} -AllowFallbackToUdp $false -AutoUpgrade $true`,
    ].join('\n');
  }
  return [
    `Remove-DnsClientDohServerAddress -ServerAddress ${escapePsSingle(srvIp)} -ErrorAction SilentlyContinue`,
    `Add-DnsClientDohServerAddress -ServerAddress ${escapePsSingle(srvIp)} -DohTemplate ${escapePsSingle(dohUrl)} -AllowFallbackToUdp $false -AutoUpgrade $true`,
    `Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object { Set-DnsClientServerAddress -InterfaceIndex $_.ifIndex -ServerAddresses ${escapePsSingle(srvIp)} }`,
  ].join('\n');
}

function buildLinuxResolvedCmd(conn, dotHost) {
  const cleanHost = stripCtl(dotHost).trim();
  const srvIp = safeIpLiteral(conn && conn.server_ip) || safeIpLiteral(conn && conn.server_ip6) || cleanHost;
  const line = `${srvIp}#${cleanHost}`;
  return [
    'sudo mkdir -p /etc/systemd/resolved.conf.d',
    `printf '[Resolve]\\nDNS=%s\\nDNSOverTLS=yes\\n' ${escapeShellSingle(line)} | sudo tee /etc/systemd/resolved.conf.d/godns.conf >/dev/null`,
    'sudo systemctl restart systemd-resolved',
  ].join('\n');
}

function buildOpenWrtCmd(conn) {
  const dohUrl = stripCtl((conn && conn.doh_url) || '').trim();
  const srvIp = safeIpLiteral(conn && conn.server_ip) || safeIpLiteral(conn && conn.server_ip6) || '1.1.1.1';
  return [
    'opkg update && opkg install https-dns-proxy luci-app-https-dns-proxy',
    'while uci -q delete https-dns-proxy.@https-dns-proxy[0]; do :; done',
    'uci add https-dns-proxy https-dns-proxy',
    `uci set https-dns-proxy.@https-dns-proxy[-1].resolver_url=${escapeShellSingle(dohUrl)}`,
    `uci set https-dns-proxy.@https-dns-proxy[-1].bootstrap_dns=${escapeShellSingle(srvIp)}`,
    'uci set https-dns-proxy.@https-dns-proxy[-1].listen_addr=\'127.0.0.1\'',
    'uci set https-dns-proxy.@https-dns-proxy[-1].listen_port=\'5053\'',
    'uci commit https-dns-proxy && /etc/init.d/https-dns-proxy restart',
  ].join('\n');
}

function buildQrCatalog(conn, preferOrder, dotEnabled, dotHost) {
  const map = {};
  if (conn.profile_qr_svg) {
    map.profile = {
      id: 'profile',
      label: t('ui_cm_qr_profile'),
      svg: conn.profile_qr_svg,
      caption: t('ui_cm_cap_profile'),
    };
  }
  if (conn.doh_qr_svg) {
    map.doh = {
      id: 'doh',
      label: t('ui_cm_qr_doh'),
      svg: conn.doh_qr_svg,
      caption: t('ui_cm_cap_doh'),
    };
  }
  if (dotEnabled && dotHost && conn.dot_qr_svg) {
    map.dot = {
      id: 'dot',
      label: t('ui_cm_qr_dot'),
      svg: conn.dot_qr_svg,
      caption: t('ui_cm_cap_dot'),
    };
  }
  const ordered = [];
  const seen = new Set();
  preferOrder.forEach((id) => {
    if (map[id] && !seen.has(id)) {
      ordered.push(map[id]);
      seen.add(id);
    }
  });
  if (!ordered.length) {
    Object.keys(map).forEach((id) => ordered.push(map[id]));
  }
  return ordered;
}

function makeCommonFields(conn, dotHost, dotPort, includeIp = false) {
  const f = [];
  if (conn.doh_url) {
    f.push({ k: t('ui_cm_fld_doh'), v: conn.doh_url, mono: true });
  }
  if (dotHost) {
    f.push({ k: t('ui_cm_fld_dot'), v: dotHost, mono: true });
    if (dotPort && dotPort !== '853') {
      f.push({ k: t('ui_cm_fld_port'), v: dotPort, mono: true });
    }
  }
  if (includeIp && conn.server_ip) {
    f.push({ k: t('ui_cm_fld_ip'), v: conn.server_ip, mono: true });
  }
  if (includeIp && conn.server_ip6) {
    f.push({ k: t('ui_cm_fld_ip6'), v: conn.server_ip6, mono: true });
  }
  return f;
}

export function buildGuideModel(platform, mode, rawConn, opts = {}) {
  const en = getLang() === 'en';
  const conn = rawConn || {};
  const isAdmin = Boolean(opts.isAdmin || conn.id === '_admin');
  const dohUrl = String(conn.doh_url || '').trim();
  const dohPort = String(conn.doh_port || opts.dohPort || '443');
  const dotEnabled = Boolean(conn.dot_enabled !== undefined ? conn.dot_enabled : opts.dotEnabled);
  const dotPort = String(conn.dot_port || opts.dotPort || '853');
  const andr = conn.android || {};
  const ios = conn.ios || {};
  const rawDotHost = String(conn.dot_host || (isAdmin ? opts.adminDotAddr : '') || '')
    .trim()
    .replace(/:\d+$/, '');
  const dotHost = dotEnabled ? rawDotHost : '';
  const andrDotHost = dotEnabled && andr.host
    ? String(andr.host).trim().replace(/:\d+$/, '')
    : dotHost;
  const profileUrl = opts.profileHref || '';
  const safeSlug = String(opts.slug || conn.id || 'godns').replace(/[^a-z0-9_-]/gi, '') || 'godns';
  const browserId = normalizeBrowserId(opts.browserId);

  let banner = null;
  if (conn.enabled === false) {
    banner = { tone: 'warning', title: t('ui_cm_paused_title'), text: t('ui_cm_paused_desc') };
  }

  let steps = [];
  let undo = null;
  let subChips = null;
  let extraDetails = null;
  let qrOrder = ['doh', 'dot'];
  const actions = [];

  const addCopyDoh = (kind) => {
    if (dohUrl) {
      actions.push({ id: 'copy-doh', kind, icon: 'copy', label: t('ui_cm_cta_copy_doh'), copyValue: dohUrl });
    }
  };
  const addCopyDot = (hostVal, kind = 'secondary') => {
    if (dotEnabled && hostVal) {
      actions.push({ id: 'copy-dot', kind, icon: 'copy', label: t('ui_cm_cta_copy_dot'), copyValue: hostVal });
    }
  };

  // ── iOS / iPadOS ──────────────────────────────────────────────────────
  if (platform === 'ios') {
    const non443 = dohPort !== '443';
    if (!banner && (non443 || ios.warning)) {
      banner = {
        tone: 'warning',
        title: t('ui_usr_ios_non443_title', dohPort),
        text: ios.warning || t('ui_usr_ios_non443_desc', dohPort),
      };
    } else if (!banner && ios.error) {
      banner = { tone: 'danger', title: ios.error, text: '' };
    }
    if (mode === 'auto') {
      qrOrder = ['profile', 'doh'];
      steps = [
        {
          title: t('ui_cm_ios_s1_t'),
          sub: conn.profile_qr_svg ? t('ui_cm_ios_s1_qr') : t('ui_cm_ios_s1_dl'),
          file: profileUrl ? {
            name: `godns-${safeSlug}.mobileconfig`,
            desc: t('ui_cm_file_apple_desc'),
            href: profileUrl,
            label: t('ui_cm_cta_dl_apple'),
          } : null,
        },
        {
          title: t('ui_cm_ios_s2_t'),
          sub: t('ui_cm_ios_s2_d'),
          path: en
            ? ['Settings', 'Profile Downloaded', 'Install']
            : ['Настройки', 'Профиль загружен', 'Установить'],
          note: t('ui_cm_apple_unverified_note'),
        },
        {
          title: t('ui_cm_ios_s3_t'),
          sub: t('ui_cm_ios_s3_d'),
          path: en
            ? ['Settings', 'General', 'VPN & Device Management', 'DNS', 'goDNS pro']
            : ['Настройки', 'Основные', 'VPN и управление устройством', 'DNS', 'goDNS pro'],
        },
      ];
      if (profileUrl) {
        actions.push({ id: 'dl-apple', kind: 'primary', icon: 'arrow-down-to-line', label: t('ui_cm_cta_dl_apple'), href: profileUrl });
        addCopyDoh('secondary');
      } else {
        addCopyDoh('primary');
      }
      addCopyDot(dotHost, 'secondary');
    } else {
      qrOrder = ['doh', 'profile'];
      steps = [
        { title: t('ui_cm_ios_man_s1_t'), sub: t('ui_cm_ios_man_s1_d') },
        { title: t('ui_cm_ios_man_s2_t'), fields: makeCommonFields(conn, dotHost, dotPort, false) },
      ];
      addCopyDoh('primary');
      addCopyDot(dotHost, 'secondary');
    }
    undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_usr_undo_apple_ios')] };
  }

  // ── macOS ─────────────────────────────────────────────────────────────
  else if (platform === 'macos') {
    const non443 = dohPort !== '443';
    if (!banner && (non443 || ios.warning)) {
      banner = {
        tone: 'warning',
        title: t('ui_usr_ios_non443_title', dohPort),
        text: ios.warning || t('ui_usr_ios_non443_desc', dohPort),
      };
    }
    if (mode === 'auto') {
      qrOrder = ['profile', 'doh'];
      steps = [
        {
          title: t('ui_cm_mac_s1_t'),
          sub: t('ui_cm_mac_s1_d'),
          file: profileUrl ? {
            name: `godns-${safeSlug}.mobileconfig`,
            desc: t('ui_cm_file_apple_desc'),
            href: profileUrl,
            label: t('ui_cm_cta_dl_apple'),
          } : null,
        },
        {
          title: t('ui_cm_mac_s2_t'),
          sub: t('ui_cm_mac_s2_d'),
          path: en
            ? ['System Settings', 'General', 'Device Management', 'goDNS pro', 'Install']
            : ['Системные настройки', 'Основные', 'Управление устройством', 'goDNS pro', 'Установить'],
          note: t('ui_cm_apple_unverified_note'),
        },
        { title: t('ui_cm_mac_s3_t'), sub: t('ui_cm_mac_s3_d') },
      ];
      if (profileUrl) {
        actions.push({ id: 'dl-apple', kind: 'primary', icon: 'arrow-down-to-line', label: t('ui_cm_cta_dl_apple'), href: profileUrl });
        addCopyDoh('secondary');
      } else {
        addCopyDoh('primary');
      }
      addCopyDot(dotHost, 'secondary');
    } else {
      qrOrder = ['doh', 'profile'];
      steps = [
        { title: t('ui_cm_mac_man_s1_t'), sub: t('ui_cm_mac_man_s1_d'), fields: makeCommonFields(conn, dotHost, dotPort, false) },
      ];
      addCopyDoh('primary');
      addCopyDot(dotHost, 'secondary');
    }
    undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_usr_undo_apple_mac')] };
  }

  // ── Android ───────────────────────────────────────────────────────────
  else if (platform === 'android') {
    const canDot = dotEnabled && (andr.state === 'ok' || andr.state === 'shared') && Boolean(andrDotHost);
    if (!banner) {
      if (dotEnabled && andr.state === 'shared' && andrDotHost) {
        banner = { tone: 'accent', title: t('ui_usr_android_shared_title'), text: t('ui_usr_android_shared_desc') };
      } else if (andr.state === 'badport') {
        banner = { tone: 'warning', title: t('ui_cn_qr_android_badport', andr.port || dotPort), text: t('ui_usr_android_doh_fallback') };
      } else if (!canDot) {
        banner = { tone: 'accent', title: t('ui_cn_qr_android_nodot'), text: t('ui_usr_android_doh_fallback') };
      }
    }
    if (mode === 'auto' && canDot) {
      qrOrder = ['dot', 'doh'];
      steps = [
        {
          title: t('ui_cm_and_s1_t'),
          sub: t('ui_cm_and_s1_d'),
          path: en
            ? ['Settings', 'Network & internet', 'Private DNS']
            : ['Настройки', 'Сеть и интернет', 'Частный DNS'],
        },
        {
          title: t('ui_cm_and_s2_t'),
          sub: t('ui_cm_and_s2_d'),
          fields: [{ k: t('ui_cm_fld_dot'), v: andrDotHost, mono: true }],
        },
        {
          title: t('ui_cm_and_s3_t'),
          sub: t('ui_cm_and_s3_d'),
          fields: dohUrl ? [{ k: t('ui_cm_fld_doh'), v: dohUrl, mono: true }] : [],
          note: t('ui_cm_and_sni_browser_note'),
        },
      ];
      addCopyDot(andrDotHost, 'primary');
      addCopyDoh('secondary');
    } else if (mode === 'auto') {
      qrOrder = ['doh'];
      steps = [
        { title: t('ui_cm_and_app_s1_t'), sub: t('ui_cm_and_app_s1_d') },
        { title: t('ui_cm_and_app_s2_t'), fields: dohUrl ? [{ k: t('ui_cm_fld_doh'), v: dohUrl, mono: true }] : [] },
      ];
      addCopyDoh('primary');
    } else {
      qrOrder = canDot ? ['dot', 'doh'] : ['doh'];
      steps = [
        { title: t('ui_cm_and_man_s1_t'), fields: makeCommonFields(conn, andrDotHost, dotPort, false) },
        {
          title: t('ui_cm_and_man_s2_t'),
          path: en
            ? ['Chrome', 'Settings', 'Privacy & security', 'Use secure DNS', 'With Custom']
            : ['Chrome', 'Настройки', 'Конфиденциальность и безопасность', 'Безопасный DNS', 'Другой'],
          note: t('ui_cm_and_sni_browser_note'),
        },
      ];
      addCopyDoh('primary');
      addCopyDot(andrDotHost, 'secondary');
    }
    undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_usr_undo_android')] };
  }

  // ── Windows ───────────────────────────────────────────────────────────
  else if (platform === 'windows') {
    if (!banner && dohPort !== '443') {
      banner = { tone: 'warning', title: t('ui_cm_win_non443_t'), text: t('ui_cm_win_non443_d', dohPort) };
    }
    qrOrder = ['doh'];
    if (mode === 'auto') {
      steps = [
        {
          title: t('ui_cm_win_s1_t'),
          sub: t('ui_cm_win_s1_d'),
          code: { title: 'PowerShell (Admin)', text: buildWindowsPsCmd(conn) },
        },
        {
          title: t('ui_cm_win_s2_t'),
          sub: t('ui_cm_win_s2_d'),
          path: en
            ? ['Settings', 'Network & internet', 'Wi-Fi / Ethernet', 'DNS server assignment', 'Edit']
            : ['Параметры', 'Сеть и интернет', 'Wi-Fi / Ethernet', 'Назначение DNS-сервера', 'Изменить'],
        },
      ];
    } else {
      steps = [
        {
          title: t('ui_cm_win_man_s1_t'),
          path: en
            ? ['Settings', 'Network & internet', 'Wi-Fi / Ethernet', 'DNS server assignment', 'Manual', 'IPv4']
            : ['Параметры', 'Сеть и интернет', 'Wi-Fi / Ethernet', 'Назначение DNS-сервера', 'Вручную', 'IPv4'],
        },
        {
          title: t('ui_cm_win_man_s2_t'),
          fields: makeCommonFields(conn, dotHost, dotPort, true),
        },
      ];
    }
    addCopyDoh('primary');
    addCopyDot(dotHost, 'secondary');
    const winSrvIp = safeIpLiteral(conn.server_ip) || safeIpLiteral(conn.server_ip6);
    const winRmCmd = `PowerShell: Remove-DnsClientDohServerAddress -ServerAddress ${winSrvIp ? escapePsSingle(winSrvIp) : "'<SERVER_IP>'"} -ErrorAction SilentlyContinue`;
    undo = { title: t('ui_cm_undo_toggle'), items: [winRmCmd, t('ui_cm_win_undo_1'), t('ui_cm_win_undo_2')] };
  }

  // ── Linux ─────────────────────────────────────────────────────────────
  else if (platform === 'linux') {
    qrOrder = dotHost ? ['doh', 'dot'] : ['doh'];
    if (mode === 'auto') {
      if (dotHost) {
        steps = [
          {
            title: t('ui_cm_lin_s1_dot_t'),
            sub: t('ui_cm_lin_s1_dot_d'),
            code: { title: 'systemd-resolved (DoT)', text: buildLinuxResolvedCmd(conn, dotHost) },
          },
          {
            title: t('ui_cm_lin_s2_t'),
            code: { title: 'verify', text: 'resolvectl status && resolvectl query example.com' },
          },
        ];
      } else {
        steps = [
          {
            title: t('ui_cm_lin_s1_doh_t'),
            sub: t('ui_cm_lin_s1_doh_d'),
            fields: makeCommonFields(conn, '', dotPort, true),
            code: { title: 'curl DoH test', text: `curl -sS --http2 -H 'accept: application/dns-json' ${escapeShellSingle(`${dohUrl}?name=example.com&type=A`)}` },
          },
        ];
      }
    } else {
      steps = [
        { title: t('ui_cm_lin_man_s1_t'), fields: makeCommonFields(conn, dotHost, dotPort, true) },
      ];
    }
    addCopyDoh('primary');
    addCopyDot(dotHost, 'secondary');
    undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_cm_lin_undo_1')] };
  }

  // ── Browsers ──────────────────────────────────────────────────────────
  else if (platform === 'browsers') {
    subChips = {
      label: t('ui_cm_br_pick'),
      activeId: browserId,
      items: BROWSERS,
    };
    if (browserId === 'firefox') {
      qrOrder = ['doh'];
      steps = [
        {
          title: t('ui_cm_br_s2_t'),
          sub: t('ui_cm_br_s2_d'),
          path: en
            ? ['Settings', 'Privacy & Security', 'DNS over HTTPS', 'Max Protection', 'Custom']
            : ['Настройки', 'Приватность и защита', 'DNS через HTTPS', 'Максимальная защита', 'Другой'],
        },
        {
          title: t('ui_cm_br_ff_s2_t'),
          fields: dohUrl ? [{ k: t('ui_cm_fld_doh'), v: dohUrl, mono: true }] : [],
        },
      ];
      addCopyDoh('primary');
      undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_cm_br_ff_undo')] };
    } else if (browserId === 'safari') {
      if (!banner) {
        banner = { tone: 'accent', title: t('ui_cm_br_sf_note_t'), text: t('ui_cm_br_sf_note_d') };
      }
      qrOrder = ['profile', 'doh'];
      steps = [
        {
          title: t('ui_cm_br_sf_s1_t'),
          sub: t('ui_cm_br_sf_s1_d'),
          file: profileUrl ? {
            name: `godns-${safeSlug}.mobileconfig`,
            desc: t('ui_cm_file_apple_desc'),
            href: profileUrl,
            label: t('ui_cm_cta_dl_apple'),
          } : null,
          note: t('ui_cm_apple_unverified_note'),
        },
        {
          title: t('ui_cm_br_sf_s2_t'),
          sub: t('ui_cm_br_sf_s2_d'),
          path: en
            ? ['Settings', 'Apple ID', 'iCloud', 'Private Relay']
            : ['Настройки', 'Apple ID', 'iCloud', 'Частный узел'],
        },
      ];
      if (profileUrl) {
        actions.push({ id: 'dl-apple', kind: 'primary', icon: 'arrow-down-to-line', label: t('ui_cm_cta_dl_apple'), href: profileUrl });
        addCopyDoh('secondary');
      } else {
        addCopyDoh('primary');
      }
      undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_usr_undo_apple_ios'), t('ui_usr_undo_apple_mac')] };
    } else {
      qrOrder = ['doh'];
      steps = [
        {
          title: t('ui_cm_br_s1_t'),
          sub: t('ui_cm_br_s1_d'),
          path: en
            ? ['Settings', 'Privacy and security', 'Security', 'Use secure DNS', 'With Custom']
            : ['Настройки', 'Конфиденциальность и безопасность', 'Безопасность', 'Безопасный DNS', 'Другой'],
          note: t('ui_cm_br_ch_note'),
        },
        {
          title: t('ui_cm_br_ch_s2_t'),
          fields: dohUrl ? [{ k: t('ui_cm_fld_doh'), v: dohUrl, mono: true }] : [],
        },
      ];
      addCopyDoh('primary');
      undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_cm_br_undo_1')] };
    }
  }

  // ── Routers ───────────────────────────────────────────────────────────
  else if (platform === 'keenetic') {
    if (!banner && dohPort !== '443') {
      banner = {
        tone: 'warning',
        title: t('ui_cm_rt_keen_non443_t'),
        text: dotHost
          ? t('ui_cm_rt_keen_non443_dot', dohPort, dotHost)
          : t('ui_cm_rt_keen_non443_nodot', dohPort),
      };
    }
    qrOrder = dotHost ? ['doh', 'dot'] : ['doh'];
    steps = [
      {
        title: t('ui_cm_rt_keen_s1_t'),
        sub: t('ui_cm_rt_keen_s1_d'),
        path: en
          ? ['Internet Safety', 'DNS Configuration', 'Add Server', 'DNS-over-HTTPS']
          : ['Интернет-фильтры', 'Настройка DNS', 'Добавить сервер', 'DNS-over-HTTPS'],
      },
      {
        title: t('ui_cm_rt_keen_s2_t'),
        sub: t('ui_cm_rt_keen_s2_d'),
        fields: makeCommonFields(conn, dotHost, dotPort, mode === 'manual'),
      },
    ];
    const keenCliText = buildKeeneticCli(conn, dotHost);
    if (keenCliText) {
      extraDetails = {
        title: t('ui_cm_rt_keen_cli_toggle'),
        code: { title: 'Keenetic CLI', text: keenCliText },
      };
    }
    addCopyDoh('primary');
    addCopyDot(dotHost, 'secondary');
    const dohCliTok = safeCliToken(dohUrl);
    const keenUndoItems = [t('ui_cm_rt_keen_undo')];
    if (dohCliTok) {
      keenUndoItems.push(t('ui_cm_rt_keen_undo_cli', `no dns-proxy https upstream ${dohCliTok}`));
      keenUndoItems.push('system configuration save');
    }
    undo = { title: t('ui_cm_undo_toggle'), items: keenUndoItems };
  }

  else if (platform === 'mikrotik') {
    if (!banner) {
      banner = {
        tone: 'accent',
        title: t('ui_cm_rt_mt_info_t'),
        text: t('ui_cm_rt_mt_info_d', dohPort),
      };
    }
    const rscName = `godns-${safeSlug}.rsc`;
    const rscText = buildMikrotikRsc(conn);
    qrOrder = ['doh'];
    if (mode === 'auto') {
      steps = [
        {
          title: t('ui_cm_rt_mt_s1_t'),
          sub: t('ui_cm_rt_mt_s1_d'),
          file: {
            name: rscName,
            desc: t('ui_cm_file_rsc_desc'),
            label: t('ui_cm_cta_dl_rsc'),
            downloadText: rscText,
            downloadName: rscName,
          },
          code: { title: 'RouterOS 7.23+ Terminal', text: rscText.trim() },
        },
        {
          title: t('ui_cm_rt_mt_s2_t'),
          sub: t('ui_cm_rt_mt_s2_d'),
          path: ['WinBox', 'Files', 'New Terminal', `/import ${rscName}`],
        },
      ];
      actions.push({
        id: 'dl-rsc',
        kind: 'primary',
        icon: 'arrow-down-to-line',
        label: t('ui_cm_cta_dl_rsc'),
        downloadText: rscText,
        downloadName: rscName,
      });
      addCopyDoh('secondary');
    } else {
      steps = [
        { title: t('ui_cm_rt_mt_man_s1_t'), path: ['WinBox / WebFig', 'IP', 'DNS'] },
        { title: t('ui_cm_rt_mt_man_s2_t'), fields: makeCommonFields(conn, '', dotPort, true) },
      ];
      addCopyDoh('primary');
    }
    undo = {
      title: t('ui_cm_undo_toggle'),
      items: [
        t('ui_cm_rt_mt_undo'),
        '/ip/dns set use-doh-server="" verify-doh-cert=no',
        '/ip/dns/static remove [find comment="goDNS pro bootstrap"]',
        '/ip/dns/cache flush',
      ],
    };
  }

  else if (platform === 'openwrt') {
    qrOrder = ['doh'];
    if (mode === 'auto') {
      steps = [
        {
          title: t('ui_cm_rt_ow_s1_t'),
          sub: t('ui_cm_rt_ow_s1_d'),
          code: { title: 'OpenWrt SSH (uci)', text: buildOpenWrtCmd(conn) },
        },
        {
          title: t('ui_cm_rt_ow_s2_t'),
          path: ['LuCI', 'Services', 'HTTPS DNS Proxy'],
        },
      ];
    } else {
      steps = [
        {
          title: t('ui_cm_rt_ow_man_s1_t'),
          path: ['LuCI', 'Services', 'HTTPS DNS Proxy'],
          fields: makeCommonFields(conn, '', dotPort, true),
        },
      ];
    }
    addCopyDoh('primary');
    undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_cm_rt_ow_undo')] };
  }

  else if (platform === 'asus') {
    const hasDotDomain = Boolean(dotHost && !isIpLiteral(dotHost));
    if (!banner && !hasDotDomain) {
      banner = { tone: 'warning', title: t('ui_cm_rt_asus_nodot_t'), text: t('ui_cm_rt_asus_nodot_d') };
    }
    qrOrder = hasDotDomain ? ['dot', 'doh'] : ['doh'];
    steps = [
      {
        title: t('ui_cm_rt_asus_s1_t'),
        path: en
          ? ['WAN', 'Internet Connection', 'WAN DNS Setting', 'DNS Privacy Protocol', 'DNS-over-TLS']
          : ['WAN', 'Интернет-соединение', 'Настройки DNS', 'DNS Privacy Protocol', 'DNS-over-TLS'],
      },
      {
        title: t('ui_cm_rt_asus_s2_t'),
        fields: [
          conn.server_ip ? { k: t('ui_cm_fld_ip'), v: conn.server_ip, mono: true } : null,
          dotHost ? { k: t('ui_cm_fld_dot'), v: dotHost, mono: true } : null,
          { k: t('ui_cm_fld_port'), v: dotPort || '853', mono: true },
          dohUrl ? { k: t('ui_cm_fld_doh'), v: dohUrl, mono: true } : null,
        ].filter(Boolean),
      },
    ];
    if (dotHost) {
      addCopyDot(dotHost, 'primary');
      addCopyDoh('secondary');
    } else {
      addCopyDoh('primary');
    }
    undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_cm_rt_asus_undo')] };
  }

  else if (platform === 'tplink') {
    if (!banner) {
      banner = { tone: 'accent', title: t('ui_cm_rt_tp_note_t'), text: t('ui_cm_rt_tp_note_d') };
    }
    qrOrder = dotHost ? ['doh', 'dot'] : ['doh'];
    steps = [
      {
        title: t('ui_cm_rt_tp_s1_t'),
        path: ['Advanced', 'Network', 'Internet', 'DNS-over-HTTPS'],
        fields: makeCommonFields(conn, dotHost, dotPort, true),
      },
    ];
    addCopyDoh('primary');
    addCopyDot(dotHost, 'secondary');
    undo = { title: t('ui_cm_undo_toggle'), items: [t('ui_cm_rt_tp_undo')] };
  }

  const qrOptions = buildQrCatalog(conn, qrOrder, dotEnabled, dotHost);
  return {
    platform,
    mode,
    banner,
    subChips,
    steps,
    extraDetails,
    undo,
    qrOptions,
    defaultQrId: qrOptions.length ? qrOptions[0].id : '',
    actions,
  };
}
