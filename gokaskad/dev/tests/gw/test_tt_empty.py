"""TrustTunnel inbound without a device (stand T-3316-final «Попытка 2», проход 5, серьёзно; R-tt-empty-2026-11-04).

trusttunnel_endpoint 1.1.0 never runs without an account: ``deserialize_clients`` (lib/src/settings.rs) takes only an
array of tables ``[[client]]`` — an empty file and ``client = []`` alike are «Not an array of clients» (exit 101, 31
restarts in 50 s on the stand); an empty list is refused on a public address (``Settings::validate``) and open to
anyone on 127.0.0.1. So: no account — the unit stopped and disabled (``apply``), the ExecCondition of the unit skips
any other start, a crash loop stops (StartLimit*), and the inbound «ждёт первого устройства» — one word in ``tt show``,
``gw inbound list``, the SSH menu, live.json, the panel and the header; never «НЕ работает», a problem or an event.
Also: the help of ``--direct-ok`` of the commands without ``--yes`` does not name ``--yes`` (проход 4, мелочь)."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock

from kaskad import cli, compat, state
from kaskad.errors import KaskadError, StateError
from kaskad.gw import cli as gwcli
from kaskad.gw import cli_tt, collect, live, ops, xray
from kaskad.gw.inbounds import tt as ttm
from kaskad.i18n import tr
from tests import jsparts
from tests.gw.test_tt_inbound import TtCase, ttdev
from tests.test_332lc_codes import sh_function
from tests.test_gw_ops import CliGwCase
from tests.bot.test_gateway import GwBotCase
from tests.test_panel_f0 import APP, HAS_NODE, STATIC, run_node, window_with

UNIT_FILE = "/etc/systemd/system/" + ttm.UNIT
CRED = "/etc/kaskad/gw/tt/credentials.toml"


class EmptyCase(TtCase):
    def apply(self):
        """As ``gw apply``: the state is on disk after it (``status`` without ``st`` reads state.json — the collector,
        ``gw inbound list``, the watchdog), also when the apply failed."""
        try:
            return super().apply()
        finally:
            state.save(self.st)

    def no_tt_devices(self):
        g = self.st["gateway"]
        g["devices"] = [d for d in g["devices"] if "tt" not in d["access"]]

    def unit(self):
        return self.node.sysd.u(ttm.UNIT)


class NoAccountNoStartTest(EmptyCase):
    def test_no_device_the_server_is_not_started(self):
        """The stand: «gw inbound install tt» → «НЕ работает», the server panics in a loop. Now: idle, stopped, the
        file without a client — nothing for systemd to start."""
        self.no_tt_devices()
        res = self.apply()
        self.assertEqual(res["action"], "idle")
        self.assertEqual((self.unit()["active"], self.unit()["enabled"]), (False, False))
        self.assertNotIn("enable --now", self.node.sysd.verbs(ttm.UNIT))
        self.assertNotIn(ttm.CLIENT_LINE, self.read(CRED).splitlines())
        self.assertFalse(ttm.has_accounts())
        self.assertTrue(os.path.exists(self.path(UNIT_FILE)))                 # installed: the first device starts it
        self.assertEqual(self.apply()["action"], "idle")                     # again: nothing to stop, nothing to say
        self.assertEqual(self.node.sysd.verbs(ttm.UNIT).count("disable --now"), 0)

    def test_first_device_starts_the_last_gone_stops(self):
        self.no_tt_devices()
        self.assertEqual(self.apply()["action"], "idle")
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        self.assertEqual(self.apply()["action"], "started")
        self.assertEqual((self.unit()["active"], self.unit()["enabled"]), (True, True))
        self.assertTrue(ttm.has_accounts())
        self.st["gateway"]["devices"].append(ttdev("d-e", "Приставка"))
        self.assertEqual(self.apply()["action"], "queued")                   # the accounts of a running server: Р-8
        self.assertEqual(len(self.queued), 1)
        self.no_tt_devices()                                                  # the last device revoked
        self.assertEqual(self.apply()["action"], "idle")
        self.assertEqual((self.unit()["active"], self.unit()["enabled"]), (False, False))   # the boot: no start
        self.assertEqual(self.queued, [])                                    # the queued restart would start it
        self.assertIn("idle", self.read("/var/log/kaskad.log"))             # a change: one line of the journal

    def test_a_device_without_its_password_is_no_account(self):
        """``accounts`` and ``credentials_text`` agree: a login without its TT password is no client of the file."""
        self.apply()
        self.st["gateway"]["devices"] = [d for d in self.st["gateway"]["devices"] if d["id"] != "d-b"]
        with mock.patch.object(ttm.TtInbound, "prepare", lambda *a, **k: []):
            del self.sec[ttm.password_key("d-a")]
            self.assertEqual(self.apply()["action"], "idle")
        self.assertFalse(ttm.has_accounts())
        s = self.ad.status(self.runner)                                       # a device that cannot connect: a breakage
        self.assertEqual((s["running"], s["idle"]), (False, False))


class UnitGuardTest(EmptyCase):
    def unit_text(self):
        return self.prod(self.read(UNIT_FILE))

    def test_exec_condition_skips_without_an_account(self):
        """Any start but ours (the boot, ``systemctl restart``, the queued restart, an update): the second ExecCondition
        greps the line the server needs — 1 (no client) and 2 (no file) skip the unit (1…254: no failure, no
        Restart=always), 0 runs it. The very argv of the unit runs here against the files of the test."""
        self.no_tt_devices()
        self.apply()
        lines = [x for x in self.read(UNIT_FILE).splitlines() if x.startswith("ExecCondition=+" + ttm.GREP + " ")]
        self.assertEqual(len(lines), 1, self.unit_text())
        argv = lines[0][len("ExecCondition=+"):].split(" ")
        self.assertEqual(argv[1:3], ["-qxF", "[[client]]"])
        self.assertEqual(argv[3], self.path(CRED))
        self.assertLess(self.unit_text().index("gw tt-ok"), self.unit_text().index(ttm.GREP))
        grep = shutil.which("grep")
        if grep is None:
            self.skipTest("grep")
        run = lambda: subprocess.run([grep] + argv[1:], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        self.assertEqual(run(), 1)                                            # no client: skip
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        self.apply()
        self.assertEqual(run(), 0)                                            # an account: runs
        os.unlink(self.path(CRED))
        self.assertEqual(run(), 2)                                            # no file: skip too (never 255)

    def test_a_crash_loop_stops_and_an_apply_starts_again(self):
        """The stand: Restart=always, RestartSec=2 — a start every ~2.6 s never met systemd's default 5 in 10 s. Now
        10 in 60 s, in [Unit]; a start of an apply (the unit failed on the limit) flushes the counter first."""
        self.apply()
        text = self.unit_text()
        head = text.split("[Service]")[0]
        self.assertIn("StartLimitIntervalSec=%d\n" % ttm.START_LIMIT[0], head)
        self.assertIn("StartLimitBurst=%d\n" % ttm.START_LIMIT[1], head)
        self.assertGreater(ttm.START_LIMIT[0] / ttm.START_LIMIT[1], 0)
        self.assertLess(ttm.START_LIMIT[1] * 2.6, ttm.START_LIMIT[0])       # a loop of 2 s + a crash hits the limit
        self.assertIn("Restart=always\nRestartSec=2\n", text)
        self.unit().update(active=False)                                     # start-limit-hit: failed, not active
        before = len(self.node.sysd.calls)
        self.assertEqual(self.apply()["action"], "started")
        calls = [" ".join(c) for c in self.runner.commands(["systemctl"])]
        reset = calls.index("systemctl reset-failed %s" % ttm.UNIT)
        start = calls.index("systemctl enable --no-reload --now %s" % ttm.UNIT)
        self.assertLess(reset, start)
        self.assertGreater(len(self.node.sysd.calls), before)
        n = len(self.runner.commands(["systemctl", "reset-failed", ttm.UNIT]))
        self.apply()                                                         # running, nothing new: no reset
        self.assertEqual(len(self.runner.commands(["systemctl", "reset-failed", ttm.UNIT])), n)
        self.rec()["port"] = 24444                                           # a restart of ours: the counter first
        self.assertEqual(self.apply()["action"], "restarted")
        calls = [" ".join(c) for c in self.runner.commands(["systemctl"])]
        self.assertEqual(calls[calls.index("systemctl restart %s" % ttm.UNIT) - 1], "systemctl reset-failed %s" % ttm.UNIT)


class NoMaskTest(EmptyCase):
    """REV-tt-empty-2026-11-04 №1 (серьёзно): «ждёт первого устройства» — only when the state has no TT device and the
    unit is exactly «inactive». A device of the state the file lacks (an apply failed before it wrote: the pinned binary
    not downloaded, no pair of the domain) is «НЕ работает»: the watchdog repairs it, the reason is seen."""

    def is_active(self, word):
        self.runner._handlers.insert(0, (["systemctl", "is-active", ttm.UNIT], (0 if word == "active" else 3, word + "\n", "")))
        self.addCleanup(lambda: self.runner._handlers.pop(0))

    def test_a_device_the_file_lacks_is_a_breakage(self):
        self.no_tt_devices()
        self.assertEqual(self.apply()["action"], "idle")
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        self.bin.fail = "download failed"
        with self.assertRaises(KaskadError):
            self.apply()                                                     # before credentials.toml was written
        self.assertFalse(ttm.has_accounts())
        s = self.ad.status(self.runner)                                       # state.json (the collector, the watchdog)
        self.assertEqual((s["running"], s["idle"]), (False, False))
        s = self.ad.status(self.runner, self.st)                              # the caller's state (tt show)
        self.assertEqual((s["running"], s["idle"]), (False, False))
        res = ttm.show(self.runner, self.st)
        self.assertEqual((res["devices"], res["idle"], res["running"]), (1, False, False))
        self.assertIn("вкл., не запущен", cli_tt.show_lines(res)[0])
        self.assertNotIn("ждёт первого устройства", cli_tt.show_lines(res)[0])
        row = [r for r in ops.inbound_list(self.runner, self.st) if r["kind"] == "tt"][0]
        self.assertEqual((row["running"], row["idle"], gwcli._run_text(row)), (False, False, "НЕ работает"))
        stats = collect.inbound_statuses(self.st, self.runner)
        self.assertEqual((stats["tt"]["running"], stats["tt"]["idle"]), (False, False))   # live.json: down, the reason
        self.bin.fail = None                                                 # the download works again: the repair
        self.assertEqual(self.apply()["action"], "started")
        self.assertEqual(self.ad.status(self.runner)["running"], True)

    def test_only_exactly_inactive_is_idle(self):
        """A crash loop of an old unit is «activating», a hit limit «failed»: never «ждёт первого устройства»."""
        self.no_tt_devices()
        self.apply()
        self.assertTrue(self.ad.status(self.runner)["idle"])
        for word in ("activating", "failed", "deactivating", "reloading", ""):
            self.is_active(word)
            s = self.ad.status(self.runner)
            self.assertEqual((s["running"], s["idle"]), (False, False), word)
        self.is_active("inactive")
        self.assertTrue(self.ad.status(self.runner)["idle"])

    def test_an_unreadable_state_is_no_idle(self):
        self.no_tt_devices()
        self.apply()
        with mock.patch.object(state, "load", side_effect=StateError("broken")):
            self.assertFalse(self.ad.status(self.runner)["idle"])
            self.assertTrue(self.ad.status(self.runner, self.st)["idle"])     # the caller's state: no load


class StopResetTest(EmptyCase):
    """REV №4 (придирка): the limit hit (failed), then the last device revoked — ``disable --now`` leaves «failed»
    (systemctl --failed, the stand's «failed-юнитов 0»); the idle apply flushes it, ``status`` says idle again."""

    def resets_after(self, verb):
        calls = [" ".join(c) for c in self.runner.commands(["systemctl"])]
        stop = max(i for i, c in enumerate(calls) if c == "systemctl %s %s" % (verb, ttm.UNIT))
        return [c for c in calls[stop:] if c == "systemctl reset-failed %s" % ttm.UNIT]

    def test_the_last_device_revoked_after_a_failure(self):
        self.assertEqual(self.apply()["action"], "started")
        self.unit().update(active=False)                                     # start-limit-hit: not active, enabled
        self.no_tt_devices()
        self.assertEqual(self.apply()["action"], "idle")
        self.assertEqual(len(self.resets_after("disable --now")), 1)
        self.assertTrue(self.ad.status(self.runner)["idle"])
        self.apply()                                                         # idle again: a «failed» of any origin goes
        self.assertGreaterEqual(len(self.runner.commands(["systemctl", "reset-failed", ttm.UNIT])), 2)

    def test_switched_off_leaves_no_failed(self):
        self.assertEqual(self.apply()["action"], "started")
        self.rec()["enabled"] = False
        self.assertEqual(self.apply()["action"], "stopped")
        self.assertEqual(len(self.resets_after("disable --now")), 1)
        n = len(self.runner.commands(["systemctl", "reset-failed", ttm.UNIT]))
        self.assertEqual(self.apply()["action"], "off")                     # nothing stopped: nothing to flush
        self.assertEqual(len(self.runner.commands(["systemctl", "reset-failed", ttm.UNIT])), n)


class OneWordTest(EmptyCase):
    """«одно определение «запущен» для обоих выводов» (стенд: show «не запущен», list «работает»)."""

    def words(self):
        res = ttm.show(self.runner, self.st)
        row = [r for r in ops.inbound_list(self.runner, self.st) if r["kind"] == "tt"][0]
        return res, row, cli_tt.show_lines(res)[0], gwcli._run_text(row)

    def test_idle_running_and_down_are_the_same_everywhere(self):
        self.no_tt_devices()
        self.apply()
        res, row, line, word = self.words()
        self.assertEqual((res["running"], res["idle"], row["running"], row["idle"]), (False, True, False, True))
        self.assertIn("вкл., ждёт первого устройства", line)
        self.assertEqual(word, "ждёт первого устройства")
        self.assertEqual(self.ad.status(self.runner)["idle"], True)
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        self.apply()
        res, row, line, word = self.words()
        self.assertEqual((res["running"], res["idle"], row["running"], row["idle"]), (True, False, True, False))
        self.assertIn("вкл., работает", line)
        self.assertEqual(word, "работает")
        self.unit().update(active=False)                                     # crashed with an account: a breakage
        res, row, line, word = self.words()
        self.assertEqual((res["running"], res["idle"], row["running"], row["idle"]), (False, False, False, False))
        self.assertIn("вкл., не запущен", line)
        self.assertEqual(word, "НЕ работает")

    def test_switched_off_is_not_idle(self):
        self.no_tt_devices()
        self.apply()
        self.rec()["enabled"] = False
        self.apply()
        res = ttm.show(self.runner, self.st)
        self.assertEqual((res["wanted"], res["idle"]), (False, False))
        self.assertIn("выкл.", cli_tt.show_lines(res)[0])

    def test_english(self):
        self.no_tt_devices()
        self.apply()
        with mock.patch.dict(os.environ, {"KASKAD_LANG": "en"}):
            res, row, line, word = self.words()
        self.assertIn("on, waiting for the first device", line)
        self.assertEqual(word, "waiting for the first device")


class IdleSurfacesTest(CliGwCase):
    """An inbound idle as designed (the adapter says ``idle``): the collector, the header, the check, the panel rows."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(live, "_now", lambda: self.now),
                  mock.patch.object(collect, "LIVE", live.Live())):         # its events and «was running» — ours
            p.start()
            self.addCleanup(p.stop)
        self.enabled_world()
        self.ok("gw", "inbound", "install", "wg")
        self.ok("gw", "user", "add", "Мама")
        self.ok("gw", "device", "add", "Мама", "A", "--access", "wg")
        self.w.sysd.units[xray.UNIT]["active"] = True
        self.w.curl.observatory = {"gx-" + self.vid: True}
        compat.ensure(self.w.runner)
        collect.tick(self.w.runner)
        ad = self.ads["wg"]
        self.idle = [False]
        real = ad.status
        self._s = mock.patch.object(ad, "status", lambda runner: dict(real(runner), idle=self.idle[0]))
        self._s.start()
        self.addCleanup(self._s.stop)

    def live_doc(self):
        return json.loads(self.read("/run/kaskad/live.json"))

    def test_idle_is_no_problem_no_event_and_off_in_the_header(self):
        self.ads["wg"].running = False
        self.idle[0] = True
        collect.tick(self.w.runner)
        d = self.live_doc()
        wg = d["inbounds"]["wg"]
        self.assertEqual((wg["running"], wg["idle"], wg["why"]), (False, True, None))
        self.assertEqual([e for e in d["events"] if e["kind"].startswith("inbound_")], [])
        self.assertEqual([p for p in d["gateway"].get("issues") or [] if p.get("kind") == "gw_inbound"], [])
        rc, doc, err = self.run_json("summary")
        self.assertEqual(rc, 0, err)
        self.assertEqual(doc["gateway"]["inbounds"][0]["state"], "off")
        self.assertEqual(doc["problems"], [])
        kinds = [p["kind"] for p in ops.check(state.load(), self.w.runner)]
        self.assertNotIn("gw_inbound", kinds)
        out, _ = self.ok("gw", "inbound", "list")
        self.assertIn("ждёт первого устройства", out)
        self.assertNotIn("НЕ работает", out)
        from kaskad.panel import api
        rows = api._inbound_rows(state.load(), d)
        wg = [r for r in rows if r["kind"] == "wg"][0]
        self.assertEqual((wg["running"], wg["idle"], wg["why"], wg.get("fail")), (False, True, None, None))
        # the first device: running again — no «поднялся» either (nothing «упал» before)
        self.ads["wg"].running = True
        self.idle[0] = False
        collect.tick(self.w.runner)
        d = self.live_doc()
        self.assertEqual((d["inbounds"]["wg"]["running"], d["inbounds"]["wg"]["idle"]), (True, False))
        self.assertEqual([e for e in d["events"] if e["kind"].startswith("inbound_")], [])

    def test_down_stays_down(self):
        """Not idle (an account, the unit dead): «не работает», the problem and the event as before."""
        self.ads["wg"].running = False
        collect.tick(self.w.runner)
        d = self.live_doc()
        self.assertEqual((d["inbounds"]["wg"]["running"], d["inbounds"]["wg"]["idle"]), (False, False))
        self.assertEqual([e["kind"] for e in d["events"] if e["kind"].startswith("inbound_")], ["inbound_down"])
        rc, doc, err = self.run_json("summary")
        self.assertEqual(doc["gateway"]["inbounds"][0]["state"], "down")
        out, _ = self.ok("gw", "inbound", "list")
        self.assertIn("НЕ работает", out)


@unittest.skipUnless(HAS_NODE, "node")
class PanelStateTest(unittest.TestCase):
    """app.js ``ibState``: idle — «ждёт первого устройства» (key wait: not counted as broken), from live.json first."""

    def run_model(self, inbounds, lv="null", lang="ru"):
        parts = "\n".join([jsparts.const(APP, "ibSessions"), jsparts.function(APP, "ibState"),
                           jsparts.function(APP, "ibSummary")])
        return run_node(window_with(lang, ["i18n-%s.js" % lang]) + """
const DICT = LANG === "en" ? window.KASKAD_I18N_EN : window.KASKAD_I18N, t = (k) => (DICT[k] === undefined ? "MISSING:" + k : DICT[k]);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v), known = (v) => v !== null && v !== undefined;
const LV = %s;
const DASH = "—", gwEnabled = () => true, liveOff = () => false, lvInb = (k) => (LV ? LV[k] || null : null);
const R = { inbounds: { loaded: true, data: %s } };
%s
console.log(JSON.stringify([R.inbounds.data.map((r) => [ibState(r).key, ibState(r).text]), ibSummary()]));""" % (lv, inbounds, parts))

    def test_idle_waits(self):
        ib = """[{ kind: "tt", available: true, installed: true, enabled: true, running: false, idle: true },
                 { kind: "wg", available: true, installed: true, enabled: true, running: false, idle: false }]"""
        states, s = self.run_model(ib)
        self.assertEqual(states, [["wait", "ждёт первого устройства"], ["down", "не работает"]])
        self.assertEqual((s["wait"], s["down"]), (1, 1))
        states, _ = self.run_model(ib, lang="en")
        self.assertEqual(states[0], ["wait", "waiting for the first device"])

    def test_live_wins(self):
        ib = """[{ kind: "tt", available: true, installed: true, enabled: true, running: false, idle: true }]"""
        states, _ = self.run_model(ib, lv='{ tt: { running: true, idle: false } }')
        self.assertEqual(states[0][0], "run")
        states, _ = self.run_model(ib, lv='{ tt: { running: false, idle: false } }')
        self.assertEqual(states[0][0], "down")
        ib = """[{ kind: "tt", available: true, installed: true, enabled: true, running: false, idle: false }]"""
        states, _ = self.run_model(ib, lv='{ tt: { running: false, idle: true } }')
        self.assertEqual(states[0][0], "wait")

    def test_normalized_rows_carry_idle(self):
        self.assertRegex(APP, r"running: known\(r\.running\) \? !!r\.running : null, idle: r\.idle === true,")


@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq, bash")
class MenuTableTest(unittest.TestCase):
    """SSH-меню, «Протоколы» (k3_gw_inbounds_table): idle — «ждёт первого устройства», жёлтым, не «НЕ работает»; ответ
    ядра без поля idle (прежняя версия) — как раньше."""

    def table(self, rows):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        src = re.search(r"^k3_jq\(\) \{.*\}$", sh, re.M).group(0) + "\n" + sh_function(sh, "k3_gw_inbounds_table")
        stubs = 't() { printf "%s" "$1"; }\ntf() { printf " [%s %s/%s]" "$1" "$2" "$3"; }\nk3_e() { printf "%s" "$1"; }\n'
        r = subprocess.run(["bash", "-c", stubs + src + 'K3_GW_OUT="$1"; k3_gw_inbounds_table "" installed', "x",
                            json.dumps({"inbounds": rows})], stdout=subprocess.PIPE, universal_newlines=True, check=True)
        return r.stdout.splitlines()

    def test_idle_word(self):
        row = {"kind": "tt", "title": "TrustTunnel", "installed": True, "enabled": True, "running": False,
               "ports": ["24443/tcp", "24443/udp"], "devices": 0, "sessions": 0, "available": True, "kept": None,
               "label": "моя подпись"}
        idle, down = self.table([dict(row, idle=True), dict(row, kind="wg", title="WireGuard", idle=False)])
        self.assertIn("GW_IB_IDLE", idle)
        self.assertNotIn("GW_IB_DOWN", idle)
        self.assertTrue(idle.endswith("· моя подпись"), idle)               # the label stays the last field
        self.assertIn("GW_IB_DOWN", down)
        old, = self.table([row])                                            # the core of before: no «idle»
        self.assertIn("GW_IB_DOWN", old)
        self.assertTrue(old.endswith("· моя подпись"), old)

    def test_texts(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for lang, text in (("ru", "ждёт первого устройства"), ("en", "waiting for the first device")):
            with open(os.path.join(root, "lib", "kaskad", "i18n", "sh", "gw.%s.sh" % lang), encoding="utf-8") as f:
                self.assertIn("M_%s_GW_IB_IDLE='%s'\n" % (lang, text), f.read())


STUBS = ('RED="<R>"; GREEN="<G>"; YELLOW="<Y>"; NC="</>"; WHITE=""\n'
         't() { printf "%s" "$1"; }\ntf() { local k="$1"; shift; printf "[%s %s]" "$k" "$*"; }\n'
         'k3_gw_fold() { printf "%s\\n" "$2"; }\nk3_term_filter() { cat; }\nk3_term_esc() { cat; }\n'
         'k3_term_rows() { echo 40; }\nk3_e() { printf "%s" "$1"; }\n')
TT_ROW = {"kind": "tt", "title": "TrustTunnel", "installed": True, "enabled": True, "running": False, "idle": True,
          "ports": ["24443/tcp"], "devices": 0, "sessions": 0, "available": True, "kept": None, "label": "подпись",
          "warnings": []}
WG_ROW = dict(TT_ROW, kind="wg", title="WireGuard", running=True, idle=False, ports=["51820/udp"], devices=1, label="")


@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq, bash")
class MenuIdleTest(unittest.TestCase):
    """REV №2 (заметно): the SSH menu beyond the table — the summary «Протоколы: N из M», page 1 of «Состояние шлюза»
    and the card of the protocol — an idle inbound is «ждёт первого устройства», yellow, never red; the answer of the
    core of before (no «idle») — as before."""

    def run_sh(self, name, call, js, stdin=""):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        src = STUBS + re.search(r"^k3_jq\(\) \{.*\}$", sh, re.M).group(0) + "\n" + sh_function(sh, name)
        r = subprocess.run(["bash", "-c", src + call, "x", json.dumps(js)], input=stdin, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def summary(self, rows):
        js = {"enabled": True, "host": "203.0.113.10", "inbounds": rows, "exits": [], "dns": {"active": True},
              "rules": {"ok": True, "lists": {"fallback": False}}, "problems": []}
        return self.run_sh("k3_gw_status_summary", 'k3_gw_status_summary "$1"', js).splitlines()[1]

    def test_summary(self):
        tt_old = {k: v for k, v in TT_ROW.items() if k != "idle"}
        cases = (([WG_ROW, TT_ROW], "<G>[GWS_SUM_INB 1 1]</> · <Y>[GWS_SUM_INB_IDLE 1]</>"),
                 ([TT_ROW], "<Y>[GWS_SUM_INB_WAIT 1]</>"),
                 ([dict(WG_ROW, running=False), TT_ROW], "<R>[GWS_SUM_INB 0 1]</> · <Y>[GWS_SUM_INB_IDLE 1]</>"),
                 ([WG_ROW, tt_old], "<R>[GWS_SUM_INB 1 2]</>"),                 # the core of before: as before
                 ([WG_ROW], "<G>[GWS_SUM_INB 1 1]</>"),
                 ([], "<Y>GWS_SUM_NO_INB</>"))
        for rows, head in cases:
            line = self.summary(rows)
            self.assertTrue(line.startswith(head + " · "), (rows, line))
        self.assertNotIn("GWS_SUM_INB_IDLE", self.summary([WG_ROW]))

    def test_page_of_the_inbounds(self):
        out = self.run_sh("k3_gw_status_inbounds", 'k3_gw_status_inbounds "$1"', {"inbounds": [WG_ROW, TT_ROW]})
        wg, tt = [x for x in out.splitlines() if x.strip()][:2]
        self.assertIn("<G>GWS_W_RUN</>", wg)
        self.assertIn("<Y>GW_IB_IDLE</>", tt)
        self.assertNotIn("GWS_W_NOT_RUN", tt)
        self.assertIn("[GWS_INB_COUNTS 0 0]", tt)                           # the fields after it stay in place
        out = self.run_sh("k3_gw_status_inbounds", 'k3_gw_status_inbounds "$1"',
                          {"inbounds": [{k: v for k, v in TT_ROW.items() if k != "idle"}]})
        self.assertIn("<R>GWS_W_NOT_RUN</>", out)

    def card(self, row):
        call = ('k3_gw() { [ "$1 $2" = "inbound list" ]; }; k3_gw_head() { printf "HEAD %s\\n" "$1"; }; '
                'k3_gw_enabled() { :; }; k3_note_take() { :; }; k3_bad_choice() { :; }; k3_gw_pause() { :; }; '
                'K3_GW_OUT="$1"; k3_gw_proto_card tt')
        return self.run_sh("k3_gw_proto_card", call, {"inbounds": [row]}, stdin="0\n")

    def test_card(self):
        out = self.card(TT_ROW)
        self.assertIn("[GWP_CARD_STATE <Y>GW_IB_IDLE</> 24443/tcp 0 0]", out)
        self.assertNotIn("GWP_ST_DOWN", out)
        self.assertIn("[GWP_CARD_HEAD TrustTunnel — подпись]", out)           # the label stays the last field
        self.assertIn("[GWP_CARD_STATE <R>GWP_ST_DOWN</>", self.card({k: v for k, v in TT_ROW.items() if k != "idle"}))
        self.assertIn("[GWP_CARD_STATE <R>GWP_ST_DOWN</>", self.card(dict(TT_ROW, idle=False)))
        self.assertIn("[GWP_CARD_STATE <G>GWP_ST_RUN</>", self.card(dict(TT_ROW, running=True, idle=False)))

    def test_texts(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for lang, idle, wait in (("ru", "ждут первого устройства: %s", "Протоколы ждут первого устройства: %s"),
                                 ("en", "waiting for the first device: %s", "Protocols waiting for the first device: %s")):
            with open(os.path.join(root, "lib", "kaskad", "i18n", "sh", "gwstat.%s.sh" % lang), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("M_%s_GWS_SUM_INB_IDLE='%s'\n" % (lang, idle), text)
            self.assertIn("M_%s_GWS_SUM_INB_WAIT='%s'\n" % (lang, wait), text)


@unittest.skipUnless(HAS_NODE, "node")
class GraphChipTest(unittest.TestCase):
    """REV №2: «Схема» of the panel (graph.js ``inboundChip``) — live.json idle: a neutral «ждёт первого устройства»,
    not the red «не работает»."""

    def chips(self, lang):
        with open(os.path.join(STATIC, "graph.js"), encoding="utf-8") as f:
            part = jsparts.function(f.read(), "inboundChip")
        return run_node(window_with(lang, ["graph-i18n-%s.js" % lang]) + """
const D = window.KaskadGraphI18n, t = (k) => (D[k] === undefined ? "MISSING:" + k : D[k]), tn = (k, n) => t(k) + ":" + n;
%s
console.log(JSON.stringify([inboundChip(true, { running: false, idle: true }), inboundChip(true, { running: false }),
  inboundChip(true, { running: false, idle: false }), inboundChip(false, { running: false, idle: true }),
  inboundChip(true, { running: true }), inboundChip(true, null)]));""" % part)

    def test_idle_waits(self):
        wait, down, down2, off, run, nodata = self.chips("ru")
        self.assertEqual(wait, ["", "ждёт первого устройства"])
        self.assertEqual((down, down2), (["bad", "не работает"], ["bad", "не работает"]))
        self.assertEqual((off[0], run[0], nodata[0]), ("", "ok", ""))
        self.assertEqual(self.chips("en")[0], ["", "waiting for the first device"])


class BotIdleTest(GwBotCase):
    """REV №2: the gateway screen of the bot — live.json idle: «⏳ ждёт первого устройства», not «🔴 НЕ работает»."""

    def test_idle_waits(self):
        self.gateway_on()
        self.make_app()
        lv = {"wg": {"running": False, "idle": True, "sessions": 0}, "awg2": {"running": False, "sessions": 0}}
        self.live(inbounds=lv)
        self.press("gw")
        text = self.last_text()
        self.assertIn("• WireGuard — ⏳ ждёт первого устройства", text)
        self.assertIn("• AmneziaWG 2.0 — 🔴 НЕ работает", text)            # not idle: down as before
        from kaskad.bot import gateway as bgw
        with mock.patch.dict(os.environ, {"KASKAD_LANG": "en"}):
            text = bgw.status_text(state.load(), {"v": 1, "ts": self.now - 5, "inbounds": lv}, self.now)
        self.assertIn("— ⏳ waiting for the first device", text)
        self.assertNotIn("WireGuard — 🔴", text)


class DirectOkHelpTest(unittest.TestCase):
    """Проход 4, мелочь: «gw route --direct-ok» — «одного --yes мало», а ключа --yes у gw route нет."""

    def help_of(self, argv, lang):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.dict(os.environ, {"KASKAD_LANG": lang}):
            try:
                cli.main(argv + ["--help"])
            except SystemExit:
                pass
        return out.getvalue()

    def test_no_yes_where_there_is_none(self):
        for lang in ("ru", "en"):
            for argv in (["gw", "route"], ["gw", "user", "add"], ["gw", "user", "route"], ["gw", "device", "add"],
                         ["gw", "device", "route"]):
                text = self.help_of(argv, lang)
                self.assertIn("--direct-ok", text, (argv, lang))
                self.assertNotIn("--yes", text, (argv, lang))
                self.assertIsNone(re.search(r"--yes", text))
        with mock.patch.dict(os.environ, {"KASKAD_LANG": "ru"}):
            self.assertEqual(tr("gw_cli.help.direct_ok"), "согласие: устройства пойдут мимо выходов")
            self.assertIn("--yes", tr("gw_cfgcli.help.direct_ok"))           # the commands that do have --yes


if __name__ == "__main__":
    unittest.main()
