"""Project the collector's history onto the notification settings, without changing the source log."""
import html
import json
import re
import time

from .. import paths, snapshot, util
from ..gw import live
from . import thresholds


def extra_path():
    return paths.P("/run/kaskad/notify-extra.json")


def host_path():
    return paths.P("/run/kaskad/notify-host.json")


def _recent(doc, now):
    if not isinstance(doc, list):
        return []
    return [e for e in doc if isinstance(e, dict) and isinstance(e.get("id"), str)
            and type(e.get("ts")) is int and 0 <= now - e["ts"] <= live.EVENTS_AGE]


def recent(now):
    return _recent(snapshot.read_json(extra_path()), now)


def _host_doc():
    doc = snapshot.read_json(host_path())
    return doc if isinstance(doc, dict) else {}


def observe_host(health, now, settings, push, qh=None):
    """The process measuring the host owns this feed. Telegram retries never append to it."""
    doc = _host_doc()
    state = doc.get("state")
    if not state and not any(settings.get(k) is not None and s["kind"].startswith("host_")
                             for k, s in thresholds.SPECS.items()):
        return
    from ..bot import monitor
    if qh is None:
        qh = monitor.quiet_settings(thresholds.panel_settings())
    previous = {k: v for k, v in state.items() if k in thresholds.SPECS and isinstance(v, dict)
                and type(v.get("sent")) in (int, float)} if isinstance(state, dict) else {}
    active, pending, lines = monitor.host_crossings(health, now, settings, push, qh, previous)
    if not pending and active == previous:
        return
    active.update(pending)
    rows = _recent(doc.get("events"), int(now))
    for key, line in zip(pending, lines):
        rows.append(dict(id="h%d-%s" % (int(now * 1000), key), ts=int(now), text=line,
                         kind=thresholds.SPECS[key]["kind"], metric=key, limit=settings[key]))
    try:
        util.atomic_write(host_path(), json.dumps({"state": active, "events": rows[-50:]}, ensure_ascii=False), 0o600)
    except (OSError, ValueError):
        pass  # Uncommitted crossings can be retried on the next sample.


def record(kind, text, now, **fields):
    """Only for monitor alarms without a corresponding live.json event. Never copy chat or markup."""
    try:
        now = int(now)
        rows = recent(now)
        last = rows[-1]["id"] if rows else ""
        number = max(now * 1000, int(last[1:]) + 1 if last.startswith("m") and last[1:].isdigit() else 0)
        plain = html.unescape(re.sub(r"<[^>]*>", "", text)).strip()[:800]
        rows.append(dict(fields, id="m%d" % number, kind=kind, ts=now, text=plain))
        util.atomic_write(extra_path(), json.dumps(rows[-50:], ensure_ascii=False), 0o600)
    except (OSError, ValueError):
        pass  # A failed panel write must never cause Telegram to retry a delivered message.


def source(doc, now):
    events = [e for e in (doc or {}).get("events") or [] if isinstance(e, dict)]
    return events + recent(now) + _recent(_host_doc().get("events"), now)


def select(doc, events, cfg, now=None, cleared=None):
    """Return visible rows and IDs that can still become visible without another status change."""
    from ..bot import monitor
    now = time.time() if now is None else now
    push, custom, qh = cfg["push"], cfg["thresholds"], cfg["quiet_hours"]
    delay = cfg["hold_delay_min"] * 60
    quiet = monitor.is_quiet_hours_now(now, qh)
    out, held, pending, down = [], {}, set(), set()
    critical = monitor._critical_profile(push)
    exits = (doc or {}).get("exits")
    if not isinstance(exits, dict):
        exits = {}

    def accept(e, due):
        if due > now or (quiet and 0 <= now - due < 86400 and monitor.is_quiet_hours_now(due, qh)
                         and not (qh["critical_bypass"] and monitor.is_critical_event(e))):
            pending.add(e.get("id"))
        else:
            out.append(e)

    # Match a recovery to its start before applying the clear mark or its own switch.
    for e in live.feed_events(events):
        kind, eid = e.get("kind"), e.get("exit")
        if not isinstance(kind, str):
            continue
        ts = e.get("ts") if type(e.get("ts")) in (int, float) else 0
        args = e.get("args") if isinstance(e.get("args"), dict) else {}
        if isinstance(eid, str) and eid and eid in held and kind in (
                "exit_dead", "exit_degraded", "exit_alive", "exit_recovered", "exit_standby", "exit_removed"):
            start = held[eid]
            if kind == start["kind"]:
                continue  # repeats do not restart the clock
            del held[eid]
            if ts >= start["ts"] + delay:
                accept(start, start["ts"] + delay)
            elif kind in ("exit_alive", "exit_recovered"):
                continue
        if not monitor.sends(e, push):
            continue
        if isinstance(eid, str) and isinstance(exits.get(eid), dict) and exits[eid].get("mute_notify"):
            continue
        if isinstance(e.get("metric"), str) and custom.get(e["metric"]) != e.get("limit"):
            continue
        if monitor.replaced(e, custom):
            continue
        if kind == monitor.SKIP_KIND and custom.get(kind) and (
                type(args.get("n")) is not int or args["n"] < custom[kind]):
            continue
        if kind in ("node_online", "node_ru_online") and monitor.blip(e, custom.get(monitor.PUSH_OF[kind])):
            continue
        if kind == "node_offline":
            continue  # As in gw_tick, only the node_online summary is a notification.
        if kind == "node_ru_offline":
            since = monitor._since(e)
            if since is None or monitor.node_offline_now(doc):
                continue
            accept(e, since + (custom[kind] * 60 if custom.get(kind) else monitor.RU_HOLD))
            continue
        proto = e.get("inbound") if isinstance(e.get("inbound"), str) else None
        if kind == "inbound_down" and isinstance(proto, str):
            down.add(proto)
        elif kind == "inbound_up":
            if critical and proto not in down:
                continue
            down.discard(proto)
        if delay and kind in ("exit_dead", "exit_degraded") and isinstance(eid, str) and eid and ts:
            held[eid] = e
        else:
            accept(e, min(ts, now))
    for eid, e in held.items():
        rec = exits[eid] if isinstance(exits.get(eid), dict) else {}
        health = rec.get("health") or rec.get("state")
        if rec.get("enabled") is False or health in ("ok", "standby", "removed"):
            continue  # a recovery can have been coalesced by the collector
        if health == "unknown":
            pending.add(e.get("id"))
            continue
        accept(e, e["ts"] + delay)
    out.sort(key=lambda e: e["ts"] if type(e.get("ts")) in (int, float) else 0)
    return live.shown(out, cleared), pending
