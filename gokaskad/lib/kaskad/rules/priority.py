"""Top-down priority rules ([q23]), dry-run route simulator, and independent public DoH/DoT blocker ([q24], Ф3б/Ф6)
for Wave 2 Stream 2A.

State keys under ``st["gateway"]`` (kept separate from ``gateway["rules"]`` so ``model.set_rules_conf`` never clobbers
them):
    rules_priority   {"items": [...], "rf_consent": {"at", "via", "who", "orgs", "lang"}?}
    rules_doh        {"block_public": bool, "vpn_tls": bool}
"""

import copy
import datetime
import hashlib
import ipaddress
import json
import os
import re

from .. import state as kstate
from .. import paths, tz, util
from ..errors import CONFLICT, ERROR, USAGE, KaskadError
from ..gw import model
from ..i18n import get_lang, tr
from . import apply as rapply
from . import custom, lists, rfgate, rfmark, store, trackers

PRIORITY_KEY = "rules_priority"
REMOVED_KEY = "removed"                         # core built-ins deleted by the owner (re-added from the presets)
DOH_KEY = "rules_doh"

SET_BLOCK_CIDR4 = "gw_block_cidr4"
SET_BLOCK_CIDR6 = "gw_block_cidr6"
SET_RU_CUSTOM4 = "gw_ru_custom4"
SET_RU_CUSTOM6 = "gw_ru_custom6"
CHAIN_PRIO4 = "gw_prio"
CHAIN_PRIO6 = "gw_prio6"

BUILTIN_IDS = ("ads", "torrent", "force", "ru")
CORE_BUILTIN_IDS = ("ads", "torrent", "force", "ru")
MAX_PRIORITY_RULES = 64
MAX_RULE_NAME = 80

_RULE_ID = re.compile(r"^(?:ads|torrent|force|ru|pr-[0-9a-f]{8})$")
_CAT_CODE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_GROUP_ID = re.compile(r"^(?:main|g-[0-9a-f]{4,16})$")
_EXIT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_USER_ID = re.compile(r"^u-[0-9a-f]{8}$")
_DEV_ID = re.compile(r"^d-[0-9a-f]{8}$")
_UGROUP_ID = re.compile(r"^ug-[0-9a-f]{6}$")
_HHMM = re.compile(r"^(\d{2}):(\d{2})$")


def parse_hhmm(val, field="time"):
    """Strictly parse ``'HH:MM'`` (``00:00..23:59``) -> ``(hour, minute)``."""
    if not isinstance(val, str):
        raise KaskadError("Invalid %s: expected HH:MM" % field, code=USAGE)
    m = _HHMM.match(val.strip())
    if not m:
        raise KaskadError("Invalid %s: expected HH:MM" % field, code=USAGE)
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise KaskadError("Invalid %s: out of 00:00..23:59 range" % field, code=USAGE)
    return hh, mm


def validate_schedule(sched):
    """Validate optional rule schedule: ``None`` (always active) or ``{'days': [1..7], 'start': 'HH:MM', 'end': 'HH:MM'}``."""
    if sched is None or sched is False or sched == {}:
        return None
    if not isinstance(sched, dict):
        raise KaskadError("Invalid schedule: expected object or null", code=USAGE)
    raw_days = sched.get("days")
    if raw_days is None:
        days = [1, 2, 3, 4, 5, 6, 7]
    else:
        if not isinstance(raw_days, (list, tuple)) or not raw_days:
            raise KaskadError("Invalid schedule.days: expected non-empty subset of 1..7", code=USAGE)
        clean_days = set()
        for d in raw_days:
            if isinstance(d, bool) or not isinstance(d, int) or not (1 <= d <= 7):
                raise KaskadError("Invalid schedule.days: days must be integers 1..7", code=USAGE)
            clean_days.add(d)
        days = sorted(clean_days)
    sh, sm = parse_hhmm(sched.get("start"), "schedule.start")
    eh, em = parse_hhmm(sched.get("end"), "schedule.end")
    if (sh, sm) == (eh, em):
        raise KaskadError("Invalid schedule: start and end times must differ", code=USAGE)
    return {
        "days": days,
        "start": "%02d:%02d" % (sh, sm),
        "end": "%02d:%02d" % (eh, em),
    }


def is_schedule_active(sched, now_dt=None, at_time=None):
    """Evaluate whether ``sched`` is active at ``now_dt`` (using server timezone ``kaskad.tz``).
    Supports daytime windows (``09:00``–``18:00``) and overnight windows (``23:00``–``07:00``)."""
    if sched is None or sched is False or sched == {}:
        return True
    norm = validate_schedule(sched)
    if norm is None:
        return True
    z = tz.zone()
    if now_dt is None:
        lt = tz.local(None, z)
        wday, cur_h, cur_min = lt.tm_wday + 1, lt.tm_hour, lt.tm_min
    elif isinstance(now_dt, (int, float)) and not isinstance(now_dt, bool):
        lt = tz.local(now_dt, z)
        wday, cur_h, cur_min = lt.tm_wday + 1, lt.tm_hour, lt.tm_min
    elif isinstance(now_dt, datetime.datetime):
        if now_dt.tzinfo is not None:
            lt = tz.local(now_dt.timestamp(), z)
            wday, cur_h, cur_min = lt.tm_wday + 1, lt.tm_hour, lt.tm_min
        else:
            wday, cur_h, cur_min = now_dt.isoweekday(), now_dt.hour, now_dt.minute
    else:
        raise KaskadError("Invalid now_dt for schedule evaluation", code=USAGE)
    if at_time is not None and at_time != "":
        cur_h, cur_min = parse_hhmm(at_time, "at_time")
    days_set = set(norm["days"])
    sh, sm = parse_hhmm(norm["start"], "schedule.start")
    eh, em = parse_hhmm(norm["end"], "schedule.end")
    cur_m = cur_h * 60 + cur_min
    s_m = sh * 60 + sm
    e_m = eh * 60 + em
    if s_m < e_m:
        return wday in days_set and (s_m <= cur_m < e_m)
    prev_wday = (wday - 2) % 7 + 1
    return (cur_m >= s_m and wday in days_set) or (cur_m < e_m and prev_wday in days_set)


def is_builtin_active(st, rid, now_dt=None):
    """True when built-in ``rid`` (``'ads'`` or ``'torrent'``) is enabled in ``gateway.rules`` and currently inside its
    optional schedule window in ``gateway.rules_priority``."""
    rc_fn = getattr(model, "rules_conf", None)
    if not callable(rc_fn):
        return False
    rconf = rc_fn(st)
    if rid == "ads" and not rconf["block_ads"]:
        return False
    if rid == "torrent" and not rconf["block_torrent"]:
        return False
    raw = _gw(st).get(PRIORITY_KEY)
    items = raw.get("items") if isinstance(raw, dict) else None
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and it.get("id") == rid:
                try:
                    sched = validate_schedule(it.get("schedule"))
                except KaskadError:
                    sched = None
                return bool(is_schedule_active(sched, now_dt=now_dt))
    return True


def schedule_sig_path():
    """Runtime file persisting the last applied priority-rule schedule state across collector ticks."""
    return os.path.join(paths.gw_run_dir(), "prio-sched.json")


def schedule_sig(st, now_dt=None):
    """Active schedule signature ``[(rule_id, is_active), ...]`` for all scheduled priority rules."""
    return [
        (it["id"], bool(is_schedule_active(it["schedule"], now_dt=now_dt)))
        for it in stored_priority_items(st)
        if it.get("schedule")
    ]


def read_schedule_sig():
    """Read last applied schedule signature from disk -> ``[(id, bool), ...]`` or ``None`` if absent/invalid."""
    raw = util.read_text(schedule_sig_path())
    if not raw:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(doc, list):
        return None
    out = []
    for row in doc:
        if isinstance(row, list) and len(row) == 2 and isinstance(row[0], str) and isinstance(row[1], bool):
            out.append((row[0], row[1]))
        else:
            return None
    return out


def write_schedule_sig(sig):
    """Persist last applied schedule signature to runtime cache file (or remove when no scheduled rules exist)."""
    p = schedule_sig_path()
    if not sig:
        try:
            os.unlink(p)
        except OSError:
            pass
        return
    try:
        util.ensure_run_dir(paths.gw_run_dir())
        payload = json.dumps([[rid, bool(act)] for rid, act in sig], separators=(",", ":")) + "\n"
        util.atomic_write(p, payload, 0o600)
    except OSError:
        pass

# Dedicated public DoH / DoT resolver domains blocked when block_public is ON (decoupled from ad-blocking & torrents;
# never blocks general sites or rutracker.org).
PUBLIC_DOH_DOMAINS = (
    "dns.google",
    "dns64.dns.google",
    "cloudflare-dns.com",
    "one.one.one.one",
    "1dot1dot1dot1.cloudflare-dns.com",
    "mozilla.cloudflare-dns.com",
    "chrome.cloudflare-dns.com",
    "dns.quad9.net",
    "dns9.quad9.net",
    "dns11.quad9.net",
    "dns.adguard-dns.com",
    "family.adguard-dns.com",
    "unfiltered.adguard-dns.com",
    "doh.opendns.com",
    "dns.nextdns.io",
    "doh.mullvad.net",
    "common.dot.dns.yandex.net",
    "freedns.controld.com",
)

# Offline fallback seed domains for built-in FORCE when RoscomVPN geosite.dat has not been downloaded yet (used only by
# dry-run preview when store.active() has no geosite; never used for direct routing, which fails closed).
_OFFLINE_FORCE_SEEDS = (
    "youtube.com",
    "youtu.be",
    "googlevideo.com",
    "telegram.org",
    "t.me",
    "github.com",
    "play.google.com",
    "deepmind.google",
    "instagram.com",
    "facebook.com",
    "fb.com",
    "threads.net",
)


def _gw(st):
    g = (st or {}).get("gateway") if isinstance(st, dict) else None
    return g if isinstance(g, dict) else {}


def _uniq(seq):
    out = []
    seen = set()
    for x in seq:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


# ── Public DoH / DoT Control ([q24], Ф3б/Ф6) ───────────────────────────────

def doh_conf(st):
    """Effective DoH/DoT configuration. ``block_public`` defaults to False (Ф6: off by default, completely independent
    of ``block_ads`` and ``block_torrent``)."""
    raw = _gw(st).get(DOH_KEY)
    block_public = False
    from ..gw import vpn_dns
    server_enabled = vpn_dns.wanted(st)
    if isinstance(raw, dict):
        if isinstance(raw.get("block_public"), bool):
            block_public = raw["block_public"]
    return {"block_public": block_public, "server_enabled": server_enabled}


def public_doh_on(st):
    return doh_conf(st)["block_public"]


def doh_status(st, v=None):
    """Read-only status for ``GET /api/rules/doh``."""
    v = store.active() if v is None else v
    dc = doh_conf(st)
    rconf = model.rules_conf(st)
    from ..gw import vpn_dns
    g = rapply.groups(st, v)
    ads_count = len((g or {}).get("block") or []) if g is not None else 0
    return {
        "ok": True,
        "enabled": dc["block_public"],
        "block_public": dc["block_public"],
        **vpn_dns.status(st),
        "dns_filter": {
            "block_ads": bool(rconf["block_ads"]),
            "ads_effective": bool(is_builtin_active(st, "ads")),
            "block_torrent": bool(rconf["block_torrent"]),
            "torrent_effective": bool(rapply.torrent_on(st)),
            "code": "BLOCK_ADS",
            "excluded": list(lists.BLOCK_ADS_EXCLUDE),
            "blocked_domains_count": ads_count,
            "logs": False,
        },
        "public_resolvers": {
            "ipv4_count": len(rapply.DOH4),
            "ipv6_count": len(rapply.DOH6),
            "domains_count": len(PUBLIC_DOH_DOMAINS),
            "domains": list(PUBLIC_DOH_DOMAINS),
            "dot_port": rapply.DOT_PORT,
        },
    }


def mutate_doh(st, block_public=None, server_enabled=None):
    cur = doh_conf(st)
    if block_public is not None:
        cur["block_public"] = bool(block_public)
    if server_enabled is not None:
        cur["server_enabled"] = bool(server_enabled)
    st.setdefault("gateway", {})[DOH_KEY] = {"block_public": cur["block_public"], "vpn_tls": cur["server_enabled"]}
    return cur


# ── Priority Rules Top-Down ([q23]) ────────────────────────────────────────

def _default_builtin_items(st):
    rconf = model.rules_conf(st)
    return [
        {
            "id": "ads",
            "builtin": True,
            "name": "",
            "enabled": bool(rconf["block_ads"]),
            "source": "builtin:ads",
            "action": "block",
            "who": "all",
        },
        {
            "id": "torrent",
            "builtin": True,
            "name": "",
            "enabled": bool(rconf["block_torrent"]),
            "source": "builtin:torrent",
            "action": "block",
            "who": "all",
        },
        {
            "id": "force",
            "builtin": True,
            "name": "",
            "enabled": True,
            "source": "builtin:force",
            "action": "group:main",
            "who": "all",
        },
        {
            "id": "ru",
            "builtin": True,
            "name": "",
            "enabled": True,
            "source": "geoip:ru",
            "action": "direct",
            "who": "all",
        },
    ]


def is_global_block_item(it):
    """True for a leading-compatible global block rule (``action == 'block'`` for ``who == 'all'``)."""
    return bool(isinstance(it, dict) and it.get("action") == "block" and (it.get("who") or "all") == "all")


def leading_block_end(items):
    """Index right after the leading global-block prefix of ``items``."""
    for idx, it in enumerate(items):
        if not is_global_block_item(it):
            return idx
    return len(items)


def builtin_slot(items, rid, enabled=True):
    """Canonical insertion index for built-in ``rid`` inside ``items``."""
    ids = [x["id"] for x in items]
    if rid == "ads":
        return 0
    if rid == "torrent":
        if enabled:
            end = leading_block_end(items)
            if "ads" in ids[:end]:
                return ids.index("ads") + 1
            return end
        bound = min([ids.index(k) for k in ("force", "ru") if k in ids] or [len(ids)])
        if "ads" in ids[:bound]:
            return ids.index("ads") + 1
        return bound
    if rid == "force" and "ru" in ids:
        return ids.index("ru")
    return len(ids)


def torrent_order_valid(items):
    """Validate that built-in ``torrent`` never sits below ``force``/``ru`` (and, while enabled, never sits below any
    non-global-block rule, matching global BitTorrent protocol/DPI enforcement)."""
    t_idx = next((i for i, x in enumerate(items) if isinstance(x, dict) and x.get("id") == "torrent"), None)
    if t_idx is None:
        return True
    tor = items[t_idx]
    tor_en = bool(tor.get("enabled"))
    for prev in items[:t_idx]:
        if not isinstance(prev, dict):
            continue
        if prev.get("id") in ("force", "ru"):
            return False
        if tor_en and not is_global_block_item(prev):
            return False
    return True


def hoist_enabled_torrent(items):
    """Ensure ``torrent`` inside ``items`` satisfies ``torrent_order_valid`` (hoisting it into the leading global-block
    prefix when enabled)."""
    if torrent_order_valid(items):
        return items
    t_idx = next((i for i, x in enumerate(items) if isinstance(x, dict) and x.get("id") == "torrent"), None)
    if t_idx is None:
        return items
    tor = items.pop(t_idx)
    items.insert(builtin_slot(items, "torrent", enabled=bool(tor.get("enabled"))), tor)
    return items


def is_customized(st):
    """True when ``gateway.rules_priority`` has custom ordering, custom rules, or non-default actions/filters."""
    raw = _gw(st).get(PRIORITY_KEY)
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return False
    if removed_builtins(st):
        return True
    if any(not isinstance(x, dict) for x in raw["items"]):
        return True
    stored = stored_priority_items(st)
    defaults = _default_builtin_items(st)
    if len(stored) != len(defaults):
        return True
    for a, b in zip(stored, defaults):
        if (a.get("id") != b["id"]
                or bool(a.get("enabled", True)) != b["enabled"]
                or a.get("source") != b["source"]
                or a.get("action") != b["action"]
                or (a.get("who") or "all") != b["who"]
                or bool(a.get("name"))
                or bool(a.get("schedule"))):
            return True
    return False


def removed_builtins(st):
    """Core built-ins (``ads``/``torrent``/``force``/``ru``) the owner deleted from the list (``rules_priority.removed``).
    ``ads`` and ``torrent`` come back automatically when their switch in ``gateway.rules`` is turned on elsewhere."""
    raw = _gw(st).get(PRIORITY_KEY)
    got = raw.get(REMOVED_KEY) if isinstance(raw, dict) else None
    if not isinstance(got, list):
        return set()
    rconf = model.rules_conf(st)
    out = set(x for x in got if x in CORE_BUILTIN_IDS)
    if "ads" in out and rconf["block_ads"]:
        out.discard("ads")
    if "torrent" in out and rconf["block_torrent"]:
        out.discard("torrent")
    return out


def default_builtin_item(st, rid):
    """The original settings of built-in ``rid`` (a preset of «Добавить правило»): enabled, default action."""
    for it in _default_builtin_items(st):
        if it["id"] == rid:
            return dict(it, enabled=True)
    if rid == "torrent":
        return {"id": "torrent", "builtin": True, "name": "", "enabled": True, "source": "builtin:torrent",
                "action": "block", "who": "all"}
    return None


def stored_priority_items(st):
    """Normalized list of priority rules in top-down order. Built-in ``ads`` / ``torrent`` stay synchronized with
    ``gateway.rules`` switches when not overridden, and missing core built-ins are appended safely — except the ones
    the owner deleted (``removed_builtins``)."""
    rconf = model.rules_conf(st)
    raw = _gw(st).get(PRIORITY_KEY)
    removed = removed_builtins(st)
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list) or (not raw["items"] and not removed):
        return _default_builtin_items(st)

    custom_ids = set(c["id"] for c in custom.stored_lists(st))
    out = []
    seen = set()
    for it in raw["items"]:
        if not isinstance(it, dict):
            continue
        rid = it.get("id")
        if not isinstance(rid, str) or not _RULE_ID.match(rid) or rid in seen or rid in removed:
            continue
        builtin = rid in BUILTIN_IDS
        src = str(it.get("source") or "")
        if rid == "ads":
            src = "builtin:ads"
            en = bool(rconf["block_ads"])
        elif rid == "torrent":
            src = "builtin:torrent"
            en = bool(rconf["block_torrent"])
        elif rid == "force":
            src = "builtin:force"
            en = bool(it.get("enabled", True))
        elif rid == "ru":
            src = "geoip:ru"
            en = bool(it.get("enabled", True))
        else:
            en = bool(it.get("enabled", True))
            if src.startswith("custom:") and src[7:] not in custom_ids:
                en = False
        act = str(it.get("action") or ("block" if rid in ("ads", "torrent") else ("direct" if rid == "ru" else "group:main")))
        who = str(it.get("who") or "all")
        try:
            sched = validate_schedule(it.get("schedule"))
        except KaskadError:
            sched = None
        seen.add(rid)
        out.append({
            "id": rid,
            "builtin": builtin,
            "name": str(it.get("name") or "")[:MAX_RULE_NAME],
            "enabled": en,
            "source": src,
            "action": act,
            "who": who,
            "schedule": sched,
        })

    # Re-enabled via CLI/bot after deletion. Respect any explicit order of existing items.
    if rconf["block_ads"] and "ads" not in seen:
        out.insert(builtin_slot(out, "ads", enabled=True), default_builtin_item(st, "ads"))
        seen.add("ads")

    if rconf["block_torrent"] and "torrent" not in seen:
        out.insert(builtin_slot(out, "torrent", enabled=True), default_builtin_item(st, "torrent"))
        seen.add("torrent")

    for def_item in _default_builtin_items(st):
        rid = def_item["id"]
        if rid in CORE_BUILTIN_IDS and rid not in seen and rid not in removed:
            out.insert(builtin_slot(out, rid, enabled=bool(def_item.get("enabled"))), def_item)
            seen.add(rid)
    return hoist_enabled_torrent(out)


def priority_ver(st):
    items = stored_priority_items(st)
    blob = json.dumps(items, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:12]


# ── Validation of Rule Fields ──────────────────────────────────────────────

def _known_group_ids(st):
    from ..gw import policy
    pol = policy.load(st)
    ids = set(["main"])
    for g in (pol.get("groups") or []):
        if isinstance(g, dict) and g.get("id"):
            ids.add(str(g["id"]))
    return ids


def _rule_exit_names(st):
    """Only pool entries are routes. Preferences can outlive removal or be absent on a new exit."""
    from ..gw import exits
    pool, _snap = exits.current(st)
    # A temporarily offline or disabled exit is still configured. Duplicate lines point at the first key.
    return {e["id"]: exits.label(st, e) for e in pool if e.get("id") and not e.get("dup_of")}


def validate_source(st, source):
    if not isinstance(source, str) or not source:
        raise KaskadError(tr("rules.priority.bad_source"), code=USAGE)
    if source in ("builtin:ads", "builtin:torrent", "builtin:force", "geoip:ru"):
        return source
    if source.startswith("custom:"):
        lid = source[7:]
        if not custom.valid_list_id(lid):
            raise KaskadError(tr("rules.priority.bad_source"), code=USAGE)
        if not any(c["id"] == lid for c in custom.stored_lists(st)):
            raise KaskadError(tr("rules.custom.not_found", id=lid), code=USAGE)
        return source
    if source.startswith("category:"):
        code = source[9:].strip().lower()
        if not _CAT_CODE.match(code):
            raise KaskadError(tr("rules.priority.bad_source"), code=USAGE)
        cats = rapply.categories()
        if cats is not None and code not in cats and code not in lists.CATEGORIES:
            raise KaskadError(tr("rules.priority.unknown_category", code=code), code=USAGE)
        return "category:" + code
    raise KaskadError(tr("rules.priority.bad_source"), code=USAGE)


def _effective_action_via(st, action):
    """Preserve ``all_ru_group`` directly for domestic-group target resolution (never rewrite to ``group:<ru_gid>``)."""
    if action == "all_ru_group":
        return model.ALL_RU_GROUP
    return action


def validate_action(st, action):
    if not isinstance(action, str) or not action:
        raise KaskadError(tr("rules.priority.bad_action"), code=USAGE)
    if action in ("block", "direct", "all_ru_group"):
        return action
    if action.startswith("group:"):
        gid = action[6:]
        if not _GROUP_ID.match(gid) or gid not in _known_group_ids(st):
            raise KaskadError(tr("rules.priority.unknown_group", id=gid), code=USAGE)
        return action
    if action.startswith("exit:"):
        eid = action[5:]
        if not _EXIT_ID.match(eid) or eid not in _rule_exit_names(st):
            raise KaskadError(tr("rules.priority.unknown_exit", id=eid), code=USAGE)
        return action
    raise KaskadError(tr("rules.priority.bad_action"), code=USAGE)


def validate_who(st, who):
    if who is None or who == "" or who == "all":
        return "all"
    if not isinstance(who, str):
        raise KaskadError(tr("rules.priority.bad_who"), code=USAGE)
    if who.startswith("user:"):
        uid = who[5:]
        if not _USER_ID.match(uid) or model.find_user(st, uid) is None:
            raise KaskadError(tr("rules.panel.no_user", id=uid), code=USAGE)
        return who
    if who.startswith("device:"):
        did = who[7:]
        if not _DEV_ID.match(did) or model.find_device(st, did) is None:
            raise KaskadError(tr("rules.panel.no_device", id=did), code=USAGE)
        return who
    if who.startswith("ugroup:"):
        ugid = who[7:]
        ugroups = _gw(st).get("ugroups") or []
        if not _UGROUP_ID.match(ugid) or not any(isinstance(g, dict) and g.get("id") == ugid for g in ugroups):
            raise KaskadError(tr("rules.priority.bad_who"), code=USAGE)
        return who
    raise KaskadError(tr("rules.priority.bad_who"), code=USAGE)


# ── Source Domain / CIDR Resolution & RF Gate ──────────────────────────────

def source_details(st, source, v=None):
    """Resolve ``source`` -> {"domains": [...], "cidrs4": [...], "cidrs6": [...], "rf_orgs": [...], "count": int,
    "source_label": str, "preview": [...], "excluded": [...], "sha256_ok": bool}."""
    v = store.active() if v is None else v
    cats = rapply.categories(v)
    ads_excl = set(lists.BLOCK_ADS_EXCLUDE)

    if source == "builtin:ads":
        doms = []
        if cats is not None:
            for c in lists.BLOCK_ADS:
                doms.extend((cats.get(c) or {}).get("domains") or [])
            doms = [d for d in doms if not lists._excluded(d, ads_excl)]
            doms = lists.minimal(doms)
        return {
            "domains": doms,
            "cidrs4": [],
            "cidrs6": [],
            "rf_orgs": [],
            "count": len(doms),
            "source_label": "RoscomVPN",
            "preview": ["category-ads", "win-spy"],
            "excluded": list(lists.BLOCK_ADS_EXCLUDE),
            "sha256_ok": v is not None,
        }

    if source == "builtin:torrent":
        doms = []
        if cats is not None:
            for c in lists.BLOCK_TORRENT:
                doms.extend((cats.get(c) or {}).get("domains") or [])
        doms.extend(trackers.block_names(cats))
        doms = lists.minimal(doms)
        return {
            "domains": doms,
            "cidrs4": [],
            "cidrs6": [],
            "rf_orgs": [],
            "count": len(doms),
            "source_label": "Trackers",
            "preview": ["torrent", "trackers_all"],
            "excluded": [],
            "sha256_ok": True,
        }

    if source == "builtin:force":
        doms = list(lists.FORCE_EXTRA)
        if cats is not None:
            for c in lists.FORCE:
                doms.extend((cats.get(c) or {}).get("domains") or [])
        else:
            doms.extend(_OFFLINE_FORCE_SEEDS)
            try:
                reg = rfmark.default()
                for org in reg.orgs:
                    doms.extend(org.get("domains") or [])
            except KaskadError:
                pass
        doms = lists.minimal(doms)
        return {
            "domains": doms,
            "cidrs4": [],
            "cidrs6": [],
            "rf_orgs": rfgate.block_orgs(st),
            "count": len(doms),
            "source_label": tr("rules.priority.src_services"),
            "preview": ["youtube", "telegram", "github", "google-play", "google-deepmind", "instagram", "geoblock-ru"],
            "excluded": [],
            "sha256_ok": v is not None,
        }

    if source == "geoip:ru":
        doms = []
        if cats is not None:
            for c in lists.DIRECT:
                doms.extend((cats.get(c) or {}).get("domains") or [])
            doms = lists.minimal(doms)
        kmeta = (v.meta.get("kernel") or {}) if v is not None else {}
        cidrs_n = int(kmeta.get("cidrs") or kmeta.get("ranges") or 0)
        return {
            "domains": doms,
            "cidrs4": [],
            "cidrs6": [],
            "is_geoip_ru": True,
            "cidrs_count": cidrs_n,
            "domains_count": len(doms),
            "rf_orgs": rfgate.block_orgs(st),
            "count": cidrs_n or len(doms),
            "source_label": "geoip:ru",
            "preview": ["geoip:direct", "category-ru", "apple", "microsoft", "steam"],
            "excluded": [],
            "sha256_ok": v is not None,
        }

    if source.startswith("category:"):
        code = source[9:].lower()
        doms = list(((cats or {}).get(code) or {}).get("domains") or [])
        if code in lists.BLOCK_ADS:
            doms = [d for d in doms if not lists._excluded(d, ads_excl)]
        doms = lists.minimal(doms)
        orgs = []
        try:
            reg = rfmark.default()
            orgs = _uniq(reg.org_of(d) for d in doms)
        except KaskadError:
            pass
        return {
            "domains": doms,
            "cidrs4": [],
            "cidrs6": [],
            "rf_orgs": orgs,
            "count": len(doms),
            "source_label": "geosite:" + code,
            "preview": doms[:8] or [code],
            "excluded": list(lists.BLOCK_ADS_EXCLUDE) if code in lists.BLOCK_ADS else [],
            "sha256_ok": v is not None,
        }

    if source.startswith("custom:"):
        lid = source[7:]
        rec = next((c for c in custom.stored_lists(st) if c["id"] == lid), None)
        data = custom.load_list_data(lid) if custom.valid_list_id(lid) else None
        doms = list((data or {}).get("domains") or [])
        c4 = list((data or {}).get("cidrs4") or [])
        c6 = list((data or {}).get("cidrs6") or [])
        orgs = list((data or {}).get("rf_orgs") or (rec or {}).get("rf_orgs") or [])
        return {
            "domains": doms,
            "cidrs4": c4,
            "cidrs6": c6,
            "rf_orgs": orgs,
            "count": len(doms) + len(c4) + len(c6),
            "source_label": tr("rules.priority.src_custom"),
            "list_id": lid,
            "list_name": (rec or {}).get("name") or lid,
            "preview": (doms + c4 + c6)[:8],
            "excluded": [],
            "sha256_ok": bool(data is not None and (rec is None or not rec.get("pin_sha256")
                              or (data["meta"].get("payload_sha256") == rec.get("pin_sha256")))),
        }

    return {"domains": [], "cidrs4": [], "cidrs6": [], "rf_orgs": [], "count": 0, "source_label": source,
            "preview": [], "excluded": [], "sha256_ok": False}


def covered_rf_orgs(st):
    """Organizations already covered by explicit human ⚠РФ consent (gateway rf_consent or rules_priority rf_consent)."""
    orgs = []
    gw = _gw(st)
    c1 = gw.get("rf_consent")
    if isinstance(c1, dict) and isinstance(c1.get("orgs"), list):
        orgs.extend(o for o in c1["orgs"] if isinstance(o, str))
    p = gw.get(PRIORITY_KEY)
    c2 = p.get("rf_consent") if isinstance(p, dict) else None
    if isinstance(c2, dict) and isinstance(c2.get("orgs"), list):
        orgs.extend(o for o in c2["orgs"] if isinstance(o, str))
    return _uniq(orgs)


def list_has_active_nonblock_rule(st, lid):
    """True when at least one enabled non-``block`` priority rule references ``custom:<lid>``."""
    target_src = "custom:" + str(lid)
    for it in stored_priority_items(st):
        if it["enabled"] and it["action"] != "block" and it["source"] == target_src:
            return True
    return False


def list_has_active_direct_rule(st, lid):
    """True when at least one enabled ``action == 'direct'`` priority rule references ``custom:<lid>``."""
    target_src = "custom:" + str(lid)
    for it in stored_priority_items(st):
        if it["enabled"] and it["action"] == "direct" and it["source"] == target_src:
            return True
    return False


def uncovered_rf_orgs(st, orgs):
    """Return ``rf_orgs`` not yet covered by human ⚠РФ consent (or legacy node permission)."""
    clean = _uniq(orgs or ())
    if not clean:
        return []
    have = set(covered_rf_orgs(st))
    if rfgate.allowed(st) and not have:
        have.update(rfgate.block_orgs(st))
    return [o for o in clean if o not in have]


def effective_source_details(st, source, action, v=None):
    """Resolve ``source`` for live dataplane compilation and ``dry_run``.
    ``block`` rules never leak traffic and never withhold entries; custom lists on non-``block`` rules withhold any
    domains belonging to unconsented ``rf_orgs`` (``rf_pending`` gate, S1)."""
    det = dict(source_details(st, source, v=v))
    det["rf_withheld_orgs"] = []
    det["rf_withheld_domains"] = []
    if action == "block" or not str(source or "").startswith("custom:"):
        return det
    uncov = uncovered_rf_orgs(st, det.get("rf_orgs") or ())
    if not uncov:
        return det
    uncov_set = set(uncov)
    try:
        reg = rfmark.default()
    except KaskadError:
        det["rf_withheld_orgs"] = list(uncov)
        det["rf_withheld_domains"] = list(det["domains"])
        det["domains"] = []
        return det
    kept = []
    withheld = []
    for d in det["domains"]:
        if reg.org_of(d) in uncov_set:
            withheld.append(d)
        else:
            kept.append(d)
    det["domains"] = kept
    det["rf_withheld_orgs"] = list(uncov)
    det["rf_withheld_domains"] = withheld
    return det


def enforce_priority_rf_gate(old_st, new_st, needed_orgs, rf=None, require_direct_gate=False):
    """Enforce explicit human ⚠РФ consent whenever restricted domains/services or direct routing are affected.
    Raises KaskadError(CONFLICT, data={need: 'rf_consent', ...}) when consent is missing or narrower than required."""
    orgs = _uniq(needed_orgs)
    if require_direct_gate:
        orgs = _uniq(list(orgs) + list(rfgate.block_orgs(new_st)))
    if not orgs and not require_direct_gate:
        return None

    lang = (rf or {}).get("lang")
    have = set(covered_rf_orgs(new_st))
    legacy_ok = rfgate.allowed(new_st) and not (set(orgs) - set(rfgate.block_orgs(old_st)))

    if rf and rf.get("confirm"):
        try:
            reg = rfmark.default()
        except KaskadError:
            reg = None
        if not orgs or reg is None:
            raise KaskadError(tr("rules.rf.unread", lang), code=CONFLICT, data={"error": "registry"})
        shown = rf.get("orgs")
        if shown is not None and not (set(orgs) <= set(shown)):
            rfgate.refuse_need(orgs, lang, "rules.rf.need_changed")
        if shown is None and rf.get("must_show") and not (set(orgs) <= have):
            rfgate.refuse_need(orgs, lang)
        merged = _uniq(list(have) + orgs)
        via = rf.get("via") if rf.get("via") in rfgate.VIAS else "panel"
        who = rf.get("who") or "admin"
        p = new_st.setdefault("gateway", {}).setdefault(PRIORITY_KEY, {})
        p["rf_consent"] = {
            "at": util.now_iso(),
            "via": via,
            "who": who,
            "orgs": merged,
            "registry": reg.version,
            "lang": get_lang(lang),
        }
        if require_direct_gate:
            rfgate.grant(new_st, via, who, lang, merged)
        return p["rf_consent"]

    if require_direct_gate and not rfgate.allowed(new_st):
        rfgate.refuse_need(orgs, lang)
    if orgs and not (set(orgs) <= have or legacy_ok):
        rfgate.refuse_need(orgs, lang)
    return None


# ── Presentation & View Model ──────────────────────────────────────────────

def _default_rule_title(item, st):
    rid = item["id"]
    if rid == "ads":
        return tr("rules.priority.title.ads")
    if rid == "torrent":
        return tr("rules.priority.title.torrent")
    if rid == "force":
        return tr("rules.priority.title.force")
    if rid == "ru":
        return tr("rules.priority.title.ru")
    if item["name"]:
        return item["name"]
    if item["source"].startswith("custom:"):
        lid = item["source"][7:]
        rec = next((c for c in custom.stored_lists(st) if c["id"] == lid), None)
        if rec:
            return tr("rules.priority.title.custom", name=rec["name"])
    return item["id"]


def action_label(st, action, exit_names=None):
    if action == "block":
        return tr("rules.priority.act.block")
    if action == "direct":
        return tr("rules.priority.act.direct")
    if action == "all_ru_group":
        grp = model.first_ru_group(st)
        base = tr("rules.priority.act.all_ru_group")
        if grp and grp.get("name"):
            return "%s («%s»)" % (base, grp["name"])
        return base
    if action.startswith("group:"):
        gid = action[6:]
        if gid == "main":
            return tr("rules.priority.act.group_main")
        from ..gw import policy
        pol = policy.load(st)
        for g in pol.get("groups") or []:
            if isinstance(g, dict) and g.get("id") == gid:
                return tr("rules.priority.act.group", name=g.get("name") or gid)
        return tr("rules.priority.act.group", name=gid)
    if action.startswith("exit:"):
        eid = action[5:]
        if exit_names is None:
            exit_names = _rule_exit_names(st)
        if eid not in exit_names:
            return tr("rules.priority.act.exit_missing")
        return tr("rules.priority.act.exit", name=exit_names[eid])
    return action


def available_options(st, v=None, exit_names=None):
    """Options for the '+ Add rule' / Edit rule modal."""
    v = store.active() if v is None else v
    sources = []
    for c in custom.stored_lists(st):
        sources.append({"value": "custom:" + c["id"], "label": c["name"], "kind": "custom"})
    for code in ("youtube", "telegram", "github", "google-play", "steam", "apple", "microsoft",
                 "twitch", "category-geoblock-ru", "category-ru", "category-ads"):
        sources.append({"value": "category:" + code, "label": "geosite:" + code, "kind": "category"})
    sources.append({"value": "builtin:torrent", "label": tr("rules.priority.title.torrent"), "kind": "builtin"})
    sources.append({"value": "geoip:ru", "label": "geoip:ru", "kind": "geoip"})

    actions = [
        {"value": "group:main", "label": action_label(st, "group:main"), "tone": "accent"},
        {"value": "block", "label": action_label(st, "block"), "tone": "danger"},
        {"value": "direct", "label": action_label(st, "direct"), "tone": "success"},
        {"value": "all_ru_group", "label": action_label(st, "all_ru_group"), "tone": "group"},
    ]
    from ..gw import policy
    pol = policy.load(st)
    for g in pol.get("groups") or []:
        if isinstance(g, dict) and g.get("id") and g["id"] != "main":
            actions.append({
                "value": "group:" + str(g["id"]),
                "label": action_label(st, "group:" + str(g["id"])),
                "tone": "group",
            })
    if exit_names is None:
        exit_names = _rule_exit_names(st)
    for eid in exit_names:
        actions.append({"value": "exit:" + eid, "label": action_label(st, "exit:" + eid, exit_names), "tone": "accent"})

    who_opts = [{"value": "all", "label": tr("rules.priority.who_all")}]
    for u in model.users(st):
        if u.get("id"):
            who_opts.append({"value": "user:" + u["id"], "label": u.get("name") or u["id"]})
    for d in model.devices(st):
        if d.get("id"):
            who_opts.append({"value": "device:" + d["id"], "label": d.get("name") or d["id"]})
    for ug in (_gw(st).get("ugroups") or []):
        if isinstance(ug, dict) and ug.get("id"):
            who_opts.append({"value": "ugroup:" + ug["id"], "label": ug.get("name") or ug["id"]})
    return {"sources": sources, "actions": actions, "who": who_opts}


def view_priority(st, v=None, now_dt=None):
    """Full status for ``GET /api/rules/priority`` and ``GET /api/rules/priority/items``."""
    v = store.active() if v is None else v
    items = stored_priority_items(st)
    exit_names = _rule_exit_names(st)
    have_orgs = set(covered_rf_orgs(st))
    rf_ok = rfgate.allowed(st)
    rows = []
    for idx, it in enumerate(items, 1):
        det = source_details(st, it["source"], v=v)
        eff = effective_source_details(st, it["source"], it["action"], v=v)
        is_block = it["action"] == "block"
        orgs = [] if is_block else det["rf_orgs"]
        needs_rf = (not is_block) and (bool(orgs) or it["id"] == "ru" or it["source"] == "geoip:ru")
        consent_ok = True if not needs_rf else (rf_ok or (bool(orgs) and set(orgs) <= have_orgs))
        sched = it.get("schedule")
        sched_active = is_schedule_active(sched, now_dt=now_dt)
        effective_on = bool(it["enabled"]) and sched_active
        if (it["id"] == "ru" or it["source"] == "geoip:ru") and not rapply.ru_ok(st, v=v):
            effective_on = False
        rows.append({
            "id": it["id"],
            "rank": idx,
            "builtin": bool(it["builtin"]),
            "deletable": True,
            "name": _default_rule_title(it, st),
            "raw_name": it["name"],
            "enabled": bool(it["enabled"]),
            "effective": effective_on,
            "schedule": sched,
            "schedule_active": sched_active,
            "source": it["source"],
            "source_label": det["source_label"],
            "list_id": det.get("list_id"),
            "count": det["count"],
            "cidrs_count": det.get("cidrs_count", len(det.get("cidrs4") or []) + len(det.get("cidrs6") or [])),
            "domains_count": det.get("domains_count", len(det.get("domains") or [])),
            "domains_preview": det["preview"],
            "excluded": det["excluded"],
            "sha256_ok": det["sha256_ok"],
            "action": it["action"],
            "action_label": action_label(st, it["action"], exit_names),
            "who": it["who"],
            "rf_marked": needs_rf,
            "rf_orgs": orgs,
            "rf_consent_ok": consent_ok,
            "rf_pending": bool(eff["rf_withheld_orgs"]),
            "rf_pending_orgs": eff["rf_withheld_orgs"],
        })
    opts = available_options(st, v=v, exit_names=exit_names)
    return {
        "ok": True,
        "ver": priority_ver(st),
        "customized": is_customized(st),
        "removed_builtins": sorted(removed_builtins(st)),
        "items": rows,
        "available_sources": opts["sources"],
        "available_actions": opts["actions"],
        "available_who": opts["who"],
        "rf": {
            "allowed": rf_ok,
            "mode": rfgate.mode(st),
            "need": rfgate.need_data(rfgate.block_orgs(st)),
        },
    }


# ── Compilation of Top-Down Rules for dnsmasq + nftset & Xray ──────────────

def compile_global_domains(st, v=None, now_dt=None):
    """Compile enabled global (``who == 'all'``) priority rules top-down (first match wins) for ``dnsmasq_lines`` and
    ``groups``:
        - ``block``: domains for ``address=/d/``
        - ``unblock_servers``: ``server=/d/#`` exceptions when a higher-priority non-block rule matches a child domain
          of a lower-priority ``block`` rule
        - ``force``: domains routed via exit/group (``nftset=/d/...gw_force``)
        - ``direct``: domains routed directly (``nftset=/d/...gw_ru_dns``, only when ``ru_ok`` holds)
    Always appends ``PUBLIC_DOH_DOMAINS`` to ``block`` when ``public_doh_on(st)`` is True.
    Preserves ``rutracker.org`` exclusion on ``builtin:ads`` unconditionally.
    """
    v = store.active() if v is None else v
    items = stored_priority_items(st)
    node_ru_ok = rapply.ru_ok(st, v=v)

    taken = set()
    non_block_seen = []
    block_list = []
    force_list = []
    direct_list = []

    if public_doh_on(st):
        doh_doms = lists._minimal(PUBLIC_DOH_DOMAINS, taken)
        block_list.extend(doh_doms)
        taken.update(doh_doms)

    for it in items:
        if not it["enabled"] or it["who"] != "all" or not is_schedule_active(it.get("schedule"), now_dt=now_dt):
            continue
        act = it["action"]
        if act == "direct" and not rfgate.allowed(st):
            continue
        if (it["id"] == "ru" or it["source"] == "geoip:ru") and not node_ru_ok:
            continue
        det = effective_source_details(st, it["source"], act, v=v)
        doms = det["domains"]
        if not doms:
            continue
        claimed = lists._minimal(doms, taken)
        if not claimed:
            continue
        taken.update(claimed)
        if act == "block":
            block_list.extend(claimed)
        elif act == "direct":
            direct_list.extend(claimed)
            non_block_seen.extend(claimed)
        else:
            force_list.extend(claimed)
            non_block_seen.extend(claimed)

    block_final = lists.minimal(block_list)
    block_set = set(block_final)
    unblock = []
    for d in non_block_seen:
        parts = d.split(".")
        if any(".".join(parts[i:]) in block_set for i in range(1, len(parts))):
            unblock.append(d)

    return {
        "block": block_final,
        "unblock_servers": sorted(set(unblock)),
        "force": lists.minimal(force_list),
        "direct": lists.minimal(direct_list),
    }


def _who_matches_device(st, who, device):
    if not who or who == "all":
        return True
    if device is None:
        return False
    if who.startswith("device:"):
        return device.get("id") == who[7:]
    uid = device.get("user")
    if who.startswith("user:"):
        return uid == who[5:]
    if who.startswith("ugroup:"):
        ugid = who[7:]
        for ug in (_gw(st).get("ugroups") or []):
            if isinstance(ug, dict) and ug.get("id") == ugid:
                return uid in (ug.get("users") or [])
        return False
    return False


def _resolve_who_ips(st, who, leases=()):
    """Resolve ``who`` (``device:<did>`` | ``user:<uid>`` | ``ugroup:<ugid>``) to sorted active ``(ips4, ips6)``."""
    from ..gw import addr, v6net
    if not who or who == "all":
        return None, None
    kinds = model.enabled_kinds(st)
    inb_cfg = _gw(st).get("inbounds")
    has_inbounds = isinstance(inb_cfg, dict) and bool(inb_cfg)
    base_net = addr.base(st)
    ips4 = set()
    for d in model.devices(st):
        if not model.device_active(st, d) or model.route_of(st, d).get("via") == "block":
            continue
        if not _who_matches_device(st, who, d):
            continue
        if kinds:
            for ip in model.live_ips(st, d, kinds):
                ips4.add(ip)
        elif not has_inbounds:
            for ip in (d.get("ips") or {}).values():
                try:
                    a = ipaddress.IPv4Address(str(ip))
                except ValueError:
                    continue
                if a in base_net:
                    ips4.add(str(a))
    for ip, d in leases or ():
        if model.device_active(st, d) and model.route_of(st, d).get("via") != "block" and _who_matches_device(st, who, d):
            try:
                a = ipaddress.IPv4Address(str(ip))
            except ValueError:
                continue
            if a in base_net:
                ips4.add(str(a))
    sorted4 = sorted(ips4, key=lambda s: int(ipaddress.IPv4Address(s)))
    ips6 = set()
    v6c = v6net.conf(st)
    if sorted4 and (v6net.on(st) or (v6c.get("on") and not v6c.get("bad"))):
        pfx = v6c.get("prefix")
        for ip4 in sorted4:
            a6 = v6net.addr6(st, ip4, pfx)
            if a6:
                ips6.add(a6)
    sorted6 = sorted(ips6, key=lambda s: int(ipaddress.IPv6Address(s)))
    return sorted4, sorted6


def resolve_kernel_action_target(st, action, decision=None):
    """Resolve a priority ``action`` (``block`` | ``direct`` | ``group:<gid>`` | ``exit:<eid>``) to its real L3 kernel
    fwmark/verdict and Xray capability so kernel ``nftables`` and ``POST /api/rules/dry-run`` never contradict."""
    from ..gw import exits, net, policy
    if action == "block":
        return {
            "action": "block",
            "effective_action": "block",
            "xray_action": "block",
            "mark": exits.MARK_BLOCK,
            "verdict": "drop",
            "l3_mode": "drop",
            "l3_steered": True,
            "pool_loaded": True,
            "consistent": True,
        }
    if action == "direct":
        return {
            "action": "direct",
            "effective_action": "direct",
            "xray_action": "direct",
            "mark": exits.MARK_DIRECT,
            "verdict": "meta mark set 0x%x return" % exits.MARK_DIRECT,
            "l3_mode": "direct",
            "l3_steered": True,
            "pool_loaded": True,
            "consistent": True,
        }

    pool_exits = ()
    dec = decision
    try:
        pool_exits, snap = exits.current(st)
        if dec is None:
            dec = exits.decision(st, snap, pool_exits)
    except Exception:                               # noqa: BLE001
        dec = dec if isinstance(dec, dict) else {}
    pool_loaded = bool(pool_exits) or bool((dec or {}).get("rows"))

    eff_via = _effective_action_via(st, action)
    if eff_via == model.ALL_RU_GROUP and not model.resolve_all_ru_group(st):
        return {
            "action": action,
            "effective_action": "block",
            "xray_action": "block",
            "mark": exits.MARK_BLOCK,
            "verdict": "drop",
            "l3_mode": "last_block",
            "l3_steered": True,
            "pool_loaded": pool_loaded,
            "consistent": True,
        }
    t = exits.target(st, {"id": "prio", "route": {"via": eff_via, "fail": "block"}}, dec)
    if t.get("step") == "exit" and t.get("mark"):
        m = t["mark"]
        if m == exits.MARK_SPREAD:
            smarks = net.spread_marks(st, dec, pool_exits)
            if len(smarks) > 1:
                m_map = ", ".join("%d : 0x%x" % (i, sm) for i, sm in enumerate(smarks))
                return {
                    "action": action,
                    "effective_action": action,
                    "xray_action": action,
                    "mark": smarks[0],
                    "marks": smarks,
                    "verdict": "meta mark set numgen random mod %d map { %s } return" % (len(smarks), m_map),
                    "l3_mode": "spread",
                    "l3_steered": True,
                    "pool_loaded": True,
                    "consistent": True,
                }
            if len(smarks) == 1:
                return {
                    "action": action,
                    "effective_action": action,
                    "xray_action": action,
                    "mark": smarks[0],
                    "verdict": "meta mark set 0x%x return" % smarks[0],
                    "l3_mode": "spread_single",
                    "l3_steered": True,
                    "pool_loaded": True,
                    "consistent": True,
                }
            return {
                "action": action,
                "effective_action": "block",
                "xray_action": "block",
                "mark": exits.MARK_BLOCK,
                "verdict": "drop",
                "l3_mode": "last_block",
                "l3_steered": True,
                "pool_loaded": pool_loaded,
                "consistent": True,
            }
        row = ((dec or {}).get("rows") or {}).get(t.get("exit")) or {}
        mode = "vless_tproxy" if exits.is_xray(row) else "awg_table"
        eff_act = action
        xray_act = action
        is_consistent = True
        if action.startswith("exit:") and t.get("exit") and t["exit"] != action[5:]:
            eid = action[5:]
            ex_cfg = (_gw(st).get("exits") or {}).get(eid)
            if isinstance(ex_cfg, dict) and eid not in ((dec or {}).get("rows") or {}):
                pol_doc = (dec or {}).get("policy") or policy.load(st, pool_exits)
                owner_gid = t.get("group")
                for g in (pol_doc.get("groups") or []):
                    if isinstance(g, dict) and g.get("role", "abroad") == "abroad":
                        if any(isinstance(tr_d, dict) and eid in (tr_d.get("exits") or [])
                               for tr_d in (g.get("tiers") or [])):
                            owner_gid = str(g.get("id") or owner_gid)
                            break
                if owner_gid and owner_gid != t.get("group"):
                    gt = exits.target(st, {"id": "prio", "route": {"via": "group:" + owner_gid, "fail": "block"}}, dec)
                    if gt.get("step") == "exit" and gt.get("mark") and gt["mark"] != exits.MARK_SPREAD:
                        m = gt["mark"]
                eff_act = ("group:" + str(owner_gid)) if owner_gid else ("exit:" + str(t["exit"]))
                xray_act = action
                mode = "group_fallback"
                is_consistent = False
            else:
                eff_act = "exit:" + str(t["exit"])
                xray_act = eff_act
                mode = "group_evict_" + mode
        return {
            "action": action,
            "effective_action": eff_act,
            "xray_action": xray_act,
            "mark": m,
            "verdict": "meta mark set 0x%x return" % m,
            "l3_mode": mode,
            "l3_steered": True,
            "pool_loaded": True,
            "consistent": is_consistent,
        }

    # Single exit:<eid> without a dedicated entry in dec["rows"] (e.g. Xray-only or config-defined exit): try steering
    # L3 to its containing group's active fwmark, or report explicit L3 vs Xray capability.
    if action.startswith("exit:"):
        eid = action[5:]
        ex_cfg = (_gw(st).get("exits") or {}).get(eid)
        if isinstance(ex_cfg, dict) and isinstance(ex_cfg.get("mark"), int) and ex_cfg["mark"] > 0:
            m = ex_cfg["mark"]
            return {
                "action": action,
                "effective_action": action,
                "xray_action": action,
                "mark": m,
                "verdict": "meta mark set 0x%x return" % m,
                "l3_mode": "explicit_mark",
                "l3_steered": True,
                "pool_loaded": True,
                "consistent": True,
            }
        pol = policy.load(st, pool_exits)
        owner_gid = None
        for g in pol.get("groups") or []:
            if not isinstance(g, dict) or g.get("role", "abroad") != "abroad":
                continue
            for tier in g.get("tiers") or []:
                if isinstance(tier, dict) and eid in (tier.get("exits") or []):
                    owner_gid = str(g.get("id") or "main")
                    break
            if owner_gid:
                break
        if owner_gid:
            gt = exits.target(st, {"id": "prio", "route": {"via": "group:" + owner_gid, "fail": "block"}}, dec)
            if gt.get("step") == "exit" and gt.get("mark") and gt["mark"] != exits.MARK_SPREAD:
                return {
                    "action": action,
                    "effective_action": "group:" + owner_gid,
                    "xray_action": action if isinstance(ex_cfg, dict) else ("group:" + owner_gid),
                    "mark": gt["mark"],
                    "verdict": "meta mark set 0x%x return" % gt["mark"],
                    "l3_mode": "group_fallback",
                    "l3_steered": True,
                    "pool_loaded": True,
                    "consistent": not isinstance(ex_cfg, dict),
                }
        if any(exits.is_xray(e) for e in pool_exits):
            return {
                "action": action,
                "effective_action": "group:main",
                "xray_action": action,
                "mark": exits.MARK_XRAY,
                "verdict": "meta mark set 0x%x return" % exits.MARK_XRAY,
                "l3_mode": "xray_pool_tproxy",
                "l3_steered": True,
                "pool_loaded": True,
                "consistent": False,
            }

    if not pool_loaded:
        return {
            "action": action,
            "effective_action": action,
            "xray_action": action,
            "mark": None,
            "verdict": None,
            "l3_mode": "pending_pool",
            "l3_steered": False,
            "pool_loaded": False,
            "consistent": True,
        }

    if t.get("step") == "last_direct":
        return {
            "action": action,
            "effective_action": "direct",
            "xray_action": "direct",
            "mark": exits.MARK_DIRECT,
            "verdict": "meta mark set 0x%x return" % exits.MARK_DIRECT,
            "l3_mode": "last_direct",
            "l3_steered": True,
            "pool_loaded": True,
            "consistent": True,
        }
    return {
        "action": action,
        "effective_action": "block",
        "xray_action": "block",
        "mark": exits.MARK_BLOCK,
        "verdict": "drop",
        "l3_mode": "last_block",
        "l3_steered": True,
        "pool_loaded": True,
        "consistent": True,
    }


def _kernel_rule(rules, targets, target, match):
    """Record which rule verdicts depend on this tick's exit decision, including a fallback to drop."""
    if target["action"].startswith(("group:", "exit:")):
        targets[len(rules)] = [] if target["verdict"] == "drop" else target.get("marks") or [target["mark"]]
    rules.append("%s %s" % (match, target["verdict"]))


def _kernel_cidr_rule(item, family, cidrs, saddrs, sets, rules, targets, target):
    """Keep each CIDR list at its own rank, even across a scoped or domain-only rule."""
    if not cidrs or not target["verdict"] or (item["who"] != "all" and not saddrs):
        return
    ip = "ip" if family == 4 else "ip6"
    src = ("%s saddr { %s } " % (ip, ", ".join(saddrs))) if saddrs else ""
    if item["who"] == "all" and item["action"] in ("block", "direct"):
        if item["action"] == "block":
            name = SET_BLOCK_CIDR4 if family == 4 else SET_BLOCK_CIDR6
        else:
            name = SET_RU_CUSTOM4 if family == 4 else SET_RU_CUSTOM6
        if name in sets:
            name = "gw_pr%d_c%s" % (family, item["id"].replace("-", "_"))
        sets[name] = {"spec": "type ipv%d_addr; flags interval; auto-merge;" % family,
                      "elements": list(dict.fromkeys(cidrs)), "dynamic": False}
        dst = "@" + name
    else:
        dst = "{ %s }" % ", ".join(cidrs)
    _kernel_rule(rules, targets, target, "%s%s daddr %s" % (src, ip, dst))


def has_custom_kernel_domains(st, v=None, now_dt=None):
    """True when customized priority rules define explicit custom ``direct``, ``group:*``/``exit:*``, or ``who != 'all'``
    domain rules requiring ``dnsmasq`` ``nftset=`` entries even on nodes without ``ru_direct`` kernel clients."""
    if not is_customized(st):
        return False
    v = store.active() if v is None else v
    for it in stored_priority_items(st):
        if not it["enabled"] or not is_schedule_active(it.get("schedule"), now_dt=now_dt):
            continue
        if it["action"] == "direct" and not rfgate.allowed(st):
            continue
        if it["id"] in ("ads", "torrent", "ru") or (it["id"] == "force" and it["action"] == "group:main" and it["who"] == "all"):
            continue
        if it["who"] == "all" and it["action"] == "block":
            continue
        det = effective_source_details(st, it["source"], it["action"], v=v)
        if det["domains"]:
            return True
    return False


def compile_kernel_priority(st, decision=None, leases=(), v=None, now_dt=None):
    """Compile top-down priority rules into structured ``nftables`` IPv4/IPv6 sets, subchain rules (``gw_prio`` /
    ``gw_prio6`` with ``return``/``drop`` for strict first-match-wins), and ``dnsmasq`` ``nftset=`` bindings (`B5`).

    Global block/direct CIDRs use a separate interval set at each rank. Domain rules use timeout sets keyed by
    their effective domain lists. Reordering never reassigns cached DNS answers to a different list, and editing
    a list retires its old addresses. Both families use the same key as the dnsmasq bindings.
    """
    v = store.active() if v is None else v
    if not is_customized(st):
        return {
            "customized": False,
            "sets4": {},
            "sets6": {},
            "chain4": CHAIN_PRIO4,
            "chain6": CHAIN_PRIO6,
            "rules4": [],
            "rules6": [],
            "jump4": None,
            "jump6": None,
            "dnsmasq_nftsets": [],
        }

    node_ru_ok = rapply.ru_ok(st, v=v)
    direct_allowed = rfgate.allowed(st)
    items = stored_priority_items(st)

    sets4 = {}
    sets6 = {}
    rules4 = []
    rules6 = []
    targets4, targets6 = {}, {}
    dnsmasq_nftsets = []
    taken_global_doms = set(PUBLIC_DOH_DOMAINS) if public_doh_on(st) else set()

    for it in items:
        if not it["enabled"] or not is_schedule_active(it.get("schedule"), now_dt=now_dt):
            continue
        act = it["action"]
        who = it["who"]
        src = it["source"]
        if act == "direct" and not direct_allowed:
            continue

        if (it["id"] == "ru" or src == "geoip:ru"):
            if who == "all":
                continue
            if not node_ru_ok:
                continue

        # Default global ads/torrent/force rules are already enforced by dnsmasq address=/ & @gw_force
        if who == "all" and it["id"] in ("ads", "torrent"):
            continue
        if who == "all" and it["id"] == "force" and act == "group:main":
            det_f = effective_source_details(st, src, act, v=v)
            if det_f["domains"]:
                taken_global_doms.update(lists._minimal(det_f["domains"], taken_global_doms))
            continue

        det = effective_source_details(st, src, act, v=v)
        doms = det["domains"]
        c4 = det["cidrs4"]
        c6 = det["cidrs6"]
        if not doms and not c4 and not c6:
            continue

        saddrs4, saddrs6 = (None, None) if who == "all" else _resolve_who_ips(st, who, leases=leases)
        if who != "all" and not saddrs4 and not saddrs6:
            continue
        s4_pfx = ("ip saddr { %s } " % ", ".join(saddrs4)) if saddrs4 else ""
        s6_pfx = ("ip6 saddr { %s } " % ", ".join(saddrs6)) if saddrs6 else ""

        kt = resolve_kernel_action_target(st, act, decision=decision)
        verdict = kt["verdict"]

        _kernel_cidr_rule(it, 4, c4, saddrs4, sets4, rules4, targets4, kt)
        _kernel_cidr_rule(it, 6, c6, saddrs6, sets6, rules6, targets6, kt)

        # 2. Domains via dnsmasq nftset
        if not doms:
            continue
        if who == "all":
            claimed = lists._minimal(doms, taken_global_doms)
            if not claimed:
                continue
            taken_global_doms.update(claimed)
            if act == "block":
                # Global domain block is enforced directly at DNS lookup via dnsmasq address=/d/
                continue
            dom_targets = claimed
        else:
            dom_targets = lists.minimal(doms)

        if not verdict:
            continue
        # Both minimal() and _minimal() return sorted unique names. Hash the actual bindings after
        # higher-priority claims and RF filtering, not a list id, rank, or a transient exit mark.
        key = hashlib.sha256("\n".join(dom_targets).encode("utf-8")).hexdigest()[:24]
        set4_name = "gw_pr4_d" + key
        set6_name = "gw_pr6_d" + key
        if who == "all" or saddrs4:
            sets4[set4_name] = {
                "spec": "type ipv4_addr; flags timeout; timeout 6h;",
                "elements": [],
                "dynamic": True,
            }
            _kernel_rule(rules4, targets4, kt, "%sip daddr @%s" % (s4_pfx, set4_name))
        if who == "all" or saddrs6:
            sets6[set6_name] = {
                "spec": "type ipv6_addr; flags timeout; timeout 6h;",
                "elements": [],
                "dynamic": True,
            }
            _kernel_rule(rules6, targets6, kt, "%sip6 daddr @%s" % (s6_pfx, set6_name))
        dnsmasq_nftsets.append({
            "domains": dom_targets,
            "set4": set4_name if set4_name in sets4 else None,
            "set6": set6_name if set6_name in sets6 else None,
        })

    return {
        "customized": True,
        "sets4": sets4,
        "sets6": sets6,
        "chain4": CHAIN_PRIO4,
        "chain6": CHAIN_PRIO6,
        "rules4": rules4,
        "rules6": rules6,
        "targets4": targets4,
        "targets6": targets6,
        "jump4": ("jump " + CHAIN_PRIO4) if rules4 else None,
        "jump6": ("jump " + CHAIN_PRIO6) if rules6 else None,
        "dnsmasq_nftsets": dnsmasq_nftsets,
    }


def compile_xray_priority_rules(st, target, tags, users, ok, man, v=None, skip_leading_global_block=False, now_dt=None):
    """Compile customized top-down priority rules + optional public DoH/DoT block into Xray routing rules for ``tags``
    and ``users`` ``[(xray_login, device_dict)]``. Built-in ``ru`` (``geoip:ru``) honors ``ok`` / ``ru_ok(st, device=d)``;
    explicit custom/category ``direct`` rules compile even when base profile is ``all_exit`` while withholding any
    unconsented ``rf_orgs`` domains (`S1`)."""
    v = store.active() if v is None else v
    out = []

    if public_doh_on(st) and not skip_leading_global_block:
        out.append({
            "type": "field",
            "inboundTag": list(tags),
            "port": str(rapply.DOT_PORT),
            "outboundTag": "block",
        })
        out.append({
            "type": "field",
            "inboundTag": list(tags),
            "ip": list(rapply.DOH4) + list(rapply.DOH6),
            "port": str(rapply.DOH_PORT),
            "outboundTag": "block",
        })
        out.append({
            "type": "field",
            "inboundTag": list(tags),
            "domain": ["domain:" + d for d in PUBLIC_DOH_DOMAINS],
            "outboundTag": "block",
        })

    site_codes = set(c.lower() for c in (man.get("geosite") or {}).get("codes") or [])
    ip_codes = set(c.lower() for c in (man.get("geoip") or {}).get("codes") or [])
    seen_non_global_block = False

    for it in stored_priority_items(st):
        if not it["enabled"] or not is_schedule_active(it.get("schedule"), now_dt=now_dt):
            continue
        act = _effective_action_via(st, it["action"])
        who = it["who"]
        src = it["source"]

        is_leading_global_block = (act == "block" and who == "all" and not seen_non_global_block)
        if not (act == "block" and who == "all"):
            seen_non_global_block = True
        if skip_leading_global_block and is_leading_global_block:
            continue
        if not users and seen_non_global_block and act == "block" and who == "all":
            # Inbound-level pass for hot-chained shared_lists=False inbounds stops at the first non-block rule so
            # user_chain emits subsequent rules in exact top-down order per user.
            continue

        matched_pairs = [(u, d) for u, d in users if _who_matches_device(st, who, d)]
        if (who != "all" or skip_leading_global_block) and not matched_pairs:
            continue

        # Determine domain and IP matchers for Xray
        x_domains = []
        x_ips = []
        if src == "builtin:ads":
            det = effective_source_details(st, src, act, v=v)
            if det["domains"]:
                x_domains = ["domain:" + d for d in det["domains"]]
            else:
                x_domains = ["ext:%s:%s" % (rapply.GEOSITE_ASSET, c) for c in lists.BLOCK_ADS if c in site_codes]
        elif src == "builtin:torrent":
            bc = ["ext:%s:%s" % (rapply.GEOSITE_ASSET, c) for c in lists.BLOCK_TORRENT if c in site_codes]
            tn = ["domain:" + n for n in trackers.block_names(rapply.categories(v))]
            x_domains = bc + tn
        elif src == "builtin:force":
            fc = ["ext:%s:%s" % (rapply.GEOSITE_ASSET, c) for c in lists.FORCE if c in site_codes]
            if fc:
                x_domains = fc + ["domain:" + n for n in lists.FORCE_EXTRA]
            else:
                det = effective_source_details(st, src, act, v=v)
                x_domains = ["domain:" + d for d in det["domains"]]
        elif src == "geoip:ru":
            dc = ["ext:%s:%s" % (rapply.GEOSITE_ASSET, c) for c in lists.DIRECT if c in site_codes]
            if dc:
                x_domains = dc
            else:
                det = effective_source_details(st, src, act, v=v)
                x_domains = ["domain:" + d for d in det["domains"]]
            if lists.GEOIP_DIRECT in ip_codes:
                x_ips = ["ext:%s:%s" % (rapply.GEOIP_ASSET, lists.GEOIP_DIRECT)]
        elif src.startswith("category:"):
            code = src[9:].lower()
            if code in site_codes and code not in lists.BLOCK_ADS:
                x_domains = ["ext:%s:%s" % (rapply.GEOSITE_ASSET, code)]
            else:
                det = effective_source_details(st, src, act, v=v)
                x_domains = ["domain:" + d for d in det["domains"]]
        elif src.startswith("custom:"):
            det = effective_source_details(st, src, act, v=v)
            x_domains = ["domain:" + d for d in det["domains"]]
            x_ips = list(det["cidrs4"]) + list(det["cidrs6"])

        if not x_domains and not x_ips:
            continue

        if act == "block":
            user_filter = sorted(u for u, _d in matched_pairs) if (who != "all" or skip_leading_global_block) else None
            if x_domains:
                r = {"type": "field", "inboundTag": list(tags), "domain": x_domains, "outboundTag": "block"}
                if user_filter is not None:
                    r["user"] = user_filter
                out.append(r)
            if x_ips:
                r = {"type": "field", "inboundTag": list(tags), "ip": x_ips, "outboundTag": "block"}
                if user_filter is not None:
                    r["user"] = user_filter
                out.append(r)
            continue

        if act == "direct":
            if not rfgate.allowed(st):
                continue
            is_builtin_ru = (it["id"] == "ru" or src == "geoip:ru")
            if is_builtin_ru:
                if not ok:
                    continue
                ru_pairs = [
                    (u, d) for u, d in matched_pairs
                    if model.device_active(st, d)
                    and rapply.ru_ok(st, device=d, why=None)
                    and target(model.route_of(st, d), d) != {"outboundTag": "block"}
                    and rapply._ru_out(target, d) is not None
                ]
                if not ru_pairs:
                    continue
                grouped_direct = rapply._by_ru_target(target, ru_pairs)
            else:
                direct_pairs = [
                    (u, d) for u, d in matched_pairs
                    if model.device_active(st, d)
                    and target(model.route_of(st, d), d) != {"outboundTag": "block"}
                ]
                if not direct_pairs:
                    continue
                grouped_direct = [("direct", sorted(u for u, _d in direct_pairs))]
            for out_tag, logins in grouped_direct:
                if x_domains:
                    out.append({"type": "field", "inboundTag": list(tags), "user": logins,
                                "domain": x_domains, "outboundTag": out_tag})
                if x_ips:
                    out.append({"type": "field", "inboundTag": list(tags), "user": logins,
                                "ip": x_ips, "outboundTag": out_tag})
            continue

        # Abroad group:<gid> or exit:<eid>
        active_pairs = [
            (u, d) for u, d in matched_pairs
            if model.device_active(st, d)
            and target(model.route_of(st, d), d) != {"outboundTag": "block"}
        ]
        if not active_pairs:
            continue

        if it["id"] == "force" and act == "group:main":
            by_t = {}
            for u, d in active_pairs:
                t_map = target(model.route_of(st, d), d)
                if t_map == {"outboundTag": "direct"} and not (ok and rapply.ru_ok(st, device=d, why=None)):
                    t_map = {"outboundTag": "fail-block"}
                key = json.dumps(t_map, sort_keys=True)
                by_t.setdefault(key, (t_map, []))[1].append(u)
            for key in sorted(by_t):
                t_map, logins = by_t[key]
                if x_domains:
                    r = {"type": "field", "inboundTag": list(tags), "user": sorted(logins), "domain": x_domains}
                    r.update(t_map)
                    out.append(r)
                if x_ips:
                    r = {"type": "field", "inboundTag": list(tags), "user": sorted(logins), "ip": x_ips}
                    r.update(t_map)
                    out.append(r)
        else:
            if act == model.ALL_RU_GROUP:
                if model.resolve_all_ru_group(st):
                    from ..gw import exits
                    dec = getattr(target, "decision", None)
                    if dec is None:
                        try:
                            pool_exits, snap = exits.current(st)
                            dec = exits.decision(st, snap, pool_exits)
                        except Exception:               # noqa: BLE001
                            dec = {}
                    xt = exits.target(st, {"id": "prio", "route": {"via": model.ALL_RU_GROUP, "fail": "block"}}, dec)
                    ot = ((xt or {}).get("xray") or {}).get("outboundTag") or ""
                    known = getattr(target, "known", None)
                    t_map = {"outboundTag": ot if (ot.startswith(exits.RU_PREFIX) and (known is None or ot in known)) else "block"}
                else:
                    t_map = {"outboundTag": "block"}
            else:
                t_map = target({"via": act, "fail": "block"}, None)
                if t_map == {"outboundTag": "direct"}:
                    t_map = {"outboundTag": "fail-block"}
            logins = sorted(u for u, _d in active_pairs)
            if x_domains:
                r = {"type": "field", "inboundTag": list(tags), "user": logins, "domain": x_domains}
                r.update(t_map)
                out.append(r)
            if x_ips:
                r = {"type": "field", "inboundTag": list(tags), "user": logins, "ip": x_ips}
                r.update(t_map)
                out.append(r)
    return out


# ── Dry-Run Route Simulator (POST /api/rules/dry-run) ──────────────────────

def validate_dry_run_target(raw_target):
    """Strictly validate ``target`` as either a single IPv4/IPv6 literal or a strict DNS hostname.
    Rejects any command/DNS/URL injection, shell metacharacters, whitespace, control characters, paths, ports, or
    scoped addresses."""
    if not isinstance(raw_target, str):
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)
    s = raw_target.strip()
    if not s or len(s) > 253:
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)
    if any(ord(c) <= 32 or ord(c) >= 127 for c in s):
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)
    if any(ch in s for ch in (";", "|", "&", "$", "`", "(", ")", "<", ">", "\\", "'", '"', "/", "?", "#", "@", "%")):
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)
    if s.startswith("-"):
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)

    try:
        ip = ipaddress.ip_address(s)
        return ("ip6" if ip.version == 6 else "ip4"), str(ip)
    except ValueError:
        pass

    if ":" in s:
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)
    low = s.lower().rstrip(".")
    if not custom._STRICT_DOMAIN.match(low) or low in custom._FORBIDDEN_DOMAINS:
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)
    tld = low.rsplit(".", 1)[-1]
    if not custom._TLD.match(tld):
        raise KaskadError(tr("rules.dryrun.bad_target"), code=USAGE)
    return "domain", low


def _domain_matches(domain, domain_set):
    parts = domain.split(".")
    for i in range(len(parts)):
        if ".".join(parts[i:]) in domain_set:
            return True
    return False


def _ip_in_cidrs(ip_obj, cidrs):
    for c in cidrs:
        try:
            if ip_obj in ipaddress.ip_network(c, strict=False):
                return True
        except ValueError:
            continue
    return False


def _ip_in_ru_kernel(ip_obj, st, v):
    if ip_obj.version == 4:
        k = rapply.kernel(v)
        if not k["ready"]:
            return False
        n = int(ip_obj)
        for rng_txt in k["ranges"]:
            try:
                lo, hi = lists.parse_range(rng_txt)
            except ValueError:
                continue
            if lo <= n <= hi:
                return True
        return False
    plan6 = rapply.ru6_plan(st, v)
    return _ip_in_cidrs(ip_obj, plan6.get("nets") or [])


def _resolve_destination_and_dns(st, action, device=None):
    if action == "block":
        return tr("rules.priority.act.block"), tr("rules.dryrun.dns_blocked")
    if action == "direct":
        if device is not None:
            ru_via = model.ru_via_of(st, device).get("via")
            if ru_via and ru_via != model.RU_VIA_DIRECT:
                return action_label(st, "group:" + str(ru_via)), tr("rules.dryrun.dns_via_exit")
        return tr("rules.priority.act.direct"), tr("rules.dryrun.dns_direct")
    if action == "all_ru_group":
        return action_label(st, "all_ru_group"), tr("rules.dryrun.dns_via_exit")
    return action_label(st, action), tr("rules.dryrun.dns_via_exit")


def set_item_schedule(st, item_id, schedule):
    """Validate and set/clear ``schedule`` on priority rule ``item_id`` inside ``st`` in place."""
    if not isinstance(item_id, str) or not _RULE_ID.match(item_id):
        raise KaskadError(tr("rules.priority.not_found", id=repr(item_id)), code=USAGE)
    clean_sched = validate_schedule(schedule)
    cur_items = [copy.deepcopy(x) for x in stored_priority_items(st)]
    hit = next((x for x in cur_items if x["id"] == item_id), None)
    if hit is None:
        raise KaskadError(tr("rules.priority.not_found", id=item_id), data={"not_found": True})
    hit["schedule"] = clean_sched
    pbox = st.setdefault("gateway", {}).setdefault(PRIORITY_KEY, {})
    pbox["items"] = cur_items
    return hit


def dry_run(st, raw_target, device_id=None, v=None, at_time=None, now_dt=None):
    """Pure read-only route simulator (``POST /api/rules/dry-run``): zero subprocesses, zero state mutation."""
    kind, target_norm = validate_dry_run_target(raw_target)
    clean_at = None
    if at_time is not None and at_time != "":
        ah, am = parse_hhmm(at_time, "at_time")
        clean_at = "%02d:%02d" % (ah, am)
    v = store.active() if v is None else v

    device = None
    if device_id not in (None, "", "-", "default"):
        if not isinstance(device_id, str) or not (_DEV_ID.match(device_id) or _USER_ID.match(device_id)):
            raise KaskadError(tr("rules.dryrun.bad_device"), code=USAGE)
        if _DEV_ID.match(device_id):
            device = model.find_device(st, device_id)
            if device is None:
                raise KaskadError(tr("rules.panel.no_device", id=device_id), code=ERROR, data={"not_found": True})
        else:
            user = model.find_user(st, device_id)
            if user is None:
                raise KaskadError(tr("rules.panel.no_user", id=device_id), code=ERROR, data={"not_found": True})
            u_devs = [d for d in model.devices(st) if d.get("user") == user.get("id")]
            device = u_devs[0] if u_devs else {"id": None, "user": user.get("id"), "rules": user.get("rules")}

    ip_obj = ipaddress.ip_address(target_norm) if kind in ("ip4", "ip6") else None
    rf_org = None
    if kind == "domain":
        try:
            rf_org = rfmark.default().org_of(target_norm)
        except KaskadError:
            rf_org = None

    rf_info = {
        "marked": bool(rf_org),
        "orgs": [rf_org] if rf_org else [],
        "mode": rfgate.mode(st),
        "allowed": rfgate.allowed(st) or (bool(rf_org) and rf_org in covered_rf_orgs(st)),
    }

    # 0. Device explicitly paused/blocked by route
    if device is not None and device.get("id") and model.route_of(st, device).get("via") == "block":
        dest, dns_p = _resolve_destination_and_dns(st, "block", device)
        return {
            "ok": True,
            "target": target_norm,
            "kind": kind,
            "device_id": device.get("id"),
            "matched_rule": {"id": "device_block", "rank": 0, "code": "DEVICE_BLOCK",
                             "name": tr("rules.dryrun.device_blocked")},
            "action": "block",
            "destination": dest,
            "dns_path": dns_p,
            "rf_consent": rf_info,
        }

    # 1. Public DoH / DoT Blocker ([q24])
    if public_doh_on(st):
        doh_hit = False
        if kind == "domain" and _domain_matches(target_norm, set(PUBLIC_DOH_DOMAINS)):
            doh_hit = True
        elif ip_obj is not None and str(ip_obj) in (set(rapply.DOH4) | set(rapply.DOH6)):
            doh_hit = True
        if doh_hit:
            return {
                "ok": True,
                "target": target_norm,
                "kind": kind,
                "device_id": device.get("id") if device else None,
                "matched_rule": {"id": "public_doh", "rank": 0, "code": "DOH_GUARD",
                                 "name": tr("rules.doh.guard_name")},
                "action": "block",
                "destination": tr("rules.priority.act.block"),
                "dns_path": tr("rules.dryrun.dns_doh_guard"),
                "rf_consent": rf_info,
            }

    # 2. Top-Down Priority Rules (first match wins)
    node_ru_ok = rapply.ru_ok(st, v=v)
    dev_ru_ok = rapply.ru_ok(st, v=v, device=device) if (device is not None and device.get("id")) else node_ru_ok
    dev_access = [str(k) for k in (device.get("access") or ())] if isinstance(device, dict) else []
    xray_kinds = set(getattr(model, "XRAY_KINDS", ("socks5", "vless")) + getattr(model, "XRAY_BRIDGED", ("hy2", "tt")))
    is_kernel_only_device = bool(dev_access) and not any(k in xray_kinds for k in dev_access)

    for idx, it in enumerate(stored_priority_items(st), 1):
        if not it["enabled"]:
            continue
        if not is_schedule_active(it.get("schedule"), now_dt=now_dt, at_time=clean_at):
            continue
        if it["who"] != "all" and not _who_matches_device(st, it["who"], device):
            continue
        act = it["action"]
        if act == "direct" and not rfgate.allowed(st):
            continue
        if (it["id"] == "ru" or it["source"] == "geoip:ru") and not dev_ru_ok:
            continue

        det = effective_source_details(st, it["source"], act, v=v)
        matched = False
        if kind == "domain":
            if it["source"] == "builtin:ads" and lists._excluded(target_norm, set(lists.BLOCK_ADS_EXCLUDE)):
                matched = False
            elif det["domains"] and _domain_matches(target_norm, set(det["domains"])):
                matched = True
        elif ip_obj is not None:
            if det.get("is_geoip_ru"):
                matched = _ip_in_ru_kernel(ip_obj, st, v)
            elif ip_obj.version == 4 and det["cidrs4"]:
                matched = _ip_in_cidrs(ip_obj, det["cidrs4"])
            elif ip_obj.version == 6 and det["cidrs6"]:
                matched = _ip_in_cidrs(ip_obj, det["cidrs6"])

        if matched:
            eff_act = act
            if it["id"] == "force" and act == "group:main" and device is not None and device.get("id"):
                via = model.route_of(st, device).get("via") or "pool"
                if via.startswith(("group:", "exit:")):
                    eff_act = via
            kt = resolve_kernel_action_target(st, eff_act)
            reported_act = eff_act
            if kt["pool_loaded"]:
                if is_kernel_only_device:
                    reported_act = kt["effective_action"]
                elif kt["effective_action"] == kt["xray_action"]:
                    reported_act = kt["effective_action"]
            dest, dns_p = _resolve_destination_and_dns(st, reported_act, device)
            code_map = {"ads": "BLOCK_ADS", "torrent": "TORRENT", "force": "FORCE", "ru": "RU_DIRECT"}
            return {
                "ok": True,
                "target": target_norm,
                "kind": kind,
                "device_id": device.get("id") if device else None,
                "matched_rule": {
                    "id": it["id"],
                    "rank": idx,
                    "code": code_map.get(it["id"], "CUSTOM"),
                    "name": _default_rule_title(it, st),
                    "source": it["source"],
                    "schedule": it.get("schedule"),
                },
                "at_time": clean_at,
                "action": reported_act,
                "configured_action": eff_act,
                "destination": dest,
                "dns_path": dns_p,
                "dataplane": {
                    "kernel_l3": kt["effective_action"],
                    "xray": kt["xray_action"],
                    "l3_mode": kt["l3_mode"],
                    "l3_steered": kt["l3_steered"],
                    "consistent": kt["consistent"],
                },
                "rf_consent": rf_info,
            }

    # 3. Fallback: device / default exit route
    fallback_act = "group:main"
    if device is not None and device.get("id"):
        via = model.route_of(st, device).get("via") or "pool"
        if via in ("direct", "block", "all_ru_group") or via.startswith(("group:", "exit:")):
            fallback_act = via
    dest, dns_p = _resolve_destination_and_dns(st, fallback_act, device)
    return {
        "ok": True,
        "target": target_norm,
        "kind": kind,
        "device_id": device.get("id") if device else None,
        "at_time": clean_at,
        "matched_rule": {
            "id": "default_route",
            "rank": None,
            "code": "DEFAULT",
            "name": tr("rules.dryrun.default_route"),
            "source": "route",
        },
        "action": fallback_act,
        "destination": dest,
        "dns_path": dns_p,
        "rf_consent": rf_info,
    }
