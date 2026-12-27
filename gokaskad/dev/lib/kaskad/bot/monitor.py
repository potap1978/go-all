"""Monitoring inside the bot process (docs/k3/SPEC-wave3.md §4.5) — replaces ``gokaskad --monitor-daemon``.

Servers: every ``monitors/<ip>.conf`` (2.x format) is checked every MON_INTERVAL seconds — TCP connect to
the first TCP destination, falling back to ICMP for unavailable or missing TCP. A failure is no answer or a ping
above MON_THRESHOLD. 3 failures in a row -> «⚠️ ALERT» to BOT_CHAT_ID; while it stays down the alert repeats
every MON_COOLDOWN seconds; the first good check after an alert -> «восстановлено». What was said is recorded
only AFTER Telegram accepted the message (2.x wrote ``.last_alert`` first: a lost alert was never repeated);
``.last_alert_<ip>`` keeps the 2.x cooldown file.

Gateway: the events of ``live.json`` (the collector: exit died / came back, inbound down / up, gateway part
restored) are sent once each — by their ``ts``: events of one ts go in one message, the last sent ts is kept
in bot_state/monitor.json; the events that were there when the bot first looked are history, not news.
Stage 1 (docs/k3/SPEC-stage1-exits.md §3.6, §8; T9): the bot sends the events the event layer published — no
gluing of its own (the anti-spam of 3.3.5 is the layer's, one rule for the feed and the bot). The switches
``gateway.notify.push`` of state.json (§8.1) silence a kind in the bot only: the feed of the panel keeps the event
(and the bot does not send it later when the switch is turned on — it is behind). While the server is offline
(``node_offline`` with no ``node_online`` after it) nothing is sent (§8.3); ``node_online`` comes as one message —
«Сервер был без связи с 12:03 до 12:10 (7 мин). За это время: …» — instead of the N events of the outage. A summary
shorter than a minute (``BLIP_S``: one or a few rounds of the collector, «(0 мин)») is not sent; the events held during
such a blip go as usual lines, the feed keeps the summary (REV-3379 П-3).

⚠РФ (docs/k3/SPEC-stage1-rf-mark-builtin.md §5.3, §6; R7): once a minute the bot reads the mode of the consent
(``rfgate.state`` — the state and the kept scan, no process) and says ONE message when «Россия напрямую» enters
``legacy`` (it works as before the update, not confirmed), ``need`` (chosen, not on) or a new organisation appears in
``uncovered`` — the text of §7.4 and the button of the panel sign-in, no buttons of confirmation (only a person in the
panel or the SSH menu confirms). What was said — ``rf_sent`` in monitor.json (the mode, for ``uncovered`` with its
organisations), written only after Telegram took the message; a calm mode (full, none) is remembered too, so a new
entry is news again. Organisations once named stay named while the consent is in force (``full``): the lists drop one
and bring it back, or the full mode calms down between — no repeat, only a really new one is said (REV-s1-r67 П-4). The rules_rf switch governs these notifications and the remote lists. The list failures use rules_list_fail.
Only a configured gateway reports either. A disabled switch consumes current news. During quiet hours we recheck
the condition before sending, so fixed lists never generate a delayed failure.

The path of traffic by levels (3.3.7.16 Ф14, SPEC-R2 «Бот», REV З-6): once a minute, with ⚠РФ, the bot reads
``gateway.cfg_warn`` (the compile of the levels: a source of the path with a broken link — a deleted group of exits,
template… — and the field its people take the safe value of: «Куда» — block) and says ONE message «⛔ Путь трафика
сломан» naming the lines that are new — the source (a group of users, a template), the field, what is gone — with the
button of the panel sign-in. What was said — ``cfg_sent`` in monitor.json (the keys src|field|why|ref), written only
after Telegram took the message: the same lines — no repeat; fewer — silence; fixed — nothing; broken again — news
again. The switch ``notify.push.cfg_broken`` (on by default) silences the bot only: the lines are remembered as said.

The address of the giving (3.3.7.17, SPEC-R4 §5.5): once a minute, with ⚠РФ, the bot reads the pins of the levels
(``cfg.addr.pin``) and says ONE message «закреплённый адрес 2 не выдаётся: 3 устройства на общем правиле» when a pinned
address stops being given (off, gone from the machine, its number gone — ``give.pin_of`` ``pin_off``). What was said —
``addr_sent`` in monitor.json (the sorted pairs «device:N»), written only after Telegram took the message: the same or
fewer — silence; fixed — nothing; a new pair — news. The switch of «Путь трафика сломан» ``notify.push.cfg_broken``
(the same, no switch of its own — the decision of the coordinator, 3.3.7.17) silences the bot only. No buttons.

The health of the node (SPEC-node-score §3.5, §2.1; A6): an event ``host_*`` carries ``args.push`` — the decision of
``hostmon`` (the switch, the alarm of the rule, ``host_level``); a later mute also applies at delivery. The icon goes by
``args.level``. Without the gateway the bot itself is the owner of the light health (``host_tick``, bot/hostwatch.py).
"""

import concurrent.futures
import datetime
import json
import os
import re
import threading
import time

from .. import paths, snapshot, tz, util
from ..bench import donepush, skipday
from ..notify import feed, thresholds
from . import aliases, data, hostwatch, menus, monitors, store
from .lang import tr, trn, use_lang
from .probe import fmt_ms
from .telegram import ApiError, NetworkError, h, inline

FAILS = 3
TICK = 1.0
GW_EVERY = 10.0
GW_MAX_AGE = 3600
RF_EVERY = 60.0             # s: the mode ⚠РФ changes with a write of the state or with the lists — a minute is enough
CFG_KIND = "cfg_broken"     # 3.3.7.16 Ф14: the switch of the push «Путь трафика сломан» (``gateway.notify.push``)
CFG_LINES_MAX = 10          # lines of one message; the rest — «и ещё N»
GW_ICONS = {"exit_dead": "🔴", "exit_alive": "🟢", "inbound_down": "🔴", "inbound_up": "🟢",
            "gw_part_restored": "🛠",
            # stage 1 (SE §3.6)
            "exit_degraded": "🟡", "exit_recovered": "🟢", "exit_standby": "⏸", "exit_removed": "⛔",
            "exit_failover": "🔀", "exit_rule_push": "🔔", "exit_quota": "📊", "exit_country_changed": "🌍",
            "group_last_step": "🚫", "group_restored": "🟢", "node_offline": "📴", "node_online": "📶",
            "node_ru_offline": "🚧", "node_ru_online": "📶",   # T15 Q5: the Russian addresses (SPEC-groups §10)
            "speedtest_budget": "⏱", "xray_rejected": "⚠️",
            "xray_ru_open": "🚨", "xray_ru_closed": "🔒",       # B7: always sent (no switch), REV-s1-b6-sec Н-2
            "ru_guard": "🛑",                                  # D-136: the last line of «Россия напрямую»
            # the health of the node (SPEC-node-score §3.5, A6): the icon goes by args.level (HOST_ICONS)
            "host_cpu": "⚪", "host_steal": "⚪", "host_io": "⚪", "host_mem": "⚪", "host_disk": "⚪", "host_net": "⚪",
            "host_conntrack": "⚪", "host_clock": "⚪", "host_cert": "⚪", "host_loss": "⚪",
            "bench_done": "📊",                                # B7: a check of the server ended
            "bench_skipped_day": "⏭",                         # the schedule of the checks (SS §2.5 п. 7, B11)
            # 3.3.7.15 F9: the safe application of F7 (the words — gw_pending.event.*, lane Г) and the prefix of F10;
            # no switch of their own: always sent (a revert nobody confirmed is news for the owner)
            "settings_reverted": "↩️", "settings_revert_failed": "❗", "ip6_prefix_changed": "🌐",
            # 3.3.7.17 Ш9: the guard «замолчал» (gw/edge.py); sent always until the switch ``addr_dark`` comes with
            # its place on the page (Ш13), then it rules the three (PUSH_OF)
            "addr_dark": "🔕", "addr_back": "🔔", "addr_dark_host": "🔕",
            "user_expire": "⏳", "user_quota": "📊"}
HOST_ICONS = {"warn": "🟡", "crit": "🔴", "ok": "🟢", "na": "⚪"}
GW_UNSTABLE_ICON = "🟠"     # the summary «нестабилен» (an exit state event with ``flaps``, SE §8.2)
GW_KINDS = ("exit_dead", "exit_alive", "inbound_down", "inbound_up", "gw_part_restored",   # texts: bot.mon.gw_<kind>
            "exit_degraded", "exit_recovered", "exit_standby", "exit_removed", "exit_failover", "exit_rule_push",
            "exit_quota", "exit_country_changed", "group_last_step", "group_restored", "node_offline", "node_online",
            "node_ru_offline", "node_ru_online",
            "speedtest_budget", "xray_rejected", "xray_ru_open", "xray_ru_closed", "ru_guard",
            "host_cpu", "host_steal", "host_io", "host_mem", "host_disk", "host_net", "host_conntrack", "host_clock",
            "host_cert", "host_loss", "bench_done", "bench_skipped_day",
            "settings_reverted", "settings_revert_failed", "ip6_prefix_changed",
            "addr_dark", "addr_back", "addr_dark_host")
HOST_KINDS = tuple(k for k in GW_KINDS if k.startswith("host_"))      # = gw.hostmon.HOST_KINDS (a test compares them)
NODE_KINDS = HOST_KINDS + ("bench_done",)      # the lines of the node itself: without the title «🛡 Шлюз» (HostLine)
HOST_EVERY = hostwatch.HOST_EVERY
# ``gateway.notify.push`` of state.json (SE §8.1): a kind -> sent by the bot? A missing switch (a server before stage 1,
# a new kind) — this default. In the critical profile inbound_up also needs a prior alarm for that protocol.


def _push_default():
    """The defaults of the switches — ONE source, ``gw.model.NOTIFY_PUSH`` (SE §8.1; REV-s1-t2 З9, T7): the API and the
    bot read the same table; the bot is no source of defaults."""
    from ..gw.model import NOTIFY_PUSH
    return NOTIFY_PUSH


PUSH_OF = {"node_online": "node_offline",       # the kind whose switch rules this one (the summary of an outage)
           "node_ru_online": "node_ru_offline",
           "addr_back": "addr_dark", "addr_dark_host": "addr_dark"}     # Ш9: the guard — one switch (Ш13)
NO_PUSH = ("xray_rejected",                     # the feed of the panel and the journal only (SE §3.6)
           "group_regrouped")                   # F14: «Разложить заново» — the owner pressed it in the panel
NODE_HOLD = GW_MAX_AGE      # s: an outage with no ``node_online`` this long — the bot says what it holds (a lost event)
# T15 Q5 (SPEC-groups §10, SE §8.2): ``node_ru_offline`` is not sent at once — a short outage of the Russian addresses is
# one summary ``node_ru_online``; one still going on after RU_HOLD s is said once while it lasts (the bot has its network:
# the last push must match the state within 15 min), the summary comes when it ends
RU_HOLD = 15 * 60
# REV-3379 П-3: an outage summary (``node_online``, ``node_ru_online``) shorter than BLIP_S s is not sent — one or a few
# failed rounds of the collector (INTERVAL 10 s) would else say «📶 … (0 мин)». The feed keeps it; ``node_ru_offline``
# is not sent at once anyway, and the events held during a ``node_offline`` blip go as usual lines
BLIP_S = 60
# The hold is not let go while the node itself says it is offline (``live.policy.node_offline``, SE §7.9): a long real
# outage waits for its node_online however long it is. The said hold is news at ``off + NODE_HOLD`` (or when the node
# last said it was offline) — older than GW_MAX_AGE (the bot was down) it is not sent, as any old event (3.3.5).


def _store_path():
    return store.path("monitor.json")


CRITICAL_PUSH_KINDS = frozenset({
    "exit_dead", "inbound_down", "group_last_step", "cfg_broken",
    "node_offline", "node_online", "node_ru_offline",
    "xray_ru_open", "ru_guard", "settings_reverted", "settings_revert_failed",
    "host_mem", "host_disk", "host_cert", "rules_rf", "user_quota", "user_expire",
})
_QUIET_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")
_LIM_UID_RE = re.compile(r"^u-[0-9a-f]{8}$")
QUIET_HOLD_MAX_AGE = 86400


def read_notify_ext():
    """Read panel ``notify_ext.json`` (extended switches + ``quiet_hours``)."""
    p = os.path.join(paths.panel_dir(), "notify_ext.json")
    raw = util.read_text(p)
    try:
        doc = json.loads(raw) if raw else {}
    except ValueError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    raw_push = thresholds.legacy_push(doc)
    push = dict(thresholds.LEGACY_PUSH, **raw_push)
    qh = quiet_settings(doc)
    inherit = "thresholds" not in doc or "hold_delay_min" not in doc
    values, delay = thresholds.for_node(doc, data.state_doc() if inherit else None)
    return {"push": push, "raw_push": raw_push, "quiet_hours": qh, "hold_delay_min": delay,
            "thresholds": values}


def quiet_settings(doc):
    qh_raw = doc.get("quiet_hours") if isinstance(doc.get("quiet_hours"), dict) else {}
    qh = {
        "enabled": bool(qh_raw.get("enabled") is True),
        "start": "23:00",
        "end": "08:00",
        "critical_bypass": qh_raw.get("critical_bypass") is not False,
    }
    for fld in ("start", "end"):
        v = qh_raw.get(fld)
        m = _QUIET_HHMM_RE.match(v.strip()) if isinstance(v, str) else None
        if m and 0 <= int(m.group(1)) <= 23 and 0 <= int(m.group(2)) <= 59:
            qh[fld] = "%02d:%02d" % (int(m.group(1)), int(m.group(2)))
    return qh


def is_quiet_hours_now(now=None, qh=None):
    """Return True when notification quiet hours are enabled and active at ``now`` (server timezone ``kaskad.tz``)."""
    if qh is None:
        qh = read_notify_ext()["quiet_hours"]
    if not isinstance(qh, dict) or not qh.get("enabled"):
        return False
    m_s = _QUIET_HHMM_RE.match(str(qh.get("start") or ""))
    m_e = _QUIET_HHMM_RE.match(str(qh.get("end") or ""))
    if not m_s or not m_e:
        return False
    s_m = int(m_s.group(1)) * 60 + int(m_s.group(2))
    e_m = int(m_e.group(1)) * 60 + int(m_e.group(2))
    if s_m == e_m:
        return False
    z = tz.zone()
    if now is None:
        lt = tz.local(None, z)
        cur_m = lt.tm_hour * 60 + lt.tm_min
    elif isinstance(now, datetime.datetime):
        if now.tzinfo is not None:
            lt = tz.local(now.timestamp(), z)
            cur_m = lt.tm_hour * 60 + lt.tm_min
        else:
            cur_m = now.hour * 60 + now.minute
    else:
        lt = tz.local(float(now), z)
        cur_m = lt.tm_hour * 60 + lt.tm_min
    if s_m < e_m:
        return s_m <= cur_m < e_m
    return cur_m >= s_m or cur_m < e_m


def host_crossings(health, now, settings, push, qh, previous):
    """Return recoveries and eligible crossings. Each channel commits only its own successful delivery."""
    if not isinstance(health, dict) or health.get("level") == "off":
        return previous, {}, []
    at = health.get("at")
    if type(at) not in (int, float) or not 0 <= now - at <= 90:
        return previous, {}, []
    checks = health.get("checks")
    if not isinstance(checks, dict):
        return previous, {}, []
    quiet = is_quiet_hours_now(now, qh)
    active = dict(previous)
    pending, lines = {}, []
    for key, spec in thresholds.SPECS.items():
        kind, limit = spec["kind"], settings.get(key)
        if not kind.startswith("host_"):
            continue
        if limit is None or not push_on(kind, push):
            active.pop(key, None)
            continue
        value = thresholds.reading(health, key)
        if value is None:
            continue
        old = active.get(key) or {}
        if old.get("limit") != limit:
            active.pop(key, None)
            old = {}
        diff = thresholds.margin(key, value, limit)
        if diff < 0:
            # A small oscillation around the configured value is the same incident.
            if old and -diff >= max(spec["step"], limit * 0.05):
                active[key] = dict(old, active=False)
            continue
        if old.get("active") or (old and 0 <= now - old["sent"] < 3600):
            continue
        if quiet and not (kind in CRITICAL_PUSH_KINDS and qh.get("critical_bypass", True)):
            continue
        pending[key] = {"limit": limit, "active": True, "sent": now}
        lines.append(thresholds.threshold_text(key, value, limit))
    return active, pending, lines


def is_critical_event(e):
    """True when event ``e`` is critical and allowed to bypass quiet hours when ``critical_bypass`` is True."""
    if not isinstance(e, dict):
        return False
    kind = str(e.get("kind") or "")
    if kind in CRITICAL_PUSH_KINDS:
        return True
    args = e.get("args") if isinstance(e.get("args"), dict) else {}
    if kind in HOST_KINDS and args.get("level") == "crit":
        return True
    return False


def _quiet_blocks(now, critical=False):
    """For direct notifications that can be re-evaluated on the next monitor tick."""
    qh = read_notify_ext()["quiet_hours"]
    return is_quiet_hours_now(now, qh) and not (critical and qh.get("critical_bypass", True))


def ext30_button_label(lang=None):
    return tr("bot.mon.limit.extend", lang)


def user_limit_markup(uid, lang=None):
    """Inline keyboard markup attaching ``+30 дн. Продлить`` (``lim_ext30:<uid>``) to user expiry/quota alerts."""
    if not isinstance(uid, str) or not _LIM_UID_RE.match(uid):
        return None
    return inline([[(ext30_button_label(lang=lang), "lim_ext30:%s" % uid)]])


def extract_limit_uid(events):
    """Only an expiry alert has a matching +30 day action."""
    for e in events or ():
        if not isinstance(e, dict):
            continue
        if e.get("kind") != "user_expire":
            continue
        args = e.get("args") if isinstance(e.get("args"), dict) else {}
        cand = e.get("user_id") or e.get("uid") or args.get("user_id") or args.get("uid")
        if isinstance(cand, str) and _LIM_UID_RE.match(cand):
            return cand
    return None


def build_user_limit_push(kind, uid, user_name="", detail="", lang=None):
    """Build ``(html_text, inline_markup)`` for a ``user_expire`` or ``user_quota`` Telegram alert."""
    who = h(user_name or uid)
    extra = (" — %s" % h(detail)) if detail else ""
    if kind == "user_quota":
        msg = tr("bot.mon.limit.quota", lang, user=who, detail=extra)
        return msg, None
    else:
        msg = tr("bot.mon.limit.expired", lang, user=who, detail=extra)
    return msg, user_limit_markup(uid, lang=lang)


def handle_lim_ext30_callback(ctx, cb_data):
    """Handle ``lim_ext30:<uid>`` inline button press (strictly admin-verified): extend expiry +30d."""
    from ..errors import KaskadError
    from ..gw import limits, model
    lang = ctx.app.lang() if hasattr(ctx, "app") and hasattr(ctx.app, "lang") else "ru"
    if not hasattr(ctx, "app") or ctx.app.access(ctx.chat_id) != "ok":
        toast = tr("bot.menu.no_access_toast", lang)
        if getattr(ctx, "callback_id", None):
            ctx.app.safe(ctx.app.api.answer_callback, ctx.callback_id, toast)
        return {"ok": False, "error": "forbidden"}
    raw_uid = cb_data.split(":", 1)[1].strip() if isinstance(cb_data, str) and ":" in cb_data else ""
    if not _LIM_UID_RE.match(raw_uid):
        ctx.reply(menus.old_button(), menus.back())
        return {"ok": False, "error": "bad_uid"}
    try:
        res = limits.extend_expiry(
            raw_uid,
            days=30,
            resume=True,
            require_existing=True,
            runner=getattr(ctx.app, "runner", None),
        )
    except (model.NotFound, KaskadError) as e:
        err_txt = h(util.redact(str(e)))
        ctx.send(err_txt)
        return {"ok": False, "error": str(e)}
    exp_date = str(res.get("expires_date") or "")
    u_info = res.get("user") if isinstance(res.get("user"), dict) else {}
    uname = str(u_info.get("name") or res.get("user_name") or raw_uid)
    note = tr("bot.mon.limit.extended", lang, user=h(uname), date=h(exp_date))
    if getattr(ctx, "callback_id", None):
        toast = tr("bot.mon.limit.until", lang, date=exp_date)
        ctx.app.safe(ctx.app.api.answer_callback, ctx.callback_id, toast)
    ctx.send(note)
    util.log_action("BOT lim_ext30: %s -> %s" % (raw_uid, exp_date))
    return {"ok": True, "user_id": raw_uid, "expires_date": exp_date, "expires_at": res.get("expires_at")}


class Monitor(object):
    def __init__(self, app, workers=4, sync=False):
        self.app = app
        self.sync = sync
        self._lock = threading.Lock()
        self._state = {}                # ip -> {"fails", "alerted", "last_alert", "last_check", "running", "status"}
        self._pool = None if sync else concurrent.futures.ThreadPoolExecutor(workers)
        self._thread = None
        self._gw_at = 0.0
        self._confs = (None, [])        # (signature of the monitors directory, parsed confs)
        doc = store.read_json(_store_path(), {})
        doc = doc if isinstance(doc, dict) else {}
        alerted = doc.get("alerted") if isinstance(doc.get("alerted"), dict) else {}
        self._alerted = dict((ip, v) for ip, v in alerted.items() if data.valid_ip(ip) and isinstance(v, (int, float)))
        gw = doc.get("gw_ts")
        self._gw_seen = gw if isinstance(gw, (int, float)) and not isinstance(gw, bool) else None
        # The collector stamps events in whole seconds, but assigns a distinct increasing id.
        # A legacy cursor without an id has consumed the complete second.
        self._gw_id = doc.get("gw_id") if type(doc.get("gw_id")) is int else None
        pending = doc.get("exit_held")
        self._exit_held = {k: e for k, e in pending.items()
                           if isinstance(e, dict) and e.get("exit") == k and
                           e.get("kind") in ("exit_dead", "exit_degraded") and
                           type(e.get("ts")) in (int, float)} if isinstance(pending, dict) else {}
        self._gw_offline_at = 0         # when live.policy last said the node is offline (memory only)
        rf = doc.get("rf_sent")
        self._rf_sent = rf if isinstance(rf, str) else None
        seen = doc.get("rules_seen")
        self._rules_seen = {k for k in seen if isinstance(k, str)} if isinstance(seen, list) else set()
        previous = doc.get("threshold_state")
        self._threshold_state = {k: v for k, v in previous.items()
                                 if k in thresholds.SPECS and isinstance(v, dict)
                                 and type(v.get("sent")) in (int, float)} if isinstance(previous, dict) else {}
        self._core_sent = doc.get("core_sent")
        cs = doc.get("cfg_sent")      # 3.3.7.16 Ф14: the keys of the broken sources of the path already said
        self._cfg_sent = sorted(set(x for x in cs if isinstance(x, str))) if isinstance(cs, list) else []
        ad = doc.get("addr_sent")     # 3.3.7.17: the pairs «device:N» of the pins not given, already said
        self._addr_sent = sorted(set(x for x in ad if isinstance(x, str))) if isinstance(ad, list) else []
        ru = doc.get("ru_told")         # T15 Q5: the ``ts`` of the node_ru_offline said by ``ru_hold_tick``
        self._ru_told = ru if isinstance(ru, (int, float)) and not isinstance(ru, bool) else None
        waiting = doc.get("ru_wait")
        self._ru_wait = waiting if type(waiting) in (int, float) else None
        down = doc.get("inbound_down")
        self._inbound_down = {k for k in down if isinstance(k, str)} if isinstance(down, list) else set()
        qh_held = doc.get("quiet_held")
        self._quiet_held = [x for x in qh_held if isinstance(x, dict) and isinstance(x.get("text"), str)] if isinstance(qh_held, list) else []
        lim_s = doc.get("lim_sent")
        self._lim_sent = sorted(set(x for x in lim_s if isinstance(x, str))) if isinstance(lim_s, list) else []
        self._rf_at = 0.0
        self.host = hostwatch.HostWatch(app, self._send, gw_line)
        self._host_at = time.monotonic()    # the light health without the gateway: the first minute after the start
        self._skip_key = None           # skip_tick: (mtime of the queue, the day, the mark) of its last full look
        self._skip_told = set()         # the days of the push of the skips decided by this bot (memory only)
        self._done_key = None           # done_tick: (mtime of the queue, the mark) of its last full look
        self._done_told = set()         # (ts, id) of the checks whose push this bot decided (memory only)
        self._last_send_net_err = False

    # ── thread ──
    def start(self):
        self._thread = threading.Thread(target=self._loop, name="kaskad-bot-monitor")
        self._thread.daemon = True
        self._thread.start()

    def stop(self):
        if self._thread is not None:
            self._thread.join(3)
        if self._pool is not None:
            self._pool.shutdown(wait=False)

    def _loop(self):
        while not self.app.stop_event.wait(TICK):
            try:
                with use_lang(self.app.lang()):          # alerts speak the server's language
                    self.tick()
            except Exception as e:                   # noqa: BLE001 — the thread must live on
                self.app._worker_error(e)

    # ── persisted state ──
    def _persist(self):
        with self._lock:
            doc = {"v": 1, "alerted": dict(self._alerted), "gw_ts": self._gw_seen, "gw_id": self._gw_id,
                   "rf_sent": self._rf_sent,
                   "rules_seen": sorted(self._rules_seen), "threshold_state": dict(self._threshold_state),
                   "ru_told": self._ru_told, "cfg_sent": list(self._cfg_sent), "addr_sent": list(self._addr_sent),
                   "quiet_held": list(self._quiet_held), "exit_held": self._exit_held,
                   "ru_wait": self._ru_wait, "inbound_down": sorted(self._inbound_down),
                   "lim_sent": list(self._lim_sent), "core_sent": self._core_sent}
        try:
            store.write_json(_store_path(), doc)
        except OSError as e:
            self.app.note_error(tr("bot.log.monitor_json", why=e))

    def _st(self, ip):
        st = self._state.get(ip)
        if st is None:
            last = max(monitors.last_alert(ip), self._alerted.get(ip, 0))
            st = {"fails": 0, "alerted": ip in self._alerted, "last_alert": last, "last_check": None,
                  "running": False, "status": None}
            self._state[ip] = st
        return st

    def forget(self, ip=None):
        """A monitor was removed or changed: its counters (and its «alerted» mark) go."""
        with self._lock:
            if ip is None:
                self._state.clear()
                self._alerted.clear()
            else:
                self._state.pop(ip, None)
                self._alerted.pop(ip, None)
        self._persist()

    def state_of(self, ip):
        with self._lock:
            st = self._state.get(ip)
            if st is None:
                return "down" if ip in self._alerted else None
            return "down" if st["alerted"] else st["status"]

    # ── servers ──
    def confs(self):
        sig = snapshot.signature(paths.monitors())
        if sig is None:
            return []
        if self._confs[0] != sig:
            self._confs = (sig, monitors.read_all())
        return self._confs[1]

    def tick(self, now=None):
        now = self.app.clock() if now is None else now
        mons = self.confs()
        due = []
        with self._lock:
            live_ips = set(m["ip"] for m in mons)
            for ip in list(self._state):
                if ip not in live_ips:
                    del self._state[ip]
            for m in mons:
                st = self._st(m["ip"])
                if st["running"]:
                    continue
                if st["last_check"] is None or now - st["last_check"] >= m["interval"]:
                    st["last_check"] = now
                    st["running"] = True
                    due.append(m)
        if due:
            _, rows = data.forwards(self.app.runner)
            for m in due:
                port, proto = data.port_for(rows, m["ip"])
                if self.sync:
                    self._check(m, port, proto)
                else:
                    self._pool.submit(self._check, m, port, proto)
        if time.monotonic() - self._gw_at >= GW_EVERY or self.sync:
            self._gw_at = time.monotonic()
            self.flush_quiet_held(now)
            self.gw_tick(now)
        if time.monotonic() - self._rf_at >= RF_EVERY or self.sync:
            self._rf_at = time.monotonic()
            self.rf_tick(now)
            self.cfg_tick(now)
            self.addr_tick(now)
            self.limits_tick(now)
            self.xray_tick(now)
        if time.monotonic() - self._host_at >= HOST_EVERY:
            self._host_at = time.monotonic()
            self.host_tick(now)

    def _check(self, m, port, proto):
        try:
            r = self.app.prober.smart(m["ip"], 3, port, proto)
            with use_lang(self.app.lang()):
                self.judge(m, r, self.app.clock())
        except Exception as e:                       # noqa: BLE001
            self.app._worker_error(e)
        finally:
            with self._lock:
                st = self._state.get(m["ip"])
                if st is not None:
                    st["running"] = False

    def judge(self, m, r, now):
        """One check result of monitor ``m``: count, alert after FAILS, recover."""
        ip = m["ip"]
        ok = r is not None and r[1] <= m["threshold"]
        recover = alert = False
        with self._lock:
            st = self._st(ip)
            if ok:
                st["fails"] = 0
                st["status"] = "up"
                recover = st["alerted"]
            else:
                st["fails"] += 1
                if st["fails"] >= FAILS:
                    st["status"] = "down"
                    alert = now - st["last_alert"] >= m["cooldown"]
        if (recover or alert) and _quiet_blocks(now, critical=alert):
            return ok
        label = menus.ip_short_html(ip, aliases.read_all()) if recover or alert else ""
        if recover:
            text = tr("bot.mon.recovered", server=label, ms=fmt_ms(r[1]), how=h(r[0]))
            if self._send(text):
                with self._lock:
                    st["alerted"] = False
                    self._alerted.pop(ip, None)
                self._persist()
                util.log_action("MONITOR OK: %s ping=%sms" % (ip, fmt_ms(r[1])))
        elif alert:
            fails = st["fails"]
            checks = trn("bot.mon.checks", fails)
            if r is None:
                ping = "TIMEOUT"
                text = tr("bot.mon.alert_timeout", server=label, threshold=m["threshold"], checks=checks)
            else:
                ping = fmt_ms(r[1])
                # A slow alert must not display the threshold itself as the measured delay.
                if float(ping) <= m["threshold"]:
                    ping = ("%.3f" % r[1]).rstrip("0").rstrip(".")
                    if float(ping) <= m["threshold"]:
                        ping = ">%d" % m["threshold"]
                text = tr("bot.mon.alert_slow", server="%s [%s]" % (label, h(r[0])), ms=ping,
                          threshold=m["threshold"], checks=checks)
            if self._send(text):
                with self._lock:
                    st["alerted"] = True
                    st["last_alert"] = now
                    self._alerted[ip] = now
                self._persist()
                monitors.set_last_alert(ip, now)
                util.log_action("ALERT: %s ping=%s threshold=%dms" % (ip, ping if ping == "TIMEOUT" else ping + "ms",
                                                                      m["threshold"]))
        return ok

    def _send(self, text, markup=None):
        self._last_send_net_err = False
        chat = self.app.cfg.chat_id
        if not chat or not self.app.cfg.token:
            return False
        try:
            if markup is None:
                self.app.api.send_message(chat, text)
            else:
                self.app.api.send_message(chat, text, markup)
            return True
        except NetworkError as e:
            self._last_send_net_err = True
            self.app.note_error(tr("bot.log.alert_not_sent", why=e))
            return False
        except ApiError as e:
            self.app.note_error(tr("bot.log.alert_not_sent", why=e))
            return False

    def _direct(self, kind, text, now, markup=None, **fields):
        """A notification generated here rather than by the collector."""
        sent = self._send(text, markup) if markup is not None else self._send(text)
        if sent:
            feed.record(kind, text, self.app.clock() if now is None else now, **fields)
        return sent

    def flush_quiet_held(self, now=None):
        """Deliver deferred non-critical alerts once quiet hours have ended."""
        now = self.app.clock() if now is None else now
        ext = read_notify_ext()
        if is_quiet_hours_now(now, ext["quiet_hours"]):
            return False
        if not self._quiet_held:
            return False
        changed = False
        while self._quiet_held:
            item = self._quiet_held[0]
            ts = item.get("ts") or 0
            if now - ts <= QUIET_HOLD_MAX_AGE:
                uid = item.get("uid") if item.get("direct") == "user_expire" or item.get("expiry") else None
                mk = user_limit_markup(uid, lang=self.app.lang()) if uid else None
                if item.get("direct") in ("user_expire", "user_quota"):
                    if not push_on(item["direct"], push_switches()):
                        self._quiet_held.pop(0)
                        self._persist()
                        continue
                    sent = self._direct(item["direct"], item["text"], now, mk)
                else:
                    sent = self._send(item["text"], mk) if mk is not None else self._send(item["text"])
                if not sent:
                    break  # retry this item and the untouched tail in order
            self._quiet_held.pop(0)
            self._persist()  # a restart during the next send must not replay this one
            changed = True
        return changed

    def limits_tick(self, now=None):
        """Offer an extension for expiring access only. It cannot refill a quota."""
        from ..gw import limits, model
        now = self.app.clock() if now is None else now
        ext = read_notify_ext()
        ext_raw = ext.get("raw_push") or {}
        qh = ext["quiet_hours"]
        quiet_now = is_quiet_hours_now(now, qh)
        try:
            st = data.state_doc()
            rows = limits.list_limits(st=st, now=int(now))
        except Exception:                           # noqa: BLE001
            return
        gw_stored = (((st.get("gateway") or {}).get("notify") or {}).get("push")
                     if isinstance(st, dict) and isinstance(st.get("gateway"), dict)
                     and isinstance((st.get("gateway") or {}).get("notify"), dict) else None)
        gw_stored = gw_stored if isinstance(gw_stored, dict) else {}
        gw_eff = (model.notify(st if isinstance(st, dict) else {}).get("push") or {})

        def _push_on(kind):
            if isinstance(gw_stored.get(kind), bool):
                return gw_stored[kind]
            if isinstance(ext_raw.get(kind), bool):
                return ext_raw[kind]
            if isinstance(gw_eff.get(kind), bool):
                return gw_eff[kind]
            return True

        cur_keys = []
        dirty = False
        net_aborted = False
        custom = ext.get("thresholds") or {}

        def _try_direct(kind, text, markup=None):
            nonlocal net_aborted
            if net_aborted:
                return False
            ok = self._direct(kind, text, now, markup)
            if not ok and self._last_send_net_err:
                net_aborted = True
            return ok

        def early(kind, sig, text, uid=None):
            nonlocal dirty
            cur_keys.append(sig)
            if sig in self._lim_sent or net_aborted:
                return
            markup = user_limit_markup(uid, lang=self.app.lang()) if uid else None
            if not _push_on(kind) or (not quiet_now and _try_direct(kind, text, markup)):
                self._lim_sent.append(sig)
                dirty = True

        if not rows:
            # A missing snapshot is not evidence of a new quota period.
            cur_keys.extend(k for k in self._lim_sent if not k.startswith("exit_warn:"))
        for row in rows or ():
            if net_aborted:
                break
            if not isinstance(row, dict):
                continue
            u = row.get("user") if isinstance(row.get("user"), dict) else {}
            uid = str(u.get("id") or row.get("user_id") or "")
            if not _LIM_UID_RE.match(uid):
                continue
            uname = str(u.get("name") or row.get("user_name") or uid)
            if row.get("expired"):
                sig = "exp:%s:%s" % (uid, row.get("expires_at") or "")
                cur_keys.append(sig)
                if sig not in self._lim_sent:
                    if _push_on("user_expire"):
                        txt, mk = build_user_limit_push("user_expire", uid, uname, str(row.get("expires_date") or ""), lang=self.app.lang())
                        if quiet_now and not qh.get("critical_bypass", True):
                            self._quiet_held.append({"ts": now, "text": txt, "uid": uid, "direct": "user_expire"})
                            self._lim_sent.append(sig)
                            dirty = True
                        elif _try_direct("user_expire", txt, mk):
                            self._lim_sent.append(sig)
                            dirty = True
                    else:
                        self._lim_sent.append(sig)
                        dirty = True
            if net_aborted:
                break
            pct = row.get("pct")
            over_quota = row["quota_exceeded"] if "quota_exceeded" in row else bool(
                row.get("over_quota") or (isinstance(pct, (int, float)) and pct >= 100 and row.get("quota_bytes"))
            )
            # Early reminders never change the account or replace the final notification.
            days = custom.get("user_expire")
            exp = row.get("expires_at")
            if days and not row.get("expired") and type(exp) in (int, float) and 0 < exp - now <= days * 86400:
                early("user_expire", "exp_warn:%s:%s" % (uid, exp), tr("bot.mon.limit.exp_warn",
                      user=h(uname), date=h(str(row.get("expires_date") or ""))), uid)
            if net_aborted:
                break
            warn = custom.get("user_quota")
            used, quota = row.get("used_bytes"), row.get("quota_bytes")
            if type(used) is int and type(quota) is int and quota > 0:
                pct = 100 * used / quota
            left = custom.get("user_remaining")
            if quota and not over_quota and (warn or left):
                sig = "quota_warn:%s:%s" % (uid, row.get("period_start") or "")
                cur_keys.append(sig)
                if left and type(used) is int and 0 < quota - used <= left * (1024 ** 3):
                    early("user_quota", sig, tr("bot.mon.limit.remaining", name=h(uname),
                          gb="%.2f" % ((quota - used) / (1024 ** 3))))
                elif warn and type(pct) in (int, float) and warn <= pct < 100:
                    early("user_quota", sig, tr("bot.mon.limit.quota_warn", user=h(uname), pct=int(pct)))
            if net_aborted:
                break
            if over_quota and row.get("quota_bytes"):
                sig_q = "quota100:%s:%s" % (uid, row.get("period_start") or "")
                cur_keys.append(sig_q)
                if sig_q not in self._lim_sent:
                    if _push_on("user_quota"):
                        pct_num = int(round(pct)) if isinstance(pct, (int, float)) else 100
                        txt, mk = build_user_limit_push("user_quota", uid, uname, "%s%%" % max(100, pct_num), lang=self.app.lang())
                        if quiet_now and not qh.get("critical_bypass", True):
                            self._quiet_held.append({"ts": now, "text": txt, "uid": uid, "direct": "user_quota"})
                            self._lim_sent.append(sig_q)
                            dirty = True
                        elif _try_direct("user_quota", txt, mk):
                            self._lim_sent.append(sig_q)
                            dirty = True
                    else:
                        self._lim_sent.append(sig_q)
                        dirty = True
        warn = custom.get("exit_quota")
        left = custom.get("exit_remaining")
        if not net_aborted and ((warn and warn < 100) or left):
            from ..gw import pins, policy
            live = data.live_doc()
            exits = live.get("exits")
            if not isinstance(exits, dict) or node_offline_now(live):
                cur_keys.extend(k for k in self._lim_sent if k.startswith("exit_warn:"))
            else:
                traffic = pins.traffic_read()
                zone = tz.zone()
                for eid, rec in exits.items():
                    if net_aborted:
                        break
                    if not isinstance(rec, dict):
                        continue
                    pref = model.exit_pref(st, eid)
                    quota = pref.get("quota")
                    limit = policy.quota_gb(quota)
                    if not limit:
                        continue
                    per = pins.period_of(traffic, eid, quota, now, zone)
                    sig = "exit_warn:%s:%s" % (eid, per)
                    cur_keys.append(sig)
                    if (not pref["enabled"] or rec.get("enabled") is False or rec.get("mute_notify")
                            or policy.exit_mute_notify(st, eid)):
                        continue
                    used = pins.used(traffic, eid, quota, now, zone)
                    pct = 100 * used / (limit * 1e9)
                    if left and 0 < limit * 1e9 - used <= left * 1e9:
                        early("exit_quota", sig, tr("bot.mon.limit.remaining", name=h(str(rec.get("label") or eid)),
                              gb="%.2f" % (limit - used / 1e9)))
                    elif warn and warn <= pct < 100:
                        early("exit_quota", sig, tr("bot.mon.limit.exit_warn",
                              name=h(str(rec.get("label") or eid)), pct=int(pct)))
        if not net_aborted:
            active_set = set(cur_keys)
            pruned = sorted(set(k for k in self._lim_sent if k in active_set))
            if pruned != sorted(set(self._lim_sent)):
                self._lim_sent = pruned
                dirty = True
        if dirty:
            self._persist()

    def rf_tick(self, now=None):
        """Check both the consent and list changes against one saved gateway configuration."""
        from .. import state as kstate
        from ..errors import KaskadError
        from ..gw import model
        try:
            st = kstate.load()
        except (KaskadError, OSError, ValueError):
            return
        ext = read_notify_ext()
        qh = ext["quiet_hours"]
        quiet = is_quiet_hours_now(self.app.clock() if now is None else now, qh)
        stored = model.peek(st).get("notify")
        raw = stored.get("push") if isinstance(stored, dict) else None
        push = dict(ext["raw_push"])
        if isinstance(raw, dict):
            push.update({k: v for k, v in raw.items() if isinstance(v, bool)})

        def accepted(kind, text):
            if not push_on(kind, push):
                return True                   # muted while active, never replay on re-enable
            if quiet and not (qh["critical_bypass"] and kind in CRITICAL_PUSH_KINDS):
                return False                  # re-evaluate after quiet hours, no stale text in quiet_held
            return self._direct(kind, text, now, inline([[(tr("bot.gw.btn_panel"), "gwl")]]))

        sig, text = rf_news(self._rf_sent, st=st)
        if sig is not None and sig != self._rf_sent and (text is None or accepted("rules_rf", text)):
            if text and push_on("rules_rf", push):
                util.log_action("BOT rf: %s" % sig)
            self._rf_sent = sig
            self._persist()
        if sig in (None, "nogw"):
            return
        active = rules_list_news(st, self._rules_seen)
        if active is None:
            return
        seen = self._rules_seen.intersection(active)
        for kind, key in (("rules_list_fail", "bot.mon.rules_list_fail"), ("rules_rf", "bot.mon.rules_list_rf")):
            fresh = [k for k, (group, label) in active.items() if group == kind and k not in seen and label]
            if not fresh:
                continue
            labels = list(dict.fromkeys(active[k][1] for k in fresh))
            lines = ["• " + h(name) for name in labels[:CFG_LINES_MAX]]
            if len(labels) > CFG_LINES_MAX:
                lines.append(tr("bot.mon.cfg_more", n=len(labels)-CFG_LINES_MAX))
            if accepted(kind, tr(key, lines="\n".join(lines))):
                seen.update(fresh)
        if seen != self._rules_seen:
            self._rules_seen = seen
            self._persist()

    # ── the path of traffic by levels (3.3.7.16 Ф14) ──
    def cfg_tick(self, now=None):
        """One message on a new broken source of the path (module docstring); nothing to read — nothing."""
        keys, text = cfg_news(self._cfg_sent)
        if keys is None or keys == self._cfg_sent:
            return
        if text is not None:
            if _quiet_blocks(now, critical=True) or not self._direct(CFG_KIND, text, now, inline([[(tr("bot.gw.btn_panel"), "gwl")]])):
                return                           # not taken — the next round says it again
            util.log_action("BOT cfg: %d broken source line(s) said" % len(set(keys) - set(self._cfg_sent)))
        self._cfg_sent = keys
        self._persist()

    # ── the weekly check of the Xray core (the switch of the «Ядро Xray» card, off by default) ──
    def xray_tick(self, now=None):
        """Always report failed core switches. The weekly release check is a separate opt-in."""
        from ..gw import xray as gxray
        activation = gxray.core_activation()
        warning = gxray.core_warning(activation)
        if warning and activation.get("id") != self._core_sent and not _quiet_blocks(now, critical=True) \
                and self._send(h(warning)):
            self._core_sent = activation["id"]
            self._persist()
        if not gxray.load_prefs()["auto_check"] or _quiet_blocks(now):
            return

        def run():
            try:
                ver, cur = gxray.weekly_news()
                if ver and self._send(tr("bot.xray.update", v=h(ver), cur=h(cur)),
                                      inline([[(tr("bot.gw.btn_panel"), "gwl")]])):
                    gxray.mark_notified(ver)
                    util.log_action("BOT xray: v%s said" % ver)
            except Exception as e:                       # a round never dies of it; the next week asks again
                util.log_action("BOT xray: weekly check failed: %s" % str(e)[:120])
        if self.sync:
            run()
        else:
            self._pool.submit(run)

    # ── the address of the giving (3.3.7.17) ──
    def addr_tick(self, now=None):
        """One message on a new pair «device × the number of its pin not given» (module docstring)."""
        sig, text = addr_news(self._addr_sent)
        if sig is None or sig == self._addr_sent:
            return
        if text is not None:
            if _quiet_blocks(now) or not self._direct(CFG_KIND, text, now):
                return                           # not taken — the next round says it again
            util.log_action("BOT addr: %d pin(s) not given said" % len(set(sig) - set(self._addr_sent)))
        self._addr_sent = sig
        self._persist()

    # ── gateway ──
    def _flush_exit_held(self, live, now, delay, push, quiet, bypass):
        # Use the current snapshot too: antispam may have withheld the recovery event.
        exits = live.get("exits")
        for eid, e in list(self._exit_held.items()):
            rec = exits.get(eid) if isinstance(exits, dict) else None
            due = e["ts"] + delay
            if (isinstance(exits, dict) and not isinstance(rec, dict)) or not sends(e, push):
                del self._exit_held[eid]
                continue
            rec = rec or {}
            health = rec.get("health") or rec.get("state")
            if rec.get("enabled") is False or rec.get("mute_notify") or health in ("ok", "standby", "removed"):
                del self._exit_held[eid]
                continue
            if now < due:
                continue
            if quiet and not (bypass and is_critical_event(e)):
                # Recheck an ongoing failure after quiet hours. If it recovers first,
                # the intentionally deferred alert must not be replayed as a missed poll.
                self._exit_held[eid] = dict(e, deferred_quiet=True)
                continue
            if health == "unknown":
                if now - due > GW_MAX_AGE:
                    del self._exit_held[eid]
                continue
            if health and (health == "degraded") != (e["kind"] == "exit_degraded"):
                del self._exit_held[eid]
                continue
            if (not health and now - due > GW_MAX_AGE) or self._send(gw_message([gw_line(e)])):
                del self._exit_held[eid]

    def _threshold_tick(self, health, now, ext, push):
        """The collector owns the panel feed. Without a gateway this process owns the light checks."""
        settings, qh = ext.get("thresholds") or {}, ext["quiet_hours"]
        if isinstance(health, dict) and health.get("by") != "collector":
            feed.observe_host(health, now, settings, push, qh)
        active, pending, lines = host_crossings(health, now, settings, push, qh, self._threshold_state)
        if lines and self._send(tr("bot.mon.threshold.title") + "\n" + "\n".join(lines)):
            active.update(pending)
        if active != self._threshold_state:
            self._threshold_state = active
            self._persist()

    def _deliver_gw(self, rows, ts, quiet, bypass, push):
        """Group only the lines that made it through switches and holds. Retry a failed batch as a whole."""
        immediate, deferred = [], []
        down = self._inbound_down.copy()
        for event, line in rows:
            kind, protocol = event.get("kind"), event.get("inbound")
            if kind == "inbound_up":
                if (not isinstance(protocol, str) or protocol not in down) and _critical_profile(push):
                    continue
                if isinstance(protocol, str):
                    down.discard(protocol)
            elif kind == "inbound_down" and isinstance(protocol, str) and protocol:
                down.add(protocol)
            target = deferred if quiet and not (bypass and is_critical_event(event)) else immediate
            target.append((event, line))
        if immediate:
            uid = extract_limit_uid(e for e, _ in immediate)
            text = gw_message([line for _, line in immediate])
            mk = user_limit_markup(uid, lang=self.app.lang()) if uid else None
            if not (self._send(text, mk) if mk is not None else self._send(text)):
                return False
        if deferred:
            uid = extract_limit_uid(e for e, _ in deferred)
            self._quiet_held.append({"ts": ts, "text": gw_message([line for _, line in deferred]), "uid": uid, "expiry": bool(uid)})
        self._inbound_down = down
        return True

    def gw_tick(self, now):
        live = data.live_doc()
        if "events" not in live:
            return
        evs = []
        for e in live.get("events") or []:
            ts = e.get("ts") if isinstance(e, dict) else None
            if isinstance(ts, (int, float)) and not isinstance(ts, bool):
                evs.append(e)
        # Only advance a second's cursor when its complete batch has been handled.
        last_id = {}
        for e in evs:
            if type(e.get("id")) is int:
                last_id[e["ts"]] = max(last_id.get(e["ts"], 0), e["id"])

        if self._gw_seen is None:                     # the first look: what is there is history
            self._gw_seen = max([e["ts"] for e in evs] + [0])
            self._gw_id = last_id.get(self._gw_seen, 0)
            self._persist()
            return
        groups = {}
        for e in evs:
            if e["ts"] > self._gw_seen or (
                    e["ts"] == self._gw_seen and self._gw_id is not None
                    and type(e.get("id")) is int and e["id"] > self._gw_id):
                groups.setdefault(e["ts"], []).append(e)
        ext_cfg = read_notify_ext()
        qh = ext_cfg["quiet_hours"]
        quiet_now = is_quiet_hours_now(now, qh)
        crit_bypass = qh.get("critical_bypass", True)
        delay = ext_cfg.get("hold_delay_min", 30) * 60
        before = dict(self._exit_held)
        self.flush_quiet_held(now)
        push = dict(ext_cfg["push"])
        push.update(push_switches())
        seen, seen_id = self._gw_seen, self._gw_id
        node_off = node_offline_now(live)
        custom = ext_cfg.get("thresholds") or {}
        if node_off:
            self._gw_offline_at = now
        elif any(v is not None for v in custom.values()) or self._threshold_state:
            host = live.get("host")
            if isinstance(host, dict):
                self._threshold_tick(host.get("health"), now, ext_cfg, push)
        # an outage of the server (SE §8.3): from node_offline to node_online nothing is sent — the events are held and
        # counted, node_online brings them in one message; ``seen`` does not pass the outage before that message went.
        # In one round of the collector node_online comes before the other events of the round; of two node_offline of
        # one outage (the collector restarted while offline) the first one gives «с …» (coordinator, З2)
        off, held, carry = None, [], []
        marks = []                                # the days of bench_skipped_day in the lines not sent yet
        dmarks = []                               # (ts, id) of bench_done of this look: done-push.json after it (П-1)
        for ts in sorted(groups):
            batch = dict(self._exit_held)
            grp = sorted(groups[ts], key=lambda e: e.get("kind") != "node_online")
            grp = [e for e in grp if not replaced(e, custom)]
            if off is None and not any(e.get("kind") == "node_online" for e in grp):
                # a round that lost the network: all of it is the outage
                off = next((e for e in grp if e.get("kind") == "node_offline"), None)
            lines = []
            for e in grp:
                kind = str(e.get("kind") or "")
                if kind == "node_offline":
                    off = off or e
                    continue
                if kind == "node_ru_offline":     # T15 Q5: not at once — node_ru_online, or ``ru_hold_tick``
                    continue
                if kind == "node_online":
                    one = since_of_first(e, off)
                    if not push_on(kind, push):
                        pass
                    elif not blip(one, custom.get("node_offline")):
                        lines.append((one, gw_line(one)))
                        if held:
                            lines.append((one, meanwhile_text(held)))
                    else:                         # REV-3379 П-3: a blip — no summary, what it held goes as usual
                        lines.extend((x, HostLine(gw_line(x)) if x.get("kind") in NODE_KINDS else gw_line(x))
                                     for x in held)
                    off, held = None, []
                    continue
                if kind == "node_ru_online" and blip(e, custom.get("node_ru_offline")):
                    continue                      # REV-3379 П-3: «(0 мин)» is no news; the feed keeps it
                if kind == SKIP_KIND:             # B11 (SS §2.5 п. 7): the mark skip-push.json decides, the bot writes it
                    day = (e.get("args") or {}).get("day") if isinstance(e.get("args"), dict) else None
                    if custom.get(SKIP_KIND):
                        continue  # when customized, count actual skips in skip_tick even with the gateway
                    if skipday.decided(day) or day in marks:
                        continue
                    if not push_on(kind, push):
                        _skip_mark(day, False)    # «not to send» is final too
                        continue
                    marks.append(day)
                    lines.append((e, HostLine("%s %s" % (GW_ICONS[SKIP_KIND], h(skipday.text(
                        day, (e.get("args") or {}).get("n") or skipday.MIN, now))))))
                    continue
                if kind == donepush.KIND:         # П-1: the queue gave it again (a file not removed) — said once
                    a = e.get("args") if isinstance(e.get("args"), dict) else {}
                    done_ts = a.get("ts")
                    if isinstance(done_ts, (int, float)) and not isinstance(done_ts, bool):
                        one = (int(done_ts), str(a.get("id") or ""))
                        if donepush.told(*one) or one in dmarks:
                            continue
                        dmarks.append(one)
                eid = e.get("exit")
                if off is None and isinstance(eid, str) and eid:
                    old = self._exit_held.get(eid)
                    if old and old["kind"] != kind and kind in (
                            "exit_alive", "exit_recovered", "exit_removed", "exit_standby", "exit_dead", "exit_degraded"):
                        del self._exit_held[eid]
                        # Just like notify.feed.select, measure the duration at the transition, not
                        # when the bot happens to poll. Keep a due alarm and its resolution in one
                        # retryable batch even if the current snapshot already says "ok".
                        args = e.get("args") if isinstance(e.get("args"), dict) else {}
                        muted = args.get("push") is False or e.get("push") is False
                        if (ts >= old["ts"] + delay and not muted and sends(old, push)
                                and not old.get("deferred_quiet")
                                and (not quiet_now or crit_bypass and is_critical_event(old))):
                            lines.append((old, gw_line(old)))
                        elif kind in ("exit_alive", "exit_recovered"):
                            continue
                        old = None
                    if kind in ("exit_dead", "exit_degraded"):
                        if delay and sends(e, push):
                            if not old or old["kind"] != kind:
                                self._exit_held[eid] = e
                            continue              # a repeat does not restart the clock
                        self._exit_held.pop(eid, None)
                if not sends(e, push):
                    continue
                if off is not None:
                    held.append(e)
                    continue
                lines.append((e, HostLine(gw_line(e)) if kind in NODE_KINDS else gw_line(e)))
            if off is not None:
                if not self._outage_over(groups, ts, off, now, node_off, self._gw_offline_at):
                    break                         # the outage goes on: the bot waits, seen stays before it
                carry += lines                    # closed later in this look (or given up): sent with that message
                continue
            lines, carry = carry + lines, []
            sent = bool(lines) and now - ts <= GW_MAX_AGE
            if sent and not self._deliver_gw(lines, ts, quiet_now, crit_bypass, push):
                self._exit_held = batch
                break
            for day in marks:                     # sent, or too old to be news: decided either way
                _skip_mark(day, sent)
            marks = []
            for one in dmarks:
                _done_mark(*one)
            dmarks = []
            seen, seen_id = ts, last_id.get(ts, 0)
        else:
            if off is not None:                   # no node_online for NODE_HOLD: what was held — in the past tense
                lines = carry
                if push_on("node_offline", push):
                    lines = [(off, held_line(off))] + ([(off, meanwhile_text(held))] if held else []) + carry
                news = max(off.get("ts") or 0, self._gw_offline_at) + NODE_HOLD    # when the hold ran out
                if now - news > GW_MAX_AGE:       # the bot was down: an old hold is not news (3.3.5)
                    lines = []
                if not lines or self._deliver_gw(lines, news, quiet_now, crit_bypass, push):
                    for day in marks:             # the skips went with «Сервер был без связи» (or too old): decided
                        _skip_mark(day, bool(lines))
                    for one in dmarks:            # the checks too: said in «За это время» (REV-ns-b7-2 П-6)
                        _done_mark(*one)
                    seen = max(groups)
                    seen_id = last_id.get(seen, 0)
        if not node_off and off is None and (not groups or (
                seen == max(groups) and seen_id == last_id.get(seen, 0))):
            self._flush_exit_held(live, now, delay, push, quiet_now, crit_bypass)
        if seen != self._gw_seen or seen_id != self._gw_id or before != self._exit_held:
            self._gw_seen, self._gw_id = seen, seen_id
            self._persist()
        self.ru_hold_tick(live, now, push, node_off)

    def ru_hold_tick(self, live, now, push=None, node_off=False):
        """T15 Q5 (SPEC-groups §10): an outage of the Russian addresses still open RU_HOLD s after it began — its
        ``node_ru_offline`` said ONCE (the mark ``ru_told`` in monitor.json); never while the node itself is offline
        (the bot holds everything then), never older news than GW_MAX_AGE (the bot was down), not with its switch off."""
        first = open_ru(live.get("events") if isinstance(live, dict) else None)
        ts = first.get("ts") if first else None
        if self._ru_wait is not None and self._ru_wait != ts:
            self._ru_wait = None  # recovered or replaced by a different incident
            self._persist()
        if first is None or node_off:
            return
        since = _since(first)
        ext = read_notify_ext()
        minutes = (ext.get("thresholds") or {}).get("node_ru_offline")
        hold = minutes * 60 if minutes else RU_HOLD
        if ts == self._ru_told or since is None or now - since < hold:
            return
        age = now - (since + hold)
        fresh = age <= (QUIET_HOLD_MAX_AGE if self._ru_wait == ts else GW_MAX_AGE)
        if fresh and push_on("node_ru_offline", push_switches() if push is None else push):
            qh = ext["quiet_hours"]
            if not qh.get("critical_bypass", True) and is_quiet_hours_now(now, qh):
                if self._ru_wait != ts:
                    self._ru_wait = ts  # recheck the live incident in the morning, even after a restart
                    self._persist()
                return
            if not self._send(gw_message([gw_line(first)])):
                return                           # not taken — the next look says it again
        self._ru_wait = None
        self._ru_told = ts
        self._persist()

    # ── the light health of a node without the gateway (SPEC-node-score §3.9) ──
    def host_tick(self, now, mono=None):
        """Once a minute (HOST_EVERY): the bot is the owner of the light health when the collector does not work
        (bot/hostwatch.py) — and then of the push of the skips of a day too (SS §2.5 п. 7, B11). An error is the
        thread's error; the round of the monitor lives on."""
        try:
            with use_lang(self.app.lang()):
                ext = read_notify_ext()
                custom = ext.get("thresholds") or {}
                qh = ext["quiet_hours"]
                quiet = is_quiet_hours_now(now, qh)
                held = []

                def replace_alert(event):
                    if thresholds.replaces(event, custom):
                        return True
                    if quiet and not (qh.get("critical_bypass", True) and is_critical_event(event)):
                        held.append(gw_line(event))
                        return True
                    return False

                self.host.replace_alert = replace_alert
                # Previous send failures have no event metadata. Keep them in
                # order rather than letting a fresh critical line bypass for them.
                if quiet and self.host.unsent:
                    self._quiet_held.extend({"ts": ts, "text": line} for ts, line in self.host.unsent
                                            if 0 <= now - ts <= hostwatch.SEND_MAX_AGE)
                    self.host.unsent = []
                    self._persist()
                mine = self.host.tick(now, mono)
                if held:
                    self._quiet_held.append({"ts": now, "text": "\n".join(held)})
                    self._persist()
                if mine:
                    if any(v is not None for v in custom.values()) or self._threshold_state:
                        from ..gw import hostmon
                        self._threshold_tick(dict(hostmon.light(self.host.state, lang=False), at=now),
                                             now, ext, push_switches())
                    self.done_tick(now, quiet)
                minimum = custom.get(SKIP_KIND)
                if not quiet and (mine or (minimum and not node_offline_now(data.live_doc()))):
                    self.skip_tick(now, minimum)
                return mine
        except Exception as e:                       # noqa: BLE001
            self.app._worker_error(e)
            return None

    def skip_tick(self, now, minimum=None):
        """Skipped scheduled checks. With a custom count the monitor reads history even with the gateway.
        Without the gateway: the skips of the queue — «yesterday», then «today»; ≥ 2 and later than the mark —
        the push (the switch on) and the mark (only grows)."""
        from ..bench import history
        # The collector drains the spool to the DB. A constant spool mtime does not mean no new history.
        if minimum is None and _skip_key(now) == self._skip_key:
            return
        try:
            runs = history.runs(frm=now - 3 * 86400, now=now, by="schedule", status="skipped", limit=500)["runs"]
        except Exception:                            # noqa: BLE001 — no history: nothing to count
            return
        push = push_switches()
        for day, n in skipday.days_to_tell(runs, now):
            if n < (minimum or skipday.MIN) or day in self._skip_told:               # REV П-3: decided, the mark not written (a full disk) — not again
                continue
            if not push_on(SKIP_KIND, push):
                _skip_mark(day, False)
                self._skip_told.add(day)
                continue
            line = "%s %s" % (GW_ICONS[SKIP_KIND], h(skipday.text(day, n, now)))
            if not self._send(line):
                return                               # REV П-2: «yesterday» not sent — «today» waits (the mark grows)
            if minimum:
                feed.record(SKIP_KIND, line, now, args={"n": n, "day": day})
            _skip_mark(day, True)
            self._skip_told.add(day)
        self._skip_key = _skip_key(now)

    def done_tick(self, now, quiet=False):
        """Without the gateway (З-4 REV-ns-b7, the same path as ``skip_tick``): the checks of the queue that ended
        within an hour and are later than done-push.json — the push «📊 Проверка сервера …» (the switch on) and the
        mark (only grows; the switch off — decided too)."""
        from ..bench import history
        key = _done_key()
        if key == self._done_key:                    # the queue and the mark as at the last look
            return
        try:
            runs = history.runs(frm=now - donepush.MAX_AGE - 900, now=now, limit=50)["runs"]
        except Exception:                            # noqa: BLE001 — no history: nothing to tell
            return
        push = push_switches()
        for r in donepush.to_tell(runs, now):
            one = (r["ts"], str(r.get("id") or ""))
            if one in self._done_told:               # decided, the mark not written (a full disk) — not again
                continue
            if push_on(donepush.KIND, push):
                a = donepush.args_of(r)
                try:
                    a = donepush.with_rel(a)
                except Exception:                    # noqa: BLE001 — the news of the check without its number
                    pass
                from ..gw.live import bench_args, bench_key
                e = {"kind": donepush.KIND, "key": bench_key(a), "args": bench_args(a)}
                text = gw_message([HostLine(gw_line(e))])
                if quiet:
                    self._quiet_held.append({"ts": now, "text": text})
                    self._persist()
                elif not self._send(text):
                    return                           # not sent — the next look tries again (the mark did not grow)
            _done_mark(*one)
            self._done_told.add(one)
        self._done_key = _done_key()

    @staticmethod
    def _outage_over(groups, ts, off, now, node_off=False, offline_at=0):
        """``off`` (node_offline) is still open after the events of ``ts``: does a later node_online close it in this look,
        or has the bot waited NODE_HOLD for it while the node does not say it is offline (a lost event must not silence
        the bot for good; a long real outage is not a lost event)? The hour counts from the later of ``off`` and the
        last time the node said it is offline (``offline_at``): a collector that clears ``policy.node_offline`` before
        it writes node_online does not get the hold out ahead of its summary (REV-s1-t9-2 п. 1)."""
        for later in groups:
            if later > ts and any(e.get("kind") == "node_online" for e in groups[later]):
                return True
        if node_off:
            return False
        return now - max(off.get("ts") or 0, offline_at or 0) > NODE_HOLD


def rules_list_news(st, known):
    """Active keys and safe labels only. Never forward error text, source URLs or catalog warnings."""
    from ..rules import custom, rfgate, store as lists_store
    raw = (st.get("gateway") or {}).get(custom.STATE_KEY, [])
    if not isinstance(raw, list):
        return None
    # stored_lists accepts legacy inputs, including iterable strings. A corrupt org field must not
    # become a series of one-letter organisations, and a string "false" must not enable auto-update.
    valid = {row["id"] for row in raw if isinstance(row, dict) and custom.valid_list_id(row.get("id"))
             and isinstance(row.get("auto_update", True), bool)
             and all(isinstance(row.get(field, []), list) for field in ("rf_orgs", "rf_pending_orgs"))}
    try:
        lists = custom.stored_lists(st)
        status = lists_store.load_status()
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    active = {}
    if status.get("ok") is False:
        active["catalog"] = ("rules_list_fail", tr("bot.mon.rules_catalog"))
    elif status.get("ok") is True:
        warnings = status.get("warnings_msg")
        failures = {"rules.update.geoip_failed", "rules.update.geosite_failed", "rules.update.text_failed",
                    "rules.update.trackers_failed"}
        if isinstance(warnings, list) and any(isinstance(w, dict) and isinstance(w.get("code"), str)
                                             and w["code"] in failures for w in warnings):
            active["catalog"] = ("rules_list_fail", tr("bot.mon.rules_catalog"))
    elif "catalog" in known:
        active["catalog"] = ("rules_list_fail", None)  # unreadable status is not a recovery
    for rec in lists:
        if rec["kind"] != "remote" or rec["id"] not in valid:
            continue
        lid = rec["id"]
        name = " ".join(rec["name"].split())
        label = lid if not name or name == lid or re.search(r"[:/@?=]", name) else name + " (" + lid + ")"
        if rec["auto_update"] and (rec["last_error"] or "").strip():
            active["fail:" + lid] = ("rules_list_fail", label)
        for org in rec["rf_orgs"] + rec["rf_pending_orgs"]:
            if rfgate.ORG_ID_RE.fullmatch(org):
                active["rf:" + lid + ":" + org] = ("rules_rf", label)
    return active


def rf_news(said=None, st=None):
    """(the mark of what is to be said, the text or None) of ⚠РФ now; (None, None) — the state is not read (no news).
    ``said`` — the mark said before: in ``full`` the organisations it named are not news again (module docstring)."""
    from .. import state as kstate
    from ..errors import KaskadError
    from ..gw import model
    from ..rules import rfgate
    try:
        st = kstate.load() if st is None else st
        if not (model.enabled(st) or model.installed_kinds(st)):
            return "nogw", None
        rf = rfgate.state(st)
    except (KaskadError, OSError, ValueError):
        return None, None
    m = rf.get("mode")
    orgs = rf.get("orgs") or []
    if m == "legacy":
        return "legacy", tr("bot.mon.rf_legacy", names=h(", ".join(o["name"] for o in orgs)))
    if m == "need":
        return "need", tr("bot.mon.rf_need")
    unc = sorted(rf.get("uncovered") or [])
    known = set()
    if m == "full" and isinstance(said, str) and said.startswith("uncovered:"):
        known = set(x for x in said[len("uncovered:"):].split(",") if x)
    new = [o for o in unc if o not in known]
    if m == "full" and (unc or known):
        sig = "uncovered:" + ",".join(sorted(known | set(unc)))
        if not new:
            return sig, None                     # the same, fewer or none again — said already
        names = ", ".join(o["name"] for o in orgs if o.get("id") in new) or ", ".join(new)
        return sig, tr("bot.mon.rf_uncovered", names=h(names))
    return str(m), None


def _cfg_key(w):
    return "|".join(str(w.get(k) or "") for k in ("src", "field", "why", "ref"))


def cfg_news(said=()):
    """(the keys of ``gateway.cfg_warn`` now — sorted, the text or None) — the text names the lines not in ``said``
    when the switch ``notify.push.cfg_broken`` is on; (None, None) — the state is not read or has no gateway."""
    st = data.state_doc()
    g = st.get("gateway") if isinstance(st, dict) else None
    if not isinstance(g, dict):
        return None, None
    warn = g.get("cfg_warn")
    rows = [w for w in (warn if isinstance(warn, list) else ()) if isinstance(w, dict)]
    keys = sorted(set(_cfg_key(w) for w in rows))
    known = set(said or ())
    new = [w for w in rows if _cfg_key(w) not in known]
    if not new or not push_on(CFG_KIND, push_switches()):
        return keys, None
    return keys, cfg_text(st, new)


def addr_fallbacks(st, m):
    """[(device, N, on)] — the devices whose nearest pin (device → user → group of users) leads to an address not given
    now (``give.pin_of`` says ``pin_off``); ``on`` — where the giving went: the level whose pin acts now (``user``,
    ``ugroup``), None — the general rule (REV-3317-Sh2 №7). In the order of the devices. A pin on an address the guard
    «замолчал» took out (``why`` "dark", Ш9) is not here: its own push ``addr_dark`` tells it once (REV З-4)."""
    from ..gw import give, model, ugroups
    p = give.pool(st, m)
    out = []
    for d in model.devices(st):
        now = give.pin_of(st, m, d, p)
        if now["why"] != "pin_off":
            continue
        u = model.find_user(st, d.get("user"))
        g = ugroups.group_of_user(st, d.get("user")) if u else None
        for level, o in (("device", d), ("user", u), ("ugroup", g)):
            tok = give.own(o).get("pin") if isinstance(o, dict) else None
            if tok and give.pin_el(st, m, level, tok, p) is None:
                out.append((d, int(tok[2:]), now["level"]))
                break
    return out


def addr_news(said=()):
    """(the pairs «device:N» now — sorted, the text or None) — the text names every pair now when one is not in ``said``
    and the switch ``notify.push.cfg_broken`` is on (the push goes by it, no switch of its own); (None, None) — the
    state is not read or has no gateway."""
    from ..gw import addresses
    st = data.state_doc()
    if not isinstance(st.get("gateway") if isinstance(st, dict) else None, dict):
        return None, None
    try:
        rows = addr_fallbacks(st, addresses.load_cache())
    except Exception as e:                           # noqa: BLE001 — never stops the monitor: the next round reads again
        util.log_action("BOT addr: %s" % type(e).__name__)
        return None, None
    sig = sorted(set("%s:%d" % (d.get("id"), n) for d, n, _ in rows))
    if not set(sig) - set(said or ()) or not push_on(CFG_KIND, push_switches()):
        return sig, None
    return sig, addr_text(st, rows)


def addr_text(st, rows):
    """«📍 Закреплённый адрес не выдаётся» and a line per number × where the giving went: «адрес 2 не выдаётся:
    3 устройства на общем правиле — Телефон (Мама), …» («на закреплении пользователя / группы» when a pin above acts,
    REV-3317-Sh2 №7; at most CFG_LINES_MAX names a line); the names escaped (``h``)."""
    from ..gw import model
    order = {None: 0, "user": 1, "ugroup": 2}
    by = {}
    for d, n, on in rows:
        u = model.find_user(st, d.get("user")) or {}
        name = d.get("name") or d.get("id")
        on = on if on in order else None
        by.setdefault((n, order[on], on), []).append("%s (%s)" % (name, u["name"]) if u.get("name") else str(name))
    lines = []
    for key in sorted(by, key=lambda k: k[:2]):
        n, _, on = key
        names = by[key][:CFG_LINES_MAX]
        more = len(by[key]) - len(names)
        lines.append(tr("bot.mon.addr_fallback_line", n=n, who=trn("bot.mon.addr_fallback_dev", len(by[key])),
                        on=tr("bot.mon.addr_fallback_on_" + (on or "rule")),
                        names=h(", ".join(names)) + (" " + tr("bot.mon.addr_fallback_more", n=more) if more else "")))
    return tr("bot.mon.addr_fallback", lines="\n".join(lines))


def _cfg_src(st, src):
    """«Группа «Семья»», «Шаблон «Дом»», «Шаблон «Дом» у группы «Семья»» of a source ``ug:<g>``, ``tpl:<t>``,
    ``tpl:<t>@ug:<g>`` — the names as they are now (a name gone — its id)."""
    from ..gw import cfg, ugroups
    tid = gid = None
    for part in str(src or "").split("@"):
        if part.startswith("tpl:"):
            tid = part[4:]
        elif part.startswith("ug:"):
            gid = part[3:]
    grp = ugroups.find(st, gid) if gid else None
    gname = grp["name"] if grp else (gid or "—")
    if tid:
        t = cfg.template(st, tid)
        tname = t.get("name") if isinstance(t, dict) and isinstance(t.get("name"), str) and t.get("name") else tid
        return tr("bot.mon.cfg_src_tpl_ug", tpl=tname, group=gname) if gid else tr("bot.mon.cfg_src_tpl", tpl=tname)
    return tr("bot.mon.cfg_src_ug", group=gname)


def _cfg_why(w):
    from ..i18n import has
    key = "gw_cfg.why." + str(w.get("why") or "")
    return tr(key, ref=str(w.get("ref") or "—")) if has(key) else str(w.get("why") or "")


def cfg_text(st, rows):
    """«⛔ Путь трафика сломан» and a line per broken source (both fields of one source — one line: «Куда» in block
    says it all), at most CFG_LINES_MAX; names and ids escaped (``h``)."""
    merged = {}
    for w in rows:
        k = (str(w.get("src") or ""), str(w.get("why") or ""), str(w.get("ref") or ""))
        merged.setdefault(k, [w, set()])[1].add(w.get("field"))
    lines = []
    for w, fields in list(merged.values())[:CFG_LINES_MAX]:
        kind = "both" if fields >= {"route", "ru"} else ("route" if "route" in fields else "ru")
        lines.append(tr("bot.mon.cfg_line_" + kind, src=h(_cfg_src(st, w.get("src"))), why=h(_cfg_why(w))))
    if len(merged) > CFG_LINES_MAX:
        lines.append(tr("bot.mon.cfg_more", n=len(merged) - CFG_LINES_MAX))
    return tr("bot.mon.cfg_broken", lines="\n".join(lines))


def open_ru(events):
    """The first ``node_ru_offline`` with no ``node_ru_online`` after it (the outage of the Russian addresses going on),
    or None."""
    first = None
    for e in events or []:
        if not isinstance(e, dict):
            continue
        if e.get("kind") == "node_ru_online":
            first = None
        elif e.get("kind") == "node_ru_offline" and first is None and isinstance(e.get("ts"), (int, float)):
            first = e
    return first


def node_offline_now(live):
    """``live.policy.node_offline`` (SE §7.9, written by the event layer): True only when the node says so."""
    pol = live.get("policy") if isinstance(live, dict) else None
    return isinstance(pol, dict) and pol.get("node_offline") is True


def _since(e):
    a = e.get("args") if isinstance(e.get("args"), dict) else {}
    v = a.get("since")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        v = e.get("ts")
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def blip(e, minimum=None):
    """An outage summary (``node_online``/``node_ru_online``) shorter than BLIP_S s (REV-3379 П-3): its length from
    ``since``/``until`` (``since_of_first`` may have moved ``since``), else ``minutes`` (0 — a blip); unknown — no."""
    a = e.get("args") if isinstance(e.get("args"), dict) else {}
    since, until = a.get("since"), a.get("until")
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)    # noqa: E731
    if num(since) and num(until):
        return until - since < (minimum * 60 if minimum else BLIP_S)
    m = a.get("minutes")
    return num(m) and m < (minimum or 1)


def since_of_first(online, off):
    """node_online that closes ``off``: «с …» from the first node_offline of the outage (З2) when it is earlier."""
    first = _since(off) if off is not None else None
    a = online.get("args") if isinstance(online.get("args"), dict) else {}
    have = a.get("since")
    if first is None or (isinstance(have, (int, float)) and not isinstance(have, bool) and have <= first):
        return online
    args = dict(a, since=first)
    args.pop("minutes", None)                     # the length again from since/until
    return dict(online, args=args)


SKIP_KIND = "bench_skipped_day"


def _skip_key(now):
    """What the count of the skips without the gateway depends on: the queue (its mtime), the day, the mark."""
    from .. import tz
    from ..bench import spool
    try:
        q = os.stat(spool.spool_dir()).st_mtime_ns
    except OSError:
        q = None
    return q, tz.day(now), skipday.mark(now)


def _done_key():
    """What the push of the checks without the gateway depends on: the queue (its mtime), the mark."""
    from ..bench import spool
    try:
        q = os.stat(spool.spool_dir()).st_mtime_ns
    except OSError:
        q = None
    return q, donepush.mark()


def _done_mark(ts, rid):
    try:
        donepush.write(ts, rid)
    except OSError as e:                             # the next look decides again; one line
        util.log_action("BOT bench done mark: %s" % type(e).__name__)


def _skip_mark(day, sent):
    try:
        skipday.write(day, sent)
    except OSError as e:                             # the next look decides again; one line
        util.log_action("BOT bench skip mark: %s" % type(e).__name__)


def push_switches():
    """``gateway.notify.push`` of state.json (SE §8.1), {} when there is none (a server before stage 1)."""
    st = data.state_doc()
    gw = st.get("gateway") if isinstance(st.get("gateway"), dict) else {}
    notify = gw.get("notify") if isinstance(gw.get("notify"), dict) else {}
    push = notify.get("push")
    return push if isinstance(push, dict) else {}


def push_on(kind, push):
    """Does the bot send an event of ``kind``? Its switch (or the switch it goes by), else the default; kinds without
    a switch — yes; ``xray_rejected`` — never (the feed only)."""
    if kind in NO_PUSH:
        return False
    sw = PUSH_OF.get(kind, kind)
    defaults = _push_default()
    if sw not in defaults:
        return True
    v = push.get(sw)
    return v if isinstance(v, bool) else defaults[sw]


def _critical_profile(push):
    """The panel stores the effective switches, including for manually selected presets."""
    from ..gw.model import initial_notifications
    return all(push_on(k, push) == v for k, v in initial_notifications()["push"].items() if k != "coalesce")


def replaced(e, custom):
    """Both channels replace the native warning with the configured threshold, keeping final alarms."""
    args = e.get("args") if isinstance(e.get("args"), dict) else {}
    return thresholds.replaces(e, custom) or (
        e.get("kind") == "exit_quota" and (custom.get("exit_quota") or custom.get("exit_remaining"))
        and type(args.get("pct")) in (float, int) and args["pct"] < 100)


def sends(e, push):
    """Does the bot send this event? A kind ``host_*`` with ``args.push`` also needs it (REV-ns-a5 С-1: the hint of
    the probes and a warn under ``host_level = crit`` are ``push: false``); any event carrying ``push: False`` (q27
    ``mute_notify``) is suppressed; else by its switch, as every other kind (``push_on``)."""
    kind = str(e.get("kind") or "")
    a = e.get("args") if isinstance(e.get("args"), dict) else {}
    if kind in HOST_KINDS and "push" in a:
        return a["push"] is True and push_on(kind, push)
    if a.get("push") is False or e.get("push") is False:
        return False
    return push_on(kind, push)


def gw_icon(e):
    kind = str(e.get("kind") or "")
    if kind in HOST_KINDS:                       # the health of the node: by its level (⚪ — not checked)
        a = e.get("args") if isinstance(e.get("args"), dict) else {}
        return HOST_ICONS.get(a.get("level"), GW_ICONS[kind])
    try:
        from ..gw.live import unstable_summary
    except ImportError:
        unstable_summary = None
    if unstable_summary is not None and unstable_summary(e):   # the same test as the words «нестабилен»
        return GW_UNSTABLE_ICON
    return GW_ICONS.get(kind, "ℹ️")


WATCH_MAX = 42              # q27: plain title cap so "<emoji> <title>" stays <= 45 chars on smartwatches
_WATCH_RANK = {"🔴": 3, "🚫": 3, "⛔": 3, "❗": 3, "📴": 3, "🚨": 3,
               "🟠": 2, "🟡": 2, "⚠️": 2, "🔔": 2, "🚧": 2, "🔀": 2, "⏸": 2, "↩️": 2, "🔕": 2,
               "⏱": 2, "📊": 2, "🌍": 2, "🌐": 2}


class GwLine(str):
    """A gateway event line carrying its smartwatch-friendly icon + plain summary (q27)."""

    def __new__(cls, text, watch_icon=None, watch_text=None):
        obj = str.__new__(cls, text)
        obj.watch_icon = watch_icon
        obj.watch_text = watch_text
        return obj


class HostLine(str):
    """A line of the node's own health (``host_*``): it goes without the title «🛡 Шлюз», as the bot sends it on a
    node without the gateway (bot/hostwatch.py) — one alert looks the same with the gateway and without it
    (REV-ns-a6 П-1)."""


def _trim_plain(text, limit=WATCH_MAX):
    s = " ".join(str(text or "").split())
    if len(s) <= limit:
        return s
    if limit <= 1:
        return s[:limit]
    cut = s[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-—–(")
    if len(cut) < max(4, limit // 2):
        cut = s[:limit - 1].rstrip(" ,;:-—–(")
    return cut + "…"


def watch_title(e, max_len=WATCH_MAX):
    """Concise smartwatch-friendly plain title (without emoji), <= ``max_len`` chars."""
    try:
        from ..gw.live import watch_header
    except ImportError:
        watch_header = None
    if watch_header is not None:
        said = watch_header(e, max_len=max_len)
        if said:
            return said
    return _trim_plain(event_text(e), max_len)


def watch_line(e, max_len=WATCH_MAX):
    """Smartwatch-friendly first line: ``<emoji> <b><concise event + exit/server></b>``."""
    return "%s <b>%s</b>" % (gw_icon(e), h(watch_title(e, max_len=max_len)))


def _batch_header(gw):
    """Pick the highest-priority gateway event for line 1; append `` (+N)`` when batched."""
    cands = [ln for ln in gw if isinstance(ln, GwLine) and ln.watch_icon and ln.watch_text]
    if not cands:
        return None
    primary = cands[0]
    best = _WATCH_RANK.get(primary.watch_icon, 1)
    for ln in cands[1:]:
        r = _WATCH_RANK.get(ln.watch_icon, 1)
        if r > best:
            primary, best = ln, r
    text = primary.watch_text
    if len(cands) > 1:
        suffix = " (+%d)" % (len(cands) - 1)
        text = _trim_plain(text, WATCH_MAX - len(suffix)) + suffix
    else:
        text = _trim_plain(text, WATCH_MAX)
    return "%s <b>%s</b>" % (primary.watch_icon, h(text))


def gw_message(lines):
    """The message of one look: watch-friendly concise header on line 1 (emoji + event + exit/server within ~45 chars),
    gateway title and full details on lines 2+, and node health lines after an empty line."""
    gw = [ln for ln in lines if not isinstance(ln, HostLine)]
    host = [ln for ln in lines if isinstance(ln, HostLine)]
    if gw:
        watch = _batch_header(gw)
        title = tr("bot.mon.gw_title")
        head = ([watch, title] if watch else [title]) + gw
    else:
        head = []
    return "\n".join(head + ([""] if head and host else []) + host)


def gw_line(e):
    icon = gw_icon(e)
    return GwLine("%s %s" % (icon, h(event_text(e))), watch_icon=icon, watch_text=watch_title(e))


def held_line(off):
    """The outage whose node_online did not come (NODE_HOLD): in the past tense — the bot does not know it is over."""
    try:
        from ..gw.live import held_text
    except ImportError:
        held_text = None
    said = held_text(off) if held_text is not None else ""
    icon = gw_icon(off)
    return GwLine("%s %s" % (icon, h(said or event_text(off))), watch_icon=icon, watch_text=watch_title(off))


def meanwhile_text(held):
    """«За это время: выход не работает — 3, выход снова работает — 2» — the events of an outage, by kind."""
    counts, order = {}, []
    for e in held:
        kind = str(e.get("kind") or "")
        if kind not in counts:
            order.append(kind)
        counts[kind] = counts.get(kind, 0) + 1
    parts = [tr("bot.mon.gw_count", what=tr("bot.mon.gw_" + k) if k in GW_KINDS else k, n=counts[k]) for k in order]
    return h(tr("bot.mon.gw_meanwhile", list=", ".join(parts)))

def event_text(e):
    """The text of a gateway event of live.json in the current language: ``kaskad.gw.live.event_text`` (it retells
    the reason in the reader's language from the event's codes) when the core has it; else the catalog key of the
    event (``key`` + ``args``), its text (the collector's language), the kind's."""
    try:
        from ..gw.live import event_text as core_text
    except ImportError:
        core_text = None
    if core_text is not None:
        said = core_text(e)
        if said:                     # an event without key and text (an old collector): the kind's words below
            return said
    key, args = e.get("key"), e.get("args")
    if isinstance(key, str) and key:
        return tr(key, **(args if isinstance(args, dict) else {}))
    kind = str(e.get("kind") or "")
    if e.get("text"):
        return str(e["text"])
    return tr("bot.mon.gw_" + kind) if kind in GW_KINDS else kind
