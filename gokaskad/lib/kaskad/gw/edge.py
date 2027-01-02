"""Сторож «замолчал» (3.3.7.17 Ш9; handoff/SPEC-IP2-2026-11-03.md §4.2, Р-21–Р-23, Р-26, Р-29, Р-35).

Алгоритм goAmnezia pro ``lib/edgeips.sh`` (``ga_edge_report`` + ``ga_edge_tick``, пороги ``:19–49``,
``docs/EDGEIPS.md`` §3.2) один в один: вердикты ``unused`` / ``quiet`` / ``ok`` / ``quiet-all`` / ``dark``; 20 мин
тишины, окно ±90 мин, 90 % живых тиков, 70 % из 7 прошлых дней (их ≥ 2) или тот же день недели 1 и 2 недели назад,
тишина неделю назад прощает (если и две недели назад не было занято), ≥ 2 устройств на адресе, 3 живых тика —
«снова принимает», объявление и напоминание по адресу не чаще раза в сутки, разрыв наблюдения — не тишина. По
семействам: IPv4 судит IPv4, IPv6 — IPv6, у семейства ≥ 2 адресов (Р-29). Сверху Kaskad:

* ``few`` — «мало данных»: у адреса истории < 7 дней или на нём < 2 устройств (Р-26; в goAmnezia это ``quiet``);
* **переход** (Р-35): ``dark`` ставится, только если тишина началась из «работает» — ``ok_at`` (последний круг, где
  сторож видел трафик адреса и судил его) не раньше последнего живого тика; ``back`` и конец отсрочки снимают
  ``ok_at``: адрес сначала должен заработать;
* **отсрочка** ``quiet_until`` (Р-35): адрес не оценивается 48 ч или пока все пользователи, чья доля на нём
  сменилась, не забрали подписку заново (``subseen``). Ставят ``back`` («Вернуть») и сам круг — у адреса, чья доля
  устройств (``give.pool(auto=False, sub=True)``: без сторожа, с эпохой смены Ш10) упала на ≥ 20 % или ниже 2 —
  вся (подписка и файлы) или только по подписке (Ш10: у адреса для устройств файлы держат долю, а подписки уходят);
* адрес для устройств не убирается никогда (Р-22): событие ``addr_dark_host`` раз в сутки; последний выдаваемый IPv6
  — тоже (REV З-1: у IPv6 нет пола, как хост у IPv4): ``addr_dark`` ``kept`` ``last6`` раз в сутки;
* убранный остаётся убранным до кнопки (В3): трафик — только событие ``addr_back`` ``by: "traffic"``; на нём никого
  (``unused``) — снимается молча и в отсрочке;
* эпизод (REV С-2, goAmnezia): тьма из «снова принимает» — новый эпизод; объявляется, если прошлое слово по адресу
  старше суток, иначе записывается необъявленным (``ann``) и объявляется, когда тянется дольше; ``addr_back``
  ``traffic`` — только об объявленном;
* память адреса (REV С-1) снимается, только когда он удалён из записи (``give.items_raw``) или стал адресом для
  устройств; записанный, но не выдаваемый в этот круг (нет в кэше, без маршрута, за ``V4_MAX``) не судится, его
  память цела, кроме ``ok_at`` (вернувшись, сначала должен заработать, Р-35); кэш не прочитан — память не трогается;
* «Убирать замолчавшие» выключено (``drop_dark``) — сторож судит и сообщает (``kept``: «в выдаче остаётся»), выдача
  прежняя.

Сторож ничего не применяет (Р-21): state, ``in``/``in6``, nft, xray, ``reissue.json`` не трогает — ``give.pool``
читает ``dark()`` и не выдаёт убранный адрес (``drop_dark`` вкл). Счётчики снимает учёт (Ш8, ``gw/edgenet.py``,
``collect._edge_round``): раз в 120 с ``round(st, m, sums, now)``, ``sums = {ip: {"fam", "pk", "by", "pk_ru" | None,
"gap": bool}}`` — приросты пакетов установленных соединений за тик по адресу; ``pk_ru`` — из России (при списках, Р-26),
тогда вердикт по нему; ``gap`` — перед тиком разрыв наблюдения (полное применение, тик позже 3 × 120 с). История — в
памяти процесса сборщика; при старте — один раз из ``edge_ips.csv`` (``load_history``).

Машинные файлы ``paths.gw_var_dir()`` (в копию не идут; 0600, root; запись атомарная; чтение без перехода по ссылке):

* ``edge_ips.csv`` (пишет Ш8, читает ``load_history``) — ``timestamp,ip,fam,packets,bytes,packets_ru``; ``packets`` —
  прирост за тик; пустой ``packets_ru`` — без списков России; пустой ``packets`` — строка-разрыв (перед следующим
  тиком адреса — разрыв наблюдения);
* ``edge.json`` — пишут только ``round`` и ``back``, чтение-правка-запись под одной блокировкой ``edge.lock``
  (``fcntl``, Р-21)::

    {"v": 1, "dark": {ip: {"since", "at", "verdict", "said", "live", "ann"}}, "ok_at": {ip: ts},
     "quiet_until": {ip: {"until", "at", "users": [uid] | null, "back"?, "said"?}}, "told": {ip: ts},
     "share": {ip: устройств}, "sub": {ip: устройств по подписке}, "seen": {ip: первый тик истории}}

Откат на 3.3.7.16: файлы не читаются — убранный адрес снова выдаётся."""

import array
import bisect
import contextlib
import errno
import fcntl
import json
import os
import time

from .. import paths, util
from ..i18n import tr, trn

# ── пороги goAmnezia (lib/edgeips.sh :19–49) ─────────────────────────────────
TICK = 120                         # с: шаг учёта
GAP = 360                          # с: между соседними тиками больше — разрыв наблюдения, не тишина
STRIKES = 10                       # тиков тишины подряд (20 мин) — повод смотреть привычку
HISTORY_DAYS = 7                   # прошлых дней сравнения
HALF = 5400                        # с: окно ±90 мин вокруг того же времени суток
BUSY_SHARE = 90                    # %: живых тиков в окне — день «занят»
USUAL_SHARE = 70                   # %: занятых дней из прошлых — «обычно занят»
MIN_DEVS = 2                       # устройств на адресе: меньше — отгул от блокировки не отличить
BACK_TICKS = 3                     # живых тиков подряд — «снова принимает»
RETENTION_DAYS = 15                # суток истории (тот же день недели две недели назад и запас)
REMIND = 86400                     # с: объявление и напоминание по адресу — не чаще
DAY = 86400
# ── Kaskad (Р-26, Р-35) ─────────────────────────────────────────────────────
LEARN_DAYS = 7                     # дней истории, без которых сторож только учится («мало данных»)
QUIET_S = 48 * 3600                # с: отсрочка после «Вернуть» и смены доли
DROP_SHARE = 20                    # %: доля устройств упала на столько — отсрочка
LOCK_WAIT = 5.0
NAME = "edge.json"
HIST_NAME = "edge_ips.csv"
HEADER = "timestamp,ip,fam,packets,bytes,packets_ru"
KINDS = ("addr_dark", "addr_back", "addr_dark_host")       # события ленты и бота (live.FEED_KINDS)
CODES = ("unused", "quiet", "ok", "quiet-all", "dark", "few")
_SECTIONS = ("dark", "ok_at", "quiet_until", "told", "share", "sub", "seen")


def path():
    return os.path.join(paths.gw_var_dir(), NAME)


def hist_path():
    return os.path.join(paths.gw_var_dir(), HIST_NAME)


def _lock_path():
    return os.path.join(paths.gw_run_dir(), "edge.lock")


@contextlib.contextmanager
def _locked(wait=LOCK_WAIT):
    """flock of the read-modify-write of ``edge.json`` (the round of the collector, «Вернуть» of the panel, the CLI
    and MCP) — as ``issued._locked``. Not got in ``wait`` s — OSError(EAGAIN)."""
    util.ensure_dir(paths.gw_run_dir(), 0o700)
    fd = os.open(_lock_path(), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    deadline = time.time() + wait
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno not in (errno.EAGAIN, errno.EACCES) or time.time() >= deadline:
                    raise
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _open_ro(p):
    """A text file opened for reading without following a link (``O_NOFOLLOW``); None — none, a link, unreadable."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    return os.fdopen(fd, "r", encoding="utf-8", errors="replace")


# ── edge.json: чтение мягкое, запись строгая ────────────────────────────────

def _ip(x):
    from . import give
    return give.canon(x) if isinstance(x, str) else None


def _ts(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _uids(v):
    from . import subseen
    if v is None:
        return None
    if not isinstance(v, list):
        return None
    return sorted(set(x for x in v if isinstance(x, str) and subseen.UID_RE.fullmatch(x)))


def _clean(doc):
    """The document read softly: a canonical public IP as the key, whole times; anything else dropped."""
    out = dict((k, {}) for k in _SECTIONS)
    out["v"] = 1
    if not isinstance(doc, dict):
        return out
    for k in _SECTIONS:
        sec = doc.get(k)
        for ip, v in (sec.items() if isinstance(sec, dict) else ()):
            ipc = _ip(ip)
            if ipc is None or ipc != ip:
                continue
            if k == "dark":
                if isinstance(v, dict) and _ts(v.get("since")) is not None and _ts(v.get("at")) is not None:
                    out[k][ip] = {"since": v["since"], "at": v["at"],
                                  "verdict": v.get("verdict") if v.get("verdict") in CODES else "dark",
                                  "said": v.get("said") is True, "live": v.get("live") is True,
                                  "ann": v.get("ann") is True}
            elif k == "quiet_until":
                if isinstance(v, dict) and _ts(v.get("until")) is not None and _ts(v.get("at")) is not None:
                    q = {"until": v["until"], "at": v["at"], "users": _uids(v.get("users"))}
                    if v.get("back") is True:
                        q["back"], q["said"] = True, v.get("said") is True
                    out[k][ip] = q
            elif _ts(v) is not None:
                out[k][ip] = v
    return out


def load_doc():
    """``edge.json`` read softly (a broken or missing file, a link — an empty memory)."""
    f = _open_ro(path())
    if f is None:
        return _clean(None)
    try:
        with f:
            return _clean(json.loads(f.read(1 << 22) or "{}"))
    except (ValueError, OSError):
        return _clean(None)


def _save(doc):
    out = {"v": 1}
    for k in _SECTIONS:
        out[k] = dict(sorted((doc.get(k) or {}).items()))
    util.atomic_write(path(), json.dumps(out, sort_keys=True) + "\n", 0o600)
    _CACHE.clear()


_CACHE = {}


def _cached():
    """``load_doc()`` once per version of the file (the giving reads it at every build of a subscription)."""
    try:
        s = os.lstat(path())
        key = (path(), s.st_ino, s.st_mtime_ns, s.st_size)
    except OSError:
        key = None
    v = _CACHE.get("v")                 # REV П-2: one key, one assignment — the threads of the panel read it at once
    if v is None or v[0] != key:
        v = (key, load_doc() if key is not None else _clean(None))
        _CACHE["v"] = v
    return v[1]


def dark(doc=None):
    """{ip: {"since", "at", "verdict"}} — the addresses the guard took out of the giving (``give.items_of`` and the
    page read it). The address for devices is never here (Р-22)."""
    d = _cached() if doc is None else doc
    return dict((ip, {"since": e["since"], "at": e["at"], "verdict": e["verdict"]}) for ip, e in d["dark"].items())


def quiet(doc=None):
    """{ip: {"until"}} — the addresses the guard does not judge now (Р-35: after «Вернуть», a change of the share)."""
    d = _cached() if doc is None else doc
    return dict((ip, {"until": q["until"]}) for ip, q in d["quiet_until"].items())


def learn(ip, now=None, doc=None):
    """«Сторож учится: ещё N дней» -> N (≥ 1) | 0 (enough history) | None (the address is not watched)."""
    d = _cached() if doc is None else doc
    first = d["seen"].get(ip)
    if first is None:
        return None
    now = time.time() if now is None else now
    left = LEARN_DAYS * DAY - (now - first)
    return 0 if left <= 0 else int((left + DAY - 1) // DAY)


# ── история (в памяти сборщика) ─────────────────────────────────────────────

class _Hist:
    """The ticks of one address: time, the packets of the tick, a break of the observation before it."""
    __slots__ = ("ts", "val", "brk")

    def __init__(self):
        self.ts, self.val, self.brk = array.array("q"), array.array("q"), array.array("b")

    def add(self, ts, val, brk):
        if self.ts and ts <= self.ts[-1]:
            return False
        self.ts.append(ts)
        self.val.append(val)
        self.brk.append(1 if brk else 0)
        return True

    def cut(self, since):
        i = bisect.bisect_left(self.ts, since)
        if i:
            del self.ts[:i]
            del self.val[:i]
            del self.brk[:i]


class _Mem:
    def __init__(self):
        self.reset()

    def reset(self):
        self.hist = {}                  # ip -> _Hist
        self.loaded = False
        self.who = None                 # {ip: {uid}} of the last round of this process (who left: Р-35)
        self.subw = None                # {ip: {uid}} of it by the subscription alone (Ш10)
        self.cut_at = 0


MEM = _Mem()


def _cnt(v):
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return None
    return v


def _num(s):
    s = s.strip()
    return int(s) if s.isdigit() else None


def load_history(p=None, now=None):
    """The history of the process from ``edge_ips.csv`` (once, at the start of the collector; Ш8 contract). A file of
    another format, a link, a broken line — that part is skipped (the guard learns again rather than read askew). Only
    the last ``RETENTION_DAYS`` days. -> the ticks read."""
    now = int(time.time() if now is None else now)
    MEM.hist, MEM.loaded = {}, True
    f = _open_ro(hist_path() if p is None else p)
    if f is None:
        return 0
    cut = now - RETENTION_DAYS * DAY
    brk, n = set(), 0
    with f:
        first = True
        for line in f:
            line = line.rstrip("\r\n")
            if first:
                first = False
                if line.strip() != HEADER:
                    return 0
                continue
            parts = line.split(",")
            if len(parts) != 6:
                continue
            ts, ip = _num(parts[0]), _ip(parts[1].strip())
            if ts is None or ip is None or ip != parts[1].strip() or ts < cut or ts > now:
                continue
            if parts[3].strip() == "":
                brk.add(ip)                     # a break of the observation: the next tick of this address
                continue
            pk, ru = _num(parts[3]), (_num(parts[5]) if parts[5].strip() != "" else None)
            if pk is None or (parts[5].strip() != "" and ru is None):
                continue
            h = MEM.hist.setdefault(ip, _Hist())
            if h.add(ts, ru if ru is not None else pk, ip in brk):
                n += 1
                brk.discard(ip)
    return n


def _append(sums, now):
    for ip, s in sums.items():
        ipc = _ip(ip)
        if ipc is None or ipc != ip or not isinstance(s, dict):
            continue
        pk = _cnt(s.get("pk"))
        ru = _cnt(s.get("pk_ru")) if s.get("pk_ru") is not None else None
        val = ru if ru is not None else pk
        if val is None:
            continue
        MEM.hist.setdefault(ip, _Hist()).add(now, val, s.get("gap") is True)


def _trim(now):
    if now - MEM.cut_at < 3600:
        return
    MEM.cut_at = now
    for ip in list(MEM.hist):
        MEM.hist[ip].cut(now - RETENTION_DAYS * DAY)
        if not MEM.hist[ip].ts:
            del MEM.hist[ip]


# ── вердикт (ga_edge_report один в один + «мало данных») ───────────────────

def _dayv(h, lastt, S, dd):
    """Was the address busy ``dd`` days ago in the window ±HALF around the time of ``lastt``: -1 — the day does not
    count (the window reaches into the silence now ``S``, or less than half of it observed), 0 — not busy, 1 — busy."""
    a, b = lastt - dd * DAY - HALF, lastt - dd * DAY + HALF
    if b >= S:
        return -1
    i, j = bisect.bisect_left(h.ts, a), bisect.bisect_right(h.ts, b)
    c, live = j - i, 0
    for k in range(i, j):
        if h.val[k] > 0:
            live += 1
    if c * TICK < HALF:
        return -1
    return 1 if live * 100 >= c * BUSY_SHARE else 0


def _one(h, devs, anyrecent, now, learn_from=None):
    """The verdict of one address with the history ``h`` (one family). ``learn_from`` — the guard learns the address
    from this moment (``seen``: its share fell at a boundary of the rotation, REV-3317-IP2-Sh10 Н2), not from the
    first tick of the history."""
    out = {"v": None, "since": None, "run": 0, "live": None, "first": h.ts[0] if h.ts else None}
    m = len(h.ts)
    for k in range(m - 1, -1, -1):
        if h.val[k] > 0:
            out["live"] = h.ts[k]
            break
    if devs <= 0:
        out["v"] = "unused"
        return out
    if m == 0:
        out["v"] = "quiet" if anyrecent else "quiet-all"
        return out
    lastt = h.ts[-1]
    lr = 0
    for k in range(m - 1, -1, -1):
        if h.val[k] > 0:
            lr += 1
        else:
            break
    out["run"] = lr
    S, silent = None, 0
    if lr == 0:
        S = lastt
        for k in range(m - 1, -1, -1):
            if h.val[k] > 0:
                break
            if k < m - 1 and (h.ts[k + 1] - h.ts[k] > GAP or h.brk[k + 1]):
                break
            S = h.ts[k]
        silent = lastt - S + TICK
        out["since"] = S
    usual = False
    if lr == 0 and silent >= STRIKES * TICK:
        cov = bus = 0
        for dd in range(1, HISTORY_DAYS + 1):
            v = _dayv(h, lastt, S, dd)
            if v >= 0:
                cov += 1
                bus += v
        w1, w2 = _dayv(h, lastt, S, 7), _dayv(h, lastt, S, 14)
        weekly_quiet = w1 == 0 and w2 != 1
        weekly_busy = w1 == 1 and w2 == 1
        usual = not weekly_quiet and ((cov >= 2 and bus * 100 >= cov * USUAL_SHARE) or weekly_busy)
    if lr > 0:
        out["v"] = "ok"
    elif not anyrecent:
        out["v"] = "quiet-all"
    elif out["live"] is None:
        out["v"] = "quiet"
    elif silent < STRIKES * TICK:
        out["v"] = "ok"
    elif not usual:
        out["v"] = "quiet"
    elif devs < MIN_DEVS or now - max(h.ts[0], learn_from or 0) < LEARN_DAYS * DAY:
        out["v"] = "few"
    else:
        out["v"] = "dark"
    return out


def _verdicts(hist, now, devs, learn=None):
    anyrecent = any(h.ts and h.val[-1] > 0 for h in hist.values())
    return dict((ip, _one(h, int(devs.get(ip) or 0), anyrecent, now, (learn or {}).get(ip))) for ip, h in hist.items())


def verdict(history, now, devs):
    """The verdicts of the addresses of ONE family (pure; the clock is ``now``): ``history`` — {ip: [(ts, packets) |
    (ts, packets, break)]} by time, ``devs`` — {ip: devices on it}. -> {ip: {"v": code (``CODES``), "since": the
    start of the silence | None, "run": live ticks in a row, "live": the last live tick | None, "first"}}."""
    hist = {}
    for ip, rows in (history or {}).items():
        h = _Hist()
        for r in rows:
            h.add(int(r[0]), int(r[1]), bool(r[2]) if len(r) > 2 else False)
        hist[ip] = h
    return _verdicts(hist, int(now), devs or {})


# ── доля устройств по адресам (пул без сторожа, Р-35, REV С-1 п. 5) ────────

def _host_ips(st, host):
    """The IPs of the address for devices: its IP, or the IPv4 of the A records of its domain (known)."""
    from . import give
    if host.get("ip"):
        return (host["ip"],) if give.canon(host["ip"]) else ()
    return tuple(sorted(give._host_dns(st) or ()))


def _pool_share(st, m, now=None):
    """The pool the shares are counted on: without the guard (``auto=False``) — what the guard takes out never moves
    them; of the subscription (``sub=True``, Ш10) — a boundary of the epoch of the rotation moves them."""
    from . import give
    return give.pool(st, m, auto=False, sub=True, now=now)


def share(st, m, p=None):
    """({ip: {device id}}, {ip: {user id}}, {ip: {device id: user id}}) — the devices on every given address: the
    subscription (the address of the level: the pin, else ``user4`` / ``user6`` of the mode), the files
    (``issued.json``; no record — the address for devices); the third — by the subscription alone (Ш10). Users switched
    off and devices without protocols do not count."""
    from . import give, issued, model
    p = _pool_share(st, m) if p is None else p
    host_ips = _host_ips(st, p["host"])
    md = give.mode(st)
    fdoc = issued.load()
    on, who, sub = {}, {}, {}
    users = dict((u.get("id"), u) for u in model.users(st))

    def put(el_or_ip, d, by_sub=False):
        if el_or_ip is None:
            return
        ips = host_ips if isinstance(el_or_ip, dict) and el_or_ip.get("host") else \
            ((el_or_ip.get("ip"),) if isinstance(el_or_ip, dict) else (el_or_ip,))
        for ip in ips:
            if ip:
                on.setdefault(ip, set()).add(d.get("id"))
                who.setdefault(ip, set()).add(d.get("user"))
                if by_sub:
                    sub.setdefault(ip, {})[d.get("id")] = d.get("user")

    for d in model.devices(st):
        u = users.get(d.get("user"))
        if not d.get("access") or u is None or u.get("enabled", True) is False or d.get("enabled", True) is False:
            continue
        e = give.endpoint(st, m, d, None, p)
        if e["fam"] == 6:
            put(e, d, True)
            put(give.user4(p, md, d.get("user")), d, True)
        else:
            put(e, d, True)
            if give.v6_of(st, d, p)["value"] == "on":
                put(give.user6(p, d.get("user")), d, True)
        for kind in d.get("access") or []:
            rec = issued.of(st, d.get("id"), kind, fdoc)
            put(rec["ip"] if rec is not None and rec.get("ip") else p["host"], d)
    return on, who, sub


# ── круг сборщика ───────────────────────────────────────────────────────────

def _ev(kind, ip, w, **kw):
    out = {"kind": kind, "n": w["n"], "ip": ip, "fam": w["fam"]}
    out.update(kw)
    return out


def _quiet(doc, ip, now, users, back=False):
    """Р-35: the address is not judged until ``until`` (48 h) or until all ``users`` fetched again (None — not known:
    the whole 48 h)."""
    q = doc["quiet_until"].get(ip)
    users = None if users is None else sorted(set(u for u in users if isinstance(u, str)))
    if q is None:
        q = {"until": now + QUIET_S, "at": now, "users": users}
    else:
        q["until"], q["at"] = max(q["until"], now + QUIET_S), now
        q["users"] = None if users is None or q["users"] is None else sorted(set(q["users"]) | set(users))
    if back:
        q["back"], q["said"] = True, False
    doc["quiet_until"][ip] = q


def _fetched(users, at, seen):
    # REV П-1: nobody to wait for (the share fell, the same users stay) is not «everyone fetched» — the whole 48 h
    return bool(users) and all((seen.get(uid) or {}).get("at", -1) >= at for uid in users)


def _watch(st, p):
    """{ip: {"n", "fam", "host"}} — the given addresses (the pool without the guard) the guard looks after."""
    from . import give
    out = {}
    host_ips = _host_ips(st, p["host"])
    for ip in host_ips:
        out[ip] = {"n": give.num_of(st, ip), "fam": give.fam(ip), "host": True}
    for e in p["v4"] + p["v6"]:
        if not e["host"] and e["ip"]:
            out[e["ip"]] = {"n": e["n"], "fam": e["fam"], "host": False}
    return out


def _transit(doc, ip, r, w, now, devs, files, kept=False, last6=None):
    """The verdict ``r`` of the address ``ip`` into the memory (goAmnezia ``ga_edge_tick`` + Р-22, Р-35, В3) ->
    [events]. ``kept`` — «Убирать замолчавшие» off: the address stays given, the events say so (``kept``). ``last6``
    — ``last6(ip)``: it is the last IPv6 the giving gives (REV З-1), never taken out."""
    code, dk, told, out = r["v"], doc["dark"], doc["told"], []
    ent = dk.get(ip)
    if code == "ok":
        if r["run"] > 0:
            doc["ok_at"][ip] = now          # it works: traffic now (a short silence is «ok» too, but not this)
        if ent is not None:
            ent["verdict"] = "ok"
            if r["run"] >= BACK_TICKS and not ent["live"]:
                ent["live"] = True
                if ent["ann"]:              # REV С-2 (goAmnezia edge_ip_back): only of the episode told
                    out.append(_ev("addr_back", ip, w, by="traffic", kept=kept))
                ent["ann"] = False          # the episode is over
        return out
    if code == "unused":
        dk.pop(ip, None)                    # nobody is on it: the alarm goes silently (goAmnezia)
        return out
    if ent is not None:
        ent["verdict"] = code
    if code != "dark":
        return out
    ok_at = doc["ok_at"].get(ip)
    began = ok_at is not None and r["live"] is not None and ok_at >= r["live"]       # Р-35: the silence began from ok
    args = dict(devs=devs, since=r["since"], min=int(max(0, now - r["since"]) // 60))
    if w["host"]:
        if began and now - told.get(ip, 0) >= REMIND:
            told[ip] = now
            out.append(_ev("addr_dark_host", ip, w, **args))
        return out
    new = ent is None or ent["live"]        # an episode begins: from ok, or again after «снова принимает»
    if ent is None:
        if not began:
            return out
        if last6 is not None and last6(ip):
            if now - told.get(ip, 0) >= REMIND:                 # REV З-1: given, told once a day (as the host)
                told[ip] = now
                out.append(_ev("addr_dark", ip, w, files=files(ip), reminder=False, kept=True, last6=True, **args))
            return out
        ent = dk[ip] = {"since": r["since"], "at": now, "verdict": "dark", "said": False, "live": False, "ann": False}
    if new:
        ent["since"], ent["live"], ent["ann"] = r["since"], False, False
    # REV С-2, goAmnezia ga_edge_tick: an episode is told if the last word on the address is a day old; dark again
    # sooner — kept untold and told when it lasts longer; a told one — a reminder a day later
    if now - told.get(ip, 0) >= REMIND:
        out.append(_ev("addr_dark", ip, w, files=files(ip), reminder=ent["said"], kept=kept, **dict(args, since=ent["since"],
                       min=int(max(0, now - ent["since"]) // 60))))
        told[ip], ent["said"], ent["ann"] = now, True, True
    return out


def _kept_ips(st, p):
    """REV С-1: the addresses whose memory the guard keeps — the written elements of the give (``give.items_raw``),
    given this round or not (out of the cache for a round, no route, past ``V4_MAX``), and the IPs of the address for
    devices. The memory of an address goes only when it is deleted from the record."""
    from . import give
    return set(it["ip"] for it in give.items_raw(st)) | set(_host_ips(st, p["host"]))


def _sub_before(st, m, now):
    """Ш10 (REV-3317-IP2-Sh10 Н2): {ip: {device id: user id}} by the subscription on the same state just before the
    last boundary of the epoch of the rotation | None — no rotation, no boundary since it was switched on (or its
    period changed), the boundary older than ``QUIET_S``. A share of the subscription that fell against it fell by the
    rotation: the history of the address before is not its norm any more."""
    from . import give
    r = give.rotate_of(st, now)
    if r is None:
        return None
    at = r["next_at"] - r["every_d"] * DAY - 1
    if now - at > QUIET_S or give.rotate_of(st, at)["epoch"] == r["epoch"]:
        return None                         # the boundary is older than the delay of Р-35: a fall now is not of it
    return share(st, m, _pool_share(st, m, at))[2]


def _fell(pv, s):
    """Р-35: a share of ``pv`` devices fell to ``s`` — by ≥ ``DROP_SHARE`` % or below ``MIN_DEVS``."""
    return pv is not None and s < pv and (s < MIN_DEVS or (pv - s) * 100 >= pv * DROP_SHARE)


def _step(doc, st, m, sums, now, p, on, who, sub=None):
    from . import give, issued
    out = []
    watch = _watch(st, p)
    if m is not None:                       # REV С-1: no cache — what is gone is not known: nothing is forgotten
        keep = _kept_ips(st, p)
        for k in _SECTIONS:
            doc[k] = dict((ip, v) for ip, v in doc[k].items() if ip in keep)
        for ip in keep - set(watch):
            doc["ok_at"].pop(ip, None)      # out of the giving this round: back, it must work first (Р-35)
    for ip in [ip for ip in doc["dark"] if ip in watch and watch[ip]["host"]]:
        doc["dark"].pop(ip)                 # it became the address for devices: never taken out (Р-22)

    def w_of(ip):
        return watch.get(ip) or {"n": give.num_of(st, ip), "fam": give.fam(ip), "host": False}
    try:
        from . import subseen
        seen = subseen.load()
    except ImportError:
        seen = {}
    for ip, q in list(doc["quiet_until"].items()):
        if q.get("back") and not q.get("said"):
            q["said"] = True
            out.append(_ev("addr_back", ip, w_of(ip), by="button"))
        if now >= q["until"] or _fetched(q["users"], q["at"], seen):
            del doc["quiet_until"][ip]
            doc["ok_at"].pop(ip, None)      # Р-35: after the delay it must work again before it can go dark
    prev, prev_s = doc["share"], doc["sub"]
    sub = {} if sub is None else sub
    before = []
    for ip in watch if m is not None else ():   # no cache: the pool is the host alone — no share of it is news
        s, ss = len(on.get(ip, ())), len(sub.get(ip, ()))
        fell_s = _fell(prev_s.get(ip), ss)
        if _fell(prev.get(ip), s) or fell_s:    # Ш10: by the subscription alone too
            gone = None if MEM.who is None or MEM.subw is None else \
                (MEM.who.get(ip, set()) - who.get(ip, set())) | (MEM.subw.get(ip, set()) - set(sub.get(ip, {}).values()))
            _quiet(doc, ip, now, gone)
            if fell_s and not before:
                before.append(_sub_before(st, m, now))
            if fell_s and before[0] is not None and _fell(len(before[0].get(ip, ())), ss):
                doc["seen"][ip] = now       # REV-3317-IP2-Sh10 Н2: the rotation took its share — it learns anew
        prev[ip], prev_s[ip] = s, ss        # not given this round — its share as it was (REV С-1)
    fdoc = {}

    def files(ip):
        if "doc" not in fdoc:
            fdoc["doc"] = issued.load()
        return len(issued.devices_on(st, ip, doc=fdoc["doc"]))

    kept = not drop_on(st)                  # «Убирать замолчавшие» off: judged and told, never taken out
    acts6 = []

    def last6(ip):
        """REV З-1: no other IPv6 acts and stays given — ``ip`` is the floor of the family (the IPv4 has the host)."""
        if give.fam(ip) != 6:
            return False
        if not acts6:
            acts6.append([e["ip"] for e in give.items_of(st, m, auto=False)[1:] if e["fam"] == 6 and e["acts"]])
        return not any(x != ip and x not in doc["dark"] for x in acts6[0])

    learn = dict((ip, t) for ip, t in doc["seen"].items() if t <= now)     # a clock back: from the history (Н2)
    for f, ips in sorted(_families(sums).items()):
        ips = [ip for ip in ips if ip in MEM.hist]
        if len(ips) < 2:
            continue                        # Р-29: the guard judges inside a family of ≥ 2 addresses
        res = _verdicts(dict((ip, MEM.hist[ip]) for ip in ips), now,
                        dict((ip, len(on.get(ip, ()))) for ip in ips), learn)
        for ip in ips:
            if ip not in watch:
                continue                    # a neighbour (taken, not given): counted as one, not judged
            if res[ip]["first"] is not None:  # the start of learning: the history, or later — the rotation (Н2)
                doc["seen"][ip] = max(res[ip]["first"], learn.get(ip) or 0)
            if ip in doc["quiet_until"] and res[ip]["v"] != "unused":
                continue                    # not judged; nobody on it — the alarm goes silently, the delay or not
            out += _transit(doc, ip, res[ip], watch[ip], now, len(on.get(ip, ())), files, kept,
                            None if kept else last6)
    return out


def _families(sums):
    """The families with counters on ≥ 2 addresses (Р-29) -> {4: [ip], 6: [ip]}."""
    from . import give
    out = {}
    for ip in sums:
        if isinstance(ip, str) and _ip(ip) == ip:
            out.setdefault(give.fam(ip), []).append(ip)
    return dict((f, ips) for f, ips in out.items() if len(ips) >= 2)


def round(st, m, sums, now=None):                     # noqa: A001 — the name of the Ш8 contract
    """One round of the guard (the collector, every 120 s, after the counters): the ticks into the history, the
    shares, under ``edge.lock`` — read ``edge.json`` → verdicts → write (Р-21). -> [events] for ``res["events"]``:
    ``addr_dark {n, ip, fam, devs, files, since, min, reminder, kept, last6?}``, ``addr_back {n, ip, fam,
    by: button|traffic, kept?}`` (``kept`` — the address stays given: «Убирать замолчавшие» off or, ``last6``, the last
    IPv6 given),
    ``addr_dark_host {n, ip, fam, devs, since, min}``. No counters (a node with one address of a family) — nothing,
    no file. Never raises: a failure is a line of the journal and no events."""
    now = int(time.time() if now is None else now)
    if not isinstance(sums, dict) or not _families(sums):
        return []                                       # Р-29: no family of ≥ 2 addresses — no guard, no file
    try:
        if not MEM.loaded:
            load_history(None, now)
        _append(sums, now)
        _trim(now)
        p = _pool_share(st, m, now)
        on, who, sub = share(st, m, p)
        with _locked():
            doc = load_doc()
            events = _step(doc, st, m, sums, now, p, on, who, sub)
            _save(doc)
        if m is not None:
            MEM.who = who                               # no cache: the host alone — not who is where (REV С-1)
            MEM.subw = dict((ip, set(v.values())) for ip, v in sub.items())
        return events
    except Exception as e:                              # noqa: BLE001 — the guard never stops the collector
        util.log_tr("gw_edge.log.failed", err=type(e).__name__)
        return []


# ── «Вернуть» и «Убирать замолчавшие» (записи панели, CLI, MCP) ────────────

def _num_of(st, ip):
    from . import give
    return give.num_of(st, ip)


def back(runner, ip, want_ver=None, yes=False, dry=False, panel=False, now=None):
    """«Вернуть» (В3): the address the guard took out is given again — under ``edge.lock``: ``dark`` off, ``ok_at``
    None (it must work again before it can be taken out again, Р-35), ``quiet_until`` 48 h with the users of the
    address, ``told`` off (taken out again later — told at once: the owner's action undone is news). The state is not written (Р-21); ``want_ver`` — ``mip.addresses_ver`` (409 ``object_changed``). Devices
    whose files then wait for new settings — 409 ``confirm`` (``yes``). ``dry`` — «кому вернётся адрес»: ``changes``.
    ``now`` — the clock (the tests; the collector's rounds go by the same wall clock).
    -> {"ok", "ip", "n", "text", "warnings", "changes"}; dry — {"ok", "dry", "ver", "changes", "confirm"}."""
    from .. import state
    from ..errors import ConflictError
    from . import addresses, give, mip, policy_ops as pops
    ipc = give.canon(ip) if isinstance(ip, str) else None
    if ipc is None:
        raise pops.bad_field("ip")
    st = state.load()
    if not dry:
        mip.check_ver(st, want_ver)
    m = addresses.load_cache()
    doc = load_doc()
    n = _num_of(st, ipc)
    if ipc not in doc["dark"]:
        raise ConflictError(tr("gw_edge.err.not_dark", ip=ipc), data={"reason": "not_dark", "ip": ipc})
    before = dark(doc)
    after = dict((k, v) for k, v in before.items() if k != ipc)
    ch = give.changes(st, st, m, dark=(before, after))
    conf = [mip._reissue_text("gw_give.confirm.mode", ch)] if ch["reissue"] else []
    if dry:
        return {"ok": True, "dry": True, "ver": mip.addresses_ver(st), "changes": ch, "confirm": conf}
    cmd = "kaskadctl gw addresses back %s --yes" % ipc
    said = mip._confirm(conf, yes, mip._hint(cmd, panel))
    now = int(time.time() if now is None else now)
    _on, who, _sub = share(st, m, _pool_share(st, m, now))
    with _locked():
        doc = load_doc()
        doc["dark"].pop(ipc, None)
        doc["ok_at"].pop(ipc, None)
        doc["told"].pop(ipc, None)          # taken out again after «Вернуть» — news at once, not after a day
        _quiet(doc, ipc, now, who.get(ipc, set()), back=True)
        _save(doc)
    util.log_tr("gw_edge.log.back", ip=ipc, n=n if n is not None else "—")
    return {"ok": True, "ip": ipc, "n": n, "warnings": said, "changes": ch,
            "text": tr("gw_edge.back.done", num=_num_word(n), ip=ipc)}


def drop_on(st):
    """«Убирать замолчавшие» (``addresses.give.drop_dark``): no key — on (В1)."""
    from . import give
    v = give._give(st).get("drop_dark")
    return not (isinstance(v, dict) and v.get("on") is False)


def set_drop(runner, on, yes=False, want_ver=None, panel=False, dry=False):
    """``give.drop_dark`` — on (the key goes: on is the default) | off ``{"on": false}``; the giving changes at once
    (the addresses taken out come back or go). Devices with files that would wait — 409 ``confirm`` (``yes``). ``dry``
    — «Что изменится». -> {"ok", "drop_dark", "text", "warnings", "changes"}; dry — {"ok", "dry", "ver", "changes",
    "confirm"}."""
    import copy
    from . import addresses, give, mip, model, ops, policy_ops as pops
    if not isinstance(on, bool):
        raise pops.bad_field("drop_dark")
    m = addresses.load_cache()
    box = {}
    cmd = "kaskadctl gw addresses give --drop-dark %s --yes" % ("on" if on else "off")

    def mutate(new, sec):
        if not dry:
            mip.check_ver(new, want_ver)
        old = copy.deepcopy(new)
        g = model.gw(new)
        a = g.get("addresses") if isinstance(g.get("addresses"), dict) else {}
        rec = dict(a.get("give")) if isinstance(a.get("give"), dict) else {}
        if on:
            rec.pop("drop_dark", None)
        else:
            rec["drop_dark"] = {"on": False}
        if rec:
            a["give"] = rec
        else:
            a.pop("give", None)
        if a:
            g["addresses"] = a
        else:
            g.pop("addresses", None)
        ch = give.changes(old, new, m)
        conf = [mip._reissue_text("gw_give.confirm.mode", ch)] if ch["reissue"] else []
        box["confirm"], box["changes"] = conf, ch
        box["said"] = mip._confirm(conf, yes or dry, mip._hint(cmd, panel))
    if dry:
        _r, now, _copy = ops._dry_change(mutate)
        return {"ok": True, "dry": True, "ver": mip.addresses_ver(now), "changes": box.get("changes") or {},
                "confirm": box.get("confirm") or []}
    _, res = ops._change(runner, mutate)
    util.log_tr("gw_edge.log.drop", what=tr("gw_edge.drop." + ("on" if on else "off")))
    return {"ok": True, "drop_dark": on, "text": tr("gw_edge.drop.done_" + ("on" if on else "off")),
            "warnings": list(box.get("said") or []) + list((res or {}).get("warnings") or []),
            "changes": box.get("changes") or {}}


# ── слова событий (gw_live.event_text → said) ───────────────────────────────

def _num_word(n, lang=None):
    if isinstance(n, int) and not isinstance(n, bool):
        return tr("gw_edge.num", lang, n=n)
    return tr("gw_edge.num_host", lang)


def said(kind, a, lang=None):
    """The words of an event of the guard in ``lang`` from its codes (the feed, the bot, metrics.db). None — not ours."""
    if kind not in KINDS:
        return None
    a = a if isinstance(a, dict) else {}
    num, ip = _num_word(a.get("n"), lang), str(a.get("ip") or "—")
    kept = a.get("kept") is True                      # «Убирать замолчавшие» off: the address stays given
    if kind == "addr_back":
        if a.get("by") == "button":
            return tr("gw_edge.event.back_button", lang, num=num, ip=ip)
        return tr("gw_edge.event.back_traffic_kept" if kept else "gw_edge.event.back_traffic", lang, num=num, ip=ip)
    mins = a.get("min") if isinstance(a.get("min"), int) and not isinstance(a.get("min"), bool) else 0
    from .live import _dur
    quiet_for = _dur(mins * 60, lang)
    devs = trn("gw_edge.n.devs", int(a.get("devs") or 0), lang)
    if kind == "addr_dark_host":
        return tr("gw_edge.event.dark_host", lang, num=num, ip=ip, devs=devs, dur=quiet_for)
    files = int(a.get("files") or 0)
    if a.get("last6") is True:
        key = "gw_edge.event.dark_last6"                # REV З-1: the last IPv6 given stays given
    elif a.get("reminder"):
        key = "gw_edge.event.dark_again_kept" if kept else "gw_edge.event.dark_again"
    else:
        key = "gw_edge.event.dark_kept" if kept else "gw_edge.event.dark"
    text = tr(key, lang, num=num, ip=ip, devs=devs, dur=quiet_for)
    if files:
        text += " " + trn("gw_edge.n.files", files, lang)
    return text
