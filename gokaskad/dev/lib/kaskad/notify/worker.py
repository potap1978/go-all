"""Non-blocking bounded outbound webhook delivery worker & optional disk spool (Wave 2 · Stream 2C: K1).

* ``enqueue(webhook_rec, event_type, data)`` pushes jobs onto a bounded ``queue.Queue(maxsize=256)`` without
  blocking the caller (rejects the whole batch when full so a dead remote endpoint never stalls the gateway).
* ``flush(timeout=5.0)`` waits for queued deliveries to complete (deterministic tests & graceful shutdown).
* ``spool_write`` / ``drain_spool`` support unprivileged out-of-process execution under ``/var/lib/kaskad/notify/spool``
  (mode ``0600``) without root privileges.
"""

import binascii
import fcntl
import hashlib
import json
import os
import queue
import re
import threading
import time

from .. import paths, util
from . import webhooks

QUEUE_MAX = 256
MAX_ATTEMPTS = 2
RETRY_DELAY_S = 0.25

_LOCK = threading.Lock()
_QUEUE = queue.Queue(maxsize=QUEUE_MAX)
_THREAD = None
_STOP = threading.Event()


def spool_dir():
    return paths.P("/var/lib/kaskad/notify/spool")


def _should_retry(res):
    if res.get("ok"):
        return False
    err = res.get("error") or ""
    if err in ("superseded", "missing_secret", "ssrf_blocked", "invalid_url", "redirect_refused", "tls_error"):
        return False
    st = res.get("status")
    if isinstance(st, int) and 400 <= st < 500 and st != 429:
        return False
    return True


def _worker_loop():
    while True:
        try:
            job = _QUEUE.get(timeout=0.5)
        except queue.Empty:
            if _STOP.is_set():
                break
            continue
        if job is None:
            _QUEUE.task_done()
            break
        rec, ev_type, data, resolver, conn_factory = job
        try:
            delivery_id = webhooks._new_event_id()
            for attempt in range(MAX_ATTEMPTS):
                res = webhooks.deliver_one(rec, ev_type, data, event_id=delivery_id, resolver=resolver, conn_factory=conn_factory)
                if not _should_retry(res) or attempt + 1 >= MAX_ATTEMPTS or _STOP.is_set():
                    break
                time.sleep(RETRY_DELAY_S)
        except Exception:  # noqa: BLE001 — worker thread must stay alive
            pass
        finally:
            _QUEUE.task_done()


def _ensure_started():
    global _THREAD
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return
        _STOP.clear()
        t = threading.Thread(target=_worker_loop, name="kaskad-notify-worker", daemon=True)
        t.start()
        _THREAD = t


ensure_started = _ensure_started


class _WorkerHandle(object):
    """Lifecycle facade for ``gw.collect.loop`` without starting any thread on import."""

    def ensure_started(self):
        _ensure_started()

    def stop(self, timeout=2.0):
        stop_worker(timeout=timeout)

    def enqueue(self, webhook_rec, event_type, data, resolver=None, conn_factory=None):
        return enqueue(webhook_rec, event_type, data, resolver=resolver, conn_factory=conn_factory)

    def flush(self, timeout=5.0):
        return flush(timeout=timeout)


WORKER = _WorkerHandle()


def enqueue(webhook_rec, event_type, data, resolver=None, conn_factory=None):
    """Non-blocking enqueue of an outbound webhook delivery. Returns ``True`` if accepted."""
    return enqueue_all([webhook_rec], event_type, data, resolver=resolver, conn_factory=conn_factory)


def enqueue_all(records, event_type, data, resolver=None, conn_factory=None):
    """Admit an event atomically, so retry after a full queue cannot duplicate a partial fan-out."""
    items = [(dict(rec), str(event_type), dict(data or {}), resolver, conn_factory) for rec in records]
    if not items:
        return True
    _ensure_started()
    # All producers, including stop_worker, use this lock. The consumer can only free space.
    with _LOCK:
        if _STOP.is_set() or (_QUEUE.maxsize and _QUEUE.qsize() + len(items) > _QUEUE.maxsize):
            return False
        for item in items:
            _QUEUE.put_nowait(item)
        return True


def flush(timeout=5.0):
    """Wait up to ``timeout`` seconds until all queued webhook jobs finish."""
    deadline = time.monotonic() + float(timeout)
    while _QUEUE.unfinished_tasks > 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    return _QUEUE.unfinished_tasks == 0


def stop_worker(timeout=2.0):
    global _THREAD
    with _LOCK:
        t = _THREAD
        if t is None:
            return
        _STOP.set()
        try:
            _QUEUE.put_nowait(None)
        except queue.Full:
            pass
    t.join(timeout=timeout)
    with _LOCK:
        if _THREAD is t and not t.is_alive():
            _THREAD = None


def _recipient(rec):
    # Legacy records may lack a revision. Bind those to their original URL too,
    # without copying a private path or a credential into another file.
    fields = [rec.get(k) for k in ("id", "revision", "binding", "kind", "url")]
    return hashlib.sha256(util.json_text(fields).encode("utf-8")).hexdigest()


def spool_write(event_type, data, now=None):
    """Persist one delivery ID per original recipient, never a future subscription."""
    now = int(time.time() if now is None else now)
    d = spool_dir()
    util.ensure_dir(d, 0o700)
    rnd = binascii.hexlify(os.urandom(6)).decode("ascii")
    fname = os.path.join(d, "%010d-%s.json" % (now, rnd))
    pending = {_recipient(rec): webhooks._new_event_id() for rec in webhooks.matching_webhooks(str(event_type))}
    # No snapshot (including an unreadable store) must never look like a completed job.
    doc = {"ts": now, "event": str(event_type), "data": data if isinstance(data, dict) else {},
           "pending": pending or None, "failed": {}}
    util.atomic_write(fname, util.json_text(doc), 0o600)
    return fname


def _drain_file(path, resolver, conn_factory):
    """Return None for retained, ineligible files, 0 for attempted and 1 for complete."""
    try:
        doc = json.loads(util.read_text(path) or "null")
    except (ValueError, RecursionError):
        return None
    if (not isinstance(doc, dict) or not isinstance(doc.get("event"), str)
            or not isinstance(doc.get("data"), dict) or not isinstance(doc.get("pending"), dict)
            or not isinstance(doc.get("failed"), dict)):
        # A legacy or unbound file lacks recipient identity. Keep it for manual inspection.
        return None
    pending = doc["pending"]
    attempted = False
    for rec in webhooks.matching_webhooks(doc["event"]) if pending else ():
        key = _recipient(rec)
        eid = pending.get(key)
        if not isinstance(eid, str) or not re.fullmatch(r"evt_[a-zA-Z0-9_-]{24}", eid):
            continue
        attempted = True
        res = webhooks.deliver_one(rec, doc["event"], doc["data"], event_id=eid,
                                   resolver=resolver, conn_factory=conn_factory)
        if not _should_retry(res):
            if not res.get("ok"):
                doc["failed"][key] = eid
            del pending[key]
        # Checkpoint each recipient. A crash before this write reuses the same
        # delivery ID. Updating mtime also rotates retries behind fresh work.
        util.atomic_write(path, util.json_text(doc), 0o600)
    if pending or doc["failed"]:
        return 0 if attempted else None
    os.unlink(path)
    return 1


def drain_spool(resolver=None, conn_factory=None, limit=64):
    """Count only completed files. Never replay retired or permanently failed targets."""
    remaining = max(0, int(limit))
    d = spool_dir()
    try:
        fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return 0
    done = 0
    try:
        # Lock the directory, not a file inode replaced by a checkpoint.
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with os.scandir(d) as entries:
            files = sorted((e.stat(follow_symlinks=False).st_mtime_ns, e.path) for e in entries
                           if e.name.endswith(".json") and not e.name.startswith(".")
                           and e.is_file(follow_symlinks=False))
        for _, path in files:
            if not remaining:
                break
            try:
                result = _drain_file(path, resolver, conn_factory)
            except Exception:  # As in the live worker, isolate one broken delivery from the next.
                result = 0
            if result is not None:
                remaining -= 1
                done += result
    except OSError:
        pass
    finally:
        os.close(fd)
    return done
