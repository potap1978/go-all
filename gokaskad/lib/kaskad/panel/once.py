"""One count at a time for a read of the panel that runs commands (``Route.runs``) — the way of
``kaskad.panel.host._price_once`` (REV-3377-stand-fix 1), by a key: a request while the count of the same key runs waits
for that count and gets its answer (or its error) — no second round of the same commands; a count of another key waits
its turn (the commands of two counts never run side by side); the next request after a count counts anew (the state may
have changed since). The counts end by the timeouts of their commands, so a waiter does not wait for ever."""

import threading


class Once(object):
    def __init__(self):
        self._lock = threading.Lock()                # the table of the counts under way
        self._turn = threading.Lock()                # one count runs at a time
        self.flight = {}                             # key -> {"done", "out", "err", "n"} (tests read "n")

    def __call__(self, key, fn):
        with self._lock:
            f = self.flight.get(key)
            lead = f is None
            if lead:
                f = self.flight[key] = {"done": threading.Event(), "out": None, "err": None, "n": 0}
            f["n"] += 1
        if lead:
            try:
                with self._turn:
                    f["out"] = fn()
            except BaseException as e:               # noqa: BLE001 — the waiters get the same error
                f["err"] = e
            finally:
                with self._lock:
                    self.flight.pop(key, None)
                f["done"].set()
        else:
            f["done"].wait()
        if f["err"] is not None:
            raise f["err"]
        return f["out"]


class Replay(object):
    """3.3.7.18 В1: a creation of the panel the browser may send twice — the same answer, not a second object. The
    change restarts what the panel is reached through (xray in front of the site on 443, a tunnel): the connection
    breaks before the answer, and the browser re-sends the request it sent on that kept-alive connection by itself
    (Chromium: a reused socket closed with no headers read — any method), the page never knows. Without this a
    second ``POST /api/gw/devices`` made a second device of the same name (users are refused as duplicates — the
    re-sent one answered «уже есть» to a creation that went through).

    ``key`` — what makes the request this one (the panel's own ``Idempotency-Key`` of the call, the method, the path,
    the body); ``None`` — no key: ``fn()`` as is. The first request with the key runs ``fn``; one with the same key
    while it runs waits for it; after it — gets its outcome (the answer or the error) for ``ttl`` s. At most ``cap``
    keys are kept (the oldest goes first); a key of another call is another request."""

    def __init__(self, ttl=600.0, cap=256, clock=None):
        import time
        self.ttl = float(ttl)
        self.cap = int(cap)
        self.clock = clock or time.monotonic
        self._lock = threading.Lock()
        self.seen = {}                               # key -> {"done", "out", "err", "at", "n"} (tests read "n")

    def _prune(self, now):
        for k in [k for k, f in self.seen.items() if f["done"].is_set() and now - f["at"] > self.ttl]:
            self.seen.pop(k, None)
        while len(self.seen) >= self.cap:
            done = [(f["at"], k) for k, f in self.seen.items() if f["done"].is_set()]
            if not done:
                break                                # all under way: the new key is kept anyway (a short excess)
            self.seen.pop(min(done)[1], None)

    def __call__(self, key, fn):
        if key is None:
            return fn()
        with self._lock:
            now = self.clock()
            self._prune(now)
            f = self.seen.get(key)
            lead = f is None
            if lead:
                f = self.seen[key] = {"done": threading.Event(), "out": None, "err": None, "at": now, "n": 0}
            f["n"] += 1
        if lead:
            try:
                f["out"] = fn()
            except BaseException as e:               # noqa: BLE001 — the repeat gets the same refusal
                f["err"] = e
            finally:
                with self._lock:
                    f["at"] = self.clock()           # ttl from the end: a long apply is not forgotten at once
                f["done"].set()
        else:
            f["done"].wait()
        if f["err"] is not None:
            raise f["err"]
        return f["out"]
