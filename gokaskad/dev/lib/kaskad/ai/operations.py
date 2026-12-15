"""Cross-process progress, cancellation and owner decisions for the built-in agent.

Keep structured, public facts only. Never persist a prompt, arbitrary terminal
output, provider response, shell argument, credential or model deliberation.
"""
import contextlib
import functools
import hashlib
import inspect
import json
import os
import re
import secrets
import threading
import time

from .. import util
from ..i18n import tr
from . import store

_local = threading.local()
# Public model commentary lives only for the duration of the watched request.
_commentary = {}
_commentary_lock = threading.Lock()


def path():
    return os.path.join(os.path.dirname(store.ai_rollbacks_path()), "ai_operations.json")


def _read():
    try:
        with open(path(), encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        doc = {"runs": [], "grants": [], "events": [], "leases": {}}
    if not isinstance(doc, dict) or not all(isinstance(doc.get(k), list) for k in ("runs", "events", "grants")):
        raise ValueError("invalid activity store")
    return doc


@contextlib.contextmanager
def edit():
    with store.ai_lock():
        doc = _read()
        yield doc
        doc["events"] = doc["events"][-500:]
        doc["runs"] = [r for r in doc["runs"] if not r.get("finished") and r["start"] > time.time()-3600]
        store.ensure_private_parent(path())
        util.atomic_write(path(), util.json_text(doc), 0o600)


def current():
    return getattr(_local, "run", None)


@contextlib.contextmanager
def watch_request(ref):
    """Correlate an authenticated web request with its own progress, never a stop/approval ID."""
    old = getattr(_local, "watch", None)
    _local.watch = ref if isinstance(ref, str) and re.fullmatch("[a-f0-9]{32}", ref) else None
    try:
        yield
    finally:
        _local.watch = old


def watching():
    return bool(getattr(_local, "watch", None))


def publish_brief(text):
    run = current()
    if run and watching():
        with _commentary_lock:
            lines = _commentary.setdefault(run["id"], [])
            if text not in lines and len(lines) < 6:
                lines.append(text)


def watch_view(ref, lang, channel="web"):
    if not isinstance(ref, str) or not re.fullmatch("[a-f0-9]{32}", ref):
        return {"ok": False}
    with store.ai_lock():
        doc = _read()
        events = doc["events"]
        start = next((e for e in reversed(events) if e.get("watch") == ref and e["channel"] == channel), None)
        if not start:
            return {"ok": True, "steps": [], "terminal": []}
        rid = start["run"]
        active = next((r for r in doc["runs"] if r["id"] == rid and r["channel"] == channel
                       and not r.get("finished")), None)
        sessions = [s for s in _tails() if s["id"] == rid and s["channel"] == channel]
    steps = []
    phase = "model"
    for event in events:
        if event["run"] != rid or event["channel"] != channel:
            continue
        key = event["key"]
        if key == "summary":
            phase = "summary"
        elif key in ("tool_done", "result", "no_guard"):
            phase = "analyzing"
        elif key == "tool" or key.startswith("ssh_"):
            phase = "checking" if key.startswith("ssh_") else "tool"
        if key.startswith("ssh_") or key in ("tool", "pending", "no_guard", "verified", "automatic"):
            text = tr("ai.ops." + key, lang, **event["fields"])
            tool = event["fields"].get("tool")
            if key == "tool" and tool in ("gateway_status", "gateway_check", "host_health", "exits_list", "exit_groups_list"):
                text = tr("ai.check." + tool, lang)
            if not steps or steps[-1] != text:
                steps.append(text)
    with _commentary_lock:
        briefs = list(_commentary.get(rid, ()))
    status = {"ok": True, "steps": steps[-6:], "terminal": sessions, "briefs": briefs}
    if active:
        status.update(run_id=rid, phase="stopping" if active.get("stop") else phase)
    return status


def _event(doc, key, state, fields, run=None):
    run = run or current() or {}
    doc["events"].append(dict(id=secrets.token_hex(8), ts=int(time.time()), run=run.get("id", ""),
                              channel=run.get("channel", "system"), key=key, state=state, fields=fields))


# A short cross-process tail on tmpfs. It never enters the durable event journal.
def _terminal_path():
    return os.path.join(store.ai_run_dir(), "terminal.json")


def _tails():
    try:
        with open(_terminal_path(), encoding="utf-8") as f:
            items = json.load(f)
        return [r for r in items if not r.get("finished") and r["start"] > time.time()-3600
                or r.get("finished", 0) > time.time()-120]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def frame(kind, text="", target="", *, run=None):
    """Trusted command names, checked measurements and filtered sandbox lines only."""
    run = run or current()
    if not run or kind not in ("ssh", "command", "action", "stdout", "output", "error", "exit", "end"):
        return
    now = time.time()
    try:
        with store.ai_lock():
            items = _tails()
            # A model turn can use several servers, then continue without SSH.
            tail = next((r for r in items if r["id"] == run["id"] and r.get("target") and not r.get("finished")), None)
            if not tail:
                if kind == "end" or not re.fullmatch(r"k3|n-[0-9a-f]{8}", target):
                    return
                tail = dict(id=run["id"], channel=run["channel"], start=now, target=target, lines=[])
                items.append(tail)
            if kind == "end":
                tail.update(finished=now, state=text)
            else:
                tail["lines"].append(dict(ts=now, kind=kind, text=text[:4096], target=target))
                tail["lines"] = tail["lines"][-96:]
                while sum(len(line["text"]) for line in tail["lines"]) > 16384:
                    tail["lines"].pop(0)
            util.atomic_write(_terminal_path(), util.json_text(items[-8:]), 0o600)
    except OSError:
        pass  # A viewer failure must never repeat or change an operation.


def terminal(runs):
    ids = {r["id"] for r in runs}
    with store.ai_lock():
        items = _tails()
        # Ignore pre-upgrade tails that mixed chat, MCP and SSH without a server.
        active = [r for r in items if r.get("target") and r["id"] in ids and not r.get("finished")]
        closed = [r for r in items if r.get("target") and r.get("finished")]
        if not items:
            with contextlib.suppress(OSError):
                os.unlink(_terminal_path())
        if active:
            return active
        return [max(closed, key=lambda r: r["finished"])] if closed else []


def note(key, state="info", **fields):
    with edit() as doc:
        _event(doc, key, state, fields)


def stopped():
    run = current()
    if not run:
        return False
    with store.ai_lock():
        return not any(r["id"] == run["id"] and not r.get("stop") for r in _read()["runs"])


class Stopped(Exception):
    pass


def checkpoint():
    if stopped():
        raise Stopped()


def tracked(kind):
    """One server-assigned execution ID per turn, shared by nested tool calls."""
    def wrap(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def execute(*args, **kwargs):
            if current():
                return fn(*args, **kwargs)
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            params = bound.arguments
            channel = params.get("actor", params.get("channel", kind if kind != "chat" else "web"))
            if channel == "telegram_group":
                return fn(*args, **kwargs)
            channel = "telegram" if str(channel).startswith("telegram") else channel
            lang = params.get("lang", "ru")
            run = dict(id=secrets.token_hex(12), start=int(time.time()), pid=os.getpid(),
                       channel=channel if channel in ("web", "telegram", "collector", "recovery") else "system")
            with edit() as doc:
                doc["runs"].append(run)
                _event(doc, kind, "start", {}, run)
                if run["channel"] in ("web", "telegram") and watching():
                    doc["events"][-1]["watch"] = _local.watch
            _local.run = run
            state = "error"
            try:
                res = fn(*args, **kwargs)
                with _commentary_lock:
                    if res.get("ok") and _commentary.get(run["id"]):
                        res = dict(res, briefs=list(_commentary[run["id"]]))
                if res.get("confirm_card"):
                    state = "pending"
                else:
                    state = "ok" if res.get("ok") else "error"
                return res
            except Stopped:
                state = "stopped"
                return dict(ok=False, stopped=True, acted=False, tokens_used=0, error=tr("ai.ops.stopped", lang))
            finally:
                _local.run = None
                with _commentary_lock:
                    _commentary.pop(run["id"], None)
                with edit() as doc:
                    for r in doc["runs"]:
                        if r["id"] == run["id"]:
                            if r.get("stop"):
                                state = "stopped"
                            r["finished"] = True
                    _event(doc, kind, state, {}, run)
                    frame("end", state, run=run)
        return execute
    return wrap


def stop(ref):
    with edit() as doc:
        for run in doc["runs"]:
            if run["id"] == ref:
                if not run.get("stop"):
                    run["stop"] = True
                    _event(doc, "stop", "pending", {}, run)
                return True
    return False


def scope(action, target, binding):
    encoded = json.dumps([action, target, binding], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def allowed(scope_id):
    with store.ai_lock():
        return any(row["scope"] == scope_id for row in _read()["grants"])


def grant(scope_id, action, target, summary):
    with edit() as doc:
        if any(row["scope"] == scope_id for row in doc["grants"]):
            return
        doc["grants"].append(dict(id=secrets.token_hex(10), scope=scope_id, action=action, target=target,
                                  summary=summary, ts=int(time.time())))
        _event(doc, "grant", "ok", dict(action=action, target=target))


def revoke(ref):
    with edit() as doc:
        for row in doc["grants"]:
            if row["id"] == ref:
                doc["grants"].remove(row)
                _event(doc, "revoke", "ok", dict(action=row["action"], target=row["target"]))
                return True
    return False


def public(lang="ru", *, console=False):
    with store.ai_lock():
        doc = _read()
    events = []
    for e in doc["events"][-120:]:
        item = {k: e[k] for k in ("id", "ts", "state", "channel", "run")}
        fields = dict(e["fields"])
        if "action" in fields:
            fields["action"] = tr("ai.ssh." + fields["action"], lang, target=fields.get("target", ""), name="")
        item["text"] = tr("ai.ops." + e["key"], lang, **fields)
        if fields.get("rollback"):
            item["rollback"] = fields["rollback"]
        events.append(item)
    runs = []
    for r in doc["runs"]:
        if r["start"] < time.time()-3600:
            continue
        try:
            os.kill(r["pid"], 0)
        except ProcessLookupError:
            continue
        except PermissionError:
            pass
        runs.append({k: v for k, v in r.items() if k != "pid"})
    return {"ok": True, "runs": runs, "events": events, **({"terminal": terminal(runs)} if console else {}),
            "grants": [{k:v for k,v in row.items() if k != "scope"} for row in doc["grants"]]}


def ssh_result(args, data):
    if not data.get("ok"):
        return tr("ai.ops.failed", "en") if not data.get("error") else data["error"][:200]
    if "snapshot" in data:
        s = data["snapshot"]
        return " · ".join("%s %s" % (label, s[k]) for label,k in (
            ("disk_free_MiB", "root_free_mib"), ("ram_free_MiB", "ram_available_mib"),
            ("ram_MiB", "ram_total_mib"), ("swap_KiB", "swap_total_kib"), ("errors_1h", "errors_1h")) if k in s) or "OK"
    if "targets" in data:
        return ", ".join(t["id"] for t in data["targets"])
    if "status" in data:
        text = data.get("untrusted_output", "").strip()
        # Only display version/numeric output. The raw stdout may contain secrets.
        if (args.get("argv") in (["--version"], ["-V"], ["-u"]) and
                re.fullmatch(r"[a-zA-Z0-9+._-]{0,30} ?[0-9][a-zA-Z0-9+._-]{0,35}", text)):
            return text + " · exit " + str(data["status"])
        return "exit " + str(data["status"])
    return str(data.get("report") or data.get("installed") or data.get("version") or data.get("verdict") or "OK")
