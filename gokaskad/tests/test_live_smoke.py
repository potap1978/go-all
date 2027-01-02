"""tools/k3_live_smoke.py + tools/k3_live_smoke_node.py (owner 16.11: a fast live smoke check of a real server): the
masking, the parsing of systemctl/journal/kaskadctl output, the verdicts of the exits, the keys and the subscription,
the read-only guard, the summary and the exit code — offline, with a fake SSH wrapper that prints canned output."""

import base64
import importlib.util
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
import urllib.parse
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")


def _load(name):
    if TOOLS not in sys.path:
        sys.path.insert(0, TOOLS)
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


N = _load("k3_live_smoke_node")
M = _load("k3_live_smoke")

CONF = ("[Interface]\nPrivateKey = %s\nAddress = 10.66.0.7/32\nDNS = 10.66.0.1\nMTU = 1380\n\n[Peer]\n"
        "PublicKey = %s\nPresharedKey = %s\nEndpoint = 203.0.113.9:51820\nAllowedIPs = 0.0.0.0/0, ::/0\n"
        % ("A" * 43 + "=", "B" * 43 + "=", "C" * 43 + "="))


def awg_line(name, conf=CONF):
    body = base64.urlsafe_b64encode(conf.encode("utf-8")).decode("ascii").rstrip("=")
    return "amneziawg://%s#%s" % (body, urllib.parse.quote(name, safe=""))


class MaskTest(unittest.TestCase):
    def test_addresses_links_keys_tokens(self):
        s = ("node 203.0.113.9 and 2a01:4f8:c0c:1234::1 via https://panel.example.org/abc/ key vless://uuid@h:443#x "
             "page /p/AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd PrivateKey = %s id 123e4567-e89b-12d3-a456-426614174000 "
             "host vpn.example.com" % ("Q" * 43 + "="))
        out = N.mask_text(s)
        for bad in ("203.0.113.9", "2a01:4f8", "panel.example.org", "uuid@h", "AbCdEfGh", "Q" * 43,
                    "123e4567", "vpn.example.com"):
            self.assertNotIn(bad, out, bad)
        self.assertIn("vless://<masked>", out)
        self.assertIn("/p/<masked>", out)

    def test_version_time_and_files_stay(self):
        out = N.mask_text("goKaskad K-3 3.3.7.26 at 21:22:24, Версия 3.3.7.25, unit kaskad-gw-xray.service, "
                          "file state.json, 125 ms, AmneziaWG 2.0")
        for good in ("3.3.7.26", "21:22:24", "3.3.7.25", "kaskad-gw-xray.service", "state.json", "AmneziaWG 2.0"):
            self.assertIn(good, out, good)

    def test_keep_and_known(self):
        self.assertIn("3.3.7.26", N.mask_text("3.3.7.26 alone", keep=["3.3.7.26"]))
        self.assertNotIn("3.3.7.26", N.mask_text("3.3.7.26 alone"))
        self.assertEqual(N.mask_text("my-node-name says hi", known=["my-node-name"]), "<masked> says hi")
        # a known literal equal to the version is not masked (the version is in the state too)
        self.assertIn("3.3.7.26", N.mask_text("v 3.3.7.26", known=["3.3.7.26"], keep=["3.3.7.26"]))

    def test_mask_all_nested_and_collect(self):
        doc = {"a": ["x 198.51.100.4", {"b": "c.example.net"}], "n": 5}
        out = N.mask_all(doc)
        self.assertNotIn("198.51.100.4", json.dumps(out))
        self.assertNotIn("example.net", json.dumps(out))
        self.assertEqual(out["n"], 5)
        found = N.collect_sensitive({"host": "203.0.113.9", "d": ["node.example.org", "state.json"],
                                     "v6": "2001:db8::5"})
        self.assertEqual(found, {"203.0.113.9", "node.example.org", "2001:db8::5"})


class NodeParseTest(unittest.TestCase):
    def test_version(self):
        self.assertEqual(N.parse_version("goKaskad K-3 3.3.7.26\n"), "3.3.7.26")
        self.assertIsNone(N.parse_version("usage: kaskadctl"))

    def test_key_units_from_installed(self):
        uf = N.parse_unit_files("kaskad-panel.service enabled enabled\nkaskad-gw-rules.service static -\n"
                                "kaskad-leg@.service indirect enabled\nkaskad-exit-node@.service disabled enabled\n"
                                "kaskad-gw-probe.timer enabled enabled\nxray.service masked -\n")
        units = N.key_units(uf, ["kaskad-leg@kawg1.service", "kaskad-exit-node@x.service"])
        self.assertEqual(units, ["kaskad-gw-probe.timer", "kaskad-leg@kawg1.service", "kaskad-panel.service"])

    def test_units_verdict(self):
        show = ("Id=kaskad-panel.service\nActiveState=active\nSubState=running\nUnitFileState=enabled\n\n"
                "Id=kaskad-gw-wg.service\nActiveState=active\nSubState=exited\nUnitFileState=enabled\n\n"
                "Id=kaskad-leg@old.service\nActiveState=inactive\nSubState=dead\nUnitFileState=disabled\n")
        st, detail, _ = N.units_verdict(N.parse_systemctl_show(show))
        self.assertEqual(st, N.PASS, detail)                   # the stale, not enabled instance is no fault
        st, detail, bad = N.units_verdict(N.parse_systemctl_show(
            show + "\nId=kaskad-dns.service\nActiveState=failed\nSubState=failed\nUnitFileState=enabled\n"))
        self.assertEqual(st, N.FAIL)
        self.assertIn("kaskad-dns.service", detail)
        st, _, _ = N.units_verdict([{"Id": "kaskad-gw-probe.service", "ActiveState": "activating"}])
        self.assertEqual(st, N.WARN)

    def test_restarted(self):
        before = [{"Id": "a.service", "ActiveState": "active", "ActiveEnterTimestampMonotonic": "100"},
                  {"Id": "b.service", "ActiveState": "active", "ActiveEnterTimestampMonotonic": "200"},
                  {"Id": "c.service", "ActiveState": "active", "ActiveEnterTimestampMonotonic": "300"}]
        after = [{"Id": "a.service", "ActiveState": "active", "ActiveEnterTimestampMonotonic": "100"},
                 {"Id": "b.service", "ActiveState": "active", "ActiveEnterTimestampMonotonic": "250"},
                 {"Id": "c.service", "ActiveState": "failed", "ActiveEnterTimestampMonotonic": "300"}]
        self.assertEqual(N.restarted(before, after), ["b.service", "c.service"])
        self.assertEqual(N.restarted(before, before), [])

    def test_failed_journal_repair(self):
        self.assertEqual(N.parse_failed("● kaskad-dns.service loaded failed failed DNS\n"), ["kaskad-dns.service"])
        self.assertEqual(N.parse_failed(""), [])
        self.assertEqual(N.journal_verdict(3, 2, 0, [])[0], N.PASS)
        self.assertEqual(N.journal_verdict(3, 2, 1, ["1× x"])[0], N.WARN)
        log = ("[2026-11-15 05:37:25] GW repair: DNS — исправил\n[2026-11-15 06:00:00] Самообновление -> v3.3.7.25\n"
               "[2026-11-15 06:10:00] SITE repair: nginx — включил nginx\n")
        import datetime
        import time as _t
        now = _t.mktime(datetime.datetime(2026, 11, 15, 6, 40).timetuple())       # 05:37 is 63 min ago
        last, recent = N.repair_lines(log, now)
        self.assertEqual(len(last), 2)                          # the self-update line is no repair
        self.assertEqual(recent, 1)


def _exit(i, eid, state="alive", rtt=120.0, group="main", enabled=True, tier="t1"):
    return {"id": eid, "index": i, "country": "FI", "state": state, "rtt_ms": rtt, "group": group, "tier": tier,
            "enabled": enabled, "usable": state == "alive", "kind": "awg", "role": "abroad"}


class ExitsTest(unittest.TestCase):
    def groups(self, ids):
        return {"groups": [{"id": "main", "name": "Основная", "exits": ids, "now_tiers": ["t1"],
                            "tiers": [{"id": "t1", "exits": ids}]}]}

    def test_all_alive(self):
        ex = {"exits": [_exit(1, "e-1"), _exit(2, "e-2")]}
        rows = N.exits_verdict(ex, self.groups(["e-1", "e-2"]))
        self.assertEqual(N.worst(r["status"] for r in rows), N.PASS, rows)

    def test_one_dead_warn_all_dead_fail(self):
        ex = {"exits": [_exit(1, "e-1"), _exit(2, "e-2", state="dead", rtt=None)]}
        rows = N.exits_verdict(ex, self.groups(["e-1", "e-2"]))
        self.assertEqual([r["status"] for r in rows if r["id"] == "exits.exit.e-2"], [N.WARN])
        self.assertEqual([r["status"] for r in rows if r["id"] == "exits.group.main"], [N.PASS])
        ex = {"exits": [_exit(1, "e-1", state="dead"), _exit(2, "e-2", state="dead"),
                        _exit(3, "e-3", enabled=False)]}
        rows = N.exits_verdict(ex, self.groups(["e-1", "e-2", "e-3"]))
        self.assertEqual([r["status"] for r in rows if r["id"] == "exits.group.main"], [N.FAIL])

    def test_mapping_stale_id(self):
        ex = {"exits": [_exit(1, "e-1")]}
        rows = N.exits_verdict(ex, self.groups(["e-1", "e-gone"]))
        m = [r for r in rows if r["id"] == "exits.mapping"][0]
        self.assertEqual(m["status"], N.FAIL)
        self.assertIn("deleted exit", m["detail"])


class KeysTest(unittest.TestCase):
    def test_links(self):
        ok = N.validate_link(awg_line("goKaskad K-3 · AmneziaWG 2.0 · iPhone"))
        self.assertEqual(ok, (True, "amneziawg://", ""))
        hy = "hysteria2://pass@203.0.113.9:443?sni=x#" + urllib.parse.quote("goKaskad K-3 · Hysteria2 · Mac")
        self.assertTrue(N.validate_link(hy)[0])
        self.assertFalse(N.validate_link("hysteria2://203.0.113.9:443#" + urllib.parse.quote("goKaskad K-3 · H"))[0])
        self.assertFalse(N.validate_link(awg_line("Other · AmneziaWG"))[0])
        self.assertFalse(N.validate_link("foo://x#goKaskad%20K-3%20%C2%B7%20x")[0])
        self.assertFalse(N.validate_link(awg_line("goKaskad K-3 · X", conf="[Interface]\n"))[0])
        self.assertFalse(N.validate_link("no scheme")[0])

    def test_items(self):
        self.assertEqual(N.validate_item({"format": "conf", "body": CONF, "filename": "a.conf"}), (True, ""))
        self.assertFalse(N.validate_item({"format": "conf", "body": "[Interface]\n", "filename": "a.conf"})[0])
        self.assertFalse(N.validate_item({"format": "vpn", "body": "nope"})[0])
        self.assertTrue(N.validate_item({"format": "qr", "body": ["x", "y"]})[0])
        self.assertFalse(N.validate_item({"format": "qr", "body": []})[0])
        self.assertFalse(N.validate_item({"format": "link", "body": ""})[0])
        self.assertTrue(N.validate_item({"format": "fields", "body": [["Login", "x"]]})[0])

    def test_sub_body(self):
        name = "goKaskad K-3 · AmneziaWG 2.0 · iPhone"
        links = [awg_line(name)]
        plan = [{"device": "d-1", "kind": "awg2", "name": name}]
        devs = [{"id": "d-1", "name": "iPhone"}]
        self.assertEqual(N.check_sub_body(links, plan, devs, {"d-1": ["awg2"]})[0], N.PASS)
        st, detail = N.check_sub_body(links, plan, devs + [{"id": "d-2", "name": "Mac"}])
        self.assertEqual(st, N.FAIL)
        self.assertIn("«Mac» has no line", detail)
        self.assertEqual(N.check_sub_body(links * 2, plan * 2, devs)[0], N.FAIL)          # repeated lines
        self.assertEqual(N.check_sub_body(links, plan, devs, {"d-1": ["awg2", "hy2"]})[0], N.WARN)
        self.assertEqual(N.check_sub_body(links, plan, devs, {"d-1": ["awg2", "hy2"]}, recipe=True)[0], N.PASS)
        self.assertEqual(N.check_sub_body(links, [], devs)[0], N.FAIL)                    # plan ≠ body

    def test_subscription_names_follow_each_device_and_preview(self):
        from kaskad.gw import subrecipe
        devices = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
        options = [{"prefix": "Home", "clean_names": True}, {"clean_names": True}, {}]
        recipes = [{"read": {"pairs": [{"kind": "vless", "name": "{device}"}]}}, {}, {}]
        with mock.patch.object(subrecipe, "options", side_effect=options), \
                mock.patch.object(subrecipe, "effective", side_effect=recipes):
            rules = N.sub_name_rules({}, {}, devices)
        plan = [{"device": "a", "kind": "vless", "name": "Phone"},
                {"device": "a", "kind": "hy2", "name": "Home · Hysteria2"},
                {"device": "b", "kind": "awg2", "name": "Laptop"},
                {"device": "c", "kind": "awg2", "name": "goKaskad K-3 · Router"}]
        links = ["vless://user@example.com:443#Phone",
                 "hysteria2://user@example.com:443#" + urllib.parse.quote(plan[1]["name"]),
                 awg_line(plan[2]["name"]), awg_line(plan[3]["name"])]

        def check(lines, preview):
            return N.check_sub_body(lines, preview, devices, recipe=True, name_rules=rules)[0]

        self.assertEqual(check(links, plan), N.PASS)
        self.assertEqual(check([links[0] + "X"] + links[1:], plan), N.FAIL)
        self.assertEqual(check(["vless://example.com:443#Phone"] + links[1:], plan), N.FAIL)
        self.assertEqual(check(links[:2] + [awg_line("")] + links[3:], plan), N.FAIL)
        for i in (1, 3):
            bad, preview = list(links), list(plan)
            preview[i] = dict(plan[i], name="Other")
            bad[i] = links[i].partition("#")[0] + "#Other"
            self.assertEqual(check(bad, preview), N.FAIL)

    def test_sub_order_rule(self):
        cat = ["karing", "incy", "shadowrocket", "happ"]
        first, readers = ["incy", "karing"], ["incy"]
        both = {"links": True, "confs": True}
        self.assertEqual(N.expected_sub_order(cat, first, readers, both), ["incy", "karing", "shadowrocket", "happ"])
        self.assertEqual(N.expected_sub_order(cat, first, readers, {"links": False, "confs": True}), ["incy"])
        self.assertEqual(N.expected_sub_order(cat, first, readers, {"links": True, "confs": False}),
                         ["incy", "karing", "shadowrocket", "happ"])
        # the apps that read every line go ahead of «subscription_first» too
        self.assertEqual(N.expected_sub_order(["karing", "incy", "happ"], ["karing"], ["incy"], both),
                         ["incy", "karing", "happ"])
        self.assertTrue(N.check_sub_order(["incy", "karing", "happ"], cat, first, readers, both)[0])
        self.assertFalse(N.check_sub_order(["karing", "incy"], cat, first, readers, both)[0])
        self.assertFalse(N.check_sub_order(["incy", "happ", "karing"], cat, first, readers, both)[0])
        self.assertFalse(N.check_sub_order(["incy", "karing"], cat, first, readers, {"confs": True})[0])
        self.assertFalse(N.check_sub_order(["incy", "v2box"], cat, first, readers, both)[0])


class E2EHelpersTest(unittest.TestCase):
    def test_conf(self):
        pc = N.parse_conf(CONF)
        self.assertEqual(pc["iface"]["Address"], "10.66.0.7/32")
        self.assertEqual(pc["peer"]["Endpoint"], "203.0.113.9:51820")
        sc = N.setconf_text(CONF)
        for k in ("Address", "DNS", "MTU"):
            self.assertNotIn(k + " =", sc)
        self.assertIn("PrivateKey =", sc)
        self.assertEqual(N.first_ip4("fd00::7/128, 10.66.0.7/32"), ("10.66.0.7", "10.66.0.7/32"))
        self.assertEqual(N.echo_ip('"198.51.100.4"\n'), "198.51.100.4")
        self.assertIsNone(N.echo_ip("<html>"))

    def test_mutating(self):
        for argv in (["systemctl", "restart", "x"], ["nft", "add", "rule"], ["ip", "link", "set", "a", "up"],
                     ["wg", "set", "kgw-wg"], ["rm", "-f", "x"], ["/usr/sbin/sysctl", "-w", "a=1"],
                     ["openssl", "req", "-out", "x"], ["sed", "-i", "s/a/b/", "f"]):
            self.assertTrue(N.mutating(argv), argv)
        for argv in (["systemctl", "show", "x"], ["nft", "list", "ruleset"], ["ip", "-j", "addr", "show"],
                     ["wg", "show"], ["xray", "x25519"], ["openssl", "x509", "-noout"], []):
            self.assertFalse(N.mutating(argv), argv)

    def test_read_only_guard(self):
        with tempfile.TemporaryDirectory() as d:
            mine, other = os.path.join(d, "mine"), os.path.join(d, "other")
            os.mkdir(mine)
            ro = N.ReadOnly(allow=(mine,))
            real_open = open
            with ro:
                with open(os.path.join(mine, "ok"), "w") as f:
                    f.write("x")
                with self.assertRaises(N.WriteBlocked):
                    open(os.path.join(other, "no"), "w")
                with self.assertRaises(N.WriteBlocked):
                    tempfile.mkstemp(dir=d)
                with self.assertRaises(N.WriteBlocked):
                    os.rename(os.path.join(mine, "ok"), os.path.join(d, "moved"))
                with open(os.path.join(mine, "ok")) as f:                 # reads pass
                    self.assertEqual(f.read(), "x")
                with open(os.path.join(d, "a.lock"), "w"):                 # lock files pass
                    pass
            self.assertIs(open, real_open)
            self.assertEqual(len(ro.blocked), 3)
            with open(os.path.join(d, "after"), "w") as f:                # restored
                f.write("y")


class GuardTest(unittest.TestCase):
    """REV-26 B5: the read-only guard refuses what it claims to refuse."""

    def test_runner_refuses_writes(self):
        class Inner(object):
            ran = []

            def run(self, argv, *a, **k):
                self.ran.append(list(argv))
                return "ok"

            def which(self, name):
                return "/usr/bin/" + name
        ro, inner = N.ReadOnly(), Inner()
        g = N.GuardRunner(inner, ro)
        for argv in (["systemctl", "restart", "kaskad-panel"], ["kaskadctl", "gw", "user", "add", "x"],
                     ["ip", "link", "add", "x", "type", "wireguard"], ["/usr/sbin/nft", "-f", "/tmp/x"]):
            with self.assertRaises(N.WriteBlocked):
                g.run(argv)
        self.assertEqual(g.run(["systemctl", "show", "x"]), "ok")
        self.assertEqual(inner.ran, [["systemctl", "show", "x"]])          # the refused ones never reached it
        self.assertEqual(len(ro.blocked), 4)

    def test_file_ops_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            mine = os.path.join(d, "mine")
            os.mkdir(mine)
            victim = os.path.join(d, "victim")
            with open(victim, "w") as f:
                f.write("x")
            ro = N.ReadOnly(allow=(mine,))
            with ro:
                for fn, args in ((os.remove, (victim,)), (os.unlink, (victim,)), (os.mkdir, (os.path.join(d, "new"),)),
                                 (os.chmod, (victim, 0o600))):
                    with self.assertRaises(N.WriteBlocked, msg=fn.__name__):
                        fn(*args)
                os.mkdir(os.path.join(mine, "sub"))                            # inside the allowed dir: fine
                os.chmod(os.path.join(mine, "sub"), 0o700)
            self.assertTrue(os.path.exists(victim))
            self.assertEqual(len(ro.blocked), 4)


def _fake_cli(d, name="kaskadctl"):
    """An executable named like the product's CLI: logs start (with its session id), sleeps FAKE_SLEEP, logs done,
    prints a user JSON. FAKE_HOLD_TERM: TERM is only logged (the product holds a change against it)."""
    p = os.path.join(d, name)
    with open(p, "w") as f:
        f.write("#!%s\nimport os, signal, sys, time\nlog = os.environ['FAKE_LOG']\n"
                "def w(s):\n    open(log, 'a').write(s + '\\n')\n"
                "if os.environ.get('FAKE_HOLD_TERM'):\n    signal.signal(signal.SIGTERM, lambda *a: w('term'))\n"
                "w('start sid=%%d' %% os.getsid(0))\ntime.sleep(float(os.environ.get('FAKE_SLEEP', '0')))\n"
                "w('done')\nprint('{\"user\": {\"id\": \"u-1\"}}')\n" % sys.executable)
    os.chmod(p, 0o755)
    return p


class StopSignalTest(unittest.TestCase):
    """REV-26 B1: a stop signal never kills the product's CLI in the middle of a change."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.d.name, "log")
        self.cli = _fake_cli(self.d.name)
        N._STOP["why"] = None
        self.old_alrm = signal.signal(signal.SIGALRM, N._on_signal)

    def tearDown(self):
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, self.old_alrm)
        N.settle_inflight(10)
        for p, _ in N._INFLIGHT:
            p.communicate()                                           # reap it, close its pipes
        del N._INFLIGHT[:]
        N._STOP["why"] = None
        self.d.cleanup()

    def logged(self):
        with open(self.log) as f:
            return f.read().split("\n")

    def test_signal_lets_the_cli_finish(self):
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_SLEEP": "1.0"}):
            signal.setitimer(signal.ITIMER_REAL, 0.3)               # the e2e deadline in the middle of «user add»
            rc, out, err = N.sh([self.cli, "gw", "user", "add", "zz", "--json"], timeout=20)
        self.assertEqual(rc, 0, err)                                   # not −9: it ran to its end
        self.assertIn('"u-1"', out)
        self.assertIn("done", self.logged())
        self.assertEqual(N.stop_reason(), "deadline")                  # only the flag; the steps stop after it
        with self.assertRaises(N.Abort):
            N.checkpoint()

    def test_cli_runs_in_its_own_session(self):
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log}):
            N.sh([self.cli, "gw", "user", "list", "--json"])
        sid = int([x for x in self.logged() if x.startswith("start")][0].split("=")[1])
        self.assertNotEqual(sid, os.getsid(0))                         # a signal to our group never reaches it

    def test_cli_timeout_terms_never_kills(self):
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_SLEEP": "1.2", "FAKE_HOLD_TERM": "1"}), \
                mock.patch.object(N, "CLI_GRACE", 5):
            rc, out, _ = N.sh([self.cli, "gw", "user", "add", "zz", "--json"], timeout=0.3)
        self.assertEqual(rc, 0)                                        # TERM held, finished within the grace
        self.assertIn('"u-1"', out)
        self.assertEqual([x for x in self.logged() if x in ("term", "done")], ["term", "done"])

    def test_cli_still_running_is_left_alone(self):
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_SLEEP": "1.5", "FAKE_HOLD_TERM": "1"}), \
                mock.patch.object(N, "CLI_GRACE", 0.3):
            rc, _, err = N.sh([self.cli, "gw", "user", "add", "zz", "--json"], timeout=0.3)
        self.assertEqual(rc, 124)
        self.assertIn("still running", err)
        self.assertEqual(len(N._INFLIGHT), 1)
        self.assertEqual(N.settle_inflight(10), [])                    # it ends by itself …
        self.assertEqual(N._INFLIGHT[0][0].returncode, 0)              # … not killed
        self.assertIn("done", self.logged())

    def test_other_commands_are_killed_on_timeout(self):
        t = time.time()
        self.assertEqual(N.sh(["sleep", "5"], timeout=0.3)[0], 124)
        self.assertLess(time.time() - t, 3)


class FakeNode(object):
    """The commands of check 4 on a pretend node (a python fake of ``sh``): users, devices, netns, links."""

    def __init__(self, add="ok", dele="ok", hooks=None, users=(), netns=(), links=()):
        self.add, self.dele, self.hooks = add, dele, dict(hooks or {})
        self.users = [dict(u) for u in users]
        self.devices, self.netns, self.links, self.calls = [], list(netns), list(links), []

    def __call__(self, argv, timeout=30, input=None):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        j = json.dumps
        if argv[:1] == ["kaskadctl"]:
            verb = " ".join(argv[1:4])
            if verb in self.hooks:
                self.hooks[verb]()
            if verb == "gw user list":
                return 0, j({"users": self.users}), ""
            if verb == "gw device list":
                return 0, j({"devices": self.devices}), ""
            if verb.startswith("gw user add"):
                if self.add == "fail":
                    return 1, "", "refused"
                self.users.append({"id": "u-77", "name": argv[4]})
                return (0, j({"user": {"id": "u-77"}}), "") if self.add == "ok" else (124, "", "timeout")
            if verb.startswith("gw user del"):
                if self.dele == "fail":
                    return 1, "", "locked"
                self.users = [u for u in self.users if u.get("id") != argv[4]]
                if self.dele != "orphan":                              # «orphan»: its device outlives it
                    self.devices = [d for d in self.devices if d.get("user") != argv[4]]
                return 0, j({"ok": True}), ""
            if verb.startswith("gw device add"):
                self.devices.append({"id": "d-77", "user": argv[4], "user_name": "?"})
                return 0, j({"device": {"id": "d-77"}}), ""
            if verb.startswith("gw issue"):
                return 0, j({"items": [{"format": "conf", "body": CONF}]}), ""
            if verb.startswith("rules status"):
                return 0, j({"default": "ru_direct",
                             "devices": [{"id": "d-77", "applied": "ru_direct", "ru": {"via": "direct"}}]}), ""
            return 1, "", "unknown"
        if argv[:3] == ["ip", "netns", "list"]:
            return 0, "".join(n + "\n" for n in self.netns), ""
        if argv[:3] == ["ip", "netns", "add"]:
            self.netns.append(argv[3])
            return 0, "", ""
        if argv[:3] == ["ip", "netns", "del"]:
            if argv[3] in self.netns:
                self.netns.remove(argv[3])
                return 0, "", ""
            return 1, "", "no such netns"
        if argv[:3] == ["ip", "netns", "exec"]:
            if "curl" in argv:
                return 0, ("198.51.100.77" if "ipify" in argv[-1] or "ifconfig" in argv[-1] or "icanhazip" in argv[-1]
                           else "203.0.113.1"), ""
            return 0, "", ""
        if argv[:1] == ["curl"]:
            return 0, "203.0.113.1", ""
        if argv[:4] == ["ip", "-o", "link", "show"]:
            return 0, "".join("%d: %s: <UP>\n" % (i + 2, n) for i, n in enumerate(self.links)), ""
        if argv[:3] == ["ip", "link", "show"]:
            return (0, "", "") if argv[3] in self.links else (1, "", "does not exist")
        if argv[:3] == ["ip", "link", "add"]:
            self.links.append(argv[3])
            return 0, "", ""
        if argv[:3] == ["ip", "link", "del"]:
            if argv[3] in self.links:
                self.links.remove(argv[3])
                return 0, "", ""
            return 1, "", "no such device"
        if argv[:4] == ["ip", "link", "set", argv[3]] and "netns" in argv:
            self.links.remove(argv[3])                                 # moved into the netns: gone with it
            return 0, "", ""
        if argv[:3] == ["ip", "-j", "addr"]:
            return 0, "[]", ""
        return 0, "", ""

    def writes(self):
        return [" ".join(c[1:4]) for c in self.calls if c[:1] == ["kaskadctl"] and c[3:4] and c[3] in ("add", "del")
                or c[:2] == ["kaskadctl", "gw"] and c[2:3] == ["issue"]]


def _fake_kaskad():
    """The kaskad modules check 4 imports, faked: WireGuard on."""
    kaskad, gw = types.ModuleType("kaskad"), types.ModuleType("kaskad.gw")
    st = types.ModuleType("kaskad.state")
    st.load = lambda: {}
    model = types.ModuleType("kaskad.gw.model")
    model.enabled_kinds = lambda s: ["wg"]
    reg = types.ModuleType("kaskad.gw.registry")
    reg.get = lambda k: object()
    kaskad.state, kaskad.gw, gw.model, gw.registry = st, gw, model, reg
    return {"kaskad": kaskad, "kaskad.state": st, "kaskad.gw": gw, "kaskad.gw.model": model,
            "kaskad.gw.registry": reg}


class E2ECleanupTest(unittest.TestCase):
    """REV-26 B1/B2/B5/B6/B7: check 4 on its failure paths — always undone, «nothing left» only after a real check."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.run_dir = os.path.join(self.d.name, "run")
        self.etc = os.path.join(self.d.name, "netns")
        os.mkdir(self.run_dir)
        os.mkdir(self.etc)
        self.lock = os.path.join(self.d.name, "lock")
        N._STOP["why"] = None
        self.patches = [mock.patch.object(N, "RUN_DIR", self.run_dir), mock.patch.object(N, "NETNS_ETC", self.etc),
                        mock.patch.object(N, "LOCK_NAME", self.lock), mock.patch.object(N, "CLI_GRACE", 0.1),
                        mock.patch.dict(sys.modules, _fake_kaskad()),
                        mock.patch.object(N.shutil, "which", lambda n: "/usr/bin/" + n)]
        for p in self.patches:
            p.start()
        self.handlers = dict((s, signal.getsignal(s)) for s in N.STOP_SIGNALS)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        signal.setitimer(signal.ITIMER_REAL, 0)
        for s, h in self.handlers.items():
            self.assertIs(signal.getsignal(s), h)                    # restored
        N._STOP["why"] = None
        self.d.cleanup()

    def run_e2e(self, node, deadline=30):
        with mock.patch.object(N, "sh", node):
            rows = N.e2e_checks({"sensitive": set(), "timing": {}}, deadline)
        return dict((r["id"], r) for r in rows)

    def assert_clean(self, node, rows):
        self.assertEqual(rows["e2e.cleanup"]["status"], N.PASS, rows["e2e.cleanup"]["detail"])
        self.assertIn("nothing left", rows["e2e.cleanup"]["detail"])
        self.assertEqual([u for u in node.users if u["name"].startswith("zz-smoke-")], [])
        self.assertEqual(node.devices, [])
        self.assertEqual((node.netns, node.links), ([], []))
        self.assertEqual(os.listdir(self.run_dir), [])
        self.assertEqual(os.listdir(self.etc), [])

    def test_full_run_passes_and_cleans(self):
        node = FakeNode(users=[{"id": "u-1", "name": "Мама"}])
        rows = self.run_e2e(node)
        self.assertEqual(rows["e2e.foreign"]["status"], N.PASS, rows["e2e.foreign"]["detail"])
        self.assertEqual(rows["e2e.ru"]["status"], N.PASS, rows["e2e.ru"]["detail"])
        self.assert_clean(node, rows)
        self.assertEqual(node.users, [{"id": "u-1", "name": "Мама"}])           # the owner's users untouched

    def test_user_add_timed_out_found_by_name(self):
        node = FakeNode(add="nojson")                       # written, no answer (a timeout, a mixed output)
        rows = self.run_e2e(node)
        self.assertEqual(rows["e2e.key"]["status"], N.FAIL)
        self.assertIn("user add", rows["e2e.key"]["detail"])
        self.assertIn("found by its name", rows["e2e.cleanup"]["detail"])
        self.assertIn("gw user del", node.writes())
        self.assert_clean(node, rows)

    def test_user_left_is_reported(self):
        node = FakeNode(add="nojson", dele="fail")
        rows = self.run_e2e(node)
        self.assertEqual(rows["e2e.cleanup"]["status"], N.FAIL)
        self.assertIn("left: temp user", rows["e2e.cleanup"]["detail"])
        node = FakeNode(dele="orphan")
        rows = self.run_e2e(node)
        self.assertEqual(rows["e2e.cleanup"]["status"], N.FAIL)                  # the devices are checked too
        self.assertIn("left: temp device", rows["e2e.cleanup"]["detail"])
        node = FakeNode()
        with mock.patch.object(N, "_devices_json", lambda: None):
            rows = self.run_e2e(node)
        self.assertEqual(rows["e2e.cleanup"]["status"], N.FAIL)                  # unreadable → not «nothing left»
        self.assertIn("device (list unreadable)", rows["e2e.cleanup"]["detail"])

    def test_signal_during_user_add(self):
        node = FakeNode(hooks={"gw user add": lambda: N._on_signal(signal.SIGTERM, None)})
        rows = self.run_e2e(node)
        self.assertEqual(rows["e2e.key"]["status"], N.FAIL)
        self.assertIn("stopped (SIGTERM) at «user add»", rows["e2e.key"]["detail"])
        self.assertNotIn("gw device add", node.writes())                       # stopped right after the add
        self.assert_clean(node, rows)

    def test_ssh_hangup_during_device_add(self):
        node = FakeNode(hooks={"gw device add": lambda: N._on_signal(signal.SIGHUP, None)})
        rows = self.run_e2e(node)
        self.assertIn("stopped (SIGHUP) at «device add»", rows["e2e.key"]["detail"])
        self.assertNotIn("gw issue", " ".join(node.writes()))
        self.assert_clean(node, rows)

    def test_deadline_alarm_mid_add(self):
        node = FakeNode(hooks={"gw user add": lambda: time.sleep(1.5)})
        rows = self.run_e2e(node, deadline=1.0)                # the alarm rings while «user add» runs
        self.assertIn("stopped (deadline) at «user add»", rows["e2e.key"]["detail"])
        self.assert_clean(node, rows)

    def test_stopped_before_start_leaves_nothing(self):
        N._on_signal(signal.SIGINT, None)
        node = FakeNode()
        rows = self.run_e2e(node)
        self.assertIn("stopped (SIGINT) at «start»", rows["e2e.key"]["detail"])
        self.assertEqual(node.writes(), [])
        self.assert_clean(node, rows)

    def test_lock_held_skips_and_touches_nothing(self):
        held = N.take_lock(self.lock)
        self.assertIsNotNone(held)
        try:
            node = FakeNode(users=[{"id": "u-9", "name": "zz-smoke-abc123"}], netns=["kss123456"])
            rows = self.run_e2e(node)
            self.assertEqual(rows["e2e.key"]["status"], N.SKIP)
            self.assertIn("another smoke run", rows["e2e.key"]["detail"])
            self.assertEqual(node.calls, [])                    # not even the sweep: that run's user is its own
        finally:
            held.close()
        again = N.take_lock(self.lock)
        self.assertIsNotNone(again)                             # released → the next run goes
        again.close()

    def test_sweep_takes_exact_names_only(self):
        near = ["zz-smoke-abc1234", "zz-smoke-ABCDEF", "zz-smoke-abc12", "zz-smokeabc123", "zz-smoke-abc12g", "Мама"]
        node = FakeNode(users=[{"id": "u-%d" % i, "name": n} for i, n in enumerate(["zz-smoke-abc123"] + near)],
                        netns=["kss123456", "kss1234567", "kss12345", "kssABCDEF"],
                        links=["kss654321", "kss6543210", "eth0"])
        for n in ("kss123456", "kss1234567"):
            os.mkdir(os.path.join(self.etc, n))
        for n in ("k3smoke-x1", "k3smoke", "xk3smoke-1", "k3smoke-a.b"):
            os.mkdir(os.path.join(self.run_dir, n))
        with mock.patch.object(N, "sh", node):
            gone, stuck = N.sweep_leftovers()
        self.assertEqual(sorted(gone), ["link", "netns", "resolv", "tmp", "user"])
        self.assertEqual(stuck, [])
        self.assertEqual(sorted(u["name"] for u in node.users), sorted(near))
        self.assertEqual(node.netns, ["kss1234567", "kss12345", "kssABCDEF"])
        self.assertEqual(node.links, ["kss6543210", "eth0"])
        self.assertEqual(os.listdir(self.etc), ["kss1234567"])
        self.assertEqual(sorted(os.listdir(self.run_dir)), ["k3smoke", "k3smoke-a.b", "xk3smoke-1"])


class BudgetTest(unittest.TestCase):
    """REV-26 B1: the e2e deadline fits the total budget with the cleanup reserve."""

    def run_main(self, argv):
        got = {}
        handlers = dict((s, signal.getsignal(s)) for s in N.STOP_SIGNALS)
        path, dwb = list(sys.path), sys.dont_write_bytecode
        import io
        from contextlib import redirect_stdout
        try:
            with mock.patch.object(N, "node_checks", lambda ctx: []), mock.patch.object(N, "exit_checks", lambda c: []), \
                    mock.patch.object(N, "key_checks", lambda ctx: []), mock.patch.object(N, "node_ips", lambda: set()), \
                    mock.patch.object(N, "e2e_checks", lambda ctx, dl: got.setdefault("deadline", dl) and []), \
                    redirect_stdout(io.StringIO()) as buf:
                N.main(argv)
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
            sys.path[:], sys.dont_write_bytecode = path, dwb
            N._STOP["why"] = None
        return got.get("deadline"), json.loads(buf.getvalue())

    def test_budget(self):
        dl, _ = self.run_main(["--e2e", "--deadline", "90", "--budget", "170"])
        self.assertTrue(N.E2E_MIN <= dl <= 170 - N.CLEANUP_RESERVE, dl)
        dl, _ = self.run_main(["--e2e", "--deadline", "90", "--budget", "500"])
        self.assertEqual(dl, 90)
        dl, doc = self.run_main(["--e2e", "--deadline", "90", "--budget", "60"])
        self.assertIsNone(dl)                                                  # 60 − 45 < E2E_MIN: not started
        row = [c for c in doc["checks"] if c["id"] == "e2e.key"][0]
        self.assertEqual(row["status"], N.SKIP)
        self.assertIn("too little left", row["detail"])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class LeakTest(unittest.TestCase):
    """REV-26 B4: what keeps a screenshot back (tools/k3_live_smoke_ui.mjs leakReasons, run by node)."""

    def leak(self, cases, allow=(), versions=()):
        js = ("import(%s).then(({ leakReasons }) => console.log(JSON.stringify(%s.map((t) => leakReasons(t, "
              "'panel.example.org', %s, %s)))))" % (json.dumps("file://" + os.path.join(TOOLS, "k3_live_smoke_ui.mjs")),
                                                     json.dumps(cases), json.dumps(list(allow)),
                                                     json.dumps(list(versions))))
        out = subprocess.run(["node", "-e", js], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr.decode()[-300:])
        return dict(zip(cases, json.loads(out.stdout.decode())))

    def test_withheld(self):
        bad = self.leak(["узел → 203.0.113.5", "узел -> 203.0.113.5", "dev 203.0.113.5", "2001:db8::1",
                         "exit.example.com", "адрес 203.0.113.5.", "v 203.0.113.5 и узел 203.0.113.5",
                         "Версия 3.3.7.26 и 198.51.100.7", "2a01:4f8:c0c:1234::1/64", "сайт пример.рф",
                         "https://sub.example.net/x", "admin@mail.example.org", "панель panel.example.org:8443",
                         "vless://abc@h:443", "/p/AbCdEfGhIjKlMnOpQrStUvWx"], versions=["3.3.7.26"])
        for text, why in bad.items():
            self.assertTrue(why, text)
        self.assertIn("public IP", bad["узел → 203.0.113.5"])
        self.assertIn("public IPv6", bad["2001:db8::1"])
        self.assertEqual(bad["exit.example.com"], ["domain (.com)"])
        self.assertIn("public IP", bad["v 203.0.113.5 и узел 203.0.113.5"])      # every occurrence is judged

    def test_passed(self):
        ok = self.leak(["Версия 3.3.7.26", "v3.3.7.26", "goKaskad K-3 3.3.7.26", "Обновление 3.3.7.25 → 3.3.7.26",
                        "3.3.7.26 alone", "10.66.0.7 и 192.168.1.1", "в 21:22:24, MAC aa:bb:cc:dd:ee:ff, fe80::1, ::1",
                        "state.json app.js kaskad-gw-xray.service", "github.com", "AmneziaWG 2.0, 125 мс"],
                       allow=["github.com"], versions=["3.3.7.26"])
        for text, why in ok.items():
            self.assertEqual(why, [], text)


FAKE_NODE = {"checks": [
    {"id": "node.version", "area": "Node", "name": "Version", "status": "PASS", "detail": "goKaskad K-3 3.3.7.26"},
    {"id": "exits.exit.e-1", "area": "Exits", "name": "Exit #1 FI", "status": "WARN",
     "detail": "dead, no RTT, endpoint 203.0.113.9"},
], "facts": {"version": "3.3.7.26", "users": 2, "sub_users": [{"name": "Мама", "links": False, "confs": True},
                                                              {"name": "Ноутбук", "links": True, "confs": True}]}}


class MacPartTest(unittest.TestCase):
    def wrapper(self, d, doc, rc=0):
        """A fake SSH wrapper: checks it got «<role> '<cmd>'» and the server part on stdin, prints canned JSON."""
        out = os.path.join(d, "out.json")
        with open(out, "w") as f:
            f.write("banner line\n" + json.dumps(doc) + "\n")
        w = os.path.join(d, "r.sh")
        with open(w, "w") as f:
            f.write('#!/bin/sh\n[ "$1" = hub ] || { echo "role?" >&2; exit 2; }\n'
                    'case "$2" in *"python3 -I -B -"*) ;; *) echo "cmd?" >&2; exit 3;; esac\n'
                    'grep -q k3_live_smoke_node >/dev/null || { echo "stdin?" >&2; exit 4; }\n'
                    'cat "%s"\nexit %d\n' % (out, rc))
        os.chmod(w, os.stat(w).st_mode | stat.S_IEXEC)
        return w

    def run_main(self, argv):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = M.main(argv)
        return code, buf.getvalue()

    def test_main_with_fake_wrapper(self):
        with tempfile.TemporaryDirectory() as d:
            doc = json.loads(json.dumps(FAKE_NODE))
            doc["checks"].append({"id": "x", "area": "Keys", "name": "Configs", "status": "FAIL",
                                  "detail": "vless://secret@203.0.113.9:443 at /p/AbCdEfGhIjKlMnOpQrStUvWxYz0123456"})
            code, out = self.run_main(["--ssh", self.wrapper(d, doc), "--no-e2e", "--out", os.path.join(d, "o")])
            self.assertEqual(code, 1)
            self.assertIn("FAIL  Keys", out)
            self.assertIn("SKIP  Screens", out)
            self.assertIn("goKaskad K-3 live smoke · 3.3.7.26", out)
            with open(os.path.join(d, "o", "report.json"), encoding="utf-8") as f:
                rep = json.load(f)
            self.assertEqual(rep["exit_code"], 1)
            self.assertEqual(rep["counts"]["FAIL"], 1)
            text = out + json.dumps(rep)
            for bad in ("203.0.113.9", "secret@", "AbCdEfGhIjKl"):
                self.assertNotIn(bad, text, bad)

    def test_warn_only_is_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            code, out = self.run_main(["--ssh", self.wrapper(d, FAKE_NODE), "--out", os.path.join(d, "o")])
            self.assertEqual(code, 0)
            self.assertIn("WARN  Exits", out)
            self.assertNotIn("203.0.113.9", out)

    def test_wrapper_failure_is_a_fail(self):
        with tempfile.TemporaryDirectory() as d:
            w = os.path.join(d, "r.sh")
            with open(w, "w") as f:
                f.write("#!/bin/sh\necho 'ssh: connect to host 203.0.113.9 port 22: refused' >&2\nexit 255\n")
            os.chmod(w, 0o755)
            code, out = self.run_main(["--ssh", w, "--out", os.path.join(d, "o")])
            self.assertEqual(code, 1)
            self.assertIn("Server part", out)
            self.assertNotIn("203.0.113.9", out)
            import io
            from contextlib import redirect_stderr
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(M.main(["--ssh", os.path.join(d, "missing")]), 2)
            self.assertIn("executable wrapper", err.getvalue())

    def test_access_file_and_masks(self):
        text = ("Панель goKaskad K-3\nАдрес панели: https://203-0-113-9.sslip.io/SeCrEtPaTh123/\nЛогин: admin\n"
                "Пароль: s3cret-Pass-word\n\nСертификат: Let's Encrypt\n")
        acc = M.parse_access(text)
        self.assertEqual(acc["login"], "admin")
        self.assertEqual(acc["password"], "s3cret-Pass-word")
        self.assertTrue(acc["url"].startswith("https://"))
        known = M.access_known(acc)
        s = N.mask_all("pw s3cret-Pass-word path /SeCrEtPaTh123/ host 203-0-113-9.sslip.io", known)
        for bad in ("s3cret", "SeCrEtPaTh", "203-0-113-9"):
            self.assertNotIn(bad, s)
        en = M.parse_access("Panel address: https://x.example.org/a/\nLogin: root\nPassword: pw123456\n")
        self.assertEqual((en["login"], en["password"]), ("root", "pw123456"))

    def test_ui_checks_and_pick(self):
        self.assertEqual(M.pick_give_user(FAKE_NODE["facts"]), "Ноутбук")
        ui = {"login": {"ok": True}, "logout": 200, "version": "3.3.7.26", "users_shown": 2, "errors": [],
              "pages": [
                  {"id": "overview", "title": "Обзор", "width": 1440, "ready": True, "key": {"ok": True, "detail": "d"},
                   "brand": True, "version": "3.3.7.26", "hscroll": 0, "console": [], "shot": "a.png"},
                  {"id": "overview", "title": "Обзор", "width": 390, "ready": True, "key": {"ok": True},
                   "hscroll": 12, "console": []},
                  {"id": "exits", "title": "Выходы", "width": 1440, "ready": True, "key": {"ok": False, "detail": "0 RTT"},
                   "brand": True, "version": "3.3.7.26", "hscroll": 0, "console": ["exception: TypeError x"]},
              ]}
        rows = dict((c["id"], c) for c in M.ui_checks(ui, FAKE_NODE["facts"]))
        self.assertEqual(rows["ui.login"]["status"], N.PASS)
        self.assertEqual(rows["ui.overview"]["status"], N.WARN)             # horizontal scroll at 390
        self.assertIn("horizontal scroll", rows["ui.overview"]["detail"])
        self.assertEqual(rows["ui.exits"]["status"], N.FAIL)
        self.assertEqual(rows["ui.users"]["status"], N.PASS)
        self.assertEqual(rows["ui.version"]["status"], N.PASS)
        bad = M.ui_checks({"login": {"ok": False, "detail": "refused"}}, {})
        self.assertEqual([c["status"] for c in bad], [N.FAIL])

    def test_node_command_foreground_and_budget(self):
        """REV-26 B1: the outer timeout TERMs the server part only (--foreground), KILL later; the budget is passed."""
        with tempfile.TemporaryDirectory() as d:
            got = os.path.join(d, "cmd")
            w = os.path.join(d, "r.sh")
            with open(w, "w") as f:
                f.write('#!/bin/sh\nprintf %%s "$2" > "%s"\ncat >/dev/null\necho \'{"checks": [], "facts": {}}\'\n' % got)
            os.chmod(w, 0o755)
            doc, why = M.run_node(w, "hub", True, 170, 90)
            self.assertEqual((doc, why), ({"checks": [], "facts": {}}, ""))
            with open(got) as f:
                cmd = f.read()
            self.assertTrue(cmd.startswith("timeout --foreground -k %d 170 python3 -I -B - --e2e " % M.KILL_AFTER), cmd)
            self.assertIn("--deadline 90 --budget 170", cmd)

    def test_child_gets_term_first(self):
        """REV-26 B8: on our timeout the child gets TERM and time to close (the UI part logs out, removes its
        Chrome profile) — not SIGKILL at once."""
        with tempfile.TemporaryDirectory() as d:
            mark = os.path.join(d, "term")
            code = ("import signal, sys, time\ndef bye(*a):\n    open(%r, 'w').write('term')\n    sys.exit(0)\n"
                    "signal.signal(signal.SIGTERM, bye)\nprint('{\"a\": 1}', flush=True)\ntime.sleep(20)\n" % mark)
            t = time.time()
            rc, out, _, why = M.run_child([sys.executable, "-c", code], timeout=1, grace=10)
            self.assertEqual((rc, why), (0, "timeout"))
            self.assertTrue(os.path.exists(mark))
            self.assertEqual(M.last_json(out.decode()), {"a": 1})
            self.assertLess(time.time() - t, 8)

    def test_layout_race_is_a_warn(self):
        ui = {"login": {"ok": True}, "logout": 200, "errors": [], "pages": [
            {"id": "rules", "title": "Правила", "width": 390, "ready": True, "key": {"ok": True, "detail": "d"},
             "hscroll": 0, "console": [], "layout": "did not switch to phone in 5 s, reloaded"}]}
        row = [c for c in M.ui_checks(ui, {}) if c["id"] == "ui.rules"][0]
        self.assertEqual(row["status"], N.WARN)
        self.assertIn("panel race", row["detail"])

    def test_table_and_exit_code(self):
        rows = [N.check("a", "Node", "N" * 50, N.PASS, "d" * 300), N.check("b", "Exits", "x", N.SKIP, "")]
        t = M.table(rows)
        self.assertIn("PASS 1 · WARN 0 · FAIL 0 · SKIP 1", t)
        self.assertTrue(all(len(line) <= 120 for line in t.splitlines()), t)
        self.assertEqual(M.exit_code(rows), 0)
        self.assertEqual(M.exit_code(rows + [N.check("c", "E2E", "y", N.FAIL)]), 1)
        self.assertEqual(M.last_json('noise\n{"a": 1}\n{bad\n'), {"a": 1})

    def test_ui11_smoke_mjs_ready_scheme_and_sub_ready_guards(self):
        src_path = os.path.join(ROOT, "tools", "k3_live_smoke_ui.mjs")
        with open(src_path, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("!p.querySelector('.gx-skel, .gx-loader, #schemeBox:empty, .kg-loading:not([hidden])')", src)
        self.assertIn("#schemeBox .gx-mlist, #schemeBox .gx-empty", src)
        self.assertIn("!document.querySelector('.kk-iss .gx-skel, .kk-iss .gx-skel__r, .kk-iss .gx-loader')", src)
        import shutil
        if not shutil.which("node"):
            return
        script = r"""
const fs = require("fs");
const src = fs.readFileSync(%r, "utf8");
const readyExpr = src.match(/const READY = `([^`]+)`;/)[1];
const schemeExpr = src.match(/scheme: `([^`]+)`,/)[1];
const subReadyExpr = src.match(/const SUB_READY = `([^`]+)`;/)[1];
const evalWith = (winWidth, pageSel, docSel) => {
  const p = pageSel ? { children: [1], querySelector: (q) => pageSel(q), querySelectorAll: (q) => pageSel(q, true) || [] } : null;
  const document = { querySelector: (q) => q === '.gx-page:not([hidden])' ? p : (docSel ? docSel(q) : null) };
  const window = { innerWidth: winWidth };
  return {
    ready: Function("document", "window", "return " + readyExpr)(document, window),
    scheme: Function("document", "window", "return " + schemeExpr)(document, window),
    subReady: Function("document", "window", "return " + subReadyExpr)(document, window),
  };
};
// 1. Desktop #scheme while .kg-loading is visible -> READY is false
const loading = evalWith(1440, (q) => q.includes(".kg-loading") ? {} : null, () => ({}));
if (loading.ready) process.exit(11);
if (loading.subReady) process.exit(12);
// 2. Phone #scheme (390) with .gx-mlist and only 12 svg nodes -> READY true AND KEYS.scheme.ok true
const phone = evalWith(390, (q, all) => {
  if (all) return q === '#schemeBox .gx-mlist__i' ? [1, 2] : new Array(12).fill(1);
  if (q.includes(".gx-mlist")) return {};
  if (q === "svg, canvas") return {};
  return null;
}, () => null);
if (!phone.ready || !phone.scheme.ok || !phone.subReady) process.exit(13);
// 3. Desktop #scheme (1440) with 25 svg nodes -> READY true AND KEYS.scheme.ok true
const desk = evalWith(1440, (q, all) => {
  if (all) return new Array(25).fill(1);
  if (q === "svg, canvas") return {};
  return null;
}, () => null);
if (!desk.ready || !desk.scheme.ok) process.exit(14);
// Current mobile view has no #schemeBox. One device row is needed, search alone isn't enough.
const list = n => Function("document", "window", "return " + schemeExpr)({querySelector: () => ({
  dataset:{page:"scheme"}, querySelector: q => [".kk-msearch",".gx-mlist .gx-mrow"].includes(q),
  querySelectorAll: q => q === ".gx-msec .kk-mrow2" ? new Array(n) : []
})}, {innerWidth:390});
if (!list(1).ok || list(0).ok) process.exit(15);
// Evaluate the actual template (including escaped regexp characters) for the desktop TCP/HTTP cells.
const exitCode = src.match(/exits: (`[^\x60]+`),/)[1];
const exitExpr = Function("PAGE_TXT", "return " + exitCode)("'работает'");
const latency = (v,w) => Function("document","window","return " + exitExpr)({
  querySelectorAll: () => [{offsetWidth:w,innerText:v}]
},{innerWidth:1440}).ok;
if (!latency("32 / 330",80) || !latency("UDP / 44",80) || latency("— / —",80) ||
    latency("UDP",80) || latency("32 / 330",0)) process.exit(16);
""" % src_path
        r = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
