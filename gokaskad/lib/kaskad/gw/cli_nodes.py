"""``kaskadctl gw exit-node …`` — exit nodes (SPEC-exit-node-install-key-2026-11-10 §7.2 п. 7):

    gw exit-node add [HOST] [--port 22] [--auth password|key] [--password-stdin] [--fingerprint SHA256:…]
                     [--product goamnezia|govless|both] [--ga-mode lite|lite_site|pro]
                     [--ga-profile awg3:3.1:443[:default]]… [--ga-dns IP[,IP]] [--gv-mode pro|lite]
                     [--gv-transport tcp|xhttp|grpc] [--gv-fp safari] [--gv-panel-port N] [--gv-sub-port N]
                     [--gv-sni auto|DOMAIN] [--domain D] [--site random|ID] [--family 4|6|46] [--addr4 IP]
                     [--addr6 IP|none] [--shield on|off|scan|vk] [--allow NET]… [--ref main|dev|test] [--group G]
                     [--accept-terms] [--take] [--retake] [--yes] [--no-wait] [--json]
    gw exit-node list [--json] | show NODE [--json] | retry NODE [--no-wait] [--json]
    gw exit-node del NODE [--keep-exits | --purge] [--yes] [--no-wait] [--json]
    gw exit-node exit-add NODE [--product goamnezia|govless] [--addr IP] [--profile awg3|awg2|awg1] [--json]
    gw exit-node exit-del NODE [EXIT] [--local] [--yes] [--json]
    gw exit-node rename NODE NAME [--json]   NODE-W5: the name of the node (≤ 40; "" — the address is shown again)
    gw exit-node tag NODE --set A,B [--json]  its tags (≤ 5 of ≤ 20, comma-separated; --set "" — none)
    gw exit-node run IID                      (the service kaskad-exit-node@<iid>; not for people)
    gw exit-node web-session                  (the add session of the panel's window, gw/nodes/web.py; not for people)

Questions are numbered choices («1) Да  2) Нет  Выбор [1]:»); the root password is read hidden from the terminal or,
with --password-stdin, as one line of stdin — never an argument, never a journal. A question without a terminal and
without its flag — a refusal with the flag to give. The entries of panels are printed once, on the terminal only
(never in --json). NODE — n-xxxxxxxx, its number in ``list`` or its address; EXIT — the name of an exit of the node,
its pool id or its number in ``show``. ``--take`` — the product is on the node already: take its exits (U2, Н-65);
``--retake`` — the node is connected to another Kaskad (or holds what one left): take it over (NODE-RETAKE);
``del`` asks «Убрать из Kaskad» / «…выходы оставить ключами» / «Удалить всё с ноды» and names the people routed through
the exits of the node (Н-66). Without --ref the branch of goInstaller
and the products follows the update branch of this node (KASKAD_BRANCH: main written → main, else — test, dev,
any other or none — test; flow.default_ref)."""

import argparse
import getpass
import sys
import time

from .. import errors, i18n
from ..cli import add_json_flag, emit
from ..errors import KaskadError, USAGE
from ..i18n import tr
from .nodes import flow, kik, result, store


def _r():
    from .cli import _r as runner
    return runner()


def _tty():
    try:
        return sys.stdin.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


def _no_terminal(question, flag):
    if flag:
        return KaskadError(tr("gw_nodes.err.need_flag_named", question=question, flag=flag), code=USAGE)
    return KaskadError(tr("gw_nodes.err.need_flag", question=question), code=USAGE)


class CliUi(flow.Ui):
    def __init__(self, args):
        self.args = args
        self.json = getattr(args, "json", False)

    def say(self, line):
        sys.stderr.write(line + "\n")
        sys.stderr.flush()

    def choose(self, question, options, default=1, flag=None):
        if not _tty():
            raise _no_terminal(question, flag)
        sys.stderr.write(question + "\n")
        for i, o in enumerate(options, 1):
            sys.stderr.write(" %d) %s\n" % (i, o))
        while True:
            sys.stderr.write(tr("gw_nodes.ui.choice", d=default))
            sys.stderr.flush()
            ans = sys.stdin.readline()
            if not ans:
                raise KaskadError(tr("gw_nodes.ui.cancelled"), code=USAGE)
            ans = ans.strip()
            if ans == "":
                return default
            if ans.isdigit() and 1 <= int(ans) <= len(options):
                return int(ans)
            sys.stderr.write(tr("gw_nodes.ui.bad_choice", n=len(options)) + "\n")

    def ask(self, question, flag=None):
        if not _tty():
            raise _no_terminal(question, flag)
        sys.stderr.write(question)
        sys.stderr.flush()
        return (sys.stdin.readline() or "").strip()

    def password(self, prompt):
        if getattr(self.args, "password_stdin", False):
            line = sys.stdin.readline()
            pw = line.rstrip("\r\n")
            if not pw:
                raise KaskadError(tr("gw_nodes.err.no_password"), code=USAGE)
            return pw
        if not _tty():
            raise KaskadError(tr("gw_nodes.err.need_flag", question=prompt), code=USAGE)
        pw = getpass.getpass(prompt + " ")
        if not pw:
            raise KaskadError(tr("gw_nodes.err.no_password"), code=USAGE)
        return pw

    def show_secret(self, lines):
        """Printed to the terminal only (stderr — never the JSON answer of stdout)."""
        for line in lines:
            sys.stderr.write("  " + line + "\n")
        sys.stderr.flush()


def _profile(text):
    parts = (text or "").split(":")
    if len(parts) not in (3, 4) or not parts[2].isdigit():
        raise KaskadError(tr("gw_nodes.err.bad_profile", value=result.clean(text, 40)), code=USAGE)
    return {"profile": parts[0], "line": parts[1], "port": int(parts[2]),
            "preset": parts[3] if len(parts) == 4 else ("router" if parts[0] == "awg1" else "default")}


def _ask_domain(ui, ga_dom, gv_dom, ga_mode, gv_mode, tries=3):
    """A mode that needs a domain and no --domain: the domain is asked; an empty answer (Enter) is a choice, not a
    domain=None that fails only after SSH (E_KEY_COMBINATION): «1) Ввести домен 2) <the same products without a
    domain>». Empty ``tries`` times — a usage error before anything is touched. -> (domain, ga_mode, gv_mode)."""
    alt = "gw_nodes.ui.no_domain_both" if ga_dom and gv_dom else (
        "gw_nodes.ui.no_domain_gv" if gv_dom else "gw_nodes.ui.no_domain_ga")
    for _ in range(tries):
        domain = ui.ask(tr("gw_nodes.ui.domain_q"), flag="--domain")
        if domain:
            return domain, ga_mode, gv_mode
        if ui.choose(tr("gw_nodes.ui.no_domain_q"), [tr("gw_nodes.ui.no_domain_enter"), tr(alt)],
                     default=1, flag="--domain") == 2:
            return None, "lite" if ga_dom else ga_mode, "lite" if gv_dom else gv_mode
    raise KaskadError(tr("gw_nodes.err.gv_domain" if gv_dom else "gw_nodes.err.ga_domain"), code=USAGE)


def _opts(args, ui):
    """The options of ``add`` -> ``opts`` of flow.add; what is missing and a terminal is here — asked."""
    from . import cli_policy
    cli_policy.resolve_groups(args, "group")              # U-20: the group of its exits — the id or the name
    host = args.host
    if not host:
        host = ui.ask(tr("gw_nodes.ui.host_q"))
    if not flow.host_ok(host or ""):
        raise KaskadError(tr("gw_nodes.err.bad_host"), code=USAGE)
    prod = args.product
    if prod is None:
        # owner 14.11: both products are the answer by Enter — as the window of the panel and the wizard («Kaskad сам
        # поставит goAmnezia pro и goVLESS»). Without a terminal — goAmnezia pro as before: goVLESS needs its mode
        # said (--domain or --gv-mode lite), a scripted call is not to fail on a question it never heard
        prod = ("goamnezia", "govless", "both")[ui.choose(tr("gw_nodes.ui.product_q"), [
            tr("gw_nodes.ui.product_ga"), tr("gw_nodes.ui.product_gv"), tr("gw_nodes.ui.product_both")],
            default=3, flag="--product") - 1] \
            if _tty() else "goamnezia"
    products = ["goamnezia", "govless"] if prod == "both" else [prod]
    ga_mode, gv_mode, domain = args.ga_mode, args.gv_mode, args.domain
    if "goamnezia" in products and ga_mode is None and _tty() and "govless" not in products:
        ga_mode = ("lite", "lite_site", "pro")[ui.choose(tr("gw_nodes.ui.ga_mode_q"), [
            tr("gw_nodes.ui.ga_lite"), tr("gw_nodes.ui.ga_lite_site"), tr("gw_nodes.ui.ga_pro")], flag="--ga-mode") - 1]
    if "govless" in products and gv_mode is None:
        if domain:
            gv_mode = "pro"
        elif _tty():
            gv_mode = ("pro", "lite")[ui.choose(tr("gw_nodes.ui.gv_mode_q"), [
                tr("gw_nodes.ui.gv_pro"), tr("gw_nodes.ui.gv_lite")], flag="--gv-mode") - 1]
        else:
            raise KaskadError(tr("gw_nodes.err.gv_domain"), code=USAGE)
    ga_dom = ga_mode in ("lite_site", "pro") and "goamnezia" in products
    gv_dom = "govless" in products and gv_mode == "pro"
    if (ga_dom or gv_dom) and not domain:
        domain, ga_mode, gv_mode = _ask_domain(ui, ga_dom, gv_dom, ga_mode, gv_mode)
    if domain and not kik.domain_ok(domain):
        raise KaskadError(tr("gw_nodes.err.bad_domain"), code=USAGE)
    auth = args.auth
    if auth is None:
        auth = "password" if args.password_stdin or not _tty() else ("password", "key")[ui.choose(
            tr("gw_nodes.ui.auth_q"), [tr("gw_nodes.ui.auth_password"), tr("gw_nodes.ui.auth_key")], flag="--auth") - 1]
    fam = {"4": [4], "6": [6], "46": [4, 6]}.get(args.family or "46")
    if fam is None:
        raise KaskadError(tr("gw_nodes.err.bad_family"), code=USAGE)
    shield = {"on": {"scan": True, "vk": True}, "off": {"scan": False, "vk": False},
              "scan": {"scan": True, "vk": False}, "vk": {"scan": False, "vk": True}}[args.shield or "on"]
    dns = None
    if args.ga_dns:
        dns = [x.strip() for x in args.ga_dns.split(",") if x.strip()]
    lang = i18n.normalize(args.lang, None) if args.lang else i18n.server_lang()
    return {"host": host, "port": args.port, "auth": auth, "fingerprint": args.fingerprint, "products": products,
            "ga_mode": ga_mode, "ga_profiles": [_profile(x) for x in args.ga_profile or []] or None, "ga_dns": dns,
            "gv_mode": gv_mode, "gv_transport": args.gv_transport, "gv_fp": args.gv_fp,
            "gv_panel_port": args.gv_panel_port, "gv_sub_port": args.gv_sub_port, "gv_sni": args.gv_sni,
            "domain": domain or None, "site": args.site, "families": fam, "addr4": args.addr4, "addr6": args.addr6,
            "ask_family": args.family is None and _tty(),        # Kaskad without IPv6 — «Только IPv4?» (flow._say_no_v6)
            "shield": shield, "allow": args.allow or [], "ref": args.ref, "group": args.group,
            "lang": lang if lang in ("ru", "en") else "ru", "accept_terms": args.accept_terms, "yes": args.yes,
            "take": bool(getattr(args, "take", False)), "retake": bool(getattr(args, "retake", False)), "by": "cli"}


STEPS = ("transfer", "start", "wait", "bind", "exits", "ack", "access")
RETRY_STATES = ("check_again", "leg_down", "exit_add_failed")        # the way on — kaskadctl gw exit-node retry <id>


def follow(iid, ui, show=True):
    """The command waits for the service, saying each step; Ctrl-C leaves it running (the person is told how to look).
    The entries of panels — printed once here (text mode). -> the task as it ended."""
    last = None
    try:
        while True:
            t = store.load_task(iid)
            if t is None:
                return None
            prog = (t.get("progress") or {}).get("step") if t["step"] == "wait" else None
            cur = (t["step"], prog)
            if cur != last:
                last = cur
                if t["step"] in STEPS:
                    ui.say(tr("gw_nodes.step.%s" % t["step"], step=prog or "…"))
            if t["step"] == "access":
                if show and not ui.json:
                    flow.show_access(iid, ui)
                    continue
                return t
            if t["step"] in ("done", "failed") or flow.halted(t):      # the halt marks: retry clears them first
                return t
            time.sleep(2)
    except KeyboardInterrupt:
        ui.say(tr("gw_nodes.ui.left_running"))
        return store.load_task(iid)


def _node_lines(n, i=None):
    head = "%s%s  %s:%s — %s" % ("%d) " % i if i else "", n["id"], n["host"], n["port"], n["text"])
    out = [head]
    if n.get("name") or n.get("tags"):                # NODE-W5: the labels of the person
        out.append("    " + "  ".join(x for x in (tr("gw_nodes.ui.name_line", name=n["name"]) if n.get("name") else "",
                                                tr("gw_nodes.ui.tags_line", tags=", ".join(n["tags"]))
                                                if n.get("tags") else "") if x))
    for p in n["products"]:
        out.append("    %s %s %s%s" % (flow._title(p["id"]), p["version"], p["mode"],
                                       (" · " + p["domain"]) if p.get("domain") else ""))
    for e in n["exits"]:
        out.append("    " + tr("gw_nodes.ui.exit_line", name=e["name"], id=e.get("id") or "—")
                   + ("  " + e["addr"] if e.get("addr") else ""))
    if n.get("reach_text"):                         # Н-64, Н-67: the exits work, the way in of Kaskad does not
        out.append("    " + tr("gw_nodes.ui.reach_line", text=n["reach_text"]))
    for x in n.get("left") or []:
        out.append("    " + tr("gw_nodes.ui.left_line", what=x))
    if n.get("kept"):                                # Н-41: W_LEFT — not an unfinished rollback, the person should know
        out.append("    " + tr("gw_nodes.ui.kept_line", what=", ".join(n["kept"])))
    if n.get("state") in RETRY_STATES or n.get("code") == "E_LEGS_SOME":              # (stuck — the way back is said by show: gw_nodes.ui.rollback_left)
        out.append("    " + tr("gw_nodes.ui.retry_hint", node=n["id"]))
    return out


def cmd_add(args):
    ui = CliUi(args)
    opts = _opts(args, ui)
    if args.password_stdin:
        opts["password"] = ui.password("")
    res = flow.add(opts, ui, runner=None if args.foreground else _r(), follow=False)
    t = store.load_task(res["iid"])
    if res.get("taken"):                             # U2: nothing installed — the exits are in the pool already
        pass
    elif args.foreground:                              # in this process (no service): the entry — here or never
        t = flow.run(res["iid"], stop="access")
        if t is not None and t["step"] == "access":
            if not ui.json and _tty():
                flow.show_access(res["iid"], ui)
            else:
                store.update_task(res["iid"], access_until=0)
            t = flow.run(res["iid"])
    elif not args.no_wait:
        t = follow(res["iid"], ui)
    doc = store.load()
    n = flow.public(store.must(doc, res["node"]))
    n["access"] = "pending" if t and t.get("step") == "access" else (
        "lost" if t and t.get("access_lost") else None)
    lines = _node_lines(n)
    if n["access"] == "pending":
        lines.append(tr("gw_nodes.ui.access_pending", node=n["id"]))
    elif n["access"] == "lost":
        lines.append(tr("gw_nodes.ui.access_lost"))
    emit(args, {"ok": n["state"] in ("ready", "transfer", "installing", "binding", "legs"), "node": n}, lines)
    return errors.OK if n["state"] not in ("failed", "refused", "stuck") else errors.ERROR


def cmd_list(args):
    doc = store.load()
    snap = flow.health_snapshot() if doc["nodes"] else None
    rows = [flow.public(n, snap) for n in doc["nodes"]]
    lines = []
    for i, n in enumerate(rows, 1):
        lines += _node_lines(n, i)
    emit(args, {"ok": True, "nodes": rows}, lines or [tr("gw_nodes.ui.none")])
    return errors.OK


def cmd_show(args):
    ui = CliUi(args)
    doc = store.load()
    n = store.must(doc, args.node)
    t = store.load_task(n["iid"]) if store.IID.match(n.get("iid") or "") else None
    if t is not None and t["step"] == "access" and not args.json and _tty():
        flow.show_access(t["iid"], ui)
        t = store.load_task(t["iid"])
    pub = flow.public(store.must(store.load(), n["id"]))
    pub["step"] = t["step"] if t else None
    pub["access"] = "pending" if t and t["step"] == "access" else ("lost" if t and t.get("access_lost") else None)
    lines = _node_lines(pub)
    lines.append(tr("gw_nodes.ui.fp", fp=pub["fp"] or "—", type=pub.get("key_type") or "ssh"))
    if pub["access"] == "pending":
        lines.append(tr("gw_nodes.ui.access_pending", node=pub["id"]))
    elif pub["access"] == "lost":
        lines.append(tr("gw_nodes.ui.access_lost"))
    if n.get("state") == "stuck" and n.get("code") == "E_ROLLBACK_FAILED":
        lines.append(tr("gw_nodes.ui.rollback_left", node=n["id"]))  # the way in stays: the rollback is repeated
    elif n.get("state") == "stuck":
        lines.append(tr("gw_nodes.manual"))
    emit(args, {"ok": True, "node": pub}, lines)
    return errors.OK


def cmd_retry(args):
    """«Проверить снова» — like ``add``: waits for the service and says its steps; ``--no-wait`` — the service goes on
    alone (rc 0, ``show`` says the end). rc 0 — the node works (or the check runs), 1 — it still needs the person."""
    n = flow.retry(args.node, runner=_r())
    t = store.load_task(n["iid"]) if store.IID.match(n.get("iid") or "") else None
    started = t is not None and t["step"] not in ("done", "failed")
    if started and not args.no_wait:
        t = follow(t["iid"], CliUi(args))
    m = store.get(store.load(), n["id"])
    if m is None:                                 # «Удалить всё с ноды» repeated to its end: the node is gone
        note = store.purged(n["id"])
        emit(args, {"ok": True, "node": None, "purged": True, "kept": note["kept"] if note else []},
             [tr("gw_nodes.ui.purged", node=n["id"], n=0)] + (flow.purge_lines(note) if note else []))
        return errors.OK
    pub = flow.public(m)
    lines = _node_lines(pub)
    going = started and (args.no_wait or (t is not None and t["step"] not in ("done", "failed")
                                          and not flow.halted(t)))
    if going:
        lines.append(tr("gw_nodes.ui.retry_going", node=pub["id"]))
    ok = pub["state"] == "ready" or going
    emit(args, {"ok": ok, "node": pub, "going": bool(going)}, lines)
    return errors.OK if ok else errors.ERROR


def _del_choice(ui, n, args):
    """The question of ``del`` (U2, Н-66): the ways the node allows, the people routed through its exits named before
    the answer. -> "kaskad" | "keep" | "purge" | None (cancelled)."""
    from .nodes import manage
    pub = flow.public(n)
    ways = [("kaskad", tr("gw_nodes.ui.del_all"))]
    if pub["exits"]:
        ways.append(("keep", tr("gw_nodes.ui.del_keep")))
    if pub["installed_by_kaskad"] and pub["managed"]:
        ways.append(("purge", tr("gw_nodes.ui.del_purge")))
    ways.append((None, tr("gw_nodes.ui.cancel")))
    q = tr("gw_nodes.ui.del_q", host=n["host"], n=len(pub["exits"]))
    warn = manage.pinned_text(manage.pinned([e["id"] for e in pub["exits"] if e.get("id")]))
    if warn:
        q += "\n" + warn
    ch = ui.choose(q, [w[1] for w in ways], default=len(ways), flag="--yes")
    return ways[ch - 1][0]


def cmd_del(args):
    ui = CliUi(args)
    n = store.must(store.load(), args.node)
    if args.keep_exits and args.purge:
        raise KaskadError(tr("gw_nodes.err.purge_keep"), code=USAGE)
    if not args.yes:
        how = _del_choice(ui, n, args)
        if how is None:
            emit(args, {"ok": False, "cancelled": True}, tr("gw_nodes.ui.cancelled"))
            return errors.OK
    else:
        how = "purge" if args.purge else ("keep" if args.keep_exits else "kaskad")
    res = flow.delete(args.node, keep_exits=how == "keep", purge=how == "purge", runner=_r())
    if res.get("purging"):
        t = store.load_task(res["iid"])
        if not args.no_wait and t is not None:
            t = follow(res["iid"], ui)
        doc = store.load()
        if store.get(doc, n["id"]) is None:          # Н-78: what went and what stayed on the node, briefly
            note = store.purged(n["id"])
            lines = [tr("gw_nodes.ui.purged", node=n["id"], n=len(res["exits_removed"]))] + \
                (flow.purge_lines(note) if note else [])
            emit(args, dict(res, ok=True, purging=False, kept=note["kept"] if note else []), lines)
            return errors.OK
        pub = flow.public(store.must(doc, n["id"]))
        going = pub["state"] == "purging"
        lines = _node_lines(pub) + ([tr("gw_nodes.ui.purge_going", node=pub["id"])] if going else [])
        emit(args, dict(res, ok=going, node=pub), lines)
        return errors.OK if going else errors.ERROR
    lines = [tr("gw_nodes.ui.deleted", node=res["node"], n=len(res["exits_removed"]))]
    if res["manual"]:
        lines.append(res["manual"])
    emit(args, dict(res, ok=True), lines)
    return errors.OK


def _pick_exit(ui, n, ref):
    from .nodes import manage
    if ref:
        return manage.find_exit(n, ref)
    exits = [e for e in n.get("exits") or [] if isinstance(e, dict) and e.get("name")]
    if not exits:
        raise KaskadError(tr("gw_nodes.err.no_exits"), code=USAGE)
    pub = flow.public(n)["exits"]
    ch = ui.choose(tr("gw_nodes.ui.exit_pick_q"), [tr("gw_nodes.ui.exit_pick", name=e["name"], addr=e["addr"] or "—")
                                                   for e in pub], flag="EXIT")
    return exits[ch - 1]


def _exit_profile(ui, n, product, profile):
    """Н-92: the profile of goAmnezia pro for «Добавить выход» — asked when the node is known to have more than one on
    and none is named (``--profile``); one or none known — that one / the product's first."""
    from .nodes import manage
    known = manage.profiles_of(n)
    if profile is not None or product != "goamnezia" or len(known) < 2:
        return profile
    return known[ui.choose(tr("gw_nodes.ui.exit_profile_q"), [manage.ptitle(p) for p in known],
                           flag="--profile") - 1]


def cmd_exit_add(args):
    """«Выдать ещё выход» (U2): the product of the node and the address (from ``caps``: the public addresses of the
    node); the key of the new exit goes into the pool, never on the screen."""
    from .nodes import manage
    ui = CliUi(args)
    n = store.must(store.load(), args.node)
    prods = [p["id"] for p in n.get("products") or [] if p.get("id") in manage.KIND]
    product = args.product
    if product is None:
        if len(prods) == 1:
            product = prods[0]
        elif prods:
            product = prods[ui.choose(tr("gw_nodes.ui.exit_product_q"), [flow._title(p) for p in prods],
                                      flag="--product") - 1]
    addr, profile = args.addr, getattr(args, "profile", None)
    if addr is None:
        if not _tty():
            raise KaskadError(tr("gw_nodes.err.need_flag_named", question=tr("gw_nodes.ui.exit_addr_q"),
                                 flag="--addr"), code=USAGE)
        ui.say(tr("gw_nodes.ui.caps"))
        sess = flow.kaskad_session(n)
        try:
            c = manage.caps(sess)
        finally:
            sess.close()
        manage._refresh(n, c)
        n = store.must(store.load(), n["id"])
        profile = _exit_profile(ui, n, product, profile)
        addrs = manage.addrs_of(n)
        used = set(e.get("name") for e in n.get("exits") or [])
        opts = []
        for a in addrs:
            have = manage.name_of(n, product or "goamnezia", a["family"], a["addr"], profile) in used
            opts.append(tr("gw_nodes.ui.exit_addr", addr=a["addr"], family=a["family"])
                        + (" — " + tr("gw_nodes.ui.exit_addr_have") if have else ""))
        addr = addrs[ui.choose(tr("gw_nodes.ui.exit_addr_q"), opts, flag="--addr") - 1]["addr"]
    res = manage.exit_add(n["id"], product or "", addr, profile)
    e = res["exit"]
    lines = [tr("gw_nodes.ui.exit_added" if not res["existed"] else "gw_nodes.ui.exit_existed", name=e["name"],
                addr=e["addr"], id=e["id"] or "—")]
    if res["legs"] is False:
        lines.append(tr("gw_nodes.ui.exit_leg_down"))
    emit(args, dict(res, ok=True), lines)
    return errors.OK


def cmd_exit_del(args):
    """«Удалить выход» (U2): the user of the exit off its product on the node, then out of the pool. The node cannot be
    reached — asked (or ``--local``): only out of Kaskad."""
    from .nodes import manage
    ui = CliUi(args)
    n = store.must(store.load(), args.node)
    e = _pick_exit(ui, n, args.exit)
    if not args.yes:
        q = tr("gw_nodes.ui.exit_del_q", name=e["name"])
        warn = manage.pinned_text(manage.pinned([e["id"]] if e.get("id") else []))
        if warn:
            q += "\n" + warn
        if ui.choose(q, [tr("gw_nodes.ui.exit_del_yes"), tr("gw_nodes.ui.cancel")], default=2, flag="--yes") != 1:
            emit(args, {"ok": False, "cancelled": True}, tr("gw_nodes.ui.cancelled"))
            return errors.OK
    local = bool(args.local)
    try:
        res = manage.exit_del(n["id"], e["name"], local=local)
    except flow.NodeError as err:
        if local or not _tty():
            raise
        if ui.choose(tr("gw_nodes.ui.exit_local_q", text=str(err)), [tr("gw_nodes.ui.exit_local_yes"),
                                                                      tr("gw_nodes.ui.cancel")], default=2) != 1:
            raise
        res = manage.exit_del(n["id"], e["name"], local=True)
    key = {"removed": "gw_nodes.ui.exit_deleted", "missing": "gw_nodes.ui.exit_deleted_missing",
           "kept": "gw_nodes.ui.exit_deleted_local"}[res["on_node"]]
    emit(args, dict(res, ok=True), [tr(key, name=res["exit"])])
    return errors.OK


def cmd_rename(args):
    """NODE-W5: the name of the node — only a label (the node is not asked, nothing applied); "" — the address again."""
    n = store.must(store.load(), args.node)
    m = store.set_label(n["id"], name=args.name)
    pub = flow.public(m)
    line = tr("gw_nodes.ui.renamed", node=n["id"], name=pub["name"]) if pub["name"] else \
        tr("gw_nodes.ui.name_reset", node=n["id"], host=n["host"])
    emit(args, {"ok": True, "node": pub}, [line])
    return errors.OK


def cmd_tag(args):
    """NODE-W5: the tags of the node, all at once (``--set a,b``; ``--set ""`` — none)."""
    n = store.must(store.load(), args.node)
    m = store.set_label(n["id"], tags=[x for x in (args.set or "").split(",")])
    pub = flow.public(m)
    line = tr("gw_nodes.ui.tagged", node=n["id"], tags=", ".join(pub["tags"])) if pub["tags"] else \
        tr("gw_nodes.ui.tags_none", node=n["id"])
    emit(args, {"ok": True, "node": pub}, [line])
    return errors.OK


def cmd_run(args):
    if not store.IID.match(args.iid or ""):
        raise KaskadError(tr("gw_nodes.err.bad_iid"), code=USAGE)
    t = flow.run(args.iid)
    if t is None or t["step"] in ("done", "failed"):     # None: the node went (deleted, or «Удалить всё» done)
        flow.service_end(_r(), args.iid)
    return errors.OK


def cmd_web_session(args):
    """The add session of the panel's window (NODE-W1): started by the panel (systemd-run), never by a person — without
    the state «starting» the panel wrote it does nothing (rc 2)."""
    from .nodes import web
    return web.session_main(_r())


def register(sub):
    p = sub.add_parser("exit-node", help=tr("gw_nodes.help.main"))
    s = p.add_subparsers(dest="exit_node_cmd", metavar=tr("cli.metavar_command"))
    s.required = True
    a = add_json_flag(s.add_parser("add", help=tr("gw_nodes.help.add")))
    a.add_argument("host", nargs="?", default=None)
    a.add_argument("--port", type=int, default=22)
    a.add_argument("--auth", choices=("password", "key"), default=None)
    a.add_argument("--password-stdin", action="store_true", help=tr("gw_nodes.help.password_stdin"))
    a.add_argument("--fingerprint", default=None, help=tr("gw_nodes.help.fingerprint"))
    a.add_argument("--product", choices=("goamnezia", "govless", "both"), default=None)
    a.add_argument("--ga-mode", choices=("lite", "lite_site", "pro"), default=None)
    a.add_argument("--ga-profile", action="append", default=None, help=tr("gw_nodes.help.ga_profile"))
    a.add_argument("--ga-dns", default=None)
    a.add_argument("--gv-mode", choices=("pro", "lite"), default=None)
    a.add_argument("--gv-transport", choices=("tcp", "xhttp", "grpc"), default=None)
    a.add_argument("--gv-fp", choices=("chrome", "firefox", "safari", "ios", "android", "edge", "random",
                                       "randomized"), default=None)
    a.add_argument("--gv-panel-port", type=int, default=None)
    a.add_argument("--gv-sub-port", type=int, default=None)
    a.add_argument("--gv-sni", default=None)
    a.add_argument("--domain", default=None)
    a.add_argument("--site", default=None)
    a.add_argument("--family", choices=("4", "6", "46"), default=None)
    a.add_argument("--addr4", default=None)
    a.add_argument("--addr6", default=None)
    a.add_argument("--shield", choices=("on", "off", "scan", "vk"), default=None)
    a.add_argument("--allow", action="append", default=None)
    a.add_argument("--ref", choices=("main", "dev", "test"), default=None, help=tr("gw_nodes.help.ref"))
    a.add_argument("--group", default=None)
    a.add_argument("--lang", default=None)
    a.add_argument("--accept-terms", action="store_true", help=tr("gw_nodes.help.accept_terms"))
    a.add_argument("--take", action="store_true", help=tr("gw_nodes.help.take"))
    a.add_argument("--retake", action="store_true", help=tr("gw_nodes.help.retake"))
    a.add_argument("--yes", action="store_true")
    a.add_argument("--no-wait", action="store_true")
    a.add_argument("--foreground", action="store_true", help=argparse.SUPPRESS)
    a.set_defaults(func=cmd_add)
    add_json_flag(s.add_parser("list", help=tr("gw_nodes.help.list"))).set_defaults(func=cmd_list)
    x = add_json_flag(s.add_parser("show", help=tr("gw_nodes.help.show")))
    x.add_argument("node")
    x.set_defaults(func=cmd_show)
    x = add_json_flag(s.add_parser("retry", help=tr("gw_nodes.help.retry")))
    x.add_argument("node")
    x.add_argument("--no-wait", action="store_true")
    x.set_defaults(func=cmd_retry)
    x = add_json_flag(s.add_parser("del", help=tr("gw_nodes.help.del")))
    x.add_argument("node")
    x.add_argument("--keep-exits", action="store_true")
    x.add_argument("--purge", action="store_true", help=tr("gw_nodes.help.purge"))
    x.add_argument("--yes", action="store_true")
    x.add_argument("--no-wait", action="store_true")
    x.set_defaults(func=cmd_del)
    x = add_json_flag(s.add_parser("exit-add", help=tr("gw_nodes.help.exit_add")))
    x.add_argument("node")
    x.add_argument("--product", choices=("goamnezia", "govless"), default=None)
    x.add_argument("--addr", default=None, help=tr("gw_nodes.help.exit_addr"))
    x.add_argument("--profile", choices=("awg3", "awg2", "awg1"), default=None, help=tr("gw_nodes.help.exit_profile"))
    x.set_defaults(func=cmd_exit_add)
    x = add_json_flag(s.add_parser("exit-del", help=tr("gw_nodes.help.exit_del")))
    x.add_argument("node")
    x.add_argument("exit", nargs="?", default=None)
    x.add_argument("--local", action="store_true", help=tr("gw_nodes.help.exit_local"))
    x.add_argument("--yes", action="store_true")
    x.set_defaults(func=cmd_exit_del)
    x = add_json_flag(s.add_parser("rename", help=tr("gw_nodes.help.rename")))
    x.add_argument("node")
    x.add_argument("name", help=tr("gw_nodes.help.rename_name"))
    x.set_defaults(func=cmd_rename)
    x = add_json_flag(s.add_parser("tag", help=tr("gw_nodes.help.tag")))
    x.add_argument("node")
    x.add_argument("--set", required=True, metavar="A,B", help=tr("gw_nodes.help.tag_set"))
    x.set_defaults(func=cmd_tag)
    x = s.add_parser("run", help=tr("gw_nodes.help.run"))
    x.add_argument("iid")
    x.set_defaults(func=cmd_run)
    x = s.add_parser("web-session", help=tr("gw_nodes.help.web_session"))
    x.set_defaults(func=cmd_web_session)
