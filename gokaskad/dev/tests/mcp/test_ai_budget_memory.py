"""Offline regression tests for shared AI quotas and bounded conversation memory."""

import json
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from kaskad.ai import autopilot, dispatcher, memory, providers, store, voice
from kaskad.bot import handlers_ai
from kaskad.panel import ai_api
from kaskad.panel.routes import HttpError, Request
from tests.mcp.test_w2_2e_ai_mcp import _DummyBotApp, _DummyBotCfg, _DummyCtx, _SandboxTestCase


class TestSharedBudgets(_SandboxTestCase):
    def test_read_only_upgrade_custom_limits_and_utc_rollover(self):
        path = Path(store.ai_config_path())
        self.assertEqual(store.load_config()["daily_token_limit"], 2000000)
        self.assertFalse(path.exists())
        with patch.object(store, "utc_day", return_value="2026-12-12"):
            for previous, expected in ((150000, 2000000), (123456, 123456)):
                raw = json.dumps(dict(daily_token_limit=previous, tokens_day="2026-12-11", tokens_today=42))
                path.write_text(raw)
                status = store.budget_status()
                self.assertEqual(path.read_text(), raw)
                self.assertEqual((status["limit"], status["used"]), (expected, 0))
                self.assertEqual(status["month"]["used"], 42)
                self.assertFalse(status["month"]["enabled"])
                self.assertIsNone(status["month"]["remaining"])
            store.save_config(dict(daily_token_limit=150000))
            store.add_tokens(8)
            self.assertEqual(store.load_config()["daily_token_limit"], 150000)
            self.assertEqual(store.budget_status()["month"]["used"], 50)
            store.save_config(dict(monthly_token_limit=50))
        with patch.object(store, "utc_day", return_value="2026-12-13"):
            self.assertEqual(store.budget_status()["used"], 0)
            self.assertEqual(store.budget_status()["exhausted_period"], "month")
        with patch.object(store, "utc_day", return_value="2027-01-01"):
            self.assertEqual(store.budget_status()["month"]["used"], 0)
            self.assertFalse(store.budget_status()["exhausted"])

    def test_panel_config_and_blocked_channels(self):
        def update(**settings):
            return ai_api.ai_save_config(Request("PUT", "/api/gw/ai/config", body=json.dumps(settings).encode()))
        for values in (dict(monthly_token_limit=-1), dict(monthly_token_limit=True),
                       dict(monthly_token_limit=1.2), dict(daily_token_limit=999),
                       dict(monthly_token_limit=1550000001)):
            with self.assertRaises(HttpError) as exc:
                update(**values)
            self.assertEqual(exc.exception.status, 400)
        store.set_api_key("gemini", "test-key")
        doc = json.loads(update(daily_token_limit=1000, monthly_token_limit="17", mode="autopilot").body)
        self.assertEqual(doc["budget"]["month"]["remaining"], 17)
        with patch.object(providers, "transcribe_gemini_inline", return_value={"tokens": 17, "text": "ok"}):
            voice.transcribe_audio(b"0" * 1024, draft=True)
        with patch.object(providers, "_http_call", side_effect=AssertionError("unexpected provider call")):
            doc = json.loads(ai_api.ai_status(Request("GET", "/api/gw/ai/status")).body)
            self.assertEqual(doc["config"]["monthly_token_limit"], 17)
            self.assertEqual(doc["budget"]["exhausted_period"], "month")
            self.assertFalse(doc["voice"]["available"])
            self.assertEqual(doc["budget"]["remaining"], 983)
            resp = ai_api.ai_chat(Request("POST", "/api/gw/ai/chat", body=b'{"text":"status","lang":"en"}'))
            self.assertEqual(resp.status, 429)
            self.assertIn("Monthly", json.loads(resp.body)["error"])
            with self.assertRaises(voice.VoiceError) as exc:
                voice.transcribe_audio(b"0" * 1024)
            self.assertEqual(exc.exception.status, 429)
            ctx = _DummyCtx(_DummyBotApp(_DummyBotCfg()), 100500, 100500)
            downloader = Mock()
            handlers_ai.handle_voice(ctx, {"file_id": "v1", "file_size": 1024}, downloader=downloader)
            downloader.assert_not_called()
            self.assertIn("Месячный", ctx.sent[0][0])
            result = autopilot.on_collector_events([{"kind": "exit_down"}], cooldown_sec=0)
            self.assertEqual(result["skipped"], "monthly_token_limit_reached")
        update(monthly_token_limit=0)
        self.assertFalse(store.budget_status()["exhausted"])
        self.assertEqual(store.budget_status()["month"]["used"], 17)

    def test_tool_rounds_charge_before_next_round_even_on_later_error(self):
        store.set_api_key("gemini", "test-key")
        store.save_config(dict(monthly_token_limit=25))
        turn = {"tool_calls": [{"name": "mcp_find_tools", "arguments": {"query": "status"}}],
                "usage": {"input_tokens": 10, "output_tokens": 15}}
        with patch.object(providers, "chat_completion", return_value=turn) as call:
            res = dispatcher.chat_turn("check server", channel="telegram", lang="en")
        self.assertEqual(call.call_count, 1)
        self.assertIn("Monthly", res["reply"])
        self.assertEqual(store.budget_status()["used"], 25)
        store.save_config(dict(monthly_token_limit=100))
        with patch.object(providers, "chat_completion", side_effect=[turn, providers.ProviderError("failed")]):
            res = dispatcher.chat_turn("check server")
        self.assertFalse(res["ok"])
        self.assertEqual(store.budget_status()["month"]["used"], 50)

    def test_model_cannot_raise_its_own_limits(self):
        store.set_api_key("gemini", "test-key")
        store.save_config(dict(daily_token_limit=1000))
        for args in ({"action": "set_budget", "daily_token_limit": 1000000},
                     {"action": "set_voice_scope", "voice_scope": "all_confirm"}):
            turn = {"tool_calls": [{"name": "ai_mode_manage", "arguments": args}], "usage": {"total_tokens": 3}}
            with patch.object(providers, "chat_completion", return_value=turn):
                response = dispatcher.chat_turn("Check settings")
            self.assertTrue(response["confirm_card"]["cid"])
            self.assertEqual(store.load_config()["daily_token_limit"], 1000)
            self.assertEqual(store.load_config()["voice_scope"], "safe")

    def test_separate_processes_share_one_remaining_budget(self):
        store.save_config(dict(daily_token_limit=1000))
        store.add_tokens(992)
        script = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from kaskad.ai import providers
def fake(*a, **kw):
    time.sleep(.1)
    return {"usage": {"total_tokens": 8}}
providers.chat_completion = fake
marker = Path(sys.argv[2])
marker.touch()
deadline = time.monotonic() + 5
while not Path(sys.argv[3]).exists():
    if time.monotonic() > deadline:
        raise TimeoutError("second process never started")
    time.sleep(.005)
try:
    print(providers.metered_chat_completion([])["usage"]["total_tokens"])
except providers.BudgetExhausted:
    print(0)
"""
        lib = str(Path(store.__file__).resolve().parents[2])
        markers = [str(Path(self.tmp) / ("ready%d" % i)) for i in range(2)]
        def invoke(index):
            return int(subprocess.check_output([sys.executable, "-B", "-c", script, lib,
                                                markers[index], markers[1 - index]], timeout=12))
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(invoke, range(2))), [0, 8])
        self.assertEqual(store.budget_status()["used"], 1000)

    def test_concurrent_calls_and_chatgpt_oauth_usage(self):
        store.save_config(dict(monthly_token_limit=23))
        raw = 'data: {"type":"response.completed","response":{"usage":{"input_tokens":17,"output_tokens":6}}}\n\n'
        def answer(*args, **kwargs):
            time.sleep(.05)
            return providers._parse_openai_codex_responses(raw, [])
        def ask(_):
            try:
                return providers.metered_chat_completion([])["usage"]["total_tokens"]
            except providers.BudgetExhausted:
                return 0
        with patch.object(providers, "chat_completion", side_effect=answer) as call, ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(ask, range(2))), [0, 23])
        self.assertEqual(call.call_count, 1)
        self.assertEqual(store.budget_status()["month"]["used"], 23)


class TestHistoryRetention(_SandboxTestCase):
    def test_age_to_summary_then_expire_without_losing_pins(self):
        now = int(time.time())
        memory.upsert_fact("pin", "pinnedvalue")
        memory.append_message("user", "oldtopic example", ts=now - 31 * 86400)
        self.assertEqual(memory.recent_messages(), [])
        self.assertIn("oldtopic", memory.build_memory_context()["text"])
        self.assertEqual([h["type"] for h in memory.search_memory("oldtopic")], ["episode"])
        with patch.object(memory.time, "time", return_value=now + 151 * 86400):
            self.assertEqual(memory.search_memory("oldtopic"), [])
            self.assertNotIn("oldtopic", memory.build_memory_context()["text"])
            self.assertEqual(memory.list_facts()[0]["value"], "pinnedvalue")

    def test_large_turns_compact_locally_and_fts_tracks_raw_deletion(self):
        with patch.object(providers, "chat_completion", side_effect=AssertionError("no LLM for compaction")):
            for turn in range(5):
                memory.append_message("user", "topic%d " % turn + "ф" * 40000, actions=[{"tool": "x" * 80000}])
        self.assertIn("topic0", memory.build_memory_context()["text"])
        self.assertLessEqual(sum(memory.estimate_tokens(m["content"]) for m in memory.recent_messages()), 6000)
        for turn in range(105):
            memory.append_message("user", "newturn%d" % turn)
        stats = memory.stats()
        self.assertLessEqual(stats["messages_archived"], 80)
        self.assertLessEqual(stats["messages_hot"], 12)
        self.assertLessEqual(stats["size_bytes"], stats["max_bytes"])
        self.assertLessEqual(stats["context_tokens"], 1200)
        with closing(sqlite3.connect(store.ai_memory_db_path())) as db:
            count = db.execute("SELECT count(*) FROM memory_fts WHERE doc_type='message'").fetchone()[0]
            self.assertEqual(count, stats["messages_hot"] + stats["messages_archived"])

    def test_existing_db_drops_stale_fts_and_limits_oversize_hot_turns_before_first_read(self):
        memory.append_message("user", "original")
        with closing(sqlite3.connect(store.ai_memory_db_path())) as db:
            db.execute("PRAGMA user_version=0")
            db.execute("UPDATE messages SET content=?, actions_json=?", ("A" * 90000, "B" * 50000))
            db.execute("INSERT INTO memory_fts(doc_type,ref_id,body) VALUES ('message','999','legacyghost')")
            db.commit()
        recent = memory.recent_messages()
        self.assertLessEqual(memory.estimate_tokens(recent[0]["content"]), memory.MAX_MESSAGE_TOKENS)
        self.assertEqual(recent[0]["actions"], [])
        self.assertEqual(memory.search_memory("legacyghost"), [])
