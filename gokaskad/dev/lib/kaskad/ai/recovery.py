"""Verify reversible AI changes outside the panel and the model loop."""
import os
import re
import subprocess
import threading
import time

from .. import paths
from . import operations, store

INTERVAL = 120
_SERVICES = ("kaskad-panel", "kaskad-gw-collect", "kaskad-gw-xray", "kaskad-egress")
_lock = threading.Lock()
_due = 0


def _active():
    if paths.root():
        return []
    return [s for s in _SERVICES if subprocess.run(["/usr/bin/systemctl", "is-active", "--quiet", s],
            timeout=4, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0]


def _timer(ref):
    if paths.root():
        return
    # No prompt or argument from the model is passed into this root process.
    if not re.fullmatch("rb_[0-9a-f]{12}", ref):
        raise ValueError("bad id")
    subprocess.run(["/usr/bin/systemd-run", "--quiet", "--collect", "--unit=kaskad-ai-check-" + ref,
                    "--on-active=%ds" % (INTERVAL + 3), "/usr/bin/python3", "-I", "-B", "-c",
                    "import sys;sys.path.insert(0,'/opt/kaskad/lib/current');"
                    "from kaskad.ai import recovery; recovery.verify(sys.argv[1])", ref],
                   check=True, timeout=8, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _save(rec):
    from . import autopilot as ap
    with store.ai_lock():
        rows = ap._load_rollbacks_unlocked()
        rows = [r for r in rows if r.get("id") != rec["id"]]
        if len([r for r in rows if r.get("watch")]) >= 39:
            raise ValueError("too many pending verifications")
        rows.append(rec)
        ap._save_rollbacks_unlocked(rows)


def prepare(rec):
    if not rec or rec["tool"] == "exit_mute_manage":
        return
    from . import autopilot as ap
    if rec["tool"] == "exit_standby" and not ap._has_healthy_alternative_exit(rec["arguments"]["id"]):
        raise ValueError("last exit")
    rec.update(watch=True, prepared=True, deadline=int(time.time())+INTERVAL, services=_active())
    _timer(rec["id"])
    _save(rec)


def finish(rec, success):
    from . import autopilot as ap
    if not rec:
        return None
    if not rec.get("watch"):
        return ap._activate_snapshot(rec) if success else None
    if not ap._matches_snapshot(rec, "after"):
        rec.update(watch=False, discarded=True)
        _save(rec)
        return None
    from ..gw import policy_ops
    rec.update(prepared=False, revision=policy_ops.current_rev())
    _save(rec)
    return rec["id"]


def healthy(rec):
    from ..gw import exits
    from . import autopilot as ap
    if not set(rec["services"]).issubset(_active()):
        return False
    snapshot = exits.load_snapshot()
    # The disk snapshot timestamp changes on state transitions only.
    # The rolling window in /run is updated after every observation.
    def usable(row):
        tries = row.get("tries") or []
        return (row.get("alive") is True and row.get("state") == "ok"
                and not row.get("unstable") and not row.get("recovering")
                and tries and tries[-1][1] == 1 and rec["ts"] < tries[-1][0] <= time.time()+5)
    if rec["tool"] == "exit_standby":
        return ap._has_healthy_alternative_exit(rec["arguments"]["id"], since=rec["ts"])
    if rec["tool"] == "exit_restore":
        row = snapshot["exits"].get(rec["arguments"]["id"]) or {}
        return bool(usable(row))
    return any(usable(r) for r in snapshot["exits"].values())


def _unwatch(ref, discard=False):
    from . import autopilot as ap
    with store.ai_lock():
        rows = ap._load_rollbacks_unlocked()
        for row in rows:
            if row.get("id") == ref:
                row.update(watch=False, prepared=False, discarded=discard)
        ap._save_rollbacks_unlocked(rows)


def verify(ref):
    from ..gw import policy_ops
    from . import autopilot as ap
    with store.ai_lock():
        rows = ap._load_rollbacks_unlocked()
        rec = next((r for r in rows if r["id"] == ref), None)
        if (not rec or not rec.get("watch") or rec["deadline"] > time.time()
                or rec.get("checking", 0) > time.time()-180 or rec.get("claimed_at", 0) > time.time()-600):
            return
        rec["checking"] = int(time.time())
        ap._save_rollbacks_unlocked(rows)
    if rec.get("rolled_back_at") or not ap._matches_snapshot(rec, "after"):
        _unwatch(ref, discard=True)
        return
    if rec.get("revision") and rec["revision"] != policy_ops.current_rev():
        _unwatch(ref, discard=True)
        operations.note("superseded", "info", tool=rec["tool"])
        return
    try:
        ok = healthy(rec)
    except Exception:
        ok = False
    if ok:
        _unwatch(ref)
        operations.note("verified", "ok", tool=rec["tool"])
        return
    if rec.get("prepared"):
        rec["prepared"] = False
        _save(rec)
    try:
        result = ap.rollback_action(ref, actor="recovery")
    except Exception:
        from ..i18n import tr
        result = {"ok": False, "error": tr("ai.rollback.unsupported")}
    _unwatch(ref)
    operations.note("automatic", "ok" if result["ok"] else "error", tool=rec["tool"])
    try:
        from ..bot.handlers_ai import send_autopilot_report
        send_autopilot_report(dict(acted=True, report=result.get("reply") or result.get("error")))
    except Exception:
        pass


def tick():
    """Collector fallback after a reboot, even when the model or HTTP panel is unavailable."""
    global _due
    if time.monotonic() < _due or not os.path.isfile(store.ai_rollbacks_path()):
        return
    _due = time.monotonic() + 30
    if not _lock.acquire(False):
        return

    def work():
        try:
            from . import autopilot as ap
            for r in reversed(ap._load_rollbacks_unlocked()):
                if r.get("watch") and r.get("deadline", 0) <= time.time():
                    verify(r["id"])
        finally:
            _lock.release()
    threading.Thread(target=work, name="kaskad-ai-verify", daemon=True).start()
