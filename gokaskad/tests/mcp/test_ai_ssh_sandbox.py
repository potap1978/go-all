"""Private maintenance, isolated transports and signed owner approval."""
import json
import os
from pathlib import Path
from unittest.mock import patch, MagicMock

from kaskad.ai import autopilot, dispatcher as d, providers, ssh_sandbox as ssh, store
from kaskad.bot import handlers_ai
from kaskad.gw.nodes import agent, sshc
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase, _DummyBotCfg, _DummyBotApp, _DummyCtx

ID = "n-1234abcd"
READ = {"action": "inspect", "target": "k3"}
ROTATE = dict(READ, action="rotate_journal")
RUN = dict(READ, action="run_tool", name="my-tool", argv=["--version"])
INSTALL = dict(READ, action="install_package", name="tree")
PLAN = {"packages": [["libexample", "1.0-1", "amd64", "1"*64], ["tree", "2.1.1-2", "amd64", "a"*64]]}
TEST = {"snapshot": {"root_free_mib": 80, "root_total_mib": 500, "errors_1h": 0}}
EMPTY = dict(ram_total_mib=3950, swap_total_kib=0, swap_free_kib=0, swap_ready=True,
             root_total_mib=30720, root_free_mib=19000, other_swapfile=True)


def turn(args):
    return {"usage": {"total_tokens": 5}, "tool_calls": [{"id": "1", "name": ssh.TOOL, "arguments": args}]}


class Sandbox(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "fake-test-key")
        store.save_config({"mode": "autopilot"})
        self.srv, self.catalog = d.get_mcp_runtime()
        self.n = {"id": ID, "host": "192.0.2.5", "port": 22, "iid": "a" * 16, "key_type": "ssh-ed25519",
                  "fp": sshc.fingerprint(b"test"), "bound": True, "enrolled": True, "state": "ready",
                  "products": [{"id": "goamnezia"}], "exits": [{"id": "e-0123456789"}]}
        Path(ssh.nodes.node_dir(ID)).mkdir(parents=True)
        Path(ssh.nodes.known_hosts(ID)).write_text("192.0.2.5 ssh-ed25519 dGVzdA==\n")
        Path(ssh.nodes.key_file(ID)).touch()
        self.targets = patch.object(ssh.nodes, "load", return_value={"nodes": [self.n]})
        self.targets.start()
        self.addCleanup(self.targets.stop)

    def test_private_shortcuts_never_spend_or_disclose_inventory_details(self):
        with patch.object(providers, "metered_chat_completion", side_effect=AssertionError("model")), \
                patch.object(ssh, "_local", return_value=TEST) as local:
            listing = d.chat_turn("/ssh")
            self.assertEqual([t["id"] for t in listing["ssh_targets"]], ["k3", ID])
            self.assertNotIn(self.n["host"], str(listing))
            self.assertNotIn(self.n["fp"], str(listing))
            self.assertFalse(d.chat_turn("/ssh", channel="telegram_group")["ok"])
            self.assertNotIn("ssh_target", d.chat_turn("/ssh k3 arbitrary text"))
            self.assertIn("80", d.chat_turn("/ssh K3", lang="en")["reply"])
            local.assert_called_once_with(False)
            bot = _DummyBotApp(_DummyBotCfg(123))
            ctx = _DummyCtx(bot, 123, 123)
            self.assertEqual(handlers_ai.cmd_ssh(ctx, "/ssh@my_bot k3")["tokens_used"], 0)
            self.assertTrue(ctx.sent)
            self.assertIsNone(handlers_ai.cmd_ssh(_DummyCtx(bot, -1, 123), "/ssh k3"))

    def test_swap_amount_minimum_and_disk_reserve(self):
        for bad in (dict(swap_total_kib=1), dict(swap_free_kib=None), dict(swap_ready=False),
                    dict(root_free_mib=6100), dict(root_total_mib=200000)):
            self.assertIsNone(agent.swap_sizes(dict(EMPTY, **bad)))
        self.assertEqual(agent.swap_sizes(EMPTY), {"size_gib": 2, "max_gib": 4})
        self.assertEqual(agent.swap_sizes(dict(EMPTY, ram_total_mib=12288, root_free_mib=9216))["size_gib"], 3)
        for bad in (1, 2.5, "2", True, None):
            self.assertEqual(ssh.risk(dict(READ, action=ssh.SWAP, size_gib=bad)), "blocked")
        self.assertFalse(agent.valid_request("swap-enable", {"size_gib":2,"path":"/tmp/example"}))
        self.assertNotIn(ssh.SWAP, ssh.permissions(store.load_config(), "collector", "swap"))

    def test_swap_file_exclusive_activation_verification_and_cleanup(self):
        original = os.fdopen
        for outcome in ("success", "reject", "uncertain", "conflict"):
            root = Path(self.tmp, outcome)
            root.mkdir()
            file, unit, link = (root / k for k in ("k3swap", "k3swap.swap", "link"))
            if outcome == "conflict":
                file.write_bytes(b"keep")
            def fake_blocks(fd, mode):
                if os.fstat(fd).st_ino != file.stat().st_ino:
                    return original(fd, mode)
                blocks = MagicMock()
                blocks.__enter__.return_value = blocks
                blocks.__exit__.side_effect = lambda *args: os.close(fd)
                blocks.fileno.return_value = fd
                blocks.write.side_effect = lambda chunk: self.assertEqual(len(chunk), 1048576)
                return blocks
            def fake_run(cmd, **kwargs):
                if cmd[1] == "start":
                    return {"reject": 1, "uncertain": 124}.get(outcome, 0), "", ""
                return 0, "", ""
            table = [[b"/k3swap", b"file", b"2097148"]] if outcome == "success" else []
            events = []
            with self.subTest(outcome=outcome), patch.multiple(
                    agent, _SWAP_FILE=str(file), _SWAP_UNIT=str(unit), _SWAP_LINK=str(link),
                    _swap_ready=lambda: True, _memory_disk=lambda: EMPTY, run=fake_run,
                    _swap_table=MagicMock(side_effect=[[], table, []])), \
                    patch.object(agent.os, "fdopen", side_effect=fake_blocks), \
                    patch.object(agent.os, "statvfs", return_value=MagicMock(f_bavail=19000, f_frsize=1048576)):
                if outcome in ("reject", "conflict"):
                    with self.assertRaises(OSError):
                        agent._enable_swap(2, events.append)
                    self.assertFalse(unit.exists() or link.is_symlink())
                    if outcome == "conflict":
                        self.assertEqual(file.read_bytes(), b"keep")
                    else:
                        self.assertFalse(file.exists())
                    continue
                result = agent._enable_swap(2, events.append)
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                self.assertEqual(link.resolve(), unit.resolve())
                self.assertEqual(unit.read_bytes(), agent._SWAP_CONFIG)
                self.assertEqual(sum(e.startswith("write ") for e in events), 8)
                self.assertEqual(result, {"error": "swap_uncertain"} if outcome == "uncertain"
                                 else {"size_gib": 2, "active_kib": 2097148})

    def test_swap_shortcut_can_only_stage_and_never_spend_a_grant(self):
        with patch.object(ssh, "_remote", return_value={"snapshot":EMPTY}) as call:
            reply = d.chat_turn("/ssh " + ID)
            self.assertEqual(reply["swap_offer"]["size_gib"], 2)
            self.assertNotIn("confirm_card", d.chat_turn("/ssh " + ID + " swap 1"))
            self.assertNotIn("confirm_card", d.chat_turn("/ssh " + ID + " swap 6"))
            card = d.chat_turn("/ssh " + ID + " swap 3")["confirm_card"]
            self.assertFalse(card.get("can_remember"))
            for part in (ID, "3 ГиБ", "19000", "15928", "/k3swap"):
                self.assertIn(part, card["summary"])
            self.assertTrue(all(c.args == (self.n, False) for c in call.call_args_list))
            call.return_value = {"size_gib":3, "active_kib":3145724}
            res = d.resolve_confirmation(card["cid"])
            self.assertTrue(res["ok"], res)
            self.assertIn("3145724", res["reply"])
            call.assert_called_with(self.n, False, "swap-enable", {"size_gib":3})
            self.assertFalse(d.resolve_confirmation(card["cid"])["ok"])

    def test_swap_plan_cancel_changed_host_and_unverified_activation(self):
        with patch.object(ssh, "_remote", return_value={"snapshot":EMPTY}) as call:
            def ticket():
                return d.chat_turn("/ssh " + ID + " swap")["confirm_card"]["cid"]
            first = ticket()
            d.resolve_confirmation(first, approve=False)
            self.assertFalse(d.resolve_confirmation(first)["ok"])
            second = ticket()
            with patch.dict(self.n, {"port":2222}):
                self.assertFalse(d.resolve_confirmation(second)["ok"])
            self.assertEqual(call.call_count, 2)
            third = ticket()
            call.return_value = {"size_gib":2,"active_kib":0}
            self.assertFalse(d.resolve_confirmation(third)["ok"])

    def test_model_can_propose_only_measured_swap_and_cannot_auto_apply(self):
        with patch.object(ssh, "_local", return_value={"snapshot":EMPTY}), \
                patch.object(agent, "maintenance", side_effect=AssertionError("unapproved")):
            with patch.object(providers, "chat_completion", side_effect=[turn(READ),
                    {"text":"Room available.\n[[swap:3]]\n[[next:health]]"}]):
                res = d.chat_turn("Проверь своп на K3")
                self.assertEqual(res["swap_offer"]["size_gib"], 3)
                self.assertEqual(res["reply"],"Room available.")
            with patch.object(providers, "chat_completion", return_value=turn(dict(READ,action="enable_swap",size_gib=2))):
                self.assertIn("confirm_card", d.chat_turn("Добавь swap на K3"))
        with patch.object(ssh, "_local", return_value=TEST), patch.object(providers, "chat_completion",
                side_effect=[turn(READ),{"text":"OK\n[[swap:4]]"}]):
            self.assertNotIn("swap_offer", d.chat_turn("Проверь своп на K3"))

    def test_health_proactively_offers_each_measured_host_without_crossing_sizes(self):
        local = {"snapshot":dict(EMPTY, ram_total_mib=7000)}
        for remote, expected in [
            ({"snapshot":EMPTY}, [("k3",4), (ID,2)]),
            ({"snapshot":dict(EMPTY,swap_total_kib=2048)}, [("k3",4)]),
            ({"snapshot":EMPTY,"basic_only":True,"agent_version":"1.3.0",
              "diagnostic_reason":"unsupported"}, [("k3",4)]),
            (TEST, [("k3",4)]),
        ]:
            with self.subTest(expected=expected), patch.object(ssh, "_local", return_value=local), \
                    patch.object(ssh, "_remote", return_value=remote), \
                    patch.object(providers, "chat_completion", side_effect=[
                        turn(READ), turn(dict(READ,target=ID)), {"text":"OK\n[[swap:3]]"}]), \
                    patch.object(agent, "maintenance", side_effect=AssertionError("unapproved")):
                result = d.chat_turn("Проверь здоровье сервера и нод",channel="telegram:12")
                self.assertEqual([(p["target"], p["size_gib"]) for p in result["swap_offers"]],expected)
                self.assertEqual(result["reply"], "OK")
                self.assertEqual("swap_offer" in result, len(expected)==1)
                self.assertIsNone(result.get("confirm_card"))

    def test_private_chat_schema_exposes_only_current_eligible_ids(self):
        other = dict(self.n, id="n-87654321", bound=False)
        with patch.object(ssh.nodes, "load", return_value={"nodes":[self.n, other]}), \
                patch.object(ssh, "_remote", side_effect=AssertionError("no SSH during tool selection")):
            schema = ssh.chat_schema(ssh.READ)
        self.assertEqual(schema["inputSchema"]["properties"]["target"]["enum"], ["k3", ID])
        for hidden in (self.n["host"], self.n["fp"], self.n["iid"], other["id"]):
            self.assertNotIn(hidden, str(schema))
        with patch.object(ssh.nodes, "load", side_effect=OSError):
            self.assertNotIn("enum", ssh.chat_schema(ssh.READ)["inputSchema"]["properties"]["target"])

    def test_health_needs_no_model_hint_to_offer_swap(self):
        with patch.object(ssh, "_local", return_value={"snapshot":EMPTY}), \
                patch.object(providers, "chat_completion", side_effect=[turn(READ), {"text":"OK"}]):
            result = d.chat_turn("Проверь здоровье K3")
        self.assertEqual(result["swap_offers"], [result["swap_offer"]])
        self.assertEqual(result["swap_offer"]["size_gib"], 2)

    def test_progress_only_includes_commands_for_own_request(self):
        with patch.object(ssh, "_local", return_value={"snapshot":EMPTY}), ssh.operations.watch_request("a"*32):
            d.chat_turn("/ssh K3")
        d.chat_turn("/ssh")
        self.assertFalse(ssh.operations.watch_view("b"*32,"ru")["terminal"])
        view = ssh.operations.watch_view("a"*32, "ru")
        self.assertEqual([s["target"] for s in view["terminal"]], ["k3"])
        self.assertEqual(len(view["steps"]),1)
        self.assertFalse(ssh.operations.watch_view("bad", "ru")["ok"])

    def test_terminal_explains_the_basic_agent_fallback(self):
        answer = {"basic_only": True, "snapshot": {"root_free_mib": 240, "ram_total_mib": 512}}
        with patch.object(ssh, "_remote", return_value=answer):
            self.assertTrue(d.chat_turn("/ssh " + ID, lang="en")["ok"])
        tail, = ssh.operations.public("en", console=True)["terminal"]
        output = "\n".join(line["text"] for line in tail["lines"] if line["kind"] == "output")
        self.assertIn("Basic check only", output)
        self.assertIn("memory.total", output)
        self.assertNotIn("memory.available", output)

    def test_ssh_diagnostics_all_modes_stale_execution_blocked(self):
        epoch = store.load_config()["mode_epoch"]
        with patch.object(ssh, "_remote", return_value=TEST) as remote, patch.object(ssh, "_local", return_value=TEST):
            for mode in ("operator", "helper"):
                store.save_config({"mode": mode, "voice_scope": "all_confirm"})
                actions = ssh.permissions(store.load_config(), "text", "install tree")
                self.assertIn("inspect", actions)
                self.assertEqual(ssh.RUN in actions, mode == "operator")
                self.assertTrue(d.chat_turn("/ssh")["ok"])
                self.assertTrue(d.chat_turn("/ssh " + ID, channel="telegram:12")["ok"])
                self.assertFalse(ssh.invoke(self.srv, ROTATE, "ru", "k3", epoch=epoch)["ok"])
                with patch.object(providers, "chat_completion", side_effect=[turn(READ), {"text": "OK"}]) as model:
                    self.assertTrue(d.chat_turn("SSH check K3")["trace"][0]["ok"])
                    self.assertTrue(any(t["name"] == ssh.TOOL for t in model.call_args.kwargs["tools"]))
            self.assertEqual(remote.call_count, 2)
        self.assertIn("SSH", d.request_mode("autopilot")["confirm_card"]["summary"])

    def test_arbitrary_utility_name_and_args_are_separate_and_not_audited(self):
        for bad in (dict(RUN, name="../bad"), dict(RUN, name="x y"), dict(RUN, argv="--version"),
                    dict(RUN, argv=[1]), dict(RUN, argv=["a\0"]), dict(INSTALL, digest="a"*64),
                    dict(INSTALL, name="--bad"), dict(INSTALL, name="https://example.test"),
                    dict(INSTALL, name=""), dict(RUN, command="something")):
            self.assertEqual(ssh.risk(bad), "blocked")
        run = dict(RUN, target=ID, argv=["literal; example", "not-for-audit"])
        result = {"status": 0, "text": "version\x1b[34m fake-test-key", "private": "not-for-model"}
        with patch.object(ssh, "_remote", return_value=result) as remote, \
                patch.object(self.srv.audit, "write") as audit:
            answer = ssh.invoke(self.srv, run, "en")
            self.assertTrue(answer["ok"], answer)
            remote.assert_called_once_with(self.n, False, "tool-run", {"name": run["name"], "argv": run["argv"]})
            self.assertNotIn("not-for-audit", str(audit.call_args))
            self.assertNotIn("not-for-model", str(answer))
            self.assertNotIn("fake-test-key", str(answer))
            self.assertNotIn("\x1b", answer["data"]["untrusted_output"])
            remote.return_value = {"error": "agent_upgrade"}
            self.assertIn("1.6", ssh.invoke(self.srv, run, "ru")["error"])

    def test_utility_and_voice_scopes(self):
        with patch.object(ssh, "_remote", return_value={"status": 0, "text": "OK"}) as remote:
            for scope, allowed in (("readonly", False), ("safe", True), ("all_confirm", True)):
                store.save_config({"voice_scope": scope})
                with patch.object(providers, "chat_completion", side_effect=[turn(dict(RUN, target=ID)), {"text": "OK"}]):
                    response = d.chat_turn("Выполни команду my-tool на ноде", source="voice")
                    self.assertEqual(response["trace"][0]["ok"], allowed)
                self.assertEqual(remote.called, allowed)
                remote.reset_mock()
            self.assertNotIn(ssh.INSTALL, ssh.permissions(store.load_config(), "collector"))

    def test_main_package_plan_requires_one_owner_click_and_pinned_digest(self):
        with patch.object(ssh, "_local_maintenance", side_effect=[PLAN, {"installed": "2.1.1-2"}]) as run:
            with patch.object(providers, "chat_completion", return_value=turn(INSTALL)):
                card = d.chat_turn("Установи tree на K3")["confirm_card"]
            for word in ("основной сервер", "tree", "2.1.1-2", "libexample"):
                self.assertIn(word, card["summary"])
            run.assert_called_once_with("package-plan", {"name": "tree"})
            self.assertNotIn("digest", card["arguments"])
            self.assertTrue(d.resolve_confirmation(card["cid"])["ok"])
            self.assertFalse(d.resolve_confirmation(card["cid"])["ok"])
            self.assertEqual(run.call_args.args, ("package-install", {"name":"tree",
                "digest":ssh._package_plan("tree", PLAN["packages"])["digest"]}))

    def test_node_named_install_does_not_prompt_twice(self):
        args = dict(INSTALL, target=ID)
        with patch.object(ssh, "_remote", side_effect=[PLAN, {"installed": "2.1.1-2"}]) as run, \
                patch.object(providers, "chat_completion", side_effect=[turn(args), {"text": "OK"}]):
            reply = d.chat_turn("Поставь tree на ноду " + ID)
            self.assertFalse(reply.get("confirm_card"))
            self.assertTrue(reply["trace"][0]["ok"], reply)
            self.assertEqual([c.args[2] for c in run.call_args_list], ["package-plan", "package-install"])
        with patch.object(ssh, "_remote", return_value=PLAN) as run:
            cid = d.create_confirmation_ticket(ssh.TOOL, args)["cid"]
            store.save_config({"mode": "operator"})
            store.save_config({"mode": "autopilot"})
            self.assertFalse(d.resolve_confirmation(cid)["ok"])
            run.assert_called_once()

    def test_no_implicit_node_change_or_voice_approval(self):
        args = dict(INSTALL, target=ID)
        for text in ("Don't install tree on " + ID, "Install tree on K3", "Как установить tree на ноду?",
                     "Установи tree на n-00000001", "Установи другое на " + ID, "Проверь, установлен ли tree"):
            self.assertFalse(ssh.direct_node_request(args, text, "text"), text)
        self.assertTrue(ssh.direct_node_request(dict(args, name="g++"), "Поставь g++ на ноду", "text"))
        self.assertEqual(ssh.risk(dict(args, name="g++")), "destructive")
        store.save_config({"voice_scope":"all_confirm"})
        with patch.object(ssh, "_remote", return_value=PLAN) as run, \
                patch.object(providers, "chat_completion", return_value=turn(args)):
            card = d.chat_turn("Установи tree на ноду " + ID, source="voice")["confirm_card"]
            self.assertTrue(card["cid"])
            run.assert_called_once_with(self.n, False, "package-plan", {"name":"tree"})

    def test_plan_errors_and_changed_node_fail_closed(self):
        args = dict(INSTALL, target=ID)
        with patch.object(ssh, "_remote") as remote:
            for plan in ({"installed": "1.0"}, {"error": "agent_upgrade"}, {"packages": []},
                         {"packages":[["tree", "bad\nversion", "amd64", "a"*64]]}):
                remote.return_value = plan
                self.assertFalse(d.create_confirmation_ticket(ssh.TOOL, args)["cid"])
            remote.return_value = PLAN
            cid = d.create_confirmation_ticket(ssh.TOOL, args)["cid"]
            with patch.dict(self.n, {"iid": "f"*16}):
                self.assertFalse(d.resolve_confirmation(cid)["ok"])
            self.assertEqual(remote.call_count, 5)

    def test_background_diagnostics_only_for_affected_nodes(self):
        event = {"kind":"exit_degraded", "exit_id":"e-0123456789"}
        calls = [turn(dict(READ, target=ID)), turn(dict(READ, target="n-99999999")), turn(dict(INSTALL, target=ID))]
        batch = {"tool_calls":[t["tool_calls"][0] for t in calls]}
        with patch.object(ssh.nodes, "owners", return_value={event["exit_id"]:{"id":ID}}), \
                patch.object(ssh, "_remote", return_value=TEST) as remote, \
                patch.object(autopilot, "_recovered", return_value=False), \
                patch.object(providers, "metered_chat_completion", side_effect=[batch, {"text":"OK"}]) as model:
            autopilot.on_collector_events([event], cooldown_sec=0)
            schema = next(t for t in model.call_args.kwargs["tools"] if t["name"] == ssh.TOOL)
            self.assertEqual(set(schema["inputSchema"]["properties"]["target"]["enum"]), {"k3",ID})
            remote.assert_called_once_with(self.n, False)

    def test_no_free_form_input_or_arbitrary_destination(self):
        self.assertNotIn(ssh.TOOL, self.catalog.tools)
        for args in ({}, dict(READ, action="exec"), dict(READ, target="192.0.2.5"), dict(READ, command="df"),
                     dict(READ, target=ID + "\n"), dict(READ, target=[]), dict(READ, action=["rotate_journal"]),
                     dict(READ, action="targets", target=ID), dict(ROTATE, confirm=True)):
            self.assertEqual(d.classify_tool_call(self.catalog, ssh.TOOL, args), "blocked")
        with self.assertRaises(ValueError):
            ssh.invoke(self.srv, ROTATE, "en")
        with patch.object(ssh, "_remote") as remote:
            for changed in ({"enrolled": False}, {"bound": False}, {"state": "installing"}):
                with patch.dict(self.n, changed):
                    self.assertFalse(ssh.invoke(self.srv, dict(READ, target=ID), "en")["ok"])
            remote.assert_not_called()

    def test_only_relevant_private_requests_receive_tool(self):
        with patch.object(ssh, "_local", return_value=TEST) as local:
            for text, channel, expected in [("Проверь на K3 журналы и диск", "web", True),
                                            ("Кто сейчас в сети?", "web", False),
                                            ("Check logs on K3", "telegram:12", True),
                                            ("SSH", "telegram_group", False)]:
                with self.subTest(text=text), patch.object(providers, "chat_completion",
                        return_value={"text": "OK", "usage": {"total_tokens": 1}}) as model:
                    self.assertTrue(d.chat_turn(text, channel=channel)["ok"])
                    self.assertEqual(ssh.INSTRUCTIONS in model.call_args.args[0][0]["content"], expected)
                    self.assertEqual(any(t["name"] == ssh.TOOL for t in model.call_args.kwargs["tools"]), expected)
            with patch.object(providers, "chat_completion", side_effect=[turn(READ), {"text": "OK"}]):
                self.assertTrue(d.chat_turn("Кто сейчас в сети?")["trace"][0]["blocked"])
            local.assert_not_called()
            with patch.object(providers, "chat_completion", side_effect=[turn(READ), {"text": "OK"}]):
                self.assertTrue(d.chat_turn("Проверь логи K3")["trace"][0]["ok"])
            local.assert_called_once_with(False)

    def test_only_explicit_rotation_and_one_click_in_original_chat(self):
        with patch.object(ssh, "_local", return_value={"rotated": True}) as local:
            for prompt, src in (("Проверь системный журнал", "text"), ("Сделай ротацию журналов", "voice")):
                with patch.object(providers, "chat_completion", side_effect=[turn(ROTATE), {"text": "OK"}]):
                    res = d.chat_turn(prompt, source=src)
                    self.assertFalse(res.get("confirm_card"))
            with patch.object(providers, "chat_completion", return_value=turn(ROTATE)):
                card = d.chat_turn("Сделай ротацию системного журнала на K3", channel="telegram:12")["confirm_card"]
            self.assertIn("K3", card["summary"])
            cid = card["cid"]
            self.assertFalse(d.resolve_confirmation(cid, actor="web")["ok"])
            local.assert_not_called()
            self.assertTrue(d.resolve_confirmation(cid, actor="telegram:12")["ok"])
            self.assertFalse(d.resolve_confirmation(cid, actor="telegram:12")["ok"])
            local.assert_called_once_with(True)

    def test_helper_mode_and_unavailable_audit_block_mutation(self):
        with patch.object(ssh, "_local") as local:
            with patch.object(self.srv.audit, "writable", return_value=False):
                self.assertFalse(ssh.invoke(self.srv, ROTATE, "ru", "k3")["ok"])
            store.save_config({"mode": "helper"})
            with patch.object(providers, "chat_completion", side_effect=[turn(ROTATE), {"text": "OK"}]):
                res = d.chat_turn("Rotate system journal on K3")
            card = res["confirm_card"]
            self.assertFalse(card["can_remember"])
            local.assert_not_called()
            local.return_value = {"rotated": True}
            self.assertFalse(d.resolve_confirmation(card["cid"], remember=True)["ok"])
            self.assertTrue(d.resolve_confirmation(card["cid"])["ok"])
            self.assertFalse(d.resolve_confirmation(card["cid"])["ok"])
            local.assert_called_once_with(True)
            self.assertEqual(store.load_config()["mode"], "helper")

    def test_changed_node_identity_and_cancel_are_final(self):
        with patch.object(ssh, "_remote", return_value={"rotated": True}) as remote:
            def draft():
                return d.create_confirmation_ticket(ssh.TOOL, dict(ROTATE, target=ID))["cid"]
            self.assertFalse(d.resolve_confirmation(draft(), approve=False)["approved"])
            for attr, val in (("host", "192.0.2.6"), ("iid", "b" * 16), ("fp", "changed")):
                cid = draft()
                with patch.dict(self.n, {attr: val}):
                    self.assertFalse(d.resolve_confirmation(cid)["ok"])
                self.assertFalse(d.resolve_confirmation(cid)["ok"])
            remote.assert_not_called()
            self.assertTrue(d.resolve_confirmation(draft())["ok"])
            remote.assert_called_once_with(self.n, True)

    def test_pinned_one_shot_session_sanitizes_node_and_closes_on_error(self):
        fake = MagicMock()
        raw = {"root_free_mib": 200, "root_total_mib": "bad", "private": "not-for-model",
               "services": {"ssh": "active", "unknown": "active", "nginx": "not-for-model"}}
        scratch = Path(self.tmp) / "ctl"
        with patch.object(ssh.paths, "root", return_value=""), \
                patch.object(ssh.nodes, "known_hosts", return_value=self.tmp + "/pin"), \
                patch.object(ssh.nodes, "key_file", return_value=self.tmp + "/key"), \
                patch.object(sshc, "run_dir", return_value=str(scratch)), \
                patch.object(sshc, "Session", return_value=fake) as session, \
                patch.object(ssh.flow, "agent_call") as call:
            Path(self.tmp + "/key").touch()
            pin = Path(self.tmp + "/pin")
            pin.write_text("192.0.2.5 ssh-ed25519 dGVzdA==\n")
            call.return_value = {"ok": True, "snapshot": raw}
            res = ssh._remote(self.n, False)
            self.assertEqual(res["snapshot"], {"root_free_mib": 200, "services": {"ssh": "active"}})
            call.assert_called_once_with(fake, "diagnostics", tries=())
            self.assertEqual(session.call_args.args[2], "kaskad")
            self.assertNotIn("password", session.call_args.kwargs)
            call.side_effect = [{"ok": False, "code": "E_NOT_ALLOWED", "message": "no such action"},
                                {"ok": True, "agent":"1.3.0","node": {"disk_free_mb": 10, "mem_mb": 20, "secret": "bad"}}]
            result = ssh._remote(self.n, False)
            self.assertTrue(result["basic_only"])
            self.assertEqual(result["diagnostic_reason"], "unsupported")
            self.assertEqual(result["agent_version"], "1.3.0")
            self.assertNotIn("swap_total_kib",result["snapshot"])
            call.side_effect = sshc.SshError("E_SSH_HOSTKEY")
            with self.assertRaises(sshc.SshError):
                ssh._remote(self.n, True)
            call.assert_called_with(fake, "journal-rotate", tries=())
            self.assertEqual(fake.close.call_count, 3)
            self.assertEqual(list(scratch.iterdir()), [])
            pin.write_text("192.0.2.5 ssh-ed25519 ZmFrZQ==\n")
            with self.assertRaises(ValueError):
                ssh._remote(self.n, False)
            self.assertEqual(session.call_count, 3)

    def test_journal_aggregation_has_no_messages_and_is_bounded(self):
        lines = "\n".join(json.dumps({"PRIORITY": "3", "_SYSTEMD_UNIT": "ssh.service", "MESSAGE": "not-for-model"})
                          for i in range(102))
        self.assertEqual(agent._journal_stats(lines, agent.NODE_UNITS),
                         {"errors_1h": 100, "errors_capped": True, "by_service": {"ssh": 100}})
        units = "Id=ssh.service\nActiveState=active\nLoadState=loaded\n\nId=nginx.service\nActiveState=inactive\nLoadState=not-found"
        with patch.object(agent, "run", side_effect=[(0, units, ""),
                (0, "Archived and active journals take up 161.1M in the file system.", ""), (0, lines, "")]):
            snap = agent.diagnostics()
        self.assertEqual(snap["journal_bytes_approx"], round(161.1 * 1048576))
        self.assertEqual(snap["services"], {"ssh": "active"})
        self.assertNotIn("not-for-model", str(snap))

    def test_rotation_never_requests_deletion_or_retries(self):
        with patch.object(agent, "run", return_value=(124, "", "")) as run:
            self.assertFalse(agent.rotate_journal())
            run.assert_called_once_with(["/usr/bin/journalctl", "--rotate"], stdin=b"", timeout=15)
