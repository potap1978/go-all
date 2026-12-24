"""TrustTunnel, step В4а (handoff/SPEC-TT-2026-11-02.md §6.1–§6.5, §3.6, §8 «В4»; «Перенос находок» В4): the surfaces
without the panel — ``kaskadctl gw tt show|cert-sync|watch``, ``gw tt-ok``, ``gw tt-down`` (the ban of the sidecars,
REV-3317-TT-V1 З-6), ``GET /api/gw/tt``, MCP, the bot, the web wizard, QR of ``tt://`` (REV-3317-TT-V3 З-1), the places
of ``XRAY_BRIDGED`` (panel/scheme.py, gw/inlog.py, rules/apply.py, gw/hostpeople.py) and the grep of every use of the
constants of the xray kinds; ``kept_note`` on a disk that refuses the note (REV-3317-TT-V2 №5); ``watch`` at «kept» —
code 0 and one line (REV-3317-TT-V2 №2)."""

import ast
import contextlib
import copy
import importlib.machinery
import io
import json
import os
import re
import shutil
import subprocess
import sys
import types
import unittest
from unittest import mock

from kaskad import cli, qr, state, util
from kaskad.gw import model, registry
from kaskad.gw.inbounds import tt as ttm
from tests.gw.test_tt_inbound import TtCase, ttdev

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIB = os.path.join(ROOT, "lib", "kaskad")
KNOWN = model.INBOUND_KINDS                    # «tt» — a known kind since the joint С-3


def run_cli(argv, env=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.dict(os.environ, env or {}):
        try:
            rc = cli.main(argv)
        except SystemExit as e:
            rc = e.code
    return rc, out.getvalue(), err.getvalue()


def fake_sni443(check):
    mod = types.ModuleType("kaskad.gw.sni443")
    mod.__spec__ = importlib.machinery.ModuleSpec("kaskad.gw.sni443", None)
    mod.check = check
    mod.off = lambda runner: None
    return mock.patch.dict(sys.modules, {"kaskad.gw.sni443": mod})


class SurfaceCase(TtCase):
    def setUp(self):
        super().setUp()
        p = mock.patch("kaskad.sysrun.default_runner", lambda *a, **k: self.runner)
        p.start()
        self.addCleanup(p.stop)

    def save(self):
        state.save(self.st)

    def secrets_text(self):
        """Everything secret the inbound holds: the passwords, the key of the self-signed pair."""
        return [v for k, v in self.sec.items() if isinstance(v, str) and (".tt.password" in k or k == ttm.SELF_KEY)]

    def assert_no_secret(self, text):
        for v in self.secrets_text():
            self.assertNotIn(v.strip()[:40], text)
        self.assertNotIn("PRIVATE KEY", text)
        self.assertNotIn("tt://", text)


# ── kept_note / watch_note on a disk that refuses the note (REV-3317-TT-V2 №5) ──────────────────────────

class OnceNoteTest(TtCase):
    def test_a_note_that_cannot_be_written_is_not_new(self):
        os.makedirs(self.path("/etc/kaskad/gw/tt"))
        with mock.patch.object(util, "atomic_write", side_effect=OSError(30, "Read-only file system")):
            self.assertEqual([ttm.kept_note("x"), ttm.kept_note("x")], [False, False])
            self.assertEqual([ttm.watch_note("y"), ttm.watch_note("y")], [False, False])
        self.assertEqual([ttm.kept_note("x"), ttm.kept_note("x")], [True, False])      # writable again: once
        self.assertEqual(oct(self.mode("/etc/kaskad/gw/tt/tls-kept")), oct(0o600))
        self.assertEqual([ttm.kept_note(""), ttm.kept_note("x")], [False, True])      # "" forgets it


# ── tt.show / kaskadctl gw tt show / GET /api/gw/tt ──────────────────────────────────────────────────────

class ShowTest(SurfaceCase):
    def test_not_installed(self):
        del self.st["gateway"]["inbounds"]["tt"]
        res = ttm.show(self.runner, self.st)
        self.assertEqual((res["installed"], res["down"], res["shared443"]), (False, None, False))
        self.assertNotIn("port", res)

    def test_the_card_has_what_the_spec_lists_and_no_secret(self):
        self.apply()
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN):
            res = ttm.show(self.runner, self.st)
        self.assertTrue(res["known"])
        self.assertEqual((res["installed"], res["enabled"], res["wanted"], res["running"]), (True, True, True, True))
        self.assertEqual((res["port"], res["h3"], res["on443"], res["devices"]), (24443, True, False, 2))
        self.assertEqual(res["ports_view"], [{"proto": "tcp", "port": "24443"}, {"proto": "udp", "port": "24443"}])
        self.assertEqual(res["ver"], "1.1.0")
        c = res["cert"]
        self.assertEqual((c["mode"], c["pref"], c["domain"], c["fp"]), ("self", "auto", "", self.rec()["self_fp"]))
        self.assertRegex(c["until"], r"^20\d\d-\d\d-\d\dT")                   # the copy the server reads
        self.assertGreater(c["days_left"], 3000)
        self.assertEqual(res["udp"], "shared")                                # both devices: the default route
        self.assertTrue(res["watch"])
        self.assertFalse(res["hook"])
        self.assertIn(ttm.tr("gw_in_tt.udp_on"), res["notes"])
        self.assert_no_secret(json.dumps(res, ensure_ascii=False))
        self.assertTrue(self.secrets_text())                                  # the check above had something to find

    def test_host443_is_the_name_of_the_node_on_443(self):
        """3.3.7.17 В4б: окно «Настройки: TrustTunnel» показывает имя «На 443» до переключателя — метка.домен из
        tt.show; без домена — пусто (метка есть с установки, имени без домена нет)."""
        self.apply()
        res = ttm.show(self.runner, self.st)
        self.assertEqual(res["host443"], "")
        self.site()
        self.apply()
        lb = ttm.TtInbound().label(self.st)
        self.assertTrue(lb)
        self.assertEqual(ttm.show(self.runner, self.st)["host443"], lb + ".vpn.example.com")

    def test_udp_closed_on_different_paths_and_the_domain(self):
        self.st["gateway"]["devices"][1]["route"] = {"via": "direct", "fail": "block"}
        self.site()
        self.apply()
        res = ttm.show(self.runner, self.st)
        self.assertEqual(res["udp"], "closed")
        self.assertIn(ttm.tr("gw_in_tt.udp_mixed"), res["notes"])
        self.assertEqual((res["cert"]["mode"], res["cert"]["domain"], res["cert"]["fp"]), ("domain", "vpn.example.com", ""))
        self.assertTrue(res["hook"])

    def test_shared443_on_gives_no_warnings(self):
        """REV-3317-TT-V4b №1 (сверка координатора): включённый общий 443 — штатное состояние: warnings пустые, иначе
        у строки TrustTunnel в «Протоколах» постоянная ⚠ (панель рисует ⚠ по warnings)."""
        self.site()
        self.apply()
        self.write(ttm.SNI443_FILE, json.dumps({"on": True}))
        res = ttm.show(self.runner, self.st)
        self.assertTrue(res["shared443"])
        self.assertEqual(res["warnings"], [])

    def test_kept_and_down_are_warnings_shared443_is_not(self):
        self.site()
        self.apply()
        self.put_site("other")
        self.apply()                                          # «kept»: the copy serves on, its error remembered
        ttm.set_down_ban(self.st, now=1762000000)
        self.write(ttm.SNI443_FILE, json.dumps({"on": True}))
        res = ttm.show(self.runner, self.st)
        self.assertEqual(res["down"], {"at": 1762000000})
        self.assertTrue(res["shared443"])
        self.assertTrue(res["cert"]["kept"])
        self.assertEqual(len(res["warnings"]), 2, res["warnings"])        # снят перед откатом + прежний сертификат, и всё
        w = " ".join(res["warnings"])
        self.assertIn(ttm.tr("gw_tt_cli.warn.down"), w)
        self.assertIn(res["cert"]["kept"], w)
        # REV-3317-TT-V4b №1: общий 443 — штатное состояние, не ⚠ строки «Протоколов»; фраза про откат — одна строка
        # из булева shared443 (CLI, SSH-меню), в панели — в «Домен и сайт»
        self.assertNotIn("shared443 off", w)
        from kaskad.gw import cli_tt
        lines = cli_tt.show_lines(res)
        self.assertEqual(sum("shared443 off" in x for x in lines), 1)
        self.assertIn(ttm.tr("gw_tt_cli.show.shared443"), lines)

    def test_cli_show_text_and_json(self):
        self.apply()
        self.save()
        rc, out, _ = run_cli(["gw", "tt", "show", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["port"], 24443)
        rc, out, _ = run_cli(["gw", "tt", "show"])
        self.assertEqual(rc, 0)
        self.assertIn("TrustTunnel — вкл., работает, порт 24443/tcp, 24443/udp, устройств: 2", out)
        self.assertIn("HTTP/3 (UDP): да", out)
        self.assertIn("Сертификат: самоподписанный, отпечаток %s…" % self.rec()["self_fp"][:16], out)
        self.assertIn("общим путём устройств TrustTunnel", out)
        self.assert_no_secret(out)

    def test_panel_route_is_the_same_shape_admin_only_and_runs(self):
        from kaskad import panel
        from kaskad.panel import routes
        self.assertIn("kaskad.gw.inbounds.tt_panel", panel.MODULES)
        import kaskad.gw.inbounds.tt_panel  # noqa: F401 — registers the route
        r, m = routes.find("GET", "/api/gw/tt")
        self.assertEqual((r.auth, r.runs), ("admin", True))
        self.apply()
        self.save()
        with mock.patch("kaskad.panel.api.runner", lambda: self.runner):
            resp = r.handler(routes.Request("GET", "/api/gw/tt", match=m))
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body, json.loads(json.dumps(ttm.show(self.runner, state.load()))))
        self.assert_no_secret(resp.body.decode("utf-8"))


# ── cert-sync and watch: codes and «once» (REV-3317-TT-V2 №2) ───────────────────────────────────────────

class CertCliTest(SurfaceCase):
    def kept(self):
        self.site()
        self.apply()
        self.put_site("other")
        self.apply()
        self.save()

    def test_watch_at_kept_is_zero_and_says_it_once(self):
        self.kept()
        got = [run_cli(["gw", "tt", "watch", "--quiet"]) for _ in range(3)]
        self.assertEqual([rc for rc, _, _ in got], [0, 0, 0])
        said = [o for _, o, _ in got]
        self.assertIn(ttm.tr("gw_tt_cli.watch.cert_kept", error="").rstrip(), said[0])
        self.assertEqual(said[1:], ["", ""])
        self.put_site("le2")                                   # a fitting pair: taken and said
        rc, out, _ = run_cli(["gw", "tt", "watch", "--quiet"])
        self.assertEqual((rc, out.strip()), (0, ttm.tr("gw_tt_cli.watch.copied")))
        rc, out, _ = run_cli(["gw", "tt", "watch", "--quiet"])
        self.assertEqual((rc, out), (0, ""))

    def test_cert_sync_at_kept_fails_loudly(self):
        self.kept()
        rc, out, err = run_cli(["gw", "tt", "cert-sync", "--quiet"])
        self.assertEqual((rc, out), (1, ""))
        self.assertIn(ttm.tr("gw_tt_cli.cert.kept", error="").rstrip(), err)
        rc, out, _ = run_cli(["gw", "tt", "cert-sync", "--json"])
        self.assertEqual((rc, json.loads(out)["action"]), (1, "kept"))

    def test_cert_sync_takes_only_a_lineage_of_certbot(self):
        self.site()
        self.apply()
        self.save()
        live = self.path("/etc/letsencrypt/live/vpn.example.com")
        os.makedirs(live)
        for name, src in (("fullchain.pem", "le2.pem"), ("privkey.pem", "le2.key")):
            with open(os.path.join(ROOT, "tests", "fixtures", "site", src), "rb") as f, \
                    open(os.path.join(live, name), "wb") as g:
                g.write(f.read())
        # the same name elsewhere — not a lineage of certbot: nothing taken (the basename alone passed before)
        evil = self.path("/tmp/x/vpn.example.com")
        os.makedirs(os.path.dirname(evil))
        os.symlink(live, evil)
        before = self.read("/opt/kaskad/gw/tt/tls/cert.pem")
        rc, out, _ = run_cli(["gw", "tt", "cert-sync", "--json"], env={"RENEWED_LINEAGE": evil})
        self.assertEqual((rc, json.loads(out).get("skipped")), (0, "lineage"))
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), before)
        rc, out, _ = run_cli(["gw", "tt", "cert-sync", "--quiet"], env={"RENEWED_LINEAGE": live + "/"})
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), ttm.tr("gw_tt_cli.cert.reloaded"))
        with open(os.path.join(live, "fullchain.pem"), encoding="utf-8") as f:
            self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), f.read())

    def test_watch_says_a_failing_shared_443_once_and_never_fails(self):
        self.apply()
        self.save()
        calls = []

        def check(runner):
            calls.append(runner)
            raise RuntimeError("nginx stream: no such unit")
        with fake_sni443(check):
            got = [run_cli(["gw", "tt", "watch", "--quiet"]) for _ in range(2)]
        self.assertEqual(len(calls), 2)
        self.assertEqual([rc for rc, _, _ in got], [0, 0])
        self.assertIn("nginx stream: no such unit", got[0][1])
        self.assertEqual(got[1][1], "")
        with fake_sni443(lambda runner: {"ok": True, "action": "same"}):
            rc, out, _ = run_cli(["gw", "tt", "watch", "--quiet"])
        self.assertEqual((rc, out), (0, ""))
        self.assertFalse(os.path.exists(self.path(ttm.WATCH_NOTE)))         # the trouble is over: forgotten


# ── tt-ok ────────────────────────────────────────────────────────────────────────────────────────────────

class OkTest(SurfaceCase):
    def test_only_a_version_that_runs_tt(self):
        with mock.patch.object(model, "INBOUND_KINDS", tuple(k for k in KNOWN if k != "tt")):
            self.assertEqual(run_cli(["gw", "tt-ok"])[0], 5)                  # a version without tt: never starts
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN):
            self.assertEqual(run_cli(["gw", "tt-ok"])[:2], (0, ""))
            with mock.patch.object(registry, "get", lambda kind: None):
                self.assertEqual(run_cli(["gw", "tt-ok"])[0], 5)
        for unit in self.ad.unit_texts(self.runner, self.st).values():
            self.assertIn("ExecCondition=+%s gw tt-ok" % ttm.paths.kaskadctl(), unit)
        self.assertIn("ExecCondition=+%s gw tt-ok" % ttm.paths.kaskadctl(), ttm.watch_texts()[ttm.WATCH_SERVICE])


# ── tt-down: the ban of the sidecars (REV-3317-TT-V1 З-6) ───────────────────────────────────────────────

class DownCliTest(SurfaceCase):
    def test_ban_under_the_lock_then_down_then_apply(self):
        self.apply()
        self.save()
        seen = {"downs": []}

        def down(runner, purge=False):
            seen["downs"].append(state.load()["gateway"])            # the ban is on the disk BEFORE anything stops
            seen["purge"] = purge
            return {"ok": True, "done": ["server"], "warnings": []}

        def apply_all(runner):
            seen["apply"] = state.load()["gateway"]
            return {"warnings": []}
        with mock.patch.object(ttm, "down", down), mock.patch("kaskad.gw.ops.apply_all", apply_all):
            rc, out, _ = run_cli(["gw", "tt-down", "--json"])
        res = json.loads(out)
        self.assertEqual((rc, res["ok"], res["banned"], res["applied"]), (0, True, True, True))
        self.assertFalse(seen["purge"])
        self.assertEqual(len(seen["downs"]), 1)                       # one stop, and only under the ban
        for g in (seen["downs"][0], seen["apply"]):
            self.assertIsInstance(g["tt_down"]["at"], int)
            self.assertIs(g["inbounds"]["tt"]["enabled"], False)
        st = state.load()
        self.assertTrue(ttm.down_banned(st))
        self.assertEqual(st["gateway"]["inbounds"]["tt"]["port"], 24443)          # the record stays

    def test_a_failed_apply_is_a_warning_and_code_1(self):
        self.save()
        from kaskad.errors import KaskadError

        def apply_all(runner):
            raise KaskadError("nft: boom")
        with mock.patch.object(ttm, "down", lambda runner, purge=False: {"ok": True, "done": [], "warnings": []}), \
                mock.patch("kaskad.gw.ops.apply_all", apply_all):
            rc, out, _ = run_cli(["gw", "tt-down"])
        self.assertEqual(rc, 1)
        self.assertIn("nft: boom", out)
        self.assertTrue(ttm.down_banned(state.load()))
        self.assert_next(out, ok=False)

    def assert_next(self, out, ok):
        """REV-3317-TT-V4a С-1: «roll the version back now» only when everything is down, else «not everything»."""
        from kaskad.i18n import tr
        nxt, part = tr("gw_tt_cli.down.next"), tr("gw_tt_cli.down.partial")
        self.assertNotEqual(nxt, part)
        (self.assertIn if ok else self.assertNotIn)(nxt, out)
        (self.assertNotIn if ok else self.assertIn)(part, out)

    def test_a_failed_step_of_down_is_no_go_for_the_rollback(self):
        self.save()
        with mock.patch.object(ttm, "down", lambda runner, purge=False: {"ok": False, "done": ["server"],
                                                                          "warnings": ["sni443: boom"]}), \
                mock.patch("kaskad.gw.ops.apply_all", lambda runner: {"warnings": []}):
            rc, out, _ = run_cli(["gw", "tt-down"])
        self.assertEqual(rc, 1)
        self.assertIn("sni443: boom", out)
        self.assert_next(out, ok=False)

    def test_all_down_says_the_rollback_may_go(self):
        self.save()
        with mock.patch.object(ttm, "down", lambda runner, purge=False: {"ok": True, "done": ["server"], "warnings": []}), \
                mock.patch("kaskad.gw.ops.apply_all", lambda runner: {"warnings": []}):
            rc, out, _ = run_cli(["gw", "tt-down"])
        self.assertEqual(rc, 0)
        self.assert_next(out, ok=True)

    def test_gateway_off_no_apply(self):
        self.st["gateway"]["enabled"] = False
        self.save()
        with mock.patch.object(ttm, "down", lambda runner, purge=False: {"ok": True, "done": [], "warnings": []}), \
                mock.patch("kaskad.gw.ops.apply_all", side_effect=AssertionError("no apply with the gateway off")):
            res = ttm.tt_down(self.runner)
        self.assertEqual((res["ok"], res["banned"], res["applied"]), (True, True, False))

    def test_the_real_down_removes_the_units(self):
        self.apply()
        self.save()
        with mock.patch("kaskad.gw.ops.apply_all", lambda runner: {"warnings": []}):
            res = ttm.tt_down(self.runner)
        self.assertTrue(res["ok"], res)
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/" + ttm.UNIT)))
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/" + ttm.WATCH_TIMER)))

    def test_switching_the_inbound_on_lifts_the_ban(self):
        ttm.set_down_ban(self.st)
        self.rec()["enabled"] = False
        self.apply()
        self.assertTrue(ttm.down_banned(self.st))                  # off: the ban holds
        self.rec()["enabled"] = True
        self.apply()
        self.assertFalse(ttm.down_banned(self.st))                 # «любое включение TT снимает запрет»
        self.assertFalse(ttm.lift_down_ban(self.st))

    def test_no_gateway_part_no_ban(self):
        self.assertFalse(ttm.set_down_ban({}))
        self.assertFalse(ttm.down_banned({"gateway": {"tt_down": "yes"}}))


class PurgeSniTest(SurfaceCase):
    def test_the_files_of_the_sorter_go_before_its_user(self):
        """REV-3317-TT-V4a С-2 (SPEC-TT §3.6): purge takes /run/kaskad-sni and its tmpfiles.d line, and only then the
        user kaskad-sni — a line naming a group that is gone fails systemd-tmpfiles at every boot."""
        self.apply()
        os.makedirs(self.path(ttm.SNI_RUN))
        self.write(ttm.SNI_TMPFILES, "d /run/kaskad-sni 0750 kaskad-sni kaskad-sni -\n")
        self.users.users[ttm.SNI_USER] = 990
        seen, orig = {}, self.users.userdel

        def userdel(argv, input):
            seen[argv[-1]] = [os.path.lexists(self.path(p)) for p in (ttm.SNI_RUN, ttm.SNI_TMPFILES, ttm.RUN_DIR)]
            return orig(argv, input)
        self.runner._handlers.insert(0, (["userdel"], userdel))
        res = ttm.down(self.runner, purge=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(seen.get(ttm.SNI_USER), [False, False, False])         # the files were gone before the user
        self.assertNotIn(ttm.SNI_USER, self.users.users)
        for p in (ttm.SNI_RUN, ttm.SNI_TMPFILES):
            self.assertFalse(os.path.lexists(self.path(p)), p)


# ── MCP: the tool, the hidden commands, the enum against the kinds of the model ─────────────────────────

class McpTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(LIB, "mcp", "actions.json"), encoding="utf-8") as f:
            self.spec = json.load(f)

    def test_tool_and_hidden(self):
        a = self.spec["actions"]["gateway_tt_show"]
        self.assertEqual((a["cmd"], a["readonly"], a["destructive"], a["params"]), (["gw", "tt", "show"], True, False, {}))
        for key in ("gw tt cert-sync", "gw tt watch", "gw tt-ok", "gw tt-down"):
            self.assertIn(key, self.spec["hidden"])

    def test_inbound_enum_and_pattern_are_the_kinds_of_the_model(self):
        """The joint С-3 puts «tt» into model.INBOUND_KINDS: this test makes it put «tt» into the enum and the pattern of
        MCP in the same step (SPEC-TT §6.4, §8 «В4»: «MCP enum = INBOUND_KINDS»)."""
        types_ = self.spec["param_types"]
        self.assertEqual(types_["inbound"]["enum"], list(model.INBOUND_KINDS))
        m = re.match(r"^\^\(([a-z0-9|]+)\)\(,\(([a-z0-9|]+)\)\)\*\$$", types_["inbounds"]["pattern"])
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1).split("|"), list(model.INBOUND_KINDS))
        self.assertEqual(m.group(2), m.group(1))


# ── bot, web wizard, QR ─────────────────────────────────────────────────────────────────────────────────

class BotWizardQrTest(unittest.TestCase):
    def test_bot_never_issues_tt(self):
        from kaskad.bot import gateway as bgw
        from kaskad.i18n import tr, use_lang
        self.assertIn("tt", bgw.NOT_IN_BOT)
        for lang in ("ru", "en"):
            with use_lang(lang):
                text = tr(bgw.ELSEWHERE["tt"])
            self.assertIn("TrustTunnel", text)
            self.assertIn("/p/", text)

    def test_wizard_card_off_by_default(self):
        from kaskad.i18n import use_lang
        from kaskad.setup import product
        for lang in ("ru", "en"):
            with use_lang(lang):
                card = product.protocol_card("tt")
            self.assertFalse(card["on"])
            self.assertIn("TrustTunnel", card["why"])
            self.assertNotIn("setup.product", card["why"])

    def test_wizard_lists_the_card_once_the_model_knows_tt(self):
        """The placeholder of the list counts protocol_cards (setup.js protoSkel): no card of a kind the version does
        not run — before С-3 the page would jump by one card."""
        from kaskad.gw import model
        from kaskad.setup import product
        with mock.patch.object(model, "INBOUND_KINDS", tuple(k for k in model.INBOUND_KINDS if k != "tt")):
            self.assertNotIn("tt", product.protocol_cards())
        with mock.patch.object(model, "INBOUND_KINDS", tuple(k for k in model.INBOUND_KINDS if k != "tt") + ("tt",)):
            self.assertIn("tt", product.protocol_cards())

    def test_qr_for_tt(self):
        self.assertEqual(qr.qr_for("tt://?AQEB"), "tt")
        self.assertEqual(qr.qr_for("TT://?AQEB"), "tt")
        self.assertEqual(qr.qr_for("ttx://?AQEB"), "text")


class GiveTest(SurfaceCase):
    """REV-3317-TT-V3 З-1: the QR of TrustTunnel is drawn in «Как подключить» and on /p/ — the key of the window, not
    one of «the others»; the format word is the link tt://; a computer gets the file of the console program too."""

    def model(self, kind_os):
        from tests.test_332f_give import HAS_NODE, prelude, run_node
        if not HAS_NODE:
            self.skipTest("нет node")
        from kaskad.gw import install_apps
        from kaskad.i18n import use_lang
        self.apply()
        dev = self.st["gateway"]["devices"][0]
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN), use_lang("ru"):
            res = self.ad.issue(self.st, self.sec, dev, os=kind_os)
            items = [dict(it, notes=list(it.get("notes") or [])) for it in res["items"]]
            r = {"kind": "tt", "os": kind_os, "items": items, "available": ["tt"], "howto": [],
                 "install": install_apps.block("tt", kind_os), "support": {}, "alternatives": []}
        js = prelude("ru") + "console.log(JSON.stringify(G.model(%s, %s)));" % (
            json.dumps(r), json.dumps({"lang": "ru", "device": {"name": dev["name"]}}))
        return run_node(js), items

    def test_phone_the_qr_is_the_key(self):
        vm, items = self.model("android")
        self.assertEqual((vm["key"]["bundle"], vm["key"]["ext"]), ("tt", "tt://"))
        self.assertTrue(vm["key"]["qr"]["body"][0].startswith("tt://"))
        self.assertTrue(vm["key"]["copy"].startswith("tt://"))
        self.assertNotIn("qr", [it["format"] for it in vm["others"]])
        self.assertEqual(vm["keyName"], "goKaskad K-3 · TrustTunnel · Телефон")

    def test_computer_gets_the_file_too(self):
        # В4б (доска TT r2 t3-win): .toml — карточкой под шагами консольной программы (vm.tt.file), не кнопкой ключа
        vm, items = self.model("windows")
        self.assertEqual(vm["key"]["bundle"], "tt")
        self.assertIsNone(vm["key"]["file"])
        self.assertTrue(vm["tt"]["file"]["name"].endswith(".toml"))


# ── the places of XRAY_BRIDGED (SPEC-TT §6.1) ───────────────────────────────────────────────────────────

class BridgedPlacesTest(TtCase):
    def test_tt_bridge_is_not_the_clients_xray_endpoint(self):
        from kaskad.gw import collect, hooks, limits
        from kaskad.gw.inbounds import vless

        # TT terminates the connection itself. Even if a session is reported later,
        # neither the bridge nor a tunnel address identifies the remote client.
        stats = {"tt": {"sessions": [{"device": "d-a", "ip": "10.77.1.9", "rx": 17, "tx": 19}]}}
        with mock.patch.object(limits, "ip_limited_devices", return_value={"d-a"}), \
                mock.patch.object(hooks, "sessions", return_value=[]), \
                mock.patch.object(vless, "online_ips") as online:
            self.assertFalse(limits.needs_xray_online(self.st))
            rows = collect.sessions(self.st, self.runner, stats)
            online.assert_not_called()
            self.assertEqual([(r["kind"], r["device"], r["rx"], r["tx"]) for r in rows], [("tt", "d-a", 17, 19)])
            self.assertEqual(limits.session_ips(rows[0]), [])
            self.st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 443}
            self.st["gateway"]["devices"][0]["access"].append("vless")
            self.assertTrue(limits.needs_xray_online(self.st))

    def test_scheme_counts_tt_online_and_its_restart(self):
        from kaskad.panel import scheme
        st = self.st
        d = st["gateway"]["devices"][0]
        ctx = scheme._Ctx([], {}, live={"devices": {d["id"]: {"online": True, "inbound": "tt"}}})
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN):
            self.assertTrue(scheme._xray_carried(st, d, ctx))
            new = copy.deepcopy(st)
            new["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
            every = scheme.disruptions(st, new, ctx, ready=False)
        got = [x for x in every if x["what"] == "tt"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["devices"], 1)
        self.assertEqual(got[0]["text"], ttm.tr("panel.scheme.disruptTtN", n=1))
        self.assertIn("TrustTunnel", got[0]["text"])
        self.assertFalse([x for x in every if x["what"] == "xray"])     # T-3318 С-2: the bridge — through the API

    def test_inlog_never_says_closed_for_tt(self):
        from kaskad.gw import inlog
        self.assertIn("tt", inlog.NO_SESSIONS)
        with mock.patch.object(inlog, "_read_seen", lambda: {"tt": {"issued": 1, "seen": 0}}):
            self.assertFalse(inlog.closed("tt", now=10 ** 9))

    def test_rules_tt_devices_are_not_kernel_clients(self):
        from kaskad.rules import apply as rapply
        self.assertIn("tt", rapply.SOCKS_KINDS)
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN), mock.patch.object(rapply, "_why", lambda st, r: ""), \
                mock.patch.object(rapply, "ru_ok", lambda st, device=None, why=None: True):
            self.assertFalse(rapply.kernel_clients(self.st))
            self.st["gateway"]["inbounds"]["wg"] = {"enabled": True, "port": 51820}
            self.assertTrue(rapply.kernel_clients(self.st))         # the device of WG — of the kernel

    def test_hostpeople_takes_the_unit_of_tt(self):
        from kaskad.gw import hostpeople as HPL
        st = {"gateway": {"enabled": True, "inbounds": {"tt": {"port": 24443}}}}
        self.assertEqual(HPL.plan(st)["tt"], ("kaskad-gw-tt.service", 24443))
        st["gateway"]["inbounds"]["tt"]["on443"] = True
        self.assertEqual(HPL.plan(st)["tt"], HPL.SHARED)


# Every use of the constants of the xray kinds in lib/kaskad, decided for TrustTunnel (SPEC-TT §6.1, «Тест-grep (В4)»):
# (file, function — "" for the module level, constant): "tt учтён" — the place counts the bridge; "tt не нужен" — TT has
# a daemon and a journal of its own there. A new use fails here until somebody decides it.
DECIDED = {
    ("panel/scheme.py", "_xray_carried", "XRAY_KINDS"): "tt учтён (_BRIDGED)",
    ("panel/scheme.py", "socks", "XRAY_KINDS"): "tt учтён (_BRIDGED)",
    ("panel/scheme.py", "", "XRAY_BRIDGED"): "tt учтён (_BRIDGED)",
    ("gw/trace.py", "", "XRAY_KINDS"): "tt учтён (XRAY_IN, В2)",
    ("gw/trace.py", "", "XRAY_BRIDGED"): "tt учтён (XRAY_IN, В2)",
    ("gw/collect.py", "fingerprint", "XRAY_KINDS"): "tt учтён (В2)",
    ("gw/collect.py", "fingerprint", "XRAY_BRIDGED"): "tt учтён (В2)",
    ("gw/collect.py", "sessions", "XRAY_KINDS"): "tt не нужен: адрес клиента принимает сам TT, за мостом его нет",
    ("gw/limits.py", "needs_xray_online", "XRAY_KINDS"): "tt не нужен: лимит для одного TT не включает учёт IP в Xray",
    ("gw/reissue.py", "", "NO_SESSION_KINDS"): "tt учтён (стык С-5: «порт», «link» снимает только выдача)",
    ("gw/reissue.py", "fresh", "NO_SESSION_KINDS"): "tt учтён (стык С-5)",
    ("gw/pending.py", "", "XRAY_KINDS"): "tt учтён (свой список pending.XRAY_KINDS, В2)",
    ("gw/pending.py", "via_xray", "XRAY_KINDS"): "tt учтён (В2)",
    ("gw/model.py", "", "XRAY_KINDS"): "определение; tt не входит (свой юнит и журнал)",
    ("gw/model.py", "", "XRAY_BRIDGED"): "определение (стык С-3): tt — мост gw-tt",
    ("gw/inlog.py", "", "NO_SESSIONS"): "tt учтён",
    ("gw/inlog.py", "", "XRAY_TAGS"): "tt не нужен: у TT свой журнал kaskad-gw-tt",
    ("gw/inlog.py", "restart_units", "XRAY_KINDS"): "tt не нужен: перезапуск TT — свой юнит (ad.units)",
    ("gw/inlog.py", "_own_xray", "XRAY_TAGS"): "tt не нужен: свой журнал",
    ("gw/inlog.py", "closed", "NO_SESSIONS"): "tt учтён",
    ("gw/inlog.py", "fail_info", "XRAY_KINDS"): "tt не нужен: свой журнал",
    ("gw/ops.py", "port_conflicts", "XRAY_KINDS"): "tt не нужен: у TT свой демон (§6.1)",
    ("gw/ops.py", "_needs_xray", "XRAY_KINDS"): "tt учтён (стык С-4: XRAY_BRIDGED)",
    ("gw/ops.py", "_needs_xray", "XRAY_BRIDGED"): "tt учтён (стык С-4: мосту нужен xray)",
    ("gw/ops.py", "inbound_install", "XRAY_KINDS"): "tt учтён (стык С-4: XRAY_BRIDGED)",
    ("gw/ops.py", "inbound_install", "XRAY_BRIDGED"): "tt учтён (стык С-4: без xray — отказ)",
    # ALERT-1 Н-70: the rule moved from ``full`` into ``_xray_needed`` (its fallback when the secrets are unreadable)
    ("gw/live.py", "_xray_needed", "XRAY_KINDS"): "tt учтён (стык С-4: XRAY_BRIDGED)",
    ("gw/live.py", "_xray_needed", "XRAY_BRIDGED"): "tt учтён (стык С-4: need_xray)",
    ("gw/exits.py", "direct_needed", "XRAY_KINDS"): "tt учтён (стык С-6: XRAY_BRIDGED)",
    ("gw/exits.py", "direct_needed", "XRAY_BRIDGED"): "tt учтён (стык С-6: DNS шлюза TT не берёт)",
    ("rules/apply.py", "", "XRAY_KINDS"): "tt учтён (SOCKS_KINDS)",
    ("rules/apply.py", "", "XRAY_BRIDGED"): "tt учтён (SOCKS_KINDS)",
    ("rules/priority.py", "dry_run", "XRAY_KINDS"): "tt учтён (XRAY_BRIDGED)",
    ("rules/priority.py", "dry_run", "XRAY_BRIDGED"): "tt учтён (мост gw-tt в xray_kinds)",
    ("gw/net.py", "xray_client_inbounds_on", "XRAY_KINDS"): "tt учтён (XRAY_BRIDGED)",
    ("gw/net.py", "xray_client_inbounds_on", "XRAY_BRIDGED"): "tt учтён (мосту gw-tt нужен локальный dnsmasq)",
}
CONSTANTS = ("XRAY_KINDS", "XRAY_BRIDGED", "NO_SESSIONS", "XRAY_TAGS", "NO_SESSION_KINDS")


def uses():
    """{(file, function, constant)} of every name or attribute of CONSTANTS in lib/kaskad, and of every string equal to
    one (the ``getattr(model, "XRAY_BRIDGED", …)`` of the places before the joint С-3); comments are not uses."""
    found = set()
    for dirpath, _, files in os.walk(LIB):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, LIB).replace(os.sep, "/")
            with open(path, encoding="utf-8") as f:
                src = f.read()
            if not any(c in src for c in CONSTANTS):
                continue
            tree = ast.parse(src)

            def walk(node, func):
                for child in ast.iter_child_nodes(node):
                    f = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func
                    name = None
                    if isinstance(child, ast.Name):
                        name = child.id
                    elif isinstance(child, ast.Attribute):
                        name = child.attr
                    elif isinstance(child, ast.Constant) and isinstance(child.value, str):
                        name = child.value
                    if name in CONSTANTS:
                        found.add((rel, f, name))
                    walk(child, f)
            walk(tree, "")
    return found


class SchemeTitleTest(unittest.TestCase):
    def test_any_exit_through_tt_is_named_trusttunnel(self):
        """REV-3317-TT-V4a З-4: «любой выход через …» of a device on TrustTunnel — TrustTunnel, not SOCKS5."""
        from kaskad.gw import exits, trace
        from kaskad.panel import scheme
        now = {"route": {"via": "pool"}, "target": "e-1", "exit": None, "balancer": "any", "exits": ["e-1"], "dead": []}
        for inbound, want in (("tt", "TrustTunnel"), ("socks5", "SOCKS5")):
            with mock.patch.object(model, "device_active", lambda st, d: True), \
                    mock.patch.object(trace, "path_inbound", lambda device, kinds, wanted=None, i=inbound: i), \
                    mock.patch.object(exits, "now_of", lambda *a, **k: dict(now)):
                out = scheme._now({}, {"id": "d-1"}, [], {}, enabled={inbound})
            self.assertIn(want, out["why"], inbound)
            if inbound == "tt":
                self.assertNotIn("SOCKS5", out["why"])


@unittest.skipUnless(shutil.which("node"), "нет node")
class SiteUseTest(SurfaceCase):
    """R-3317-TT-C3 §4 п. 7 (кадр t5): «Кто пользуется сертификатом домена» — строка TrustTunnel только при входе
    TrustTunnel; без него ответ /api/site тот же, что до стыка."""

    def test_use_tt_only_with_the_inbound(self):
        from kaskad.site import ops as site_ops
        st = copy.deepcopy(self.st)
        self.assertEqual(site_ops._tt_use(st), {"tt": False})                # self-signed
        st["gateway"]["inbounds"]["tt"]["cert_mode"] = "domain"
        self.assertEqual(site_ops._tt_use(st), {"tt": True})
        st["gateway"]["inbounds"].pop("tt")
        self.assertEqual(site_ops._tt_use(st), {})                            # no TrustTunnel: no key at all

    def test_the_panel_row_only_when_the_server_says(self):
        from tests import jsparts
        with open(os.path.join(LIB, "panel", "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        card = jsparts.function(js, "siteUseCard")
        self.assertIn('v.use.tt === null || v.use.tt === undefined ? null : siteUseRow("TrustTunnel", "", self(v.use.tt))',
                      card)
        self.assertIn('tt: typeof u.tt === "boolean" ? u.tt : null', jsparts.function(js, "normSite"))


class GraphKindTest(unittest.TestCase):
    def test_graph_knows_tt(self):
        """REV-3317-TT-V4a З-5: the graph names TrustTunnel and counts it an inbound of xray (the bridge gw-tt)."""
        from tests import jsparts
        with open(os.path.join(LIB, "panel", "static", "graph.js"), encoding="utf-8") as f:
            js = f.read()
        src = jsparts.function(js, "shortKind") + "\n" + jsparts.function(js, "xrayIn") + "\n" + \
            "console.log(JSON.stringify([shortKind('tt'), xrayIn('tt'), xrayIn('wg'), shortKind('hy2')]));"
        r = subprocess.run(["node", "-e", src], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["TrustTunnel", True, False, "Hysteria2"])


class DecidedPlacesTest(unittest.TestCase):
    def test_every_use_is_decided(self):
        got = uses()
        undecided = sorted(got - set(DECIDED))
        self.assertEqual(undecided, [], "new uses of the xray kinds: decide them for TrustTunnel (SPEC-TT §6.1)")
        gone = sorted(set(DECIDED) - got)
        self.assertEqual(gone, [], "decided places that are not there any more: drop them from DECIDED")


if __name__ == "__main__":
    unittest.main()
