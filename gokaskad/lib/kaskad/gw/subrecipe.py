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

V = 2                                   # the version of the recipe this release writes for v2 fields (v1 stays compatible)
VERSIONS = (1, 2)
MAX_ROWS = 12
TITLE_MAX = 64
ROW_NAME_MAX = 64                       # Сн6: raw row name / template pattern limit
NAME_MAX = 96                           # Сн6: rendered key name hard limit
PREFIX_MAX = 32                         # q14: custom key prefix limit
ADDR_MAIN = "main"
ADDR_HOST, ADDR_ALL, ADDR_V6 = "host", "all", "v6"
ADDRS = (ADDR_MAIN, ADDR_HOST, ADDR_ALL, ADDR_V6)     # kept exact (4 items) for v1 compatibility
ADDR_DOMAIN, ADDR_IP = "domain", "ip"                 # q14: explicit domain vs raw IP row choice
ADDR_V2 = (ADDR_DOMAIN, ADDR_IP)
ADDR_MODES = ("auto", "domain", "ip")                 # q14: recipe-level domain/IP preference for main rows
ADDR_N = re.compile(r"n:[1-9][0-9]{0,3}")     # fullmatch only: «$» also takes «n:2\n»; the numbers only grow (Р-3)
KINDS = tuple(model.SUB_KINDS) + tuple(model.SUB_CONF_KINDS)   # vless, hy2, awg3, awg2, awg1, wg
LEVELS = ("template", "user", "ugroup", "device")
OWN_LEVELS = ("template", "user", "ugroup", "device")  # Сн7: own recipe at every level
_RECIPE_KEYS = ("v", "title", "rows", "clean_names", "prefix", "addr_mode", "client_exit_choice")
_ROW_KEYS = ("kind", "addr", "name")
_VAR_RE = re.compile(r"\{(device|user|protocol|brand)\}")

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
    """``value`` if it is an address of a row this release knows (``ADDRS``, ``ADDR_V2``, or ``n:<N>`` by
    ``fullmatch``), else None. A row without ``addr`` is ``main`` (the caller says so)."""
    if isinstance(value, str) and (value in ADDRS or value in ADDR_V2 or ADDR_N.fullmatch(value)):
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
    «адрес 2», «все адреса», «IPv6», «домен», «IP-адрес»; a token of a later version — itself, cut."""
    n = addr_n(token)
    if n is not None:
        return tr("gw_sub.addr.n", lang, n=n)
    if token in ADDRS or token in ADDR_V2:
        return tr("gw_sub.addr." + token, lang)
    return _echo(token)


def _echo(value):
    """Foreign input said back in a refusal: ≤ 40 characters, no control or other unprintable one (a terminal of the
    CLI prints it as is)."""
    return "".join(ch if ch.isprintable() else "?" for ch in str(value)[:40])


# ── sanitized text fields (title, row name, prefix) & template rendering ──

def _clean_text(value, limit):
    """(clean str | None, why | None): NFC, runs of spaces collapsed, <= limit; any character ``names.check`` refuses
    (control, bidi, invisible, private, unassigned, «|») -> refusal, never silent replacement. "" -> None."""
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
    if len(s) > limit:
        return None, ("long", {"n": len(s), "count": len(s), "max": limit})
    return s, None


def _clean_title(value):
    return _clean_text(value, TITLE_MAX)


def _clean_row_name(value):
    return _clean_text(value, ROW_NAME_MAX)


def _clean_prefix(value):
    return _clean_text(value, PREFIX_MAX)


def render_row_name(pattern, device="", user="", protocol="", brand=""):
    """Safe single-pass rendering of Сн6 row name templates: replaces ONLY literal ``{device}``, ``{user}``,
    ``{protocol}``, ``{brand}`` tokens (never Python str.format), normalizes NFC, strips control/bidi chars, and
    clamps to ``NAME_MAX`` (96)."""
    vals = {
        "device": str(device or ""),
        "user": str(user or ""),
        "protocol": str(protocol or ""),
        "brand": str(brand or ""),
    }
    raw = _VAR_RE.sub(lambda m: vals[m.group(1)], str(pattern or ""))
    s = unicodedata.normalize("NFC", raw)
    # Defensively strip any disallowed characters that could have come from legacy state names
    out = []
    for ch in s:
        if names._bad_at(ch) is None:
            out.append(ch)
    s = " ".join("".join(out).split())
    if len(s) > NAME_MAX:
        s = s[:NAME_MAX].rstrip()
    return s


# ── the write: strict ──────────────────────────────────────────────────────

def validate(recipe, level, st=None):
    """The clean recipe ``{"v": 1|2, "title"?, "clean_names"?, "prefix"?, "addr_mode"?, "rows": [{"kind", "addr",
    "name"?}]}`` of ``recipe`` written at ``level`` (``template`` | ``user`` | ``ugroup`` | ``device``) or
    ``policy_ops.Refused`` 400 ``field``. Pure v1 recipes on template/user keep ``v: 1`` byte-for-byte (even when
    submitted with ``v: 2``); any v2 field or group/device level writes ``v: 2``."""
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
    raw_v = recipe.get("v")
    if raw_v is not None and (isinstance(raw_v, bool) or raw_v not in VERSIONS):
        raise _refuse(tr("gw_sub.err.version", v=str(raw_v)[:12]), "sub", reason="version")
    title, why = _clean_title(recipe.get("title"))
    if why is not None:
        raise _refuse(tr("gw_sub.err.title_" + why[0], **dict(why[1], max=TITLE_MAX)), "sub.title", reason=why[0])
    clean_names = None
    if "clean_names" in recipe and recipe["clean_names"] is not None:
        if not isinstance(recipe["clean_names"], bool):
            raise _refuse(tr("gw_sub.err.clean_names_type"), "sub.clean_names", reason="type")
        clean_names = recipe["clean_names"]
    prefix = None
    if "prefix" in recipe and recipe["prefix"] is not None:
        prefix, pwhy = _clean_prefix(recipe["prefix"])
        if pwhy is not None:
            raise _refuse(tr("gw_sub.err.prefix_" + pwhy[0], **dict(pwhy[1], max=PREFIX_MAX)), "sub.prefix",
                          reason=pwhy[0])
    addr_mode = None
    if "addr_mode" in recipe and recipe["addr_mode"] is not None:
        am = recipe["addr_mode"]
        if not isinstance(am, str) or am not in ADDR_MODES:
            raise _refuse(tr("gw_sub.err.addr_mode", value=_echo(am)), "sub.addr_mode", reason="addr_mode")
        addr_mode = am
    client_exit_choice = None
    if "client_exit_choice" in recipe and recipe["client_exit_choice"] is not None:
        if not isinstance(recipe["client_exit_choice"], bool):
            raise _refuse(tr("gw_sub.err.clean_names_type"), "client_exit_choice", reason="type")
        client_exit_choice = recipe["client_exit_choice"]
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
        rname = None
        if "name" in row and row["name"] is not None:
            rname, nwhy = _clean_row_name(row["name"])
            if nwhy is not None:
                raise _refuse(tr("gw_sub.err.row_name_" + nwhy[0], **dict(nwhy[1], n=n, max=ROW_NAME_MAX)),
                              "sub.rows", row=n, reason="name_" + nwhy[0])
        seen.add((kind, addr))
        item = {"kind": kind, "addr": addr}
        if rname is not None:
            item["name"] = rname
        out.append(item)
    if not out and title is None and clean_names is None and prefix is None and addr_mode is None \
            and client_exit_choice is None:
        raise _refuse(tr("gw_sub.err.empty"), "sub", reason="empty")
    uses_v2 = (level in ("ugroup", "device")) or (clean_names is not None) or (prefix is not None) \
        or (addr_mode is not None) or bool(client_exit_choice) \
        or (client_exit_choice is False and not out and title is None) \
        or any(("name" in r) or (r["addr"] in ADDR_V2) for r in out)
    clean = {"v": 2 if uses_v2 else 1, "rows": out}
    if title is not None:
        clean["title"] = title
    if clean_names is not None:
        clean["clean_names"] = clean_names
    if prefix is not None:
        clean["prefix"] = prefix
    if addr_mode is not None:
        clean["addr_mode"] = addr_mode
    if client_exit_choice is True or (client_exit_choice is False and uses_v2):
        clean["client_exit_choice"] = client_exit_choice
    return clean


# ── the read: soft ─────────────────────────────────────────────────────────

def read(recipe):
    """A stored recipe as it acts: ``{"title": str | None, "rows": [kind, …], "pairs": [{"n", "kind", "addr", "name"?},
    …], "ordered": bool, "skipped": [{"n", "kind", "why"}], "clean_names"?: bool, "prefix"?: str, "addr_mode"?: str}``;
    None — not a recipe (not a dict). When no v2 fields are present, the returned dict is byte-for-byte identical to v1.
    Never raises."""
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
            pair = {"n": n, "kind": kind, "addr": addr}
            if "name" in row:
                rname, nwhy = _clean_row_name(row.get("name"))
                if nwhy is None and rname is not None:
                    pair["name"] = rname
            pairs.append(pair)
            if kind not in rows:
                rows.append(kind)
    out = {"title": title if why is None else None, "rows": rows, "pairs": pairs, "ordered": bool(pairs),
           "skipped": skipped}
    if isinstance(recipe.get("clean_names"), bool):
        out["clean_names"] = recipe["clean_names"]
    if "prefix" in recipe:
        prefix, pwhy = _clean_prefix(recipe.get("prefix"))
        if pwhy is None and prefix is not None:
            out["prefix"] = prefix
    am = recipe.get("addr_mode")
    if isinstance(am, str) and am in ADDR_MODES:
        out["addr_mode"] = am
    if isinstance(recipe.get("client_exit_choice"), bool):
        out["client_exit_choice"] = recipe["client_exit_choice"]
    return out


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
    template), else of his group (own or template); None — none (``subscription`` keeps «goKaskad K-3 · <name>»).
    A link the chain stops at (``_walk``) — no title above it either."""
    starts, ug_of = _starts(st, None, user)
    _got, r, _skipped = _walk(st, starts, ug_of, lambda x: x["title"] is not None)
    return r["title"] if r else None


def title_for_device(st, device, user=None):
    """Subscription title for a single device (Ф9б / q15): device -> user -> ugroup."""
    if user is None and isinstance(device, dict):
        user = model.find_user(st, device.get("user"))
    starts, ug_of = _starts(st, device, user)
    _got, r, _skipped = _walk(st, starts, ug_of, lambda x: x["title"] is not None)
    return r["title"] if r else None


def options(st, device, user=None):
    """Effective v2 recipe display/address options for ``device`` (or ``user`` when device is None), walking
    ``device -> user -> ugroup``: ``(clean_names, prefix)`` are resolved together from the nearest recipe setting
    either field so child ``clean_names: True`` overrides an inherited parent ``prefix``; ``addr_mode`` walks
    independently (explicit ``"auto"`` overrides a parent ``"ip"``/``"domain"``)."""
    if user is None and isinstance(device, dict):
        user = model.find_user(st, device.get("user"))
    starts, ug_of = _starts(st, device, user)
    _g1, r_nm, _s1 = _walk(st, starts, ug_of, lambda x: ("clean_names" in x) or ("prefix" in x))
    _g2, r_am, _s2 = _walk(st, starts, ug_of, lambda x: "addr_mode" in x)
    return {
        "clean_names": bool(r_nm.get("clean_names")) if r_nm else False,
        "prefix": r_nm.get("prefix") if r_nm else None,
        "addr_mode": r_am["addr_mode"] if r_am else None,
    }


def client_exit_choice(st, user=None, device=None):
    """Whether ``client_exit_choice`` is enabled on the effective recipe chain (``device -> user -> ugroup``)."""
    if user is None and isinstance(device, dict):
        user = model.find_user(st, device.get("user"))
    starts, ug_of = _starts(st, device, user)
    _got, r, _skipped = _walk(st, starts, ug_of, lambda x: "client_exit_choice" in x)
    return bool(r["client_exit_choice"]) if r else False


def devices_naming(st, n):
    """The ids of the devices whose acting recipe has a row on the address ``n`` (``n:<N>``), in the order of the
    devices: once the address leaves the giving their rows go on the given address (SPEC-R4 §3.1, §4.4) — «закреплён у
    N устройств» of ``mip.set_role`` counts them with the pins (CONTRACT-3317-give §11, lane Б in Ш4)."""
    tok = "n:%d" % n if isinstance(n, int) and not isinstance(n, bool) else None
    if tok is None:
        return []
    return [d["id"] for d in model.devices(st)
            if any(p.get("addr") == tok for p in (effective(st, d)["read"] or {}).get("pairs") or [])]
