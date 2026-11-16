"""``kaskadctl gw ugroup …`` / ``gw template …`` / ``gw cfg …`` — groups of users, templates of the settings and the path
by levels (3.3.7.16 Ф14, handoff/SPEC-R2-3316-2026-10-30.md; handoff/briefs/CONTRACT-3316-cfg.md §3, §5, §6, §7, §10).

    gw ugroup list [--json]                 the groups of users: members, ``ver``, where the path and the recipe come
                                            from (the shape of GET /api/gw/ugroups)
    gw ugroup show <ug-…|name> [--json]     one group with the names of its users and its path and subscription
    gw template list [--json]               the saved templates (``ver``, ``issued``) and the built-in ones (the shape
                                            of GET /api/gw/templates)
    gw template show <t-…|b-…> [--json]     one template: the path of traffic, the recipe of the subscription, to whom
                                            it is given
    gw template issue <t-…|b-…> --to <level>:<ref>… [--grant <kind>…] [--dry] [--yes] [--ver V]
                      [--confirm-not-rf [--orgs id,id]] [--direct-ok]
                                            «Выдать» (POST …/templates/<id>/issue): a link with every section of the
                                            template; a built-in one — its copy first
    gw template unlink <level>:<ref> [--section path|sub] [--dry] [--yes] [--ver V]
                                            «Отвязать» (POST /api/gw/cfg/<level>/<id>/unlink): the values stay own;
                                            without ``--section`` — every section linked at that level
    gw cfg show <level>:<ref> [--json]      the path of traffic and the subscription of a user, a device or a group of
                                            users with where each comes from (GET /api/gw/cfg/<level>/<id>, А2)
    gw cfg sub <user|template>:<ref> --rows vless@n:2,awg3 [--title T] | --inherit [--dry] [--json]
                                            3.3.7.17 Ш5 (SPEC-R4 §5.3): the recipe of the subscription of a user or a
                                            template, rows with their addresses (``main``, ``host``, ``all``, ``v6``,
                                            ``n:<N>`` — the core checks them)

A write (``issue``, ``unlink``) without ``--yes`` shows «Что изменится» and asks for ``--yes`` (code CONFLICT, no
question y/n); ``--dry`` only shows it. ``ver`` — taken from the dry run of the same call (``--ver`` — the one the
agent read: MCP). Devices past the exits more than before need ``--direct-ok`` (one ``--yes`` is not enough, CONTRACT
§3 п. 2). Groups and templates are made and changed in the panel. Names of users, groups and templates are data:
printed as they are, never run."""

import re

from .. import errors, state
from ..cli import add_json_flag, emit
from ..i18n import has, tr, trn
from . import cfg, model, subrecipe, templates, ugroups


# ── the groups of users ────────────────────────────────────────────────────

def ugroup_doc(g, st):
    """A group as the API gives it (CONTRACT §5 and А2: ``{"id", "name", "users", "ver", "path": {"src", "tpl",
    "broken"}, "sub": {"src", "tpl", "broken"}}`` — ``cfg.ugroup_row``) — one shape for the panel, CLI and MCP
    (``tests/test_3316_cfg_cli`` holds it to ``panel/api._ugroup_json``)."""
    out = {"id": g["id"], "name": g["name"], "users": list(g["users"]), "ver": ugroups.ver(g)}
    out.update(cfg.ugroup_row(st, g))
    return out


def _user_names(st):
    return dict((u["id"], u.get("name") or u["id"]) for u in model.users(st))


def _members_text(g, names, shown=3):
    """«3 пользователя: Аня, Борис, Вера» / «без пользователей» — at most ``shown`` names, then «…»."""
    n = len(g["users"])
    if not n:
        return tr("gw_cfgcli.ugroup.empty")
    who = [names.get(uid, uid) for uid in g["users"][:shown]]
    return tr("gw_cfgcli.ugroup.members", count=trn("gw_cfgcli.ugroup.users", n),
              names=", ".join(who) + (", …" if n > shown else ""))


def find_ugroup(st, ref):
    """The group ``ref`` (``ug-…`` or its name, ``names.same``) as it acts; none — ``model.NotFound``."""
    from .. import names
    ref = str(ref or "")
    g = ugroups.find(st, ref) if ugroups.ID.match(ref) else None
    if g is None:
        g = next((x for x in ugroups.load(st) if names.same(x["name"], ref)), None)
    if g is None:
        raise model.NotFound(tr("gw_cfgcli.ugroup.not_found", ref=ref))
    return g


def cmd_ugroup_list(args):
    st = state.load()
    items = ugroups.load(st)
    names = _user_names(st)
    lines = [tr("gw_cfgcli.ugroup.head", n="%d" % len(items), max="%d" % ugroups.MAX)] if items else \
        [tr("gw_cfgcli.ugroup.none")]
    for g in items:
        lines.append("%s  %s · %s" % (g["id"], g["name"], _members_text(g, names)))
    emit(args, {"ok": True, "items": [ugroup_doc(g, st) for g in items], "max": ugroups.MAX}, lines)
    return errors.OK


def cmd_ugroup_show(args):
    st = state.load()
    g = find_ugroup(st, args.group)
    names = _user_names(st)
    members = [{"id": uid, "name": names.get(uid, uid)} for uid in g["users"]]
    lines = [tr("gw_cfgcli.ugroup.show_head", name=g["name"], id=g["id"],
                count=trn("gw_cfgcli.ugroup.users", len(members)) if members else tr("gw_cfgcli.ugroup.empty"))]
    lines += ["  %s  %s" % (m["id"], m["name"]) for m in members]
    lines += cfg_lines(st, "ugroup", cfg.show(st, "ugroup", g))       # REV-3316-b3-v1: the path of the group too
    emit(args, {"ok": True, "ugroup": ugroup_doc(g, st), "members": members}, lines)
    return errors.OK


# ── templates ──────────────────────────────────────────────────────────────

def builtin_ver(bid):
    """``ver`` of a built-in template — of its record in the code (CONTRACT §2), the same in either language."""
    rec = next((b for b in templates.BUILTIN if b["id"] == bid), None)
    return templates.ver(rec) if rec is not None else None


def template_doc(t, builtin=False, issued=None):
    """A template as the API gives it (CONTRACT §7.1, ``panel/api._tpl_json``): ``{"id", "name", "from_builtin",
    "sections": {"path"?, "sub"?}, "ver", "issued": [{"level", "id", "name", "sections"}]}`` — the sections of a later
    version are not shown; a built-in one — the ``ver`` of its record in the code (``cfg.any_tpl_ver``) and ``issued``
    [] (a level is linked only with a copy). ``issued`` — ``cfg.issued(st).get(id)`` (REV-3316-v2 З-1)."""
    out = templates.public(t)
    out["ver"] = cfg.any_tpl_ver(None, t["id"]) if builtin else templates.ver(t)
    out["issued"] = [] if builtin else list(issued or [])
    return out


def find_template(st, ref):
    """(template, builtin?) of ``ref`` — a saved ``t-…`` or a built-in ``b-…``; none — ``model.NotFound``."""
    ref = str(ref or "")
    t = templates.find(st, ref) if templates.ID.match(ref) else None
    if t is not None:
        return t, False
    b = templates.builtin(ref)
    if b is not None:
        return {"id": b["id"], "name": b["name"], "from_builtin": None, "sections": b["sections"]}, True
    raise model.NotFound(tr("gw_cfgcli.tpl.not_found", ref=ref))


def _sections_text(t):
    have = [tr("gw_cfgcli.tpl.sec." + k) for k in templates.SECTIONS if k in (t.get("sections") or {})]
    return ", ".join(have) if have else tr("gw_cfgcli.tpl.sec.none")


def _ru_group_name(st, gid):
    from . import policy as P
    try:
        return P.label(P.group(P.load(st), gid) or {"id": gid})
    except Exception:                                   # noqa: BLE001 — a policy not readable: the id is shown
        return gid


def path_lines(st, path):
    """The section ``path`` of a template for people: «Куда: pool, при отказе — напрямую» and «Профиль: Россия
    напрямую, российские сайты — через группу «Дом»». The profile is the CHOSEN one: what acts depends on the consent
    ⚠РФ (CONTRACT §4) — the line says «профиль», not «пойдут напрямую»."""
    from .cli import _route_text
    if not isinstance(path, dict):
        return [tr("gw_cfgcli.tpl.path_none")]
    route = path.get("route") if isinstance(path.get("route"), dict) else None
    return [tr("gw_cfgcli.tpl.route", route=_route_text(route, "gw_cfgcli.tpl.route_none", st)),
            tr("gw_cfgcli.tpl.profile", profile=profile_text(st, path.get("rules"), path.get("ru_via")))]


def profile_text(st, rules, via):
    """«Россия напрямую; российские сайты — через группу «Дом»» / «всё через выход» — the CHOSEN profile
    (CONTRACT §4)."""
    prof = tr("rules.profile." + rules) if rules in ("all_exit", "ru_direct") else str(rules or "—")
    if rules == "ru_direct":
        ru = tr("rules.cli.ru_via.direct") if via in (None, "direct") else \
            tr("rules.cli.ru_via.group", group=_ru_group_name(st, str(via)))
        prof = tr("gw_cfgcli.tpl.profile_ru", profile=prof, ru=ru)
    return prof


def sub_lines(sub):
    """The section ``sub`` (a recipe) for people: its rows in order, the name in the app, the rows that do not act."""
    r = subrecipe.read(sub)
    if r is None:
        return [tr("gw_cfgcli.tpl.sub_none")]
    rows = ", ".join(subrecipe.kind_title(k) for k in r["rows"]) or tr("gw_cfgcli.tpl.sub_no_rows")
    out = [tr("gw_cfgcli.tpl.sub", rows=rows)]
    if r["title"]:
        out.append(tr("gw_cfgcli.tpl.sub_title", title=r["title"]))
    for s in r["skipped"]:
        out.append(tr("gw_cfgcli.tpl.sub_skipped", n="%d" % s["n"], kind=s["kind"] or "—",
                      why=tr("gw_sub.why." + s["why"], max="%d" % subrecipe.MAX_ROWS)))
    return out


def _issued_text(rows, shown=3):
    """«выдан: «Аня», группа «Семья» и ещё 2» / «не выдан» — to whom a template is given (``issued``)."""
    rows = [r for r in rows or () if isinstance(r, dict)]
    if not rows:
        return tr("gw_cfgcli.tpl.issued_none")
    who = [tr("gw_cfgcli.tpl.issued_" + (r.get("level") if r.get("level") in cfg.LEVELS else "user"), name=_name(r))
           for r in rows[:shown]]
    more = tr("gw_cfgcli.tpl.issued_more", n="%d" % (len(rows) - shown)) if len(rows) > shown else ""
    return tr("gw_cfgcli.tpl.issued", names=", ".join(who) + more)


def cmd_template_list(args):
    st = state.load()
    items = templates.load(st)
    given = cfg.issued(st)
    builtin = [templates.builtin(b["id"]) for b in templates.BUILTIN]
    lines = [tr("gw_cfgcli.tpl.head", n="%d" % len(items), max="%d" % templates.MAX)] if items else \
        [tr("gw_cfgcli.tpl.none")]
    for t in items:
        lines.append("%s  %s · %s · %s" % (t["id"], t["name"], _sections_text(t), _issued_text(given.get(t["id"]))))
    lines.append(tr("gw_cfgcli.tpl.builtin_head"))
    for b in builtin:
        lines.append("%s  %s · %s" % (b["id"], b["name"], _sections_text(b)))
    emit(args, {"ok": True, "items": [template_doc(t, issued=given.get(t["id"])) for t in items], "max": templates.MAX,
                "builtin": [template_doc(b, True) for b in builtin]}, lines)
    return errors.OK


def cmd_template_show(args):
    st = state.load()
    t, builtin = find_template(st, args.template)
    doc = template_doc(t, builtin, cfg.issued(st).get(t["id"]))
    lines = [tr("gw_cfgcli.tpl.show_builtin" if builtin else "gw_cfgcli.tpl.show_head", name=t["name"], id=t["id"])]
    if t.get("from_builtin"):
        b = templates.builtin(t["from_builtin"])
        lines.append(tr("gw_cfgcli.tpl.from_builtin", name=b["name"] if b else t["from_builtin"]))
    sec = doc["sections"]
    lines += path_lines(st, sec.get("path")) + sub_lines(sec.get("sub"))
    if not builtin:
        lines.append(tr("gw_cfgcli.tpl.issued_line", text=_issued_text(doc["issued"])))
    emit(args, {"ok": True, "template": doc}, lines)
    return errors.OK


# ── the path by levels: «откуда» (CONTRACT §6.1) ───────────────────────────

SUB_STOP = ("no_tpl", "no_section", "bad_row")      # the walk stopped at a link with no recipe (subrecipe._broken_why)
LEVEL_PREFIX = (("ug-", "ugroup"), ("u-", "user"), ("d-", "device"))


def _name(x):
    return str(x.get("name") or x.get("id") or "") if isinstance(x, dict) else ""


def _from(d):
    return [x for x in d.get("from") or () if isinstance(x, dict)] if isinstance(d, dict) else []


def field_src_text(f, level=None):
    """Where a field of the path comes from (CONTRACT §6.1): «своё», «из шаблона «…»» and « · через группу «…»»,
    «через группу «…»», «как по умолчанию»; a value a device takes from its user — and « · у пользователя «…»»."""
    frm = _from(f)
    grp = next((x for x in frm if x.get("level") == "ugroup"), None)
    src = f.get("src") if isinstance(f, dict) else None
    if src == "own":
        text = tr("gw_cfgcli.src.own")
    elif src == "tpl":
        text = tr("gw_cfgcli.src.tpl", name=_name(f.get("tpl")))
        if grp and level != "ugroup":
            text += tr("gw_cfgcli.src.via_group", name=_name(grp))
    elif src == "ugroup":
        text = tr("gw_cfgcli.src.ugroup", name=_name(grp))
    else:
        return tr("gw_cfgcli.src.default")
    if level == "device" and frm and frm[0].get("level") == "user":
        text += tr("gw_cfgcli.src.at_user", name=_name(frm[0]))
    return text


def sub_stop(d, st=None):
    """Why the recipe a level takes is not there — ``no_tpl`` | ``no_section`` | ``bad_row``: the walk stopped at a link
    without a recipe, the lines go as without one — or None. By ``skipped`` of that level (``sub_plan``; the card after
    А4), else by ``value`` when the answer has it (the card of А2: a link or an own recipe whose value is no recipe;
    ``st`` — which of the two a link is)."""
    src = d.get("src") if isinstance(d, dict) else None
    if src not in ("tpl", "own"):
        return None
    frm = _from(d)
    at = frm[0].get("level") if frm else None
    for s in d.get("skipped") or ():
        if isinstance(s, dict) and s.get("level") == at and s.get("why") in SUB_STOP:
            return s["why"]
    if "value" not in d or isinstance(d.get("value"), dict):
        return None
    if src == "own":
        return "bad_row"
    t = cfg.template(st, (d.get("tpl") or {}).get("id")) if st is not None and isinstance(d.get("tpl"), dict) else None
    if t is None:
        return "no_tpl"
    secs = t.get("sections")
    return "no_section" if not isinstance(secs, dict) or secs.get("sub") is None else "bad_row"


def sub_src_text(d, st=None, level=None):
    """Where the recipe of a level comes from (CONTRACT §6.1 «откуда»): «свой рецепт пользователя», «из шаблона «…»» and
    « · через группу «…»», «как по умолчанию». A link without a recipe — «как без рецепта — шаблона «…» нет»: never
    «из шаблона «…»» first, the lines go as without a recipe (REV-3316-b3-v1 П-1)."""
    tpl = d.get("tpl") if isinstance(d.get("tpl"), dict) else None
    grp = next((x for x in _from(d) if x.get("level") == "ugroup"), None)
    via = tr("gw_cfgcli.src.via_group", name=_name(grp)) if grp and level != "ugroup" else ""
    stop = sub_stop(d, st)
    if stop:
        return tr("gw_cfgcli.src.stop." + stop, name=_name(tpl)) + via
    if d.get("src") == "tpl" and tpl:
        return tr("gw_cfgcli.src.tpl", name=_name(tpl)) + via
    if d.get("src") == "own":
        return tr("gw_cfgcli.plan.src_own")
    return tr("gw_cfgcli.src.default")


def why_text(b):
    """The words of a broken link of the path (``gw_cfg.why.*`` of the core, with the id that is gone)."""
    why, ref = str(b.get("why") or ""), b.get("ref")
    key = "gw_cfg.why." + why
    return tr(key, ref=str(ref or "—")) if has(key) else why


def cfg_lines(st, level, doc):
    """«Куда», «Профиль» (the pair «Российские сайты») and «Подписка» of ``cfg.show`` for people, each with where it
    comes from; a broken link — a line «заблокировано: …» under its field."""
    from .cli import _route_text
    out = []
    path = doc.get("path") if isinstance(doc.get("path"), dict) else {}
    for f in cfg.FIELDS:
        fd = path.get(f) if isinstance(path.get(f), dict) else {}
        v = fd.get("value") if isinstance(fd.get("value"), dict) else {}
        text = _route_text(v, "gw_cfgcli.tpl.route_none", st) if f == "route" else \
            profile_text(st, v.get("rules"), v.get("ru_via"))
        out.append(tr("gw_cfgcli.cfg." + f, value=text, src=field_src_text(fd, level)))
        if isinstance(fd.get("broken"), dict):
            out.append(tr("gw_cfgcli.cfg.broken", why=why_text(fd["broken"])))
    sub = doc.get("sub") if isinstance(doc.get("sub"), dict) else {}
    r = subrecipe.read(sub.get("value"))
    rows = ", ".join(subrecipe.kind_title(k) for k in r["rows"]) if r and r["rows"] else tr("gw_cfgcli.cfg.sub_default")
    out.append(tr("gw_cfgcli.cfg.sub", value=rows, src=sub_src_text(sub, st, level)))
    return out + title_lines(sub, level)


def title_lines(sub, level=None):
    """«Название подписки: «Мамина» (из шаблона «Дом»)» — the name in the app of the card (``sub.title``, CONTRACT §10
    п. 1: from the user up), where it comes from; none set — no line (the app shows «goKaskad K-3 · <имя>»)."""
    t = sub.get("title") if isinstance(sub, dict) and isinstance(sub.get("title"), dict) else {}
    if not isinstance(t.get("value"), str) or not t["value"]:
        return []
    grp = next((x for x in _from(t) if x.get("level") == "ugroup"), None)
    if t.get("src") == "tpl":
        src = tr("gw_cfgcli.src.tpl", name=_name(t.get("tpl"))) + (
            tr("gw_cfgcli.src.via_group", name=_name(grp)) if grp and level != "ugroup" else "")
    elif t.get("src") == "own":
        src = tr("gw_cfgcli.plan.src_own")
    else:
        src = tr("gw_cfgcli.src.default")
    return [tr("gw_cfgcli.cfg.title", title=t["value"], src=src)]


def parse_target(text):
    """(level, ref) of ``user:<u-…|name>``, ``device:<d-…|login|name>``, ``ugroup:<ug-…|name>``; a bare id names its
    level by its prefix. Else — a usage error with an example."""
    text = str(text or "")
    level, sep, ref = text.partition(":")
    if sep and level in cfg.LEVELS and ref:
        return level, ref
    for pre, lv in LEVEL_PREFIX:
        if text.startswith(pre) and (ugroups.ID.match(text) if lv == "ugroup" else len(text) == len(pre) + 8):
            return lv, text
    raise errors.KaskadError(tr("gw_cfgcli.cfg.bad_target", ref=text), code=errors.USAGE)


def find_target(st, level, ref):
    if level == "ugroup":
        return find_ugroup(st, ref)
    return model.get_user(st, ref) if level == "user" else model.get_device(st, ref)


def cmd_cfg_show(args):
    st = state.load()
    level, ref = parse_target(args.target)
    obj = find_target(st, level, ref)
    doc = cfg.show(st, level, obj)
    if level == "device":
        owner = model.find_user(st, obj.get("user")) or {}
        head = tr("gw_cfgcli.cfg.head_device", name=doc["name"] or doc["id"], id=doc["id"],
                  user=owner.get("name") or obj.get("user") or "—")
    else:
        head = tr("gw_cfgcli.cfg.head_" + level, name=doc["name"] or doc["id"], id=doc["id"])
    emit(args, dict(doc, ok=True), [head] + cfg_lines(st, level, doc))
    return errors.OK


# ── «Что изменится» and the refusals of a write (CONTRACT §3, §4) ─────────

SHOWN = 10                                          # rows of one list of «Что изменится»; the rest — «и ещё N»


def _who(x):
    """«Телефон» (Аня) of a row of ``changes`` / ``data.direct`` — names are data, printed as they are."""
    d = x.get("device") if isinstance(x, dict) and isinstance(x.get("device"), dict) else {}
    u = x.get("user") if isinstance(x, dict) and isinstance(x.get("user"), dict) else {}
    return tr("gw_cfgcli.chg.who", device=_name(d) or "—", user=_name(u) or "—")


def _route_of(x, st=None):
    from .cli import _route_text
    r = {"via": x.get("via"), "fail": x.get("fail")} if isinstance(x, dict) and x.get("via") else None
    return _route_text(r, "gw_cfgcli.tpl.route_none", st)


def _rows(head_key, rows, line, case="nom"):
    """A head «Путь сменится у N устройств:» (``case`` gen) / «Пойдут мимо выходов (N устройств):» (nom) and at most
    ``SHOWN`` rows ``line(row)``, then «и ещё N»."""
    rows = [x for x in rows or () if isinstance(x, dict)]
    if not rows:
        return []
    out = [tr(head_key, count=trn("gw_cfgcli.chg.devices_" + case, len(rows)))]
    out += ["  " + line(x) for x in rows[:SHOWN]]
    if len(rows) > SHOWN:
        out.append("  " + tr("gw_cfgcli.chg.more", n="%d" % (len(rows) - SHOWN)))
    return out


def direct_lines(direct, st=None):
    """The devices of ``data.direct`` / ``changes.direct``: «Мимо выходов пойдут N устройств:» and «Телефон» (Аня) —
    напрямую."""
    return _rows("gw_cfgcli.chg.direct", direct, lambda x: tr("gw_cfgcli.chg.direct_row", who=_who(x),
                                                                    route=_route_of(x, st)))


def users_lines(users):
    """The users of ``changes.direct_users`` / ``data.direct_users`` — no device of theirs listed, their next devices go
    past the exits: «Новые устройства пойдут мимо выходов у пользователей (N):» and «Петя» (names are data)."""
    users = [u for u in users or () if isinstance(u, dict)]
    if not users:
        return []
    out = [tr("gw_cfgcli.chg.direct_users", n="%d" % len(users))]
    out += ["  " + tr("gw_cfgcli.chg.user_row", name=_name(u) or "—") for u in users[:SHOWN]]
    if len(users) > SHOWN:
        out.append("  " + tr("gw_cfgcli.chg.more", n="%d" % (len(users) - SHOWN)))
    return out


def _path_change(x, st):
    """«Куда: pool → direct; профиль: …» of a row of ``changes.path`` — only what changed (the CHOSEN profile, §4)."""
    b = x.get("before") if isinstance(x.get("before"), dict) else {}
    a = x.get("after") if isinstance(x.get("after"), dict) else {}
    parts = []
    if (b.get("via"), b.get("fail")) != (a.get("via"), a.get("fail")):
        parts.append(tr("gw_cfgcli.chg.route", before=_route_of(b, st), after=_route_of(a, st)))
    if (b.get("rules"), b.get("ru_via")) != (a.get("rules"), a.get("ru_via")):
        parts.append(tr("gw_cfgcli.chg.profile", before=profile_text(st, b.get("rules"), b.get("ru_via")),
                        after=profile_text(st, a.get("rules"), a.get("ru_via"))))
    return tr("gw_cfgcli.chg.path_row", who=_who(x), what="; ".join(parts) or "—")


def changes_lines(ch, st=None):
    """«Что изменится» of a write (CONTRACT §4): path, past the exits, to the block by a broken link, subscription,
    access to protocols — a missing key is an empty list; nothing — «Ничего не изменится.»."""
    ch = ch if isinstance(ch, dict) else {}
    out = _rows("gw_cfgcli.chg.path", ch.get("path"), lambda x: _path_change(x, st), "gen")
    out += direct_lines(ch.get("direct"), st)
    out += users_lines(ch.get("direct_users"))
    out += _rows("gw_cfgcli.chg.block", ch.get("block"), lambda x: tr(
        "gw_cfgcli.chg.block_row", who=_who(x), field=tr("gw_cfgcli.chg.field_" + ("ru" if x.get("field") == "ru"
                                                                                     else "route")),
        src=str(x.get("src") or "—")))
    out += _rows("gw_cfgcli.chg.sub", ch.get("sub"), _who, "gen")
    out += _rows("gw_cfgcli.chg.grant", ch.get("grant"), lambda x: tr(
        "gw_cfgcli.chg.grant_row", who=_who(x), kinds=", ".join(str(k) for k in x.get("kinds") or ()) or "—"))
    return out or [tr("gw_cfgcli.chg.none")]


def direct_gated(fn, *a, **kw):
    """A refusal «мимо выходов» (409 ``direct_ok``, CONTRACT §3 п. 2, §10 п. 6) said with its devices and the flag of
    the command line (REV-3316-v2: the words of the core say «подтвердите», the CLI names ``--direct-ok``); the data
    stay (``--json``: ``data.need``, ``data.direct``)."""
    try:
        return fn(*a, **kw)
    except errors.KaskadError as e:
        data = getattr(e, "data", None)
        if not isinstance(data, dict) or data.get("need") != "direct_ok":
            raise
        lines = [str(e)] + direct_lines(data.get("direct")) + users_lines(data.get("direct_users")) + \
            [tr("gw_cfgcli.direct_retry")]
        raise errors.KaskadError("\n".join(lines), code=e.code, data=data) from None


def _need_yes(args, plan, data):
    """No ``--yes``: «Что изменится» on stdout, «Чтобы записать, повторите с --yes.» (and «--direct-ok» when the plan
    sends devices past the exits and it is not there) — code CONFLICT, nothing written (no question y/n). ``--json``:
    one document — the refusal with ``data.need = "yes"`` and the plan's data."""
    if not getattr(args, "json", False):
        emit(args, None, plan)
    text = tr("gw_cfgcli.need_yes")
    # the devices past the exits, or the users whose next devices go so (``direct_users``: none of theirs listed —
    # REV-merge-16-into-17 З2: the plan said «Ничего не изменится», then the write asked for --direct-ok)
    past = lambda ch: bool((ch or {}).get("direct") or (ch or {}).get("direct_users"))     # noqa: E731
    if (past(data.get("changes")) or any(past(x.get("changes")) for x in data.get("items") or ())) and \
            not getattr(args, "direct_ok", False):
        text += " " + tr("gw_cfgcli.need_yes_direct")
    raise errors.ConflictError(text, data=dict(data, need="yes"))


def _write_flags(p, rf=False):
    p.add_argument("--dry", action="store_true", help=tr("gw_cfgcli.help.dry"))
    p.add_argument("--yes", action="store_true", help=tr("gw_cfgcli.help.yes"))
    p.add_argument("--ver", default=None, help=tr("gw_cfgcli.help.ver"))
    if rf:
        from ..rules import cli as rcli
        rcli._rf_flags(p)                           # --confirm-not-rf, --orgs, --via (as rules default)
        p.add_argument("--direct-ok", dest="direct_ok", action="store_true", help=tr("gw_cfgcli.help.direct_ok"))
    return p


# ── «Выдать» и «Отвязать» (CONTRACT §7.1, §6.3, §10) ───────────────────────

_ID = {"user": re.compile(r"u-[0-9a-f]{8}"), "device": re.compile(r"d-[0-9a-f]{8}"), "ugroup": ugroups.ID}
_SPLIT = re.compile(r",(?=(?:user|device|ugroup):|(?:u|d)-[0-9a-f]{8}(?:,|$)|ug-[0-9a-f]{6}(?:,|$))")


def _flat(values):
    """``--to a b --to c`` (argparse: append of lists) -> [a, b, c]."""
    for v in values or ():
        if isinstance(v, (list, tuple)):
            for x in v:
                yield x
        else:
            yield v


def issue_targets(st, values):
    """``--to`` -> ["user:u-…", "device:d-…", "ugroup:ug-…"]: each value is ``parse_target`` (a name, a login or an
    id; several in one value — a comma before the next «уровень:» or id: a name may hold a comma, MCP joins ids so),
    resolved to its id here (a group by its name too) — the core then takes ids only. None — USAGE."""
    out = []
    for v in _flat(values):
        for piece in _SPLIT.split(str(v)):
            if not piece.strip():
                continue
            level, ref = parse_target(piece.strip())
            if _ID[level].fullmatch(ref):           # an id goes as it is: the core checks it (404 gone) — O(n) for MCP
                out.append("%s:%s" % (level, ref))
            else:
                out.append("%s:%s" % (level, find_target(st, level, ref)["id"]))
    if not out:
        raise errors.KaskadError(tr("gw_cfgcli.cfg.bad_target", ref=""), code=errors.USAGE)
    if len(out) > cfg.MAX_TARGETS:
        raise errors.KaskadError(tr("gw_cfg.targets"), code=errors.USAGE)
    return out


def _grant(values):
    return [k.strip() for v in _flat(values) for k in str(v).split(",") if k.strip()]


def _issue_head(res, t):
    """«Будет создана копия «Всё через выходы (копия)»» of a built-in one (the copy to be, CONTRACT §10 п. 3)."""
    tpl = res.get("template") if isinstance(res.get("template"), dict) else {}
    if res.get("copy"):
        return [tr("gw_cfgcli.issue.copy" if res.get("dry") else "gw_cfgcli.issue.copied",
                   name=tpl.get("name") or t["name"], src=t["name"])]
    return []


def cmd_template_issue(args):
    from .cli import _r, _warnings
    from ..rules import cli as rcli
    from . import ops
    st = state.load()
    t, _builtin = find_template(st, args.template)
    targets = issue_targets(st, args.to)
    grant = _grant(args.grant)

    def call(**kw):
        return ops.template_issue(_r(), t["id"], targets, grant=grant, **kw)
    n = trn("gw_cfgcli.issue.targets", len(targets))
    dry = call(dry=True) if args.dry or not args.yes or not args.ver else None
    if dry is not None:
        plan = [tr("gw_cfgcli.issue.plan", name=t["name"], id=t["id"], count=n)] + _issue_head(dry, t) + \
            changes_lines(dry.get("changes"), st)
        if args.dry:
            emit(args, dry, plan + [tr("gw_cfgcli.ver_is", ver=str(dry.get("ver")))])
            return errors.OK
        if not args.yes:
            _need_yes(args, plan, {"ver": dry.get("ver"), "copy": dry.get("copy"), "template": dry.get("template"),
                             "changes": dry.get("changes")})
    res = direct_gated(rcli._gated, call, want_ver=args.ver or dry["ver"], rf=rcli._rf(args), direct_ok=args.direct_ok)
    _warnings(res)
    tpl = res.get("template") or {}
    emit(args, res, [tr("gw_cfgcli.issue.done", name=tpl.get("name") or t["name"], id=tpl.get("id") or t["id"],
                        count=n)] + _issue_head(res, t) + changes_lines(res.get("changes"), st))
    return errors.OK


def _unlink_item(res, section):
    out = dict((k, v) for k, v in res.items() if k not in ("ok", "apply", "level", "id"))
    out["section"] = section
    return out


def cmd_template_unlink(args):
    """«Отвязать» one section (``--section``) or every section linked at the level: each — its dry run (``ver`` of the
    level and the section), then the write with that ``ver`` (a user's ``path`` and ``sub`` have their own ``ver``;
    a group's ``ver`` is of both, but a group and a device unlink only ``path`` now — ``sub`` there is of a later
    version). JSON: {ok, level, id, name, items: [{section, ver, changes, <section>?}]} — the answers of the core
    (``dry`` — {ok, dry, …, items: [{section, dry, ver, changes}]}). A section linked yet of a later version (``sub``
    of a group or a device) is said and goes into ``items`` as {section, skipped: "later", tpl}; only such — a refusal
    with its words, not «ничего не связано» (REV-3316-v3-xui З-2)."""
    from .cli import _r, _warnings
    from . import ops, policy_ops
    if args.ver and not args.section:
        raise errors.KaskadError(tr("gw_cfgcli.unlink.ver_needs_section"), code=errors.USAGE)
    st = state.load()
    level, ref = parse_target(args.target)
    obj = find_target(st, level, ref)
    oid, name = obj["id"], str(obj.get("name") or obj["id"])
    plans, later = [], []
    for sec in [args.section] if args.section else list(cfg.SECTIONS):
        if args.ver and args.yes and not args.dry:
            plans.append((sec, None))
            continue
        try:
            plans.append((sec, ops.template_unlink(_r(), level, oid, sec, dry=True)))
        except policy_ops.Refused as e:          # 400 section: only the asked section refuses
            if args.section or e.key != "field" or (e.data or {}).get("field") != "section":
                raise
            tpl = cfg.link_ref(st, obj, sec)    # linked, yet refused — «в следующих выпусках» (Сн7), not «не связан»
            if tpl is not None:
                later.append({"section": sec, "skipped": "later", "tpl": tpl})
    if not plans:
        if later:
            raise errors.KaskadError(tr("gw_cfgcli.unlink.only_later", name=name, tpl=later[0]["tpl"]["name"]),
                                     code=errors.USAGE, data={"field": "section", "items": later})
        raise errors.KaskadError(tr("gw_cfgcli.unlink.nothing", name=name), code=errors.USAGE,
                                 data={"field": "section"})
    head = tr("gw_cfgcli.unlink.head_" + level, name=name, id=oid)
    later_lines = [tr("gw_cfgcli.unlink.later_" + x["section"], tpl=x["tpl"]["name"]) for x in later]
    if args.dry or not args.yes:
        plan = [head]
        for sec, d in plans:
            plan.append(tr("gw_cfgcli.unlink.plan_" + sec))
            plan += ["  " + x for x in changes_lines(d.get("changes"), st)]
        doc = {"level": level, "id": oid, "name": name,
               "items": [_unlink_item(d, sec) for sec, d in plans] + later}
        if args.dry:
            emit(args, dict(doc, ok=True, dry=True), plan + later_lines)
            return errors.OK
        _need_yes(args, plan + later_lines, doc)
    items, lines, res = [], [head], {}
    for sec, d in plans:
        res = ops.template_unlink(_r(), level, oid, sec, want_ver=args.ver or d["ver"])
        _warnings(res)
        items.append(_unlink_item(res, sec))
        lines.append(tr("gw_cfgcli.unlink.done_" + sec))
        lines += ["  " + x for x in changes_lines(res.get("changes"), st)]
    emit(args, {"ok": True, "level": level, "id": oid, "name": name, "items": items + later,
                "apply": res.get("apply")}, lines + later_lines)
    return errors.OK


# ── «Рецепт подписки» (3.3.7.17 Ш5, SPEC-R4 §5.3) ──────────────────────────

_ROW = re.compile(r"([a-z0-9]{1,16})(?:@([a-z0-9:]{1,16}))?")      # «vless@n:2», «awg3»: the core checks the tokens
_SUB_TARGET = re.compile(r"(?:(user|template):(.+)|(u-[0-9a-f]{8})|(t-[0-9a-f]{6}))")


def sub_rows(text):
    """``vless@n:2,awg3`` -> [{"kind": "vless", "addr": "n:2"}, {"kind": "awg3", "addr": "main"}] — the shape only
    (a kind of lower-case letters and digits, ``@`` and an address token); what the kind and the address mean —
    ``subrecipe.validate`` of the core (row by row, 400 ``field``). An empty or broken list — a usage error."""
    out = []
    for part in str(text or "").split(","):
        m = _ROW.fullmatch(part.strip())
        if not m:
            raise errors.KaskadError(tr("gw_cli.sub.bad_row", row=part.strip()[:40]), code=errors.USAGE)
        out.append({"kind": m.group(1), "addr": m.group(2) or subrecipe.ADDR_MAIN})
    return out


def _sub_target(st, text):
    """("user", user) | ("template", template) of ``user:<u-…|name>``, ``template:<t-…>``, a bare ``u-…`` / ``t-…``.
    A built-in template is not changed (its copy is: «Выдать» or the panel); a group and a device have no recipe of
    their own (Сн7) — a usage error with the words."""
    m = _SUB_TARGET.fullmatch(str(text or ""))
    if not m:
        raise errors.KaskadError(tr("gw_cli.sub.bad_target", ref=str(text)[:64]), code=errors.USAGE)
    level, ref = (m.group(1), m.group(2)) if m.group(1) else (("user", m.group(3)) if m.group(3) else
                                                              ("template", m.group(4)))
    if level == "user":
        return level, model.get_user(st, ref)
    t, builtin = find_template(st, ref)
    if builtin:
        raise errors.KaskadError(tr("gw_cli.sub.builtin", name=t["name"]), code=errors.USAGE)
    return level, t


def cmd_cfg_sub(args):
    """``gw cfg sub <user|template>:<id> --rows vless@n:2,awg3 [--title Т] | --inherit [--dry]`` — the recipe of the
    subscription of a user (``ops.cfg_set`` section ``sub``) or of a template (``ops.template_put``, its path stays):
    the whole recipe, as «Сохранить» of the panel (no ``--title`` — no title); ``--inherit`` — a user «как выше», a
    template without a recipe. The ``ver`` — of the dry run of the same call; ``--dry`` — «Что изменится» only."""
    from .cli import _r, _warnings
    from . import ops
    # ``--title`` with ``--inherit`` — refused, not lost in silence (REV-3317-Sh5 придирка 3)
    if bool(args.rows) == bool(args.inherit) or (args.inherit and args.title is not None):
        raise errors.KaskadError(tr("gw_cli.sub.rows_or_inherit"), code=errors.USAGE)
    st = state.load()
    level, obj = _sub_target(st, args.target)
    name = str(obj.get("name") or obj["id"])
    recipe = None
    if args.rows:
        recipe = {"v": subrecipe.V, "rows": sub_rows(args.rows)}
        if args.title:
            recipe["title"] = args.title
    if level == "user":
        kw = {"inherit": True} if recipe is None else {"value": recipe}

        def call(**more):
            return ops.cfg_set(_r(), "user", obj["id"], "sub", **dict(kw, **more))
    else:
        keep = dict((k, v) for k, v in (obj.get("sections") or {}).items() if k != "sub")
        doc = {"sections": dict(keep, **({"sub": recipe} if recipe is not None else {}))}

        def call(**more):
            return ops.template_put(_r(), obj["id"], doc, **more)
    d = call(dry=True)
    head = tr("gw_cli.sub.head_" + level, name=name, id=obj["id"])
    if args.dry:
        emit(args, dict(d, ok=True), [head, tr("gw_cli.addr.dry_head")] + ["  " + x for x in
                                                                          changes_lines(d.get("changes"), st)])
        return errors.OK
    res = call(want_ver=d.get("ver"))
    _warnings(res)
    out = dict((k, v) for k, v in res.items() if k not in ("apply", "template"))
    emit(args, dict(out, ok=True, level=level, id=obj["id"]),
         [head, tr("gw_cli.sub.done_inherit_" + level if recipe is None else "gw_cli.sub.done")] +
         ["  " + x for x in changes_lines(res.get("changes"), st)])
    return errors.OK


# ── parser ─────────────────────────────────────────────────────────────────

def register(sub):
    """``gw ugroup``, ``gw template`` and ``gw cfg`` into the parser of ``gw`` (``sub``: its subparsers)."""
    pg = sub.add_parser("ugroup", help=tr("gw_cfgcli.help.ugroup"))
    gsub = pg.add_subparsers(dest="ugroup_cmd", metavar=tr("cli.metavar_command"))
    gsub.required = True
    add_json_flag(gsub.add_parser("list", help=tr("gw_cfgcli.help.ugroup_list"))).set_defaults(func=cmd_ugroup_list)
    p1 = add_json_flag(gsub.add_parser("show", help=tr("gw_cfgcli.help.ugroup_show")))
    p1.add_argument("group", help=tr("gw_cfgcli.help.ugroup_ref"))
    p1.set_defaults(func=cmd_ugroup_show)
    pt = sub.add_parser("template", help=tr("gw_cfgcli.help.template"))
    tsub = pt.add_subparsers(dest="template_cmd", metavar=tr("cli.metavar_command"))
    tsub.required = True
    add_json_flag(tsub.add_parser("list", help=tr("gw_cfgcli.help.template_list"))).set_defaults(
        func=cmd_template_list)
    p1 = add_json_flag(tsub.add_parser("show", help=tr("gw_cfgcli.help.template_show")))
    p1.add_argument("template", help=tr("gw_cfgcli.help.template_ref"))
    p1.set_defaults(func=cmd_template_show)
    p1 = _write_flags(add_json_flag(tsub.add_parser("issue", help=tr("gw_cfgcli.help.template_issue"))), rf=True)
    p1.add_argument("template", help=tr("gw_cfgcli.help.template_ref"))
    p1.add_argument("--to", nargs="+", action="append", required=True, metavar="LEVEL:REF",
                    help=tr("gw_cfgcli.help.issue_to"))
    p1.add_argument("--grant", nargs="+", action="append", metavar="KIND", help=tr("gw_cfgcli.help.issue_grant"))
    p1.set_defaults(func=cmd_template_issue)
    p1 = _write_flags(add_json_flag(tsub.add_parser("unlink", help=tr("gw_cfgcli.help.template_unlink"))))
    p1.add_argument("target", help=tr("gw_cfgcli.help.cfg_target"))
    p1.add_argument("--section", choices=cfg.SECTIONS, default=None, help=tr("gw_cfgcli.help.unlink_section"))
    p1.set_defaults(func=cmd_template_unlink)
    pc = sub.add_parser("cfg", help=tr("gw_cfgcli.help.cfg"))
    csub = pc.add_subparsers(dest="cfg_cmd", metavar=tr("cli.metavar_command"))
    csub.required = True
    p1 = add_json_flag(csub.add_parser("show", help=tr("gw_cfgcli.help.cfg_show")))
    p1.add_argument("target", help=tr("gw_cfgcli.help.cfg_target"))
    p1.set_defaults(func=cmd_cfg_show)
    p1 = add_json_flag(csub.add_parser("sub", help=tr("gw_cli.help.cfg_sub")))
    p1.add_argument("target", metavar="user:ID|template:ID", help=tr("gw_cli.help.cfg_sub_target"))
    p1.add_argument("--rows", default=None, metavar="KIND[@ADDR],…", help=tr("gw_cli.help.cfg_sub_rows"))
    p1.add_argument("--title", default=None, help=tr("gw_cli.help.cfg_sub_title"))
    p1.add_argument("--inherit", action="store_true", help=tr("gw_cli.help.cfg_sub_inherit"))
    p1.add_argument("--dry", action="store_true", help=tr("gw_cfgcli.help.dry"))
    p1.set_defaults(func=cmd_cfg_sub)
