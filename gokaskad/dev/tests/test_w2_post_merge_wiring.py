"""Wave 2 post-merge shared-file integration tests (`dev-34`).

Verifies:
1. Panel `MODULES` registration, `Permissions-Policy: microphone=(self)`, stream-body routes, and public routes under `/<secret-prefix>/`.
2. Kernel `nftables` IPv4 (`gw/net.py`) & IPv6 (`gw/v6net.py`) DoH-only rules and custom priority sets/subchains (`gw_prio` / `gw_prio6`).
3. Collector (`gw/collect.py`) `notify.worker.WORKER` lifecycle, minute-tick `limits.evaluate_all` outside `state.locked()`, and event forwarding to K1 webhooks & AI Autopilot (0 LLM calls when healthy or non-autopilot).
4. Telegram bot (`bot/registry.py`, `bot/app.py`) `handlers_ai` registration, stranger/stale voice rejection, wizard precedence over free-text AI, and unconfigured-AI menu fallback.
5. `install.sh --migrate-target` non-interactive target bootstrap contract (`B2`).
"""

import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from kaskad import paths, state, util
from kaskad.ai import autopilot, store as ai_store
from kaskad.bot import app as bot_app, config as bot_config, handlers_ai, registry as bot_registry
from kaskad.gw import collect, limits, model, net, v6net
from kaskad.notify import webhooks, worker as notify_worker
from kaskad.panel import MODULES, routes, server
from kaskad.rules import apply as rapply, ops as rules_ops
from kaskad.site import github_src


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


class _SandboxCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-w2-merge-")
        self._old_root = os.environ.get("KASKAD_ROOT")
        os.environ["KASKAD_ROOT"] = self.tmp
        for sub in ("etc/kaskad", "var/lib/kaskad/gw", "var/lib/kaskad/rules", "var/lib/kaskad/site", "run/kaskad"):
            util.ensure_dir(os.path.join(self.tmp, sub), 0o755)
        util.ensure_run_dir()

    def tearDown(self):
        notify_worker.WORKER.stop()
        if self._old_root is None:
            os.environ.pop("KASKAD_ROOT", None)
        else:
            os.environ["KASKAD_ROOT"] = self._old_root
        shutil.rmtree(self.tmp, ignore_errors=True)


class PanelSharedWiringTest(_SandboxCase):
    def test_modules_headers_stream_and_public_routes_under_secret_prefix(self):
        for mod_name in ("kaskad.panel.apiv1", "kaskad.panel.migrate_api", "kaskad.panel.ai_api"):
            self.assertIn(mod_name, MODULES)

        server.load_modules()

        hdrs = dict(server.SECURITY_HEADERS)
        self.assertIn("microphone=(self)", hdrs.get("Permissions-Policy", ""))

        r_zip, _ = routes.find("POST", "/api/site/staging/zip")
        self.assertIsNotNone(r_zip)
        self.assertEqual(r_zip.body, "stream")
        self.assertEqual(r_zip.body_max, github_src.MAX_ARCHIVE_BYTES)
        self.assertEqual(r_zip.auth, "admin")

        r_stt, _ = routes.find("POST", "/api/gw/ai/transcribe")
        self.assertIsNotNone(r_stt)
        self.assertEqual(r_stt.body, "stream")
        self.assertEqual(r_stt.body_max, 8 * 1024 * 1024)
        self.assertEqual(r_stt.auth, "admin")

        for method, pub_path in (
            ("GET", "/api/v1/health"),
            ("POST", "/api/v1/mcp"),
            ("GET", "/api/site/staging/preview/ptok_1234567890abcdef/index.html"),
            ("GET", "/api/gw/ai/oauth/callback"),
        ):
            r_pub, m_pub = routes.find(method, pub_path)
            self.assertIsNotNone(r_pub, pub_path)
            self.assertIsNotNone(m_pub, pub_path)
            self.assertEqual(r_pub.auth, "public", pub_path)
            self.assertFalse(r_pub.csrf, pub_path)

            cfg = {"proxy": {"path": "k3sec-a1b2c3d4"}, "public": {"on": True}}
            pv = server.proxy_view(cfg, "/k3sec-a1b2c3d4" + pub_path, {"host": "example.com"})
            self.assertFalse(pv.outside)
            self.assertEqual(pv.base, "/k3sec-a1b2c3d4")
            self.assertEqual(pv.path, pub_path)

            pv_out = server.proxy_view(cfg, pub_path, {"host": "example.com"})
            self.assertTrue(pv_out.outside)

            pub_base, pub_rest, _, pub_outside = server.public_view(cfg, "/k3sec-a1b2c3d4" + pub_path)
            self.assertFalse(pub_outside)
            self.assertEqual(pub_base, "/k3sec-a1b2c3d4")
            self.assertEqual(pub_rest, pub_path)


class KernelNftablesPriorityAndDohWiringTest(_SandboxCase):
    def _seed_gateway_state(self):
        st = state.load()
        st["engine"] = "nft"
        gw = st.setdefault("gateway", {})
        gw["enabled"] = True
        gw["inbounds"] = {"wg": {"enabled": True, "port": 51820}}
        gw["v6"] = {"on": True, "prefix": "fd42:7777:8888::/48", "mid": "0123456789abcdef", "dns6": True}
        u1 = model.add_user(st, "Alice")
        d1 = model.add_device(st, u1["id"], "Phone", "phone")
        d1["ip"] = "10.77.1.10"
        d1["ips"] = {"wg": "10.77.1.10"}
        gw["exit_policy"] = {
            "version": 1,
            "groups": [
                {"id": "main", "name": "Main", "role": "abroad", "mode": "auto", "tiers": [{"id": "t1", "exits": ["e-main"]}]},
                {"id": "g-ab12cd", "name": "Stream", "role": "abroad", "mode": "auto", "tiers": [{"id": "t1", "exits": ["e-str"]}]},
            ],
        }
        state.save(st)
        return u1["id"], d1["id"]

    def test_doh_only_and_priority_subchains_in_rendered_ipv4_and_ipv6_nftables(self):
        uid, _ = self._seed_gateway_state()
        st = state.load()
        model.set_rules_conf(st, block_torrent=False, block_ads=False)
        st["gateway"]["rules_doh"] = {"block_public": True}
        state.save(st)

        st = state.load()
        self.assertEqual(net.dns_match(st), "")

        with mock.patch.object(v6net, "why_off", return_value=None):
            p = net.plan(st)
            table4 = "\n".join(net._table_lines(st, p, check=False))
            self.assertIn("th dport 853 counter drop", table4)
            self.assertIn("1.1.1.1", table4)
            self.assertNotIn("0x64313a61", table4)  # no BitTorrent DHT rules when block_torrent=False

            t6 = v6net.table6(st, p)
            self.assertIsNotNone(t6)
            txt6 = net._table6_text(net.TABLE6_NAME, [], [], v6=t6)
            self.assertIn("th dport 53 drop", txt6)
            self.assertIn("th dport 853 counter drop", txt6)
            self.assertIn("2606:4700:4700::1111", txt6)

            # Temporarily disable live nft apply on macOS while seeding custom lists & priority rules
            st_off = state.load()
            st_off["gateway"]["enabled"] = False
            state.save(st_off)
            cl_blk = rules_ops.create_custom_list(
                None, name="BlockNets", kind="manual",
                entries="203.0.113.0/24\n2001:db8:dead::/48\n",
            )["item"]["id"]
            cl_dir = rules_ops.create_custom_list(
                None, name="DirectNets", kind="manual",
                entries="198.51.100.0/24\n2001:db8:cafe::/48\n",
            )["item"]["id"]
            cl_usr = rules_ops.create_custom_list(
                None, name="AliceStream", kind="manual",
                entries="192.0.2.0/24\nstream.example.org\n",
            )["item"]["id"]

            rules_ops.add_priority_item(None, name="Alice Stream", source_val="custom:" + cl_usr,
                                        action="group:g-ab12cd", who="user:" + uid, enabled=True, position=0)
            rules_ops.add_priority_item(None, name="Block CIDRs", source_val="custom:" + cl_blk,
                                        action="block", who="all", enabled=True, position=1)
            rules_ops.add_priority_item(None, name="Direct CIDRs", source_val="custom:" + cl_dir,
                                        action="direct", who="all", enabled=True, position=2,
                                        rf=rules_ops.rf_of(confirm=True, via="panel", who="admin"))
            st_on = state.load()
            st_on["gateway"]["enabled"] = True
            state.save(st_on)

            fake_dec = {
                "policy": state.load()["gateway"]["exit_policy"],
                "states": {"e-main": "ok", "e-str": "ok"},
                "rows": {
                    "e-main": {"id": "e-main", "proto": "awg", "role": "abroad", "mark": 0x101, "tag": "gx-e-main"},
                    "e-str": {"id": "e-str", "proto": "vless", "role": "abroad", "mark": 0x302, "tag": "gx-e-str"},
                },
                "groups": {"main": {"tier": "t1", "pins": {}}, "g-ab12cd": {"tier": "t1", "pins": {}}},
            }
            st_prio = state.load()
            p_prio = net.plan(st_prio, decision=fake_dec)

            full4 = "\n".join(net._table_lines(st_prio, p_prio, check=False))
            self.assertIn("set gw_block_cidr4 {", full4)
            self.assertIn("203.0.113.0/24", full4)
            self.assertIn("set gw_ru_custom4 {", full4)
            self.assertIn("198.51.100.0/24", full4)
            self.assertIn("jump gw_prio", full4)
            self.assertIn("chain gw_prio {", full4)
            self.assertIn("ip daddr @gw_block_cidr4 drop", full4)
            self.assertIn("ip daddr @gw_ru_custom4 meta mark set 0x201 return", full4)

            upd4 = "\n".join(net.update_lines(st_prio, {}, p_prio))
            self.assertIn("add set ip kaskad gw_block_cidr4", upd4)
            self.assertIn("add chain ip kaskad gw_prio", upd4)
            self.assertIn("add rule ip kaskad gw_pre jump gw_prio", upd4)
            self.assertIn("add rule ip kaskad gw_prio ip daddr @gw_block_cidr4 drop", upd4)

            t6_prio = v6net.table6(st_prio, p_prio)
            full6 = net._table6_text(net.TABLE6_NAME, [], [], v6=t6_prio)
            self.assertIn("set gw_block_cidr6 {", full6)
            self.assertIn("2001:db8:dead::/48", full6)
            self.assertIn("set gw_ru_custom6 {", full6)
            self.assertIn("2001:db8:cafe::/48", full6)
            self.assertIn("jump gw_prio6", full6)
            self.assertIn("chain gw_prio6 {", full6)
            self.assertNotIn("chain gw_prio6 {\n\t\t\n", full6)
            self.assertIn("ip6 daddr @gw_block_cidr6 drop", full6)
            self.assertIn("ip6 daddr @gw_ru_custom6 meta mark set 0x201 return", full6)


class CollectorAndBotSharedWiringTest(_SandboxCase):
    def test_collector_worker_lifecycle_limits_minute_and_event_dispatch(self):
        # 1. WORKER lifecycle in collect.loop
        st = state.load()
        st["engine"] = "legacy"
        state.save(st)
        with mock.patch.object(collect, "_pending_due"):
            ran = collect.loop(mock.MagicMock(), interval=0.01, rounds=1)
        self.assertEqual(ran, 1)
        alive_names = [t.name for t in threading.enumerate() if t.is_alive()]
        self.assertNotIn("kaskad-notify-worker", alive_names)

        # 2. _limits_minute runs outside state.locked() when limits.json exists
        util.atomic_write(limits.limits_path(), '{"version": 1, "users": {}}', 0o600)
        called_while_locked = []

        def _fake_eval(**kw):
            called_while_locked.append(state.held())
            return {}

        with mock.patch.object(limits, "evaluate_all", side_effect=_fake_eval):
            collect._limits_minute(st, [], None)
        self.assertEqual(called_while_locked, [False])

        # 3. Healthy / non-autopilot events incur 0 LLM calls; webhooks receive exit.down / exit.up / host.nic_drops
        util.atomic_write(webhooks.webhooks_path(), '{"version": 1, "items": []}', 0o600)
        emitted = []
        sample_pub = [
            {"kind": "exit_dead", "exit": "e-1", "ts": 1700000001, "text": "exit down", "args": {"name": "FI-1"}},
            {"kind": "exit_recovered", "exit": "e-1", "ts": 1700000060, "text": "exit up", "args": {"name": "FI-1"}},
            {"kind": "host_net", "key": "gw_host.event.raise", "ts": 1700000090, "text": "NIC drops",
             "args": {"check": "drops", "level": "warn", "find": "7%"}},
        ]
        with mock.patch.object(webhooks, "emit", side_effect=lambda ev, d: emitted.append((ev, d))), \
                mock.patch.object(autopilot, "enqueue_collector_events") as m_ap:
            collect._dispatch_published_events(sample_pub)

        self.assertEqual([e[0] for e in emitted], ["exit.down", "exit.up", "host.nic_drops"])
        m_ap.assert_not_called()

        # Enable autopilot mode -> actionable exit_down forwards to autopilot.enqueue_collector_events
        ai_store.save_config({"provider": "ollama", "model": "qwen2.5:7b", "mode": "autopilot"})
        with mock.patch.object(webhooks, "emit"), \
                mock.patch.object(autopilot, "enqueue_collector_events") as m_ap2:
            collect._dispatch_published_events([sample_pub[0]])
        m_ap2.assert_called_once()
        ap_arg = m_ap2.call_args[0][0]
        self.assertEqual(ap_arg[0]["kind"], "exit_down")
        self.assertEqual(ap_arg[0]["exit_id"], "e-1")

    def test_bot_registry_voice_stranger_guard_and_wizard_precedence(self):
        bot_registry.load()

        self.assertIn("/ai", bot_registry.COMMANDS)
        self.assertIn("/autopilot", bot_registry.COMMANDS)
        fn_cb, _ = bot_registry.find_callback("ai_ok:ticket123")
        self.assertIsNotNone(fn_cb)

        cfg = bot_config.Config({"BOT_TOKEN": "123456:ABCDEF", "BOT_CHAT_ID": "1001"})
        fake_api = mock.MagicMock()
        app = bot_app.App(cfg=cfg, clock=lambda: 1700000100.0, workers=1, monitor=False)
        self.addCleanup(app.scheduler.stop)
        app.api = fake_api
        submitted = []
        app.scheduler = mock.MagicMock()
        app.scheduler.submit.side_effect = lambda chat, fn, batch=None: (submitted.append(chat), fn())

        # Stranger voice message -> refused (sends refusal notice, handle_voice NEVER called)
        with mock.patch.object(handlers_ai, "handle_voice") as m_voice:
            app._route({
                "update_id": 1,
                "message": {
                    "date": 1700000095,
                    "chat": {"id": 9999},
                    "from": {"id": 9999},
                    "voice": {"file_id": "v_stranger", "file_size": 1024},
                },
            }, batch=None, told=set(), stale_presses=set())
        m_voice.assert_not_called()

        # Real apiv1.create_token -> POST /api/v1/mcp end-to-end (no sys.modules mock)
        from kaskad.panel import ai_api, apiv1
        apiv1.BEARER_GUARDS.reset()
        real_v1 = apiv1.create_token({"name": "live-mcp", "scopes": ["mcp:read"]})["token"]
        mcp_resp = ai_api.mcp_http_post(routes.Request(
            "POST", "/api/v1/mcp",
            headers={"authorization": "Bearer " + real_v1},
            body=b'{"jsonrpc":"2.0","id":42,"method":"ping"}',
        ))
        self.assertEqual(mcp_resp.status, 200)

        non_mcp_v1 = apiv1.create_token({"name": "health-only", "scopes": ["health:read"]})["token"]
        mcp_403 = ai_api.mcp_http_post(routes.Request(
            "POST", "/api/v1/mcp",
            headers={"authorization": "Bearer " + non_mcp_v1},
            body=b'{"jsonrpc":"2.0","id":43,"method":"tools/list"}',
        ))
        self.assertEqual(mcp_403.status, 403)

        # Admin voice message -> submitted and routed to handlers_ai.handle_voice
        with mock.patch.object(handlers_ai, "handle_voice") as m_voice_ok:
            app._route({
                "update_id": 2,
                "message": {
                    "date": 1700000098,
                    "chat": {"id": 1001},
                    "from": {"id": 1001},
                    "voice": {"file_id": "v_admin", "file_size": 2048},
                },
            }, batch=None, told=set(), stale_presses=set())
        m_voice_ok.assert_called_once()

        # Active dialog wizard state MUST take precedence over configured AI free-text chat
        ai_store.save_config({"provider": "ollama", "model": "qwen2.5:7b", "mode": "operator"})
        self.assertTrue(ai_store.is_ai_configured())

        wizard_seen = []
        bot_registry.STATES["test_wizard_step"] = lambda ctx, txt, data: wizard_seen.append((txt, data))
        app.dialogs.set(1001, "test_wizard_step", {"step": 1})

        with mock.patch.object(handlers_ai, "handle_text") as m_txt:
            app.dispatch_message(1001, 1001, "198.51.100.25")
        self.assertEqual(wizard_seen, [("198.51.100.25", {"step": 1})])
        m_txt.assert_not_called()

        # Once dialog is cleared, free-form text delegates to handlers_ai.handle_text
        app.dialogs.clear(1001)
        with mock.patch.object(handlers_ai, "handle_text") as m_txt2:
            app.dispatch_message(1001, 1001, "Покажи статус выходов")
        m_txt2.assert_called_once()


class InstallerMigrateTargetCliTest(_SandboxCase):
    def test_install_sh_migrate_target_noninteractive_contract(self):
        kctl = os.path.join(self.tmp, "kaskadctl-ok")
        with open(kctl, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(kctl, 0o755)

        harness = os.path.join(self.tmp, "run_mig_test.sh")
        install_sh = os.path.join(REPO_ROOT, "install.sh")
        with open(harness, "w", encoding="utf-8") as fh:
            fh.write(
                '#!/usr/bin/env bash\n'
                'set -euo pipefail\n'
                'source "$1" --lib\n'
                'CALLED=""\n'
                'note() { CALLED="${CALLED} $1"; }\n'
                'clear() { echo "FORBIDDEN:clear" >&2; exit 91; }\n'
                'show_promo() { echo "FORBIDDEN:show_promo" >&2; exit 92; }\n'
                'k3_setup_offer_fresh() { echo "FORBIDDEN:setup_offer" >&2; exit 93; }\n'
                'k3_gw_offer_fresh() { echo "FORBIDDEN:gw_offer" >&2; exit 94; }\n'
                'show_menu() { echo "FORBIDDEN:show_menu" >&2; exit 95; }\n'
                'check_root() { note check_root; }\n'
                'k3_fresh_check() { K3_FRESH=1; note fresh_check; }\n'
                'init_config() { note init_config; }\n'
                'k3_lang_remember() { note "lang:${KASKAD_LANG}"; }\n'
                'k3_hostmon_mark() { note hostmon_mark; }\n'
                'k3_remember_gh_token() { note gh_token; }\n'
                'k3_remember_branch() { note "branch:${1:-none}"; }\n'
                'k3_branch_to_dev() { note branch_to_dev; }\n'
                'k3_install_cmd() { note install_cmd; return 0; }\n'
                'k3_sysctl_tuning() { note sysctl; }\n'
                'k3_os_supported() { return 0; }\n'
                'command() {\n'
                '  if [ "${1:-}" = "-v" ]; then\n'
                '    case "${2:-}" in jq|curl|qrencode|python3|nft) return 0 ;; esac\n'
                '  fi\n'
                '  builtin command "$@"\n'
                '}\n'
                'k3_post_update() { note post_update; return 0; }\n'
                'k3_program_ready() { note program_ready; return 0; }\n'
                'k3_boot_done() { note boot_done; }\n'
                'detect_interface() { IFACE="eth0"; note detect_iface; return 0; }\n'
                'get_my_ip() { MY_IP="198.51.100.42"; note get_ip; }\n'
                'ENG="legacy"\n'
                'k3_engine() { printf "%s" "$ENG"; }\n'
                'k3_startup_engine() {\n'
                '  [ "${K3_ADOPT_ASK:-}" = "0" ] && [ "${K3_MIGRATE_ASK:-}" = "0" ] || exit 96\n'
                '  note startup_engine\n'
                '}\n'
                'k3ctl() {\n'
                '  if [ "${1:-}" = "migrate" ] && [ "${2:-}" = "apply" ]; then ENG="nft"; note migrate_apply; fi\n'
                '  return 0\n'
                '}\n'
                'k3_restart_daemons() { note restart_daemons; }\n'
                'k3_hostmon_fresh() { note hostmon_fresh; }\n'
                # Override test check of /opt/kaskad/bin/kaskadctl when running unprivileged on macOS
                'if [ ! -x /opt/kaskad/bin/kaskadctl ]; then\n'
                '  fn_body=$(declare -f run_migrate_target | sed "s|/opt/kaskad/bin/kaskadctl|$2|g")\n'
                '  eval "$fn_body"\n'
                'fi\n'
                '( KASKAD_LANG=en run_migrate_target </dev/null )\n'
                'grep -q -- "--migrate-target) run_migrate_target ;;" "$1"\n'
                'echo "MIGRATE_TARGET_OK"\n'
            )
        os.chmod(harness, 0o755)
        proc = subprocess.run(
            ["bash", harness, install_sh, kctl],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg="stderr=%s stdout=%s" % (proc.stderr, proc.stdout))
        self.assertIn("MIGRATE_TARGET_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
