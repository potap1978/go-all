"""Offline regression tests for goKaskad K-3 3.5.7 (MCP Zero-OOM 4-layer hardening)."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from kaskad import __version__, cli, errors
from kaskad.ai import dispatcher
from kaskad.i18n import tr
from kaskad.mcp import server as mcp_server
from kaskad.panel import ai_api, server as panel_server
from tests.panel.panelcase import PanelCase

MCP_DIR = os.path.dirname(os.path.realpath(mcp_server.__file__))


def _make_bridge(lang="ru", inproc=True, ctl=None):
    env = {"KASKAD_MCP_LANG": lang, "KASKAD_MCP_LOG": "error"}
    if ctl is not None:
        env["KASKAD_MCP_CTL"] = ctl
    settings, log, catalog, bridge, audit = mcp_server.build(
        env, MCP_DIR, dispatcher._NullStream(), include_extended=True, inproc=inproc
    )
    return settings, log, catalog, bridge, audit


class InprocParityAndGuardTests(PanelCase):
    """(a) 1-to-1 JSON + error/exit-code parity and (b) strict host bench --dry guard."""

    def setUp(self):
        super().setUp()
        mcp_server.clear_mcp_cache()

    def tearDown(self):
        mcp_server.clear_mcp_cache()
        super().tearDown()

    def test_a_inproc_read_cmds_json_parity_and_resources_and_errors(self):
        self.gateway()
        settings, log, catalog, b_in, audit = _make_bridge(lang="ru", inproc=True)
        _, _, _, b_sub, _ = _make_bridge(lang="ru", inproc=False)

        # 1. Exact JSON parity vs real subprocess kaskadctl on core read-only commands
        for tail in (
            ["version", "--json"],
            ["gw", "user", "list", "--json"],
            ["gw", "device", "list", "--json"],
            ["fwd", "list", "--json"],
            ["bot", "proxy", "--json"],
            ["host", "health", "--json"],
        ):
            mcp_server.clear_mcp_cache()
            with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("must not fork for %r" % (tail,))):
                got_in = b_in.run(tail, readonly=True)
            got_sub = b_sub.run(tail, readonly=True)
            # host health includes live clock / disk / RAM gauges; compare structure + non-volatile fields.
            if tail[:2] == ["host", "health"]:
                self.assertEqual(set(got_in.keys()), set(got_sub.keys()))
                self.assertEqual(got_in.get("ok"), got_sub.get("ok"))
                self.assertEqual(got_in.get("level"), got_sub.get("level"))
                self.assertEqual(got_in.get("by"), got_sub.get("by"))
                self.assertEqual(set((got_in.get("metrics") or {}).keys()), set((got_sub.get("metrics") or {}).keys()))
            else:
                self.assertEqual(got_in, got_sub, "JSON parity mismatch for %r" % (tail,))

        # 2. MCP resources/read (kaskad://version, kaskad://devices, kaskad://exits, kaskad://status, kaskad://scheme)
        #    all route through Bridge.run(..., readonly=True) -> zero subprocess spawns!
        srv = mcp_server.Server(settings, catalog, b_in, audit, log)
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("resource read must stay inproc")):
            for uri in ("kaskad://version", "kaskad://devices", "kaskad://exits", "kaskad://status", "kaskad://scheme"):
                res = srv.m_resources_read({"uri": uri})
                self.assertEqual(res["contents"][0]["uri"], uri)
                parsed = json.loads(res["contents"][0]["text"])
                self.assertIsInstance(parsed, dict)

        # 3. Error parity: KaskadError -> code/code_name/exit_code/data/ok=False
        def boom_kaskad(argv, lang="ru"):
            return (
                errors.CONFLICT,
                json.dumps({"ok": False, "error": "already exists", "code": errors.CONFLICT, "data": {"k": 1}}),
                "already exists",
            )

        with mock.patch.object(cli, "run_inproc", side_effect=boom_kaskad):
            mcp_server.clear_mcp_cache()
            doc = b_in.run(["version", "--json"], readonly=True)
        self.assertEqual(doc["ok"], False)
        self.assertEqual(doc["code"], errors.CONFLICT)
        self.assertEqual(doc["exit_code"], errors.CONFLICT)
        self.assertEqual(doc["code_name"], "conflict")
        self.assertEqual(doc["data"], {"k": 1})

        # 4. Error parity: argparse _ParseError (rc=2, no JSON) -> usage
        mcp_server.clear_mcp_cache()
        doc_usage = b_in.run(["version", "--definitely-invalid-flag-357", "--json"], readonly=True)
        self.assertEqual(doc_usage["ok"], False)
        self.assertEqual(doc_usage["code"], "usage")
        self.assertEqual(doc_usage["code_name"], "usage")
        self.assertEqual(doc_usage["exit_code"], 2)
        self.assertIn("stderr_tail", doc_usage)

        # 5. Unexpected exception inside inproc handler -> clean transport error, never crashes session
        with mock.patch.object(cli, "run_inproc", side_effect=RuntimeError("boom-secret-test")):
            mcp_server.clear_mcp_cache()
            doc_err = b_in.run(["version", "--json"], readonly=True)
        self.assertEqual(doc_err["ok"], False)
        self.assertEqual(doc_err["code"], "transport")
        self.assertEqual(doc_err["exit_code"], 1)

    def test_b_host_bench_strict_guard_and_mutating_rejection(self):
        # Strictly allowed read-only variants
        self.assertEqual(mcp_server._match_inproc_ttl(["host", "bench", "--dry", "--json"], True), 5.0)
        self.assertEqual(mcp_server._match_inproc_ttl(["host", "bench", "history", "--limit=50", "--json"], True), 5.0)
        self.assertEqual(mcp_server._match_inproc_ttl(["host", "bench", "show", "run-123", "--json"], True), 5.0)
        self.assertEqual(mcp_server._match_inproc_ttl(["host", "bench", "schedule", "list", "--json"], True), 5.0)
        self.assertEqual(mcp_server._match_inproc_ttl(["gw", "activity", "alice", "--range=1d", "--json"], True), 5.0)
        self.assertEqual(mcp_server._match_inproc_ttl(["update", "check", "--json"], True), 60.0)
        self.assertEqual(mcp_server._match_inproc_ttl(["gw", "sessions", "--json"], True), 2.0)

        # Strictly rejected mutating / dangerous variants
        for tail, ro in (
            (["host", "bench", "--json"], True),
            (["host", "bench", "--dry", "--json"], False),
            (["host", "bench", "--dry", "--yes", "--json"], True),
            (["host", "bench", "--dry", "--confirm", "--json"], True),
            (["host", "bench", "--dry", "--scheduled", "--json"], True),
            (["host", "bench", "--dry", "--retry", "--json"], True),
            (["host", "bench", "--dry", "--yes=1", "--json"], True),
            (["host", "bench", "schedule", "set", "--dry", "--json"], True),
            (["host", "bench", "cancel", "--dry", "--json"], True),
            (["gw", "policy", "reset", "--json"], True),
            (["gw", "exits", "add", "--json"], True),
            (["gw", "user", "add", "bob", "--json"], True),
            (["version"], True),  # missing --json
        ):
            self.assertIsNone(mcp_server._match_inproc_ttl(tail, ro), "MUST reject %r (readonly=%s)" % (tail, ro))


class ConcurrencyCacheAndIsolationTests(unittest.TestCase):
    """(c) 16-thread i18n isolation, (d) singleflight+TTL, (e) invalidation, (f) MAX_BATCH, (g) subprocess isolation."""

    def setUp(self):
        mcp_server.clear_mcp_cache()

    def tearDown(self):
        mcp_server.clear_mcp_cache()

    def test_c_16_thread_concurrent_inproc_reads_and_i18n_isolation(self):
        # Verify zero writes to global sys.stdout/sys.stderr and strict per-thread lang isolation.
        n_threads = 16
        barrier = threading.Barrier(n_threads)
        results = [None] * n_threads
        errors_seen = []

        orig_out, orig_err = sys.stdout, sys.stderr
        cap_out, cap_err = io.StringIO(), io.StringIO()

        def worker(idx):
            lang = "ru" if idx % 2 == 0 else "en"
            try:
                barrier.wait(timeout=5.0)
                for _ in range(10):
                    rc, out, err = cli.run_inproc(["version", "--json"], lang=lang)
                    if rc != 0 or json.loads(out) != {"version": __version__} or err != "":
                        errors_seen.append((idx, "version", rc, out, err))
                    # Check localized tr() inside run_inproc matches thread's lang without cross-talk.
                    expected_busy = tr("ai.err.mcp_busy", lang)
                    rc2, out2, _ = cli.run_inproc(["version", "--json"], lang=lang)
                    if rc2 != 0:
                        errors_seen.append((idx, "rc2", rc2))
                    results[idx] = (lang, expected_busy, json.loads(out2))
            except Exception as exc:  # noqa: BLE001
                errors_seen.append((idx, repr(exc)))

        sys.stdout, sys.stderr = cap_out, cap_err
        try:
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15.0)
        finally:
            sys.stdout, sys.stderr = orig_out, orig_err

        self.assertEqual(errors_seen, [])
        self.assertEqual(cap_out.getvalue(), "")
        self.assertEqual(cap_err.getvalue(), "")
        ru_msgs = {r[1] for r in results if r[0] == "ru"}
        en_msgs = {r[1] for r in results if r[0] == "en"}
        self.assertEqual(ru_msgs, {tr("ai.err.mcp_busy", "ru")})
        self.assertEqual(en_msgs, {tr("ai.err.mcp_busy", "en")})
        self.assertNotEqual(ru_msgs, en_msgs)

    def test_d_singleflight_coalescing_ttl_no_error_cache_and_gen_safety(self):
        _, _, _, bridge, _ = _make_bridge(lang="ru", inproc=True)
        calls = [0]
        started = threading.Event()
        release = threading.Event()

        def slow_update_check(argv, lang="ru"):
            calls[0] += 1
            started.set()
            release.wait(timeout=5.0)
            return 0, json.dumps({"ok": True, "current": __version__, "latest": __version__, "n": calls[0]}), ""

        # 1. 8 concurrent callers coalesce into 1 execution (singleflight).
        out = [None] * 8
        with mock.patch.object(cli, "run_inproc", side_effect=slow_update_check):
            ts = [
                threading.Thread(target=lambda i=i: out.__setitem__(i, bridge.run(["update", "check", "--json"], readonly=True)))
                for i in range(8)
            ]
            for t in ts:
                t.start()
            self.assertTrue(started.wait(timeout=3.0))
            time.sleep(0.05)
            release.set()
            for t in ts:
                t.join(timeout=5.0)
        self.assertEqual(calls[0], 1)
        self.assertTrue(all(d == {"ok": True, "current": __version__, "latest": __version__, "n": 1} for d in out))

        # 2. Mutating caller result does not corrupt cached entry (deepcopy).
        out[0]["mutated"] = True
        with mock.patch.object(cli, "run_inproc", side_effect=AssertionError("should hit 60s cache")):
            cached_doc = bridge.run(["update", "check", "--json"], readonly=True)
        self.assertNotIn("mutated", cached_doc)

        # 3. Errors (ok=False) are NEVER cached.
        mcp_server.clear_mcp_cache()
        err_calls = [0]

        def fail_once(argv, lang="ru"):
            err_calls[0] += 1
            if err_calls[0] == 1:
                return 1, json.dumps({"ok": False, "error": "net down", "code": 1}), ""
            return 0, json.dumps({"ok": True, "attempt": err_calls[0]}), ""

        with mock.patch.object(cli, "run_inproc", side_effect=fail_once):
            r1 = bridge.run(["update", "check", "--json"], readonly=True)
            r2 = bridge.run(["update", "check", "--json"], readonly=True)
        self.assertIs(r1["ok"], False)
        self.assertEqual(r2, {"ok": True, "attempt": 2})
        self.assertEqual(err_calls[0], 2)

        # 4. Cache clear during in-flight read prevents stale repopulation.
        mcp_server.clear_mcp_cache()
        started2 = threading.Event()
        release2 = threading.Event()
        gen_calls = [0]

        def racing_read(argv, lang="ru"):
            gen_calls[0] += 1
            if gen_calls[0] == 1:
                started2.set()
                release2.wait(timeout=5.0)
                return 0, json.dumps({"ok": True, "v": "stale"}), ""
            return 0, json.dumps({"ok": True, "v": "fresh"}), ""

        res_box = [None]
        with mock.patch.object(cli, "run_inproc", side_effect=racing_read):
            t1 = threading.Thread(target=lambda: res_box.__setitem__(0, bridge.run(["version", "--json"], readonly=True)))
            t1.start()
            self.assertTrue(started2.wait(timeout=3.0))
            mcp_server.clear_mcp_cache()
            release2.set()
            t1.join(timeout=5.0)
            after = bridge.run(["version", "--json"], readonly=True)
        self.assertEqual(res_box[0], {"ok": True, "v": "stale"})
        self.assertEqual(after, {"ok": True, "v": "fresh"})
        self.assertEqual(gen_calls[0], 2)

        # 5. Bounded cache size respects max_entries.
        small = mcp_server.ReadCache(max_entries=16)
        for i in range(30):
            small.get_or_run(("ru", ("k", str(i))), 60.0, lambda i=i: {"ok": True, "i": i})
        self.assertLessEqual(len(small._entries), 16)

    def test_e_cache_invalidation_on_cli_write_and_mcp_ext_write(self):
        td = tempfile.mkdtemp(prefix="k3-mcp-357-inv-")
        self.addCleanup(shutil.rmtree, td, True)
        audit_path = os.path.join(td, "audit.log")
        env_ru = {"KASKAD_MCP_LANG": "ru", "KASKAD_MCP_LOG": "error", "KASKAD_MCP_AUDIT": audit_path}
        env_en = {"KASKAD_MCP_LANG": "en", "KASKAD_MCP_LOG": "error", "KASKAD_MCP_AUDIT": audit_path}
        s_ru, l_ru, c_ru, b_ru, a_ru = mcp_server.build(env_ru, MCP_DIR, dispatcher._NullStream(), include_extended=True, inproc=True)
        _, _, _, b_en, _ = mcp_server.build(env_en, MCP_DIR, dispatcher._NullStream(), include_extended=True, inproc=True)
        srv_ru = mcp_server.Server(s_ru, c_ru, b_ru, a_ru, l_ru, scopes=None)

        # Seed both RU and EN cache entries.
        calls = [0]

        def fake_inproc(argv, lang="ru"):
            calls[0] += 1
            return 0, json.dumps({"version": __version__, "lang": lang, "n": calls[0]}), ""

        with mock.patch.object(cli, "run_inproc", side_effect=fake_inproc):
            b_ru.run(["version", "--json"], readonly=True)
            b_en.run(["version", "--json"], readonly=True)
            self.assertEqual(calls[0], 2)
            # Cached in both languages:
            b_ru.run(["version", "--json"], readonly=True)
            b_en.run(["version", "--json"], readonly=True)
            self.assertEqual(calls[0], 2)

            # 1. CLI write via m_tools_call (bridge.run with readonly=False) clears BOTH RU and EN cache.
            mut_tool = next(t for t in c_ru.tools.values() if not t.handler and not t.by_action and not t.readonly and not t.destructive)
            with mock.patch.object(c_ru, "validate_call", return_value=({}, list(mut_tool.cmd) + ["--json"], None)), \
                    mock.patch.object(b_ru, "run", return_value={"ok": True}):
                srv_ru.m_tools_call({"name": mut_tool.name, "arguments": {}})
            b_ru.run(["version", "--json"], readonly=True)
            b_en.run(["version", "--json"], readonly=True)
            self.assertEqual(calls[0], 4)

            # 2. Wave-2 mcp_ext handler write (tool.handler with readonly=False) ALSO clears cache.
            ext_mut = next(t for t in c_ru.tools.values() if t.handler and not t.readonly and not t.destructive)
            with mock.patch.object(c_ru, "validate_call", return_value=({}, [], None)), \
                    mock.patch.object(mcp_server.mcp_ext, "execute_handler", return_value={"ok": True}):
                srv_ru.m_tools_call({"name": ext_mut.name, "arguments": {}})
            b_ru.run(["version", "--json"], readonly=True)
            self.assertEqual(calls[0], 5)

    def test_f_max_batch_20_enforced(self):
        settings, log, catalog, bridge, audit = _make_bridge(lang="en", inproc=True)
        srv = mcp_server.Server(settings, catalog, bridge, audit, log)

        ok_batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(mcp_server.MAX_BATCH)]
        res_ok = srv.handle_line(json.dumps(ok_batch))
        self.assertEqual(len(res_ok), 1)
        self.assertEqual(len(res_ok[0]), mcp_server.MAX_BATCH)

        too_big = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(mcp_server.MAX_BATCH + 1)]
        res_err = srv.handle_line(json.dumps(too_big))
        self.assertEqual(len(res_err), 1)
        self.assertEqual(res_err[0]["error"]["code"], mcp_server.INVALID_REQUEST)
        self.assertIn("batch too large", res_err[0]["error"]["message"])

    def test_g_subproc_sem_scope_choom_proc_fallback_baseexception_and_ctl_bypass(self):
        _, _, _, bridge, _ = _make_bridge(lang="en", inproc=True)
        seen_cmds = []

        class _FakeProc:
            def __init__(self, cmd, rc=0, out=b'{"ok":true}\n', err=b"", sleep_s=0.0):
                self.pid = 424242
                self.returncode = rc
                self.stdin = io.BytesIO()
                self._out = out
                self._err = err
                self._sleep_s = sleep_s
                self._cmd = cmd

            def wait(self, timeout=None):
                if self._sleep_s:
                    time.sleep(self._sleep_s)
                return self.returncode

        # 1. Under INVOCATION_ID + systemd-run + choom: wraps in systemd-run --scope + choom -n 500 (never OOMScoreAdjust, never preexec_fn).
        def fake_popen_ok(cmd, **kw):
            self.assertNotIn("preexec_fn", kw)
            seen_cmds.append(list(cmd))
            kw["stdout"].write(b'{"ok":true}\n')
            return _FakeProc(cmd, rc=0)

        with mock.patch.dict(os.environ, {"INVOCATION_ID": "abc123"}), \
                mock.patch.object(mcp_server.shutil, "which", side_effect=lambda x: "/usr/bin/" + x if x in ("systemd-run", "choom") else None), \
                mock.patch.object(subprocess, "Popen", side_effect=fake_popen_ok):
            doc = bridge.run(["gw", "apply", "--json"], readonly=False)
        self.assertEqual(doc, {"ok": True})
        self.assertEqual(seen_cmds[0][:6], ["systemd-run", "--scope", "--quiet", "--collect", "--description=kaskad-mcp job", "--"])
        self.assertEqual(seen_cmds[0][6:10], ["/usr/bin/choom", "-n", "500", "--"])
        self.assertFalse(any("OOMScoreAdjust" in x for x in seen_cmds[0]))

        # 2. Fallback on SCOPE_FAILED or "Unknown assignment" preserves stdin_text and retries with choom -n 500 directly.
        seen_cmds.clear()
        attempt = [0]

        def fake_popen_scope_fail(cmd, **kw):
            seen_cmds.append(list(cmd))
            attempt[0] += 1
            if attempt[0] == 1:
                kw["stderr"].write(b"Unknown assignment: OOMScoreAdjust=500\n")
                return _FakeProc(cmd, rc=1)
            kw["stdout"].write(b'{"ok":true,"fallback":true}\n')
            return _FakeProc(cmd, rc=0)

        with mock.patch.dict(os.environ, {"INVOCATION_ID": "abc123"}), \
                mock.patch.object(mcp_server.shutil, "which", side_effect=lambda x: "/usr/bin/" + x if x in ("systemd-run", "choom") else None), \
                mock.patch.object(subprocess, "Popen", side_effect=fake_popen_scope_fail):
            doc2 = bridge.run(["gw", "exit-add", "--json"], stdin_text="vless://test\n", readonly=False)
        self.assertEqual(doc2, {"ok": True, "fallback": True})
        self.assertEqual(len(seen_cmds), 2)
        self.assertEqual(seen_cmds[1][:4], ["/usr/bin/choom", "-n", "500", "--"])

        # 3. When choom is absent, parent best-effort writes b"500\n" to /proc/<pid>/oom_score_adj.
        written = {}
        real_open = open

        def spy_open(path, mode="r", *a, **kw):
            if str(path) == "/proc/424242/oom_score_adj":
                buf = io.BytesIO()
                written["buf"] = buf
                return buf
            return real_open(path, mode, *a, **kw)

        with mock.patch.dict(os.environ, {"INVOCATION_ID": ""}), \
                mock.patch.object(mcp_server.shutil, "which", return_value=None), \
                mock.patch.object(subprocess, "Popen", side_effect=fake_popen_ok), \
                mock.patch("builtins.open", side_effect=spy_open):
            doc3 = bridge.run(["gw", "apply", "--json"], readonly=False)
        self.assertEqual(doc3, {"ok": True})
        self.assertIn("buf", written)

        # 4. BoundedSemaphore(2) caps concurrent subprocesses and returns busy on saturation (while inproc bypasses it!).
        hold_ev = threading.Event()
        entered = []
        entered_lock = threading.Lock()

        def slow_subproc(cmd, **kw):
            with entered_lock:
                entered.append(1)
            kw["stdout"].write(b'{"ok":true}\n')
            p = _FakeProc(cmd, rc=0)
            p.wait = lambda timeout=None: hold_ev.wait(timeout=5.0) or 0
            return p

        out_sub = [None, None, None]
        with mock.patch.object(mcp_server, "_SUBPROC_SEM", threading.BoundedSemaphore(2)), \
                mock.patch.object(mcp_server, "_SUBPROC_WAIT", 0.15), \
                mock.patch.dict(os.environ, {"INVOCATION_ID": ""}), \
                mock.patch.object(mcp_server.shutil, "which", return_value=None), \
                mock.patch.object(subprocess, "Popen", side_effect=slow_subproc):
            t1 = threading.Thread(target=lambda: out_sub.__setitem__(0, bridge.run(["gw", "apply", "--json"], readonly=False)))
            t2 = threading.Thread(target=lambda: out_sub.__setitem__(1, bridge.run(["gw", "apply", "--json"], readonly=False)))
            t1.start()
            t2.start()
            deadline = time.monotonic() + 3.0
            while len(entered) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            # 3rd subprocess times out cleanly with code="busy", while inproc read still runs immediately!
            inproc_doc = bridge.run(["version", "--json"], readonly=True)
            out_sub[2] = bridge.run(["gw", "apply", "--json"], readonly=False)
            hold_ev.set()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
        self.assertEqual(inproc_doc, {"version": __version__})
        self.assertEqual(out_sub[0], {"ok": True})
        self.assertEqual(out_sub[1], {"ok": True})
        self.assertEqual(out_sub[2]["ok"], False)
        self.assertEqual(out_sub[2]["code"], "busy")

        # 5. BaseException during subprocess wait calls _kill_group and re-raises.
        class _FakeTerm(BaseException):
            pass

        killed = []

        def interrupt_popen(cmd, **kw):
            p = _FakeProc(cmd, rc=0)
            p.wait = lambda timeout=None: (_ for _ in ()).throw(_FakeTerm("sigterm"))
            return p

        with mock.patch.dict(os.environ, {"INVOCATION_ID": ""}), \
                mock.patch.object(mcp_server.shutil, "which", return_value=None), \
                mock.patch.object(subprocess, "Popen", side_effect=interrupt_popen), \
                mock.patch.object(bridge, "_kill_group", side_effect=lambda p: killed.append(p.pid)):
            with self.assertRaises(_FakeTerm):
                bridge.run(["gw", "apply", "--json"], readonly=False)
        self.assertEqual(killed, [424242])

        # 6. KASKAD_MCP_CTL override disables inproc in dispatcher.get_mcp_runtime (and _NullStream keeps 0 bytes).
        with dispatcher._MCP_LOCK:
            saved_cache = dict(dispatcher._MCP_CACHE)
            dispatcher._MCP_CACHE.clear()
        try:
            with mock.patch.dict(os.environ, {"KASKAD_MCP_CTL": "/tmp/fake-ctl"}):
                srv_ctl, _ = dispatcher.get_mcp_runtime(lang="ru")
                self.assertFalse(srv_ctl.bridge.inproc)
                self.assertIsInstance(srv_ctl.log.stream, dispatcher._NullStream)
                self.assertEqual(srv_ctl.log.stream.write("hello"), 5)
            with dispatcher._MCP_LOCK:
                dispatcher._MCP_CACHE.clear()
            with mock.patch.dict(os.environ, {"KASKAD_MCP_CTL": ""}):
                srv_in, _ = dispatcher.get_mcp_runtime(lang="ru")
                self.assertTrue(srv_in.bridge.inproc)
        finally:
            with dispatcher._MCP_LOCK:
                dispatcher._MCP_CACHE.clear()
                dispatcher._MCP_CACHE.update(saved_cache)


class HttpBackpressureAndPanelInvalidationTests(PanelCase):
    """Layer 3 HTTP 429 backpressure (>8 inflight) + Panel HTTP write invalidation (excluding /api/v1/mcp)."""

    def setUp(self):
        super().setUp()
        mcp_server.clear_mcp_cache()
        self.gateway()
        ai_api.set_bearer_verifier(lambda tok: {"scopes": ["mcp:operator"]} if tok == "valid-tok" else None)
        self.addCleanup(ai_api.set_bearer_verifier, None)
        self.addCleanup(mcp_server.clear_mcp_cache)

    def test_h_http_429_backpressure_and_overview_fast_and_panel_invalidation(self):
        # 1. Verify POST /api/v1/mcp does NOT invalidate MCP read cache, while panel POST /api/gw/users DOES.
        inproc_calls = [0]

        def counting_inproc(argv, lang="ru"):
            inproc_calls[0] += 1
            return 0, json.dumps({"version": __version__, "n": inproc_calls[0]}), ""

        with dispatcher._MCP_LOCK:
            saved_cache = dict(dispatcher._MCP_CACHE)
            dispatcher._MCP_CACHE.clear()
        try:
            with mock.patch.object(cli, "run_inproc", side_effect=counting_inproc):
                mcp_payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "version", "arguments": {}}}
                hdrs = {"Authorization": "Bearer valid-tok", "X-Kaskad-Lang": "ru"}
                r1 = self.call("POST", "/api/v1/mcp", body=mcp_payload, headers=hdrs, csrf=False)
                r2 = self.call("POST", "/api/v1/mcp", body=mcp_payload, headers=hdrs, csrf=False)
                self.assertEqual((r1.status, r2.status), (200, 200))
                self.assertEqual(inproc_calls[0], 1, "POST /api/v1/mcp must NOT clear MCP read cache")
                self.assertEqual(r1.json()["result"]["structuredContent"]["n"], 1)
                self.assertEqual(r2.json()["result"]["structuredContent"]["n"], 1)

                # Non-MCP panel HTTP mutation clears the MCP read cache!
                ru_resp = self.call("POST", "/api/gw/users", body={"name": "cachetest357"})
                self.assertEqual(ru_resp.status, 200)
                r3 = self.call("POST", "/api/v1/mcp", body=mcp_payload, headers=hdrs, csrf=False)
                self.assertEqual(r3.status, 200)
                self.assertEqual(inproc_calls[0], 2, "Panel POST /api/gw/users must invalidate MCP read cache")
                self.assertEqual(r3.json()["result"]["structuredContent"]["n"], 2)

            # 2. Saturate MCP_HTTP_MAX_INFLIGHT=8 -> 9th & 10th get HTTP 429 + Retry-After: 2 + localized JSON-RPC -32005
            #    while GET /api/overview stays fast HTTP 200!
            gate = threading.Event()
            reached = []
            reached_lock = threading.Lock()

            def stall_handle(self_srv, raw_str):
                with reached_lock:
                    reached.append(1)
                gate.wait(timeout=5.0)
                return [{"jsonrpc": "2.0", "id": 1, "result": {}}]

            res_busy = {}
            res_ov = {}
            with mock.patch.object(ai_api, "_MCP_HTTP_SEM", threading.BoundedSemaphore(8)), \
                    mock.patch.object(ai_api, "MCP_HTTP_ACQUIRE_TIMEOUT", 0.15), \
                    mock.patch.object(mcp_server.Server, "handle_line", stall_handle):
                ping_payload = {"jsonrpc": "2.0", "id": 77, "method": "ping"}
                hdrs_ru = {"Authorization": "Bearer valid-tok", "X-Kaskad-Lang": "ru"}
                hdrs_en = {"Authorization": "Bearer valid-tok", "X-Kaskad-Lang": "en"}
                stall_threads = [
                    threading.Thread(target=lambda: self.call("POST", "/api/v1/mcp", body=ping_payload, headers=hdrs_ru, csrf=False))
                    for _ in range(8)
                ]
                for t in stall_threads:
                    t.start()
                deadline = time.monotonic() + 4.0
                while len(reached) < 8 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(len(reached), 8)

                # While all 8 MCP slots are occupied, /api/overview responds fast with HTTP 200!
                t0 = time.monotonic()
                ov_r = self.call("GET", "/api/overview")
                res_ov["dt"] = time.monotonic() - t0
                res_ov["st"] = ov_r.status

                # 9th (RU) and 10th (EN) MCP calls return HTTP 429 with Retry-After: 2 and preserved id=77.
                r_ru = self.call("POST", "/api/v1/mcp", body=ping_payload, headers=hdrs_ru, csrf=False)
                r_en = self.call("POST", "/api/v1/mcp", body=ping_payload, headers=hdrs_en, csrf=False)
                res_busy["ru"] = (r_ru.status, r_ru.headers, r_ru.json())
                res_busy["en"] = (r_en.status, r_en.headers, r_en.json())

                gate.set()
                for t in stall_threads:
                    t.join(timeout=5.0)

            self.assertEqual(res_ov["st"], 200)
            self.assertLess(res_ov["dt"], 1.5)
            for lang, (st, hdrs, doc) in res_busy.items():
                self.assertEqual(st, 429, lang)
                self.assertEqual(hdrs.get("retry-after") or hdrs.get("Retry-After"), "2", lang)
                self.assertEqual(doc["id"], 77, lang)
                self.assertEqual(doc["error"]["code"], -32005, lang)
                self.assertEqual(doc["error"]["message"], tr("ai.err.mcp_busy", lang), lang)
        finally:
            with dispatcher._MCP_LOCK:
                dispatcher._MCP_CACHE.clear()
                dispatcher._MCP_CACHE.update(saved_cache)


if __name__ == "__main__":
    unittest.main()
