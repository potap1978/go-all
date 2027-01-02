"""Live, admin-only Chrome viewport. Keep a single frame, never a recording."""
import os
import threading
import time

from . import activity, browser, control

_lock = threading.Lock()
_latest = {}


def publish(kind, key, event):
    image, point = event.get("image"), event.get("focus")
    if not browser._picture(image) or not browser._point(point, 2):
        return
    with _lock:
        _latest[kind, key] = dict(seq=time.monotonic_ns() // 1000, ts=int(time.time()), image=image, focus=point)
        if len(_latest) > 3:
            del _latest[next(iter(_latest))]


def clear(kind, key):
    with _lock:
        _latest.pop((kind, key), None)


def view(data):
    from . import pilot
    kind, key, after = data.get("kind"), data.get("job_id"), data.get("after", 0)
    if (set(data) - {"kind", "job_id", "after"} or kind not in ("read", "pilot")
            or not control._matches(control._ID, key) or type(after) is not int or after < 0):
        return {"ok": False, "code": "invalid"}
    job = None
    if kind == "pilot":
        job = pilot.status(key)
    elif os.path.isfile(control._path()):
        with control._db() as db:
            control._expire(db, int(time.time()))
            job = control._get(db, key)
    if not job:
        return {"ok": False, "code": "stale"}
    active = job["state"] in ("running", "queued", "choose", "awaiting", "trust", "ip_wait", "login", "ready")
    step = job.get("step", "session")
    events = job.get("events", [])
    if kind == "read":
        events = activity.snapshot(job)["events"]
        step = events[-1]["step"] if events else step
    # Only typed step names and timestamps. No DOM, private chat fields,
    # execution tokens, log lines, previous screenshots or SSH addresses.
    trail = []
    for event in events:
        name = event.get("step")
        ts = event.get("ts")
        if (name not in activity._STEPS and name not in (*pilot._BROWSER, "ip_check", "dns", "ssh", "install", "bind", "check")
                or type(ts) is not int or name in ("frame", "screen")):
            continue
        if not trail or trail[-1]["step"] != name:
            trail.append(dict(step=name, ts=ts // 1000 if kind == "read" else ts))
    detail = {"trail": trail[-12:], "api": bool(job.get("api_exit"))}
    if kind == "pilot":
        detail.update(confirmed=job.get("confirmed", False), accepted=job.get("accepted", False),
                      paid_risk=bool(job.get("paid_risk")), code=job.get("code"), expires_at=job.get("expires_at"),
                      product=job.get("product", "goamnezia"),
                      mode=job.get("mode", "lite"),
                      can_cancel=active and not job.get("paid_risk") and not job.get("order_id"))
        if detail["mode"] == "pro" and job.get("domain"):
            detail["domain"] = job["domain"]
        offer = job.get("quote") or job.get("selected_offer")
        suggestion = next((p for p in job.get("plans", []) if p["id"] == job.get("suggested")), None)
        if suggestion and not offer:
            detail["suggested_offer"] = {k: suggestion[k] for k in ("label", "price", "currency", "term")}
        if offer:
            detail["offer"] = {k: offer[k] for k in ("label", "price", "currency", "term") if k in offer}
    if kind == "pilot" and job.get("comment"):
        detail["comment"] = job["comment"]
    check = job.get("ip_check")
    if kind == "pilot" and isinstance(check, dict):
        detail["ip_check"] = {k: check[k] for k in ("ok", "total", "regions", "cached", "verdict") if k in check}
    with _lock:
        frame = _latest.get((kind, key)) if active else None
        frames = [frame] if frame and frame["seq"] > after else []
    return dict(ok=True, active=active, state=job["state"], step=step, frames=frames, has_frame=bool(frame), **detail)
