"""«На каком адресе файл устройства» (3.3.7.17, SPEC-R4 §4.6; договор handoff/briefs/CONTRACT-3317-give.md §7).

Файл машины ``/var/lib/kaskad/gw/issued.json`` (``paths.gw_var_dir()``; в копию не идёт, 0600, ``root``)::

    {"<device id>": {"<kind>": {"ip": "192.0.2.20" | "2001:db8:10::5" | null, "n": N | null, "at": unix-время,
                                "v6": "fdXX:XXXX:XXXX::/48"}}}      ← V6T: только если в файле есть IPv6 устройств

``ip`` = null — выдано на адрес для устройств, когда он домен. Пишет только ``ops.mark_given`` (выдача с ``mark=True``
и бот после показа, шаг Ш2); забор подписки и «Как увидит приложение» не пишут. Нет записи (файл выдан до 3.3.7.17 или
не выдавался) — вызывающий считает адрес для устройств. Ш1 — формат и чтение; Ш2 — запись (``record``, под ``flock``
как ``reissue.json``, атомарно, 0600) и вычисляемые пометки «выдать заново» ``host`` (``host_marks``: в
``reissue.json`` они не хранятся, Р-20, REV С-2 — их сливает ``reissue.waiting``). Чтение мягкое: битый файл — пусто,
мусорные записи пропускаются.

``v6`` (V6T, REV-3317-V6T-V3 №3) — префикс V6T, чей IPv6 устройства несёт выданный файл (WireGuard/AmneziaWG — адрес
``/128``, OpenVPN — файл без ``block-ipv6``; ``file6`` адаптера в момент выдачи); нет поля — в файле IPv6 нет. По нему
мягкую пометку ``v6`` ставят только тем, у кого IPv6 в файле нет (``without6``). Прежние версии поле не читают."""

import contextlib
import errno
import fcntl
import ipaddress
import json
import os
import time

from .. import paths, util
from . import addresses, model

NAME = "issued.json"
LOCK_WAIT = 5.0


def path():
    return os.path.join(paths.gw_var_dir(), NAME)


def _lock_path():
    return os.path.join(paths.gw_run_dir(), "issued.lock")


@contextlib.contextmanager
def _locked(wait=LOCK_WAIT):
    """flock of the read-modify-write of the file (the issue of the panel, the bot and the CLI write it without the lock
    of the state) — as ``reissue._locked``. Not got in ``wait`` s — OSError(EAGAIN): the issue says it in the journal."""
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


def _ip(x):
    """A canonical public IPv4/IPv6 or None (``addresses``: IPv4 ``is_public4``, IPv6 ``canon6`` + ``is_public6``)."""
    if not isinstance(x, str):
        return None
    v4 = addresses._v4(x.strip())
    if v4 is not None:
        return str(v4) if addresses.is_public4(str(v4)) else None
    c = addresses.canon6(x.strip().strip("[]"))
    return c if c and addresses.is_public6(c) else None


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 1 else None


_ULA = ipaddress.IPv6Network("fd00::/8")


def _v6(x):
    """The prefix of V6T (a /48 inside fd00::/8, canonical) or None (no field, rubbish)."""
    try:
        n = ipaddress.IPv6Network(x) if isinstance(x, str) else None
    except ValueError:
        return None
    return str(n) if n is not None and n.prefixlen == 48 and n.subnet_of(_ULA) else None


def _rec(r):
    """One record of the file -> {"ip", "n", "at"[, "v6"]} or None (rubbish). ``v6`` rubbish — as no field."""
    if not isinstance(r, dict):
        return None
    ip = _ip(r.get("ip")) if r.get("ip") is not None else None
    if r.get("ip") is not None and ip is None:
        return None
    at = r.get("at")
    out = {"ip": ip, "n": _int(r.get("n")), "at": at if isinstance(at, int) and not isinstance(at, bool) else None}
    v6 = _v6(r.get("v6"))
    if v6 is not None:
        out["v6"] = v6
    return out


def load():
    """{device id: {kind: {"ip", "n", "at"}}} of the file; a broken file — {}."""
    try:
        doc = json.loads(util.read_text(path()) or "{}")
    except (ValueError, OSError):
        return {}
    out = {}
    for dev, kinds in doc.items() if isinstance(doc, dict) else ():
        if not isinstance(dev, str) or not isinstance(kinds, dict):
            continue
        for kind, r in kinds.items():
            rec = _rec(r)
            if isinstance(kind, str) and kind in model.INBOUND_KINDS and rec is not None:
                out.setdefault(dev, {})[kind] = rec
    return out


def of(st, dev_id, kind, doc=None):
    """The record of the file of ``dev_id`` × ``kind`` -> {"ip", "n", "at"[, "v6"]} | None (no record: the caller takes the
    address for devices). ``doc`` — ``load()`` already read (one read per build)."""
    doc = load() if doc is None else doc
    return (doc.get(dev_id) or {}).get(kind)


def _who(st, d):
    u = model.find_user(st, d.get("user")) or {}
    return {"device": {"id": d.get("id"), "name": d.get("name")}, "user": {"id": u.get("id"), "name": u.get("name")}}


def devices_on(st, ip, host=False, doc=None):
    """Devices with a file on ``ip`` (canonical): [{"device": {"id", "name"}, "user": {"id", "name"}, "kinds": [kind]}]
    in the order of the devices, only the kinds of their ``access``. ``host`` — ``ip`` is the address for devices: a
    device × kind without a record counts as on it (SPEC-R4 §4.6)."""
    doc = load() if doc is None else doc
    out = []
    for d in model.devices(st):
        kinds = []
        for kind in d.get("access") or []:
            rec = of(st, d.get("id"), kind, doc)
            if (rec is None and host) or (rec is not None and rec["ip"] == ip and ip is not None) or \
                    (rec is not None and rec["ip"] is None and host):
                kinds.append(kind)
        if kinds:
            out.append(dict(_who(st, d), kinds=kinds))
    return out


# ── запись (Ш2) ─────────────────────────────────────────────────────────────

def _of_el(el):
    """The record of an element of the giving (``give.endpoint``): ``ip`` — its public IP, None for the address for
    devices written as a domain (or as a private literal: never a member, the address for devices all the same)."""
    el = el if isinstance(el, dict) else {}
    return {"ip": _ip(el.get("ip")), "n": _int(el.get("n"))}


def _file6(st, d, kind):
    """The prefix of V6T whose IPv6 the file of ``d`` × ``kind`` issued now carries (``file6`` of the adapter: WireGuard,
    AmneziaWG, OpenVPN), None — none (another kind, IPv6 not given; a failure — as none: at worst a soft mark more)."""
    try:
        from . import registry
        f = getattr(registry.get(kind), "file6", None)
        return _v6(f(st, d)) if f is not None else None
    except Exception:                                  # noqa: BLE001 — the address of the file is written all the same
        return None


def without6(kind, ids, pfx=None, doc=None):
    """The ids of ``ids`` whose file of ``kind`` carries no IPv6 of V6T (no record: issued before 3.3.7.17 or never;
    issued while IPv6 was not given) — with ``pfx``, no IPv6 of this prefix (WireGuard/AmneziaWG write the address
    itself; OpenVPN takes the one the server pushes: ``pfx`` None). REV-3317-V6T-V3 №3: the soft mark ``v6`` only
    for them."""
    doc = load() if doc is None else doc
    want = _v6(pfx) if pfx is not None else None
    out = []
    for i in ids or []:
        v6 = ((doc.get(i) or {}).get(kind) or {}).get("v6")
        if v6 is None or (want is not None and v6 != want):
            out.append(i)
    return out


def record(st, dev_id, kind, el=None, now=None):
    """«Выдали» (``ops.mark_given``): the file of ``dev_id`` × ``kind`` is on ``el`` (``give.endpoint`` of the issue;
    None — counted here on the state and the cache of now: the bot calls ``mark_given`` after the records went) and
    carries IPv6 of the prefix ``v6`` (V6T, ``_file6``; no field — none). Under the lock, atomic, 0600; removed devices
    and kinds without access go with every write. ``st`` None — read. -> the record written, None — no such device or
    kind (nothing written)."""
    if st is None:
        from .. import state
        st = state.load()
    d = next((x for x in model.devices(st) if x.get("id") == dev_id), None)
    if d is None or kind not in (d.get("access") or []) or kind not in model.INBOUND_KINDS:
        return None
    if el is None:
        from . import give
        el = give.endpoint(st, addresses.load_cache(), d, kind)
    rec = dict(_of_el(el), at=int(time.time()) if now is None else int(now))
    v6 = _file6(st, d, kind)
    if v6 is not None:
        rec["v6"] = v6
    acc = dict((x.get("id"), set(x.get("access") or [])) for x in model.devices(st))
    with _locked():
        doc = load()
        doc.setdefault(dev_id, {})[kind] = rec
        out = {}
        for dev, kinds in sorted(doc.items()):
            keep = dict((k, r) for k, r in sorted(kinds.items()) if k in acc.get(dev, ()))
            if keep:
                out[dev] = keep
        util.atomic_write(path(), json.dumps(out, sort_keys=True) + "\n", 0o600)
    return rec


# ── вычисляемые пометки «выдать заново» host (Ш2, ТЗ §4.6) ──────────────────

def host_marks(st, m, doc=None, pool=None):
    """{kind: {device id: {"hard", "was": {"n", "fam"}, "now": {"n", "fam"}}}} — the devices whose file (``issued.json``;
    no record — the address for devices) is on another address than the giving gives them now (``give.endpoint``). The
    address of the file not taken any more (not in ``in`` / ``in6``, gone from the machine by the cache) — ``hard``; still
    taken (a pin, the mode, the mix, «резерв») — soft. Counted at every read, never stored (Р-20): a role or a mode back —
    the mark goes by itself; only an issue that writes the file takes it away. The same rule as ``give.changes``
    (``changes.reissue``). Kinds — those of the device's ``access`` the server has on (an issue of another one is
    refused anyway). ``m`` — the cache (one read per call of the caller). Р-23 (Ш9): no mark when the file is on the
    address of the pool without the guard «замолчал» (``auto=False``) either — what the guard takes out marks no file."""
    from . import give
    p = give.pool(st, m) if pool is None else pool
    raw = give.raw_pool(st, m, p)
    doc = load() if doc is None else doc
    on = set(model.enabled_kinds(st))
    host = p["host"]
    out = {}
    for d in model.devices(st):
        for kind in d.get("access") or []:
            if kind not in on:
                continue
            rec = of(st, d.get("id"), kind, doc)
            fid = give._file_id(rec, p)
            now = give.endpoint(st, m, d, kind, p)
            if now["id"] == fid or (raw is not p and give.endpoint(st, m, d, kind, raw)["id"] == fid):
                continue
            if rec is not None and rec["ip"] is not None:
                was = {"n": rec["n"], "fam": give.fam(rec["ip"])}
            else:
                was = {"n": host["n"], "fam": host["fam"]}
            out.setdefault(kind, {})[d.get("id")] = {"hard": not give._accepted(st, m, fid, p), "was": was,
                                                     "now": {"n": now["n"], "fam": now["fam"]}}
    return out
