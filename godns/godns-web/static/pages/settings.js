// Settings & Backups page for goDNS pro v1.1.0.
// Sub-tabs:
//   1. Panel Access ("Вход в панель") — External HTTPS Domain card (URL, Copy, QR, toggle, rotate path),
//      Local SSH Tunnel card (ssh -L command, local URL, /etc/godns/webui/token path note, trust tunnel toggle),
//      and 3 Login Method status tiles (Admin Password with Change Password drawer + 🎲 generator,
//      Telegram Bot 2FA Code, Telegram Mini App).
//   2. Backups ("Резервные копии") — Create backup now, automatic schedule, prune, archive list & Restore.
//   3. Appearance ("Вид") — Full theme/accent/density/cards/radius customizer persisted to /api/appearance.
//   4. Language & About ("О программе") — RU/EN switch, version 1.1.0, dnsdist architecture & SSH reference.

import { t, getLang, setLang } from '../i18n.js';
import { BASE } from '../api.js';
import { getTgInitData } from '../tg-webapp.js';
import {
  el, icon, U, toast, openDialog, openSheet, typedConfirm,
  humanDate, certBadge, randomSecret, copyText, fmtBytes,
} from '../ui.js';
import { renderAppearanceControls, resetAppearance } from '../appearance.js';

const S = { boot: { via_tunnel: false } };
let activeTab = 'access'; // 'access' | 'updates' | 'backups' | 'look' | 'about'
let bkTermOutput = '';
let updLiveSnap = null;
let updPollTimer = null;
let updReconnectTries = 0;
let updStartVer = '';
let updCheckBusy = false;
let ghBusy = false;
let ghLastCheck = null;

function stopUpdatePoller() {
  if (updPollTimer) {
    clearInterval(updPollTimer);
    updPollTimer = null;
  }
}

function ghReasonText(reason, branch = '') {
  if (reason === 'branch_not_found') return t('ui_gh_err_branch_not_found', branch || 'main');
  if (reason === 'token_needed') return t('ui_gh_err_token_needed');
  if (reason === 'token_invalid') return t('ui_gh_err_token_invalid');
  if (reason === 'rate_limit') return t('ui_gh_err_rate_limit');
  return t('ui_gh_err_network');
}

function updReasonText(reason, branch = '') {
  const r = String(reason || '').trim();
  if (!r) return '';
  if (r === 'sni_down' || r === 'sni_failed' || r === 'sni_liveness_failed') return t('ui_upd_reason_sni_failed');
  if (r === 'engine_failed') return t('ui_upd_reason_engine_failed');
  if (r === 'validate_failed') return t('ui_upd_reason_validate_failed');
  if (['branch_not_found', 'token_needed', 'token_invalid', 'rate_limit', 'network'].includes(r)) {
    return ghReasonText(r, branch);
  }
  return r;
}

function updStatusDetail(snap, branch = '') {
  if (!snap || typeof snap !== 'object') return '';
  const msg = String(snap.message || '').trim();
  const rsn = updReasonText(snap.reason, branch);
  if (msg && rsn && !msg.toLowerCase().includes(rsn.toLowerCase())) {
    return `${msg} — ${rsn}`;
  }
  return msg || rsn || '';
}

const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
const VALID_BK_EXT_RE = /\.(?:tar\.gz|tar\.gz\.enc)$/i;

async function downloadBackupArchive(archiveName) {
  const url = `${BASE}/backups/download?name=${encodeURIComponent(archiveName)}`;
  let tok = '';
  try { tok = sessionStorage.getItem('godns-web-token') || ''; } catch (e) { /* ignore */ }
  const initData = getTgInitData();
  const headers = {
    'X-GoDNS-Lang': getLang(),
    ...(tok ? { 'X-GoDNS-Token': tok } : {}),
    ...(initData ? { 'X-Telegram-Init-Data': initData } : {}),
  };
  let resp;
  try {
    resp = await fetch(url, { method: 'GET', headers, credentials: 'same-origin' });
  } catch (e) {
    toast(t('ui_err_offline'), '', 'danger');
    return;
  }
  if (!resp.ok) {
    let msg = t('ui_err_http', resp.status);
    try {
      const j = await resp.json();
      if (j && (j.detail || j.error)) msg = String(j.detail || j.error);
    } catch (e) { /* non-json error */ }
    toast(msg, '', 'danger');
    return;
  }
  const blob = await resp.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objUrl;
  a.download = archiveName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 2000);
  toast(t('ui_bk_dl_started', archiveName));
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const raw = String(reader.result || '');
      const comma = raw.indexOf(',');
      resolve(comma >= 0 ? raw.slice(comma + 1) : raw);
    };
    reader.onerror = () => reject(new Error(t('ui_err_http', 400)));
    reader.readAsDataURL(file);
  });
}

function openBackupUploadDrawer(ctx) {
  let pickedFile = null;
  let isEnc = false;
  const acceptedWords = Array.from(new Set([t('ui_bk_word_restore'), 'ВОССТАНОВИТЬ', 'RESTORE']));

  const fileInput = el('input', {
    type: 'file',
    class: 'gx-bk-fileinp',
    accept: '.gz,.tar.gz,.enc,application/gzip,application/octet-stream',
  });
  const pwdInp = U.input({
    type: 'password',
    mono: true,
    ac: 'off',
    ph: t('ui_bk_up_pwd_ph'),
  });
  const confInp = U.input({
    mono: true,
    ac: 'off',
    ph: t('ui_bk_word_restore'),
  });
  confInp.setAttribute('autocapitalize', 'off');
  confInp.setAttribute('autocorrect', 'off');

  const fileInfoEl = el('div', { class: 'gx-bk-picked', hidden: true });
  const pwdWrap = el('div', { hidden: true },
    U.field(t('ui_bk_up_pwd_lbl'), pwdInp, { hint: t('ui_bk_up_pwd_hint') }));
  const errSlot = el('div');

  const sh = openSheet({
    title: t('ui_bk_up_title'),
    sub: t('ui_bk_up_sub'),
    icon: 'hard-drive',
  });

  let submitBtn = null;

  const syncCanSubmit = () => {
    if (!submitBtn) return;
    const wordOk = acceptedWords.includes(confInp.value.trim());
    confInp.classList.toggle('is-good', wordOk);
    const pwdOk = !isEnc || Boolean(pwdInp.value.trim());
    submitBtn.disabled = !(pickedFile && wordOk && pwdOk);
  };

  const handlePickedFile = (file) => {
    errSlot.textContent = '';
    pickedFile = null;
    isEnc = false;
    fileInfoEl.hidden = true;
    pwdWrap.hidden = true;
    if (!file) {
      syncCanSubmit();
      return;
    }
    const nm = String(file.name || '').trim();
    if (!VALID_BK_EXT_RE.test(nm)) {
      errSlot.append(U.al('danger', t('ui_bk_up_err_ext'), nm));
      syncCanSubmit();
      return;
    }
    if (Number(file.size) > MAX_UPLOAD_BYTES) {
      errSlot.append(U.al('danger', t('ui_bk_up_err_size'), `${nm} (${fmtBytes(file.size)})`));
      syncCanSubmit();
      return;
    }
    pickedFile = file;
    isEnc = /\.enc$/i.test(nm);
    fileInfoEl.textContent = '';
    const fileInfoNodes = [
      icon('file-text', 15),
      el('span', { class: 'gx-bk-picked__name gx-mono', text: nm, title: nm }),
      U.chip(fmtBytes(file.size), 'default', { tiny: true, mono: true, nodot: true }),
      isEnc ? U.chip(t('ui_bk_badge_encrypted'), 'warning', { tiny: true, nodot: true }) : null,
    ].filter(Boolean);
    fileInfoEl.append(...fileInfoNodes);
    fileInfoEl.hidden = false;
    pwdWrap.hidden = !isEnc;
    syncCanSubmit();
    if (isEnc) setTimeout(() => pwdInp.focus(), 30);
    else setTimeout(() => confInp.focus(), 30);
  };

  fileInput.addEventListener('change', () => {
    const f = fileInput.files && fileInput.files[0];
    handlePickedFile(f || null);
  });
  pwdInp.addEventListener('input', syncCanSubmit);
  confInp.addEventListener('input', syncCanSubmit);

  const dropZone = el('div', { class: 'gx-bk-drop' },
    el('span', { class: 'gx-bk-drop__ic' }, icon('hard-drive', 20)),
    el('div', { class: 'gx-bk-drop__t', text: t('ui_bk_up_pick') }),
    U.btn(t('ui_bk_up_pick_btn'), 'tertiary', () => fileInput.click(), { icon: 'file-text' }),
    fileInput,
    fileInfoEl);

  const doUpload = async (_ev, btn) => {
    if (!pickedFile) return;
    const pwdVal = pwdInp.value;
    if (isEnc && !pwdVal.trim()) {
      errSlot.textContent = '';
      errSlot.append(U.al('danger', t('ui_bk_up_err_pwd'), ''));
      pwdInp.focus();
      return;
    }
    errSlot.textContent = '';
    if (btn) btn.disabled = true;
    try {
      const b64 = await readFileAsBase64(pickedFile);
      const res = await ctx.api.post('/backups/upload', {
        filename: pickedFile.name,
        content_b64: b64,
        password: isEnc ? pwdVal : '',
      }, { busy: t('ui_bk_up_uploading', pickedFile.name) });
      bkTermOutput = (res && res.data && res.data.output) || '';
      toast(t('ui_bk_up_done'));
      sh.close();
      await ctx.refresh();
      if (ctx.refreshShell) ctx.refreshShell();
    } catch (err) {
      errSlot.textContent = '';
      errSlot.append(U.al('danger', (err && err.message) || t('ui_err_http', 500), ''));
      if (btn) btn.disabled = false;
      syncCanSubmit();
    }
  };

  submitBtn = U.btn(t('ui_bk_up_go'), 'danger', doUpload, { icon: 'arrow-rotate-left', md: true, ml: true, dis: true });

  sh.body.append(el('div', { class: 'gx-plain' },
    errSlot,
    dropZone,
    pwdWrap,
    U.al('warning', '', t('ui_bk_restore_hint')),
    U.field(t('ui_dlg_type_word'), confInp, { word: t('ui_bk_word_restore') })));

  sh.setFoot([
    U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => sh.close(), { md: true }),
    submitBtn,
  ]);
}

const SVC_UNIT_LABEL_KEY = {
  dnsdist: 'ui_svc_unit_dnsdist',
  'godns-web': 'ui_svc_unit_web',
  'godns-sni': 'ui_svc_unit_sni',
  'godns-bot': 'ui_svc_unit_bot',
  'godns-ipcert.timer': 'ui_svc_unit_ipcert',
  'godns-filters-update.timer': 'ui_svc_unit_filters',
  'warp-svc': 'ui_svc_unit_warp',
};

function isWarpStandbyUnit(u, ov) {
  if (!u || u.id !== 'warp-svc') return false;
  if (u.standby) return true;
  const st = String(u.state || '').trim().toLowerCase();
  if (st !== 'active') return false;
  const sniSum = (ov && ov.sni_summary) || null;
  if (!sniSum) return false;
  const warpSelected = Boolean(
    sniSum.enabled
    && (sniSum.exit_mode === 'warp' || Number(sniSum.warp_presets_count || 0) > 0),
  );
  return !warpSelected;
}

function renderServiceUnitsStrip(units, ov = null) {
  const list = Array.isArray(units) ? units : [];
  const grid = el('div', { class: 'gx-svcunits' });
  list.forEach((u) => {
    if (!u || !u.id) return;
    const isAct = Boolean(u.active);
    const isInst = Boolean(u.installed);
    const isStandby = isWarpStandbyUnit(u, ov);
    const labelKey = SVC_UNIT_LABEL_KEY[u.id];
    const nameTxt = labelKey ? t(labelKey) : String(u.id);
    const warpPort = Number(u.port || u.socks_port) || 40000;
    let dotCls = isAct ? 'gx-svcdot--on' : (isInst ? 'gx-svcdot--warn' : 'gx-svcdot--off');
    let stLbl = isAct
      ? t('ui_svc_unit_active')
      : (isInst ? t('ui_svc_unit_stopped') : t('ui_svc_unit_not_inst'));
    let unitCls = `gx-svcunit${isAct ? ' is-on' : (!isInst ? ' is-off' : ' is-warn')}`;
    let statusCls = 'gx-svcunit__s';
    if (isStandby) {
      dotCls = 'gx-svcdot--on gx-svcdot--accent';
      stLbl = t('ui_svc_warp_ready_standby', warpPort);
      unitCls = 'gx-svcunit is-on';
      statusCls = 'gx-svcunit__s gx-svcunit__s--accent';
    }
    const tipTxt = `${u.unit || u.id} · ${isStandby ? 'standby' : (u.state || (isAct ? 'active' : 'inactive'))}`;
    grid.append(el('div', { class: unitCls, title: tipTxt, 'data-tone': isStandby ? 'accent' : null },
      el('span', { class: `gx-svcdot ${dotCls}`, 'aria-hidden': 'true' }),
      el('div', { class: 'gx-svcunit__t' },
        el('span', { class: 'gx-svcunit__n', text: nameTxt }),
        el('span', { class: statusCls, text: stLbl }))));
  });
  return grid;
}

function ghSourceLabel(src) {
  const s = String(src ?? '').trim().toLowerCase();
  if (!s || s === 'none' || s === 'null' || s === 'undefined' || s === '-') return '';
  if (s === 'env') return t('ui_gh_src_env');
  if (s === 'goinstaller') return t('ui_gh_src_goinstaller');
  if (s === 'file' || s === 'github.env' || s.endsWith('github.env')) return t('ui_gh_src_file');
  return String(src);
}

function renderInlineMd(rawText) {
  const frag = document.createDocumentFragment();
  const s = String(rawText || '');
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let m;
  while ((m = re.exec(s)) !== null) {
    if (m.index > last) frag.append(document.createTextNode(s.slice(last, m.index)));
    const tok = m[0];
    if (tok.startsWith('**') && tok.endsWith('**')) {
      frag.append(el('strong', { text: tok.slice(2, -2) }));
    } else if (tok.startsWith('`') && tok.endsWith('`')) {
      frag.append(el('code', { class: 'gx-mono', text: tok.slice(1, -1) }));
    }
    last = m.index + tok.length;
  }
  if (last < s.length) frag.append(document.createTextNode(s.slice(last)));
  return frag;
}

const PWD_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%^&*-_=+';

function openQrModal(title, urlText, svgRaw) {
  const dlg = openDialog({
    size: 'sm',
    icon: 'qr-code',
    title,
    blocks: [
      U.qrBox(svgRaw, urlText),
      urlText ? U.code(urlText) : null,
    ],
  });
  dlg.setFoot([
    U.btn(t('ui_lk_done'), 'primary', () => dlg.close(), { md: true, ml: true }),
  ]);
}

function openPasswordDrawer(ctx, pwdInfo) {
  const isSet = Boolean(pwdInfo && pwdInfo.set);
  const localTunnel = Boolean(S.boot && S.boot.via_tunnel);
  let reveal = false;

  const loginInp = U.input({
    mono: true,
    value: (pwdInfo && pwdInfo.login) || 'admin',
    max: 32,
    ac: 'username',
  });
  const curPwdInp = U.input({
    type: 'password',
    mono: true,
    ac: 'current-password',
    ph: localTunnel ? t('ui_acc_pwd_cur_opt_ph') : '••••••••••••',
  });
  const newPwdInp = U.input({
    type: 'password',
    mono: true,
    ac: 'new-password',
    ph: t('ui_acc_pwd_new_ph'),
  });
  const repPwdInp = U.input({
    type: 'password',
    mono: true,
    ac: 'new-password',
    ph: t('ui_acc_pwd_rep_ph'),
  });

  const sh = openSheet({
    title: isSet ? t('ui_acc_pwd_change_title') : t('ui_acc_pwd_set_title'),
    sub: t('ui_acc_pwd_drawer_sub'),
    icon: 'key',
  });

  const toggleReveal = () => {
    reveal = !reveal;
    const tp = reveal ? 'text' : 'password';
    curPwdInp.type = tp;
    newPwdInp.type = tp;
    repPwdInp.type = tp;
  };

  const rollStrongPassword = async () => {
    const generated = randomSecret(20, PWD_ALPHABET);
    newPwdInp.value = generated;
    repPwdInp.value = generated;
    if (!reveal) toggleReveal();
    await copyText(generated, { quiet: true });
    toast(t('ui_acc_pwd_generated_copied'));
  };

  const errSlot = el('div');

  const submit = async (_ev, btn) => {
    const login = loginInp.value.trim() || 'admin';
    const curPwd = curPwdInp.value;
    const newPwd = newPwdInp.value;
    const repPwd = repPwdInp.value;

    if (!/^[A-Za-z0-9_.-]{3,32}$/.test(login)) {
      toast(t('ui_acc_pwd_err_login'), '', 'danger');
      loginInp.focus();
      return;
    }
    if (newPwd.length < 12) {
      toast(t('ui_acc_pwd_err_short'), '', 'danger');
      newPwdInp.focus();
      return;
    }
    if (newPwd !== repPwd) {
      toast(t('ui_acc_pwd_err_mismatch'), '', 'danger');
      repPwdInp.focus();
      return;
    }

    if (btn) btn.disabled = true;
    errSlot.innerHTML = '';
    try {
      await ctx.api.post('/panel/password', {
        login,
        current_password: curPwd,
        new_password: newPwd,
      }, { busy: t('ui_svc_applying') });
      toast(t('ui_acc_pwd_saved_toast'));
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
    U.field(t('ui_acc_pwd_field_login'), loginInp, { hint: t('ui_acc_pwd_field_login_h') }),
    isSet ? U.field(t('ui_acc_pwd_field_cur'), curPwdInp, {
      opt: localTunnel ? t('ui_field_optional') : null,
    }) : null,
    U.field(t('ui_acc_pwd_field_new'), newPwdInp, {
      hint: t('ui_acc_pwd_field_new_h'),
      btns: [
        U.btn('', 'tertiary', toggleReveal, { icon: 'eye', md: true, tip: t('ui_acc_pwd_show_tip') }),
        U.btn(t('ui_usr_btn_dice'), 'tertiary', rollStrongPassword, { icon: 'dice', md: true }),
      ],
    }),
    U.field(t('ui_acc_pwd_field_rep'), repPwdInp),
    U.al('accent', '', t('ui_acc_pwd_scrypt_note'))));

  sh.setFoot([
    U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => sh.close(), { md: true }),
    U.btn(t('ui_btn_save'), 'primary', submit, { icon: 'check', md: true, ml: true }),
  ]);
  setTimeout(() => (isSet && !localTunnel ? curPwdInp : newPwdInp).focus(), 40);
}

export default {
  async load(ctx) {
    const tabParam = ctx.params && ctx.params.get('tab');
    if (tabParam && ['access', 'updates', 'backups', 'look', 'about'].includes(tabParam)) {
      activeTab = tabParam;
    }
    const [accRes, bkRes, authRes, ghRes, updRes, svcRes] = await Promise.all([
      ctx.api.getQuiet('/panel/access'),
      ctx.api.getQuiet('/backups'),
      ctx.api.getQuiet('/auth/methods'),
      ctx.api.getQuiet('/github'),
      ctx.api.getQuiet('/update/status'),
      ctx.api.getQuiet('/service'),
    ]);
    if (authRes && authRes.data && typeof authRes.data.local_listener === 'boolean') {
      S.boot.via_tunnel = authRes.data.local_listener;
    } else {
      S.boot.via_tunnel = Boolean(ctx && ctx.boot && ctx.boot.via_tunnel);
    }
    const updData = (updRes && updRes.data) || updLiveSnap || {};
    updLiveSnap = updData;
    return {
      access: (accRes && accRes.data) || {},
      backups: (bkRes && bkRes.data) || { items: [], schedule: 'off', keep: 5 },
      github: (ghRes && ghRes.data) || { configured: false, masked: '', branch: 'main', repo: '' },
      update: updData,
      service: (svcRes && svcRes.data) || {},
    };
  },

  render(host, payload, ctx) {
    host.innerHTML = '';
    const tabParam = ctx && ctx.params && ctx.params.get('tab');
    if (tabParam && ['access', 'updates', 'backups', 'look', 'about'].includes(tabParam)) {
      activeTab = tabParam;
    }
    const acc = (payload && payload.access) || {};
    const bk = (payload && payload.backups) || {};
    const gh = (payload && payload.github) || {};
    const upd = updLiveSnap || (payload && payload.update) || {};
    const ov = ctx.overview || {};

    if (activeTab !== 'updates') stopUpdatePoller();

    const switchTab = (nextId) => {
      activeTab = nextId;
      if (ctx.params) ctx.params.set('tab', nextId);
      const nextHash = `#settings?tab=${nextId}`;
      if (typeof ctx.syncHash === 'function') {
        ctx.syncHash(nextHash);
      } else if (location.hash !== nextHash) {
        history.replaceState(null, '', location.pathname + location.search + nextHash);
      }
      this.render(host, payload, ctx);
    };

    const updHasBadge = Boolean(upd.running || (upd.last_check && upd.last_check.update_available));

    const subTabs = U.seg([
      { icon: 'key', label: t('ui_set_tab_access'), on: activeTab === 'access', pick: () => switchTab('access') },
      { icon: 'arrow-down-to-line', label: t('ui_set_tab_updates'), n: updHasBadge ? '↑' : null, on: activeTab === 'updates', pick: () => switchTab('updates') },
      { icon: 'database', label: t('ui_set_tab_backups'), n: Array.isArray(bk.items) ? bk.items.length : null, on: activeTab === 'backups', pick: () => switchTab('backups') },
      { icon: 'palette', label: t('ui_lk_title'), on: activeTab === 'look', pick: () => switchTab('look') },
      { icon: 'circle-info', label: t('ui_set_tab_about'), on: activeTab === 'about', pick: () => switchTab('about') },
    ], { tabs: true, wrap: true });

    host.append(subTabs);

    // ── SUB-TAB 1: PANEL ACCESS ("Вход в панель") ───────────────────────
    if (activeTab === 'access') {
      const saveAccessFlags = async (patch) => {
        const nextPublic = patch.public_enabled !== undefined ? patch.public_enabled : Boolean(acc.public_enabled);
        const nextTrust = patch.trust_tunnel !== undefined ? patch.trust_tunnel : Boolean(acc.trust_tunnel);
        try {
          await ctx.api.post('/panel/access', {
            public_enabled: nextPublic,
            trust_tunnel: nextTrust,
          }, { busy: t('ui_svc_applying') });
          toast(t('ui_acc_saved_toast'));
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const rotatePanelPath = async () => {
        const word = t('ui_ports_word_rotate');
        const confirmed = await typedConfirm({
          title: t('ui_acc_btn_rotate_path'),
          text: t('ui_acc_rotate_path_warn'),
          word,
          altWords: ['СМЕНИТЬ', 'ROTATE'],
          okLabel: t('ui_acc_btn_rotate_path'),
        });
        if (!confirmed) return;
        try {
          const res = await ctx.api.post('/panel/rotate-path', {
            confirm: confirmed,
          }, { busy: t('ui_svc_applying') });
          const nextUrl = res && res.data && res.data.public_url;
          toast(t('ui_acc_path_rotated_toast'));
          if (!Boolean(S.boot && S.boot.via_tunnel) && nextUrl) {
            setTimeout(() => {
              location.href = `${nextUrl.replace(/\/?$/, '/')}#settings?tab=access`;
            }, 600);
            return;
          }
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      // Card A: External HTTPS Domain
      const cb = certBadge(acc.cert_days);
      const httpsBlocks = [];
      if (ov.cert_mode === 'ip') {
        httpsBlocks.push(U.al('accent', '', t('ui_ipcert_acc_note', ov.cert_host || location.hostname), {
          btns: [U.btn(t('ui_ipcert_btn_upgrade'), 'tertiary', () => ctx.go('network'), { icon: 'globe' })],
        }));
      }
      if (!acc.has_cert) {
        httpsBlocks.push(U.al('warning', t('ui_acc_no_cert_title'), t('ui_acc_no_cert_desc')));
      } else if (acc.public_url) {
        httpsBlocks.push(U.code(acc.public_url, {
          label: t('ui_acc_https_url_lbl'),
          hint: t('ui_acc_https_url_hint', acc.webui_bind_ip || '0.0.0.0', acc.webui_port || '9445'),
          btns: acc.public_qr_svg
            ? [U.btn('QR', 'tertiary', () => openQrModal(t('ui_acc_https_card_title'), acc.public_url, acc.public_qr_svg), { icon: 'qr-code' })]
            : [],
        }));
      }

      httpsBlocks.push(
        U.sw(
          t('ui_acc_sw_public'),
          t('ui_acc_sw_public_d'),
          Boolean(acc.public_enabled),
          (v) => saveAccessFlags({ public_enabled: v }),
          { top: true, last: true, dis: !acc.has_cert && !acc.public_enabled },
        ),
        U.btns([
          U.btn(t('ui_acc_btn_rotate_path'), 'dsoft', rotatePanelPath, { icon: 'arrow-rotate-right', md: true }),
        ]),
      );

      const httpsCard = U.sec(
        t('ui_acc_https_card_title'),
        '',
        httpsBlocks,
        {
          icon: 'lock',
          chips: [
            U.chip(acc.public_enabled ? t('ui_nbr_active') : t('ui_flt_off_short'), acc.public_enabled ? 'success' : 'default'),
            acc.has_cert ? U.chip(cb[0], cb[1], { tiny: true }) : null,
          ],
        },
      );

      // Card B: Local SSH Tunnel (127.0.0.1)
      const localUrl = acc.local_url || `http://127.0.0.1:${acc.local_port || '8642'}/`;
      const sshCmd = acc.ssh_tunnel_cmd || `ssh -L ${acc.local_port || '8642'}:127.0.0.1:${acc.local_port || '8642'} root@${acc.domain || 'YOUR_VPS_IP'}`;
      const tokenPath = acc.token_file || '/etc/godns/webui/token';

      const tunnelCard = U.sec(
        t('ui_acc_tunnel_card_title'),
        '',
        [
          U.code(sshCmd, { label: t('ui_acc_ssh_cmd_lbl') }),
          U.code(localUrl, { label: t('ui_acc_local_url_lbl') }),
          U.kv([{
            k: t('ui_acc_token_file_lbl'),
            v: tokenPath,
            mono: true,
            s: t('ui_acc_token_file_hint'),
          }]),
          U.sw(
            t('ui_acc_sw_trust_tunnel'),
            t('ui_acc_sw_trust_tunnel_d'),
            Boolean(acc.trust_tunnel),
            (v) => saveAccessFlags({ trust_tunnel: v }),
            { top: true, last: true },
          ),
        ],
        {
          icon: 'terminal',
          chips: [U.chip(`127.0.0.1:${acc.local_port || '8642'}`, 'accent', { mono: true, nodot: true })],
        },
      );

      host.append(U.row([httpsCard, tunnelCard], { stretch: true, min: '340px' }));

      // 3 Login Method Status Tiles
      const pwd = acc.password || {};
      const bot = acc.bot || {};
      const mini = acc.miniapp || {};

      const methodTiles = U.cards([
        {
          cur: Boolean(pwd.set),
          icon: 'key',
          iconTone: pwd.set ? 'success' : 'warning',
          title: t('ui_acc_m_pwd_title'),
          sub: pwd.set ? `${t('ui_acc_pwd_login_lbl')}: ${pwd.login || 'admin'}` : t('ui_acc_pwd_unset'),
          mono: Boolean(pwd.set),
          chipsR: [
            U.chip(pwd.set ? t('ui_acc_pwd_ready') : t('ui_acc_pwd_unset'), pwd.set ? 'success' : 'warning', { tiny: true }),
          ],
          desc: t('ui_acc_m_pwd_desc'),
          rows: pwd.updated ? [{ k: t('ui_flt_updated_at'), v: humanDate(pwd.updated) }] : [],
          btns: [
            U.btn(
              pwd.set ? t('ui_acc_btn_change_pwd') : t('ui_acc_btn_set_pwd'),
              pwd.set ? 'tertiary' : 'primary',
              () => openPasswordDrawer(ctx, pwd),
              { icon: 'key' },
            ),
          ],
        },
        {
          cur: Boolean(bot.configured),
          icon: 'paper-plane',
          iconTone: bot.configured ? 'success' : '',
          title: t('ui_acc_m_bot_title'),
          sub: bot.configured ? t('ui_acc_bot_admins', bot.admins_count || 0) : t('ui_acc_bot_unset'),
          chipsR: [
            U.chip(bot.configured ? t('ui_nbr_active') : t('ui_flt_off_short'), bot.configured ? 'success' : 'default', { tiny: true }),
          ],
          desc: t('ui_acc_m_bot_desc'),
          rows: [{ k: 'SSH CLI', v: 'sudo godns → 5', mono: true }],
        },
        {
          cur: Boolean(mini.available),
          icon: 'smartphone',
          iconTone: mini.available ? 'success' : '',
          title: 'Telegram Mini App',
          sub: mini.available ? t('ui_acc_mini_ready') : t('ui_acc_mini_needs'),
          chipsR: [
            U.chip(mini.available ? t('ui_nbr_active') : t('ui_flt_off_short'), mini.available ? 'success' : 'default', { tiny: true }),
          ],
          desc: t('ui_acc_m_mini_desc'),
        },
      ]);

      host.append(U.sec(
        t('ui_acc_methods_title'),
        '',
        [methodTiles],
        { icon: 'shield-check' },
      ));
      return;
    }

    // ── SUB-TAB 1B: UPDATES & GITHUB ("Обновление и GitHub") ────────────
    if (activeTab === 'updates') {
      const curVer = upd.version || ov.version || '1.3.15';
      const curBranch = (gh.branch === 'dev' || upd.branch === 'dev') ? 'dev' : 'main';
      const lastChk = upd.last_check || null;
      const liveSlot = el('div', { class: 'gx-plain' });

      const paintLiveBox = () => {
        liveSlot.innerHTML = '';
        const snap = updLiveSnap || upd || {};
        const st = String(snap.state || 'idle');
        const isRunning = Boolean(snap.running) || updReconnectTries > 0;

        if (isRunning) {
          const pct = Math.max(5, Math.min(99, Number(snap.percent) || 15));
          const logMsg = updReconnectTries > 0
            ? t('ui_upd_reconnecting', updReconnectTries)
            : (String(snap.message || '').trim() || String(snap.step || '').trim() || t('ui_upd_started'));
          const barFill = el('div', { class: 'gx-upd-bar__fill', style: `width:${pct}%` });
          liveSlot.append(el('div', { class: 'gx-upd-prog' },
            el('div', { class: 'gx-upd-prog__top' },
              el('span', { class: 'gx-upd-prog__title' },
                el('span', { class: 'gx-spin', 'aria-hidden': 'true' }),
                t('ui_upd_running_title')),
              el('span', { class: 'gx-upd-prog__pct', text: `${pct}%` })),
            el('div', { class: `gx-upd-bar${updReconnectTries > 0 ? ' gx-upd-bar--pulse' : ''}` }, barFill),
            el('div', { class: 'gx-upd-log', text: logMsg })));
          return;
        }

        if (st === 'done' || st === 'finished') {
          const newV = snap.to_version || snap.version || curVer;
          liveSlot.append(U.al('success', t('ui_upd_done_title', newV), t('ui_upd_done_desc'), {
            btns: [U.btn(t('ui_upd_btn_reload'), 'primary', () => location.reload(), { icon: 'arrow-rotate-right' })],
          }));
          return;
        }
        if (st === 'latest') {
          liveSlot.append(U.al('success', t('ui_upd_uptodate_title', curVer), String(snap.message || '').trim()));
          return;
        }
        if (st === 'rolled_back') {
          liveSlot.append(U.al('warning', t('ui_upd_rolled_back'), updStatusDetail(snap, curBranch)));
          return;
        }
        if (st === 'failed' || st === 'error') {
          liveSlot.append(U.al('danger', t('ui_upd_failed_title'), updStatusDetail(snap, curBranch)));
        }
      };

      const ensurePoller = () => {
        if (updPollTimer) return;
        updPollTimer = setInterval(async () => {
          if (activeTab !== 'updates' || !host.isConnected) {
            stopUpdatePoller();
            return;
          }
          let res = null;
          try {
            res = await ctx.api.get('/update/status', { noReloadOn401: true });
          } catch (err) {
            if (err && err.status === 401) {
              stopUpdatePoller();
              location.reload();
              return;
            }
            updReconnectTries += 1;
            if (updReconnectTries > 30) {
              stopUpdatePoller();
              location.reload();
              return;
            }
            paintLiveBox();
            return;
          }
          if (!res || !res.data) {
            updReconnectTries += 1;
            if (updReconnectTries > 30) {
              stopUpdatePoller();
              location.reload();
              return;
            }
            paintLiveBox();
            return;
          }
          const wasReconnecting = updReconnectTries > 0;
          updReconnectTries = 0;
          updLiveSnap = res.data;
          payload.update = res.data;
          paintLiveBox();

          const st = String(res.data.state || 'idle');
          const verChanged = Boolean(updStartVer && res.data.version && res.data.version !== updStartVer);
          if (!res.data.running) {
            stopUpdatePoller();
            if (ctx.refreshUpdateBadge) ctx.refreshUpdateBadge();
            if (ctx.refreshShell) ctx.refreshShell();
            if (st === 'done' || st === 'finished' || verChanged || (wasReconnecting && st !== 'rolled_back' && st !== 'failed' && st !== 'error')) {
              setTimeout(() => location.reload(), 1400);
            } else {
              this.render(host, payload, ctx);
            }
          }
        }, 1200);
      };

      paintLiveBox();
      if (upd.running) ensurePoller();

      const switchBranch = async (nextBr) => {
        if (nextBr === curBranch || upd.running) return;
        try {
          const res = await ctx.api.post('/github', { branch: nextBr, verify: false }, { busy: t('ui_svc_applying') });
          if (res && res.data) {
            payload.github = res.data;
            if (updLiveSnap) updLiveSnap.branch = nextBr;
          }
          toast(t('ui_upd_branch_saved', nextBr));
          if (ctx.refreshUpdateBadge) ctx.refreshUpdateBadge();
          this.render(host, payload, ctx);
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const runCheck = async (_ev, btn) => {
        if (updCheckBusy) return;
        updCheckBusy = true;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/update/check', { branch: curBranch }, { busy: t('ui_upd_checking') });
          const chk = (res && res.data) || {};
          updLiveSnap = { ...(updLiveSnap || upd), last_check: chk, branch: curBranch };
          payload.update = updLiveSnap;
          updCheckBusy = false;
          if (ctx.refreshUpdateBadge) ctx.refreshUpdateBadge();
          this.render(host, payload, ctx);
        } catch (err) {
          updCheckBusy = false;
          if (btn) btn.disabled = false;
          toast(err.message, '', 'danger');
        }
      };

      const startUpdate = async (_ev, btn) => {
        if (btn) btn.disabled = true;
        updStartVer = curVer;
        updReconnectTries = 0;
        try {
          const res = await ctx.api.post('/update/run', { branch: curBranch });
          const srvData = (res && res.data) || {};
          updLiveSnap = {
            ...(updLiveSnap || upd || {}),
            ...srvData,
            running: true,
            state: srvData.state || 'starting',
            percent: Number(srvData.percent) || 5,
          };
          payload.update = updLiveSnap;
          toast(t('ui_upd_started'));
          if (ctx.refreshUpdateBadge) ctx.refreshUpdateBadge();
          this.render(host, payload, ctx);
        } catch (err) {
          toast(err.message, '', 'danger');
          if (btn) btn.disabled = false;
        }
      };

      const updBlocks = [
        U.kv([
          {
            k: t('ui_upd_cur_ver'),
            v: `v${curVer}`,
            mono: true,
            chip: U.chip(curBranch, curBranch === 'dev' ? 'warning' : 'accent', { tiny: true, mono: true }),
          },
          gh.repo ? { k: 'GitHub', v: gh.repo, mono: true } : null,
        ].filter(Boolean)),
        U.seg([
          { label: t('ui_upd_branch_main'), on: curBranch === 'main', pick: () => switchBranch('main') },
          { label: t('ui_upd_branch_dev'), on: curBranch === 'dev', pick: () => switchBranch('dev') },
        ], { label: t('ui_upd_branch_lbl'), wrap: true }),
      ];

      if (lastChk) {
        if (!lastChk.ok) {
          updBlocks.push(U.al('warning', ghReasonText(lastChk.reason, lastChk.branch || curBranch), ''));
        } else if (lastChk.update_available) {
          updBlocks.push(U.al(
            'accent',
            t('ui_upd_avail_title', lastChk.remote_version),
            t('ui_upd_avail_meta', lastChk.branch || curBranch, lastChk.short_sha || '—'),
          ));
          if (Array.isArray(lastChk.changelog) && lastChk.changelog.length) {
            const multiSec = lastChk.changelog.length > 1;
            const ulItems = [];
            lastChk.changelog.forEach((sec) => {
              (sec.items || []).forEach((line) => {
                const li = el('li');
                if (multiSec && sec.version) {
                  li.append(el('strong', { class: 'gx-mono', text: `v${sec.version}: ` }));
                }
                li.append(renderInlineMd(line));
                ulItems.push(li);
              });
            });
            if (ulItems.length) {
              updBlocks.push(el('div', { class: 'gx-upd-changes' },
                el('div', { class: 'gx-upd-changes__h', text: t('ui_upd_changelog_title') }),
                el('ul', { class: 'gx-upd-changes__ul' }, ulItems)));
            }
          }
        } else {
          updBlocks.push(U.al(
            'success',
            t('ui_upd_uptodate_title', lastChk.remote_version || curVer),
            t('ui_upd_avail_meta', lastChk.branch || curBranch, lastChk.short_sha || '—'),
          ));
        }
      }

      updBlocks.push(liveSlot);

      const actionBtns = [
        U.btn(t('ui_upd_btn_check'), (lastChk && lastChk.update_available) ? 'tertiary' : 'primary', runCheck, {
          icon: 'arrow-rotate-right',
          md: true,
          dis: Boolean(upd.running || updCheckBusy),
        }),
      ];
      if (lastChk && lastChk.ok && lastChk.update_available) {
        actionBtns.push(U.btn(t('ui_upd_btn_install', lastChk.remote_version), 'primary', startUpdate, {
          icon: 'arrow-down-to-line',
          md: true,
          dis: Boolean(upd.running),
        }));
      } else if (curBranch === 'dev' && lastChk && lastChk.ok) {
        actionBtns.push(U.btn(t('ui_upd_btn_reinstall', 'dev'), 'tertiary', startUpdate, {
          icon: 'arrow-down-to-line',
          md: true,
          dis: Boolean(upd.running),
        }));
      }
      updBlocks.push(U.btns(actionBtns));

      const updCard = U.sec(
        t('ui_upd_card_title'),
        t('ui_upd_card_desc'),
        updBlocks,
        {
          icon: 'arrow-down-to-line',
          chips: [
            U.chip(`v${curVer}`, 'accent', { mono: true, nodot: true }),
          ],
        },
      );

      // Card 2: GitHub Key (PAT)
      const tokInp = U.input({
        type: 'password',
        mono: true,
        ac: 'off',
        ph: t('ui_gh_token_ph'),
      });

      const saveToken = async (_ev, btn) => {
        const val = tokInp.value.trim();
        if (!val) {
          toast(t('ui_gh_err_empty'), '', 'danger');
          tokInp.focus();
          return;
        }
        if (ghBusy) return;
        ghBusy = true;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/github', { token: val, branch: curBranch, verify: true }, { busy: t('ui_upd_checking') });
          payload.github = (res && res.data) || payload.github;
          ghLastCheck = (res && res.data && res.data.check) || null;
          tokInp.value = '';
          ghBusy = false;
          toast(t('ui_gh_saved_toast'));
          this.render(host, payload, ctx);
        } catch (err) {
          ghBusy = false;
          if (btn) btn.disabled = false;
          toast(err.message, '', 'danger');
        }
      };

      const verifyGithub = async (_ev, btn) => {
        if (ghBusy) return;
        ghBusy = true;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.get('/github?verify=1', { busy: t('ui_upd_checking') });
          payload.github = (res && res.data) || payload.github;
          ghLastCheck = (res && res.data && res.data.check) || null;
          ghBusy = false;
          this.render(host, payload, ctx);
        } catch (err) {
          ghBusy = false;
          if (btn) btn.disabled = false;
          toast(err.message, '', 'danger');
        }
      };

      const clearToken = async (_ev, btn) => {
        if (ghBusy) return;
        ghBusy = true;
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/github', { clear: true, verify: false }, { busy: t('ui_svc_applying') });
          payload.github = (res && res.data) || payload.github;
          ghLastCheck = null;
          ghBusy = false;
          toast(t('ui_gh_cleared_toast'));
          this.render(host, payload, ctx);
        } catch (err) {
          ghBusy = false;
          if (btn) btn.disabled = false;
          toast(err.message, '', 'danger');
        }
      };

      const ghSrcHint = gh.configured ? ghSourceLabel(gh.source) : '';
      const ghBlocks = [];
      if (gh.configured) {
        ghBlocks.push(U.kv([
          {
            k: t('ui_gh_current_lbl'),
            v: gh.masked || '••••',
            mono: true,
            chip: ghSrcHint ? U.chip(ghSrcHint, 'default', { tiny: true, nodot: true }) : null,
          },
        ]));
      }
      ghBlocks.push(U.field(t('ui_gh_token_lbl'), tokInp, {
        hint: gh.configured ? t('ui_gh_token_hint') : '',
      }));

      if (ghLastCheck) {
        if (ghLastCheck.ok) {
          ghBlocks.push(U.al(
            'success',
            t('ui_gh_check_ok', ghLastCheck.repo || gh.repo || 'GitHub', ghLastCheck.branch || curBranch, ghLastCheck.short_sha || 'ok'),
            '',
          ));
        } else {
          ghBlocks.push(U.al('warning', ghReasonText(ghLastCheck.reason, ghLastCheck.branch || curBranch), ''));
        }
      }

      ghBlocks.push(U.btns([
        U.btn(t('ui_gh_btn_save'), 'primary', saveToken, { icon: 'check', md: true, dis: ghBusy }),
        U.btn(t('ui_gh_btn_verify'), 'tertiary', verifyGithub, { icon: 'arrow-rotate-right', md: true, dis: ghBusy }),
        gh.configured ? U.btn(t('ui_gh_btn_clear'), 'dsoft', clearToken, { icon: 'trash-bin', md: true, dis: ghBusy }) : null,
      ].filter(Boolean)));

      const ghCard = U.sec(
        t('ui_gh_card_title'),
        t('ui_gh_card_desc'),
        ghBlocks,
        {
          icon: 'key',
          chips: [
            U.chip(gh.configured ? t('ui_gh_status_set') : t('ui_gh_status_unset'), gh.configured ? 'success' : 'default'),
          ],
        },
      );

      host.append(U.row([updCard, ghCard], { stretch: true, min: '340px' }));
      return;
    }

    // ── SUB-TAB 2: BACKUPS ("Резервные копии") ──────────────────────────
    if (activeTab === 'backups') {
      const items = Array.isArray(bk.items) ? bk.items : [];
      const labelInp = U.input({ ph: 'before-change', max: 40 });

      const createBackup = async (_ev, btn) => {
        if (btn) btn.disabled = true;
        try {
          const res = await ctx.api.post('/backups/create', {
            label: labelInp.value.trim(),
          }, { busy: t('ui_bk_creating') });
          bkTermOutput = (res && res.data && res.data.output) || '';
          labelInp.value = '';
          toast(t('ui_bk_created'));
          await ctx.refresh();
        } catch (err) {
          toast(err.message, '', 'danger');
        } finally {
          if (btn) btn.disabled = false;
        }
      };

      const setSchedule = async (freq, labelText) => {
        try {
          await ctx.api.post('/backups/schedule', { freq }, { busy: t('ui_svc_applying') });
          toast(t('ui_bk_sched_set', labelText));
          await ctx.refresh();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const pruneBackups = async () => {
        const word = t('ui_bk_word_prune');
        const confirmed = await typedConfirm({
          title: t('ui_bk_btn_prune'),
          text: t('ui_bk_prune_hint'),
          warn: t('ui_bk_prune_note', bk.keep || 5),
          word,
          altWords: ['ПРИБРАТЬ', 'PRUNE'],
          okLabel: t('ui_bk_btn_prune_go'),
        });
        if (!confirmed) return;
        try {
          const res = await ctx.api.post('/backups/prune', { confirm: confirmed }, { busy: t('ui_svc_applying') });
          bkTermOutput = (res && res.data && res.data.output) || '';
          toast(t('ui_bk_pruned'));
          await ctx.refresh();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const restoreBackup = async (archiveName) => {
        const word = t('ui_bk_word_restore');
        const confirmed = await typedConfirm({
          title: t('ui_bk_btn_restore'),
          text: t('ui_bk_restore_q', archiveName),
          warn: t('ui_bk_restore_hint'),
          word,
          altWords: ['ВОССТАНОВИТЬ', 'RESTORE'],
          okLabel: t('ui_bk_btn_restore'),
        });
        if (!confirmed) return;
        try {
          const res = await ctx.api.post('/backups/restore', {
            name: archiveName,
            confirm: confirmed,
          }, { busy: t('ui_bk_restoring', archiveName) });
          bkTermOutput = (res && res.data && res.data.output) || '';
          toast(t('ui_bk_restored'));
          await ctx.refresh();
          if (ctx.refreshShell) ctx.refreshShell();
        } catch (err) {
          toast(err.message, '', 'danger');
        }
      };

      const curSched = bk.schedule || 'off';

      host.append(
        U.row([
          U.sec(t('ui_bk_create_title'), '', [
            U.field(t('ui_bk_label_field'), labelInp, {
              btns: [U.btn(t('ui_bk_btn_create'), 'primary', createBackup, { icon: 'plus', md: true })],
            }),
          ], { icon: 'database' }),
          U.sec(t('ui_bk_sched_section'), t('ui_bk_prune_note', bk.keep || 5), [
            U.seg([
              { label: t('ui_bk_sched_daily'), on: curSched === 'daily', pick: () => setSchedule('daily', t('ui_bk_sched_daily')) },
              { label: t('ui_bk_sched_weekly'), on: curSched === 'weekly', pick: () => setSchedule('weekly', t('ui_bk_sched_weekly')) },
              { label: t('ui_bk_sched_monthly'), on: curSched === 'monthly', pick: () => setSchedule('monthly', t('ui_bk_sched_monthly')) },
              { label: t('ui_bk_sched_off'), on: curSched === 'off', pick: () => setSchedule('off', t('ui_bk_sched_off')) },
            ], { label: t('ui_bk_sched_label'), wrap: true }),
            U.btns([
              U.btn(t('ui_bk_btn_prune'), 'dsoft', pruneBackups, { icon: 'trash-bin', md: true }),
            ]),
          ], { icon: 'clock' }),
        ], { stretch: true, min: '310px' }),
        U.sec(
          t('ui_bk_list_title'),
          bk.dir ? t('ui_bk_dir', bk.dir) : '',
          [
            items.length
              ? U.fogBox(
                  'settings-backups',
                  U.table(
                    [
                      t('ui_bk_col_file'),
                      t('ui_bk_col_version'),
                      t('ui_bk_col_created'),
                      { label: t('ui_bk_col_size'), al: 'right' },
                      { label: '', al: 'right' },
                    ],
                    items.map((r) => ({
                      cells: [
                        {
                          text: r.name,
                          b: true,
                          mono: true,
                          chip: r.encrypted ? U.chip(t('ui_bk_badge_encrypted'), 'warning', { tiny: true }) : null,
                        },
                        { text: `v${r.version || '?'}`, mono: true },
                        { text: r.created || '—' },
                        { text: r.size || '—', mono: true, al: 'right' },
                        {
                          al: 'right',
                          node: r.encrypted
                            ? el('span', { class: 'gx-bk-acts' },
                                U.chip(t('ui_bk_enc_ssh_only'), 'default', { tiny: true, nodot: true }),
                                U.btn(t('ui_bk_btn_download'), 'tertiary', () => downloadBackupArchive(r.name), {
                                  icon: 'arrow-down-to-line',
                                  tip: `${t('ui_bk_btn_download')}: ${r.name}`,
                                }))
                            : null,
                          btns: r.encrypted
                            ? []
                            : [
                                U.btn(t('ui_bk_btn_download'), 'tertiary', () => downloadBackupArchive(r.name), {
                                  icon: 'arrow-down-to-line',
                                  tip: `${t('ui_bk_btn_download')}: ${r.name}`,
                                }),
                                U.btn(t('ui_bk_btn_restore'), 'dsoft', () => restoreBackup(r.name), { icon: 'arrow-rotate-left' }),
                              ],
                        },
                      ],
                    })),
                    { cols: 'minmax(180px, 2.2fr) 76px 142px 86px minmax(248px, auto)', minW: '740px' },
                  ),
                  { limit: 5, totalCount: items.length, surface: 'card', collapsedHeight: '248px' },
                )
              : U.empty('database', t('ui_bk_empty'), ''),
          ],
          {
            icon: 'hard-drive',
            chips: [U.chip(t('ui_bk_note_count', items.length), 'default')],
            acts: [
              U.btn(t('ui_bk_btn_upload'), 'tertiary', () => openBackupUploadDrawer(ctx), {
                icon: 'arrow-up-right-from-square',
              }),
            ],
          },
        ),
      );
      if (bkTermOutput) {
        host.append(U.term(bkTermOutput, { title: 'backup' }));
      }
      return;
    }

    // ── SUB-TAB 3: APPEARANCE ("Вид") ───────────────────────────────────
    if (activeTab === 'look') {
      host.append(U.sec(
        t('ui_lk_title'),
        t('ui_lk_saved'),
        [renderAppearanceControls({ wide: true })],
        {
          icon: 'palette',
          acts: [
            U.btn(t('ui_lk_reset'), 'tertiary', () => resetAppearance(), { icon: 'arrow-rotate-left' }),
          ],
        },
      ));
      return;
    }

    // ── SUB-TAB 4: LANGUAGE, SERVICES & ABOUT ("О программе") ───────────
    const curLang = getLang();
    const ver = ov.version || '1.3.15';
    const svc = (payload && payload.service) || {};
    const svcUnits = Array.isArray(svc.units) ? svc.units : [];
    const svcActiveCnt = svcUnits.filter((u) => u && (u.active || isWarpStandbyUnit(u, ov))).length;

    const aboutBlocks = [
      U.sec(
        t('ui_set_lang_title'),
        '',
        [
          el('div', { class: 'gx-set-langwrap' }, U.slide([
            { label: 'Русский (RU)', icon: 'globe', on: curLang === 'ru', pick: () => setLang('ru') },
            { label: 'English (EN)', icon: 'globe', on: curLang === 'en', pick: () => setLang('en') },
          ])),
        ],
        { icon: 'globe' },
      ),
      svcUnits.length
        ? U.sec(
            t('ui_svc_units_title'),
            t('ui_svc_units_desc'),
            [renderServiceUnitsStrip(svcUnits, ov)],
            {
              icon: 'server',
              chips: [U.chip(`${svcActiveCnt} / ${svcUnits.length}`, svcActiveCnt > 0 ? 'success' : 'warning', { tiny: true })],
              acts: [U.btn(t('ui_btn_refresh'), 'tertiary', () => ctx.refresh(), { icon: 'arrow-rotate-right' })],
            },
          )
        : null,
      U.sec(
        `goDNS pro v${ver}`,
        t('ui_set_about_desc'),
        [
          U.kv([
            { k: t('ui_set_about_ver'), v: `v${ver}`, mono: true, chip: U.chip('goDNS pro', 'accent', { tiny: true }) },
            { k: t('ui_svc_row_engine'), v: ov.engine ? `${ov.engine} (PowerDNS)` : 'dnsdist (PowerDNS)', mono: true },
            { k: t('ui_set_about_proto'), v: 'DNS-over-HTTPS (DoH) · DNS-over-TLS (DoT)' },
            { k: t('ui_set_about_certs'), v: t('ui_set_about_certs_v') },
            { k: 'SSH CLI', v: 'sudo godns', mono: true, btns: [U.copyBtn('sudo godns')] },
          ]),
          el('div', { class: 'gx-btns__row' },
            U.chip(t('ui_set_feat_1_t'), 'success', { tiny: true }),
            U.chip(t('ui_set_feat_2_t'), 'success', { tiny: true }),
            U.chip(t('ui_set_feat_3_t'), 'accent', { tiny: true }),
            U.chip(t('ui_set_feat_4_t'), 'accent', { tiny: true })),
        ],
        { icon: 'shield-check' },
      ),
    ].filter(Boolean);
    host.append(...aboutBlocks);
  },
};
