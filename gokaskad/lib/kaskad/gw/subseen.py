"""«Кто забрал новое» (3.3.7.17, SPEC-R4 §4.7; договор handoff/briefs/CONTRACT-3317-give.md §11).

Файл машины ``/var/lib/kaskad/gw/sub_seen.json`` (``paths.gw_var_dir()``; в копию не идёт, 0600, ``root``)::

    {"<user id>": {"at": unix-время, "n": [номера адресов в теле], "host": bool}}

``n`` — номера адресов, на которые вели строки тела последнего забора (и адрес для устройств, если у него есть
номер); ``host`` — в теле был адрес для устройств. Набор считает ``panel/userpage._plan_set`` по строкам рецептов и
двойникам так, как их разворачивает выдача, — одно правило и для записи забора, и для «Забрали новое» (``stats``).
Пишет только ``panel/userpage.subscription`` после сборки тела (не ``sub_plan``): не чаще раза в ``EVERY`` с на
пользователя, пока набор тот же; удалённые пользователи — вон при каждой записи. Ни токена, ни адреса запроса, ни
строк. Запись — под ``flock``, атомарно, 0600, как ``issued.json``. Чтение мягкое: битый файл — пусто, мусорные записи
пропускаются.

Читают: замки ТЗ §3.5 п. 4 (``users_on`` — ``mip._who_on``) и «Забрали новое: 7 из 9» (``stats`` — ``give.block``,
``GET /api/gw/addresses``). Откат на 3.3.7.16/15: файл не читается и не пишется (ТЗ §6.2)."""

import contextlib
import errno
import fcntl
import json
import os
import re
import time

from .. import paths, util
from . import model

NAME = "sub_seen.json"
EVERY = 600                       # с: тот же набор адресов — не чаще раза в 10 мин на пользователя
STALE_MAX = 5                     # «не забрали» в ответе страницы — не больше
N_MAX = 64                        # номеров в записи (реестр — не больше 64 пар)
LOCK_WAIT = 5.0
UID_RE = re.compile(r"u-[0-9a-f]{8}")


def path():
    return os.path.join(paths.gw_var_dir(), NAME)


def _lock_path():
    return os.path.join(paths.gw_run_dir(), "sub_seen.lock")


@contextlib.contextmanager
def _locked(wait=LOCK_WAIT):
    """flock of the read-modify-write of the file (fetches of several users at once) — as ``issued._locked``."""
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


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 9999


def _ns(v):
    """Numbers of the addresses: whole, 1..9999, each once, in order; ≤ ``N_MAX``."""
    return sorted(set(x for x in v if _int(x)))[:N_MAX] if isinstance(v, (list, tuple, set)) else []


def _rec(r):
    """One record -> {"at", "n", "host"} or None (rubbish)."""
    if not isinstance(r, dict):
        return None
    at = r.get("at")
    if not isinstance(at, int) or isinstance(at, bool) or at < 0:
        return None
    return {"at": at, "n": _ns(r.get("n")), "host": r.get("host") is True}


def load():
    """{user id: {"at", "n", "host"}} of the file; a broken file — {}."""
    try:
        doc = json.loads(util.read_text(path()) or "{}")
    except (ValueError, OSError):
        return {}
    out = {}
    for uid, r in doc.items() if isinstance(doc, dict) else ():
        rec = _rec(r)
        if isinstance(uid, str) and UID_RE.fullmatch(uid) and rec is not None:
            out[uid] = rec
    return out


def record(uid, ns, host, keep=None, now=None):
    """The fetch of ``uid`` gave a body on the addresses ``ns`` (numbers) and, ``host``, on the address for devices.
    Written when the user has no record, the set changed, or ``EVERY`` s passed since the last write; ``keep`` — the
    ids of the users there are (the others go out with the write; None — all stay). -> True — written."""
    if not isinstance(uid, str) or not UID_RE.fullmatch(uid):
        return False
    now = int(time.time() if now is None else now)
    rec = {"at": now, "n": _ns(ns), "host": host is True}
    old = load().get(uid)
    if old is not None and old["n"] == rec["n"] and old["host"] == rec["host"] and 0 <= now - old["at"] < EVERY:
        return False
    keep = None if keep is None else set(x for x in keep if isinstance(x, str))
    with _locked():
        doc = load()
        old = doc.get(uid)
        if old is not None and old["n"] == rec["n"] and old["host"] == rec["host"] and 0 <= now - old["at"] < EVERY:
            return False                                   # another fetch of the same user wrote it meanwhile
        doc[uid] = rec
        out = dict((k, v) for k, v in sorted(doc.items()) if keep is None or k in keep or k == uid)
        util.atomic_write(path(), json.dumps(out, sort_keys=True) + "\n", 0o600)
    return True


def users_on(st, n, doc=None):
    """The users whose last fetch carried the address ``n`` -> [user id] in the order of the users (ТЗ §3.5 п. 4). A
    record with ``host`` counts for the number the address for devices has now (it had none at that fetch)."""
    from . import give
    if not _int(n):
        return []
    doc = load() if doc is None else doc
    ip = give.canon(model.public_host(st).strip())
    host_n = give.num_of(st, ip) if ip else None
    out = []
    for u in model.users(st):
        rec = doc.get(u.get("id"))
        if rec is not None and (n in rec["n"] or (rec["host"] and n == host_n)):
            out.append(u["id"])
    return out


def stats(st, m=None, now=None):
    """«Забрали новое» of the page «Адреса» -> {"since", "fresh", "total", "stale": [{"id", "name", "days"}]} | None:
    of the users on whose subscription carries devices and who have fetched it since 3.3.7.17 (a record), ``fresh`` —
    those whose last fetch carried the addresses their body has now (``panel/userpage.addr_sets``: the same rule as
    the record), ``stale`` — the others, the longest not fetched first (≤ ``STALE_MAX``; ``days`` since their last
    fetch); ``since`` — the earliest of these fetches (the counts are known from then). Never raises: None — not known
    (said in the journal). ``m`` — the cache of the addresses (None — read)."""
    try:
        from ..panel import userpage                   # one rule with the build of the body (layer: as mip → panel.conf)
        want = userpage.addr_sets(st, m)
        doc = load()
        now = time.time() if now is None else now
        fresh, stale, since = 0, [], None
        for u in model.users(st):
            uid = u.get("id")
            rec = doc.get(uid)
            if rec is None or uid not in want:
                continue
            since = rec["at"] if since is None else min(since, rec["at"])
            if rec["n"] == want[uid]["n"] and rec["host"] == want[uid]["host"]:
                fresh += 1
            else:
                stale.append({"id": uid, "name": u.get("name") or "", "days": int(max(0, now - rec["at"]) // 86400),
                              "_at": rec["at"]})
        stale.sort(key=lambda x: (x["_at"], x["id"]))
        for x in stale:
            x.pop("_at")
        return {"since": since, "fresh": fresh, "total": fresh + len(stale), "stale": stale[:STALE_MAX]}
    except Exception as e:                             # noqa: BLE001 — the page of the addresses never fails for it
        util.log_tr("gw_sub.log.seen_failed", err=type(e).__name__)
        return None
