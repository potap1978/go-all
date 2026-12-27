"""Offline regression tests for goKaskad K-3 3.5.6 (Wave 2: W1-1..W1-8, UI-1..UI-10, LIVE-2)."""

import contextlib
import fcntl
import io
import json
import os
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from kaskad import paths, state, sysrun
from kaskad.ai import providers as ai_providers, store as ai_store, voice as ai_voice
from kaskad.bot.app import App as BotApp
from kaskad.bot.monitor import Monitor
from kaskad.bot.telegram import NetworkError
from kaskad.exit_providers import aeza as ep_aeza, browser as ep_browser, browser_setup as ep_setup
from kaskad.gw import exits, filtercheck, net as gwnet, ops, policy_ops, v6net, vpn_dns, xray
from kaskad.i18n import tr, use_lang
from kaskad.gw.inbounds import tunnel
from kaskad.gw.nodes import agent as node_agent, flow as node_flow
from kaskad.gw.probe import fetch as probe_fetch
from kaskad.net import socks
from kaskad.panel import server as panel_server
from kaskad.site import github_src, tplhealth
from tests.gwcase import GwCase
from tests.panel.panelcase import PanelCase

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STATIC = os.path.join(REPO, "lib", "kaskad", "panel", "static")


def _serve_once(handler):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def run():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            t = threading.Thread(target=_safe_handle, args=(handler, conn, stop), daemon=True)
            t.start()

    def _safe_handle(fn, conn, ev):
        try:
            with conn:
                fn(conn, ev)
        except OSError:
            pass

    th = threading.Thread(target=run, daemon=True)
    th.start()

    def close():
        stop.set()
        with contextlib.suppress(OSError):
            srv.close()

    return port, close


class W1DeadlineAndSubprocessTests(unittest.TestCase):
    """W1-1, W1-2, W1-3, W1-6, W1-7, W1-8: monotonic deadlines, SOCKS atyp/length guards, killpg."""

    def test_w1_1_and_w1_6_exits_socks_deadline_and_atyp_guard(self):
        # Slow SOCKS5 reply trickling 1 byte every 0.15 s must trip monotonic deadline.
        def slow_socks(conn, stop):
            conn.settimeout(1.0)
            with contextlib.suppress(OSError):
                conn.recv(16)
            for b in (b"\x05", b"\x00", b"\x05", b"\x00", b"\x00", b"\x01", b"\x01", b"\x01", b"\x01", b"\x01"):
                if stop.is_set():
                    return
                with contextlib.suppress(OSError):
                    conn.sendall(b)
                time.sleep(0.15)

        port, close = _serve_once(slow_socks)
        self.addCleanup(close)
        t0 = time.monotonic()
        res = exits._socks_one(port, "1.1.1.1", 53, "example.com", timeout=0.35)
        dt = time.monotonic() - t0
        self.assertTrue(res is None or res[0] is False, res)
        self.assertLess(dt, 1.0, "slow SOCKS5 trickle exceeded deadline: %.2fs (%r)" % (dt, res))

        # Invalid atyp (99) is rejected cleanly instead of leaving unread bytes.
        def bad_atyp(conn, _stop):
            conn.settimeout(1.0)
            conn.recv(16)
            conn.sendall(b"\x05\x00")
            conn.recv(64)
            conn.sendall(b"\x05\x00\x00\x63\x00\x00")

        port2, close2 = _serve_once(bad_atyp)
        self.addCleanup(close2)
        res2 = exits._socks_one(port2, "1.1.1.1", 53, "example.com", timeout=1.0)
        self.assertEqual(res2, (False, None))

    def test_w1_1_http_probe_shrinks_timeout_before_tls_wrap(self):
        seen_timeouts = []

        class _FakeRawSock:
            def __init__(self):
                self.closed = False

            def setsockopt(self, *a, **kw):
                pass

            def settimeout(self, t):
                seen_timeouts.append(t)

            def connect(self, _addr):
                now[0] += 0.85  # TCP connect consumed 0.85 s of 1.0 s budget

            def close(self):
                self.closed = True

        class _FakeCtx:
            def wrap_socket(self, sock, server_hostname=None):
                raise socket.timeout("tls stalled")

        fake_raw = _FakeRawSock()
        now = [100.0]
        leg_mark = 0x101  # valid AWG leg mark (is_leg_mark == True)

        with mock.patch.object(exits.time, "monotonic", side_effect=lambda: now[0]), \
                mock.patch.object(exits.socket, "getaddrinfo",
                                  return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 443))]), \
                mock.patch.object(exits.socket, "socket", return_value=fake_raw), \
                mock.patch.object(exits, "_mark"), \
                mock.patch.object(exits.ssl, "create_default_context", return_value=_FakeCtx()):
            got = exits._http_probe_once([leg_mark], "https://example.com/", 1.0)
        self.assertIsNone(got[leg_mark])
        self.assertTrue(fake_raw.closed)
        self.assertGreaterEqual(len(seen_timeouts), 2)
        self.assertLessEqual(seen_timeouts[-1], 0.20)

    def test_w1_2_fetch_socks_rejects_bad_atyp_and_slow_trickle(self):
        def bad_atyp(conn, _stop):
            conn.settimeout(1.0)
            conn.recv(16)
            conn.sendall(b"\x05\x00")
            conn.recv(64)
            conn.sendall(b"\x05\x00\x00\x63")

        port, close = _serve_once(bad_atyp)
        self.addCleanup(close)
        with self.assertRaises(probe_fetch.FetchError) as cm:
            probe_fetch._socks(port, "1.1.1.1", 53, timeout=1.0)
        self.assertEqual(cm.exception.code, "socks")
        self.assertEqual(cm.exception.args_.get("rep"), 8)

    def test_w1_2_filtercheck_tls_single_deadline(self):
        seen_t = []

        class _FakeSock:
            def settimeout(self, t):
                seen_t.append(t)

            def close(self):
                pass

        class _FakeVia:
            def connect(self, _ip, _port, timeout):
                now[0] += 0.8  # connect used 0.8 s of 1.0 s budget
                return _FakeSock()

        class _FakeCtx:
            def wrap_socket(self, sock, server_hostname=None):
                raise socket.timeout("tls timeout")

        now = [200.0]
        with mock.patch.object(filtercheck.time, "monotonic", side_effect=lambda: now[0]), \
                mock.patch.object(filtercheck.ssl, "create_default_context", return_value=_FakeCtx()):
            res = filtercheck._tls_connect_check(_FakeVia(), "instagram.com", "1.1.1.1", timeout=1.0)
        self.assertEqual(res, "connect_drop")
        self.assertTrue(seen_t and seen_t[-1] <= 0.25)

    def test_w1_3_sysrun_and_agent_kill_process_group_on_timeout(self):
        # Child spawns background sleep inheriting stdout pipe; without killpg(), communicate() hangs 30 s!
        cmd = [sys.executable, "-c",
               "import subprocess, time; subprocess.Popen(['sleep', '30']); time.sleep(30)"]
        t0 = time.monotonic()
        res = sysrun.SystemRunner().run(cmd, timeout=0.4)
        dt = time.monotonic() - t0
        self.assertEqual(res.rc, 124)
        self.assertLess(dt, 3.0, "SystemRunner.run hung waiting on orphaned grandchild: %.2fs" % dt)

        t1 = time.monotonic()
        rc, _out, err = node_agent.run(cmd, timeout=0.4)
        dt1 = time.monotonic() - t1
        self.assertEqual(rc, 124)
        self.assertIn("timeout", err)
        self.assertLess(dt1, 3.0, "agent.run hung waiting on orphaned grandchild: %.2fs" % dt1)

    def test_w1_7_flush_devices_budget_and_ops_error_guard(self):
        calls = []

        class _SlowRunner:
            def which(self, name):
                return "/usr/sbin/" + name

            def run(self, argv, timeout=None, **kw):
                calls.append(timeout)
                time.sleep(0.12)
                return sysrun.Result(argv, 0, "", "")

        t0 = time.monotonic()
        gwnet.flush_devices(_SlowRunner(), ["10.77.0.%d" % i for i in range(1, 20)], 0x4b000101, budget_s=0.35)
        dt = time.monotonic() - t0
        self.assertLess(len(calls), 10)
        self.assertLess(dt, 1.0)
        self.assertTrue(all(t is not None and t <= 0.5 for t in calls))

        # ops.flush_exit_devices must swallow KaskadError so a post-commit HTTP route never returns 500.
        st_a = {"engine": "nft", "gateway": {"enabled": True,
                "devices": [{"id": "d1", "user": "u1", "route": {"via": "exit:e1"}}],
                "users": [{"id": "u1", "name": "U"}], "default_route": {"via": "pool", "fail": "block"}}}
        with mock.patch.object(ops.exits, "pool_fallback", return_value=[{"id": "e1", "mark": 0x101}]), \
                mock.patch.object(ops.exits, "decision", side_effect=[
                    {"states": {"e1": "ok"}, "policy": {}, "pins": {}},
                    {"states": {"e1": "off"}, "policy": {}, "pins": {}},
                ]), \
                mock.patch.object(ops.exits, "target", side_effect=[{"mark": 0x101}, {"mark": 0x102}]), \
                mock.patch.object(ops.exits, "ru_target", return_value=None), \
                mock.patch.object(ops.hooks, "leases_for", return_value=[("10.77.0.2", {"id": "d1"})]), \
                mock.patch.object(ops.net, "flush_devices", side_effect=ops.KaskadError("conntrack boom")) as m_flush:
            self.assertIsNone(ops.flush_exit_devices(_SlowRunner(), st_a, st_a, "e1"))
            m_flush.assert_called_once()

    def test_w1_8_vpn_dns_read_deadline_and_size_guard(self):
        def trickle(conn, stop):
            for _ in range(20):
                if stop.is_set():
                    return
                with contextlib.suppress(OSError):
                    conn.sendall(b"a")
                time.sleep(0.1)

        port, close = _serve_once(trickle)
        self.addCleanup(close)
        s = socket.create_connection(("127.0.0.1", port), timeout=1.0)
        self.addCleanup(s.close)
        t0 = time.monotonic()
        with self.assertRaises(socket.timeout):
            vpn_dns._read(s, 10, deadline=time.monotonic() + 0.25)
        self.assertLess(time.monotonic() - t0, 0.8)


class W1FlowStartedPersistenceTest(GwCase):
    """W1-4: started=True is persisted BEFORE start(sess, task) so a failed start still cleans up."""

    def test_started_persisted_before_start_call_and_cleanup_receives_started(self):
        from kaskad.gw.nodes import store as nstore

        iid = "1234567890abcdef"
        nstore.save_task({
            "iid": iid, "nid": "n-12345678", "step": "start", "started": False,
            "host": "203.0.113.55", "port": 22, "products": ["goamnezia"],
        })
        seen_before_start = []

        def fake_start(sess, task):
            disk = nstore.load_task(iid)
            seen_before_start.append((task.get("started"), disk.get("started")))
            raise node_flow.NodeError("E_SSH_CONNECT")

        with mock.patch.object(node_flow, "start", side_effect=fake_start), \
                mock.patch.object(node_flow, "_node_state"), \
                mock.patch.object(node_flow, "log"):
            final_task = node_flow._drive(mock.Mock(), iid, stop="cleanup")

        self.assertEqual(seen_before_start, [(True, True)])
        self.assertEqual(final_task.get("step"), "cleanup")
        self.assertIs(final_task.get("started"), True)


class UI1ToUI7NetworkAndBotTests(unittest.TestCase):
    """UI-1, UI-2, UI-3, UI-5, UI-6, UI-7: trickle deadlines, billing_slot timeout, bot loops, killpg."""

    def test_ui_1_socks_request_and_handshake_bound_trickle(self):
        # HTTP server trickling headers 1 byte every 0.12 s -> socks.request(timeout=0.25) must abort <= 0.9 s.
        def trickle_headers(conn, stop):
            conn.settimeout(1.0)
            with contextlib.suppress(OSError):
                conn.recv(1024)
            for b in b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n" + b"x" * 100:
                if stop.is_set():
                    return
                with contextlib.suppress(OSError):
                    conn.sendall(bytes([b]))
                time.sleep(0.12)

        port, close = _serve_once(trickle_headers)
        self.addCleanup(close)
        t0 = time.monotonic()
        with self.assertRaises(OSError):
            socks.request("http://127.0.0.1:%d/slow" % port, timeout=0.25)
        dt = time.monotonic() - t0
        self.assertLess(dt, 1.0, "socks.request did not enforce total deadline on header trickle: %.2fs" % dt)

    def test_ui_2_billing_slot_timeout_and_pinned_request_trickle(self):
        td = tempfile.mkdtemp(prefix="k3-ui2-")
        self.addCleanup(shutil.rmtree, td, True)
        with mock.patch.object(ai_store, "ai_run_dir", return_value=td):
            lock_path = os.path.join(td, "billing.lock")
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                t0 = time.monotonic()
                with self.assertRaises(TimeoutError):
                    with ai_store.billing_slot(timeout=0.2):
                        pass
                self.assertLess(time.monotonic() - t0, 1.0)
            finally:
                os.close(fd)

        # metered_chat_completion maps BillingBusyError to ProviderError(status=503).
        @contextlib.contextmanager
        def _busy_slot():
            raise ai_store.BillingBusyError("AI billing slot busy")
            yield  # pragma: no cover

        with mock.patch.object(ai_store, "billing_slot", _busy_slot):
            with self.assertRaises(ai_providers.ProviderError) as cm:
                ai_providers.metered_chat_completion([{"role": "user", "content": "hi"}])
            self.assertEqual(cm.exception.status, 503)

        # _pinned_direct_request aborts slow header/body trickle within timeout.
        def trickle_ai(conn, stop):
            conn.settimeout(1.0)
            with contextlib.suppress(OSError):
                conn.recv(1024)
            for b in b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n" + b"{" * 50:
                if stop.is_set():
                    return
                with contextlib.suppress(OSError):
                    conn.sendall(bytes([b]))
                time.sleep(0.12)

        port, close = _serve_once(trickle_ai)
        self.addCleanup(close)
        t0 = time.monotonic()
        with self.assertRaises(OSError):
            ai_providers._pinned_direct_request("http://127.0.0.1:%d/v1" % port, timeout=0.3, allow_local=True)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_ui_3_tplhealth_preview_shared_deadline_on_trickle(self):
        def head405_then_trickle(conn, stop):
            conn.settimeout(1.0)
            req = conn.recv(1024)
            if req.startswith(b"HEAD "):
                time.sleep(0.2)
                conn.sendall(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2048\r\nConnection: close\r\n\r\n")
            for _ in range(40):
                if stop.is_set():
                    return
                with contextlib.suppress(OSError):
                    conn.sendall(b"x")
                time.sleep(0.1)

        port, close = _serve_once(head405_then_trickle)
        self.addCleanup(close)
        t0 = time.monotonic()
        with mock.patch.object(tplhealth, "check_target", return_value=None):
            st = tplhealth.preview_state("http://127.0.0.1:%d/p" % port, timeout=0.45)
        dt = time.monotonic() - t0
        self.assertEqual(st, "unknown")
        self.assertLess(dt, 1.2, "tplhealth.preview_state exceeded shared deadline: %.2fs" % dt)

    def test_ui_5_limits_tick_short_circuits_and_preserves_lim_sent(self):
        class _FakeApi:
            def __init__(self):
                self.calls = 0

            def send_message(self, *a, **kw):
                self.calls += 1
                raise NetworkError("sendMessage", "api unreachable")

            def clean(self, s):
                return str(s)

        app = SimpleNamespace(
            cfg=SimpleNamespace(chat_id="100", token="tok"),
            api=_FakeApi(),
            clock=lambda: 1_800_000_000.0,
            lang=lambda: "ru",
            note_error=lambda *a, **kw: None,
            runner=mock.Mock(),
        )
        with mock.patch("kaskad.bot.monitor.store.read_json", return_value={}), \
                mock.patch("kaskad.bot.monitor.store.write_json"):
            mon = Monitor(app, sync=True)
            mon._lim_sent = ["exp:u-aaaa0000:1799999000"]
            rows = [
                {"user": {"id": "u-aaaa0001", "name": "A"}, "expired": True, "expires_at": 1799999001, "expires_date": "2026-01-01"},
                {"user": {"id": "u-aaaa0002", "name": "B"}, "expired": True, "expires_at": 1799999002, "expires_date": "2026-01-01"},
                {"user": {"id": "u-aaaa0003", "name": "C"}, "expired": True, "expires_at": 1799999003, "expires_date": "2026-01-01"},
                {"user": {"id": "u-aaaa0000", "name": "K"}, "expired": True, "expires_at": 1799999000, "expires_date": "2026-01-01"},
            ]
            with mock.patch("kaskad.bot.monitor.read_notify_ext", return_value={
                "push": {}, "raw_push": {}, "quiet_hours": {"enabled": False}, "thresholds": {}, "hold_delay_min": 0}), \
                    mock.patch("kaskad.bot.monitor.data.state_doc", return_value={}), \
                    mock.patch("kaskad.gw.limits.list_limits", return_value=rows):
                mon.limits_tick(1_800_000_000.0)
        # Must abort after 1 NetworkError instead of hammering all 3 users, AND keep u-aaaa0000 in _lim_sent.
        self.assertEqual(app.api.calls, 1)
        self.assertIn("exp:u-aaaa0000:1799999000", mon._lim_sent)

    def test_ui_5_sync_commands_nonblocking_and_breaks_on_network_error(self):
        td = tempfile.mkdtemp(prefix="k3-ui5-")
        self.addCleanup(shutil.rmtree, td, True)
        with mock.patch("kaskad.bot.store.path", side_effect=lambda name: os.path.join(td, name)):
            app = BotApp(
                cfg=SimpleNamespace(token="123:abc", chat_id="100", admins=["200", "300", "400"],
                                    proxy="", bound=True, lang="ru", menu_style="compact",
                                    values={"KASKAD_LANG": "ru"}),
                runner=mock.Mock(), monitor=False, manage_units=False,
            )
            # 1. While _menu_lock is held, sync_commands(force=False) returns False immediately (non-blocking).
            app._menu_lock.acquire()
            try:
                t0 = time.monotonic()
                self.assertFalse(app.sync_commands(force=False))
                self.assertLess(time.monotonic() - t0, 0.2)
            finally:
                app._menu_lock.release()

            # 2. Multi-admin loop breaks on first NetworkError instead of timing out N times.
            calls = []
            app.api = SimpleNamespace(
                bot_id="123",
                set_my_commands=lambda cmds: None,
                set_chat_menu_button=lambda: None,
                call=lambda method, payload: (calls.append(payload["chat_id"]), (_ for _ in ()).throw(NetworkError("setChatMenuButton", "net")))[1],
                clean=lambda s: str(s),
            )
            with mock.patch("kaskad.bot.handlers_ai.mini_button", return_value={"text": "K3", "web_app": {"url": "https://x"}}):
                self.assertFalse(app.sync_commands(force=True))
            self.assertEqual(len(calls), 1)

    def test_ui_6_browser_kill_group_reaps_grandchild(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import subprocess, time; subprocess.Popen(['sleep', '30']); time.sleep(30)"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        time.sleep(0.1)
        t0 = time.monotonic()
        ep_browser._kill_group(proc)
        dt = time.monotonic() - t0
        self.assertIsNotNone(proc.poll())
        self.assertLess(dt, 2.0)
        if proc.stdout is not None:
            proc.stdout.close()

    def test_ui_7_xray_aeza_github_src_read_deadlines(self):
        class _SlowRaw(io.RawIOBase):
            def readable(self):
                return True

            def readinto(self, b):
                time.sleep(0.12)
                b[0] = ord("x")
                return 1

        class _SlowResp:
            status = 200
            headers = SimpleNamespace(get_content_type=lambda: "application/json", get=lambda _k, d=None: d)

            def __init__(self):
                self.fp = io.BufferedReader(_SlowRaw())

            def read1(self, n):
                return self.fp.read1(n)

            def read(self, n):
                return self.fp.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        # xray._read_bounded trips deadline.
        with self.assertRaises(socket.timeout):
            xray._read_bounded(_SlowResp(), 1024, deadline=time.monotonic() + 0.15)

        # aeza._response trips conn._kaskad_deadline on real buffered stream.
        fake_conn = SimpleNamespace(getresponse=lambda: _SlowResp(), _kaskad_deadline=time.monotonic() + 0.15)
        with self.assertRaises(socket.timeout):
            ep_aeza._response(fake_conn, 1024)

        # github_src._stream_pinned_archive trips timeout.
        with mock.patch.object(github_src, "_open_archive", return_value=_SlowResp()):
            with self.assertRaises(github_src.KaskadError) as cm:
                github_src._stream_pinned_archive("owner", "repo", "a" * 40, io.BytesIO(), timeout=0.15)
            self.assertEqual((cm.exception.data or {}).get("reason"), "net")

        # aeza._response handles MagicMock transport (non-numeric _kaskad_deadline, one-shot read).
        mconn = mock.MagicMock()
        mresp = mock.MagicMock()
        mresp.status = 200
        mresp.headers.get_content_type.return_value = "application/json"
        mresp.read.return_value = b'{"id":1,"status":"active"}'
        mconn.getresponse.return_value = mresp
        self.assertEqual(ep_aeza._response(mconn, 1024), {"id": 1, "status": "active"})
        mresp.read1.assert_not_called()

        # browser_setup imports socks and enforces bounded read on signing key.
        self.assertIs(ep_setup.socks, socks)


class UI4UI9UI10StaticAndServerTests(unittest.TestCase):
    """UI-4 (JS fetch timeouts), UI-9 (people.css В сети 5.75rem), UI-10 (server lock + install.sh awk)."""

    def test_ui_4_all_targeted_js_files_have_abort_controller_timeouts(self):
        for rel in ("miniapp/app.js", "linkin.js", "user.js", "pages/site-guard.js", "pages/rules-lists.js"):
            with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
                src = f.read()
            self.assertIn("AbortController", src, rel)
            self.assertIn("clearTimeout", src, rel)
            self.assertIn("signal", src, rel)

    def test_ui_9_people_css_keeps_grid_contract_and_compacts_online_cell(self):
        with open(os.path.join(STATIC, "people.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertEqual(css.count("4.5rem"), 6)
        self.assertEqual(css.count("4.375rem"), 1)
        self.assertIn(".gx-xt--k1 .kk-on2 { gap: 4px; }", css)
        self.assertIn(".gx-xt--k1 .kk-on2__d { gap: 2px; }", css)
        self.assertIn(".gx-xt--k1 .kk-on2 .gx-dot { width: 6px; height: 6px; }", css)
        self.assertIn(".gx-xt--k1 .kk-on2 > .gx-xt__t { font-size: .78125rem; font-variant-numeric: tabular-nums; }", css)

    def test_ui_10_server_refresh_addresses_runs_listen_addresses_outside_lock(self):
        srv = object.__new__(panel_server.Panel)
        srv._lock = threading.RLock()
        srv.cfg = {"public": {"on": True, "bind": "0.0.0.0"}, "proxy": {"on": False}}
        srv._addrs = ["203.0.113.10"]
        srv._sync_public = lambda addrs: None
        lock_free_during_probe = []

        def fake_listen_addresses(_runner, _bind):
            # Test from a second thread: if _lock were held by refresh_addresses, acquire(blocking=False) fails!
            res = []
            def probe():
                got = srv._lock.acquire(blocking=False)
                if got:
                    srv._lock.release()
                res.append(got)
            t = threading.Thread(target=probe)
            t.start()
            t.join(2.0)
            lock_free_during_probe.append(res[0])
            return ["203.0.113.10"]

        with mock.patch.object(panel_server.conf, "listen_addresses", side_effect=fake_listen_addresses):
            srv.refresh_addresses()
        self.assertEqual(lock_free_during_probe, [True])

    @unittest.skipUnless(shutil.which("awk"), "awk required")
    def test_ui_10_install_sh_egress_active_index_parses_single_and_two_line_formats(self):
        with open(os.path.join(REPO, "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        i = sh.index("egress_active_index() {")
        body = sh[i:sh.index("\n}\n", i)]
        m = re.search(r"awk '([^']+)'", body)
        self.assertIsNotNone(m)
        prog = m.group(1)
        for sample, want in (
            ("Selects: out_3\n", "3"),
            ("Selects:\n  out_4\n", "4"),
            ("Selecting Override: out_2\nSelects: out_5\n", "2"),
            ("Selecting Override:\n  out_7\nSelects:\n  out_5\n", "7"),
        ):
            r = subprocess.run(["awk", prog], input=sample, text=True, capture_output=True, check=True)
            self.assertEqual(r.stdout.strip(), want, sample)


class Live2PerformanceTests(PanelCase):
    """LIVE-2: UFW inactive caching by ufw_signature + route_only fast path skipping inbound adapters."""

    def test_live_2a_sync_ufw_caches_inactive_by_signature_and_rechecks_on_change(self):
        ufw_dir = paths.P("/etc/ufw")
        os.makedirs(ufw_dir, exist_ok=True)
        ufw_conf = os.path.join(ufw_dir, "ufw.conf")
        with open(ufw_conf, "w", encoding="utf-8") as f:
            f.write("ENABLED=no\n")

        ufw_calls = []
        active_flag = [False]

        class _UfwRunner:
            def which(self, name):
                return "/usr/sbin/ufw" if name == "ufw" else None

            def run(self, argv, **kw):
                ufw_calls.append(list(argv))
                if argv[:2] == ["ufw", "status"]:
                    return sysrun.Result(argv, 0, "Status: active\n" if active_flag[0] else "Status: inactive\n", "")
                if argv[:2] == ["ufw", "allow"]:
                    return sysrun.Result(argv, 0, "Rule added\n", "")
                return sysrun.Result(argv, 0, "", "")

        d = os.path.join(paths.gw_dir(), "wg")
        runner = _UfwRunner()
        # 1st sync with UFW inactive: calls ufw status once and records inactive=True.
        tunnel.sync_ufw(runner, d, "wg", [(51820, "udp")])
        self.assertEqual(len(ufw_calls), 1)
        rec = tunnel.read_json(os.path.join(d, tunnel.UFW_FILE), {})
        self.assertIs(rec.get("inactive"), True)

        # 2nd sync with unchanged /etc/ufw/ufw.conf: ZERO ufw subprocess calls!
        ufw_calls.clear()
        tunnel.sync_ufw(runner, d, "wg", [(51820, "udp")])
        self.assertEqual(ufw_calls, [])

        # Enable UFW -> modifies /etc/ufw/ufw.conf -> signature changes -> immediately re-checks & allows port!
        active_flag[0] = True
        with open(ufw_conf, "w", encoding="utf-8") as f:
            f.write("ENABLED=yes\n# changed size\n")
        tunnel.sync_ufw(runner, d, "wg", [(51820, "udp")])
        self.assertTrue(any(c[:2] == ["ufw", "allow"] for c in ufw_calls), ufw_calls)
        rec2 = tunnel.read_json(os.path.join(d, tunnel.UFW_FILE), {})
        self.assertNotIn("inactive", rec2)
        self.assertEqual(rec2["open"], [[51820, "udp"]])

    def test_live_2b_set_route_and_user_route_skip_adapters_while_applying_nft_xray_dns_flush(self):
        self.gateway()
        with mock.patch.object(ops, "_apply_adapters") as m_adapters, \
                mock.patch.object(ops.gwmtu, "refresh") as m_mtu, \
                mock.patch.object(ops.net, "ensure_routing") as m_routing, \
                mock.patch.object(ops.ndp, "reconcile") as m_ndp, \
                mock.patch.object(ops.nft, "apply", wraps=ops.nft.apply) as m_nft, \
                mock.patch.object(ops.xray, "apply_now", wraps=ops.xray.apply_now) as m_xray, \
                mock.patch.object(ops.dns, "apply", wraps=ops.dns.apply) as m_dns, \
                mock.patch.object(ops, "flush_moved_devices", wraps=ops.flush_moved_devices) as m_flush:
            policy_ops.set_route(self.w.runner, "user", self.uid, "block", None)
            self.assertEqual(m_adapters.call_count, 0)
            self.assertEqual(m_mtu.call_count, 0)
            self.assertEqual(m_routing.call_count, 0)
            self.assertEqual(m_ndp.call_count, 0)
            self.assertGreaterEqual(m_nft.call_count, 1)
            self.assertGreaterEqual(m_xray.call_count, 1)
            self.assertGreaterEqual(m_dns.call_count, 1)
            self.assertGreaterEqual(m_flush.call_count, 1)

            m_adapters.reset_mock()
            ops.user_route(self.w.runner, self.uid, "pool", "block")
            self.assertEqual(m_adapters.call_count, 0)

            m_adapters.reset_mock()
            ops.default_route(self.w.runner, "block")
            self.assertEqual(m_adapters.call_count, 0)


class Wave3SecondOrderTests(unittest.TestCase):
    """Wave 3 second-order edge fixes (W3-1, W3-2, W3-UI-1..W3-UI-4)."""

    @staticmethod
    def _open_fd_count():
        for d in ("/proc/self/fd", "/dev/fd"):
            if os.path.isdir(d):
                return len(os.listdir(d))
        return 0

    @staticmethod
    def _pid_alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def test_w3_1_base_exception_kills_process_group_and_closes_pipes(self):
        class _FakeTerminated(BaseException):
            pass

        def run_case(label, invoke):
            td = tempfile.mkdtemp(prefix="k3-w3-1-")
            self.addCleanup(shutil.rmtree, td, True)
            pidfile = os.path.join(td, "pids.txt")
            orig_comm = subprocess.Popen.communicate

            def interrupt_after_spawn(proc, *a, **kw):
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if os.path.exists(pidfile):
                        with open(pidfile, encoding="utf-8") as f:
                            parts = f.read().split()
                        if len(parts) >= 2:
                            break
                    time.sleep(0.02)
                raise _FakeTerminated("simulated SIGTERM")

            fd_before = self._open_fd_count()
            with mock.patch.object(subprocess.Popen, "communicate", interrupt_after_spawn):
                with self.assertRaises(_FakeTerminated):
                    invoke(td, pidfile)
            # Wait briefly for kernel reap of grandchildren.
            with open(pidfile, encoding="utf-8") as f:
                child_pid, grand_pid = [int(x) for x in f.read().split()[:2]]
            for _ in range(25):
                if not self._pid_alive(child_pid) and not self._pid_alive(grand_pid):
                    break
                time.sleep(0.02)
            self.assertFalse(self._pid_alive(child_pid), "%s leaked child pid %s" % (label, child_pid))
            self.assertFalse(self._pid_alive(grand_pid), "%s leaked grandchild pid %s" % (label, grand_pid))
            fd_after = self._open_fd_count()
            self.assertLessEqual(fd_after, fd_before, "%s leaked pipe FDs (%d -> %d)" % (label, fd_before, fd_after))
            self.assertIsNot(orig_comm, None)

        cmd_tpl = "/bin/sleep 30 & echo $$ $! > '%s'; wait"
        run_case("SystemRunner.run", lambda _td, pf: sysrun.SystemRunner().run(["/bin/sh", "-c", cmd_tpl % pf], timeout=10))
        run_case("node_agent.run", lambda _td, pf: node_agent.run(["/bin/sh", "-c", cmd_tpl % pf], timeout=10))

        def invoke_goinstall(td, pf):
            fake_go = os.path.join(td, "goinstall")
            with open(fake_go, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n/bin/sleep 30 &\necho $$ $! > '%s'\nwait\n" % pf)
            os.chmod(fake_go, 0o755)
            with mock.patch.object(node_agent, "GOINSTALL", fake_go), mock.patch.object(node_agent, "P", lambda x: x):
                node_agent._goinstall(["caps"])

        run_case("node_agent._goinstall", invoke_goinstall)

    def test_w3_2_flush_devices_propagates_budget_into_v6net_ct_devices(self):
        v4_calls = []
        v6_calls = []

        class _SlowCtRunner:
            def which(self, name):
                return "/usr/sbin/conntrack" if name == "conntrack" else None

            def run(self, argv, timeout=60, **_kw):
                time.sleep(0.06)
                if "-f" in argv and "ipv6" in argv:
                    v6_calls.append((list(argv), timeout))
                else:
                    v4_calls.append((list(argv), timeout))
                return sysrun.Result(argv, 0, "1 flow entries have been deleted\n", "")

        addrs = ["10.9.0.%d" % i for i in range(1, 5)]
        v6_addrs = ["2001:db8::%x" % i for i in range(1, 21)]
        fake_st = {"gateway": {"v6": {"enabled": True, "prefix": "2001:db8::/48"}}}
        t0 = time.monotonic()
        with mock.patch.object(v6net, "_saved", return_value=fake_st), \
                mock.patch.object(v6net, "on", return_value=True), \
                mock.patch.object(v6net, "v6_of", return_value=v6_addrs):
            dropped = gwnet.flush_devices(_SlowCtRunner(), addrs, 0x101, budget_s=0.45)
        dt = time.monotonic() - t0
        self.assertGreater(len(v4_calls), 0)
        self.assertGreater(len(v6_calls), 0)
        self.assertLess(len(v6_calls), len(v6_addrs), "IPv6 conntrack loop must stop when shared budget expires")
        self.assertLess(dt, 1.0)
        self.assertTrue(all(t <= 5.0 for _a, t in v6_calls), v6_calls)
        self.assertEqual(dropped, len(v4_calls) + len(v6_calls))

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_w3_ui_1_user_js_fetch_text_timed_aborts_stalled_body(self):
        with open(os.path.join(STATIC, "user.js"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("fetchTimed(", src)
        i = src.index("  function fetchTextTimed(")
        j = src.index("  function switchExit(", i)
        fn_src = src[i:j]
        harness = "\n".join([
            fn_src,
            "(async () => {",
            "  let aborted = false;",
            "  global.fetch = (url, init) => Promise.resolve({",
            "    status: 200, ok: true,",
            "    text: () => new Promise((_, rej) => {",
            "      init.signal.addEventListener('abort', () => {",
            "        aborted = true;",
            "        const e = new Error('aborted'); e.name = 'AbortError'; rej(e);",
            "      });",
            "    })",
            "  });",
            "  const t0 = Date.now();",
            "  let caught = '';",
            "  try { await fetchTextTimed('/route', {method: 'POST'}, 60); } catch (e) { caught = e.name || String(e); }",
            "  const elapsed = Date.now() - t0;",
            "  global.fetch = () => Promise.resolve({status: 200, ok: true, text: () => Promise.resolve('{\"ok\":true}')});",
            "  const okRes = await fetchTextTimed('/route', {method: 'POST'}, 200);",
            "  console.log(JSON.stringify({aborted, caught, elapsed, okRes}));",
            "})();",
        ])
        proc = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=10, check=True)
        got = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(got["aborted"])
        self.assertEqual(got["caught"], "AbortError")
        self.assertLess(got["elapsed"], 500)
        self.assertEqual(got["okRes"], {"status": 200, "ok": True, "text": '{"ok":true}'})

    def test_w3_ui_2_mobile_exits_whitevpn_wrap_css(self):
        with open(os.path.join(STATIC, "styles.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertIn(".kk-exm2:has(> .gx-chip--warning) { flex-wrap: wrap; row-gap: 4px; }", css)
        self.assertIn(".kk-exm2:has(> .gx-chip--warning) > .kk-exm2__a { flex: 1 1 6rem; min-width: 6rem; }", css)
        self.assertIn(".gx-xt--exa .gx-xt__r[data-eid] .gx-xt__nl { overflow: hidden; }", css)
        self.assertIn(
            ".gx-xt--exa .gx-xt__r[data-eid] .gx-xt__nl > .gx-chip.kk-exip "
            "{ display: inline-block; height: 1.125rem; line-height: 1.125rem; flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }",
            css,
        )

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_w3_ui_3_site_guard_js_translates_abort_error_to_localized_timeout(self):
        with open(os.path.join(STATIC, "pages", "site-guard.js"), encoding="utf-8") as f:
            src = f.read()
        i = src.index("  async function apiReq(")
        j = src.index("  function makeEl(", i)
        fn_src = src[i:j]
        harness = "\n".join([
            "const K = { t: (k) => k === 'err.timeout' ? 'Сервер не ответил вовремя' : k };",
            "const isObj = (v) => v && typeof v === 'object';",
            "const apiBaseUrl = (p) => p;",
            "const qs = () => '?name=a.zip';",
            "global.fetch = () => { const e = new Error('This operation was aborted'); e.name = 'AbortError'; return Promise.reject(e); };",
            fn_src,
            "(async () => {",
            "  let e1 = '', e2 = '';",
            "  try { await apiReq('GET', '/api/site/state'); } catch (e) { e1 = e.message; }",
            "  try { await uploadZipBytes({name: 'a.zip'}); } catch (e) { e2 = e.message; }",
            "  console.log(JSON.stringify({e1, e2}));",
            "})();",
        ])
        proc = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=10, check=True)
        got = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(got["e1"], "Сервер не ответил вовремя")
        self.assertEqual(got["e2"], "Сервер не ответил вовремя")

    def test_w3_ui_4_ai_billing_busy_error_localized_and_scoped(self):
        self.assertTrue(issubclass(ai_store.BillingBusyError, TimeoutError))
        td = tempfile.mkdtemp(prefix="k3-w3-ai-")
        self.addCleanup(shutil.rmtree, td, True)
        with mock.patch.object(ai_store, "ai_run_dir", return_value=td):
            lock_fd = os.open(os.path.join(td, "billing.lock"), os.O_RDWR | os.O_CREAT, 0o600)
            self.addCleanup(os.close, lock_fd)
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with self.assertRaises(ai_store.BillingBusyError):
                    with ai_store.billing_slot(timeout=0.06):
                        pass
            finally:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)

        @contextlib.contextmanager
        def _busy_slot(*_a, **_kw):
            raise ai_store.BillingBusyError("AI billing slot busy")
            yield  # pragma: no cover

        with mock.patch.object(ai_providers.store, "billing_slot", _busy_slot):
            with self.assertRaises(ai_providers.ProviderError) as cm_ru:
                ai_providers.metered_chat_completion([{"role": "user", "content": "hi"}], lang="ru")
            self.assertEqual(cm_ru.exception.status, 503)
            self.assertEqual(cm_ru.exception.message, tr("ai.err.busy", "ru"))
            self.assertNotIn("retry shortly", cm_ru.exception.message)

            with self.assertRaises(ai_providers.ProviderError) as cm_en:
                ai_providers.metered_chat_completion([{"role": "user", "content": "hi"}], lang="en")
            self.assertEqual(cm_en.exception.status, 503)
            self.assertEqual(cm_en.exception.message, tr("ai.err.busy", "en"))

        cfg = {"provider": "gemini", "stt_provider": "gemini"}
        with mock.patch.object(ai_voice.store, "budget_status", return_value={"exhausted": False}), \
                mock.patch.object(ai_voice, "resolve_stt_backend", return_value="gemini"), \
                mock.patch.object(ai_voice.store, "billing_slot", _busy_slot):
            with use_lang("ru"):
                with self.assertRaises(ai_voice.VoiceError) as v_ru:
                    ai_voice.transcribe_audio(b"0" * 64, mime_type="audio/ogg", cfg=cfg)
            self.assertEqual(v_ru.exception.status, 503)
            self.assertEqual(v_ru.exception.message, tr("ai.err.busy", "ru"))

            with use_lang("en"):
                with self.assertRaises(ai_voice.VoiceError) as v_en:
                    ai_voice.transcribe_audio(b"0" * 64, mime_type="audio/ogg", cfg=cfg)
            self.assertEqual(v_en.exception.status, 503)
            self.assertEqual(v_en.exception.message, tr("ai.err.busy", "en"))

        # Unrelated inner TimeoutError inside chat_completion must NOT be misclassified as 503 busy.
        @contextlib.contextmanager
        def _free_slot(*_a, **_kw):
            yield {"exhausted": False}

        with mock.patch.object(ai_providers.store, "billing_slot", _free_slot), \
                mock.patch.object(ai_providers, "chat_completion", side_effect=socket.timeout("inner")):
            with self.assertRaises(socket.timeout):
                ai_providers.metered_chat_completion([{"role": "user", "content": "hi"}], lang="ru")


if __name__ == "__main__":
    unittest.main()
