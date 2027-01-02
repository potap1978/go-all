"""Observe hourly exits with a small HTTP(S) request through the exact AWG or VLESS leg.

Only the latest sample, the start of the good interval and notice delivery state
are kept per exit. No browser, remote SSH, iwtsy rechecks or billing writes.
"""
import json
import os
import time

from . import aeza_exit, control, node_install
from ..gw import exits
from ..gw.nodes import flow, store

DURATION = 72 * 3600
MAX_GAP = 180


def register(db, job):
    trial = dict(node=job["node_id"], account=job["account_id"], name=job["name"],
                 service=int(job["order_id"]), product=int(job["_choice"].split(":")[0]),
                 node_product=job.get("product", "goamnezia"), host=job["host"], label=job["quote"]["label"], state="testing",
                 since=0, last=0, count=0, stable=0)
    if job.get("domain"):
        trial["domain"] = job["domain"]
    db.execute("CREATE TABLE IF NOT EXISTS hourly_exits (id TEXT PRIMARY KEY, doc TEXT NOT NULL)")
    db.execute("INSERT OR IGNORE INTO hourly_exits VALUES(?,?)", (trial["node"], json.dumps(trial)))


def _all():
    if not os.path.isfile(control._path()):
        return []
    with control._db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hourly_exits'").fetchone():
            return []
        return [json.loads(row[0]) for row in db.execute("SELECT doc FROM hourly_exits")]


def public():
    keys = ("node", "node_product", "name", "account", "label", "state", "last", "stable", "count", "monthly", "thirty_days", "currency")
    now = time.time()
    out = []
    for row in _all():
        if row["state"] == "ended":
            continue
        if row["last"] and not 0 <= now - row["last"] <= MAX_GAP:
            row.update(state="gap", stable=0)
        if row["state"] not in ("offer", "no_saving"):
            for key in ("monthly", "thirty_days", "currency"):
                row.pop(key, None)
        out.append({k: row[k] for k in keys if k in row})
    return out


def _probe(row):
    n = store.get(store.load(), row["node"])
    if not n or n.get("addr4") != row["host"]:
        return None
    if n.get("state") != "ready" or not n.get("bound"):
        return False
    product = row.get("node_product", "goamnezia")
    domain = row.get("domain", "")
    if (domain or n.get("products")) and not flow.pilot_product_ok(
            n.get("products"), dict(product=product, domain=domain) if domain else dict(product=product)):
        return None
    kind = {"goamnezia": "awg", "govless": "vless"}.get(product)
    if not kind:
        return None
    legs = [e["id"] for e in n["exits"] if e.get("family") == 4 and e.get("kind") == kind
            and (e.get("addr") or n["addr4"]) == row["host"]]
    if not row.get("leg") and len(legs) == 1:
        row["leg"] = legs[0]
    if row.get("leg") not in legs:
        return None
    eid = row["leg"]
    rec = exits.load_snapshot()["exits"].get(eid) or {}
    if (rec.get("state") != "ok" or rec.get("unstable") or rec.get("recovering") or rec.get("fails")
            or any(t >= row["last"] and not ok for t, ok in rec.get("tries", []))
            or (row["since"] and rec.get("state_since", 0) > row["since"])):
        return False
    found = [e for e in exits.pool() if e["id"] == eid]
    if len(found) != 1:
        return False
    if domain:
        return node_install.probe_leg(found[0], row["host"], product, domain=domain)
    return node_install.probe_leg(found[0], row["host"], product)


def _advance(row, good, now):
    if not good:
        row.update(state="gap" if good is False else "ended", since=0, stable=0, last=now, count=0)
        return
    if not row["since"] or not 0 < now - row["last"] <= MAX_GAP:
        row.update(since=now, count=0, state="testing", refresh=0)
    row.update(stable=now - row["since"], last=now, count=row["count"] + 1)
    if row["stable"] < DURATION or now < row.get("refresh", 0):
        return
    try:
        row.update(aeza_exit.renewal_costs(row))
        row["refresh"] = now + 3600
    except Exception:
        row.update(state="no_price", refresh=now + 600)


def _save(previous, row):
    # One worker claims a delivery attempt. Never hold SQLite during probes or sends.
    with control._db() as db:
        current = db.execute("SELECT doc FROM hourly_exits WHERE id=?", (row["node"],)).fetchone()
        if not current or json.loads(current[0]) != previous:
            return False
        db.execute("UPDATE hourly_exits SET doc=? WHERE id=?", (json.dumps(row), row["node"]))
        return True


def maintain():
    for row in _all():
        if row["state"] == "ended" or row["last"] == int(time.time()):
            continue
        previous = row.copy()
        try:
            good = _probe(row)
        except Exception:
            good = False
        now = int(time.time())
        _advance(row, good, now)
        notify = row["state"] == "offer" and not row.get("notified") and now >= row.get("retry_at", 0)
        if notify:
            attempt = row.get("attempt", 0)
            row.update(retry_at=now + (300, 900, 3600, 21600)[min(attempt, 3)], attempt=attempt + 1)
        if not _save(previous, row) or not notify:
            continue
        try:
            from ..bot.handlers_ai import send_hourly_offer
            sent = send_hourly_offer(row["label"] + " · " + row["name"], row["monthly"],
                                     row["thirty_days"], row["currency"])
        except Exception:
            continue
        if sent is True:
            with control._db() as db:
                current = db.execute("SELECT doc FROM hourly_exits WHERE id=?", (row["node"],)).fetchone()
                if current:
                    latest = json.loads(current[0])
                    if all(latest.get(k) == row[k] for k in ("service", "attempt", "retry_at")):
                        latest.pop("attempt")
                        latest.pop("retry_at")
                        latest["notified"] = True
                        db.execute("UPDATE hourly_exits SET doc=? WHERE id=?", (json.dumps(latest), row["node"]))
