"""Owner-authorized checks and managed Aeza IPv4 replacement.

Use the immutable service identity recorded by the provisioner. Neither the model nor
the client supplies an address, a service number, billing amount or SSH credentials.
"""
import contextlib
from decimal import Decimal
import json
import re
import secrets
import time

from .. import sysrun, util
from ..exit_providers import aeza, aeza_adapter as api, aeza_exit, aeza_options, aeza_trial, control, node_install
from ..gw import exits, policy_ops
from ..gw.nodes import iwtsy, sshc, store as nodes
from ..i18n import tr
from . import operations, ssh_sandbox as ssh, store


def _target(nid):
    node = ssh._target(nid)
    host = aeza_options._ip(node.get("addr4"))
    if type(node["port"]) is not int or not 1 <= node["port"] <= 65535:
        raise ValueError("port")
    identity = control._digest([ssh._binding(node), host])
    return node, identity


def _service(n):
    from . import autopilot
    host, nid = n["addr4"], n["id"]
    rows = [r for r in aeza_trial._all() if r["node"] == nid and r["host"] == host]
    if (len(rows) != 1 or rows[0].get("domain") or n["host"] != host or len(n.get("exits", [])) != 1
            or any(p.get("domain") or p.get("mode") == "pro" for p in n.get("products", []))):
        raise ValueError("unsupported")
    leg = n["exits"][0]
    if not (leg.get("family") == 4 and (leg.get("addr") or host) == host
            and autopilot._has_healthy_alternative_exit(leg["id"])):
        raise ValueError("reserve")
    return rows[0]


def _quote(n):
    trial = _service(n)
    key, get, owner = api._account(trial["account"])
    sid = trial["service"]
    api._expect(api._id(sid) and api._id(owner["id"]))
    row = aeza_exit._service(get, owner["id"], sid, trial["product"], trial["name"])
    api._expect(row["ip"] == trial["host"] and row["status"] == "active" and row["paymentTerm"] == "hour"
                and row["typeSlug"] == "vps")
    path = "/api/v2/services/%d/networks/ipv4" % sid
    addresses = aeza_options._rows(get(path))
    api._expect(len(addresses) == 1 and addresses[0]["value"] == trial["host"])
    external = addresses[0]["key"]
    api._expect(isinstance(external, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", external))
    price = get(path + "/price")
    currency = api._currency(owner)
    api._expect(price.get("currency", currency) == currency)
    value = price["changePrice"]
    amount = "0.00" if type(value) in (int, Decimal) and value == 0 else api._format(api._amount(value))
    # A repeat grant survives address changes on this same installation only.
    resource = control._digest([owner["id"], sid, trial["account"], trial["name"], trial["product"],
                               n["iid"], n["fp"], n["port"], amount, currency])
    proof = dict(service=sid, currency=currency, price=amount, resource=resource,
                 source=control._digest([external, trial["host"], ssh._binding(n), n["exits"][0]["id"]]))
    return proof, (key, get, owner, trial, external)


def preview(args, lang):
    nid = args["target"]
    try:
        node, identity = _target(nid)
        if args["action"] == ssh.CHECK:
            return {"binding": identity, "summary": tr("ai.ops.check_offer", lang, target=nid, port=node["port"])}
        proof, _ = _quote(node)
        return {"binding": proof, "scope": proof["resource"],
                "summary": tr("ai.ops.replace_offer", lang, target=nid, price=proof["price"],
                              currency=proof["currency"], service=proof["service"])}
    except Exception:
        return {"error": tr("ai.ops.no_quote", lang)}


def _probe(n):
    return iwtsy.check(n["addr4"], n["port"], consent=True, node_id=(n["id"], n["iid"]))


def _post(key, sid, external):
    # Only the balance of the verified profile. No card or open-ended transport.
    if not api._id(sid) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", external):
        raise ValueError("invalid identifiers")
    path = "/api/v2/services/%d/networks/ipv4/%s/change" % (sid, external)
    with contextlib.closing(aeza._connect()) as conn:
        conn.request("POST", path, b'{"method":"balance"}',
                     headers=dict(aeza._headers(key), **{"Content-Type":"application/json"}))
        return api._object(aeza._response(conn, 4 * 1024 * 1024))


def _read_back(get, owner, trial):
    for i in range(12):
        if i:
            time.sleep(5)
        service = aeza_exit._service(get, owner["id"], trial["service"], trial["product"], trial["name"])
        if service.get("status") == "active" and service.get("ip") and service["ip"] != trial["host"]:
            new = aeza_options._ip(service["ip"])
            if new in aeza_options._ips(get, trial["service"]):
                return new
    raise ValueError("pending")


def _rebind(node, trial, new):
    nid = node["id"]
    pin = sshc.scan(new, node["port"])
    if pin["fp"] != node["fp"] or pin["type"] != node["key_type"]:
        raise ValueError("different host")
    checked = _probe(dict(node, addr4=new))
    if checked.get("verdict") != "ok" or checked.get("cached") is not False:
        raise ValueError("reachability")
    if ssh._binding(ssh._target(nid)) != ssh._binding(node):
        raise ValueError("target changed")
    leg = node["exits"][0]
    runner = sysrun.default_runner()
    rev = policy_ops.current_rev()
    if rev is None:
        raise ValueError("revision")
    result = policy_ops.exit_edit(runner, leg["id"], host=new, want_rev=rev)
    new_id = result["id"]
    util.atomic_write(nodes.known_hosts(nid), pin["line"] + "\n", 0o600)
    if not nodes.update_node(nid, host=new, addr4=new, exits=[dict(leg, addr=new, id=new_id)]):
        raise ValueError("missing node")
    # The hourly stability period belongs to the new route, not the old address.
    with control._db() as db:
        record = json.loads(db.execute("SELECT doc FROM hourly_exits WHERE id=?", (nid,)).fetchone()[0])
        if record["service"] != trial["service"] or record["host"] != trial["host"]:
            raise ValueError("different trial")
        record.update(host=new, leg=new_id, since=0, last=0, stable=0, count=0, state="testing", refresh=0)
        db.execute("UPDATE hourly_exits SET doc=? WHERE id=?", (json.dumps(record), nid))
    for i in range(6):
        if i:
            time.sleep(3)
        row = next((r for r in exits.pool() if r["id"] == new_id), None)
        if row and node_install.probe_leg(row, new, trial["node_product"]):
            return checked
    raise ValueError("leg check failed")


def _change(n, binding, cfg, lang, grant_id):
    nid = n["id"]
    proof, (key, get, owner, trial, external) = _quote(n)
    if proof != binding or not secrets.compare_digest(key, aeza._read(trial["account"])):
        return {"error": tr("ai.ops.changed", lang)}
    balance = owner.get("balance")
    if type(balance) not in (int, Decimal) or not Decimal(balance).is_finite() or Decimal(balance) < Decimal(proof["price"]):
        return {"error": tr("ai.ops.funds", lang)}
    before = _probe(n)
    operations.note("probe", "info", target=nid, verdict=before.get("verdict", "unknown"))
    if before.get("cached") is not False or before.get("verdict") in ("unknown", "unavailable", "busy"):
        return {"error": tr("ai.ops.no_measurement", lang)}
    if grant_id and not _outage(n, before):
        return {"error": tr("ai.ops.not_down", lang)}
    # Refresh the quote after the external test, then durably claim the only POST.
    latest, (key, get, owner, trial, external) = _quote(n)
    if (latest != proof or Decimal(owner["balance"]) < Decimal(proof["price"])
            or not secrets.compare_digest(key, aeza._read(trial["account"]))):
        return {"error": tr("ai.ops.changed", lang)}
    with operations.edit() as doc:
        cur = store.load_config()
        operations.checkpoint()
        if (cur["mode_epoch"] != cfg["mode_epoch"] or cur["voice_scope"] != cfg["voice_scope"]
                or grant_id and (cur["mode"] != "autopilot" or not operations.allowed(grant_id))
                or _target(nid)[1] != _target_identity(n)):
            return {"error": tr("ai.ops.changed", lang)}
        if nid in doc["leases"]:
            return {"error": tr("ai.ops.uncertain", lang)}
        doc["leases"][nid] = dict(ts=int(time.time()), ref=proof["source"], service=proof["service"])
    try:
        operations.note("submit", "start", target=nid)
        receipt = _post(key, trial["service"], external)
        if Decimal(proof["price"]):
            txs = receipt.get("transactions")
            if not isinstance(txs, list) or len(txs) != 1:
                raise ValueError("unclear transaction")
            tx = txs[0]
            if (tx.get("status") != "performed" or tx.get("serviceId") != trial["service"]
                    or tx.get("currency", proof["currency"]) != proof["currency"]
                    or type(tx.get("amount")) not in (int, Decimal)
                    or Decimal(tx["amount"]).copy_abs() != Decimal(proof["price"])
                    or tx.get("bonusAmount", 0) != 0):
                raise ValueError("verify amount")
        # After acceptance, only reconcile this same operation. Never repeat a payment.
        new = _read_back(get, owner, trial)
        operations.note("rebind", "start", target=nid)
        checked = _rebind(n, trial, new)
        with operations.edit() as doc:
            del doc["leases"][nid]
        return {"report": tr("ai.ops.replaced", lang, target=nid, pct=checked["pct"]), "verdict": "ok"}
    except Exception:
        return {"error": tr("ai.ops.uncertain", lang)}


def _target_identity(n):
    return control._digest([ssh._binding(n), n["addr4"]])


def execute(args, binding, lang, cfg, grant_id=None):
    nid = args["target"]
    try:
        with nodes.node_op(nid, lambda: ValueError("busy")):
            n, identity = _target(nid)
            if args["action"] not in (ssh.CHECK, ssh.REPLACE):
                raise ValueError("invalid action")
            if grant_id and grant_id != operations.scope(args["action"], nid,
                    identity if args["action"] == ssh.CHECK else binding["resource"]):
                raise ValueError("different grant")
            operations.checkpoint()
            if args["action"] == ssh.CHECK:
                if identity != binding:
                    raise ValueError("changed")
                checked = _probe(n)
                if _target(nid)[1] != identity or "pct" not in checked:
                    return {"error": tr("ai.ops.no_measurement", lang)}
                return {"report": tr("ai.ops.checked", lang, target=nid, pct=checked["pct"],
                                      count=checked["total"], verdict=checked["verdict"]),
                        "verdict": checked["verdict"], "pct": checked["pct"]}
            return _change(n, binding, cfg, lang, grant_id)
    except operations.Stopped:
        raise
    except Exception:
        return {"error": tr("ai.ops.changed", lang)}


def _outage(node, measurement):
    # Third-party reachability is advisory. Require independent local failure.
    row = exits.load_snapshot().get("exits", {}).get(node["exits"][0]["id"], {})
    tries = row.get("tries") or []
    return (row.get("alive") is False and row.get("state") == "off" and "dead" in (row.get("reasons") or [])
            and not row.get("unknown_since") and len(tries) >= 2
            and all(not result and 0 <= time.time()-ts < 300 for ts, result in tries[-2:])
            and measurement.get("cached") is False and measurement.get("total", 0) >= 3
            and measurement.get("ok") == 0 and measurement.get("verdict") == "banned"
            and measurement.get("repeated") is True)


def incident(srv, targets, cfg, lang):
    """Only a prior owner grant can start an external check during a collector incident."""
    grants = sorted(operations.public(lang)["grants"], key=lambda g: g["action"] != ssh.REPLACE)
    for nid in sorted(set(targets)-{"k3"}):
        for row in grants:
            if row["target"] != nid or row["action"] not in (ssh.CHECK, ssh.REPLACE):
                continue
            action = row["action"]
            args = dict(target=nid, action=action)
            plan = preview(args, lang)
            if not plan.get("binding"):
                continue
            key = operations.scope(action, nid, plan.get("scope", plan["binding"]))
            if not operations.allowed(key):
                continue
            if action == ssh.REPLACE:
                n, identity = _target(nid)
                operations.checkpoint()
                if not operations.allowed(key) or store.load_config()["mode_epoch"] != cfg["mode_epoch"]:
                    return None
                first = _probe(n)
                if first.get("cached") is not False or first.get("ok") != 0 or first.get("total", 0) < 3:
                    return dict(tool=ssh.CHECK, label=tr("ai.ops.probe", lang, target=nid, verdict=first["verdict"]),
                                ok=first.get("verdict") == "ok")
                for _ in range(61):
                    time.sleep(1)
                    operations.checkpoint()
                    if not operations.allowed(key) or store.load_config()["mode_epoch"] != cfg["mode_epoch"]:
                        return None
                if _target(nid)[1] != identity:
                    return None
            res = ssh.invoke(srv, args, lang, plan["binding"], epoch=cfg["mode_epoch"], grant_id=key)
            return dict(tool=action, label=res["data"].get("report") or res.get("error"), ok=res["ok"])
    return None
