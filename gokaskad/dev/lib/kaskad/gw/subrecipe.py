"""The recipe of the subscription for apps (3.3.7.16 Ф9; handoff/SPEC-R2-3316-2026-10-30.md §4 Ф9, §2 п. 6, 8, 9;
handoff/briefs/CONTRACT-3316-cfg.md §1, §7.2) — which protocols the subscription of a device carries and in what order,
and the name of the subscription in the app. Plain functions on the dict state; the callers hold the state lock.

    recipe = {"v": 1, "title"?: "Семья", "rows": [{"kind": "hy2", "addr": "main"}, {"kind": "vless", "addr": "main"}]}

Where it lies (no migration; a node without recipes stays byte for byte, the body of the subscription too):
``gateway.templates.items[].sections.sub`` — a recipe; ``users[].cfg.sub`` — ``{"own": recipe}`` or ``{"tpl": "t-…"}``;
``ugroups[].cfg.sub`` and ``devices[].cfg.sub`` — only ``{"tpl": "t-…"}`` (an own recipe there — the next release, Сн7).

Two ways in (REV-SPEC-R2 С-2):

* the WRITE is strict — ``validate(recipe, level, st)``: ≤ ``MAX_ROWS`` rows; ``kind`` of ``KINDS``; ``addr`` one of
  ``ADDRS`` (3.3.7.17, SPEC-R4 §4.1: ``main`` — as the user is given, ``host`` — the client address, ``all``, ``v6``,
  ``n:<N>`` — exactly the address N, whose number must be in the register of ``st``); a protocol may come again on
  another address, a repeated pair (``kind``, ``addr``) — refused; a field ``name`` of a row, any unknown field, ``v``
  other than 1 — refused («пока не поддерживается», «в следующих выпусках»); ``title`` ≤ ``TITLE_MAX``, NFC, no
  control, invisible or bidi characters (the rule of ``names``); an own recipe of a group or a device — refused (only
  a template there);
* the READ is soft — ``read(recipe)``: a row of an unknown ``kind``, an ``addr`` not of ``ADDRS`` (a later version
  wrote it), a repeated pair, a row past ``MAX_ROWS`` does not act and says why (``sub_plan``); the ``name`` of a row,
  unknown fields and ``v`` > 1 act on nothing; a bad title is no title. A number the register does not have is no
  reason here — the row falls back to the address by the giving when the body is built (§4.4). ``effective`` never
  raises: an own recipe of a group or a device (a later version) does not act — the level above does.

The order of the levels (§2 п. 8): the device's template → the user's own recipe or template → the template of the
user's group; the rows and the title go up it each on its own (REV-3316-b2 З-2): a level without rows that act (none,
or all of a later version) gives the rows of the level above. The title: the user's (own or template) → the template
of the group. The levels are read by the chain of ``cfg.effective`` (``cfg._sub_of``, lane А; CONTRACT §6.2, §7.2) —
the card «откуда» and the subscription never part: a link to a template that is gone or has no section ``sub`` stops
the chain there, as in the card — the body of that device as without a recipe, the reason in ``sub_plan``."""

import copy
import re
import unicodedata

from .. import names
from ..errors import USAGE
from ..i18n import tr
from . import model

V = 1                                   # the version of the recipe this release writes
MAX_ROWS = 12
TITLE_MAX = 64
ADDR_MAIN = "main"
ADDR_HOST, ADDR_ALL, ADDR_V6 = "host", "all", "v6"
ADDRS = (ADDR_MAIN, ADDR_HOST, ADDR_ALL, ADDR_V6)     # and «n:<N>» (SPEC-R4 §4.1)
ADDR_N = re.compile(r"n:[1-9][0-9]{0,3}")     # fullmatch only: «$» also takes «n:2\n»; the numbers only grow (Р-3)
KINDS = tuple(model.SUB_KINDS) + tuple(model.SUB_CONF_KINDS)   # vless, hy2, awg3, awg2, awg1, wg
LEVELS = ("template", "user", "ugroup", "device")
OWN_LEVELS = ("template", "user")       # an own recipe; a group and a device — only {"tpl"} (Сн7)
_RECIPE_KEYS = ("v", "title", "rows")
_ROW_KEYS = ("kind", "addr")

# why a row of a stored recipe does not act (``read``; the words — gw_sub.why.<why>)
WHY_NEXT = "next_version"               # an unknown kind or an addr not of ADDRS: a later version wrote it
WHY_DUP = "duplicate"
WHY_BAD = "bad_row"
WHY_LIMIT = "limit"


def _refuse(text, field, **data):
    """400 ``field`` with ``data.field`` (CONTRACT-3316-cfg §7.2) — ``policy_ops.Refused``, as the refusals of the
    groups (``ugroups._refuse``)."""
    from .policy_ops import Refused
    return Refused(text, "field", 400, USAGE, dict(data, field=field))


def kind_title(kind):
    from . import registry
    return registry.title(kind)


def _kinds_text():
    return ", ".join(kind_title(k) for k in KINDS)


# ── the address of a row (3.3.7.17, SPEC-R4 §4.1) ──────────────────────────

def addr_token(value):
    """``value`` if it is an address of a row this release knows (``ADDRS`` or ``n:<N>`` by ``fullmatch``), else
    None. A row without ``addr`` is ``main`` (the caller says so)."""
    if isinstance(value, str) and (value in ADDRS or ADDR_N.fullmatch(value)):
        return value
    return None


def addr_n(token):
    """The number N of ``n:<N>`` or None."""
    return int(token[2:]) if isinstance(token, str) and ADDR_N.fullmatch(token) else None


def numbers(st):
    """{N} of the register of the addresses of ``st`` (SPEC-R4 §3.3) — a row ``n:<N>`` is written only with one of them
    (§4.1); a gone address keeps its number in the register. The register is the model of lane А
    (``give.nums``, CONTRACT-3317-give §2: without ``nums`` — derived from ``give.items[].n``)."""
    from . import give
    return set(it["n"] for it in give.nums(st)["items"])


def addr_label(token, lang=None):
    """The words of the address of a row (``gw_sub.addr.*``): «как выдача пользователя», «адрес для клиентов»,
    «адрес 2», «все адреса», «IPv6»; a token of a later version — itself, cut."""
    n = addr_n(token)
    if n is not None:
        return tr("gw_sub.addr.n", lang, n=n)
    if token in ADDRS:
        return tr("gw_sub.addr." + token, lang)
    return _echo(token)


def _echo(value):
    """Foreign input said back in a refusal: ≤ 40 characters, no control or other unprintable one (a terminal of the
    CLI prints it as is)."""
    return "".join(ch if ch.isprintable() else "?" for ch in str(value)[:40])


# ── the title ──────────────────────────────────────────────────────────────

def _clean_title(value):
    """(clean title | None, why | None): NFC, runs of spaces collapsed, ≤ TITLE_MAX; a character ``names.check``
    refuses (control, bidi, invisible, private, unassigned, «|») — a refusal, never a replacement. "" — no title."""
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, ("type", {})
    s = unicodedata.normalize("NFC", value)
    bad = names._bad_at(s)
    if bad is not None:
        return None, ("char", {"char": "U+%04X" % ord(bad[0])})
    s = " ".join(s.split())
    if not s:
        return None, None
    if all(names._invisible(ch) for ch in s):
        return None, ("char", {"char": "U+%04X" % ord(s[0])})
    if len(s) > TITLE_MAX:
        return None, ("long", {"n": len(s), "max": TITLE_MAX})
    return s, None


# ── the write: strict ──────────────────────────────────────────────────────

def validate(recipe, level, st=None):
    """The clean recipe ``{"v": 1, "title"?, "rows": [{"kind", "addr"}]}`` of ``recipe`` written at ``level``
    (``template`` | ``user`` | ``ugroup`` | ``device``) or ``policy_ops.Refused`` 400 ``field`` (``data.field`` —
    ``sub``, ``sub.title``, ``sub.rows``; ``data.row`` — the number of the row from 1). ``{"own": recipe}`` is taken as
    ``recipe``. A group and a device have no own recipe in this release — refused whatever it holds. ``st`` — the state
    of the server the recipe is written on: a row ``n:<N>`` needs N in its register (``numbers``; no ``st`` — no
    number, a template too is checked by the server where it is written, SPEC-R4 §4.1)."""
    if level not in LEVELS:
        raise ValueError("level %r" % (level,))
    if isinstance(recipe, dict) and list(recipe) == ["own"]:
        recipe = recipe["own"]
    if level not in OWN_LEVELS:
        raise _refuse(tr("gw_sub.err.level"), "sub", reason="level")
    if not isinstance(recipe, dict):
        raise _refuse(tr("gw_sub.err.type"), "sub", reason="type")
    for k in recipe:
        if k not in _RECIPE_KEYS:
            raise _refuse(tr("gw_sub.err.field", name=str(k)[:40]), "sub", reason="next", key=str(k)[:40])
    v = recipe.get("v", V)
    if isinstance(v, bool) or v != V:
        raise _refuse(tr("gw_sub.err.version", v=str(v)[:12]), "sub", reason="version")
    title, why = _clean_title(recipe.get("title"))
    if why is not None:
        raise _refuse(tr("gw_sub.err.title_" + why[0], **dict(why[1], max=TITLE_MAX)), "sub.title", reason=why[0])
    rows = recipe.get("rows")
    rows = [] if rows is None else rows
    if not isinstance(rows, list):
        raise _refuse(tr("gw_sub.err.rows"), "sub.rows", reason="type")
    if len(rows) > MAX_ROWS:
        raise _refuse(tr("gw_sub.err.rows_max", max=MAX_ROWS, n=len(rows)), "sub.rows", reason="max")
    out, seen, nums = [], set(), None
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise _refuse(tr("gw_sub.err.row", n=n), "sub.rows", row=n, reason="type")
        if "name" in row:
            raise _refuse(tr("gw_sub.err.name", n=n), "sub.rows", row=n, reason="name")
        for k in row:
            if k not in _ROW_KEYS:
                raise _refuse(tr("gw_sub.err.row_field", n=n, name=str(k)[:40]), "sub.rows", row=n, reason="next")
        kind = row.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            raise _refuse(tr("gw_sub.err.kind", n=n, kind=str(kind)[:40], kinds=_kinds_text()), "sub.rows", row=n,
                          reason="kind")
        addr = row.get("addr", ADDR_MAIN)
        num = addr_n(addr)
        if num is not None and nums is None:
            nums = numbers(st) if st is not None else set()
        if addr_token(addr) is None or num is not None and num not in nums:
            raise _refuse(tr("gw_sub.err.addr", n=n, addr=_echo(addr)), "sub.rows", row=n, reason="addr")
        if (kind, addr) in seen:
            text = tr("gw_sub.err.dup", n=n, inbound=kind_title(kind)) if addr == ADDR_MAIN else \
                tr("gw_sub.err.dup_addr", n=n, inbound=kind_title(kind), addr=addr_label(addr))
            raise _refuse(text, "sub.rows", row=n, reason="dup")
        seen.add((kind, addr))
        out.append({"kind": kind, "addr": addr})
    if not out and title is None:
        raise _refuse(tr("gw_sub.err.empty"), "sub", reason="empty")
    clean = {"v": V, "rows": out}
    if title is not None:
        clean["title"] = title
    return clean


# ── the read: soft ─────────────────────────────────────────────────────────

def read(recipe):
    """A stored recipe as it acts: ``{"title": str | None, "rows": [kind, …], "pairs": [{"n", "kind", "addr"}, …],
    "ordered": bool, "skipped": [{"n", "kind", "why"}]}``; None — not a recipe (not a dict). ``pairs`` — the rows that
    act in their order (``n`` — the number of the row in the recipe from 1; one protocol may come on several
    addresses, SPEC-R4 §4.1); ``rows`` — their protocols, each once, in the order it first comes (the readers of
    3.3.7.16 that know no address). ``ordered`` — the recipe has rows that act: a recipe of a title only, or whose every
    row is of a later version, leaves the order as it is (REV-3316-b2 З-1). Never raises."""
    if not isinstance(recipe, dict):
        return None
    title, why = _clean_title(recipe.get("title"))
    raw = recipe.get("rows")
    raw = raw if isinstance(raw, list) else []
    rows, pairs, seen, skipped = [], [], set(), []
    for n, row in enumerate(raw, 1):
        kind = row.get("kind") if isinstance(row, dict) else None
        addr = addr_token(row.get("addr", ADDR_MAIN)) if isinstance(row, dict) else None
        if not isinstance(kind, str):
            skipped.append({"n": n, "kind": None, "why": WHY_BAD})
        elif kind not in KINDS or addr is None:
            skipped.append({"n": n, "kind": kind[:40], "why": WHY_NEXT})
        elif (kind, addr) in seen:
            skipped.append({"n": n, "kind": kind, "why": WHY_DUP})
        elif len(pairs) >= MAX_ROWS:
            skipped.append({"n": n, "kind": kind, "why": WHY_LIMIT})
        else:
            seen.add((kind, addr))
            pairs.append({"n": n, "kind": kind, "addr": addr})
            if kind not in rows:
                rows.append(kind)
    return {"title": title if why is None else None, "rows": rows, "pairs": pairs, "ordered": bool(pairs),
            "skipped": skipped}


# ── the chain (one with ``cfg.effective``: the levels are read by ``cfg._sub_of``, lane А) ─────────────

WHY_NO_ROWS = "no_rows"                 # a level whose recipe has no row that acts: the rows of the level above
_SERVER = [{"level": "server", "id": None, "name": None}]


def _sub_cfg(obj):
    c = obj.get("cfg") if isinstance(obj, dict) else None
    s = c.get("sub") if isinstance(c, dict) else None
    return s if isinstance(s, dict) else None


def _skip(level, obj, why):
    return {"level": level, "id": obj.get("id") if isinstance(obj, dict) else None, "why": why}


def _starts(st, device, user):
    """(the levels [(level, obj)] from the near one to the far one, {uid: group} of ``cfg``) — the levels of
    ``cfg._sub_of``: the device, its user, the user's group of users (``cfg._groups_of_users``)."""
    from . import cfg
    ug_of = cfg._groups_of_users(st)
    out = [("device", device)] if isinstance(device, dict) else []
    if isinstance(user, dict):
        out.append(("user", user))
        grp = ug_of.get(user.get("id"))
        if grp is not None:
            out.append(("ugroup", grp))
    return out, ug_of


def _broken_why(st, obj):
    """Why the chain stopped at ``obj``: ``no_tpl`` (the template is gone), ``no_section`` (it has no section ``sub``),
    ``bad_row`` (an own recipe that is not one, or a section ``sub`` that is not a recipe)."""
    from . import cfg
    c = _sub_cfg(obj) or {}
    if "tpl" in c:
        t = cfg.template(st, c.get("tpl"))
        if t is None:
            return "no_tpl"
        secs = t.get("sections")
        if not isinstance(secs, dict) or secs.get("sub") is None:
            return "no_section"
    return WHY_BAD


def _walk(st, starts, ug_of, has):
    """Up the chain of ``cfg._sub_of`` by one field: (the level ``cfg._sub_of`` gives — {"value", "src", "from", "tpl"}
    — whose recipe has the field (``has(read)``), its read, skipped). A level whose recipe has not the field passes to
    the level above (``no_rows``, with the reasons of its rows); a level ``cfg._sub_of`` gives without a recipe (a link
    to a template that is gone or has no section ``sub``; an own recipe that is not a dict) stops the chain there, as
    the card shows it -> (that level, None, skipped). None — no level has it."""
    from . import cfg
    levels = [lv for lv, _ in starts]
    skipped, i = [], 0
    while i < len(starts):
        level, obj = starts[i]
        got = cfg._sub_of(st, level, obj, {} if level == "ugroup" else ug_of)
        at = (got.get("from") or [{}])[0].get("level")
        j = levels.index(at, i) if got.get("src") != "default" and at in levels[i:] else len(starts)
        for lv, o in starts[i:j]:                   # the levels cfg._sub_of went by
            c = _sub_cfg(o)
            if c is not None and "own" in c and "tpl" not in c:
                skipped.append(_skip(lv, o, WHY_NEXT))      # an own recipe of a device or a group: a later version (Сн7)
        if j == len(starts):
            break
        r = read(got.get("value"))
        if r is None:
            skipped.append(_skip(at, starts[j][1], _broken_why(st, starts[j][1])))
            return got, None, skipped
        if has(r):
            return got, r, skipped
        skipped.append(_skip(at, starts[j][1], WHY_NO_ROWS))
        skipped += [dict(x, level=at) for x in r["skipped"]]
        i = j + 1
    return None, None, skipped


def effective(st, device):
    """The recipe acting for ``device``: ``{"value": the stored recipe the rows come from (a copy) | None, "read":
    read(value) | None, "src": "own" | "tpl" | "default", "tpl": {"id", "name"} | None, "from": [{"level", "id",
    "name"}], "skipped": [{"level", "id", "why"} | {"level", "n", "kind", "why"}]}`` — ``src``, ``tpl``, ``from`` as
    ``cfg.effective(st, "device", device)["sub"]`` gives them for the level the rows come from (CONTRACT §6.2: the
    device's template — [device]; the user's — [user]; the group's — [ugroup]; none — [server]); ``read`` — only with
    rows that act; ``skipped`` — the levels passed by (``no_rows`` and the reasons of their rows, ``next_version``) or
    the one the chain stopped at (``no_tpl``, ``no_section``, ``bad_row``). Never raises."""
    user = model.find_user(st, device.get("user")) if isinstance(device, dict) else None
    starts, ug_of = _starts(st, device, user)
    got, r, skipped = _walk(st, starts, ug_of, lambda x: bool(x["rows"]))
    if got is None:
        return {"value": None, "read": None, "src": "default", "tpl": None, "from": copy.deepcopy(_SERVER),
                "skipped": skipped}
    return {"value": got["value"], "read": r, "src": got["src"], "tpl": got["tpl"], "from": got["from"],
            "skipped": skipped}


def title(st, user):
    """The name of the subscription of ``user`` in the app, by the field: the title of the user's recipe (own or
    template), else of the template of his group; None — none (``subscription`` keeps «goKaskad K-3 · <name>»). A link
    the chain stops at (``_walk``) — no title above it either."""
    starts, ug_of = _starts(st, None, user)
    _got, r, _skipped = _walk(st, starts, ug_of, lambda x: x["title"] is not None)
    return r["title"] if r else None


def devices_naming(st, n):
    """The ids of the devices whose acting recipe has a row on the address ``n`` (``n:<N>``), in the order of the
    devices: once the address leaves the giving their rows go on the given address (SPEC-R4 §3.1, §4.4) — «закреплён у
    N устройств» of ``mip.set_role`` counts them with the pins (CONTRACT-3317-give §11, lane Б in Ш4)."""
    tok = "n:%d" % n if isinstance(n, int) and not isinstance(n, bool) else None
    if tok is None:
        return []
    return [d["id"] for d in model.devices(st)
            if any(p.get("addr") == tok for p in (effective(st, d)["read"] or {}).get("pairs") or [])]
