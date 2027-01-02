"""Offline tests of private Mini App, shared activity, owner decisions and recovery."""
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import threading
from urllib.parse import urlencode
from unittest.mock import Mock, patch

from kaskad.ai import address, autopilot as ap, dispatcher, operations, providers, recovery, ssh_sandbox as ssh, store
from kaskad.bot import config, handlers_ai
from kaskad.panel import miniapp
from kaskad.panel.routes import Request, HttpError
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase

ID = "n-1234abcd"
TOKEN = "111:fixture"
EID = "e-1111111111"


def signed(uid=321, **kwargs):
    fields = dict(auth_date=str(int(time.time())), user=json.dumps({"id":uid,"first_name":"A+B"}), query_id="demo")
    fields.update(kwargs)
    check = "\n".join(k + "=" + fields[k] for k in sorted(fields))
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(key,check.encode(),hashlib.sha256).hexdigest()
    return urlencode(fields)


class MiniApp(_SandboxTestCase):
    def test_startup_logo_is_packaged_without_an_external_request(self):
        response = miniapp.mini_asset(Request("GET","/p/k3-ai/"))
        self.assertIn(b'class="start-mark"', response.body)
        self.assertIn(b'repeatCount="indefinite"', response.body)
        self.assertNotIn(b"<!-- k3-motion -->", response.body)
        self.assertNotIn(b" style=", response.body)
        self.assertIn(b'<svg class="still">', response.body)
        self.assertNotIn(b"<img", response.body)
        self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])
        self.assertIn("prefers-reduced-motion", miniapp.mini_asset(Request("GET","/p/k3-ai/app.css")).body.decode())

    def test_panel_startup_routes_precede_unknown_personal_links(self):
        # A fresh interpreter matters: this test module has already imported miniapp.
        subprocess.run([sys.executable, "-B", "-c", """
from kaskad.panel import server, routes
server.load_modules()
for method, suffix in [('GET',''),('GET','app.js'),('GET','app.css'),('GET','ai-dictation.js'),('GET','ai-mic-worklet.js'),('POST','api')]:
    route, _ = routes.find(method, '/p/k3-ai/'+suffix)
    assert route.handler.__module__ == 'kaskad.panel.miniapp', route.pattern
assert routes.find('GET','/p/k3-ai/other')[0].auth == 'page'
"""], check=True)

    def setUp(self):
        super().setUp()
        self.cfg = config.Config({"BOT_TOKEN":TOKEN,"BOT_CHAT_ID":"321"})
        self.session = ""
        miniapp._sessions.clear()
        miniapp._used.clear()
        throttle = patch.object(miniapp, "_attempts", miniapp.auth.RateLimit(20, 60))
        throttle.start()
        self.addCleanup(throttle.stop)
        login = patch.object(miniapp.config,"load",return_value=self.cfg)
        login.start()
        self.addCleanup(login.stop)

    def api(self, action, body=None):
        headers = {"x-k3-action":action, "x-k3-session":self.session, "content-type":"audio/webm; codecs=opus"}
        req = Request("POST", "/p/k3-ai/api", scheme="https", client_ip="127.0.0.1", headers=headers,
                      body=body if isinstance(body,bytes) else json.dumps(body or {}).encode())
        return json.loads(miniapp.mini_api(req).body)

    def test_forgery_replay_age_and_other_accounts(self):
        data = signed()
        for bad in (signed(322),signed(True),signed(chat_type="group"),signed(auth_date="0"),
                    signed(auth_date=str(int(time.time()+100))),data+"&user=x",data.replace("321","999"),""):
            with self.assertRaises(HttpError):
                self.api("login",{"data":bad})
        self.session = self.api("login",{"data":data})["session"]
        with self.assertRaises(HttpError):
            self.api("login",{"data":data})
        self.assertTrue(self.api("activity")["ok"])
        self.cfg.token = "other"
        with self.assertRaises(HttpError):
            self.api("activity")

    def test_wav_drafts_are_metered_without_execution_or_memory(self):
        store.save_config({"stt_provider": "custom", "stt_url": "https://example.org/v1",
                           "last_voice": {"text": "before"}})
        login = self.api("login", {"data": signed()})
        self.assertEqual(login["voice"], {"available": True, "configured": True, "budget_exhausted": False})
        headers = {"x-k3-session": login["session"], "x-k3-action": "voice", "content-type": "audio/wav"}
        before = store.budget_status()["used"]
        with patch.object(dispatcher, "chat_turn") as chat, patch.object(
                providers, "transcribe_whisper_compat", return_value={"text": "phrase", "tokens": 9}) as stt:
            for _ in range(2):
                result = miniapp.mini_api(Request("POST", "/p/k3-ai/api", scheme="https",
                                                  headers=headers, body=b"RIFF" + bytes(512)))
                self.assertEqual(json.loads(result.body), {"ok": True, "text": "phrase"})
            self.assertEqual(stt.call_count, 2)
            self.assertEqual(stt.call_args.kwargs["mime_type"], "audio/wav")
            chat.assert_not_called()
        self.assertEqual(store.load_config()["last_voice"], {"text": "before"})
        self.assertEqual(store.budget_status()["used"], before + 18)

    def test_private_voice_chat_and_logout(self):
        with self.assertRaises(HttpError):
            self.api("chat",{"text":"hi"})
        self.session = self.api("login",{"data":signed()})["session"]
        with patch.object(dispatcher,"chat_turn",return_value={"ok":True,"reply":"ok","trace":["hidden"]}) as chat, \
                patch.object(miniapp.voice,"transcribe_audio",return_value={"text":"voice"}) as stt:
            self.assertEqual(self.api("voice",b"x"*500)["text"],"voice")
            self.assertTrue(stt.call_args.kwargs["draft"])
            chat.assert_not_called()
            res = self.api("chat",{"text":"edited","voice":True,"channel":"web"})
            chat.assert_called_once_with("edited",source="voice",channel="telegram:321",lang="ru")
            self.assertNotIn("trace",res)
        with self.assertRaises(HttpError):
            self.api("configure")
        self.api("logout")
        with self.assertRaises(HttpError):
            self.api("activity")

    def test_progress_is_private_to_this_request_and_webview(self):
        ref = "f" * 32
        with self.assertRaises(HttpError):
            self.api("progress", {"watch": ref})
        other = self.api("login", {"data": signed(query_id="other")})["session"]
        active = self.session = self.api("login", {"data": signed()})["session"]
        with self.assertRaises(HttpError):
            self.api("progress", {"watch": "invalid"})

        @operations.tracked("chat")
        def chat(text, source, channel, lang):
            dispatcher._public_brief("[[brief:Checking available storage.]]")
            self.assertEqual(self.api("progress", {"watch": ref})["briefs"], ["Checking available storage."])
            self.assertFalse(self.api("progress", {"watch": "1"*32}).get("briefs"))
            self.assertFalse(operations.watch_view(miniapp._watch_id(active, {"watch": ref}), "en").get("briefs"))
            self.session = other
            self.assertFalse(self.api("progress", {"watch": ref}).get("briefs"))
            self.session = active
            return {"ok": True, "reply": "Done"}

        with patch.object(dispatcher, "chat_turn", chat):
            result = self.api("chat", {"text": "Check storage", "watch": ref})
        self.assertEqual(result["briefs"], ["Checking available storage."])
        self.assertFalse(self.api("progress", {"watch": ref}).get("briefs"))

    def test_unbind_and_session_expiry(self):
        self.session = self.api("login",{"data":signed()})["session"]
        with patch.object(miniapp.time,"time",return_value=time.time()+1900):
            self.assertIsNone(miniapp._user(self.session,self.cfg))
        self.session = self.api("login",{"data":signed(query_id="other")})["session"]
        self.cfg.chat_id = ""
        with self.assertRaises(HttpError):
            self.api("activity")

    def test_public_link_contains_no_panel_key_or_token(self):
        ctx=Mock(chat_id=321,user_id=321)
        ctx.app.cfg=self.cfg
        with patch("kaskad.panel.conf.load",return_value={}), patch("kaskad.panel.conf.access_doc",
                return_value={"scheme":"https","public":True,"host":"example.com","port":443}):
            b = handlers_ai._mini_button(ctx,"en")
            self.assertEqual(b["web_app"]["url"],"https://example.com/p/k3-ai/")
            ctx.chat_id=-321
            self.assertIsNone(handlers_ai._mini_button(ctx,"en"))

    def test_admin_and_chat_entry_points(self):
        ctx = Mock(chat_id=321, user_id=321)
        ctx.app.cfg = self.cfg
        with patch("kaskad.panel.conf.load", return_value={}), patch("kaskad.panel.conf.access_doc",
                return_value={"scheme":"https","public":True,"host":"example.com","port":443}):
            for fn, suffix in ((handlers_ai.cmd_web, ""), (handlers_ai.cmd_ai, "?view=ai")):
                fn(ctx)
                button = ctx.send.call_args.kwargs["markup"]["inline_keyboard"][0][0]
                self.assertEqual(button["web_app"]["url"], "https://example.com/p/k3-ai/" + suffix)

    def test_admin_menu_binds_one_use_buttons_to_screen_and_login(self):
        with self.assertRaises(HttpError):
            self.api("menu")
        self.session = self.api("login", {"data":signed()})["session"]
        initial = self.session
        home = self.api("menu")
        self.assertTrue(home["home"])
        self.assertTrue({"gw","gwx","gwp","pm","sys","mm","sd","lr","a_u"} <= home["choices"].keys())
        ref = home["choices"]["gwt:-"]
        for bad in ("gwt:-", "fa", "gwl", "gwi:id"):
            with self.assertRaises(HttpError):
                self.api("menu", {"id":bad})
        self.session = self.api("login", {"data":signed(query_id="second")})["session"]
        with self.assertRaises(HttpError):
            self.api("menu", {"id":ref})
        self.session = initial
        page = self.api("menu", {"id":ref})
        with self.assertRaises(HttpError):
            self.api("menu", {"id":ref})
        self.assertTrue(page["input"])
        self.api("menu")
        with self.assertRaises(HttpError):
            self.api("menu", {"id":page["input"], "text":"/start"})

    def test_destructive_question_retains_cancel_and_leaves_no_repeatable_action(self):
        self.session = self.api("login", {"data":signed()})["session"]
        ref = self.api("menu")["choices"]["fa"]
        question = self.api("menu", {"id":ref})
        yes, no = question["buttons"]
        self.assertTrue(no["cancel"])
        self.assertTrue(self.api("menu", {"id":no["id"]})["home"])
        with self.assertRaises(HttpError):
            self.api("menu", {"id":yes["id"]})

    def test_terminal_is_separate_and_only_shows_the_filtered_tail(self):
        self.session = self.api("login", {"data":signed()})["session"]
        @operations.tracked("chat")
        def execute():
            operations.frame("command", "demo", "k3")
            ssh._output("first line\npassword=test-data\n")
            doc = self.api("terminal")
            self.assertEqual(doc["runs"][0]["id"], doc["terminal"][0]["id"])
            self.assertIn("first line", str(doc["terminal"]))
            self.assertNotIn("test-data", str(doc))
            self.assertNotIn("first line", str(self.api("activity")))
            self.assertEqual(os.stat(operations._terminal_path()).st_mode & 0o777, 0o600)
            return {"ok":True}
        execute()
        self.assertEqual(self.api("terminal")["terminal"][0]["state"], "ok")
        with patch.object(time, "time", return_value=time.time()+125):
            self.assertFalse(self.api("terminal")["terminal"])

    def test_terminal_excludes_chat_and_mcp_even_during_a_mixed_turn(self):
        self.session = self.api("login", {"data":signed()})["session"]

        @operations.tracked("chat")
        def execute():
            operations.note("tool", "start", tool="bot_status")
            operations.note("tool_done", "ok", tool="bot_status")
            self.assertFalse(self.api("terminal")["terminal"])
            operations.frame("ssh", "diagnostics", ID)
            operations.frame("output", "disk.free 100 MiB")
            operations.frame("end", "ok")
            operations.note("tool", "start", tool="another_task")
            doc = self.api("terminal")
            self.assertIn("bot_status", str(doc["events"]))
            tail, = doc["terminal"]
            self.assertTrue(tail["finished"])
            self.assertEqual(tail["target"], ID)
            self.assertEqual([line["kind"] for line in tail["lines"]], ["ssh", "output"])
            operations.frame("command", "uptime", "k3")
            local, = self.api("terminal")["terminal"]
            self.assertNotIn("finished", local)
            self.assertNotIn("disk.free", str(local))
            return {"ok": True}

        execute()
        self.assertEqual(self.api("terminal")["terminal"][0]["target"], "k3")

    def test_terminal_target_list_only_for_explicit_authenticated_requests(self):
        with self.assertRaises(HttpError):
            self.api("terminal", {"targets":True})
        self.session = self.api("login", {"data":signed()})["session"]
        with patch.object(ssh, "_targets", return_value=[{"id":"k3"}, {"id":ID, "countries":["FI"],
                "products":["goamnezia"], "exits":[EID], "host":"private"}]):
            self.assertNotIn("ssh_targets", self.api("terminal"))
            self.assertNotIn("ssh_targets", self.api("activity", {"targets":True}))
            doc = self.api("terminal", {"targets":True})
            self.assertEqual(doc["ssh_targets"], [{"id":"k3"}, {"id":ID, "countries":["FI"], "products":["goamnezia"]}])
            self.assertFalse(doc["terminal"])

    def test_tool_delivers_lines_before_exit_and_keeps_final_json(self):
        from kaskad.gw.nodes import agent
        cmd = [sys.executable, "-I", "-c", """
import json,sys,time
assert json.load(sys.stdin) == {}
print(json.dumps({"lines":"first\\n"}),flush=True)
time.sleep(.35)
print(json.dumps({"status":0,"text":"first\\nlast"}))
"""]
        received, finished = threading.Event(), threading.Event()
        def consume(lines):
            self.assertEqual(lines, "first\n")
            received.set()
        results = []
        def run():
            results.append(agent._stream_tool(cmd,b"{}",consume))
            finished.set()
        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(received.wait(3))
        self.assertFalse(finished.is_set())
        thread.join(3)
        self.assertEqual(results, [{"status":0,"text":"first\nlast"}])


class Operations(_SandboxTestCase):
    def test_fleet_check_gets_answer_after_last_batch_and_no_extra_execution(self):
        ref = "c" * 32
        question = "Глянь каскад и все ноды впорядке они или нет?"
        self.assertTrue(ssh.requested(question))
        self.assertTrue(ssh.requested("Все ноды в порядке?"))
        data = {"ok": True, "target": ID, "snapshot": {}, "basic_only": True}
        calls = []

        def model(messages, tools, **kwargs):
            calls.append(tools)
            if len(calls) == 1:
                self.assertIn(ssh.TOOL, [tool["name"] for tool in tools])
                return {"usage":{"total_tokens":13}, "tool_calls":[dict(id="a",name=ssh.TOOL,
                        arguments=dict(action="inspect",target=ID,name="",argv=[]))]}
            self.assertEqual(tools, [])
            self.assertEqual(json.loads(messages[-1]["content"]), data)
            status = operations.watch_view(ref, "ru")
            self.assertEqual(status["phase"], "summary")
            self.assertEqual(status["run_id"], operations.current()["id"])
            self.assertNotIn("run_id", operations.watch_view(ref, "ru", "telegram"))
            return {"text":"Нода доступна, диагностика базовая.", "usage":{"total_tokens":3}}

        with operations.watch_request(ref), patch.object(dispatcher,"MAX_TOOL_ROUNDS",1), \
                patch.object(providers,"metered_chat_completion",side_effect=model), \
                patch.object(ssh,"execute_request",return_value=dict(ok=True,images=[],data=data)) as run:
            result=dispatcher.chat_turn(question)
        self.assertEqual(run.call_args.args[1], {"action":"inspect","target":ID})
        self.assertEqual(result["tokens_used"],16)
        self.assertIn("Нода доступна",result["reply"])
        self.assertNotIn("run_id",operations.watch_view(ref,"ru"))
        for extra in (dict(argv=["flag"]),dict(name="ls"),dict(unknown=""),dict(size_gib=3)):
            self.assertEqual(ssh.risk(ssh.diagnostic_args(dict(action="inspect",target=ID,**extra))),"blocked")
        args = dict(action="inspect", target="k3", name="", argv=[], size_gib=2)
        self.assertEqual(ssh.diagnostic_args(args, swap_offered=True), dict(action="inspect", target="k3"))
        self.assertEqual(ssh.risk(ssh.diagnostic_args(dict(args, argv=["flag"]), swap_offered=True)), "blocked")
        write = dict(action=ssh.SWAP, target="k3", size_gib=2)
        self.assertEqual(ssh.diagnostic_args(write, swap_offered=True), write)
        self.assertEqual(ssh.risk(write), "destructive")

    def test_repeat_read_and_noncompliant_provider_return_evidence_without_running_more(self):
        rows = [{"id":str(i),"detail":"x"*2000,"usable":i!=2} for i in range(5)]
        data = {"ok":True,"exits":rows}
        call = dict(id="a",name="gateway_status",arguments={})
        replies = [{"tool_calls":[call]}, {"tool_calls":[dict(call,id="b")]},
                   {"tool_calls":[dict(id="c",name="user_delete",arguments={"user":"a"})]}]
        with patch.object(providers,"metered_chat_completion",side_effect=replies) as model, \
                patch.object(dispatcher,"_invoke_mcp_tool",return_value=dict(ok=True,images=[],data=data)) as run, \
                patch.object(dispatcher,"create_confirmation_ticket") as confirm:
            result=dispatcher.chat_turn("Check exits",lang="en")
        run.assert_called_once()
        confirm.assert_not_called()
        self.assertEqual(model.call_args.kwargs["tools"],[])
        snapshot=json.loads(model.call_args.args[0][-1]["content"])
        self.assertEqual(snapshot["usable_count"],4)
        self.assertEqual(len(snapshot["exits"]),5)
        self.assertEqual(len(result["trace"]),1)
        self.assertTrue(result["partial"])
        self.assertIn("4 of 5",result["reply"])

    def test_empty_after_checks_gets_one_answer_only_retry_and_reports_provider_failure(self):
        call=dict(id="a",name="host_health",arguments={})
        data=dict(ok=True,health={"level":"warn"},live={"fresh":True})
        with operations.watch_request("a"*32), patch.object(providers,"metered_chat_completion",
                side_effect=[{"tool_calls":[call]},{"text":"[[brief:Reading results.]]"},
                             providers.ProviderError("Server timeout")]) as model, \
                patch.object(dispatcher,"_invoke_mcp_tool",return_value=dict(ok=True,images=[],data=data)):
            result=dispatcher.chat_turn("Check K3",lang="en")
        self.assertEqual(model.call_args.kwargs["tools"],[])
        self.assertIn("warnings",result["reply"])
        self.assertIn("Server timeout",result["reply"])
        self.assertTrue(result["partial"])

    def test_live_status_tracks_only_current_request(self):
        ref="3"*32
        @operations.tracked("chat")
        def run():
            for key,expected in [("chat","model"),("tool","tool"),("tool_done","analyzing"),
                                 ("ssh_targets","checking"),("summary","summary")]:
                if key=="tool" or key=="tool_done":
                    operations.note(key,tool="gateway_status")
                elif key!="chat":
                    operations.note(key)
                status=operations.watch_view(ref,"ru")
                self.assertEqual(status["phase"],expected)
                self.assertNotIn("run_id",operations.watch_view("4"*32,"ru"))
            self.assertTrue(operations.stop(status["run_id"]))
            self.assertEqual(operations.watch_view(ref,"ru")["phase"],"stopping")
            return {"ok":True}
        with operations.watch_request(ref):
            run()
        self.assertNotIn("run_id",operations.watch_view(ref,"ru"))

    def test_next_steps_are_draft_identifiers_only(self):
        pick = dispatcher._next_steps
        self.assertEqual(pick("OK\n[[next:ping,ssh,ssh,dns]]"), ("OK", ["ping", "ssh"]))
        self.assertEqual(pick("OK\n[[next:unknown,ssh k3,https://example.invalid]]"), ("OK", []))
        self.assertEqual(pick("OK\n[[next:dns]]\nmore")[1], [])
        self.assertNotIn("[[next:", dispatcher._build_system_prompt({}, "en", {}, channel="telegram"))


    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "fixture")
        self.cfg = store.save_config({"mode":"autopilot"})
        self.node = dict(id=ID,host="8.8.8.8",addr4="8.8.8.8",port=22,iid="a"*16,fp="test",
                         key_type="ssh-ed25519",exits=[{"id":EID,"family":4}])
        target = patch.object(ssh,"_target",return_value=self.node)
        target.start()
        self.addCleanup(target.stop)

    def test_public_explanations_only_no_context_or_journal_retention(self):
        ref = "a" * 32
        note = "Checking disk capacity."
        answer = {"text": ("[[brief:" + note + "]]\n[[brief:" + note + "]]\n"
                           "[[brief:https://example.invalid]]\n[[brief:password: fixture]]\n"
                           "[[brief:Enough space.]]OK\n[[next:ping]]"),
                  "reasoning_content": "private-thought", "tool_calls": []}
        with operations.watch_request(ref), patch.object(providers, "metered_chat_completion", return_value=answer):
            self.assertIn("[[brief:", dispatcher._build_system_prompt({}, "en", {}))
            result = dispatcher.chat_turn("Check disk capacity", lang="en")
        self.assertEqual(result["briefs"], [note, "Enough space."])
        self.assertEqual(result["reply"], "OK")
        self.assertEqual(result["next_steps"], ["ping"])
        self.assertNotIn("private-thought", str(result))
        self.assertNotIn(note, str(dispatcher.memory.recent_messages()))
        self.assertNotIn("[[brief:", dispatcher._build_system_prompt({}, "en", {}))
        self.assertFalse(operations.watch_view(ref, "en").get("briefs"))
        with open(operations.path(), encoding="utf-8") as f:
            self.assertNotIn(note, f.read())

    def test_cross_channel_stop_during_model_prevents_later_call(self):
        entered,release = threading.Event(),threading.Event()
        def answer(*args,**kwargs):
            entered.set()
            release.wait(5)
            return {"tool_calls":[{"id":"1","name":ssh.TOOL,"arguments":{"action":"inspect","target":"k3"}}]}
        replies=[]
        with patch.object(providers,"metered_chat_completion",side_effect=answer), patch.object(ssh,"invoke") as run:
            worker=threading.Thread(target=lambda: replies.append(dispatcher.chat_turn("Check K3 disk private prompt")))
            worker.start()
            self.assertTrue(entered.wait(3))
            doc=operations.public()
            self.assertNotIn("private prompt",str(doc))
            self.assertTrue(operations.stop(doc["runs"][0]["id"]))
            release.set()
            worker.join(5)
            run.assert_not_called()
        self.assertTrue(replies[0]["stopped"])
        self.assertFalse(operations.public()["runs"])
        self.assertEqual(operations.public()["events"][-1]["state"],"stopped")

    def test_scope_once_persist_revocation_and_voice(self):
        cmd="/ssh "+ID+" check_ip"
        with patch.object(address,"_probe",return_value={"verdict":"ok","total":3,"pct":100}) as probe:
            self.assertFalse(dispatcher.chat_turn(cmd,source="voice")["ok"])
            card=dispatcher.chat_turn(cmd)["confirm_card"]
            self.assertTrue(card["can_remember"])
            self.assertFalse(dispatcher.resolve_confirmation(card["cid"],actor="telegram:12")["ok"])
            self.assertTrue(dispatcher.resolve_confirmation(card["cid"])["ok"])
            self.assertFalse(dispatcher.resolve_confirmation(card["cid"])["ok"])
            self.assertFalse(operations.public()["grants"])
            card=dispatcher.chat_turn(cmd)["confirm_card"]
            self.assertTrue(dispatcher.resolve_confirmation(card["cid"],remember=True)["ok"])
            granted=operations.public("en")["grants"][0]
            self.assertNotIn("scope",granted)
            self.assertIn("100%",dispatcher.chat_turn(cmd,channel="telegram:12")["reply"])
            self.node["fp"]="changed"
            self.assertIn("confirm_card",dispatcher.chat_turn(cmd))
            self.node["fp"]="test"
            self.assertTrue(operations.revoke(granted["id"]))
            self.assertIn("confirm_card",dispatcher.chat_turn(cmd))
            self.assertEqual(probe.call_count,3)

    def test_recovery_uses_post_change_rolling_checks_not_disk_timestamp(self):
        rec = dict(tool="exit_restore",ts=time.time()-30,arguments=dict(id=EID),services=[])
        row=dict(state="ok",alive=True,tries=[[time.time(),1]])
        with patch.object(address.exits,"load_snapshot",return_value=dict(at=0,exits={EID:row})):
            self.assertTrue(recovery.healthy(rec))
            row["tries"]=[[rec["ts"]-1,1]]
            self.assertFalse(recovery.healthy(rec))

    def test_timer_and_collector_do_not_undo_twice_or_overwrite_new_revision(self):
        with patch.object(ap,"_matches_snapshot",return_value=True), \
                patch.object(address.policy_ops,"current_rev",return_value="v1") as rev, \
                patch.object(recovery,"healthy",return_value=False), \
                patch.object(ap,"rollback_action",return_value={"ok":True,"reply":"restored"}) as undo, \
                patch.object(handlers_ai,"send_autopilot_report") as notice:
            for i in range(2):
                ref="rb_%012d"%i
                rev.return_value="v1"
                rec=dict(tool="exit_restore",ts=1,arguments={"id":EID},id=ref)
                recovery.prepare(rec)
                rec["deadline"]=1
                recovery.finish(rec,True)
                if i: rev.return_value="new"
                recovery.verify(ref)
                recovery.verify(ref)
            undo.assert_called_once()
            notice.assert_called_once()

    def test_no_retry_after_lost_payment_response_and_no_purchase_after_price_change(self):
        proof=dict(resource="bound",service=5,source="id",price="12.00")
        state=(b"fixture",Mock(),dict(balance=99),dict(account="test",service=5),"external")
        with patch.object(address,"_quote",return_value=(proof,state)), \
                patch.object(address.aeza,"_read",return_value=b"fixture"), \
                patch.object(address,"_probe",return_value=dict(cached=False,verdict="ok")), \
                patch.object(address,"_post",side_effect=TimeoutError()) as submit:
            self.assertIn("error",address._change(self.node,dict(proof,price="1"),self.cfg,"en",None))
            submit.assert_not_called()
            for _ in range(2):
                self.assertIn("error",address._change(self.node,proof,self.cfg,"en",None))
            submit.assert_called_once()
            self.assertNotIn("fixture",str(operations.public()))

    def test_outage_needs_two_local_and_two_external_checks(self):
        now=time.time()
        row=dict(state="off",alive=False,reasons=["dead"],tries=[[now-30,0],[now-5,0]])
        probe=dict(cached=False,verdict="banned",ok=0,total=3,repeated=True)
        with patch.object(address.exits,"load_snapshot",return_value={"exits":{EID:row}}):
            self.assertTrue(address._outage(self.node,probe))
            for fields in ({"repeated":False},{"cached":True},{"ok":1},{"verdict":"unknown"}):
                self.assertFalse(address._outage(self.node,dict(probe,**fields)))
            row["tries"][-1][1]=1
            self.assertFalse(address._outage(self.node,probe))
