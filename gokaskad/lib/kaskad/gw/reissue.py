"""«Ждут новых настроек» для всех протоколов (3.3.7.15 F1, PLAN-n13 Ш1) — единственный владелец reissue.json.

Устройство помечается, когда сервер сменил то, что записано в выданных ему настройках: порт (``port``), MTU
(``mtu``), параметры S3/S4 линии AmneziaWG 2.0 (``s4``), сеть протокола (``net``, при возврате F5), IPv6 устройств
(``v6``, V6T: в выданных настройках его нет). Жёсткая пометка — «не подключится — выдайте заново» (порт, S4, сеть),
мягкая — «желательно выдать заново» (MTU и IPv6: со старыми настройками устройство подключается). Карточка Обзора и строка бота — только по жёстким.

Файл ``/etc/kaskad/gw/reissue.json`` (0600) — прежний, формат расширен::

    {"wg": ["d-…"], "sstp": ["d-…"], …,                          ← жёсткие пометки, по видам (как в 3.3.7.14)
     "why": {kind: {id: {"what": ["port", "mtu"], "hard": true, "at": {"port": ts, "mtu": ts},
                         "inst": ["udp"],                         ← OpenVPN: экземпляры, чей порт сменили
                         "by": "a-3f2c…",                         ← id применения F3 («Вернуть прежние»)
                         "had": {"port": 34738, "mtu": 1420},     ← 3.3.7.25: что в файле устройства (ниже)
                         "was": {…}}}}}                           ← пометка до этого применения (без своего «was»)

Чтение мягкое: незнакомое отбрасывается. Прежний файл (только WG-виды, без ``why``) — жёсткие ``mtu``, так его
показывала 3.3.7.14. Откат на 3.3.7.14/13: ``mtu._marks`` берёт только WG-виды и их списки — ``why`` и другие виды
не видит, при своей записи отбрасывает; списки несут только жёсткие пометки, так что старая версия не показывает
мягкие как «ждут». Теряются только подсказки, ошибок нет.

Снимают пометку: выдача (``issued`` — ``ops.issue`` с ``mark=True``: «Выдать», файл со страницы /p/, «Скачать мои
новые настройки» F7 перед применением тех же изменений — ``ops._preview_given``, если после F7 устройству не
выдавали текущие — ``ops._preview_forget``, П8; подписка и «Показать» на /p/ —
``mark=False``, не снимают), «Вернуть прежние» (``drop_by``) и — только ``port`` — первое подключение на новом порту
(``seen``, круг сборщика): AmneziaWG — рукопожатие пира позже смены (порт AWG меняется перезапуском службы, старая
сессия рвётся — стенд T-3315 2.3); VLESS, Hysteria2, OpenVPN (только экземпляр, чей порт сменили), OpenConnect, SSTP
— сессия в круге позже смены + 30 с (смена порта у них — перезапуск службы). У WireGuard и SOCKS5 ``port`` снимает
только выдача (``PORT_BY_ISSUE_KINDS``): порт WG меняется ``syncconf`` без перезапуска, живая сессия сама переезжает на
новый порт роумингом (сервер шлёт с нового порта, клиент принимает — П4), рукопожатие позже смены есть, а в
сохранённых настройках устройства — прежний порт; у SOCKS5 сессий по устройствам нет. ``mtu``, ``s4``, ``net`` сессия
не снимает: со старым MTU устройство подключается, рукопожатие не доказывает новый Address.
``v6`` (V6T) ставится только тем, у кого в выданном файле IPv6 нет (``issued.without6``), и снимается, когда IPv6
устройствам протокола больше не выдаётся (``drop_what``: WireGuard/AmneziaWG — ушёл ADDR6, OpenVPN — ушёл push IPv6).

``had`` (3.3.7.25, стенд 3.3.7.23 E-a): the port fields (``port``, ``udp_port``, ``tcp_port``) and ``mtu`` the device's
file carries — the values before the change that first marked ``port``/``mtu`` (a device without that mark carries the
values of the inbound). ``mark`` with ``values`` (the settings application and its undo, gw/ops.py) skips a device whose
file carries the values of now again — the port or the MTU set back by hand — and takes ``port``/``mtu`` off its mark.
A mark without ``had`` for its ``port``/``mtu`` (written before 3.3.7.25 or by another path) — the value unknown: kept
until an issue, as before. Older versions drop ``had`` at their write (unknown key) — then unknown too. «Показать» on
/p/ and the subscription (``ops.issue`` with ``mark=False``) give the values of now without «выдали»: ``fetched`` drops
``had`` — the device may carry either, unknown (REV-25-ui С-1: a QR scanned on the new port, then the port set back by
hand, must still name the device).

Удалённые устройства и устройства без доступа к виду отбрасываются при показе и при каждой записи.
"""

import contextlib
import errno
import fcntl
import ipaddress
import json
import os
import time

from .. import paths, util

# ``link`` (3.3.7.17, стык С-5 SPEC-TT): в ссылке устройства сменилось то, что сервер не пишет портом и адресом, —
# главный хост или сертификат TrustTunnel (gw/inbounds/tt.py ``mark_link``, «на 443», HTTP/3); снимает только выдача
# ``v6`` — V6T (SPEC-V6T §7.2, стык С-V3): мягкая, «для IPv6 выдать заново»
WHATS = ("port", "mtu", "s4", "net", "link", "v6")
HARD_WHAT = ("port", "s4", "net", "link")    # без новых настроек не подключится
HANDSHAKE_KINDS = ("wg", "awg1", "awg2", "awg3")
NO_SESSION_KINDS = ("socks5", "tt")          # сессий по устройствам нет: снимает только выдача
PORT_BY_ISSUE_KINDS = ("wg",) + NO_SESSION_KINDS  # «сменился порт» снимает только выдача (WG — роуминг, П4/П5 З-1)
VALUE_WHAT = ("port", "mtu")                 # 3.3.7.25 E-a: what the device's file carries as a value (``had``)
HAD_FIELDS = ("port", "udp_port", "tcp_port", "mtu")
GROWTH_KINDS = ("vless", "hy2")              # сессия xray — по росту счётчиков: доказывает только рост (``last``)
PORT_GRACE = 30                              # с: сессия круга позже смены порта + столько — уже на новом порту
OVPN_POOLS = {"udp": "ovpn_u", "tcp": "ovpn_t"}
LOCK_WAIT = 5.0
WHY = "why"

_SEEN = {"sig": None, "port": True}          # (mtime_ns, size) файла и «есть пометка port, которую снимает сессия»


def path():
    return os.path.join(paths.gw_dir(), "reissue.json")


def _lock_path():
    return os.path.join(paths.gw_run_dir(), "reissue.lock")


@contextlib.contextmanager
def _locked(wait=LOCK_WAIT):
    """flock чтения-записи файла: его пишут выдача (без блокировки state), применения и сборщик. Не дождались —
    OSError(EAGAIN): сборщик пропускает круг, остальные получают ошибку (выдача её только пишет в журнал)."""
    d = paths.gw_run_dir()
    util.ensure_dir(d, 0o700)
    fd = os.open(_lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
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


def _now():
    return int(time.time())


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _what_of(field):
    """The reason a value field of ``had`` belongs to: ``mtu`` or ``port`` (every port field)."""
    return "mtu" if field == "mtu" else "port"


def _clean_mark(m, nested=True):
    """Пометка из файла -> {"what", "hard", "at", ["inst"], ["by"], ["had"], ["was"]} или None (мусор)."""
    if not isinstance(m, dict):
        return None
    what = [w for w in WHATS if w in (m.get("what") if isinstance(m.get("what"), list) else [])]
    if not what:
        return None
    at = m.get("at") if isinstance(m.get("at"), dict) else {}
    out = {"what": what, "hard": m.get("hard") is True,
           "at": dict((w, _int(at.get(w))) for w in what if _int(at.get(w)) is not None)}
    inst = [i for i in OVPN_POOLS if i in (m.get("inst") if isinstance(m.get("inst"), list) else [])]
    if inst:
        out["inst"] = inst
    if isinstance(m.get("by"), str) and m["by"]:
        out["by"] = m["by"]
    had = m.get("had") if isinstance(m.get("had"), dict) else {}
    had = dict((f, had[f]) for f in HAD_FIELDS if _what_of(f) in what and _int(had.get(f)) is not None)
    if had:
        out["had"] = had
    if nested and m.get("was") is not None:
        was = _clean_mark(m.get("was"), nested=False)
        if was is not None:
            out["was"] = was
    return out


def load():
    """{kind: {id: mark}} из файла. Прежний формат (списки без ``why``) — жёсткие ``mtu``."""
    try:
        doc = json.loads(util.read_text(path()) or "{}")
    except ValueError:
        return {}
    if not isinstance(doc, dict):
        return {}
    why = doc.get(WHY) if isinstance(doc.get(WHY), dict) else {}
    out = {}
    for kind, ids in doc.items():
        if kind == WHY or not isinstance(ids, list):
            continue
        for i in ids:
            if isinstance(i, str) and i:
                out.setdefault(kind, {})[i] = {"what": ["mtu"], "hard": True, "at": {}}
    for kind, recs in why.items():
        if not isinstance(kind, str) or not isinstance(recs, dict):
            continue
        for i, m in recs.items():
            m = _clean_mark(m)
            if isinstance(i, str) and i and m is not None:
                out.setdefault(kind, {})[i] = m
    return out


def _access(st):
    """{device id: set of kinds it has access to} — None, если состояния нет (тогда не чистим)."""
    if st is None:
        try:
            from .. import state
            st = state.load()
        except Exception:                      # noqa: BLE001 — без состояния пометки не трогаем
            return None
    from . import model
    try:
        return dict((d.get("id"), set(d.get("access") or [])) for d in model.devices(st) if isinstance(d, dict))
    except Exception:                          # noqa: BLE001
        return None


def _prune(marks, st):
    acc = _access(st)
    if acc is None:
        return marks
    return dict((k, dict((i, m) for i, m in recs.items() if k in acc.get(i, ()))) for k, recs in marks.items())


def _save(marks, st=None):
    """Записать (только если что-то есть или файл уже есть): списки — жёсткие пометки, ``why`` — все."""
    marks = dict((k, v) for k, v in _prune(marks, st).items() if v)
    if not marks and util.read_text(path()) is None:
        return
    doc = {}
    why = {}
    for kind, recs in sorted(marks.items()):
        # пометка только ``link`` — не в списке: версия до 3.3.7.17 читает списки без своего ``why`` как жёсткие «MTU»
        # (откат, SPEC-TT §7: «незнакомое отбрасывается»); эта версия берёт её из ``why``
        hard = sorted(i for i, m in recs.items() if m["hard"] and any(w != "link" for w in m["what"]))
        if hard:
            doc[kind] = hard
        why[kind] = dict((i, m) for i, m in sorted(recs.items()))
    if why:
        doc[WHY] = why
    if not os.path.isdir(paths.gw_dir()):
        os.makedirs(paths.gw_dir(), 0o700)
    util.atomic_write(path(), json.dumps(doc, sort_keys=True) + "\n", 0o600)


def _hard_of(what):
    return any(w in HARD_WHAT for w in what)


def _merge(old, what, hard, by, now, inst, new_had=None):
    """Новая пометка поверх прежней: устройства и ``what`` — объединение, ``hard`` не понижается, ``at`` того, что
    сменили сейчас, — сейчас. С ``by`` прежняя пометка (без своего «was») запоминается для «Вернуть прежние»; без
    ``by`` пометка больше не «чистая» одного применения — ``by`` и ``was`` снимаются. ``new_had`` — the values the
    device's file carries (``carried``) for the reasons marked now."""
    base = old or {"what": [], "hard": False, "at": {}}
    out = {"what": [w for w in WHATS if w in base["what"] or w in what],
           "hard": bool(base["hard"] or hard), "at": dict(base.get("at") or {})}
    for w in what:
        out["at"][w] = now
    ins = [i for i in OVPN_POOLS if i in (base.get("inst") or []) or i in (inst or [])]
    if ins:
        out["inst"] = ins
    had = dict((f, v) for f, v in (base.get("had") or {}).items() if _what_of(f) in out["what"])
    had.update(dict((f, v) for f, v in (new_had or {}).items() if _what_of(f) in out["what"]))
    if had:
        out["had"] = had
    if by:
        out["by"] = by
        if old is not None:
            out["was"] = dict((k, v) for k, v in old.items() if k != "was")
    return out


def carried(m, w, before):
    """The values of ``w`` (``port``/``mtu``) the device's file carries: {field: value}; None — unknown. ``m`` — its
    mark now (None — none), ``before`` — {field: value} of the fields the change sets, before it. Without the reason
    ``w`` the file carries the values of the inbound (an issue, a session on the new port took it off or it never was);
    with it — ``had`` (a field not changed since — the value before this change); ``w`` without ``had`` — unknown."""
    now = dict((f, v) for f, v in (before or {}).items() if _what_of(f) == w)
    if m is None or w not in m["what"]:
        return now
    had = dict((f, v) for f, v in (m.get("had") or {}).items() if _what_of(f) == w)
    if not had:
        return None
    for f, v in now.items():
        had.setdefault(f, v)
    return had


def _needs(m, what, values):
    """-> (the reasons the device needs, the values its file carries for them). ``values`` — (before, after):
    {field: value} of the changed fields before the change and of every port field and the MTU after it. A reason of
    ``VALUE_WHAT`` whose carried values are all those of after is not needed (E-a)."""
    if values is None:
        return list(what), {}
    before, after = values
    need, had = [], {}
    for w in what:
        c = carried(m, w, before) if w in VALUE_WHAT else None
        if c and all(after.get(f) == v for f, v in c.items()):
            continue
        need.append(w)
        had.update(c or {})
    return need, had


def _hard_need(need, what, hard):
    """Whether a change (``what``, ``hard``) leaves a device that needs ``need`` of it without a connection: all of it
    — ``hard`` of the change; a part (the rest its file carries again, E-a) — only with a hard reason left (REV-25-ui
    З-2: the port set back and a new MTU in one application — «желательно», not «не подключится»)."""
    return bool(hard) if len(need) == len(what) else bool(hard and _hard_of(need))


def _mark_one(m, what, hard, by, now, inst, values):
    """The mark of one device after a change (``mark``) -> (the mark or None, the reasons marked now). Without
    ``values`` — the merge of 3.3.7.15. With them a reason its file carries the values of again (E-a) is taken off
    (``hard`` — from what stays, ``inst`` with ``port``); with ``by`` the mark before is kept for «Вернуть прежние»."""
    need, had = _needs(m, what, values)
    gone = [w for w in what if w not in need and m is not None and w in m["what"]]
    base = m
    for w in gone:
        base = _without(base, w) if base is not None else None
    if gone and base is not None:
        base = dict((k, v) for k, v in base.items() if k not in ("by", "was"))
        base["hard"] = bool(m["hard"] and _hard_of(base["what"]))
        if "port" in gone:
            base.pop("inst", None)
    if not need:
        new = base
    else:
        new = _merge(base, need, _hard_need(need, what, hard), None if gone else by, now, inst, had)
    if new is not None and by and gone:
        new["by"] = by
        if m is not None:
            new["was"] = dict((k, v) for k, v in m.items() if k != "was")
    return new, need


def mark(kind, ids, what, hard, by=None, now=None, inst=None, st=None, values=None):
    """Устройствам ``ids`` нужны новые настройки ``kind``: ``what`` — что сменилось, ``hard`` — без них не
    подключится, ``by`` — id применения F3, ``inst`` — экземпляры OpenVPN, чей порт сменили. -> отмеченные id.
    ``host`` («адрес в настройках сменился», 3.3.7.17) не хранится — его считает ``issued.host_marks`` при чтении
    (Р-20, REV С-2): ValueError. ``values`` (3.3.7.25 E-a) — (before, after) of ``_needs``: a device whose file carries
    the port/MTU of now again is not marked for it, and that reason leaves its mark (not in the ids returned)."""
    return list(mark_each(kind, ids, what, hard, by=by, now=now, inst=inst, st=st, values=values))


def mark_each(kind, ids, what, hard, by=None, now=None, inst=None, st=None, values=None):
    """``mark`` -> {id: hard} of the devices marked now, in the order of ``ids``: whether this change leaves each without
    a connection (``_hard_need`` — the words of the answer per device, REV-25-ui З-2)."""
    if "host" in (what or []):
        raise ValueError("reissue: the mark «host» is counted at every read (issued.host_marks), never stored")
    what = [w for w in WHATS if w in (what or [])]
    ids = [i for i in ids or [] if isinstance(i, str) and i]
    if not what or not ids:
        return {}
    now = _now() if now is None else int(now)
    got = {}
    with _locked():
        marks = load()
        recs = marks.setdefault(kind, {})
        for i in ids:
            new, need = _mark_one(recs.get(i), what, hard, by, now, inst, values)
            if new is None:
                recs.pop(i, None)
            else:
                recs[i] = new
            if need:
                got[i] = _hard_need(need, what, hard)
        _save(marks, st)
    return got


def would_mark(kind, ids, what, values, hard):
    """{id: hard} ``mark_each`` with these ``values`` would give — for «Что изменится» (nothing written)."""
    what = [w for w in WHATS if w in (what or [])]
    if not what:
        return {}
    recs = load().get(kind, {})
    out = {}
    for i in ids or []:
        need = _needs(recs.get(i), what, values)[0]
        if need:
            out[i] = _hard_need(need, what, hard)
    return out


def fetched(kind, dev_id, st=None):
    """The settings of ``kind`` left the server for ``dev_id`` with no «выдали» (``ops.issue`` with ``mark=False``:
    «Показать» on /p/, the subscription — REV-25-ui С-1): the device may have taken the values of now or still carry
    those of ``had`` — unknown, so ``had`` goes (from the mark and its ``was``) and the mark stays until an issue, as a
    mark of an older version. Written only while there is a ``had`` (the refresh of a subscription writes at most once).
    -> True when written. OSError/ValueError — to the caller (a fetch never fails on it)."""
    if not _with_had(load().get(kind, {}).get(dev_id)):  # every item of a subscription asks: the lock only when needed
        return False
    with _locked():
        marks = load()
        m = marks.get(kind, {}).get(dev_id)
        if not _with_had(m):
            return False
        marks[kind][dev_id] = _no_had(m)
        _save(marks, st)
    return True


def _with_had(m):
    return m is not None and bool(m.get("had") or (m.get("was") or {}).get("had"))


def _no_had(m):
    out = dict((k, v) for k, v in m.items() if k != "had")
    if out.get("was") is not None:
        out["was"] = _no_had(out["was"])
    return out


def issued(kind, dev_id, st=None):
    """Выдали настройки ``kind`` устройству — снимается всё у пары."""
    with _locked():
        marks = load()
        if dev_id not in marks.get(kind, {}):
            return False
        marks[kind].pop(dev_id, None)
        _save(marks, st)
    return True


def drop_by(kind, by, st=None):
    """«Вернуть прежние»: пометки применения ``by`` — назад к тому, что было до него (или сняты). -> их id."""
    if not by:
        return []
    with _locked():
        marks = load()
        got = []
        for i, m in list(marks.get(kind, {}).items()):
            if m.get("by") != by:
                continue
            got.append(i)
            if m.get("was"):
                marks[kind][i] = m["was"]
            else:
                marks[kind].pop(i)
        if got:
            _save(marks, st)
    return got


def _without(m, what):
    """Пометка без причины ``what`` (и её ``at``, и в ``was``) или None — других причин нет. ``hard`` не меняется: снимают
    только мягкую ``v6``, жёсткость дают другие причины."""
    rest = [w for w in m["what"] if w != what]
    if not rest:
        return None
    out = dict(m, what=rest, at=dict((w, t) for w, t in (m.get("at") or {}).items() if w != what))
    had = dict((f, v) for f, v in (m.get("had") or {}).items() if _what_of(f) != what)
    if had:
        out["had"] = had
    else:
        out.pop("had", None)
    if m.get("was") is not None:
        was = _without(m["was"], what)
        if was is None:
            out.pop("was")
        else:
            out["was"] = was
    return out


def drop_what(kind, what, ids=None, st=None):
    """Снять причину ``what`` с пометок ``kind`` (``ids`` None — у всех): то, ради чего выдавать заново, ушло само (V6T:
    IPv6 устройствам протокола больше не выдаётся — «для IPv6» не к чему, REV-3317-V6T-V3 №3). Другие причины
    остаются; без них пометка снята. Нечего снимать — файл не пишется. -> id, у которых сняли."""
    with _locked():
        marks = load()
        got = []
        for i, m in list(marks.get(kind, {}).items()):
            if (ids is not None and i not in ids) or what not in m["what"]:
                continue
            got.append(i)
            rest = _without(m, what)
            if rest is None:
                marks[kind].pop(i)
            else:
                marks[kind][i] = rest
        if got:
            _save(marks, st)
    return sorted(got)


def marked_by(kind, by):
    """id устройств, чья пометка ``kind`` — всё ещё «чистая» пометка применения ``by``."""
    return sorted(i for i, m in load().get(kind, {}).items() if by and m.get("by") == by)


def _sig():
    try:
        s = os.stat(path())
    except OSError:
        return None
    return (s.st_mtime_ns, s.st_size)


def _in_pool(ip, pool, st):
    if st is None:
        return True
    try:
        from . import addr
        return ipaddress.ip_address(str(ip)) in ipaddress.ip_network(addr.subnet(pool, st))
    except Exception:                          # noqa: BLE001 — не знаем экземпляр: не снимаем
        return False


def fresh(kind, s, at, now):
    """Сессия ``s`` вида ``kind`` доказывает подключение позже ``at`` (смена порта, выдача — и пометка F1, и «порт
    закрыт?» Е4): WireGuard/AmneziaWG — рукопожатие (``since``) позже ``at``; VLESS, Hysteria2 — рост счётчиков
    (``last``) не раньше ``at + PORT_GRACE`` (сессия xray живёт ещё ACTIVE с после последнего роста, а её ``since`` —
    до смены: REV-3315-a1 С-1); SOCKS5 — никогда; остальные (служба перезапускается при смене порта) — круг не
    раньше ``at + PORT_GRACE``. Сессия без доказательства (только вид) — нет."""
    if not isinstance(s, dict) or not isinstance(at, int) or kind in NO_SESSION_KINDS:
        return False
    if kind in HANDSHAKE_KINDS:
        since = _int(s.get("since"))
        return since is not None and since > at
    if now < at + PORT_GRACE:
        return False
    if kind in GROWTH_KINDS:
        last = _int(s.get("last"))
        return last is not None and last >= at + PORT_GRACE
    return s.get("device") is not None or s.get("ip") is not None


def _session_proves(kind, s, m, now, st):
    """Сессия ``s`` доказывает, что у устройства новые настройки с новым портом. WireGuard — нет: рукопожатие позже
    смены даёт и живая сессия со старыми настройками, переехавшая роумингом (``fresh`` для «порт закрыт?» это верно —
    порт открыт; для пометки — нет); SOCKS5 — сессий нет. AmneziaWG — да: смена порта перезапускает службу."""
    if kind in PORT_BY_ISSUE_KINDS:
        return False
    at = (m.get("at") or {}).get("port")
    if at is None or not fresh(kind, s, at, now):
        return False
    if kind == "openvpn" and m.get("inst"):
        return any(_in_pool(s.get("ip"), OVPN_POOLS[i], st) for i in m["inst"])
    return True


def seen(sessions, now=None, st=None):
    """Круг сборщика: снять ``port`` у устройств, подключившихся на новом порту (кроме ``PORT_BY_ISSUE_KINDS``).
    Файл читается, только если он сменился или в нём есть пометка ``port``, которую снимает сессия; пишется — только
    при изменении; занят — круг пропускает. -> снятые
    [(kind, id)]."""
    sig = _sig()
    if sig is None or (sig == _SEEN["sig"] and not _SEEN["port"]):
        return []
    now = _now() if now is None else int(now)
    try:
        with _locked(wait=0):
            marks = load()
            got = []
            for s in sessions or []:
                kind, dev = s.get("kind"), s.get("device")
                m = marks.get(kind, {}).get(dev) if isinstance(dev, str) else None
                if m is None or "port" not in m["what"] or not _session_proves(kind, s, m, now, st):
                    continue
                rest = [w for w in m["what"] if w != "port"]
                got.append((kind, dev))
                if not rest:
                    marks[kind].pop(dev)
                    continue
                # подключился на новом порту — у него новые настройки: пометка больше не «чистая» одного применения
                marks[kind][dev] = {"what": rest, "hard": _hard_of(rest),
                                    "at": dict((w, t) for w, t in (m.get("at") or {}).items() if w in rest)}
                had = dict((f, v) for f, v in (m.get("had") or {}).items() if _what_of(f) in rest)
                if had:
                    marks[kind][dev]["had"] = had
            if got:
                _save(marks, st)
            _SEEN["sig"] = _sig()
            _SEEN["port"] = any("port" in m["what"] for k, recs in marks.items() if k not in PORT_BY_ISSUE_KINDS
                                for m in recs.values())
    except OSError as e:
        if e.errno in (errno.EAGAIN, errno.EACCES):
            return []
        raise
    return got


def _names(st):
    from . import model
    users = dict((u.get("id"), u.get("name")) for u in model.users(st))
    out = {}
    for d in model.devices(st):
        name = d.get("name") or d.get("id")
        out[d.get("id")] = "%s (%s)" % (name, users[d.get("user")]) if users.get(d.get("user")) else name
    return out


def _host_marks(st):
    """``issued.host_marks`` of now (3.3.7.17, ТЗ §4.6): one read of the cache of the addresses per call. A failure never
    takes the stored marks away from their readers: a line in the journal, no ``host``."""
    try:
        from . import addresses, issued
        return issued.host_marks(st, addresses.load_cache())
    except Exception as e:                     # noqa: BLE001 — the panel, the bot and the MTU card read on
        util.log_tr("gw_give.log.marks_failed", err=type(e).__name__)
        return {}


def waiting(st, kinds=None):
    """{kind: [{"id", "name", "what", "hard"}]} — в порядке устройств; удалённые и без доступа к виду — нет. К
    хранимым пометкам дописывается вычисляемая ``host`` (``issued.host_marks``, 3.3.7.17): ``what`` — хранимые, затем
    ``host``; ``hard`` — хранимая или вычисленная; без хранимой — ``{"what": ["host"], "hard": …}``."""
    from . import model
    marks = load()
    host = _host_marks(st)
    names = _names(st)
    out = {}
    for d in model.devices(st):
        for kind in sorted(set(marks) | set(host)):
            if kinds is not None and kind not in kinds:
                continue
            m = marks.get(kind, {}).get(d.get("id"))
            hm = host.get(kind, {}).get(d.get("id"))
            if (m is None and hm is None) or kind not in (d.get("access") or []):
                continue
            what = list(m["what"]) if m is not None else []
            hard = m is not None and m["hard"]
            if hm is not None:
                what.append("host")
                hard = hard or hm["hard"] is True
            out.setdefault(kind, []).append({"id": d.get("id"), "name": names.get(d.get("id")), "what": what,
                                             "hard": hard})
    return out


def view(st):
    """Для панели, бота и меню: {kind: {"title", "hard": [{"id", "name", "what"}], "soft": [...]}} — без голого
    ``kind`` в словах (Д6): название протокола — ``registry.title``."""
    from . import registry
    out = {}
    for kind, rows in waiting(st).items():
        v = out[kind] = {"title": registry.title(kind), "hard": [], "soft": []}
        for r in rows:
            v["hard" if r["hard"] else "soft"].append({"id": r["id"], "name": r["name"], "what": r["what"]})
    return out
