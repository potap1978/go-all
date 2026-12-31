"""The exits of a node after it is added, and the node itself (SPEC-exit-node-web-manual-2026-11-12, part U, U1–U1.2;
the findings of the stand Н-64…Н-67). The person's words — RU/EN by the codes (flow.text).

    caps(sess)                       what goInstaller and the products on the node can (``caps`` of kaskad-node 1.1.0)
    exit_add(ref, product, addr)     «Добавить выход»: caps → ``user-add <product>`` → the key straight into the pool
                                     (``exit_add``, its stdin) → the record of the node; its leg checked
    exit_del(ref, exit, local)       «Удалить выход»: ``user-del <product>`` on the node → out of the pool → out of the
                                     record; ``local`` — the node is not asked (it cannot be reached)
    users_off(n)                     the users of the node's exits off their products (the node removed «из Kaskad»)
    check(n)                         «Проверить снова» of a node that works (Н-64): the legs of its exits (the existing
                                     probe of the pool) and the way in (``info``) — the cause named; no health of its own
    pinned(ids)                      the people and the default route that go through these exits (Н-66)
    take(...)                        a node whose product was put without Kaskad (or stayed after «Убрать из Kaskad»,
                                     Н-65): its exits by ``user-add``, nothing installed (flow.add calls it)

The names of the exits (К15, U1.1, U1.2): ``k-<iid8>-<profile|vless>-v<4|6>`` on the main address of the family (that
of the installation), ``…-<the first 4 hex of SHA-256 of the canonical address>`` on any other — the same request makes
the same name, so a lost answer asked again gives the same key (``existed``), never a second user on the node. The
profile of goAmnezia pro (awg3 / awg2 / awg1) is in the name and in the request (Н-92): exits of one profile are named
alike however they came (installation, «Взять выходы», «Добавить выход»), and two profiles on one address are two
exits, not one key asked twice.

Everything a node says is foreign input (result.caps/uadd/udel). The key of a new exit goes from the answer straight to
``exit_add`` — never into a file, the journal, the record of the node or an answer of Kaskad."""

import hashlib
import ipaddress
import json
import os
import re

from ...errors import ConflictError, KaskadError, USAGE
from ...i18n import tr
from .. import issue_os
from . import flow, kik, result, sshc, store

KIND = {"goamnezia": "awg", "govless": "vless"}
PRODUCT_OF = {"awg": "goamnezia", "vless": "govless"}
_NAME = re.compile(r"\Ak-[0-9a-f]{8}-([a-z0-9]{1,8})-v[46](?:-[0-9a-f]{4})?\Z")
LEG_ROUNDS = 6
# Н-92: the profiles of goAmnezia pro an exit can be of — the order of the choice of «Добавить выход» and of «Взять
# выходы» (the newest first); a profile not switched on at the node is refused by the product (E_UNSUPPORTED
# feature:profile-<p>) before it changes anything
PROFILES = ("awg3", "awg2", "awg1")
_TAKE_SKIP = ("E_UNSUPPORTED", "E_NOT_ALLOWED")      # the product refused one profile: the others are still taken


def ptitle(profile):
    """«AmneziaWG 3.1» of ``awg3`` (the titles of the issuance)."""
    return issue_os.TITLES.get(profile, profile)


def _busy():
    return ConflictError(tr("gw_nodes.err.node_busy"))


def canon(addr):
    """-> (the canonical address: IPv4 by dots, IPv6 compressed lower case by RFC 5952; its family) or (None, None)."""
    try:
        ip = ipaddress.ip_address(str(addr or "").strip())
    except ValueError:
        return None, None
    return str(ip), ip.version


def tail(addr):
    """U1.2: the first 4 hex of SHA-256 of the canonical address, no new line."""
    return hashlib.sha256(addr.encode("ascii")).hexdigest()[:4]


def _token(n, product, profile=None):
    """The middle of a name: ``vless``; for goAmnezia pro — its profile (Н-92); no profile given — the profile of the
    node's first exit of AmneziaWG (as the installation named it), else ``awg`` (a record that knows no profile: the
    product takes its first one, U2 «профиль — по умолчанию первый»)."""
    if product == "govless":
        return "vless"
    if profile in PROFILES:
        return profile
    for e in n.get("exits") or []:
        if e.get("kind") != "awg":
            continue
        p = e.get("profile")
        if isinstance(p, str) and re.match(r"\A[a-z0-9]{1,8}\Z", p):
            return p
        m = _NAME.match(e.get("name") or "")
        if m:
            return m.group(1)
    return "awg"


def main_addr(n, fam):
    return n.get("addr4") if fam == 4 else n.get("addr6")


def name_of(n, product, fam, addr, profile=None):
    base = "k-%s-%s-v%d" % (n["iid"][:8], _token(n, product, profile), fam)
    return base if addr == main_addr(n, fam) else base + "-" + tail(addr)


def profiles_of(n):
    """The profiles of goAmnezia pro the node is known to have switched on (Н-92: the choice of «Добавить выход»): those
    the record keeps (``products[].profiles``: «Взять выходы», a profile given out, an exit removed) and those of its
    exits of AmneziaWG (the installation) — in the order of PROFILES. [] — not known (a record of an older version)."""
    have = set()
    for p in n.get("products") or []:
        if isinstance(p, dict) and p.get("id") == "goamnezia" and isinstance(p.get("profiles"), list):
            have.update(x for x in p["profiles"] if x in PROFILES)
    for e in n.get("exits") or []:
        if isinstance(e, dict) and e.get("kind") == "awg":
            have.add(_profile_of(e))
    return [p for p in PROFILES if p in have]


def _profile_of(e):
    """The profile of an exit of AmneziaWG: of the record, else of its name (the installation records no profile, its
    names carry it: ``k-<iid8>-awg3-v4``); None — not known (the old token ``awg``)."""
    if e.get("profile") in PROFILES:
        return e["profile"]
    m = _NAME.match(e.get("name") or "")
    return m.group(1) if m and m.group(1) in PROFILES else None


def _with_profiles(products, profiles):
    """``products`` of the record with goAmnezia pro remembering ``profiles`` too (its exits may go, the choice stays)."""
    out = []
    for p in products or []:
        if isinstance(p, dict) and p.get("id") == "goamnezia":
            old = [x for x in p.get("profiles") or [] if x in PROFILES] if isinstance(p.get("profiles"), list) else []
            p = dict(p, profiles=[x for x in PROFILES if x in set(old) | set(profiles)])
        out.append(p)
    return out


def default_profile(n, product):
    """The profile «Добавить выход» takes when none is named: the first the node is known to have; not known — that of
    the old rule (``_token``), or None (the product takes its first)."""
    if product != "goamnezia":
        return None
    known = profiles_of(n)
    if known:
        return known[0]
    tok = _token(n, product)
    return tok if tok in PROFILES else None


def managed(n):
    """Kaskad still has its way in: the user kaskad on the node and the gateway's key for it."""
    return bool(n.get("enrolled")) and os.path.exists(store.key_file(n["id"]))


def _ready(n):
    """A node an exit may be added to or removed from: not being installed, deleted or refused."""
    if n.get("state") in flow.RUNNING:
        raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
    if n.get("state") in ("refused", "failed") or not n.get("bound"):
        raise KaskadError(tr("gw_nodes.err.add_again"), code=USAGE)


def _call(sess, action, words=(), stdin=b""):
    """A call of the mediator: no way in — the code of ssh (Н-67 names it); a node of 1.0.0 (no such action) —
    E_NODE_OLD «добавьте ноду заново»."""
    try:
        doc = flow.agent_call(sess, action, words, stdin)
    except sshc.SshError as e:
        raise flow.NodeError(e.code)
    if not doc["ok"] and doc["code"] == "E_NOT_ALLOWED":
        raise flow.NodeError("E_NODE_OLD")
    return doc


def _refused(res, product):
    """A refusal of goInstaller or of the product (its code and detail; flow.text gives our words by them)."""
    d = dict(res.get("detail") or {})
    if res["code"] == "E_USAGE":                     # goInstaller before 1.3.2 knows no caps / user-*
        return flow.NodeError("E_CAPS_OLD", {"product": "goinstaller"})
    d.setdefault("product", product)
    return flow.NodeError(res["code"], d)


def caps(sess):
    """``caps`` -> result.caps (the addresses of the node, the products with their versions and caps)."""
    doc = _call(sess, "caps")
    if not doc["ok"]:
        if doc["code"] == "E_PRODUCT_MISSING":
            raise flow.NodeError("E_PRODUCT_MISSING", {"product": "goinstaller"})
        raise flow._agent_fail(doc)
    raw = doc.get("result")
    c = result.caps(raw)
    if c is None:
        head = result._uhead(raw)
        if head is not None and not head["ok"]:
            raise _refused(head, "goinstaller")
        raise flow.NodeError("E_RESULT_INVALID", {"action": "caps"})
    return c


def _refresh(n, c):
    """What caps said goes into the record: the addresses (for «Добавить выход») and the versions of the products."""
    prods = []
    for p in n.get("products") or []:
        q = c["products"].get(p.get("id"))
        prods.append(dict(p, version=q["version"] or p.get("version")) if q else p)
    store.update_node(n["id"], addrs=c["addrs"], products=_with_profiles(prods, profiles_of(n)))


def _need_caps(c, product, cap):
    p = c["products"].get(product)
    if p is None:
        raise flow.NodeError("E_PRODUCT_MISSING", {"product": product})
    if cap not in p["caps"]:
        raise flow.NodeError("E_CAPS_OLD", {"product": product})


def _op(err, op):
    """Н-75: a refusal on the way of ``user-add`` / ``user-del`` carries the action (``detail.op``) — flow.text says
    «не выдал выход» / «не удалил пользователя выхода», not the «не поставился» of an installation."""
    return flow.NodeError(err.ncode, dict(err.detail, op=op)) if "op" not in err.detail else err


def user_add(sess, n, product, users):
    """``user-add <product>`` for ``users`` ([{"name", "family", "addr"}]) -> the exits of the answer (with ``key``)."""
    try:
        return _user_add(sess, n, product, users)
    except flow.NodeError as err:
        raise _op(err, "user-add") from None


def _user_add(sess, n, product, users):
    task = {"contract": 1, "users": [dict(u) for u in users], "addr4": n.get("addr4"), "addr6": n.get("addr6")}
    doc = _call(sess, "user-add", [product], json.dumps(task, separators=(",", ":")).encode("ascii"))
    if not doc["ok"]:
        if doc["code"] == "E_PRODUCT_MISSING":
            raise flow.NodeError("E_PRODUCT_MISSING", {"product": "goinstaller"})
        raise flow._agent_fail(doc)
    res = result.uadd(doc.pop("result", None), users)
    if res is None:
        raise flow.NodeError("E_RESULT_INVALID", {"action": "user-add"})
    if not res["ok"]:
        raise _refused(res, product)
    if any(e["kind"] != KIND[product] for e in res["exits"]):
        raise flow.NodeError("E_RESULT_INVALID", {"action": "user-add"})
    return res["exits"]


def user_del(sess, product, names):
    """``user-del <product>`` -> {"removed", "missing"}; a product not on the node any more — all «missing»."""
    try:
        return _user_del(sess, product, names)
    except flow.NodeError as err:
        raise _op(err, "user-del") from None


def _user_del(sess, product, names):
    doc = _call(sess, "user-del", [product], json.dumps({"contract": 1, "names": list(names)},
                                                        separators=(",", ":")).encode("ascii"))
    if not doc["ok"]:
        if doc["code"] == "E_PRODUCT_MISSING":
            return {"removed": [], "missing": list(names)}
        raise flow._agent_fail(doc)
    res = result.udel(doc.get("result"), list(names))
    if res is None:
        raise flow.NodeError("E_RESULT_INVALID", {"action": "user-del"})
    if not res["ok"]:
        if res["code"] == "E_PRODUCT_MISSING":
            return {"removed": [], "missing": list(names)}
        raise _refused(res, product)
    return {"removed": res["removed"], "missing": res["missing"]}


def _into_pool(e, group):
    """The key of an exit of the answer into the pool (``exit_add``: the key on its stdin) -> the pool id or None (the
    very key is in the pool already). The key leaves ``e``."""
    key = e.pop("key")
    try:
        r = flow.HOOKS.exit_add(key, group)
        ids = [a["id"] for a in r.get("added") or [] if isinstance(a, dict) and isinstance(a.get("id"), str)]
    except ConflictError:
        ids = []
    except KaskadError as err:
        raise flow.NodeError("E_EXIT_ADD", {"name": e["name"]}) from err
    finally:
        key = None
    return ids[0] if ids else None


def _record(e, pool_id):
    return {"name": e["name"], "id": pool_id, "family": e["family"], "kind": e["kind"], "addr": e["addr"],
            "profile": e["profile"], "where": flow.exit_where(e)}       # Н-112: the pool's name from the start


def addrs_of(n):
    """The addresses «Добавить выход» offers: those caps said last (the record), else the node's main ones."""
    out = [a for a in n.get("addrs") or [] if isinstance(a, dict) and a.get("family") in (4, 6)
           and isinstance(a.get("addr"), str)]
    if not out:
        out = [{"family": f, "addr": main_addr(n, f)} for f in (4, 6) if main_addr(n, f)]
    return out


def _snap_leg_status(ids):
    """Best-effort {pool_id: True | False} from collector health snapshot (no network I/O)."""
    if not ids:
        return {}
    try:
        from .. import exits as gx
        snap = flow.health_snapshot()
        recs = snap.get("exits") if isinstance(snap, dict) else None
        if not isinstance(recs, dict):
            return {}
        out = {}
        for i in ids:
            rec = recs.get(i)
            if not isinstance(rec, dict):
                continue
            if gx.usable_rec(rec):
                out[i] = True
            elif gx.health_of(rec)[0] == "off":
                out[i] = False
        return out
    except Exception:                                # noqa: BLE001 — snapshot only: never stops exit ops
        return {}


def _sync_task_legs(cur, state, code, detail):
    """Keep active access/ack task legs_ok and legs_detail aligned with the node's reconciled leg state."""
    iid = cur.get("iid") or ""
    t = store.load_task(iid) if store.IID.match(iid) else None
    if t is None or t.get("step") not in ("access", "access-show", "ack"):
        return
    if state == "ready" and code == "E_LEGS_SOME":
        lok, ld = "some", dict(detail or {})
    elif state == "ready":
        lok, ld = True, {}
    else:
        lok, ld = False, {}
    store.update_task(iid, legs_ok=lok, legs_detail=ld)


_SSH_REACH_CODES = ("E_SSH_CONNECT", "E_SSH_AUTH", "E_SSH_HOSTKEY", "E_NOT_MANAGED")


def _reconcile_exits_state(nid, known=None, ssh_ok=False):
    """Reconcile node state/code/detail (and active access/ack task) after ``exit_add`` or ``exit_del``.
    Uses freshly probed ``known`` states and collector snapshot first; falls back to a single-round probe
    (``rounds=1``, zero sleeps) only for unknown exits on degraded/partial transitions."""
    cur = store.get(store.load(), nid)
    if cur is None:
        return
    prev_state = cur.get("state")
    if prev_state not in ("ready", "leg_down", "exit_add_failed"):
        return
    prev_code = cur.get("code")
    prev_detail = dict(cur.get("detail") or {}) if isinstance(cur.get("detail"), dict) else {}
    known = dict(known or {})
    ids = [e["id"] for e in cur.get("exits") or [] if isinstance(e, dict) and e.get("id")]
    upd = {}
    if ssh_ok and cur.get("reach") in _SSH_REACH_CODES:
        upd["reach"] = None

    if prev_state == "ready" and not prev_code and all(v is True for v in known.values()):
        if upd:
            store.update_node(nid, **upd)
        _sync_task_legs(cur, "ready", None, {})
        return

    if not ids:
        new_state, new_code, new_detail = "ready", None, {}
    else:
        status = {i: bool(v) for i, v in known.items() if i in ids and v is not None}
        other_ids = [i for i in ids if i not in status]
        if other_ids:
            status.update(_snap_leg_status(other_ids))
        missing = [i for i in ids if i not in status]
        if missing:
            probed = flow.legs_each([{"id": i} for i in missing], rounds=1)
            for i in missing:
                v = probed.get(i)
                if v is True or v is False:
                    status[i] = v
                elif prev_state == "ready" and not prev_code:
                    status[i] = True
                else:
                    status[i] = False
        total = len(ids)
        down = sum(1 for i in ids if status.get(i) is not True)
        if down == 0:
            new_state, new_code, new_detail = "ready", None, {}
        elif down < total:
            new_state, new_code, new_detail = "ready", "E_LEGS_SOME", {"down": down, "total": total}
        else:
            new_state = "leg_down"
            if prev_state == "leg_down" and prev_code not in (None, "E_LEG_DOWN", "E_LEGS_SOME") \
                    and not (ssh_ok and prev_code in _SSH_REACH_CODES):
                new_code, new_detail = prev_code, prev_detail
            else:
                new_code, new_detail = "E_LEG_DOWN", {}

    upd.update(state=new_state, code=new_code, detail=new_detail)
    store.update_node(nid, **upd)
    _sync_task_legs(cur, new_state, new_code, new_detail)


def exit_add(ref, product, addr, profile=None):
    """«Выдать ещё выход» (U2): the product of the node, the address of the node (the family follows it), the profile of
    goAmnezia pro (Н-92; none — default_profile). -> {"node", "exit": the record (no key), "existed", "legs": True |
    False | None}."""
    n = store.must(store.load(), ref)
    _ready(n)
    if product not in KIND or product not in [p.get("id") for p in n.get("products") or []]:
        raise flow.NodeError("E_PRODUCT_MISSING", {"product": product})
    if profile is not None and (product != "goamnezia" or profile not in PROFILES):
        raise KaskadError(tr("gw_nodes.err.bad_exit_profile", value=result.clean(profile, 16),
                             list=", ".join(PROFILES)), code=USAGE)
    a, fam = canon(addr)
    if a is None or not (kik.v4_pub(a) if fam == 4 else kik.v6_pub(a)):
        raise flow.NodeError("E_ADDR_NOT_NODE", {"addr": result.clean(addr, 45)})
    if not managed(n):
        raise flow.NodeError("E_NOT_MANAGED")
    profile = profile or default_profile(n, product)
    name = name_of(n, product, fam, a, profile)
    if any(e.get("name") == name for e in n.get("exits") or []):
        raise flow.NodeError("E_EXIT_PRESENT", {"addr": a})
    user = {"name": name, "family": fam, "addr": a}
    if profile:
        user["profile"] = profile                    # the name says the profile: the product gives exactly it
    with store.node_op(n["id"], _busy):
        n = store.must(store.load(), n["id"])
        _ready(n)
        if not managed(n):
            raise flow.NodeError("E_NOT_MANAGED")
        if any(e.get("name") == name for e in n.get("exits") or []):
            raise flow.NodeError("E_EXIT_PRESENT", {"addr": a})
        sess = flow.kaskad_session(n)
        try:
            c = caps(sess)
            _refresh(n, c)
            _need_caps(c, product, "key-user-add")
            if a not in [x["addr"] for x in c["addrs"]] and a != main_addr(n, fam):
                raise flow.NodeError("E_ADDR_NOT_NODE", {"addr": a})
            e = user_add(sess, n, product, [user])[0]
        finally:
            sess.close()
        pend = flow.HOOKS.coming(e["key"])[:1]      # Н-104: named in the record before its line is in the pool
        if pend:
            store.add_exit(n["id"], _record(e, pend[0]))
        try:
            rec = _record(e, _into_pool(e, n.get("group")))
        except BaseException:
            if pend:
                store.drop_exit(n["id"], e["name"])
            raise
        store.add_exit(n["id"], rec)
        if rec["id"] and [rec["id"]] != pend:
            flow.HOOKS.replace([rec["id"]])
        if rec["kind"] == "awg" and rec.get("profile") in PROFILES:
            m = store.must(store.load(), n["id"])
            store.update_node(n["id"], products=_with_profiles(m.get("products"), [rec["profile"]]))
        flow.log("exit-add", node=n["id"], name=name, product=product, existed=str(e["existed"]).lower())
        legs = None
        if rec["id"]:
            legs = flow.check_legs([rec])
            _reconcile_exits_state(n["id"], known={rec["id"]: legs}, ssh_ok=True)
        else:
            _reconcile_exits_state(n["id"], ssh_ok=True)
    return {"node": n["id"], "exit": rec, "existed": e["existed"], "legs": legs}


def find_exit(n, ref):
    exits = n.get("exits") or []
    ref = str(ref or "").strip()
    for e in exits:
        if ref and ref in (e.get("id"), e.get("name")):
            return e
    if ref.isdigit() and 1 <= int(ref) <= len(exits):
        return exits[int(ref) - 1]
    raise KaskadError(tr("gw_nodes.err.no_exit", ref=result.clean(ref, 40)), code=USAGE)


def _pool_del(eid, rev=None, dry=False):
    from .. import ops
    try:
        return ops.exit_del(flow.HOOKS.runner(), eid, want_rev=rev, dry=dry)
    except KaskadError as err:
        if (getattr(err, "data", None) or {}).get("gone") and not dry:
            return None                              # not in the pool any more: nothing to take out
        raise


def exit_del(ref, exit_ref, local=False, rev=None):
    """«Удалить выход» (U2): the user of the exit off its product on the node (``user-del``), then the exit out of the
    pool (``exit_del``: the people routed to it — as at any removal of an exit), then out of the record. ``local`` —
    the node is not asked (the person agreed: it cannot be reached; the user stays on the node). ``rev`` — the version
    of the pool the person saw: checked BEFORE the node is touched. -> {"node", "exit", "id", "on_node":
    "removed" | "missing" | "kept"}."""
    n = store.must(store.load(), ref)
    e = find_exit(n, exit_ref)
    if n.get("state") in flow.RUNNING:
        raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
    with store.node_op(n["id"], _busy):
        n = store.must(store.load(), n["id"])
        if n.get("state") in flow.RUNNING:
            raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
        e = find_exit(n, e["name"])
        if rev is not None and e.get("id"):
            _pool_del(e["id"], rev=rev, dry=True)
        on_node = "kept"
        if not local:
            if not managed(n):
                raise flow.NodeError("E_NOT_MANAGED")
            sess = flow.kaskad_session(n)
            try:
                got = user_del(sess, PRODUCT_OF.get(e.get("kind"), "goamnezia"), [e["name"]])
            finally:
                sess.close()
            on_node = "removed" if e["name"] in got["removed"] else "missing"
        if e.get("id"):
            _pool_del(e["id"])
        if e.get("kind") == "awg" and _profile_of(e):                     # Н-92: the profile stays in the choice
            store.update_node(n["id"], products=_with_profiles(n.get("products"), profiles_of(n)))
        store.drop_exit(n["id"], e["name"])
        _reconcile_exits_state(n["id"], ssh_ok=not local)
        flow.log("exit-del", node=n["id"], name=e["name"], on_node=on_node)
    return {"node": n["id"], "exit": e["name"], "id": e.get("id"), "on_node": on_node}


def users_off(n):
    """«Убрать из Kaskad» (U2): the users of the node's exits off their products, best effort. -> None (done) or the code
    of what stopped it (the way in, an old node, a refusal of the product)."""
    by = {}
    for e in n.get("exits") or []:
        if isinstance(e, dict) and e.get("name") and e.get("kind") in PRODUCT_OF:
            by.setdefault(PRODUCT_OF[e["kind"]], []).append(e["name"])
    if not by:
        return None
    if not managed(n):
        return "E_NOT_MANAGED"
    sess = flow.kaskad_session(n)
    try:
        for product, names in sorted(by.items()):
            user_del(sess, product, names)
    except flow.NodeError as err:
        return err.ncode
    finally:
        sess.close()
    return None


# ── «Проверить снова» of a node that works (Н-64) ───────────────────────────

def legs_each(exits, rounds=LEG_ROUNDS):
    """{pool id: True | False | None} of the legs of ``exits`` (delegates to ``flow.legs_each``)."""
    return flow.legs_each(exits, rounds=rounds)


def check(n):
    """The honest state of a node that was added (Н-64): its exits through their legs, the way in through ``info`` (the
    code of ssh named: Н-67), the products still there. Nothing of a health of the node of its own: the state is the
    legs; the cause is said only when they fail. -> the node."""
    exits = [e for e in n.get("exits") or [] if e.get("id")]
    with store.node_op(n["id"], _busy):
        cur = store.get(store.load(), n["id"]) or n
        legs = legs_each(exits) if exits else {}
        reach, missing, facts, conflicts = None, [], None, None
        sess = None
        try:
            if not managed(cur):
                reach = "E_NOT_MANAGED"
            else:
                sess = flow.kaskad_session(cur)
                try:
                    doc = flow.agent_call(sess, "info")
                    facts = result.info(doc) if doc.get("ok") else None
                    if facts is None:
                        reach = "E_RESULT_INVALID"
                    else:
                        conflicts = flow.parse_conflicts(doc.get("conflicts"))
                except sshc.SshError as err:
                    reach = err.code
                except flow.NodeError as err:
                    reach = err.ncode
            if facts is not None:
                missing = [p["id"] for p in cur.get("products") or [] if not facts["products"].get(p.get("id"))]
            if sess is not None and "docker_user_lock" not in cur and not reach and not missing:
                iid = cur.get("iid") or ""
                task = store.load_task(iid) if store.IID.match(iid) else None
                if task is not None and task.get("docker_user_lock") is True:
                    try:
                        _apply_docker_user(cur, True, sess=sess)
                    except (flow.NodeError, sshc.SshError, KaskadError) as err:
                        flow.log("docker_user_check_failed", node=cur["id"],
                                 code=getattr(err, "ncode", None) or getattr(err, "code", "E_INTERNAL"))
        finally:
            if sess is not None:
                sess.close()
        upd = {}
        if facts is not None:
            pub = [{"family": a["family"], "addr": a["addr"]} for a in facts["addrs"]
                   if (kik.v4_pub(a["addr"]) if a["family"] == 4 else kik.v6_pub(a["addr"]))]
            if pub:
                upd["addrs"] = pub
            has_v6 = bool(
                cur.get("addr6")
                or any(isinstance(e, dict) and e.get("family") == 6 for e in cur.get("exits") or [])
            )
            warns = flow.conflict_warnings(conflicts, has_v6=has_v6)
            upd["warnings"] = warns
            if warns:
                flow.log("check_conflicts", node=cur["id"], kinds=",".join(warns))
        down = [i for i, v in legs.items() if v is not True]
        if not down and not missing and not reach:
            upd.update(state="ready", code=None, detail={}, reach=None)
        elif not down:                                # the exits work; Kaskad cannot manage the node (S5)
            upd.update(state="ready", code=None, detail={},
                       reach="E_PRODUCT_MISSING" if missing and not reach else reach)
        elif legs and 0 < len(down) < len(legs) and not missing:
            upd.update(state="ready", code="E_LEGS_SOME", detail={"down": len(down), "total": len(legs)}, reach=reach)
        else:
            if reach:
                code, d = reach, {}
            elif missing:
                code, d = "E_PRODUCT_MISSING", {"product": missing[0]}
            else:
                code, d = "E_LEG_DOWN", {}
            upd.update(state="leg_down", code=code, detail=d, reach=reach)
        flow.log("check", node=cur["id"], code=upd.get("code") or upd.get("reach") or "OK")
        store.update_node(cur["id"], **upd)
        _sync_task_legs(cur, upd.get("state"), upd.get("code"), upd.get("detail"))
    return store.must(store.load(), n["id"])


# ── who goes through the exits (Н-66) ───────────────────────────────────────

def pinned(ids):
    """The routes that lead to these exits by name: {"default": bool, "users": [names], "devices": [names]} (as the
    panel's warning at the removal of an exit, app.js exitPinned). No state — nobody."""
    out = {"default": False, "users": [], "devices": []}
    ids = [i for i in ids if isinstance(i, str) and i]
    if not ids:
        return out
    try:
        from ... import state
        from .. import model
        if not state.exists():
            return out
        g = model.peek(state.load())
    except Exception:                                # noqa: BLE001 — a warning only: never stops a removal
        return out
    vias = set("exit:" + i for i in ids)
    on = (lambda r: isinstance(r, dict) and r.get("via") in vias)
    out["default"] = on((g.get("routes") or {}).get("default"))
    for kind, objs in (("users", g.get("users") or []), ("devices", g.get("devices") or [])):
        for o in objs:
            if isinstance(o, dict) and on(o.get("route")):
                out[kind].append(result.clean(o.get("name") or o.get("id") or "?", 40))
    return out


def pinned_text(p):
    """Н-66: one line for the question of a removal — who will be cut off; "" — nobody."""
    parts = []
    if p["default"]:
        parts.append(tr("gw_nodes.pin.default"))
    for kind in ("users", "devices"):                # Н-76: «в маршруте: пользователя r11a» — one, or many
        if p[kind]:
            key = "gw_nodes.pin.%s" % (kind if len(p[kind]) > 1 else kind[:-1])
            parts.append(tr(key, list=", ".join(p[kind][:10])))
    return tr("gw_nodes.pin.lead", list="; ".join(parts)) if parts else ""


# ── a node whose product is there already (U2, Н-65) ────────────────────────

def take(root, node, products, fams, iid, ui):
    """flow.add, after Ш5 (the mediator is on the node, root still open): the exits of the products already on the node
    — ``caps`` (the product can ``key-user-add``, else «обновите на ноде: goinstall»), one ``user-add`` per product with
    an exit per family on the main address, the keys into the pool. Nothing is installed or sent; the record —
    ``installed_by_kaskad: false``. A refusal before the pool — the users made are taken off again (the caller undoes
    Ш5). -> the exits recorded."""
    sess = flow.kaskad_session(node)
    made = {}
    try:
        c = caps(sess)
        for p in products:
            _need_caps(c, p, "key-user-add")
            _need_caps(c, p, "key-user-del")
        got, profs, skipped = [], [], []
        for p in products:
            # Н-92: goAmnezia pro — every profile switched on at the node (3.1 and 2.0 by default of its installer), one
            # call per profile: a profile that is off is refused by the product before any change and is not said; a
            # profile refused for another reason is named with it, the others are still taken
            for prof in (PROFILES if p == "goamnezia" else (None,)):
                users = [dict({"name": "k-%s-%s-v%d" % (iid[:8], _token(node, p, prof), f), "family": f,
                               "addr": main_addr(node, f)}, **({"profile": prof} if prof else {})) for f in fams]
                try:
                    ex = user_add(sess, node, p, users)
                except flow.NodeError as err:
                    if prof is None or err.ncode not in _TAKE_SKIP:
                        raise
                    if err.ncode != "E_UNSUPPORTED" or err.detail.get("what") != "feature:profile-" + prof:
                        skipped.append((prof, err))
                    continue
                made.setdefault(p, []).extend(u["name"] for u, e in zip(users, ex) if not e["existed"])
                got += ex
                if prof:
                    profs.append(prof)
            if p == "goamnezia" and not profs:       # not one profile could be taken: the reason of the first
                raise skipped[0][1] if skipped else flow.NodeError(
                    "E_UNSUPPORTED", {"product": p, "what": "feature:profile", "op": "user-add"})
        prods = [{"id": p, "version": c["products"][p]["version"] or "?", "mode": c["products"][p]["mode"] or "?",
                  "domain": None, "replayed": False, "ports": []} for p in products]
        prods = _with_profiles(prods, profs + [x for x, _e in skipped])
        store.update_node(node["id"], addrs=c["addrs"], products=prods)
    except BaseException:
        for p, names in made.items():                # nothing of Kaskad stays in the product either
            if names:
                try:
                    user_del(sess, p, names)
                except (flow.NodeError, sshc.SshError):
                    pass
        raise
    finally:
        sess.close()
    out = []
    for e in got:
        pend = flow.HOOKS.coming(e["key"])[:1]          # Н-104: the node names the exit before its line is in the pool
        if pend:
            store.update_node(node["id"], exits=out + [_record(e, pend[0])])
        try:
            pid = _into_pool(e, node.get("group"))
        except BaseException:
            for x in got:
                x.pop("key", None)
            store.update_node(node["id"], exits=out)
            raise
        out.append(_record(e, pid))
        store.update_node(node["id"], exits=out)
        if pid and [pid] != pend:
            flow.HOOKS.replace([pid])
    ui.say(tr("gw_nodes.ui.taken", n=len(out)))
    if profs:
        ui.say(tr("gw_nodes.ui.taken_profiles", list=", ".join(ptitle(x) for x in profs)))
    for prof, err in skipped:                        # Н-92: what could not be taken — named, with the reason
        ui.say(tr("gw_nodes.ui.take_skipped", profile=ptitle(prof), text=flow.text(err.ncode, err.detail)))
    return out


# ── [q41] Opt-in DOCKER-USER UDP port protection + Wave 2 2Г Auto-Migration API ──

_WHERE_PORT = re.compile(r":([0-9]{1,5})\Z")
_DOCKER_LOCK_MAX = 32


def _norm_gw_item(item):
    """Validate one gateway IP or CIDR against public/prefix rules -> (family, canonical_str)."""
    if not isinstance(item, str):
        raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(item, 48)), code=USAGE)
    s = item.strip()
    if not s or len(s) > 49 or s.startswith("-") or any(c.isspace() for c in s):
        raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(item, 48)), code=USAGE)
    try:
        net = ipaddress.ip_network(s, strict=False)
    except ValueError:
        raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(item, 48)), code=USAGE)
    if net.version == 4:
        if not (24 <= net.prefixlen <= 32) or not kik.v4_pub(str(net.network_address)):
            raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(item, 48)), code=USAGE)
        return 4, str(net.network_address) if net.prefixlen == 32 else str(net)
    if not (48 <= net.prefixlen <= 128) or not kik.v6_pub(str(net.network_address)):
        raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(item, 48)), code=USAGE)
    return 6, str(net.network_address) if net.prefixlen == 128 else str(net)


def parse_gw_ips(gw_ips):
    """Parse and strictly validate RU gateway IPv4/IPv6 addresses or CIDRs -> (v4_list, v6_list).
    Accepts a list/tuple/set of IP/CIDR strings or a dict {"v4": [...], "v6": [...]} (or addr4/addr6)."""
    items = []
    if isinstance(gw_ips, dict):
        allowed_keys = {"v4", "v6", "addr4", "addr6"}
        extra = sorted(str(k) for k in gw_ips if k not in allowed_keys)
        if extra:
            raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(extra[0], 32)), code=USAGE)
        for k in ("v4", "v6", "addr4", "addr6"):
            val = gw_ips.get(k)
            if val is None or val == "":
                continue
            if isinstance(val, str):
                items.append(val)
            elif isinstance(val, (list, tuple, set)):
                items.extend(val)
            else:
                raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(val, 32)), code=USAGE)
    elif isinstance(gw_ips, (list, tuple, set)):
        items = list(gw_ips)
    else:
        raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=result.clean(gw_ips, 32)), code=USAGE)
    v4, v6 = [], []
    for item in items:
        fam, norm = _norm_gw_item(item)
        dst = v4 if fam == 4 else v6
        if norm not in dst:
            if len(dst) >= _DOCKER_LOCK_MAX:
                raise KaskadError(tr("gw_nodes.err.bad_gw_ip", value=norm), code=USAGE)
            dst.append(norm)
    return v4, v6


def gw_ips_default():
    """Current RU gateway public IPv4/IPv6 addresses for DOCKER-USER allowlist -> (v4_list, v6_list)."""
    raw = list(flow.own_allow())
    try:
        from ... import state
        if state.exists():
            gh = (state.load().get("gateway") or {}).get("host")
            if isinstance(gh, str) and (kik.v4_pub(gh) or kik.v6_pub(gh)) and gh not in raw:
                raw.append(gh)
    except Exception:                                # noqa: BLE001 — fallback only
        pass
    if not raw:
        return [], []
    return parse_gw_ips(raw)


def node_udp_ports(n, info_doc=None):
    """Public VPN UDP ports on exit node ``n`` (sorted unique ints, <= 32)."""
    ports = []

    def add_port(p):
        if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535 and p not in ports and len(ports) < _DOCKER_LOCK_MAX:
            ports.append(p)

    for prod in n.get("products") or []:
        if not isinstance(prod, dict):
            continue
        for pt in prod.get("ports") or []:
            if isinstance(pt, dict) and pt.get("proto") == "udp" and pt.get("bind") == "public":
                add_port(pt.get("port"))
    for ex in n.get("exits") or []:
        if not isinstance(ex, dict) or ex.get("kind") != "awg":
            continue
        add_port(ex.get("port"))
        wh = ex.get("where")
        if isinstance(wh, str):
            m = _WHERE_PORT.search(wh.strip())
            if m:
                add_port(int(m.group(1)))
    if not ports and isinstance(info_doc, dict):
        for pt in info_doc.get("reserved") or []:
            if isinstance(pt, dict) and pt.get("proto") == "udp" and str(pt.get("owner") or "").lower() in ("goamnezia", "amnezia", "awg"):
                add_port(pt.get("port"))
    return sorted(ports)


def node_tcp_ports(n, info_doc=None):
    """Public VPN/TLS TCP ports on exit node ``n`` (sorted unique ints, <= 32)."""
    ports = []

    def add_port(p):
        if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535 and p not in ports and len(ports) < _DOCKER_LOCK_MAX:
            ports.append(p)

    for prod in n.get("products") or []:
        if not isinstance(prod, dict):
            continue
        if prod.get("domain"):
            add_port(80)
            add_port(443)
        for pt in prod.get("ports") or []:
            if isinstance(pt, dict) and pt.get("proto") == "tcp" and pt.get("bind") == "public":
                add_port(pt.get("port"))
    for ex in n.get("exits") or []:
        if not isinstance(ex, dict) or ex.get("kind") == "awg":
            continue
        add_port(ex.get("port"))
        wh = ex.get("where")
        if isinstance(wh, str):
            m = _WHERE_PORT.search(wh.strip())
            if m:
                add_port(int(m.group(1)))
    if not ports and isinstance(info_doc, dict):
        for pt in info_doc.get("reserved") or []:
            if isinstance(pt, dict) and pt.get("proto") == "tcp" and str(pt.get("owner") or "").lower() in ("govless", "xray", "vless"):
                add_port(pt.get("port"))
    return sorted(ports)


def _run_heal_compat(n, sess, gw_ips=None, ufw_enable=False, domain_tls=None, need_v6=None, extra_tcp=None, extra_udp=None):
    v4, v6 = parse_gw_ips(gw_ips) if gw_ips is not None else gw_ips_default()
    udp_ports = sorted(set(node_udp_ports(n)) | {
        p for p in (extra_udp or ()) if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535
    })[:_DOCKER_LOCK_MAX]
    tcp_ports = sorted(set(node_tcp_ports(n)) | {
        p for p in (extra_tcp or ()) if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535
    })[:_DOCKER_LOCK_MAX]
    raw_ssh = n.get("port")
    ssh_port = raw_ssh if isinstance(raw_ssh, int) and not isinstance(raw_ssh, bool) and 1 <= raw_ssh <= 65535 else 22
    if domain_tls is None:
        domain_tls = any(isinstance(p, dict) and p.get("domain") for p in (n.get("products") or []))
    if need_v6 is None:
        need_v6 = bool(n.get("addr6") or any(isinstance(e, dict) and e.get("family") == 6 for e in (n.get("exits") or [])))
    req_doc = {
        "contract": 1,
        "ru_v4": v4,
        "ru_v6": v6,
        "udp_ports": udp_ports,
        "tcp_ports": tcp_ports,
        "need_v6": bool(need_v6),
        "ssh_port": ssh_port,
        "ufw_enable": bool(ufw_enable),
        "domain_tls": bool(domain_tls),
    }
    doc = _call(sess, "heal-compat", [], json.dumps(req_doc, separators=(",", ":")).encode("ascii"))
    if not doc.get("ok"):
        raise flow._agent_fail(doc)
    return doc


def heal_node_compat(node_id, gw_ips=None, ufw_enable=False, domain_tls=None, need_v6=None,
                     sess=None, strict_clear=True, extra_tcp=None, extra_udp=None):
    """[q47 / q41(B)] Automatically remediate WhiteVPN v0.8/v0.9, HostGuard, DOCKER-USER, IPv6-forwarding,
    and UFW conflicts on managed exit node ``node_id``."""
    n = store.must(store.load(), node_id)
    if not managed(n):
        raise flow.NodeError("E_NOT_MANAGED")

    def _do(cur, active_sess):
        doc = _run_heal_compat(
            cur, active_sess, gw_ips=gw_ips, ufw_enable=ufw_enable,
            domain_tls=domain_tls, need_v6=need_v6, extra_tcp=extra_tcp, extra_udp=extra_udp,
        )
        fixed = [str(x) for x in (doc.get("fixed") or []) if isinstance(x, str)]
        if strict_clear or doc.get("all_healed") is True:
            new_warns = []
        else:
            hf = doc.get("healed_flags") if isinstance(doc.get("healed_flags"), dict) else {}
            new_warns = []
            for w in (cur.get("warnings") or []):
                flag_key = "whitevpn_hostguard" if w in ("whitevpn", "hostguard", "whitevpn_hostguard") else w
                if not hf.get(flag_key):
                    new_warns.append(w)
        upd = {"warnings": new_warns, "compat_healed": bool(doc.get("all_healed") or strict_clear)}
        ufw_doc = doc.get("ufw") if isinstance(doc.get("ufw"), dict) else {}
        if ufw_enable or ufw_doc.get("active") is True:
            upd["ufw_enabled"] = (ufw_doc.get("active") is True)
        store.update_node(cur["id"], **upd)
        flow.log("heal-compat", node=cur["id"], fixed=",".join(fixed) or "none")
        return {
            "ok": True,
            "node": cur["id"],
            "fixed": fixed,
            "sysctl": doc.get("sysctl"),
            "ufw": doc.get("ufw"),
            "timer": bool(doc.get("timer")),
            "all_healed": bool(doc.get("all_healed")),
        }

    if sess is not None:
        return _do(n, sess)
    with store.node_op(n["id"], _busy):
        cur = store.must(store.load(), n["id"])
        if not managed(cur):
            raise flow.NodeError("E_NOT_MANAGED")
        own_sess = flow.kaskad_session(cur)
        try:
            return _do(cur, own_sess)
        finally:
            own_sess.close()


def _nonneg_int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _apply_docker_user(n, enabled, gw_ips=None, sess=None):
    """Apply or remove ``--comment kaskad-q41`` DOCKER-USER rules on exit node ``n`` (caller holds node_op or sess)."""
    if not managed(n):
        raise flow.NodeError("E_NOT_MANAGED")
    if not enabled:
        own_sess = flow.kaskad_session(n) if sess is None else None
        active_sess = sess if sess is not None else own_sess
        try:
            doc = _call(active_sess, "docker-user-lock", [], json.dumps({"contract": 1, "enabled": False},
                                                                        separators=(",", ":")).encode("ascii"))
        except flow.NodeError as err:
            if err.ncode == "E_NODE_OLD":
                raise flow.NodeError("E_DOCKER_LOCK_OLD")
            raise
        finally:
            if own_sess is not None:
                own_sess.close()
        if not doc["ok"]:
            raise flow._agent_fail(doc)
        store.update_node(n["id"], docker_user_lock=False, docker_user_ports=[], docker_user_ips=None)
        removed = _nonneg_int(doc.get("removed"))
        flow.log("docker-user", node=n["id"], enabled="false", removed=removed)
        return {"node": n["id"], "enabled": False, "ports": [], "v4": [], "v6": [],
                "applied_v4": 0, "applied_v6": 0, "removed": removed}
    v4, v6 = parse_gw_ips(gw_ips) if gw_ips is not None else gw_ips_default()
    if not v4 and not v6:
        raise flow.NodeError("E_NO_GW_IPS", {})
    ports = node_udp_ports(n)
    own_sess = flow.kaskad_session(n) if sess is None else None
    active_sess = sess if sess is not None else own_sess
    try:
        if not ports:
            try:
                info_doc = flow.agent_call(active_sess, "info")
                facts = result.info(info_doc) if info_doc.get("ok") else None
            except (sshc.SshError, flow.NodeError):
                facts = None
            ports = node_udp_ports(n, facts)
        if not ports:
            raise flow.NodeError("E_NO_UDP_PORTS", {})
        has_v6_exits = any(isinstance(e, dict) and e.get("family") == 6 for e in (n.get("exits") or []))
        req_doc = {"contract": 1, "enabled": True, "ports": ports, "allow_v4": v4, "allow_v6": v6,
                   "lock_v6_empty": (not v6) and (not has_v6_exits)}
        try:
            doc = _call(active_sess, "docker-user-lock", [], json.dumps(req_doc, separators=(",", ":")).encode("ascii"))
        except flow.NodeError as err:
            if err.ncode == "E_NODE_OLD":
                raise flow.NodeError("E_DOCKER_LOCK_OLD")
            raise
    finally:
        if own_sess is not None:
            own_sess.close()
    if not doc["ok"]:
        raise flow._agent_fail(doc)
    store.update_node(n["id"], docker_user_lock=True, docker_user_ports=ports,
                      docker_user_ips={"v4": v4, "v6": v6})
    applied_v4 = _nonneg_int(doc.get("applied_v4"))
    applied_v6 = _nonneg_int(doc.get("applied_v6"))
    removed = _nonneg_int(doc.get("removed"))
    flow.log("docker-user", node=n["id"], enabled="true", v4=len(v4), v6=len(v6), ports=len(ports))
    return {"node": n["id"], "enabled": True, "ports": ports, "v4": v4, "v6": v6,
            "applied_v4": applied_v4, "applied_v6": applied_v6, "removed": removed}


def set_docker_user_lock(node_id, enabled, gw_ips=None, *, sess=None, allow_running=False):
    """[q41] Enable or disable opt-in DOCKER-USER UDP port protection on exit node ``node_id``."""
    if not isinstance(enabled, bool):
        raise KaskadError(tr("gw_nodes.err.bad_bool"), code=USAGE)
    n = store.must(store.load(), node_id)
    if allow_running:
        if n.get("state") in ("refused", "failed") or not n.get("bound"):
            raise KaskadError(tr("gw_nodes.err.add_again"), code=USAGE)
    else:
        _ready(n)
    if sess is not None:
        return _apply_docker_user(n, enabled, gw_ips=gw_ips, sess=sess)
    with store.node_op(n["id"], _busy):
        n = store.must(store.load(), n["id"])
        if allow_running:
            if n.get("state") in ("refused", "failed") or not n.get("bound"):
                raise KaskadError(tr("gw_nodes.err.add_again"), code=USAGE)
        else:
            _ready(n)
        return _apply_docker_user(n, enabled, gw_ips=gw_ips)


def sync_docker_user(node_id, gw_ips=None):
    """[q41] Sync DOCKER-USER rules on exit node ``node_id`` to its current ``docker_user_lock`` state and ``gw_ips``."""
    n = store.must(store.load(), node_id)
    _ready(n)
    with store.node_op(n["id"], _busy):
        n = store.must(store.load(), n["id"])
        _ready(n)
        enabled = n.get("docker_user_lock") is True
        return _apply_docker_user(n, enabled, gw_ips=gw_ips)


def sync_all_docker_user(gw_ips):
    """[q41] Reusable Wave 2 2Г Auto-Migration API: update DOCKER-USER allowlists across all opted-in exit nodes
    after the RU gateway IP changes. Skips disabled/unmanaged/busy nodes; continues past per-node failures."""
    v4, v6 = parse_gw_ips(gw_ips)
    if not v4 and not v6:
        raise flow.NodeError("E_NO_GW_IPS", {})
    if not store.exists():
        return {"ok": True, "synced": [], "skipped": [], "failed": []}
    synced, skipped, failed = [], [], []
    norm_ips = {"v4": v4, "v6": v6}
    for n in store.load()["nodes"]:
        nid, host = n["id"], n.get("host")
        if n.get("docker_user_lock") is not True:
            skipped.append({"id": nid, "host": host, "reason": "disabled"})
            continue
        if n.get("state") in flow.RUNNING:
            skipped.append({"id": nid, "host": host, "reason": "busy"})
            continue
        if n.get("state") in ("refused", "failed") or not n.get("bound"):
            skipped.append({"id": nid, "host": host, "reason": "not_ready"})
            continue
        if not managed(n):
            skipped.append({"id": nid, "host": host, "reason": "unmanaged"})
            continue
        try:
            res = sync_docker_user(nid, norm_ips)
            synced.append(res)
        except (flow.NodeError, sshc.SshError, KaskadError) as err:
            failed.append({"id": nid, "host": host,
                           "code": getattr(err, "ncode", None) or getattr(err, "code", "E_INTERNAL"),
                           "error": str(err)})
    return {"ok": not failed, "synced": synced, "skipped": skipped, "failed": failed}
