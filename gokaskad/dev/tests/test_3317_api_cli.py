"""3.3.7.17 Ш5 — API, CLI and MCP of the roles of the addresses (k3/handoff/SPEC-R4-mip-2026-11-02.md §5.2–5.4, §7
«Ш5», §8.1; k3/handoff/briefs/CONTRACT-3317-give.md §6, §9, §10).

The functions of lanes А and Б (``mip.set_role``, ``mip.set_give``, ``give.block``, ``give.nums``, ``ops.cfg_set`` with
``yes``) are not in this tree before their merge: the joints are tested on the contract — stubs of its signatures and
answers; what these routes and commands do themselves (the body, ``ver``, ``dry``, ``local`` / ``env``, the codes, the
words) is checked for real. «Напрямую / для выхода / разнести / сбросить» run on the real core (3.3.7.15 F12).

* the exit with an IPv6 server — «[2001:db8::2]:8443» in its name (the parser gives a vless:// one without brackets);
* CLI ``gw addresses direct|out|spread|reset`` — codes 0 / 2 / 3, ``--yes`` named with the command, nothing written
  without it; ``role``, ``give``, ``pin``, ``v6`` — the dry run first, its ``ver`` for the write, ``--dry`` only shows;
  ``gw cfg sub`` — the rows with their addresses, the user and the template (its path stays);
* the routes ``PUT …/role`` (``local`` as ``PUT …/in``: B «не принимать» over B — 409 ``via_out``, without ``local`` —
  200, REV С-1), ``PUT …/give`` (``mode`` / ``v6``, ``ip6`` of 3.3.7.15, the keys of 3.3.7.18), ``GET`` with ``give``
  and ``nums``, ``PUT cfg`` with ``yes``; Ш6 not in the tree — ``PUT …/name`` 404, no command, no MCP action (REV З-7);
* MCP — ``destructive``, ``confirm`` = the tool, the argv of the parameters; the texts RU/EN without gaps."""

import json
import os
import re
import unittest
from unittest import mock

from kaskad import errors, state
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import exits, mip, ops
from kaskad.gw import give as give_mod
from tests.fakes_gw import install_parser, write_pool
from tests.gwcase import GwCase
from tests.test_mip_s34 import A_IP, B_IP, Node, two_addresses

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "lib", "kaskad")
V6 = "2001:db8::2"
VLESS_V6 = ("vless://11111111-2222-3333-4444-555555555555@[%s]:8443?type=tcp&security=reality"
            "&pbk=8FXcm8haAt5zxGJFC6-71alFTj_LhAL5hbOx7QBE6lc&sid=80cd0a54&sni=www.microsoft.com&fp=chrome" % V6)
VER = "abcdef012345"


def _confirm(items):
    return ConflictError("Нужно подтверждение: %s. Сохранить всё равно?" % "; ".join(items),
                         data={"reason": "confirm", "need": "confirm", "consequences": list(items),
                               "devices": [], "more": 0})


class Recorder(object):
    """A stub of a write of the contract (§6): ``dry`` — {ok, dry, ver, changes, confirm}; the write without ``yes``
    while ``confirm`` is not empty — 409 ``need: "confirm"``; else {ok, text, warnings, changes, …}. Every call is
    kept with its arguments."""

    def __init__(self, ask=(), extra=None):
        self.calls, self.ask, self.extra = [], list(ask), dict(extra or {})

    def __call__(self, *a, **kw):
        self.calls.append((a, kw))
        ch = {"addr": [{"device": {"id": "d-00000001", "name": "Телефон"}, "user": {"id": "u-00000001", "name": "Мама"},
                        "before": {"n": 1, "fam": 4}, "after": {"n": 2, "fam": 4}}],
              "reissue": [{"device": {"id": "d-00000001", "name": "Телефон"},
                           "user": {"id": "u-00000001", "name": "Мама"}, "kinds": ["wg"], "hard": True}]}
        if kw.get("dry"):
            return {"ok": True, "dry": True, "ver": VER, "changes": ch, "confirm": list(self.ask)}
        if self.ask and not kw.get("yes"):
            raise _confirm(self.ask)
        return dict({"ok": True, "text": "Готово.", "warnings": [], "changes": ch}, **self.extra)


# ── the name of an exit with an IPv6 server (Ш5, SPEC-R4 §2) ───────────────

class ExitNameV6Test(GwCase):
    def test_host_port(self):
        for raw, want in (("2001:db8::2:8443", "[2001:db8::2]:8443"), ("[2001:db8::2]:8443", "[2001:db8::2]:8443"),
                          ("203.0.113.5:443", "203.0.113.5:443"), ("vpn.example.com:443", "vpn.example.com:443"),
                          ("2001:db8:", "2001:db8:"), ("2001:db8::2:84x", "2001:db8::2:84x"), ("?", "?"), ("", "")):
            self.assertEqual(exits.host_port(raw), want, raw)

    def test_the_pool_names_an_ipv6_exit_with_brackets(self):
        install_parser()
        write_pool([VLESS_V6, VLESS_V6.replace("8443?", "8444?") + "#Вена"])
        pool = dict((e["id"], e) for e in exits.pool(None))
        by_port = dict((r["host"].rsplit(":", 1)[1], r) for r in (exits.public(e) for e in pool.values()))
        self.assertEqual(by_port["8443"]["host"], "[%s]:8443" % V6)
        self.assertEqual(by_port["8443"]["name"], "VLESS · [%s]:8443" % V6)      # the parser's placeholder: no name
        self.assertEqual(by_port["8444"]["name"], "Вена")                         # the key's own name stays
        self.assertEqual(mip.exit_v6(pool[by_port["8443"]["id"]]), V6)

    def test_the_preview_of_a_copy_names_an_ipv6_exit_with_brackets(self):
        """REV-3317-Sh5 придирка 1: a lost key in the preview of a ``.kbk`` — the same «[IPv6]:порт» as the pool."""
        from kaskad import backup
        install_parser()
        self.assertEqual(backup._exit_label(VLESS_V6, {}, exits.load_parser()), "VLESS · [%s]:8443" % V6)


# ── CLI on the real core: direct, out, spread, reset (3.3.7.15 F12, Р-16) ──

class F12CliTest(Node):
    def addr(self):
        return state.load()["gateway"].get("addresses") or {}

    def test_direct(self):
        rc, doc, _ = self.run_json("gw", "addresses", "direct", B_IP)
        self.assertEqual((rc, doc["direct"]), (0, B_IP), doc)
        self.assertEqual(self.addr(), {"direct": B_IP})
        rc, doc, _ = self.run_json("gw", "addresses", "direct", "main")
        self.assertEqual((rc, doc["direct"]), (0, None))
        self.assertNotIn("addresses", state.load()["gateway"])
        rc, doc, _ = self.run_json("gw", "addresses", "direct", "2001:db8::1")
        self.assertEqual(rc, errors.USAGE, doc)
        rc, doc, _ = self.run_json("gw", "addresses", "direct", "85.143.0.99")
        self.assertEqual((rc, doc["data"]["reason"]), (errors.CONFLICT, "address_not_here"))

    def test_out_asks_with_the_command_and_writes_with_yes(self):
        rc, doc, _ = self.run_json("gw", "addresses", "out", A_IP, "off")             # exits go from the route's A
        self.assertEqual((rc, doc["data"]["need"]), (errors.CONFLICT, "confirm"), doc)
        self.assertIn("kaskadctl gw addresses out %s off --yes" % A_IP, doc["error"])
        self.assertNotIn("Сохранить всё равно", doc["error"])                     # the panel's words — not here
        self.assertTrue(doc["data"]["consequences"])
        self.assertNotIn("addresses", state.load()["gateway"])                    # nothing written
        rc, doc, _ = self.run_json("gw", "addresses", "out", A_IP, "off", "--yes")
        self.assertEqual((rc, doc["out"], doc["direct"]), (0, [B_IP], B_IP), doc)
        rc, _, err = self.run_cli("gw", "addresses", "out", A_IP, "maybe")
        self.assertEqual(rc, errors.USAGE)

    def test_spread_dry_then_yes(self):
        before = json.dumps(state.load(), sort_keys=True)
        rc, out, _ = self.run_cli("gw", "addresses", "spread", "--dry")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)       # the dry run writes nothing
        rc, doc, _ = self.run_json("gw", "addresses", "spread")
        self.assertEqual((rc, doc["data"]["need"]), (errors.CONFLICT, "confirm"), doc)
        self.assertIn("kaskadctl gw addresses spread --yes", doc["error"])
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)
        rc, doc, _ = self.run_json("gw", "addresses", "spread", "--yes")
        self.assertEqual(rc, 0, doc)
        self.assertTrue(doc["moves"])
        self.assertEqual(sorted(set(m["src"] for m in doc["moves"]) | {A_IP}), sorted({A_IP, B_IP}))

    def test_reset(self):
        self.ok("gw", "addresses", "direct", B_IP)
        rc, doc, _ = self.run_json("gw", "addresses", "reset")
        self.assertEqual(rc, 0, doc)
        self.assertNotIn("addresses", state.load()["gateway"])

    def test_english(self):
        with mock.patch.dict(os.environ, {"KASKAD_LANG": "en"}):
            rc, doc, _ = self.run_json("gw", "addresses", "out", A_IP, "off")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("repeat with --yes: kaskadctl gw addresses out", doc["error"])


# ── CLI on the contract: role, give, pin, v6 (CONTRACT §5, §6) ──────────────

class ContractCliTest(Node):
    def stub(self, obj, name, fn):
        p = mock.patch.object(obj, name, fn, create=True)
        p.start()
        self.addCleanup(p.stop)
        return fn

    def test_role_dry_first_then_the_write_with_its_ver(self):
        rec = self.stub(mip, "set_role", Recorder(ask=["На адресе 2 ещё 1 устройство с файлами"]))
        with mock.patch.dict(os.environ, {"SSH_CONNECTION": "192.0.2.9 50000 %s 22" % B_IP}):
            rc, doc, _ = self.run_json("gw", "addresses", "role", B_IP, "reserve")
        self.assertEqual((rc, doc["data"]["need"]), (errors.CONFLICT, "confirm"), doc)
        self.assertIn("kaskadctl gw addresses role %s reserve --yes" % B_IP, doc["error"])
        (a1, k1), (a2, k2) = rec.calls
        self.assertEqual((a1[1:], k1.get("dry")), ((B_IP, "reserve"), True))
        self.assertEqual((a2[1:], k2.get("want_ver"), k2.get("yes"), k2.get("dry")), ((B_IP, "reserve"), VER, False,
                                                                                      None))
        for kw in (k1, k2):                      # REV С-1: the CLI passes no env (the core reads SSH_CONNECTION)
            self.assertNotIn("env", kw)
            self.assertNotIn("local", kw)
            self.assertFalse(kw.get("panel"))
        rec.calls[:] = []
        rc, out, _ = self.run_cli("gw", "addresses", "role", B_IP, "reserve", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertTrue(rec.calls[-1][1]["yes"])
        self.assertIn("«Телефон» (Мама): адрес 1 → адрес 2", out)
        self.assertIn("старые не подключатся", out)
        rec.calls[:] = []
        rc, out, _ = self.run_cli("gw", "addresses", "role", B_IP, "off", "--dry")
        self.assertEqual((rc, len(rec.calls)), (0, 1), out)
        self.assertIn("Что изменится (ничего не записано):", out)
        self.assertIn("Запись спросит подтверждение (--yes):", out)
        rc, _, _ = self.run_cli("gw", "addresses", "role", B_IP, "maybe")
        self.assertEqual(rc, errors.USAGE)

    def test_english(self):
        self.stub(mip, "set_role", Recorder(ask=["Address 2 still has 1 device with files"]))
        with mock.patch.dict(os.environ, {"KASKAD_LANG": "en"}):
            rc, out, _ = self.run_cli("gw", "addresses", "role", B_IP, "reserve", "--dry")
            rc2, doc, _ = self.run_json("gw", "addresses", "role", B_IP, "reserve")
        self.assertEqual((rc, rc2), (0, errors.CONFLICT))
        for w in ("What changes (nothing written):", "The address changes for 1 device:", "address 1 → address 2",
                  "the old ones will not connect, issue again", "The write will ask for a confirmation (--yes):"):
            self.assertIn(w, out)
        self.assertIn("repeat with --yes: kaskadctl gw addresses role %s reserve --yes" % B_IP, doc["error"])
        # names of people and devices are data, the fake adapter of the tests is titled in Russian; the rest — English
        self.assertNotRegex(re.sub(r"“[^”]*”|\([^)]*\)|Тестовый вход \w+", "", out), "[А-Яа-яЁё]")

    def test_give(self):
        rec = self.stub(mip, "set_give", Recorder())
        rc, _, _ = self.run_cli("gw", "addresses", "give")
        self.assertEqual((rc, rec.calls), (errors.USAGE, []))
        rc, doc, _ = self.run_json("gw", "addresses", "give", "--mode", "all", "--v6", "auto")
        self.assertEqual(rc, 0, doc)
        self.assertEqual([(k["mode"], k["v6"], k.get("dry"), k.get("want_ver")) for _a, k in rec.calls],
                         [("all", "auto", True, None), ("all", "auto", None, VER)])
        rc, _, _ = self.run_cli("gw", "addresses", "give", "--mode", "some")
        self.assertEqual(rc, errors.USAGE)

    def test_pin_and_v6_go_to_the_section_addr(self):
        rec = self.stub(ops, "cfg_set", Recorder())
        rc, out, _ = self.run_cli("gw", "addresses", "pin", "device:d-00000001", "n:2")
        self.assertEqual(rc, 0, out)
        (a1, k1), (a2, k2) = rec.calls
        self.assertEqual((a1[1:], k1), (("device", "d-00000001", "addr"), {"value": {"pin": "n:2"}, "dry": True}))
        self.assertEqual((a2[1:], k2), (("device", "d-00000001", "addr"), {"value": {"pin": "n:2"}, "want_ver": VER}))
        self.assertIn("«Телефон»: закреплён адрес 2.", out)
        rec.calls[:] = []
        self.ok("gw", "addresses", "pin", "user:Мама", "inherit")
        self.assertEqual(rec.calls[0][0][1:3] + (rec.calls[0][1]["value"],), ("user", "u-00000001", {"pin": None}))
        rec.calls[:] = []
        self.ok("gw", "addresses", "v6", "u-00000002", "off")
        self.assertEqual(rec.calls[-1][1]["value"], {"v6": "off"})
        for bad in ("n:0", "n:9x", "a2", "n:10000", "n:2\n", "host "):
            rec.calls[:] = []
            rc, _, _ = self.run_cli("gw", "addresses", "pin", "device:d-00000001", bad)
            self.assertEqual((rc, rec.calls), (errors.USAGE, []), bad)
        rc, _, _ = self.run_cli("gw", "addresses", "pin", "device:d-99999999", "n:2")
        self.assertNotEqual(rc, 0)

    def test_pin6_asks_and_yes_is_passed(self):
        rec = self.stub(ops, "cfg_set", Recorder(ask=["Устройство без IPv6 не подключится."]))
        rc, doc, _ = self.run_json("gw", "addresses", "pin", "device:d-00000001", "n:3")
        self.assertEqual((rc, doc["data"]["need"]), (errors.CONFLICT, "confirm"))
        self.assertIn("kaskadctl gw addresses pin device:d-00000001 n:3 --yes", doc["error"])
        self.assertNotIn("yes", rec.calls[-1][1])                 # without --yes — the call of 3.3.7.16 (no key)
        self.ok("gw", "addresses", "pin", "device:d-00000001", "n:3", "--yes")
        self.assertIs(rec.calls[-1][1]["yes"], True)

    def test_status_json_gets_give_and_nums(self):
        blk = {"mode": "mix", "mode_src": "default", "v6": "off", "v6_src": "auto",
               "host": {"n": 1, "fam": 4, "ip": A_IP, "host": None}, "warn": [],
               "items": [{"n": 1, "fam": 4, "ip": A_IP, "acts": True, "why": None, "users": 2, "pinned": 0, "files": 1},
                         {"n": 2, "fam": 4, "ip": B_IP, "acts": False, "why": "no_route", "users": 0, "pinned": 1,
                          "files": 0}], "seen": None}
        nums = {"next": 3, "items": [{"ip": A_IP, "n": 1}, {"ip": B_IP, "n": 2}]}
        with mock.patch.object(give_mod, "block", lambda st, m, doc=None: blk), \
                mock.patch.object(give_mod, "nums", lambda st: nums):
            rc, doc, _ = self.run_json("gw", "addresses")
            out, _ = self.ok("gw", "addresses")
        self.assertEqual((rc, doc["give"], doc["nums"]), (0, blk, nums))
        self.assertIn("Выдача: микс по пользователям; строки IPv6 — нет.", out)
        self.assertIn("адрес 2 — %s: пользователей 0, закреплений 1, устройств с файлами 0" % B_IP, out)
        rc, doc, _ = self.run_json("gw", "addresses")                  # the real give.py of Ш1: the contract's shape
        self.assertEqual(rc, 0, doc)
        self.assertLessEqual({"mode", "v6", "items", "warn"}, set(doc["give"]))
        self.assertIsInstance(doc["nums"], dict)

    def test_a_broken_block_of_the_giving_does_not_break_the_status(self):
        """REV-3317-Sh5 З-3: ``give.block`` fails — ``give: null``, a warning, the rest of 3.3.7.16 as it is (rc 0):
        this reading is the way to look before a way back. Not a word of the core — no text of the exception."""
        def broken(st, m, doc=None):
            raise KaskadError("битое состояние выдачи")
        with mock.patch.object(give_mod, "block", broken):
            rc, doc, _ = self.run_json("gw", "addresses")
            out, _ = self.ok("gw", "addresses")
        self.assertEqual((rc, doc["give"], doc["nums"]), (0, None, None))
        self.assertLessEqual({"addresses", "mip", "ok"}, set(doc))
        self.assertIn("Выдачу адресов сейчас не прочитать: битое состояние выдачи.", doc["warnings"][-1])
        self.assertIn("Выдачу адресов сейчас не прочитать: битое состояние выдачи.", out)

        def bug(st, m, doc=None):
            raise TypeError("internal detail 7f3a")
        with mock.patch.object(give_mod, "block", bug):
            rc, doc, err = self.run_json("gw", "addresses")
        self.assertEqual((rc, doc["give"]), (0, None))
        self.assertNotIn("7f3a", json.dumps(doc, ensure_ascii=False))

    def test_the_hint_to_repeat_runs_as_it_is(self):
        """REV-3317-Sh5 придирка 2: a name with a space — in quotes of the shell; an option and its value — two
        words, never one quoted word."""
        from kaskad.gw import cli_cfg
        self.stub(ops, "cfg_set", Recorder(ask=["Устройство без IPv6 не подключится."]))
        self.stub(cli_cfg, "find_target", lambda st, level, ref: {"id": "u-00000009", "name": ref})
        rc, doc, _ = self.run_json("gw", "addresses", "pin", "user:Мама Роза", "n:2")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("kaskadctl gw addresses pin 'user:Мама Роза' n:2 --yes", doc["error"])
        self.stub(mip, "set_give", Recorder(ask=["4 устройства с файлами ждут новых настроек"]))
        rc, doc, _ = self.run_json("gw", "addresses", "give", "--mode", "all", "--v6", "auto")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("kaskadctl gw addresses give --mode all --v6 auto --yes", doc["error"])


class CfgSubCliTest(Node):
    def test_user_rows_with_addresses(self):
        rec = Recorder()
        with mock.patch.object(ops, "cfg_set", rec):
            rc, out, _ = self.run_cli("gw", "cfg", "sub", "user:Мама", "--rows", "vless@n:2,awg3", "--title", "Дом")
            self.assertEqual(rc, 0, out)
            want = {"v": 2, "rows": [{"kind": "vless", "addr": "n:2"}, {"kind": "awg3", "addr": "main"}],
                    "title": "Дом"}
            self.assertEqual([(a[1:], k) for a, k in rec.calls],
                             [(("user", "u-00000001", "sub"), {"value": want, "dry": True}),
                              (("user", "u-00000001", "sub"), {"value": want, "want_ver": VER})])
            rec.calls[:] = []
            self.ok("gw", "cfg", "sub", "u-00000002", "--inherit")
            self.assertEqual(rec.calls[-1][1], {"inherit": True, "want_ver": VER})
            rec.calls[:] = []
            self.ok("gw", "cfg", "sub", "user:Мама", "--rows", "vless", "--dry")
            self.assertEqual(len(rec.calls), 1)
            for argv in (("user:Мама",), ("user:Мама", "--rows", "vless", "--inherit"),
                         ("user:Мама", "--rows", "vless@"), ("user:Мама", "--rows", "VLESS"),
                         ("device:d-00000001", "--rows", "vless"), ("user:Ма\nма", "--rows", "vless"),
                         ("user:Мама", "--inherit", "--title", "Дом")):          # REV-3317-Sh5 п. 3: not lost
                rec.calls[:] = []
                rc, _, _ = self.run_cli("gw", "cfg", "sub", *argv)
                self.assertEqual((rc, rec.calls), (errors.USAGE, []), argv)

    def test_template_keeps_its_path(self):
        from kaskad.gw import templates
        with state.locked():
            st = state.load()
            st["gateway"]["templates"] = {"items": [{"id": "t-0a0b0c", "name": "Дом", "sections": {
                "path": {"route": {"via": "pool", "fail": "block"}},
                "sub": {"v": 1, "rows": [{"kind": "vless", "addr": "main"}]}}}]}
            state.save(st)
        self.assertIsNotNone(templates.find(state.load(), "t-0a0b0c"))
        rec = Recorder()
        with mock.patch.object(ops, "template_put", rec):
            self.ok("gw", "cfg", "sub", "template:t-0a0b0c", "--rows", "wg@host")
            self.ok("gw", "cfg", "sub", "t-0a0b0c", "--inherit")
        path = {"route": {"via": "pool", "fail": "block"}}
        self.assertEqual(rec.calls[1][0][1:], ("t-0a0b0c", {"sections": {
            "path": path, "sub": {"v": 2, "rows": [{"kind": "wg", "addr": "host"}]}}}))
        self.assertEqual(rec.calls[1][1], {"want_ver": VER})
        self.assertEqual(rec.calls[3][0][2], {"sections": {"path": path}})
        rc, _, _ = self.run_cli("gw", "cfg", "sub", "template:b-home", "--rows", "wg")
        self.assertNotEqual(rc, 0)


# ── the routes (CONTRACT §9, §10) ───────────────────────────────────────────

class RouteCase(Node):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(mip, "_panel_host", lambda: ("", ""))
        p.start()
        self.addCleanup(p.stop)

    def api(self, fn, body, local=None, listener="public", query=None, ver=True):
        from kaskad.panel import api

        class Req:
            after = []

            def json(self):
                return dict(body, **({"ver": mip.addresses_ver(state.load())} if ver else {}))
        Req.listener, Req.local_ip, Req.query = listener, local, dict(query or {})
        with mock.patch.object(api, "runner", lambda: self.w.runner), mock.patch.object(api, "_changed", lambda: None):
            resp = getattr(api, fn)(Req())
        return json.loads(resp.body)

    def refused(self, fn, body, **kw):
        from kaskad.panel import routes
        try:
            self.api(fn, body, **kw)
        except routes.HttpError as e:
            return e
        except KaskadError as e:
            return routes.core_error(e)
        self.fail("%s %r: no refusal" % (fn, body))


class RoleRouteTest(RouteCase):
    def fake_role(self):
        """A spy on the real ``mip.set_role`` of Ш1 (dev-17 cb46b1cf): what the route gave it — the core decides."""
        calls = []
        real = mip.set_role

        def set_role(runner, ip, role, **kw):
            calls.append(dict(kw, ip=ip, role=role))
            return real(runner, ip, role, **kw)
        p = mock.patch.object(mip, "set_role", set_role)
        p.start()
        self.addCleanup(p.stop)
        return calls

    def test_off_over_the_address_of_the_request_is_via_out(self):
        calls = self.fake_role()
        e = self.refused("gw_addresses_role", {"ip": B_IP, "role": "off"}, local=B_IP)
        self.assertEqual((e.status, e.data["reason"]), (409, "via_out"))
        self.assertEqual((calls[-1]["local"], calls[-1]["env"], calls[-1]["panel"]), (B_IP, {}, True))
        from kaskad.i18n import tr
        self.assertEqual(calls[-1]["back"], tr("gw_mip.back_panel"))
        self.assertNotIn("addresses", state.load()["gateway"])
        got = self.api("gw_addresses_role", {"ip": B_IP, "role": "off"}, local=B_IP, listener="local")
        self.assertEqual(got["role"], "off")                       # the SSH tunnel: no ``local`` — the lock is silent
        self.assertIsNone(calls[-1]["local"])
        self.assertEqual(state.load()["gateway"]["addresses"]["in"], {"*": [A_IP]})

    def test_the_body_ver_and_dry(self):
        calls = self.fake_role()
        e = self.refused("gw_addresses_role", {"ip": B_IP, "role": "reserve"}, ver=False)
        self.assertEqual((e.status, e.code), (400, "ver_required"))
        for body in ({"ip": B_IP, "role": "maybe"}, {"ip": 5, "role": "off"}, {"role": "off"},
                     {"ip": B_IP, "role": "off", "x": 1}, {"ip": B_IP, "role": "off", "yes": "да"}):
            e = self.refused("gw_addresses_role", body)
            self.assertEqual(e.status, 400, body)
        self.assertEqual(calls, [])
        got = self.api("gw_addresses_role", {"ip": B_IP, "role": "reserve"}, query={"dry": "1"}, ver=False)
        self.assertEqual((got["dry"], sorted(got)), (True, ["changes", "confirm", "dry", "ok", "ver"]))
        self.assertTrue(calls[-1]["dry"])
        self.assertNotIn("addresses", state.load()["gateway"])

    def test_stale_ver_is_object_changed(self):
        self.fake_role()
        from kaskad.panel import api, routes

        class Req:
            listener, local_ip, query, after = "local", None, {}, []

            def json(self):
                return {"ip": B_IP, "role": "off", "ver": "0" * 12}
        with mock.patch.object(api, "runner", lambda: self.w.runner), mock.patch.object(api, "_changed", lambda: None):
            with self.assertRaises(routes.HttpError) as cm:
                api.gw_addresses_role(Req())
        self.assertEqual((cm.exception.status, cm.exception.code), (409, "object_changed"))


class GiveRouteTest(RouteCase):
    def test_mode_v6_and_the_old_ip6(self):
        rec = Recorder(ask=["4 устройства с файлами ждут новых настроек"], extra={"mode": "all", "v6": "on"})
        with mock.patch.object(mip, "set_give", rec, create=True):
            e = self.refused("gw_addresses_give", {"mode": "all"})
            self.assertEqual((e.status, e.data["need"]), (409, "confirm"))
            got = self.api("gw_addresses_give", {"mode": "all", "v6": "on", "yes": True})
            self.assertEqual((got["mode"], got["v6"]), ("all", "on"))
            self.assertEqual({k: rec.calls[-1][1][k] for k in ("mode", "v6", "yes", "panel")},
                             {"mode": "all", "v6": "on", "yes": True, "panel": True})
            got = self.api("gw_addresses_give", {"v6": "auto"}, query={"dry": "1"}, ver=False)
            self.assertTrue(got["dry"])
            n = len(rec.calls)
            for body, field in (({}, "mode"), ({"mode": "some"}, "mode"), ({"v6": "inherit"}, "v6"),
                                ({"ip6": V6, "mode": "one"}, "ip6"), ({"mode": "one", "rotate": 0}, "rotate"),
                                ({"mode": "one", "weight": 2}, "weight"), ({"mode": "one", "x": 1}, "x")):
                e = self.refused("gw_addresses_give", body)
                self.assertEqual((e.status, e.code, (e.data or {}).get("field")), (400, "field", field), body)
            self.assertEqual(len(rec.calls), n)
            from kaskad.i18n import tr
            e = self.refused("gw_addresses_give", {"mode": "one", "fallback": "x"})      # 3.3.7.18 — its own words
            self.assertEqual(e.text, tr("gw_give.err.later", field="fallback"))
            for k in ("weight", "show"):                   # give.later of Ш1 — its ready refusal (rotate — Ш10)
                e = self.refused("gw_addresses_give", {"mode": "one", k: 1})
                self.assertEqual((e.status, e.data["field"], e.text), (400, k, tr("gw_give.err.later", field=k)))
            for body in ({"mode": "one", "drop_dark": True}, {"v6": "on", "drop_dark": False},     # Ш9: alone, a bool
                         {"ip6": V6, "drop_dark": True}, {"drop_dark": 1}, {"drop_dark": "on"}):
                e = self.refused("gw_addresses_give", body)
                self.assertEqual((e.status, e.data["field"]), (400, "drop_dark"), body)
            e = self.refused("gw_addresses_give", {"ip6": V6}, query={"dry": "1"})
            self.assertEqual((e.status, (e.data or {}).get("field")), (400, "dry"))
        with mock.patch.object(mip, "set_give6", lambda runner, ip=None, yes=False, want_ver=None, panel=False:
                               {"ok": True, "give6": ip, "text": "ok", "warnings": []}):
            got = self.api("gw_addresses_give", {"ip6": None})
        self.assertIsNone(got["give6"])                             # 3.3.7.15: the same body, the same answer


class RealCoreRouteTest(RouteCase):
    """dev-17 cb46b1cf (Ш1 слит): the routes on the real ``set_role`` / ``set_give`` — 200, not 500 (Ш5 «Что осталось»)."""

    def test_give_dry_and_write(self):
        from kaskad.gw import give
        got = self.api("gw_addresses_give", {"mode": "one"}, query={"dry": "1"}, ver=False)
        self.assertEqual((got["ok"], got["dry"]), (True, True))
        self.assertEqual(give.mode(state.load()), "mix")                  # a dry run writes nothing
        got = self.api("gw_addresses_give", {"mode": "one", "yes": True})
        self.assertEqual((got["ok"], got["mode"], give.mode(state.load())), (True, "one", "one"))

    def test_role_dry_and_write(self):
        got = self.api("gw_addresses_role", {"ip": B_IP, "role": "reserve"}, query={"dry": "1"}, ver=False)
        self.assertEqual((got["ok"], got["dry"]), (True, True))
        got = self.api("gw_addresses_role", {"ip": B_IP, "role": "reserve", "yes": True}, listener="local")
        self.assertEqual((got["ok"], got["role"]), (True, "reserve"))
        from kaskad.gw import addresses, give
        self.assertEqual(give.role(state.load(), addresses.load_cache(), B_IP), "reserve")


class GetRouteTest(RouteCase):
    def get(self):
        from kaskad.panel import api

        class Req:
            query, listener, local_ip = {}, "local", None
        with mock.patch.object(api, "runner", lambda: self.w.runner):
            return json.loads(api.gw_addresses(Req()).body)

    def test_give_and_nums_by_the_contract(self):
        seen = {}

        def block(st, m, doc=None):
            seen["args"] = (st, m, doc)
            return {"mode": "mix", "items": [{"n": 1, "fam": 4, "ip": A_IP, "host": None}]}
        plain = self.get()                                           # the real give.py of Ш1
        self.assertLessEqual({"mode", "v6", "items", "warn"}, set(plain["give"]))
        with mock.patch.object(give_mod, "block", block), \
                mock.patch.object(give_mod, "nums", lambda st: {"next": 2, "items": [{"ip": A_IP, "n": 1}]}):
            got = self.get()
        for k in ("addresses", "mip", "ver"):                       # ``page`` numbers its rows by ``give.nums``
            self.assertEqual(got[k], plain[k], k)
        st, m, doc = seen["args"]
        self.assertEqual(got["give"], {"mode": "mix", "items": [{"n": 1, "fam": 4, "ip": A_IP, "host": None}]})
        self.assertEqual(got["nums"], {"next": 2, "items": [{"ip": A_IP, "n": 1}]})
        self.assertEqual(doc["addresses"], plain["addresses"])       # the document of the page, as the CLI's
        self.assertIsInstance(m, (dict, type(None)))

    @mock.patch("kaskad.gw.addresses._now", new=lambda: 1750000000)
    def test_a_broken_block_of_the_giving_still_opens_the_page(self):
        """REV-3317-Sh5 З-3: 200, ``give: null``, ``nums: null``, a warning; the keys of 3.3.7.16 as they were; an
        exception that is not of the core — no text of it to the browser."""
        # Compare two renders of the same instant, including the checked_at field.
        plain = self.get()

        def broken(st, m, doc=None):
            raise KaskadError("битое состояние выдачи")
        with mock.patch.object(give_mod, "block", broken):
            got = self.get()
        self.assertEqual((got["ok"], got["give"], got["nums"]), (True, None, None))
        self.assertEqual(dict((k, v) for k, v in got.items() if k not in ("give", "nums", "warnings")),
                         dict((k, v) for k, v in plain.items() if k not in ("give", "nums", "warnings")))
        self.assertIn("битое состояние выдачи", got["warnings"][-1])

        def bug(st, m, doc=None):
            raise KeyError("internal detail 7f3a")
        import io
        with mock.patch.object(give_mod, "block", bug), mock.patch("sys.stderr", io.StringIO()) as err:
            got = self.get()
        self.assertIsNone(got["give"])
        self.assertNotIn("7f3a", json.dumps(got, ensure_ascii=False))
        self.assertEqual(err.getvalue(), "kaskad: give.block: KeyError\n")     # the journal: the kind, not the text


class CfgRouteTest(RouteCase):
    def test_yes_reaches_cfg_set_only_when_true(self):
        from kaskad.panel import api, routes
        rec = Recorder()

        def put(body, query=None):
            class Req:
                listener, local_ip, after = "local", None, []

                def json(self):
                    return dict(body)
            Req.query = dict(query or {})
            Req.match = re.match(api._CFG, "/api/gw/cfg/device/d-00000001")
            with mock.patch.object(api, "runner", lambda: self.w.runner), \
                    mock.patch.object(api, "_changed", lambda: None), mock.patch.object(ops, "cfg_set", rec):
                return api.gw_cfg_set(Req())
        from kaskad.gw import cfg
        p = mock.patch.object(cfg, "SECTIONS", tuple(cfg.SECTIONS) + ("addr",))    # Б, Ш3 (CONTRACT §11)
        p.start()
        self.addCleanup(p.stop)
        put({"section": "addr", "value": {"pin": "n:2"}, "ver": VER, "yes": True})
        self.assertIs(rec.calls[-1][1]["yes"], True)
        put({"section": "addr", "value": {"pin": "n:2"}, "ver": VER})
        self.assertNotIn("yes", rec.calls[-1][1])                    # the call of 3.3.7.16
        with self.assertRaises(routes.HttpError) as cm:
            put({"section": "addr", "value": {"pin": "n:2"}, "ver": VER, "yes": "да"})
        self.assertEqual(cm.exception.status, 400)

    def test_names_are_not_here(self):
        from kaskad.panel import api, routes
        self.assertFalse(api.has_names())
        r, _ = routes.find("PUT", "/api/gw/addresses/name")
        self.assertIsNone(r)                                         # 404, as any unknown path
        rc, _, err = self.run_cli("gw", "addresses", "name", A_IP, "a.example.com")
        self.assertEqual(rc, errors.USAGE, err)
        acts = json.load(open(os.path.join(LIB, "mcp", "actions.json"), encoding="utf-8"))["actions"]
        self.assertNotIn("gateway_addresses_name", acts)


# ── MCP (§5.4) and the texts ─────────────────────────────────────────────────

NEW_TOOLS = ("gateway_addresses_role", "gateway_addresses_give", "gateway_addresses_pin", "gateway_addresses_v6",
             "gateway_direct", "gateway_out", "gateway_spread", "gateway_addresses_reset", "sub_recipe_set")


class McpTest(unittest.TestCase):
    def test_catalog(self):
        from tests.test_mcp import ACTIONS
        a = ACTIONS["actions"]
        for name in NEW_TOOLS:
            t = a[name]
            self.assertEqual((t["destructive"], t["readonly"], t["confirm"]), (True, False, "@tool"), name)
            for lang in ("ru", "en"):
                self.assertTrue(0 < len(t["description"][lang]) <= 600, (name, lang))
            self.assertNotIn("--yes", t.get("args") or [], name)          # yes — only after the human agreed
        self.assertEqual(a["gateway_addresses_role"]["cmd"], ["gw", "addresses", "role"])
        self.assertEqual(a["sub_recipe_set"]["cmd"], ["gw", "cfg", "sub"])
        self.assertEqual(a["sub_recipe_set"]["one_of"], [["rows", "inherit"]])

    def test_every_new_tool_says_its_way_back(self):
        """REV-3317-Sh5 С-1, З-1 (SPEC-R4 §5.4 «с путём назад»): a role comes back by itself or by
        ``gateway_addresses_in all=true`` — never by reset, which leaves «Приём» as it is (``mip.reset_roles``)."""
        from tests.test_mcp import ACTIONS
        a = ACTIONS["actions"]
        back = {"ru": "Назад — ", "en": "Back — "}
        for lang in ("ru", "en"):
            d = dict((n, a[n]["description"][lang]) for n in NEW_TOOLS)
            for name in NEW_TOOLS:
                if name != "gateway_addresses_reset":
                    self.assertIn(back[lang], d[name], (name, lang))
            role = d["gateway_addresses_role"].split(back[lang], 1)[1]
            self.assertIn("gateway_addresses_in all=true", role, lang)
            self.assertNotIn("gateway_addresses_reset", role, lang)
            self.assertIn("gateway_addresses_in all=true", d["gateway_addresses_reset"], lang)
            self.assertNotRegex(d["gateway_addresses_reset"], "Путь назад|[Tt]he way back", lang)
            for name, how in (("gateway_addresses_give", "mode=mix, v6=auto"), ("gateway_addresses_pin", "value=inherit"),
                              ("gateway_addresses_v6", "value=inherit"), ("sub_recipe_set", "inherit=true")):
                self.assertIn(back[lang] + how, d[name], (name, lang))
        self.assertIn("give — accept and hand out", ACTIONS["param_types"]["addr_role"]["description"]["en"])   # п. 5

    def test_argv(self):
        from tests.test_mcp import McpCase, call

        class Case(McpCase):
            def runTest(self):
                pass
        c = Case()
        c.setUp()
        try:
            s = c.run_session([
                call(1, "gateway_addresses_role", {"ip": B_IP, "role": "reserve", "dry": True,
                                                   "confirm": "gateway_addresses_role"}),
                call(2, "gateway_addresses_role", {"ip": V6, "role": "give", "yes": True,
                                                   "confirm": "gateway_addresses_role"}),
                call(3, "gateway_addresses_give", {"mode": "mix", "v6": "off", "confirm": "gateway_addresses_give"}),
                call(4, "gateway_addresses_pin", {"target": "device:d-00000001", "value": "n:2",
                                                  "confirm": "gateway_addresses_pin"}),
                call(5, "gateway_addresses_v6", {"target": "user:u-00000001", "value": "inherit",
                                                 "confirm": "gateway_addresses_v6"}),
                call(6, "gateway_out", {"ip": A_IP, "on": "off", "yes": True, "confirm": "gateway_out"}),
                call(7, "gateway_direct", {"ip": "main", "confirm": "gateway_direct"}),
                call(8, "gateway_spread", {"dry": True, "confirm": "gateway_spread"}),
                call(9, "gateway_addresses_reset", {"confirm": "gateway_addresses_reset"}),
                call(10, "sub_recipe_set", {"target": "user:u-00000001", "rows": "vless@n:2,awg3", "title": "Дом",
                                            "confirm": "sub_recipe_set"}),
                call(11, "gateway_addresses_role", {"ip": B_IP, "role": "off"}),                    # no confirm
                call(12, "gateway_addresses_pin", {"target": "device:d-00000001", "value": "n:0",
                                                   "confirm": "gateway_addresses_pin"}),
                call(13, "sub_recipe_set", {"target": "user:u-00000001", "confirm": "sub_recipe_set"}),
                call(14, "gateway_addresses_role", {"ip": "-x", "role": "off", "confirm": "gateway_addresses_role"})])
            for n in (11, 12, 13, 14):
                self.assertEqual(s.error(n)["code"], -32602, n)
            self.assertEqual([x["argv"] for x in s.calls], [
                ["gw", "addresses", "role", B_IP, "reserve", "--dry", "--json"],
                ["gw", "addresses", "role", V6, "give", "--yes", "--json"],
                ["gw", "addresses", "give", "--mode=mix", "--v6=off", "--json"],
                ["gw", "addresses", "pin", "device:d-00000001", "n:2", "--json"],
                ["gw", "addresses", "v6", "user:u-00000001", "inherit", "--json"],
                ["gw", "addresses", "out", A_IP, "off", "--yes", "--json"],
                ["gw", "addresses", "direct", "main", "--json"],
                ["gw", "addresses", "spread", "--dry", "--json"],
                ["gw", "addresses", "reset", "--json"],
                ["gw", "cfg", "sub", "user:u-00000001", "--rows=vless@n:2,awg3", "--title=Дом", "--json"]])
        finally:
            c.tearDown()


class TextsTest(unittest.TestCase):
    def test_every_key_of_the_new_commands_is_in_both_languages(self):
        cat = dict((lang, json.load(open(os.path.join(LIB, "i18n", "catalog", lang, "gw_cli.json"), encoding="utf-8")))
                   for lang in ("ru", "en"))
        self.assertEqual(sorted(cat["ru"]), sorted(cat["en"]))
        src = "".join(open(os.path.join(LIB, "gw", f), encoding="utf-8").read() for f in ("cli_addr.py", "cli_cfg.py"))
        used = set(k for k in re.findall(r'"(gw_cli\.(?:help|addr|sub)\.[a-z0-9_]+)', src) if not k.endswith("_"))
        prefixed = set(re.findall(r'"(gw_cli\.addr\.(?:mode|v6)_)"', src))
        self.assertGreater(len(used), 30)
        for key in used:
            self.assertIn(key, cat["ru"], key)
        for p in prefixed | {"gw_cli.addr.mode_", "gw_cli.addr.v6_", "gw_cli.sub.head_", "gw_cli.sub.done_inherit_"}:
            for tail in {"gw_cli.addr.mode_": ("one", "mix", "all"), "gw_cli.addr.v6_": ("on", "off"),
                         "gw_cli.sub.head_": ("user", "template"),
                         "gw_cli.sub.done_inherit_": ("user", "template")}.get(p, ()):
                self.assertIn(p + tail, cat["en"], p + tail)
        for field in ("pin", "v6"):
            for how in ("set", "inherit"):
                self.assertIn("gw_cli.addr.%s_%s" % (field, how), cat["en"])
        for lang in ("ru", "en"):
            for k, v in cat[lang].items():
                if k.startswith(("gw_cli.addr.", "gw_cli.sub.")):
                    self.assertNotRegex(v, r"\.ru\b|\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b", k)    # no real domains, no IPs
        # REV-3317-Sh5 придирка 4: reset takes the pins of the levels too (CONTRACT §6) — the help says so
        for lang, word in (("ru", "закрепления"), ("en", "pinned")):
            self.assertIn(word, cat[lang]["gw_cli.help.addresses_reset"], lang)


if __name__ == "__main__":
    unittest.main()
