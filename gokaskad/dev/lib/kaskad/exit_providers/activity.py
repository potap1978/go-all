"""Bounded server-side activity feed. Only typed events, no page text, form values, URLs or requests."""
import threading
import time
from collections import OrderedDict

_LOCK = threading.Lock()
_LIVE = OrderedDict()
_STEPS = frozenset(("session", "request", "redirect", "inspect", "render", "result", "frame",
                    "cart", "typing", "validate", "queued", "started", "finished", "decision", "quote"))
_VIEWS = frozenset(("profile", "login", "dashboard", "services", "invoices", "captcha", "unknown", "cart"))
_ENGINES = frozenset(("local", "html", "chromium", "api"))


def _numbers(row, size):
    return isinstance(row, (list, tuple)) and len(row) == size and all(
        type(n) in (int, float) and 0 <= n <= 100 for n in row)


def observe(job, event):
    """The worker is untrusted. Reconstruct the event, retaining at most 24 events per job."""
    if not isinstance(event, dict):
        return
    step, view, engine = (event.get(k, default) for k, default in (
        ("step", ""), ("view", "unknown"), ("engine", "local")))
    if not all(isinstance(s, str) for s in (step, view, engine)):
        return
    if step not in _STEPS or view not in _VIEWS or engine not in _ENGINES:
        return
    item = dict(step=step, view=view, engine=engine, ts=int(time.time() * 1000))
    if step == "typing" and job["action"] == "promo" and type(event.get("length")) is int:
        item["length"] = max(0, min(len(job["target"]), event["length"]))
    if step == "decision" and job.get("actor") in ("panel", "telegram"):
        item["actor"] = job["actor"]
    with _LOCK:
        if step == "frame":
            boxes = event.get("boxes")
            if (not isinstance(boxes, list) or not 1 <= len(boxes) <= 36 or not _numbers(event.get("focus"), 2)
                    or any(not _numbers(r, 4) or r[0]+r[2] > 100 or r[1]+r[3] > 100 for r in boxes)):
                return
        job["events"] = (job.get("events", []) + [item])[-24:]
        _LIVE[job["job_id"]] = (time.monotonic(), job["events"])
        _LIVE.move_to_end(job["job_id"])
        while len(_LIVE) > 12:
            _LIVE.popitem(last=False)


def snapshot(job):
    with _LOCK:
        snapshot = _LIVE.get(job["job_id"])
        if snapshot and time.monotonic() - snapshot[0] < 180:
            return {"events": snapshot[1], "frames": []}
    return {"events": job.get("events", []), "frames": []}
