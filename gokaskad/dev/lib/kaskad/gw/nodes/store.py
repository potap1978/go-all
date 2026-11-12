"""Where the gateway keeps its exit nodes (SPEC-exit-node-install-key §7.5, раздел 9 п. 2). Nothing here exists until
the first node is added (an update or a clean install writes no file of nodes).

    /etc/kaskad/nodes/nodes.json          0600  the nodes: address, pinned host key, state, products, exits (pool ids)
    /etc/kaskad/nodes/<nid>/key           0600  the gateway's private key for this node (ed25519; never leaves)
    /etc/kaskad/nodes/<nid>/key.pub       0600
    /etc/kaskad/nodes/<nid>/known_hosts   0600  the pinned host key of the node
    /etc/kaskad/nodes/tasks/<iid>.json    0600  an installation: the step, the key line (no secret, Р5), the tag of the
                                                binding («ждёт привязки» / used), counters; never an exit or an access
    /var/lib/kaskad/nodes/pkg/<iid>/      0700  the package built for the node (Ш2), removed once sent
    /run/kaskad/nodes/<nid>/              0700  the control sockets of ssh (and the askpass socket while root is open)

Every write is atomic (``util.atomic_write``) under one lock (``locked``)."""

import contextlib
import fcntl
import json
import os
import re
import shutil
import time

from ... import paths, util
from ...errors import KaskadError, USAGE
from ...i18n import tr

SCHEMA = 1
NID = re.compile(r"\An-[0-9a-f]{8}\Z")
IID = re.compile(r"\A[0-9a-f]{16}\Z")
NODES_MAX = 64

_now = time.time                   # tests replace it


def base():
    return paths.P("/etc/kaskad/nodes")


def nodes_file():
    return os.path.join(base(), "nodes.json")


def node_dir(nid):
    if not NID.match(nid or ""):
        raise KaskadError(tr("gw_nodes.err.bad_id"), code=USAGE)
    return os.path.join(base(), nid)


def key_file(nid):
    return os.path.join(node_dir(nid), "key")


def known_hosts(nid):
    return os.path.join(node_dir(nid), "known_hosts")


def tasks_dir():
    return os.path.join(base(), "tasks")


def task_file(iid):
    if not IID.match(iid or ""):
        raise KaskadError(tr("gw_nodes.err.bad_iid"), code=USAGE)
    return os.path.join(tasks_dir(), iid + ".json")


def pkg_dir(iid):
    if not IID.match(iid or ""):
        raise KaskadError(tr("gw_nodes.err.bad_iid"), code=USAGE)
    return paths.P("/var/lib/kaskad/nodes/pkg/" + iid)


def ctl_dir(nid):
    if not NID.match(nid or ""):
        raise KaskadError(tr("gw_nodes.err.bad_id"), code=USAGE)
    return paths.P("/run/kaskad/nodes/" + nid)


def _mkdir(path):
    os.makedirs(path, 0o700, exist_ok=True)
    os.chmod(path, 0o700)


@contextlib.contextmanager
def locked():
    """The one lock of the files of nodes (short: a read-modify-write, never a network call inside)."""
    _mkdir(base())
    fd = os.open(os.path.join(base(), ".lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _read_json(path):
    raw = util.read_text(path)
    if not raw:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        raise KaskadError(tr("gw_nodes.err.file_broken", path=path))
    return doc


def _write_json(path, doc):
    _mkdir(os.path.dirname(path))
    util.atomic_write(path, json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1) + "\n", 0o600)


def load():
    doc = _read_json(nodes_file())
    if not isinstance(doc, dict) or not isinstance(doc.get("nodes"), list):
        return {"schema": SCHEMA, "nodes": []}
    doc["nodes"] = [n for n in doc["nodes"] if isinstance(n, dict) and NID.match(str(n.get("id") or ""))]
    return doc


def save(doc):
    _write_json(nodes_file(), doc)


def get(doc, ref):
    """A node by its id, its number in the list (1…) or its address; None — no such."""
    ref = (ref or "").strip()
    for n in doc["nodes"]:
        if n["id"] == ref:
            return n
    if ref.isdigit() and 1 <= int(ref) <= len(doc["nodes"]):
        return doc["nodes"][int(ref) - 1]
    for n in doc["nodes"]:
        if n.get("host") == ref:
            return n
    return None


def must(doc, ref):
    n = get(doc, ref)
    if n is None:
        raise KaskadError(tr("gw_nodes.err.no_node", ref=ref), code=USAGE)
    return n


def update_node(nid, **fields):
    with locked():
        doc = load()
        n = next((x for x in doc["nodes"] if x["id"] == nid), None)
        if n is None:
            return None
        n.update(fields)
        n["updated"] = int(_now())
        save(doc)
        return dict(n)


# NODE-W5 (владелец 12.11): the name and the tags of a node — labels of the person, nothing else reads them. The name
# (≤ names.MAX = 40) — none: the address is shown; the tags — ≤ TAGS_MAX of ≤ TAG_MAX each (a country, a hosting, a
# purpose). A new value passes names.check (control and invisible characters, «|» refused — never silently replaced),
# a tag has no comma (the separator of ``gw exit-node tag --set a,b``); tags the same by names.same — the first stays.
# Read — label_of: what does not pass the check now (a hand-edited file, a copy of the settings) is not shown.
TAGS_MAX = 5
TAG_MAX = 20
_KEEP = object()


def clean_name(value, host=None, lang=None):
    """The name to keep, or None — the default (the address): None, "" (spaces only) or the address itself."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    from ... import names
    s = names.check(value, "node", lang)
    return None if host is not None and s == host else s


def clean_tags(values, lang=None):
    """The tags to keep ([] — none): each through names.check (≤ TAG_MAX), no comma, empty ones dropped, the same
    one twice — once; more than TAGS_MAX — a refusal."""
    from ... import names
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise KaskadError(tr("gw_nodes.err.tags_type", lang), code=USAGE)
    out = []
    for v in values:
        if isinstance(v, str) and not v.strip():
            continue
        s = names.check(v, "tag", lang, limit=TAG_MAX)
        if "," in s:
            raise KaskadError(tr("gw_nodes.err.tag_comma", lang, tag=s), code=USAGE)
        if not any(names.same(s, x) for x in out):
            out.append(s)
    if len(out) > TAGS_MAX:
        raise KaskadError(tr("gw_nodes.err.tags_many", lang, max=TAGS_MAX, n=len(out)), code=USAGE)
    return out


def label_of(n):
    """(name or None, [tags]) of a record as they may be shown: a value that does not pass the check is left out."""
    from ... import names
    name = n.get("name")
    try:
        name = clean_name(name, n.get("host")) if isinstance(name, str) else None
    except KaskadError:
        name = None
    tags = []
    for v in n.get("tags") if isinstance(n.get("tags"), list) else []:
        try:
            s = names.check(v, "tag", limit=TAG_MAX) if isinstance(v, str) else None
        except KaskadError:
            s = None
        if s and "," not in s and not any(names.same(s, x) for x in tags):
            tags.append(s)
    return name, tags[:TAGS_MAX]


def set_label(nid, name=_KEEP, tags=_KEEP, lang=None):
    """The name and / or the tags of the node ``nid`` (checked under the lock, before the write: a refusal keeps the
    file as it was; None / "" / [] — none) -> the record or None (no such node). A field not given stays as it is."""
    with locked():
        doc = load()
        n = next((x for x in doc["nodes"] if x["id"] == nid), None)
        if n is None:
            return None
        if name is not _KEEP:
            v = clean_name(name, n.get("host"), lang)
            if v is None:
                n.pop("name", None)
            else:
                n["name"] = v
        if tags is not _KEEP:
            v = clean_tags(tags, lang)
            if v:
                n["tags"] = v
            else:
                n.pop("tags", None)
        n["updated"] = int(_now())
        save(doc)
        return dict(n)


def add_exit(nid, exit_):
    """One exit more in the record of the node (U2 «Добавить выход»): read, appended, written under the lock — two
    writers never lose each other's exit. A name already there is replaced (the same exit again). -> the node or None."""
    with locked():
        doc = load()
        n = next((x for x in doc["nodes"] if x["id"] == nid), None)
        if n is None:
            return None
        n["exits"] = [e for e in n.get("exits") or [] if e.get("name") != exit_["name"]] + [dict(exit_)]
        n["updated"] = int(_now())
        save(doc)
        return dict(n)


def drop_exit(nid, name):
    """The exit ``name`` out of the record of the node (U2 «Удалить выход»), under the lock."""
    with locked():
        doc = load()
        n = next((x for x in doc["nodes"] if x["id"] == nid), None)
        if n is None:
            return None
        n["exits"] = [e for e in n.get("exits") or [] if e.get("name") != name]
        n["updated"] = int(_now())
        save(doc)
        return dict(n)


@contextlib.contextmanager
def node_op(nid, busy):
    """One action on a node at a time (U2: add or delete an exit, delete the node, «Проверить снова»): a lock of the
    node held for the whole action — the second gets ``busy()`` (an exception to raise) at once, never waits."""
    d = node_dir(nid)
    _mkdir(d)
    fd = os.open(os.path.join(d, ".op"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise busy()
        yield
    finally:
        os.close(fd)


def add_node(node):
    with locked():
        doc = load()
        if len(doc["nodes"]) >= NODES_MAX:
            raise KaskadError(tr("gw_nodes.err.too_many", max=NODES_MAX), code=USAGE)
        doc["nodes"] = [x for x in doc["nodes"] if x["id"] != node["id"]] + [node]
        save(doc)


def drop_node(nid):
    with locked():
        doc = load()
        doc["nodes"] = [x for x in doc["nodes"] if x["id"] != nid]
        save(doc)
        shutil.rmtree(node_dir(nid), ignore_errors=True)
        shutil.rmtree(ctl_dir(nid), ignore_errors=True)


PURGED_MAX = 8                      # Н-78: the last «Удалить всё с ноды» that ended — what went and what stayed on the node
PURGED_TTL = 7 * 86400


def note_purged(entry):
    """Н-78: the record of the node goes when «Удалить всё с ноды» ends — what it says of the end stays in nodes.json
    («purged»: the id, the address, the products, ``kept`` — W_LEFT; no key, no secret) for ``del``, ``retry`` and the
    panel to say it; the last PURGED_MAX, not older than PURGED_TTL."""
    with locked():
        doc = load()
        now = int(_now())
        old = [x for x in doc.get("purged") or [] if isinstance(x, dict) and x.get("id") != entry["id"]
               and isinstance(x.get("at"), int) and now - x["at"] < PURGED_TTL]
        doc["purged"] = (old + [dict(entry, at=now)])[-PURGED_MAX:]
        save(doc)


def purged(nid=None):
    """The notes of note_purged (not older than PURGED_TTL); ``nid`` — that node's or None."""
    now = int(_now())
    out = [x for x in load().get("purged") or [] if isinstance(x, dict) and NID.match(str(x.get("id") or ""))
           and isinstance(x.get("at"), int) and now - x["at"] < PURGED_TTL]
    if nid is None:
        return out
    return next((x for x in reversed(out) if x["id"] == nid), None)


def load_task(iid):
    doc = _read_json(task_file(iid))
    return doc if isinstance(doc, dict) and doc.get("iid") == iid else None


def save_task(task):
    task["updated"] = int(_now())
    _write_json(task_file(task["iid"]), task)


def update_task(iid, **fields):
    with locked():
        t = load_task(iid)
        if t is None:
            return None
        t.update(fields)
        save_task(t)
        return t


def tasks():
    out = []
    try:
        names = sorted(os.listdir(tasks_dir()))
    except OSError:
        return out
    for n in names:
        if n.endswith(".json") and IID.match(n[:-5]):
            t = load_task(n[:-5])
            if t is not None:
                out.append(t)
    return out


def drop_task(iid):
    try:
        os.unlink(task_file(iid))
    except OSError:
        pass
    shutil.rmtree(pkg_dir(iid), ignore_errors=True)


def drop_pkg(iid):
    shutil.rmtree(pkg_dir(iid), ignore_errors=True)


def exists():
    return os.path.isfile(nodes_file())


def owners():
    """{exit id: {"kind": "node", "id": node id}} — the exits a node put into the pool (7.2 п. 5: the node is their
    source, as a subscription is of its keys). No file of nodes — {} (nothing is created)."""
    if not exists():
        return {}
    out = {}
    for n in load()["nodes"]:
        for e in n.get("exits") or []:
            if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"]:
                out.setdefault(e["id"], {"kind": "node", "id": n["id"]})
    return out
