"""The bot's separate Xray has only the out_N actually built by install.sh."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from kaskad.gw import collect, exits, policy, tgproxy, ttlink
from tests.gw import test_tg_proxy as tg
from tests.test_334_xray import parser


def key(host):
    return "vless://11111111-2222-3333-4444-000000000001@%s:443?security=tls&type=tcp" % host


class BotPaths(unittest.TestCase):
    setUp = tg.BashBotConfigTest.setUp
    kaskadctl = tg.BashBotConfigTest.kaskadctl
    run_sh = tg.BashBotConfigTest.run_sh
    cfg = tg.BashBotConfigTest.cfg
    tags = tg.BashBotConfigTest.tags

    def prepare(self, lines):
        env = patch.dict(os.environ, KASKAD_ROOT=self.root)
        env.start()
        self.addCleanup(env.stop)
        Path(self.eg, "upstream.txt").write_text("\n".join(lines) + "\n")
        rows = exits.pool(parser=parser())
        self.assertEqual(len(rows), len(lines))
        self.assertTrue(all(exits.parsed(e) for e in rows))
        ids = [e["id"] for e in rows]
        st = tg.st_with([policy.default_group("main", exits=ids)])
        self.kaskadctl(" ".join(map(str, tgproxy.indexes(st)["indexes"])) + "\n")
        decision = {"states": dict.fromkeys(ids, "ok"),
                    "exit_metrics": {eid: {"rtt_kind": "tcp", "rtt": 10 + i * 50} for i, eid in enumerate(ids)}}
        return st, decision, rows

    @staticmethod
    def sidecar():
        return ttlink.encode(dict(hostname="tt.example.test", addresses=["tt.example.test:443"],
                                  username="example", password="sample"))

    def test_fast_sidecar_cannot_win_or_renumber_the_proxy(self):
        st, decision, rows = self.prepare([self.sidecar(), key("egress.example.test")])
        self.assertEqual(tgproxy.indexes(st)["indexes"], [2])
        self.assertEqual(tgproxy.indexes({})["indexes"], [2])
        self.assertEqual(tgproxy.choices(st)["groups"][0]["keys"], 1)
        self.assertEqual(self.run_sh("egress_bot_config", gw=True)[0], 0)
        self.assertEqual(self.tags(), ["out_2"])
        self.assertEqual(collect._bot_target(st, decision, rows), "out_2")
        decision["states"][rows[1]["id"]] = "off"
        self.assertIsNone(collect._bot_target(st, decision, rows))

    def test_only_sidecar_keeps_the_previous_proxy_and_does_not_enable_direct(self):
        st, decision, rows = self.prepare([self.sidecar()])
        self.assertIsNone(collect._bot_target(st, decision, rows))
        self.assertEqual(tgproxy.choices(st)["groups"][0]["keys"], 0)
        old = Path(self.eg, "config.json")
        old.write_text('{"previous":true}')
        rc, output = self.run_sh(tg.BashBotConfigTest.REBUILD + "egress_tg_rebuild_now", gw=True)
        self.assertEqual(rc, 1)
        self.assertNotIn("SAVE BOT_PROXY=", output)
        self.assertNotIn("UNITS_OFF", output)
        self.assertEqual(self.cfg(), {"previous": True})

    def test_omitted_outbounds_and_rebuild(self):
        st, decision, rows = self.prepare([key("one.example.test"), key("two.example.test")])
        self.kaskadctl("2\n")
        self.assertEqual(self.run_sh("egress_bot_config", gw=True)[0], 0)
        self.assertEqual(collect._bot_target(st, decision, rows), "out_2")
        self.kaskadctl("1 2\n")
        self.assertEqual(self.run_sh("egress_bot_config", gw=True)[0], 0)
        self.assertEqual(collect._bot_target(st, decision, rows), "out_1")

    def test_old_proxy_is_rebuilt_for_names_and_keeps_literal_ipv4(self):
        self.prepare([key("server.example.test"), key("192.0.2.8")])
        self.assertEqual(self.run_sh(tg.BashBotConfigTest.REBUILD + "egress_tg_rebuild_now", gw=True)[0], 0)
        strategies = [o["streamSettings"]["sockopt"]["domainStrategy"] for o in self.cfg()["outbounds"]
                      if o["tag"].startswith("out_")]
        self.assertEqual(strategies, ["ForceIPv4v6", "ForceIPv4"])
        unit = Path(self.root, "etc/systemd/system/kaskad-egress.service")
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.touch()
        self.assertEqual(self.run_sh("egress_bot_cfg_stale", gw=True)[0], 1)
        Path(self.eg, ".bot-config-ver").write_text("2\n")
        self.assertEqual(self.run_sh("egress_bot_cfg_stale", gw=True)[0], 0)

    # Exercise config generation, file replacement and both branches with isolated units.
    SERVICE = r"""
[[ "$K3_UNIT_DIR" == "$KASKAD_ROOT/etc/systemd/system" ]] || exit 23
egress_ensure_xray() { :; }
egress_tofu_snap() { :; }
egress_xray_heal() { :; }
egress_awg_sync() { :; }
egress_awg_warn_codes() { :; }
egress_vless_warn_codes() { :; }
k3_gw_pool_changed() { :; }
egress_probe_install() { echo PROBE; }
if ! egress_xray_bin >/dev/null; then egress_xray_bin() { echo /usr/bin/true; }; fi
systemctl() {
    if [[ "$1" == restart && "$2" == kaskad-egress ]]; then echo START; [ "$fail" != start ]; return; fi
    if [[ "$1" == is-active ]]; then [ "$fail" != inactive ]; return; fi
    if [[ "$1" == restart && "$2" == kaskad-bot ]]; then echo BOT; fi
    return 0
}
mv() {
    if [[ "$fail" == move && "$2" == "$EGRESS_DIR/.config.new.json" ]]; then return 1; fi
    command mv "$@"
}
"""

    def old_service(self):
        self.kaskadctl("1 3\n")
        unit = Path(self.root, "etc/systemd/system/kaskad-egress.service")
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text("old unit")
        Path(self.eg, ".bot-config-ver").write_text("2\n")
        Path(self.eg, "config.json").write_text('{"old": true}')

    def test_service_failure_keeps_proxy_uncommitted_until_retry(self):
        self.old_service()
        settings = Path(self.eg).parent / "config"
        for rebuild in ("egress_tg_rebuild_now", "egress_rebuild"):
            for fault in ("start", "inactive", "move"):
                with self.subTest(rebuild=rebuild, fault=fault):
                    settings.write_text('BOT_PROXY="old"\n')
                    Path(self.eg, "config.json").write_text('{"old": true}')
                    rc, out = self.run_sh(self.SERVICE + "fail=" + fault + "; " + rebuild)
                    self.assertEqual(rc, 1, out)
                    self.assertEqual(settings.read_text(), 'BOT_PROXY="old"\n')
                    self.assertNotIn("PROBE", out)
                    self.assertNotIn("BOT", out)
                    if fault == "move":
                        self.assertNotIn("START", out)
                        self.assertEqual(self.cfg(), {"old": True})
                        self.assertFalse(Path(self.eg, ".config.new.json").exists())
                    else:
                        self.assertIn("START", out)
                    rc, out = self.run_sh(self.SERVICE + "egress_bot_cfg_stale && " + rebuild)
                    self.assertEqual(rc, 0, out)
                    self.assertIn('BOT_PROXY="socks5h://127.0.0.1:', settings.read_text())
                    self.assertIn("BOT", out)
                    self.assertEqual(Path(self.eg, ".bot-config-ver").read_text().strip(), "3")

    def test_config_write_failures_do_not_commit_proxy_or_read_old_settings(self):
        self.old_service()
        settings = Path(self.eg).parent / "config"
        previous = 'KASKAD_LANG="en"\nBOT_PROXY="old"\n'
        for fault in ("grep", "printf", "mv"):
            with self.subTest(fault=fault):
                settings.write_text(previous)
                rc, out = self.run_sh(self.SERVICE + "fail=" + fault + r"""
grep() {
    if [[ "$fail" == grep && "$1" == -v && "$3" == "$KASKAD_CONF" ]]; then return 2; fi
    command grep "$@"
}
printf() {
    if [[ "$fail" == printf && "$2" == BOT_PROXY ]]; then return 1; fi
    builtin printf "$@"
}
mv() {
    if [[ "$fail" == mv && "$3" == "$KASKAD_CONF" ]]; then return 1; fi
    command mv "$@"
}
BOT_PROXY=unchanged
egress_tg_rebuild_now
rc=$?
[[ "$BOT_PROXY" == unchanged ]] || exit 24
egress_bot_cfg_stale || exit 25
exit "$rc"
""")
                self.assertEqual(rc, 1, out)
                self.assertIn("START", out)
                self.assertNotIn("BOT", out)
                self.assertEqual(settings.read_text(), previous)
                self.assertFalse(list(settings.parent.glob(".cfg.*")))

    def test_first_and_only_proxy_setting_can_be_saved(self):
        settings = Path(self.eg).parent / "config"
        rc, out = self.run_sh("save_config_val BOT_PROXY first && save_config_val BOT_PROXY second")
        self.assertEqual(rc, 0, out)
        self.assertEqual(settings.read_text(), 'BOT_PROXY="second"\n')
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)

    def test_background_upgrade_reports_restart_failure(self):
        self.old_service()
        rc, out = self.run_sh(self.SERVICE + """
egress_xray_follow() { :; }
egress_xray_gw_stale() { return 1; }
egress_tg_rebuild() { egress_tg_rebuild_now; }
fail=start
egress_xray_upgrade
""")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.run_sh("egress_bot_cfg_stale")[0], 0)

    def test_explicit_ipv4_source_and_renamed_subscription_stay_ipv4(self):
        p = parser()
        lines = [key(name + ".example.test") for name in ("bound", "renamed", "plain")]
        prefs = {exits.exit_id(lines[0]): {"src": "192.0.2.1"}, "e-1234567890": {"src": "192.0.2.2"}}
        Path(self.eg).parent.joinpath("state.json").write_text(json.dumps({"gateway": {"exits": prefs}}))
        Path(self.eg, "subs.json").write_text(json.dumps({"ids": {exits.exit_id(lines[1]): "e-1234567890"}}))
        with patch.object(p, "__file__", str(Path(self.eg, "egress_parse.py"))), \
                patch("socket.getaddrinfo", side_effect=AssertionError("no DNS at build time")):
            cfg, _ = p.build_config(lines, 10808, "", "leastPing", "60s", 100, 10851, 0, no_obs=True)
        strategies = [o["streamSettings"]["sockopt"]["domainStrategy"] for o in cfg["outbounds"][:3]]
        self.assertEqual(strategies, ["ForceIPv4", "ForceIPv4", "ForceIPv4v6"])
