"""Per-user traffic, expiration, and concurrent IP limits (/etc/kaskad/limits.json, mode 0600)
plus 90-day flexible statistics & CSV export (Wave 2 · Stream 2C: [q13] + L1/L2).

Per-user fields in ``/etc/kaskad/limits.json``::

    {
      "version": 1,
      "users": {
        "u-1a2b3c4d": {
          "quota_bytes": 107374182400,
          "period": "month",
          "reset_day": 1,
          "offset_bytes": 0,
          "offset_rx": 0,
          "offset_tx": 0,
          "offset_period": 1796083200,
          "offset_until": 1798761600,
          "expires_at": 1811808000,
          "max_ips": 3,
          "ip_action": "pause",
          "note": "Admin note (max 240 chars)",
          "warn80_period": null,
          "exceeded_period": null,
          "expired_notified": null,
          "ip_exceeded_at": null,
          "paused_by": null,
          "updated_at": 1796750000
        }
      }
    }

* ``quota_bytes``: ``None`` or ``0`` means unlimited; positive integer caps rx+tx bytes per period.
* ``period``: ``"month"`` (``reset_day`` 1..28) or ``"week"`` (``reset_day`` 1..7, Monday=1 .. Sunday=7).
* ``offset_bytes``: non-destructive counter reset — zeroes current period usage
  without deleting historical rows in ``metrics.db``.
* ``expires_at``: ``None`` or UTC epoch seconds (with ``extend_expiry`` helper).
* ``max_ips``: ``None`` or ``0`` means unlimited concurrent active client IPs/connections.
* ``note``: admin-only comment sanitized to <= 240 chars (never exposed on public ``/p/<token>``).
"""

import calendar
import contextlib
import csv
import datetime
import hashlib
import io
import ipaddress
import json
import os
import re
import time

from .. import paths, secrets as ksecrets, snapshot, state, tz, util
from ..errors import USAGE, ConflictError, KaskadError
from ..i18n import fmt_bytes, fmt_date, tr
from . import metrics, model, ops, ugroups


class ValidationError(KaskadError):
    code = USAGE

VERSION = 1
PERIODS = ("month", "week")
IP_ACTIONS = ("pause", "warn")
RANGES = ("1d", "7d", "30d", "90d")
NOTE_MAX = 240
MAX_IPS_CAP = 256
HWID_MAX = 32
HWID_WRITE_INTERVAL = 300
QUOTA_MAX = 2 ** 53
LOCK_TIMEOUT = 5.0

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_HWID_ID_RE = re.compile(r"^[0-9a-f]{16,64}$")
_UGROUP_ID_RE = re.compile(r"^ug-[a-z0-9-]{1,24}$")
_TPL_ID_RE = re.compile(r"^t-[a-z0-9-]{1,24}$")
_DEV_ID_RE = re.compile(r"^d-[0-9a-f]{6,12}$")
_UA_CLIENTS = (
    ("happ", "Happ"),
    ("v2raytun", "v2RayTun"),
    ("karing", "Karing"),
    ("hiddify", "Hiddify"),
    ("incy", "Incy"),
    ("v2rayng", "v2rayNG"),
    ("v2rayn", "v2rayN"),
    ("streisand", "Streisand"),
    ("shadowrocket", "Shadowrocket"),
    ("flclash", "FlClash"),
)
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_RU_DATE_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
_ISO_DT_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:Z|([+-]\d{2}):?(\d{2}))?$"
)
_CSV_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def limits_path():
    return paths.P("/etc/kaskad/limits.json")


def sessions_run_path():
    return os.path.join(paths.gw_run_dir(), "sessions.json")


def activity_run_path():
    return os.path.join(paths.gw_run_dir(), "activity.json")


_QUOTA_CACHE = {"sig": None, "val": False}
_IP_CACHE = {"sig": None, "val": False}


def has_active_quotas():
    """Fast mtime-cached check returning True when at least one user in ``limits.json`` has ``quota_bytes > 0``."""
    return _has_limit("quota_bytes", _QUOTA_CACHE)


def has_ip_limits():
    return _has_limit("max_ips", _IP_CACHE)


def _has_limit(field, cache):
    p = limits_path()
    try:
        st_f = os.stat(p)
    except OSError:
        return False
    sig = (p, getattr(st_f, "st_mtime_ns", st_f.st_mtime), st_f.st_size, getattr(st_f, "st_ino", None))
    if cache["sig"] == sig:
        return cache["val"]
    doc = snapshot.read_json(p)
    active = False
    if isinstance(doc, dict):
        for sec_name in ("users", "ugroups", "templates", "devices"):
            sec_map = doc.get(sec_name)
            if not isinstance(sec_map, dict):
                continue
            for rec in sec_map.values():
                if isinstance(rec, dict):
                    q = rec.get(field)
                    if isinstance(q, int) and not isinstance(q, bool) and q > 0:
                        active = True
                        break
            if active:
                break
    cache["sig"] = sig
    cache["val"] = active
    return active


def _row_rx_tx(row):
    if not isinstance(row, (list, tuple)) or len(row) < 4:
        return 0, 0
    rx, tx = row[2], row[3]
    if isinstance(rx, bool) or not isinstance(rx, (int, float)) or rx < 0:
        rx = 0
    if isinstance(tx, bool) or not isinstance(tx, (int, float)) or tx < 0:
        tx = 0
    return int(rx), int(tx)


def open_window_bytes(devs, p_start, now=None, flushed_ts=None):
    """Sum unflushed ``(rx, tx)`` bytes for ``devs`` from the open 5-minute collector accumulator
    (``/run/kaskad/gw/live.json`` ``activity_open`` and/or ``/run/kaskad/gw/activity.json`` ``cur`` + ``wait``)
    whose 5-minute bucket timestamp is ``>= p_start`` and strictly newer than ``flushed_ts`` (``meta.dev_flush``)."""
    from .. import activity as A
    dev_set = set(d for d in (devs or ()) if isinstance(d, str) and d)
    if not dev_set:
        return 0, 0
    now = int(time.time() if now is None else now)
    p_start = int(p_start or 0)

    open_candidates = []
    wait_windows = []

    live_doc = snapshot.read_json(paths.live_json())
    if not isinstance(live_doc, dict):
        live_doc = snapshot.read_json(os.path.join(paths.gw_run_dir(), "live.json"))
    if isinstance(live_doc, dict):
        if flushed_ts is None:
            lf = live_doc.get("activity_ts")
            if isinstance(lf, int) and not isinstance(lf, bool):
                flushed_ts = lf
        ao = live_doc.get("activity_open")
        if isinstance(ao, dict):
            at_l = ao.get("at")
            w_l = ao.get("w")
            cur_l = ao.get("cur")
            if (
                not isinstance(at_l, bool) and isinstance(at_l, (int, float))
                and -60 <= float(now) - float(at_l) <= A.KEEP_FILE_S
                and not isinstance(w_l, bool) and isinstance(w_l, (int, float)) and w_l >= 0
                and isinstance(cur_l, dict)
            ):
                open_candidates.append((float(at_l), 1, (int(w_l) // A.WINDOW) * A.WINDOW, cur_l))

    act_doc = snapshot.read_json(activity_run_path())
    if isinstance(act_doc, dict) and act_doc.get("v") == A.V:
        at_a = act_doc.get("at")
        if not isinstance(at_a, bool) and isinstance(at_a, (int, float)) and -60 <= float(now) - float(at_a) <= A.KEEP_FILE_S:
            b_a = act_doc.get("bucket")
            cur_a = act_doc.get("cur")
            if not isinstance(b_a, bool) and isinstance(b_a, (int, float)) and b_a >= 0 and isinstance(cur_a, dict):
                open_candidates.append((float(at_a), 0, (int(b_a) // A.WINDOW) * A.WINDOW, cur_a))
            raw_wait = act_doc.get("wait")
            if isinstance(raw_wait, list):
                for w in raw_wait:
                    if not isinstance(w, dict):
                        continue
                    wts = w.get("ts")
                    wrows = w.get("rows")
                    if not isinstance(wts, bool) and isinstance(wts, (int, float)) and wts >= 0 and isinstance(wrows, dict):
                        wait_windows.append(((int(wts) // A.WINDOW) * A.WINDOW, wrows))

    rx_open = 0
    tx_open = 0
    chosen_bucket = None
    if open_candidates:
        open_candidates.sort(key=lambda item: (item[0], item[1]))
        _at, _prio, b_ts, cur_rows = open_candidates[-1]
        chosen_bucket = b_ts
        if b_ts >= p_start and (flushed_ts is None or b_ts > flushed_ts):
            for dev in dev_set:
                drx, dtx = _row_rx_tx(cur_rows.get(dev))
                rx_open += drx
                tx_open += dtx

    seen_wait = set()
    for w_ts, w_rows in wait_windows:
        if w_ts in seen_wait or w_ts == chosen_bucket:
            continue
        seen_wait.add(w_ts)
        if w_ts >= p_start and (flushed_ts is None or w_ts > flushed_ts):
            for dev in dev_set:
                drx, dtx = _row_rx_tx(w_rows.get(dev))
                rx_open += drx
                tx_open += dtx

    return rx_open, tx_open


def _period_totals_with_open(devs, p_start, now=None, z=None):
    """Closed ``metrics.db`` period totals plus any unflushed bytes in the open 5-minute accumulator window."""
    totals = metrics.user_period_totals(devs, p_start, now=now, z=z)
    open_rx, open_tx = open_window_bytes(devs, p_start, now=now, flushed_ts=totals.get("dev_flush"))
    rx = int(totals["rx"]) + open_rx
    tx = int(totals["tx"]) + open_tx
    return {
        "db": bool(totals["db"]),  # open bytes are only a lower bound when the DB is unreadable
        "rx": rx,
        "tx": tx,
        "total": rx + tx,
        "open_rx": open_rx,
        "open_tx": open_tx,
    }


@contextlib.contextmanager
def _maybe_locked(timeout=LOCK_TIMEOUT):
    if state.held():
        yield
    else:
        with state.locked(timeout=timeout):
            yield


def empty_store():
    return {"version": VERSION, "users": {}, "ugroups": {}, "templates": {}, "devices": {}}


def default_user_record():
    return {
        "quota_bytes": None,
        "period": "month",
        "reset_day": 1,
        "offset_bytes": 0,
        "offset_rx": 0,
        "offset_tx": 0,
        "offset_period": None,
        "offset_until": None,
        "expires_at": None,
        "max_ips": None,
        "hwid_limit": None,
        "hwids": [],
        "quota_unlimited": False,
        "ips_unlimited": False,
        "retired": {},
        "ip_action": "pause",
        "note": "",
        "warn80_period": None,
        "exceeded_period": None,
        "expired_notified": None,
        "ip_exceeded_at": None,
        "paused_by": None,
        "updated_at": 0,
    }


def default_scope_record():
    return {
        "quota_bytes": None,
        "period": None,
        "reset_day": None,
        "max_ips": None,
        "hwid_limit": None,
        "updated_at": 0,
    }


def default_device_record():
    return {
        "quota_bytes": None,
        "paused_by_limit": False,
        "exceeded_period": None,
        "updated_at": 0,
    }


def sanitize_note(value):
    """Sanitize admin note: strip control chars, collapse internal newlines to spaces, cap at 240 chars."""
    if value is None:
        return ""
    text = _CTRL_RE.sub(" ", str(value)).strip()
    if len(text) > NOTE_MAX:
        text = text[:NOTE_MAX].rstrip()
    return text


def _pos_int(v, cap=QUOTA_MAX):
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return None
    if n <= 0:
        return 0
    return min(n, cap)


def parse_quota_bytes(value):
    """Parse ``quota_bytes``: ``None`` / ``0`` / ``""`` -> ``None`` (unlimited); negative or non-numeric -> error."""
    if value is None or value == "" or value == 0 or value == "0":
        return None
    if isinstance(value, bool):
        raise ValidationError(tr("limits.err.bad_quota"))
    if isinstance(value, (int, float)):
        if value != value or value < 0 or value > QUOTA_MAX:
            raise ValidationError(tr("limits.err.bad_quota"))
        n = int(round(value))
        return n if n > 0 else None
    s = str(value).strip()
    if not s:
        return None
    low = s.lower().replace(",", ".")
    mult = 1
    for suffix, factor in (
        ("tb", 1024 ** 4), ("tib", 1024 ** 4), ("\u0442\u0431", 1024 ** 4),  # i18n: skip — accept RU unit input
        ("gb", 1024 ** 3), ("gib", 1024 ** 3), ("\u0433\u0431", 1024 ** 3),  # i18n: skip — accept RU unit input
        ("mb", 1024 ** 2), ("mib", 1024 ** 2), ("\u043c\u0431", 1024 ** 2),  # i18n: skip — accept RU unit input
        ("kb", 1024), ("kib", 1024), ("\u043a\u0431", 1024),                 # i18n: skip — accept RU unit input
        ("b", 1), ("\u0431", 1),                                             # i18n: skip — accept RU unit input
    ):
        # allow optional "/ month" suffix after unit
        head = low.split("/", 1)[0].strip()
        if head.endswith(suffix):
            num_part = head[:len(head) - len(suffix)].strip()
            try:
                f = float(num_part)
            except ValueError:
                raise ValidationError(tr("limits.err.bad_quota"))
            if f != f or f < 0 or f * factor > QUOTA_MAX:
                raise ValidationError(tr("limits.err.bad_quota"))
            n = int(round(f * factor))
            return n if n > 0 else None
    try:
        n = int(s)
    except ValueError:
        raise ValidationError(tr("limits.err.bad_quota"))
    if n < 0 or n > QUOTA_MAX:
        raise ValidationError(tr("limits.err.bad_quota"))
    return n if n > 0 else None


def parse_expires_at(value, z=None):
    """Parse ``expires_at``: ``None`` / ``0`` / ``""`` -> ``None``; epoch seconds, ``YYYY-MM-DD``,
    ``DD.MM.YYYY`` (end of day 23:59:59 in node timezone ``z``), or ISO-8601 datetime."""
    if value is None or value == "" or value == 0 or value == "0":
        return None
    if isinstance(value, bool):
        raise ValidationError(tr("limits.err.bad_expires"))
    if isinstance(value, (int, float)):
        if value != value or value < 0 or value > 4102444800 * 2:
            raise ValidationError(tr("limits.err.bad_expires"))
        n = int(value)
        return n if n > 0 else None
    s = str(value).strip()
    if not s:
        return None
    if s.isdigit():
        n = int(s)
        if n > 4102444800 * 2:
            raise ValidationError(tr("limits.err.bad_expires"))
        return n if n > 0 else None
    z = z or tz.zone()
    m = _ISO_DATE_RE.match(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            datetime.date(y, mo, d)
        except ValueError:
            raise ValidationError(tr("limits.err.bad_expires"))
        return int(tz.to_utc(y, mo, d, 23, 59, z)) + 59
    m = _RU_DATE_RE.match(s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            datetime.date(y, mo, d)
        except ValueError:
            raise ValidationError(tr("limits.err.bad_expires"))
        return int(tz.to_utc(y, mo, d, 23, 59, z)) + 59
    m = _ISO_DT_RE.match(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm, ss = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
        try:
            dt = datetime.datetime(y, mo, d, hh, mm, ss)
        except ValueError:
            raise ValidationError(tr("limits.err.bad_expires"))
        if s.endswith("Z"):
            return int(calendar.timegm(dt.timetuple()))
        if m.group(7) is not None:
            off_h = int(m.group(7))
            off_m = int(m.group(8) or 0)
            sign = -1 if off_h < 0 else 1
            off_s = sign * (abs(off_h) * 3600 + off_m * 60)
            return int(calendar.timegm(dt.timetuple())) - off_s
        return int(tz.to_utc(y, mo, d, hh, mm, z)) + ss
    raise ValidationError(tr("limits.err.bad_expires"))


def parse_max_ips(value):
    """Parse ``max_ips``: ``None`` / ``0`` / ``""`` -> ``None`` (unlimited); ``1..256`` -> int."""
    if value is None or value == "" or value == 0 or value == "0":
        return None
    if isinstance(value, bool):
        raise ValidationError(tr("limits.err.bad_max_ips", max=MAX_IPS_CAP))
    s = str(value).strip()
    low = s.lower()
    if low.endswith("ip") or low.endswith("ips"):
        s = re.sub(r"\s*ips?$", "", s, flags=re.I).strip()
    if not s:
        return None
    try:
        n = int(s)
    except ValueError:
        raise ValidationError(tr("limits.err.bad_max_ips", max=MAX_IPS_CAP))
    if n < 0 or n > MAX_IPS_CAP:
        raise ValidationError(tr("limits.err.bad_max_ips", max=MAX_IPS_CAP))
    return n if n > 0 else None


def parse_hwid_limit(value):
    """Parse ``hwid_limit``: ``None`` / ``0`` / ``""`` -> ``None`` (unlimited/off); ``1..32`` -> int."""
    if value is None or value == "" or value == 0 or value == "0":
        return None
    if isinstance(value, bool):
        raise ValidationError(tr("limits.err.bad_max_ips", max=HWID_MAX))
    s = str(value).strip()
    if not s:
        return None
    try:
        n = int(s)
    except ValueError:
        raise ValidationError(tr("limits.err.bad_max_ips", max=HWID_MAX))
    if n < 0 or n > HWID_MAX:
        raise ValidationError(tr("limits.err.bad_max_ips", max=HWID_MAX))
    return n if n > 0 else None


def sanitize_hwid(raw_hwid):
    """Sanitize raw ``X-HWID`` / ``X-Device-ID`` header value: strip control/non-ASCII chars, trim whitespace,
    accept ``1..128`` printable ASCII chars, else ``None``. Raw string is never persisted to disk."""
    if raw_hwid is None or isinstance(raw_hwid, bool):
        return None
    clean = "".join(ch for ch in str(raw_hwid) if 32 <= ord(ch) <= 126).strip()
    if not 1 <= len(clean) <= 128:
        return None
    return clean


def hwid_digest(clean_hwid):
    """24-hex SHA-256 prefix identifier of a sanitized HWID."""
    return hashlib.sha256(clean_hwid.encode("ascii")).hexdigest()[:24]


def mask_hwid(clean_hwid, digest=None):
    """Clean 8-char uppercase alphanumeric + ellipsis preview (never stores raw arbitrary header strings)."""
    digest = digest or hwid_digest(clean_hwid)
    alnum = re.sub(r"[^A-Za-z0-9]", "", str(clean_hwid or "")).upper()
    if len(alnum) >= 8:
        return alnum[:4] + "\u2026" + alnum[-3:]
    if len(alnum) >= 3:
        return alnum[:2] + "\u2026" + digest[-5:].upper()
    return digest[:4].upper() + "\u2026" + digest[-3:].upper()


def build_ua_hint(raw_ua):
    """Map raw User-Agent to a safe whitelisted client family (+ optional OS) without storing raw UA text."""
    ua = str(raw_ua or "").lower()
    family = "Client"
    for needle, label in _UA_CLIENTS:
        if needle in ua:
            family = label
            break
    os_label = None
    if any(k in ua for k in ("iphone", "ipad", "ipod", "ios", "cfnetwork", "darwin")):
        os_label = "iOS"
    elif "android" in ua:
        os_label = "Android"
    elif "windows" in ua:
        os_label = "Windows"
    elif "macintosh" in ua or "mac os" in ua:
        os_label = "macOS"
    elif "linux" in ua:
        os_label = "Linux"
    return ("%s \u00b7 %s" % (family, os_label)) if os_label else family


def _normalize_hwid_entry(raw):
    if not isinstance(raw, dict):
        return None
    hid = raw.get("id")
    if not isinstance(hid, str) or not _HWID_ID_RE.match(hid):
        return None
    hint_raw = _CTRL_RE.sub("", str(raw.get("hint") or "Client")).strip()
    hint = hint_raw[:32] if hint_raw else "Client"
    masked_raw = re.sub(r"[^A-Z0-9\u2026]", "", str(raw.get("masked") or "").upper())
    masked = masked_raw[:12] if masked_raw else (hid[:4].upper() + "\u2026" + hid[-3:].upper())
    first_at = _pos_int(raw.get("first_at"), cap=4102444800 * 2) or 0
    last_at = _pos_int(raw.get("last_at"), cap=4102444800 * 2) or first_at
    return {
        "id": hid,
        "hint": hint,
        "masked": masked,
        "first_at": first_at,
        "last_at": last_at,
    }


def _normalize_record(raw):
    rec = default_user_record()
    if not isinstance(raw, dict):
        return rec
    qb = _pos_int(raw.get("quota_bytes"))
    rec["quota_bytes"] = qb if qb and qb > 0 else None
    per = raw.get("period")
    rec["period"] = per if per in PERIODS else "month"
    max_day = 28 if rec["period"] == "month" else 7
    rd = _pos_int(raw.get("reset_day"), cap=max_day)
    rec["reset_day"] = rd if rd and 1 <= rd <= max_day else 1
    rec["quota_unlimited"] = raw.get("quota_unlimited") is True and not rec["quota_bytes"]
    rec["ips_unlimited"] = raw.get("ips_unlimited") is True
    retired = raw.get("retired")
    if isinstance(retired, dict):
        for did, vals in retired.items():
            if (isinstance(did, str) and _DEV_ID_RE.fullmatch(did) and isinstance(vals, list)
                    and len(vals) == 3 and all(type(n) is int and n >= 0 for n in vals)):
                rec["retired"][did] = vals
    rec["offset_bytes"] = max(0, _pos_int(raw.get("offset_bytes")) or 0)
    rec["offset_rx"] = max(0, _pos_int(raw.get("offset_rx")) or 0)
    rec["offset_tx"] = max(0, _pos_int(raw.get("offset_tx")) or 0)
    op = _pos_int(raw.get("offset_period"))
    rec["offset_period"] = op if op and op > 0 else None
    rec["offset_until"] = _pos_int(raw.get("offset_until")) or None
    exp = _pos_int(raw.get("expires_at"), cap=4102444800 * 2)
    rec["expires_at"] = exp if exp and exp > 0 else None
    mips = _pos_int(raw.get("max_ips"), cap=MAX_IPS_CAP)
    rec["max_ips"] = mips if mips and mips > 0 else None
    hlim = _pos_int(raw.get("hwid_limit"), cap=HWID_MAX)
    rec["hwid_limit"] = hlim if hlim and hlim > 0 else None
    hwids = []
    seen_hw = set()
    if isinstance(raw.get("hwids"), list):
        for item in raw["hwids"]:
            norm_hw = _normalize_hwid_entry(item)
            if norm_hw is not None and norm_hw["id"] not in seen_hw:
                seen_hw.add(norm_hw["id"])
                hwids.append(norm_hw)
                if len(hwids) >= HWID_MAX:
                    break
    rec["hwids"] = hwids
    act = raw.get("ip_action")
    rec["ip_action"] = act if act in IP_ACTIONS else "pause"
    rec["note"] = sanitize_note(raw.get("note"))
    for key in ("warn80_period", "exceeded_period", "expired_notified", "ip_exceeded_at", "updated_at"):
        v = _pos_int(raw.get(key), cap=4102444800 * 2)
        rec[key] = v if v and v > 0 else (0 if key == "updated_at" else None)
    pb = raw.get("paused_by")
    rec["paused_by"] = pb if pb in ("quota", "expired", "max_ips") else None
    return rec


def _normalize_scope_record(raw):
    rec = default_scope_record()
    if not isinstance(raw, dict):
        return rec
    qb = _pos_int(raw.get("quota_bytes"))
    rec["quota_bytes"] = qb if qb and qb > 0 else None
    per = raw.get("period")
    rec["period"] = per if per in PERIODS else None
    max_day = 28 if (rec["period"] or "month") == "month" else 7
    rd = _pos_int(raw.get("reset_day"), cap=max_day)
    rec["reset_day"] = rd if rd and 1 <= rd <= max_day else None
    mips = _pos_int(raw.get("max_ips"), cap=MAX_IPS_CAP)
    rec["max_ips"] = mips if mips and mips > 0 else None
    hlim = _pos_int(raw.get("hwid_limit"), cap=HWID_MAX)
    rec["hwid_limit"] = hlim if hlim and hlim > 0 else None
    upd = _pos_int(raw.get("updated_at"), cap=4102444800 * 2)
    rec["updated_at"] = upd if upd and upd > 0 else 0
    return rec


def _normalize_device_record(raw):
    rec = default_device_record()
    if not isinstance(raw, dict):
        return rec
    qb = _pos_int(raw.get("quota_bytes"))
    rec["quota_bytes"] = qb if qb and qb > 0 else None
    rec["paused_by_limit"] = bool(raw.get("paused_by_limit") is True)
    ep = _pos_int(raw.get("exceeded_period"), cap=4102444800 * 2)
    rec["exceeded_period"] = ep if ep and ep > 0 else None
    upd = _pos_int(raw.get("updated_at"), cap=4102444800 * 2)
    rec["updated_at"] = upd if upd and upd > 0 else 0
    return rec


def _alive_ids(st):
    has_gw = isinstance(st, dict) and isinstance(st.get("gateway"), dict)
    uids = set(x.get("id") for x in model.users(st) if x.get("id")) if isinstance(st, dict) else set()
    dids = set(d.get("id") for d in model.devices(st) if d.get("id")) if isinstance(st, dict) else set()
    if has_gw:
        return uids, dids
    return (uids or None), (dids or None)


def _parse_store_doc(doc):
    if not isinstance(doc, dict):
        return empty_store()
    out = empty_store()
    users = doc.get("users")
    if isinstance(users, dict):
        for uid, raw in users.items():
            if isinstance(uid, str) and re.match(r"^u-[0-9a-f]{8}$", uid):
                out["users"][uid] = _normalize_record(raw)
    ug_map = doc.get("ugroups")
    if isinstance(ug_map, dict):
        for gid, raw in ug_map.items():
            if isinstance(gid, str) and _UGROUP_ID_RE.match(gid):
                out["ugroups"][gid] = _normalize_scope_record(raw)
    tpl_map = doc.get("templates")
    if isinstance(tpl_map, dict):
        for tid, raw in tpl_map.items():
            if isinstance(tid, str) and _TPL_ID_RE.match(tid):
                out["templates"][tid] = _normalize_scope_record(raw)
    dev_map = doc.get("devices")
    if isinstance(dev_map, dict):
        for did, raw in dev_map.items():
            if isinstance(did, str) and _DEV_ID_RE.match(did):
                out["devices"][did] = _normalize_device_record(raw)
    return out


def load_store():
    """Read ``/etc/kaskad/limits.json`` cleanly (missing or broken file -> empty normalized store)."""
    return _parse_store_doc(snapshot.read_json(limits_path()))


def _load_store_direct():
    raw = util.read_text(limits_path())
    if not raw:
        return empty_store()
    try:
        doc = json.loads(raw)
    except ValueError:
        return empty_store()
    return _parse_store_doc(doc)


def _save_store_direct(store, alive_uids=None, alive_dids=None):
    path = limits_path()
    util.ensure_dir(os.path.dirname(path), 0o700)
    users = {}
    for uid, rec in sorted((store.get("users") or {}).items()):
        if not isinstance(uid, str) or not re.match(r"^u-[0-9a-f]{8}$", uid):
            continue
        if alive_uids is not None and uid not in alive_uids:
            continue
        users[uid] = _normalize_record(rec)
    ug_out = {}
    for gid, rec in sorted((store.get("ugroups") or {}).items()):
        if isinstance(gid, str) and _UGROUP_ID_RE.match(gid):
            ug_out[gid] = _normalize_scope_record(rec)
    tpl_out = {}
    for tid, rec in sorted((store.get("templates") or {}).items()):
        if isinstance(tid, str) and _TPL_ID_RE.match(tid):
            tpl_out[tid] = _normalize_scope_record(rec)
    dev_out = {}
    for did, rec in sorted((store.get("devices") or {}).items()):
        if not isinstance(did, str) or not _DEV_ID_RE.match(did):
            continue
        if alive_dids is not None and did not in alive_dids:
            continue
        dev_out[did] = _normalize_device_record(rec)
    payload = {"version": VERSION, "users": users}
    if ug_out:
        payload["ugroups"] = ug_out
    if tpl_out:
        payload["templates"] = tpl_out
    if dev_out:
        payload["devices"] = dev_out
    util.atomic_write(path, util.json_text(payload), 0o600)
    snapshot.bump()


def period_bounds(period="month", reset_day=1, now=None, z=None):
    """Return ``(period_start_ts, period_end_ts)`` in UTC seconds for ``now`` in node timezone ``z``."""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    lt = tz.local(now, z)
    today = datetime.date(lt.tm_year, lt.tm_mon, lt.tm_mday)
    if period == "week":
        rday = max(1, min(7, int(reset_day or 1)))
        wday = today.isoweekday()  # 1 (Mon) .. 7 (Sun)
        days_back = (wday - rday) % 7
        start_d = today - datetime.timedelta(days=days_back)
        end_d = start_d + datetime.timedelta(days=7)
        return (int(tz.to_utc(start_d.year, start_d.month, start_d.day, 0, 0, z)),
                int(tz.to_utc(end_d.year, end_d.month, end_d.day, 0, 0, z)))
    rday = max(1, min(28, int(reset_day or 1)))
    if today.day >= rday:
        sy, sm = today.year, today.month
        ey, em = (sy + 1, 1) if sm == 12 else (sy, sm + 1)
    else:
        ey, em = today.year, today.month
        sy, sm = (ey - 1, 12) if em == 1 else (ey, em - 1)
    return (int(tz.to_utc(sy, sm, rday, 0, 0, z)),
            int(tz.to_utc(ey, em, rday, 0, 0, z)))


def _read_sessions():
    doc = snapshot.read_json(sessions_run_path())
    if isinstance(doc, dict) and isinstance(doc.get("sessions"), list):
        return doc["sessions"]
    return None


def ip_limited_devices(st=None):
    """Only query endpoint metadata when a user has an effective IP limit."""
    if not has_ip_limits():
        return set()
    if st is None:
        st = snapshot.read_json(paths.state()) or {}
    store = load_store()
    users = {u["id"] for u in model.users(st) if u.get("id") and _effective_user_record(st, store, u)["max_ips"]}
    return {d["id"] for d in model.devices(st) if d.get("id") and d.get("user") in users and d.get("enabled", True)}


def needs_xray_online(st):
    """Avoid an Xray policy change for a limit scoped to a tunnel-only account."""
    limited = ip_limited_devices(st)
    if not limited:
        return False
    kinds = set(model.enabled_kinds(st)).intersection(model.XRAY_KINDS)
    return any(d.get("id") in limited and kinds.intersection(d.get("access") or ()) for d in model.devices(st))


def _client_ip(value):
    """Accept literal peer addresses, including [v6]:port, v4:port and Xray's [v6]."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith("["):
        host, sep, tail = value[1:].partition("]")
        if not sep or (tail and not re.fullmatch(r":\d{1,5}", tail)):
            return None
        value = host
    elif value.count(":") == 1:
        value, port = value.rsplit(":", 1)
        if not port.isdigit():
            return None
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return None
    addr = getattr(addr, "ipv4_mapped", None) or addr
    if addr.is_loopback or addr.is_unspecified or addr.is_multicast or "%" in value:
        return None
    return str(addr)


def session_ips(session):
    """Never substitute a tunnel address (ip/addr) or a device ID for an unknown peer."""
    values = session.get("remote_ips")
    values = list(values) if isinstance(values, (list, tuple)) else []
    values.extend(session.get(k) for k in ("remote", "client_ip", "endpoint"))
    return sorted({ip for ip in map(_client_ip, values) if ip})


def active_ips_by_user(st, sessions=None):
    """Distinct observed peer addresses per user across devices and protocols."""
    alive_uids = {u.get("id") for u in model.users(st) if u.get("id")}
    dev_to_user = {d["id"]: d["user"] for d in model.devices(st) if d.get("id") and
                   d.get("user") in alive_uids and d.get("enabled", True) is not False}
    if sessions is None:
        sessions = _read_sessions()
    if not isinstance(sessions, list):
        live_doc = snapshot.read_json(paths.live_json())
        devs = live_doc.get("devices") if isinstance(live_doc, dict) else None
        sessions = [dict(info, device=did) for did, info in devs.items()
                    if isinstance(info, dict) and info.get("online")] if isinstance(devs, dict) else []
    by_user = {}
    for session in sessions:
        if not isinstance(session, dict):
            continue
        did = session.get("device")
        uid = dev_to_user.get(did) if did else session.get("user")
        if uid in alive_uids:
            ips = session_ips(session)
            if ips:
                by_user.setdefault(uid, set()).update(ips)
    return {uid: sorted(ips) for uid, ips in by_user.items()}


def _period_offset(rec, p_start):
    if rec.get("offset_period") not in (None, p_start):
        return 0
    return max(0, int(rec.get("offset_bytes") or 0))


def _retired_period(rec, p_start, now):
    # A temporary unlimited override can hide an inherited week and expose the
    # default month. Retain bytes for the reset's actual window until it expires.
    start = rec.get("offset_period")
    if not rec["quota_bytes"] and rec["offset_bytes"] and start and start <= now < (rec.get("offset_until") or 0):
        return start
    return p_start


def _usage_from_rec(rec, raw_rx, raw_tx, p_start):
    raw_rx = max(0, int(raw_rx or 0))
    raw_tx = max(0, int(raw_tx or 0))
    # A removed device no longer appears in the activity tables. Only its current-period
    # byte totals are retained. A failed device deletion never adds a second charge.
    for start, rx, tx in rec.get("retired", {}).values():
        if start == p_start:
            raw_rx += rx
            raw_tx += tx
    raw_total = raw_rx + raw_tx
    eff_off = _period_offset(rec, p_start)
    used_total = max(0, raw_total - eff_off)
    if eff_off <= 0 or raw_total <= 0:
        used_rx, used_tx = raw_rx, raw_tx
    else:
        off_rx = int(rec.get("offset_rx") or 0)
        off_tx = int(rec.get("offset_tx") or 0)
        if off_rx + off_tx == eff_off:
            used_rx = max(0, raw_rx - off_rx)
            used_tx = max(0, raw_tx - off_tx)
            # adjust if rx/tx ratio shifted after clamp
            if used_rx + used_tx != used_total:
                used_rx = min(used_total, used_rx)
                used_tx = max(0, used_total - used_rx)
        else:
            share_rx = int(round(used_total * (float(raw_rx) / float(raw_total))))
            used_rx = max(0, min(used_total, share_rx))
            used_tx = max(0, used_total - used_rx)
    quota = rec.get("quota_bytes")
    if quota and quota > 0:
        rem = max(0, quota - used_total)
        pct = round(min(999.9, 100.0 * float(used_total) / float(quota)), 1)
    else:
        rem = None
        pct = None
    return {
        "raw_rx": raw_rx,
        "raw_tx": raw_tx,
        "raw_bytes": raw_total,
        "offset_bytes": eff_off,
        "used_rx": used_rx,
        "used_tx": used_tx,
        "used_bytes": used_total,
        "remaining_bytes": rem,
        "pct": pct,
    }


def _format_iso_date(ts, z=None):
    if not ts:
        return None
    lt = tz.local(int(ts), z or tz.zone())
    return "%04d-%02d-%02d" % (lt.tm_year, lt.tm_mon, lt.tm_mday)


def _tpl_ids_of_obj(obj):
    if not isinstance(obj, dict):
        return []
    out = []
    for k in ("template", "tpl"):
        direct = obj.get(k)
        if isinstance(direct, str) and _TPL_ID_RE.match(direct) and direct not in out:
            out.append(direct)
    cfg_doc = obj.get("cfg")
    if isinstance(cfg_doc, dict):
        for sec in cfg_doc.values():
            if isinstance(sec, dict):
                tid = sec.get("tpl")
                if isinstance(tid, str) and _TPL_ID_RE.match(tid) and tid not in out:
                    out.append(tid)
    return out


def _ugroup_of_user_any(st, uid):
    if not isinstance(st, dict):
        return None
    grp = ugroups.group_of_user(st, uid)
    if grp is not None:
        return grp
    raw_ug = ((st.get("gateway") or {}).get("ugroups") if isinstance(st.get("gateway"), dict) else None)
    if isinstance(raw_ug, list):
        for g in raw_ug:
            if isinstance(g, dict) and isinstance(g.get("id"), str) and _UGROUP_ID_RE.match(g["id"]):
                if uid in (g.get("users") or ()):
                    return g
    return None


def _effective_user_record(st, store, u):
    """Resolve user limits with ``template -> ugroup -> user`` inheritance while keeping user runtime fields."""
    uid = u["id"]
    raw_user = (store.get("users") or {}).get(uid)
    u_rec = _normalize_record(raw_user)
    eff = dict(u_rec)

    grp = _ugroup_of_user_any(st, uid)
    gid = grp["id"] if isinstance(grp, dict) and grp.get("id") else None
    if gid is None and isinstance(u.get("ugroup"), str) and _UGROUP_ID_RE.match(u["ugroup"]):
        gid = u["ugroup"]

    # A pause does not unlink the template. Otherwise enforcing a device quota
    # changes the owner's limits and can reopen the other devices on the next tick.
    dev_objs = model.devices(st, user=uid)
    tpl_ids = []
    for d in dev_objs:
        for tid in _tpl_ids_of_obj(d):
            if tid not in tpl_ids:
                tpl_ids.append(tid)
    for tid in _tpl_ids_of_obj(grp) + _tpl_ids_of_obj(u):
        if tid not in tpl_ids:
            tpl_ids.append(tid)

    inh_quota, inh_period, inh_rday = None, None, None
    inh_mips, inh_hwid = None, None
    src = {"quota_bytes": None, "max_ips": None, "hwid_limit": None}

    tpl_store = store.get("templates") or {}
    for tid in tpl_ids:
        if tid not in tpl_store:
            continue
        t_rec = _normalize_scope_record(tpl_store.get(tid))
        if t_rec["quota_bytes"] is not None:
            inh_quota = t_rec["quota_bytes"]
            src["quota_bytes"] = "template"
        if t_rec["period"] in PERIODS:
            inh_period = t_rec["period"]
        if t_rec["reset_day"] is not None:
            inh_rday = t_rec["reset_day"]
        if t_rec["max_ips"] is not None:
            inh_mips = t_rec["max_ips"]
            src["max_ips"] = "template"
        if t_rec["hwid_limit"] is not None:
            inh_hwid = t_rec["hwid_limit"]
            src["hwid_limit"] = "template"

    ug_store = store.get("ugroups") or {}
    if gid and gid in ug_store:
        g_rec = _normalize_scope_record(ug_store.get(gid))
        if g_rec["quota_bytes"] is not None:
            inh_quota = g_rec["quota_bytes"]
            src["quota_bytes"] = "ugroup"
        if g_rec["period"] in PERIODS:
            inh_period = g_rec["period"]
        if g_rec["reset_day"] is not None:
            inh_rday = g_rec["reset_day"]
        if g_rec["max_ips"] is not None:
            inh_mips = g_rec["max_ips"]
            src["max_ips"] = "ugroup"
        if g_rec["hwid_limit"] is not None:
            inh_hwid = g_rec["hwid_limit"]
            src["hwid_limit"] = "ugroup"

    eff["quota_default"] = inh_quota
    eff["ips_default"] = inh_mips
    if eff["quota_bytes"] is not None or eff["quota_unlimited"]:
        src["quota_bytes"] = None
    elif inh_quota is not None:
        eff["quota_bytes"] = inh_quota
        if inh_period in PERIODS:
            eff["period"] = inh_period
        max_day = 28 if eff["period"] == "month" else 7
        if inh_rday is not None and 1 <= inh_rday <= max_day:
            eff["reset_day"] = inh_rday
        elif eff["reset_day"] > max_day:
            eff["reset_day"] = 1

    if eff["max_ips"] is not None or eff["ips_unlimited"]:
        src["max_ips"] = None
    elif inh_mips is not None:
        eff["max_ips"] = inh_mips

    # Let the editor show exactly what clearing an override will restore.
    eff["hwid_default"] = inh_hwid
    eff["hwid_default_source"] = src["hwid_limit"]
    if eff["hwid_limit"] is not None:
        src["hwid_limit"] = None
    elif inh_hwid is not None:
        eff["hwid_limit"] = inh_hwid

    active_sources = [s for s in (src["quota_bytes"], src["max_ips"], src["hwid_limit"]) if s]
    if "ugroup" in active_sources:
        inherited_from = "ugroup"
    elif "template" in active_sources:
        inherited_from = "template"
    else:
        inherited_from = None

    eff["inherited_from"] = inherited_from
    eff["inherited_fields"] = dict((k, v) for k, v in src.items() if v is not None)
    eff["ugroup_id"] = gid
    eff["template_ids"] = tpl_ids
    active = {d.get("id") for d in dev_objs}
    eff["retired"] = {k: v for k, v in eff["retired"].items() if k not in active}
    return eff


def _access_ver(rec):
    """Only editable values and inheritance matter. Counter updates and HWID binds are independent."""
    from . import policy_ops
    fields = ("quota_bytes", "period", "reset_day", "expires_at", "max_ips", "note",
              "quota_default", "ips_default", "quota_unlimited", "ips_unlimited")
    values = {k: rec.get(k) for k in fields}
    values["sources"] = {k: rec["inherited_fields"].get(k) for k in ("quota_bytes", "max_ips")}
    return policy_ops.ver_of(values)


def quota_periods(st, now=None, z=None):
    """Minimal device set whose bytes are needed when history is disabled or wiped."""
    store = load_store()
    out = {}
    for u in model.users(st):
        eff = _effective_user_record(st, store, u)
        period = period_bounds(eff["period"], eff["reset_day"], now=now, z=z)
        for d in model.devices(st, user=u["id"]):
            if eff["quota_bytes"] or store["devices"].get(d["id"], {}).get("quota_bytes"):
                out[d["id"]] = period
    return out


def retire_device(st, device, now=None, z=None):
    """Called under the state lock before deleting a device. Repeated attempts replace the same total."""
    u = model.find_user(st, device.get("user"))
    if not u:
        return
    store = _load_store_direct()
    eff = _effective_user_record(st, store, u)
    now = int(time.time() if now is None else now)
    start, _ = period_bounds(eff["period"], eff["reset_day"], now=now, z=z)
    start = _retired_period(eff, start, now)
    # A reset still subtracts this device's bytes while the quota is temporarily
    # unlimited. Keep the matching raw totals until the same period ends.
    if not eff["quota_bytes"] and not _period_offset(eff, start):
        return
    totals = _period_totals_with_open([device["id"]], start, now=now, z=z)
    if not totals["db"] and os.path.isfile(paths.metrics_db()):
        raise ConflictError(tr("limits.err.no_metrics"))
    rec = store["users"].setdefault(u["id"], default_user_record())
    rec["retired"] = {k: v for k, v in eff["retired"].items() if v[0] == start}
    rec["retired"][device["id"]] = [start, totals["rx"], totals["tx"]]
    _save_store_direct(store)


def _device_quota_summary(st, store, dev_objs, p_start, now, z):
    dev_store = store.get("devices") or {}
    if not dev_store or not dev_objs:
        return {}
    out = {}
    for d in dev_objs:
        did = d.get("id")
        if not did or did not in dev_store:
            continue
        d_rec = _normalize_device_record(dev_store.get(did))
        dq = d_rec["quota_bytes"]
        if not dq:
            continue
        dtot = _period_totals_with_open([did], p_start, now=now, z=z)
        used = max(0, int(dtot["total"]))
        rem = max(0, dq - used)
        pct = round(min(999.9, 100.0 * float(used) / float(dq)), 1)
        out[did] = {
            "quota_bytes": dq,
            "used_bytes": used,
            "used_rx": int(dtot["rx"]),
            "used_tx": int(dtot["tx"]),
            "remaining_bytes": rem,
            "pct": pct,
            "exceeded": bool(used >= dq),
            "paused_by_limit": bool(d_rec["paused_by_limit"]),
        }
    return out


def user_status(uid, st=None, store=None, sessions=None, now=None, z=None, ip_map=None):
    """Compute live limits & usage document for one user ``uid`` (raises ``model.NotFound`` if unknown)."""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    st = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    u = model.get_user(st, uid)
    real_uid = u["id"]
    store = store if isinstance(store, dict) else load_store()
    rec = _effective_user_record(st, store, u)
    p_start, p_end = period_bounds(rec["period"], rec["reset_day"], now=now, z=z)
    dev_objs = [d for d in model.devices(st, user=real_uid) if d.get("id")]
    devs = [d["id"] for d in dev_objs]
    totals = _period_totals_with_open(devs, p_start, now=now, z=z)
    usage = _usage_from_rec(rec, totals["rx"], totals["tx"], p_start)
    if ip_map is None:
        ip_map = active_ips_by_user(st, sessions=sessions)
    ips = ip_map.get(real_uid, [])
    exp = rec["expires_at"]
    expired = bool(exp and now >= exp)
    days_left = None
    if exp:
        days_left = max(0, int((exp - now + 86399) // 86400)) if exp > now else 0
    max_ips = rec["max_ips"]
    ip_exceeded = bool(max_ips and len(ips) > max_ips)
    quota = rec["quota_bytes"]
    quota_exceeded = bool(quota and usage["used_bytes"] >= quota)
    quota_warn80 = bool(quota and not quota_exceeded and usage["used_bytes"] >= int(quota * 0.8))
    dev_limits = _device_quota_summary(st, store, dev_objs, p_start, now, z)
    return {
        "user": {
            "id": real_uid,
            "name": str(u.get("name") or ""),
            "enabled": u.get("enabled", True) is not False,
            "devices": len(devs),
        },
        "quota_bytes": quota,
        "period": rec["period"],
        "reset_day": rec["reset_day"],
        "period_start": p_start,
        "period_end": p_end,
        "offset_bytes": usage["offset_bytes"],
        "raw_bytes": usage["raw_bytes"],
        "used_bytes": usage["used_bytes"],
        "used_rx": usage["used_rx"],
        "used_tx": usage["used_tx"],
        "remaining_bytes": usage["remaining_bytes"],
        "pct": usage["pct"],
        "expires_at": exp,
        "expires_date": _format_iso_date(exp, z=z),
        "days_left": days_left,
        "expired": expired,
        "max_ips": max_ips,
        "hwid_limit": rec["hwid_limit"],
        "hwids": list(rec["hwids"]),
        "hwid_bound": len(rec["hwids"]),
        "hwid_default": rec["hwid_default"],
        "hwid_default_source": rec["hwid_default_source"],
        "access_ver": _access_ver(rec),
        "quota_default": rec["quota_default"],
        "ips_default": rec["ips_default"],
        "quota_unlimited": rec["quota_unlimited"],
        "ips_unlimited": rec["ips_unlimited"],
        "ugroup_id": rec["ugroup_id"],
        "template_ids": rec["template_ids"],
        "inherited_from": rec["inherited_from"],
        "inherited_fields": rec["inherited_fields"],
        "device_limits": dev_limits,
        "ip_action": rec["ip_action"],
        "active_ips": len(ips),
        "active_ip_list": ips,
        "ip_exceeded": ip_exceeded,
        "quota_warn80": quota_warn80,
        "quota_exceeded": quota_exceeded,
        "note": rec["note"],
        "paused_by": rec["paused_by"],
        "metrics_db": totals["db"],
    }


def get_user_limits(uid, st=None, store=None, sessions=None, now=None, z=None, ip_map=None):
    """Alias for ``user_status`` returning effective limits (including ``template -> ugroup -> user`` inheritance)."""
    return user_status(uid, st=st, store=store, sessions=sessions, now=now, z=z, ip_map=ip_map)


def all_statuses(st=None, sessions=None, now=None, z=None):
    """Return list of ``user_status`` documents for all users in ``state.json``."""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    st = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    store = load_store()
    ip_map = active_ips_by_user(st, sessions=sessions)
    return [user_status(u["id"], st=st, store=store, now=now, z=z, ip_map=ip_map)
            for u in model.users(st) if u.get("id")]


def list_limits(st=None, sessions=None, now=None, z=None):
    """Alias for ``all_statuses`` returning effective limit documents for all users."""
    return all_statuses(st=st, sessions=sessions, now=now, z=z)


def _commit_user_change(st, store, u, cur, now, z, runner, resume):
    """Resolve all effective restrictions under the same lock. Keep the marker until apply succeeds."""
    uid = u["id"]
    previous = cur["paused_by"]
    store["users"][uid] = cur
    cur["updated_at"] = now
    alive_u, alive_d = _alive_ids(st)
    should_resume = False
    if previous and u.get("enabled", True) is False:
        doc = user_status(uid, st=st, store=store, now=now, z=z)
        if doc["expired"]:
            cur["paused_by"] = "expired"
        elif doc["quota_exceeded"] or (doc["quota_bytes"] and not doc["metrics_db"]
                                      and (os.path.isfile(paths.metrics_db()) or previous == "quota")):
            cur["paused_by"] = "quota"
        elif doc["ip_exceeded"] and doc["ip_action"] == "pause":
            cur["paused_by"] = "max_ips"
        elif resume:
            should_resume = True
        else:
            cur["paused_by"] = None
    _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
    if should_resume:
        _set_user_enabled(uid, True, runner=runner)
        cur["paused_by"] = None
        _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
        st = state.load()
    out = user_status(uid, st=st, store=store, now=now, z=z)
    out["resumed"] = should_resume
    return out


def set_user_limits(ref, payload, now=None, z=None, runner=None):
    """Validate and update limits for user ``ref`` under the state lock. Preserves ``offset_*`` and alert stamps
    unless period/threshold changes invalidate them. Re-enables the user in ``state.json`` and the live dataplane
    when an active ``paused_by`` limit reason is cleared (quota raised/disabled, expiry extended/cleared, or
    ``max_ips`` raised/disabled)."""
    if not isinstance(payload, dict):
        payload = {}
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    with _maybe_locked():
        st = state.load()
        u = model.get_user(st, ref)
        uid = u["id"]
        store = _load_store_direct()
        cur = _normalize_record(store["users"].get(uid))
        if payload.get("access_ver") is not None:
            from . import policy_ops
            policy_ops.check_ver(_access_ver(_effective_user_record(st, store, u)), payload["access_ver"])

        if "period" in payload and payload["period"] is not None:
            per = str(payload["period"]).strip().lower()
            if per not in PERIODS:
                raise ValidationError(tr("limits.err.bad_period"))
            cur["period"] = per

        max_day = 28 if cur["period"] == "month" else 7
        if "reset_day" in payload and payload["reset_day"] is not None and payload["reset_day"] != "":
            try:
                rd = int(payload["reset_day"])
            except (TypeError, ValueError):
                raise ValidationError(tr("limits.err.bad_reset_day", max=max_day))
            if isinstance(payload["reset_day"], bool) or not 1 <= rd <= max_day:
                raise ValidationError(tr("limits.err.bad_reset_day", max=max_day))
            cur["reset_day"] = rd
        elif cur["reset_day"] > max_day:
            cur["reset_day"] = 1

        if "quota_bytes" in payload or "quota_gb" in payload:
            if "quota_bytes" in payload:
                new_q = parse_quota_bytes(payload["quota_bytes"])
            else:
                gb = payload["quota_gb"]
                new_q = None if gb in (None, "", 0, "0") else parse_quota_bytes("%s GB" % gb)
            unlimited = new_q is None and payload.get("quota_unlimited") is True
            if new_q != cur["quota_bytes"] or unlimited != cur["quota_unlimited"]:
                cur["exceeded_period"] = cur["warn80_period"] = None
            cur["quota_bytes"] = new_q
            cur["quota_unlimited"] = unlimited

        if "offset_bytes" in payload:
            off = parse_quota_bytes(payload["offset_bytes"]) or 0
            store["users"][uid] = cur
            eff = _effective_user_record(st, store, u)
            p_start, p_end = period_bounds(eff["period"], eff["reset_day"], now=now, z=z)
            cur["offset_bytes"] = off
            cur["offset_rx"] = 0
            cur["offset_tx"] = 0
            cur["offset_period"] = p_start
            cur["offset_until"] = p_end

        if "expires_at" in payload:
            new_exp = parse_expires_at(payload["expires_at"], z=z)
            if new_exp != cur["expires_at"]:
                cur["expires_at"] = new_exp
                if new_exp is None or new_exp > now:
                    cur["expired_notified"] = None

        if "max_ips" in payload:
            new_mips = parse_max_ips(payload["max_ips"])
            unlimited = new_mips is None and payload.get("ips_unlimited") is True
            if new_mips != cur["max_ips"] or unlimited != cur["ips_unlimited"]:
                cur["ip_exceeded_at"] = None
            cur["max_ips"] = new_mips
            cur["ips_unlimited"] = unlimited

        if "hwid_limit" in payload:
            cur["hwid_limit"] = parse_hwid_limit(payload["hwid_limit"])

        if payload.get("reset_hwids") is True:
            cur["hwids"] = []

        if "ip_action" in payload and payload["ip_action"] is not None:
            act = str(payload["ip_action"]).strip().lower()
            if act not in IP_ACTIONS:
                raise ValidationError(tr("limits.err.bad_ip_action"))
            cur["ip_action"] = act

        if "note" in payload:
            cur["note"] = sanitize_note(payload["note"])

        return _commit_user_change(st, store, u, cur, now, z, runner, True)


def reset_quota(ref, now=None, z=None, resume=False, runner=None):
    """Reset the current period's traffic counter for user ``ref`` by setting ``offset_bytes`` to the current
    raw ``metrics.db`` period total — never deletes ``metrics.db`` history!"""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    with _maybe_locked():
        st = state.load()
        u = model.get_user(st, ref)
        uid = u["id"]
        store = _load_store_direct()
        cur = _normalize_record(store["users"].get(uid))
        eff = _effective_user_record(st, store, u)
        p_start, p_end = period_bounds(eff["period"], eff["reset_day"], now=now, z=z)
        devs = [d["id"] for d in model.devices(st, user=uid) if d.get("id")]
        totals = _period_totals_with_open(devs, p_start, now=now, z=z)
        if not totals["db"] and (os.path.isfile(paths.metrics_db()) or cur["paused_by"] == "quota"):
            raise ConflictError(tr("limits.err.no_metrics"))
        raw = _usage_from_rec(eff, totals["rx"], totals["tx"], p_start)
        cur["offset_bytes"] = raw["raw_bytes"]
        cur["offset_rx"] = raw["raw_rx"]
        cur["offset_tx"] = raw["raw_tx"]
        cur["offset_period"] = p_start
        cur["offset_until"] = p_end
        cur["warn80_period"] = None
        cur["exceeded_period"] = None
        return _commit_user_change(st, store, u, cur, now, z, runner, resume)


def extend_expiry(ref, days=30, now=None, z=None, resume=False, runner=None, require_existing=False):
    """Extend ``expires_at`` by ``days`` from ``max(now, current_expires_at)``."""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise ValidationError(tr("limits.err.bad_expires"))
    if isinstance(days, bool) or not 1 <= days <= 3650:
        raise ValidationError(tr("limits.err.bad_expires"))
    with _maybe_locked():
        st = state.load()
        u = model.get_user(st, ref)
        uid = u["id"]
        store = _load_store_direct()
        cur = _normalize_record(store["users"].get(uid))
        # An old Telegram button may outlive the expiry it was issued for.
        if require_existing and not cur["expires_at"]:
            raise ConflictError(tr("bot.mon.limit.no_expiry"))
        base_ts = max(now, int(cur["expires_at"] or 0))
        cur["expires_at"] = base_ts + days * 86400
        cur["expired_notified"] = None
        return _commit_user_change(st, store, u, cur, now, z, runner, resume)


def check_and_bind_hwid(uid, raw_hwid, raw_ua="", dev_id=None, now=None, st=None):
    """Check and bind client ``X-HWID`` / ``X-Device-ID`` for ``uid`` (and optional ``dev_id``).
    - When effective ``hwid_limit`` is ``None`` or ``0``: always allowed, no blocking write.
    - When effective ``hwid_limit > 0``:
      * matching bound HWID -> updates ``last_at`` (disk rewrite rate-limited to ``HWID_WRITE_INTERVAL`` s), allowed;
      * new HWID and ``len(hwids) < hwid_limit`` -> binds SHA-256 digest + safe masked preview + UA family, saves 0600;
      * new HWID and ``len(hwids) >= hwid_limit`` (or missing HWID when ``len(hwids) >= hwid_limit``) -> rejected."""
    now = int(time.time() if now is None else now)
    st_doc = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    u = model.find_user(st_doc, uid)
    if u is None:
        return {"allowed": False, "reason": "not_found", "bound": 0, "limit": 0}
    real_uid = u["id"]

    fast_store = load_store()
    eff_fast = _effective_user_record(st_doc, fast_store, u)
    eff_limit = eff_fast.get("hwid_limit") or 0
    if eff_limit <= 0:
        return {"allowed": True, "bound": len(eff_fast.get("hwids") or ()), "limit": 0}

    clean_hwid = sanitize_hwid(raw_hwid)
    with _maybe_locked():
        if st is None:
            st_doc = state.load()
            u = model.find_user(st_doc, real_uid) or u
        store = _load_store_direct()
        eff = _effective_user_record(st_doc, store, u)
        limit = int(eff.get("hwid_limit") or 0)
        cur = _normalize_record(store["users"].get(real_uid))
        hwids = cur["hwids"]
        if limit <= 0:
            return {"allowed": True, "bound": len(hwids), "limit": 0}

        if clean_hwid is None:
            if len(hwids) >= limit:
                return {"allowed": False, "reason": "hwid_limit", "bound": len(hwids), "limit": limit}
            return {"allowed": True, "bound": len(hwids), "limit": limit}

        hid = hwid_digest(clean_hwid)
        hint = build_ua_hint(raw_ua)
        for entry in hwids:
            if entry["id"] == hid:
                prev_last = int(entry.get("last_at") or 0)
                need_write = (now - prev_last) > HWID_WRITE_INTERVAL
                if entry.get("hint") == "Client" and hint != "Client":
                    entry["hint"] = hint
                    need_write = True
                if need_write:
                    entry["last_at"] = now
                    cur["updated_at"] = now
                    store["users"][real_uid] = cur
                    alive_u, alive_d = _alive_ids(st_doc)
                    _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
                return {"allowed": True, "bound": len(hwids), "limit": limit}

        if len(hwids) >= limit or len(hwids) >= HWID_MAX:
            return {"allowed": False, "reason": "hwid_limit", "bound": len(hwids), "limit": limit}

        hwids.append({
            "id": hid,
            "hint": hint,
            "masked": mask_hwid(clean_hwid, hid),
            "first_at": now,
            "last_at": now,
        })
        cur["hwids"] = hwids
        cur["updated_at"] = now
        store["users"][real_uid] = cur
        alive_u, alive_d = _alive_ids(st_doc)
        _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
        return {"allowed": True, "bound": len(hwids), "limit": limit}


def reset_user_hwids(ref, now=None, z=None):
    """Clear all bound HWID entries for user ``ref`` and return updated user limit summary."""
    return _remove_hwids(ref, None, now, z)


def unbind_user_hwid(ref, binding_id, first_at, now=None, z=None):
    """Remove only the selected registration. A stale selection never clears another registration."""
    if not isinstance(binding_id, str) or not _HWID_ID_RE.fullmatch(binding_id):
        raise ValidationError(tr("panel.api.fieldString", field="id"))
    if type(first_at) is not int or first_at < 0:
        raise ValidationError(tr("panel.api.fieldMissing", field="first_at"))
    return _remove_hwids(ref, (binding_id, first_at), now, z)


def _remove_hwids(ref, selected, now, z):
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    with _maybe_locked():
        st = state.load()
        u = model.get_user(st, ref)
        uid = u["id"]
        store = _load_store_direct()
        cur = _normalize_record(store["users"].get(uid))
        if selected is None:
            cur["hwids"] = []
        else:
            remaining = [h for h in cur["hwids"] if (h["id"], h["first_at"]) != selected]
            if len(remaining) == len(cur["hwids"]):
                return None
            cur["hwids"] = remaining
        cur["updated_at"] = now
        store["users"][uid] = cur
        alive_u, alive_d = _alive_ids(st)
        _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
    return user_status(uid, st=st, store=store, now=now, z=z)


def _apply_scope_patch(cur, patch, now):
    if not isinstance(patch, dict):
        patch = {}
    if "period" in patch:
        if patch["period"] in (None, ""):
            cur["period"] = None
        else:
            per = str(patch["period"]).strip().lower()
            if per not in PERIODS:
                raise ValidationError(tr("limits.err.bad_period"))
            cur["period"] = per
    max_day = 28 if (cur["period"] or "month") == "month" else 7
    if "reset_day" in patch:
        if patch["reset_day"] in (None, ""):
            cur["reset_day"] = None
        else:
            try:
                rd = int(patch["reset_day"])
            except (TypeError, ValueError):
                raise ValidationError(tr("limits.err.bad_reset_day", max=max_day))
            if isinstance(patch["reset_day"], bool) or not 1 <= rd <= max_day:
                raise ValidationError(tr("limits.err.bad_reset_day", max=max_day))
            cur["reset_day"] = rd
    elif cur["reset_day"] is not None and cur["reset_day"] > max_day:
        cur["reset_day"] = 1
    if "quota_bytes" in patch:
        cur["quota_bytes"] = parse_quota_bytes(patch["quota_bytes"])
    elif "quota_gb" in patch:
        gb = patch["quota_gb"]
        cur["quota_bytes"] = None if gb in (None, "", 0, "0") else parse_quota_bytes("%s GB" % gb)
    if "max_ips" in patch:
        cur["max_ips"] = parse_max_ips(patch["max_ips"])
    if "hwid_limit" in patch:
        cur["hwid_limit"] = parse_hwid_limit(patch["hwid_limit"])
    cur["updated_at"] = now
    return cur


def set_group_limits(gid, patch, now=None):
    """Validate and save default limits for user group ``gid`` (``ug-...``) in ``limits.json``."""
    now = int(time.time() if now is None else now)
    with _maybe_locked():
        st = state.load()
        real_gid = str(gid or "").strip()
        if not _UGROUP_ID_RE.match(real_gid):
            found = next((g["id"] for g in ugroups.load(st) if g.get("name") == real_gid), None)
            if not found or not _UGROUP_ID_RE.match(found):
                raise ValidationError("Invalid user group id")
            real_gid = found
        alive_u, alive_d = _alive_ids(st)
        store = _load_store_direct()
        cur = _normalize_scope_record(store["ugroups"].get(real_gid))
        _apply_scope_patch(cur, patch, now)
        store["ugroups"][real_gid] = cur
        _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
    return dict(cur, id=real_gid)


def get_group_limits(gid, store=None):
    store = store if isinstance(store, dict) else load_store()
    real_gid = str(gid or "").strip()
    return dict(_normalize_scope_record((store.get("ugroups") or {}).get(real_gid)), id=real_gid)


def set_template_limits(tid, patch, now=None):
    """Validate and save default limits for template ``tid`` (``t-...``) in ``limits.json``."""
    now = int(time.time() if now is None else now)
    real_tid = str(tid or "").strip()
    if not _TPL_ID_RE.match(real_tid):
        raise ValidationError("Invalid template id")
    with _maybe_locked():
        st = state.load()
        alive_u, alive_d = _alive_ids(st)
        store = _load_store_direct()
        cur = _normalize_scope_record(store["templates"].get(real_tid))
        _apply_scope_patch(cur, patch, now)
        store["templates"][real_tid] = cur
        _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
    return dict(cur, id=real_tid)


def get_template_limits(tid, store=None):
    store = store if isinstance(store, dict) else load_store()
    real_tid = str(tid or "").strip()
    return dict(_normalize_scope_record((store.get("templates") or {}).get(real_tid)), id=real_tid)


def get_device_limits(did, st=None, store=None, now=None, z=None):
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    st_doc = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    store = store if isinstance(store, dict) else load_store()
    dev = model.find_device(st_doc, did)
    real_did = dev["id"] if dev else str(did or "").strip()
    if not _DEV_ID_RE.match(real_did) or (dev is None and isinstance(st_doc.get("gateway"), dict)):
        raise model.NotFound("Unknown device %r" % (did,))
    d_rec = _normalize_device_record((store.get("devices") or {}).get(real_did))
    period, reset_day = "month", 1
    owner_uid = dev.get("user") if isinstance(dev, dict) else None
    owner = model.find_user(st_doc, owner_uid) if owner_uid else None
    if owner is not None:
        eff_u = _effective_user_record(st_doc, store, owner)
        period, reset_day = eff_u["period"], eff_u["reset_day"]
    p_start, p_end = period_bounds(period, reset_day, now=now, z=z)
    totals = _period_totals_with_open([real_did], p_start, now=now, z=z)
    used = max(0, int(totals["total"]))
    dq = d_rec["quota_bytes"]
    rem = max(0, dq - used) if dq and dq > 0 else None
    pct = round(min(999.9, 100.0 * float(used) / float(dq)), 1) if dq and dq > 0 else None
    return {
        "device": {
            "id": real_did,
            "name": str((dev or {}).get("name") or ""),
            "user": owner_uid,
            "enabled": (dev or {}).get("enabled", True) is not False,
        },
        "quota_bytes": dq,
        "period": period,
        "reset_day": reset_day,
        "period_start": p_start,
        "period_end": p_end,
        "used_bytes": used,
        "used_rx": int(totals["rx"]),
        "used_tx": int(totals["tx"]),
        "remaining_bytes": rem,
        "pct": pct,
        "quota_exceeded": bool(dq and dq > 0 and used >= dq),
        "paused_by_limit": bool(d_rec["paused_by_limit"]),
        "metrics_db": totals["db"],
        "updated_at": d_rec["updated_at"],
    }


def check_manual_resume(st, obj_id, *, device=False):
    """Validate a manual ON under the state lock, even after a manual OFF cleared the auto-pause marker."""
    store = _load_store_direct()
    if device:
        rec = store["devices"].get(obj_id)
        if not rec or not rec["quota_bytes"]:
            return
        doc = get_device_limits(obj_id, st=st, store=store)
        paused = rec["paused_by_limit"]
    else:
        if not (store["users"] or store["ugroups"] or store["templates"]):
            return
        rec = store["users"].get(obj_id, {})
        doc = user_status(obj_id, st=st, store=store)
        if doc["expired"]:
            raise ConflictError(tr("limits.err.resume_expired"))
        if doc["ip_exceeded"] and doc["ip_action"] == "pause":
            raise ConflictError(tr("limits.err.resume_ips"))
        paused = doc["paused_by"] == "quota"
    if doc["quota_exceeded"]:
        raise ConflictError(tr("limits.err.resume_quota"))
    if doc["quota_bytes"] and not doc["metrics_db"]:
        stamp = rec.get("exceeded_period")
        if os.path.isfile(paths.metrics_db()) or stamp == doc["period_start"] or (paused and stamp is None):
            raise ConflictError(tr("limits.err.no_metrics"))


def clear_auto_pause(obj_id, *, device=False):
    """A successful manual switch owns the state, including OFF on an already paused object.
    The collector must not resume it. Keep the event stamps for this period."""
    store = _load_store_direct()
    rec = store["devices" if device else "users"].get(obj_id)
    key = "paused_by_limit" if device else "paused_by"
    if rec and rec[key]:
        rec[key] = False if device else None
        rec["updated_at"] = int(time.time())
        _save_store_direct(store)


def set_device_limits(did, patch, now=None, z=None, runner=None):
    """Validate and save per-device traffic quota (``devices.<did>.quota_bytes``) in ``limits.json``."""
    if not isinstance(patch, dict):
        patch = {}
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    should_resume_dev = False
    with _maybe_locked():
        st = state.load()
        dev = model.find_device(st, did)
        real_did = dev["id"] if dev else str(did or "").strip()
        if not _DEV_ID_RE.match(real_did):
            raise ValidationError("Invalid device id")
        if dev is None and isinstance(st.get("gateway"), dict):
            raise model.NotFound("Unknown device %r" % (did,))
        alive_u, alive_d = _alive_ids(st)
        store = _load_store_direct()
        cur = _normalize_device_record(store["devices"].get(real_did))
        old_dq = cur["quota_bytes"]
        if "quota_bytes" in patch:
            cur["quota_bytes"] = parse_quota_bytes(patch["quota_bytes"])
        elif "quota_gb" in patch:
            gb = patch["quota_gb"]
            cur["quota_bytes"] = None if gb in (None, "", 0, "0") else parse_quota_bytes("%s GB" % gb)
        if cur["quota_bytes"] != old_dq and (cur["quota_bytes"] is None or (old_dq is not None and cur["quota_bytes"] > old_dq)):
            cur["exceeded_period"] = None
        if cur["paused_by_limit"]:
            period, reset_day = "month", 1
            owner_uid = dev.get("user") if isinstance(dev, dict) else None
            owner = model.find_user(st, owner_uid) if owner_uid else None
            if owner is not None:
                eff_u = _effective_user_record(st, store, owner)
                period, reset_day = eff_u["period"], eff_u["reset_day"]
            p_start, _p_end = period_bounds(period, reset_day, now=now, z=z)
            totals = _period_totals_with_open([real_did], p_start, now=now, z=z)
            used = max(0, int(totals["total"]))
            if cur["quota_bytes"] is None or (totals["db"] and used < cur["quota_bytes"]):
                cur["exceeded_period"] = None
                should_resume_dev = isinstance(dev, dict) and dev.get("enabled", True) is False
                cur["paused_by_limit"] = should_resume_dev
        cur["updated_at"] = now
        store["devices"][real_did] = cur
        _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
        if should_resume_dev:
            _set_device_enabled(real_did, True, runner=runner)
            cur["paused_by_limit"] = False
            _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)
            st = state.load()
        out = get_device_limits(real_did, st=st, store=store, now=now, z=z)
        out["resumed"] = should_resume_dev
        return out


def group_traffic_summary(st, gid, now=None, z=None, store=None):
    """Aggregate current-period traffic & effective limits across all member users/devices of user group ``gid``."""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    st_doc = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    store = store if isinstance(store, dict) else load_store()
    grp = ugroups.find(st_doc, gid)
    if grp is None and isinstance(gid, str) and not _UGROUP_ID_RE.match(gid):
        grp = next((g for g in ugroups.load(st_doc) if g.get("name") == gid), None)
    real_gid = grp["id"] if isinstance(grp, dict) else str(gid or "").strip()
    if grp is None and real_gid not in (store.get("ugroups") or {}):
        raise model.NotFound("Unknown user group %r" % (gid,))

    g_rec = _normalize_scope_record((store.get("ugroups") or {}).get(real_gid))
    inherited_from = None
    tpl_store = store.get("templates") or {}
    for tid in _tpl_ids_of_obj(grp):
        if tid in tpl_store:
            t_rec = _normalize_scope_record(tpl_store[tid])
            for k in ("quota_bytes", "period", "reset_day", "max_ips", "hwid_limit"):
                if g_rec[k] is None and t_rec[k] is not None:
                    g_rec[k] = t_rec[k]
                    if k in ("quota_bytes", "max_ips", "hwid_limit"):
                        inherited_from = "template"

    period = g_rec["period"] if g_rec["period"] in PERIODS else "month"
    max_day = 28 if period == "month" else 7
    reset_day = g_rec["reset_day"] if g_rec["reset_day"] and 1 <= g_rec["reset_day"] <= max_day else 1
    p_start, p_end = period_bounds(period, reset_day, now=now, z=z)

    member_uids = list(grp.get("users") or ()) if isinstance(grp, dict) else [
        u["id"] for u in model.users(st_doc) if u.get("id") and u.get("ugroup") == real_gid
    ]
    all_devs = []
    members = []
    for m_uid in member_uids:
        u = model.find_user(st_doc, m_uid)
        if u is None:
            continue
        u_devs = [d["id"] for d in model.devices(st_doc, user=m_uid) if d.get("id")]
        all_devs.extend(u_devs)
        u_eff = _effective_user_record(st_doc, store, u)
        u_ps, _ = period_bounds(u_eff["period"], u_eff["reset_day"], now=now, z=z)
        u_tot = _period_totals_with_open(u_devs, u_ps, now=now, z=z)
        u_use = _usage_from_rec(u_eff, u_tot["rx"], u_tot["tx"], u_ps)
        members.append({
            "id": m_uid,
            "name": str(u.get("name") or ""),
            "devices": len(u_devs),
            "used_bytes": u_use["used_bytes"],
            "quota_bytes": u_eff["quota_bytes"],
        })

    totals = _period_totals_with_open(all_devs, p_start, now=now, z=z)
    used_rx = max(0, int(totals["rx"]))
    used_tx = max(0, int(totals["tx"]))
    used_total = used_rx + used_tx
    g_quota = g_rec["quota_bytes"]
    # The group sets a default per member. There is no shared bucket.

    return {
        "group": {
            "id": real_gid,
            "name": str((grp or {}).get("name") or real_gid),
            "users": member_uids,
            "user_count": len(members),
            "devices": len(all_devs),
        },
        "quota_bytes": g_quota,
        "period": period,
        "reset_day": reset_day,
        "period_start": p_start,
        "period_end": p_end,
        "max_ips": g_rec["max_ips"],
        "hwid_limit": g_rec["hwid_limit"],
        "inherited_from": inherited_from,
        "used_rx": used_rx,
        "used_tx": used_tx,
        "used_bytes": used_total,
        "remaining_bytes": None,
        "pct": None,
        "quota_exceeded": False,
        "members": members,
    }


def _set_user_enabled(uid, on, runner=None):
    """Pause or resume a user. Invokes ``ops.user_enable`` when ``runner`` is provided (rebuilding ``@gw_live``,
    Xray clients, WireGuard/AmneziaWG peers, OpenVPN CCD, and IKEv2/L2TP secrets); falls back to ``ops._apply``
    if an outer caller already holds ``state.locked()``, or updates ``state.json`` atomically when ``runner``
    is ``None`` (state-only unit tests)."""
    if runner is not None:
        if not state.held():
            ops.user_enable(runner, uid, on=bool(on))
            snapshot.bump()
            return
        st = state.load()
        u = model.find_user(st, uid)
        if u is not None and (u.get("enabled", True) is not False) != bool(on):
            u["enabled"] = bool(on)
            if model.enabled(st):
                ops._apply(st, ksecrets.load(), runner, probe=False)
            state.save(st)
            snapshot.bump()
        return
    with _maybe_locked():
        st = state.load()
        u = model.find_user(st, uid)
        if u is not None and (u.get("enabled", True) is not False) != bool(on):
            u["enabled"] = bool(on)
            state.save(st)
    snapshot.bump()


def _set_device_enabled(did, on, runner=None):
    """Pause or resume a single device on per-device quota enforcement or recovery."""
    if runner is not None:
        if not state.held():
            ops.device_enable(runner, did, on=bool(on))
            snapshot.bump()
            return
        st = state.load()
        d = model.find_device(st, did)
        if d is not None and (d.get("enabled", True) is not False) != bool(on):
            d["enabled"] = bool(on)
            if model.enabled(st):
                ops._apply(st, ksecrets.load(), runner, probe=False)
            state.save(st)
            snapshot.bump()
        return
    with _maybe_locked():
        st = state.load()
        d = model.find_device(st, did)
        if d is not None and (d.get("enabled", True) is not False) != bool(on):
            d["enabled"] = bool(on)
            state.save(st)
    snapshot.bump()


def _default_emit(event_type, data):
    from ..notify import webhooks
    # Keep the event pending until all current targets have accepted it.
    expected = {target["id"] for target in webhooks.matching_webhooks(event_type)}
    return not expected or expected.issubset(webhooks.emit(event_type, data))


def evaluate_all(st=None, sessions=None, runner=None, now=None, z=None, notify_fn=None, apply_pause=True):
    """Evaluate all users against traffic quota (80% warning once/period, 100% auto-pause, and period-rollover
    auto-resume), ``expires_at`` auto-pause, and ``max_ips`` notification/enforcement (with auto-resume when
    concurrent IPs drop back within limit), firing K1 webhook events:
    ``quota.warn80``, ``quota.exceeded``, ``access.expired``, ``ip_limit.exceeded``."""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    emit = notify_fn if callable(notify_fn) else _default_emit

    events_to_fire = []
    transitions = []
    dev_transitions = []
    statuses = {}

    pending_resumes = {}
    failed = []
    fired = []
    paused_ids, resumed_ids = [], []
    paused_dev_ids, resumed_dev_ids = [], []
    with _maybe_locked():
        # A collector snapshot predates inbound polling. Never prune newly added owners using that snapshot.
        st_doc = state.load()
        ip_map = active_ips_by_user(st_doc, sessions=sessions)
        store = _load_store_direct()
        alive_u, alive_d = _alive_ids(st_doc)
        if alive_d is not None and any(did not in alive_d for did in (store.get("devices") or {})):
            dirty = True
        else:
            dirty = False

        for u in model.users(st_doc):
            uid = u.get("id")
            if not uid:
                continue
            name = str(u.get("name") or "")
            is_enabled = u.get("enabled", True) is not False
            has_rec = uid in store["users"]
            rec = _normalize_record(store["users"].get(uid))
            eff = _effective_user_record(st_doc, store, u)
            eff_period = eff["period"]
            eff_rday = eff["reset_day"]
            p_start, p_end = period_bounds(eff_period, eff_rday, now=now, z=z)
            devs = [d["id"] for d in model.devices(st_doc, user=uid) if d.get("id")]
            totals = _period_totals_with_open(devs, p_start, now=now, z=z)
            usage = _usage_from_rec(eff, totals["rx"], totals["tx"], p_start)
            ips = ip_map.get(uid, [])
            violated_reason = None
            user_dirty = False
            if rec["retired"]:
                keep_start = _retired_period(eff, p_start, now)
                active = {k: v for k, v in eff["retired"].items() if v[0] == keep_start}
                if active != rec["retired"]:
                    rec["retired"] = active
                    user_dirty = True

            # 1. Access expiration check
            exp = rec["expires_at"]
            if exp and now >= exp:
                violated_reason = "expired"
                if rec["expired_notified"] != exp:
                    rec["expired_notified"] = exp
                    user_dirty = True
                    events_to_fire.append(("access.expired", {
                        "user_id": uid,
                        "user_name": name,
                        "expires_at": exp,
                        "expires_date": _format_iso_date(exp, z=z),
                        "paused": bool(is_enabled and apply_pause),
                    }))

            # 2. Traffic quota 100% and 80% checks
            quota = eff["quota_bytes"]
            if quota and quota > 0:
                used = usage["used_bytes"]
                pct = usage["pct"]
                if used >= quota:
                    if violated_reason is None:
                        violated_reason = "quota"
                    if rec["warn80_period"] != p_start:
                        rec["warn80_period"] = p_start
                        user_dirty = True
                    if rec["exceeded_period"] != p_start:
                        rec["exceeded_period"] = p_start
                        user_dirty = True
                        events_to_fire.append(("quota.exceeded", {
                            "user_id": uid,
                            "user_name": name,
                            "used_bytes": used,
                            "quota_bytes": quota,
                            "pct": pct,
                            "period": eff_period,
                            "period_start": p_start,
                            "paused": bool(is_enabled and apply_pause),
                        }))
                elif used >= int(quota * 0.8):
                    if rec["warn80_period"] != p_start:
                        rec["warn80_period"] = p_start
                        user_dirty = True
                        events_to_fire.append(("quota.warn80", {
                            "user_id": uid,
                            "user_name": name,
                            "used_bytes": used,
                            "quota_bytes": quota,
                            "remaining_bytes": usage["remaining_bytes"],
                            "pct": pct,
                            "period": eff_period,
                            "period_start": p_start,
                        }))

            # 3. Concurrent active client IPs check
            mips = eff["max_ips"]
            if mips and mips > 0:
                if len(ips) > mips:
                    will_pause = rec["ip_action"] == "pause" and is_enabled and apply_pause
                    if rec["ip_action"] == "pause" and violated_reason is None:
                        violated_reason = "max_ips"
                    if rec["ip_exceeded_at"] is None:
                        rec["ip_exceeded_at"] = now
                        user_dirty = True
                        events_to_fire.append(("ip_limit.exceeded", {
                            "user_id": uid,
                            "user_name": name,
                            "active_ips": len(ips),
                            "max_ips": mips,
                            "action": rec["ip_action"],
                            "paused": bool(will_pause),
                        }))
                elif rec["ip_exceeded_at"] is not None:
                    rec["ip_exceeded_at"] = None
                    user_dirty = True

            # 4. State transitions: auto-pause on violation, or auto-resume on period rollover / IP drop
            if apply_pause:
                if is_enabled and violated_reason is not None:
                    rec["paused_by"] = violated_reason
                    rec["updated_at"] = now
                    user_dirty = True
                    transitions.append((uid, name, False, violated_reason))
                elif not is_enabled and rec["paused_by"] is not None:
                    if (violated_reason is None and quota and not totals["db"]
                            and (rec["exceeded_period"] in (None, p_start) or os.path.isfile(paths.metrics_db()))):
                        # A missing closed total is not evidence the account is back below its quota.
                        violated_reason = rec["paused_by"]
                    if violated_reason is None:
                        prev_reason = rec["paused_by"]
                        pending_resumes[uid] = {k: rec[k] for k in ("paused_by", "exceeded_period", "warn80_period")}
                        rec["paused_by"] = None
                        if rec["exceeded_period"] is not None and rec["exceeded_period"] != p_start:
                            rec["exceeded_period"] = None
                        if rec["warn80_period"] is not None and rec["warn80_period"] != p_start:
                            rec["warn80_period"] = None
                        rec["updated_at"] = now
                        user_dirty = True
                        transitions.append((
                            uid, name, True,
                            {"quota": "period_rollover", "expired": "expiry_extended",
                             "max_ips": "ips_below_limit"}[prev_reason],
                        ))
                    elif rec["paused_by"] != violated_reason:
                        rec["paused_by"] = violated_reason
                        rec["updated_at"] = now
                        user_dirty = True

            if user_dirty:
                dirty = True
            if user_dirty or has_rec:
                store["users"][uid] = rec

            # 5. Per-device traffic quota enforcement (soft-pauses ONLY the exceeded device, recording paused_by_limit)
            dev_store = store.get("devices") or {}
            if dev_store:
                for d_obj in model.devices(st_doc, user=uid):
                    did = d_obj.get("id")
                    if not did or did not in dev_store:
                        continue
                    d_rec = _normalize_device_record(dev_store.get(did))
                    dq = d_rec["quota_bytes"]
                    d_name = str(d_obj.get("name") or did)
                    d_enabled = d_obj.get("enabled", True) is not False
                    dev_dirty = False
                    if dq and dq > 0:
                        dtot = _period_totals_with_open([did], p_start, now=now, z=z)
                        d_used = max(0, int(dtot["total"]))
                        d_pct = round(min(999.9, 100.0 * float(d_used) / float(dq)), 1)
                        if d_used >= dq:
                            if d_rec["exceeded_period"] != p_start:
                                d_rec["exceeded_period"] = p_start
                                dev_dirty = True
                                events_to_fire.append(("quota.exceeded", {
                                    "user_id": uid,
                                    "user_name": name,
                                    "device_id": did,
                                    "device_name": d_name,
                                    "used_bytes": d_used,
                                    "quota_bytes": dq,
                                    "pct": d_pct,
                                    "period": eff_period,
                                    "period_start": p_start,
                                    "paused": bool(d_enabled and apply_pause),
                                }))
                            if apply_pause and d_enabled:
                                d_rec["paused_by_limit"] = True
                                d_rec["updated_at"] = now
                                dev_dirty = True
                                dev_transitions.append((did, d_name, False, "device_quota"))
                        else:
                            known = dtot["db"] or (d_rec["exceeded_period"] not in (None, p_start)
                                                   and not os.path.isfile(paths.metrics_db()))
                            if apply_pause and not d_enabled and d_rec["paused_by_limit"] and known:
                                pending_resumes[did] = {"paused_by_limit": True, "exceeded_period": d_rec["exceeded_period"]}
                                d_rec["paused_by_limit"] = False
                                if d_rec["exceeded_period"] is not None and d_rec["exceeded_period"] != p_start:
                                    d_rec["exceeded_period"] = None
                                d_rec["updated_at"] = now
                                dev_dirty = True
                                dev_transitions.append((did, d_name, True, "period_rollover"))
                            elif d_enabled and d_rec["paused_by_limit"]:
                                d_rec["paused_by_limit"] = False
                                d_rec["updated_at"] = now
                                dev_dirty = True
                    else:
                        if apply_pause and not d_enabled and d_rec["paused_by_limit"]:
                            pending_resumes[did] = {"paused_by_limit": True, "exceeded_period": d_rec["exceeded_period"]}
                            d_rec["paused_by_limit"] = False
                            d_rec["exceeded_period"] = None
                            d_rec["updated_at"] = now
                            dev_dirty = True
                            dev_transitions.append((did, d_name, True, "quota_cleared"))
                        elif d_rec["paused_by_limit"]:
                            d_rec["paused_by_limit"] = False
                            d_rec["updated_at"] = now
                            dev_dirty = True
                    if dev_dirty:
                        store["devices"][did] = d_rec
                        dirty = True

        # Complete each change before committing its marker. A single failed apply must neither
        # claim a pause nor drop a pending resume, nor prevent the remaining changes from running.
        for jobs, switch, find, records, key, paused, resumed in (
            (transitions, _set_user_enabled, model.find_user, store["users"], "paused_by", paused_ids, resumed_ids),
            (dev_transitions, _set_device_enabled, model.find_device, store["devices"], "paused_by_limit",
             paused_dev_ids, resumed_dev_ids),
        ):
            for obj_id, name, target_on, reason in jobs:
                try:
                    switch(obj_id, target_on, runner=runner)
                except Exception as exc:  # noqa: BLE001 — keep the other changes and retry on the next round
                    if target_on:
                        # The previous stamp is also evidence of rollover when the
                        # new period does not have a metrics database yet.
                        records[obj_id].update(pending_resumes[obj_id])
                    else:
                        records[obj_id][key] = None if key == "paused_by" else False
                    failed.append(obj_id)
                    util.log_tr("limits.log.transition_failed", id=obj_id, error=util.redact(exc))
                    continue
                if st is not None:
                    old = find(st, obj_id)
                    if old is not None:
                        old["enabled"] = target_on
                (resumed if target_on else paused).append(obj_id)
                util.log_tr("limits.log.auto_resumed" if target_on else "limits.log.auto_paused",
                            name=name, id=obj_id, reason=reason)

        # emit only enqueues jobs. A rejected enqueue or failed apply leaves the stamp pending.
        stamp = {"access.expired": "expired_notified", "quota.warn80": "warn80_period",
                 "quota.exceeded": "exceeded_period", "ip_limit.exceeded": "ip_exceeded_at"}
        for ev_type, payload in events_to_fire:
            obj_id = payload.get("device_id") or payload["user_id"]
            records = store["devices"] if "device_id" in payload else store["users"]
            try:
                accepted = obj_id not in failed and emit(ev_type, payload) is not False
            except Exception:  # noqa: BLE001 — a notification failure cannot undo enforcement
                accepted = False
            if accepted:
                fired.append({"event": ev_type, "data": payload})
            else:
                records[obj_id][stamp[ev_type]] = None
        if dirty:
            _save_store_direct(store, alive_uids=alive_u, alive_dids=alive_d)

    disk_st = state.load() if (paused_ids or resumed_ids or paused_dev_ids or resumed_dev_ids) else None
    fresh_st = disk_st if (disk_st and isinstance(disk_st.get("gateway"), dict) and model.users(disk_st)) else st_doc
    fresh_store = load_store()
    for u in model.users(fresh_st):
        uid = u.get("id")
        if uid:
            statuses[uid] = user_status(uid, st=fresh_st, store=fresh_store, now=now, z=z, ip_map=ip_map)

    return {
        "ok": not failed,
        "failed": failed,
        "now": now,
        "paused": paused_ids,
        "resumed": resumed_ids,
        "paused_devices": paused_dev_ids,
        "resumed_devices": resumed_dev_ids,
        "events": fired,
        "users": statuses,
    }


def public_quota_summary(uid, st=None, now=None, z=None, lang=None):
    """Safe quota & expiry summary for ``POST /p/<token>/keys`` when a limit is configured on ``uid``.
    Returns ``None`` if neither ``quota_bytes`` nor ``expires_at`` is set. Never exposes admin ``note``!"""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    st = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    u = model.find_user(st, uid)
    if u is None:
        return None
    store = load_store()
    rec = _effective_user_record(st, store, u)
    if not rec["quota_bytes"] and not rec["expires_at"]:
        return None
    p_start, p_end = period_bounds(rec["period"], rec["reset_day"], now=now, z=z)
    devs = [d["id"] for d in model.devices(st, user=u["id"]) if d.get("id")]
    totals = _period_totals_with_open(devs, p_start, now=now, z=z)
    usage = _usage_from_rec(rec, totals["rx"], totals["tx"], p_start)
    out = {
        "quota_bytes": rec["quota_bytes"],
        "used_bytes": usage["used_bytes"],
        "remaining_bytes": usage["remaining_bytes"],
        "pct": usage["pct"],
        "period": rec["period"],
        "period_end": p_end,
        "expires_at": rec["expires_at"],
        "expires_date": fmt_date(rec["expires_at"], lang) if rec["expires_at"] else None,
        "used_text": fmt_bytes(usage["used_bytes"], lang) if rec["quota_bytes"] else None,
        "quota_text": fmt_bytes(rec["quota_bytes"], lang) if rec["quota_bytes"] else None,
        "remaining_text": fmt_bytes(usage["remaining_bytes"], lang) if rec["quota_bytes"] else None,
    }
    return out


def subscription_userinfo(uid, st=None, now=None, z=None, dev_id=None):
    """Build ``Subscription-Userinfo: upload=<rx>; download=<tx>; total=<quota>; expire=<epoch>`` for
    Happ, Karing, Hiddify, v2rayN, and v2RayTun (gateway-side ``rx`` = client upload, ``tx`` = client download).
    Returns ``upload=0; download=0; total=0; expire=0`` when no limits and no period traffic exist."""
    now = int(time.time() if now is None else now)
    z = z or tz.zone()
    st = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    store = load_store()
    u = model.find_user(st, uid)
    rec = _effective_user_record(st, store, u) if u is not None else _normalize_record((store.get("users") or {}).get(uid))
    p_start, _p_end = period_bounds(rec["period"], rec["reset_day"], now=now, z=z)
    if dev_id and isinstance((store.get("devices") or {}).get(dev_id), dict):
        d_rec = _normalize_device_record(store["devices"].get(dev_id))
        if d_rec["quota_bytes"]:
            dtot = _period_totals_with_open([dev_id], p_start, now=now, z=z)
            up = max(0, int(dtot["rx"]))
            down = max(0, int(dtot["tx"]))
            tot = int(d_rec["quota_bytes"])
            if rec["quota_bytes"]:
                ids = [d["id"] for d in model.devices(st, user=uid) if d.get("id")]
                all_bytes = _period_totals_with_open(ids, p_start, now=now, z=z)
                usage = _usage_from_rec(rec, all_bytes["rx"], all_bytes["tx"], p_start)
                tot = min(tot, up + down + usage["remaining_bytes"])
            exp = int(rec["expires_at"] or 0)
            return "upload=%d; download=%d; total=%d; expire=%d" % (up, down, tot, exp)
    devs = [d["id"] for d in model.devices(st, user=uid) if d.get("id")]
    totals = _period_totals_with_open(devs, p_start, now=now, z=z)
    usage = _usage_from_rec(rec, totals["rx"], totals["tx"], p_start)
    up = int(usage["used_rx"] or 0)
    down = int(usage["used_tx"] or 0)
    tot = int(rec["quota_bytes"] or 0)
    exp = int(rec["expires_at"] or 0)
    return "upload=%d; download=%d; total=%d; expire=%d" % (up, down, tot, exp)


def user_stats(ref, rng="90d", st=None, now=None, z=None):
    """Query ``1d`` / ``7d`` / ``30d`` / ``90d`` traffic series for user ``ref`` (compatible with ``KaskadSpark.graph``)."""
    if rng not in RANGES:
        raise ValidationError(tr("limits.err.bad_range"))
    st = st if isinstance(st, dict) else (snapshot.read_json(paths.state()) or {})
    u = model.get_user(st, ref)
    devs = [d["id"] for d in model.devices(st, user=u["id"]) if d.get("id")]
    series = metrics.user_series(devs, rng=rng, now=now, z=z)
    series["user"] = {"id": u["id"], "name": str(u.get("name") or "")}
    return series


def _safe_csv_cell(val):
    if val is None:
        return ""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return val
    s = str(val)
    if s and s[0] in _CSV_DANGEROUS:
        return "'" + s
    return s


def stats_csv(ref, rng="90d", st=None, now=None, z=None):
    """Export ``1d`` / ``7d`` / ``30d`` / ``90d`` user traffic series as RFC 4180 UTF-8 CSV."""
    series = user_stats(ref, rng=rng, st=st, now=now, z=z)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["user_id", "range", "timestamp", "iso_utc", "local_day", "rx_bytes", "tx_bytes", "total_bytes"])
    uid = series["user"]["id"]
    for pt in series.get("points") or []:
        ts = int(pt["ts"])
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))
        w.writerow([
            _safe_csv_cell(uid),
            _safe_csv_cell(rng),
            ts,
            _safe_csv_cell(iso),
            _safe_csv_cell(pt.get("day") or ""),
            "" if pt["rx"] is None else int(pt["rx"]),
            "" if pt["tx"] is None else int(pt["tx"]),
            "" if pt["total"] is None else int(pt["total"]),
        ])
    return buf.getvalue()
