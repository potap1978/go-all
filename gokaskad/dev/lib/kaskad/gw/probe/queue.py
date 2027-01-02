"""«Измерить скорость всех» (owner 03.11, k3/handoff/GOAL-2026-11-02.md «экран «Группы»»; BRIEF-code-groups-exits-api
п. 2): the speed tests of every exit of a group or of one of its tiers, strictly one by one, on the server — the page
may be left, the progress is there when it comes back.

    plan(st, gid, tier=None, force=False)  -> what a start would measure, its traffic and the budget (no change)
    start(runner, gid, tier=None, force=False, by="panel")  -> the queue (202 of the panel); Refused 409 / 404
    stop(runner)                           -> the queue (the stop asked; a queue whose worker is gone — ended here)
    view(now=None)                         -> {"queue": the document | None} — files only (a GET every 2 s)
    worker(runner, qid)                    -> the work, in the transient unit ``kaskad-gw-speedq.service``

Rules:

* One queue on the node at a time (409 ``busy`` with it). The tests of a queue are the manual ones of «Проверить
  скорость сейчас» (``run.speed_locked``: the download, then the upload; ``manual: true``, ``queue: <id>`` in
  ``probe-results.json`` — the collector takes them as any other): the same lock ``speedtest.lock`` (held by another
  test or the check of the server — the item waits, at most LOCK_WAIT_S, then «не удалось — занято»), the same gap
  (``run.SPACING_S`` from the start of the last test of the node — planned, manual or of a queue; checked again under
  the lock), the same budget of a day and a month per exit.
* The budget: a start whose exits do not fit the day's budget is refused (409 ``over_budget``: what is needed, what is
  left, what is over) — the person agrees («Измерить всё равно»: ``force``) and the day's budget is passed; never the
  month's: an exit whose download does not fit its month is «skipped — budget_month» from the start, an upload past it
  says so in its row. Nothing is skipped silently: an exit not measured is an item with its reason.
* What is measured: the exits of the tier (of every tier of the group, in their order), each once; skipped with the
  reason — not in the pool / a repeated key (``no_exit``), switched off (``disabled``), «Не проверять скорость»
  (``speed_skip``), off by its quota (``quota``), off now — «упал», a rule, maintenance (``off``), never checked yet
  (``unknown``), a key of a kind the pool does not carry (``no_way``), its month's budget (``budget_month``), past
  ITEMS_MAX exits of one start (``too_many``).
* The document ``/run/kaskad/speed-queue.json`` (0600, atomically, under ``speed-queue.lock``; gone at a reboot —
  the worker too): {"v", "id", "state": queued | running | done | stopped | failed, "group", "tier", "force", "by",
  "created", "started", "ended", "hb", "stop", "why", "seq", "need_b", "items": [{"id", "state": queued | wait | run
  | done | failed | skipped | stopped, "why", "why_args", "until", "phase": down | up, "bytes", "mbps", "down",
  "up", "up_why", "up_why_args", "up_short", "ts"}]}. The worker owns it; ``stop`` only sets ``stop`` (the worker sees it at its next write —
  at most WRITE_S during a test, POLL_S in a wait — and ends the test it runs with a reset: «stopped»). ``hb`` — the
  worker's last write: older than HB_LOST_S while it says queued/running — ``view`` tells ``lost`` (the worker died:
  a kill, the memory) and a new start takes its place.
* The worker: ``systemd-run --unit=kaskad-gw-speedq`` (Nice 10, idle I/O, MemoryHigh 192M, MemoryMax 256M, RuntimeMaxSec by the number
  of exits, TimeoutStopSec 20) — every argument ours (the id: 10 hex). SIGTERM (a stop of the unit, ``gw disable``,
  the end of RuntimeMaxSec) ends it as a stop (``why: term``).
"""

import json
import os
import re
import secrets
import signal
import time

from ... import paths, util
from ...errors import CONFLICT, KaskadError
from ...i18n import tr, trn
from .. import exits, model, policy as P
from . import fetch, run, speed, unit

VERSION = 1
UNIT = "kaskad-gw-speedq.service"
QID = re.compile(r"^[0-9a-f]{10}$")
ACTIVE = ("queued", "running")
ENDED = ("done", "stopped", "failed")
ITEM_STATES = ("queued", "wait", "run", "done", "failed", "skipped", "stopped")
SKIP = ("no_exit", "disabled", "speed_skip", "quota", "off", "unknown", "no_way", "budget_month", "too_many")
HB_LOST_S = 120                 # no write of the worker this long while «queued/running» — it is gone
LOCK_WAIT_S = 900               # the lock held by others (the check of the server: up to 600 s) — then «busy»
POLL_S = 1.0                    # a wait looks at the stop and writes its heartbeat this often
WRITE_S = 0.5                   # the live numbers of a test: at most so often on the disk
ITEMS_MAX = 120                 # live.RANK_EXITS: the exits of one tier, at most
RUNTIME_MAX_S = 8 * 3600
PYTHON = "/usr/bin/python3"

_now = time.time                # tests replace these
_mono = time.monotonic
_sleep = time.sleep
_TERM = [False]


def path():
    return paths.P("/run/kaskad/speed-queue.json")


def lock_path():
    return paths.P("/run/kaskad/speed-queue.lock")


# ── the document ───────────────────────────────────────────────────────────

def _read():
    try:
        doc = json.loads(util.read_text(path()) or "null")
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("v") != VERSION or not QID.match(str(doc.get("id") or "")) \
            or not isinstance(doc.get("items"), list):
        return None
    return doc


def _write(doc):
    doc["seq"] = int(doc.get("seq") or 0) + 1
    util.ensure_run_dir(os.path.dirname(path()))
    util.atomic_write(path(), util.json_text(doc), 0o600)


def _counts(doc):
    n = dict((s, 0) for s in ITEM_STATES)
    for it in doc.get("items") or []:
        if isinstance(it, dict) and it.get("state") in n:
            n[it["state"]] += 1
    measured = len(doc.get("items") or []) - n["skipped"]
    return {"total": measured, "done": n["done"], "failed": n["failed"], "stopped": n["stopped"],
            "left": n["queued"] + n["wait"] + n["run"], "skipped": n["skipped"]}


def view(now=None):
    """``GET /api/gw/speedtest``, ``gw speedtest-status``: the queue as it is (None — none since the boot) with
    ``counts`` {total (measured, without the skipped), done, failed, stopped, left, skipped}; a worker silent for
    HB_LOST_S while the queue is not over — ``state: lost`` (shown, the file is not changed here). Files only."""
    doc = _read()
    if doc is None:
        return {"queue": None}
    now = _now() if now is None else now
    out = dict(doc)
    if out.get("state") in ACTIVE and now - float(out.get("hb") or 0) > HB_LOST_S:
        out["state"] = "lost"
    out["counts"] = _counts(out)
    return {"queue": out}


# ── what a start measures ──────────────────────────────────────────────────

def _gone(what, oid):
    from .. import policy_ops as pops
    return pops.gone(what, oid)


def _refuse(key, data, **kw):
    """409 with ``key``; ``data.why`` = key too — the CLI and MCP answer have no ``key`` (as ``exit-speedtest``)."""
    from .. import policy_ops as pops
    return pops.Refused(tr("gw_speedq." + key, **kw), key, 409, CONFLICT, dict(data or {}, why=key))


def _size(probes_, url):
    """(MB of one download, s, bytes of a test: the download + the upload when it runs)."""
    sp = (probes_ or {}).get("speed") or {}
    mb = run._clamp(sp.get("max_mb"), 0.1, fetch.MAX_MB, 10)
    max_s = run._clamp(sp.get("max_s"), 1, fetch.MAX_S, 8)
    one = int(mb * fetch.MB)
    return mb, max_s, one + (one if speed.up_target(url) else 0)


def _skip_why(e, st, snap, traffic, now):
    """The reason an exit of the pool row ``e`` is not measured, or None."""
    if e.get("dup_of"):
        return "no_exit"                                # a repeated key: no exit of its own
    if not exits.parsed(e):
        return "no_way"                                 # a key of a kind the pool does not carry
    pref = model.exit_pref(st, e["id"])
    if not pref["enabled"]:
        return "disabled"
    if pref.get("speed_skip"):
        return "speed_skip"
    rec = (snap.get("exits") or {}).get(e["id"])
    if run.quota_removed(rec, pref, traffic, e["id"], now):
        return "quota"
    hs, _shown = exits.health_of(rec) if rec else ("unknown", None)
    if hs in ("off", "unknown"):
        return hs
    if fetch.via_of(e) is None:
        return "no_way"
    return None


def plan(st, gid, tier=None, force=False, now=None, pool=None):
    """What a start would measure — {"group", "tier", "items": [{"id", "state": queued | skipped, "why"}], "n", "need_b",
    "left_b", "day_b", "over": [{"id", "need_b", "left_b"}], "mb", "max_s"} (``need_b`` — the traffic of the queued
    exits, ``left_b``/``day_b`` — what is left of / the day's budget of them all; ``over`` — the exits past their day:
    the start needs ``force``). Refused 404 ``gone`` — no such group or tier. No change, no command but the pool."""
    from .. import policy_ops as pops
    now = _now() if now is None else now
    pool = pops.pool_rows() if pool is None else pool
    doc = pops._base(st, pool)
    grp = next((g for g in doc.get("groups") or [] if isinstance(g, dict) and g.get("id") == gid), None)
    if grp is None:
        raise _gone("group", gid)
    tiers = [t for t in grp.get("tiers") or [] if isinstance(t, dict)]
    if tier is not None:
        tiers = [t for t in tiers if t.get("id") == tier]
        if not tiers:
            raise _gone("tier", tier)
    ids = []
    for t in tiers:
        for e in t.get("exits") or []:
            if isinstance(e, str) and e not in ids:
                ids.append(e)
    ids, extra = ids[:ITEMS_MAX], ids[ITEMS_MAX:]       # REV п. 7: past the cap — skipped with the reason, not lost
    rows = dict((e.get("id"), e) for e in pool if isinstance(e, dict))
    snap = exits.load_snapshot()
    from .. import pins
    traffic = pins.traffic_read()
    probes_ = doc.get("probes")
    url = ((grp.get("checks") or {}).get("speed") or {}).get("url")
    mb, max_s, need = _size(probes_, url)
    budgets = run.read_state()["exits"]
    sp = (probes_ or {}).get("speed") or {}
    day_all = int(run._clamp(sp.get("budget_day_mb"), 0, 1e6, 200) * fetch.MB)
    items, over = [], []
    need_b = left_b = day_b = 0
    for eid in ids:
        e = rows.get(eid)
        why = _skip_why(e, st, snap, traffic, now) if e else "no_exit"
        rec = budgets.get(eid) or {}
        day_left, month_left = run.budget_left(rec, probes_, now)
        if why is None and int(mb * fetch.MB) > month_left:
            why = "budget_month"
        if why:
            items.append({"id": eid, "state": "skipped", "why": why})
            continue
        items.append({"id": eid, "state": "queued", "why": None})
        need_b += need
        left_b += max(0, int(day_left))
        day_b += day_all
        if need > day_left:
            over.append({"id": eid, "need_b": need, "left_b": max(0, int(day_left))})
    items += [{"id": eid, "state": "skipped", "why": "too_many"} for eid in extra]
    return {"group": gid, "tier": tier, "items": items, "n": len([i for i in items if i["state"] == "queued"]),
            "need_b": need_b, "left_b": left_b, "day_b": day_b, "over": over, "force": bool(force), "mb": mb,
            "max_s": max_s}


# ── start, stop ────────────────────────────────────────────────────────────

def unit_active(runner):
    res = runner.run(["systemctl", "is-active", UNIT], timeout=20)
    return (res.out or "").strip() in ("active", "activating", "deactivating", "reloading")


def _runtime(n, mb, max_s):
    worst = speed.worst_s(mb, max_s)
    return int(min(RUNTIME_MAX_S, 120 + LOCK_WAIT_S + n * (run.SPACING_S + 2 * worst + 60)))


def command(qid, n, mb, max_s, lib=None):
    """The argv of ``systemd-run`` for the worker of ``qid`` (every argument ours: the id checked here)."""
    if not QID.match(str(qid)):
        raise KaskadError("bad queue id: %r" % (qid,))
    code = ("import runpy, sys; sys.path.insert(0, '%s'); "
            "runpy.run_module('kaskad.gw.probe', run_name='__main__', alter_sys=True)" % (lib or paths.lib_current()))
    return (["systemd-run", "--unit=" + UNIT[:-len(".service")], "--description=Kaskad 3: speed of all exits",
             "--collect", "--no-block", "--quiet"]
            + ["--property=" + p for p in ("Nice=10", "IOSchedulingClass=idle",
                                           "MemoryHigh=%s" % unit.MEMORY_HIGH, "MemoryMax=%s" % unit.MEMORY_MAX,
                                           "RuntimeMaxSec=%d" % _runtime(n, mb, max_s), "TimeoutStopSec=20")]
            + [PYTHON, "-I", "-c", code, "--queue", qid])


def start(runner, gid, tier=None, force=False, by="panel", st=None, now=None):
    """Start the queue of ``gid`` (``tier`` — only its exits). -> the queue (``view``). Refused: 404 ``gone``; 409
    ``busy`` (a queue runs: ``data.queue``), ``nothing`` (every exit skipped: ``data.items``), ``over_budget``
    (``data``: need_b, left_b, day_b, over, n) — without ``force``. KaskadError — systemd-run failed."""
    from ... import state
    now = _now() if now is None else now
    st = state.load() if st is None else st
    if not model.enabled(st):
        raise _refuse("gw_off", {"gw_off": True})
    p = plan(st, gid, tier, force, now)
    if not p["n"]:
        raise _refuse("nothing", {"items": p["items"]})
    if p["over"] and not force:
        raise _refuse("over_budget", dict((k, p[k]) for k in ("need_b", "left_b", "day_b", "over", "n")),
                      exits=trn("gw_cli.n.exits", len(p["over"])))
    with run.flocked(lock_path()) as _held:
        cur = _read()
        if cur is not None and cur.get("state") in ACTIVE:
            if unit_active(runner):
                raise _refuse("busy", {"queue": view(now)["queue"]})
            _end(cur, "lost", now)                      # its worker is gone: the new one takes the place
        qid = secrets.token_hex(5)
        doc = {"v": VERSION, "id": qid, "state": "queued", "group": gid, "tier": tier, "force": bool(force),
               "by": by if by in ("panel", "cli", "mcp") else "cli", "created": int(now), "started": None,
               "ended": None, "hb": int(now), "stop": None, "why": None, "seq": int((cur or {}).get("seq") or 0),
               "need_b": p["need_b"], "items": [dict(i, until=None, phase=None, bytes=0, mbps=None, down=None,
                                                     up=None, up_why=None, ts=None) for i in p["items"]]}
        _write(doc)
        res = runner.run(command(qid, p["n"], p["mb"], p["max_s"]), timeout=60)
        if not res.ok:
            doc.update(state="failed", why="start", ended=int(_now()))
            _write(doc)
            raise KaskadError(tr("gw_speedq.start_failed", why=util.redact((res.err or res.out or "").strip())[:200]))
    util.log_tr("gw_speedq.log.started", id=qid, group=gid, tier=tier or "-", n=p["n"],
                mb=round(p["need_b"] / float(fetch.MB)), force="force" if force else "-")
    return view()["queue"]


def _end(doc, state_, now, why=None):
    """Close the document ``doc`` (in place): every item not over — ``stopped``."""
    for it in doc.get("items") or []:
        if isinstance(it, dict) and it.get("state") in ("queued", "wait", "run"):
            it.update(state="stopped", why=it.get("why") if it.get("state") == "run" else None, until=None)
    doc.update(state=state_, ended=int(now))
    if why:
        doc["why"] = why


def stop(runner, now=None):
    """«Остановить»: the worker ends the test it runs and the rest (at its next write); a queue without a live worker —
    ended here at once. -> the queue (``view``); None — none."""
    now = _now() if now is None else now
    with run.flocked(lock_path()):
        doc = _read()
        if doc is None:
            return None
        if doc.get("state") in ACTIVE:
            doc["stop"] = doc.get("stop") or int(now)
            if not unit_active(runner):
                _end(doc, "stopped", now, "stopped")
            _write(doc)
            util.log_tr("gw_speedq.log.stop", id=doc["id"])
    return view(now)["queue"]


def remove(runner):
    """``gw disable`` / ``gw purge``: the worker goes (SIGTERM — it ends as a stop). Never fails."""
    try:
        runner.run(["systemctl", "stop", "--no-block", UNIT], timeout=30)
    except Exception:                                   # noqa: BLE001
        pass


# ── the worker ─────────────────────────────────────────────────────────────

class _Queue(object):
    """The document of the worker: its own copy, written under the lock with the ``stop`` of the disk kept."""

    def __init__(self, doc):
        self.doc = doc
        self.last = None
        self.lost = False           # the document on the disk is not ours any more: this worker only ends
        self.code = _code()
        self.moved = False          # the code of the node changed under the worker (an update or a way back)

    @property
    def stopped(self):
        return bool(self.doc.get("stop")) or _TERM[0] or self.lost or self.moved

    def write(self, force=False):
        if self.lost:
            return
        mono = _mono()
        if not force and self.last is not None and mono - self.last < WRITE_S:
            return
        self.last = mono
        if not self.moved and _code() != self.code:
            # REV п. 10: an update or a way back to a version without the queue switched lib/current — the modules
            # this worker has not loaded yet would come from the other code: it ends as stopped by the system
            self.moved = True
        with run.flocked(lock_path()):
            disk = _read()
            if disk is None or disk.get("id") != self.doc["id"]:
                # REV п. 5: another queue took the place (``start`` saw this worker as gone) or the file is gone (a
                # purge) — never write over it; the test it runs ends at its next write, the rest is not measured
                self.lost = True
                util.log_tr("gw_speedq.log.lost", id=self.doc["id"])
                return
            self.doc["stop"] = self.doc.get("stop") or disk.get("stop")
            self.doc["seq"] = max(int(self.doc.get("seq") or 0), int(disk.get("seq") or 0))
            self.doc["hb"] = int(_now())
            _write(self.doc)


def _wait(q, it, why, until=None):
    it.update(state="wait", why=why, until=int(until) if until else None)
    q.write(force=True)
    _sleep(POLL_S if until is None else max(0.05, min(POLL_S, until - _now())))


def _due():
    """When the gap of the node after the last test ends. A ``last_speed`` ahead of the clock (the clock went back)
    is no gap: else the queue would wait for that time to come again."""
    now = _now()
    try:
        last = float(run.read_state().get("last_speed") or 0)
    except (TypeError, ValueError):
        last = 0.0
    return (0.0 if last > now else last) + run.SPACING_S


def _turn(runner, q, it):
    """One item: the gap of the node, the lock (waited), then the test under it."""
    waited = 0.0
    while True:
        if q.stopped:
            it.update(state="stopped", why=None, until=None)
            return
        due = _due()
        if _now() < due:
            _wait(q, it, "gap", due)
            continue
        busy = False
        with run.flocked(run.speed_lock_path(), block=False) as held:
            if not held:
                busy = True
            elif _now() >= _due():                      # again under the lock: a planned test may have just run
                _test(runner, q, it)
                return
        if busy:
            if waited >= LOCK_WAIT_S:
                it.update(state="failed", why="busy", until=None)
                return
            t0 = _mono()
            _wait(q, it, "busy")
            waited += max(_mono() - t0, POLL_S)


def _args(args):
    """The arguments of a reason as the document keeps them: at most 4, the keys ≤ 32 and the values ≤ 64 chars."""
    return dict((str(k)[:32], str(v)[:64]) for k, v in list(args.items())[:4])


def _test(runner, q, it):
    """The test of one item while the worker holds the lock (``run.speed_locked``)."""
    now = run._now()
    it.update(state="run", why=None, until=None, phase="down", bytes=0, mbps=None)
    q.write(force=True)
    ctx = run.context(runner, now=now)
    if ctx is None:
        it.update(state="failed", why="gw_off")
        q.doc["stop"] = q.doc.get("stop") or int(_now())
        q.doc["why"] = "gw_off"
        return
    probe = run.Run(ctx, now, _mono() + run.RUN_BUDGET_S)
    x = next((x for x in probe.all if x.id == it["id"]), None)
    why = "no_exit" if x is None else "disabled" if not x.enabled else "quota" if x.removed else None
    if why:
        it.update(state="failed", why=why)
        return
    mb, max_s = run._speed_size(probe, x)
    probe.deadline = _mono() + 2 * speed.worst_s(mb, max_s) + 5
    every = run._speed_every(x)
    nxt = now + run.jitter(every)
    wanted = run.speed_wanted(x)

    def plan_(st, eid=x.id, now=now, nxt=nxt, wanted=wanted):
        st["last_speed"] = now                          # the gap of the node: from the start of this test
        if wanted:
            st["exits"].setdefault(eid, {})["speed_due"] = nxt   # the schedule does not test it again at once

    seen = {}

    def progress(phase, nbytes, secs):
        prev = seen.get(phase)
        rate = None
        if prev and secs > prev[1]:
            rate = (nbytes - prev[0]) * 8.0 / (secs - prev[1]) / 1e6
        elif secs > 0:
            rate = nbytes * 8.0 / secs / 1e6
        seen[phase] = (nbytes, secs)
        it.update(phase=phase, bytes=int(nbytes), mbps=round(rate, 1) if rate is not None else None)
        q.write(force=prev is None)                     # a new phase reads the stop at once (REV п. 6: ↑ after it)
        if q.stopped:                                   # «Остановить» (read by the write) or SIGTERM (_TERM)
            raise fetch.FetchError("stopped")

    res, over = run.speed_locked(probe, x, mb, max_s, manual=True, force=bool(q.doc.get("force")), plan=plan_,
                                 progress=progress, extra={"queue": q.doc["id"]})
    probe.commit()
    if over:
        it.update(state="failed", why="budget_" + over)
    elif res and res.get("ok"):
        it.update(state="done", why=None, down=res.get("mbps"), up=res.get("up_mbps"), up_why=res.get("up_why"),
                  ts=res.get("ts"), mbps=None, phase=None)
        if isinstance(res.get("up_why_args"), dict):    # REV З2: «Соединение оборвалось ({what})» — с подробностью
            it["up_why_args"] = _args(res["up_why_args"])
        if res.get("up_short") and res.get("up_mbps") is not None:      # REV-groups-exits-all З2: «≈ ↑»
            it["up_short"] = True
    elif res and res.get("why") == "stopped":
        it.update(state="stopped", why=None, phase=None)
    else:
        args = (res or {}).get("why_args")
        it.update(state="failed", why=(res or {}).get("why") or "error", phase=None, mbps=None)
        if isinstance(args, dict):
            it["why_args"] = _args(args)
        if (res or {}).get("code") is not None:
            it["code"] = res.get("code")


def _code():
    """Where the code of the node is now (``lib/current`` resolved): the worker ends when it moves."""
    return os.path.realpath(paths.lib_current())


def _on_term(signum, frame):
    _TERM[0] = True                                     # seen at the next write or wait: never inside a write


def worker(runner, qid):
    """The work of the unit (``python3 -m kaskad.gw.probe --queue <id>``). -> the document as it ended (None — not
    this queue, or it is over already)."""
    if not QID.match(str(qid)):
        return None
    with run.flocked(lock_path()):
        doc = _read()
    if doc is None or doc.get("id") != qid or doc.get("state") not in ACTIVE:
        return None
    _TERM[0] = False
    try:
        signal.signal(signal.SIGTERM, _on_term)
    except ValueError:                                  # not the main thread (tests)
        pass
    q = _Queue(doc)
    doc.update(state="running", started=int(_now()))
    q.write(force=True)
    try:
        for it in doc["items"]:
            if not isinstance(it, dict) or it.get("state") != "queued":
                continue
            if q.stopped:
                break
            try:
                _turn(runner, q, it)
            except Exception as e:                      # noqa: BLE001 — one exit never ends the queue
                it.update(state="failed", why="error", why_args={"what": type(e).__name__}, until=None, phase=None)
                util.log_tr("gw_probe.log.error", err=("speedq %s: %s: %s" % (it.get("id"), type(e).__name__, e))[:300])
            q.write(force=True)                         # an item «stopped» — q.stopped: the next turn breaks
    finally:
        term = _TERM[0] or q.moved or q.lost
        why = "term" if term else doc.get("why") or ("stopped" if doc.get("stop") else None)
        _end(doc, "stopped" if (doc.get("stop") or term) else "done", _now(), why)
        q.write(force=True)
        c = _counts(doc)
        util.log_tr("gw_speedq.log.ended", id=qid, state=doc["state"], done=c["done"], failed=c["failed"],
                    total=c["total"])
    return doc


__all__ = ["plan", "start", "stop", "view", "worker", "remove", "UNIT"]
