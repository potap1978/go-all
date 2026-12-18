"""T-3318 (stand, R-3318 «Перезапуск после ответа и порт 80»): a write of the panel answers BEFORE kaskad-gw-xray
restarts — the panel on the domain on 443 sits behind this xray: deleting a VLESS device, a new SOCKS5 account and
the like restarted xray inside the request, the answer died with it («Нет связи с панелью»), people did it again.

* ``api.answer_first`` — the scope of П3 (``xray.after_answer`` + ``Request.after``) for the whole handler: the
  answer is written first, the restart comes ``server.AFTER_S`` after it (``ops.xray_after_answer``); the tunnel
  (listener ``local``) restarts inside the request as before; a handler that fails still hands its owed restart on;
* every write of people and devices (and of the groups, templates, routes, exits, the scheme, the rules) is marked;
  the writes whose answer reads what xray runs after its apply (an install, a port, a mode of VLESS, Hysteria2, the
  site) are not — they keep the restart inside the request;
* through the listener of nginx (the domain): a new SOCKS5 account, an account taken away, a VLESS device deleted —
  no restart before the answer, one right after it, the mark gone; the same delete through the tunnel — inside;
* REV-3318-post-stand З-3: EVERY write route of the panel is in exactly one list — MUST (answers first: ``answer_first``
  or the scope ``_xray_after`` of «Адреса сервера»), KEEP (the restart inside: the answer reads what xray runs) or NONE
  (never applies the gateway: ``test_panel_contract.applies`` finds no apply in it); a new or forgotten write fails
  with its name;
* T-3318-recheck Н-1: a write whose apply is a CHILD process — ``gokaskad --egress-add`` / ``--egress-del`` /
  ``--egress-replace`` / ``--egress-ru-apply`` and their ``kaskadctl gw apply`` — answers before the restart as well:
  the scope hands its token to the child (``ops.script_env`` -> ``xray.after_env``), kaskadctl runs its command under
  it (``kaskad.cli.main`` -> ``xray.after_child``), the panel takes the mark of its token back (``xray.after_adopt``);
  every write route that reaches such a child (``script_env``) is MUST or KEEP; outside the panel — no token."""

import contextlib
import importlib
import inspect
import io
import os
import re
import sys
import threading
import tokenize
import unittest
from unittest import mock

from kaskad import cli, secrets, snapshot, state
from kaskad.gw import exits, model, ops, xray
from kaskad.panel import api, auth, routes, server
from tests.fakes_gw import VLESS_B, awg_line, write_ru_pool
from tests.gwcase import GwCase
from tests.panel.test_panel_proxy import ProxyCase
from tests.test_panel_contract import applies

PW = "правильный-пароль"
WRITES = ("POST", "PUT", "DELETE", "PATCH")


def load_routes():
    server.load_modules()
    return [r for r in routes.ROUTES if r.method in WRITES]


def marked(r):
    return getattr(r.handler, "answer_first", False) is True


# the writes that must answer first: (method, a regex the pattern of the route matches)
MUST = [
    ("DELETE", r"^/api/gw/nodes/"),         # NODE-W1: the exits of the node out of the pool (flow.delete → ops.exit_del)
    ("POST", r"^/api/gw/nodes/.*/exits$"),  # NODE-U1: «Добавить выход» — the key of the node into the pool (ops.exit_add)
    ("POST", r"^/api/gw/users$"), ("DELETE", r"^/api/gw/users/"), ("PUT", r"^/api/gw/users/.*/route$"),
    ("PUT", r"^/api/gw/users/.*/enabled$"), ("POST", r"^/api/gw/devices$"), ("DELETE", r"^/api/gw/devices/"),
    ("PUT", r"^/api/gw/devices/.*/access$"), ("PUT", r"^/api/gw/devices/.*/route$"),
    ("PUT", r"^/api/gw/devices/.*/enabled$"), ("POST", r"^/api/gw/devices/.*/reset$"),
    ("POST", r"^/api/gw/ugroups$"), ("PUT", r"^/api/gw/ugroups/"), ("DELETE", r"^/api/gw/ugroups/"),
    ("POST", r"^/api/gw/templates$"), ("PUT", r"^/api/gw/templates/"), ("DELETE", r"^/api/gw/templates/"),
    ("POST", r"^/api/gw/templates/.*/issue$"), ("PUT", r"^/api/gw/route$"), ("PUT", r"^/api/gw/policy$"),
    ("POST", r"^/api/gw/policy/reset$"), ("POST", r"^/api/gw/groups$"), ("DELETE", r"^/api/gw/groups/"),
    ("POST", r"^/api/gw/groups/.*/regroup$"), ("POST", r"^/api/gw/exits$"), ("DELETE", r"^/api/gw/exits/"),
    ("PUT", r"^/api/gw/exits/\(\?P<id>"), ("PUT", r"^/api/gw/exits/.*/edit$"),
    ("POST", r"^/api/gw/exits/.*/(manual|country|enabled|move)$"),
    ("POST", r"^/api/gw/exit-subs$"), ("DELETE", r"^/api/gw/exit-subs/"), ("POST", r"^/api/scheme/apply$"),
    ("PUT", r"^/api/rules/(profile|blocks|consent|ru-via)$"), ("POST", r"^/api/rules/update$"),
    ("POST", r"^/api/bot/proxy$"),
    # REV-3318-post-stand З-3: the switches of an inbound (SOCKS5 UDP, Salamander, plain L2TP) — the answer reads the
    # state; «Адреса сервера» and IPv6 — the scope ``_xray_after`` (3.3.7.15 П3); the address for clients; marked
    # for the writes of people and devices that apply nothing (a name, the issue: «all of them», R-3318-stand-fix)
    ("PUT", r"^/api/gw/inbounds/.*/option$"), ("PUT", r"^/api/gw/host$"),
    ("PUT", r"^/api/gw/addresses/(in|in6|role|give|direct|out|exit)$"), ("POST", r"^/api/gw/addresses/(reset|spread)$"),
    ("PUT", r"^/api/gw/v6$"), ("PUT", r"^/api/gw/(users|devices)/.*/name$"), ("POST", r"^/api/gw/devices/.*/issue$"),
    ("POST", r"^/api/gw/exit-subs/(refresh|.*/refresh|.*/restore)$"), ("PUT", r"^/api/gw/exit-subs/"),
    ("PUT", r"^/api/gw/cfg/"), ("POST", r"^/api/gw/cfg/.*/unlink$"), ("PUT", r"^/api/gw/groups/"),
    ("POST", r"^/api/gw/groups/.*/layout$"),    # 3.3.7.21 «Расстановка выходов»: the tiers of the group, then the apply
    # 3.4 Wave 2 (2A & 2C): priority rules, custom lists, DoH/DoT, and user quota/limit writes apply nftables/xray after answer
    ("PUT", r"^/api/rules/(priority|order|doh)$"),
    ("POST", r"^/api/rules/priority/items$"),
    ("PUT", r"^/api/rules/priority/items(/|$)"),
    ("DELETE", r"^/api/rules/priority/items(/|$)"),
    ("POST", r"^/api/rules/(custom-lists|lists)(/.*/refresh|$)"),
    ("PUT", r"^/api/rules/(custom-lists|lists)(/|$)"),
    ("DELETE", r"^/api/rules/(custom-lists|lists)(/|$)"),
    ("POST", r"^/api/gw/limits/evaluate$"),
    ("PUT", r"^/api/gw/(limits/.*|users/.*/limits|devices/.*/limits)$"),
    ("POST", r"^/api/gw/(limits/.*/(reset|extend)|users/.*/limits/(reset|extend))$"),
    ("PUT", r"^/api/v1/users/.*/limits$"),
    ("POST", r"^/api/v1/users/.*/(reset|reset-quota|extend)$"),
    ("POST", r"^/api/gw/users/.*/hwid-(reset|unbind)$"),
    ("POST", r"^/api/gw/exits/probe-targets$"), ("POST", r"^/api/gw/exits/proxy$"),
]
# the writes whose answer reads what xray runs after the apply (front.xray_fronts, xray.applied_ok, «restarted»):
# the restart stays inside the request — a deferred one would read the old file and undo TLS, or lose the refusal
KEEP = [
    ("POST", r"^/api/gw/inbounds/.*\(\?P<verb>install"), ("PUT", r"^/api/gw/inbounds/.*/port$"),
    ("PUT", r"^/api/gw/inbounds/.*/settings$"), ("POST", r"^/api/gw/vless/(mode|sync|rekey)$"),
    ("POST", r"^/api/gw/hy2/apply$"), ("PUT", r"^/api/gw/hy2$"), ("PUT", r"^/api/site/"), ("POST", r"^/api/site/"),
    ("POST", r"^/api/gw/inbounds/.*/restart$"),
    # REV-3318-post-stand З-3 (the list of R-3318-stand-fix «сознательно в запросе»): the gateway on/off, the undo of
    # the settings, the mask of VLESS, the network of the devices, MTU, AmneziaWG, the copy, the domain away, the wizard
    ("POST", r"^/api/gw/(enable|disable)$"), ("POST", r"^/api/gw/inbounds/.*/settings/undo$"),
    ("PUT", r"^/api/gw/vless/mask$"), ("PUT", r"^/api/gw/net/base$"), ("POST", r"^/api/gw/net/undo$"),
    ("POST", r"^/api/gw/mtu$"), ("POST", r"^/api/gw/awg/(engine|import)$"), ("POST", r"^/api/backup/(import|undo)$"),
    ("DELETE", r"^/api/site/domain$"), ("POST", r"^/api/setup/(step/|finish$)"),
    ("POST", r"^/api/gw/xray/(update|rollback)$"),
]
# the writes that never apply the gateway (``applies`` finds no apply in them — checked below): sign-in, the panel
# itself, names, previews, checks, speed tests, the bot and MCP keys, the health of the node, the wizard's own pages
NONE = [
    ("POST", r"^/api/(login|logout|lang|events/clear)$"), ("PUT", r"^/api/(appearance|intro|notify|settings/time)$"),
    ("POST", r"^/api/forwards$"), ("DELETE", r"^/api/forwards/"), ("PUT", r"^/api/forwards/"),
    ("PUT", r"^/api/gw/addresses/back$"), ("POST", r"^/api/gw/vless/masks/check$"),
    ("PUT", r"^/api/gw/inbounds/.*/label$"), ("POST", r"^/api/gw/inbounds/.*/settings/issue$"),
    ("POST", r"^/api/gw/exits/proxy/preview$"),
    ("POST", r"^/api/gw/exits/preview$"), ("POST", r"^/api/gw/exits/.*/speedtest$"),
    ("POST", r"^/api/gw/groups/.*/speedtest$"), ("POST", r"^/api/gw/speedtest/stop$"),
    ("POST", r"^/api/gw/policy/(hint-seen|check-url)$"), ("POST", r"^/api/gw/pending/confirm$"),
    ("PUT", r"^/api/gw/(probes/speed|metrics|activity/settings)$"), ("DELETE", r"^/api/gw/activity$"),
    ("POST", r"^/api/backup/(export|preview)$"), ("POST", r"^/api/gw/awg/(check|export)$"),
    ("PUT", r"^/api/panel/(password|public|settings)$"), ("POST", r"^/api/panel/link$"),
    ("PUT", r"^/api/github$"), ("DELETE", r"^/api/github$"), ("POST", r"^/api/github/check$"),
    ("POST", r"^/p(/|\(|$)"), ("PUT", r"^/p(/|\(|$)"), ("DELETE", r"^/p(/|\(|$)"),
    ("POST", r"^/api/gw/users/.*/(page|sub)$"), ("POST", r"^/api/gw/devices/.*/sub$"),
    ("PUT", r"^/api/scheme/layout$"), ("POST", r"^/api/gw/trace$"),
    ("POST", r"^/api/setup/(login|logout|move|lang|stage|ux/)"), ("POST", r"^/api/bot/(check|test)$"),
    ("POST", r"^/api/mcp/keys$"), ("DELETE", r"^/api/mcp/keys/"), ("POST", r"^/api/host/"), ("PUT", r"^/api/host/"),
    # NODE-W1: the window «Добавить ноду выхода» talks to its session process (the exits come into the pool later, from
    # the service kaskad-exit-node@ — out of the panel); «Проверить снова» starts that service; «Показать доступ»
    ("POST", r"^/api/gw/nodes/add(/state|/answer|/password|/cancel)?$"), ("POST", r"^/api/gw/nodes/.*/(retry|access)$"),
    ("PATCH", r"^/api/gw/nodes/\(\?P<id>[^/]*$"),     # NODE-W5: the name and the tags of a node — a label, nothing applied
    # 3.3.7.21: the person's layout templates — a list of the policy; a delete only forgets the template of the groups
    ("POST", r"^/api/gw/layouts$"), ("PUT", r"^/api/gw/layouts/"), ("DELETE", r"^/api/gw/layouts/"),
    # 3.3.7.26 (HUNT-security S-1): the button of the page of a one-time link spends it — a session, nothing applied
    ("POST", r"^/login$"), ("POST", r"^/api/setup/link$"),
    # 3.4 Wave 2: dry-run, staging cleanup, webhooks, API tokens, SSH auto-migrate session, AI/OAuth/MCP endpoints
    ("POST", r"^/api/rules/dry-run$"),
    ("DELETE", r"^/api/site/staging$"),
    ("POST", r"^/api/gw/webhooks(/|$)"), ("PUT", r"^/api/gw/webhooks/"), ("DELETE", r"^/api/gw/webhooks/"),
    ("POST", r"^/api/gw/tokens$"), ("DELETE", r"^/api/gw/tokens/"),
    ("POST", r"^/api/backup/ssh-migrate/(preflight|start|cancel|finalize)$"),
    ("POST", r"^/api/v1/mcp$"),
    ("POST", r"^/api/gw/exit-providers/(request|decision|session|watch|estimate|options|tickets|browser|aeza-key|billing|pilot|view)$"),
    ("PATCH", r"^/api/gw/display-country$"), ("POST", r"^/api/gw/nodes/.*/ip-check$"),
    # Telegram forwards authorised calls to the panel's own handlers. Those are classified separately above.
    ("PATCH", r"^/p/k3-ai/panel/api/"),
    ("PUT", r"^/api/gw/ai/config$"),
    ("POST", r"^/api/gw/ai/(models|test|chat|confirm|rollback|transcribe|terminal|activity|memory/clear|reset|tokens|oauth/(start|complete|disconnect))$"),
    ("POST", r"^/api/gw/xray/check$"),
    ("PUT", r"^/api/gw/xray/prefs$"),                    # the weekly-check switch: a 0600 file, no apply
    ("POST", r"^/api/gw/nodes/.*/heal-compat$"),
    ("POST", r"^/api/(backup/ssh-migrate|migrate)/dns-check$"),
]


def deferred(r):
    """The restart of xray waits for the answer: ``answer_first``, or the scope of «Адреса сервера» inside the handler
    (``_xray_after``, 3.3.7.15 П3)."""
    if marked(r):
        return True
    try:
        return "_xray_after(" in inspect.getsource(inspect.unwrap(r.handler))
    except (OSError, TypeError):
        return False


_TEXT = {tokenize.STRING, tokenize.COMMENT} | set(getattr(tokenize, n) for n in (
    "FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END", "TSTRING_START", "TSTRING_MIDDLE", "TSTRING_END") if hasattr(tokenize, n))
_FROM = re.compile(r"^[ \t]*from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+\(?([\w, \t]+)\)?", re.M)
_IMPORT = re.compile(r"^[ \t]*import[ \t]+([\w.]+)(?:[ \t]+as[ \t]+(\w+))?", re.M)


def code_of(src):
    """``src`` without its strings and comments (blanks in their place): REV-3318-recheck-fix №4 — the walk found
    «Адреса сервера» and IPv6 through the WORDS of the docstring of ``api._after_scope`` («``ops.script_env``»)."""
    rows = [list(x) for x in src.splitlines(True)]
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, SyntaxError):
        return src
    for tok in toks:
        if tok.type not in _TEXT:
            continue
        (r0, c0), (r1, c1) = tok.start, tok.end
        for r in range(r0, r1 + 1):
            row = rows[r - 1]
            for i in range(c0 if r == r0 else 0, c1 if r == r1 else len(row)):
                if row[i] != "\n":
                    row[i] = " "
    return "".join("".join(x) for x in rows)


def imported_in(fn, code):
    """The names an import INSIDE ``fn`` gives (``from ..gw import ops as gops``, ``from . import exitsubs``): REV №4 —
    move and the delete of a group reach the script of the pool only through such lazy imports."""
    base = fn.__module__ or ""
    mod = sys.modules.get(base)
    pkg = base if hasattr(mod, "__path__") else base.rpartition(".")[0]
    out = {}
    for where, what in _FROM.findall(code):
        try:
            m = importlib.import_module(where, pkg) if where.strip(".") else \
                importlib.import_module(pkg.rsplit(".", len(where) - 1)[0] if len(where) > 1 else pkg)
        except (ImportError, ValueError):
            continue
        for part in what.split(","):
            name, _, alias = part.strip().partition(" as ")
            name, alias = name.strip(), alias.strip() or name.strip()
            if not name:
                continue
            obj = getattr(m, name, None)
            if obj is None:
                try:
                    obj = importlib.import_module("." + name, m.__name__)
                except ImportError:
                    obj = None
            if obj is not None:
                out[alias] = obj
    for full, alias in _IMPORT.findall(code):
        try:
            m = importlib.import_module(full)
        except ImportError:
            continue
        if alias:
            out[alias] = m
        else:
            out[full.split(".")[0]] = sys.modules.get(full.split(".")[0])
    return out


def reaches(fn, needle, depth=4, seen=None):
    """``fn`` names ``needle`` (``script_env(``) in its CODE (strings and comments are not code) or in a function of
    kaskad it calls — through its module or an import inside it, ``depth`` deep (the walk of
    ``test_panel_contract.applies``). A call through a table (``backup._apply_exits``, the steps of the wizard) is not
    a call the walk sees — ``THROUGH_A_TABLE`` below."""
    fn = inspect.unwrap(fn) if callable(fn) else fn
    seen = set() if seen is None else seen
    if fn in seen:
        return False
    seen.add(fn)
    try:
        src = code_of(inspect.getsource(fn))
    except (OSError, TypeError):
        return False
    if needle in src:
        return True
    if depth == 0:
        return False
    g = dict(getattr(fn, "__globals__", {}))
    g.update(imported_in(fn, src))
    names = [getattr(g.get(mod), attr, None) for mod, attr in re.findall(r"\b([a-z_]\w*)\.([a-z_]\w*)\b", src)
             if inspect.ismodule(g.get(mod))]
    names += [g.get(n) for n in re.findall(r"(?<![.\w])([a-z_]\w*)\(", src)]
    return any(inspect.isfunction(f) and (f.__module__ or "").startswith("kaskad")
               and reaches(f, needle, depth - 1, seen) for f in names)


# REV-3318-recheck-fix №4: the writes the walk must find reaching the script of the pool (MUST: the child gets the token)
THROUGH_A_CHILD = [("POST", r"^/api/gw/exits$"), ("DELETE", r"^/api/gw/exits/"), ("POST", r"^/api/gw/exit-subs$"),
                   ("POST", r"^/api/gw/exits/proxy$"), ("DELETE", r"^/api/gw/exit-subs/"),
                   ("POST", r"^/api/gw/exits/.*/move$"),
                   ("PUT", r"^/api/gw/exits/.*/edit$"), ("DELETE", r"^/api/gw/groups/")]
# …and the ones that reach it through a TABLE the walk cannot follow: (method, route, the function of the table that runs
# the script) — they keep the restart inside the request (KEEP)
THROUGH_A_TABLE = [("POST", r"^/api/backup/import$", "kaskad.backup", "_apply_exits"),
                   ("POST", r"^/api/setup/step/", "kaskad.setup.steps", "s_exits_add"),
                   ("POST", r"^/api/setup/step/", "kaskad.setup.steps", "s_exit_del")]


def lists_of(r):
    return [name for name, rows in (("MUST", MUST), ("KEEP", KEEP), ("NONE", NONE))
            if any(r.method == m and re.search(rx, r.pattern) for m, rx in rows)]


class MarkedTest(unittest.TestCase):
    def test_every_write_of_people_and_devices_answers_first(self):
        rs = load_routes()
        mine = [r for r in rs if re.match(r"^/api/gw/(users|devices)\b", r.pattern)
                and not re.search(r"/(page|sub)$", r.pattern)]     # /p/ of a person (userpage): no apply of xray
        self.assertGreaterEqual(len(mine), 12, [r.pattern for r in mine])
        self.assertEqual([(r.method, r.pattern) for r in mine if not marked(r)], [])

    def test_the_writes_that_restart_xray_answer_first(self):
        rs = load_routes()
        for method, rx in MUST:
            got = [r for r in rs if r.method == method and re.search(rx, r.pattern)]
            self.assertTrue(got, (method, rx))
            self.assertEqual([r.pattern for r in got if not deferred(r)], [], (method, rx))

    def test_the_writes_that_read_what_xray_runs_restart_inside(self):
        rs = load_routes()
        for method, rx in KEEP:
            got = [r for r in rs if r.method == method and re.search(rx, r.pattern)]
            self.assertTrue(got, (method, rx))
            self.assertEqual([r.pattern for r in got if deferred(r)], [], (method, rx))

    def test_every_write_is_in_one_list(self):
        """REV-3318-post-stand З-3: the routes counted, not the lists — a new write (or one taken out of MUST) that
        is in no list fails with its name; one in two lists — as well."""
        rs = load_routes()
        self.assertGreaterEqual(len(rs), 150)
        bad = ["%s %s %s" % (r.method, r.pattern, lists_of(r)) for r in rs if len(lists_of(r)) != 1]
        self.assertEqual(bad, [], "each write: MUST (answer first), KEEP (the restart inside) or NONE (no apply)")
        for method, rx in NONE:
            self.assertTrue([r for r in rs if r.method == method and re.search(rx, r.pattern)], (method, rx))

    def test_none_never_applies_the_gateway(self):
        rs = load_routes()
        none = [r for r in rs if lists_of(r) == ["NONE"]]
        self.assertGreaterEqual(len(none), 60)
        self.assertEqual(["%s %s" % (r.method, r.pattern) for r in none if applies(r.handler, depth=4)], [],
                         "it applies the gateway (xray may restart): MUST or KEEP")
        self.assertEqual(["%s %s" % (r.method, r.pattern) for r in none if marked(r) or deferred(r)], [],
                         "marked answer_first: MUST")

    def test_a_write_that_runs_the_script_of_the_pool_is_must_or_keep(self):
        """T-3318-recheck Н-1, the map: a write that reaches ``ops.script_env`` (a mode of the pool whose ``gw apply``
        restarts xray in a child process) is MUST — its child gets the token — or KEEP; never NONE."""
        rs = load_routes()
        child = [r for r in rs if reaches(r.handler, "script_env(", depth=5)]
        names = sorted((r.method, r.pattern) for r in child)
        # REV-3318-recheck-fix №4: move and the delete of a group (lazy imports) found and MUST — answer_first taken
        # off one of them, its line moved to KEEP or NONE — fails here
        for need in THROUGH_A_CHILD:
            got = [r for r in child if r.method == need[0] and re.search(need[1], r.pattern)]
            self.assertTrue(got, (need, names))
            self.assertEqual([(r.pattern, lists_of(r), deferred(r)) for r in got if lists_of(r) != ["MUST"] or not deferred(r)],
                             [], need)
        self.assertEqual(["%s %s" % (r.method, r.pattern) for r in child
                          if lists_of(r) not in (["MUST"], ["KEEP"])], [])
        self.assertEqual(["%s %s" % (r.method, r.pattern) for r in child if lists_of(r) == ["MUST"] and not deferred(r)],
                         [], "MUST through a child: the token comes only from the scope (answer_first, _xray_after)")
        # through a table: its function reaches the script — the route is KEEP (the restart inside, the answer after it)
        for method, rx, mod, name in THROUGH_A_TABLE:
            self.assertTrue(reaches(getattr(importlib.import_module(mod), name), "script_env(", depth=5), (mod, name))
            got = [r for r in rs if r.method == method and re.search(rx, r.pattern)]
            self.assertTrue(got, (method, rx))
            self.assertEqual([(r.pattern, lists_of(r)) for r in got if lists_of(r) != ["KEEP"] or deferred(r)], [], rx)

    def test_the_walk_reads_code_not_words(self):
        """REV-3318-recheck-fix №4: «Адреса сервера» and IPv6 reached the script only through the words of a docstring —
        the walk reads the code: a name in a string or a comment is no call, an import inside the function is."""
        self.assertFalse(reaches(api._after_scope, "script_env(", depth=0))      # its docstring names ops.script_env
        self.assertIn("script_env", inspect.getsource(api._after_scope))
        rs = load_routes()
        for method, rx in (("PUT", r"^/api/gw/addresses/in$"), ("PUT", r"^/api/gw/v6$")):
            got = [r for r in rs if r.method == method and re.search(rx, r.pattern)]
            self.assertTrue(got, rx)
            self.assertEqual([r.pattern for r in got if reaches(r.handler, "script_env(", depth=5)], [], rx)
        self.assertEqual(code_of('x = "script_env("  # script_env(\ny = 1\n').split(), ["x", "=", "y", "=", "1"])
        self.assertTrue(reaches(api.gw_exit_move, "script_env(", depth=5))     # through «from . import …» in exit_move


class ScopeTest(unittest.TestCase):
    """The wrapper alone: a handler whose apply owes a restart (the token of ``xray.after_answer``)."""

    def req(self, listener):
        return routes.Request("DELETE", "/api/gw/devices/d-00000001", listener=listener)

    def test_the_restart_is_owed_to_after_the_answer(self):
        seen, calls = [], []

        def handler(req):
            box = getattr(xray._AFTER, "box", None)
            seen.append(box is not None)
            box["token"] = "a" * 16                     # what ``_apply_locked`` does when it defers (ANSWER)
            return routes.json_response({"ok": True})
        req = self.req("proxy")
        with mock.patch.object(ops, "xray_after_answer", lambda r, t: calls.append(t)), \
                mock.patch.object(api, "runner", lambda: "R"):
            resp = api.answer_first(handler)(req)
            self.assertEqual((resp.status, seen, calls), (200, [True], []))     # the answer — nothing restarted
            self.assertEqual(len(req.after), 1)
            req.after[0]()                                                    # the server, AFTER_S after it
        self.assertEqual(calls, ["a" * 16])
        self.assertIsNone(getattr(xray._AFTER, "box", None))                  # the scope is over

    def test_nothing_owed_nothing_after(self):
        req = self.req("public")
        api.answer_first(lambda r: routes.json_response({"ok": True}))(req)
        self.assertEqual(req.after, [])

    def test_a_failed_handler_still_hands_its_restart_on(self):
        calls = []

        def handler(req):
            xray._AFTER.box["token"] = "b" * 16
            raise routes.HttpError(409, "нет")
        req = self.req("proxy")
        with mock.patch.object(ops, "xray_after_answer", lambda r, t: calls.append(t)):
            with self.assertRaises(routes.HttpError):
                api.answer_first(handler)(req)
            req.after[0]()
        self.assertEqual(calls, ["b" * 16])

    def test_the_tunnel_restarts_inside_the_request(self):
        seen = []
        req = self.req("local")
        api.answer_first(lambda r: seen.append(getattr(xray._AFTER, "box", None)) or routes.json_response({}))(req)
        self.assertEqual((seen, req.after), ([None], []))


def as_child(env, fn):
    """``fn`` the way a child process of the panel runs it: a thread of its own (the scope of the panel is the panel's
    thread: no ``xray._AFTER.box``) with only the token of the environment ``env`` of the call (AFTER_ENV)."""
    got = []

    def run():
        try:
            tok = dict((k, v) for k, v in (env or {}).items() if k == xray.AFTER_ENV)
            with mock.patch.dict(os.environ, tok), contextlib.redirect_stdout(io.StringIO()):
                if xray.AFTER_ENV not in tok:
                    os.environ.pop(xray.AFTER_ENV, None)
                got.append(fn())
        except BaseException as e:                      # noqa: BLE001 — said by the caller
            got.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join(60)
    return got[0] if got else None


class ChildScopeTest(GwCase):
    """T-3318-recheck Н-1: the token of a write of the panel in its child process and back."""

    def test_the_token_goes_to_the_child_only_from_the_scope(self):
        self.assertNotIn(xray.AFTER_ENV, ops.script_env())                  # the CLI, the menu: as before
        with xray.after_answer() as box:
            env = ops.script_env()
            tok = env[xray.AFTER_ENV]
            self.assertRegex(tok, r"^[0-9a-f]{16}$")
            self.assertEqual(ops.script_env()[xray.AFTER_ENV], tok)          # one write — one token, many children
            self.assertEqual((env["K3_MARKS"], box["token"]), ("1", None))
        with xray.after_answer():
            self.assertNotEqual(ops.script_env()[xray.AFTER_ENV], tok)      # another write — another token

    def test_the_child_owes_the_restart_by_the_token_of_the_panel(self):
        with xray.after_answer() as box:
            env = ops.script_env()

            def child():
                self.assertIsNone(getattr(xray._AFTER, "box", None))     # another process: no scope of the panel
                with xray.after_child(env) as cbox:
                    xray._after_owe(cbox)                               # what its gw apply does when it defers
                    # a mode of the pool run by this kaskadctl gets the same token of the panel
                    self.assertEqual(ops.script_env()[xray.AFTER_ENV], env[xray.AFTER_ENV])
                    return cbox["token"]
            self.assertEqual(as_child(env, child), env[xray.AFTER_ENV])
            self.assertEqual(xray.after_token(), env[xray.AFTER_ENV])
            self.assertTrue(xray.after_adopt(box))
            self.assertEqual(box["token"], env[xray.AFTER_ENV])

    def test_a_later_write_owns_the_mark(self):
        with xray.after_answer() as box:
            xray.after_env()
            with xray.after_answer() as other:
                xray._after_owe(other)                                  # another write a moment later
            self.assertFalse(xray.after_adopt(box))
            self.assertIsNone(box["token"])
        self.assertFalse(xray.after_adopt({"token": None}))                 # no child — nothing to take

    def test_no_token_no_scope(self):
        for env in ({}, {xray.AFTER_ENV: ""}, {xray.AFTER_ENV: "1234"}, {xray.AFTER_ENV: "../../etc/passwd"},
                    {xray.AFTER_ENV: "A" * 16}, {xray.AFTER_ENV: "a" * 16 + "\n"}):
            with xray.after_child(env) as box:
                self.assertIsNone(box, env)
                self.assertIsNone(getattr(xray._AFTER, "box", None), env)

    def test_the_lines_that_hold_another_exit(self):
        b = exits.RU_INDEX_BASE
        old, new = ["a", "b", "c", "r1", "r2"], ["b", "c", "r2"]                  # «a» and «r1» removed
        lines = exits.renumbered(old, new, 2, 1)
        self.assertEqual(lines, [1, 2, 3, b + 1, b + 2])
        self.assertEqual(exits.taken_lines(lines, new, 1), [1, 2, b + 1])          # 3 and 202 hold nothing now
        self.assertEqual(exits.taken_lines(exits.renumbered(["a", "b"], ["a"]), ["a"]), [])     # the last key away
        self.assertEqual(exits.taken_lines(exits.renumbered(["a"], ["a", "b"]), ["a", "b"]), [])  # a key added

    def test_a_restart_owed(self):
        """T-3318-recheck-fix2 №1: «what runs may not be the snapshot» — the mark of a restart owed to an answer while
        no restart came a whole second after it, or the mark ``pending``."""
        self.assertFalse(xray.restart_owed())
        with xray.after_answer() as box:
            xray._after_owe(box)
        self.assertTrue(xray.restart_owed())                                # no stamp of a restart at all
        at = xray._after_doc()["at"]
        stamp = os.path.join(os.path.dirname(xray._after_path()), "xray-restart.stamp")
        for when, owed in ((at - 5, True), (at, True), (at + 1, False)):     # the same second — not known: owed
            with open(stamp, "w") as f:
                f.write("%d\n" % when)
            self.assertEqual(xray.restart_owed(), owed, when)
        xray.after_done(box["token"])
        self.assertFalse(xray.restart_owed())
        self.assertTrue(xray._note_pending(set()))
        self.assertTrue(xray.restart_owed())                                # what runs is not known to be the file
        xray._clear_pending()
        self.assertFalse(xray.restart_owed())

    def test_kaskadctl_runs_its_command_under_the_token(self):
        seen = []

        class P(object):
            def parse_args(self, argv):
                return mock.Mock(func=lambda a: seen.append(dict(getattr(xray._AFTER, "box", None) or {})) or 0,
                                 json=False)
        with mock.patch.object(cli, "build_parser", P):
            with mock.patch.dict(os.environ, {xray.AFTER_ENV: "ab" * 8}):
                self.assertEqual(cli.main([]), 0)
            os.environ.pop(xray.AFTER_ENV, None)
            self.assertEqual(cli.main([]), 0)
        self.assertEqual(seen, [{"token": None, "as": "ab" * 8}, {}])


class ThroughTheDomainTest(ProxyCase):
    """The real panel and the fake node: the answers come over the listener of nginx (the domain on 443)."""

    def setUp(self):
        super().setUp()
        self.gateway(inbounds=("wg", "socks5", "vless"))
        self.collect()
        self.assertTrue(self.w.sysd.units.get(xray.UNIT, {}).get("active"))
        auth.set_password(PW)
        self.proxy_on()
        self.tok = self.cookie_of(self.pcall("POST", "/api/login", {"password": PW}))
        self.sent, self.done = [], []
        real, real_dispatch, case = server.Handler._send, server.Handler._dispatch, self

        def send(h, resp, head=False):
            real(h, resp, head=head)
            if h.command in WRITES:
                case.sent.append((h.path, case.restarts()))

        def dispatch(h, method):
            real_dispatch(h, method)
            if method in WRITES:
                case.done.append((h.path, len(h._after or [])))
        for p in (mock.patch.object(server.Handler, "_send", send), mock.patch.object(server, "AFTER_S", 0.05),
                  mock.patch.object(server.Handler, "_dispatch", dispatch)):
            p.start()
            self.addCleanup(p.stop)

    def restarts(self):
        return self.w.sysd.restarts.get(xray.UNIT, 0)

    def change(self, method, path, body=None, tunnel=False, restart=True):
        """One write: through the domain — its answer before the restart, the restart right after it, the mark gone;
        through the tunnel — the restart inside the request, nothing owed; ``restart`` False — live through the API
        of xray (``adu``): no restart at all, nothing owed."""
        before = self.restarts()
        # A previous POST can have the same path. Wait for this dispatch to
        # finish recording its counters even when the client has already read the answer.
        previous = len(self.done)
        if tunnel:
            r = self.call(method, path, body, tunnel=True)
        else:
            r = self.pcall(method, path, body, cookie=self.tok)
        self.assertEqual(r.status, 200, "%s %s -> %r" % (method, path, r))
        self.assertTrue(self.wait(lambda: len(self.done) > previous and self.done[-1][0] == path), path)
        if not restart:
            self.assertEqual((self.sent[-1], self.done[-1], self.restarts()), ((path, before), (path, 0), before))
            self.assertIsNone(xray.after_token())
            return r.json()
        if tunnel:
            self.assertEqual(self.sent[-1], (path, before + 1), "the tunnel: the restart inside the request")
            self.assertEqual(self.done[-1], (path, 0))
        else:
            self.assertEqual(self.sent[-1], (path, before), "the answer of %s was written after the restart" % path)
            self.assertEqual(self.done[-1], (path, 1))
            self.assertTrue(self.wait(lambda: self.restarts() > before), "no restart after the answer of %s" % path)
        self.assertTrue(self.wait(lambda: xray.after_token() is None), "the mark of %s stays" % path)
        self.assertEqual(self.restarts(), before + 1, path)
        return r.json()

    def socks_logins(self):
        cfg = xray._read_config(xray.config_path()) or {}
        ib = [i for i in cfg.get("inbounds") or [] if i.get("tag") == "gw-socks5"]
        return sorted(a["user"] for a in (ib[0]["settings"]["accounts"] if ib else []))

    def test_a_new_socks5_account_and_it_away(self):
        got = self.change("POST", "/api/gw/devices", {"user": self.uid, "name": "ПК", "access": ["socks5"],
                                                      "via": "direct", "direct_ok": True})
        did, login = got["device"]["id"], got["device"]["login"]
        self.assertEqual(self.socks_logins(), [login])                      # applied right after the answer
        self.change("PUT", "/api/gw/devices/%s/access" % did, {"kind": "socks5", "on": False})
        self.assertEqual(self.socks_logins(), [])
        self.assertNotIn("dev.%s.socks5.password" % did, secrets.load())

    def test_a_device_deleted_through_the_domain_and_through_the_tunnel(self):
        a = ops.device_add(self.w.runner, self.uid, "A", access=["socks5"], via="direct", direct_ok=True)["device"]
        b = ops.device_add(self.w.runner, self.uid, "B", access=["socks5"], via="direct", direct_ok=True)["device"]
        snapshot.bump()
        got = self.change("DELETE", "/api/gw/devices/%s" % a["id"])
        self.assertEqual(got["device"]["id"], a["id"])
        self.assertEqual(self.socks_logins(), [b["login"]])
        self.assertIsNone(model.find_device(state.load(), a["id"]))
        self.change("DELETE", "/api/gw/devices/%s" % b["id"], tunnel=True)
        self.assertEqual(self.socks_logins(), [])

    def vless_ids(self):
        cfg = xray._read_config(xray.config_path()) or {}
        ib = [i for i in cfg.get("inbounds") or [] if i.get("protocol") == "vless"]
        return sorted(c.get("email") for c in (ib[0]["settings"]["clients"] if ib else []))

    def test_a_vless_device_goes_live_by_the_api_and_away_after_the_answer(self):
        got = self.change("POST", "/api/gw/devices", {"user": self.uid, "name": "Телефон", "access": ["vless"],
                                                      "via": "direct", "direct_ok": True}, restart=False)
        login = got["device"]["login"]
        self.assertIn("adu", [v for v, _, _ in self.w.xray.api])
        self.assertIn(login, self.vless_ids())
        self.change("DELETE", "/api/gw/devices/%s" % got["device"]["id"])      # the user leaves: a restart cuts him
        self.assertNotIn(login, self.vless_ids())

    def test_a_switch_of_socks5_after_the_answer(self):
        """REV-3318-post-stand З-3: SOCKS5 UDP on/off — the base of xray changes (a restart), after the answer."""
        ops.device_add(self.w.runner, self.uid, "A", access=["socks5"], via="direct", direct_ok=True)
        snapshot.bump()
        got = self.change("PUT", "/api/gw/inbounds/socks5/option", {"key": "udp", "value": False})
        self.assertEqual((got["kind"], got["key"], got["value"]), ("socks5", "udp", False))
        self.assertIs(model.inbound(state.load(), "socks5")["udp"], False)
        self.change("PUT", "/api/gw/inbounds/socks5/option", {"key": "udp", "value": True}, tunnel=True)

    def child_apply(self, mode):
        """What install.sh does after the pool changed (``k3_gw_pool_changed``): ``kaskadctl gw apply`` — in a child
        process with the environment the core gave the mode (``script_env``)."""
        envs = [e for a, e in self.w.runner.envs if a[1:2] == [mode]]
        rc = as_child(envs[-1] if envs else {}, lambda: cli.main(["gw", "apply", "--json"]))
        self.assertEqual(rc, 0)

    def script_applies(self):
        """The fake script of the pool with the ``gw apply`` of the real one — the change xray takes only by a restart
        (the stand T-3318-recheck: «EGRESS rebuilt», kaskad-gw-xray Stopping/Started inside the request)."""
        sc = self.w.script
        add, rm = sc.egress_add, sc.egress_del

        def egress_add(text):
            got = add(text)
            if got[0] == 0:
                self.child_apply("--egress-add")
            return got

        def egress_del(n, hexid):
            got = rm(n, hexid)
            if got[0] == 0:
                self.child_apply("--egress-del")
            return got
        for p in (mock.patch.object(sc, "egress_add", egress_add), mock.patch.object(sc, "egress_del", egress_del),
                  mock.patch.object(xray, "hot_plan", lambda *a, **kw: None)):
            p.start()
            self.addCleanup(p.stop)

    def rev(self):
        return self.pcall("GET", "/api/gw/exits", cookie=self.tok).json()["rev"]

    def test_an_exit_added_and_deleted_through_the_domain(self):
        """T-3318-recheck Н-1: «Добавить» and «Удалить ключ» of an exit over the domain on 443 — the answer before the
        restart of the child's ``gw apply``, one restart right after it; through the tunnel — inside, as before."""
        self.script_applies()
        got = self.change("POST", "/api/gw/exits", {"key": VLESS_B})
        eid = got["added"][0]["id"]
        self.assertIn(VLESS_B, exits.pool_lines())
        self.change("DELETE", "/api/gw/exits/%s?rev=%s" % (eid, self.rev()))
        self.assertNotIn(VLESS_B, exits.pool_lines())
        got = self.change("POST", "/api/gw/exits", {"key": VLESS_B}, tunnel=True)
        self.assertEqual([e for a, e in self.w.runner.envs if a[1:2] == ["--egress-add"]][-1].get(xray.AFTER_ENV),
                         None, "the tunnel: no token for the child")
        self.change("DELETE", "/api/gw/exits/%s?rev=%s" % (got["added"][0]["id"], self.rev()), tunnel=True)

    def test_a_key_above_others_restarts_inside(self):
        """T-3318-recheck Н-1, the exception: a key removed above others — their lines hold other exits now (tproxy
        12400+N, the legs 256+N of the running xray) — the restart stays inside the request, as before; the last key
        removed — after the answer."""
        self.script_applies()
        b = self.change("POST", "/api/gw/exits", {"key": VLESS_B})["added"][0]["id"]
        before = self.restarts()
        r = self.pcall("DELETE", "/api/gw/exits/%s?rev=%s" % (self.vid, self.rev()), cookie=self.tok)
        self.assertEqual(r.status, 200, r)
        self.assertTrue(self.wait(lambda: self.done and self.done[-1][0].startswith("/api/gw/exits/" + self.vid)))
        self.assertEqual(self.sent[-1][1], before + 1, "the lines moved: the restart inside the request")
        self.assertIsNone(xray.after_token())
        self.assertEqual(exits.pool_lines()[-1], VLESS_B)
        self.change("DELETE", "/api/gw/exits/%s?rev=%s" % (b, self.rev()))        # the last line: after the answer

    def test_a_freed_line_taken_while_the_restart_is_owed_restarts_inside(self):
        """T-3318-recheck-fix2 №1 (REV-3318-recheck-fix №1): the last key away through the domain — its restart waits
        for the answer; a new key before that restart takes the freed line, the running xray still leads it to the
        removed exit: this write restarts inside, nothing owed after its answer; the call after the first answer
        finds nothing more to do. A write that frees one more line meanwhile still answers first."""
        self.script_applies()
        self.change("POST", "/api/gw/exits", {"key": VLESS_B})
        vc = VLESS_B.replace("66666666-7777", "12121212-7777").replace("198.51.100.21", "198.51.100.33")
        vd = VLESS_B.replace("66666666-7777", "34343434-7777").replace("198.51.100.21", "198.51.100.44")
        c = self.change("POST", "/api/gw/exits", {"key": vc})["added"][0]["id"]
        line_c = exits.pool_lines().index(vc) + 1
        held = []
        with mock.patch.object(ops, "xray_after_answer", lambda r, tok: held.append(tok)):
            before = self.restarts()
            r = self.pcall("DELETE", "/api/gw/exits/%s?rev=%s" % (c, self.rev()), cookie=self.tok)
            self.assertEqual(r.status, 200, r)
            self.assertTrue(self.wait(lambda: held))
            self.assertEqual(self.restarts(), before, "the last key: the restart after the answer")
            self.assertTrue(xray.restart_owed())
            r = self.pcall("POST", "/api/gw/exits", {"key": vd}, cookie=self.tok)
            self.assertEqual(r.status, 200, r)
            self.assertTrue(self.wait(lambda: self.done and self.done[-1][0] == "/api/gw/exits"))
            self.assertEqual(exits.pool_lines().index(vd) + 1, line_c)                  # the freed line taken
            self.assertEqual((self.sent[-1][1], self.done[-1][1]), (before + 1, 0), "the restart inside, none owed")
        ops.xray_after_answer(self.w.runner, held[0])                       # the call of the first answer: late
        self.assertEqual(self.restarts(), before + 1)
        self.assertIsNone(xray.after_token())
        self.assertFalse(xray.restart_owed())
        # one more line freed while a restart is owed: no line holds another exit — after the answer, as before
        b = exits.exit_id(VLESS_B)
        with mock.patch.object(ops, "xray_after_answer", lambda r, tok: held.append(tok)):
            self.pcall("DELETE", "/api/gw/exits/%s?rev=%s" % (exits.exit_id(vd), self.rev()), cookie=self.tok)
            self.assertTrue(self.wait(lambda: len(held) == 2))
        self.assertTrue(xray.restart_owed())
        n = self.restarts()
        r = self.pcall("DELETE", "/api/gw/exits/%s?rev=%s" % (b, self.rev()), cookie=self.tok)
        self.assertEqual(r.status, 200, r)
        self.assertTrue(self.wait(lambda: self.done and self.done[-1][0].startswith("/api/gw/exits/" + b)))
        self.assertEqual((self.sent[-1][1], self.done[-1][1]), (n, 1), "nothing taken: after the answer")

    def ru_script_applies(self):
        """The fake ``--egress-ru-apply`` with what install.sh egress_ru_apply_now does around the file: the mark
        «ждут применения» (.ru-hold) of the AmneziaWG lines that hold another key or none, ``gw apply`` of a child, the
        mark still there — ``egress_warn:ru_held``."""
        sc = self.w.script
        real = sc.egress_ru_apply

        def egress_ru_apply(want, text):
            old = exits.pool_lines("ru")
            keys = [l.strip() for l in (text or "").splitlines() if l.strip()]
            shifted = [exits.RU_INDEX_BASE + i for i, l in enumerate(old, 1)
                       if l.startswith("awg://") and (keys[i - 1] if i <= len(keys) else None) != l]
            if want and shifted:
                with open(exits._ru_hold_path(), "w", encoding="utf-8") as f:
                    f.write(exits.lines_hash(keys) + "\n" + "".join("kawg%d\n" % i for i in shifted))
            got = real(want, text)
            if got[0] != 0 or not want:
                return got
            self.child_apply("--egress-ru-apply")
            return 0, got[1] + ("@K3:egress_warn:ru_held\n" if exits.ru_hold() is not None else ""), got[2]
        p = mock.patch.object(sc, "egress_ru_apply", egress_ru_apply)
        p.start()
        self.addCleanup(p.stop)

    def test_the_last_russian_key_away_says_nothing_held(self):
        """T-3318-recheck-fix2 №2 (REV-3318-recheck-fix №2): the last Russian AmneziaWG key away through the domain —
        its leg held (.ru-hold) waits for xray by the new pool: the restart inside, the mark gone in that apply; the
        answer says nothing of keys «ждут применения»."""
        self.script_applies()
        self.ru_script_applies()
        ru = awg_line(31, name="Дом", endpoint="203.0.113.31:51820", address="10.8.31.2/32")
        write_ru_pool([ru])
        self.w.leg(exits.RU_INDEX_BASE + 1)
        ops.apply_all(self.w.runner)
        snapshot.bump()
        rid = exits.exit_id(ru)
        before = self.restarts()
        r = self.pcall("DELETE", "/api/gw/exits/%s?rev=%s" % (rid, self.rev()), cookie=self.tok)
        self.assertEqual(r.status, 200, r)
        self.assertTrue(self.wait(lambda: self.done and self.done[-1][0].startswith("/api/gw/exits/" + rid)))
        self.assertEqual(exits.pool_lines("ru"), [])
        held = ops.tr("gw_ops.script_warn.ru_held")
        self.assertNotIn(held, r.json().get("warnings") or [])
        self.assertIsNone(exits.ru_hold())
        self.assertEqual((self.sent[-1][1], self.done[-1][1]), (before + 1, 0), "the legs held: the restart inside")

    def test_a_person_away_with_the_devices(self):
        ops.device_add(self.w.runner, self.uid, "A", access=["socks5"], via="direct", direct_ok=True)
        snapshot.bump()
        self.change("DELETE", "/api/gw/users/%s?force=1" % self.uid)
        self.assertEqual(self.socks_logins(), [])


if __name__ == "__main__":
    unittest.main()
