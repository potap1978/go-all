"""The window «Добавить ноду выхода» of the web panel (SPEC-exit-node-web-manual-2026-11-12, W2–W3; NODE-W1).

One add at a time on the gateway — a session: a process of its own (``kaskadctl gw exit-node web-session``, the unit
``kaskad-exit-node-add`` the panel starts with systemd-run — never a thread of the panel) that runs ``flow.add`` with
``WebUi``: a question goes into the state of the session, the answer comes from the panel through the unix socket of
the session. The steps are those of ``flow.add`` (nothing of them is repeated here): the host key («Совпадает») →
the sign-in (the root password | the line for authorized_keys) → the probe → the choice (``what``: the products, the
terms ticked, «Поставить N выходов» — it is the confirmation too, the owner's W2.0: three steps of the window, no
separate «Поставить?») → the check → Ш5 and the service ``kaskad-exit-node@<iid>`` (the window follows it by
``GET /api/gw/nodes``). «Отмена» works until Ш5 begins (``seen("setup")``); after it — «too_late».

    /run/kaskad/node-add/            0700  the directory of the session (root)
        state.json                   0600  what the window polls: step, question, options, fp, facts, lines, code…;
                                           the sha256 of the id of the session and the pid — never a secret
        sock                         0600  the socket of the session process (a peer — root only, SO_PEERCRED)
        .lock                        0600  flock: one start at a time

Rules (W3): the id of a session — 256 random bits, only its sha256 is kept, every request carries the id (a foreign
one — a refusal); one session on the gateway, a second one gets «busy» (the window offers to cancel the first);
30 minutes without an answer — the same as «Отмена»: ``flow.add`` undoes (``_abort``) and drops the record of the node;
the root password — from the panel to the process only through the socket (never argv, the environment, a file, the
state or a journal); the process takes it only while it waits at the step ``password`` — after «Совпадает» — else the
bytes are zeroed and refused; then it lives in the memory of ``add`` until the sign-in, as in the CLI (flow, sshc).
Foreign strings (the answers of the node, the terms of a product) reach the state only through ``result.clean``."""

import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import signal
import socket
import struct
import threading
import time

from ... import i18n, paths, sysrun, util
from ...errors import CONFLICT, USAGE, KaskadError
from ...i18n import tr
from . import flow, kik, result, sshc, store

UNIT = "kaskad-exit-node-add"
IDLE = 30 * 60                      # W3: a session without an answer of the person lives 30 minutes
START_GRACE = 60                    # seconds a launched session may take to write its pid
FINAL = ("started", "refused", "cancelled", "failed", "lost")
# «retake» (NODE-RETAKE): the node is held by another Kaskad — «Забрать ноду» (1) / «Отмена» (2), after the probe and
# before «Что ставим» (the step «Подключение» of the window)
ASK = ("fp", "password", "key", "retake", "what", "terms", "confirm")
PHASE_OF = {"fp": "fp", "password": "login", "key": "login", "retake": "login", "what": "what", "terms": "check",
            "confirm": "confirm"}
PHASE_AFTER = {"fp": "login", "password": "login", "key": "login", "retake": "login", "what": "check",
               "terms": "check", "confirm": "setup"}
LINES_MAX = 12
MSG_MAX = 16 * 1024                 # a request to the session (the answer «what» is the biggest: < 2 KiB)
PW_MAX = 512                        # bytes of a root password
SID = re.compile(r"\A[0-9a-f]{64}\Z")
GROUP = re.compile(r"\A(main|g-[0-9a-f]{6})\Z")
WHAT_KEYS = ("products", "ga_mode", "gv_mode", "domain", "families", "group", "shield", "gv_panel_port",
             "gv_sub_port", "ga_port", "ga_dns", "addr4", "addr6", "accept_terms", "take", "docker_user_lock",
             "ufw_enable", "auto_compat")
TAKE_KEYS = ("take", "families", "group", "addr4", "addr6", "auto_compat", "ufw_enable")
PRODUCTS = ("goamnezia", "govless")

_now = time.time                    # tests replace these
_mono = time.monotonic


def run_dir():
    return paths.P("/run/kaskad/node-add")


def state_file():
    return os.path.join(run_dir(), "state.json")


def sock_path():
    return os.path.join(run_dir(), "sock")


def _mkdir():
    d = run_dir()
    os.makedirs(d, 0o700, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _hash(sid):
    return hashlib.sha256(sid.encode("ascii")).hexdigest()


@contextlib.contextmanager
def _lock():
    fd = os.open(os.path.join(_mkdir(), ".lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _read():
    raw = util.read_text(state_file())
    if not raw:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("sid"), str) else None


def _write(st):
    _mkdir()
    util.atomic_write(state_file(), json.dumps(st, ensure_ascii=False, sort_keys=True) + "\n", 0o600)


# ── the panel's side ──────────────────────────────────────────────────────

def _unit_alive(unit_name, runner=None):
    """Query systemd for a launched transient session unit.
    -> True (active/starting), False (failed/inactive), None (unknown / no systemd)."""
    r = runner if runner is not None else sysrun.default_runner()
    if r is None:
        return None
    try:
        res = r.run(["systemctl", "show", "-p", "ActiveState", "-p", "LoadState", unit_name], timeout=10)
    except Exception:                                # noqa: BLE001 — fallback to START_GRACE
        return None
    if not getattr(res, "ok", False):
        return None
    props = dict(line.split("=", 1) for line in str(getattr(res, "out", "") or "").splitlines() if "=" in line)
    act = props.get("ActiveState")
    load = props.get("LoadState")
    if act in ("active", "activating", "reloading", "deactivating"):
        return True
    if act == "failed" or (act == "inactive" and load in ("loaded", "not-found")):
        return False
    return None


def _alive(st, runner=None):
    pid = st.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        if _now() - (st.get("created") or 0) >= START_GRACE:
            return False
        unit = st.get("unit")
        if unit == UNIT + ".service":
            u = _unit_alive(unit, runner=runner)
            if u is not None:
                return u
        return True                                  # launched, not started yet
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read(runner=None):
    """The state of the last session (None — there was none); a session whose process is gone — step «lost»."""
    st = _read()
    if st is not None and st.get("step") not in FINAL and not _alive(st, runner=runner):
        if not st.get("pid"):
            fresh = _read()
            if fresh is not None and fresh.get("sid") == st.get("sid") and (
                    fresh.get("step") in FINAL or fresh.get("pid")):
                st = fresh
                if st.get("step") not in FINAL and not _alive(st, runner=runner):
                    st = dict(st, step="lost", waiting=False)
                return st
        st = dict(st, step="lost", waiting=False)
    return st


def active(runner=None):
    st = read(runner=runner)
    return st if st is not None and st.get("step") not in FINAL else None


def owns(st, sid):
    """The id the request carries is the one of this session (sha256, compared in constant time)."""
    return bool(st) and isinstance(sid, str) and bool(SID.match(sid)) and \
        hmac.compare_digest(str(st.get("sid") or ""), _hash(sid))


class Busy(KaskadError):
    """Another add session goes on: the window offers to cancel it (``data.busy``)."""

    def __init__(self, st):
        super().__init__(tr("gw_nodes.web.busy", host=(st.get("opts") or {}).get("host") or "?"), code=CONFLICT,
                         data={"busy": True, "step": st.get("step"), "host": (st.get("opts") or {}).get("host")})


def _launch(runner, lang):
    """The session process as its own unit (out of the panel's limits; a restart of the panel does not cut it). Every
    word is ours; no secret in argv or the environment (the language only)."""
    runner.run(["systemctl", "reset-failed", UNIT + ".service"], timeout=15)
    argv = (["systemd-run", "--unit=" + UNIT, "--description=Kaskad 3: adding an exit node (panel)", "--collect",
             "--no-block", "--quiet"] + i18n.setenv_args(lang) + [paths.kaskadctl(), "gw", "exit-node", "web-session"])
    res = runner.run(argv, timeout=30)
    if not res.ok:
        raise KaskadError(tr("gw_nodes.web.err.start"))


LAUNCH = _launch                    # tests start the session process themselves


def start(runner, host, port, auth, lang):
    """A new session: the address checked here (as ``add`` checks it), the state «starting», the process launched.
    -> the id of the session (only its sha256 stays on disk). Another session going on — Busy."""
    # flow.host_ok takes «10.0.0.1» for a domain (kik.domain_ok: digits are labels too) — the window takes an address
    # of digits only as an IPv4, and only a public one (a private or a loopback one is no exit node)
    numeric = isinstance(host, str) and bool(re.match(r"\A[0-9.]+\Z", host))
    if not isinstance(host, str) or not flow.host_ok(host) or (numeric and not kik.v4_pub(host)) \
            or not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise KaskadError(tr("gw_nodes.err.bad_host"), code=USAGE)
    if auth not in ("password", "key"):
        raise KaskadError(tr("gw_nodes.web.err.auth"), code=USAGE)
    lang = lang if lang in ("ru", "en") else "ru"
    with _lock():
        cur = read(runner=runner)
        if cur is not None and cur.get("step") not in FINAL:
            raise Busy(cur)
        sid = os.urandom(32).hex()
        now = int(_now())
        st = {"schema": 1, "sid": _hash(sid), "pid": None, "step": "starting", "phase": "fp", "waiting": False,
              "created": now, "updated": now, "lines": [],
              "opts": {"host": host, "port": port, "auth": auth, "lang": lang}}
        _write(st)
        try:
            LAUNCH(runner, lang)
        except Exception:
            _write(dict(st, step="failed", code="E_SESSION",
                        updated=max(int(_now()), int(st.get("updated") or 0) + 1)))
            raise KaskadError(tr("gw_nodes.web.err.start"))
        if LAUNCH is _launch:
            st["unit"] = UNIT + ".service"
            _write(st)
    return sid


def send(msg, payload=None, timeout=15):
    """One request to the session process -> its answer (a dict). ``payload`` — the bytes after the first line (the
    password: a memoryview of the panel's buffer; the caller zeroes it). The process is gone — {"ok": False,
    "code": "gone"}."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path())
        s.sendall(json.dumps(msg, ensure_ascii=True).encode("ascii") + b"\n")
        if payload is not None:
            s.sendall(payload)
        s.shutdown(socket.SHUT_WR)
        data = b""
        while len(data) < MSG_MAX:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError:
        return {"ok": False, "code": "gone"}
    finally:
        s.close()
    try:
        doc = json.loads(data.decode("utf-8"))
    except ValueError:
        return {"ok": False, "code": "gone"}
    return doc if isinstance(doc, dict) else {"ok": False, "code": "gone"}


def wait_change(sid, since, timeout, runner=None):
    """The state once its ``updated`` moves past ``since`` (or the session ended), at most ``timeout`` seconds."""
    end = _mono() + timeout
    while True:
        st = read(runner=runner)
        if st is None or not owns(st, sid) or st.get("step") in FINAL or (st.get("updated") or 0) > since \
                or _mono() >= end:
            return st
        time.sleep(0.05)


def wait_end(timeout, runner=None):
    """The state once the session ended (or as it is after ``timeout`` seconds)."""
    end = _mono() + timeout
    while True:
        st = read(runner=runner)
        if st is None or st.get("step") in FINAL or _mono() >= end:
            return st
        time.sleep(0.05)


def public(st, place=None):
    """The state for the window — never the hash of the id, the pid or a secret; the words of a code — in the language
    of the request (flow.text). ``place`` — "panel": the window there offers «Удалить ноду» of a record that refused
    (its words say to press it); None — the wizard's window, which has no such dialog."""
    o = st.get("opts") or {}
    out = {"step": st.get("step"), "phase": st.get("phase"), "waiting": bool(st.get("waiting")),
           "host": o.get("host"), "port": o.get("port"), "auth": o.get("auth"), "lines": list(st.get("lines") or []),
           "updated": st.get("updated")}
    for k in ("question", "options", "default", "fp", "key_type", "facts", "line", "terms", "node", "iid", "code",
              "reason", "message", "error", "was"):
        if st.get(k) is not None:
            out[k] = st[k]
    if isinstance(out.get("facts"), dict) and isinstance(out["facts"].get("conflicts"), list):
        fcopy = dict(out["facts"])
        fcopy["conflicts"] = [
            {"code": x["code"], "text": tr("gw_nodes.ui.conflict_" + x["code"])}
            for x in fcopy["conflicts"]
            if isinstance(x, dict) and x.get("code") in flow.CONFLICT_WARNS
        ]
        out["facts"] = fcopy
    # stand 3.3.7.23 §5e: a refusal by Kaskad's own record of the address (flow._same_host: NodeError.record, never a
    # detail a node wrote) — its id, so the window can offer «Удалить ноду» (the panel's dialog of that node, with its
    # own choice and confirmation); review 3.3.7.23 (b, e): its words — by that record and the place, not the detail
    rec = st.get("record") if st.get("step") == "refused" else None
    rec = rec if isinstance(rec, str) and re.match(r"\An-[0-9a-f]{8}\Z", rec) else None
    if st.get("code"):
        out["text"] = flow.text(st["code"], st.get("detail") or {}, rec=(place or True) if rec else None) \
            if st["code"] != "E_USAGE" else (st.get("message") or "")
    if rec:
        out["record"] = rec
    ring = stage(session=st)
    if ring is not None:
        out["ring"] = ring
    if out["step"] not in FINAL and st.get("waiting") and st.get("asked"):
        out["idle_left"] = max(0, int(IDLE - (_now() - st["asked"])))
    return out


STAGES = 5          # the ring of the step «Установка» (W2.0): Подключение · Передача · Установка · Выходы · Проверка связи
_MB = 1 << 20


def stage(node=None, task=None, session=None):
    """Where the installation is, for the ring of the window (W2.0 «Ход на шаге 3») -> {stage 1–5, stage_part 0–1,
    fact — a short line of our own words with numbers only (never a string of the node), error — the stage stopped,
    since — when the installation began}, or None (nothing installs yet). ``session`` — the state of an add session
    (Ш5 is done by it); ``node``/``task`` — the files of the node after it (the service)."""
    if task is None and node is None:
        if session is None or session.get("phase") != "setup" and session.get("step") != "started":
            return None
        bad = session.get("step") in ("refused", "failed", "lost")
        return {"stage": 1, "stage_part": 1.0 if session.get("step") == "started" else 0.0, "error": bad,
                "fact": tr("gw_nodes.web.fact.setup"), "since": session.get("setup_at") or session.get("updated")}
    t = task or {}
    st, nstate = t.get("step"), (node or {}).get("state")
    out = {"stage": 2, "stage_part": 0.0, "error": False, "fact": "", "since": t.get("created")}
    exits = len((node or {}).get("exits") or [])
    if st in ("check", "transfer"):
        sent = t.get("sent")
        if isinstance(sent, list) and len(sent) == 2 and all(isinstance(x, int) and not isinstance(x, bool)
                                                             for x in sent) and sent[1] > 0:
            out["stage_part"] = round(min(1.0, max(0.0, sent[0] / float(sent[1]))), 3)
            out["fact"] = tr("gw_nodes.web.fact.transfer", done=max(0, sent[0]) // _MB, total=max(1, -(-sent[1] // _MB)))
        else:
            out["fact"] = tr("gw_nodes.web.fact.transfer0")
    elif st in ("start", "wait"):
        out["stage"] = 3
        prog = t.get("progress") if isinstance(t.get("progress"), dict) else {}
        i, n = prog.get("index"), prog.get("total")
        if isinstance(i, int) and isinstance(n, int) and not isinstance(i, bool) and not isinstance(n, bool) and n > 0:
            out["stage_part"] = round(min(1.0, max(0.0, i / float(n))), 3)
            out["fact"] = tr("gw_nodes.web.fact.install", i=max(0, min(i, n)), n=n)
        else:
            out["fact"] = tr("gw_nodes.web.fact.install0")
    # «Взять выходы» (step «take», Н-104 круг 14): nothing installs — the exits of the product go into the pool, then
    # their legs are checked: the stages 4 and 5, never «Установка остановилась»
    elif st in ("bind", "exits", "take") and nstate != "legs":
        out.update(stage=4, fact=tr("gw_nodes.web.fact.exits"))
    elif st in ("bind", "exits", "take"):
        out.update(stage=5, fact=tr("gw_nodes.web.fact.legs", n=exits))
    elif st in ("access", "ack", "done"):
        out.update(stage=5, stage_part=1.0, fact=tr("gw_nodes.web.fact.done", n=exits))
        out["error"] = nstate == "leg_down"
    else:                                           # cleanup | failed: where it stopped
        # started is a rollback flag. It is cleared after a product rolls itself
        # back, although the installer has already received the entire package.
        installing = t.get("started") or t.get("wait_since") or t.get("code") in (
            "E_INSTALL_FAILED", "E_INSTALL_DEAD", "E_SHIELD_FAILED")
        reached = 5 if exits else (4 if (node or {}).get("bound") else (3 if installing else 2))
        out.update(stage=reached, error=True, fact=tr("gw_nodes.web.fact.stopped"))
    if t.get("halt") or nstate in ("stuck", "exit_add_failed", "check_again", "refused", "failed"):
        out["error"] = True
    return out


K6_TTL = 20                          # s: the list of the nodes is asked every 2–3 s while a node is installed
_K6 = {"at": None, "v": None}


def kaskad_v6(runner=None, ttl=0):
    """Owner 14.11: the Kaskad server itself goes out by IPv6 (``addresses.out6_now``: the route and the source the
    kernel of THIS server gives — no packet, no call outside) — True | False | None (not asked: nothing is said).
    Without it the IPv6 exits of a node never answer, their level is passed and the devices quietly go by IPv4: the
    window says so at «Что ставим» (``facts.kaskad_v6``), the list of the nodes — to the panel and the wizard.
    ``ttl`` — an answer not older than that many seconds is given again (the list is polled)."""
    now = _mono()
    if ttl and _K6["at"] is not None and 0 <= now - _K6["at"] < ttl:
        return _K6["v"]
    try:
        from .. import addresses
        v = addresses.out6_now(runner or sysrun.default_runner())
    except Exception:                               # noqa: BLE001 — a warning is never the reason of a refusal
        v = None
    v = v if isinstance(v, bool) else None
    _K6.update(at=now, v=v)
    return v


def facts_of(info):
    """What the probe said, for the step «Что ставим» — the node's own facts (no secret): the system, memory, disk,
    its public addresses, the products already there, ufw."""
    v4 = [a["addr"] for a in info["addrs"] if a["family"] == 4 and kik.v4_pub(a["addr"])]
    v6 = [a["addr"] for a in info["addrs"] if a["family"] == 6 and kik.v6_pub(a["addr"])]
    # Н-75: the exits of the products there cannot be taken — the reason at the choice (the option unavailable)
    why = flow.take_why(info, [p for p in PRODUCTS if info["products"].get(p)])
    v4_uniq = [x for i, x in enumerate(v4) if x not in v4[:i]][:8]
    v6_uniq = [x for i, x in enumerate(v6) if x not in v6[:i]][:8]
    warns = flow.conflict_warnings(info.get("conflicts"), has_v6=bool(v6_uniq))
    conflicts = [{"code": c, "text": tr("gw_nodes.ui.conflict_" + c)} for c in warns if c in flow.CONFLICT_WARNS]
    pend = info.get("pending_rollback")
    pend = pend if isinstance(pend, str) and kik.IID(pend) else None
    partial = [p for p in (info.get("partial_products") or []) if p in PRODUCTS]
    return {"os": result.clean(info["node"]["os"], 64), "arch": result.clean(info["node"]["arch"], 32),
            "mem_mb": info["node"]["mem_mb"], "disk_free_mb": info["node"]["disk_free_mb"],
            "v4": v4_uniq,
            "v6": v6_uniq,
            "products": dict((k, info["products"].get(k)) for k in ("goinstaller",) + PRODUCTS),
            "ufw": dict(info["ufw"]),
            "conflicts": conflicts,
            "pending_rollback": pend,
            "partial_products": partial,
            "take_no": {"code": why[0], "text": flow.text(*why)} if why else None}


def _int(v, name):
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, (int, str)) or (isinstance(v, str) and not re.match(r"\A[0-9]{1,5}\Z", v)):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field=name), code=USAGE)
    return int(v)


def what_opts(v, facts):
    """The answer of the step «Что ставим» -> the fields of ``opts`` of flow.add (the rules of the CLI: cli_nodes._opts,
    flow.check_choice). A wrong value — KaskadError(USAGE) with the words for the person. ``facts`` — facts_of()."""
    if not isinstance(v, dict):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="value"), code=USAGE)
    extra = sorted(k for k in v if k not in WHAT_KEYS)
    if extra:
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field=result.clean(extra[0], 24)), code=USAGE)
    pend = (facts or {}).get("pending_rollback")
    if isinstance(pend, str) and kik.IID(pend):
        raise KaskadError(flow.text("E_ROLLBACK_PENDING", {"iid": pend}), code=USAGE)
    if v.get("take") is True:
        return _take_opts(v, facts)
    if v.get("accept_terms") is not True:              # W2.0: the terms — a tick on the same step, never assumed
        raise KaskadError(tr("gw_nodes.web.err.terms"), code=USAGE)
    prods = v.get("products")
    if not isinstance(prods, list) or not prods or any(p not in PRODUCTS for p in prods) or len(set(prods)) != len(prods):
        raise KaskadError(tr("gw_nodes.web.err.products"), code=USAGE)
    prods = [p for p in PRODUCTS if p in prods]
    partial = (facts or {}).get("partial_products") or []
    for p in prods:
        if p in partial:
            raise KaskadError(flow.text("E_PARTIAL_INSTALL", {"product": p}), code=USAGE)
    have = (facts or {}).get("products") or {}
    for p in prods:
        if have.get(p):
            d = {"product": p, "version": have[p], "mode": "?"}
            if (facts or {}).get("take_no"):        # review 3.3.7.23 (d): its exits cannot be taken — no such advice
                d["take"] = "no"
            raise KaskadError(flow.text("E_PRODUCT_PRESENT", d), code=USAGE)
    ga_mode = v.get("ga_mode") if "goamnezia" in prods else None
    gv_mode = v.get("gv_mode") if "govless" in prods else None
    if "goamnezia" in prods:
        ga_mode = ga_mode or "lite"
        if ga_mode not in kik.MODES["goamnezia"] or (len(prods) == 2 and ga_mode != "lite"):
            raise KaskadError(tr("gw_nodes.web.err.ga_mode"), code=USAGE)
    if "govless" in prods and gv_mode not in kik.MODES["govless"]:
        raise KaskadError(tr("gw_nodes.err.gv_domain"), code=USAGE)
    need = (ga_mode in kik.DOMAIN_MODES["goamnezia"]) or (gv_mode in kik.DOMAIN_MODES["govless"])
    domain = v.get("domain") if need else None
    if need and not (isinstance(domain, str) and kik.domain_ok(domain)):
        raise KaskadError(tr("gw_nodes.err.bad_domain"), code=USAGE)
    fams = v.get("families")
    v6 = list((facts or {}).get("v6") or [])
    v4_facts = list((facts or {}).get("v4") or [])
    no_k6 = bool((facts or {}).get("kaskad_v6") is False and v4_facts)
    addr4, addr6 = v.get("addr4") or None, v.get("addr6") or None
    if fams is None:
        fams = [4, 6] if (v6 and addr6 != "none" and not no_k6) else [4]
    elif addr6 == "none":
        if fams == [6]:
            raise KaskadError(tr("gw_nodes.web.err.families"), code=USAGE)
        if fams == [4, 6]:
            fams = [4]
    if fams not in ([4], [6], [4, 6]) or (6 in fams and not v6):
        raise KaskadError(tr("gw_nodes.web.err.families"), code=USAGE)
    group = v.get("group")
    if group not in (None, "") and not (isinstance(group, str) and GROUP.match(group)):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="group"), code=USAGE)
    sh = v.get("shield")
    if sh is None:
        sh = {"scan": True, "vk": True}
    if not isinstance(sh, dict) or set(sh) != {"scan", "vk"} or not all(isinstance(x, bool) for x in sh.values()):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="shield"), code=USAGE)
    dl = v.get("docker_user_lock")
    if dl is None:
        dl = False
    elif not isinstance(dl, bool):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="docker_user_lock"), code=USAGE)
    ufw_en = v.get("ufw_enable")
    if ufw_en is None:
        ufw_en = False
    elif not isinstance(ufw_en, bool):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="ufw_enable"), code=USAGE)
    ac = v.get("auto_compat")
    if ac is None:
        ac = True
    elif not isinstance(ac, bool):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="auto_compat"), code=USAGE)
    pp, sp, gp = _int(v.get("gv_panel_port"), "gv_panel_port"), _int(v.get("gv_sub_port"), "gv_sub_port"), \
        _int(v.get("ga_port"), "ga_port")
    dns = v.get("ga_dns")
    if dns in (None, "", []):
        dns = None
    elif not isinstance(dns, list) or not all(isinstance(x, str) and len(x) <= 15 for x in dns):
        raise KaskadError(tr("gw_nodes.err.bad_dns"), code=USAGE)
    if addr4 is not None and addr4 not in ((facts or {}).get("v4") or []):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="addr4"), code=USAGE)
    if addr6 is not None and addr6 != "none" and addr6 not in v6:
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="addr6"), code=USAGE)
    out = {"products": prods, "ga_mode": ga_mode, "gv_mode": gv_mode, "domain": domain if need else None,
           "families": fams, "group": group or None, "shield": dict(sh), "docker_user_lock": dl,
           "ufw_enable": ufw_en, "auto_compat": ac,
           "gv_panel_port": pp if "govless" in prods else None, "gv_sub_port": sp if "govless" in prods else None,
           "ga_profiles": [flow.default_ga_profile(gp)] if gp is not None and "goamnezia" in prods else None,
           "ga_dns": dns if "goamnezia" in prods else None, "addr4": addr4, "addr6": addr6,
           # «Поставить N выходов» is the answer to «Поставить?» and the terms are ticked (W2.0): flow.add asks neither
           "accept_terms": True, "yes": True}
    try:
        flow.check_choice(dict(out))                     # the ports, the profile and DNS — by the schema of the key
    except flow.NodeError as e:
        raise KaskadError(str(e), code=USAGE)
    return out


def _take_opts(v, facts):
    """«Взять выходы с установленного продукта» (U2, Н-65): the products that stand on the node (the probe), the
    families, the group and the main addresses; nothing to install — no terms, no modes, no ports."""
    extra = sorted(k for k in v if k not in TAKE_KEYS and v.get(k) not in (None, "", [], False))
    if extra:
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field=result.clean(extra[0], 24)), code=USAGE)
    have = (facts or {}).get("products") or {}
    prods = [p for p in PRODUCTS if have.get(p)]
    if not prods:
        raise KaskadError(tr("gw_nodes.web.err.take_none"), code=USAGE)
    partial = (facts or {}).get("partial_products") or []
    for p in prods:
        if p in partial:
            raise KaskadError(flow.text("E_PARTIAL_INSTALL", {"product": p}), code=USAGE)
    no = (facts or {}).get("take_no")
    if isinstance(no, dict) and isinstance(no.get("text"), str):   # Н-75: the window showed it unavailable already
        raise KaskadError(no["text"], code=USAGE)
    v6 = list((facts or {}).get("v6") or [])
    v4_facts = list((facts or {}).get("v4") or [])
    no_k6 = bool((facts or {}).get("kaskad_v6") is False and v4_facts)
    addr4, addr6 = v.get("addr4") or None, v.get("addr6") or None
    fams = v.get("families")
    if fams is None:
        fams = [4, 6] if (v6 and addr6 != "none" and not no_k6) else [4]
    elif addr6 == "none":
        if fams == [6]:
            raise KaskadError(tr("gw_nodes.web.err.families"), code=USAGE)
        if fams == [4, 6]:
            fams = [4]
    if fams not in ([4], [6], [4, 6]) or (6 in fams and not v6):
        raise KaskadError(tr("gw_nodes.web.err.families"), code=USAGE)
    ufw_en = v.get("ufw_enable")
    if ufw_en is None:
        ufw_en = False
    elif not isinstance(ufw_en, bool):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="ufw_enable"), code=USAGE)
    ac = v.get("auto_compat")
    if ac is None:
        ac = True
    elif not isinstance(ac, bool):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="auto_compat"), code=USAGE)
    group = v.get("group")
    if group not in (None, "") and not (isinstance(group, str) and GROUP.match(group)):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="group"), code=USAGE)
    if addr4 is not None and addr4 not in ((facts or {}).get("v4") or []):
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="addr4"), code=USAGE)
    if addr6 is not None and addr6 != "none" and addr6 not in v6:
        raise KaskadError(tr("gw_nodes.web.err.bad_field", field="addr6"), code=USAGE)
    return {"take": True, "products": prods, "families": fams, "group": group or None, "addr4": addr4,
            "addr6": addr6, "ga_mode": None, "gv_mode": None, "domain": None, "shield": {"scan": True, "vk": True},
            "ufw_enable": ufw_en, "auto_compat": ac,
            "gv_panel_port": None, "gv_sub_port": None, "ga_profiles": None, "ga_dns": None, "accept_terms": True,
            "yes": True}


# ── the session process ───────────────────────────────────────────────────

class _Cancel(KaskadError):
    def __init__(self, why):
        self.why = why
        super().__init__(tr("gw_nodes.ui.cancelled"), code=USAGE)


def _peer_ok(conn):
    so = getattr(socket, "SO_PEERCRED", None)
    if so is None:                                  # not Linux (the tests): the 0700 directory guards it
        return True
    try:
        _pid, uid, _gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, so, struct.calcsize("3i")))
    except OSError:
        return False
    return uid == os.geteuid()


def _zero(buf):
    for i in range(len(buf)):
        buf[i] = 0


class Session(object):
    """The state of one session in its process: the question waited for, the answer, the cancel."""

    def __init__(self, st):
        self.st = st
        self.sid = st["sid"]
        self.cv = threading.Condition()
        self.waiting = None                 # the step whose answer is waited for
        self.options = 0
        self.answer = None                  # (step, value)
        self.cancel = None                  # None | "cancelled" | "expired"
        self.past = False                   # «Поставить» pressed: no cancel any more (Ш5 and the service go on)
        self.done = False
        self.asked = _mono()

    def save(self, **fields):
        self.st.update(fields)
        self.st["updated"] = max(int(_now()), int(self.st.get("updated") or 0) + 1)
        _write(self.st)

    def say(self, line):
        lines = (list(self.st.get("lines") or []) + [result.clean(line, 300)])[-LINES_MAX:]
        with self.cv:
            self.save(lines=lines)

    # the main thread: a question and its answer
    def ask(self, step, **fields):
        with self.cv:
            if self.cancel:
                raise _Cancel(self.cancel)
            self.waiting, self.answer, self.asked = step, None, _mono()
            self.options = len(fields.get("options") or [])
            self.save(step=step, phase=PHASE_OF[step], waiting=True, asked=int(_now()), error=None, **fields)
            while True:
                if self.cancel:
                    self.waiting = None
                    raise _Cancel(self.cancel)
                if self.answer is not None and self.answer[0] == step:
                    value = self.answer[1]
                    self.answer, self.waiting = None, None
                    self.save(step="working", phase=PHASE_AFTER[step], waiting=False, question=None, options=None,
                              default=None, line=None, terms=None, asked=None, was=None)
                    return value
                left = IDLE - (_mono() - self.asked)
                if left <= 0:
                    self.cancel = "expired"
                    continue
                self.cv.wait(min(left, 1.0))

    # the thread of the socket: requests of the panel
    def _sid_ok(self, msg):
        sid = msg.get("sid")
        return isinstance(sid, str) and bool(SID.match(sid)) and hmac.compare_digest(self.sid, _hash(sid))

    def take(self, msg, payload):
        op = msg.get("op")
        if op == "cancel":
            return self.take_cancel(msg)
        if not self._sid_ok(msg):
            return {"ok": False, "code": "sid"}
        if op == "password":
            return self.take_password(payload)
        if op == "answer":
            return self.take_answer(msg)
        return {"ok": False, "code": "bad_op"}

    def take_answer(self, msg):
        step, value = msg.get("step"), msg.get("value")
        with self.cv:
            if self.waiting is None or step != self.waiting or step == "password":
                return {"ok": False, "code": "not_now", "step": self.st.get("step")}
            if step == "what":
                try:
                    value = what_opts(value, self.st.get("facts") or {})
                except KaskadError as e:
                    return {"ok": False, "code": "bad", "error": str(e)}
            elif isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= self.options:
                return {"ok": False, "code": "bad", "error": tr("gw_nodes.web.err.bad_field", field="value")}
            if step == "confirm" and value == 1:
                self.past = True
            self.answer = (step, value)
            self.cv.notify_all()
        return {"ok": True}

    def take_password(self, payload):
        """The password only while the step ``password`` waits (after «Совпадает» — the step fp is behind); the bytes
        are the caller's buffer (zeroed by it)."""
        with self.cv:
            if self.waiting != "password":
                return {"ok": False, "code": "not_now", "step": self.st.get("step")}
            if not 0 < len(payload) <= PW_MAX or any(b in (0, 10, 13) for b in payload):
                return {"ok": False, "code": "bad", "error": tr("gw_nodes.web.err.password")}
            try:
                pw = str(payload, "utf-8")
            except UnicodeDecodeError:
                return {"ok": False, "code": "bad", "error": tr("gw_nodes.web.err.password")}
            self.answer = ("password", pw)
            pw = None
            self.cv.notify_all()
        return {"ok": True}

    def take_cancel(self, msg):
        """By the id of the session, or ``force`` (the panel's «Отменить ту» from another tab — the owner of the panel
        asked; the panel checked the login and the forged requests)."""
        if msg.get("force") is not True and not self._sid_ok(msg):
            return {"ok": False, "code": "sid"}
        with self.cv:
            if self.past:
                return {"ok": False, "code": "too_late"}
            if self.cancel is None:
                self.cancel = "cancelled"
            busy = self.waiting is None
            self.cv.notify_all()
        if busy and not self.done:
            os.kill(os.getpid(), signal.SIGINT)     # a step is being done: stopped like Ctrl-C of the CLI (_abort)
        return {"ok": True}

    def serve(self, srv):
        while not self.done:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            buf = bytearray(MSG_MAX)
            mv = None
            try:
                conn.settimeout(10)
                if not _peer_ok(conn):
                    continue
                n = 0
                mv = memoryview(buf)
                while n < MSG_MAX:
                    got = conn.recv_into(mv[n:])
                    if not got:
                        break
                    n += got
                i = bytes(buf[:min(n, 4096)]).find(b"\n")
                try:
                    msg = json.loads(bytes(buf[:i]).decode("ascii")) if i > 0 else None
                except ValueError:
                    msg = None
                if not isinstance(msg, dict):
                    reply = {"ok": False, "code": "bad_op"}
                else:
                    reply = self.take(msg, mv[i + 1:n])
                conn.sendall(json.dumps(reply, ensure_ascii=False).encode("utf-8"))
            except (OSError, ValueError):
                pass
            finally:
                if mv is not None:
                    mv.release()
                _zero(buf)                          # the password, when it came, is no more in this buffer
                conn.close()


class WebUi(flow.Ui):
    """The questions of ``flow.add`` as steps of the window (W2): a question goes into the state, the answer comes
    through the socket. ``choose`` knows its question by the flag of the CLI (the same question of the same ``add``)."""

    STEP_OF = {"--fingerprint": "fp", "--accept-terms": "terms", "--yes": "confirm", "--retake": "retake"}

    def __init__(self, sess):
        self.s = sess
        self.shown = []

    def say(self, line):
        self.s.say(line)

    def seen(self, kind, data):
        if kind == "hostkey":
            with self.s.cv:
                self.s.save(fp=result.clean(data.get("fp"), 80), key_type=result.clean(data.get("type"), 32))
        elif kind == "setup":                       # Ш5 begins: a cancel that came before — now; after — «too_late»
            with self.s.cv:
                if self.s.cancel:
                    raise _Cancel(self.s.cancel)
                self.s.past = True
                self.s.save(phase="setup", setup_at=int(_now()))
        elif kind == "retake":                      # NODE-RETAKE (nit 2): which question the step «retake» draws —
            with self.s.cv:                          # a fixed word, never the node's
                self.s.save(was="left" if data.get("was") == "left" else "other")

    def show_secret(self, lines):
        self.shown.extend(result.clean(x, 400) for x in list(lines)[:60])
        if self.shown and self.s.st.get("phase") == "check":    # the terms of the products the person ticked (after
                                                                # «what»): shown at the step «Установка»
            with self.s.cv:
                self.s.save(terms=list(self.shown)[-60:])

    def choose(self, question, options, default=1, flag=None):
        if flag == "--take":                         # U2, Н-65: the window chose at «Что ставим» (``take``) — not taken:
            return 2                                 # the refusal «уже стоит» with its words, as before
        step = self.STEP_OF.get(flag)
        if flag is None and question == tr("gw_nodes.ui.root_line_q"):
            step = "key"
        if step is None:                             # a question this window does not know: nothing is guessed
            raise _Cancel("cancelled")
        extra = {}
        if step == "key":
            extra["line"] = self.shown[-1] if self.shown else None
        elif step == "terms":
            extra["terms"] = list(self.shown)
        self.shown = []
        v = self.s.ask(step, question=result.clean(question, 400), default=default,
                       options=[result.clean(o, 120) for o in options], **extra)
        if v != 1 and step in ("fp", "key", "retake", "confirm"):   # «Нет — отменить»: flow.add undoes, cancelled
            with self.s.cv:
                self.s.cancel = self.s.cancel or "cancelled"
        return v

    def password(self, prompt):
        return self.s.ask("password", question=result.clean(prompt, 200))

    def what(self, opts, info):
        facts = dict(facts_of(info), kaskad_v6=kaskad_v6())      # owner 14.11: no IPv6 on this server — said here
        with self.s.cv:
            self.s.save(facts=facts)
        opts.update(self.s.ask("what", facts=facts))
        return True


def _opts(o):
    return {"host": o["host"], "port": int(o["port"]), "auth": o["auth"], "fingerprint": None,
            # both products for the record of this address (flow._same_host): any product of a node already here
            # refuses before the host key; the person's choice comes at the step «what»
            "products": list(PRODUCTS), "ga_mode": None, "ga_profiles": None, "ga_dns": None, "gv_mode": None,
            "gv_transport": None, "gv_fp": None, "gv_panel_port": None, "gv_sub_port": None, "gv_sni": None,
            "domain": None, "site": None, "families": None, "addr4": None, "addr6": None,
            "shield": {"scan": True, "vk": True}, "docker_user_lock": False, "allow": [], "ref": None, "group": None,
            "lang": o.get("lang") if o.get("lang") in ("ru", "en") else "ru", "accept_terms": False, "yes": False,
            "by": "panel"}


def _detail(d):
    return dict((k, result.clean(v, 80) if isinstance(v, str) else v) for k, v in (d or {}).items()
                if isinstance(k, str) and isinstance(v, (str, int)) and not isinstance(v, bool))


def session_main(runner=None):
    """The process of a session (``kaskadctl gw exit-node web-session``): the state «starting» the panel wrote is taken
    (a second process or a hand run — rc 2, nothing done), ``flow.add`` runs to its end; the state says how it ended."""
    with _lock():
        st = _read()
        if st is None or st.get("step") != "starting" or st.get("pid"):
            return 2
        sess = Session(st)
        sess.save(pid=os.getpid(), step="scan", phase="fp")
    path = sock_path()
    try:
        os.unlink(path)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        srv.bind(path)
    except OSError:
        srv.close()
        with sess.cv:
            sess.save(step="failed", code="E_SESSION", waiting=False)
        return 1
    finally:
        os.umask(old)
    srv.listen(4)
    srv.settimeout(0.5)
    t = threading.Thread(target=sess.serve, args=(srv,), name="kaskad-node-add")
    t.daemon = True
    t.start()

    def term(signum, frame):                        # systemctl stop / the end of the panel's unit
        if not sess.past:
            raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, term)
    end = {"step": "failed", "code": "E_INTERNAL"}
    try:
        res = flow.add(_opts(st["opts"]), WebUi(sess), runner=runner or sysrun.default_runner(), follow=False)
        end = {"step": "started", "phase": "install", "node": res["node"], "iid": res["iid"]}
    except (_Cancel, KeyboardInterrupt) as e:
        end = {"step": "cancelled", "reason": getattr(e, "why", None) or sess.cancel or "cancelled"}
    except flow.NodeError as e:
        end = {"step": "refused", "code": result.clean(e.ncode, 40), "detail": _detail(e.detail),
               "record": getattr(e, "record", None)}
    except KaskadError as e:
        if sess.cancel:
            end = {"step": "cancelled", "reason": sess.cancel}
        else:
            end = {"step": "refused", "code": "E_USAGE", "message": util.redact(str(e))[:300]}
    except sshc.SshError as e:                      # scan() runs before flow.add()'s own SshError handler
        end = {"step": "refused", "code": result.clean(e.code, 40)}
    except Exception as e:                          # noqa: BLE001 — a bug: the type only (never a value) to the journal
        flow.log("web-failed", why=type(e).__name__)
        end = {"step": "failed", "code": "E_INTERNAL"}
    finally:
        sess.done = True
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        with sess.cv:
            sess.save(waiting=False, question=None, options=None, default=None, line=None, terms=None, asked=None,
                      **end)
        try:
            srv.close()
        except OSError:
            pass
        try:
            os.unlink(path)
        except OSError:
            pass
    return 0
