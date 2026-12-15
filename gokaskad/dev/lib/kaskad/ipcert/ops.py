"""The IP certificate: issue, renewal, status, removal (docs/k3/SPEC-setup.md §1).

    issue(runner, ip=None, staging=False, force=False, progress=None)
        -> {"ok": True, "issued": bool, "kept": bool, "cert": status(), "via": "standalone" | "webroot", "text"}
        Refusal (reason port80 | challenge | limit | net | unsupported | profile | private | openssl | server) —
        the contract ``{"ok": false, "reason", "text", "retry_after"?}``; meta.json keeps the last try either way.
    tick(runner)          the timer (every 12 h): renew when needed and due, quietly; respects ``retry_after``
    needed()              the panel is open from the internet (with a domain too: the address keeps its certificate by
                          SNI — kaskad.panel.server.sni_callback)
    status(runner=None)   store.status + needed + the timer + the address it is for
    remove(runner)        the timer and the files away

The address is the public one people type (gateway.host, else what kaskad.panel.conf.detect_addresses finds) — an
IP, not a name; a private address (1:1 NAT without the public one known, a LAN) gets no certificate (Let's Encrypt
issues only for public ones). Production unless ``staging``; ``KASKAD_ACME_DIRECTORY`` points the client elsewhere
(a test CA such as pebble on the stand).
"""

import ipaddress
import os
import shutil
import time

from .. import paths, state, sysrun, util
from ..errors import KaskadError
from ..i18n import fmt_datetime, tr
from . import acme, crypto as kcrypto, http01, store
from .http01 import Refusal

UNIT = "kaskad-ipcert.service"
TIMER = "kaskad-ipcert.timer"
_LAZY = {"LIFETIME_TEXT": "ipcert.lifetime"}       # «≈ 6 дней»: setup.web imports it

_now = time.time


def __getattr__(name):
    """LIFETIME_TEXT in the language of the moment (PEP 562): a text of the module is not fixed at import."""
    if name in _LAZY:
        return tr(_LAZY[name])
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def directory_url(staging):
    env = os.environ.get("KASKAD_ACME_DIRECTORY")
    if env:
        return env
    return acme.LE_STAGING if staging else acme.LE_PROD


def _is_global(ip):
    try:
        return bool(ip and ipaddress.ip_address(ip).is_global)
    except ValueError:
        return False


def _live_public_ip(runner, local, model_ip, stored_ip=None):
    """Resolve the server's live public IP when ``stored_ip`` (or ``model_ip``) is absent from local interfaces.
    Returns a normalized global IP string, or None when live detection is unavailable / inconclusive."""
    if runner is None:
        return None
    from ..panel import conf
    try:
        bind, det_host = conf.detect_addresses(runner)
    except KaskadError:
        bind, det_host = None, None
    bind_ip = store.norm_ip(bind)
    det_ip = store.norm_ip(det_host)
    if _is_global(bind_ip):
        if local is not None:
            if model_ip and model_ip in local and _is_global(model_ip):
                return model_ip
            if det_ip and det_ip in local and _is_global(det_ip):
                return det_ip
        return bind_ip
    if model_ip and _is_global(model_ip) and model_ip != stored_ip:
        return model_ip
    try:
        from ..gw import net
        echo_ip, _how = net.detect_host(runner)
        echo_ip = store.norm_ip(echo_ip)
        if _is_global(echo_ip):
            return echo_ip
    except (KaskadError, OSError, ValueError):
        pass
    if det_ip and _is_global(det_ip) and det_ip != stored_ip:
        return det_ip
    return None


def public_ip(runner):
    """The address the certificate is for: the host of the open mode / gateway (when it is a valid current IP),
    else detected. If ``panel/config.json`` holds a stale IP no longer present on the host while live detection or
    ``gateway.host`` provides a different global public IP, returns the live IP (read-only; use
    ``sync_public_ip(runner)`` to persist the update to ``panel/config.json``)."""
    from ..panel import conf
    cfg = conf.load()
    stored_ip = None
    for v in (cfg["public"].get("cert_host"), cfg["public"].get("host")):
        ip = store.norm_ip(v)
        if ip:
            stored_ip = ip
            break
    model_ip = None
    try:
        from ..gw import model
        model_ip = store.norm_ip(model.public_host(state.load()))
    except KaskadError:
        pass
    local = conf.local_ips(runner) if runner is not None else None
    if stored_ip:
        if local is not None and stored_ip in local:
            return stored_ip                                # primary or valid secondary IP still on this host
        if local is not None or not _is_global(stored_ip) or (model_ip and model_ip != stored_ip):
            live = _live_public_ip(runner, local, model_ip, stored_ip=stored_ip)
            if live and live != stored_ip:
                return live
        return stored_ip
    if model_ip:
        if local is not None and model_ip not in local:
            live = _live_public_ip(runner, local, model_ip, stored_ip=model_ip)
            if live and live != model_ip:
                return live
        return model_ip
    bind_cfg = store.norm_ip(conf.public_bind(cfg))
    if _is_global(bind_cfg) and local is not None and bind_cfg in local:
        return bind_cfg
    if runner is None:
        return bind_cfg if _is_global(bind_cfg) else None
    try:
        bind, host = conf.detect_addresses(runner)
    except KaskadError:
        if _is_global(bind_cfg):
            return bind_cfg
        raise
    host_ip = store.norm_ip(host)
    if _is_global(host_ip) and (local is None or host_ip in local):
        return host_ip
    det_bind = store.norm_ip(bind)
    if _is_global(det_bind):
        return det_bind
    try:
        from ..gw import net
        det, _ = net.detect_host(runner)
        det = store.norm_ip(det)
        if _is_global(det):
            return det
    except (KaskadError, OSError, ValueError):
        pass
    if _is_global(host_ip):
        return host_ip
    if _is_global(bind_cfg):
        return bind_cfg
    return host_ip or det_bind


def sync_public_ip(runner=None):
    """Detect the current public IP and update stale IP fields in ``panel/config.json`` without clobbering domain
    hostnames or valid secondary server IPs. Reusable by ``tick()``, ``issue()`` and SSH migration.
    -> {"ip": str | None, "old_ip": str | None, "changed": bool, "updated": [field, ...]}."""
    runner = runner or sysrun.default_runner()
    ip = public_ip(runner)
    res = {"ip": ip, "old_ip": None, "changed": False, "updated": []}
    if not _is_global(ip):
        return res
    from ..panel import conf
    local = conf.local_ips(runner)
    got = conf.sync_public_ip(runner, ip, local=local)
    if got["changed"]:
        util.log_tr("ipcert.log.ip_synced", old=got["old_ip"] or "?", ip=ip)
    return got


def check_ip(ip):
    if not ip:
        raise Refusal("private", tr("ipcert.err.no_ip"))
    a = ipaddress.ip_address(ip)
    if not a.is_global:
        raise Refusal("private", tr("ipcert.err.private", ip=ip))
    return ip


def needed():
    """Is an IP certificate of use now: the panel listens from the internet. A domain certificate does not end it —
    the open mode serves the IP one to clients without SNI or with an address (https://<IP>:<порт>/: the wizard
    opened by IP, old links of /p/), the domain's one to the domain's name (kaskad.panel.server.sni_callback)."""
    from ..panel import conf
    cfg = conf.load()
    return bool(cfg["public"]["on"])


def _say(progress, item, st, detail=""):
    if progress is not None:
        progress(item, st, detail)


def issue(runner=None, ip=None, staging=False, force=False, progress=None, crypto=None, transport=None,
          responder=None, email=""):
    runner = runner or sysrun.default_runner()
    crypto = crypto or kcrypto.Openssl(runner)
    try:
        ip = check_ip(store.norm_ip(ip) if ip else sync_public_ip(runner)["ip"])
    except Refusal as e:
        store.note_try(False, e.reason, e.text)
        raise
    cur = store.status(ip)
    if not force and cur["state"] == "valid" and bool(cur["staging"]) == bool(staging):
        _say(progress, "cert", "ok", tr("ipcert.progress.left", hours=int(cur["hours_left"])))
        return {"ok": True, "issued": False, "kept": True, "cert": cur, "via": None,
                "text": tr("ipcert.kept", ip=ip, hours=int(cur["hours_left"]))}
    if hasattr(crypto, "available") and not crypto.available():
        e = Refusal("openssl", tr("ipcert.err.no_openssl"))
        store.note_try(False, e.reason, e.text)
        raise e
    last = (store.meta().get("last_try") or {})
    wait = acme.epoch(last.get("retry_after") or "")
    if not force and last.get("reason") == "limit" and wait and wait > _now():
        raise Refusal("limit", last.get("text") or tr("ipcert.err.limit_short"), last.get("retry_after"))
    try:
        res = _issue(runner, ip, staging, progress, crypto, transport, responder, email)
    except acme.AcmeError as e:
        text = _text(e, ip)
        store.note_try(False, e.reason, text, e.retry_after)
        util.log_tr("ipcert.log.refused", reason=e.reason, ip=ip, detail=e.detail or e.text)
        _arm_after_refusal(runner)
        raise Refusal(e.reason, text, e.retry_after)
    except Refusal as e:
        store.note_try(False, e.reason, e.text, e.retry_after)
        util.log_tr("ipcert.log.not_issued", ip=ip, reason=e.reason)
        _arm_after_refusal(runner)
        raise
    except KaskadError as e:
        store.note_try(False, "server", str(e))
        _arm_after_refusal(runner)
        raise Refusal("server", str(e))
    except (OSError, ValueError) as e:              # R-3318a п. 5: a disk, a key, a CSR — said, not a silent stop
        text = tr("ipcert.err.local", error=e)
        store.note_try(False, "server", text)
        util.log_tr("ipcert.log.not_issued", ip=ip, reason="server")
        _arm_after_refusal(runner)
        raise Refusal("server", text)
    store.note_try(True)
    return res


def _text(e, ip):
    if e.reason == "limit":
        when = fmt_datetime(e.retry_after, utc=True, now=_now()) + " UTC" if e.retry_after else None
        return tr("ipcert.err.limit_when", ip=ip, when=when) if when else tr("ipcert.err.limit", ip=ip)
    if e.reason == "challenge":
        return tr("ipcert.err.challenge", ip=ip)
    if e.reason == "profile":
        return tr("ipcert.err.profile", profile=acme.PROFILE)
    return e.text


def _issue(runner, ip, staging, progress, crypto, transport, responder, email):
    util.ensure_dir(store.base_dir(), 0o700)
    util.ensure_dir(store.work_dir(), 0o700)
    akey = store.account_key(staging)
    if not os.path.isfile(akey):
        _say(progress, "account", "wait", tr("ipcert.progress.account_new"))
        crypto.gen_rsa(akey)
    client = acme.Client(directory_url(staging), crypto, akey, **({"transport": transport} if transport else {}))
    _say(progress, "account", "wait", tr("ipcert.progress.contact"))
    profiles = client.profiles()
    if profiles and acme.PROFILE not in profiles:
        raise acme.AcmeError("profile", tr("ipcert.err.no_profile", profile=acme.PROFILE))
    client.register(email)
    _say(progress, "account", "ok", tr("ipcert.progress.account_ok"))
    resp = responder if responder is not None else http01.choose(runner)
    via = resp.kind
    _say(progress, "check", "wait", tr("ipcert.progress.check_webroot" if via == "webroot"
                                       else "ipcert.progress.check_standalone"))
    resp.start()
    try:
        order_url, order = client.new_order(ip, acme.PROFILE)
        for az in order.get("authorizations") or []:
            got = client.http01(az)
            if got is None:
                continue
            ch, token, key_auth = got
            resp.put(token, key_auth)
            client.answer(ch["url"])
            client.poll(az, during=tr("ipcert.during.port80"))
    finally:
        resp.stop()
    _say(progress, "check", "ok", tr("ipcert.progress.port80_ok"))
    _say(progress, "cert", "wait", tr("ipcert.progress.issuing"))
    keyp = os.path.join(store.work_dir(), "privkey.pem")
    if os.path.exists(keyp):
        os.unlink(keyp)
    crypto.gen_ec(keyp)
    try:
        csr = kcrypto.csr(crypto, keyp, ip, store.work_dir())
        order = client.poll(order_url, want=("ready", "valid"), during=tr("ipcert.during.order"))
        if order.get("status") == "ready":
            client.finalize(order, csr)
            order = client.poll(order_url, want=("valid",), during=tr("ipcert.during.finalize"))
        if not order.get("certificate"):
            raise acme.AcmeError("server", tr("ipcert.err.no_cert_url"))
        chain = client.certificate(order["certificate"])
        from ..site import certinfo
        try:
            inf = certinfo.parse(chain)
        except ValueError as e:
            raise acme.AcmeError("server", tr("ipcert.err.unreadable", error=e))
        if not store.covers(inf, ip):
            raise acme.AcmeError("server", tr("ipcert.err.wrong_ip", ip=ip))
        store.install(chain, keyp)
    finally:
        if os.path.exists(keyp):
            os.unlink(keyp)
    m = store.meta()
    m.update(ip=ip, not_after=inf["not_after"], issued_at=util.now_iso(), profile=acme.PROFILE, staging=bool(staging),
             ca="letsencrypt-staging" if staging else "letsencrypt")
    store.save_meta(m)
    try:
        ensure_units(runner)
    except KaskadError as e:
        util.log_tr("ipcert.log.no_timer", error=e)
    util.log_tr("ipcert.log.issued", ip=ip, until=inf["not_after"], staging=", staging" if staging else "")
    st = store.status(ip)
    _say(progress, "cert", "ok", tr("ipcert.progress.until", until=fmt_datetime(inf["not_after"])))
    return {"ok": True, "issued": True, "kept": False, "cert": st, "via": via,
            "text": tr("ipcert.issued", ip=ip, lifetime=tr("ipcert.lifetime"))}


def tick(runner=None):
    """The timer: renew when needed and fewer than RENEW_LEFT_H hours are left (or the address changed)."""
    runner = runner or sysrun.default_runner()
    if not needed():
        return {"ok": True, "action": "none", "why": "not_needed"}
    try:
        ip = sync_public_ip(runner)["ip"]
    except Refusal as e:                            # R-3318a п. 5: the card says why, not «продление не идёт»
        store.note_try(False, e.reason, e.text)
        return {"ok": False, "action": "none", "why": e.text}
    except KaskadError as e:                        # REV-3318a З9: the address not found (the network, the probe) —
        text = tr("ipcert.err.addr", error=util.redact(str(e)))     # not «у сервера нет публичного адреса»
        store.note_try(False, "net", text)
        return {"ok": False, "action": "none", "why": text}
    st = store.status(ip)
    if st["state"] == "valid" and not st["staging"]:
        return {"ok": True, "action": "none", "why": "valid", "cert": st}
    try:
        res = issue(runner, ip=ip)                  # not «valid»: issued; a pending limit is respected
        if res.get("issued"):
            from ..notify import webhooks
            webhooks.emit_lifecycle("tls.renewed", {"kind": "ip", "not_after": (res.get("cert") or {}).get("not_after")}, wait=True)
        return dict(res, action="renewed")
    except Refusal as e:
        return dict(e.doc, action="failed")
    except Exception as e:                          # noqa: BLE001 — a timer never dies silently (R-3318a п. 5)
        text = tr("ipcert.err.local", error=e)
        store.note_try(False, "server", text)
        return {"ok": False, "action": "failed", "reason": "server", "text": text}


def unit_texts():
    # the Description lines stay as they are: a unit file of another text is rewritten (and reloaded) on every issue
    svc = "\n".join(["[Unit]",
                     "Description=Kaskad 3: renewal of the Let's Encrypt certificate of the IP address",
                     "After=network-online.target", "Wants=network-online.target", "", "[Service]", "Type=oneshot",
                     "ExecStart=%s ipcert tick --quiet" % paths.kaskadctl(), "TimeoutStartSec=10min", ""])
    timer = "\n".join(["[Unit]",
                       "Description=Kaskad 3: IP address certificate check every 12 hours",
                       "",
                       "[Timer]", "OnCalendar=*-*-* 00/12:00:00", "RandomizedDelaySec=1h", "Persistent=true", "",
                       "[Install]", "WantedBy=timers.target", ""])
    return svc, timer


def ensure_units(runner):
    from ..gw import sys as gsys
    svc, timer = unit_texts()
    written = gsys.write_unit(UNIT, svc)
    r = gsys.ensure_unit(runner, TIMER, timer)
    if written and not r["written"]:
        gsys.systemd(runner, "daemon-reload")
    return TIMER


def timer_state():
    """R-3318a п. 5: «on» — the timer is enabled (its link in timers.target.wants: what ``systemctl enable`` makes,
    read without systemctl — the collector asks every hour), «off» — its file is there but nobody starts it, «none» —
    no timer at all. Files only."""
    from ..gw import sys as gsys
    if os.path.lexists(os.path.join(paths.systemd_dir(), "timers.target.wants", TIMER)):
        return "on"
    return "off" if os.path.exists(gsys.unit_path(TIMER)) else "none"


def _arm_after_refusal(runner):
    """A renewal that failed keeps its timer (a manual «ipcert issue» refused while a certificate is there): the next
    try comes by itself in 12 h. 3.3.7.26 (stand 3.3.7.25: «Нужен сейчас: да · таймер продления: нет»): a FIRST issue
    that failed (no certificate yet) made no timer — nothing ever tried again, and Happ/Karing users of the address kept
    a self-signed one; now the timer is made whenever the certificate is needed, with a line in the journal. The timer
    itself is the backoff: twice a day with up to 1 h of random delay, a limit of Let's Encrypt (``retry_after``)
    respected by ``issue``; a private address never gets here (no try at all). Never raises."""
    try:
        have = store.info() is not None
        if timer_state() != "on" and (have or needed()):
            ensure_units(runner)
            if not have:
                util.log_tr("ipcert.log.retry_armed")
    except Exception as e:                          # noqa: BLE001
        util.log_tr("ipcert.log.no_timer", error=e)


def heal_timer(runner=None):
    """R-3318a п. 5 (``kaskadctl update units`` after an update): a certificate of the IP is there and needed, its timer
    is not there (made only by a successful issue; a removed unit) — the timer is made and started now. A timer there
    and off is left so (REV-3318a П10: it may be the owner's choice; ``k3_post_update`` runs at every start of the
    daemons). -> True when it was made."""
    runner = runner or sysrun.default_runner()
    try:
        # REV-3318a П10: only a timer that is not there — one switched off (by the owner too) stays off: the card says
        # it («таймер выключен — включит kaskadctl ipcert issue»)
        if timer_state() != "none" or not needed():
            return False
        have = store.info() is not None
        # 3.3.7.26: no certificate yet, its first issue failed (a node of 3.3.7.25 and before made no timer then) —
        # the timer tries again; never tried or removed by the owner (``remove`` purges meta.json) — nothing; refused
        # as a private address or none (``check_ip``: no contact with Let's Encrypt) — nothing either, as
        # ``_arm_after_refusal`` (REV-26-rest F6)
        last = store.meta().get("last_try") or {}
        if not have and (last.get("ok") is not False or last.get("reason") == "private"):
            return False
        ensure_units(runner)
    except Exception as e:                          # noqa: BLE001 — an update never fails for it
        util.log_tr("ipcert.log.no_timer", error=e)
        return False
    util.log_tr("ipcert.log.timer_healed" if have else "ipcert.log.retry_armed")
    return True


def status(runner=None):
    from ..gw import sys as gsys
    from ..panel import conf
    ip = None
    try:
        ip = public_ip(runner or sysrun.default_runner())
    except KaskadError:
        pass
    doc = store.status(ip)
    need = needed()
    serving = bool(need and ip and store.serving_pair(ip) is not None and conf.ip_cert() is not None)
    doc.update(ok=True, for_ip=ip, needed=need, timer=os.path.exists(gsys.unit_path(TIMER)), timer_state=timer_state(),
               serving=serving, **_panel_view())
    return doc


def _panel_view():
    """{"domain": the domain whose valid certificate the open mode serves, or None; "port": the port of the open mode}
    — ``ipcert status`` says then that the IP certificate is only for an entry by the address (Н-69). Never raises."""
    try:
        from ..panel import conf
        got = conf.site_cert()
        return {"domain": got[0] if got is not None else None, "port": conf.load()["public"].get("port") or None}
    except Exception:                                 # noqa: BLE001 — a line less, never a failed status
        return {"domain": None, "port": None}


def remove(runner=None):
    from ..gw import sys as gsys
    runner = runner or sysrun.default_runner()
    gone = [u for u in (TIMER, UNIT) if gsys.remove_unit(runner, u)]
    files = store.purge()
    if gone or files:
        util.log_tr("ipcert.log.removed")
    return {"ok": True, "units": gone, "files": files}


def account_reset(staging=False):
    """For the tests and the stand: forget the account key (a new one registers next time)."""
    p = store.account_key(staging)
    if os.path.exists(p):
        os.unlink(p)
    shutil.rmtree(store.work_dir(), ignore_errors=True)
