"""Shared notification thresholds. None preserves the native health / quota rule."""

import os


LEGACY_PUSH = {"rules_list_fail": True, "rules_rf": True, "user_quota": True, "user_expire": True}


def legacy_push(doc):
    """Only explicit choices made before these four switches moved into gateway.notify.push."""
    raw = doc.get("push")
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k in LEGACY_PUSH if isinstance(raw.get(k), bool)}


def panel_settings():
    from .. import paths, snapshot
    doc = snapshot.read_json(os.path.join(paths.panel_dir(), "notify_ext.json"))
    return doc if isinstance(doc, dict) else {}


def _spec(kind, critical, standard, all_events, low=1, high=100, step=1, down=False):
    return dict(kind=kind, crit=critical, std=standard, all=all_events,
                min=low, max=high, step=step, down=down)


SPECS = {
    "cpu": _spec("host_cpu", 98, 90, 80),
    "steal": _spec("host_steal", 35, 15, 10),
    "iowait": _spec("host_io", 60, 40, 25),
    "mem": _spec("host_mem", 3, 10, 15, down=True),
    "swap": _spec("host_mem", 99, 95, 90),
    "disk": _spec("host_disk", 0.5, 2, 5, 0.1, 1000000, 0.1, True),
    "inodes": _spec("host_disk", 99, 95, 90),
    "disk_eta": _spec("host_disk", 1, 4, 8, high=720, down=True),
    "port": _spec("host_net", 99, 95, 90),
    "drops": _spec("host_net", 5, 1, 0.1, 0.01, 100, 0.01),
    "nic_err": _spec("host_net", 5, 2, 1, 0.01, 100, 0.01),
    "listen": _spec("host_net", 20, 5, 1, high=1000000),
    "conntrack": _spec("host_conntrack", 99, 95, 90),
    "fd": _spec("host_conntrack", 98, 90, 80),
    "clock": _spec("host_clock", 60, 5, 1, 0.1, 86400, 0.1),
    "cert": _spec("host_cert", 2, 7, 14, high=365, down=True),
    "loss": _spec("host_loss", 25, 5, 2, 0.1, 100, 0.1),
    "rtt": _spec("host_loss", 1000, 300, 150, high=60000),
    "node_offline": _spec("node_offline", 15, 5, 1, high=1440),
    "bench_skipped_day": _spec("bench_skipped_day", 8, 3, 2, low=2, high=100),
    "node_ru_offline": _spec("node_ru_offline", 60, 15, 5, high=1440),
    "user_quota": _spec("user_quota", 100, 90, 80),
    "user_remaining": _spec("user_quota", None, None, None, 0.1, 1000000, 0.1, True),
    "exit_remaining": _spec("exit_quota", None, None, None, 0.1, 1000000, 0.1, True),
    "user_expire": _spec("user_expire", 0, 3, 7, 0, 365, down=True),
    "exit_quota": _spec("exit_quota", 100, 90, 80),
}


def clean(raw, strict=False):
    """Validate a partial PUT, or tolerate invalid fields on disk and return a complete model."""
    out = {} if strict else dict.fromkeys(SPECS)
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("thresholds")
        return out
    for key, v in raw.items():
        spec = SPECS.get(key)
        if spec and (v is None or (
                type(v) in (int, float) and spec["min"] <= v <= spec["max"]
                and round(v, {1: 0, 0.1: 1, 0.01: 2}[spec["step"]]) == v)):
            out[key] = v
        elif strict:
            raise ValueError("thresholds." + str(key))
    return out


def for_node(doc, state):
    """New installations start with Critical. Old nodes and explicit resets retain automatic settings."""
    gw = state.get("gateway") if isinstance(state, dict) else None
    notify = gw.get("notify") if isinstance(gw, dict) else None
    critical = isinstance(notify, dict) and notify.get("threshold_profile") == "crit" and "thresholds" not in doc
    values = {k: v["crit"] for k, v in SPECS.items()} if critical else clean(doc.get("thresholds"))
    hold = 60 if critical else 30
    # Before a panel override, use the gateway's saved delay, including an explicit zero.
    if isinstance(notify, dict):
        hold = notify.get("hold_delay_min", hold)
    hold = doc.get("hold_delay_min", hold)
    return values, hold if type(hold) is int and 0 <= hold <= 1440 else 30


def host_policy(st):
    """The host switches live in state, the panel file only adds thresholds for these kinds."""
    from ..gw import model
    return model.notify(st)["push"], for_node(panel_settings(), st)[0]


def reading(health, key):
    """Compare the same value in the collector and the bot, including units and missing data."""
    checks = health.get("checks")
    check = checks.get(key) if isinstance(checks, dict) else None
    if key == "rtt":
        probes = health.get("probes")
        value = probes.get("rtt10") if isinstance(probes, dict) and probes.get("on") else None
    elif isinstance(check, dict) and check.get("level") in ("ok", "warn", "crit"):
        if key in ("inodes", "disk_eta"):
            value = check.get("max_pct" if key == "inodes" else "eta_hours", check.get("value"))
        else:
            value = check.get({"disk": "free_gb", "cert": "site_days"}.get(key, "value"))
    else:
        return None
    return value if type(value) in (float, int) and -1e12 < value < 1e12 else None


def margin(key, value, limit):
    return limit - value if SPECS[key]["down"] else value - limit


def replaces(event, settings):
    """Keep unrelated alarms (including OOM, IP renewal and loss of clock sync)."""
    args = event.get("args") or {}
    key = args.get("check") if isinstance(args, dict) else None
    if not isinstance(key, str) or key not in SPECS or settings.get(key) is None or SPECS[key]["kind"] != event.get("kind"):
        return False
    find = args.get("find") or {}
    label = str(find.get("key") or "") if isinstance(find, dict) else ""
    if key == "clock" and label and not label.endswith("_offset"):
        return False
    return not (key == "cert" and (args.get("cert_ip") is True or ".cert_ip." in label))


def threshold_text(key, value, limit):
    """Same units and direction in the notification and in the history of the measurement."""
    from ..i18n import tr
    return tr("bot.mon.threshold.line", metric=tr("bot.mon.threshold." + key),
              value="%g" % round(value, 2), op="≤" if SPECS[key]["down"] else "≥", limit="%g" % limit)


def host_active(health, state, events, push, settings, host_level="crit"):
    """Decisions at measurement time. Delivery (quiet hours, retries, bot availability) is independent.
    For native checks the automaton records its own push decision, including during pending recovery.
    A configured metric is evaluated even when the native rule is still green."""
    from ..gw import hostmon
    if health.get("level") == "off":
        return {}
    active = {}
    announced = {e["args"]["check"]: e["args"] for e in events
                 if e.get("key") == "gw_host.event.raise" and (e.get("args") or {}).get("check")}
    for key, rs in (state.get("rules") or {}).items():
        rule = hostmon.RULES.get(key)
        kind = hostmon.kind_of(rule) if rule else None
        if not kind or not push.get(kind, True):
            continue
        level = (health.get("checks", {}).get(key) or {}).get("shown")
        if level not in ("crit", "warn"):
            continue
        event = announced.get(key)
        if event:
            if event.get("push") is not True:
                continue
        else:
            # The automaton can retain a previous critical push during the recovery hold.
            # A now milder or unavailable reading must not open a new day with a false alert.
            if rs.get("pushed") not in ("warn", "crit") or rs.get("level") != level:
                continue
            alarm = rule.get("alarm")
            if host_level != "warn" and (not alarm or hostmon.RANK[level] < hostmon.RANK[alarm]):
                continue
        find = (event or rs).get("find")
        if replaces({"kind": kind, "args": {"check": key, "find": find}}, settings):
            continue
        active[key] = {"level": level, "find": find}
    for key, spec in SPECS.items():
        limit = settings.get(key)
        if limit is None or not spec["kind"].startswith("host_") or not push.get(spec["kind"], True):
            continue
        value = reading(health, key)
        if value is not None and margin(key, value, limit) >= 0:
            # A site threshold and an automatic IP certificate alarm may coexist.
            level = (health.get("checks", {}).get(key) or {}).get("level")
            active["limit." + key] = {"level": "crit" if level == "crit" and key not in active else "warn",
                                      "value": value, "limit": limit}
    return active
